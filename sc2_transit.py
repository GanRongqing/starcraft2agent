"""
sc2_transit.py — 部队中转控制器

在 attack_push 战术锁激活期间，为行军/接敌/回防提供专门的动作选择器。
被 quick_eval.py 和 run_local_strategy_eval.py 依赖。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from sc2_strategy import infer_action_family, normalize_action_text

# ── 中转状态常量 ──────────────────────────────────────────────────
TRANSIT_MARCHING = "marching"
TRANSIT_AT_OBJECTIVE = "at_objective"
TRANSIT_BASE_UNDER_SIEGE = "base_under_siege"


def make_transit_state(*, assemble_threshold: int = 4) -> Dict[str, Any]:
    """创建中转控制器的初始状态。"""
    return {
        "transit_phase": TRANSIT_MARCHING,
        "steps_since_phase_change": 0,
        "last_attack_command_step": -1,
        "attack_reissue_interval": 3,
        "arrival_confirmation_count": 0,
    }


def step_transit_controller(
    transit_state: Dict[str, Any],
    context: Dict[str, Any],
) -> tuple:
    """
    每步更新中转状态，返回 (new_state, diagnostics)。
    
    根据当前战场态势推进 transit_phase:
    - marching → at_objective: 部队到达敌方基地附近
    - at_objective → marching: 部队被消灭殆尽，需要重新集结
    - any → base_under_siege: 主基地遭到攻击
    """
    new_state = dict(transit_state)
    new_state["steps_since_phase_change"] = int(new_state.get("steps_since_phase_change", 0) or 0) + 1
    
    under_attack = bool(context.get("under_attack_now"))
    enemy_near = bool(context.get("enemy_near_base"))
    army_reached = bool(context.get("army_reached_enemy_base"))
    army_near_base = int(context.get("army_near_enemy_base_count", 0) or 0)
    marine_count = int(context.get("marine_count", 0) or 0)
    
    current_phase = str(new_state.get("transit_phase", TRANSIT_MARCHING))
    new_phase = current_phase
    
    # 优先：基地被围
    if under_attack or enemy_near:
        if current_phase != TRANSIT_BASE_UNDER_SIEGE:
            new_phase = TRANSIT_BASE_UNDER_SIEGE
            new_state["steps_since_phase_change"] = 0
    
    # 到达/离开敌方基地
    elif marine_count >= 1 and (army_reached or army_near_base >= 2):
        if current_phase != TRANSIT_AT_OBJECTIVE:
            new_phase = TRANSIT_AT_OBJECTIVE
            new_state["steps_since_phase_change"] = 0
    else:
        if current_phase != TRANSIT_MARCHING:
            new_phase = TRANSIT_MARCHING
            new_state["steps_since_phase_change"] = 0
    
    new_state["transit_phase"] = new_phase
    
    diag = {
        "transit_phase": new_phase,
        "army_reached_enemy_base": army_reached,
        "army_near_enemy_base_count": army_near_base,
        "under_attack_now": under_attack,
        "enemy_near_base": enemy_near,
    }
    
    return new_state, diag


def choose_transit_action(
    transit_state: Dict[str, Any],
    context: Dict[str, Any],
    legal_actions: List[str],
) -> Optional[Dict[str, Any]]:
    """
    根据当前中转状态和合法动作，选择合适的部队移动指令。
    
    优先级:
    1. base_under_siege → 拉SCV防守
    2. at_objective → attack_enemy_base_objective
    3. marching → rally_forward / push_through
    
    返回格式: {"action_text": str, "action_type": str, "why": str}
    如果无法选中中转动作则返回 None。
    """
    phase = str(transit_state.get("transit_phase", TRANSIT_MARCHING))
    
    def _find(predicate) -> Optional[str]:
        for action in legal_actions:
            if predicate(action):
                return action
        return None
    
    # ── 阶段 1: 基地被围 → 防守优先 ──────────────────────────
    if phase == TRANSIT_BASE_UNDER_SIEGE:
        defend = _find(lambda a: "defend" in a.lower() and "scv" in a.lower())
        if defend:
            return {
                "action_text": defend,
                "action_type": "DEFEND",
                "why": f"transit:{phase}:defend_base",
            }
        # 防守不可用时尝试反击
        rally = _find(lambda a: "rally" in a.lower())
        if rally:
            return {
                "action_text": rally,
                "action_type": "ATTACK",
                "why": f"transit:{phase}:rally_to_intercept",
            }
    
    # ── 阶段 2: 到达敌方基地 → 攻击建筑 ──────────────────────
    if phase == TRANSIT_AT_OBJECTIVE:
        attack_base = _find(lambda a: "enemy base objective" in a.lower() or "visible enemy structures" in a.lower())
        if attack_base:
            return {
                "action_text": attack_base,
                "action_type": "ATTACK",
                "why": f"transit:{phase}:attack_structure",
            }
        attack = _find(lambda a: "attack the enemy start" in a.lower())
        if attack:
            return {
                "action_text": attack,
                "action_type": "ATTACK",
                "why": f"transit:{phase}:attack_start",
            }
        push = _find(lambda a: "push through" in a.lower())
        if push:
            return {
                "action_text": push,
                "action_type": "ATTACK",
                "why": f"transit:{phase}:push_through_fallback",
            }
    
    # ── 阶段 3: 行军 → 前进 ──────────────────────────────────
    if phase == TRANSIT_MARCHING:
        # ── 行军抱团机制 (Marching Cohesion) ─────────────────────
        # 在发起进攻前，强制 ASSEMBLE 阶段：部队必须在二矿路口
        # 集结到 至少 2 个 Hellion + 10 个 Marine，才能越过半场。
        # 绝不允许单兵或纯步兵小队脱节推进（Anti Meat-Grinder）。
        hellion_count = int(context.get("hellion_count", 0) or 0)
        marine_count = int(context.get("marine_count", 0) or 0)
        has_factory = int(context.get("factory_total", 0) or 0) >= 1
        assemble_ready = marine_count >= 10
        # 如果有 Factory，必须凑齐至少 2 个 Hellion 才能出门
        if has_factory:
            assemble_ready = assemble_ready and hellion_count >= 2
        # ASSEMBLE 未就绪 → 不发出任何行军指令，让决策链回落到生产
        if not assemble_ready:
            return None
        # 优先 push_through (MOVE 语义，不会被沿途单位卡住)
        push = _find(lambda a: "push through" in a.lower())
        if push:
            return {
                "action_text": push,
                "action_type": "ATTACK",
                "why": f"transit:{phase}:push_through",
            }
        rally = _find(lambda a: "rally" in a.lower())
        if rally:
            return {
                "action_text": rally,
                "action_type": "ATTACK",
                "why": f"transit:{phase}:rally_forward",
            }
    
    return None


def aggregate_transit_diagnostics(
    trace: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """汇总整个对局的中转诊断信息。"""
    phase_counts: Dict[str, int] = {}
    transit_action_count = 0
    total_steps = len(trace)
    
    for item in trace:
        diag = item.get("transit_diag") or item.get("step_diag") or {}
        phase = str(diag.get("transit_phase", ""))
        if phase:
            phase_counts[phase] = phase_counts.get(phase, 0) + 1
        if item.get("why", "").startswith("transit:"):
            transit_action_count += 1
    
    return {
        "phase_counts": phase_counts,
        "transit_action_count": transit_action_count,
        "total_steps": total_steps,
        "transit_action_ratio": (transit_action_count / total_steps) if total_steps > 0 else 0.0,
    }