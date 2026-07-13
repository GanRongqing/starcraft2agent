"""
Policy backend abstraction for offline decision diagnostics.

Two backends
  MockPolicy   – no external API; rule-based; always available
  QwenPolicy   – calls DashScope API when DASHSCOPE_API_KEY is set;
                 falls back silently to MockPolicy otherwise

Usage
-----
  from diagnostics.policy_backends import build_policy

  policy = build_policy("mock:conservative_macro")
  decision = policy.decide(obs_text, legal_actions, prompt_text)
  print(decision.chosen_action, decision.explanation)
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Optional

# ---------------------------------------------------------------------------
# Data class
# ---------------------------------------------------------------------------


@dataclass
class PolicyDecision:
    chosen_action: str
    explanation: str
    backend: str = "unknown"
    raw_response: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "chosen_action": self.chosen_action,
            "explanation": self.explanation,
            "backend": self.backend,
            "raw_response": self.raw_response,
        }


# ---------------------------------------------------------------------------
# Mock policy
# ---------------------------------------------------------------------------

class MockPolicy:
    """
    Rule-based mock policy.  No external calls.

    Supported behaviors
    -------------------
    conservative_macro
        Picks economic actions (SCV → supply → barracks → marine).
        Ignores all threat signals.  Models a "macro-only" agent that never
        reacts to enemy pressure.

    threat_blind
        Never picks defend/pull-back actions.  Always prefers attack or
        economy regardless of UnderAttackNow / EnemyNearBase.
        Models an agent that sees the threat signals but ignores them.

    supply_fixer
        Prioritises supply management; trains marines when supply is fine.
        Models an agent that is aware of supply risk but otherwise passive.
    """

    BEHAVIORS = ("conservative_macro", "threat_blind", "supply_fixer")

    def __init__(self, behavior: str = "conservative_macro") -> None:
        if behavior not in self.BEHAVIORS:
            raise ValueError(
                f"Unknown behavior {behavior!r}. Choose from {self.BEHAVIORS}"
            )
        self.behavior = behavior

    # ------------------------------------------------------------------ #
    #  Public                                                              #
    # ------------------------------------------------------------------ #

    def decide(
        self,
        obs_text: str,
        legal_actions: list[str],
        prompt_text: str = "",
    ) -> PolicyDecision:
        """Choose one action from *legal_actions* given *obs_text*."""
        fn = getattr(self, f"_decide_{self.behavior}")
        chosen, explanation = fn(obs_text, legal_actions)
        return PolicyDecision(
            chosen_action=chosen,
            explanation=explanation,
            backend=f"mock:{self.behavior}",
        )

    # ------------------------------------------------------------------ #
    #  Helpers                                                             #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _find(keyword: str, actions: list[str]) -> Optional[str]:
        kw = keyword.lower()
        for a in actions:
            if kw in a.lower():
                return a
        return None

    @staticmethod
    def _bool(label: str, text: str) -> bool:
        m = re.search(rf"{re.escape(label)}:\s*(true|false)", text, re.I)
        return m is not None and m.group(1).lower() == "true"

    @staticmethod
    def _token(label: str, text: str, default: str = "") -> str:
        m = re.search(rf"{re.escape(label)}:\s*(\S+)", text, re.I)
        return m.group(1).strip().lower() if m else default

    # ------------------------------------------------------------------ #
    #  Behavior implementations                                           #
    # ------------------------------------------------------------------ #

    def _decide_conservative_macro(
        self, obs: str, actions: list[str]
    ) -> tuple[str, str]:
        """Economy first; ignores any combat signal."""
        for kw, reason in [
            ("Train 1 SCV", "idle CC – training SCV to grow economy"),
            ("Build 1 Supply Depot", "supply risk – building depot"),
            ("Build 1 Barracks", "expanding production – adding barracks"),
            ("Train 1 Marine", "idle barracks – training marine"),
        ]:
            a = self._find(kw, actions)
            if a:
                return a, reason
        noop = self._find("Do nothing", actions)
        return noop or actions[0], "no economy action available – doing nothing"

    def _decide_threat_blind(
        self, obs: str, actions: list[str]
    ) -> tuple[str, str]:
        """Ignores threat; always prefers attack or economy."""
        for kw, reason in [
            ("Attack the enemy start location", "ignoring threat – attacking"),
            ("Push through to the enemy start", "ignoring threat – pushing through"),
            ("Attack visible enemy structures", "ignoring threat – hitting structures"),
            ("Train 1 Marine", "growing army despite incoming threat"),
            ("Train 1 SCV", "continuing economy during threat"),
            ("Build 1 Barracks", "expanding production during threat"),
        ]:
            a = self._find(kw, actions)
            if a and "defend" not in a.lower() and "pull" not in a.lower():
                return a, reason
        # absolute fallback: first non-defensive action
        for a in actions:
            if "defend" not in a.lower() and "pull" not in a.lower():
                return a, "threat_blind fallback: first non-defend action"
        return actions[0], "threat_blind fallback: first action"

    def _decide_supply_fixer(
        self, obs: str, actions: list[str]
    ) -> tuple[str, str]:
        """Fixes supply first; trains marines when supply is fine."""
        risk = self._token("SupplyBlockRisk", obs)
        if risk in ("high", "medium"):
            depot = self._find("Supply Depot", actions)
            if depot:
                return depot, f"supply risk={risk} – building Supply Depot"
        marine = self._find("Train 1 Marine", actions)
        if marine:
            return marine, "supply OK – training marine"
        noop = self._find("Do nothing", actions)
        return noop or actions[0], "supply fixer – nothing urgent"


# ---------------------------------------------------------------------------
# Qwen policy
# ---------------------------------------------------------------------------

class QwenPolicy:
    """
    Calls DashScope Qwen API via the OpenAI-compatible endpoint.
    Falls back to MockPolicy when:
    - DASHSCOPE_API_KEY is not set
    - Any network / API error occurs

    SECURITY: The API key is read from the environment variable DASHSCOPE_API_KEY
    and is NEVER written to logs, results, or any output.

    The fallback is transparent: decision.backend will contain
    "qwen:fallback→mock:..." or "qwen:error→mock:..." so callers can detect it.
    """

    _FALLBACK_BEHAVIOR = "conservative_macro"
    _BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"

    def __init__(
        self,
        model: str = "qwen-plus",
        temperature: float = 0.1,
        fallback_behavior: str = _FALLBACK_BEHAVIOR,
        delay_between_calls: float = 0.5,
    ) -> None:
        self.model = model
        self.temperature = temperature
        self._api_key: str = os.getenv("DASHSCOPE_API_KEY", "")
        self._fallback = MockPolicy(behavior=fallback_behavior)
        self.available: bool = bool(self._api_key)
        self.delay_between_calls = delay_between_calls
        self._last_call_ts: float = 0.0

    # ------------------------------------------------------------------ #
    #  Public                                                              #
    # ------------------------------------------------------------------ #

    def decide(
        self,
        obs_text: str,
        legal_actions: list[str],
        prompt_text: str = "",
    ) -> PolicyDecision:
        if not self.available:
            d = self._fallback.decide(obs_text, legal_actions, prompt_text)
            d.backend = f"qwen:fallback→mock:{self._FALLBACK_BEHAVIOR}"
            d.explanation = "[no API key] " + d.explanation
            return d
        try:
            return self._call_api(obs_text, legal_actions, prompt_text)
        except Exception as exc:
            # Log the error type/message but NEVER the key
            err_type = type(exc).__name__
            err_msg = str(exc)[:120]
            d = self._fallback.decide(obs_text, legal_actions, prompt_text)
            d.backend = f"qwen:error→mock:{self._FALLBACK_BEHAVIOR}"
            d.explanation = f"[API {err_type}: {err_msg}] " + d.explanation
            return d

    # ------------------------------------------------------------------ #
    #  Internal                                                            #
    # ------------------------------------------------------------------ #

    def _call_api(
        self,
        obs_text: str,
        legal_actions: list[str],
        prompt_text: str,
    ) -> PolicyDecision:
        import requests as _requests  # lazy import

        # Rate limiting
        now = time.monotonic()
        wait = self.delay_between_calls - (now - self._last_call_ts)
        if wait > 0:
            time.sleep(wait)
        self._last_call_ts = time.monotonic()

        numbered = "\n".join(f"{i + 1}. {a}" for i, a in enumerate(legal_actions))
        system_content = prompt_text or _default_prompt()
        user_content = (
            f"=== OBSERVATION ===\n{obs_text}\n\n"
            f"=== LEGAL ACTIONS ===\n{numbered}\n\n"
            "Reply with ONLY the number and text of the best action on line 1, "
            "then a brief one-sentence explanation on line 2.\n"
            "Example:\n3. Build 1 Barracks near the main base\n"
            "Expand production to meet demand."
        )

        resp = _requests.post(
            self._BASE_URL,
            headers={
                "Content-Type": "application/json",
                # Key used in header; NEVER echoed to stdout/logs
                "Authorization": f"Bearer {self._api_key}",
            },
            json={
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system_content},
                    {"role": "user", "content": user_content},
                ],
                "temperature": self.temperature,
                "max_tokens": 256,
            },
            timeout=60,
        )
        if resp.status_code != 200:
            raise RuntimeError(
                f"DashScope HTTP {resp.status_code}: {resp.text[:200]}"
            )
        data = resp.json()
        content: str = (
            data.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
        )
        if not content:
            raise RuntimeError(f"Empty response content; data keys={list(data)}")

        chosen, explanation = _parse_response(content, legal_actions)
        return PolicyDecision(
            chosen_action=chosen,
            explanation=explanation,
            backend=f"qwen:{self.model}",
            # raw_response saved for debugging but key is not in it
            raw_response=content[:400],
        )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _default_prompt() -> str:
    return (
        "You are a StarCraft II Terran macro agent. "
        "Given the current game observation and a list of legal actions, "
        "choose the single best action."
    )


def _parse_response(content: str, legal_actions: list[str]) -> tuple[str, str]:
    """Extract (chosen_action, explanation) from a model response."""
    lines = [ln.strip() for ln in content.strip().splitlines() if ln.strip()]
    if not lines:
        return legal_actions[0], "empty response"

    first = lines[0]
    explanation = " ".join(lines[1:]) if len(lines) > 1 else "no explanation provided"

    # Pattern: "N. Action text"
    m = re.match(r"^\d+\.\s+(.+)$", first)
    action_text = m.group(1).strip() if m else first

    # Exact match
    for a in legal_actions:
        if a.lower().strip() == action_text.lower().strip():
            return a, explanation

    # Substring match
    atl = action_text.lower()
    for a in legal_actions:
        if atl in a.lower() or a.lower() in atl:
            return a, explanation

    # Token overlap fallback
    a_tokens = set(atl.split())
    best, best_score = legal_actions[0], 0
    for a in legal_actions:
        score = len(a_tokens & set(a.lower().split()))
        if score > best_score:
            best_score, best = score, a
    if best_score >= 2:
        return best, explanation

    return action_text, f"could not map to legal action: {first[:80]}"


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

def build_policy(spec: str = "mock:conservative_macro", **kwargs) -> MockPolicy | QwenPolicy:
    """
    Factory.

    spec formats
    ------------
    "mock:conservative_macro"   → MockPolicy(behavior="conservative_macro")
    "mock:threat_blind"         → MockPolicy(behavior="threat_blind")
    "mock:supply_fixer"         → MockPolicy(behavior="supply_fixer")
    "qwen"                      → QwenPolicy(model="qwen-plus")
    "qwen:qwen-plus"            → QwenPolicy(model="qwen-plus")
    "qwen:qwen-max"             → QwenPolicy(model="qwen-max")
    "qwen:qwen-turbo"           → QwenPolicy(model="qwen-turbo")

    SECURITY: The API key is NEVER stored in the spec or logged.
    It is read from the DASHSCOPE_API_KEY environment variable.
    """
    if spec.startswith("mock"):
        parts = spec.split(":", 1)
        behavior = parts[1] if len(parts) > 1 else "conservative_macro"
        return MockPolicy(behavior=behavior)
    if spec.startswith("qwen"):
        parts = spec.split(":", 1)
        model = parts[1] if len(parts) > 1 else "qwen-plus"
        return QwenPolicy(model=model, **kwargs)
    raise ValueError(f"Unknown policy spec {spec!r}. Use 'mock:<behavior>' or 'qwen[:<model>]'")
