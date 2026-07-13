from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from sc2_strategy import extract_strategy_context, infer_action_family, normalize_action_text


@dataclass
class StrategyDirective:
    primary_goal: str
    secondary_goal: str
    phase_anchor: str
    commit_for_steps: int
    trigger_condition: str
    preferred_families: List[str] = field(default_factory=list)
    avoid_families: List[str] = field(default_factory=list)
    success_signals: List[str] = field(default_factory=list)
    rationale: str = ""
    generated_at_step: int = 0
    refresh_after_step: int = 0
    source: str = "heuristic"


@dataclass
class OpponentBelief:
    likely_strategy: str
    confidence: float
    threat_window: str
    expected_units_next: List[str] = field(default_factory=list)
    evidence: List[str] = field(default_factory=list)
    recommended_response: str = ""
    strategy_distribution: List[Dict[str, Any]] = field(default_factory=list)
    generated_at_step: int = 0
    refresh_after_step: int = 0
    source: str = "heuristic"


def _extract_first_json(text: str) -> Dict[str, Any]:
    text = str(text or "").strip()
    fence = re.search(r"```json\s*(\{.*?\})\s*```", text, re.S)
    if fence:
        return json.loads(fence.group(1))
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return json.loads(text[start:end + 1])
    raise ValueError("No JSON object found")


def _section_text(obs_text: str, name: str) -> str:
    pattern = re.compile(rf"\[{re.escape(name)}\]\s*(.*?)(?=\n\[[^\n]+\]|\Z)", re.S)
    match = pattern.search(obs_text or "")
    return match.group(1).strip() if match else ""


def _visible_hostile_lines(obs_text: str) -> List[str]:
    block = _section_text(obs_text, "Visible Hostiles")
    return [line.strip("- ").strip() for line in block.splitlines() if line.strip().startswith("-")]


def _enemy_race(obs_text: str) -> str:
    info = _section_text(obs_text, "Info")
    match = re.search(r"Enemy Race:\s*([A-Za-z]+)", info, re.I)
    return match.group(1).strip().lower() if match else ""


def _history_action_families(history: Optional[Sequence[Dict[str, Any]]], keep_last: int = 6) -> List[str]:
    rows = list(history or [])[-keep_last:]
    out: List[str] = []
    for item in rows:
        action_text = str(item.get("action_text", "")).strip()
        if action_text:
            out.append(infer_action_family(action_text))
    return out


def _make_distribution(primary: str, secondary: str, tertiary: str) -> List[Dict[str, Any]]:
    return [
        {"strategy": primary, "probability": 0.62},
        {"strategy": secondary, "probability": 0.25},
        {"strategy": tertiary, "probability": 0.13},
    ]


def _materialize_belief(raw: Dict[str, Any], *, step_idx: int, refresh_steps: int, source: str) -> Dict[str, Any]:
    expected_units = [str(x).strip() for x in raw.get("expected_units_next", []) if str(x).strip()]
    evidence = [str(x).strip() for x in raw.get("evidence", []) if str(x).strip()]
    distribution = list(raw.get("strategy_distribution", []))
    belief = OpponentBelief(
        likely_strategy=str(raw.get("likely_strategy", "standard_ground_macro")).strip() or "standard_ground_macro",
        confidence=max(0.0, min(1.0, float(raw.get("confidence", 0.5) or 0.5))),
        threat_window=str(raw.get("threat_window", "mid_game")).strip() or "mid_game",
        expected_units_next=expected_units,
        evidence=evidence,
        recommended_response=str(raw.get("recommended_response", "")).strip(),
        strategy_distribution=distribution,
        generated_at_step=int(step_idx),
        refresh_after_step=int(step_idx) + max(1, int(raw.get("refresh_after_steps", refresh_steps) or refresh_steps)),
        source=source,
    )
    return asdict(belief)


def _materialize_directive(raw: Dict[str, Any], *, step_idx: int, current_phase: str, refresh_steps: int, source: str) -> Dict[str, Any]:
    preferred = [str(x).upper().strip() for x in raw.get("preferred_families", []) if str(x).strip()]
    avoid = [str(x).upper().strip() for x in raw.get("avoid_families", []) if str(x).strip()]
    success_signals = [str(x).strip() for x in raw.get("success_signals", []) if str(x).strip()]
    commit_for_steps = max(4, int(raw.get("commit_for_steps", refresh_steps) or refresh_steps))
    directive = StrategyDirective(
        primary_goal=str(raw.get("primary_goal", "macro_stabilize")).strip() or "macro_stabilize",
        secondary_goal=str(raw.get("secondary_goal", "worker_ramp")).strip() or "worker_ramp",
        phase_anchor=str(raw.get("phase_anchor", current_phase)).strip() or current_phase,
        commit_for_steps=commit_for_steps,
        trigger_condition=str(raw.get("trigger_condition", "")).strip(),
        preferred_families=preferred,
        avoid_families=avoid,
        success_signals=success_signals,
        rationale=str(raw.get("rationale", "")).strip(),
        generated_at_step=int(step_idx),
        refresh_after_step=int(step_idx) + commit_for_steps,
        source=source,
    )
    return asdict(directive)


def heuristic_opponent_belief(
    obs_text: str,
    *,
    context: Optional[Dict[str, Any]] = None,
    history: Optional[Sequence[Dict[str, Any]]] = None,
    step_idx: int = 0,
    refresh_steps: int = 24,
) -> Dict[str, Any]:
    ctx = dict(context or extract_strategy_context(obs_text))
    hostiles = _visible_hostile_lines(obs_text)
    hostile_blob = " | ".join(hostiles).lower()
    enemy_race = _enemy_race(obs_text)
    recent_families = _history_action_families(history)
    under_attack = bool(ctx.get("under_attack_now"))
    enemy_near = bool(ctx.get("enemy_near_base"))
    enemy_visible_total = int(ctx.get("enemy_visible_total", 0) or 0)
    time_seconds = int(ctx.get("time_seconds", 0) or 0)

    if any(token in hostile_blob for token in ["mutalisk", "phoenix", "oracle", "void ray", "banshee", "medivac", "viking", "battlecruiser"]):
        return _materialize_belief(
            {
                "likely_strategy": "air_or_tech_transition",
                "confidence": 0.84,
                "threat_window": "near_term",
                "expected_units_next": ["air harass units", "follow-up tech army"],
                "evidence": hostiles[:4] or ["visible air-tech unit signatures"],
                "recommended_response": "Respect tech pressure, keep army production active, and avoid low-value scouting loops.",
                "strategy_distribution": _make_distribution("air_or_tech_transition", "standard_ground_macro", "hidden_tech_greed"),
                "refresh_after_steps": max(10, refresh_steps // 2),
            },
            step_idx=step_idx,
            refresh_steps=refresh_steps,
            source="heuristic",
        )

    if under_attack or enemy_near or (time_seconds <= 240 and enemy_visible_total >= 4):
        evidence = []
        if under_attack:
            evidence.append("UnderAttackNow=true")
        if enemy_near:
            evidence.append("EnemyNearBase=true")
        if enemy_visible_total:
            evidence.append(f"EnemyVisibleTotal={enemy_visible_total}")
        if hostiles:
            evidence.extend(hostiles[:3])
        return _materialize_belief(
            {
                "likely_strategy": "early_pressure",
                "confidence": 0.81,
                "threat_window": "immediate",
                "expected_units_next": ["more frontline units", "continued pressure"],
                "evidence": evidence,
                "recommended_response": "Favor defense and army production over greed until the local threat is cleared.",
                "strategy_distribution": _make_distribution("early_pressure", "standard_ground_macro", "hidden_tech_greed"),
                "refresh_after_steps": max(8, refresh_steps // 2),
            },
            step_idx=step_idx,
            refresh_steps=refresh_steps,
            source="heuristic",
        )

    if time_seconds <= 240 and enemy_visible_total == 0:
        evidence = ["EnemyVisibleTotal=0", f"enemy_race={enemy_race or 'unknown'}"]
        if "SCOUT" in recent_families:
            evidence.append("recent_scout_completed_without_contact")
        return _materialize_belief(
            {
                "likely_strategy": "hidden_tech_or_economic_opening",
                "confidence": 0.58,
                "threat_window": "mid_game",
                "expected_units_next": ["delayed tech reveal", "greedy economy"],
                "evidence": evidence,
                "recommended_response": "Keep one information window open, but do not overspend on repeated scouting if macro actions are available.",
                "strategy_distribution": _make_distribution("hidden_tech_or_economic_opening", "standard_ground_macro", "early_pressure"),
            },
            step_idx=step_idx,
            refresh_steps=refresh_steps,
            source="heuristic",
        )

    if enemy_visible_total <= 2 and time_seconds >= 240:
        return _materialize_belief(
            {
                "likely_strategy": "greedy_or_expanding",
                "confidence": 0.57,
                "threat_window": "mid_game",
                "expected_units_next": ["economic structures", "later army swell"],
                "evidence": [f"EnemyVisibleTotal={enemy_visible_total}", f"time_seconds={time_seconds}"],
                "recommended_response": "Lean toward production and pressure windows if your army is ready.",
                "strategy_distribution": _make_distribution("greedy_or_expanding", "standard_ground_macro", "hidden_tech_or_economic_opening"),
            },
            step_idx=step_idx,
            refresh_steps=refresh_steps,
            source="heuristic",
        )

    return _materialize_belief(
        {
            "likely_strategy": "standard_ground_macro",
            "confidence": 0.55,
            "threat_window": "mid_game",
            "expected_units_next": ["continued ground production"],
            "evidence": hostiles[:3] or [f"enemy_race={enemy_race or 'unknown'}"],
            "recommended_response": "Keep macro stable while preserving enough army to avoid getting surprised.",
            "strategy_distribution": _make_distribution("standard_ground_macro", "greedy_or_expanding", "air_or_tech_transition"),
        },
        step_idx=step_idx,
        refresh_steps=refresh_steps,
        source="heuristic",
    )


def heuristic_strategy_directive(
    obs_text: str,
    *,
    context: Optional[Dict[str, Any]] = None,
    current_phase: str = "build_order",
    opponent_belief: Optional[Dict[str, Any]] = None,
    history: Optional[Sequence[Dict[str, Any]]] = None,
    step_idx: int = 0,
    refresh_steps: int = 50,
) -> Dict[str, Any]:
    ctx = dict(context or extract_strategy_context(obs_text))
    belief = dict(opponent_belief or {})
    time_seconds = int(ctx.get("time_seconds", 0) or 0)
    workers = int(ctx.get("workers", 0) or 0)
    army_supply = int(ctx.get("army_supply", 0) or 0)
    townhalls = int(ctx.get("townhalls", 0) or 0)
    minerals = int(ctx.get("minerals", 0) or 0)
    under_attack = bool(ctx.get("under_attack_now"))
    enemy_near = bool(ctx.get("enemy_near_base"))
    supply_risk = str(ctx.get("supply_block_risk", "unknown"))
    army_ready = bool(ctx.get("army_ready_to_attack"))
    likely_strategy = str(belief.get("likely_strategy", "standard_ground_macro"))
    recent_families = _history_action_families(history)

    if current_phase == "crisis_defend" or under_attack or enemy_near:
        return _materialize_directive(
            {
                "primary_goal": "hold_defense",
                "secondary_goal": "stabilize_economy",
                "phase_anchor": "crisis_defend",
                "commit_for_steps": 10,
                "trigger_condition": "Enemy pressure near the main base or active attack.",
                "preferred_families": ["DEFEND", "TRAIN"],
                "avoid_families": ["ATTACK", "SCOUT"],
                "success_signals": ["UnderAttackNow=false", "EnemyNearBase=false", "defense_urgency<=medium"],
                "rationale": "Crisis state should prioritize survival and immediate army value over greedy tempo losses.",
            },
            step_idx=step_idx,
            current_phase=current_phase,
            refresh_steps=refresh_steps,
            source="heuristic",
        )

    if supply_risk == "high":
        return _materialize_directive(
            {
                "primary_goal": "stabilize_supply",
                "secondary_goal": "worker_ramp",
                "phase_anchor": current_phase,
                "commit_for_steps": 8,
                "trigger_condition": "Supply block is imminent and must be cleared before tempo collapses.",
                "preferred_families": ["BUILD", "TRAIN"],
                "avoid_families": ["NO_OP"],
                "success_signals": ["SupplyBlockRisk=low", "SupplyLeft>=3"],
                "rationale": "A high supply block risk should temporarily outrank greed and idle macro steps.",
            },
            step_idx=step_idx,
            current_phase=current_phase,
            refresh_steps=refresh_steps,
            source="heuristic",
        )

    if likely_strategy == "early_pressure":
        return _materialize_directive(
            {
                "primary_goal": "safe_macro_army",
                "secondary_goal": "worker_ramp",
                "phase_anchor": current_phase,
                "commit_for_steps": 14,
                "trigger_condition": "Opponent belief points to early pressure or repeated ground threat.",
                "preferred_families": ["TRAIN", "DEFEND"],
                "avoid_families": ["EXPAND", "ATTACK"],
                "success_signals": ["enemy_army_visible<=2", "army_supply>=10"],
                "rationale": "When early pressure is likely, we want army continuity without fully freezing economy.",
            },
            step_idx=step_idx,
            current_phase=current_phase,
            refresh_steps=refresh_steps,
            source="heuristic",
        )

    if workers < 24 and time_seconds <= 300:
        secondary = "info_gathering" if likely_strategy == "hidden_tech_or_economic_opening" else "macro_stabilize"
        return _materialize_directive(
            {
                "primary_goal": "worker_ramp",
                "secondary_goal": secondary,
                "phase_anchor": current_phase,
                "commit_for_steps": 18,
                "trigger_condition": "Worker count is still below a healthy opening threshold.",
                "preferred_families": ["TRAIN", "BUILD"],
                "avoid_families": ["ATTACK"],
                "success_signals": ["Workers>=24", "worker_production_idle=false"],
                "rationale": "Low worker count makes almost every later plan weaker, so the opening should keep economic production active.",
            },
            step_idx=step_idx,
            current_phase=current_phase,
            refresh_steps=refresh_steps,
            source="heuristic",
        )

    if army_ready or (army_supply >= 14 and time_seconds >= 300):
        return _materialize_directive(
            {
                "primary_goal": "timing_attack",
                "secondary_goal": "keep_production_running",
                "phase_anchor": "aggression",
                "commit_for_steps": 16,
                "trigger_condition": "Army is ready to attack or a mid-game pressure window is open.",
                "preferred_families": ["ATTACK", "TRAIN"],
                "avoid_families": ["NO_OP"],
                "success_signals": ["killed_value_units increases", "enemy_visible_total drops", "pressure forces response"],
                "rationale": "Once army readiness and timing are aligned, pressure is worth more than another passive macro cycle.",
            },
            step_idx=step_idx,
            current_phase=current_phase,
            refresh_steps=refresh_steps,
            source="heuristic",
        )

    if minerals >= 500 and townhalls <= 1 and time_seconds >= 240:
        return _materialize_directive(
            {
                "primary_goal": "macro_expansion",
                "secondary_goal": "worker_ramp",
                "phase_anchor": "macro_expand",
                "commit_for_steps": 20,
                "trigger_condition": "Minerals are available and the game is old enough to consider broader macro growth.",
                "preferred_families": ["EXPAND", "TRAIN", "BUILD"],
                "avoid_families": ["NO_OP"],
                "success_signals": ["Townhalls>=2", "worker_count grows without supply stress"],
                "rationale": "A floating mineral bank with only one townhall usually means the next macro milestone should expand economy or production capacity.",
            },
            step_idx=step_idx,
            current_phase=current_phase,
            refresh_steps=refresh_steps,
            source="heuristic",
        )

    if bool(ctx.get("need_more_barracks")) or bool(ctx.get("mineral_float_high")):
        return _materialize_directive(
            {
                "primary_goal": "production_ramp",
                "secondary_goal": "worker_ramp",
                "phase_anchor": current_phase,
                "commit_for_steps": 14,
                "trigger_condition": "Production is lagging behind available economy.",
                "preferred_families": ["BUILD", "TRAIN"],
                "avoid_families": ["NO_OP"],
                "success_signals": ["NeedMoreBarracks=false", "mineral_float_high=false"],
                "rationale": "Production ramp is the cleanest way to convert spare minerals into future pressure.",
            },
            step_idx=step_idx,
            current_phase=current_phase,
            refresh_steps=refresh_steps,
            source="heuristic",
        )

    secondary = "info_gathering" if likely_strategy == "hidden_tech_or_economic_opening" and "SCOUT" not in recent_families[-2:] else "worker_ramp"
    return _materialize_directive(
        {
            "primary_goal": "macro_stabilize",
            "secondary_goal": secondary,
            "phase_anchor": current_phase,
            "commit_for_steps": 16,
            "trigger_condition": "No immediate crisis and no clear attack timing window yet.",
            "preferred_families": ["TRAIN", "BUILD"],
            "avoid_families": ["NO_OP"],
            "success_signals": ["macro keeps scaling", "army_supply improves without supply blocks"],
            "rationale": "In a neutral state we want stable spending and readiness without forcing a low-value jump.",
        },
        step_idx=step_idx,
        current_phase=current_phase,
        refresh_steps=refresh_steps,
        source="heuristic",
    )


def build_opponent_belief_prompt(
    obs_text: str,
    *,
    context: Dict[str, Any],
    history: Optional[Sequence[Dict[str, Any]]],
    current_phase: str,
) -> str:
    hostiles = _visible_hostile_lines(obs_text)
    recent_actions = [str(item.get("action_text", "")) for item in list(history or [])[-5:] if str(item.get("action_text", "")).strip()]
    return f"""
Infer the opponent's most likely strategic intent from partial information.

Return JSON only:
{{
  "likely_strategy": "early_pressure|standard_ground_macro|hidden_tech_or_economic_opening|greedy_or_expanding|air_or_tech_transition",
  "confidence": 0.0,
  "threat_window": "immediate|near_term|mid_game|late_game",
  "expected_units_next": ["..."],
  "evidence": ["..."],
  "recommended_response": "one short sentence",
  "strategy_distribution": [
    {{"strategy": "name", "probability": 0.0}}
  ],
  "refresh_after_steps": 24
}}

Rules:
1. Use only the supplied evidence. Do not invent hidden units without marking them as uncertainty.
2. Prefer uncertainty-aware answers over overconfidence.
3. Think from the visible signals to the opponent plan, not from generic matchup lore alone.

Current phase: {current_phase}
Compact context:
{json.dumps(context, ensure_ascii=False, indent=2)}

Visible hostile lines:
{json.dumps(hostiles, ensure_ascii=False, indent=2)}

Recent own actions:
{json.dumps(recent_actions, ensure_ascii=False, indent=2)}

Observation:
{obs_text}
""".strip()


def infer_opponent_belief(
    client: Any,
    model: str,
    obs_text: str,
    *,
    context: Dict[str, Any],
    history: Optional[Sequence[Dict[str, Any]]],
    current_phase: str,
    step_idx: int,
    refresh_steps: int,
) -> Dict[str, Any]:
    fallback = heuristic_opponent_belief(
        obs_text,
        context=context,
        history=history,
        step_idx=step_idx,
        refresh_steps=refresh_steps,
    )
    if client is None or not model:
        return fallback
    prompt = build_opponent_belief_prompt(
        obs_text,
        context=context,
        history=history,
        current_phase=current_phase,
    )
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": "You infer opponent intent in StarCraft II from partial observations and return strict JSON.",
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0.1,
            max_tokens=900,
        )
        raw = resp.choices[0].message.content or ""
        data = _extract_first_json(raw)
        return _materialize_belief(data, step_idx=step_idx, refresh_steps=refresh_steps, source="model")
    except Exception:
        return fallback


def build_strategy_directive_prompt(
    obs_text: str,
    *,
    context: Dict[str, Any],
    current_phase: str,
    history: Optional[Sequence[Dict[str, Any]]],
    opponent_belief: Dict[str, Any],
    strategy_brief: str,
    previous_directive: Optional[Dict[str, Any]],
    refresh_steps: int,
) -> str:
    recent_actions = [str(item.get("action_text", "")) for item in list(history or [])[-6:] if str(item.get("action_text", "")).strip()]
    return f"""
You are the long-horizon strategy planner for a StarCraft II macro agent.

Return JSON only:
{{
  "primary_goal": "hold_defense|stabilize_supply|worker_ramp|safe_macro_army|timing_attack|macro_expansion|production_ramp|macro_stabilize|info_gathering|keep_production_running",
  "secondary_goal": "same style as above",
  "phase_anchor": "{current_phase}",
  "commit_for_steps": {refresh_steps},
  "trigger_condition": "short phrase",
  "preferred_families": ["TRAIN", "ATTACK"],
  "avoid_families": ["NO_OP"],
  "success_signals": ["..."],
  "rationale": "one short paragraph"
}}

Rules:
1. This is a long-horizon directive, not a one-step action choice.
2. Keep the directive coherent with the current phase and opponent belief.
3. Prefer small adjustments to the previous directive unless the phase or threat has clearly changed.
4. Do not emit low-level execution details.

Current phase: {current_phase}
Compact context:
{json.dumps(context, ensure_ascii=False, indent=2)}

Opponent belief:
{json.dumps(opponent_belief, ensure_ascii=False, indent=2)}

Previous directive:
{json.dumps(previous_directive or {}, ensure_ascii=False, indent=2)}

Recent own actions:
{json.dumps(recent_actions, ensure_ascii=False, indent=2)}

Retrieved strategic memory:
{strategy_brief or "None"}

Observation:
{obs_text}
""".strip()


def infer_strategy_directive(
    client: Any,
    model: str,
    obs_text: str,
    *,
    context: Dict[str, Any],
    current_phase: str,
    history: Optional[Sequence[Dict[str, Any]]],
    opponent_belief: Dict[str, Any],
    strategy_brief: str,
    previous_directive: Optional[Dict[str, Any]],
    step_idx: int,
    refresh_steps: int,
) -> Dict[str, Any]:
    fallback = heuristic_strategy_directive(
        obs_text,
        context=context,
        current_phase=current_phase,
        opponent_belief=opponent_belief,
        history=history,
        step_idx=step_idx,
        refresh_steps=refresh_steps,
    )
    if client is None or not model:
        return fallback
    prompt = build_strategy_directive_prompt(
        obs_text,
        context=context,
        current_phase=current_phase,
        history=history,
        opponent_belief=opponent_belief,
        strategy_brief=strategy_brief,
        previous_directive=previous_directive,
        refresh_steps=refresh_steps,
    )
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": "You output coherent long-horizon StarCraft II strategy directives as strict JSON.",
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0.1,
            max_tokens=1000,
        )
        raw = resp.choices[0].message.content or ""
        data = _extract_first_json(raw)
        return _materialize_directive(
            data,
            step_idx=step_idx,
            current_phase=current_phase,
            refresh_steps=refresh_steps,
            source="model",
        )
    except Exception:
        return fallback


def render_strategy_directive(directive: Optional[Dict[str, Any]]) -> str:
    if not directive:
        return "No active strategy directive."
    return "\n".join(
        [
            f"PrimaryGoal: {directive.get('primary_goal', '')}",
            f"SecondaryGoal: {directive.get('secondary_goal', '')}",
            f"PhaseAnchor: {directive.get('phase_anchor', '')}",
            f"CommitForSteps: {directive.get('commit_for_steps', 0)}",
            f"RefreshAfterStep: {directive.get('refresh_after_step', 0)}",
            f"PreferredFamilies: {', '.join(directive.get('preferred_families', [])) or 'None'}",
            f"AvoidFamilies: {', '.join(directive.get('avoid_families', [])) or 'None'}",
            f"TriggerCondition: {directive.get('trigger_condition', '')}",
            f"Rationale: {directive.get('rationale', '')}",
        ]
    )


def render_opponent_belief(belief: Optional[Dict[str, Any]]) -> str:
    if not belief:
        return "No active opponent belief."
    dist = belief.get("strategy_distribution", [])
    distribution_text = ", ".join(
        f"{item.get('strategy', '')}:{float(item.get('probability', 0.0)):.2f}"
        for item in dist
        if isinstance(item, dict)
    )
    return "\n".join(
        [
            f"LikelyStrategy: {belief.get('likely_strategy', '')}",
            f"Confidence: {float(belief.get('confidence', 0.0)):.2f}",
            f"ThreatWindow: {belief.get('threat_window', '')}",
            f"ExpectedUnitsNext: {', '.join(belief.get('expected_units_next', [])) or 'None'}",
            f"RecommendedResponse: {belief.get('recommended_response', '')}",
            f"Evidence: {', '.join(belief.get('evidence', [])) or 'None'}",
            f"Distribution: {distribution_text or 'None'}",
        ]
    )


def _directive_action_bonus(
    action_text: str,
    directive: Optional[Dict[str, Any]],
    context: Dict[str, Any],
) -> Dict[str, Any]:
    if not directive:
        return {"bonus": 0.0, "reasons": []}
    action = normalize_action_text(action_text)
    low = action.lower()
    family = infer_action_family(action)
    goal = str(directive.get("primary_goal", "macro_stabilize"))
    preferred = set(str(x).upper() for x in directive.get("preferred_families", []))
    avoid = set(str(x).upper() for x in directive.get("avoid_families", []))
    reasons: List[str] = []
    bonus = 0.0

    if family in preferred:
        bonus += 1.4
        reasons.append(f"directive_prefers:{family}")
    if family in avoid:
        bonus -= 1.6
        reasons.append(f"directive_avoids:{family}")

    if goal == "hold_defense":
        goal_weights = {"DEFEND": 6.0, "TRAIN": 3.0, "BUILD": -2.0, "SCOUT": -4.0, "ATTACK": -5.0, "NO_OP": -6.0}
        bonus += goal_weights.get(family, 0.0)
        reasons.append("directive_goal:hold_defense")
        if family == "TRAIN" and "marine" in low:
            bonus += 1.5
            reasons.append("directive_hold_defense_prefers_marines")
    elif goal == "stabilize_supply":
        if family == "BUILD" and "supply depot" in low:
            bonus += 6.5
            reasons.append("directive_stabilize_supply_prefers_supply_depot")
        elif family == "BUILD":
            bonus += 1.5
            reasons.append("directive_stabilize_supply_prefers_build")
        elif family == "ATTACK":
            bonus -= 2.5
            reasons.append("directive_stabilize_supply_avoid_attack")
    elif goal == "worker_ramp":
        if family == "TRAIN" and "scv" in low:
            bonus += 5.5
            reasons.append("directive_worker_ramp_prefers_scv")
        elif family == "TRAIN":
            bonus += 1.0
            reasons.append("directive_worker_ramp_prefers_train")
        elif family == "ATTACK":
            bonus -= 3.5
            reasons.append("directive_worker_ramp_avoid_attack")
    elif goal == "safe_macro_army":
        goal_weights = {"TRAIN": 4.0, "DEFEND": 3.0, "BUILD": 0.8, "ATTACK": -2.0, "SCOUT": -1.0}
        bonus += goal_weights.get(family, 0.0)
        reasons.append("directive_goal:safe_macro_army")
        if family == "TRAIN" and "marine" in low:
            bonus += 1.5
            reasons.append("directive_safe_macro_army_prefers_marines")
    elif goal == "timing_attack":
        goal_weights = {"ATTACK": 6.0, "TRAIN": 2.2, "SCOUT": 0.8, "NO_OP": -5.0}
        bonus += goal_weights.get(family, 0.0)
        reasons.append("directive_goal:timing_attack")
        if family == "ATTACK" and bool(context.get("army_ready_to_attack")):
            bonus += 2.0
            reasons.append("directive_timing_attack_army_ready")
    elif goal == "macro_expansion":
        goal_weights = {"EXPAND": 6.0, "TRAIN": 2.5, "BUILD": 1.5, "ATTACK": -2.0, "NO_OP": -3.0}
        bonus += goal_weights.get(family, 0.0)
        reasons.append("directive_goal:macro_expansion")
    elif goal == "production_ramp":
        goal_weights = {"BUILD": 4.5, "TRAIN": 2.0, "NO_OP": -3.0}
        bonus += goal_weights.get(family, 0.0)
        reasons.append("directive_goal:production_ramp")
        if family == "BUILD" and "barracks" in low:
            bonus += 1.5
            reasons.append("directive_production_ramp_prefers_barracks")
    elif goal == "info_gathering":
        goal_weights = {"SCOUT": 4.0, "TRAIN": 1.0, "NO_OP": -3.0}
        bonus += goal_weights.get(family, 0.0)
        reasons.append("directive_goal:info_gathering")
    else:
        goal_weights = {"TRAIN": 2.0, "BUILD": 1.0, "NO_OP": -3.0}
        bonus += goal_weights.get(family, 0.0)
        reasons.append("directive_goal:macro_stabilize")

    return {"bonus": bonus, "reasons": reasons}


def _opponent_action_bonus(
    action_text: str,
    opponent_belief: Optional[Dict[str, Any]],
    context: Dict[str, Any],
) -> Dict[str, Any]:
    if not opponent_belief:
        return {"bonus": 0.0, "reasons": []}
    action = normalize_action_text(action_text)
    low = action.lower()
    family = infer_action_family(action)
    likely = str(opponent_belief.get("likely_strategy", "standard_ground_macro"))
    reasons: List[str] = []
    bonus = 0.0

    if likely == "early_pressure":
        weights = {"DEFEND": 4.5, "TRAIN": 3.0, "BUILD": -2.5, "EXPAND": -4.5, "ATTACK": -3.5, "SCOUT": -2.0}
        bonus += weights.get(family, 0.0)
        reasons.append("opponent_model:early_pressure")
        if family == "TRAIN" and "marine" in low:
            bonus += 1.0
            reasons.append("opponent_model_early_pressure_prefers_marines")
    elif likely == "greedy_or_expanding":
        weights = {"ATTACK": 3.5, "TRAIN": 1.5, "SCOUT": 1.0, "NO_OP": -2.0}
        bonus += weights.get(family, 0.0)
        reasons.append("opponent_model:greedy_or_expanding")
    elif likely == "air_or_tech_transition":
        weights = {"TRAIN": 2.0, "SCOUT": 1.5, "NO_OP": -2.5, "ATTACK": -1.0}
        bonus += weights.get(family, 0.0)
        reasons.append("opponent_model:air_or_tech_transition")
    elif likely == "hidden_tech_or_economic_opening":
        weights = {"SCOUT": 2.5, "TRAIN": 1.0, "NO_OP": -2.0}
        bonus += weights.get(family, 0.0)
        reasons.append("opponent_model:hidden_tech_or_economic_opening")
        if int(context.get("enemy_visible_total", 0) or 0) > 0 and family == "SCOUT":
            bonus -= 2.0
            reasons.append("opponent_model_hidden_tech_reduce_scout_after_contact")
    else:
        weights = {"TRAIN": 1.0, "BUILD": 0.5, "NO_OP": -1.5}
        bonus += weights.get(family, 0.0)
        reasons.append("opponent_model:standard_ground_macro")

    return {"bonus": bonus, "reasons": reasons}


def score_action_hierarchy(
    action_text: str,
    *,
    directive: Optional[Dict[str, Any]],
    opponent_belief: Optional[Dict[str, Any]],
    context: Dict[str, Any],
) -> Dict[str, Any]:
    directive_bonus = _directive_action_bonus(action_text, directive, context)
    opponent_bonus = _opponent_action_bonus(action_text, opponent_belief, context)
    total_bonus = float(directive_bonus["bonus"]) + float(opponent_bonus["bonus"])
    return {
        "directive_bonus": float(directive_bonus["bonus"]),
        "opponent_bonus": float(opponent_bonus["bonus"]),
        "hierarchy_bonus": total_bonus,
        "hierarchy_reasons": list(directive_bonus["reasons"]) + list(opponent_bonus["reasons"]),
    }


def apply_hierarchy_rerank(
    rows: Sequence[Dict[str, Any]],
    *,
    directive: Optional[Dict[str, Any]],
    opponent_belief: Optional[Dict[str, Any]],
    context: Dict[str, Any],
    action_key: str = "action_text",
    score_key: str = "composite_score",
) -> List[Dict[str, Any]]:
    ranked: List[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        score = float(item.get(score_key, item.get("score", 0.0)))
        hierarchy = score_action_hierarchy(
            str(item.get(action_key, "")),
            directive=directive,
            opponent_belief=opponent_belief,
            context=context,
        )
        item["directive_bonus"] = hierarchy["directive_bonus"]
        item["opponent_bonus"] = hierarchy["opponent_bonus"]
        item["hierarchy_bonus"] = hierarchy["hierarchy_bonus"]
        item["hierarchy_reasons"] = hierarchy["hierarchy_reasons"]
        item["composite_score"] = score + float(hierarchy["hierarchy_bonus"])
        ranked.append(item)
    ranked.sort(key=lambda item: float(item.get("composite_score", 0.0)), reverse=True)
    return ranked


def summarize_trace_metrics(trace: Sequence[Dict[str, Any]], final_status: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    action_texts: List[str] = []
    phases: List[str] = []
    blocked_reasons: List[str] = []
    for step in trace:
        if isinstance(step.get("chosen_action"), dict):
            action_text = str(step["chosen_action"].get("action_text", "")).strip()
        elif isinstance(step.get("decision"), dict):
            action_text = str(step["decision"].get("action_text", "")).strip()
        else:
            action_text = ""
        if action_text:
            action_texts.append(action_text)
        gate = dict(step.get("controller_gate") or {})
        phase = str(gate.get("phase", "")).strip()
        if phase:
            phases.append(phase)
        for item in gate.get("blocked_actions", []):
            if not isinstance(item, dict):
                continue
            blocked_reasons.extend(str(reason) for reason in item.get("reasons", []) if str(reason).strip())

    families = [infer_action_family(action) for action in action_texts]
    repeated = 0
    total = 0
    for idx in range(2, len(families)):
        total += 1
        if len(set(families[idx - 2: idx + 1])) == 1:
            repeated += 1
    family_counts: Dict[str, int] = {}
    for family in families:
        family_counts[family] = family_counts.get(family, 0) + 1
    phase_counts: Dict[str, int] = {}
    for phase in phases:
        phase_counts[phase] = phase_counts.get(phase, 0) + 1
    blocked_reason_counts: Dict[str, int] = {}
    for reason in blocked_reasons:
        blocked_reason_counts[reason] = blocked_reason_counts.get(reason, 0) + 1

    score_flat = dict((final_status or {}).get("env_score_flat") or {})
    collected = float(score_flat.get("collected_minerals", 0.0) or 0.0)
    spent = float(score_flat.get("spent_minerals", 0.0) or 0.0)
    spend_efficiency = (spent / collected) if collected > 0 else 0.0

    return {
        "steps": len(trace),
        "action_texts": action_texts,
        "family_counts": family_counts,
        "phase_counts": phase_counts,
        "blocked_reason_counts": blocked_reason_counts,
        "repeated_action_rate_window3": (repeated / total) if total > 0 else 0.0,
        "scout_count": family_counts.get("SCOUT", 0),
        "no_op_count": family_counts.get("NO_OP", 0),
        "attack_count": family_counts.get("ATTACK", 0),
        "build_count": family_counts.get("BUILD", 0),
        "train_count": family_counts.get("TRAIN", 0),
        "spend_efficiency": spend_efficiency,
        "score": score_flat.get("score"),
        "collected_minerals": collected,
        "spent_minerals": spent,
    }


def _lesson_doc(
    *,
    title: str,
    content: str,
    tags: Sequence[str],
    trigger: str,
    boost_families: Sequence[str],
    penalize_families: Sequence[str],
    boost: float,
    penalty: float,
    phase: str = "",
    opponent_hint: str = "",
) -> Dict[str, Any]:
    key = hashlib.sha1(f"{title}\n{content}\n{trigger}".encode("utf-8")).hexdigest()[:12]
    metadata: Dict[str, Any] = {
        "trigger": trigger,
        "boost_families": [str(x).upper() for x in boost_families],
        "penalize_families": [str(x).upper() for x in penalize_families],
        "boost": float(boost),
        "penalty": float(penalty),
    }
    if phase:
        metadata["phase"] = phase
    if opponent_hint:
        metadata["opponent_hint"] = opponent_hint
    return {
        "id": f"reflection_{key}",
        "category": "reflection",
        "title": title,
        "content": content,
        "tags": list(tags),
        "metadata": metadata,
    }


def heuristic_reflection(
    trace: Sequence[Dict[str, Any]],
    *,
    final_status: Optional[Dict[str, Any]] = None,
    strategy_history: Optional[Sequence[Dict[str, Any]]] = None,
    opponent_history: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    metrics = summarize_trace_metrics(trace, final_status=final_status)
    lessons: List[Dict[str, Any]] = []
    last_directive = dict(strategy_history[-1]) if strategy_history else {}
    last_belief = dict(opponent_history[-1]) if opponent_history else {}
    phase_hint = str(last_directive.get("phase_anchor", ""))
    opponent_hint = str(last_belief.get("likely_strategy", ""))

    if metrics["scout_count"] >= 2 or any(reason.startswith("cooldown_active:SCOUT") for reason in metrics["blocked_reason_counts"]):
        lessons.append(
            _lesson_doc(
                title="Do Not Re-Scout the Same Calm State",
                content="After the first useful scouting pass, convert later calm macro cycles into production or pressure instead of sending redundant scouts into already-known territory.",
                tags=["reflection", "scout", "tempo"],
                trigger="Repeated SCOUT actions or SCOUT cooldown blocks appear in the trace.",
                boost_families=["TRAIN", "ATTACK"],
                penalize_families=["SCOUT"],
                boost=2.8,
                penalty=3.2,
                phase=phase_hint,
                opponent_hint=opponent_hint,
            )
        )

    if metrics["no_op_count"] > 0:
        lessons.append(
            _lesson_doc(
                title="Prefer Productive Macro Over No-Op",
                content="If a legal economic or military action exists, a no-op usually gives away tempo. Favor spending, training, or phase-aligned pressure over idle macro steps.",
                tags=["reflection", "no_op", "tempo"],
                trigger="NO_OP actions appeared while other legal actions were available.",
                boost_families=["TRAIN", "BUILD", "ATTACK"],
                penalize_families=["NO_OP"],
                boost=2.4,
                penalty=4.0,
                phase=phase_hint,
                opponent_hint=opponent_hint,
            )
        )

    if metrics["build_count"] >= max(3, metrics["steps"] // 3) and metrics["attack_count"] == 0 and metrics["steps"] >= 8:
        lessons.append(
            _lesson_doc(
                title="Convert Stable Macro Into Pressure",
                content="When the economy is stable and the trace is dominated by passive build cycles, force a transition into army production or pressure before the agent drifts into an all-macro loop.",
                tags=["reflection", "build_loop", "pressure"],
                trigger="High BUILD share with zero ATTACK actions in a sufficiently long trace.",
                boost_families=["ATTACK", "TRAIN"],
                penalize_families=["BUILD"],
                boost=3.2,
                penalty=2.2,
                phase=phase_hint,
                opponent_hint=opponent_hint,
            )
        )

    if float(metrics["spend_efficiency"]) < 0.28 and float(metrics["collected_minerals"]) >= 1000.0:
        lessons.append(
            _lesson_doc(
                title="Spend the Bank Before It Stalls Tempo",
                content="A low mineral spend ratio means macro intent is not converting into board value. Bias the policy toward production and phase-aligned spending when the bank grows faster than unit value.",
                tags=["reflection", "economy", "spending"],
                trigger="Spend efficiency stays low despite continued mineral collection.",
                boost_families=["TRAIN", "BUILD"],
                penalize_families=["NO_OP", "SCOUT"],
                boost=2.5,
                penalty=1.8,
                phase=phase_hint,
                opponent_hint=opponent_hint,
            )
        )

    if str(last_directive.get("primary_goal", "")) == "timing_attack" and metrics["attack_count"] == 0:
        lessons.append(
            _lesson_doc(
                title="Honor Open Attack Timings",
                content="When the strategy directive says timing_attack and the threat map is calm, do not let the controller drift forever into passive macro. Commit pressure before the timing window closes.",
                tags=["reflection", "timing_attack", "directive"],
                trigger="timing_attack directive was active but the trace produced no ATTACK actions.",
                boost_families=["ATTACK"],
                penalize_families=["NO_OP", "BUILD"],
                boost=3.8,
                penalty=2.0,
                phase=phase_hint,
                opponent_hint=opponent_hint,
            )
        )

    summary_bits = [
        f"steps={metrics['steps']}",
        f"repeated_action_rate_window3={metrics['repeated_action_rate_window3']:.3f}",
        f"scout_count={metrics['scout_count']}",
        f"build_count={metrics['build_count']}",
        f"attack_count={metrics['attack_count']}",
        f"spend_efficiency={metrics['spend_efficiency']:.3f}",
    ]
    return {
        "summary": " | ".join(summary_bits),
        "metrics": metrics,
        "lessons": lessons,
        "source": "heuristic",
    }


def build_reflection_prompt(
    trace: Sequence[Dict[str, Any]],
    *,
    final_status: Optional[Dict[str, Any]],
    metrics: Dict[str, Any],
    strategy_history: Optional[Sequence[Dict[str, Any]]],
    opponent_history: Optional[Sequence[Dict[str, Any]]],
    max_lessons: int,
) -> str:
    trimmed_trace = list(trace)[-12:]
    compact_trace: List[Dict[str, Any]] = []
    for step in trimmed_trace:
        chosen = dict(step.get("chosen_action") or step.get("decision") or {})
        gate = dict(step.get("controller_gate") or {})
        compact_trace.append(
            {
                "step_idx": step.get("step_idx"),
                "action_text": chosen.get("action_text", ""),
                "action_type": chosen.get("action_type", ""),
                "reason": chosen.get("reason", "") or chosen.get("why", ""),
                "phase": gate.get("phase", ""),
                "blocked_actions": gate.get("blocked_actions", []),
            }
        )

    return f"""
You are a StarCraft II post-game critic.

Write a short reflection and produce at most {max_lessons} reusable strategic lessons.

Return JSON only:
{{
  "summary": "one short paragraph",
  "lessons": [
    {{
      "title": "short title",
      "content": "2-3 sentence lesson",
      "tags": ["reflection", "macro"],
      "metadata": {{
        "trigger": "when this lesson matters",
        "boost_families": ["TRAIN"],
        "penalize_families": ["SCOUT"],
        "boost": 2.5,
        "penalty": 2.0,
        "phase": "optional phase hint",
        "opponent_hint": "optional opponent hint"
      }}
    }}
  ]
}}

Rules:
1. Focus on reusable lessons, not storytelling.
2. Only emit lessons that can safely enter a retrieval memory.
3. Prefer lessons about repetition, phase coherence, pressure windows, and spending discipline.

Metrics:
{json.dumps(metrics, ensure_ascii=False, indent=2)}

Recent trace:
{json.dumps(compact_trace, ensure_ascii=False, indent=2)}

Strategy history:
{json.dumps(list(strategy_history or [])[-4:], ensure_ascii=False, indent=2)}

Opponent belief history:
{json.dumps(list(opponent_history or [])[-4:], ensure_ascii=False, indent=2)}

Final status:
{json.dumps(final_status or {}, ensure_ascii=False, indent=2)}
""".strip()


def _normalize_lm_lessons(items: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    docs: List[Dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title", "")).strip()
        content = str(item.get("content", "")).strip()
        if not title or not content:
            continue
        metadata = dict(item.get("metadata") or {})
        docs.append(
            _lesson_doc(
                title=title,
                content=content,
                tags=[str(x).strip() for x in item.get("tags", []) if str(x).strip()] or ["reflection"],
                trigger=str(metadata.get("trigger", "")).strip() or "Post-game reflection lesson.",
                boost_families=[str(x).upper() for x in metadata.get("boost_families", [])],
                penalize_families=[str(x).upper() for x in metadata.get("penalize_families", [])],
                boost=float(metadata.get("boost", 2.0) or 2.0),
                penalty=float(metadata.get("penalty", 2.0) or 2.0),
                phase=str(metadata.get("phase", "")).strip(),
                opponent_hint=str(metadata.get("opponent_hint", "")).strip(),
            )
        )
    return docs


def generate_episode_reflection(
    client: Any,
    model: str,
    trace: Sequence[Dict[str, Any]],
    *,
    final_status: Optional[Dict[str, Any]] = None,
    strategy_history: Optional[Sequence[Dict[str, Any]]] = None,
    opponent_history: Optional[Sequence[Dict[str, Any]]] = None,
    max_lessons: int = 4,
) -> Dict[str, Any]:
    heuristic = heuristic_reflection(
        trace,
        final_status=final_status,
        strategy_history=strategy_history,
        opponent_history=opponent_history,
    )
    if client is None or not model or not trace:
        return heuristic

    prompt = build_reflection_prompt(
        trace,
        final_status=final_status,
        metrics=heuristic["metrics"],
        strategy_history=strategy_history,
        opponent_history=opponent_history,
        max_lessons=max_lessons,
    )
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": "You critique StarCraft II traces and emit reusable reflection lessons as strict JSON.",
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0.1,
            max_tokens=1400,
        )
        raw = resp.choices[0].message.content or ""
        data = _extract_first_json(raw)
        lm_lessons = _normalize_lm_lessons(data.get("lessons", []))
        merged: List[Dict[str, Any]] = []
        seen_ids: set[str] = set()
        for lesson in list(heuristic["lessons"]) + lm_lessons:
            lesson_id = str(lesson.get("id", "")).strip()
            if not lesson_id or lesson_id in seen_ids:
                continue
            merged.append(lesson)
            seen_ids.add(lesson_id)
        return {
            "summary": str(data.get("summary", "")).strip() or heuristic["summary"],
            "metrics": heuristic["metrics"],
            "lessons": merged[:max_lessons],
            "source": "heuristic+model",
        }
    except Exception:
        return heuristic
