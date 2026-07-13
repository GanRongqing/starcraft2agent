"""
SC2 skills layer.

Wraps the existing BurnySC2 adapter (default: http://127.0.0.1:9000)
and StarWM service (default: http://127.0.0.1:8000) into reusable server-side skills.
"""

from __future__ import annotations

import os
import re
import time
from typing import Any, Dict, List, Optional

import requests

from sc2_strategy import (
    build_prompt_strategy_brief,
    extract_strategy_context,
    rerank_scored_actions,
    retrieve_strategy_docs,
)


ADAPTER_BASE = os.getenv("SC2_ADAPTER_BASE", "http://127.0.0.1:9000").rstrip("/")
STARWM_BASE = os.getenv("SC2_STARWM_BASE", "http://127.0.0.1:8000").rstrip("/")
STARWM_API_KEY = os.getenv("SC2_STARWM_API_KEY", "EMPTY")
STARWM_MODEL = os.getenv("SC2_STARWM_MODEL", "starwm")
STRATEGY_RAG_DB_PATH = os.getenv("SC2_STRATEGY_RAG_DB", "")
STRATEGY_RAG_CORPUS_PATH = os.getenv("SC2_STRATEGY_RAG_CORPUS", "")
STRATEGY_RAG_TOPK = int(os.getenv("SC2_STRATEGY_RAG_TOPK", "3"))


DEFAULT_RESOURCE_SNAPSHOT: Dict[str, int] = {
    "minerals": 0,
    "vespene": 0,
    "supply_used": 0,
    "supply_cap": 0,
    "supply_left": 0,
    "workers": 0,
    "army_supply": 0,
    "townhalls": 0,
    "idle_townhalls": 0,
}


def _get_json(url: str, timeout: float = 120.0) -> Dict[str, Any]:
    r = requests.get(url, timeout=timeout)
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object from {url}, got: {type(data)}")
    return data


def _get_text(url: str, timeout: float = 120.0) -> str:
    r = requests.get(url, timeout=timeout)
    r.raise_for_status()
    return r.text


def _post_json(url: str, payload: Dict[str, Any], timeout: float = 60.0) -> Dict[str, Any]:
    r = requests.post(url, json=payload, timeout=timeout)
    try:
        data = r.json()
    except Exception:
        data = {"raw_text": r.text}
    return {
        "ok": r.status_code < 400,
        "http_status": r.status_code,
        "data": data,
    }


def _normalize_action_label(text: str) -> str:
    return " ".join(str(text).strip().split())


def get_status() -> Dict[str, Any]:
    return _get_json(f"{ADAPTER_BASE}/status")


def get_obs_verbose() -> str:
    return _get_text(f"{ADAPTER_BASE}/obs")


def get_obs_runtime() -> str:
    """
    Runtime-optimized observation profile.
    Keeps only the sections most useful for fast decision-making.
    """
    obs = get_obs_verbose()
    keep_sections = [
        "Info",
        "Resources",
        "Production",
        "Visible Hostiles",
        "Derived Signals",
        "Recent Events",
        "Recent Executor State",
    ]
    out: List[str] = []
    current_name: Optional[str] = None
    current_lines: List[str] = []

    def flush() -> None:
        if current_name in keep_sections:
            out.append(f"[{current_name}]")
            out.extend(current_lines)
            out.append("")

    for line in obs.splitlines():
        if line.startswith("[") and line.endswith("]"):
            flush()
            current_name = line[1:-1]
            current_lines = []
        else:
            current_lines.append(line)
    flush()
    return "\n".join(out).strip()


def get_legal_actions() -> List[str]:
    r = requests.get(f"{ADAPTER_BASE}/legal_actions", timeout=20)
    r.raise_for_status()
    data = r.json()
    if isinstance(data, list):
        return [str(x) for x in data]
    raise ValueError(f"Unexpected legal_actions payload: {type(data)}")


def get_resource_snapshot() -> Dict[str, Any]:
    raw = get_status().get("resource_snapshot", {})
    if not isinstance(raw, dict):
        raw = {}
    out = dict(DEFAULT_RESOURCE_SNAPSHOT)
    for key in out:
        value = raw.get(key, out[key])
        try:
            out[key] = int(value)
        except Exception:
            out[key] = out[key]
    return out


def get_derived_signals() -> Dict[str, Any]:
    return get_status().get("derived_signals", {})


def get_recent_events() -> List[str]:
    events = get_status().get("recent_events", [])
    if isinstance(events, list):
        return [str(x) for x in events]
    return []


def get_env_score() -> Dict[str, Any]:
    status = get_status()
    return {
        "env_score_summary": status.get("env_score_summary", []),
        "env_score_flat": status.get("env_score_flat", {}),
    }


def apply_action(action: Dict[str, Any]) -> Dict[str, Any]:
    return _post_json(f"{ADAPTER_BASE}/apply", {"action": action})


def reset_game() -> Dict[str, Any]:
    resp = _post_json(f"{ADAPTER_BASE}/reset", {})
    if isinstance(resp.get("data"), dict):
        out = dict(resp["data"])
        out.setdefault("ok", resp.get("ok", False))
        out["http_status"] = resp.get("http_status")
        return out
    return resp


def validate_action(action_text: str) -> Dict[str, Any]:
    legal_actions = get_legal_actions()
    if action_text in legal_actions:
        return {
            "is_legal": True,
            "matched_action": action_text,
            "legal_actions": legal_actions,
        }

    normalized_target = _normalize_action_label(action_text)
    for legal in legal_actions:
        if _normalize_action_label(legal) == normalized_target:
            return {
                "is_legal": True,
                "matched_action": legal,
                "legal_actions": legal_actions,
            }

    return {
        "is_legal": False,
        "matched_action": None,
        "legal_actions": legal_actions,
    }


def wait_for_macro_step(timeout_s: float = 120.0, poll_interval_s: float = 0.5) -> Dict[str, Any]:
    """
    Poll status until the adapter reports that it is waiting for the next command.
    """
    t0 = time.time()
    last: Dict[str, Any] = {}
    while time.time() - t0 < timeout_s:
        last = get_status()
        if last.get("ended"):
            return {
                "ok": True,
                "done": True,
                "reason": "game_ended",
                "status": last,
            }
        if last.get("waiting_for_command") and (last.get("pending_queue", 0) == 0):
            return {
                "ok": True,
                "done": True,
                "reason": "macro_step_finished",
                "status": last,
            }
        time.sleep(poll_interval_s)
    return {
        "ok": False,
        "done": False,
        "reason": "timeout",
        "status": last,
    }


def build_starwm_prompt(obs_text: str, action_text: str) -> str:
    context = extract_strategy_context(obs_text)
    retrieved = retrieve_strategy_docs(
        obs_text,
        legal_actions=[action_text],
        context=context,
        db_path=STRATEGY_RAG_DB_PATH or None,
        corpus_path=STRATEGY_RAG_CORPUS_PATH or None,
        topk=STRATEGY_RAG_TOPK,
    )
    strategy_brief = build_prompt_strategy_brief(retrieved)
    return f"""
### Role
You are the StarCraft II world model.

### Current Observation
{obs_text}

### Candidate Action
- {action_text}

### Retrieved Strategic Memory
{strategy_brief}

### Task
Predict the short-horizon future observation after executing this action.

### Output Format
Return only a structured future observation with sections such as:
[Info]
[Resources]
[Production]
[Visible Hostiles]
[Recent Executor State]
""".strip()


def _call_starwm(prompt: str, max_tokens: int = 1200) -> str:
    url = f"{STARWM_BASE}/v1/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {STARWM_API_KEY}",
    }
    payload = {
        "model": STARWM_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.2,
        "max_tokens": max_tokens,
    }
    r = requests.post(url, headers=headers, json=payload, timeout=180)
    r.raise_for_status()
    data = r.json()
    return data["choices"][0]["message"]["content"]


def simulate_candidates(obs_text: str, actions: List[str]) -> Dict[str, Any]:
    preds: List[Dict[str, Any]] = []
    for a in actions:
        future_obs = _call_starwm(build_starwm_prompt(obs_text, a))
        preds.append({
            "action_text": a,
            "predicted_obs": future_obs,
        })
    return {"predictions": preds}


def _strip_reasoning_artifacts(text: str) -> str:
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.S | re.I).strip()
    if "[Info]" in cleaned:
        cleaned = cleaned[cleaned.find("[Info]"):].strip()
    return cleaned


def _section_text(obs_text: str, name: str) -> str:
    pattern = re.compile(rf"\[{re.escape(name)}\]\s*(.*?)(?=\n\[[^\n]+\]|\Z)", re.S)
    match = pattern.search(obs_text)
    return match.group(1).strip() if match else ""


def _extract_int(pattern: str, text: str, default: int = 0) -> int:
    match = re.search(pattern, text, re.I)
    return int(match.group(1)) if match else default


def _extract_bool(label: str, text: str, default: Optional[bool] = None) -> Optional[bool]:
    match = re.search(rf"{re.escape(label)}:\s*(true|false)", text, re.I)
    if not match:
        return default
    return match.group(1).lower() == "true"


def _extract_token(label: str, text: str, default: str = "") -> str:
    match = re.search(rf"{re.escape(label)}:\s*([^\n]+)", text, re.I)
    return match.group(1).strip().lower() if match else default


def _count_dash_lines(block: str) -> int:
    return sum(1 for line in block.splitlines() if line.strip().startswith("-"))


def score_future_state(pred_obs: str) -> Dict[str, Any]:
    """
    Deterministic future-state scorer tuned for the adapter's structured observation.
    It prefers healthy macro growth, low supply-block risk, and safety near the base.
    """
    cleaned = _strip_reasoning_artifacts(pred_obs)
    text = cleaned.lower()
    resources_block = _section_text(cleaned, "Resources")
    info_block = _section_text(cleaned, "Info")
    production_block = _section_text(cleaned, "Production")
    hostiles_block = _section_text(cleaned, "Visible Hostiles")
    derived_block = _section_text(cleaned, "Derived Signals")
    queue_block = _section_text(cleaned, "Queue")

    minerals = _extract_int(r"Minerals:\s*(\d+)", resources_block or info_block)
    vespene = _extract_int(r"Vespene:\s*(\d+)", resources_block or info_block)
    supply_used = _extract_int(r"SupplyUsed:\s*(\d+)", resources_block)
    supply_cap = _extract_int(r"SupplyCap:\s*(\d+)", resources_block)
    if supply_used == 0 and supply_cap == 0:
        supply_used = _extract_int(r"Supply:\s*(\d+)\s*/\s*\d+", resources_block or info_block)
        supply_cap = _extract_int(r"Supply:\s*\d+\s*/\s*(\d+)", resources_block or info_block)
    supply_left = _extract_int(r"SupplyLeft:\s*(\d+)", resources_block)
    if supply_left == 0 and supply_cap >= supply_used:
        supply_left = max(0, supply_cap - supply_used)
    army_supply = _extract_int(r"ArmySupply:\s*(\d+)", resources_block or info_block)
    workers = _extract_int(r"Workers:\s*(\d+)", resources_block or info_block)
    townhalls = _extract_int(r"Townhalls:\s*(\d+)", resources_block or info_block)
    idle_townhalls = _extract_int(r"IdleTownhalls:\s*(\d+)", resources_block or info_block)
    scvs_pending = _extract_int(r"SCVsPending:\s*(\d+)", production_block)
    enemy_visible_total = _extract_int(r"EnemyVisibleTotal:\s*(\d+)", hostiles_block)
    if enemy_visible_total == 0:
        enemy_visible_total = _count_dash_lines(hostiles_block)
    queue_count = _count_dash_lines(queue_block)

    supply_block_risk = _extract_token("SupplyBlockRisk", derived_block, default="")
    worker_production_idle = _extract_bool("WorkerProductionIdle", derived_block, default=None)
    under_attack_now = _extract_bool("UnderAttackNow", derived_block, default=None)
    enemy_near_base = _extract_bool("EnemyNearBase", derived_block, default=None)
    enemy_army_visible = _extract_int(r"EnemyArmyVisible:\s*(\d+)", derived_block)
    defense_urgency = _extract_token("DefenseUrgency", derived_block, default="")
    mineral_float_high = _extract_bool("MineralFloatHigh", derived_block, default=None)
    gas_float_high = _extract_bool("GasFloatHigh", derived_block, default=None)
    need_more_barracks = _extract_bool("NeedMoreBarracks", derived_block, default=None)

    score = 0.0
    score += 0.18 * workers
    score += 0.45 * army_supply
    score += 1.25 * townhalls
    score += 0.05 * scvs_pending
    score += 0.12 * queue_count
    score -= max(0, idle_townhalls - 1) * 0.5
    score -= max(0, minerals - 1200) * 0.01
    score -= max(0, vespene - 900) * 0.015
    score -= 0.6 * enemy_visible_total
    score -= 0.35 * enemy_army_visible

    if supply_block_risk == "low":
        score += 2.0
    elif supply_block_risk == "medium":
        score -= 2.5
    elif supply_block_risk == "high":
        score -= 8.0
    elif "supply_block_risk: low" in text:
        score += 2.0
    elif "supply_block_risk: high" in text:
        score -= 8.0

    if worker_production_idle is False:
        score += 1.5
    elif worker_production_idle is True:
        score -= 4.0
    elif "worker_production_idle: false" in text:
        score += 1.5
    elif "worker_production_idle: true" in text:
        score -= 4.0

    if enemy_near_base is True:
        score -= 5.0
    elif enemy_near_base is False:
        score += 0.5
    elif "enemy_near_base: true" in text:
        score -= 5.0

    if under_attack_now is True:
        score -= 6.0
    elif under_attack_now is False:
        score += 0.5

    if defense_urgency == "low":
        score += 1.0
    elif defense_urgency == "medium":
        score -= 1.0
    elif defense_urgency == "high":
        score -= 4.0

    if supply_left <= 0:
        score -= 12.0
    elif supply_left <= 2:
        score -= 6.0
    elif supply_left <= 4:
        score -= 2.0

    if mineral_float_high is True:
        score -= 2.5
    elif mineral_float_high is False and minerals <= 600:
        score += 0.5

    if gas_float_high is True:
        score -= 1.5

    if need_more_barracks is True:
        score -= 0.8

    return {
        "total_score": score,
        "raw_text": pred_obs,
        "normalized_text": cleaned,
        "breakdown": {
            "minerals": minerals,
            "vespene": vespene,
            "supply_used": supply_used,
            "supply_cap": supply_cap,
            "supply_left": supply_left,
            "workers": workers,
            "army_supply": army_supply,
            "townhalls": townhalls,
            "idle_townhalls": idle_townhalls,
            "scvs_pending": scvs_pending,
            "queue_count": queue_count,
            "enemy_visible_total": enemy_visible_total,
            "supply_block_risk": supply_block_risk,
            "worker_production_idle": worker_production_idle,
            "under_attack_now": under_attack_now,
            "enemy_near_base": enemy_near_base,
            "enemy_army_visible": enemy_army_visible,
            "defense_urgency": defense_urgency,
            "mineral_float_high": mineral_float_high,
            "gas_float_high": gas_float_high,
            "need_more_barracks": need_more_barracks,
        },
    }


def get_strategy_retrieval(
    obs_text: str,
    legal_actions: Optional[List[str]] = None,
    history: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    context = extract_strategy_context(obs_text)
    retrieved = retrieve_strategy_docs(
        obs_text,
        legal_actions=legal_actions,
        history=history,
        context=context,
        db_path=STRATEGY_RAG_DB_PATH or None,
        corpus_path=STRATEGY_RAG_CORPUS_PATH or None,
        topk=STRATEGY_RAG_TOPK,
    )
    return {
        "context": context,
        "retrieved": retrieved,
        "strategy_brief": build_prompt_strategy_brief(retrieved),
    }


def rerank_candidate_predictions(
    current_obs_text: str,
    predictions: List[Dict[str, Any]],
    history: Optional[List[Dict[str, Any]]] = None,
    legal_actions: Optional[List[str]] = None,
) -> Dict[str, Any]:
    scored_rows: List[Dict[str, Any]] = []
    for item in predictions:
        score_detail = score_future_state(str(item.get("predicted_obs", "")))
        scored_rows.append(
            {
                "action_text": str(item.get("action_text", "")),
                "predicted_obs": str(item.get("predicted_obs", "")),
                "score": float(score_detail.get("total_score", 0.0)),
                "score_detail": score_detail,
            }
        )

    ranked = rerank_scored_actions(
        scored_rows,
        current_obs_text=current_obs_text,
        history=history,
        legal_actions=legal_actions,
        db_path=STRATEGY_RAG_DB_PATH or None,
        corpus_path=STRATEGY_RAG_CORPUS_PATH or None,
        rag_topk=STRATEGY_RAG_TOPK,
        score_key="score",
        action_key="action_text",
    )
    return {
        "context": ranked["context"],
        "retrieved": ranked["retrieved"],
        "ranked_candidates": ranked["ranked"],
    }


SKILL_REGISTRY = {
    "get_status": get_status,
    "get_obs_verbose": get_obs_verbose,
    "get_obs_runtime": get_obs_runtime,
    "get_legal_actions": get_legal_actions,
    "get_resource_snapshot": get_resource_snapshot,
    "get_derived_signals": get_derived_signals,
    "get_recent_events": get_recent_events,
    "get_env_score": get_env_score,
    "apply_action": apply_action,
    "reset_game": reset_game,
    "validate_action": validate_action,
    "wait_for_macro_step": wait_for_macro_step,
    "simulate_candidates": simulate_candidates,
    "score_future_state": score_future_state,
    "get_strategy_retrieval": get_strategy_retrieval,
    "rerank_candidate_predictions": rerank_candidate_predictions,
}
