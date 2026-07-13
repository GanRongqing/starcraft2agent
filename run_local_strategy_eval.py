#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

from sc2_controller import (
    activate_attack_push_lock,
    build_controller_summary,
    filter_legal_actions,
    make_controller_state,
    register_dispatched_action,
    repeated_action_rate,
    set_attack_plan_config,
)
from sc2_strategy import (
    extract_strategy_context,
    infer_action_family,
    normalize_action_text,
    retrieve_strategy_docs,
    score_action_strategy,
)
from sc2_transit import (
    TRANSIT_AT_OBJECTIVE,
    TRANSIT_BASE_UNDER_SIEGE,
    TRANSIT_MARCHING,
    aggregate_transit_diagnostics,
    choose_transit_action,
    make_transit_state,
    step_transit_controller,
)

logger = logging.getLogger(__name__)


def _first_matching_action(legal_actions: List[str], predicate) -> Optional[str]:
    for action in legal_actions:
        if predicate(action):
            return action
    return None


def _build_decision(action_text: str, why: str) -> Dict[str, Any]:
    return {
        "action_text": action_text,
        "action_type": infer_action_family(action_text),
        "why": why,
    }


def _maybe_activate_attack_plan(
    controller_state: Dict[str, Any],
    *,
    context: Dict[str, Any],
    step_idx: int,
) -> Dict[str, Any]:
    lock = dict(controller_state.get("tactical_lock") or {})
    if lock.get("locked_skill") == "attack_push":
        return controller_state
    if bool(context.get("under_attack_now")):
        return controller_state
    workers = int(context.get("workers", 0) or 0)
    time_seconds = int(context.get("time_seconds", 0) or 0)
    barracks_total = int(context.get("barracks_total", 0) or 0)
    marine_count = int(context.get("marine_count", 0) or 0)
    should_start = workers >= 10 and (
        bool(context.get("need_more_barracks"))
        or barracks_total >= 1
        or marine_count >= 1
        or time_seconds >= 60
    )
    if not should_start:
        return controller_state
    stage = "rally_forward" if marine_count >= 2 else "build_army"
    return activate_attack_push_lock(
        controller_state,
        step_idx=step_idx,
        stage=stage,
        reason="attack_plan_activated",
        context=context,
    )


def _choose_attack_fsm_action(
    legal_actions: List[str],
    *,
    context: Dict[str, Any],
    controller_state: Dict[str, Any],
    history: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    lock = dict(controller_state.get("tactical_lock") or {})
    if lock.get("locked_skill") != "attack_push":
        return None

    stage = str(lock.get("stage", "") or "build_army")
    marine_count = int(context.get("marine_count", 0) or 0)
    barracks_total = int(context.get("barracks_total", 0) or 0)
    idle_barracks = int(context.get("idle_barracks", 0) or 0)
    marines_pending = int(context.get("marines_pending", 0) or 0)
    target_barracks = int(context.get("target_barracks", 1) or 1)
    workers = int(context.get("workers", 0) or 0)
    time_seconds = int(context.get("time_seconds", 0) or 0)
    supply_used = int(context.get("supply_used", 0) or 0)
    supply_cap = int(context.get("supply_cap", 0) or 0)
    combined_force = marine_count + marines_pending + idle_barracks
    last_action = str(history[-1].get("action_text", "")) if history else ""
    recent_actions = [str(item.get("action_text", "")).lower() for item in history[-2:]]
    commit_threshold = int(lock.get("commit_threshold", 6) or 6)
    timing_override_step = int(lock.get("timing_override_step", 320) or 320)
    timing_override_min = int(lock.get("timing_override_min", 4) or 4)
    committed_substage = str(lock.get("committed_substage", "") or "")
    objective_reissue_interval = int(lock.get("objective_reissue_interval", 2) or 2)
    last_objective_reissue_step = int(lock.get("last_objective_reissue_step", -1) or -1)
    army_reached_enemy_base = bool(context.get("army_reached_enemy_base"))
    structure_pressure_active = bool(context.get("structure_pressure_active"))
    army_near_enemy_base_count = int(context.get("army_near_enemy_base_count", 0) or 0)

    build_barracks = _first_matching_action(legal_actions, lambda action: "barracks" in action.lower() and infer_action_family(action) == "BUILD")
    build_supply = _first_matching_action(legal_actions, lambda action: "supply depot" in action.lower() and infer_action_family(action) == "BUILD")
    train_marine = _first_matching_action(legal_actions, lambda action: "marine" in action.lower() and infer_action_family(action) == "TRAIN")
    rally_forward = _first_matching_action(legal_actions, lambda action: "rally" in action.lower())
    push_through = _first_matching_action(legal_actions, lambda action: "push through" in action.lower())
    attack_base_objective = _first_matching_action(legal_actions, lambda action: "enemy base objective" in action.lower() or "visible enemy structures" in action.lower())
    commit_attack = _first_matching_action(legal_actions, lambda action: "attack the enemy start location" in action.lower())
    defend = _first_matching_action(legal_actions, lambda action: infer_action_family(action) == "DEFEND")

    supply_tight = supply_used >= max(0, supply_cap - 2)
    commit_ready = marine_count >= commit_threshold or (
        time_seconds >= timing_override_step and marine_count >= timing_override_min
    )
    if bool(context.get("army_ready_to_attack")):
        commit_ready = True
    commit_latched = bool(lock.get("intent_committed")) or int(lock.get("commit_latched_until_step", -1) or -1) >= len(history)
    owner = str(lock.get("owner", "") or "build_agent")

    if (
        bool(context.get("under_attack_now"))
        and defend
        and stage in {"sustain", "sustain_wait", "retreat_rebuild"}
        and combined_force < 3
        and not commit_latched
    ):
        emergency = _build_decision(defend, f"attack_fsm:{stage}:emergency_defend")
        emergency["selected_agent"] = "attack_agent"
        emergency["build_agent_action"] = {}
        emergency["attack_agent_action"] = emergency.copy()
        return emergency

    build_agent_action: Optional[Dict[str, Any]] = None
    attack_agent_action: Optional[Dict[str, Any]] = None

    if stage == "build_army":
        if supply_tight and build_supply:
            build_agent_action = _build_decision(build_supply, "build_agent:build_army:maintain_supply")
        elif build_barracks and barracks_total < target_barracks:
            build_agent_action = _build_decision(build_barracks, "build_agent:build_army:fill_target_barracks")
        elif train_marine and idle_barracks > 0:
            build_agent_action = _build_decision(train_marine, "build_agent:build_army:reinforce_pipeline")
        elif rally_forward and marine_count >= 2:
            attack_agent_action = _build_decision(rally_forward, "attack_agent:build_army:rally_forward")
        elif push_through and commit_ready:
            attack_agent_action = _build_decision(push_through, "attack_agent:build_army:timing_push_through")
        elif commit_attack and commit_ready:
            attack_agent_action = _build_decision(commit_attack, "attack_agent:build_army:timing_commit_fallback")

    elif stage == "rally_forward":
        if push_through and (commit_ready or commit_latched):
            attack_agent_action = _build_decision(push_through, "attack_agent:rally_forward:push_through")
        elif commit_attack and (commit_ready or commit_latched):
            attack_agent_action = _build_decision(commit_attack, "attack_agent:rally_forward:commit_attack_fallback")
        elif rally_forward and "rally" not in last_action.lower():
            attack_agent_action = _build_decision(rally_forward, "attack_agent:rally_forward:stage_to_front")
        if not build_agent_action and supply_tight and build_supply:
            build_agent_action = _build_decision(build_supply, "build_agent:rally_forward:maintain_supply")
        elif not build_agent_action and train_marine and idle_barracks > 0:
            build_agent_action = _build_decision(train_marine, "build_agent:rally_forward:reinforce_pipeline")

    elif stage in {"commit_attack", "sustain", "sustain_wait"}:
        steps_since_objective_reissue = len(history) - last_objective_reissue_step if last_objective_reissue_step >= 0 else 999
        # ── OPTIMISED: when committed/active, attack_base_objective takes top priority
        #    over push_through and commit_attack because structure kills win the game.
        #    Re-issue attack_base every objective_reissue_interval steps so that
        #    newly-trained marines join the structure pressure while existing ones
        #    keep their attack order.
        if attack_base_objective and (
            committed_substage == "ATTACK_BASE"
            or army_reached_enemy_base
            or (steps_since_objective_reissue >= objective_reissue_interval and marine_count >= 1)
        ):
            attack_agent_action = _build_decision(attack_base_objective, f"attack_agent:{stage}:structure_pressure")
        elif push_through and not army_reached_enemy_base and army_near_enemy_base_count >= 1:
            attack_agent_action = _build_decision(push_through, f"attack_agent:{stage}:near_enemy_push")
        elif push_through and not army_reached_enemy_base:
            attack_agent_action = _build_decision(push_through, f"attack_agent:{stage}:push_forward")
        elif commit_attack and marine_count >= 1:
            attack_agent_action = _build_decision(commit_attack, f"attack_agent:{stage}:keep_pressure")
        elif rally_forward and marine_count >= 2:
            attack_agent_action = _build_decision(rally_forward, f"attack_agent:{stage}:send_reinforcements")
        if not build_agent_action and supply_tight and build_supply:
            build_agent_action = _build_decision(build_supply, f"build_agent:{stage}:maintain_supply")
        elif not build_agent_action and train_marine and idle_barracks > 0:
            build_agent_action = _build_decision(train_marine, f"build_agent:{stage}:reinforce_pipeline")

    elif stage == "retreat_rebuild":
        if bool(context.get("under_attack_now")) and defend:
            attack_agent_action = _build_decision(defend, "attack_agent:retreat_rebuild:hold_base")
        if not build_agent_action and supply_tight and build_supply:
            build_agent_action = _build_decision(build_supply, "build_agent:retreat_rebuild:maintain_supply")
        elif not build_agent_action and build_barracks and barracks_total < target_barracks:
            build_agent_action = _build_decision(build_barracks, "build_agent:retreat_rebuild:refill_barracks")
        elif not build_agent_action and train_marine and idle_barracks > 0:
            build_agent_action = _build_decision(train_marine, "build_agent:retreat_rebuild:rebuild_army")
        if combined_force >= 8 and rally_forward:
            attack_agent_action = _build_decision(rally_forward, "attack_agent:retreat_rebuild:repush_ready")

    if build_agent_action is None:
        if train_marine and idle_barracks > 0:
            build_agent_action = _build_decision(train_marine, f"build_agent:{stage}:default_reinforce")
        elif build_barracks and barracks_total < max(target_barracks, 1):
            build_agent_action = _build_decision(build_barracks, f"build_agent:{stage}:default_build_barracks")
        elif supply_tight and build_supply:
            build_agent_action = _build_decision(build_supply, f"build_agent:{stage}:default_supply")

    if attack_agent_action is None:
        if committed_substage == "ATTACK_BASE" and attack_base_objective:
            attack_agent_action = _build_decision(attack_base_objective, f"attack_agent:{stage}:default_attack_base")
        elif push_through and (commit_ready or commit_latched):
            attack_agent_action = _build_decision(push_through, f"attack_agent:{stage}:default_push_through")
        elif commit_attack and (commit_ready or commit_latched):
            attack_agent_action = _build_decision(commit_attack, f"attack_agent:{stage}:default_commit_fallback")
        elif rally_forward and marine_count >= 2:
            attack_agent_action = _build_decision(rally_forward, f"attack_agent:{stage}:default_rally")

    attack_agent_ready = bool(attack_agent_action) and not bool(context.get("under_attack_now"))
    early_handoff_ready = attack_agent_ready and (
        commit_ready
        or stage in {"rally_forward", "commit_attack", "sustain", "sustain_wait"}
        or (stage == "build_army" and marine_count >= 2)
    )
    build_loop_detected = (
        attack_agent_ready
        and len(recent_actions) >= 2
        and all(
            ("train 1 marine" in action)
            or ("train 1 scv" in action)
            or ("build 1 barracks" in action)
            or ("build 1 supply depot" in action)
            for action in recent_actions
        )
    )

    if commit_ready and stage in {"rally_forward", "commit_attack", "sustain", "sustain_wait"}:
        commit_latched = True

    chosen_owner = owner
    selected = build_agent_action or attack_agent_action
    if commit_latched or owner == "attack_agent" or early_handoff_ready or build_loop_detected:
        chosen_owner = "attack_agent"
        selected = attack_agent_action or build_agent_action
    elif owner == "build_agent":
        chosen_owner = "build_agent"
        selected = build_agent_action or attack_agent_action

    if not selected:
        return None

    selected = dict(selected)
    selected["selected_agent"] = chosen_owner
    selected["commit_latched"] = commit_latched
    selected["attack_stage"] = stage
    selected["committed_substage"] = committed_substage
    selected["handoff_reason"] = (
        "commit_latched"
        if commit_latched
        else "attack_agent_owner"
        if owner == "attack_agent"
        else "early_handoff_ready"
        if early_handoff_ready
        else "break_build_loop"
        if build_loop_detected
        else "build_agent_default"
    )
    selected["build_agent_action"] = dict(build_agent_action or {})
    selected["attack_agent_action"] = dict(attack_agent_action or {})
    return selected


def _choose_forced_build_fallback(
    raw_legal: List[str], context: Dict[str, Any], *, production_biased: bool = False
) -> Dict[str, Any]:
    """Simple build heuristic for forced-objective-diagnostic pre-attack phase.

    production_biased=True: never trains SCV; aggressively builds 2 barracks then
    continuously trains marines.  Designed to maximise marine accumulation rate for
    the very_easy / easy-prod-bias diagnostic presets.
    """
    supply_used = int(context.get("supply_used", 0) or 0)
    supply_cap = int(context.get("supply_cap", 0) or 0)
    supply_tight = supply_used >= max(0, supply_cap - 2)
    barracks_total = int(context.get("barracks_total", 0) or 0)
    idle_barracks = int(context.get("idle_barracks", 0) or 0)

    build_supply = _first_matching_action(
        raw_legal, lambda a: "supply depot" in a.lower() and infer_action_family(a) == "BUILD"
    )
    build_barracks = _first_matching_action(
        raw_legal, lambda a: "barracks" in a.lower() and infer_action_family(a) == "BUILD"
    )
    train_marine = _first_matching_action(
        raw_legal, lambda a: "marine" in a.lower() and infer_action_family(a) == "TRAIN"
    )
    train_scv = _first_matching_action(
        raw_legal, lambda a: "scv" in a.lower() and infer_action_family(a) == "TRAIN"
    )
    # ── 新增：Refinery / Factory / Hellion 查找函数 ─────────
    build_refinery = _first_matching_action(
        raw_legal, lambda a: "refinery" in a.lower() or "vespene geyser" in a.lower()
    )
    build_factory = _first_matching_action(
        raw_legal, lambda a: "factory" in a.lower()
    )
    train_hellion = _first_matching_action(
        raw_legal, lambda a: "hellion" in a.lower()
    )

    if production_biased:
        # ── TECH TREE (production_biased): 3 Barracks → Refinery → Factory → Hellions ──
        factory_total = int(context.get("factory_total", 0) or 0)

        # 优先级 1: 供应阻塞 → 造 Supply Depot
        if supply_tight and build_supply:
            return _build_decision(build_supply, "forced_diag:prod_biased:supply_unblock")

        # 优先级 2: 如果已有 Factory，训练 Hellion 对付 Zergling 群
        if train_hellion:
            return _build_decision(train_hellion, "forced_diag:prod_biased:train_hellion")

        # 优先级 3: 如果已有 Refinery 且瓦斯≥100（Factory 需要 100 瓦斯），造 Factory
        if build_factory:
            return _build_decision(build_factory, "forced_diag:prod_biased:build_factory")

        # 优先级 4: 如果兵营≥3 且还没 Refinery，造 Refinery 解锁瓦斯 → Factory 科技树
        if barracks_total >= 3 and build_refinery and factory_total == 0:
            return _build_decision(build_refinery, "forced_diag:prod_biased:tech_to_factory")

        # 优先级 5: 如果还没 Refinery、兵营<3、但可以造 Refinery，先存矿到有 75
        if barracks_total >= 2 and build_refinery and factory_total == 0:
            return _build_decision(build_refinery, "forced_diag:prod_biased:early_gas")

        # 优先级 6: 第一兵营
        if barracks_total == 0 and build_barracks:
            return _build_decision(build_barracks, "forced_diag:prod_biased:first_barracks")

        # 优先级 7: 训练机枪兵（空余兵营）
        if train_marine and idle_barracks > 0:
            return _build_decision(train_marine, "forced_diag:prod_biased:train_marine_idle_rax")

        # 优先级 8: 扩充兵营到 3 个
        if barracks_total < 3 and build_barracks:
            return _build_decision(build_barracks, f"forced_diag:prod_biased:barracks_{barracks_total+1}")

        # 优先级 9: 训练机枪兵（甚至无空闲兵营）
        if train_marine:
            return _build_decision(train_marine, "forced_diag:prod_biased:train_marine")

        # 优先级 10: 造补给站
        if build_supply:
            return _build_decision(build_supply, "forced_diag:prod_biased:supply_opportunistic")

        if train_scv:
            return _build_decision(train_scv, "forced_diag:prod_biased:bootstrap_scv")
        fallback = raw_legal[0] if raw_legal else "Do nothing for one macro step"
        return _build_decision(fallback, "forced_diag:prod_biased:fallback")

    # ═══════════════════════════════════════════════════════════════
    # 非 production_biased 路径：经济优先 + 二矿/地堡/侦察
    # ═══════════════════════════════════════════════════════════════
    # 新逻辑：用优先级链替代 if-elif，消除 "造兵被建筑卡住" 的死循环
    # 优先级: 供应＞二矿＞地堡＞造兵＞扩张兵营＞侦察

    if supply_tight and build_supply:
        return _build_decision(build_supply, "forced_diag:build:maintain_supply")

    # ── 兵营动态扩充：二矿后优先保证 ≥3 兵营维持产能 ─────
    townhalls = int(context.get("townhalls", 1) or 1)
    if townhalls >= 2 and barracks_total < 3 and build_barracks:
        return _build_decision(build_barracks, "forced_diag:build:barracks_scaling_for_two_base")

    # ── 二矿扩展（400矿且未开矿） ─────────────────────────
    build_cc = _first_matching_action(raw_legal, lambda a: "command center" in a.lower() or "expansion" in a.lower())
    if build_cc:
        return _build_decision(build_cc, "forced_diag:build:expand_natural")

    # ── 地堡防守（100矿+兵营就绪） ────────────────────────
    build_bunker = _first_matching_action(raw_legal, lambda a: "bunker" in a.lower())
    if build_bunker:
        return _build_decision(build_bunker, "forced_diag:build:defensive_bunker")

    # ── 训练机枪兵（最高效的战斗力产出） ─────────────────
    if train_marine:
        return _build_decision(train_marine, "forced_diag:build:train_marine")

    # ── 训练 SCV：保持经济增长 ───────────────────────────
    if train_scv:
        return _build_decision(train_scv, "forced_diag:build:train_scv")

    # ── 扩建兵营 ─────────────────────────────────────────
    if build_barracks:
        return _build_decision(build_barracks, "forced_diag:build:build_barracks")

    if build_supply:
        return _build_decision(build_supply, "forced_diag:build:build_supply")

    # ── 早期侦察（仅限前3分钟，派SCV探路） ──────────────
    scout_action = _first_matching_action(raw_legal, lambda a: "scout" in a.lower())
    if scout_action:
        return _build_decision(scout_action, "forced_diag:build:scout")

    fallback = raw_legal[0] if raw_legal else "Do nothing for one macro step"
    return _build_decision(fallback, "forced_diag:build:fallback")


def _choose_marine_rush_action(
    raw_legal: List[str],
    context: Dict[str, Any],
    *,
    step_idx: int,
    committed: bool,
    attack_threshold: int = 12,
) -> Dict[str, Any]:
    """Dead-simple marine flood action selector.

    Build phase: SCV to 16 → depot → 3 barracks → marines.
    Attack phase: attack-move every step, train marine every other step.
    Force-injects attack command even when under_attack_now blocks legal_actions.
    """
    marine_count = int(context.get("marine_count", 0) or 0)
    barracks_total = int(context.get("barracks_total", 0) or 0)
    idle_barracks = int(context.get("idle_barracks", 0) or 0)
    workers = int(context.get("workers", 0) or 0)
    supply_used = int(context.get("supply_used", 0) or 0)
    supply_cap = int(context.get("supply_cap", 0) or 0)
    supply_tight = supply_used >= max(0, supply_cap - 2)

    find = lambda pred: _first_matching_action(raw_legal, pred)
    build_supply = find(lambda a: "supply depot" in a.lower() and infer_action_family(a) == "BUILD")
    build_barracks = find(lambda a: "barracks" in a.lower() and infer_action_family(a) == "BUILD")
    train_marine = find(lambda a: "marine" in a.lower() and infer_action_family(a) == "TRAIN")
    train_scv = find(lambda a: "scv" in a.lower() and infer_action_family(a) == "TRAIN")
    push_through = find(lambda a: "push through" in a.lower())
    commit_attack = find(lambda a: "attack the enemy start location" in a.lower())
    attack_base = find(lambda a: "enemy base objective" in a.lower() or "visible enemy structures" in a.lower())

    army_reached = bool(context.get("army_reached_enemy_base"))
    structure_pressure = bool(context.get("structure_pressure_active"))

    # ---------- ATTACK PHASE ----------
    if committed:
        # Strategy: maximize marine production while maintaining attack pressure.
        # Re-issue attack every 3rd step to send newly trained marines forward.
        # Other steps: prioritize marine training.

        # Always unblock supply first
        if supply_tight and build_supply:
            return _build_decision(build_supply, "marine_rush:attack:supply")

        # Every 4th step: re-issue attack command to send new marines forward.
        # Other 3 steps: train marines (fills 3 barracks - each step fills one).
        should_reissue_attack = (step_idx % 4 == 0)
        if should_reissue_attack and marine_count >= 2:
            if (army_reached or structure_pressure) and attack_base:
                return _build_decision(attack_base, "marine_rush:attack:structures")
            # Near enemy base: use push_through (MOVE) to stride past perimeter.
            # In transit (not yet at base): use commit_attack (ATTACK-move) for focus fire.
            army_near_base = int(context.get("army_near_enemy_base_count", 0) or 0)
            if army_near_base >= 1 and push_through:
                return _build_decision(push_through, "marine_rush:attack:near_base_push_through")
            if commit_attack:
                return _build_decision(commit_attack, "marine_rush:attack:attack_move")
            # Force-inject
            if army_reached or structure_pressure:
                return _build_decision(
                    "Attack visible enemy structures at the enemy base objective with the standing army",
                    "marine_rush:attack:force_structures",
                )
            return _build_decision(
                "Attack the enemy start location with the standing army",
                "marine_rush:attack:force_attack_move",
            )

        # Train marines whenever possible (other 2/3 of steps)
        if train_marine and idle_barracks > 0:
            return _build_decision(train_marine, "marine_rush:attack:reinforce")

        # If nothing to train, reissue attack
        if marine_count >= 2:
            if (army_reached or structure_pressure) and attack_base:
                return _build_decision(attack_base, "marine_rush:attack:structures_fill")
            army_near_base = int(context.get("army_near_enemy_base_count", 0) or 0)
            if army_near_base >= 1 and push_through:
                return _build_decision(push_through, "marine_rush:attack:near_base_push_through_fill")
            if commit_attack:
                return _build_decision(commit_attack, "marine_rush:attack:attack_fill")
            if army_reached or structure_pressure:
                return _build_decision(
                    "Attack visible enemy structures at the enemy base objective with the standing army",
                    "marine_rush:attack:force_structures_fill",
                )
            return _build_decision(
                "Attack the enemy start location with the standing army",
                "marine_rush:attack:force_fill",
            )

        # Rebuild when no marines
        if train_marine:
            return _build_decision(train_marine, "marine_rush:attack:rebuild")
        if build_barracks and barracks_total < 3:
            return _build_decision(build_barracks, "marine_rush:attack:rebuild_rax")
        if train_scv and workers < 16:
            return _build_decision(train_scv, "marine_rush:attack:rebuild_scv")
        fallback = raw_legal[0] if raw_legal else "Do nothing for one macro step"
        return _build_decision(fallback, "marine_rush:attack:fallback")

    # ---------- BUILD PHASE ----------
    # Supply unblock first
    if supply_tight and build_supply:
        return _build_decision(build_supply, "marine_rush:build:supply")
    # First barracks ASAP
    if barracks_total == 0 and build_barracks:
        return _build_decision(build_barracks, "marine_rush:build:rax1")
    # Train marines from idle barracks
    if train_marine and idle_barracks > 0:
        return _build_decision(train_marine, "marine_rush:build:train")
    # Second and third barracks
    if barracks_total < 3 and build_barracks:
        return _build_decision(build_barracks, "marine_rush:build:rax_expand")
    # Train SCV up to 16 for economy (only if no marines to train)
    if train_scv and workers < 16:
        return _build_decision(train_scv, "marine_rush:build:scv")
    # Marines even without idle flag
    if train_marine:
        return _build_decision(train_marine, "marine_rush:build:train_any")
    # Pre-build supply
    if build_supply:
        return _build_decision(build_supply, "marine_rush:build:pre_supply")
    # Bootstrap SCV
    if train_scv:
        return _build_decision(train_scv, "marine_rush:build:bootstrap")
    fallback = raw_legal[0] if raw_legal else "Do nothing for one macro step"
    return _build_decision(fallback, "marine_rush:build:fallback")


def _choose_forced_objective_action(
    raw_legal: List[str],
    *,
    context: Dict[str, Any],
    history: List[Dict[str, Any]],
    force_threshold: int = 3,
) -> Optional[Dict[str, Any]]:
    """
    Forced-path diagnostic action selector.
    Bypasses all LLM/RAG/arbitration logic. Once army >= force_threshold,
    deterministically issues push_through → attack_base → attack_with_army fallback.
    Returns None during build-up phase to let the build fallback handle things.
    """
    marine_count = int(context.get("marine_count", 0) or 0)
    army_reached = bool(context.get("army_reached_enemy_base"))
    structure_pressure = bool(context.get("structure_pressure_active"))

    if marine_count < force_threshold:
        return None  # Still building army

    push_through = _first_matching_action(raw_legal, lambda a: "push through" in a.lower())
    attack_base = _first_matching_action(
        raw_legal,
        lambda a: "enemy base objective" in a.lower() or "visible enemy structures" in a.lower(),
    )
    commit_attack = _first_matching_action(
        raw_legal, lambda a: "attack the enemy start location" in a.lower()
    )

    # Once army reaches enemy base, switch to structure attack and keep reissuing
    if (army_reached or structure_pressure) and attack_base:
        return _build_decision(attack_base, "forced_diag:at_base:attack_base_objective")
    # Prefer commit_attack (unit.attack = attack-move) over push_through (unit.move = walk past enemies)
    if commit_attack:
        return _build_decision(commit_attack, "forced_diag:attack_move_to_objective")
    if push_through:
        return _build_decision(push_through, "forced_diag:push_through_fallback")
    # None of the objective attack primitives are in raw legal (army_ready_to_attack=False)
    return None


def _compute_step_diagnostics(
    raw_legal: List[str],
    controller_gate: Dict[str, Any],
    decision: Dict[str, Any],
    context: Dict[str, Any],
    controller_state: Dict[str, Any],
    step_idx: int,
) -> Dict[str, Any]:
    """
    Per-step diagnostic for the objective-attack selection pipeline.
    Answers: was push_through / attack_base eligible, selected, or blocked — and why?

    Critical distinction:
    - *_in_raw_legal: action present in the adapter's legal_actions (before controller filter)
    - *_eligible: action present after controller filter (cleared to be selected)
    - *_selected: action was the actual decision this step
    - *_not_in_adapter_reason: why action not in raw legal (adapter-side gate)
    - *_block_reasons: controller-level block reasons (action was in raw but filtered out)
    """
    lock = dict(controller_state.get("tactical_lock") or {})
    filtered_legal = list(controller_gate.get("filtered_actions") or [])
    blocked_actions = list(controller_gate.get("blocked_actions") or [])

    raw_low = [a.lower() for a in raw_legal]
    filtered_low = [a.lower() for a in filtered_legal]

    push_through_raw = any("push through" in a for a in raw_low)
    attack_base_raw = any(
        "enemy base objective" in a or "visible enemy structures" in a for a in raw_low
    )
    push_through_eligible = any("push through" in a for a in filtered_low)
    attack_base_eligible = any(
        "enemy base objective" in a or "visible enemy structures" in a for a in filtered_low
    )

    def _get_block_reasons(substr: str) -> List[str]:
        for b in blocked_actions:
            if substr in str(b.get("action_text", "")).lower():
                return list(b.get("reasons", []))
        return []

    push_through_block_reasons: List[str] = (
        _get_block_reasons("push through") if push_through_raw and not push_through_eligible else []
    )
    attack_base_block_reasons: List[str] = (
        _get_block_reasons("enemy base objective") if attack_base_raw and not attack_base_eligible else []
    )
    if not attack_base_block_reasons:
        attack_base_block_reasons = (
            _get_block_reasons("visible enemy structures")
            if attack_base_raw and not attack_base_eligible
            else []
        )

    army_supply = int(context.get("army_supply", 0) or 0)
    marine_count = int(context.get("marine_count", 0) or 0)
    under_attack_now = bool(context.get("under_attack_now"))
    army_ready = bool(context.get("army_ready_to_attack"))

    push_through_not_in_adapter_reason = ""
    if not push_through_raw:
        if under_attack_now:
            push_through_not_in_adapter_reason = "under_attack_now=True"
        elif army_supply < 3:
            push_through_not_in_adapter_reason = f"army_supply={army_supply}<3"
        elif marine_count < 2:
            push_through_not_in_adapter_reason = f"marine_count={marine_count}<2"
        else:
            push_through_not_in_adapter_reason = "army_ready_to_attack=False_unknown"

    decision_text = str(decision.get("action_text", "") or "").lower()
    push_through_selected = "push through" in decision_text
    attack_base_selected = (
        "enemy base objective" in decision_text or "visible enemy structures" in decision_text
    )

    cooldown_blocked_attack = any(
        "cooldown_active:ATTACK_ARMY" in str(reason)
        for b in blocked_actions
        for reason in b.get("reasons", [])
    )

    committed = bool(lock.get("intent_committed"))
    substage = str(lock.get("committed_substage", "") or "")
    defend_selected_during_commit = (
        ("defend" in decision_text or "pull" in decision_text) and committed
    )

    return {
        "step_idx": step_idx,
        "army_ready_to_attack": army_ready,
        "army_supply": army_supply,
        "marine_count": marine_count,
        "under_attack_now": under_attack_now,
        "attack_lock_active": lock.get("locked_skill") == "attack_push",
        "attack_lock_stage": str(lock.get("stage", "") or ""),
        "intent_committed": committed,
        "committed_substage": substage,
        "push_through_in_raw_legal": push_through_raw,
        "attack_base_in_raw_legal": attack_base_raw,
        "push_through_eligible": push_through_eligible,
        "attack_base_eligible": attack_base_eligible,
        "push_through_selected": push_through_selected,
        "attack_base_selected": attack_base_selected,
        "push_through_not_in_adapter_reason": push_through_not_in_adapter_reason,
        "push_through_block_reasons": push_through_block_reasons,
        "attack_base_block_reasons": attack_base_block_reasons,
        "cooldown_blocked_attack": cooldown_blocked_attack,
        "defend_selected_during_commit": defend_selected_during_commit,
        "army_near_enemy_base_count": int(context.get("army_near_enemy_base_count", 0) or 0),
        "army_reached_enemy_base": bool(context.get("army_reached_enemy_base")),
    }


def _aggregate_step_diagnostics(trace: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Aggregate per-step diagnostics into a summary that answers the blocking question."""
    push_through_eligible_steps = 0
    push_through_selected_steps = 0
    push_through_not_in_adapter_steps = 0
    push_through_controller_blocked_steps = 0
    attack_base_eligible_steps = 0
    attack_base_selected_steps = 0
    attack_base_not_in_adapter_steps = 0
    attack_base_controller_blocked_steps = 0
    cooldown_blocked_attack_steps = 0
    defend_interrupt_during_commit_count = 0
    army_ready_true_steps = 0
    attack_lock_active_steps = 0
    push_through_block_reason_counts: Dict[str, int] = {}
    attack_base_block_reason_counts: Dict[str, int] = {}
    push_through_not_in_adapter_reasons: Dict[str, int] = {}

    for item in trace:
        diag = item.get("step_diag")
        if not diag:
            continue
        if diag.get("push_through_eligible"):
            push_through_eligible_steps += 1
        if diag.get("push_through_selected"):
            push_through_selected_steps += 1
        if diag.get("attack_base_eligible"):
            attack_base_eligible_steps += 1
        if diag.get("attack_base_selected"):
            attack_base_selected_steps += 1
        # Not-in-adapter: attack lock is active but push_through missing from raw legal
        if diag.get("attack_lock_active") and not diag.get("push_through_in_raw_legal"):
            push_through_not_in_adapter_steps += 1
            reason = str(diag.get("push_through_not_in_adapter_reason", "") or "")
            if reason:
                push_through_not_in_adapter_reasons[reason] = (
                    push_through_not_in_adapter_reasons.get(reason, 0) + 1
                )
        if diag.get("attack_lock_active") and not diag.get("attack_base_in_raw_legal"):
            attack_base_not_in_adapter_steps += 1
        # Controller-blocked: in raw legal but not in filtered
        if diag.get("push_through_in_raw_legal") and not diag.get("push_through_eligible"):
            push_through_controller_blocked_steps += 1
            for r in diag.get("push_through_block_reasons", []):
                push_through_block_reason_counts[r] = push_through_block_reason_counts.get(r, 0) + 1
        if diag.get("attack_base_in_raw_legal") and not diag.get("attack_base_eligible"):
            attack_base_controller_blocked_steps += 1
            for r in diag.get("attack_base_block_reasons", []):
                attack_base_block_reason_counts[r] = attack_base_block_reason_counts.get(r, 0) + 1
        if diag.get("cooldown_blocked_attack"):
            cooldown_blocked_attack_steps += 1
        if diag.get("defend_selected_during_commit"):
            defend_interrupt_during_commit_count += 1
        if diag.get("army_ready_to_attack"):
            army_ready_true_steps += 1
        if diag.get("attack_lock_active"):
            attack_lock_active_steps += 1

    return {
        "push_through_eligible_steps": push_through_eligible_steps,
        "push_through_selected_steps": push_through_selected_steps,
        "push_through_not_in_adapter_steps": push_through_not_in_adapter_steps,
        "push_through_controller_blocked_steps": push_through_controller_blocked_steps,
        "push_through_not_in_adapter_reasons": push_through_not_in_adapter_reasons,
        "push_through_block_reason_counts": push_through_block_reason_counts,
        "attack_base_eligible_steps": attack_base_eligible_steps,
        "attack_base_selected_steps": attack_base_selected_steps,
        "attack_base_not_in_adapter_steps": attack_base_not_in_adapter_steps,
        "attack_base_controller_blocked_steps": attack_base_controller_blocked_steps,
        "attack_base_block_reason_counts": attack_base_block_reason_counts,
        "cooldown_blocked_attack_steps": cooldown_blocked_attack_steps,
        "defend_interrupt_during_commit_count": defend_interrupt_during_commit_count,
        "army_ready_to_attack_true_steps": army_ready_true_steps,
        "attack_lock_active_steps": attack_lock_active_steps,
    }


def _action_family_counts(history: List[Dict[str, Any]]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for item in history:
        family = infer_action_family(str(item.get("action_text", "")))
        counts[family] = counts.get(family, 0) + 1
    return counts


def _build_attack_package_state(
    context: Dict[str, Any],
    history: List[Dict[str, Any]],
    controller_gate: Dict[str, Any],
    legal_actions: List[str],
) -> Dict[str, Any]:
    recent_families = [infer_action_family(str(item.get("action_text", ""))) for item in history[-6:]]
    tactical_lock = dict(controller_gate.get("tactical_lock") or {})
    attack_legal = any(infer_action_family(action) == "ATTACK" for action in legal_actions)
    rally_legal = any("rally" in action.lower() for action in legal_actions)
    marine_train_legal = any(infer_action_family(action) == "TRAIN" and "marine" in action.lower() for action in legal_actions)
    barracks_build_legal = any(infer_action_family(action) == "BUILD" and "barracks" in action.lower() for action in legal_actions)
    attack_lock_active = tactical_lock.get("locked_skill") == "attack_push" and int(
        tactical_lock.get("remaining_steps", 0) or 0
    ) > 0
    under_attack_now = bool(context.get("under_attack_now"))
    army_supply = int(context.get("army_supply", 0) or 0)
    marine_count = int(context.get("marine_count", army_supply) or army_supply)
    barracks_total = int(context.get("barracks_total", 0) or 0)
    target_barracks = int(context.get("target_barracks", 1) or 1)
    workers = int(context.get("workers", 0) or 0)
    time_seconds = int(context.get("time_seconds", 0) or 0)
    should_prepare = (
        not under_attack_now
        and (
            (time_seconds >= 100 and bool(context.get("need_more_barracks")) and workers >= 12)
            or army_supply >= 4
            or (workers >= 12 and time_seconds >= 90)
        )
        and not attack_lock_active
    )
    should_rally = (
        rally_legal
        and not under_attack_now
        and not attack_lock_active
        and (
            bool(context.get("army_ready_to_rally"))
            or marine_count >= 2
        )
        and not bool(context.get("army_ready_to_attack"))
    )
    should_commit = (
        attack_legal
        and not under_attack_now
        and (
            bool(context.get("army_ready_to_attack"))
            or (army_supply >= 6 and marine_count >= 4 and time_seconds >= 220)
        )
    )
    return {
        "attack_legal": attack_legal,
        "rally_legal": rally_legal,
        "attack_lock_active": attack_lock_active,
        "recent_attack_count": recent_families.count("ATTACK"),
        "recent_scout_count": recent_families.count("SCOUT"),
        "recent_train_count": recent_families.count("TRAIN"),
        "marine_train_legal": marine_train_legal,
        "barracks_build_legal": barracks_build_legal,
        "should_prepare": should_prepare,
        "should_rally": should_rally,
        "should_commit": should_commit,
        "time_seconds": time_seconds,
        "workers": workers,
        "army_supply": army_supply,
        "marine_count": marine_count,
        "barracks_total": barracks_total,
        "target_barracks": target_barracks,
    }


def _score_attack_package(
    action_text: str,
    *,
    context: Dict[str, Any],
    history: List[Dict[str, Any]],
    controller_gate: Dict[str, Any],
    legal_actions: List[str],
) -> Dict[str, Any]:
    family = infer_action_family(action_text)
    low = action_text.lower()
    package = _build_attack_package_state(context, history, controller_gate, legal_actions)
    bonus = 0.0
    reasons: List[str] = []

    if package["attack_lock_active"]:
        if family == "ATTACK":
            bonus += 8.0
            reasons.append("attack_package_commit_lock_prefers_attack")
        elif family == "TRAIN" and "marine" in low:
            bonus += 2.5
            reasons.append("attack_package_commit_lock_prefers_reinforcement")
        elif family == "BUILD" and "supply depot" in low and int(context.get("supply_left", 0) or 0) <= 0:
            bonus += 1.5
            reasons.append("attack_package_commit_lock_maintain_supply")
        elif family == "DEFEND" and bool(context.get("under_attack_now")):
            bonus += 3.5
            reasons.append("attack_package_commit_lock_emergency_defend")
        else:
            bonus -= 5.0
            reasons.append("attack_package_commit_lock_suppresses_context_switch")
        return {"attack_bonus": bonus, "attack_reasons": reasons, "attack_package": package}

    if package["should_commit"]:
        if family == "ATTACK" and "attack" in low:
            bonus += 10.0
            reasons.append("attack_package_attack_window_open")
            if int(context.get("enemy_visible_total", 0) or 0) > 0:
                bonus += 1.0
                reasons.append("attack_package_enemy_contact_convert_pressure")
        elif family == "ATTACK" and "rally" in low:
            bonus += 3.0
            reasons.append("attack_package_rally_keeps_army_forward_before_commit")
        elif family == "TRAIN" and "marine" in low:
            bonus += 2.0
            reasons.append("attack_package_reinforce_before_or_during_push")
        elif family == "BUILD" and "supply depot" in low and int(context.get("supply_left", 0) or 0) <= 1:
            bonus += 1.5
            reasons.append("attack_package_keep_push_unblocked")
        elif family == "SCOUT":
            bonus -= 4.0
            reasons.append("attack_package_skip_late_scout_when_push_ready")
        elif family == "TRAIN" and "scv" in low and int(context.get("workers", 0) or 0) >= 18:
            bonus -= 3.0
            reasons.append("attack_package_reduce_worker_ramp_when_push_ready")
        elif family == "BUILD" and "barracks" in low:
            bonus -= 2.0
            reasons.append("attack_package_prefer_using_existing_army_now")
    elif package["should_rally"]:
        if family == "ATTACK" and "rally" in low:
            bonus += 8.0
            reasons.append("attack_package_rally_window_open")
        elif family == "TRAIN" and "marine" in low:
            bonus += 3.5
            reasons.append("attack_package_rally_window_prefers_more_marines")
        elif family == "BUILD" and "supply depot" in low and int(context.get("supply_left", 0) or 0) <= 1:
            bonus += 1.5
            reasons.append("attack_package_rally_window_maintain_supply")
        elif family == "SCOUT":
            bonus -= 4.5
            reasons.append("attack_package_skip_scout_during_rally_window")
        elif family == "TRAIN" and "scv" in low and int(context.get("workers", 0) or 0) >= 16:
            bonus -= 4.0
            reasons.append("attack_package_rally_window_reduce_more_workers")
    elif package["should_prepare"]:
        if family == "TRAIN" and "marine" in low:
            bonus += 6.0
            reasons.append("attack_package_prepare_more_marines")
        elif family == "BUILD" and "barracks" in low and package["barracks_build_legal"]:
            bonus += 7.0
            reasons.append("attack_package_prepare_barracks_before_more_workers")
        elif family == "BUILD" and "supply depot" in low and int(context.get("supply_left", 0) or 0) <= 2:
            bonus += 2.0
            reasons.append("attack_package_prepare_supply")
        elif family == "SCOUT" and int(context.get("time_seconds", 0) or 0) >= 30:
            bonus -= 7.0
            reasons.append("attack_package_reduce_scout_during_attack_setup")
        elif family == "TRAIN" and "scv" in low and int(context.get("workers", 0) or 0) >= 16:
            bonus -= 2.5
            reasons.append("attack_package_shift_from_workers_to_military_setup")

    if (
        family == "BUILD"
        and "barracks" in low
        and package["barracks_build_legal"]
        and package["barracks_total"] < package["target_barracks"]
    ):
        bonus += 3.0
        reasons.append("attack_package_fill_target_barracks")
    if (
        family == "TRAIN"
        and "marine" in low
        and package["marine_train_legal"]
        and package["barracks_total"] >= 1
    ):
        bonus += 2.5
        reasons.append("attack_package_use_ready_barracks")
    if (
        family == "TRAIN"
        and "scv" in low
        and int(context.get("workers", 0) or 0) >= 12
        and int(context.get("time_seconds", 0) or 0) >= 90
    ):
        bonus -= 3.0
        reasons.append("attack_package_earlier_worker_cap_for_all_in")

    if (
        family == "TRAIN"
        and "scv" in low
        and (
            package["barracks_total"] >= 1
            or package["should_rally"]
            or package["should_commit"]
            or int(context.get("workers", 0) or 0) >= 14
        )
    ):
        bonus -= 4.0
        reasons.append("attack_package_cap_workers_for_one_base_push")

    if (
        family == "TRAIN"
        and "scv" in low
        and int(context.get("workers", 0) or 0) >= 14
        and (
            bool(context.get("need_more_barracks"))
            or package["marine_train_legal"]
            or package["should_rally"]
            or package["should_commit"]
        )
    ):
        bonus -= 6.0
        reasons.append("attack_package_penalize_extra_workers_during_attack_setup")
    if (
        family == "BUILD"
        and "barracks" in low
        and package["barracks_build_legal"]
        and not package["marine_train_legal"]
        and int(context.get("time_seconds", 0) or 0) >= 140
    ):
        bonus += 2.0
        reasons.append("attack_package_force_first_barracks_if_none_ready")
    if (
        family == "TRAIN"
        and "marine" in low
        and package["marine_train_legal"]
        and int(context.get("army_supply", 0) or 0) < 12
        and not bool(context.get("under_attack_now"))
    ):
        bonus += 2.0
        reasons.append("attack_package_force_marine_mass_until_push_threshold")
    if family == "ATTACK" and "attack" in low and package["marine_count"] < 4:
        bonus -= 6.0
        reasons.append("attack_package_avoid_premature_attack")
    if family == "ATTACK" and "rally" in low and package["marine_count"] >= 2:
        bonus += 2.5
        reasons.append("attack_package_use_rally_once_marines_exist")

    if package["recent_attack_count"] >= 1 and family == "ATTACK":
        bonus += 1.0
        reasons.append("attack_package_follow_through_recent_attack")
    if package["recent_scout_count"] >= 2 and family == "SCOUT":
        bonus -= 3.0
        reasons.append("attack_package_penalize_repeated_scout")

    return {"attack_bonus": bonus, "attack_reasons": reasons, "attack_package": package}


def get_json(url: str, timeout: float = 30.0) -> Dict[str, Any]:
    r = requests.get(url, timeout=timeout)
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, dict):
        raise ValueError(f"Expected dict from {url}, got {type(data)}")
    return data


def get_text(url: str, timeout: float = 30.0) -> str:
    r = requests.get(url, timeout=timeout)
    r.raise_for_status()
    return r.text


def post_json(url: str, payload: Dict[str, Any], timeout: float = 30.0) -> Dict[str, Any]:
    r = requests.post(url, json=payload, timeout=timeout)
    data = r.json()
    if not isinstance(data, dict):
        raise ValueError(f"Expected dict from {url}, got {type(data)}")
    return data


def choose_baseline_local(legal_actions: List[str]) -> Dict[str, Any]:
    ordered_patterns = [
        "Build 1 Barracks",
        "Build 1 Supply Depot",
        "Train 1 SCV",
        "Train 1 Marine",
        "Send 1 SCV to scout",
        "Attack the enemy start location",
        "Pull 4 SCVs to defend",
        "Do nothing",
    ]
    for pattern in ordered_patterns:
        for action in legal_actions:
            if pattern.lower() in action.lower():
                return {
                    "action_text": action,
                    "action_type": infer_action_family(action),
                    "why": f"baseline_prefers_{pattern.lower().replace(' ', '_')}",
                }
    fallback = legal_actions[0] if legal_actions else "Do nothing for one macro step"
    return {
        "action_text": fallback,
        "action_type": infer_action_family(fallback),
        "why": "baseline_fallback_first_legal_action",
    }


def choose_ranked_local(
    obs_text: str,
    legal_actions: List[str],
    history: List[Dict[str, Any]],
    status: Dict[str, Any],
    controller_gate: Dict[str, Any],
    rag_db_path: Optional[str],
    rag_topk: int,
    use_rag: bool,
    use_attack_package: bool = False,
) -> Dict[str, Any]:
    context = extract_strategy_context(obs_text, status=status)
    if use_rag:
        retrieved = retrieve_strategy_docs(
            obs_text,
            legal_actions=legal_actions,
            history=history,
            context=context,
            db_path=rag_db_path,
            topk=rag_topk,
        )
    else:
        retrieved = {
            "docs": [],
            "latency_ms": 0.0,
        }

    rows: List[Dict[str, Any]] = []
    recent_actions = [str(item.get("action_text", "")) for item in history[-8:]]
    recent_families = [infer_action_family(action) for action in recent_actions if action]
    step_idx = len(history)
    for action in legal_actions:
        strategic = score_action_strategy(
            action,
            context=context,
            retrieved=retrieved,
            history=history,
        )
        family = infer_action_family(action)
        tie_break = 0.0
        if family == "DEFEND":
            tie_break = 0.4
        elif family == "ATTACK":
            tie_break = 0.3
        elif family == "TRAIN":
            tie_break = 0.2
        elif family == "SCOUT":
            tie_break = 0.1
        if family == "NO_OP" and len(legal_actions) > 1:
            tie_break -= 100.0
        if action in recent_actions[-2:]:
            tie_break -= 3.0
        if family == "SCOUT":
            scout_repeats = sum(1 for x in recent_families[-4:] if x == "SCOUT")
            tie_break -= 2.5 * scout_repeats
            if step_idx >= 12:
                tie_break -= 3.0
            if int(context.get("enemy_visible_total", 0) or 0) > 0:
                tie_break -= 4.0
        if family == "DEFEND":
            defend_repeats = sum(1 for x in recent_families[-3:] if x == "DEFEND")
            tie_break -= 4.0 * defend_repeats
            if recent_families[-1:] == ["DEFEND"]:
                tie_break -= 4.0
        if family == "ATTACK":
            if step_idx < 20:
                tie_break -= 1.5
            if recent_families[-2:].count("ATTACK") > 0:
                tie_break -= 2.0
        if family == "TRAIN" and "marine" in action.lower():
            if int(context.get("enemy_visible_total", 0) or 0) > 0:
                tie_break += 2.0
            if recent_families[-2:].count("SCOUT") >= 1:
                tie_break += 1.0
        if family == "TRAIN" and "scv" in action.lower():
            if step_idx >= 40 and int(context.get("workers", 0) or 0) >= 28:
                tie_break -= 2.0
        if family == "BUILD" and "barracks" in action.lower() and recent_families[-2:].count("BUILD") >= 1:
            tie_break -= 2.0
        attack_shape = {
            "attack_bonus": 0.0,
            "attack_reasons": [],
            "attack_package": {},
        }
        if use_attack_package:
            attack_shape = _score_attack_package(
                action,
                context=context,
                history=history,
                controller_gate=controller_gate,
                legal_actions=legal_actions,
            )
        rows.append(
            {
                "action_text": action,
                "action_type": family,
                "strategy_bonus": strategic["strategy_bonus"],
                "reasons": strategic["reasons"],
                "tie_break": tie_break,
                "attack_bonus": attack_shape["attack_bonus"],
                "attack_reasons": attack_shape["attack_reasons"],
                "attack_package": attack_shape["attack_package"],
                "composite_score": strategic["strategy_bonus"] + tie_break + attack_shape["attack_bonus"],
            }
        )
    rows.sort(key=lambda row: row["composite_score"], reverse=True)
    best = rows[0]
    return {
        "action_text": best["action_text"],
        "action_type": best["action_type"],
        "why": ", ".join(best["reasons"]) or "highest_strategy_score",
        "retrieved_titles": [doc["title"] for doc in retrieved["docs"]],
        "retrieval_latency_ms": retrieved["latency_ms"],
        "rag_enabled": use_rag,
        "attack_package_enabled": use_attack_package,
        "controller_phase": controller_gate.get("phase", ""),
        "tactical_lock": controller_gate.get("tactical_lock", {}),
        "blocked_actions": controller_gate.get("blocked_actions", []),
        "cooldown_summary": controller_gate.get("cooldown_summary", []),
        "attack_package": best.get("attack_package", {}),
        "ranked": rows,
    }


def wait_until_ready(status_url: str, timeout_s: float = 30.0, poll_interval_s: float = 0.2) -> Dict[str, Any]:
    start = time.time()
    last: Dict[str, Any] = {}
    while time.time() - start < timeout_s:
        last = get_json(status_url)
        if last.get("ended"):
            return last
        has_fixture_shape = "resource_snapshot" in last and "derived_signals" in last and "recent_events" in last
        if has_fixture_shape and "waiting_for_command" not in last:
            return last
        if last.get("started") and last.get("waiting_for_command") and int(last.get("pending_queue", 0) or 0) == 0:
            return last
        time.sleep(poll_interval_s)
    raise TimeoutError(f"Timed out waiting for adapter readiness. Last status: {json.dumps(last, ensure_ascii=False)[:500]}")


def run_episode(
    *,
    mode: str,
    obs_url: str,
    legal_actions_url: str,
    status_url: str,
    apply_url: str,
    max_steps: int,
    rag_db_path: Optional[str],
    rag_topk: int,
    out_trace: Optional[str],
    use_controller_gate: bool = True,
    attack_threshold_marines: int = 6,
    attack_timing_override_step: int = 320,
    attack_timing_override_min: int = 4,
    forced_commit_threshold: int = 3,
    forced_production_biased: bool = False,
    forced_transit_control: bool = False,
    forced_assemble_threshold: int = 10,
) -> Dict[str, Any]:
    history: List[Dict[str, Any]] = []
    trace: List[Dict[str, Any]] = []
    controller_state = make_controller_state()
    controller_state = set_attack_plan_config(
        controller_state,
        threshold_marines=attack_threshold_marines,
        timing_override_step=attack_timing_override_step,
        timing_override_min=attack_timing_override_min,
    )
    started_status = wait_until_ready(status_url, timeout_s=120.0)
    transit_state = make_transit_state(assemble_threshold=forced_assemble_threshold)
    _army_committed_latch = False  # Once True, never goes back to False

    for step_idx in range(max_steps):
        _transit_step_diag: Dict[str, Any] = {}
        status = get_json(status_url)
        if status.get("ended"):
            break
        obs_text = get_text(obs_url)
        legal_actions_raw = requests.get(legal_actions_url, timeout=30).json()
        legal_actions = [normalize_action_text(str(x)) for x in legal_actions_raw] if isinstance(legal_actions_raw, list) else []
        if not legal_actions:
            break
        context_before = extract_strategy_context(obs_text, status=status)
        if mode == "attack_package_local":
            controller_state = _maybe_activate_attack_plan(
                controller_state,
                context=context_before,
                step_idx=step_idx,
            )
        elif mode == "forced_objective_diagnostic":
            # Activate the attack push lock as soon as the army meets the forced threshold
            # (for substage tracking), even though we bypass the controller filter for selection.
            marine_count_now = int(context_before.get("marine_count", 0) or 0)
            if marine_count_now >= forced_commit_threshold:
                lock_now = dict(controller_state.get("tactical_lock") or {})
                if lock_now.get("locked_skill") != "attack_push":
                    controller_state = activate_attack_push_lock(
                        controller_state,
                        step_idx=step_idx,
                        stage="commit_attack",
                        reason=f"forced_diag:army_threshold_met:{marine_count_now}>={forced_commit_threshold}",
                        context=context_before,
                    )

        # Always compute controller gate (used for diagnostics and for non-forced modes)
        if use_controller_gate:
            controller_gate = filter_legal_actions(
                legal_actions,
                controller_state=controller_state,
                context=context_before,
                step_idx=step_idx,
            )
            filtered_legal_actions = list(controller_gate.get("filtered_actions", [])) or list(legal_actions)
        else:
            controller_gate = {
                **build_controller_summary(controller_state, step_idx, context_before),
                "filtered_actions": list(legal_actions),
                "blocked_actions": [],
                "cooldown_summary": [],
                "push_through_in_legal": any("push through" in a.lower() for a in legal_actions),
                "attack_base_in_legal": any(
                    ("enemy base objective" in a.lower() or "visible enemy structures" in a.lower())
                    for a in legal_actions
                ),
                "push_through_eligible": any("push through" in a.lower() for a in legal_actions),
                "attack_base_eligible": any(
                    ("enemy base objective" in a.lower() or "visible enemy structures" in a.lower())
                    for a in legal_actions
                ),
            }
            filtered_legal_actions = list(legal_actions)
        if mode == "attack_package_local":
            tactical_lock = dict(controller_gate.get("tactical_lock") or {})
            if tactical_lock.get("locked_skill") == "attack_push":
                logger.info(
                    "[step=%s] attack_fsm_state=%s marines=%s threshold=%s",
                    step_idx,
                    tactical_lock.get("stage", ""),
                    int(context_before.get("marine_count", 0) or 0),
                    int(tactical_lock.get("commit_threshold", attack_threshold_marines) or attack_threshold_marines),
                )

        if mode == "forced_objective_diagnostic":
            marine_count_now = int(context_before.get("marine_count", 0) or 0)

            if forced_transit_control:
                # Transit-aware selection: state machine drives stage/waypoint;
                # choose_transit_action picks the action; build fallback fills gaps.
                army_committed = marine_count_now >= forced_commit_threshold or _army_committed_latch
                if army_committed:
                    _army_committed_latch = True
                transit_state, _transit_step_diag = step_transit_controller(
                    transit_state,
                    context_before,
                    army_committed=army_committed,
                )
                transit_action = choose_transit_action(
                    transit_state,
                    context_before,
                    legal_actions,
                )
                # When committed and in an attack stage but under_attack_now gates
                # all attack actions out of legal_actions, force-inject the attack
                # command.  The adapter will still execute it (checks marine existence,
                # not legal_actions membership).
                _attack_stages = {TRANSIT_MARCHING, TRANSIT_BASE_UNDER_SIEGE, TRANSIT_AT_OBJECTIVE}
                _current_stage = transit_state.get("transit_stage")
                if (
                    transit_action is None
                    and army_committed
                    and _current_stage in _attack_stages
                    and marine_count_now >= 1
                ):
                    # Interleave marine training on even steps for reinforcement
                    train_marine_avail = _first_matching_action(
                        legal_actions,
                        lambda a: "marine" in a.lower() and infer_action_family(a) == "TRAIN",
                    )
                    if train_marine_avail and step_idx % 2 == 0:
                        transit_action = _build_decision(
                            train_marine_avail,
                            f"forced_diag:bypass_committed:reinforce:{_current_stage}",
                        )
                    elif _current_stage == TRANSIT_AT_OBJECTIVE:
                        # At the objective: target structures specifically
                        transit_action = _build_decision(
                            "Attack visible enemy structures at the enemy base objective with the standing army",
                            f"forced_diag:bypass_under_attack:AT_OBJECTIVE:attack_base",
                        )
                    else:
                        transit_action = _build_decision(
                            "Attack the enemy start location with the standing army",
                            f"forced_diag:bypass_under_attack:{_current_stage}",
                        )
                if transit_action:
                    decision = transit_action
                else:
                    decision = _choose_forced_build_fallback(
                        legal_actions, context_before,
                        production_biased=forced_production_biased,
                    )
                logger.info(
                    "[transit step=%s] stage=%s wp=%s action=%s marines=%s threat=%s",
                    step_idx,
                    transit_state["transit_stage"],
                    transit_state.get("current_waypoint_id", 0),
                    decision.get("action_text", ""),
                    marine_count_now,
                    _transit_step_diag.get("threat_level", "?"),
                )
            else:
                # ── 多路并行触发器 (Fallback Mechanism) ────────────────
                # 解决"在家等到死"死锁问题，与 sc2_controller 熔断逻辑对齐。
                hellion_count_now = int(context_before.get("hellion_count", 0) or 0)
                time_seconds_now = int(context_before.get("time_seconds", 0) or 0)
                perfect_mixed = hellion_count_now >= 3 and marine_count_now >= 8
                pure_marine_fallback = marine_count_now >= 10
                timeout_fallback = time_seconds_now >= 360
                mixed_army_ready = perfect_mixed or pure_marine_fallback or timeout_fallback

                # Step 1: Always collect macro actions first (双轨制 - Macro track never stops)
                macro_action = _choose_forced_build_fallback(
                    legal_actions, context_before, production_biased=forced_production_biased
                )

                # Step 2: Check if mixed army is ready for attack (Micro track)
                if mixed_army_ready:
                    _army_committed_latch = True
                    forced_attack = _choose_forced_objective_action(
                        legal_actions,
                        context=context_before,
                        history=history,
                        force_threshold=1,  # Mixed army already meets threshold
                    )
                    if forced_attack:
                        # Dual-track: issue attack on even steps, macro on odd steps
                        if step_idx % 3 == 0:
                            decision = forced_attack
                        else:
                            # 2 out of 3 steps keep producing units at home
                            decision = macro_action
                        trigger_reason = (
                            "pure_marine_fallback" if pure_marine_fallback and not perfect_mixed
                            else "timeout_fallback" if timeout_fallback and not (perfect_mixed or pure_marine_fallback)
                            else "perfect_mixed"
                        )
                        logger.info(
                            "[dual step=%s] %s marines=%s hellions=%s army_reached=%s trigger=%s",
                            step_idx,
                            "ATTACK" if step_idx % 3 == 0 else "MACRO",
                            marine_count_now,
                            hellion_count_now,
                            bool(context_before.get("army_reached_enemy_base")),
                            trigger_reason,
                        )
                    else:
                        decision = macro_action
                else:
                    # Still building up the mixed army — stay on macro
                    decision = macro_action
                    logger.info(
                        "[dual step=%s] BUILD marines=%s hellions=%s time=%s need=8/3 or 15marines or 360s",
                        step_idx,
                        marine_count_now,
                        hellion_count_now,
                        time_seconds_now,
                    )
        elif mode == "marine_rush":
            marine_count_now = int(context_before.get("marine_count", 0) or 0)
            if marine_count_now >= forced_commit_threshold:
                _army_committed_latch = True
            decision = _choose_marine_rush_action(
                legal_actions,
                context_before,
                step_idx=step_idx,
                committed=_army_committed_latch,
                attack_threshold=forced_commit_threshold,
            )
            logger.info(
                "[marine_rush step=%s] %s action=%s marines=%s committed=%s",
                step_idx,
                "ATTACK" if _army_committed_latch else "BUILD",
                decision.get("action_text", ""),
                marine_count_now,
                _army_committed_latch,
            )
        elif mode == "baseline_local":
            decision = choose_baseline_local(legal_actions)
        elif mode in {"naive_local", "naive_rag_local", "enhanced_local", "attack_package_local"}:
            deterministic_attack = None
            if mode == "attack_package_local":
                deterministic_attack = _choose_attack_fsm_action(
                    filtered_legal_actions,
                    context=context_before,
                    controller_state=controller_state,
                    history=history,
                )
            if deterministic_attack:
                decision = deterministic_attack
            else:
                decision = choose_ranked_local(
                    obs_text,
                    filtered_legal_actions,
                    history,
                    status,
                    controller_gate,
                    rag_db_path,
                    rag_topk,
                    use_rag=mode in {"naive_rag_local", "enhanced_local", "attack_package_local"},
                    use_attack_package=mode == "attack_package_local",
                )
        else:
            raise ValueError(f"Unsupported mode: {mode}")

        payload = {
            "action": {
                "action_text": decision["action_text"],
                "action_type": decision["action_type"],
            }
        }
        apply_resp = post_json(apply_url, payload)
        next_status = wait_until_ready(status_url, timeout_s=45.0)
        context_after = extract_strategy_context(obs_text, status=next_status)
        controller_state = register_dispatched_action(
            controller_state,
            action_text=decision["action_text"],
            step_idx=step_idx,
            context_before=context_before,
            context_after=context_after,
            outcome=apply_resp,
        )
        controller_after = build_controller_summary(controller_state, step_idx + 1, context_after)
        step_diag = _compute_step_diagnostics(
            legal_actions,
            controller_gate,
            decision,
            context_before,
            controller_state,
            step_idx,
        )
        # The /apply endpoint returns a queue acknowledgment, not the execution result.
        # The actual execution result (including attack_mode) lives in last_apply_result on the status snapshot.
        exec_result = dict(next_status.get("last_apply_result") or {})
        attack_mode_from_exec = str(exec_result.get("attack_mode", "") or "")
        trace_item = {
            "step_idx": step_idx,
            "decision": decision,
            "controller_gate": controller_gate,
            "controller_after": controller_after,
            "apply_response": apply_resp,
            "exec_result": exec_result,
            "status_after": next_status,
            "env_score_flat": dict(next_status.get("env_score_flat") or {}),
            "selected_agent": decision.get("selected_agent", ""),
            "build_agent_action": dict(decision.get("build_agent_action") or {}),
            "attack_agent_action": dict(decision.get("attack_agent_action") or {}),
            "commit_latched": bool(decision.get("commit_latched", False)),
            "army_reached_enemy_base": bool((next_status.get("derived_signals") or {}).get("army_reached_enemy_base")),
            "army_near_enemy_base_count": int((next_status.get("derived_signals") or {}).get("army_near_enemy_base_count", 0) or 0),
            "structure_pressure_active": bool((next_status.get("derived_signals") or {}).get("structure_pressure_active")),
            "visible_enemy_structure_count": int((next_status.get("derived_signals") or {}).get("visible_enemy_structure_count", 0) or 0),
            "killed_value_structures": float((next_status.get("env_score_flat") or {}).get("killed_value_structures", 0.0) or 0.0),
            # Pull attack_mode from the actual execution result, not the queue acknowledgment
            "attack_mode": attack_mode_from_exec,
            "committed_attack_substage": str((controller_after.get("tactical_lock") or {}).get("committed_substage", "") or ""),
            "step_diag": step_diag,
            "transit_diag": _transit_step_diag if forced_transit_control else None,
        }
        trace.append(trace_item)
        history.append(
            {
                "action_text": decision["action_text"],
                "why": decision.get("why", ""),
            }
        )
        if next_status.get("ended"):
            break

    final_status = get_json(status_url)
    score_flat = dict(final_status.get("env_score_flat") or {})
    family_counts = _action_family_counts(history)
    attack_target_type_counts: Dict[str, int] = {}
    attack_fsm_stage_counts: Dict[str, int] = {}
    attack_mode_counts: Dict[str, int] = {}
    committed_attack_substage_counts: Dict[str, int] = {}
    first_enemy_base_contact_step: Optional[int] = None
    structure_pressure_steps = 0
    for item in trace:
        target_type = str(item.get("exec_result", item.get("apply_response", {})).get("target_type", "") or "").strip()
        if target_type:
            attack_target_type_counts[target_type] = attack_target_type_counts.get(target_type, 0) + 1
        attack_mode = str(item.get("attack_mode", "") or "").strip()
        if attack_mode:
            attack_mode_counts[attack_mode] = attack_mode_counts.get(attack_mode, 0) + 1
        stage = str(item.get("controller_after", {}).get("tactical_lock", {}).get("stage", "") or "").strip()
        if stage:
            attack_fsm_stage_counts[stage] = attack_fsm_stage_counts.get(stage, 0) + 1
        substage = str(item.get("committed_attack_substage", "") or "").strip()
        if substage:
            committed_attack_substage_counts[substage] = committed_attack_substage_counts.get(substage, 0) + 1
        if first_enemy_base_contact_step is None and bool(item.get("army_reached_enemy_base")):
            first_enemy_base_contact_step = int(item.get("step_idx", 0))
        if bool(item.get("structure_pressure_active")):
            structure_pressure_steps += 1
    selection_diagnostics = _aggregate_step_diagnostics(trace)
    summary = {
        "mode": mode,
        "episode_id": final_status.get("episode_id"),
        "started": started_status.get("started"),
        "ended": final_status.get("ended"),
        "result": final_status.get("result"),
        "win": "victory" in str(final_status.get("result", "")).lower(),
        "steps_executed": len(trace),
        "last_iteration": final_status.get("iteration"),
        "last_game_time": final_status.get("game_time"),
        "env_score_flat": score_flat,
        "controller_gate_enabled": use_controller_gate,
        "attack_plan_config": dict(controller_state.get("attack_plan_config") or {}),
        "controller_summary": build_controller_summary(
            controller_state,
            len(history),
            extract_strategy_context(get_text(obs_url), status=final_status),
        ),
        "action_family_counts": family_counts,
        "attack_action_count": family_counts.get("ATTACK", 0),
        "army_reached_enemy_base": any(bool(item.get("army_reached_enemy_base")) for item in trace),
        "first_enemy_base_contact_step": first_enemy_base_contact_step,
        "structure_pressure_steps": structure_pressure_steps,
        "killed_value_structures": float(score_flat.get("killed_value_structures", 0.0) or 0.0),
        "attack_target_type_counts": attack_target_type_counts,
        "attack_mode_counts": attack_mode_counts,
        "attack_fsm_stage_counts": attack_fsm_stage_counts,
        "committed_attack_substage_counts": committed_attack_substage_counts,
        "train_marine_count": sum(
            1 for item in history if infer_action_family(str(item.get("action_text", ""))) == "TRAIN" and "marine" in str(item.get("action_text", "")).lower()
        ),
        "selected_agent_counts": {
            "build_agent": sum(1 for item in trace if item.get("selected_agent") == "build_agent"),
            "attack_agent": sum(1 for item in trace if item.get("selected_agent") == "attack_agent"),
        },
        "repeated_action_rate_window3": repeated_action_rate(history, window=3),
        "selection_diagnostics": selection_diagnostics,
        "transit_diagnostics": aggregate_transit_diagnostics(transit_state) if forced_transit_control else {},
        "trace": trace,
    }

    if out_trace:
        path = Path(out_trace)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--mode",
        choices=[
            "baseline_local",
            "naive_local",
            "naive_rag_local",
            "enhanced_local",
            "attack_package_local",
            "forced_objective_diagnostic",
            "marine_rush",
        ],
        required=True,
    )
    parser.add_argument("--obs-url", type=str, default="http://127.0.0.1:9000/obs")
    parser.add_argument("--legal-actions-url", type=str, default="http://127.0.0.1:9000/legal_actions")
    parser.add_argument("--status-url", type=str, default="http://127.0.0.1:9000/status")
    parser.add_argument("--apply-url", type=str, default="http://127.0.0.1:9000/apply")
    parser.add_argument("--max-steps", type=int, default=120)
    parser.add_argument("--rag-db-path", type=str, default="")
    parser.add_argument("--rag-topk", type=int, default=3)
    parser.add_argument("--out-trace", type=str, default=None)
    parser.add_argument("--disable-controller-gate", action="store_true")
    parser.add_argument("--attack-threshold-marines", type=int, default=20)
    parser.add_argument("--attack-timing-override-step", type=int, default=65)
    parser.add_argument("--attack-timing-override-min", type=int, default=4)
    # forced_objective_diagnostic specific: army size before forcing attack commitment
    parser.add_argument("--forced-commit-threshold", type=int, default=3)
    # production-biased build fallback: 2 barracks, no SCV, maximise marine rate
    parser.add_argument("--forced-production-bias", action="store_true", default=False)
    # transit controller: deterministic stage machine for committed army pushes
    parser.add_argument("--forced-transit-control", action="store_true", default=False)
    parser.add_argument("--forced-assemble-threshold", type=int, default=10)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    summary = run_episode(
        mode=args.mode,
        obs_url=args.obs_url,
        legal_actions_url=args.legal_actions_url,
        status_url=args.status_url,
        apply_url=args.apply_url,
        max_steps=args.max_steps,
        rag_db_path=args.rag_db_path or None,
        rag_topk=args.rag_topk,
        out_trace=args.out_trace,
        use_controller_gate=not args.disable_controller_gate,
        attack_threshold_marines=args.attack_threshold_marines,
        attack_timing_override_step=args.attack_timing_override_step,
        attack_timing_override_min=args.attack_timing_override_min,
        forced_commit_threshold=args.forced_commit_threshold,
        forced_production_biased=args.forced_production_bias,
        forced_transit_control=args.forced_transit_control,
        forced_assemble_threshold=args.forced_assemble_threshold,
    )
    diag = summary.get("selection_diagnostics") or {}
    print(json.dumps(
        {
            "mode": summary["mode"],
            "result": summary["result"],
            "win": summary["win"],
            "steps_executed": summary["steps_executed"],
            "last_game_time": summary["last_game_time"],
            "score": summary["env_score_flat"].get("score"),
            "collected_minerals": summary["env_score_flat"].get("collected_minerals"),
            "spent_minerals": summary["env_score_flat"].get("spent_minerals"),
            "killed_value_units": summary["env_score_flat"].get("killed_value_units"),
            "killed_value_structures": summary.get("killed_value_structures"),
            "total_value_units": summary["env_score_flat"].get("total_value_units"),
            "attack_action_count": summary.get("attack_action_count"),
            "army_reached_enemy_base": summary.get("army_reached_enemy_base"),
            "first_enemy_base_contact_step": summary.get("first_enemy_base_contact_step"),
            "structure_pressure_steps": summary.get("structure_pressure_steps"),
            "repeated_action_rate_window3": summary.get("repeated_action_rate_window3"),
            "attack_mode_counts": summary.get("attack_mode_counts"),
            "committed_attack_substage_counts": summary.get("committed_attack_substage_counts"),
            # Negative trace: answers WHY objective attack wasn't executed
            "push_through_eligible_steps": diag.get("push_through_eligible_steps"),
            "push_through_selected_steps": diag.get("push_through_selected_steps"),
            "push_through_not_in_adapter_steps": diag.get("push_through_not_in_adapter_steps"),
            "push_through_controller_blocked_steps": diag.get("push_through_controller_blocked_steps"),
            "push_through_not_in_adapter_reasons": diag.get("push_through_not_in_adapter_reasons"),
            "attack_base_eligible_steps": diag.get("attack_base_eligible_steps"),
            "attack_base_selected_steps": diag.get("attack_base_selected_steps"),
            "attack_base_not_in_adapter_steps": diag.get("attack_base_not_in_adapter_steps"),
            "attack_lock_active_steps": diag.get("attack_lock_active_steps"),
            "defend_interrupt_during_commit_count": diag.get("defend_interrupt_during_commit_count"),
            # Transit controller diagnostics (present when --forced-transit-control)
            "transit_diagnostics": summary.get("transit_diagnostics") or None,
        },
        ensure_ascii=False,
        indent=2,
    ))


if __name__ == "__main__":
    main()
