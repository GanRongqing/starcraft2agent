from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict, List, Optional, Sequence

from sc2_strategy import infer_action_family, normalize_action_text


PHASE_BUILD_ORDER = "build_order"
PHASE_MACRO_EXPAND = "macro_expand"
PHASE_AGGRESSION = "aggression"
PHASE_CRISIS_DEFEND = "crisis_defend"

DEFAULT_TTL_BY_KEY: Dict[str, int] = {
    "SCOUT": 40,
    "DEFEND_WORKERS": 28,
    "ATTACK_ARMY": 24,
    "EXPAND": 100,
    "BUILD_BARRACKS": 18,
    "BUILD_SUPPLY_DEPOT": 8,
    "NO_OP": 4,
}

ATTACK_PUSH_LOCK_STEPS = 8
ATTACK_PUSH_COMMIT_THRESHOLD = 20  # 致胜阈值：攒够 20 枪兵才推，杜绝添油战术
ATTACK_PUSH_REPUSH_THRESHOLD = 12  # 前线兵力 < 12 时等待补充，不盲目重新推进
ATTACK_PUSH_REBUILD_THRESHOLD = 10  # 前线兵力 < 10 时强制撤退重组，绝不一个一个送
ATTACK_PUSH_TIMING_OVERRIDE_STEP = 180  # Lowered from 320 (3:00 instead of 5:20)
ATTACK_PUSH_TIMING_OVERRIDE_MIN = 3    # Lowered from 4
ATTACK_PUSH_OBJECTIVE_CONTACT_COUNT = 2
ATTACK_PUSH_OBJECTIVE_REISSUE_INTERVAL = 2
ATTACK_PUSH_SEVERE_DEFEND_THRESHOLD = 4

DEFAULT_ATTACK_PLAN_CONFIG: Dict[str, int] = {
    "threshold_marines": ATTACK_PUSH_COMMIT_THRESHOLD,
    "timing_override_step": ATTACK_PUSH_TIMING_OVERRIDE_STEP,
    "timing_override_min": ATTACK_PUSH_TIMING_OVERRIDE_MIN,
}

# ── LLM Strategy Directive 目标建筑映射 ────────────────────────
# 这些值由 sc2_strategy.consult_llm_strategy_directive() 根据 LLM
# 的 [DIRECTIVE: ...] 指令动态设置，写入 controller_state["strategy_directive"]。
# 控制器在 filter_legal_actions 和 build_controller_summary 中读取
# 这些值来影响建筑优先级。
DEFAULT_STRATEGY_BUILD_TARGETS: Dict[str, Any] = {
    "target_barracks": 3,
    "target_factories": 0,
    "target_refineries": 0,
    "target_command_centers": 1,
    "suspend_attack_threshold": False,
}


def make_controller_state() -> Dict[str, Any]:
    return {
        "current_phase": PHASE_BUILD_ORDER,
        "cooldowns": {},
        "attack_plan_config": dict(DEFAULT_ATTACK_PLAN_CONFIG),
        "tactical_lock": {
            "locked_skill": None,
            "remaining_steps": 0,
            "locked_until_step": -1,
            "started_at_step": -1,
            "abort_condition": "",
            "reason": "",
            "stage": "",
            "owner": "",
            "intent_committed": False,
            "commit_latched_until_step": -1,
            "reinforcement_count": 0,
            "last_army_command_step": -1,
            "last_stage_transition_step": -1,
            "commit_threshold": ATTACK_PUSH_COMMIT_THRESHOLD,
            "repush_threshold": ATTACK_PUSH_REPUSH_THRESHOLD,
            "rebuild_threshold": ATTACK_PUSH_REBUILD_THRESHOLD,
            "timing_override_step": ATTACK_PUSH_TIMING_OVERRIDE_STEP,
            "timing_override_min": ATTACK_PUSH_TIMING_OVERRIDE_MIN,
            "committed_substage": "",
            "objective_contact_threshold": ATTACK_PUSH_OBJECTIVE_CONTACT_COUNT,
            "objective_reissue_interval": ATTACK_PUSH_OBJECTIVE_REISSUE_INTERVAL,
            "last_objective_reissue_step": -1,
        },
    }


def set_attack_plan_config(
    controller_state: Dict[str, Any],
    *,
    threshold_marines: int,
    timing_override_step: int,
    timing_override_min: int,
) -> Dict[str, Any]:
    next_state = deepcopy(controller_state)
    next_state["attack_plan_config"] = {
        "threshold_marines": int(threshold_marines),
        "timing_override_step": int(timing_override_step),
        "timing_override_min": int(timing_override_min),
    }
    return next_state


def detect_phase(context: Dict[str, Any]) -> str:
    under_attack_now = bool(context.get("under_attack_now"))
    enemy_near_base = bool(context.get("enemy_near_base"))
    defense_urgency = str(context.get("defense_urgency", "low"))
    time_seconds = int(context.get("time_seconds", 0) or 0)
    townhalls = int(context.get("townhalls", 0) or 0)
    army_supply = int(context.get("army_supply", 0) or 0)
    army_ready_to_attack = bool(context.get("army_ready_to_attack"))

    if under_attack_now or enemy_near_base or defense_urgency == "high":
        return PHASE_CRISIS_DEFEND
    if army_ready_to_attack or (army_supply >= 14 and time_seconds >= 300):
        return PHASE_AGGRESSION
    if time_seconds <= 180 or townhalls <= 1:
        return PHASE_BUILD_ORDER
    return PHASE_MACRO_EXPAND


def _action_cooldown_key(action_text: str) -> Optional[str]:
    action = normalize_action_text(action_text).lower()
    family = infer_action_family(action)
    if family == "SCOUT":
        return "SCOUT"
    if family == "DEFEND":
        return "DEFEND_WORKERS"
    if family == "ATTACK":
        return "ATTACK_ARMY"
    if family == "EXPAND":
        return "EXPAND"
    if family == "NO_OP":
        return "NO_OP"
    if family == "BUILD" and "barracks" in action:
        return "BUILD_BARRACKS"
    if family == "BUILD" and "supply depot" in action:
        return "BUILD_SUPPLY_DEPOT"
    return None


def _cleanup_expired_cooldowns(controller_state: Dict[str, Any], step_idx: int) -> None:
    cooldowns = dict(controller_state.get("cooldowns") or {})
    expired = [
        key
        for key, entry in cooldowns.items()
        if int(entry.get("blocked_until_step", -1) or -1) <= int(step_idx)
    ]
    for key in expired:
        cooldowns.pop(key, None)
    controller_state["cooldowns"] = cooldowns


def _clear_tactical_lock(controller_state: Dict[str, Any], reason: str = "") -> None:
    controller_state["tactical_lock"] = {
        "locked_skill": None,
        "remaining_steps": 0,
        "locked_until_step": -1,
        "started_at_step": -1,
        "abort_condition": "",
        "reason": reason,
        "stage": "",
        "owner": "",
        "intent_committed": False,
        "commit_latched_until_step": -1,
        "reinforcement_count": 0,
        "last_army_command_step": -1,
        "last_stage_transition_step": -1,
        "commit_threshold": ATTACK_PUSH_COMMIT_THRESHOLD,
        "repush_threshold": ATTACK_PUSH_REPUSH_THRESHOLD,
        "rebuild_threshold": ATTACK_PUSH_REBUILD_THRESHOLD,
        "timing_override_step": ATTACK_PUSH_TIMING_OVERRIDE_STEP,
        "timing_override_min": ATTACK_PUSH_TIMING_OVERRIDE_MIN,
        "committed_substage": "",
        "objective_contact_threshold": ATTACK_PUSH_OBJECTIVE_CONTACT_COUNT,
        "objective_reissue_interval": ATTACK_PUSH_OBJECTIVE_REISSUE_INTERVAL,
        "last_objective_reissue_step": -1,
    }


def _attack_force_metrics(context: Dict[str, Any], lock: Optional[Dict[str, Any]] = None) -> Dict[str, int]:
    marine_count = int(context.get("marine_count", context.get("army_supply", 0)) or 0)
    marines_pending = int(context.get("marines_pending", 0) or 0)
    idle_barracks = int(context.get("idle_barracks", 0) or 0)
    reinforcements = marines_pending + idle_barracks
    if isinstance(lock, dict):
        reinforcements = max(reinforcements, int(lock.get("reinforcement_count", 0) or 0))
    return {
        "marine_count": marine_count,
        "marines_pending": marines_pending,
        "idle_barracks": idle_barracks,
        "reinforcements": reinforcements,
        "combined_force": marine_count + reinforcements,
    }


def activate_attack_push_lock(
    controller_state: Dict[str, Any],
    *,
    step_idx: int,
    stage: str,
    reason: str,
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    next_state = deepcopy(controller_state)
    metrics = _attack_force_metrics(context or {})
    plan_config = dict(next_state.get("attack_plan_config") or DEFAULT_ATTACK_PLAN_CONFIG)
    initial_owner = "attack_agent" if stage in {"rally_forward", "commit_attack", "sustain", "sustain_wait"} else "build_agent"
    intent_committed = stage in {"commit_attack", "sustain", "sustain_wait"}
    next_state["tactical_lock"] = {
        "locked_skill": "attack_push",
        "remaining_steps": ATTACK_PUSH_LOCK_STEPS,
        "locked_until_step": int(step_idx) + 999,
        "started_at_step": int(step_idx),
        "abort_condition": "army_wipe_and_no_reinforcements",
        "reason": reason,
        "stage": stage,
        "owner": initial_owner,
        "intent_committed": intent_committed,
        "commit_latched_until_step": int(step_idx) + 6 if intent_committed else -1,
        "reinforcement_count": metrics["reinforcements"],
        "last_army_command_step": int(step_idx) if stage in {"rally_forward", "commit_attack", "sustain"} else -1,
        "last_stage_transition_step": int(step_idx),
        "commit_threshold": int(plan_config.get("threshold_marines", ATTACK_PUSH_COMMIT_THRESHOLD) or ATTACK_PUSH_COMMIT_THRESHOLD),
        "repush_threshold": ATTACK_PUSH_REPUSH_THRESHOLD,
        "rebuild_threshold": ATTACK_PUSH_REBUILD_THRESHOLD,
        "timing_override_step": int(plan_config.get("timing_override_step", ATTACK_PUSH_TIMING_OVERRIDE_STEP) or ATTACK_PUSH_TIMING_OVERRIDE_STEP),
        "timing_override_min": int(plan_config.get("timing_override_min", ATTACK_PUSH_TIMING_OVERRIDE_MIN) or ATTACK_PUSH_TIMING_OVERRIDE_MIN),
        "committed_substage": "PUSH_THROUGH" if intent_committed else "",
        "objective_contact_threshold": ATTACK_PUSH_OBJECTIVE_CONTACT_COUNT,
        "objective_reissue_interval": ATTACK_PUSH_OBJECTIVE_REISSUE_INTERVAL,
        "last_objective_reissue_step": -1,
    }
    return next_state


def _advance_attack_push_stage(lock: Dict[str, Any], context: Dict[str, Any], step_idx: int) -> Dict[str, Any]:
    next_lock = dict(lock)
    metrics = _attack_force_metrics(context, lock)
    marine_count = metrics["marine_count"]
    combined_force = metrics["combined_force"]
    time_seconds = int(context.get("time_seconds", 0) or 0)
    commit_threshold = int(next_lock.get("commit_threshold", ATTACK_PUSH_COMMIT_THRESHOLD) or ATTACK_PUSH_COMMIT_THRESHOLD)
    repush_threshold = int(next_lock.get("repush_threshold", ATTACK_PUSH_REPUSH_THRESHOLD) or ATTACK_PUSH_REPUSH_THRESHOLD)
    rebuild_threshold = int(next_lock.get("rebuild_threshold", ATTACK_PUSH_REBUILD_THRESHOLD) or ATTACK_PUSH_REBUILD_THRESHOLD)
    timing_override_step = int(next_lock.get("timing_override_step", ATTACK_PUSH_TIMING_OVERRIDE_STEP) or ATTACK_PUSH_TIMING_OVERRIDE_STEP)
    timing_override_min = int(next_lock.get("timing_override_min", ATTACK_PUSH_TIMING_OVERRIDE_MIN) or ATTACK_PUSH_TIMING_OVERRIDE_MIN)
    objective_contact_threshold = int(
        next_lock.get("objective_contact_threshold", ATTACK_PUSH_OBJECTIVE_CONTACT_COUNT) or ATTACK_PUSH_OBJECTIVE_CONTACT_COUNT
    )
    current_stage = str(next_lock.get("stage", "") or "build_army")
    new_stage = current_stage
    can_force_commit = time_seconds >= timing_override_step and marine_count >= timing_override_min
    army_reached_enemy_base = bool(context.get("army_reached_enemy_base"))
    army_near_enemy_base_count = int(context.get("army_near_enemy_base_count", 0) or 0)
    has_objective_contact = army_reached_enemy_base or army_near_enemy_base_count >= objective_contact_threshold

    # ═════════════════════════════════════════════════════════
    # 防守反击触发器解绑 — 不依赖 retreat_rebuild 状态机
    # 在任何阶段，只要刚经历防守成功（under_attack_now=False 且
    # enemy_near_base=False）且兵力足够，立即切入 commit_attack
    # ═════════════════════════════════════════════════════════
    under_atk_now = bool(context.get("under_attack_now"))
    enemy_near = bool(context.get("enemy_near_base"))
    defense_success = (
        not under_atk_now
        and not enemy_near
        and marine_count > 8
        and combined_force >= 10
    )
    if defense_success and current_stage not in {"commit_attack", "sustain", "sustain_wait"}:
        next_lock["reason"] = f"counter_attack_debris:{marine_count}_marines_after_defense_success"
        next_lock["stage"] = "commit_attack"
        next_lock["last_stage_transition_step"] = int(step_idx)
        next_lock["intent_committed"] = True
        next_lock["committed_substage"] = "PUSH_THROUGH"
        next_lock["commit_latched_until_step"] = int(step_idx) + 6
        next_lock["owner"] = "attack_agent"
        next_lock["reinforcement_count"] = metrics["reinforcements"]
        next_lock["remaining_steps"] = ATTACK_PUSH_LOCK_STEPS
        next_lock["locked_until_step"] = max(
            int(next_lock.get("locked_until_step", step_idx + 999) or (step_idx + 999)),
            int(step_idx) + 999,
        )
        return next_lock

    if current_stage == "build_army":
        # ── 多路并行触发器 (Fallback Mechanism) ─────────────────
        # 解决单一条件导致的"在家等到死"死锁问题。
        # 满足以下任意一条，强制从 build_army 推进到 rally_forward：
        hellion_count = int(context.get("hellion_count", 0) or 0)
        # 1) 完美混编：恶火 + 机枪兵 (原有期望路径)
        perfect_mixed = hellion_count >= 3 and marine_count >= 8
        # 2) 纯兵种兜底：科技树断裂时，机枪兵够多也必须出门
        has_expansion = int(context.get("townhalls", 1) or 1) >= 2
        has_factory = int(context.get("factory_total", 0) or 0) >= 1
        if has_expansion or has_factory:
            pure_marine_fallback = marine_count >= 18
        else:
            pure_marine_fallback = marine_count >= 10
        # 3) 超时熔断：游戏时间超过 6 分钟，无论什么情况强制全军出击
        timeout_fallback = time_seconds >= 360

        if (
            (not (has_expansion or has_factory) and marine_count >= commit_threshold)
            or can_force_commit
            or perfect_mixed
            or pure_marine_fallback
            or timeout_fallback
        ):
            new_stage = "rally_forward"
            # 记录触发原因供调试
            if timeout_fallback and not (marine_count >= commit_threshold or can_force_commit or perfect_mixed or pure_marine_fallback):
                next_lock["reason"] = "stage_transition:build_army->rally_forward(timeout_fallback_6min)"
    elif current_stage == "rally_forward":
        if bool(context.get("army_ready_to_attack")) or marine_count >= commit_threshold or can_force_commit:
            new_stage = "commit_attack"
    elif current_stage in {"commit_attack", "sustain", "assess", "sustain_wait"}:
        # ── 撤退重组修复 ─────────────────────────────────
        # 废除硬编码的`3`。当兵力掉到 rebuild_threshold 以下，
        # 立即无条件切到 retreat_rebuild，杜绝在前线发呆。
        # 逻辑分层：
        # 1) combined_force >= repush_threshold → sustain（继续打）
        # 2) combined_force >= rebuild_threshold → sustain_wait（前线等着补齐）
        # 3) combined_force <  rebuild_threshold → retreat_rebuild（强制撤退）
        if combined_force >= repush_threshold:
            new_stage = "sustain"
        elif combined_force >= rebuild_threshold:
            new_stage = "sustain_wait"
        else:
            new_stage = "retreat_rebuild"
    elif current_stage == "retreat_rebuild":
        # ── 防守反击触发器（保留原兼容路径）────────────────
        # 利用 Zerg 第一波兵死后的兵力真空期：如果刚经历 DEFEND 成功清理了
        # 基地附近的敌军（under_attack_now == False 且 enemy_near_base == False），
        # 且我方有 > 8 个机枪兵，立刻触发反击（commit_attack），不用等满 20 个。
        enemy_near_base = bool(context.get("enemy_near_base"))
        under_attack_now = bool(context.get("under_attack_now"))
        defense_success_counter = (
            marine_count > 8
            and not enemy_near_base
            and not under_attack_now
        )
        if defense_success_counter:
            new_stage = "commit_attack"
            next_lock["reason"] = f"counter_attack:{marine_count}_marines_after_defense"
        elif combined_force >= rebuild_threshold:
            new_stage = "rally_forward"

    if new_stage != current_stage:
        next_lock["stage"] = new_stage
        next_lock["last_stage_transition_step"] = int(step_idx)
        next_lock["reason"] = f"stage_transition:{current_stage}->{new_stage}"
    if new_stage in {"rally_forward", "commit_attack", "sustain", "sustain_wait"}:
        next_lock["owner"] = "attack_agent"
    else:
        next_lock["owner"] = "build_agent"
    if new_stage in {"commit_attack", "sustain", "sustain_wait"}:
        next_lock["intent_committed"] = True
        next_lock["commit_latched_until_step"] = max(
            int(next_lock.get("commit_latched_until_step", -1) or -1),
            int(step_idx) + 6,
        )
        # Split committed attack into two deterministic substages:
        # first force MOVE semantics so marines reach the enemy objective zone,
        # then repeatedly reissue a base attack so they resume structure pressure after skirmishes.
        next_lock["committed_substage"] = "ATTACK_BASE" if has_objective_contact else "PUSH_THROUGH"
    else:
        next_lock["committed_substage"] = ""
    next_lock["reinforcement_count"] = metrics["reinforcements"]
    next_lock["remaining_steps"] = ATTACK_PUSH_LOCK_STEPS
    next_lock["locked_until_step"] = max(int(next_lock.get("locked_until_step", step_idx + 999) or (step_idx + 999)), int(step_idx) + 999)
    return next_lock


def _should_abort_tactical_lock(lock: Dict[str, Any], context: Dict[str, Any], step_idx: int) -> Optional[str]:
    if lock.get("locked_skill") != "attack_push":
        return None
    metrics = _attack_force_metrics(context, lock)
    if metrics["marine_count"] <= 0 and metrics["reinforcements"] <= 0 and int(step_idx) > int(lock.get("started_at_step", -1) or -1):
        return "attack_push_aborted_army_wipe_no_reinforcements"
    return None


def _refresh_tactical_lock(
    controller_state: Dict[str, Any],
    *,
    step_idx: int,
    context: Optional[Dict[str, Any]] = None,
) -> None:
    lock = dict(controller_state.get("tactical_lock") or {})
    if not lock.get("locked_skill"):
        _clear_tactical_lock(controller_state, reason=str(lock.get("reason", "")))
        return

    abort_reason = _should_abort_tactical_lock(lock, context or {}, step_idx)
    if abort_reason:
        _clear_tactical_lock(controller_state, reason=abort_reason)
        return

    if lock.get("locked_skill") == "attack_push":
        controller_state["tactical_lock"] = _advance_attack_push_stage(lock, context or {}, step_idx)
        return

    locked_until_step = int(lock.get("locked_until_step", -1) or -1)
    remaining_steps = max(0, locked_until_step - int(step_idx))
    if locked_until_step < 0 or remaining_steps <= 0:
        _clear_tactical_lock(controller_state, reason="expired")
        return

    lock["remaining_steps"] = remaining_steps
    controller_state["tactical_lock"] = lock


def _phase_gate_reason(action_text: str, phase: str, context: Dict[str, Any]) -> Optional[str]:
    family = infer_action_family(action_text)
    if phase == PHASE_BUILD_ORDER and family == "ATTACK":
        return "attack_suppressed_during_build_order"
    if phase == PHASE_CRISIS_DEFEND and family == "SCOUT":
        return "scout_suppressed_during_crisis"
    if phase == PHASE_CRISIS_DEFEND and family == "ATTACK":
        return "attack_suppressed_during_crisis"
    if phase == PHASE_AGGRESSION and family == "NO_OP":
        return "no_op_suppressed_during_aggression"
    if family == "NO_OP" and context.get("under_attack_now") is True:
        return "no_op_suppressed_under_attack"
    if family == "NO_OP" and len(context.get("legal_actions", []) or []) > 1:
        return "no_op_suppressed_when_other_actions_exist"
    return None


def summarize_cooldowns(controller_state: Dict[str, Any], step_idx: int) -> List[Dict[str, Any]]:
    _cleanup_expired_cooldowns(controller_state, step_idx)
    cooldowns = dict(controller_state.get("cooldowns") or {})
    rows: List[Dict[str, Any]] = []
    for key, entry in cooldowns.items():
        rows.append(
            {
                "key": key,
                "action_text": entry.get("action_text", ""),
                "blocked_until_step": int(entry.get("blocked_until_step", 0) or 0),
                "remaining_steps": max(0, int(entry.get("blocked_until_step", 0) or 0) - int(step_idx)),
                "ttl": int(entry.get("ttl", 0) or 0),
                "reason": entry.get("reason", ""),
            }
        )
    rows.sort(key=lambda row: (row["remaining_steps"], row["key"]))
    return rows


def build_controller_summary(controller_state: Dict[str, Any], step_idx: int, context: Dict[str, Any]) -> Dict[str, Any]:
    phase = detect_phase(context)
    controller_state["current_phase"] = phase
    cooldown_summary = summarize_cooldowns(controller_state, step_idx)
    _refresh_tactical_lock(controller_state, step_idx=step_idx, context=context)
    return {
        "phase": phase,
        "cooldowns": cooldown_summary,
        "tactical_lock": deepcopy(controller_state.get("tactical_lock") or {}),
    }


def filter_legal_actions(
    legal_actions: Sequence[str],
    *,
    controller_state: Dict[str, Any],
    context: Dict[str, Any],
    step_idx: int,
) -> Dict[str, Any]:
    context = dict(context)
    normalized = [normalize_action_text(action) for action in legal_actions]
    context["legal_actions"] = list(normalized)
    phase = detect_phase(context)
    controller_state["current_phase"] = phase
    _cleanup_expired_cooldowns(controller_state, step_idx)
    _refresh_tactical_lock(controller_state, step_idx=step_idx, context=context)
    cooldowns = dict(controller_state.get("cooldowns") or {})
    tactical_lock = dict(controller_state.get("tactical_lock") or {})

    filtered_actions: List[str] = []
    blocked_actions: List[Dict[str, Any]] = []
    for action_text in normalized:
        reasons: List[str] = []
        family = infer_action_family(action_text)
        cooldown_key = _action_cooldown_key(action_text)

        # ── VIP 白名单：核心宏观经济指令绝对放行 ──────────
        # 无论当前处于何种战术锁状态（attack_push / retreat_rebuild
        # / sustain_wait），基础的暴兵和补给永远不受阻断。
        # 这是 Macro 与 Tactics 的硬解耦：Tactics 只管进攻和防守
        # 时机，Macro 管线必须 100% 独立运转。
        low = action_text.lower()
        is_vip_macro = any(
            keyword in low
            for keyword in [
                "train 1 marine", "train 1 scv", "build 1 supply depot", "do nothing for one macro step",
                "build 1 command center", "build 1 refinery", "build 1 factory", "train 1 hellion",
            ]
        )
        if is_vip_macro:
            filtered_actions.append(action_text)
            continue

        ignore_attack_cooldown = (
            tactical_lock.get("locked_skill") == "attack_push"
            and family == "ATTACK"
            and cooldown_key == "ATTACK_ARMY"
        )
        if cooldown_key and cooldown_key in cooldowns and not ignore_attack_cooldown:
            entry = cooldowns[cooldown_key]
            blocked_until = int(entry.get("blocked_until_step", 0) or 0)
            if blocked_until > step_idx:
                reasons.append(
                    f"cooldown_active:{cooldown_key}:remaining={blocked_until - step_idx}"
                )
        if tactical_lock.get("locked_skill") == "attack_push":
            low = action_text.lower()
            supply_cap = int(context.get("supply_cap", 0) or 0)
            supply_used = int(context.get("supply_used", 0) or 0)
            stage = str(tactical_lock.get("stage", "") or "")
            severe_defense_interrupt = (
                not bool(tactical_lock.get("intent_committed"))
                or int(context.get("enemy_army_visible", 0) or 0) >= ATTACK_PUSH_SEVERE_DEFEND_THRESHOLD
            )
            block_action = False
            # ── 解除被击状态下的 NO_OP 诅咒 ────────────────
            # 原有逻辑在 attack_push 锁期间封锁了大量宏指令，
            # 导致防守冷却期间只能执行 NO_OP → 后方完全停摆。
            # 修复：永远允许训练 SCV（经济不能断）、建造地堡（防线不能空）、
            # 训练 Marine（兵不能停），即使在 attack_push + under_attack 期间。
            allow_during_attack_push = (
                family == "ATTACK"
                or (family == "TRAIN" and ("marine" in low or "scv" in low))
                or (family == "BUILD" and "supply depot" in low and supply_used >= max(0, supply_cap - 2))
                or (family == "BUILD" and "barracks" in low and stage in {"build_army", "retreat_rebuild"})
                or (family == "BUILD" and "bunker" in low)
                or (family == "DEFEND" and bool(context.get("under_attack_now")) and severe_defense_interrupt)
            )
            phase_reason = _phase_gate_reason(action_text, phase, context)
            if phase_reason and not allow_during_attack_push:
                reasons.append(phase_reason)
            # ── 优化：永远允许 SCV 训练 ─────────────────────
            # 即使处于 attack_push 战术锁期间，只要指挥中心空闲且矿物足够，
            # SCV 训练必须永远可用，防止经济断层导致无法补充工兵。
            # SCV 仅在生产建筑有空闲时才可能被考虑，与战术锁不冲突。
            pass  # 不再硬阻塞 SCV 训练
            if family in {"SCOUT", "EXPAND", "NO_OP"}:
                block_action = True
            if family == "BUILD" and "supply depot" in low and not allow_during_attack_push:
                block_action = True
            if block_action:
                reasons.append("attack_lock_hard_block")
            if not allow_during_attack_push:
                reasons.append("tactical_lock:attack_push")
        else:
            phase_reason = _phase_gate_reason(action_text, phase, context)
            if phase_reason:
                reasons.append(phase_reason)
        if reasons:
            blocked_actions.append(
                {
                    "action_text": action_text,
                    "action_type": infer_action_family(action_text),
                    "cooldown_key": cooldown_key,
                    "reasons": reasons,
                }
            )
        else:
            filtered_actions.append(action_text)

    if not filtered_actions and normalized:
        filtered_actions = list(normalized)
        blocked_actions.append(
            {
                "action_text": "",
                "action_type": "",
                "cooldown_key": None,
                "reasons": ["filter_gate_fallback_used_no_actions_remaining"],
            }
        )

    # Diagnostic eligibility fields: expose which objective-attack primitives
    # are visible in the raw legal list vs. surviving the controller filter.
    # These allow callers to distinguish adapter-side gating from controller gating.
    push_through_in_legal = any("push through" in a.lower() for a in normalized)
    attack_base_in_legal = any(
        ("enemy base objective" in a.lower() or "visible enemy structures" in a.lower())
        for a in normalized
    )

    return {
        "phase": phase,
        "filtered_actions": filtered_actions,
        "blocked_actions": blocked_actions,
        "cooldown_summary": summarize_cooldowns(controller_state, step_idx),
        # Adapter-side availability (before controller filter):
        "push_through_in_legal": push_through_in_legal,
        "attack_base_in_legal": attack_base_in_legal,
        # Controller-filtered eligibility (actions that survived all gates):
        "push_through_eligible": any("push through" in a.lower() for a in filtered_actions),
        "attack_base_eligible": any(
            ("enemy base objective" in a.lower() or "visible enemy structures" in a.lower())
            for a in filtered_actions
        ),
    }


def _dynamic_ttl(
    cooldown_key: str,
    *,
    context_before: Optional[Dict[str, Any]] = None,
    context_after: Optional[Dict[str, Any]] = None,
    outcome: Optional[Dict[str, Any]] = None,
) -> int:
    ttl = DEFAULT_TTL_BY_KEY.get(cooldown_key, 0)
    before = context_before or {}
    after = context_after or {}
    outcome_ok = bool((outcome or {}).get("ok", True))

    if cooldown_key == "DEFEND_WORKERS":
        threat_cleared = bool(after) and not bool(after.get("under_attack_now")) and not bool(after.get("enemy_near_base"))
        if threat_cleared and outcome_ok:
            return 16
        return 36
    if cooldown_key == "SCOUT":
        enemy_before = int(before.get("enemy_visible_total", 0) or 0)
        enemy_after = int(after.get("enemy_visible_total", enemy_before) or enemy_before)
        if enemy_after > enemy_before:
            return 28
        return ttl
    if cooldown_key == "NO_OP":
        return 2 if outcome_ok else 4
    return ttl


def register_dispatched_action(
    controller_state: Dict[str, Any],
    *,
    action_text: str,
    step_idx: int,
    context_before: Optional[Dict[str, Any]] = None,
    context_after: Optional[Dict[str, Any]] = None,
    outcome: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    next_state = deepcopy(controller_state)
    _cleanup_expired_cooldowns(next_state, step_idx)
    _refresh_tactical_lock(next_state, step_idx=step_idx, context=context_before)
    cooldown_key = _action_cooldown_key(action_text)
    if not cooldown_key:
        cooldown_key = None

    if cooldown_key:
        ttl = _dynamic_ttl(
            cooldown_key,
            context_before=context_before,
            context_after=context_after,
            outcome=outcome,
        )
        if ttl > 0:
            next_state.setdefault("cooldowns", {})
            next_state["cooldowns"][cooldown_key] = {
                "action_text": normalize_action_text(action_text),
                "blocked_until_step": int(step_idx) + int(ttl),
                "applied_at_step": int(step_idx),
                "ttl": int(ttl),
                "reason": "cooldown_registry_dispatch",
            }

    family = infer_action_family(action_text)
    outcome_ok = bool((outcome or {}).get("ok", True))
    if family == "ATTACK" and outcome_ok:
        low = normalize_action_text(action_text).lower()
        if next_state.get("tactical_lock", {}).get("locked_skill") == "attack_push":
            next_state["tactical_lock"]["last_army_command_step"] = int(step_idx)
            if "rally" in low:
                next_state["tactical_lock"]["stage"] = "rally_forward"
                next_state["tactical_lock"]["reason"] = "rally_command_registered"
                next_state["tactical_lock"]["owner"] = "attack_agent"
                next_state["tactical_lock"]["committed_substage"] = ""
            elif "push through" in low:
                next_state["tactical_lock"]["stage"] = "commit_attack"
                next_state["tactical_lock"]["reason"] = "push_through_command_registered"
                next_state["tactical_lock"]["owner"] = "attack_agent"
                next_state["tactical_lock"]["intent_committed"] = True
                # Keep ATTACK_BASE if army already reached enemy base; otherwise PUSH_THROUGH.
                already_at_base = bool((context_after or context_before or {}).get("army_reached_enemy_base"))
                next_state["tactical_lock"]["committed_substage"] = "ATTACK_BASE" if already_at_base else "PUSH_THROUGH"
                next_state["tactical_lock"]["commit_latched_until_step"] = max(
                    int(next_state["tactical_lock"].get("commit_latched_until_step", -1) or -1),
                    int(step_idx) + 6,
                )
            elif "enemy base objective" in low or "visible enemy structures" in low:
                next_state["tactical_lock"]["stage"] = "sustain"
                next_state["tactical_lock"]["reason"] = "objective_attack_registered"
                next_state["tactical_lock"]["owner"] = "attack_agent"
                next_state["tactical_lock"]["intent_committed"] = True
                next_state["tactical_lock"]["committed_substage"] = "ATTACK_BASE"
                next_state["tactical_lock"]["last_objective_reissue_step"] = int(step_idx)
                next_state["tactical_lock"]["commit_latched_until_step"] = max(
                    int(next_state["tactical_lock"].get("commit_latched_until_step", -1) or -1),
                    int(step_idx) + 6,
                )
            else:
                next_state["tactical_lock"]["stage"] = "sustain"
                next_state["tactical_lock"]["reason"] = "attack_commit_registered"
                next_state["tactical_lock"]["owner"] = "attack_agent"
                next_state["tactical_lock"]["intent_committed"] = True
                next_state["tactical_lock"]["committed_substage"] = (
                    "ATTACK_BASE" if bool((context_after or context_before or {}).get("army_reached_enemy_base")) else "PUSH_THROUGH"
                )
                next_state["tactical_lock"]["commit_latched_until_step"] = max(
                    int(next_state["tactical_lock"].get("commit_latched_until_step", -1) or -1),
                    int(step_idx) + 6,
                )
        else:
            stage = "rally_forward" if "rally" in low else "commit_attack"
            next_state = activate_attack_push_lock(
                next_state,
                step_idx=step_idx,
                stage=stage,
                reason="attack_commit_registered" if stage == "commit_attack" else "rally_command_registered",
                context=context_after or context_before,
            )
    elif family == "TRAIN" and "marine" in normalize_action_text(action_text).lower():
        next_state.setdefault("tactical_lock", {})
        if next_state.get("tactical_lock", {}).get("locked_skill") == "attack_push":
            metrics = _attack_force_metrics(context_after or context_before or {}, next_state.get("tactical_lock", {}))
            next_state["tactical_lock"]["reinforcement_count"] = metrics["reinforcements"]
    else:
        _refresh_tactical_lock(next_state, step_idx=step_idx + 1, context=context_after or context_before)
    return next_state


def repeated_action_rate(history: Sequence[Dict[str, Any]], window: int = 3) -> float:
    if not history or window <= 1:
        return 0.0
    repeated = 0
    total = 0
    families = [infer_action_family(str(item.get("action_text", ""))) for item in history if str(item.get("action_text", "")).strip()]
    for idx in range(window - 1, len(families)):
        total += 1
        if len(set(families[idx - window + 1: idx + 1])) == 1:
            repeated += 1
    if total <= 0:
        return 0.0
    return repeated / total
