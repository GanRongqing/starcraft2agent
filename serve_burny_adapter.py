import argparse
import asyncio
import json
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse

from sc2 import maps
from sc2.bot_ai import BotAI
from sc2.data import Difficulty, Race, Result
from sc2.ids.unit_typeid import UnitTypeId
from sc2.main import run_game
from sc2.player import Bot, Computer
from sc2_enemy_tracker import extract_enemy_units_raw, extract_dead_units_raw


def default_resource_snapshot() -> Dict[str, int]:
    return {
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


def default_derived_signals() -> Dict[str, Any]:
    return {
        "supply_block_risk": "unknown",
        "worker_production_idle": False,
        "can_afford_scv": False,
        "can_afford_supply_depot": False,
        "can_afford_barracks": False,
        "can_afford_marine": False,
        "enemy_visible_total": 0,
        "enemy_army_visible": 0,
        "enemy_near_base": False,
        "under_attack_now": False,
        "defense_urgency": "low",
        "pending_supply_depots": 0,
        "pending_barracks": 0,
        "scvs_pending": 0,
        "marines_pending": 0,
        "mineral_float_high": False,
        "gas_float_high": False,
        "need_more_barracks": False,
        "army_ready_to_attack": False,
        "visible_enemy_structure_count": 0,
        "army_near_enemy_base_count": 0,
        "army_reached_enemy_base": False,
        "structure_pressure_active": False,
        "marines_in_transit": 0,
        "enemy_contact_in_transit": False,
    }


RACE_MAP = {
    "terran": Race.Terran,
    "protoss": Race.Protoss,
    "zerg": Race.Zerg,
    "random": Race.Random,
}

DIFFICULTY_MAP = {
    "very_easy": Difficulty.VeryEasy,
    "easy": Difficulty.Easy,
    "medium": Difficulty.Medium,
    "medium_hard": Difficulty.MediumHard,
    "hard": Difficulty.Hard,
    "harder": Difficulty.Harder,
    "very_hard": Difficulty.VeryHard,
    "cheat_vision": Difficulty.CheatVision,
    "cheat_money": Difficulty.CheatMoney,
    "cheat_insane": Difficulty.CheatInsane,
}


@dataclass
class SharedState:
    lock: threading.RLock = field(default_factory=threading.RLock)
    cmd_queue: "queue.Queue[Dict[str, Any]]" = field(default_factory=queue.Queue)
    started: bool = False
    ended: bool = False
    result: Optional[str] = None
    iteration: int = 0
    game_time: str = "0:00"
    obs_text: str = "[Info]\nGame not started yet."
    legal_actions: List[str] = field(default_factory=list)
    pending_command: Optional[Dict[str, Any]] = None
    last_apply_request: Optional[Dict[str, Any]] = None
    last_apply_result: Optional[Dict[str, Any]] = None
    last_executor_note: str = ""
    command_counter: int = 0
    waiting_for_command: bool = True
    release_until_iteration: Optional[int] = None
    env_score_summary: List[List[Any]] = field(default_factory=list)
    env_score_flat: Dict[str, Any] = field(default_factory=dict)
    resource_snapshot: Dict[str, int] = field(default_factory=default_resource_snapshot)
    recent_events: List[str] = field(default_factory=list)
    derived_signals: Dict[str, Any] = field(default_factory=default_derived_signals)
    enemy_units_raw: List[Dict[str, Any]] = field(default_factory=list)
    dead_units_raw: List[int] = field(default_factory=list)
    episode_id: int = 0
    reset_requested: bool = False
    episode_active: bool = False

    def add_event(self, message: str) -> None:
        with self.lock:
            stamp = f"iter={self.iteration} t={self.game_time}"
            self.recent_events.append(f"{stamp} | {message}")
            self.recent_events = self.recent_events[-12:]

    def clear_pending_commands(self) -> None:
        with self.lock:
            self.pending_command = None
            while True:
                try:
                    self.cmd_queue.get_nowait()
                except queue.Empty:
                    break

    def prepare_for_new_episode(self, episode_id: int) -> None:
        with self.lock:
            self.clear_pending_commands()
            # Reset per-episode state but keep the long-lived service process alive.
            self.started = False
            self.ended = False
            self.result = None
            self.iteration = 0
            self.game_time = "0:00"
            self.obs_text = "[Info]\nPreparing next episode."
            self.legal_actions = ["Do nothing for one macro step"]
            self.last_apply_request = None
            self.last_apply_result = None
            self.last_executor_note = f"Preparing episode={episode_id}"
            self.waiting_for_command = True
            self.release_until_iteration = None
            self.env_score_summary = []
            self.env_score_flat = {}
            self.resource_snapshot = default_resource_snapshot()
            self.recent_events = []
            self.derived_signals = default_derived_signals()
            self.episode_id = episode_id
            self.reset_requested = False
            self.episode_active = True

    def snapshot(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "episode_id": self.episode_id,
                "episode_active": self.episode_active,
                "started": self.started,
                "ended": self.ended,
                "result": self.result,
                "reset_requested": self.reset_requested,
                "iteration": self.iteration,
                "game_time": self.game_time,
                "pending_queue": self.cmd_queue.qsize(),
                "pending_command": self.pending_command,
                "waiting_for_command": self.waiting_for_command,
                "release_until_iteration": self.release_until_iteration,
                "last_apply_request": self.last_apply_request,
                "last_apply_result": self.last_apply_result,
                "last_executor_note": self.last_executor_note,
                "env_score_summary": self.env_score_summary,
                "env_score_flat": self.env_score_flat,
                "resource_snapshot": dict(self.resource_snapshot),
                "recent_events": list(self.recent_events),
                "derived_signals": dict(self.derived_signals),
                "legal_actions": list(self.legal_actions),
                "enemy_units_raw": list(self.enemy_units_raw),
                "dead_units_raw": list(self.dead_units_raw),
            }


def normalize_action(payload: Dict[str, Any]) -> Dict[str, Any]:
    action = payload.get("action", payload)
    if not isinstance(action, dict):
        raise ValueError("action must be a dict")

    op = action.get("op")
    action_type = str(action.get("action_type", "")).upper()
    action_text = str(action.get("action_text", "")).strip()
    target = action.get("target")

    text_low = action_text.lower()
    target_low = str(target).lower() if target is not None else ""

    if op:
        op = str(op).lower()
        return {
            "op": op,
            "action_type": action_type or op.upper(),
            "action_text": action_text,
            "target": target,
            "raw": action,
        }

    if action_type == "NO_OP" or "do nothing" in text_low or text_low == "":
        return {"op": "no_op", "action_type": "NO_OP", "action_text": action_text, "target": target, "raw": action}

    if action_type == "TRAIN" and "scv" in text_low:
        return {"op": "train_scv", "action_type": "TRAIN", "action_text": action_text, "target": target, "raw": action}

    if action_type == "BUILD" and ("supply depot" in text_low or "depot" in text_low or "supplydepot" in target_low):
        return {"op": "build_supply_depot", "action_type": "BUILD", "action_text": action_text, "target": target, "raw": action}

    if action_type == "BUILD" and ("barracks" in text_low or "barracks" in target_low):
        return {"op": "build_barracks", "action_type": "BUILD", "action_text": action_text, "target": target, "raw": action}

    if action_type == "TRAIN" and "marine" in text_low:
        return {"op": "train_marine", "action_type": "TRAIN", "action_text": action_text, "target": target, "raw": action}

    if action_type == "SCOUT" and ("scv" in text_low or "worker" in text_low):
        return {"op": "scout_with_scv", "action_type": "SCOUT", "action_text": action_text, "target": target, "raw": action}

    if action_type == "DEFEND" and ("worker" in text_low or "scv" in text_low):
        return {"op": "defend_with_workers", "action_type": "DEFEND", "action_text": action_text, "target": target, "raw": action}

    if action_type in {"ATTACK", "MANEUVER"} and ("rally" in text_low or "forward" in text_low):
        return {"op": "rally_army_forward", "action_type": action_type or "ATTACK", "action_text": action_text, "target": target, "raw": action}

    if action_type in {"ATTACK", "MANEUVER"} and "push through" in text_low:
        return {"op": "push_through_army_to_enemy_objective", "action_type": action_type or "ATTACK", "action_text": action_text, "target": target, "raw": action}

    if action_type == "ATTACK" and ("enemy base objective" in text_low or "visible enemy structures" in text_low):
        return {"op": "attack_enemy_base_objective", "action_type": "ATTACK", "action_text": action_text, "target": target, "raw": action}

    if action_type == "ATTACK" and ("enemy start" in text_low or "standing army" in text_low):
        return {"op": "attack_with_army", "action_type": "ATTACK", "action_text": action_text, "target": target, "raw": action}

    # ── 新增：二矿 + 地堡 ────────────────────────────────
    if action_type == "BUILD" and ("command center" in text_low or "expansion" in text_low):
        return {"op": "build_command_center", "action_type": "BUILD", "action_text": action_text, "target": target, "raw": action}
    if action_type == "BUILD" and "bunker" in text_low:
        return {"op": "build_bunker", "action_type": "BUILD", "action_text": action_text, "target": target, "raw": action}
    # ── 新增：Refinery / Factory / Hellion ────────────────────
    if action_type == "BUILD" and ("refinery" in text_low or "gas" in text_low or "vespene" in text_low):
        return {"op": "build_refinery", "action_type": "BUILD", "action_text": action_text, "target": target, "raw": action}
    if action_type == "BUILD" and "factory" in text_low:
        return {"op": "build_factory", "action_type": "BUILD", "action_text": action_text, "target": target, "raw": action}
    if action_type == "TRAIN" and "hellion" in text_low:
        return {"op": "train_hellion", "action_type": "TRAIN", "action_text": action_text, "target": target, "raw": action}
    # ── 新增：二矿 + 地堡 ────────────────────────────────
    if action_type == "BUILD" and ("command center" in text_low or "expansion" in text_low):
        return {"op": "build_command_center", "action_type": "BUILD", "action_text": action_text, "target": target, "raw": action}
    if action_type == "BUILD" and "bunker" in text_low:
        return {"op": "build_bunker", "action_type": "BUILD", "action_text": action_text, "target": target, "raw": action}
    raise ValueError(f"unsupported action payload: {json.dumps(action, ensure_ascii=False)}")


class AgentBridgeBot(BotAI):
    def __init__(self, shared: SharedState, macro_step_iters: int = 22):
        super().__init__()
        self.shared = shared
        self.macro_step_iters = macro_step_iters
        # ── 侦察状态锁：防止重复侦察导致经济崩溃 ────────────────
        # 每局游戏只需侦察一次敌方出生点即可获取足够情报。
        # 首次侦察成功后锁定，避免 fallback 逻辑反复发出 SCOUT 指令，
        # 导致 SCV 疯狂乱跑、经济停滞（78次侦察的惨案）。
        self.has_sent_scout = False

    def _score_summary_rows(self) -> List[List[Any]]:
        rows: List[List[Any]] = []
        try:
            for row in self.state.score.summary:
                if isinstance(row, (list, tuple)) and len(row) >= 2:
                    rows.append([str(row[0]), row[1]])
                else:
                    rows.append([str(row), None])
        except Exception:
            pass
        return rows

    def _score_flat(self) -> Dict[str, Any]:
        flat: Dict[str, Any] = {}
        for key, value in self._score_summary_rows():
            safe_key = (
                key.lower()
                .strip()
                .replace(" ", "_")
                .replace("/", "_")
                .replace("-", "_")
                .replace("(", "")
                .replace(")", "")
                .replace(".", "")
            )
            flat[safe_key] = value
        return flat

    def _resource_snapshot(self) -> Dict[str, int]:
        marines = int(self.units(UnitTypeId.MARINE).amount)
        barracks = self.structures(UnitTypeId.BARRACKS)
        factories = self.structures(UnitTypeId.FACTORY)
        hellions = int(self.units(UnitTypeId.HELLION).amount)
        refineries = int(self.structures(UnitTypeId.REFINERY).amount)
        return {
            "minerals": int(self.minerals),
            "vespene": int(self.vespene),
            "supply_used": int(self.supply_used),
            "supply_cap": int(self.supply_cap),
            "supply_left": int(self.supply_left),
            "workers": int(self.workers.amount),
            "army_supply": int(self.supply_army),
            "townhalls": int(self.townhalls.amount),
            "idle_townhalls": int(self.townhalls.ready.idle.amount),
            "marine_count": marines,
            "barracks_total": int(barracks.amount),
            "idle_barracks": int(barracks.ready.idle.amount),
            "factory_total": int(factories.amount),
            "idle_factory": int(factories.ready.idle.amount),
            "hellion_count": hellions,
            "refinery_total": refineries,
            "pending_refinery_total": int(self.already_pending(UnitTypeId.REFINERY)),
            "bunker_total": int(self.structures(UnitTypeId.BUNKER).amount),
        }

    def _enemy_near_base(self) -> bool:
        try:
            for unit in self.enemy_units:
                if unit.distance_to(self.start_location) <= 20:
                    return True
            for structure in self.enemy_structures:
                if structure.distance_to(self.start_location) <= 20:
                    return True
        except Exception:
            return False
        return False

    def _enemy_objective_point(self):
        if self.enemy_start_locations:
            return self.enemy_start_locations[0]
        return self.game_info.map_center

    def _army_near_enemy_objective_count(self) -> int:
        army = self.units(UnitTypeId.MARINE)
        if not army:
            return 0
        objective = self._enemy_objective_point()
        try:
            return sum(1 for unit in army if unit.distance_to(objective) <= 12)
        except Exception:
            return 0

    def _marines_in_transit(self) -> int:
        """Marines that are away from home base AND not yet near the enemy objective."""
        army = self.units(UnitTypeId.MARINE)
        if not army:
            return 0
        try:
            home = self.start_location
            objective = self._enemy_objective_point()
            return sum(
                1 for u in army
                if u.distance_to(objective) > 12 and u.distance_to(home) > 20
            )
        except Exception:
            return 0

    def _visible_enemy_structure_target(self):
        if not self.enemy_structures:
            return None
        objective = self._enemy_objective_point()
        objective_structures = self.enemy_structures.closer_than(18, objective)
        if objective_structures:
            return objective_structures.closest_to(objective)
        return self.enemy_structures.closest_to(objective)

    def _derived_signals(self, resource_snapshot: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
        snap = resource_snapshot or self._resource_snapshot()
        pending_supply = int(self.already_pending(UnitTypeId.SUPPLYDEPOT))
        pending_barracks = int(self.already_pending(UnitTypeId.BARRACKS))
        scvs_pending = int(self.already_pending(UnitTypeId.SCV))
        marines_pending = int(self.already_pending(UnitTypeId.MARINE))
        marine_count = int(self.units(UnitTypeId.MARINE).amount)
        enemy_visible_total = int(self.enemy_units.amount + self.enemy_structures.amount)
        enemy_army_visible = int(self.enemy_units.amount)
        visible_enemy_structure_count = int(self.enemy_structures.amount)
        enemy_near_base = self._enemy_near_base()
        under_attack_now = bool(enemy_near_base and enemy_army_visible > 0)
        army_near_enemy_base_count = self._army_near_enemy_objective_count()
        army_reached_enemy_base = bool(army_near_enemy_base_count >= 2)
        structure_pressure_active = bool(
            army_reached_enemy_base and (visible_enemy_structure_count > 0 or enemy_visible_total > 0)
        )
        minerals = snap["minerals"]
        vespene = snap["vespene"]
        barracks_total = int(self.structures(UnitTypeId.BARRACKS).amount)
        idle_barracks = int(self.structures(UnitTypeId.BARRACKS).ready.idle.amount)
        depots_ready = int(self.structures(UnitTypeId.SUPPLYDEPOT).ready.amount)
        townhalls = snap["townhalls"]
        target_barracks = max(1, townhalls)
        if snap["workers"] >= 10 and minerals >= 100:
            target_barracks = max(target_barracks, 3)
        if snap["workers"] >= 16 and minerals >= 225:
            target_barracks = max(target_barracks, 4)

        supply_left = snap["supply_left"]
        if supply_left <= 0 or (supply_left <= 2 and pending_supply == 0):
            supply_block_risk = "high"
        elif supply_left <= 4 and pending_supply == 0:
            supply_block_risk = "medium"
        else:
            supply_block_risk = "low"

        if under_attack_now:
            defense_urgency = "high"
        elif enemy_visible_total > 0:
            defense_urgency = "medium"
        else:
            defense_urgency = "low"

        factory_total = int(snap.get("factory_total", 0) or 0)
        hellion_count = int(snap.get("hellion_count", 0) or 0)
        refinery_total = int(snap.get("refinery_total", 0) or 0)
        can_afford_refinery = bool(self.can_afford(UnitTypeId.REFINERY))
        can_afford_factory = bool(self.can_afford(UnitTypeId.FACTORY))
        can_afford_hellion = bool(self.can_afford(UnitTypeId.HELLION))
        idle_factory = int(snap.get("idle_factory", 0) or 0)
        # Factory is worth building if we have ≥2 barracks and at least one Refinery (gas≥100)
        need_factory = bool(
            barracks_total >= 2
            and refinery_total >= 1
            and factory_total == 0
            and vespene >= 100
            and minerals >= 100
            and not under_attack_now
        )
        # Refinery is worth building if we have ≥2 barracks and no Refinery yet
        need_refinery = bool(
            barracks_total >= 2
            and refinery_total == 0
            and can_afford_refinery
            and not under_attack_now
        )

        return {
            "supply_block_risk": supply_block_risk,
            "worker_production_idle": bool(self.townhalls.ready.idle and self.can_afford(UnitTypeId.SCV)),
            "can_afford_scv": bool(self.can_afford(UnitTypeId.SCV)),
            "can_afford_supply_depot": bool(self.can_afford(UnitTypeId.SUPPLYDEPOT)),
            "can_afford_barracks": bool(self.can_afford(UnitTypeId.BARRACKS)),
            "can_afford_marine": bool(self.can_afford(UnitTypeId.MARINE)),
            "can_afford_refinery": can_afford_refinery,
            "can_afford_factory": can_afford_factory,
            "can_afford_hellion": can_afford_hellion,
            "enemy_visible_total": enemy_visible_total,
            "enemy_army_visible": enemy_army_visible,
            "visible_enemy_structure_count": visible_enemy_structure_count,
            "enemy_near_base": enemy_near_base,
            "under_attack_now": under_attack_now,
            "defense_urgency": defense_urgency,
            "pending_supply_depots": pending_supply,
            "pending_barracks": pending_barracks,
            "scvs_pending": scvs_pending,
            "marines_pending": marines_pending,
            "marine_count": marine_count,
            "hellion_count": hellion_count,
            "idle_barracks": idle_barracks,
            "idle_factory": idle_factory,
            "factory_total": factory_total,
            "refinery_total": refinery_total,
            "target_barracks": target_barracks,
            "mineral_float_high": bool(minerals >= 800),
            "gas_float_high": bool(vespene >= 500),
            "need_more_barracks": bool(
                minerals >= 150
                and depots_ready >= 1
                and snap["workers"] >= 14
                and barracks_total + pending_barracks < target_barracks
            ),
            "bunker_total": int(snap.get("bunker_total", 0) or 0),
            "bunker_pending": int(self.already_pending(UnitTypeId.BUNKER)),
            "need_refinery": need_refinery,
            "need_factory": need_factory,
            "army_near_enemy_base_count": army_near_enemy_base_count,
            "army_reached_enemy_base": army_reached_enemy_base,
            "structure_pressure_active": structure_pressure_active,
            "army_ready_to_rally": bool(
                not under_attack_now
                and marine_count >= 2
            ),
            "army_ready_to_attack": bool(
                int(self.supply_army) >= 3
                and marine_count >= 2
            ),
            "marines_in_transit": self._marines_in_transit(),
            "enemy_contact_in_transit": bool(
                enemy_army_visible > 0
                and not army_reached_enemy_base
                and not under_attack_now
            ),
        }

    def _forward_rally_point(self):
        if self.enemy_start_locations:
            enemy = self.enemy_start_locations[0]
            return self.start_location.towards(enemy, 28)
        return self.start_location.towards(self.game_info.map_center, 12)

    async def _leave_current_game_for_reset(self, iteration: int) -> None:
        with self.shared.lock:
            self.shared.last_executor_note = f"Reset requested at iter={iteration}; ending current episode"
            self.shared.waiting_for_command = False
            self.shared.pending_command = None
            self.shared.release_until_iteration = None
        self.shared.add_event("reset_requested_ending_current_episode")
        self._refresh_shared_view(iteration)

        client = getattr(self, "client", None)
        leave_fn = getattr(client, "leave", None)
        if callable(leave_fn):
            out = leave_fn()
            if asyncio.iscoroutine(out):
                await out
            return
        raise RuntimeError("reset_requested_but_sc2_client_leave_unavailable")

    def _build_obs_text(self) -> str:
        resource_snapshot = self._resource_snapshot()
        derived_signals = self._derived_signals(resource_snapshot)
        enemy_visible = derived_signals["enemy_visible_total"]
        cc_idle = resource_snapshot["idle_townhalls"]
        depots_total = self.structures(UnitTypeId.SUPPLYDEPOT).amount
        depots_pending = derived_signals["pending_supply_depots"]
        barracks_total = self.structures(UnitTypeId.BARRACKS).amount
        scvs_pending = derived_signals["scvs_pending"]
        score_rows = self._score_summary_rows()

        with self.shared.lock:
            note = self.shared.last_executor_note or "None"
            pending = self.shared.pending_command
            last_apply_result = self.shared.last_apply_result
            waiting = self.shared.waiting_for_command
            release_until = self.shared.release_until_iteration
            recent_events = list(self.shared.recent_events)

        lines: List[str] = []
        lines.append("[Info]")
        lines.append("Race: Terran")
        lines.append(f"Time: {self.time_formatted}")
        lines.append("")

        lines.append("[Resources]")
        lines.append(f"Minerals: {resource_snapshot['minerals']}")
        lines.append(f"Vespene: {resource_snapshot['vespene']}")
        lines.append(f"Supply: {resource_snapshot['supply_used']}/{resource_snapshot['supply_cap']}")
        lines.append(f"SupplyUsed: {resource_snapshot['supply_used']}")
        lines.append(f"SupplyCap: {resource_snapshot['supply_cap']}")
        lines.append(f"SupplyLeft: {resource_snapshot['supply_left']}")
        lines.append(f"ArmySupply: {resource_snapshot['army_supply']}")
        lines.append(f"Workers: {resource_snapshot['workers']}")
        lines.append(f"Townhalls: {resource_snapshot['townhalls']}")
        lines.append(f"IdleTownhalls: {cc_idle}")
        lines.append(f"MarineCount: {resource_snapshot['marine_count']}")
        lines.append("")

        lines.append("[My Structures]")
        lines.append(f"CommandCenters: {resource_snapshot['townhalls']}")
        lines.append(f"SupplyDepots: {depots_total}")
        lines.append(f"SupplyDepotsPending: {depots_pending}")
        lines.append(f"Barracks: {barracks_total}")
        lines.append(f"BarracksPending: {derived_signals['pending_barracks']}")
        lines.append(f"IdleBarracks: {resource_snapshot['idle_barracks']}")
        lines.append(f"TargetBarracks: {derived_signals['target_barracks']}")
        lines.append(f"Refineries: {int(resource_snapshot.get('refinery_total', 0) or 0)}")
        lines.append(f"PendingRefineries: {int(resource_snapshot.get('pending_refinery_total', 0) or 0)}")
        lines.append(f"Factories: {int(resource_snapshot.get('factory_total', 0) or 0)}")
        lines.append(f"IdleFactories: {int(resource_snapshot.get('idle_factory', 0) or 0)}")
        # ── 新增：暴露 Bunker 总数，修复效用评分器的"传感器致盲"问题 ──
        lines.append(f"Bunkers: {int(resource_snapshot.get('bunker_total', 0) or 0)}")
        # ── 新增：暴露 Hellion 总数，修复效用评分器的"传感器致盲"问题 ──
        lines.append(f"HellionCount: {int(resource_snapshot.get('hellion_count', 0) or 0)}")
        lines.append("")

        lines.append("[Production]")
        lines.append(f"SCVsPending: {scvs_pending}")
        lines.append(f"MarinesPending: {derived_signals['marines_pending']}")
        lines.append(f"CanAffordSCV: {derived_signals['can_afford_scv']}")
        lines.append(f"CanAffordSupplyDepot: {derived_signals['can_afford_supply_depot']}")
        lines.append(f"CanAffordBarracks: {derived_signals['can_afford_barracks']}")
        lines.append(f"CanAffordMarine: {derived_signals['can_afford_marine']}")
        lines.append("")

        lines.append("[Visible Hostiles]")
        lines.append(f"EnemyUnitsVisible: {self.enemy_units.amount}")
        lines.append(f"EnemyStructuresVisible: {self.enemy_structures.amount}")
        lines.append(f"EnemyVisibleTotal: {enemy_visible}")
        lines.append(f"VisibleEnemyStructureCount: {derived_signals['visible_enemy_structure_count']}")
        lines.append("")

        lines.append("[Derived Signals]")
        lines.append(f"SupplyBlockRisk: {derived_signals['supply_block_risk']}")
        lines.append(f"WorkerProductionIdle: {derived_signals['worker_production_idle']}")
        lines.append(f"UnderAttackNow: {derived_signals['under_attack_now']}")
        lines.append(f"EnemyNearBase: {derived_signals['enemy_near_base']}")
        lines.append(f"EnemyArmyVisible: {derived_signals['enemy_army_visible']}")
        lines.append(f"DefenseUrgency: {derived_signals['defense_urgency']}")
        lines.append(f"MineralFloatHigh: {derived_signals['mineral_float_high']}")
        lines.append(f"GasFloatHigh: {derived_signals['gas_float_high']}")
        lines.append(f"NeedMoreBarracks: {derived_signals['need_more_barracks']}")
        lines.append(f"ArmyNearEnemyBaseCount: {derived_signals['army_near_enemy_base_count']}")
        lines.append(f"ArmyReachedEnemyBase: {derived_signals['army_reached_enemy_base']}")
        lines.append(f"StructurePressureActive: {derived_signals['structure_pressure_active']}")
        lines.append(f"ArmyReadyToRally: {derived_signals['army_ready_to_rally']}")
        lines.append(f"ArmyReadyToAttack: {derived_signals['army_ready_to_attack']}")
        lines.append(f"MarinesInTransit: {derived_signals['marines_in_transit']}")
        lines.append(f"EnemyContactInTransit: {derived_signals['enemy_contact_in_transit']}")
        lines.append("")

        lines.append("[Recent Events]")
        if recent_events:
            for event in recent_events[-8:]:
                lines.append(f"- {event}")
        else:
            lines.append("None")
        lines.append("")

        lines.append("[Env Score]")
        if score_rows:
            for key, value in score_rows:
                lines.append(f"{key}: {value}")
        else:
            lines.append("No score summary available")
        lines.append("")

        lines.append("[Recent Executor State]")
        lines.append(f"ExecutorNote: {note}")
        lines.append(f"WaitingForCommand: {waiting}")
        lines.append(f"ReleaseUntilIteration: {release_until}")
        lines.append(f"PendingCommand: {json.dumps(pending, ensure_ascii=False) if pending else 'None'}")
        lines.append(f"LastApplyResult: {json.dumps(last_apply_result, ensure_ascii=False) if last_apply_result else 'None'}")

        return "\n".join(lines)

    def _enumerate_legal_actions(self) -> List[str]:
        actions_: List[str] = ["Do nothing for one macro step"]
        derived = self._derived_signals()
        barracks_total = int(self.structures(UnitTypeId.BARRACKS).amount)
        barracks_ready_idle = self.structures(UnitTypeId.BARRACKS).ready.idle
        depots_ready = int(self.structures(UnitTypeId.SUPPLYDEPOT).ready.amount)

        if self.townhalls.ready.idle and self.can_afford(UnitTypeId.SCV) and self.workers.amount < 80:
            actions_.append("Train 1 SCV at an idle Command Center")

        # ── 预判式供应建造（破解供应死锁） ──────────────────
        # 1) 开局绝对阈值：13/14人口时预建第一个补给站
        # 2) 动态警戒线：supply_left <= 4 时强制暴露
        # 3) 高人口时允许并行 pending（supply_used > 30）
        pending_supply = self.already_pending(UnitTypeId.SUPPLYDEPOT)
        can_afford_supply = self.can_afford(UnitTypeId.SUPPLYDEPOT) and self.workers.amount > 0
        early_supply_need = self.supply_used in (13, 14) and pending_supply == 0 and can_afford_supply
        dynamic_supply_need = self.supply_left <= 4 and can_afford_supply
        # 高人口并行：supply_used > 30 且 supply_left <= 6 时允许 2 个 pending
        high_supply_parallel = self.supply_used > 30 and self.supply_left <= 6 and pending_supply <= 1 and can_afford_supply
        if early_supply_need or dynamic_supply_need or high_supply_parallel:
            actions_.append("Build 1 Supply Depot near the main base")

        if (
            self.workers.amount > 0
            and (depots_ready + pending_supply) >= 1
            and derived["can_afford_barracks"]
            and derived["pending_barracks"] == 0
            and barracks_total < int(derived["target_barracks"])
        ):
            actions_.append("Build 1 Barracks near the main base")

        # ── VIP 暴兵特权：无条件暴露 TRAIN_MARINE ─────────
        # 剥离所有状态判断，仅保留游戏引擎层面的物理限制。
        # 即使处于 attack_push 或 under_attack，只要 pay 得起、
        # 人口没卡、兵营空闲，就必须暴露。Macro 不受 Tactics 阻断。
        if self.can_afford(UnitTypeId.MARINE) and self.supply_left > 0:
            actions_.append("Train 1 Marine at an idle Barracks")

        if derived["under_attack_now"] and self.workers.amount > 0 and self.enemy_units.amount > 0:
            actions_.append("Pull 4 SCVs to defend the main base")

        if derived["army_ready_to_rally"] and self.units(UnitTypeId.MARINE).amount > 0:
            actions_.append("Rally the standing army toward a forward staging point")

        if derived["army_ready_to_attack"] and self.enemy_start_locations:
            actions_.append("Attack the enemy start location with the standing army")
            # A committed push should first move through path skirmishes, then
            # reissue a base/objective attack once marines actually arrive.
            actions_.append("Push through to the enemy start location with the standing army")
            actions_.append("Attack visible enemy structures at the enemy base objective with the standing army")

        # ── 侦察状态锁：每局只允许侦察一次，防止 fallback 重复侦察导致经济崩溃 ──
        if self.workers.amount > 0 and self.enemy_start_locations and not self.has_sent_scout:
            actions_.append("Send 1 SCV to scout the enemy start location")

        # ── 新增：二矿 (400矿) ────────────────────────────
        if self.minerals >= 400 and self.townhalls.amount < 2:
            actions_.append("Build 1 Command Center at the natural expansion")
        # ── 新增：地堡 (100矿, 需已建好兵营) ─────────────
        if self.minerals >= 100 and barracks_total >= 1 and self.workers.amount > 0:
            actions_.append("Build 1 Bunker near the main base ramp")

        # ── VIP 科技树解锁：无条件暴露 Refinery / Factory / Hellion ──
        # 剥离所有状态判断（need_refinery / need_factory），仅保留物理限制。
        # 采气自动化已在 on_step 的 distribute_workers() 中保证。
        # 这确保 Agent 在 >5 分钟时有瓦斯造恶火，不被纯机枪兵克制。
        refinery_total = int(self.structures(UnitTypeId.REFINERY).amount)
        factory_total = int(self.structures(UnitTypeId.FACTORY).amount)
        if self.can_afford(UnitTypeId.REFINERY) and refinery_total == 0:
            actions_.append("Build 1 Refinery at a Vespene Geyser")
        if self.can_afford(UnitTypeId.FACTORY) and factory_total == 0:
            actions_.append("Build 1 Factory near the main base")
        if factory_total >= 1 and self.can_afford(UnitTypeId.HELLION) and self.supply_left > 0:
            actions_.append("Train 1 Hellion at an idle Factory")
        # ── 新增：二矿 (400矿) ────────────────────────────
        if self.minerals >= 400 and self.townhalls.amount < 2:
            actions_.append("Build 1 Command Center at the natural expansion")
        # ── 新增：地堡 (100矿, 需已建好兵营) ─────────────
        if self.minerals >= 100 and barracks_total >= 1 and self.workers:
            actions_.append("Build 1 Bunker near the main base ramp")
        return actions_

    def _refresh_shared_view(self, iteration: int) -> None:
        resource_snapshot = self._resource_snapshot()
        derived_signals = self._derived_signals(resource_snapshot)
        enemy_raw = extract_enemy_units_raw(self)
        dead_raw = extract_dead_units_raw(self)
        # ── 修复：将重型调用移到锁外，避免阻塞 HTTP handler ──
        # _build_obs_text 和 _enumerate_legal_actions 内部会查询
        # SC2 建筑/单位状态（可能较慢），不能放在 shared.lock 内执行，
        # 否则 HTTP 端点 /obs、/legal_actions、/status 中等待锁的请求会超时。
        obs_text = self._build_obs_text()
        legal_actions = self._enumerate_legal_actions()
        env_score_summary = self._score_summary_rows()
        env_score_flat = self._score_flat()
        with self.shared.lock:
            self.shared.iteration = int(iteration)
            self.shared.enemy_units_raw = enemy_raw
            self.shared.dead_units_raw = dead_raw
            self.shared.game_time = self.time_formatted
            self.shared.env_score_summary = env_score_summary
            self.shared.env_score_flat = env_score_flat
            self.shared.resource_snapshot = resource_snapshot
            self.shared.derived_signals = derived_signals
            self.shared.obs_text = obs_text
            self.shared.legal_actions = legal_actions

    async def on_start(self):
        with self.shared.lock:
            self.shared.started = True
            self.shared.ended = False
            self.shared.result = None
            self.shared.waiting_for_command = True
            self.shared.release_until_iteration = None
            self.shared.last_executor_note = "Game started; waiting for external command"
            self.shared.episode_active = True
        self.shared.add_event("game_started")

    async def _exec_no_op(self) -> Dict[str, Any]:
        return {"ok": True, "op": "no_op", "status": "accepted"}

    async def _exec_train_scv(self) -> Dict[str, Any]:
        ccs = self.townhalls.ready.idle
        if not ccs:
            return {"ok": False, "op": "train_scv", "status": "rejected", "reason": "no_idle_command_center"}
        if not self.can_afford(UnitTypeId.SCV):
            return {"ok": False, "op": "train_scv", "status": "rejected", "reason": "cannot_afford_scv"}
        cc = ccs.first
        cc.train(UnitTypeId.SCV)
        return {"ok": True, "op": "train_scv", "status": "accepted", "producer_tag": int(cc.tag)}

    async def _exec_build_supply_depot(self) -> Dict[str, Any]:
        if self.workers.amount == 0:
            return {"ok": False, "op": "build_supply_depot", "status": "rejected", "reason": "no_workers"}
        if not self.can_afford(UnitTypeId.SUPPLYDEPOT):
            return {"ok": False, "op": "build_supply_depot", "status": "rejected", "reason": "cannot_afford_supply_depot"}
        # 高人口时允许并行建造第二个补给站
        if self.already_pending(UnitTypeId.SUPPLYDEPOT) > 0 and not (self.supply_used > 30 and self.supply_left <= 6):
            return {"ok": False, "op": "build_supply_depot", "status": "rejected", "reason": "supply_depot_already_pending"}

        anchor = self.start_location.towards(self.game_info.map_center, 6)
        placement = await self.find_placement(UnitTypeId.SUPPLYDEPOT, near=anchor, placement_step=2)
        if placement is None:
            return {"ok": False, "op": "build_supply_depot", "status": "rejected", "reason": "no_valid_placement_found"}

        ok = await self.build(UnitTypeId.SUPPLYDEPOT, near=placement, placement_step=2)
        return {
            "ok": bool(ok),
            "op": "build_supply_depot",
            "status": "accepted" if ok else "rejected",
            "placement": [float(placement.x), float(placement.y)],
        }

    async def _exec_build_barracks(self) -> Dict[str, Any]:
        if self.workers.amount == 0:
            return {"ok": False, "op": "build_barracks", "status": "rejected", "reason": "no_workers"}
        if not self.can_afford(UnitTypeId.BARRACKS):
            return {"ok": False, "op": "build_barracks", "status": "rejected", "reason": "cannot_afford_barracks"}
        # ── 并发兵营建造：当矿物 > 800 且总兵营(含在建) < 8 时，允许并发建造 ──
        # 原有逻辑每次只能建一个兵营（already_pending 锁），大后期矿物溢出却无法转化
        # 为战斗力。现在当经济和产能允许时，绕过 pending 锁实现多兵营并行建造。
        barracks_total = int(self.structures(UnitTypeId.BARRACKS).amount)
        pending_barracks = int(self.already_pending(UnitTypeId.BARRACKS))
        total_barracks_with_pending = barracks_total + pending_barracks
        overflow_expansion = bool(self.minerals > 800 and total_barracks_with_pending < 8)
        if self.already_pending(UnitTypeId.BARRACKS) > 0 and not overflow_expansion:
            return {"ok": False, "op": "build_barracks", "status": "rejected", "reason": "barracks_already_pending"}
        if self.structures(UnitTypeId.SUPPLYDEPOT).ready.amount <= 0 and self.already_pending(UnitTypeId.SUPPLYDEPOT) == 0:
            return {"ok": False, "op": "build_barracks", "status": "rejected", "reason": "requires_ready_supply_depot"}

        anchor = self.start_location.towards(self.game_info.map_center, 9)
        placement = await self.find_placement(UnitTypeId.BARRACKS, near=anchor, placement_step=3)
        if placement is None:
            return {"ok": False, "op": "build_barracks", "status": "rejected", "reason": "no_valid_placement_found"}

        ok = await self.build(UnitTypeId.BARRACKS, near=placement, placement_step=3)
        return {
            "ok": bool(ok),
            "op": "build_barracks",
            "status": "accepted" if ok else "rejected",
            "placement": [float(placement.x), float(placement.y)],
        }

    async def _exec_train_marine(self) -> Dict[str, Any]:
        barracks = self.structures(UnitTypeId.BARRACKS).ready.idle
        if not barracks:
            return {"ok": False, "op": "train_marine", "status": "rejected", "reason": "no_idle_barracks"}
        if not self.can_afford(UnitTypeId.MARINE):
            return {"ok": False, "op": "train_marine", "status": "rejected", "reason": "cannot_afford_marine"}
        if self.supply_left <= 0:
            return {"ok": False, "op": "train_marine", "status": "rejected", "reason": "no_supply_left"}

        producer = barracks.first
        producer.train(UnitTypeId.MARINE)
        return {"ok": True, "op": "train_marine", "status": "accepted", "producer_tag": int(producer.tag)}

    async def _exec_scout_with_scv(self) -> Dict[str, Any]:
        if self.workers.amount == 0:
            return {"ok": False, "op": "scout_with_scv", "status": "rejected", "reason": "no_workers"}
        if not self.enemy_start_locations:
            return {"ok": False, "op": "scout_with_scv", "status": "rejected", "reason": "no_enemy_start_location"}

        scout = self.workers.idle.first if self.workers.idle else self.workers.first
        target = self.enemy_start_locations[0]
        scout.move(target)
        # ── 侦察状态锁：首次派兵成功后锁定，防止后续 78 次重复侦察 ──
        self.has_sent_scout = True
        return {
            "ok": True,
            "op": "scout_with_scv",
            "status": "accepted",
            "worker_tag": int(scout.tag),
            "target": [float(target.x), float(target.y)],
        }

    async def _exec_defend_with_workers(self) -> Dict[str, Any]:
        if self.workers.amount == 0:
            return {"ok": False, "op": "defend_with_workers", "status": "rejected", "reason": "no_workers"}
        threats = self.enemy_units.closer_than(20, self.start_location)
        if not threats:
            return {"ok": False, "op": "defend_with_workers", "status": "rejected", "reason": "no_threats_near_base"}

        target = threats.closest_to(self.start_location)
        defenders = self.workers.idle if self.workers.idle else self.workers
        pulled = defenders[: min(4, defenders.amount)]
        for worker in pulled:
            worker.attack(target)
        return {
            "ok": True,
            "op": "defend_with_workers",
            "status": "accepted",
            "target_tag": int(target.tag),
            "worker_tags": [int(worker.tag) for worker in pulled],
        }

    def _offensive_micro(self, army, enemies, structures=None, target_position=None):
        """Stutter-step kite: attack when weapon ready, retreat toward base when melee too close,
        advance toward objective when weapon is on cooldown and no melee threat is nearby."""
        if not army:
            return
        from sc2.ids.unit_typeid import UnitTypeId as U
        _KITE = {U.HELLION: 5.0, U.MARINE: 3.0, U.MARAUDER: 3.5}
        _COMBAT = {U.ZERGLING, U.ROACH, U.HYDRALISK, U.BANELING, U.ULTRALISK, U.MUTALISK}
        _DEFS = {U.SPINECRAWLER, U.SPORECRAWLER}
        home = self.start_location
        for unit in army:
            safe = _KITE.get(unit.type_id, 4.0)
            ready = unit.weapon_cooldown <= 0
            near = enemies.closest_to(unit) if enemies else None
            nd = unit.distance_to(near) if near else float('inf')
            if ready:
                # ── 强制目标过滤：绝对禁止优先攻击非防御建筑 ──
                # 法则：只要视野内存在敌方战斗/后勤单位，禁止选中普通建筑
                # 有效目标 = 敌方单位 + 防御塔（Spine/Spore）
                # 仅当 valid_targets 为空时，才允许攻击普通建筑
                real_enemies = enemies.filter(lambda e: not e.is_structure) if enemies else None
                has_real_enemies = real_enemies and real_enemies.amount > 0
                static_defenses = structures.filter(lambda s: s.type_id in _DEFS) if structures else None
                has_defenses = static_defenses and static_defenses.amount > 0
                if has_real_enemies or has_defenses:
                    # 有战斗单位或防御塔 → 必须从中选择目标
                    valid_targets = []
                    if has_real_enemies:
                        # Queen 最高优先级，然后按距离选 combat 单位
                        queens = real_enemies.filter(lambda e: e.type_id == U.QUEEN)
                        if queens and queens.amount > 0:
                            tgt = queens.closest_to(unit)
                        else:
                            tgt = real_enemies.closest_to(unit)
                    else:
                        # 只有防御塔 → 拆塔
                        tgt = static_defenses.closest_to(unit) if has_defenses else None
                elif structures and structures.amount > 0:
                    # 无战斗单位且无防御塔 → 允许攻击普通建筑
                    tgt = structures.closest_to(unit)
                elif enemies and enemies.amount > 0:
                    tgt = enemies.closest_to(unit)
                else:
                    tgt = None
                if tgt:
                    unit.attack(tgt)
            elif near and nd < safe:
                retreat_pos = unit.position.towards(home, 3.0)
                unit.move(retreat_pos)
            elif target_position is not None:
                unit.move(target_position)

    async def _exec_attack_with_army(self) -> Dict[str, Any]:
        army = self.units(UnitTypeId.MARINE) | self.units(UnitTypeId.HELLION)
        if not army:
            return {"ok": False, "op": "attack_with_army", "status": "rejected", "reason": "no_army_units"}

        # ── 绝对仇恨分离：优先击杀敌方单位，禁止顶着炮火拆建筑 ──
        target_type = "point"
        if self.enemy_units and self.enemy_units.amount > 0:
            # 有敌方战斗单位 → 攻击最近的敌人，绝不先拆建筑
            enemy_closest = self.enemy_units.closest_to(army.center)
            target = enemy_closest
            target_type = "unit"
        elif self.enemy_structures:
            anchor = self.enemy_start_locations[0] if self.enemy_start_locations else self.start_location
            target = self.enemy_structures.closest_to(anchor)
            target_type = "structure"
        elif self.enemy_start_locations:
            target = self.enemy_start_locations[0]
            target_type = "point"
        else:
            return {"ok": False, "op": "attack_with_army", "status": "rejected", "reason": "no_attack_target"}

        for unit in army:
            unit.attack(target)

        if hasattr(target, "x") and hasattr(target, "y"):
            target_payload: Any = [float(target.x), float(target.y)]
        else:
            target_payload = str(target)

        return {
            "ok": True,
            "op": "attack_with_army",
            "status": "accepted",
            "army_count": int(army.amount),
            "target": target_payload,
            "target_type": target_type,
        }

    async def _exec_push_through_army_to_enemy_objective(self) -> Dict[str, Any]:
        army = self.units(UnitTypeId.MARINE)
        if not army:
            return {"ok": False, "op": "push_through_army_to_enemy_objective", "status": "rejected", "reason": "no_marine_army"}

        # This mode exists to test whether attack-move stalls on path units.
        # We deliberately use MOVE here so a committed push reaches the enemy base zone first.
        target = self._enemy_objective_point()
        for unit in army:
            unit.move(target)
        return {
            "ok": True,
            "op": "push_through_army_to_enemy_objective",
            "status": "accepted",
            "army_count": int(army.amount),
            "target": [float(target.x), float(target.y)],
            "target_type": "point",
            "attack_mode": "push_through_move",
        }

    async def _exec_attack_enemy_base_objective(self) -> Dict[str, Any]:
        army = self.units(UnitTypeId.MARINE)
        if not army:
            return {"ok": False, "op": "attack_enemy_base_objective", "status": "rejected", "reason": "no_marine_army"}

        # ── 绝对仇恨分离：只要有敌方战斗单位，就先清兵，绝不盲拆建筑 ──
        target_type = "point"
        if self.enemy_units and self.enemy_units.amount > 0:
            # 有敌人→先杀兵
            target = self.enemy_units.closest_to(army.center)
            target_type = "unit"
        else:
            target = self._visible_enemy_structure_target()
            if target is not None:
                target_type = "structure"
            else:
                target = self._enemy_objective_point()

        for unit in army:
            unit.attack(target)

        if hasattr(target, "x") and hasattr(target, "y"):
            target_payload: Any = [float(target.x), float(target.y)]
        else:
            target_payload = str(target)

        return {
            "ok": True,
            "op": "attack_enemy_base_objective",
            "status": "accepted",
            "army_count": int(army.amount),
            "target": target_payload,
            "target_type": target_type,
            "attack_mode": "attack_base_objective",
        }

    async def _exec_rally_army_forward(self) -> Dict[str, Any]:
        army = self.units(UnitTypeId.MARINE)
        if not army:
            return {"ok": False, "op": "rally_army_forward", "status": "rejected", "reason": "no_marine_army"}

        target = self._forward_rally_point()
        for unit in army:
            unit.move(target)
        return {
            "ok": True,
            "op": "rally_army_forward",
            "status": "accepted",
            "army_count": int(army.amount),
            "target": [float(target.x), float(target.y)],
            "target_type": "point",
        }

    # ═══════════════════════════════════════════════════════════
    # 新增：二矿 + 地堡
    # ═══════════════════════════════════════════════════════════
    async def _exec_build_command_center(self) -> Dict[str, Any]:
        if self.minerals < 400:
            return {"ok": False, "op": "build_command_center", "status": "rejected", "reason": "cannot_afford_cc_need_400"}
        if self.townhalls.amount >= 2:
            return {"ok": False, "op": "build_command_center", "status": "rejected", "reason": "already_have_expansion"}
        try:
            result = await self.expand_now()
            return {"ok": bool(result), "op": "build_command_center", "status": "accepted" if result else "rejected"}
        except Exception as e:
            return {"ok": False, "op": "build_command_center", "status": "rejected", "reason": str(e)}
    async def _exec_build_bunker(self) -> Dict[str, Any]:
        if self.minerals < 100:
            return {"ok": False, "op": "build_bunker", "status": "rejected", "reason": "cannot_afford_bunker"}
        if not self.structures(UnitTypeId.BARRACKS).ready:
            return {"ok": False, "op": "build_bunker", "status": "rejected", "reason": "requires_ready_barracks"}
        if self.workers.amount == 0:
            return {"ok": False, "op": "build_bunker", "status": "rejected", "reason": "no_workers"}
        target_point = self.enemy_start_locations[0] if self.enemy_start_locations else self.game_info.map_center
        anchor = self.start_location.towards(target_point, 12)
        placement = await self.find_placement(UnitTypeId.BUNKER, near=anchor, placement_step=3)
        if placement is None:
            return {"ok": False, "op": "build_bunker", "status": "rejected", "reason": "no_valid_placement"}
        ok = await self.build(UnitTypeId.BUNKER, near=placement, placement_step=3)
        return {"ok": bool(ok), "op": "build_bunker", "status": "accepted" if ok else "rejected", "placement": [float(placement.x), float(placement.y)]}

    # ═══════════════════════════════════════════════════════════
    # 新增：Refinery / Factory / Hellion
    # ═══════════════════════════════════════════════════════════

    def _find_buildable_refinery_geyser(self):
        """Shared helper: find the nearest free Vespene Geyser near base for Refinery construction."""
        geysers = self.vespene_geyser.closer_than(20, self.start_location)
        if not geysers:
            return None
        return geysers.closest_to(self.start_location)

    async def _exec_build_refinery(self) -> Dict[str, Any]:
        trace = {
            "iteration": self.shared.iteration,
            "minerals": int(self.minerals),
            "vespene": int(self.vespene),
            "workers_amount": int(self.workers.amount),
            "can_afford_refinery": bool(self.can_afford(UnitTypeId.REFINERY)),
            "pending_refinery_before": int(self.already_pending(UnitTypeId.REFINERY)),
            "refinery_total_before": int(self.structures(UnitTypeId.REFINERY).amount),
            "geyser_count_total": int(self.vespene_geyser.amount),
        }
        if self.workers.amount == 0:
            trace.update({"ok": False, "reason": "no_workers"})
            print(f"[EXEC_BUILD_REFINERY] {json.dumps(trace, ensure_ascii=False)}")
            return {"ok": False, "op": "build_refinery", "status": "rejected", "reason": "no_workers", "_trace": trace}
        if not self.can_afford(UnitTypeId.REFINERY):
            trace.update({"ok": False, "reason": "cannot_afford_refinery"})
            print(f"[EXEC_BUILD_REFINERY] {json.dumps(trace, ensure_ascii=False)}")
            return {"ok": False, "op": "build_refinery", "status": "rejected", "reason": "cannot_afford_refinery", "_trace": trace}
        if self.already_pending(UnitTypeId.REFINERY) > 0:
            trace.update({"ok": False, "reason": "refinery_already_pending"})
            print(f"[EXEC_BUILD_REFINERY] {json.dumps(trace, ensure_ascii=False)}")
            return {"ok": False, "op": "build_refinery", "status": "rejected", "reason": "refinery_already_pending", "_trace": trace}
        target_geyser = self._find_buildable_refinery_geyser()
        if target_geyser is None:
            trace.update({"ok": False, "reason": "no_nearby_vespene_geyser", "geyser_candidates": int(self.vespene_geyser.closer_than(20, self.start_location).amount) if self.vespene_geyser else 0})
            print(f"[EXEC_BUILD_REFINERY] {json.dumps(trace, ensure_ascii=False)}")
            return {"ok": False, "op": "build_refinery", "status": "rejected", "reason": "no_nearby_vespene_geyser", "_trace": trace}
        worker = self.workers.closest_to(target_geyser)
        if worker is None:
            trace.update({"ok": False, "reason": "no_worker_reachable"})
            print(f"[EXEC_BUILD_REFINERY] {json.dumps(trace, ensure_ascii=False)}")
            return {"ok": False, "op": "build_refinery", "status": "rejected", "reason": "no_worker_reachable", "_trace": trace}
        worker.build_gas(target_geyser)
        trace.update({
            "ok": True,
            "reason": "build_refinery_command_issued",
            "selected_geyser_tag": int(target_geyser.tag),
            "worker_tag": int(worker.tag),
            "pending_refinery_after": int(self.already_pending(UnitTypeId.REFINERY)),
        })
        print(f"[EXEC_BUILD_REFINERY] {json.dumps(trace, ensure_ascii=False)}")
        return {"ok": True, "op": "build_refinery", "status": "accepted", "worker_tag": int(worker.tag), "_trace": trace}

    async def _exec_build_factory(self) -> Dict[str, Any]:
        trace = {
            "iteration": self.shared.iteration,
            "minerals": int(self.minerals),
            "vespene": int(self.vespene),
            "workers_amount": int(self.workers.amount),
            "can_afford_factory": bool(self.can_afford(UnitTypeId.FACTORY)),
            "pending_factory_before": int(self.already_pending(UnitTypeId.FACTORY)),
            "factory_total_before": int(self.structures(UnitTypeId.FACTORY).amount),
            "barracks_total": int(self.structures(UnitTypeId.BARRACKS).amount),
            "supply_depot_ready": int(self.structures(UnitTypeId.SUPPLYDEPOT).ready.amount),
        }
        if self.workers.amount == 0:
            trace.update({"ok": False, "reason": "no_workers"})
            print(f"[EXEC_BUILD_FACTORY] {json.dumps(trace, ensure_ascii=False)}")
            return {"ok": False, "op": "build_factory", "status": "rejected", "reason": "no_workers", "_trace": trace}
        if not self.can_afford(UnitTypeId.FACTORY):
            trace.update({"ok": False, "reason": "cannot_afford_factory"})
            print(f"[EXEC_BUILD_FACTORY] {json.dumps(trace, ensure_ascii=False)}")
            return {"ok": False, "op": "build_factory", "status": "rejected", "reason": "cannot_afford_factory", "_trace": trace}
        if self.already_pending(UnitTypeId.FACTORY) > 0:
            trace.update({"ok": False, "reason": "factory_already_pending"})
            print(f"[EXEC_BUILD_FACTORY] {json.dumps(trace, ensure_ascii=False)}")
            return {"ok": False, "op": "build_factory", "status": "rejected", "reason": "factory_already_pending", "_trace": trace}
        anchor = self.start_location.towards(self.game_info.map_center, 12)
        placement = await self.find_placement(UnitTypeId.FACTORY, near=anchor, placement_step=4)
        if placement is None:
            trace.update({"ok": False, "reason": "no_valid_placement_found"})
            print(f"[EXEC_BUILD_FACTORY] {json.dumps(trace, ensure_ascii=False)}")
            return {"ok": False, "op": "build_factory", "status": "rejected", "reason": "no_valid_placement_found", "_trace": trace}
        ok = await self.build(UnitTypeId.FACTORY, near=placement, placement_step=4)
        trace.update({
            "ok": bool(ok),
            "reason": "build_factory_command_issued" if ok else "build_command_failed",
            "placement": [float(placement.x), float(placement.y)],
            "pending_factory_after": int(self.already_pending(UnitTypeId.FACTORY)),
        })
        print(f"[EXEC_BUILD_FACTORY] {json.dumps(trace, ensure_ascii=False)}")
        return {
            "ok": bool(ok),
            "op": "build_factory",
            "status": "accepted" if ok else "rejected",
            "placement": [float(placement.x), float(placement.y)],
            "_trace": trace,
        }

    async def _exec_train_hellion(self) -> Dict[str, Any]:
        trace = {
            "iteration": self.shared.iteration,
            "minerals": int(self.minerals),
            "vespene": int(self.vespene),
            "factory_total": int(self.structures(UnitTypeId.FACTORY).amount),
            "idle_factory": int(self.structures(UnitTypeId.FACTORY).ready.idle.amount),
            "can_afford_hellion": bool(self.can_afford(UnitTypeId.HELLION)),
            "supply_left": int(self.supply_left),
            "hellion_count_before": int(self.units(UnitTypeId.HELLION).amount),
        }
        factories = self.structures(UnitTypeId.FACTORY).ready.idle
        if not factories:
            trace.update({"ok": False, "reason": "no_idle_factory"})
            print(f"[EXEC_TRAIN_HELLION] {json.dumps(trace, ensure_ascii=False)}")
            return {"ok": False, "op": "train_hellion", "status": "rejected", "reason": "no_idle_factory", "_trace": trace}
        if not self.can_afford(UnitTypeId.HELLION):
            trace.update({"ok": False, "reason": "cannot_afford_hellion"})
            print(f"[EXEC_TRAIN_HELLION] {json.dumps(trace, ensure_ascii=False)}")
            return {"ok": False, "op": "train_hellion", "status": "rejected", "reason": "cannot_afford_hellion", "_trace": trace}
        if self.supply_left <= 0:
            trace.update({"ok": False, "reason": "no_supply_left"})
            print(f"[EXEC_TRAIN_HELLION] {json.dumps(trace, ensure_ascii=False)}")
            return {"ok": False, "op": "train_hellion", "status": "rejected", "reason": "no_supply_left", "_trace": trace}
        producer = factories.first
        producer.train(UnitTypeId.HELLION)
        trace.update({
            "ok": True,
            "reason": "train_hellion_command_issued",
            "producer_tag": int(producer.tag),
        })
        print(f"[EXEC_TRAIN_HELLION] {json.dumps(trace, ensure_ascii=False)}")
        return {"ok": True, "op": "train_hellion", "status": "accepted", "producer_tag": int(producer.tag), "_trace": trace}

    # ═══════════════════════════════════════════════════════════
    # 新增：二矿 + 地堡
    # ═══════════════════════════════════════════════════════════
    async def _exec_build_command_center(self) -> Dict[str, Any]:
        if self.minerals < 400:
            return {"ok": False, "op": "build_command_center", "status": "rejected", "reason": "cannot_afford_cc_need_400"}
        if self.townhalls.amount >= 2:
            return {"ok": False, "op": "build_command_center", "status": "rejected", "reason": "already_have_expansion"}
        try:
            result = await self.expand_now()
            return {"ok": bool(result), "op": "build_command_center", "status": "accepted" if result else "rejected"}
        except Exception as e:
            return {"ok": False, "op": "build_command_center", "status": "rejected", "reason": str(e)}
    async def _exec_build_bunker(self) -> Dict[str, Any]:
        if self.minerals < 100:
            return {"ok": False, "op": "build_bunker", "status": "rejected", "reason": "cannot_afford_bunker"}
        if not self.structures(UnitTypeId.BARRACKS).ready:
            return {"ok": False, "op": "build_bunker", "status": "rejected", "reason": "requires_ready_barracks"}
        if not self.workers:
            return {"ok": False, "op": "build_bunker", "status": "rejected", "reason": "no_workers"}
        target_point = self.enemy_start_locations[0] if self.enemy_start_locations else self.game_info.map_center
        anchor = self.start_location.towards(target_point, 12)
        placement = await self.find_placement(UnitTypeId.BUNKER, near=anchor, placement_step=3)
        if placement is None:
            return {"ok": False, "op": "build_bunker", "status": "rejected", "reason": "no_valid_placement"}
        ok = await self.build(UnitTypeId.BUNKER, near=placement, placement_step=3)
        return {"ok": bool(ok), "op": "build_bunker", "status": "accepted" if ok else "rejected", "placement": [float(placement.x), float(placement.y)]}
    async def _execute_command(self, cmd: Dict[str, Any]) -> Dict[str, Any]:
        op = cmd["op"]
        if op == "no_op":
            return await self._exec_no_op()
        if op == "train_scv":
            return await self._exec_train_scv()
        if op == "build_supply_depot":
            return await self._exec_build_supply_depot()
        if op == "build_barracks":
            return await self._exec_build_barracks()
        if op == "train_marine":
            return await self._exec_train_marine()
        if op == "defend_with_workers":
            return await self._exec_defend_with_workers()
        if op == "scout_with_scv":
            return await self._exec_scout_with_scv()
        if op == "attack_with_army":
            return await self._exec_attack_with_army()
        if op == "push_through_army_to_enemy_objective":
            return await self._exec_push_through_army_to_enemy_objective()
        if op == "attack_enemy_base_objective":
            return await self._exec_attack_enemy_base_objective()
        if op == "rally_army_forward":
            return await self._exec_rally_army_forward()
        if op == "build_command_center":
            return await self._exec_build_command_center()
        if op == "build_bunker":
            return await self._exec_build_bunker()
        if op == "build_refinery":
            return await self._exec_build_refinery()
        if op == "build_factory":
            return await self._exec_build_factory()
        if op == "train_hellion":
            return await self._exec_train_hellion()
        if op == "build_command_center":
            return await self._exec_build_command_center()
        if op == "build_bunker":
            return await self._exec_build_bunker()
        return {"ok": False, "op": op, "status": "rejected", "reason": "unknown_op"}

    async def _wait_for_command(self, iteration: int) -> Dict[str, Any]:
        while True:
            with self.shared.lock:
                self.shared.waiting_for_command = True
            self._refresh_shared_view(iteration)

            with self.shared.lock:
                if self.shared.reset_requested:
                    raise RuntimeError("reset_requested")
                if self.shared.pending_command is None and not self.shared.cmd_queue.empty():
                    try:
                        self.shared.pending_command = self.shared.cmd_queue.get_nowait()
                    except queue.Empty:
                        self.shared.pending_command = None

                cmd = self.shared.pending_command
                if cmd is not None:
                    self.shared.waiting_for_command = False
                    return cmd

            await asyncio.sleep(0.05)

    async def on_step(self, iteration: int):
        with self.shared.lock:
            release_until = self.shared.release_until_iteration
            reset_requested = self.shared.reset_requested

        if reset_requested:
            await self._leave_current_game_for_reset(iteration)
            return

        # ── 瓦斯采集脊髓反射：每帧分配工人，确保 Refinery 有农民采气 ──
        # 如果建了气矿但不分配农民，瓦斯永远是 0，Factory 科技树永久卡死。
        # burnysc2 的 on_step 默认不调用 distribute_workers，必须显式调用。
        await self.distribute_workers()

        # ── 快慢系统解耦：微操脊髓反射 + 全局常驻后台造兵 ──
        # 1) 微操脊髓：当 locked_skill == "attack_push" 时，每帧运行微操
        #    大脑（LLM/Controller）仍按 ~1Hz 节奏决策，脊髓每帧响应。
        # 2) 全局常驻造兵：无论何种状态，每帧自动从空闲产能建筑训兵
        #    安全锁：矿物 > 150 才训 Marine（保护开二矿/造建筑资金）
        #           矿物 > 50  才训 SCV
        last_macro_result = self.shared.last_apply_result
        attack_push_active = (
            isinstance(last_macro_result, dict)
            and last_macro_result.get("op") in {
                "attack_with_army", "push_through_army_to_enemy_objective",
                "attack_enemy_base_objective",
            }
            and last_macro_result.get("status") == "accepted"
        )
        # ── 地堡自动驻防：每帧检查地堡并塞入空闲机枪兵 ──────
        # Medium/Hard 难度下早期虫潮在 3 分钟就到门口，
        # 地堡必须塞满 4 个机枪兵才能有效输出火力。
        # 绝不能让地堡空着——空的地堡仅 400 HP，没有输出。
        bunkers = self.structures(UnitTypeId.BUNKER).ready
        if bunkers:
            for bunker in bunkers:
                if bunker.cargo_used < bunker.cargo_max:
                    idle_marines = self.units(UnitTypeId.MARINE).idle
                    if idle_marines:
                        candidate = idle_marines.closest_to(bunker)
                        if candidate and candidate.distance_to(bunker) < 15:
                            candidate.smart(bunker)

        # ── 微操脊髓（仅攻击状态） ─────────────────────────────
        if attack_push_active and self.enemy_units:
            COMBAT_TYPES = {UnitTypeId.MARINE, UnitTypeId.HELLION, UnitTypeId.MARAUDER}
            army = self.units.of_type(COMBAT_TYPES)
            if army:
                target = self._enemy_objective_point()
                self._offensive_micro(army, self.enemy_units, self.enemy_structures, target_position=target)

        # ── 全局常驻后台造兵（每帧，无状态限制） ─────────────
        # 将造兵从攻击锁中解放：非攻击期也需要持续暴兵，避免 77% NO_OP
        # 安全锁：保留足够矿物用于建筑（二矿/Bunker）
        if self.minerals > 150 and self.supply_left > 0:
            barracks = self.structures(UnitTypeId.BARRACKS).ready.idle
            if barracks:
                for rax in barracks:
                    if self.supply_left <= 0 or self.minerals < 50:
                        break
                    rax.train(UnitTypeId.MARINE)
        if self.minerals > 50 and self.supply_left > 0 and self.workers.amount < 80:
            ccs = self.townhalls.ready.idle
            if ccs:
                for cc in ccs:
                    if self.supply_left <= 0 or self.minerals < 50:
                        break
                    cc.train(UnitTypeId.SCV)

        if release_until is not None and iteration < release_until:
            self._refresh_shared_view(iteration)
            return

        if release_until is not None and iteration >= release_until:
            with self.shared.lock:
                self.shared.release_until_iteration = None
                self.shared.last_executor_note = (
                    f"Macro step completed at iter={iteration}; waiting for next external command"
                )
            self.shared.add_event(f"macro_step_completed release_iter={iteration}")

        try:
            cmd = await self._wait_for_command(iteration)
        except RuntimeError as exc:
            if str(exc) == "reset_requested":
                await self._leave_current_game_for_reset(iteration)
                return
            raise
        result = await self._execute_command(cmd)

        with self.shared.lock:
            self.shared.last_apply_result = result
            self.shared.last_executor_note = f"Executed op={cmd['op']} status={result.get('status')}"
            self.shared.pending_command = None
            self.shared.waiting_for_command = False
            self.shared.release_until_iteration = int(iteration) + int(self.macro_step_iters)
        self.shared.add_event(f"command_executed op={cmd['op']} status={result.get('status')}")
        self._refresh_shared_view(iteration)

    async def on_end(self, game_result: Result):
        with self.shared.lock:
            self.shared.ended = True
            self.shared.result = str(game_result)
            self.shared.waiting_for_command = False
            self.shared.release_until_iteration = None
            self.shared.episode_active = False
            self.shared.env_score_summary = self._score_summary_rows()
            self.shared.env_score_flat = self._score_flat()
            self.shared.last_executor_note = f"Game ended with result={game_result}"
            self.shared.resource_snapshot = self._resource_snapshot()
            self.shared.derived_signals = self._derived_signals(self.shared.resource_snapshot)
            self.shared.obs_text = self._build_obs_text()
        self.shared.add_event(f"game_ended result={game_result}")


def make_app(shared: SharedState) -> FastAPI:
    app = FastAPI(title="BurnySC2 Agent Adapter")

    @app.get("/obs", response_class=PlainTextResponse)
    def get_obs() -> str:
        with shared.lock:
            return shared.obs_text

    @app.get("/legal_actions")
    def get_legal_actions() -> List[str]:
        with shared.lock:
            return list(shared.legal_actions)

    @app.get("/status")
    def get_status() -> Dict[str, Any]:
        return shared.snapshot()

    @app.post("/apply")
    def apply_action(payload: Dict[str, Any]) -> Dict[str, Any]:
        try:
            cmd = normalize_action(payload)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

        with shared.lock:
            if shared.ended:
                raise HTTPException(status_code=409, detail="game_already_ended")
            shared.command_counter += 1
            cmd["command_id"] = shared.command_counter
            shared.last_apply_request = cmd
            shared.cmd_queue.put(cmd)
            pending_q = shared.cmd_queue.qsize()
            shared.add_event(f"command_queued id={cmd['command_id']} op={cmd['op']}")

        return {"ok": True, "queued": True, "command": cmd, "pending_queue": pending_q}

    @app.post("/reset")
    def reset_game() -> Dict[str, Any]:
        with shared.lock:
            shared.reset_requested = True
            shared.clear_pending_commands()
            shared.last_apply_request = None
            shared.last_apply_result = None
            current_episode = shared.episode_id
            episode_active = shared.episode_active and not shared.ended
            if episode_active:
                shared.last_executor_note = "Reset requested; ending current episode and starting a new one"
                message = "Reset requested; current episode will end and a new one will start shortly."
            else:
                shared.last_executor_note = "Reset requested; starting a new episode"
                message = "Reset requested; a new episode will start shortly."
            shared.add_event(f"reset_requested episode={current_episode}")

        return {
            "ok": True,
            "message": message,
            "reset_requested": True,
            "new_episode_started": False,
            "episode_id": current_episode,
        }


    return app


def run_game_episode(
    shared: SharedState,
    map_name: str,
    bot_race: str,
    enemy_race: str,
    enemy_difficulty: str,
    macro_step_iters: int,
) -> None:
    bot = AgentBridgeBot(shared, macro_step_iters=macro_step_iters)
    result = run_game(
        maps.get(map_name),
        [
            Bot(RACE_MAP[bot_race], bot),
            Computer(RACE_MAP[enemy_race], DIFFICULTY_MAP[enemy_difficulty]),
        ],
        realtime=False,
    )
    with shared.lock:
        shared.ended = True
        if shared.result is None:
            shared.result = str(result)
        shared.waiting_for_command = False
        shared.release_until_iteration = None
        shared.episode_active = False
        if shared.reset_requested:
            shared.last_executor_note = f"Episode {shared.episode_id} ended after reset request"
        else:
            shared.last_executor_note = f"run_game returned result={result}; waiting for /reset"


def run_game_loop(
    shared: SharedState,
    map_name: str,
    bot_race: str,
    enemy_race: str,
    enemy_difficulty: str,
    macro_step_iters: int,
) -> None:
    episode_id = 0
    auto_start = True

    while True:
        if not auto_start:
            while True:
                with shared.lock:
                    if shared.reset_requested:
                        break
                time.sleep(0.1)

        episode_id += 1
        shared.prepare_for_new_episode(episode_id)
        shared.add_event(f"episode_preparing episode={episode_id}")
        run_game_episode(
            shared=shared,
            map_name=map_name,
            bot_race=bot_race,
            enemy_race=enemy_race,
            enemy_difficulty=enemy_difficulty,
            macro_step_iters=macro_step_iters,
        )
        with shared.lock:
            should_restart = shared.reset_requested
        if should_restart:
            shared.add_event(f"episode_restart_pending next_episode={episode_id + 1}")
            auto_start = True
            time.sleep(0.2)
        else:
            auto_start = False


def run_api_server(app: FastAPI, host: str, port: int) -> None:
    config = uvicorn.Config(app=app, host=host, port=port, log_level="info")
    server = uvicorn.Server(config)
    server.install_signal_handlers = lambda: None
    asyncio.run(server.serve())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", type=str, default="0.0.0.0")
    parser.add_argument("--port", type=int, default=9000)
    parser.add_argument("--map", type=str, default="AbyssalReefLE")
    parser.add_argument("--bot-race", type=str, default="terran", choices=sorted(RACE_MAP.keys()))
    parser.add_argument("--enemy-race", type=str, default="zerg", choices=sorted(RACE_MAP.keys()))
    parser.add_argument("--enemy-difficulty", type=str, default="easy", choices=sorted(DIFFICULTY_MAP.keys()))
    parser.add_argument("--macro-step-iters", type=int, default=22)
    args = parser.parse_args()

    shared = SharedState()
    app = make_app(shared)

    api_thread = threading.Thread(
        target=run_api_server,
        args=(app, args.host, args.port),
        daemon=True,
    )
    api_thread.start()
    time.sleep(1.0)

    run_game_loop(
        shared=shared,
        map_name=args.map,
        bot_race=args.bot_race,
        enemy_race=args.enemy_race,
        enemy_difficulty=args.enemy_difficulty,
        macro_step_iters=args.macro_step_iters,
    )


if __name__ == "__main__":
    main()
