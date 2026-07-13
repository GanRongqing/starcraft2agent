#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Multi-turn SC2 agent runner:
- Policy model: Bailian / DashScope OpenAI-compatible API
- World model: locally deployed StarWM via vLLM OpenAI-compatible API
- Environment interaction: obs/legal-actions/apply HTTP endpoints or local files

python serve_burny_adapter.py \
  --map AbyssalReefLE \
  --host 0.0.0.0 \
  --port 9000 \
  --bot-race terran \
  --enemy-race zerg \
  --enemy-difficulty easy


Example:
  export DASHSCOPE_API_KEY="sk-7f8cf216c7c54f75b366873cdbd985d6"
  export POLICY_BASE_URL="https://dashscope.aliyuncs.com/compatible-mode/v1"
  export POLICY_MODEL="qwen-plus-2025-12-01"

  vllm serve ./starwm \
    --served-model-name starwm \
    --host 0.0.0.0 \
    --port 8000 \
    --api-key EMPTY

  export DASHSCOPE_API_KEY="sk-7f8cf216c7c54f75b366873cdbd985d6"
export POLICY_BASE_URL="https://dashscope.aliyuncs.com/compatible-mode/v1"
export POLICY_MODEL="qwen-plus-2025-12-01"

python run_agent_multiturn_bailian.py \
  --obs-url http://127.0.0.1:9000/obs \
  --legal-actions-url http://127.0.0.1:9000/legal_actions \
  --apply-url http://127.0.0.1:9000/apply \
  --topk 1 \
  --max-steps 100 \
  --history-window 2 \
  --save-trace-json trace.json \
  --starwm-model starwm \
  --starwm-api-key EMPTY \
  --starwm-base http://127.0.0.1:8000

python plot_burny_score.py plot \
  --csv score_trace.csv \
  --fields score collected_minerals spent_minerals total_value_units \
  --x-axis iteration \
  --out-png score_plot.png
"""

import argparse
import json
import os
import re
import sys
import time
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests
try:
    from openai import OpenAI
except Exception:  # pragma: no cover - optional runtime dependency
    OpenAI = None  # type: ignore[assignment]

from sc2_controller import (
    build_controller_summary,
    filter_legal_actions,
    make_controller_state,
    register_dispatched_action,
)
from sc2_hierarchy import (
    apply_hierarchy_rerank,
    generate_episode_reflection,
    infer_opponent_belief,
    infer_strategy_directive,
    render_opponent_belief,
    render_strategy_directive,
)
from sc2_state_workspace import StateWorkspace
from sc2_strategy import (
    append_reflection_lessons,
    extract_strategy_context,
    build_prompt_strategy_brief,
    rerank_scored_actions,
    retrieve_strategy_docs,
)


@dataclass
class CandidateAction:
    action_type: str
    action_text: str
    target: str = ""
    priority: int = 0
    reason: str = ""


DEFAULT_RUNTIME_SKILLS = [
    "skill_get_observation",
    "skill_get_legal_actions",
    "skill_get_resource_snapshot",
    "skill_get_derived_signals",
    "skill_get_recent_events",
    "skill_get_strategy_retrieval",
    "skill_validate_action",
    "skill_rank_candidates",
]

ORCHESTRATION_SKILL_CATALOG: List[Dict[str, Any]] = [
    {
        "name": "opening_worker_ramp",
        "owner": "model+controller",
        "purpose": "Stabilize early economy until military setup should start.",
        "typical_when": "early game, low threat, no active attack plan",
    },
    {
        "name": "build_marine_army",
        "owner": "controller",
        "purpose": "Fill barracks count and keep marine production running.",
        "typical_when": "attack plan active, build_army stage",
    },
    {
        "name": "rally_forward",
        "owner": "controller",
        "purpose": "Move the standing army toward the staging point before a commit.",
        "typical_when": "attack plan active, enough marines to leave base",
    },
    {
        "name": "commit_attack",
        "owner": "controller",
        "purpose": "Issue the forward attack command toward the enemy start location.",
        "typical_when": "attack plan active, rally complete or timing override reached",
    },
    {
        "name": "sustain_pressure",
        "owner": "controller",
        "purpose": "Keep reinforcing the front and avoid falling back into passive macro.",
        "typical_when": "attack plan active, attack or sustain_wait stage",
    },
    {
        "name": "retreat_and_rebuild",
        "owner": "controller",
        "purpose": "Recover after a bad fight and rebuild before another push.",
        "typical_when": "attack plan active, force too small to continue",
    },
    {
        "name": "crisis_defense",
        "owner": "controller",
        "purpose": "Protect the base when enemy units are already near home.",
        "typical_when": "under_attack_now or enemy_near_base",
    },
    {
        "name": "resume_macro",
        "owner": "model+controller",
        "purpose": "Return to worker/production upkeep when no tactical lock is active.",
        "typical_when": "no crisis, no active push, economy can grow",
    },
]


def die(msg: str) -> None:
    print(f"[FATAL] {msg}", file=sys.stderr)
    sys.exit(1)


def normalize_base(base: str) -> str:
    base = base.rstrip("/")
    if base.endswith("/v1"):
        return base[:-3]
    return base


def extract_first_json(text: str) -> Dict[str, Any]:
    text = text.strip()
    fence = re.search(r"```json\s*(\{.*?\})\s*```", text, re.S)
    if fence:
        return json.loads(fence.group(1))
    start = text.find("{")
    if start == -1:
        raise ValueError(f"No JSON object found in response:\n{text[:1200]}")
    depth = 0
    esc = False
    in_str = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if esc:
            esc = False
            continue
        if ch == "\\":
            esc = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if in_str:
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start:idx + 1])
                except json.JSONDecodeError:
                    start = text.find("{", idx + 1)
                    if start == -1:
                        break
                    depth = 0
                    continue
    raise ValueError(f"No complete JSON object found in response:\n{text[:1200]}")


def section_text(obs_text: str, name: str) -> str:
    pattern = re.compile(rf"\[{re.escape(name)}\]\s*(.*?)(?=\n\[[^\n]+\]|\Z)", re.S)
    m = pattern.search(obs_text)
    return m.group(1).strip() if m else ""


def parse_info(obs_text: str) -> Dict[str, Any]:
    info = {
        "time_seconds": 0,
        "race": "Terran",
        "enemy_race": "",
        "map_name": "",
        "minerals": 0,
        "gas": 0,
        "minerals_rate": 0,
        "gas_rate": 0,
        "supply_used": 0,
        "supply_cap": 0,
        "army_count": 0,
        "workers_count": 0,
        "alerts": [],
        "upgrades": [],
    }

    info_block = section_text(obs_text, "Info")
    for line in info_block.splitlines():
        line = line.strip()
        if not line:
            continue

        if "Time:" in line:
            tm = re.search(r"Time:\s*(\d+):(\d+)", line)
            if tm:
                info["time_seconds"] = int(tm.group(1)) * 60 + int(tm.group(2))
            for part in [p.strip() for p in line.split("|")]:
                if part.startswith("Race:"):
                    info["race"] = part.split(":", 1)[1].strip()
                elif part.startswith("Enemy Race:"):
                    info["enemy_race"] = part.split(":", 1)[1].strip()
                elif part.startswith("Map:"):
                    info["map_name"] = part.split(":", 1)[1].strip()

        elif line.startswith("Minerals:"):
            mm = re.search(r"Minerals:\s*(\d+)", line)
            gm = re.search(r"Gas:\s*(\d+)", line)
            mrate = re.search(r"Minerals:\s*\d+\s*\(\+(\d+)/min\)", line)
            grate = re.search(r"Gas:\s*\d+\s*\(\+(\d+)/min\)", line)
            if mm:
                info["minerals"] = int(mm.group(1))
            if gm:
                info["gas"] = int(gm.group(1))
            if mrate:
                info["minerals_rate"] = int(mrate.group(1))
            if grate:
                info["gas_rate"] = int(grate.group(1))

        elif line.startswith("Supply:"):
            sm = re.search(r"Supply:\s*(\d+)/(\d+)", line)
            aw = re.search(r"\(Army:\s*(\d+),\s*Workers:\s*(\d+)\)", line)
            if sm:
                info["supply_used"] = int(sm.group(1))
                info["supply_cap"] = int(sm.group(2))
            if aw:
                info["army_count"] = int(aw.group(1))
                info["workers_count"] = int(aw.group(2))

        elif line.startswith("Alerts:"):
            raw = line.split(":", 1)[1].strip()
            info["alerts"] = [] if raw == "None" else [x.strip() for x in raw.split(",") if x.strip()]

        elif line.startswith("Upgrades:"):
            raw = line.split(":", 1)[1].strip()
            info["upgrades"] = [] if raw == "None" else [x.strip() for x in raw.split(",") if x.strip()]

    return info


def count_dash_lines(block: str) -> int:
    return sum(1 for x in block.splitlines() if x.strip().startswith("-"))


def _map_attack_stage_to_skill(stage: str) -> str:
    mapping = {
        "build_army": "build_marine_army",
        "rally_forward": "rally_forward",
        "commit_attack": "commit_attack",
        "sustain": "sustain_pressure",
        "sustain_wait": "sustain_pressure",
        "retreat_rebuild": "retreat_and_rebuild",
    }
    return mapping.get(stage, "build_marine_army")


def derive_orchestration_view(
    *,
    controller_summary: Dict[str, Any],
    context: Dict[str, Any],
    legal_actions: List[str],
    strategy_directive: Optional[Dict[str, Any]],
    opponent_belief: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    phase = str(controller_summary.get("phase", "") or "")
    tactical_lock = dict(controller_summary.get("tactical_lock") or {})
    blocked_actions = list(controller_summary.get("blocked_actions") or [])
    blocked_action_texts = [
        str(item.get("action_text", "")).strip()
        for item in blocked_actions
        if str(item.get("action_text", "")).strip()
    ]
    blocked_skill_reasons: List[str] = []
    available_skills: List[str] = []
    recommended_next_skills: List[str] = []
    active_skill = ""
    active_stage = ""

    if tactical_lock.get("locked_skill") == "attack_push":
        active_stage = str(tactical_lock.get("stage", "") or "")
        active_skill = _map_attack_stage_to_skill(active_stage)
    elif bool(context.get("under_attack_now")) or bool(context.get("enemy_near_base")):
        active_skill = "crisis_defense"
    else:
        active_skill = "resume_macro"

    if bool(context.get("under_attack_now")) or bool(context.get("enemy_near_base")):
        available_skills.append("crisis_defense")
        recommended_next_skills.append("crisis_defense")
        blocked_skill_reasons.append("attack-family skills are temporarily subordinate to crisis defense.")
    else:
        available_skills.extend(["resume_macro", "opening_worker_ramp"])
        if bool(context.get("need_more_barracks")) or int(context.get("barracks_total", 0) or 0) >= 1:
            available_skills.append("build_marine_army")
        if any("rally" in action.lower() for action in legal_actions):
            available_skills.append("rally_forward")
        if any("attack the enemy start location" in action.lower() for action in legal_actions):
            available_skills.append("commit_attack")
        if tactical_lock.get("locked_skill") == "attack_push":
            available_skills.extend(["sustain_pressure", "retreat_and_rebuild"])

    if active_skill == "build_marine_army":
        recommended_next_skills.extend(["build_marine_army", "rally_forward"])
    elif active_skill == "rally_forward":
        recommended_next_skills.extend(["rally_forward", "commit_attack"])
    elif active_skill == "commit_attack":
        recommended_next_skills.extend(["commit_attack", "sustain_pressure"])
    elif active_skill == "sustain_pressure":
        recommended_next_skills.extend(["sustain_pressure", "retreat_and_rebuild"])
    elif active_skill == "retreat_and_rebuild":
        recommended_next_skills.extend(["retreat_and_rebuild", "rally_forward"])
    elif active_skill == "crisis_defense":
        recommended_next_skills.append("crisis_defense")
    else:
        if phase in {"build_order", "macro_expand"}:
            recommended_next_skills.extend(["opening_worker_ramp", "build_marine_army"])
        elif phase == "aggression":
            recommended_next_skills.extend(["rally_forward", "commit_attack"])
        else:
            recommended_next_skills.append("resume_macro")

    available_skills = [skill for skill in dict.fromkeys(available_skills) if skill]
    recommended_next_skills = [
        skill for skill in dict.fromkeys(recommended_next_skills)
        if skill and skill in available_skills
    ]

    blocked_skills: List[Dict[str, Any]] = []
    if tactical_lock.get("locked_skill") == "attack_push":
        blocked_skills.extend(
            [
                {"name": "opening_worker_ramp", "reason": "attack_push lock active"},
                {"name": "resume_macro", "reason": "attack_push lock active"},
            ]
        )
    if bool(context.get("under_attack_now")) or bool(context.get("enemy_near_base")):
        for name in ["rally_forward", "commit_attack", "sustain_pressure"]:
            blocked_skills.append({"name": name, "reason": "base under pressure"})

    skill_selection_rules = [
        "If active_skill is controller-owned and still valid, prefer continuing it rather than switching.",
        "If crisis_defense is recommended, do not choose an aggression skill unless the base is safe again.",
        "If attack_push lock is active, treat worker growth as blocked unless supply maintenance is necessary.",
        "If commit_attack is available and recommended, prefer it over generic macro actions.",
    ]

    return {
        "active_skill": active_skill,
        "active_stage": active_stage,
        "available_skills": available_skills,
        "blocked_skills": blocked_skills,
        "blocked_actions": blocked_action_texts,
        "recommended_next_skills": recommended_next_skills,
        "skill_selection_rules": skill_selection_rules,
        "skill_catalog": ORCHESTRATION_SKILL_CATALOG,
        "strategy_owner_note": "Model chooses high-level skill intent; controller executes and sustains controller-owned skills.",
        "directive_hint": render_strategy_directive(strategy_directive),
        "opponent_hint": render_opponent_belief(opponent_belief),
        "blocked_skill_reasons": blocked_skill_reasons,
    }


def summarize_skill_decisions(trace: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    candidate_decision_counts: Dict[str, int] = {}
    final_decision_counts: Dict[str, int] = {}
    candidate_skill_counts: Dict[str, int] = {}
    final_skill_counts: Dict[str, int] = {}

    for row in trace:
        candidate = dict(row.get("model_candidate_skill_decision") or {})
        final = dict(row.get("model_final_skill_decision") or {})

        candidate_decision = str(candidate.get("decision", "")).strip()
        final_decision = str(final.get("decision", "")).strip()
        candidate_skill = str(candidate.get("selected_skill", "")).strip()
        final_skill = str(final.get("selected_skill", "")).strip()

        if candidate_decision:
            candidate_decision_counts[candidate_decision] = candidate_decision_counts.get(candidate_decision, 0) + 1
        if final_decision:
            final_decision_counts[final_decision] = final_decision_counts.get(final_decision, 0) + 1
        if candidate_skill:
            candidate_skill_counts[candidate_skill] = candidate_skill_counts.get(candidate_skill, 0) + 1
        if final_skill:
            final_skill_counts[final_skill] = final_skill_counts.get(final_skill, 0) + 1

    return {
        "candidate_decision_counts": candidate_decision_counts,
        "final_decision_counts": final_decision_counts,
        "candidate_skill_counts": candidate_skill_counts,
        "final_skill_counts": final_skill_counts,
    }


def parse_visible_enemy_count(obs_text: str) -> int:
    return count_dash_lines(section_text(obs_text, "Visible Hostiles"))


def parse_my_unit_count(obs_text: str) -> int:
    return count_dash_lines(section_text(obs_text, "My Units"))


def parse_queue_count(obs_text: str) -> int:
    return count_dash_lines(section_text(obs_text, "Queue"))


def race_supply_provider(race: str) -> str:
    race = (race or "").lower()
    if race == "terran":
        return "SupplyDepot"
    if race == "protoss":
        return "Pylon"
    if race == "zerg":
        return "Overlord"
    return "SupplyDepot"


def safe_post_json(url: str, payload: Dict[str, Any], timeout: float = 120.0) -> Dict[str, Any]:
    r = requests.post(url, json=payload, timeout=timeout)
    try:
        body = r.json()
    except Exception:
        body = {"raw_text": r.text}

    if r.status_code >= 400:
        return {
            "ok": False,
            "http_status": r.status_code,
            "error": body,
        }

    if isinstance(body, dict):
        body.setdefault("ok", True)
        return body
    return {"ok": True, "data": body}


def safe_get_text(url: str, timeout: float = 120.0) -> str:
    r = requests.get(url, timeout=timeout)
    r.raise_for_status()
    ctype = r.headers.get("content-type", "")
    if "application/json" in ctype:
        data = r.json()
        if isinstance(data, dict):
            if "obs_text" in data:
                return str(data["obs_text"])
            if "text" in data:
                return str(data["text"])
        raise ValueError(f"GET {url} returned JSON but no obs_text/text field")
    return r.text


def format_history(history: Optional[List[Dict[str, Any]]], keep_last: int = 4) -> str:
    if not history:
        return "None"

    items = history[-keep_last:]
    lines = []
    base_index = max(1, len(history) - len(items) + 1)
    for i, step in enumerate(items, start=base_index):
        action_text = str(step.get("action_text", "")).strip() or "<empty>"
        score = step.get("score", "")
        short_apply = step.get("apply_response", None)
        short_apply_text = "None"
        if short_apply is not None:
            try:
                short_apply_text = json.dumps(short_apply, ensure_ascii=False)[:400]
            except Exception:
                short_apply_text = str(short_apply)[:400]
        lines.append(
            f"[Step {i}]\n"
            f"Action: {action_text}\n"
            f"Score: {score}\n"
            f"ApplyResponse: {short_apply_text}"
        )
    return "\n\n".join(lines)


def normalize_legal_actions(legal_actions: Optional[List[Any]]) -> List[str]:
    normalized: List[str] = []
    for x in legal_actions or []:
        if isinstance(x, dict):
            text = x.get("action_text") or x.get("text") or x.get("op") or json.dumps(x, ensure_ascii=False)
            normalized.append(str(text))
        else:
            normalized.append(str(x))
    return normalized


def infer_action_type_from_text(action_text: str) -> str:
    low = action_text.lower()
    if "do nothing" in low or low == "no_op":
        return "NO_OP"
    if "train" in low:
        return "TRAIN"
    if "build" in low:
        return "BUILD"
    if "scout" in low:
        return "SCOUT"
    if "attack" in low:
        return "ATTACK"
    if "defend" in low:
        return "DEFEND"
    if "expand" in low:
        return "EXPAND"
    if "research" in low:
        return "RESEARCH"
    return "ECONOMY"


def normalize_state_snapshot_text(state_snapshot_text: str, max_chars: int = 5000) -> str:
    text = str(state_snapshot_text or "").strip()
    if len(text) <= max_chars:
        return text
    return text[:max_chars].rstrip() + "\n...[truncated snapshot]..."


def build_policy_prompt(
    obs_text: str,
    k: int,
    legal_actions: Optional[List[str]] = None,
    history: Optional[List[Dict[str, Any]]] = None,
    strategy_brief: str = "",
    strategy_directive_text: str = "",
    opponent_belief_text: str = "",
    state_snapshot_text: str = "",
) -> str:
    history_text = format_history(history)
    snapshot_text = normalize_state_snapshot_text(state_snapshot_text)

    legal_lines = [f"{i}. {x}" for i, x in enumerate(legal_actions or [], start=1)]
    legal_text = "\n".join(legal_lines) if legal_lines else "None"
    observation_block = (
        "Use the workspace state snapshot above as the authoritative long-horizon state. "
        "Only request or rely on raw observation details if they are strictly necessary."
        if snapshot_text
        else obs_text
    )
    snapshot_block = snapshot_text or "None"

    return f"""
You are a StarCraft II macro policy assistant.

Choose exactly {k} candidate actions.

Hard rules:
1. You must choose ONLY from the provided legal action list.
2. Do not invent new actions.
3. Do not paraphrase legal actions.
4. action_text must exactly match one legal action string.
5. If there are fewer than {k} distinct legal actions, repeat the safest legal action.

Return JSON only:
{{
  "candidates": [
    {{
      "action_type": "NO_OP|TRAIN|BUILD|SCOUT|ATTACK|DEFEND|EXPAND|RESEARCH|ECONOMY",
      "action_text": "must exactly match one legal action string",
      "target": "optional",
      "priority": 1,
      "reason": "brief reason"
    }}
  ]
}}

Authoritative task state snapshot:
{snapshot_block}

Recent history:
{history_text}

Retrieved strategic memory:
{strategy_brief or "None"}

Active strategy directive:
{strategy_directive_text or "None"}

Opponent belief:
{opponent_belief_text or "None"}

Current observation:
{observation_block}

Legal actions:
{legal_text}
""".strip()


def fallback_candidates_from_legal(legal_actions: List[str], topk: int) -> List[CandidateAction]:
    if not legal_actions:
        return [CandidateAction(action_type="NO_OP", action_text="Do nothing for one macro step", priority=1, reason="No legal actions provided.")]
    picked = legal_actions[:topk]
    if len(picked) < topk:
        picked = picked + [picked[0]] * (topk - len(picked))
    return [
        CandidateAction(
            action_type=infer_action_type_from_text(x),
            action_text=x,
            target="",
            priority=1,
            reason="Fallback legal action.",
        )
        for x in picked
    ]


def generate_candidates(
    client: Any,
    model: str,
    obs_text: str,
    topk: int,
    legal_actions: Optional[List[str]] = None,
    history: Optional[List[Dict[str, Any]]] = None,
    strategy_brief: str = "",
    strategy_directive_text: str = "",
    opponent_belief_text: str = "",
    state_snapshot_text: str = "",
) -> List[CandidateAction]:
    legal_actions = normalize_legal_actions(legal_actions)
    prompt = build_policy_prompt(
        obs_text,
        topk,
        legal_actions,
        history,
        strategy_brief=strategy_brief,
        strategy_directive_text=strategy_directive_text,
        opponent_belief_text=opponent_belief_text,
        state_snapshot_text=state_snapshot_text,
    )
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": "You are a StarCraft II macro policy assistant."},
            {"role": "user", "content": prompt},
        ],
        temperature=0.2,
        max_tokens=900,
    )
    raw = resp.choices[0].message.content or ""

    try:
        data = extract_first_json(raw)
        cands: List[CandidateAction] = []
        legal_set = set(legal_actions)
        for x in data.get("candidates", []):
            action_text = str(x.get("action_text", "")).strip()
            if not action_text:
                continue
            if legal_set and action_text not in legal_set:
                continue
            cands.append(
                CandidateAction(
                    action_type=str(x.get("action_type") or infer_action_type_from_text(action_text)),
                    action_text=action_text,
                    target=str(x.get("target", "")),
                    priority=int(x.get("priority", 0)),
                    reason=str(x.get("reason", "")),
                )
            )
        if cands:
            if len(cands) < topk:
                cands.extend(fallback_candidates_from_legal(legal_actions, topk - len(cands)))
            return cands[:topk]
    except Exception:
        pass

    if legal_actions:
        return fallback_candidates_from_legal(legal_actions, topk)

    info = parse_info(obs_text)
    race = info["race"]
    supply_left = info["supply_cap"] - info["supply_used"]
    provider = race_supply_provider(race)

    fallback: List[CandidateAction] = []
    if supply_left <= 2:
        fallback.append(
            CandidateAction(
                action_type="BUILD",
                action_text=f"Build one {provider} immediately.",
                target=provider,
                priority=10,
                reason="Avoid imminent supply block.",
            )
        )

    if info["workers_count"] < 60 and info["minerals"] >= 50:
        worker_name = "SCV" if race.lower() == "terran" else ("Probe" if race.lower() == "protoss" else "Drone")
        fallback.append(
            CandidateAction(
                action_type="ECONOMY",
                action_text=f"Train more {worker_name}s and keep worker production continuous.",
                target=worker_name,
                priority=7,
                reason="Economy still has room to grow.",
            )
        )

    fallback.append(
        CandidateAction(
            action_type="NO_OP",
            action_text="Do nothing for one macro step",
            target="",
            priority=1,
            reason="Safe fallback action.",
        )
    )

    return fallback[:topk]


def build_starwm_prompt(
    obs_text: str,
    action_sequence: List[str],
    history: Optional[List[Dict[str, Any]]] = None,
    horizon_seconds: int = 5,
    strategy_brief: str = "",
    state_snapshot_text: str = "",
) -> str:
    actions_block = "\n".join(f"- {x}" for x in action_sequence)
    snapshot_text = normalize_state_snapshot_text(state_snapshot_text, max_chars=3500)

    history_block = "None"
    if history:
        hist_lines = []
        for item in history[-3:]:
            hist_lines.append(f"- prev_action: {item.get('action_text', '')}")
        if hist_lines:
            history_block = "\n".join(hist_lines)

    return f"""
### Role
You are the StarCraft II World Model, a dynamics simulator for Player 1.

### Task
Predict the Future Observation for Player 1 exactly {horizon_seconds} seconds later
based on the Current Observation, recent history, the Action Sequence and the Game Mechanics.

### Input
1. Authoritative Task State Snapshot:
{snapshot_text or "None"}

2. Recent History:
{history_block}

3. Current Observation:
{obs_text}

4. Retrieved Strategic Memory:
{strategy_brief or "None"}

5. Action Sequence:
{actions_block}

### Output Format
Return only the Future Observation in the same structured format with these sections:
[Info]
[Queue]
[My Units]
[My Structures]
[Visible Hostiles]
""".strip()


def call_starwm(
    api_base: str,
    api_key: str,
    model_name: str,
    prompt: str,
    max_tokens: int = 1800,
) -> str:
    base = normalize_base(api_base)
    url = f"{base}/v1/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    payload = {
        "model": model_name,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.2,
        "top_p": 0.95,
        "top_k": 20,
        "max_tokens": max_tokens,
    }
    r = requests.post(url, headers=headers, json=payload, timeout=300)
    r.raise_for_status()
    data = r.json()
    return data["choices"][0]["message"]["content"]


def score_future_obs(obs_text: str) -> Tuple[float, Dict[str, Any]]:
    info = parse_info(obs_text)
    my_units = parse_my_unit_count(obs_text)
    enemy_visible = parse_visible_enemy_count(obs_text)
    queue_count = parse_queue_count(obs_text)

    supply_left = info["supply_cap"] - info["supply_used"]
    upgrade_count = len(info["upgrades"])
    alert_text = ",".join(info["alerts"]).lower()

    score = 0.0
    score += 0.45 * info["workers_count"]
    score += 0.03 * info["minerals_rate"]
    score += 0.05 * info["gas_rate"]
    score += 0.80 * queue_count
    score += 1.20 * info["army_count"]
    score += 0.20 * my_units
    score -= 0.25 * enemy_visible
    score += 1.50 * upgrade_count
    score -= max(0, info["minerals"] - 1200) * 0.01
    score -= max(0, info["gas"] - 1000) * 0.015

    if supply_left <= 0:
        score -= 20.0
    elif supply_left <= 2:
        score -= 10.0
    elif supply_left <= 4:
        score -= 4.0

    if "supply" in alert_text or "blocked" in alert_text:
        score -= 12.0

    breakdown = {
        "race": info["race"],
        "minerals": info["minerals"],
        "gas": info["gas"],
        "minerals_rate": info["minerals_rate"],
        "gas_rate": info["gas_rate"],
        "supply_used": info["supply_used"],
        "supply_cap": info["supply_cap"],
        "supply_left": supply_left,
        "army_count": info["army_count"],
        "workers_count": info["workers_count"],
        "queue_count": queue_count,
        "my_units_lines": my_units,
        "enemy_visible_lines": enemy_visible,
        "upgrade_count": upgrade_count,
        "alerts": info["alerts"],
    }
    return score, breakdown


def load_legal_actions(path: Optional[str], url: Optional[str]) -> Optional[List[str]]:
    if path:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, list):
                return normalize_legal_actions(data)
            if isinstance(data, dict) and "legal_actions" in data:
                return normalize_legal_actions(data["legal_actions"])
    if url:
        r = requests.get(url, timeout=60)
        r.raise_for_status()
        data = r.json()
        if isinstance(data, list):
            return normalize_legal_actions(data)
        if isinstance(data, dict) and "legal_actions" in data:
            return normalize_legal_actions(data["legal_actions"])
    return None


def load_obs(obs_file: Optional[str], obs_url: Optional[str]) -> str:
    if obs_file:
        with open(obs_file, "r", encoding="utf-8") as f:
            return f.read()
    if obs_url:
        return safe_get_text(obs_url)
    raise ValueError("Provide either --obs-file or --obs-url")


def load_status(status_url: Optional[str]) -> Optional[Dict[str, Any]]:
    if not status_url:
        return None
    r = requests.get(status_url, timeout=60)
    r.raise_for_status()
    data = r.json()
    return data if isinstance(data, dict) else None


def should_refresh_belief(
    belief: Optional[Dict[str, Any]],
    *,
    step_idx: int,
    current_phase: str,
) -> bool:
    if not belief:
        return True
    if int(belief.get("refresh_after_step", -1) or -1) <= int(step_idx):
        return True
    if current_phase == "crisis_defend" and str(belief.get("threat_window", "")) != "immediate":
        return True
    return False


def should_refresh_directive(
    directive: Optional[Dict[str, Any]],
    *,
    step_idx: int,
    current_phase: str,
) -> bool:
    if not directive:
        return True
    if int(directive.get("refresh_after_step", -1) or -1) <= int(step_idx):
        return True
    anchored = str(directive.get("phase_anchor", "")).strip()
    if current_phase and anchored and current_phase != anchored:
        return True
    return False


def is_terminal_obs(obs_text: str) -> bool:
    low = obs_text.lower().strip()
    if not low:
        return True
    return any(token in low for token in ["victory", "defeat", "game over", "match ended", "episode done"])


def maybe_extract_obs_from_apply_response(resp: Optional[Dict[str, Any]]) -> Optional[str]:
    if not isinstance(resp, dict):
        return None
    if "obs_text" in resp:
        return str(resp["obs_text"])
    if "text" in resp and isinstance(resp["text"], str) and "[Info]" in resp["text"]:
        return str(resp["text"])
    if isinstance(resp.get("observation"), dict):
        obs = resp["observation"]
        if "obs_text" in obs:
            return str(obs["obs_text"])
    return None


def choose_action(
    policy_client: Any,
    policy_model: str,
    obs_text: str,
    starwm_base: str,
    starwm_key: str,
    starwm_model: str,
    topk: int,
    legal_actions: Optional[List[str]] = None,
    history: Optional[List[Dict[str, Any]]] = None,
    wm_horizon_seconds: int = 5,
    status: Optional[Dict[str, Any]] = None,
    rag_db_path: Optional[str] = None,
    rag_corpus_path: Optional[str] = None,
    reflection_memory_path: Optional[str] = None,
    rag_topk: int = 3,
    strategy_directive: Optional[Dict[str, Any]] = None,
    opponent_belief: Optional[Dict[str, Any]] = None,
    state_snapshot_text: str = "",
) -> Dict[str, Any]:
    strategic_retrieval = retrieve_strategy_docs(
        obs_text,
        legal_actions=legal_actions,
        history=history,
        db_path=rag_db_path,
        corpus_path=rag_corpus_path,
        reflection_memory_path=reflection_memory_path,
        topk=rag_topk,
    )
    strategy_brief = build_prompt_strategy_brief(strategic_retrieval)
    candidates = generate_candidates(
        policy_client,
        policy_model,
        obs_text,
        topk,
        legal_actions,
        history=history,
        strategy_brief=strategy_brief,
        strategy_directive_text=render_strategy_directive(strategy_directive),
        opponent_belief_text=render_opponent_belief(opponent_belief),
        state_snapshot_text=state_snapshot_text,
    )
    if not candidates:
        raise RuntimeError("No candidate actions generated")

    all_results: List[Dict[str, Any]] = []

    for idx, cand in enumerate(candidates, start=1):
        wm_prompt = build_starwm_prompt(
            obs_text,
            [cand.action_text],
            history=history,
            horizon_seconds=wm_horizon_seconds,
            strategy_brief=strategy_brief,
            state_snapshot_text=state_snapshot_text,
        )
        try:
            future_obs = call_starwm(
                api_base=starwm_base,
                api_key=starwm_key,
                model_name=starwm_model,
                prompt=wm_prompt,
                max_tokens=1800,
            )
            score, breakdown = score_future_obs(future_obs)
        except Exception as e:
            future_obs = f"[WM_ERROR] {e}"
            score = -10**9
            breakdown = {"error": str(e)}

        item = {
            "rank_input": idx,
            "candidate": asdict(cand),
            "predicted_future_obs": future_obs,
            "score": score,
            "score_breakdown": breakdown,
        }
        all_results.append(item)
    reranked = rerank_scored_actions(
        [
            {
                "action_text": item["candidate"]["action_text"],
                "candidate": item["candidate"],
                "predicted_future_obs": item["predicted_future_obs"],
                "score": item["score"],
                "score_breakdown": item["score_breakdown"],
            }
            for item in all_results
        ],
        current_obs_text=obs_text,
        history=history,
        status=status,
        legal_actions=legal_actions,
        db_path=rag_db_path,
        corpus_path=rag_corpus_path,
        reflection_memory_path=reflection_memory_path,
        rag_topk=rag_topk,
        score_key="score",
        action_key="action_text",
    )
    ranked_rows = apply_hierarchy_rerank(
        reranked["ranked"],
        directive=strategy_directive,
        opponent_belief=opponent_belief,
        context=reranked["context"],
        action_key="action_text",
        score_key="composite_score",
    )
    if not ranked_rows:
        raise RuntimeError("No candidate actions remained after strategy reranking")
    best_row = ranked_rows[0]
    return {
        "chosen_action": best_row["candidate"],
        "chosen_score": best_row["composite_score"],
        "chosen_breakdown": {
            **best_row["score_breakdown"],
            "base_score": best_row.get("base_score", best_row.get("score", 0.0)),
            "strategy_bonus": best_row.get("strategy_bonus", 0.0),
            "strategy_reasons": best_row.get("strategy_reasons", []),
            "directive_bonus": best_row.get("directive_bonus", 0.0),
            "opponent_bonus": best_row.get("opponent_bonus", 0.0),
            "hierarchy_bonus": best_row.get("hierarchy_bonus", 0.0),
            "hierarchy_reasons": best_row.get("hierarchy_reasons", []),
        },
        "chosen_future_obs": best_row["predicted_future_obs"],
        "all_candidates": ranked_rows,
        "strategy_retrieval": strategic_retrieval,
    }


def _skill_get_observation(obs_url: str, profile: str = "runtime") -> str:
    if profile != "runtime":
        return safe_get_text(obs_url)
    return safe_get_text(obs_url)


def _skill_get_legal_actions(legal_actions_url: Optional[str], fallback_legal_actions: Optional[List[str]]) -> List[str]:
    legal_actions = load_legal_actions(None, legal_actions_url)
    if legal_actions:
        return legal_actions
    return normalize_legal_actions(fallback_legal_actions)


def _skill_get_resource_snapshot(status_url: Optional[str]) -> Dict[str, Any]:
    if not status_url:
        return {}
    r = requests.get(status_url, timeout=60)
    r.raise_for_status()
    data = r.json()
    if isinstance(data, dict):
        return data.get("resource_snapshot", {})
    return {}


def _skill_get_derived_signals(status_url: Optional[str]) -> Dict[str, Any]:
    if not status_url:
        return {}
    r = requests.get(status_url, timeout=60)
    r.raise_for_status()
    data = r.json()
    if isinstance(data, dict):
        return data.get("derived_signals", {})
    return {}


def _skill_get_recent_events(status_url: Optional[str]) -> List[str]:
    if not status_url:
        return []
    r = requests.get(status_url, timeout=60)
    r.raise_for_status()
    data = r.json()
    if isinstance(data, dict) and isinstance(data.get("recent_events"), list):
        return [str(x) for x in data["recent_events"]]
    return []


def _skill_get_strategy_retrieval(
    obs_text: str,
    legal_actions: Optional[List[str]],
    history: Optional[List[Dict[str, Any]]],
    rag_db_path: Optional[str],
    rag_corpus_path: Optional[str],
    reflection_memory_path: Optional[str],
    rag_topk: int,
) -> Dict[str, Any]:
    strategic_retrieval = retrieve_strategy_docs(
        obs_text,
        legal_actions=legal_actions,
        history=history,
        db_path=rag_db_path,
        corpus_path=rag_corpus_path,
        reflection_memory_path=reflection_memory_path,
        topk=rag_topk,
    )
    return {
        "retrieved": strategic_retrieval,
        "strategy_brief": build_prompt_strategy_brief(strategic_retrieval),
    }


def _skill_validate_action(action_text: str, legal_actions_url: Optional[str], fallback_legal_actions: Optional[List[str]]) -> Dict[str, Any]:
    legal_actions = _skill_get_legal_actions(legal_actions_url, fallback_legal_actions)
    if action_text in legal_actions:
        return {"is_legal": True, "matched_action": action_text, "legal_actions": legal_actions}
    normalized_target = " ".join(action_text.strip().split())
    for legal in legal_actions:
        if " ".join(legal.strip().split()) == normalized_target:
            return {"is_legal": True, "matched_action": legal, "legal_actions": legal_actions}
    return {"is_legal": False, "matched_action": None, "legal_actions": legal_actions}


def _skill_rank_candidates(
    obs_text: str,
    actions: List[str],
    starwm_base: str,
    starwm_key: str,
    starwm_model: str,
    history: Optional[List[Dict[str, Any]]],
    wm_horizon_seconds: int,
    status: Optional[Dict[str, Any]] = None,
    rag_db_path: Optional[str] = None,
    rag_corpus_path: Optional[str] = None,
    reflection_memory_path: Optional[str] = None,
    rag_topk: int = 3,
    strategy_directive: Optional[Dict[str, Any]] = None,
    opponent_belief: Optional[Dict[str, Any]] = None,
    state_snapshot_text: str = "",
) -> Dict[str, Any]:
    ranked: List[Dict[str, Any]] = []
    strategic_retrieval = retrieve_strategy_docs(
        obs_text,
        legal_actions=actions,
        history=history,
        db_path=rag_db_path,
        corpus_path=rag_corpus_path,
        reflection_memory_path=reflection_memory_path,
        topk=rag_topk,
    )
    strategy_brief = build_prompt_strategy_brief(strategic_retrieval)
    for action_text in actions:
        wm_prompt = build_starwm_prompt(
            obs_text,
            [action_text],
            history=history,
            horizon_seconds=wm_horizon_seconds,
            strategy_brief=strategy_brief,
            state_snapshot_text=state_snapshot_text,
        )
        try:
            predicted_obs = call_starwm(
                api_base=starwm_base,
                api_key=starwm_key,
                model_name=starwm_model,
                prompt=wm_prompt,
                max_tokens=1800,
            )
            score, breakdown = score_future_obs(predicted_obs)
        except Exception as e:
            predicted_obs = f"[WM_ERROR] {e}"
            score = -10**9
            breakdown = {"error": str(e)}
        ranked.append(
            {
                "action_text": action_text,
                "score": score,
                "score_detail": breakdown,
                "predicted_obs": predicted_obs,
            }
        )
    reranked = rerank_scored_actions(
        ranked,
        current_obs_text=obs_text,
        history=history,
        status=status,
        legal_actions=actions,
        db_path=rag_db_path,
        corpus_path=rag_corpus_path,
        reflection_memory_path=reflection_memory_path,
        rag_topk=rag_topk,
        score_key="score",
        action_key="action_text",
    )
    hierarchical_ranked = apply_hierarchy_rerank(
        reranked["ranked"],
        directive=strategy_directive,
        opponent_belief=opponent_belief,
        context=reranked["context"],
        action_key="action_text",
        score_key="composite_score",
    )
    return {
        "candidate_count": len(actions),
        "strategy_retrieval": reranked["retrieved"],
        "strategy_context": reranked["context"],
        "strategy_directive": strategy_directive or {},
        "opponent_belief": opponent_belief or {},
        "ranked_candidates": hierarchical_ranked,
    }


def build_skill_tools(enabled_skills: List[str]) -> List[Dict[str, Any]]:
    tool_specs: Dict[str, Dict[str, Any]] = {
        "skill_get_observation": {
            "type": "function",
            "function": {
                "name": "skill_get_observation",
                "description": "Fetch the current SC2 observation text.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "profile": {
                            "type": "string",
                            "enum": ["runtime", "verbose"],
                            "default": "runtime",
                        }
                    },
                },
            },
        },
        "skill_get_legal_actions": {
            "type": "function",
            "function": {
                "name": "skill_get_legal_actions",
                "description": "Fetch the current legal action strings.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        "skill_get_resource_snapshot": {
            "type": "function",
            "function": {
                "name": "skill_get_resource_snapshot",
                "description": "Fetch the compact current resource snapshot.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        "skill_get_derived_signals": {
            "type": "function",
            "function": {
                "name": "skill_get_derived_signals",
                "description": "Fetch derived tactical and macro signals.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        "skill_get_recent_events": {
            "type": "function",
            "function": {
                "name": "skill_get_recent_events",
                "description": "Fetch recent environment events.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        "skill_get_strategy_retrieval": {
            "type": "function",
            "function": {
                "name": "skill_get_strategy_retrieval",
                "description": "Fetch retrieved strategic memory from the local RAG store for the current state.",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        "skill_validate_action": {
            "type": "function",
            "function": {
                "name": "skill_validate_action",
                "description": "Validate that an action string exactly matches the current legal action set.",
                "parameters": {
                    "type": "object",
                    "properties": {"action_text": {"type": "string"}},
                    "required": ["action_text"],
                },
            },
        },
        "skill_rank_candidates": {
            "type": "function",
            "function": {
                "name": "skill_rank_candidates",
                "description": "Simulate and score a batch of candidate actions, then return a ranked list.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "actions": {
                            "type": "array",
                            "items": {"type": "string"},
                        }
                    },
                    "required": ["actions"],
                },
            },
        },
    }
    return [tool_specs[name] for name in enabled_skills if name in tool_specs]


def execute_skill_tool(
    tool_name: str,
    tool_args: Dict[str, Any],
    *,
    obs_url: Optional[str],
    legal_actions_url: Optional[str],
    status_url: Optional[str],
    fallback_legal_actions: Optional[List[str]],
    starwm_base: str,
    starwm_key: str,
    starwm_model: str,
    history: Optional[List[Dict[str, Any]]],
    wm_horizon_seconds: int,
    status: Optional[Dict[str, Any]] = None,
    rag_db_path: Optional[str] = None,
    rag_corpus_path: Optional[str] = None,
    reflection_memory_path: Optional[str] = None,
    rag_topk: int = 3,
    strategy_directive: Optional[Dict[str, Any]] = None,
    opponent_belief: Optional[Dict[str, Any]] = None,
    state_snapshot_text: str = "",
) -> Any:
    if tool_name == "skill_get_observation":
        if not obs_url:
            raise ValueError("obs_url is required for skill_get_observation")
        return _skill_get_observation(obs_url, str(tool_args.get("profile", "runtime")))
    if tool_name == "skill_get_legal_actions":
        return _skill_get_legal_actions(legal_actions_url, fallback_legal_actions)
    if tool_name == "skill_get_resource_snapshot":
        return _skill_get_resource_snapshot(status_url)
    if tool_name == "skill_get_derived_signals":
        return _skill_get_derived_signals(status_url)
    if tool_name == "skill_get_recent_events":
        return _skill_get_recent_events(status_url)
    if tool_name == "skill_get_strategy_retrieval":
        if obs_url:
            obs_text = _skill_get_observation(obs_url, "runtime")
        else:
            obs_text = ""
        legal_actions = _skill_get_legal_actions(legal_actions_url, fallback_legal_actions)
        return _skill_get_strategy_retrieval(
            obs_text=obs_text,
            legal_actions=legal_actions,
            history=history,
            rag_db_path=rag_db_path,
            rag_corpus_path=rag_corpus_path,
            reflection_memory_path=reflection_memory_path,
            rag_topk=rag_topk,
        )
    if tool_name == "skill_validate_action":
        return _skill_validate_action(str(tool_args.get("action_text", "")), legal_actions_url, fallback_legal_actions)
    if tool_name == "skill_rank_candidates":
        if not obs_url:
            raise ValueError("obs_url is required for skill_rank_candidates")
        obs_text = _skill_get_observation(obs_url, "runtime")
        return _skill_rank_candidates(
            obs_text=obs_text,
            actions=[str(x) for x in tool_args.get("actions", [])],
            starwm_base=starwm_base,
            starwm_key=starwm_key,
            starwm_model=starwm_model,
            history=history,
            wm_horizon_seconds=wm_horizon_seconds,
            status=status,
            rag_db_path=rag_db_path,
            rag_corpus_path=rag_corpus_path,
            reflection_memory_path=reflection_memory_path,
            rag_topk=rag_topk,
            strategy_directive=strategy_directive,
            opponent_belief=opponent_belief,
            state_snapshot_text=state_snapshot_text,
        )
    raise ValueError(f"Unsupported skill tool: {tool_name}")


def choose_action_with_skills(
    policy_client: Any,
    policy_model: str,
    obs_text: str,
    topk: int,
    legal_actions: Optional[List[str]],
    history: Optional[List[Dict[str, Any]]],
    obs_url: Optional[str],
    legal_actions_url: Optional[str],
    status_url: Optional[str],
    starwm_base: str,
    starwm_key: str,
    starwm_model: str,
    wm_horizon_seconds: int,
    enabled_skills: List[str],
    max_tool_rounds: int = 6,
    status: Optional[Dict[str, Any]] = None,
    rag_db_path: Optional[str] = None,
    rag_corpus_path: Optional[str] = None,
    reflection_memory_path: Optional[str] = None,
    rag_topk: int = 3,
    strategy_directive: Optional[Dict[str, Any]] = None,
    opponent_belief: Optional[Dict[str, Any]] = None,
    state_snapshot_text: str = "",
) -> Dict[str, Any]:
    legal_actions = normalize_legal_actions(legal_actions)
    strategic_retrieval = retrieve_strategy_docs(
        obs_text,
        legal_actions=legal_actions,
        history=history,
        db_path=rag_db_path,
        corpus_path=rag_corpus_path,
        reflection_memory_path=reflection_memory_path,
        topk=rag_topk,
    )
    strategy_brief = build_prompt_strategy_brief(strategic_retrieval)
    snapshot_text = normalize_state_snapshot_text(state_snapshot_text)
    observation_prompt = (
        "Use the workspace snapshot as the authoritative state. "
        "Fetch raw observation with tools only if you need extra detail."
        if snapshot_text
        else obs_text
    )
    messages: List[Dict[str, Any]] = [
        {
            "role": "system",
            "content": (
                "You are a StarCraft II macro policy assistant. "
                "You have SC2 skills available as tools. "
                "You must use tools when available to inspect the live state and rank actions. "
                "Before finalizing, you must call skill_validate_action on your chosen action. "
                "Return final JSON only with keys chosen_action, why, used_skills."
            ),
        },
        {
            "role": "user",
            "content": (
                f"Authoritative task state snapshot:\n{snapshot_text or 'None'}\n\n"
                f"Current observation:\n{observation_prompt}\n\n"
                f"Retrieved strategic memory:\n{strategy_brief}\n\n"
                f"Active strategy directive:\n{render_strategy_directive(strategy_directive)}\n\n"
                f"Opponent belief:\n{render_opponent_belief(opponent_belief)}\n\n"
                f"Current legal actions:\n{json.dumps(legal_actions, ensure_ascii=False)}\n\n"
                f"Choose exactly one action. You may first gather extra state and rank candidates with tools. "
                f"Use at most {topk} candidates when calling the ranking tool."
            ),
        },
    ]
    tools = build_skill_tools(enabled_skills)
    tool_trace: List[Dict[str, Any]] = []
    final_raw = ""

    for _ in range(max_tool_rounds):
        resp = policy_client.chat.completions.create(
            model=policy_model,
            messages=messages,
            tools=tools,
            tool_choice="auto",
            temperature=0.2,
            max_tokens=1200,
        )
        msg = resp.choices[0].message
        assistant_entry: Dict[str, Any] = {
            "role": "assistant",
            "content": msg.content or "",
        }

        if getattr(msg, "tool_calls", None):
            assistant_entry["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": tc.type,
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments,
                    },
                }
                for tc in msg.tool_calls
            ]
            messages.append(assistant_entry)

            for tc in msg.tool_calls:
                tool_name = tc.function.name
                try:
                    tool_args = json.loads(tc.function.arguments or "{}")
                except Exception:
                    tool_args = {}
                tool_output = execute_skill_tool(
                    tool_name,
                    tool_args,
                    obs_url=obs_url,
                    legal_actions_url=legal_actions_url,
                    status_url=status_url,
                    fallback_legal_actions=legal_actions,
                    starwm_base=starwm_base,
                    starwm_key=starwm_key,
                    starwm_model=starwm_model,
                    history=history,
                    wm_horizon_seconds=wm_horizon_seconds,
                    status=status,
                    rag_db_path=rag_db_path,
                    rag_corpus_path=rag_corpus_path,
                    reflection_memory_path=reflection_memory_path,
                    rag_topk=rag_topk,
                    strategy_directive=strategy_directive,
                    opponent_belief=opponent_belief,
                    state_snapshot_text=state_snapshot_text,
                )
                tool_trace.append(
                    {
                        "tool_name": tool_name,
                        "tool_args": tool_args,
                        "tool_result": tool_output,
                    }
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": json.dumps(tool_output, ensure_ascii=False),
                    }
                )
            continue

        final_raw = msg.content or ""
        break

    if not final_raw:
        raise RuntimeError("Model did not return a final answer after tool-calling rounds")

    data = extract_first_json(final_raw)
    chosen = data.get("chosen_action", {})
    if isinstance(chosen, str):
        chosen = {
            "action_text": chosen,
            "action_type": infer_action_type_from_text(chosen),
            "target": "",
            "priority": 1,
            "reason": str(data.get("why", "")),
        }
    elif not isinstance(chosen, dict):
        chosen = {}
    action_text = str(chosen.get("action_text", "")).strip()
    validation = _skill_validate_action(action_text, legal_actions_url, legal_actions)
    if validation.get("is_legal") and validation.get("matched_action"):
        chosen["action_text"] = validation["matched_action"]
    elif legal_actions:
        chosen["action_text"] = legal_actions[0]
        chosen["action_type"] = infer_action_type_from_text(chosen["action_text"])
        chosen.setdefault("reason", "Model output was illegal; replaced with fallback legal action.")

    chosen.setdefault("action_type", infer_action_type_from_text(chosen.get("action_text", "")))
    chosen.setdefault("target", "")
    chosen.setdefault("priority", 1)
    chosen.setdefault("reason", str(data.get("why", "")))

    ranked_result: Optional[Dict[str, Any]] = None
    for item in reversed(tool_trace):
        if item["tool_name"] == "skill_rank_candidates":
            ranked_result = item["tool_result"]
            break

    chosen_future_obs = ""
    chosen_score = -10**18
    chosen_breakdown: Dict[str, Any] = {}
    all_candidates: List[Dict[str, Any]] = []

    if ranked_result:
        ranked_candidates = list(ranked_result.get("ranked_candidates", []))
        for idx, row in enumerate(ranked_candidates, start=1):
            cand = CandidateAction(
                action_type=infer_action_type_from_text(row.get("action_text", "")),
                action_text=row.get("action_text", ""),
                target="",
                priority=idx,
                reason="Ranked by skill_rank_candidates",
            )
            item = {
                "rank_input": idx,
                "candidate": asdict(cand),
                "predicted_future_obs": row.get("predicted_obs", ""),
                "score": row.get("composite_score", row.get("score", 0.0)),
                "score_breakdown": {
                    **dict(row.get("score_detail", {})),
                    "base_score": row.get("base_score", row.get("score", 0.0)),
                    "strategy_bonus": row.get("strategy_bonus", 0.0),
                    "strategy_reasons": row.get("strategy_reasons", []),
                    "directive_bonus": row.get("directive_bonus", 0.0),
                    "opponent_bonus": row.get("opponent_bonus", 0.0),
                    "hierarchy_bonus": row.get("hierarchy_bonus", 0.0),
                    "hierarchy_reasons": row.get("hierarchy_reasons", []),
                },
            }
            all_candidates.append(item)
            if cand.action_text == chosen["action_text"]:
                chosen_future_obs = item["predicted_future_obs"]
                chosen_score = item["score"]
                chosen_breakdown = item["score_breakdown"]
        if all_candidates:
            best = all_candidates[0]
            if chosen_score <= -10**18 or (best["score"] - chosen_score) >= 1.0:
                chosen["reason"] = (
                    f"{chosen.get('reason', '')} Strategy reranker selected a stronger action."
                ).strip()
                chosen["action_text"] = best["candidate"]["action_text"]
                chosen["action_type"] = best["candidate"]["action_type"]
                chosen_future_obs = best["predicted_future_obs"]
                chosen_score = best["score"]
                chosen_breakdown = best["score_breakdown"]

    return {
        "chosen_action": chosen,
        "chosen_score": chosen_score,
        "chosen_breakdown": chosen_breakdown,
        "chosen_future_obs": chosen_future_obs,
        "all_candidates": all_candidates,
        "tool_trace": tool_trace,
        "model_final_raw": final_raw,
        "strategy_retrieval": strategic_retrieval,
    }


def collect_skill_bundle(
    *,
    obs_text: str,
    legal_actions: Optional[List[str]],
    obs_url: Optional[str],
    legal_actions_url: Optional[str],
    status_url: Optional[str],
    status: Optional[Dict[str, Any]],
    history: Optional[List[Dict[str, Any]]],
    controller_state: Dict[str, Any],
    step_idx: int,
    rag_db_path: Optional[str],
    rag_corpus_path: Optional[str],
    reflection_memory_path: Optional[str],
    rag_topk: int,
    strategy_directive: Optional[Dict[str, Any]],
    opponent_belief: Optional[Dict[str, Any]],
    use_controller_gate: bool = True,
    state_snapshot_text: str = "",
) -> Dict[str, Any]:
    resolved_legal_actions = normalize_legal_actions(legal_actions)
    if not resolved_legal_actions:
        resolved_legal_actions = _skill_get_legal_actions(legal_actions_url, legal_actions)
    resource_snapshot = _skill_get_resource_snapshot(status_url)
    derived_signals = _skill_get_derived_signals(status_url)
    recent_events = _skill_get_recent_events(status_url)
    strategy = _skill_get_strategy_retrieval(
        obs_text=obs_text,
        legal_actions=resolved_legal_actions,
        history=history,
        rag_db_path=rag_db_path,
        rag_corpus_path=rag_corpus_path,
        reflection_memory_path=reflection_memory_path,
        rag_topk=rag_topk,
    )
    context = extract_strategy_context(obs_text, status=status)
    if use_controller_gate:
        controller_gate = filter_legal_actions(
            resolved_legal_actions,
            controller_state=controller_state,
            context=context,
            step_idx=step_idx,
        )
        filtered_legal_actions = list(controller_gate.get("filtered_actions", [])) or list(resolved_legal_actions)
    else:
        controller_gate = {
            **build_controller_summary(controller_state, step_idx, context),
            "filtered_actions": list(resolved_legal_actions),
            "blocked_actions": [],
            "cooldown_summary": [],
        }
        filtered_legal_actions = list(resolved_legal_actions)
    controller_summary = {
        **build_controller_summary(controller_state, step_idx, context),
        "blocked_actions": controller_gate.get("blocked_actions", []),
    }
    orchestration_view = derive_orchestration_view(
        controller_summary=controller_summary,
        context=context,
        legal_actions=filtered_legal_actions,
        strategy_directive=strategy_directive,
        opponent_belief=opponent_belief,
    )
    snapshot_text = normalize_state_snapshot_text(state_snapshot_text)
    return {
        "state_snapshot_text": snapshot_text,
        "observation": (
            obs_text
            if not snapshot_text
            else "[workspace_snapshot_first] Use state_snapshot_text as the authoritative state; raw observation omitted from the prompt bundle."
        ),
        "original_legal_actions": resolved_legal_actions,
        "legal_actions": filtered_legal_actions,
        "resource_snapshot": resource_snapshot,
        "derived_signals": derived_signals,
        "recent_events": recent_events,
        "strategy_retrieval": strategy["retrieved"],
        "strategy_brief": strategy["strategy_brief"],
        "strategy_directive": strategy_directive or {},
        "strategy_directive_brief": render_strategy_directive(strategy_directive),
        "opponent_belief": opponent_belief or {},
        "opponent_belief_brief": render_opponent_belief(opponent_belief),
        "controller": controller_summary,
        "orchestration_view": orchestration_view,
    }


def build_orchestrated_skills_prompt(
    bundle: Dict[str, Any],
    history: Optional[List[Dict[str, Any]]],
    topk: int,
) -> str:
    return f"""
You are a StarCraft II macro policy assistant.

Your job is to act like a skill router and propose exactly {topk} candidate actions from the legal action list.

Decision workflow:
1. Treat the provided skill bundle as authoritative state.
2. Treat orchestration_view as the capability map for this step. It tells you:
   - the active skill and active stage
   - which skills are available or blocked
   - which next skills are recommended
   - which actions are blocked by the controller
3. First decide whether to continue the active skill, switch skills, or start a new skill.
4. Treat strategy_directive as the long-horizon intent and opponent_belief as the current theory-of-mind estimate.
5. Think in this order: threat level -> active skill continuation -> resource constraints -> controller phase/cooldowns -> strategy_directive -> opponent_belief -> retrieved strategic memory -> choose candidates.
6. If active_skill is controller-owned and still valid, prefer continuing it rather than switching away.
7. Respect the controller gate and blocked skills. Do not try to recover blocked actions.
8. Prefer a diverse candidate set when reasonable, but if the active skill should continue, let that continuation dominate the top candidates.
9. Only output actions copied exactly from the legal action list.

Return JSON only:
{{
  "skill_decision": {{
    "decision": "continue|switch|start",
    "selected_skill": "one skill name from orchestration_view",
    "reason": "one concise sentence"
  }},
  "candidates": [
    {{
      "action_text": "must exactly match one legal action string",
      "action_type": "NO_OP|TRAIN|BUILD|SCOUT|ATTACK|DEFEND|EXPAND|RESEARCH|ECONOMY",
      "priority": 1,
      "reason": "brief reason"
    }}
  ],
  "policy_note": "one short sentence"
}}

Recent history:
{format_history(history)}

Authoritative task state snapshot:
{bundle.get("state_snapshot_text") or "None"}

Skill bundle:
{json.dumps(bundle, ensure_ascii=False, indent=2)}
""".strip()


def build_orchestrated_final_prompt(
    bundle: Dict[str, Any],
    ranked_result: Dict[str, Any],
    history: Optional[List[Dict[str, Any]]],
) -> str:
    return f"""
You are selecting the final StarCraft II macro action.

Rules:
1. Choose exactly one action from ranked_candidates.
2. Treat orchestration_view as the current system view. Use it to decide whether you should continue the active skill, switch, or start a new one.
3. Treat strategy_directive as the intended plan and opponent_belief as the current threat/opportunity model.
4. Think in this order: threat level -> active skill continuation -> resource constraints -> controller phase/cooldowns -> strategy_directive -> opponent_belief -> ranking scores -> final choice.
5. Heavily respect the ranking unless you have a very specific strategic reason.
6. If the active skill is controller-owned and the top-ranked action advances it, prefer that action.
7. The action_text must exactly match one ranked candidate and one legal action.
8. Prefer the top-ranked action when scores are close.

Return JSON only:
{{
  "skill_decision": {{
    "decision": "continue|switch|start",
    "selected_skill": "one skill name from orchestration_view",
    "reason": "one concise sentence"
  }},
  "chosen_action": {{
    "action_text": "exact ranked action",
    "action_type": "NO_OP|TRAIN|BUILD|SCOUT|ATTACK|DEFEND|EXPAND|RESEARCH|ECONOMY",
    "priority": 1,
    "reason": "brief reason"
  }},
  "why": "one concise sentence",
  "used_skills": ["prefetch_bundle", "skill_rank_candidates", "skill_validate_action"]
}}

Recent history:
{format_history(history)}

Authoritative task state snapshot:
{bundle.get("state_snapshot_text") or "None"}

Skill bundle:
{json.dumps(bundle, ensure_ascii=False, indent=2)}

Ranked candidates:
{json.dumps(ranked_result, ensure_ascii=False, indent=2)}
""".strip()


def choose_action_with_orchestrated_skills(
    policy_client: Any,
    policy_model: str,
    obs_text: str,
    topk: int,
    legal_actions: Optional[List[str]],
    history: Optional[List[Dict[str, Any]]],
    obs_url: Optional[str],
    legal_actions_url: Optional[str],
    status_url: Optional[str],
    starwm_base: str,
    starwm_key: str,
    starwm_model: str,
    wm_horizon_seconds: int,
    status: Optional[Dict[str, Any]] = None,
    controller_state: Optional[Dict[str, Any]] = None,
    step_idx: int = 0,
    rag_db_path: Optional[str] = None,
    rag_corpus_path: Optional[str] = None,
    reflection_memory_path: Optional[str] = None,
    rag_topk: int = 3,
    strategy_directive: Optional[Dict[str, Any]] = None,
    opponent_belief: Optional[Dict[str, Any]] = None,
    use_controller_gate: bool = True,
    state_snapshot_text: str = "",
) -> Dict[str, Any]:
    live_controller_state = controller_state or make_controller_state()
    bundle = collect_skill_bundle(
        obs_text=obs_text,
        legal_actions=legal_actions,
        obs_url=obs_url,
        legal_actions_url=legal_actions_url,
        status_url=status_url,
        status=status,
        history=history,
        controller_state=live_controller_state,
        step_idx=step_idx,
        rag_db_path=rag_db_path,
        rag_corpus_path=rag_corpus_path,
        reflection_memory_path=reflection_memory_path,
        rag_topk=rag_topk,
        strategy_directive=strategy_directive,
        opponent_belief=opponent_belief,
        use_controller_gate=use_controller_gate,
        state_snapshot_text=state_snapshot_text,
    )

    candidate_prompt = build_orchestrated_skills_prompt(bundle, history, topk)
    resp = policy_client.chat.completions.create(
        model=policy_model,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a careful StarCraft II skill router. "
                    "Use the provided skill bundle as ground truth, reason over orchestration_view, and return strict JSON."
                ),
            },
            {"role": "user", "content": candidate_prompt},
        ],
        temperature=0.1,
        max_tokens=1400,
    )
    candidate_raw = resp.choices[0].message.content or ""
    candidate_data = extract_first_json(candidate_raw)

    candidate_rows: List[CandidateAction] = []
    legal_set = set(bundle["legal_actions"])
    for item in candidate_data.get("candidates", []):
        action_text = str(item.get("action_text", "")).strip()
        if not action_text or action_text not in legal_set:
            continue
        candidate_rows.append(
            CandidateAction(
                action_type=str(item.get("action_type") or infer_action_type_from_text(action_text)),
                action_text=action_text,
                priority=int(item.get("priority", 1)),
                reason=str(item.get("reason", "")),
            )
        )
    if not candidate_rows:
        candidate_rows = fallback_candidates_from_legal(bundle["legal_actions"], topk)
    deduped: List[CandidateAction] = []
    seen: set[str] = set()
    for cand in candidate_rows:
        if cand.action_text in seen:
            continue
        deduped.append(cand)
        seen.add(cand.action_text)
    while len(deduped) < min(topk, len(bundle["legal_actions"])):
        for action_text in bundle["legal_actions"]:
            if action_text not in seen:
                deduped.append(
                    CandidateAction(
                        action_type=infer_action_type_from_text(action_text),
                        action_text=action_text,
                        priority=len(deduped) + 1,
                        reason="Filled from remaining legal actions.",
                    )
                )
                seen.add(action_text)
                break
        else:
            break

    ranked_result = _skill_rank_candidates(
        obs_text=obs_text,
        actions=[cand.action_text for cand in deduped[:topk]],
        starwm_base=starwm_base,
        starwm_key=starwm_key,
        starwm_model=starwm_model,
        history=history,
        wm_horizon_seconds=wm_horizon_seconds,
        status=status,
        rag_db_path=rag_db_path,
        rag_corpus_path=rag_corpus_path,
        reflection_memory_path=reflection_memory_path,
        rag_topk=rag_topk,
        strategy_directive=strategy_directive,
        opponent_belief=opponent_belief,
        state_snapshot_text=state_snapshot_text,
    )

    final_prompt = build_orchestrated_final_prompt(bundle, ranked_result, history)
    final_resp = policy_client.chat.completions.create(
        model=policy_model,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a careful StarCraft II action selector. "
                    "Use orchestration_view to continue the right skill, and prefer the top-ranked option unless a lower-ranked one has a clearly superior reason."
                ),
            },
            {"role": "user", "content": final_prompt},
        ],
        temperature=0.1,
        max_tokens=1000,
    )
    final_raw = final_resp.choices[0].message.content or ""
    final_data = extract_first_json(final_raw)

    chosen = final_data.get("chosen_action", {})
    if isinstance(chosen, str):
        chosen = {"action_text": chosen}
    if not isinstance(chosen, dict):
        chosen = {}
    action_text = str(chosen.get("action_text", "")).strip()
    validation = _skill_validate_action(action_text, legal_actions_url, bundle["legal_actions"])

    ranked_candidates = list(ranked_result.get("ranked_candidates", []))
    best_ranked = ranked_candidates[0] if ranked_candidates else None
    if validation.get("is_legal") and validation.get("matched_action"):
        chosen["action_text"] = validation["matched_action"]
    elif best_ranked is not None:
        chosen["action_text"] = str(best_ranked.get("action_text", ""))
        chosen["reason"] = "Model output was invalid; replaced with top-ranked candidate."
    elif bundle["legal_actions"]:
        chosen["action_text"] = bundle["legal_actions"][0]
        chosen["reason"] = "No ranked result available; fell back to first legal action."

    chosen.setdefault("action_type", infer_action_type_from_text(chosen.get("action_text", "")))
    chosen.setdefault("target", "")
    chosen.setdefault("priority", 1)
    chosen.setdefault("reason", str(final_data.get("why", "")))

    chosen_future_obs = ""
    chosen_score = -10**18
    chosen_breakdown: Dict[str, Any] = {}
    all_candidates: List[Dict[str, Any]] = []
    for idx, row in enumerate(ranked_candidates, start=1):
        cand = CandidateAction(
            action_type=infer_action_type_from_text(row.get("action_text", "")),
            action_text=row.get("action_text", ""),
            target="",
            priority=idx,
            reason="Ranked by orchestrated skill flow",
        )
        item = {
            "rank_input": idx,
            "candidate": asdict(cand),
            "predicted_future_obs": row.get("predicted_obs", ""),
            "score": row.get("composite_score", row.get("score", 0.0)),
            "score_breakdown": {
                **dict(row.get("score_detail", {})),
                "base_score": row.get("base_score", row.get("score", 0.0)),
                "strategy_bonus": row.get("strategy_bonus", 0.0),
                "strategy_reasons": row.get("strategy_reasons", []),
                "directive_bonus": row.get("directive_bonus", 0.0),
                "opponent_bonus": row.get("opponent_bonus", 0.0),
                "hierarchy_bonus": row.get("hierarchy_bonus", 0.0),
                "hierarchy_reasons": row.get("hierarchy_reasons", []),
            },
        }
        all_candidates.append(item)
        if cand.action_text == chosen["action_text"]:
            chosen_future_obs = item["predicted_future_obs"]
            chosen_score = item["score"]
            chosen_breakdown = item["score_breakdown"]

    if chosen_score <= -10**18 and all_candidates:
        chosen_future_obs = all_candidates[0]["predicted_future_obs"]
        chosen_score = all_candidates[0]["score"]
        chosen_breakdown = all_candidates[0]["score_breakdown"]
        chosen["action_text"] = all_candidates[0]["candidate"]["action_text"]
        chosen["action_type"] = all_candidates[0]["candidate"]["action_type"]

    return {
        "chosen_action": chosen,
        "chosen_score": chosen_score,
        "chosen_breakdown": chosen_breakdown,
        "chosen_future_obs": chosen_future_obs,
        "all_candidates": all_candidates,
        "tool_trace": [
            {"tool_name": "prefetch_bundle", "tool_result": bundle},
            {"tool_name": "skill_rank_candidates", "tool_result": ranked_result},
        ],
        "model_final_raw": final_raw,
        "strategy_retrieval": bundle["strategy_retrieval"],
        "controller_gate": bundle["controller"],
        "orchestration_view": bundle["orchestration_view"],
        "model_candidate_raw": candidate_raw,
        "model_candidate_skill_decision": candidate_data.get("skill_decision", {}),
        "model_final_skill_decision": final_data.get("skill_decision", {}),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--obs-file", type=str, default=None)
    parser.add_argument("--obs-url", type=str, default=None)
    parser.add_argument("--status-url", type=str, default=None)
    parser.add_argument("--apply-url", type=str, default=None)
    parser.add_argument("--legal-actions-file", type=str, default=None)
    parser.add_argument("--legal-actions-url", type=str, default=None)
    parser.add_argument("--topk", type=int, default=4)
    parser.add_argument("--mode", type=str, choices=["baseline", "skills", "skills_strict"], default="baseline")
    parser.add_argument("--skills", type=str, default=",".join(DEFAULT_RUNTIME_SKILLS))

    default_policy_model = (
        os.getenv("POLICY_MODEL")
        or os.getenv("KIMI_MODEL")
        or os.getenv("MOONSHOT_MODEL")
        or "qwen-plus-2025-12-01"
    )
    default_policy_key = (
        os.getenv("POLICY_API_KEY")
        or os.getenv("MOONSHOT_API_KEY")
        or os.getenv("KIMI_API_KEY")
        or os.getenv("DASHSCOPE_API_KEY")
        or os.getenv("OPENAI_API_KEY")
        or ""
    )
    default_policy_base = (
        os.getenv("POLICY_BASE_URL")
        or os.getenv("MOONSHOT_BASE_URL")
        or os.getenv("KIMI_BASE_URL")
        or os.getenv("OPENAI_BASE_URL")
        or "https://dashscope.aliyuncs.com/compatible-mode/v1"
    )
    parser.add_argument("--policy-model", type=str, default=default_policy_model)
    parser.add_argument("--policy-api-key", type=str, default=default_policy_key)
    parser.add_argument(
        "--policy-base-url",
        type=str,
        default=default_policy_base,
    )

    parser.add_argument("--starwm-base", type=str, default=os.getenv("STARWM_BASE", "http://127.0.0.1:8000"))
    parser.add_argument("--starwm-api-key", type=str, default=os.getenv("STARWM_API_KEY", "EMPTY"))
    parser.add_argument("--starwm-model", type=str, default=os.getenv("STARWM_MODEL", "./models/StarWM"))

    parser.add_argument("--max-steps", type=int, default=20)
    parser.add_argument("--history-window", type=int, default=4)
    parser.add_argument("--wm-horizon-seconds", type=int, default=5)
    parser.add_argument("--sleep-seconds", type=float, default=0.0)
    parser.add_argument("--stop-on-empty-obs", action="store_true")
    parser.add_argument("--refresh-legal-actions-each-step", action="store_true")

    parser.add_argument("--save-json", type=str, default=None)
    parser.add_argument("--save-trace-json", type=str, default=None)
    parser.add_argument("--rag-db-path", type=str, default=os.getenv("SC2_STRATEGY_RAG_DB", ""))
    parser.add_argument("--rag-corpus-path", type=str, default=os.getenv("SC2_STRATEGY_RAG_CORPUS", ""))
    parser.add_argument("--rag-topk", type=int, default=int(os.getenv("SC2_STRATEGY_RAG_TOPK", "3")))
    parser.add_argument("--reflection-memory-path", type=str, default=os.getenv("SC2_REFLECTION_MEMORY_PATH", ""))
    parser.add_argument("--strategy-model", type=str, default=os.getenv("SC2_STRATEGY_MODEL", ""))
    parser.add_argument("--opponent-model", type=str, default=os.getenv("SC2_OPPONENT_MODEL", ""))
    parser.add_argument("--critic-model", type=str, default=os.getenv("SC2_CRITIC_MODEL", ""))
    parser.add_argument("--strategy-refresh-steps", type=int, default=int(os.getenv("SC2_STRATEGY_REFRESH_STEPS", "50")))
    parser.add_argument("--opponent-refresh-steps", type=int, default=int(os.getenv("SC2_OPPONENT_REFRESH_STEPS", "24")))
    parser.add_argument("--enable-reflection", action="store_true")
    parser.add_argument("--reflection-max-lessons", type=int, default=int(os.getenv("SC2_REFLECTION_MAX_LESSONS", "4")))
    parser.add_argument("--disable-controller-gate", action="store_true")
    parser.add_argument("--disable-strategy-rag", action="store_true")
    parser.add_argument("--disable-directive", action="store_true")
    parser.add_argument("--disable-opponent-belief", action="store_true")
    parser.add_argument("--workspace-root", type=str, default=os.getenv("SC2_AGENT_WORKSPACE_ROOT", "workspaces"))
    parser.add_argument("--disable-state-workspace", action="store_true")

    args = parser.parse_args()

    if not args.strategy_model:
        args.strategy_model = args.policy_model
    if not args.opponent_model:
        args.opponent_model = args.policy_model
    if not args.critic_model:
        args.critic_model = args.policy_model

    effective_rag_topk = 0 if args.disable_strategy_rag else args.rag_topk
    effective_reflection_memory_path = None if args.disable_strategy_rag else (args.reflection_memory_path or None)

    if not args.policy_api_key:
        die("Missing policy API key. Set --policy-api-key or env POLICY_API_KEY / MOONSHOT_API_KEY / KIMI_API_KEY / DASHSCOPE_API_KEY.")

    if not args.obs_file and not args.obs_url:
        die("Provide either --obs-file or --obs-url.")

    if OpenAI is None:
        die("Missing openai dependency. Install it with: python3 -m pip install openai")

    policy_client = OpenAI(
        api_key=args.policy_api_key,
        base_url=args.policy_base_url,
        timeout=120,
        max_retries=2,
    )

    obs_text = load_obs(args.obs_file, args.obs_url)
    legal_actions = load_legal_actions(args.legal_actions_file, args.legal_actions_url)
    enabled_skills = [x.strip() for x in args.skills.split(",") if x.strip()]

    history: List[Dict[str, Any]] = []
    trace: List[Dict[str, Any]] = []
    last_result: Optional[Dict[str, Any]] = None
    controller_state = make_controller_state()
    current_strategy_directive: Optional[Dict[str, Any]] = None
    current_opponent_belief: Optional[Dict[str, Any]] = None
    strategy_history: List[Dict[str, Any]] = []
    opponent_history: List[Dict[str, Any]] = []
    reflection_result: Optional[Dict[str, Any]] = None
    reflection_write: Optional[Dict[str, Any]] = None
    workspace: Optional[StateWorkspace] = None
    if not args.disable_state_workspace:
        workspace = StateWorkspace.create(
            args.workspace_root,
            runner_name="multiturn",
            mode=args.mode,
            metadata={
                "policy_model": args.policy_model,
                "strategy_model": args.strategy_model,
                "opponent_model": args.opponent_model,
                "max_steps": args.max_steps,
                "history_window": args.history_window,
                "rag_topk": effective_rag_topk,
                "controller_gate_enabled": not args.disable_controller_gate,
            },
        )
        print(f"[WORKSPACE] state workspace initialized at {workspace.root}")

    for step_idx in range(args.max_steps):
        if args.stop_on_empty_obs and not obs_text.strip():
            print(f"[DONE] empty observation at step={step_idx}")
            break
        if is_terminal_obs(obs_text):
            print(f"[DONE] terminal observation reached at step={step_idx}")
            break

        if args.refresh_legal_actions_each_step:
            legal_actions = load_legal_actions(args.legal_actions_file, args.legal_actions_url)

        status = load_status(args.status_url)
        context_before = extract_strategy_context(obs_text, status=status)
        controller_preview = build_controller_summary(controller_state, step_idx, context_before)
        current_phase = str(controller_preview.get("phase", ""))
        recent_history = (
            workspace.load_recent_history(args.history_window)
            if workspace is not None
            else history[-args.history_window:]
        )

        if (not args.disable_opponent_belief) and should_refresh_belief(
            current_opponent_belief,
            step_idx=step_idx,
            current_phase=current_phase,
        ):
            current_opponent_belief = infer_opponent_belief(
                policy_client,
                args.opponent_model,
                obs_text,
                context=context_before,
                history=recent_history,
                current_phase=current_phase,
                step_idx=step_idx,
                refresh_steps=args.opponent_refresh_steps,
            )
            opponent_history.append(current_opponent_belief)
        elif args.disable_opponent_belief:
            current_opponent_belief = None

        if (not args.disable_directive) and should_refresh_directive(
            current_strategy_directive,
            step_idx=step_idx,
            current_phase=current_phase,
        ):
            strategic_retrieval = retrieve_strategy_docs(
                obs_text,
                legal_actions=legal_actions,
                history=recent_history,
                context=context_before,
                db_path=args.rag_db_path or None,
                corpus_path=args.rag_corpus_path or None,
                reflection_memory_path=effective_reflection_memory_path,
                topk=effective_rag_topk,
            )
            current_strategy_directive = infer_strategy_directive(
                policy_client,
                args.strategy_model,
                obs_text,
                context=context_before,
                current_phase=current_phase,
                history=recent_history,
                opponent_belief=current_opponent_belief or {},
                strategy_brief=build_prompt_strategy_brief(strategic_retrieval),
                previous_directive=current_strategy_directive,
                step_idx=step_idx,
                refresh_steps=args.strategy_refresh_steps,
            )
            strategy_history.append(current_strategy_directive)
        elif args.disable_directive:
            current_strategy_directive = None

        if workspace is not None:
            workspace.persist_pre_step(
                step_idx=step_idx,
                obs_text=obs_text,
                status=status,
                legal_actions=legal_actions,
                context=context_before,
                controller_summary=controller_preview,
                strategy_directive=current_strategy_directive,
                opponent_belief=current_opponent_belief,
                recent_history=recent_history,
            )
        state_snapshot_text = workspace.load_current_state_text() if workspace is not None else ""

        if args.mode == "skills":
            result = choose_action_with_skills(
                policy_client=policy_client,
                policy_model=args.policy_model,
                obs_text=obs_text,
                topk=args.topk,
                legal_actions=legal_actions,
                history=recent_history,
                obs_url=args.obs_url,
                legal_actions_url=args.legal_actions_url,
                status_url=args.status_url,
                starwm_base=args.starwm_base,
                starwm_key=args.starwm_api_key,
                starwm_model=args.starwm_model,
                wm_horizon_seconds=args.wm_horizon_seconds,
                enabled_skills=enabled_skills,
                status=status,
                rag_db_path=args.rag_db_path or None,
                rag_corpus_path=args.rag_corpus_path or None,
                reflection_memory_path=effective_reflection_memory_path,
                rag_topk=effective_rag_topk,
                strategy_directive=current_strategy_directive,
                opponent_belief=current_opponent_belief,
                state_snapshot_text=state_snapshot_text,
            )
        elif args.mode == "skills_strict":
            result = choose_action_with_orchestrated_skills(
                policy_client=policy_client,
                policy_model=args.policy_model,
                obs_text=obs_text,
                topk=args.topk,
                legal_actions=legal_actions,
                history=recent_history,
                obs_url=args.obs_url,
                legal_actions_url=args.legal_actions_url,
                status_url=args.status_url,
                starwm_base=args.starwm_base,
                starwm_key=args.starwm_api_key,
                starwm_model=args.starwm_model,
                wm_horizon_seconds=args.wm_horizon_seconds,
                status=status,
                controller_state=controller_state,
                step_idx=step_idx,
                rag_db_path=args.rag_db_path or None,
                rag_corpus_path=args.rag_corpus_path or None,
                reflection_memory_path=effective_reflection_memory_path,
                rag_topk=effective_rag_topk,
                strategy_directive=current_strategy_directive,
                opponent_belief=current_opponent_belief,
                use_controller_gate=not args.disable_controller_gate,
                state_snapshot_text=state_snapshot_text,
            )
        else:
            result = choose_action(
                policy_client=policy_client,
                policy_model=args.policy_model,
                obs_text=obs_text,
                starwm_base=args.starwm_base,
                starwm_key=args.starwm_api_key,
                starwm_model=args.starwm_model,
                topk=args.topk,
                legal_actions=legal_actions,
                history=recent_history,
                wm_horizon_seconds=args.wm_horizon_seconds,
                status=status,
                rag_db_path=args.rag_db_path or None,
                rag_corpus_path=args.rag_corpus_path or None,
                reflection_memory_path=effective_reflection_memory_path,
                rag_topk=effective_rag_topk,
                strategy_directive=current_strategy_directive,
                opponent_belief=current_opponent_belief,
                state_snapshot_text=state_snapshot_text,
            )
        last_result = result

        chosen_action = result["chosen_action"]
        print(f"\n================ STEP {step_idx} ================\n")
        print(json.dumps(chosen_action, ensure_ascii=False, indent=2))
        print(f"\nchosen_score = {result['chosen_score']:.4f}\n")
        print(json.dumps(result["chosen_breakdown"], ensure_ascii=False, indent=2))
        if result.get("model_candidate_skill_decision") or result.get("model_final_skill_decision"):
            print("\n================ SKILL DECISION ================\n")
            print(
                json.dumps(
                    {
                        "candidate_skill_decision": result.get("model_candidate_skill_decision", {}),
                        "final_skill_decision": result.get("model_final_skill_decision", {}),
                        "orchestration_view": result.get("orchestration_view", {}),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        if result.get("tool_trace"):
            print("\n================ TOOL TRACE ================\n")
            print(json.dumps(result["tool_trace"], ensure_ascii=False, indent=2))

        apply_resp: Optional[Dict[str, Any]] = None
        if args.apply_url:
            payload = {
                "action": chosen_action,
                "meta": {
                    "chosen_score": result["chosen_score"],
                    "chosen_breakdown": result["chosen_breakdown"],
                    "step_idx": step_idx,
                },
            }
            apply_resp = safe_post_json(args.apply_url, payload)
            print("\n================ APPLY RESPONSE ================\n")
            print(json.dumps(apply_resp, ensure_ascii=False, indent=2))
            if not apply_resp.get("ok", False):
                print(f"[WARN] apply failed but loop will continue at step={step_idx}")

        step_record = {
            "step_idx": step_idx,
            "obs_before": obs_text,
            "chosen_action": chosen_action,
            "chosen_score": result["chosen_score"],
            "chosen_breakdown": result["chosen_breakdown"],
            "chosen_future_obs": result["chosen_future_obs"],
            "all_candidates": result["all_candidates"],
            "apply_response": apply_resp,
            "controller_gate": result.get("controller_gate", {}),
            "orchestration_view": result.get("orchestration_view", {}),
            "strategy_directive": current_strategy_directive or {},
            "opponent_belief": current_opponent_belief or {},
            "tool_trace": result.get("tool_trace", []),
            "model_final_raw": result.get("model_final_raw", ""),
            "model_candidate_skill_decision": result.get("model_candidate_skill_decision", {}),
            "model_final_skill_decision": result.get("model_final_skill_decision", {}),
            "mode": args.mode,
        }
        trace.append(step_record)

        history.append(
            {
                "action_text": chosen_action.get("action_text", ""),
                "score": result["chosen_score"],
                "apply_response": apply_resp,
            }
        )
        if workspace is not None:
            workspace.append_action(
                step_idx=step_idx,
                action=chosen_action,
                score=result["chosen_score"],
                apply_response=apply_resp,
            )

        status_after: Optional[Dict[str, Any]] = None
        context_after: Optional[Dict[str, Any]] = None
        controller_after: Optional[Dict[str, Any]] = None
        next_obs: Optional[str] = None
        if step_idx >= args.max_steps - 1:
            pass
        else:
            next_obs = maybe_extract_obs_from_apply_response(apply_resp)
            if next_obs is None:
                if args.obs_url:
                    if args.sleep_seconds > 0:
                        time.sleep(args.sleep_seconds)
                    next_obs = load_obs(None, args.obs_url)
                elif args.obs_file:
                    if args.sleep_seconds > 0:
                        time.sleep(args.sleep_seconds)
                    next_obs = load_obs(args.obs_file, None)

            if next_obs is not None:
                status_after = load_status(args.status_url)
                context_after = extract_strategy_context(next_obs, status=status_after)
                controller_state = register_dispatched_action(
                    controller_state,
                    action_text=chosen_action.get("action_text", ""),
                    step_idx=step_idx,
                    context_before=context_before,
                    context_after=context_after,
                    outcome=apply_resp,
                )
                controller_after = build_controller_summary(controller_state, step_idx + 1, context_after)
                trace[-1]["controller_after"] = controller_after
                obs_text = next_obs

        if workspace is not None:
            workspace.persist_post_step(
                step_idx=step_idx,
                chosen_action=chosen_action,
                chosen_score=result["chosen_score"],
                apply_response=apply_resp,
                next_obs_text=next_obs,
                status_after=status_after,
                context_after=context_after,
                controller_after=controller_after,
                strategy_directive=current_strategy_directive,
                opponent_belief=current_opponent_belief,
                trace_record=trace[-1],
                recent_history_limit=args.history_window,
            )

        if step_idx >= args.max_steps - 1:
            break
        if next_obs is None:
            print(f"[DONE] no next observation available after step={step_idx}")
            break

    final_status = load_status(args.status_url)

    if args.enable_reflection and trace and not args.disable_strategy_rag:
        reflection_result = generate_episode_reflection(
            policy_client,
            args.critic_model,
            trace,
            final_status=final_status,
            strategy_history=strategy_history,
            opponent_history=opponent_history,
            max_lessons=args.reflection_max_lessons,
        )
        reflection_write = append_reflection_lessons(
            reflection_result.get("lessons", []),
            memory_path=effective_reflection_memory_path,
            db_path=args.rag_db_path or None,
            corpus_path=args.rag_corpus_path or None,
        )
        print("\n================ REFLECTION ================\n")
        print(json.dumps(reflection_result, ensure_ascii=False, indent=2))

    if args.save_trace_json:
        with open(args.save_trace_json, "w", encoding="utf-8") as f:
            json.dump(trace, f, ensure_ascii=False, indent=2)

    if args.save_json and last_result is not None:
        summary = {
            "final_step": trace[-1]["step_idx"] if trace else None,
            "trace_len": len(trace),
            "last_result": last_result,
            "skill_decision_summary": summarize_skill_decisions(trace),
            "strategy_history": strategy_history,
            "opponent_history": opponent_history,
            "reflection_result": reflection_result,
            "reflection_write": reflection_write,
            "final_status": final_status,
            "state_workspace": str(workspace.root) if workspace is not None else "",
        }
        with open(args.save_json, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)

    if workspace is not None:
        workspace.finalize(
            trace=trace,
            strategy_history=strategy_history,
            opponent_history=opponent_history,
            reflection_result=reflection_result,
            reflection_write=reflection_write,
            final_status=final_status,
        )


if __name__ == "__main__":
    main()
