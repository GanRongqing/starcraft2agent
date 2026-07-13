#!/usr/bin/env python3
"""
SC2 Agent Quick Eval — hard_marine_flood_v1 with terminal_cleanup + rebuild + supply_infrastructure.
"""
from __future__ import annotations

import os; os.environ.setdefault("PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION", "python")
import json, os, signal, subprocess, sys, time, traceback
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent
_sc2path_candidates = [
    os.environ.get("SC2PATH", ""),
    str(ROOT / ".." / "StarCraftII"),
    "/root/StarCraftII",
    "/root/autodl-tmp/StarCraftII",
]
SC2PATH = None
for _cand in _sc2path_candidates:
    if not _cand:
        continue
    try:
        if Path(_cand).exists():
            SC2PATH = Path(_cand).resolve()
            break
    except PermissionError:
        pass  # can't read this path, try next
if SC2PATH is None:
    SC2PATH = Path(_sc2path_candidates[1]).resolve()
    print(f"[init] WARNING: SC2 not found at candidates, using {SC2PATH}")
ADAPTER_PORT = 9000
ADAPTER_BASE = f"http://127.0.0.1:{ADAPTER_PORT}"

# Used after adapter is confirmed running
import requests  # noqa: E402

# ── wait helpers ──────────────────────────────────────────────────
def _wait_http(timeout_s: float = 300, proc: Optional[subprocess.Popen] = None) -> Dict[str, Any]:
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(f"Adapter process died (exit code {proc.returncode}) — check adapter stderr log")
        try:
            r = requests.get(f"{ADAPTER_BASE}/status", timeout=5)
            data = r.json()
            if data.get("started") and data.get("waiting_for_command"):
                return data
            if int(time.time() - t0) % 30 == 0:
                status_note = data.get("last_executor_note", "") or "waiting for game"
                print(f"[adapter] still waiting... ({int(time.time() - t0)}s elapsed, status: {status_note[:80]})")
        except Exception:
            if int(time.time() - t0) % 30 == 0:
                print(f"[adapter] still waiting... ({int(time.time() - t0)}s elapsed, server not reachable yet)")
        time.sleep(2)
    raise RuntimeError(f"Adapter not ready after {timeout_s}s")

def _wait_apply(timeout_s: float = 30) -> Dict[str, Any]:
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        try:
            r = requests.get(f"{ADAPTER_BASE}/status", timeout=5)
            data = r.json()
            if data.get("waiting_for_command") and data.get("pending_queue", 0) == 0:
                return data
            if data.get("ended"):
                return data
        except Exception:
            pass
        time.sleep(0.3)
    return {}


# ═══════════════════════════════════════════════════════════════════
# Strategy Profiles & Helpers
# ═══════════════════════════════════════════════════════════════════

STRATEGY_PROFILES: Dict[str, Dict[str, Any]] = {
    "marine_rush": {
        "targets": {"barracks": 4, "bunker": 0, "refinery": 0, "factory": 0, "hellion": 0, "command_center": 1},
        "caps": {"bunker": 0, "refinery": 0, "factory": 0, "command_center": 1},
        "commit": {"min_marine": 12, "min_hellion": 0, "min_effective_power": 12, "fallback_marine": 18, "fallback_min_step": 0},
        "supply": {"precommit_supply_left_threshold": 4, "high_production_supply_left_threshold": 6, "committed_supply_left_threshold": 2},
    },
    "medium_timing": {
        "targets": {"barracks": 3, "bunker": 1, "refinery": 1, "factory": 1, "hellion": 4, "command_center": 1},
        "caps": {"bunker": 2, "refinery": 1, "factory": 1, "command_center": 1},
        "commit": {"min_marine": 14, "min_hellion": 2, "min_effective_power": 18, "tech_failed_rescue_step": 360, "tech_failed_rescue_marine": 24, "fallback_marine": 22, "fallback_min_step": 420},
        "supply": {"precommit_supply_left_threshold": 4, "high_production_supply_left_threshold": 6, "committed_supply_left_threshold": 3},
        "defend_cooldown": 14,
    },
    "medium_marine_rescue": {
        "targets": {"barracks": 3, "bunker": 1, "refinery": 0, "factory": 0, "hellion": 0, "command_center": 1},
        "caps": {"bunker": 2, "refinery": 0, "factory": 0, "command_center": 1},
        "commit": {"min_marine": 14, "min_hellion": 0, "min_effective_power": 18, "tech_failed_rescue_step": 360, "tech_failed_rescue_marine": 24, "fallback_marine": 22, "fallback_min_step": 420},
        "supply": {"precommit_supply_left_threshold": 4, "high_production_supply_left_threshold": 6, "committed_supply_left_threshold": 3},
        "defend_cooldown": 14,
    },
    "medium_mixed_timing": {
        "targets": {"barracks": 3, "bunker": 1, "refinery": 1, "factory": 1, "hellion": 4, "command_center": 1},
        "caps": {"bunker": 2, "refinery": 1, "factory": 1, "command_center": 1},
        "commit": {"min_marine": 14, "min_hellion": 2, "min_effective_power": 18, "tech_failed_rescue_step": 360, "tech_failed_rescue_marine": 24, "fallback_marine": 22, "fallback_min_step": 420},
        "supply": {"precommit_supply_left_threshold": 4, "high_production_supply_left_threshold": 6, "committed_supply_left_threshold": 3},
        "defend_cooldown": 14,
    },
    "medium_mixed_timing_v2": {
        "targets": {"barracks": 3, "bunker": 1, "refinery": 1, "factory": 1, "hellion": 2, "command_center": 1},
        "caps": {"bunker": 2, "refinery": 1, "factory": 1, "command_center": 1},
        "commit": {"min_marine": 22, "min_hellion": 2, "min_effective_power": 25, "tech_failed_rescue_step": 360, "tech_failed_rescue_marine": 30, "fallback_marine": 34, "fallback_min_step": 430},
        "supply": {"critical_supply_left_threshold": 1, "precommit_supply_left_threshold": 6, "high_production_supply_left_threshold": 8, "committed_supply_left_threshold": 3},
        "defend_cooldown": 14,
    },
    "medium_mixed_timing_v3": {
        "targets": {"barracks": 4, "bunker": 1, "refinery": 1, "factory": 1, "hellion": 2, "command_center": 1},
        "caps": {"bunker": 2, "refinery": 1, "factory": 1, "command_center": 1},
        "commit": {"min_marine": 30, "min_hellion": 2, "min_effective_power": 33, "tech_failed_rescue_step": 380, "tech_failed_rescue_marine": 34, "fallback_marine": 38, "fallback_min_step": 440},
        "supply": {"critical_supply_left_threshold": 1, "precommit_supply_left_threshold": 6, "high_production_supply_left_threshold": 8, "committed_supply_left_threshold": 3},
        "defend_cooldown": 14,
    },
    "hard_marine_flood_v1": {
        "targets": {"barracks": 6, "bunker": 2, "refinery": 0, "factory": 0, "hellion": 0, "command_center": 1},
        "caps": {"bunker": 2, "refinery": 0, "factory": 0, "command_center": 1},
        "commit": {"min_marine": 48, "min_hellion": 0, "min_effective_power": 48, "tech_failed_rescue_step": 420, "tech_failed_rescue_marine": 44, "fallback_marine": 50, "fallback_min_step": 480},
        "supply": {"critical_supply_left_threshold": 1, "precommit_supply_left_threshold": 8, "high_production_supply_left_threshold": 10, "committed_supply_left_threshold": 4},
        "defend_cooldown": 14,
    },
}


def is_hard_crisis(context: Dict[str, Any]) -> bool:
    return bool(context.get("under_attack_now")) and bool(context.get("enemy_near_base"))

def is_soft_pressure(context: Dict[str, Any]) -> bool:
    return (bool(context.get("enemy_near_base")) or bool(context.get("enemy_near"))) and not is_hard_crisis(context)

def compute_effective_army_power(context: Dict[str, Any]) -> float:
    return int(context.get("marine_count", 0) or 0) + 1.5 * int(context.get("hellion_count", 0) or 0)

def should_build_supply_proactively(context: Dict[str, Any], profile: Dict[str, Any], *, committed: bool = False) -> bool:
    supply_left = int(context.get("supply_left", 0) or 0)
    supply_cap = int(context.get("supply_cap", 0) or 0)
    barracks_total = int(context.get("barracks_total", 0) or 0)
    pending_supply = int(context.get("pending_supply_depots", 0) or 0)
    if supply_cap >= 200: return False
    supply_cfg = profile.get("supply", {})
    if committed:
        return pending_supply == 0 and supply_left <= supply_cfg.get("committed_supply_left_threshold", 2)
    threshold = supply_cfg.get("precommit_supply_left_threshold", 4)
    if pending_supply == 0 and supply_left <= threshold: return True
    if pending_supply <= 1 and barracks_total >= 3 and supply_left <= supply_cfg.get("high_production_supply_left_threshold", 6): return True
    return False


# ── Terminal cleanup helper ─────────────────────────────
def should_use_terminal_structure_cleanup(context: Dict[str, Any]) -> bool:
    visible_structs = int(context.get("visible_enemy_structure_count", 0) or 0)
    marine_count = int(context.get("marine_count", 0) or 0)
    hellion_count = int(context.get("hellion_count", 0) or 0)
    return visible_structs > 0 and (marine_count + hellion_count) > 0


# ── Committed supply infrastructure helper ────────────
def should_use_committed_supply_infrastructure_mode(context: Dict[str, Any], _profile: Dict[str, Any]) -> bool:
    """v2.1: emergency / near-emergency only — prevent depot-spam overbuild."""
    supply_used = int(context.get("supply_used", 0) or 0)
    supply_cap = int(context.get("supply_cap", 0) or 0)
    supply_left = int(context.get("supply_left", 0) or 0)
    pending_supply = int(context.get("pending_supply_depots", 0) or 0)
    cap_collapsing = supply_cap <= 40
    cap_damaged_and_low_buffer = supply_cap <= 80 and supply_left <= 6
    immediate_block = supply_left <= 2
    buffer_critical = supply_cap < supply_used + 8
    return pending_supply < 2 and (cap_collapsing or cap_damaged_and_low_buffer or immediate_block or buffer_critical)


def choose_committed_supply_infrastructure_action(
    context: Dict[str, Any],
    legal_actions_raw: Optional[List[str]],
    legal_actions: List[str],
) -> Optional[Tuple[str, str]]:
    """v2: legal depot + synthesized depot fallback when legal enumeration is incomplete."""
    actions = list(legal_actions_raw or legal_actions)
    for a in actions:
        s = str(a).lower()
        if "supply" in s and "depot" in s:
            return a, "committed:infrastructure:supply_depot"

    # v2: direct synth fallback if legal enumeration missed it
    minerals = int(context.get("minerals", 0) or 0)
    workers = int(context.get("workers", context.get("scv_count", 0)) or 0)
    pending_supply = int(context.get("pending_supply_depots", 0) or 0)
    if minerals >= 100 and workers > 0 and pending_supply < 6:
        return (
            "Build 1 Supply Depot near the main base",
            "committed:infrastructure:supply_depot_synth"
        )
    return None


# ── Committed rebuild mode helper ───────────────────────
def choose_committed_rebuild_action(
    context: Dict[str, Any],
    legal_actions_raw: Optional[List[str]],
    legal_actions: List[str],
    profile: Optional[Dict[str, Any]] = None,
) -> Optional[Tuple[str, str]]:
    actions = list(legal_actions_raw or legal_actions)
    def _find(*keywords):
        for a in actions:
            s = str(a).lower()
            if all(k in s for k in keywords):
                return a
        return None
    supply_left = int(context.get("supply_left", 0) or 0)
    pending_supply = int(context.get("pending_supply_depots", 0) or 0)
    barracks_total = int(context.get("barracks_total", 0) or 0)
    idle_barracks = int(context.get("idle_barracks", 0) or 0)
    supply_cap = int(context.get("supply_cap", 0) or 0)
    cfg_supply_threshold = 4; cfg_target_rax = 6
    if profile and isinstance(profile, dict):
        cfg_supply_threshold = profile.get("supply", {}).get("committed_supply_left_threshold", 4)
        cfg_target_rax = profile.get("targets", {}).get("barracks", 6)
    if supply_left <= max(2, cfg_supply_threshold) and pending_supply < 3 and supply_cap < 200:
        act = _find("supply", "depot")
        if act: return act, "committed:rebuild:supply"
    act = _find("train", "marine")
    if act and idle_barracks > 0: return act, "committed:rebuild:train_marine"
    if barracks_total < cfg_target_rax:
        act = _find("build", "barracks")
        if act: return act, "committed:rebuild:barracks"
    act = _find("train", "scv")
    if act: return act, "committed:rebuild:train_scv"
    # v2: all-in terminal cleanup before rally (prevents rally trap when structures visible)
    marine_count = int(context.get("marine_count", 0) or 0)
    hellion_count = int(context.get("hellion_count", 0) or 0)
    if should_use_terminal_structure_cleanup(context) and (marine_count + hellion_count) > 0:
        return (
            "Attack visible enemy structures at the enemy base objective with the standing army",
            "committed:rebuild:all_in_terminal_cleanup"
        )
    act = _find("rally") or _find("regroup") or _find("scout")
    if act: return act, "committed:rebuild:rally"
    return None


# ── Profile-driven pre-commit tech path helper ───────────────
def choose_precommit_tech_action(*, context: Dict[str, Any], filtered: List[str], profile: Dict[str, Any]) -> Dict[str, Any]:
    from sc2_strategy import infer_action_family
    def _find(predicate):
        for a in filtered:
            if predicate(a): return a
        return None
    filtered_lower = [a.lower() for a in filtered]
    refinery_legal = any("refinery" in a or "vespene geyser" in a for a in filtered_lower)
    factory_legal = any("factory" in a for a in filtered_lower)
    hellion_legal = any("hellion" in a and "train" in a for a in filtered_lower)
    tech_diag = {"legal_refinery_available": 1 if refinery_legal else 0, "legal_factory_available": 1 if factory_legal else 0,
                 "legal_hellion_available": 1 if hellion_legal else 0, "tech_refinery_chosen": 0, "tech_factory_chosen": 0,
                 "tech_hellion_chosen": 0, "missing_refinery_legal": 0, "missing_factory_legal": 0, "missing_hellion_legal": 0}
    targets = profile.get("targets", {}); caps = profile.get("caps", targets)
    supply_left = int(context.get("supply_left", 0) or 0)
    barracks_total = int(context.get("barracks_total", 0) or 0)
    refinery_total = int(context.get("refinery_total", 0) or 0)
    factory_total = int(context.get("factory_total", 0) or 0)
    hellion_count = int(context.get("hellion_count", 0) or 0)
    idle_barracks = int(context.get("idle_barracks", 0) or 0)
    bunker_total = int(context.get("bunker_total", 0) or 0)
    bunker_pending = int(context.get("bunker_pending", 0) or 0)
    bunker_combined = bunker_total + bunker_pending
    workers = int(context.get("workers", 0) or 0)
    under_attack = bool(context.get("under_attack_now"))
    t_barracks = int(targets.get("barracks", 4)); t_bunker = int(targets.get("bunker", 0))
    t_refinery = int(targets.get("refinery", 0)); t_factory = int(targets.get("factory", 0)); t_hellion = int(targets.get("hellion", 0))
    c_bunker = int(caps.get("bunker", t_bunker)); c_refinery = int(caps.get("refinery", t_refinery)); c_factory = int(caps.get("factory", t_factory))
    pending_refinery = int(context.get("pending_refinery_total", 0) or 0)
    pending_factory = int(context.get("pending_factory_total", 0) or 0)
    # forced tech
    if t_refinery > 0 and refinery_total + pending_refinery < c_refinery and refinery_legal:
        act = _find(lambda a: "refinery" in a.lower() or "vespene geyser" in a.lower())
        if act: tech_diag["tech_refinery_chosen"] = 1; return {"decision": {"action_text": act, "action_type": "BUILD", "why": "precommit:tech_refinery_forced"}, "diag": tech_diag}
    if t_factory > 0 and factory_total + pending_factory < c_factory and factory_legal:
        act = _find(lambda a: "factory" in a.lower())
        if act: tech_diag["tech_factory_chosen"] = 1; return {"decision": {"action_text": act, "action_type": "BUILD", "why": "precommit:tech_factory_forced"}, "diag": tech_diag}
    if t_hellion > 0 and hellion_count < t_hellion and hellion_legal:
        act = _find(lambda a: "hellion" in a.lower() and infer_action_family(a) == "TRAIN")
        if act: tech_diag["tech_hellion_chosen"] = 1; return {"decision": {"action_text": act, "action_type": "TRAIN", "why": "precommit:tech_hellion_forced"}, "diag": tech_diag}
    if barracks_total < t_barracks:
        act = _find(lambda a: "barracks" in a.lower() and infer_action_family(a) == "BUILD")
        if act: return {"decision": {"action_text": act, "action_type": "BUILD", "why": f"precommit:barracks_{barracks_total+1}of{t_barracks}"}, "diag": tech_diag}
    if t_bunker > 0 and bunker_combined < c_bunker and not under_attack and barracks_total >= 1:
        act = _find(lambda a: "bunker" in a.lower() and infer_action_family(a) == "BUILD")
        if act: return {"decision": {"action_text": act, "action_type": "BUILD", "why": "precommit:bunker"}, "diag": tech_diag}
    act = _find(lambda a: "marine" in a.lower() and infer_action_family(a) == "TRAIN")
    if act and idle_barracks > 0: return {"decision": {"action_text": act, "action_type": "TRAIN", "why": "precommit:marine"}, "diag": tech_diag}
    act = _find(lambda a: "scv" in a.lower() and infer_action_family(a) == "TRAIN")
    if act and workers < 45: return {"decision": {"action_text": act, "action_type": "TRAIN", "why": "precommit:scv"}, "diag": tech_diag}
    pending_supply = int(context.get("pending_supply_depots", 0) or 0)
    act = _find(lambda a: "supply depot" in a.lower() and infer_action_family(a) == "BUILD")
    if act and supply_left <= 6 and int(context.get("supply_cap", 0) or 0) < 200 and pending_supply < 2:
        return {"decision": {"action_text": act, "action_type": "BUILD", "why": "precommit:supply_late"}, "diag": tech_diag}
    if act:
        return {"decision": {"action_text": act, "action_type": "TRAIN", "why": "precommit:marine_fallback"}, "diag": tech_diag}
    return {"decision": None, "diag": tech_diag}


# ═══════════════════════════════════════════════════════════════════
# Committed Marine Rush Tactical Executor
# ═══════════════════════════════════════════════════════════════════
def choose_committed_marine_rush_action(
    *, context: Dict[str, Any], legal_actions: List[str], raw_legal_actions: Optional[List[str]] = None,
    committed_tick: int, debug: bool = False, profile: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    from sc2_strategy import infer_action_family
    marine_count = int(context.get("marine_count", 0) or 0)
    barracks_total = int(context.get("barracks_total", 0) or 0)
    idle_barracks = int(context.get("idle_barracks", 0) or 0)
    workers = int(context.get("workers", 0) or 0)
    supply_used = int(context.get("supply_used", 0) or 0)
    supply_cap = int(context.get("supply_cap", 0) or 0)
    supply_left = int(context.get("supply_left", 0) or 0)
    def _find(predicate):
        for action in legal_actions:
            if predicate(action): return action
        return None
    build_supply = _find(lambda a: "supply depot" in a.lower() and infer_action_family(a) == "BUILD")
    build_barracks = _find(lambda a: "barracks" in a.lower() and infer_action_family(a) == "BUILD")
    train_marine = _find(lambda a: "marine" in a.lower() and infer_action_family(a) == "TRAIN")
    train_scv = _find(lambda a: "scv" in a.lower() and infer_action_family(a) == "TRAIN")
    push_through = _find(lambda a: "push through" in a.lower())
    commit_attack = _find(lambda a: "attack the enemy start location" in a.lower())
    attack_base = _find(lambda a: "enemy base objective" in a.lower() or "visible enemy structures" in a.lower())
    army_reached = bool(context.get("army_reached_enemy_base"))
    structure_pressure = bool(context.get("structure_pressure_active"))
    army_near_base = int(context.get("army_near_enemy_base_count", 0) or 0)

    # P1: supply emergency
    if (supply_left <= 0 or (supply_used >= max(0, supply_cap - 1) and supply_left <= 2)) and build_supply:
        return {"action_text": build_supply, "action_type": infer_action_family(build_supply), "why": "committed:supply_emergency"}

    # ── NEW: supply infrastructure mode (before rebuild and cleanup) ──
    if profile and should_use_committed_supply_infrastructure_mode(context, profile):
        infra_result = choose_committed_supply_infrastructure_action(context, raw_legal_actions, legal_actions)
        if infra_result is not None:
            return {"action_text": infra_result[0], "action_type": infer_action_family(infra_result[0]), "why": infra_result[1]}

    # P2: attack pulse
    if (committed_tick % 4 == 0) and marine_count >= 1:
        if (army_reached or structure_pressure) and attack_base:
            return {"action_text": attack_base, "action_type": "ATTACK", "why": "committed:attack_pulse:structures"}
        if should_use_terminal_structure_cleanup(context):
            return {"action_text": "Attack visible enemy structures at the enemy base objective with the standing army", "action_type": "ATTACK", "why": "committed:attack_pulse:terminal_cleanup"}
        if army_near_base >= 1 and push_through:
            return {"action_text": push_through, "action_type": "ATTACK", "why": "committed:attack_pulse:near_push"}
        if commit_attack:
            return {"action_text": commit_attack, "action_type": "ATTACK", "why": "committed:attack_pulse:attack_move"}
        if army_reached or structure_pressure:
            return {"action_text": "Attack visible enemy structures at the enemy base objective with the standing army", "action_type": "ATTACK", "why": "committed:attack_pulse:force_structures"}
        return {"action_text": "Attack the enemy start location with the standing army", "action_type": "ATTACK", "why": "committed:attack_pulse:force_attack_move"}

    # P3: train marine
    if train_marine and idle_barracks > 0:
        return {"action_text": train_marine, "action_type": "TRAIN", "why": "committed:train_marine"}
    # P4: train SCV
    if train_scv and workers < 60:
        return {"action_text": train_scv, "action_type": "TRAIN", "why": "committed:train_scv"}
    # P5: supply preventive
    pending_supply = int(context.get("pending_supply_depots", 0) or 0)
    if build_supply and supply_left <= 3 and pending_supply == 0:
        return {"action_text": build_supply, "action_type": "BUILD", "why": "committed:supply_fallback_before_noop"}
    # P6: pressure fallback
    hellion_count = int(context.get("hellion_count", 0) or 0)
    if (marine_count + hellion_count) >= 1:
        if should_use_terminal_structure_cleanup(context):
            return {"action_text": "Attack visible enemy structures at the enemy base objective with the standing army", "action_type": "ATTACK", "why": "committed:pressure_fallback:terminal_cleanup"}
        if commit_attack:
            return {"action_text": commit_attack, "action_type": "ATTACK", "why": "committed:pressure_fallback"}
        if push_through:
            return {"action_text": push_through, "action_type": "ATTACK", "why": "committed:pressure_fallback:push"}
        if army_reached or structure_pressure:
            return {"action_text": "Attack visible enemy structures at the enemy base objective with the standing army", "action_type": "ATTACK", "why": "committed:pressure_fallback:force_structures"}
        return {"action_text": "Attack the enemy start location with the standing army", "action_type": "ATTACK", "why": "committed:pressure_fallback:force_attack"}
    # P7: rebuild
    if train_marine: return {"action_text": train_marine, "action_type": "TRAIN", "why": "committed:fallback:train_marine"}
    target_rax_commit = int(profile.get("targets", {}).get("barracks", 6) or 6) if isinstance(profile, dict) else 6
    if build_barracks and barracks_total < target_rax_commit: return {"action_text": build_barracks, "action_type": "BUILD", "why": f"committed:fallback:rebuild_rax_{barracks_total+1}of{target_rax_commit}"}
    if train_scv: return {"action_text": train_scv, "action_type": "TRAIN", "why": "committed:fallback:scv"}
    return {"action_text": "Do nothing for one macro step", "action_type": "NO_OP", "why": "committed:true_noop"}


# ── game runner ───────────────────────────────────────────────────
def run_one_game(
    *, max_steps: int = 200, attack_threshold_marines: int = 4, attack_timing_override_step: int = 180,
    attack_timing_override_min: int = 3, forced_production_bias: bool = False, forced_transit_control: bool = False,
    disable_controller_gate: bool = False, forced_commit_threshold: int = 12, use_llm_directive: bool = False,
    llm_call: Any = None, strategy_profile: Optional[str] = None,
) -> Dict[str, Any]:
    from sc2_skills import get_obs_runtime, get_legal_actions, apply_action, wait_for_macro_step
    from sc2_strategy import extract_strategy_context, infer_action_family, normalize_action_text
    from sc2_controller import make_controller_state, filter_legal_actions, register_dispatched_action, build_controller_summary
    from sc2_transit import make_transit_state, step_transit_controller, choose_transit_action

    controller_state = make_controller_state(); transit_state = make_transit_state()
    profile_name = strategy_profile or "marine_rush"
    profile = STRATEGY_PROFILES.get(profile_name, STRATEGY_PROFILES["marine_rush"])
    commit_cfg = profile.get("commit", {})
    from sc2_controller import ATTACK_PUSH_COMMIT_THRESHOLD, ATTACK_PUSH_TIMING_OVERRIDE_STEP, ATTACK_PUSH_TIMING_OVERRIDE_MIN
    import sc2_controller as _ctrl_mod
    _ctrl_mod.ATTACK_PUSH_COMMIT_THRESHOLD = attack_threshold_marines
    _ctrl_mod.ATTACK_PUSH_TIMING_OVERRIDE_STEP = attack_timing_override_step
    _ctrl_mod.ATTACK_PUSH_TIMING_OVERRIDE_MIN = attack_timing_override_min

    trace: List[Dict[str, Any]] = []; result = None
    committed = False; commit_reason = ""; committed_step_reached = -1; committed_tick = 0
    committed_rebuild_active = False
    # v2.1 infrastructure state
    last_committed_infrastructure_step = -9999
    last_committed_supply_synth_step = -9999
    committed_infra_supply_synth_attempts = 0
    supply_synth_disabled = False
    marine_count_at_commit = 0; hellion_count_at_commit = 0; effective_power_at_commit: float = 0.0

    diag: Dict[str, Any] = {
        "committed_reached": 0, "committed_step": -1, "commit_reason": "",
        "marine_count_at_commit": 0, "hellion_count_at_commit": 0, "effective_power_at_commit": 0.0,
        "supply_proactive_count": 0, "supply_emergency_count": 0,
        "refinery_build_count": 0, "factory_build_count": 0, "hellion_train_count": 0,
        "critical_supply_count": 0, "proactive_supply_count": 0,
        "noop_after_commit_count": 0, "noop_after_commit_replaced_count": 0, "noop_after_commit_true_count": 0,
        "postcommit_replacement_attack_count": 0, "postcommit_replacement_train_marine_count": 0,
        "postcommit_replacement_supply_count": 0, "postcommit_replacement_train_scv_count": 0,
        "postcommit_replacement_scout_count": 0, "noop_after_commit_reasons": {},
        "postcommit_attack_available_count": 0, "postcommit_attack_unavailable_count": 0,
        "postcommit_train_marine_available_count": 0, "postcommit_train_marine_unavailable_count": 0,
        "committed_direct_attack_synthesized_count": 0,
        "committed_direct_attack_apply_ok_count": 0, "committed_direct_attack_apply_fail_count": 0,
        "committed_true_noop_count": 0,
        "committed_raw_attack_available_count": 0, "committed_raw_attack_unavailable_count": 0,
        "committed_train_marine_available_count": 0, "committed_supply_available_count": 0,
        "tech_refinery_forced_count": 0, "tech_factory_forced_count": 0, "tech_hellion_forced_count": 0,
        "tech_refinery_absolute_p0_count": 0, "tech_refinery_post_selection_override_count": 0,
        "attack_count_after_commit": 0, "defend_count_after_commit": 0,
        "noop_count_after_commit": 0, "build_count_after_commit": 0, "train_marine_count_after_commit": 0,
        "attack_apply_success_count": 0, "attack_apply_failure_count": 0,
        "first_refinery_legal_step": -1, "first_refinery_chosen_step": -1, "first_refinery_built_step": -1,
        "first_factory_legal_step": -1, "first_factory_chosen_step": -1, "first_factory_built_step": -1,
        "first_hellion_legal_step": -1, "first_hellion_trained_step": -1,
        "refinery_legal_seen_count": 0, "refinery_legal_but_not_chosen_count": 0,
        "precommit_attack_count": 0, "precommit_attack_suppressed_count": 0,
        "pressure_fallback_precommit_count": 0, "top_action_reasons": {},
        "committed_rebuild_active_steps": 0, "committed_rebuild_count": 0,
        "committed_rebuild_supply_count": 0, "committed_rebuild_train_marine_count": 0,
        "committed_rebuild_barracks_count": 0, "committed_rebuild_train_scv_count": 0,
        "committed_rebuild_rally_count": 0, "terminal_cleanup_suppressed_by_rebuild_count": 0,
        "steps_with_army_count_lt8_after_commit": 0, "steps_with_army_count_ge12_after_commit": 0,
        "supply_blocked_steps": 0, "max_consecutive_supply_blocked_steps": 0,
        "consecutive_supply_blocked_now": 0, "first_supply_block_step": -1,
        "supply_left_min": 999, "supply_cap_at_commit": 0, "supply_used_at_commit": 0, "supply_left_at_commit": 0,
        # ── Supply infrastructure counters v2 ──
        "committed_supply_infrastructure_count": 0, "committed_supply_infrastructure_supply_count": 0,
        "committed_infra_supply_legal_count": 0, "committed_infra_supply_synth_count": 0,
        "committed_infra_supply_synth_apply_success": 0, "committed_infra_supply_synth_apply_failure": 0,
        "committed_infra_supply_no_action_count": 0,
        "committed_rebuild_all_in_cleanup_count": 0,
        "steps_with_supply_cap_lt120_after_commit": 0,
        "steps_with_supply_cap_lt80_after_commit": 0, "steps_with_supply_cap_lt40_after_commit": 0,
        "steps_with_supply_cap_lt20_after_commit": 0, "steps_with_supply_cap_eq0_after_commit": 0,
        "min_supply_cap_after_commit": 999,
        "terminal_cleanup_suppressed_by_infrastructure_count": 0,
    }

    last_defend_step = -1
    for step_idx in range(max_steps):
        try:
            status = requests.get(f"{ADAPTER_BASE}/status").json()
        except (requests.ConnectionError, requests.Timeout):
            print(f"[game] Adapter connection lost at step {step_idx}, game ended early")
            result = result or "unknown"
            break
        if status.get("ended"):
            result = status.get("result", "unknown")
            break
        obs_text = get_obs_runtime()
        legal_actions_raw = get_legal_actions()
        if not legal_actions_raw: break
        context = extract_strategy_context(obs_text, status=status)

        if disable_controller_gate:
            legal_actions = list(legal_actions_raw); filtered = list(legal_actions_raw)
        else:
            gate = filter_legal_actions(legal_actions_raw, controller_state=controller_state, context=context, step_idx=step_idx)
            filtered = gate["filtered_actions"]
            if not filtered: filtered = list(legal_actions_raw)
            legal_actions = filtered

        marine_count_now = int(context.get("marine_count", 0) or 0)
        hellion_count_now = int(context.get("hellion_count", 0) or 0)
        effective_power_now = compute_effective_army_power(context)

        if not committed:
            min_marine = int(commit_cfg.get("min_marine", 12)); min_hellion = int(commit_cfg.get("min_hellion", 0))
            min_power = float(commit_cfg.get("min_effective_power", 12))
            fallback_marine = int(commit_cfg.get("fallback_marine", 18)); fallback_min_step = int(commit_cfg.get("fallback_min_step", 0))
            tech_failed_rescue_step = int(commit_cfg.get("tech_failed_rescue_step", 0)); tech_failed_rescue_marine = int(commit_cfg.get("tech_failed_rescue_marine", 0))
            should_commit = False; reason = ""
            if marine_count_now >= min_marine and hellion_count_now >= min_hellion and effective_power_now >= min_power:
                should_commit = True; reason = "effective_power"
            elif tech_failed_rescue_step > 0 and step_idx >= tech_failed_rescue_step and marine_count_now >= tech_failed_rescue_marine:
                should_commit = True; reason = "tech_failed_rescue_marine"
            elif marine_count_now >= fallback_marine and step_idx >= fallback_min_step:
                should_commit = True; reason = "late_fallback_marine"
            if should_commit:
                committed = True; commit_reason = reason; committed_step_reached = step_idx
                marine_count_at_commit = marine_count_now; hellion_count_at_commit = hellion_count_now
                effective_power_at_commit = effective_power_now
                diag.update(committed_reached=1, committed_step=step_idx, commit_reason=reason,
                            marine_count_at_commit=marine_count_at_commit, hellion_count_at_commit=hellion_count_at_commit,
                            effective_power_at_commit=effective_power_at_commit,
                            supply_cap_at_commit=int(context.get("supply_cap",0) or 0),
                            supply_used_at_commit=int(context.get("supply_used",0) or 0),
                            supply_left_at_commit=int(context.get("supply_left",0) or 0))
                print(f"[commit] step={step_idx} reason={reason} marine={marine_count_now} hellion={hellion_count_now} effective_power={effective_power_now:.1f}")

        transit_state, _ = step_transit_controller(transit_state, context)
        transit_action = choose_transit_action(transit_state, context, filtered)

        chosen_text = ""; why = ""
        supply_cap_now = int(context.get("supply_cap", 0) or 0)
        supply_used_now = int(context.get("supply_used", 0) or 0)
        supply_left_now = int(context.get("supply_left", 0) or 0)

        # ── Rebuild hysteresis ──
        army_now = marine_count_now + hellion_count_now
        if committed:
            if committed_rebuild_active:
                if army_now >= 12: committed_rebuild_active = False
                else: diag["committed_rebuild_active_steps"] = int(diag.get("committed_rebuild_active_steps", 0)) + 1
            elif army_now < 8:
                committed_rebuild_active = True
                diag["committed_rebuild_active_steps"] = int(diag.get("committed_rebuild_active_steps", 0)) + 1
            if army_now < 8: diag["steps_with_army_count_lt8_after_commit"] = int(diag.get("steps_with_army_count_lt8_after_commit", 0)) + 1
            if army_now >= 12: diag["steps_with_army_count_ge12_after_commit"] = int(diag.get("steps_with_army_count_ge12_after_commit", 0)) + 1

        # ── Supply infrastructure tracking ──
        if committed:
            sc = int(context.get("supply_cap", 0) or 0)
            if sc == 0: diag["steps_with_supply_cap_eq0_after_commit"] = int(diag.get("steps_with_supply_cap_eq0_after_commit", 0)) + 1
            elif sc < 20: diag["steps_with_supply_cap_lt20_after_commit"] = int(diag.get("steps_with_supply_cap_lt20_after_commit", 0)) + 1
            elif sc < 40: diag["steps_with_supply_cap_lt40_after_commit"] = int(diag.get("steps_with_supply_cap_lt40_after_commit", 0)) + 1
            elif sc < 80: diag["steps_with_supply_cap_lt80_after_commit"] = int(diag.get("steps_with_supply_cap_lt80_after_commit", 0)) + 1
            elif sc < 120: diag["steps_with_supply_cap_lt120_after_commit"] = int(diag.get("steps_with_supply_cap_lt120_after_commit", 0)) + 1
            diag["min_supply_cap_after_commit"] = min(int(diag.get("min_supply_cap_after_commit", 999)), sc)

        # ══ Committed action selection ══
        if committed:
            infra_used = False
            # ── Supply infrastructure mode (before rebuild, with cooldown) ──
            if should_use_committed_supply_infrastructure_mode(context, profile):
                hard_crisis_supply = (supply_cap_now <= 20 or supply_left_now <= 0)
                infra_cooldown_ok = hard_crisis_supply or (step_idx - last_committed_infrastructure_step >= 8)
                if infra_cooldown_ok:
                    infra_result = choose_committed_supply_infrastructure_action(context, legal_actions_raw, legal_actions)
                    if infra_result is not None:
                        chosen_text, why = infra_result
                        last_committed_infrastructure_step = step_idx
                        action_family = infer_action_family(chosen_text)
                        diag["committed_supply_infrastructure_count"] = int(diag.get("committed_supply_infrastructure_count", 0)) + 1
                        if "supply" in why: diag["committed_supply_infrastructure_supply_count"] = int(diag.get("committed_supply_infrastructure_supply_count", 0)) + 1
                        if "supply_depot_synth" in why: diag["committed_infra_supply_synth_count"] = int(diag.get("committed_infra_supply_synth_count", 0)) + 1
                        elif "supply_depot" in why and "synth" not in why: diag["committed_infra_supply_legal_count"] = int(diag.get("committed_infra_supply_legal_count", 0)) + 1
                        diag["terminal_cleanup_suppressed_by_infrastructure_count"] = int(diag.get("terminal_cleanup_suppressed_by_infrastructure_count", 0)) + 1
                        infra_used = True
                    else:
                        diag["committed_infra_supply_no_action_count"] = int(diag.get("committed_infra_supply_no_action_count", 0)) + 1

            if not infra_used:
                # ── Rebuild gate ──
                rebuild_used = False
                if committed_rebuild_active:
                    rebuild_result = choose_committed_rebuild_action(context=context, legal_actions_raw=legal_actions_raw, legal_actions=legal_actions, profile=profile)
                    if rebuild_result is not None:
                        chosen_text, why = rebuild_result
                        action_family = infer_action_family(chosen_text)
                        diag["committed_rebuild_count"] = int(diag.get("committed_rebuild_count", 0)) + 1
                        if "supply" in why: diag["committed_rebuild_supply_count"] = int(diag.get("committed_rebuild_supply_count", 0)) + 1
                        elif "train_marine" in why: diag["committed_rebuild_train_marine_count"] = int(diag.get("committed_rebuild_train_marine_count", 0)) + 1
                        elif "barracks" in why: diag["committed_rebuild_barracks_count"] = int(diag.get("committed_rebuild_barracks_count", 0)) + 1
                        elif "train_scv" in why: diag["committed_rebuild_train_scv_count"] = int(diag.get("committed_rebuild_train_scv_count", 0)) + 1
                        elif "all_in_terminal_cleanup" in why: diag["committed_rebuild_all_in_cleanup_count"] = int(diag.get("committed_rebuild_all_in_cleanup_count", 0)) + 1
                        elif "rally" in why: diag["committed_rebuild_rally_count"] = int(diag.get("committed_rebuild_rally_count", 0)) + 1
                        rebuild_used = True
                        diag["terminal_cleanup_suppressed_by_rebuild_count"] = int(diag.get("terminal_cleanup_suppressed_by_rebuild_count", 0)) + 1
                if not rebuild_used:
                    decision = choose_committed_marine_rush_action(
                        context=context, legal_actions=legal_actions, raw_legal_actions=legal_actions_raw,
                        committed_tick=committed_tick, debug=False, profile=profile)
                    chosen_text = decision["action_text"]
                    why = decision["why"]
                    action_family = decision.get("action_type", infer_action_family(chosen_text))
                committed_tick += 1
            else:
                committed_tick += 1

            if action_family == "ATTACK": diag["attack_count_after_commit"] += 1
            elif action_family == "DEFEND": diag["defend_count_after_commit"] += 1
            elif action_family == "NO_OP": diag["noop_count_after_commit"] += 1
            elif action_family == "BUILD": diag["build_count_after_commit"] += 1
            if action_family == "TRAIN" and "marine" in chosen_text.lower(): diag["train_marine_count_after_commit"] += 1

        # ══ Pre-commit decision chain ══
        if not chosen_text: pass
        minerals_now = int(context.get("minerals", 0) or 0)
        barracks_now = int(context.get("barracks_total", 0) or 0)
        bunker_total = int(context.get("bunker_total", 0) or 0)
        bunker_pending = int(context.get("bunker_pending", 0) or 0)
        bunker_combined = bunker_total + bunker_pending
        bunker_cap = int(profile.get("caps", {}).get("bunker", profile.get("targets", {}).get("bunker", 2)) or 2)
        under_attack = bool(context.get("under_attack_now"))
        enemy_near = bool(context.get("enemy_near_base"))
        idle_barracks_now = int(context.get("idle_barracks", 0) or 0)
        workers_now = int(context.get("workers", 0) or 0)
        hard_crisis_active = is_hard_crisis(context)

        if supply_left_now <= 0:
            diag["supply_blocked_steps"] = int(diag.get("supply_blocked_steps", 0)) + 1
            diag["consecutive_supply_blocked_now"] = int(diag.get("consecutive_supply_blocked_now", 0)) + 1
            if diag["first_supply_block_step"] == -1: diag["first_supply_block_step"] = step_idx
        else:
            diag["consecutive_supply_blocked_now"] = 0
        diag["max_consecutive_supply_blocked_steps"] = max(int(diag.get("max_consecutive_supply_blocked_steps", 0)), int(diag.get("consecutive_supply_blocked_now", 0)))
        diag["supply_left_min"] = min(int(diag.get("supply_left_min", 999)), supply_left_now)

        # Pre-commit chain (unchanged)
        if not chosen_text and not committed:
            pending_supply_now = int(context.get("pending_supply_depots", 0) or 0)
            if supply_left_now <= 1 and pending_supply_now < 2:
                act = next((a for a in filtered if "supply depot" in a.lower() and infer_action_family(a) == "BUILD"), None)
                if act: chosen_text = act; why = "precommit:critical_supply_p0"; diag["critical_supply_count"] = int(diag.get("critical_supply_count", 0)) + 1
        if not chosen_text and not committed:
            tech_result = choose_precommit_tech_action(context=context, filtered=filtered, profile=profile)
            if tech_result.get("decision"):
                chosen_text = tech_result["decision"]["action_text"]; why = tech_result["decision"]["why"]
                w = why
                if "critical_supply" in w: diag["critical_supply_count"] = int(diag.get("critical_supply_count", 0)) + 1
                elif "proactive_supply" in w or "supply_late" in w: diag["supply_proactive_count"] = int(diag.get("supply_proactive_count", 0)) + 1
                elif "supply" in w: diag["supply_emergency_count"] = int(diag.get("supply_emergency_count", 0)) + 1
                if "refinery_forced" in w: diag["refinery_build_count"] = int(diag.get("refinery_build_count", 0)) + 1
                if "factory_forced" in w: diag["factory_build_count"] = int(diag.get("factory_build_count", 0)) + 1
                if "hellion_forced" in w: diag["hellion_train_count"] = int(diag.get("hellion_train_count", 0)) + 1
        if not chosen_text and not committed and hard_crisis_active:
            if bunker_combined < bunker_cap:
                act = next((a for a in filtered if "bunker" in a.lower() and infer_action_family(a) == "BUILD"), None)
                if act: chosen_text = act; why = "precommit:hard_crisis:bunker"
            if not chosen_text and supply_left_now <= 4 and supply_cap_now < 200:
                act = next((a for a in filtered if "supply depot" in a.lower()), None)
                if act: chosen_text = act; why = "precommit:hard_crisis:supply"
            if not chosen_text:
                act = next((a for a in filtered if "marine" in a.lower() and infer_action_family(a) == "TRAIN"), None)
                if act: chosen_text = act; why = "precommit:hard_crisis:marine"
            if not chosen_text:
                act = next((a for a in filtered if "defend" in a.lower() and "scv" in a.lower()), None)
                if act and (step_idx - last_defend_step) >= 8: chosen_text = act; why = "precommit:hard_crisis:defend"; last_defend_step = step_idx
        if not chosen_text and not committed and should_build_supply_proactively(context, profile, committed=False):
            act = next((a for a in filtered if "supply depot" in a.lower() and infer_action_family(a) == "BUILD"), None)
            if act: chosen_text = act; why = "precommit:proactive_supply"; diag["supply_proactive_count"] = int(diag.get("supply_proactive_count", 0)) + 1
        if not chosen_text and not committed and (enemy_near or under_attack) and not hard_crisis_active:
            if bunker_combined < bunker_cap:
                act = next((a for a in filtered if "bunker" in a.lower() and infer_action_family(a) == "BUILD"), None)
                if act: chosen_text = act; why = "precommit:soft_pressure:bunker"
            if not chosen_text:
                act = next((a for a in filtered if "marine" in a.lower() and infer_action_family(a) == "TRAIN"), None)
                if act: chosen_text = act; why = "precommit:soft_pressure:marine"
        if not chosen_text and minerals_now > 800 and barracks_now < 8:
            act = next((a for a in filtered if "barracks" in a.lower() and infer_action_family(a) == "BUILD"), None)
            if act: chosen_text = act; why = "overflow_expand_barracks"
        if not chosen_text and barracks_now >= 1 and bunker_combined < bunker_cap:
            act = next((a for a in filtered if "bunker" in a.lower() and infer_action_family(a) == "BUILD"), None)
            if act: chosen_text = act; why = "bunker_wall"
        if not chosen_text and transit_action: chosen_text = transit_action["action_text"]; why = f"transit:{transit_action.get('why','')}"
        if not chosen_text and supply_left_now <= 4 and supply_cap_now < 200:
            act_s = next((a for a in filtered if "supply depot" in a.lower()), None)
            if act_s: chosen_text = act_s; why = "supply_block"
        if not chosen_text and context.get("need_more_barracks"):
            act_b = next((a for a in filtered if "barracks" in a.lower()), None)
            if act_b: chosen_text = act_b; why = "build_barracks"
        if not chosen_text:
            act_m = next((a for a in filtered if "marine" in a.lower()), None)
            if act_m: chosen_text = act_m; why = "train_marine"
        if not chosen_text:
            act_scv = next((a for a in filtered if "scv" in a.lower()), None)
            if act_scv: chosen_text = act_scv; why = "train_scv"
        if not chosen_text and context.get("army_ready_to_attack"):
            act = next((a for a in filtered if "rally" in a.lower() or "push through" in a.lower() or "attack the enemy start" in a.lower()), None)
            if act: chosen_text = act; why = "attack_push"
        if not chosen_text and int(context.get("minerals", 0) or 0) >= 50 and int(context.get("supply_left", 0) or 0) > 1:
            act = next((a for a in filtered if "marine" in a.lower() and infer_action_family(a) == "TRAIN"), None)
            if act: chosen_text = act; why = "production_lifeline"
        if not chosen_text and minerals_now >= 150 and barracks_now < 8:
            act = next((a for a in filtered if "barracks" in a.lower() and infer_action_family(a) == "BUILD"), None)
            if act: chosen_text = act; why = "capacity_scaler"
        if not chosen_text: chosen_text = "Do nothing for one macro step"; why = "safe_no_op_fallback"

        if "defend" in chosen_text.lower() and "scv" in chosen_text.lower(): last_defend_step = step_idx
        action_family = infer_action_family(chosen_text)

        # ── Pre-commit diagnostics ──
        if not committed:
            if action_family == "ATTACK": diag["precommit_attack_count"] = int(diag.get("precommit_attack_count", 0)) + 1
            if "pressure_fallback" in why: diag["pressure_fallback_precommit_count"] = int(diag.get("pressure_fallback_precommit_count", 0)) + 1
            top_reasons = diag.setdefault("top_action_reasons", {}); top_reasons[why] = top_reasons.get(why, 0) + 1
        # Post-selection attack guard
        if not committed and action_family == "ATTACK":
            suppress_profiles = {"medium_timing", "medium_mixed_timing", "medium_mixed_timing_v2", "medium_mixed_timing_v3", "hard_timing", "hard_marine_flood_v1"}
            if strategy_profile in suppress_profiles:
                if not (is_hard_crisis(context) and int(context.get("marine_count", 0) or 0) >= 8):
                    diag["precommit_attack_suppressed_count"] = int(diag.get("precommit_attack_suppressed_count", 0)) + 1
                    replacement_chosen = None; replacement_why = ""
                    pending_supply_now2 = int(context.get("pending_supply_depots", 0) or 0)
                    if supply_left_now <= 1 and pending_supply_now2 < 2:
                        act = next((a for a in filtered if "supply depot" in a.lower() and infer_action_family(a) == "BUILD"), None)
                        if act: replacement_chosen = act; replacement_why = "precommit:attack_suppressed_critical_supply"
                    if not replacement_chosen:
                        fb = choose_precommit_tech_action(context=context, filtered=filtered, profile=profile)
                        if fb.get("decision"): replacement_chosen = fb["decision"]["action_text"]; replacement_why = "precommit:attack_suppressed_fallback_tech"
                    if not replacement_chosen and should_build_supply_proactively(context, profile, committed=False):
                        act = next((a for a in filtered if "supply depot" in a.lower() and infer_action_family(a) == "BUILD"), None)
                        if act: replacement_chosen = act; replacement_why = "precommit:attack_suppressed_proactive_supply"
                    if not replacement_chosen:
                        act = next((a for a in filtered if "marine" in a.lower() and infer_action_family(a) == "TRAIN"), None)
                        if act: replacement_chosen = act; replacement_why = "precommit:attack_suppressed_fallback_marine"
                    if not replacement_chosen: replacement_chosen = "Do nothing for one macro step"; replacement_why = "precommit:attack_suppressed_noop"
                    chosen_text = replacement_chosen; action_family = infer_action_family(chosen_text); why = replacement_why

        # ── Post-commit NOOP guard ──
        if committed and action_family == "NO_OP":
            diag["noop_after_commit_count"] = int(diag.get("noop_after_commit_count", 0)) + 1
            raw_lower_all = [a.lower() for a in legal_actions_raw]
            if any("attack" in a for a in raw_lower_all) or any("push through" in a for a in raw_lower_all) or any("rally" in a for a in raw_lower_all):
                diag["committed_raw_attack_available_count"] = int(diag.get("committed_raw_attack_available_count", 0)) + 1
            else: diag["committed_raw_attack_unavailable_count"] = int(diag.get("committed_raw_attack_unavailable_count", 0)) + 1
            if any("marine" in a and "train" in a for a in raw_lower_all): diag["committed_train_marine_available_count"] = int(diag.get("committed_train_marine_available_count", 0)) + 1
            if any("supply depot" in a for a in raw_lower_all): diag["committed_supply_available_count"] = int(diag.get("committed_supply_available_count", 0)) + 1
            from postcommit_noop_helper import choose_postcommit_noop_replacement
            replacement = choose_postcommit_noop_replacement(context=context, legal_actions=legal_actions, raw_legal_actions=legal_actions_raw, profile=profile)
            if replacement is not None:
                diag["noop_after_commit_replaced_count"] = int(diag.get("noop_after_commit_replaced_count", 0)) + 1
                chosen_text, why = replacement; action_family = infer_action_family(chosen_text)
            mc = int(context.get("marine_count", 0) or 0); hc = int(context.get("hellion_count", 0) or 0)
            if action_family == "NO_OP" and (mc + hc) >= 1:
                if should_use_terminal_structure_cleanup(context):
                    chosen_text = "Attack visible enemy structures at the enemy base objective with the standing army"
                    why = "committed:noop_replaced_by_terminal_cleanup"
                else:
                    if bool(context.get("army_reached_enemy_base")) or bool(context.get("structure_pressure_active")):
                        chosen_text = "Attack visible enemy structures at the enemy base objective with the standing army"
                    else:
                        chosen_text = "Attack the enemy start location with the standing army"
                    why = "committed:direct_attack_synthesis"
                action_family = "ATTACK"
                diag["committed_direct_attack_synthesized_count"] = int(diag.get("committed_direct_attack_synthesized_count", 0)) + 1
            if action_family == "NO_OP": diag["committed_true_noop_count"] = int(diag.get("committed_true_noop_count", 0)) + 1

        apply_resp = apply_action({"action_text": chosen_text, "action_type": action_family})
        if committed and action_family == "ATTACK":
            if apply_resp.get("ok"): diag["attack_apply_success_count"] += 1
            else: diag["attack_apply_failure_count"] += 1
        wait_for_macro_step(timeout_s=30)

        status_after_exec = requests.get(f"{ADAPTER_BASE}/status").json()
        ctx_after = extract_strategy_context(get_obs_runtime(), status=status_after_exec)
        controller_state = register_dispatched_action(controller_state, action_text=chosen_text, step_idx=step_idx, context_before=context, context_after=ctx_after, outcome=apply_resp)
        trace.append({
            "step": step_idx, "action": chosen_text, "family": action_family, "why": why, "committed": committed,
            "time_seconds": context.get("time_seconds", 0),
            "marine_count": context.get("marine_count", 0), "hellion_count": context.get("hellion_count", 0),
            "workers": context.get("workers", 0),
            "army_supply": int(context.get("army_supply", 0) or 0),
            "supply_used": int(context.get("supply_used", 0) or 0), "supply_cap": int(context.get("supply_cap", 0) or 0),
            "supply_left": int(context.get("supply_left", 0) or 0),
            "minerals": int(context.get("minerals", 0) or 0),
            "barracks_total": int(context.get("barracks_total", 0) or 0),
            "idle_barracks": int(context.get("idle_barracks", 0) or 0),
            "bunker_total": int(context.get("bunker_total", 0) or 0),
            "bunker_pending": int(context.get("bunker_pending", 0) or 0),
            "pending_barracks": int(context.get("pending_barracks", 0) or 0),
            "known_enemy_structure_count": int(context.get("visible_enemy_structure_count", 0) or 0),
            "army_reached_enemy_base": bool(context.get("army_reached_enemy_base")),
            "structure_pressure_active": bool(context.get("structure_pressure_active")),
            "attack_apply_ok": apply_resp.get("ok", False),
        })

    final_status = requests.get(f"{ADAPTER_BASE}/status").json()
    result = result or final_status.get("result", "unknown")
    score = final_status.get("env_score_flat", {})
    committed_why_counts: Dict[str, int] = {}
    for item in trace:
        w = str(item.get("why", ""))
        if w.startswith("committed:"): committed_why_counts[w] = committed_why_counts.get(w, 0) + 1
    target_rax_val = int(profile.get("targets", {}).get("barracks", 6) or 6) if isinstance(profile, dict) else 6
    bunker_cap_val = int(profile.get("caps", {}).get("bunker", profile.get("targets", {}).get("bunker", 2)) or 2) if isinstance(profile, dict) else 2
    commit_marine_target = int(commit_cfg.get("min_marine", 0)) if isinstance(commit_cfg, dict) else 0
    return {"result": result, "steps": len(trace), "score": score, "trace": trace, "diagnostics": {**diag, "committed_why_counts": committed_why_counts, "target_barracks": target_rax_val, "bunker_cap": bunker_cap_val, "strategy_profile": profile_name, "commit_marine_target": commit_marine_target}}


# ── main ──────────────────────────────────────────────────────────
def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--games", type=int, default=20)
    parser.add_argument("--max-steps", type=int, default=200)
    parser.add_argument("--map", type=str, default="Simple64")
    parser.add_argument("--enemy-race", type=str, default="zerg")
    parser.add_argument("--enemy-difficulty", type=str, default="very_easy")
    parser.add_argument("--attack-threshold-marines", type=int, default=20)
    parser.add_argument("--attack-timing-override-step", type=int, default=65)
    parser.add_argument("--attack-timing-override-min", type=int, default=20)
    parser.add_argument("--disable-controller-gate", action="store_true", default=False)
    parser.add_argument("--strategy-profile", type=str, default=None,
                        choices=["marine_rush", "medium_timing", "medium_marine_rescue", "medium_mixed_timing", "medium_mixed_timing_v2", "medium_mixed_timing_v3", "hard_marine_flood_v1"])
    parser.add_argument("--log-dir", type=str, default="/root/reports", help="Directory for eval log files")
    args = parser.parse_args()

    # ── Setup log files (written at end of run) ──
    import datetime as _dt
    log_dir = Path(args.log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    _ts = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    _profile_slug = (args.strategy_profile or "default").replace(" ", "_")
    _log_path = log_dir / f"{_profile_slug}_{_ts}.log"
    _json_path = log_dir / f"{_profile_slug}_{_ts}.json"
    print(f"[init] Log file: {_log_path}")
    print(f"[init] JSON file: {_json_path}")

    if not (SC2PATH / "maps" / "Melee").exists():
        if (SC2PATH / "Maps" / "Melee").exists():
            (SC2PATH / "maps").unlink(missing_ok=True); (SC2PATH / "maps").symlink_to(SC2PATH / "Maps")
            print("[init] Created maps -> Maps symlink")

    os.system("pkill -9 -f Xvfb 2>/dev/null; pkill -9 -f SC2_x64 2>/dev/null; pkill -9 -f serve_burny 2>/dev/null")
    time.sleep(2)
    # Ensure port is freed (Python native, no fuser dependency)
    import socket as _socket
    for _retry in range(10):
        s = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
        s.setsockopt(_socket.SOL_SOCKET, _socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0", ADAPTER_PORT))
            s.close()
            break
        except OSError:
            s.close()
            if _retry < 9:
                print(f"[init] Port {ADAPTER_PORT} in use, waiting... ({_retry+1}/10)")
                time.sleep(2)
    else:
        print(f"[init] FATAL: Port {ADAPTER_PORT} still occupied after 20s")
        os.system(f"ss -tlnp | grep :{ADAPTER_PORT} 2>/dev/null || true")
        raise SystemExit(1)

    subprocess.Popen(["Xvfb", ":99", "-screen", "0", "1280x720x24"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.environ["DISPLAY"] = ":99"; time.sleep(1)

    adapter_cmd = [sys.executable, str(ROOT / "serve_burny_adapter.py"), "--map", args.map, "--enemy-race", args.enemy_race, "--enemy-difficulty", args.enemy_difficulty, "--port", str(ADAPTER_PORT), "--macro-step-iters", "8"]
    print(f"[init] Starting adapter: {' '.join(adapter_cmd)}")
    adapter_log_path = os.path.expanduser("~/sc2_adapter_run.log")
    adapter_log = open(adapter_log_path, "w")
    # Capture stderr separately so we can diagnose silent uvicorn crashes
    adapter_stderr_path = os.path.expanduser("~/sc2_adapter_stderr.log")
    adapter_stderr = open(adapter_stderr_path, "w")
    adapter_proc = subprocess.Popen(adapter_cmd, stdout=adapter_log, stderr=adapter_stderr,
        env={**os.environ, "SC2PATH": str(SC2PATH), "DISPLAY": ":99", "PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION": "python"}, cwd=str(ROOT))
    print(f"[init] Adapter PID: {adapter_proc.pid}  (log: {adapter_log_path}, stderr: {adapter_stderr_path})")
    # Quick liveness check
    time.sleep(3)
    if adapter_proc.poll() is not None:
        print(f"[init] FATAL: adapter process died immediately (exit code {adapter_proc.returncode})")
        adapter_log.close(); adapter_stderr.close()
        print(f"[init] --- adapter stdout ---")
        os.system(f"tail -30 {adapter_log_path} 2>/dev/null")
        print(f"[init] --- adapter stderr ---")
        os.system(f"tail -30 {adapter_stderr_path} 2>/dev/null")
        raise SystemExit(1)

    results = []; wins = 0; total = 0
    for game_idx in range(1, args.games + 1):
        print(f"\n{'='*60}\n  Game {game_idx}/{args.games}\n{'='*60}")
        try: wait_s = 300 if game_idx == 1 else 120; print(f"[game] Waiting for adapter (timeout={wait_s}s)..."); _wait_http(timeout_s=wait_s, proc=adapter_proc); print("[game] Adapter ready, starting agent loop...")
        except Exception as e:
            print(f"[game] ERROR waiting for adapter before game {game_idx}: {e}"); traceback.print_exc()
            results.append({"result": "error", "error": f"adapter_wait: {e}"})
            try: adapter_proc.kill(); adapter_proc.wait(timeout=5)
            except Exception: pass
            os.system("pkill -9 -f serve_burny 2>/dev/null; pkill -9 -f SC2_x64 2>/dev/null; pkill -9 -f 'Xvfb :99' 2>/dev/null")
            time.sleep(5)
            subprocess.Popen(["Xvfb", ":99", "-screen", "0", "1280x720x24"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            os.environ["DISPLAY"] = ":99"; time.sleep(1)
            adapter_proc = subprocess.Popen(adapter_cmd, stdout=adapter_log, stderr=adapter_log,
                env={**os.environ, "SC2PATH": str(SC2PATH), "DISPLAY": ":99", "PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION": "python"}, cwd=str(ROOT))
            print(f"[init] Adapter restarted PID: {adapter_proc.pid}")
            continue

        try:
            r = run_one_game(max_steps=args.max_steps, attack_threshold_marines=args.attack_threshold_marines,
                attack_timing_override_step=args.attack_timing_override_step, attack_timing_override_min=args.attack_timing_override_min,
                disable_controller_gate=args.disable_controller_gate, strategy_profile=args.strategy_profile)
            results.append(r); total += 1
            result_str = r["result"]
            is_win = result_str and ("Victory" in str(result_str) or "win" in str(result_str).lower())
            if is_win: wins += 1
            print(f"[game] Result: {result_str} | Steps: {r['steps']}")
            print(f"[game] Winrate: {wins}/{total} ({100*wins/total:.1f}%)\n")
            families = {}
            for t in r.get("trace", []): f = t.get("family", "?"); families[f] = families.get(f, 0) + 1
            print(f"[game] Actions: {dict(families)}")

            trace_data = r.get("trace", []); diag_out = r.get("diagnostics", {})
            last_t = trace_data[-1] if trace_data else {}
            print(f"[terminal] Commit: step={diag_out.get('committed_step','?')} reason={diag_out.get('commit_reason','?')} marine={diag_out.get('marine_count_at_commit','?')} hellion={diag_out.get('hellion_count_at_commit','?')} power={diag_out.get('effective_power_at_commit','?')}")
            print(f"[terminal] Final state: marine={last_t.get('marine_count',0)} hellion={last_t.get('hellion_count',0)} army_supply={last_t.get('army_supply',0)} supply={last_t.get('supply_used',0)}/{last_t.get('supply_cap',0)} enemy_structs={last_t.get('known_enemy_structure_count',0)}")
            comm_steps = [t for t in trace_data if t.get("committed")]
            window = comm_steps[-200:] if len(comm_steps) > 200 else comm_steps
            w_count = len(window)
            if w_count > 0:
                w_attack = sum(1 for t in window if t.get("family") == "ATTACK")
                w_struct = sum(1 for t in window if "structures" in str(t.get("why","")) or "visible enemy structures" in str(t.get("action","")).lower())
                marines = [int(t.get("marine_count",0) or 0) for t in window]
                supply_caps = [int(t.get("supply_cap",0) or 0) for t in window]
                print(f"[terminal] Last-{w_count}-step: attack={w_attack} struct_attack={w_struct} marine={min(marines)}/{sum(marines)/len(marines):.1f}/{max(marines)} supply_cap={min(supply_caps)}/{sum(supply_caps)/len(supply_caps):.1f}/{max(supply_caps)}")
            if diag_out:
                print(f"[diag] Strategy profile: {diag_out.get('strategy_profile','?')}  commit_marine_target={diag_out.get('commit_marine_target','?')}")
                print(f"[diag] Infrastructure: count={diag_out.get('committed_supply_infrastructure_count',0)} legal={diag_out.get('committed_infra_supply_legal_count',0)} synth={diag_out.get('committed_infra_supply_synth_count',0)} no_action={diag_out.get('committed_infra_supply_no_action_count',0)} suppressed_cleanup={diag_out.get('terminal_cleanup_suppressed_by_infrastructure_count',0)}")
                print(f"[diag] Rebuild: rally={diag_out.get('committed_rebuild_rally_count',0)} all_in_cleanup={diag_out.get('committed_rebuild_all_in_cleanup_count',0)}")
                print(f"[diag] Supply cap: steps_lt80={diag_out.get('steps_with_supply_cap_lt80_after_commit',0)} lt40={diag_out.get('steps_with_supply_cap_lt40_after_commit',0)} lt20={diag_out.get('steps_with_supply_cap_lt20_after_commit',0)} eq0={diag_out.get('steps_with_supply_cap_eq0_after_commit',0)} min={diag_out.get('min_supply_cap_after_commit',999)}")
                print(f"[diag] After-commit: attack={diag_out.get('attack_count_after_commit',0)} defend={diag_out.get('defend_count_after_commit',0)} noop={diag_out.get('noop_count_after_commit',0)} train_marine={diag_out.get('train_marine_count_after_commit',0)}")
                print(f"[diag] Attack apply: success={diag_out.get('attack_apply_success_count',0)} failure={diag_out.get('attack_apply_failure_count',0)} true_noop={diag_out.get('committed_true_noop_count',0)}")
                final_bt = last_t.get("bunker_total", 0); final_bp = last_t.get("bunker_pending", 0)
                final_rax = last_t.get("barracks_total", 0); final_prax = last_t.get("pending_barracks", 0)
                bunker_cap_val = diag_out.get("bunker_cap", 2)
                target_rax_val = diag_out.get("target_barracks", 6)
                over_cap = "⚠️ OVER_CAP" if (final_bt + final_bp) > bunker_cap_val else "OK"
                print(f"[diag] Bunker: final_total={final_bt} pending={final_bp} combined={final_bt+final_bp} cap={bunker_cap_val} {over_cap}")
                print(f"[diag] Barracks: final_total={final_rax} pending={final_prax} target={target_rax_val}")
                why_counts = diag_out.get("committed_why_counts", {})
                if why_counts: print(f"[diag] Top committed why: {sorted(why_counts.items(), key=lambda x: -x[1])[:8]}")
        except Exception as e:
            print(f"[game] EXCEPTION in game {game_idx}: {e}"); traceback.print_exc()
            results.append({"result": "error", "error": str(e)})
        if game_idx < args.games:
            print("[game] Resetting adapter for next game...")
            try: requests.post(f"{ADAPTER_BASE}/reset", timeout=10); time.sleep(5)
            except Exception as e: print(f"[game] Reset error: {e}, continuing anyway")

    print(f"\n{'='*60}\n  FINAL RESULTS\n{'='*60}")
    for i, r in enumerate(results, 1): print(f"  Game {i}: {r.get('result','?')} ({r.get('steps','?')} steps)")
    if total > 0: print(f"\n  Winrate: {wins}/{total} ({100*wins/total:.1f}%)\n")
    else: print("\n  No games completed.\n")
    adapter_proc.terminate()
    try: adapter_proc.wait(timeout=10)
    except subprocess.TimeoutExpired: adapter_proc.kill()
    print("[done] Adapter stopped.")

    # ── Save results ──
    _summary = {
        "profile": args.strategy_profile,
        "games": args.games,
        "max_steps": args.max_steps,
        "enemy_difficulty": args.enemy_difficulty,
        "map": args.map,
        "timestamp": _dt.datetime.now().isoformat(),
        "winrate": f"{wins}/{total} ({100*wins/total:.1f}%)" if total > 0 else "N/A",
        "results": [{
            "game": i,
            "result": str(r.get("result", "?")),
            "steps": r.get("steps", 0),
            "diag": {k: v for k, v in r.get("diagnostics", {}).items()
                     if not k.startswith("top_action_reasons")}
        } for i, r in enumerate(results, 1)]
    }
    # Write JSON
    with open(str(_json_path), "w") as _jf:
        json.dump(_summary, _jf, indent=2, default=str)
    # Write human-readable log
    with open(str(_log_path), "w") as _lf:
        _lf.write(f"Profile: {args.strategy_profile}  Games: {args.games}  MaxSteps: {args.max_steps}  Difficulty: {args.enemy_difficulty}\n")
        _lf.write(f"Timestamp: {_dt.datetime.now().isoformat()}\n")
        _lf.write(f"{'='*60}\n")
        for i, r in enumerate(results, 1):
            d = r.get("diagnostics", {})
            _lf.write(f"Game {i}: {r.get('result','?')} | steps={r.get('steps','?')} | commit_step={d.get('committed_step','?')} reason={d.get('commit_reason','?')} marine@commit={d.get('marine_count_at_commit','?')} hellion@commit={d.get('hellion_count_at_commit','?')} power@commit={d.get('effective_power_at_commit','?')}\n")
            _lf.write(f"  Final: marine={d.get('marine_count_at_commit','?')} supply_cap_min={d.get('min_supply_cap_after_commit','?')} collapse={'YES' if d.get('min_supply_cap_after_commit',999) <= 8 else 'no'}\n")
            _lf.write(f"  After-commit: attack={d.get('attack_count_after_commit',0)} defend={d.get('defend_count_after_commit',0)} noop={d.get('noop_count_after_commit',0)} train_marine={d.get('train_marine_count_after_commit',0)}\n")
            _lf.write(f"  Attack apply: success={d.get('attack_apply_success_count',0)} failure={d.get('attack_apply_failure_count',0)} true_noop={d.get('committed_true_noop_count',0)}\n")
            _lf.write(f"  Infrastructure: count={d.get('committed_supply_infrastructure_count',0)} legal={d.get('committed_infra_supply_legal_count',0)} synth={d.get('committed_infra_supply_synth_count',0)} no_action={d.get('committed_infra_supply_no_action_count',0)}\n")
            _lf.write(f"  Rebuild: rally={d.get('committed_rebuild_rally_count',0)} all_in_cleanup={d.get('committed_rebuild_all_in_cleanup_count',0)}\n")
            _lf.write(f"  Bunker: cap={d.get('bunker_cap','?')}  Barracks: target={d.get('target_barracks','?')}\n")
            _lf.write(f"  Top why: {d.get('committed_why_counts',{})}\n\n")
        _lf.write(f"{'='*60}\n")
        _lf.write(f"Winrate: {wins}/{total} ({100*wins/total:.1f}%)\n" if total > 0 else "No games completed.\n")
    print(f"[done] Log saved to {_log_path}")
    print(f"[done] JSON saved to {_json_path}")

if __name__ == "__main__": main()