#!/usr/bin/env python3
"""
pysc2 Adapter — DeepMind SC2 environment with raw-units micro control.

Replaces burnysc2's BotAI with pysc2's raw_units API for per-unit stutter-step.
Provides the same HTTP interface so the existing evaluation scripts work unchanged.

Usage:
    source .venv_pysc2/bin/activate
    python3 serve_pysc2_adapter.py --map Simple64 --enemy-race zerg --enemy-difficulty very_easy --port 9100
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse
import numpy as np

from pysc2.env import sc2_env
from pysc2.lib import actions as pysc2_actions
from pysc2.lib import features, units as pysc2_units

# Inject existing decision layers (they are framework-agnostic)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sc2_micro_inline  # self-contained micro engine
    "terran": sc2_env.Race.terran,
    "zerg": sc2_env.Race.zerg,
    "protoss": sc2_env.Race.protoss,
    "random": sc2_env.Race.random,
}

# Unit type IDs (from pysc2)
TERRAN_UNITS = {
    "SCV": pysc2_units.Terran.SCV,
    "Marine": pysc2_units.Terran.Marine,
    "Marauder": pysc2_units.Terran.Marauder,
    "Hellion": pysc2_units.Terran.Hellion,
    "Hellbat": pysc2_units.Terran.Hellbat,
    "SiegeTank": pysc2_units.Terran.SiegeTank,
    "Medivac": pysc2_units.Terran.Medivac,
}
ZERG_UNITS = {
    "Zergling": pysc2_units.Zerg.Zergling,
    "Queen": pysc2_units.Zerg.Queen,
    "Roach": pysc2_units.Zerg.Roach,
    "Hydralisk": pysc2_units.Zerg.Hydralisk,
    "Hatchery": pysc2_units.Zerg.Hatchery,
    "SpineCrawler": pysc2_units.Zerg.SpineCrawler,
}


@dataclass
class SharedState:
    """Thread-safe shared state between API server and game loop."""
    lock: threading.RLock = field(default_factory=threading.RLock)
    cmd_queue: queue.Queue = field(default_factory=queue.Queue)
    started: bool = False
    ended: bool = False
    result: Optional[str] = None
    game_time: str = "0:00"
    game_loop: int = 0
    obs_text: str = "[Info]\nGame not started yet."
    legal_actions: List[str] = []
    resource_snapshot: Dict[str, int] = field(default_factory=lambda: {
        "minerals": 0, "vespene": 0, "supply_used": 0, "supply_cap": 0,
        "supply_left": 0, "workers": 0, "army_supply": 0,
        "townhalls": 0, "idle_townhalls": 0, "marine_count": 0,
        "barracks_total": 0, "idle_barracks": 0,
    })
    derived_signals: Dict[str, Any] = field(default_factory=dict)
    last_apply_result: Optional[Dict[str, Any]] = None
    last_executor_note: str = ""
    waiting_for_command: bool = True
    env_score_flat: Dict[str, Any] = field(default_factory=dict)
    episode_id: int = 0
    reset_requested: bool = False
    episode_active: bool = False
    command_counter: int = 0
    pending_queue: int = 0
    last_apply_request: Optional[Dict[str, Any]] = None
    env_score_summary: List[Any] = field(default_factory=list)
    recent_events: List[str] = field(default_factory=list)

    def snapshot(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "episode_id": self.episode_id,
                "episode_active": self.episode_active,
                "started": self.started,
                "ended": self.ended,
                "result": self.result,
                "game_time": self.game_time,
                "pending_queue": self.pending_queue,
                "waiting_for_command": self.waiting_for_command,
                "last_apply_request": self.last_apply_request,
                "last_apply_result": self.last_apply_result,
                "last_executor_note": self.last_executor_note,
                "env_score_summary": self.env_score_summary,
                "env_score_flat": self.env_score_flat,
                "resource_snapshot": dict(self.resource_snapshot),
                "derived_signals": dict(self.derived_signals),
                "recent_events": list(self.recent_events),
                "legal_actions": list(self.legal_actions),
            }


# ── Observation Builder ───────────────────────────────────────
def _build_obs_text(obs: Any, shared: SharedState) -> str:
    """Convert pysc2 raw observation to burnysc2-compatible text format."""
    try:
        # Extract raw player data
        player = obs.observation.player
        minerals = int(player.minerals)
        vespene = int(player.vespene)
        supply_used = int(player.food_used)
        supply_cap = int(player.food_cap)
        supply_left = max(0, supply_cap - supply_used)

        # Count units
        raw_units = obs.observation.raw_units
        marine_count = 0
        hellion_count = 0
        worker_count = 0
        command_centers = 0
        idle_cc = 0
        barracks_count = 0
        idle_barracks = 0
        factory_count = 0
        idle_factory = 0
        supply_depots = 0
        refinery_count = 0

        # Enemy units
        enemy_units_visible = 0
        enemy_structures_visible = 0
        enemy_army_visible = 0
        marines_in_transit = 0  # Simplified

        for unit in raw_units:
            if unit.alliance == features.PlayerRelative.SELF:
                uid = unit.unit_type
                if uid == pysc2_units.Terran.Marine.value:
                    marine_count += 1
                    # Check if in transit (away from start)
                    if obs.observation.player.camera and obs.observation.player.camera:
                        cam = obs.observation.player.camera
                        if hasattr(cam, 'x'):
                            marines_in_transit += 1
                elif uid == pysc2_units.Terran.Hellion.value:
                    hellion_count += 1
                elif uid in (pysc2_units.Terran.SCV.value,):
                    worker_count += 1
                elif uid in (pysc2_units.Terran.CommandCenter.value,
                            pysc2_units.Terran.OrbitalCommand.value,
                            pysc2_units.Terran.PlanetaryFortress.value):
                    command_centers += 1
                    if unit.order_length == 0 or (hasattr(unit, 'order_id_0') and unit.order_id_0 == 0):
                        idle_cc += 1
                elif uid == pysc2_units.Terran.Barracks.value:
                    barracks_count += 1
                    if unit.build_progress < 1.0:
                        continue
                    if unit.order_length == 0 or (hasattr(unit, 'order_id_0') and unit.order_id_0 == 0):
                        idle_barracks += 1
                elif uid == pysc2_units.Terran.Factory.value:
                    factory_count += 1
                    if unit.build_progress < 1.0:
                        continue
                    if unit.order_length == 0 or (hasattr(unit, 'order_id_0') and unit.order_id_0 == 0):
                        idle_factory += 1
                elif uid == pysc2_units.Terran.SupplyDepot.value:
                    supply_depots += 1
                elif uid == pysc2_units.Terran.Refinery.value:
                    refinery_count += 1
            elif unit.alliance == features.PlayerRelative.ENEMY:
                if unit.unit_type in (pysc2_units.Zerg.Zergling.value, pysc2_units.Zerg.Queen.value,
                                      pysc2_units.Zerg.Roach.value, pysc2_units.Zerg.Hydralisk.value,
                                      pysc2_units.Zerg.Baneling.value, pysc2_units.Zerg.Mutalisk.value):
                    enemy_army_visible += 1
                    enemy_units_visible += 1
                elif unit.unit_type in (pysc2_units.Zerg.Hatchery.value, pysc2_units.Zerg.Lair.value,
                                        pysc2_units.Zerg.Hive.value, pysc2_units.Zerg.SpawningPool.value,
                                        pysc2_units.Zerg.SpineCrawler.value, pysc2_units.Zerg.SporeCrawler.value,
                                        pysc2_units.Zerg.RoachWarren.value, pysc2_units.Zerg.Extractor.value):
                    enemy_structures_visible += 1
                else:
                    enemy_units_visible += 1

        army_supply = min(marine_count * 2 + hellion_count * 2, supply_used - worker_count)

        # Build burnysc2-compatible observation text
        lines = []
        lines.append("[Info]")
        lines.append("Race: Terran")
        lines.append(f"Time: {shared.game_time}")
        lines.append("")

        lines.append("[Resources]")
        lines.append(f"Minerals: {minerals}")
        lines.append(f"Vespene: {vespene}")
        lines.append(f"Supply: {supply_used}/{supply_cap}")
        lines.append(f"SupplyUsed: {supply_used}")
        lines.append(f"SupplyCap: {supply_cap}")
        lines.append(f"SupplyLeft: {supply_left}")
        lines.append(f"ArmySupply: {army_supply}")
        lines.append(f"Workers: {worker_count}")
        lines.append(f"Townhalls: {command_centers}")
        lines.append(f"IdleTownhalls: {idle_cc}")
        lines.append(f"MarineCount: {marine_count}")
        lines.append("")

        lines.append("[My Structures]")
        lines.append(f"CommandCenters: {command_centers}")
        lines.append(f"SupplyDepots: {supply_depots}")
        lines.append(f"Barracks: {barracks_count}")
        lines.append(f"IdleBarracks: {idle_barracks}")
        lines.append(f"TargetBarracks: {max(1, command_centers * 3)}")
        lines.append("")

        lines.append("[Derived Signals]")
        lines.append(f"SupplyBlockRisk: {'high' if supply_left <= 2 else 'medium' if supply_left <= 4 else 'low'}")
        lines.append(f"UnderAttackNow: False")
        lines.append(f"EnemyNearBase: False")
        lines.append(f"EnemyArmyVisible: {enemy_army_visible}")
        lines.append(f"EnemyVisibleTotal: {enemy_units_visible + enemy_structures_visible}")
        lines.append(f"ArmyReadyToAttack: {marine_count >= 4}")
        lines.append(f"ArmyReadyToRally: {marine_count >= 2}")
        lines.append(f"hellion_count: {hellion_count}")
        lines.append(f"factory_total: {factory_count}")
        lines.append("")

        lines.append("[Recent Executor State]")
        lines.append(f"GameLoop: {shared.game_loop}")
        lines.append(f"WaitingForCommand: {shared.waiting_for_command}")

        return "\n".join(lines)
    except Exception as e:
        return f"[Info]\nRace: Terran\nTime: 0:00\nError: {e}"


# ── Action Enumerator ────────────────────────────────────────
def _enumerate_legal_actions(obs_text: str, marine_count: int, hellion_count: int,
                             minerals: int, vespene: int, supply_left: int) -> List[str]:
    """Build legal_actions list in burnysc2-compatible format."""
    actions = ["Do nothing for one macro step"]

    # SCV training
    if supply_left > 0 and minerals >= 50:
        actions.append("Train 1 SCV at an idle Command Center")

    # Supply Depot
    if supply_left <= 2 and minerals >= 100:
        actions.append("Build 1 Supply Depot near the main base")

    # Barracks
    if minerals >= 150:
        actions.append("Build 1 Barracks near the main base")

    # Marine
    if supply_left > 0 and minerals >= 50:
        actions.append("Train 1 Marine at an idle Barracks")

    # Refinery
    if minerals >= 75:
        actions.append("Build 1 Refinery on a nearby Vespene Geyser")

    # Factory
    if minerals >= 150 and vespene >= 100:
        actions.append("Build 1 Factory near the main base")

    # Hellion
    if supply_left > 0 and minerals >= 100:
        actions.append("Train 1 Hellion at an idle Factory")

    # Attack actions
    if marine_count >= 2:
        actions.append("Rally the standing army toward a forward staging point")
    if marine_count >= 4 or hellion_count >= 1:
        actions.append("Attack the enemy start location with the standing army")
        actions.append("Push through to the enemy start location with the standing army")
        actions.append("Attack visible enemy structures at the enemy base objective with the standing army")

    # Scout
    actions.append("Send 1 SCV to scout the enemy start location")

    # Defend
    actions.append("Pull 4 SCVs to defend the main base")

    return actions


# ── Action Parser ─────────────────────────────────────────────
def _parse_action(action_text: str, action_type: str) -> Optional[str]:
    """Parse burnysc2 action text to canonical op name."""
    low = (action_text or "").lower()
    if action_type == "NO_OP" or "do nothing" in low:
        return "no_op"
    if "scv" in low and "train" in low:
        return "train_scv"
    if "marine" in low and "train" in low:
        return "train_marine"
    if "hellion" in low and "train" in low:
        return "train_hellion"
    if "supply depot" in low:
        return "build_supply_depot"
    if "barracks" in low:
        return "build_barracks"
    if "refinery" in low or "vespene" in low:
        return "build_refinery"
    if "factory" in low:
        return "build_factory"
    if "scout" in low or "scv" in low and "send" in low:
        return "scout_with_scv"
    if "defend" in low or "pull" in low:
        return "defend_with_workers"
    if "rally" in low:
        return "rally_army_forward"
    if "push through" in low:
        return "push_through_army_to_enemy_objective"
    if "enemy base objective" in low or "visible enemy structures" in low:
        return "attack_enemy_base_objective"
    if "attack" in low and "enemy" in low:
        return "attack_with_army"
    return None


# ── pysc2 Action Execution ──────────────────────────────────
def _execute_action(obs: Any, op: str, shared: SharedState) -> Dict[str, Any]:
    """Execute a single action via pysc2 raw_units API."""
    raw_units_list = list(obs.observation.raw_units)
    player_units = [u for u in raw_units_list if u.alliance == features.PlayerRelative.SELF]
    enemy_units = [u for u in raw_units_list if u.alliance == features.PlayerRelative.ENEMY]
    enemy_structures = [u for u in enemy_units if _is_structure_pysc2(u)]

    minerals = obs.observation.player.minerals
    vespene = obs.observation.player.vespene
    supply_left = max(0, obs.observation.player.food_cap - obs.observation.player.food_used)

    def _find_idle(type_id):
        return next((u for u in player_units if u.unit_type == type_id and u.order_length == 0), None)

    if op == "no_op":
        return {"ok": True, "op": "no_op", "status": "accepted"}

    if op == "train_scv":
        cc = _find_idle(pysc2_units.Terran.CommandCenter.value)
        if not cc:
            cc = _find_idle(pysc2_units.Terran.OrbitalCommand.value)
        if not cc:
            return {"ok": False, "op": "train_scv", "reason": "no_idle_cc"}
        if minerals < 50 or supply_left < 1:
            return {"ok": False, "op": "train_scv", "reason": "cannot_afford"}
        # pysc2 raw action: Train_SCV_quick
        act = pysc2_actions.RAW_FUNCTIONS.Train_SCV_quick("now")
        obs = obs.raw_step(act)  # type: ignore
        return {"ok": True, "op": "train_scv", "status": "accepted"}

    if op == "train_marine":
        rax = _find_idle(pysc2_units.Terran.Barracks.value)
        if not rax:
            return {"ok": False, "op": "train_marine", "reason": "no_idle_barracks"}
        if minerals < 50 or supply_left < 1:
            return {"ok": False, "op": "train_marine", "reason": "cannot_afford"}
        act = pysc2_actions.RAW_FUNCTIONS.Train_Marine_quick("now")
        obs = obs.raw_step(act)
        return {"ok": True, "op": "train_marine", "status": "accepted"}

    if op == "train_hellion":
        fac = _find_idle(pysc2_units.Terran.Factory.value)
        if not fac:
            return {"ok": False, "op": "train_hellion", "reason": "no_idle_factory"}
        if minerals < 100 or supply_left < 1:
            return {"ok": False, "op": "train_hellion", "reason": "cannot_afford"}
        act = pysc2_actions.RAW_FUNCTIONS.Train_Hellion_quick("now")
        obs = obs.raw_step(act)
        return {"ok": True, "op": "train_hellion", "status": "accepted"}

    if op == "build_supply_depot":
        if minerals < 100:
            return {"ok": False, "op": "build_supply_depot", "reason": "cannot_afford"}
        scv = next((u for u in player_units if u.unit_type == pysc2_units.Terran.SCV.value), None)
        if not scv:
            return {"ok": False, "op": "build_supply_depot", "reason": "no_scv"}
        act = pysc2_actions.RAW_FUNCTIONS.Build_SupplyDepot_screen("now", (32, 32))
        obs = obs.raw_step(act)
        return {"ok": True, "op": "build_supply_depot", "status": "accepted"}

    if op == "build_barracks":
        if minerals < 150:
            return {"ok": False, "op": "build_barracks", "reason": "cannot_afford"}
        scv = next((u for u in player_units if u.unit_type == pysc2_units.Terran.SCV.value), None)
        if not scv:
            return {"ok": False, "op": "build_barracks", "reason": "no_scv"}
        act = pysc2_actions.RAW_FUNCTIONS.Build_Barracks_screen("now", (35, 35))
        obs = obs.raw_step(act)
        return {"ok": True, "op": "build_barracks", "status": "accepted"}

    if op == "build_refinery":
        if minerals < 75:
            return {"ok": False, "op": "build_refinery", "reason": "cannot_afford"}
        scv = next((u for u in player_units if u.unit_type == pysc2_units.Terran.SCV.value), None)
        if not scv:
            return {"ok": False, "op": "build_refinery", "reason": "no_scv"}
        act = pysc2_actions.RAW_FUNCTIONS.Build_Refinery_screen("now", (28, 28))
        obs = obs.raw_step(act)
        return {"ok": True, "op": "build_refinery", "status": "accepted"}

    if op == "build_factory":
        if minerals < 150 or vespene < 100:
            return {"ok": False, "op": "build_factory", "reason": "cannot_afford"}
        scv = next((u for u in player_units if u.unit_type == pysc2_units.Terran.SCV.value), None)
        if not scv:
            return {"ok": False, "op": "build_factory", "reason": "no_scv"}
        act = pysc2_actions.RAW_FUNCTIONS.Build_Factory_screen("now", (38, 38))
        obs = obs.raw_step(act)
        return {"ok": True, "op": "build_factory", "status": "accepted"}

    if op in ("attack_with_army", "attack_enemy_base_objective", "push_through_army_to_enemy_objective", "rally_army_forward"):
            obs = sc2_micro_inline.execute(obs, army_units_pysc2, enemy_units, enemy_structures)
            return {"ok": True, "op": op, "status": "accepted", "attack_mode": "micro_kite", "army_count": len(army_units_pysc2), "enemy_count": len(enemy_units)}
                    "army_count": len(army_units_pysc2), "enemy_count": len(enemy_units)}
        else:
            # A-move to enemy start location
            act = pysc2_actions.RAW_FUNCTIONS.Attack_pt("now", (1, 1))
            obs = obs.raw_step(act)
            return {"ok": True, "op": op, "status": "accepted", "attack_mode": "a_move"}

    return {"ok": False, "op": op, "status": "rejected", "reason": "unknown_or_unsupported"}


def _is_structure_pysc2(unit) -> bool:
    return unit.unit_type >= 130  # Zerg buildings


# ── Game Loop ─────────────────────────────────────────────────
def run_game(shared: SharedState, map_name: str, enemy_race_str: str, enemy_difficulty_str: str, max_steps: int = 800) -> None:
    """Main pysc2 game loop."""
    difficulty = DIFFICULTY_MAP.get({"very_easy": 1, "easy": 2, "medium": 3, "hard": 4}.get(enemy_difficulty_str, 1), sc2_env.Difficulty.very_easy)
    enemy_race = RACE_MAP.get(enemy_race_str, sc2_env.Race.zerg)

    with sc2_env.SC2Env(
        map_name=map_name,
        players=[sc2_env.Agent(sc2_env.Race.terran), sc2_env.Bot(enemy_race, difficulty)],
        agent_interface_format=sc2_env.AgentInterfaceFormat(
            feature_dimensions=sc2_env.Dimensions(screen=84, minimap=64),
            use_raw_units=True,
            use_unit_counts=True,
        ),
        step_mul=8,
        game_steps_per_episode=0,
        visualize=False,
        save_replay_episodes=0,
        replay_dir=None,
    ) as env:
        shared.started = True
        shared.ended = False
        shared.episode_active = True
        timesteps = 0

        for episode in range(1):
            obs = env.reset()[0]
            shared.game_loop = 0
            done = False

            while not done and timesteps < max_steps:
                timesteps += 1
                shared.game_loop = obs.observation.game_loop[0] if hasattr(obs.observation, 'game_loop') else timesteps * 8

                # ── Build observation text ─────────────────────
                obs_text = _build_obs_text(obs, shared)
                with shared.lock:
                    shared.obs_text = obs_text

                # ── Check for pending command ──────────────────
                with shared.lock:
                    if not shared.cmd_queue.empty():
                        try:
                            cmd = shared.cmd_queue.get_nowait()
                            shared.waiting_for_command = False
                        except queue.Empty:
                            cmd = None
                            shared.waiting_for_command = True
                    else:
                        cmd = None
                        shared.waiting_for_command = True

                if cmd:
                    # Execute action
                    result = _execute_action(obs, cmd["op"], shared)
                    with shared.lock:
                        shared.last_apply_result = result
                        shared.last_executor_note = f"Executed op={cmd['op']} status={result.get('status')}"

                    # Step environment
                    obs = env.step([])[0]
                    timesteps += 1

                    # Update state
                    with shared.lock:
                        shared.obs_text = _build_obs_text(obs, shared)
                        minerals = int(obs.observation.player.minerals)
                        vespene = int(obs.observation.player.vespene)
                        supply_used = int(obs.observation.player.food_used)
                        supply_cap = int(obs.observation.player.food_cap)
                        marine_count = sum(1 for u in obs.observation.raw_units
                                          if u.alliance == 1 and u.unit_type == pysc2_units.Terran.Marine.value)
                        hellion_count = sum(1 for u in obs.observation.raw_units
                                           if u.alliance == 1 and u.unit_type == pysc2_units.Terran.Hellion.value)
                        shared.resource_snapshot = {
                            "minerals": minerals, "vespene": vespene,
                            "supply_used": supply_used, "supply_cap": supply_cap,
                            "supply_left": max(0, supply_cap - supply_used),
                            "marine_count": marine_count,
                            "workers": sum(1 for u in obs.observation.raw_units if u.alliance == 1 and u.unit_type in (45,)),
                        }
                        shared.derived_signals = {
                            "hellion_count": hellion_count,
                            "factory_total": sum(1 for u in obs.observation.raw_units if u.alliance == 1 and u.unit_type == pysc2_units.Terran.Factory.value),
                            "current_game_loop": shared.game_loop,
                        }
                        shared.legal_actions = _enumerate_legal_actions(
                            shared.obs_text, marine_count, hellion_count, minerals, vespene,
                            max(0, supply_cap - supply_used),
                        )
                        shared.waiting_for_command = True
                else:
                    # No command — wait by stepping environment
                    obs = env.step([])[0]

                # Check for game end
                if obs.last():
                    done = True
                    shared.ended = True
                    shared.result = "Victory" if obs.reward > 0 else "Defeat"

            if done:
                break

        shared.ended = True
        shared.episode_active = False


# ── FastAPI Server ────────────────────────────────────────────
def make_app(shared: SharedState) -> FastAPI:
    app = FastAPI(title="pysc2 SC2 Agent Adapter")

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
        action = payload.get("action", payload)
        if not isinstance(action, dict):
            raise HTTPException(status_code=400, detail="action must be dict")

        action_text = str(action.get("action_text", ""))
        action_type = str(action.get("action_type", "NO_OP"))
        op = _parse_action(action_text, action_type)

        if op is None:
            raise HTTPException(status_code=400, detail=f"unsupported action: {action_text}")

        with shared.lock:
            if shared.ended:
                raise HTTPException(status_code=409, detail="game_ended")
            shared.command_counter += 1
            cmd = {"op": op, "action_text": action_text, "command_id": shared.command_counter}
            shared.last_apply_request = cmd
            shared.cmd_queue.put(cmd)
            shared.pending_queue = shared.cmd_queue.qsize()

        return {"ok": True, "queued": True, "command": cmd, "pending_queue": shared.pending_queue}

    @app.post("/reset")
    def reset_game() -> Dict[str, Any]:
        with shared.lock:
            shared.reset_requested = True
            while not shared.cmd_queue.empty():
                try:
                    shared.cmd_queue.get_nowait()
                except queue.Empty:
                    break
        return {"ok": True, "message": "Reset requested"}

    return app


# ── Main ──────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=9100)
    parser.add_argument("--map", default="Simple64")
    parser.add_argument("--enemy-race", default="zerg")
    parser.add_argument("--enemy-difficulty", default="very_easy")
    parser.add_argument("--max-steps", type=int, default=800)
    args = parser.parse_args()

    shared = SharedState()
    app = make_app(shared)

    # Start API server in background thread
    def run_api():
        config = uvicorn.Config(app, host=args.host, port=args.port, log_level="info")
        server = uvicorn.Server(config)
        server.install_signal_handlers = lambda: None
        import asyncio
        asyncio.run(server.serve())

    api_thread = threading.Thread(target=run_api, daemon=True)
    api_thread.start()
    time.sleep(1.0)
    print(f"pysc2 adapter running on port {args.port}")

    # Run game
    run_game(shared, args.map, args.enemy_race, args.enemy_difficulty, args.max_steps)
    print("Game ended")


if __name__ == "__main__":
    main()