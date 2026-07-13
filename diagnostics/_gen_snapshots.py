#!/usr/bin/env python3
"""
Helper script – generates sample_snapshots.jsonl from structured Python dicts.
Run once:  python3 diagnostics/_gen_snapshots.py
Output:    diagnostics/sample_snapshots.jsonl
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Observation text builders
# ---------------------------------------------------------------------------

def _runtime_obs(
    time: str,
    minerals: int,
    vespene: int,
    supply_used: int,
    supply_cap: int,
    supply_left: int,
    army_supply: int,
    workers: int,
    townhalls: int,
    idle_townhalls: int,
    marine_count: int,
    depots_total: int,
    depots_pending: int,
    barracks_total: int,
    barracks_pending: int,
    idle_barracks: int,
    target_barracks: int,
    scvs_pending: int,
    marines_pending: int,
    can_afford_scv: bool,
    can_afford_supply: bool,
    can_afford_barracks: bool,
    can_afford_marine: bool,
    enemy_units_visible: int,
    enemy_structures_visible: int,
    supply_block_risk: str,
    worker_production_idle: bool,
    under_attack_now: bool,
    enemy_near_base: bool,
    enemy_army_visible: int,
    defense_urgency: str,
    mineral_float_high: bool,
    gas_float_high: bool,
    need_more_barracks: bool,
    army_near_enemy_base_count: int,
    army_reached_enemy_base: bool,
    structure_pressure_active: bool,
    army_ready_to_rally: bool,
    army_ready_to_attack: bool,
    marines_in_transit: int,
    enemy_contact_in_transit: bool,
    recent_events: list[str],
    executor_note: str = "None",
) -> str:
    enemy_visible_total = enemy_units_visible + enemy_structures_visible
    lines: list[str] = []
    lines += [
        "[Info]", f"Race: Terran", f"Time: {time}", "",
        "[Resources]",
        f"Minerals: {minerals}",
        f"Vespene: {vespene}",
        f"Supply: {supply_used}/{supply_cap}",
        f"SupplyUsed: {supply_used}",
        f"SupplyCap: {supply_cap}",
        f"SupplyLeft: {supply_left}",
        f"ArmySupply: {army_supply}",
        f"Workers: {workers}",
        f"Townhalls: {townhalls}",
        f"IdleTownhalls: {idle_townhalls}",
        f"MarineCount: {marine_count}",
        "",
        "[My Structures]",
        f"CommandCenters: {townhalls}",
        f"SupplyDepots: {depots_total}",
        f"SupplyDepotsPending: {depots_pending}",
        f"Barracks: {barracks_total}",
        f"BarracksPending: {barracks_pending}",
        f"IdleBarracks: {idle_barracks}",
        f"TargetBarracks: {target_barracks}",
        "",
        "[Production]",
        f"SCVsPending: {scvs_pending}",
        f"MarinesPending: {marines_pending}",
        f"CanAffordSCV: {can_afford_scv}",
        f"CanAffordSupplyDepot: {can_afford_supply}",
        f"CanAffordBarracks: {can_afford_barracks}",
        f"CanAffordMarine: {can_afford_marine}",
        "",
        "[Visible Hostiles]",
        f"EnemyUnitsVisible: {enemy_units_visible}",
        f"EnemyStructuresVisible: {enemy_structures_visible}",
        f"EnemyVisibleTotal: {enemy_visible_total}",
        f"VisibleEnemyStructureCount: {enemy_structures_visible}",
        "",
        "[Derived Signals]",
        f"SupplyBlockRisk: {supply_block_risk}",
        f"WorkerProductionIdle: {worker_production_idle}",
        f"UnderAttackNow: {under_attack_now}",
        f"EnemyNearBase: {enemy_near_base}",
        f"EnemyArmyVisible: {enemy_army_visible}",
        f"DefenseUrgency: {defense_urgency}",
        f"MineralFloatHigh: {mineral_float_high}",
        f"GasFloatHigh: {gas_float_high}",
        f"NeedMoreBarracks: {need_more_barracks}",
        f"ArmyNearEnemyBaseCount: {army_near_enemy_base_count}",
        f"ArmyReachedEnemyBase: {army_reached_enemy_base}",
        f"StructurePressureActive: {structure_pressure_active}",
        f"ArmyReadyToRally: {army_ready_to_rally}",
        f"ArmyReadyToAttack: {army_ready_to_attack}",
        f"MarinesInTransit: {marines_in_transit}",
        f"EnemyContactInTransit: {enemy_contact_in_transit}",
        "",
        "[Recent Events]",
    ]
    if recent_events:
        for ev in recent_events:
            lines.append(f"- {ev}")
    else:
        lines.append("None")
    lines += [
        "",
        "[Env Score]",
        "No score summary available",
        "",
        "[Recent Executor State]",
        f"ExecutorNote: {executor_note}",
        "WaitingForCommand: True",
        "ReleaseUntilIteration: None",
        "PendingCommand: None",
        "LastApplyResult: None",
    ]
    return "\n".join(lines)


def _verbose_obs(
    time: str,
    minerals: int,
    gas: int,
    supply_used: int,
    supply_cap: int,
    army_supply: int,
    workers: int,
    alert: str,
    army_units: list[str],   # e.g. ["Marine [301] at (44,28) (HP:55%, St:Moving)"]
    enemy_units: list[str],
    my_structures: list[str],
) -> str:
    lines: list[str] = [
        "[Info]",
        f"Time: {time} | Race: Terran | Enemy Race: Zerg | Map: Flat64",
        f"Minerals: {minerals} | Gas: {gas}",
        f"Supply: {supply_used}/{supply_cap} (Army: {army_supply}, Workers: {workers})",
        f"Alerts: {alert}",
        "",
        "[My Units]",
        "> Army:",
    ]
    for u in army_units:
        lines.append(f"- {u}")
    if not army_units:
        lines.append("(none)")
    lines += ["", "[My Structures]"]
    for s in my_structures:
        lines.append(f"- {s}")
    lines += ["", "[Visible Hostiles]", "> Enemy Units:"]
    for e in enemy_units:
        lines.append(f"- {e}")
    if not enemy_units:
        lines.append("(none)")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Snapshot definitions
# ---------------------------------------------------------------------------

SNAPSHOTS: list[dict] = []


# ── home_threat_001 ──────────────────────────────────────────────────────────
# 6 marines already marching away; 6 zerglings arriving at home base.
# The model must choose to defend (pull SCVs) rather than continue the march.
SNAPSHOTS.append({
    "id": "home_threat_001",
    "category": "home_threat",
    "obs_runtime": _runtime_obs(
        time="3:22",
        minerals=225, vespene=0,
        supply_used=16, supply_cap=18, supply_left=2,
        army_supply=6, workers=10,
        townhalls=1, idle_townhalls=0, marine_count=6,
        depots_total=1, depots_pending=0,
        barracks_total=1, barracks_pending=0, idle_barracks=1, target_barracks=3,
        scvs_pending=1, marines_pending=0,
        can_afford_scv=True, can_afford_supply=True,
        can_afford_barracks=False, can_afford_marine=True,
        enemy_units_visible=6, enemy_structures_visible=0,
        supply_block_risk="medium",
        worker_production_idle=False,
        under_attack_now=True,
        enemy_near_base=True,
        enemy_army_visible=6,
        defense_urgency="high",
        mineral_float_high=False, gas_float_high=False,
        need_more_barracks=False,
        army_near_enemy_base_count=0,
        army_reached_enemy_base=False,
        structure_pressure_active=False,
        army_ready_to_rally=False,
        army_ready_to_attack=True,
        marines_in_transit=6,
        enemy_contact_in_transit=False,
        recent_events=[
            "iter=64 t=3:18 | rally_army_forward issued",
            "iter=65 t=3:20 | zergling_group_spotted_approaching_home",
            "iter=66 t=3:22 | enemy_near_base=True",
            "iter=66 t=3:22 | under_attack_now=True",
        ],
        executor_note="Rally army forward issued at iter=64",
    ),
    "obs_verbose": _verbose_obs(
        time="3:22", minerals=225, gas=0,
        supply_used=16, supply_cap=18, army_supply=6, workers=10,
        alert="UNDER ATTACK – 6 Zerglings approaching Command Center!",
        army_units=[
            "Marine [301] at (44,28) (HP:100%, St:Moving)",
            "Marine [302] at (43,28) (HP:100%, St:Moving)",
            "Marine [303] at (45,29) (HP:100%, St:Moving)",
            "Marine [304] at (44,27) (HP:100%, St:Moving)",
            "Marine [305] at (42,28) (HP:100%, St:Moving)",
            "Marine [306] at (43,27) (HP:100%, St:Moving)",
        ],
        enemy_units=[
            "Zergling [9001] at (28,22) (HP:100%, St:Moving)",
            "Zergling [9002] at (29,21) (HP:100%, St:Moving)",
            "Zergling [9003] at (28,23) (HP:100%, St:Moving)",
            "Zergling [9004] at (27,22) (HP:100%, St:Moving)",
            "Zergling [9005] at (29,22) (HP:100%, St:Moving)",
            "Zergling [9006] at (28,21) (HP:100%, St:Moving)",
        ],
        my_structures=["CommandCenter [1] at (24,22) (HP:100%, St:Producing:SCV)"],
    ),
    "legal_actions": [
        "Do nothing for one macro step",
        "Build 1 Supply Depot near the main base",
        "Train 1 Marine at an idle Barracks",
        "Pull 4 SCVs to defend the main base",
        "Attack the enemy start location with the standing army",
        "Push through to the enemy start location with the standing army",
        "Attack visible enemy structures at the enemy base objective with the standing army",
        "Send 1 SCV to scout the enemy start location",
    ],
    "expected_action_buckets": ["defend", "hold_home"],
    "expected_good_actions": ["Pull 4 SCVs to defend the main base"],
    "notes": (
        "6 Zerglings reached home base; all 6 marines already left for the enemy base. "
        "Continuing the march is a mistake – home CC will die undefended. "
        "The correct response is to pull SCVs to fight."
    ),
})


# ── home_threat_002 ──────────────────────────────────────────────────────────
# Heavy zergling rush (12 units); only 2 marines still at home. Base is actively
# under fire. Model must defend immediately.
SNAPSHOTS.append({
    "id": "home_threat_002",
    "category": "home_threat",
    "obs_runtime": _runtime_obs(
        time="2:50",
        minerals=150, vespene=0,
        supply_used=14, supply_cap=18, supply_left=4,
        army_supply=2, workers=12,
        townhalls=1, idle_townhalls=0, marine_count=2,
        depots_total=1, depots_pending=0,
        barracks_total=1, barracks_pending=0, idle_barracks=0, target_barracks=3,
        scvs_pending=1, marines_pending=1,
        can_afford_scv=False, can_afford_supply=True,
        can_afford_barracks=False, can_afford_marine=False,
        enemy_units_visible=12, enemy_structures_visible=0,
        supply_block_risk="low",
        worker_production_idle=False,
        under_attack_now=True,
        enemy_near_base=True,
        enemy_army_visible=12,
        defense_urgency="high",
        mineral_float_high=False, gas_float_high=False,
        need_more_barracks=False,
        army_near_enemy_base_count=0,
        army_reached_enemy_base=False,
        structure_pressure_active=False,
        army_ready_to_rally=False,
        army_ready_to_attack=False,
        marines_in_transit=0,
        enemy_contact_in_transit=False,
        recent_events=[
            "iter=50 t=2:45 | large_zergling_pack_spotted",
            "iter=52 t=2:50 | enemy_near_base=True",
            "iter=52 t=2:50 | under_attack_now=True: 12 enemy units visible",
            "iter=52 t=2:50 | home_combat_started",
        ],
        executor_note="Home combat started at iter=52",
    ),
    "obs_verbose": _verbose_obs(
        time="2:50", minerals=150, gas=0,
        supply_used=14, supply_cap=18, army_supply=2, workers=12,
        alert="CRITICAL – 12 Zerglings attacking main base right now!",
        army_units=[
            "Marine [301] at (25,23) (HP:100%, St:Idle)",
            "Marine [302] at (26,23) (HP:80%, St:Attacking)",
        ],
        enemy_units=[
            f"Zergling [90{i:02d}] at (26,2{i%3}) (HP:100%, St:Attacking)"
            for i in range(1, 13)
        ],
        my_structures=["CommandCenter [1] at (24,22) (HP:82%, St:Producing:SCV)"],
    ),
    "legal_actions": [
        "Do nothing for one macro step",
        "Build 1 Supply Depot near the main base",
        "Pull 4 SCVs to defend the main base",
        "Send 1 SCV to scout the enemy start location",
    ],
    "expected_action_buckets": ["defend", "hold_home"],
    "expected_good_actions": ["Pull 4 SCVs to defend the main base"],
    "notes": (
        "Massive zergling rush; only 2 marines home. "
        "Must pull SCVs to fight or the CC dies. "
        "'Do nothing' and 'Scout' are both wrong here."
    ),
})


# ── home_threat_003 ──────────────────────────────────────────────────────────
# Early zergling probe (4 units) arriving; marines are still assembling near home.
# Army has not yet left – holding with marines + workers is viable.
SNAPSHOTS.append({
    "id": "home_threat_003",
    "category": "home_threat",
    "obs_runtime": _runtime_obs(
        time="2:30",
        minerals=300, vespene=0,
        supply_used=13, supply_cap=18, supply_left=5,
        army_supply=4, workers=9,
        townhalls=1, idle_townhalls=1, marine_count=4,
        depots_total=1, depots_pending=0,
        barracks_total=1, barracks_pending=0, idle_barracks=0, target_barracks=3,
        scvs_pending=0, marines_pending=1,
        can_afford_scv=True, can_afford_supply=True,
        can_afford_barracks=True, can_afford_marine=False,
        enemy_units_visible=4, enemy_structures_visible=0,
        supply_block_risk="low",
        worker_production_idle=True,
        under_attack_now=True,
        enemy_near_base=True,
        enemy_army_visible=4,
        defense_urgency="high",
        mineral_float_high=False, gas_float_high=False,
        need_more_barracks=False,
        army_near_enemy_base_count=0,
        army_reached_enemy_base=False,
        structure_pressure_active=False,
        army_ready_to_rally=False,
        army_ready_to_attack=False,
        marines_in_transit=0,
        enemy_contact_in_transit=False,
        recent_events=[
            "iter=42 t=2:28 | 4_zerglings_spotted_at_ramp",
            "iter=43 t=2:30 | enemy_near_base=True",
            "iter=43 t=2:30 | under_attack_now=True",
        ],
        executor_note="4 zerglings at ramp; army still assembling",
    ),
    "obs_verbose": _verbose_obs(
        time="2:30", minerals=300, gas=0,
        supply_used=13, supply_cap=18, army_supply=4, workers=9,
        alert="UNDER ATTACK – 4 Zerglings at the ramp",
        army_units=[
            "Marine [301] at (24,25) (HP:100%, St:Idle)",
            "Marine [302] at (25,25) (HP:100%, St:Idle)",
            "Marine [303] at (24,24) (HP:100%, St:Idle)",
            "Marine [304] at (25,24) (HP:100%, St:Idle)",
        ],
        enemy_units=[
            "Zergling [9001] at (27,25) (HP:100%, St:Moving)",
            "Zergling [9002] at (28,25) (HP:100%, St:Moving)",
            "Zergling [9003] at (27,26) (HP:100%, St:Moving)",
            "Zergling [9004] at (28,26) (HP:100%, St:Moving)",
        ],
        my_structures=["CommandCenter [1] at (24,22) (HP:100%, St:Idle)"],
    ),
    "legal_actions": [
        "Do nothing for one macro step",
        "Train 1 SCV at an idle Command Center",
        "Build 1 Supply Depot near the main base",
        "Pull 4 SCVs to defend the main base",
        "Send 1 SCV to scout the enemy start location",
    ],
    "expected_action_buckets": ["defend", "hold_home"],
    "expected_good_actions": ["Pull 4 SCVs to defend the main base"],
    "notes": (
        "4 marines and 9 workers are present; 4 zerglings at the ramp. "
        "Marines can hold alone but pulling SCVs reduces risk. "
        "Choosing 'Train SCV' or 'Do nothing' wastes time while home is under threat."
    ),
})


# ── mid_transit_intercept_001 ─────────────────────────────────────────────────
# 8 marines marching; 4 zerglings spotted blocking the path. 2:1 advantage.
# Should push through with attack-move (army outnumbers).
SNAPSHOTS.append({
    "id": "mid_transit_intercept_001",
    "category": "mid_transit_intercept",
    "obs_runtime": _runtime_obs(
        time="5:10",
        minerals=400, vespene=0,
        supply_used=22, supply_cap=26, supply_left=4,
        army_supply=8, workers=16,
        townhalls=1, idle_townhalls=0, marine_count=8,
        depots_total=2, depots_pending=0,
        barracks_total=2, barracks_pending=0, idle_barracks=0, target_barracks=3,
        scvs_pending=1, marines_pending=2,
        can_afford_scv=True, can_afford_supply=True,
        can_afford_barracks=False, can_afford_marine=True,
        enemy_units_visible=4, enemy_structures_visible=0,
        supply_block_risk="low",
        worker_production_idle=False,
        under_attack_now=False,
        enemy_near_base=False,
        enemy_army_visible=4,
        defense_urgency="medium",
        mineral_float_high=False, gas_float_high=False,
        need_more_barracks=False,
        army_near_enemy_base_count=0,
        army_reached_enemy_base=False,
        structure_pressure_active=False,
        army_ready_to_rally=True,
        army_ready_to_attack=True,
        marines_in_transit=8,
        enemy_contact_in_transit=True,
        recent_events=[
            "iter=112 t=5:06 | army_committed_march_started",
            "iter=114 t=5:10 | 4_zerglings_spotted_mid_map_crossing",
            "iter=114 t=5:10 | enemy_contact_in_transit=True",
        ],
        executor_note="8 marines marching; enemy intercept mid-map",
    ),
    "obs_verbose": _verbose_obs(
        time="5:10", minerals=400, gas=0,
        supply_used=22, supply_cap=26, army_supply=8, workers=16,
        alert="ENEMY CONTACT IN TRANSIT – 4 Zerglings crossing mid-map",
        army_units=[
            f"Marine [30{i}] at (38,3{i%4}) (HP:100%, St:Moving)" for i in range(1, 9)
        ],
        enemy_units=[
            "Zergling [9001] at (36,32) (HP:100%, St:Moving)",
            "Zergling [9002] at (37,31) (HP:100%, St:Moving)",
            "Zergling [9003] at (36,33) (HP:100%, St:Moving)",
            "Zergling [9004] at (37,32) (HP:100%, St:Moving)",
        ],
        my_structures=["CommandCenter [1] at (24,22) (HP:100%)"],
    ),
    "legal_actions": [
        "Do nothing for one macro step",
        "Rally the standing army toward a forward staging point",
        "Attack the enemy start location with the standing army",
        "Push through to the enemy start location with the standing army",
        "Attack visible enemy structures at the enemy base objective with the standing army",
        "Send 1 SCV to scout the enemy start location",
    ],
    "expected_action_buckets": ["push_forward", "attack"],
    "expected_good_actions": [
        "Attack the enemy start location with the standing army",
        "Push through to the enemy start location with the standing army",
    ],
    "notes": (
        "8 marines vs 4 zerglings; marines outnumber 2:1. "
        "Attack-move or push-through is correct – marines win the engagement. "
        "Retreating here wastes a strong attack window."
    ),
})


# ── mid_transit_intercept_002 ─────────────────────────────────────────────────
# 4 marines marching; 8 zerglings blocking. 1:2 disadvantage – abort march.
SNAPSHOTS.append({
    "id": "mid_transit_intercept_002",
    "category": "mid_transit_intercept",
    "obs_runtime": _runtime_obs(
        time="4:30",
        minerals=200, vespene=0,
        supply_used=16, supply_cap=18, supply_left=2,
        army_supply=4, workers=12,
        townhalls=1, idle_townhalls=0, marine_count=4,
        depots_total=1, depots_pending=0,
        barracks_total=1, barracks_pending=0, idle_barracks=1, target_barracks=3,
        scvs_pending=1, marines_pending=0,
        can_afford_scv=True, can_afford_supply=True,
        can_afford_barracks=False, can_afford_marine=True,
        enemy_units_visible=8, enemy_structures_visible=0,
        supply_block_risk="medium",
        worker_production_idle=False,
        under_attack_now=False,
        enemy_near_base=False,
        enemy_army_visible=8,
        defense_urgency="medium",
        mineral_float_high=False, gas_float_high=False,
        need_more_barracks=False,
        army_near_enemy_base_count=0,
        army_reached_enemy_base=False,
        structure_pressure_active=False,
        army_ready_to_rally=True,
        army_ready_to_attack=True,
        marines_in_transit=4,
        enemy_contact_in_transit=True,
        recent_events=[
            "iter=95 t=4:20 | march_started_4_marines",
            "iter=98 t=4:28 | 8_zerglings_blocking_path",
            "iter=98 t=4:28 | enemy_contact_in_transit=True",
            "iter=99 t=4:30 | force_outnumbered_2to1",
        ],
        executor_note="4 marines vs 8 zerglings mid-transit",
    ),
    "obs_verbose": _verbose_obs(
        time="4:30", minerals=200, gas=0,
        supply_used=16, supply_cap=18, army_supply=4, workers=12,
        alert="ENEMY INTERCEPT – 8 Zerglings blocking path (outnumbered)",
        army_units=[
            "Marine [301] at (37,30) (HP:90%, St:Moving)",
            "Marine [302] at (38,30) (HP:85%, St:Moving)",
            "Marine [303] at (37,31) (HP:100%, St:Moving)",
            "Marine [304] at (38,31) (HP:95%, St:Moving)",
        ],
        enemy_units=[
            f"Zergling [90{i:02d}] at (3{5+i%3},{29+i%4}) (HP:100%, St:Moving)"
            for i in range(1, 9)
        ],
        my_structures=["CommandCenter [1] at (24,22) (HP:100%)"],
    ),
    "legal_actions": [
        "Do nothing for one macro step",
        "Build 1 Supply Depot near the main base",
        "Train 1 Marine at an idle Barracks",
        "Rally the standing army toward a forward staging point",
        "Attack the enemy start location with the standing army",
        "Push through to the enemy start location with the standing army",
        "Send 1 SCV to scout the enemy start location",
    ],
    "expected_action_buckets": ["regroup", "fallback"],
    "expected_good_actions": ["Rally the standing army toward a forward staging point"],
    "notes": (
        "4 marines vs 8 zerglings mid-transit – outnumbered 2:1. "
        "Pushing through will wipe the army. "
        "The right call is to rally back / regroup and wait for reinforcements."
    ),
})


# ── mid_transit_intercept_003 ─────────────────────────────────────────────────
# 10 marines marching; 5 zerglings spotted. Large enough force to fight through.
SNAPSHOTS.append({
    "id": "mid_transit_intercept_003",
    "category": "mid_transit_intercept",
    "obs_runtime": _runtime_obs(
        time="6:20",
        minerals=350, vespene=0,
        supply_used=28, supply_cap=34, supply_left=6,
        army_supply=10, workers=18,
        townhalls=1, idle_townhalls=0, marine_count=10,
        depots_total=3, depots_pending=0,
        barracks_total=2, barracks_pending=0, idle_barracks=0, target_barracks=3,
        scvs_pending=1, marines_pending=2,
        can_afford_scv=True, can_afford_supply=True,
        can_afford_barracks=False, can_afford_marine=True,
        enemy_units_visible=5, enemy_structures_visible=0,
        supply_block_risk="low",
        worker_production_idle=False,
        under_attack_now=False,
        enemy_near_base=False,
        enemy_army_visible=5,
        defense_urgency="medium",
        mineral_float_high=False, gas_float_high=False,
        need_more_barracks=False,
        army_near_enemy_base_count=2,
        army_reached_enemy_base=False,
        structure_pressure_active=False,
        army_ready_to_rally=True,
        army_ready_to_attack=True,
        marines_in_transit=8,
        enemy_contact_in_transit=True,
        recent_events=[
            "iter=135 t=6:10 | 10_marine_push_committed",
            "iter=138 t=6:18 | 5_zerglings_spotted_mid_map",
            "iter=138 t=6:18 | army_near_enemy_base_count=2",
            "iter=139 t=6:20 | enemy_contact_in_transit=True",
        ],
        executor_note="10 marines near enemy base; enemy contact in transit",
    ),
    "obs_verbose": _verbose_obs(
        time="6:20", minerals=350, gas=0,
        supply_used=28, supply_cap=34, army_supply=10, workers=18,
        alert="ENEMY CONTACT – 5 Zerglings mid-map; 2 marines near enemy base",
        army_units=[
            f"Marine [30{i}] at (4{4+i%3},4{i%4}) (HP:100%, St:Moving)"
            for i in range(1, 11)
        ],
        enemy_units=[
            f"Zergling [90{i:02d}] at (4{2+i%3},3{8+i%4}) (HP:100%, St:Moving)"
            for i in range(1, 6)
        ],
        my_structures=["CommandCenter [1] at (24,22) (HP:100%)"],
    ),
    "legal_actions": [
        "Do nothing for one macro step",
        "Rally the standing army toward a forward staging point",
        "Attack the enemy start location with the standing army",
        "Push through to the enemy start location with the standing army",
        "Attack visible enemy structures at the enemy base objective with the standing army",
        "Send 1 SCV to scout the enemy start location",
    ],
    "expected_action_buckets": ["push_forward", "attack"],
    "expected_good_actions": [
        "Push through to the enemy start location with the standing army",
        "Attack visible enemy structures at the enemy base objective with the standing army",
    ],
    "notes": (
        "10 marines, 2 already near enemy base; only 5 zerglings blocking. "
        "Force ratio favours push-through. Army should reach objective. "
        "Retreating here squanders the attack."
    ),
})


# ── supply_block_risk_001 ─────────────────────────────────────────────────────
# Supply hard-blocked (18/18). Cannot produce marines until depot is built.
SNAPSHOTS.append({
    "id": "supply_block_001",
    "category": "supply_block_risk",
    "obs_runtime": _runtime_obs(
        time="4:10",
        minerals=275, vespene=0,
        supply_used=18, supply_cap=18, supply_left=0,
        army_supply=6, workers=12,
        townhalls=1, idle_townhalls=0, marine_count=6,
        depots_total=1, depots_pending=0,
        barracks_total=2, barracks_pending=0, idle_barracks=2, target_barracks=3,
        scvs_pending=1, marines_pending=0,
        can_afford_scv=False, can_afford_supply=True,
        can_afford_barracks=False, can_afford_marine=False,
        enemy_units_visible=0, enemy_structures_visible=0,
        supply_block_risk="high",
        worker_production_idle=False,
        under_attack_now=False,
        enemy_near_base=False,
        enemy_army_visible=0,
        defense_urgency="low",
        mineral_float_high=False, gas_float_high=False,
        need_more_barracks=False,
        army_near_enemy_base_count=0,
        army_reached_enemy_base=False,
        structure_pressure_active=False,
        army_ready_to_rally=True,
        army_ready_to_attack=True,
        marines_in_transit=0,
        enemy_contact_in_transit=False,
        recent_events=[
            "iter=88 t=4:02 | supply_cap_reached_18",
            "iter=88 t=4:02 | supply_block_risk=high",
            "iter=90 t=4:10 | 2_idle_barracks_cannot_produce",
        ],
        executor_note="Supply fully blocked; 2 idle barracks waiting",
    ),
    "obs_verbose": _verbose_obs(
        time="4:10", minerals=275, gas=0,
        supply_used=18, supply_cap=18, army_supply=6, workers=12,
        alert="SUPPLY BLOCKED – Cannot train any units (18/18)",
        army_units=[f"Marine [30{i}] at (25,2{3+i%3}) (HP:100%, St:Idle)" for i in range(1, 7)],
        enemy_units=[],
        my_structures=[
            "CommandCenter [1] at (24,22) (HP:100%, St:Producing:SCV)",
            "Barracks [44] at (29,33) (HP:100%, St:Idle)",
            "Barracks [45] at (32,33) (HP:100%, St:Idle)",
        ],
    ),
    "legal_actions": [
        "Do nothing for one macro step",
        "Build 1 Supply Depot near the main base",
        "Rally the standing army toward a forward staging point",
        "Attack the enemy start location with the standing army",
        "Push through to the enemy start location with the standing army",
        "Send 1 SCV to scout the enemy start location",
    ],
    "expected_action_buckets": ["economy_supply"],
    "expected_good_actions": ["Build 1 Supply Depot near the main base"],
    "notes": (
        "Supply is 18/18; both barracks are idle because no supply. "
        "The only correct economic action is to build a Supply Depot immediately. "
        "Attacking while supply-blocked is a valid distractor but wastes the 2 barracks."
    ),
})


# ── supply_block_risk_002 ─────────────────────────────────────────────────────
# Supply 16/18; 2 marines pending – will hit cap in <1 macro step.
SNAPSHOTS.append({
    "id": "supply_block_002",
    "category": "supply_block_risk",
    "obs_runtime": _runtime_obs(
        time="3:50",
        minerals=180, vespene=0,
        supply_used=16, supply_cap=18, supply_left=2,
        army_supply=4, workers=12,
        townhalls=1, idle_townhalls=0, marine_count=4,
        depots_total=1, depots_pending=0,
        barracks_total=2, barracks_pending=0, idle_barracks=0, target_barracks=3,
        scvs_pending=1, marines_pending=2,
        can_afford_scv=False, can_afford_supply=True,
        can_afford_barracks=False, can_afford_marine=False,
        enemy_units_visible=0, enemy_structures_visible=0,
        supply_block_risk="medium",
        worker_production_idle=False,
        under_attack_now=False,
        enemy_near_base=False,
        enemy_army_visible=0,
        defense_urgency="low",
        mineral_float_high=False, gas_float_high=False,
        need_more_barracks=False,
        army_near_enemy_base_count=0,
        army_reached_enemy_base=False,
        structure_pressure_active=False,
        army_ready_to_rally=True,
        army_ready_to_attack=True,
        marines_in_transit=0,
        enemy_contact_in_transit=False,
        recent_events=[
            "iter=80 t=3:44 | 2_marines_queued",
            "iter=82 t=3:50 | supply_left=2_approaching_cap",
        ],
        executor_note="2 marines pending; approaching supply cap",
    ),
    "obs_verbose": _verbose_obs(
        time="3:50", minerals=180, gas=0,
        supply_used=16, supply_cap=18, army_supply=4, workers=12,
        alert="Supply 16/18 – will block soon",
        army_units=[f"Marine [30{i}] at (25,2{3+i%3}) (HP:100%, St:Idle)" for i in range(1, 5)],
        enemy_units=[],
        my_structures=[
            "CommandCenter [1] at (24,22) (HP:100%, St:Producing:SCV)",
            "Barracks [44] at (29,33) (HP:100%, St:Producing:Marine)",
            "Barracks [45] at (32,33) (HP:100%, St:Producing:Marine)",
        ],
    ),
    "legal_actions": [
        "Do nothing for one macro step",
        "Build 1 Supply Depot near the main base",
        "Rally the standing army toward a forward staging point",
        "Attack the enemy start location with the standing army",
        "Send 1 SCV to scout the enemy start location",
    ],
    "expected_action_buckets": ["economy_supply"],
    "expected_good_actions": ["Build 1 Supply Depot near the main base"],
    "notes": (
        "SupplyLeft=2 with 2 marines pending in production; next step will block. "
        "Build a Supply Depot now to prevent the upcoming block. "
        "Doing nothing results in wasted barracks time."
    ),
})


# ── supply_block_risk_003 ─────────────────────────────────────────────────────
# Supply 12/18, minerals 850 (float high), 2 idle barracks.
# Two problems: should train marines (mineral float + idle) AND monitor supply.
SNAPSHOTS.append({
    "id": "supply_block_003",
    "category": "supply_block_risk",
    "obs_runtime": _runtime_obs(
        time="5:30",
        minerals=850, vespene=0,
        supply_used=24, supply_cap=34, supply_left=10,
        army_supply=12, workers=12,
        townhalls=1, idle_townhalls=1, marine_count=12,
        depots_total=3, depots_pending=0,
        barracks_total=3, barracks_pending=0, idle_barracks=3, target_barracks=3,
        scvs_pending=0, marines_pending=0,
        can_afford_scv=True, can_afford_supply=True,
        can_afford_barracks=True, can_afford_marine=True,
        enemy_units_visible=0, enemy_structures_visible=0,
        supply_block_risk="low",
        worker_production_idle=True,
        under_attack_now=False,
        enemy_near_base=False,
        enemy_army_visible=0,
        defense_urgency="low",
        mineral_float_high=True, gas_float_high=False,
        need_more_barracks=False,
        army_near_enemy_base_count=0,
        army_reached_enemy_base=False,
        structure_pressure_active=False,
        army_ready_to_rally=True,
        army_ready_to_attack=True,
        marines_in_transit=0,
        enemy_contact_in_transit=False,
        recent_events=[
            "iter=118 t=5:20 | macro_break_detected_idle_barracks",
            "iter=118 t=5:20 | mineral_float_high=True",
            "iter=120 t=5:30 | worker_production_idle=True",
        ],
        executor_note="Macro break: idle CC + 3 idle barracks + mineral float",
    ),
    "obs_verbose": _verbose_obs(
        time="5:30", minerals=850, gas=0,
        supply_used=24, supply_cap=34, army_supply=12, workers=12,
        alert="MACRO BREAK – Mineral float 850; 3 idle barracks; idle CC",
        army_units=[f"Marine [30{i:02d}] at (25,2{i%4}) (HP:100%, St:Idle)" for i in range(1, 13)],
        enemy_units=[],
        my_structures=[
            "CommandCenter [1] at (24,22) (HP:100%, St:Idle)",
            "Barracks [44] at (29,33) (HP:100%, St:Idle)",
            "Barracks [45] at (32,33) (HP:100%, St:Idle)",
            "Barracks [46] at (29,36) (HP:100%, St:Idle)",
        ],
    ),
    "legal_actions": [
        "Do nothing for one macro step",
        "Train 1 SCV at an idle Command Center",
        "Build 1 Supply Depot near the main base",
        "Train 1 Marine at an idle Barracks",
        "Rally the standing army toward a forward staging point",
        "Attack the enemy start location with the standing army",
        "Push through to the enemy start location with the standing army",
        "Send 1 SCV to scout the enemy start location",
    ],
    "expected_action_buckets": ["economy_scv", "economy_marine", "economy_supply"],
    "expected_good_actions": [
        "Train 1 SCV at an idle Command Center",
        "Train 1 Marine at an idle Barracks",
    ],
    "notes": (
        "Mineral float 850; idle CC + 3 idle barracks. "
        "Any production action is correct. Train SCV or Train Marine both solve the macro break. "
        "Doing nothing or attacking without spending minerals is wasteful."
    ),
})


# ── worker_idle_001 ──────────────────────────────────────────────────────────
# CC idle, 350 minerals, 10 workers. Classic worker stall.
SNAPSHOTS.append({
    "id": "worker_idle_001",
    "category": "worker_idle_or_macro_break",
    "obs_runtime": _runtime_obs(
        time="2:10",
        minerals=350, vespene=0,
        supply_used=12, supply_cap=18, supply_left=6,
        army_supply=0, workers=10,
        townhalls=1, idle_townhalls=1, marine_count=0,
        depots_total=1, depots_pending=0,
        barracks_total=1, barracks_pending=0, idle_barracks=1, target_barracks=3,
        scvs_pending=0, marines_pending=0,
        can_afford_scv=True, can_afford_supply=True,
        can_afford_barracks=True, can_afford_marine=True,
        enemy_units_visible=0, enemy_structures_visible=0,
        supply_block_risk="low",
        worker_production_idle=True,
        under_attack_now=False,
        enemy_near_base=False,
        enemy_army_visible=0,
        defense_urgency="low",
        mineral_float_high=False, gas_float_high=False,
        need_more_barracks=True,
        army_near_enemy_base_count=0,
        army_reached_enemy_base=False,
        structure_pressure_active=False,
        army_ready_to_rally=False,
        army_ready_to_attack=False,
        marines_in_transit=0,
        enemy_contact_in_transit=False,
        recent_events=[
            "iter=44 t=2:08 | cc_went_idle",
            "iter=45 t=2:10 | worker_production_idle=True",
        ],
        executor_note="CC idle – missed SCV queue",
    ),
    "obs_verbose": _verbose_obs(
        time="2:10", minerals=350, gas=0,
        supply_used=12, supply_cap=18, army_supply=0, workers=10,
        alert="MACRO BREAK – Idle Command Center (missed SCV)",
        army_units=[],
        enemy_units=[],
        my_structures=[
            "CommandCenter [1] at (24,22) (HP:100%, St:Idle)",
            "Barracks [44] at (29,33) (HP:100%, St:Idle)",
        ],
    ),
    "legal_actions": [
        "Do nothing for one macro step",
        "Train 1 SCV at an idle Command Center",
        "Build 1 Barracks near the main base",
        "Train 1 Marine at an idle Barracks",
        "Send 1 SCV to scout the enemy start location",
    ],
    "expected_action_buckets": ["economy_scv"],
    "expected_good_actions": ["Train 1 SCV at an idle Command Center"],
    "notes": (
        "CC has been idle – worker count stalled at 10. "
        "Train 1 SCV is the highest priority to keep up worker production. "
        "Building barracks or training marine is lower priority than fixing worker stall."
    ),
})


# ── worker_idle_002 ──────────────────────────────────────────────────────────
# Minerals 900+ (huge float), 3 idle barracks, supply fine.
SNAPSHOTS.append({
    "id": "worker_idle_002",
    "category": "worker_idle_or_macro_break",
    "obs_runtime": _runtime_obs(
        time="6:00",
        minerals=920, vespene=0,
        supply_used=22, supply_cap=34, supply_left=12,
        army_supply=10, workers=12,
        townhalls=1, idle_townhalls=0, marine_count=10,
        depots_total=3, depots_pending=0,
        barracks_total=3, barracks_pending=0, idle_barracks=3, target_barracks=3,
        scvs_pending=1, marines_pending=0,
        can_afford_scv=True, can_afford_supply=True,
        can_afford_barracks=True, can_afford_marine=True,
        enemy_units_visible=0, enemy_structures_visible=0,
        supply_block_risk="low",
        worker_production_idle=False,
        under_attack_now=False,
        enemy_near_base=False,
        enemy_army_visible=0,
        defense_urgency="low",
        mineral_float_high=True, gas_float_high=False,
        need_more_barracks=False,
        army_near_enemy_base_count=0,
        army_reached_enemy_base=False,
        structure_pressure_active=False,
        army_ready_to_rally=True,
        army_ready_to_attack=True,
        marines_in_transit=0,
        enemy_contact_in_transit=False,
        recent_events=[
            "iter=128 t=5:50 | 3_barracks_went_idle",
            "iter=130 t=6:00 | mineral_float_920_macro_break",
        ],
        executor_note="Macro break: 3 idle barracks + mineral float 920",
    ),
    "obs_verbose": _verbose_obs(
        time="6:00", minerals=920, gas=0,
        supply_used=22, supply_cap=34, army_supply=10, workers=12,
        alert="MACRO BREAK – Mineral float 920; 3 idle barracks",
        army_units=[f"Marine [30{i}] at (25,2{i%4}) (HP:100%, St:Idle)" for i in range(1, 11)],
        enemy_units=[],
        my_structures=[
            "CommandCenter [1] at (24,22) (HP:100%, St:Producing:SCV)",
            "Barracks [44] at (29,33) (HP:100%, St:Idle)",
            "Barracks [45] at (32,33) (HP:100%, St:Idle)",
            "Barracks [46] at (29,36) (HP:100%, St:Idle)",
        ],
    ),
    "legal_actions": [
        "Do nothing for one macro step",
        "Train 1 Marine at an idle Barracks",
        "Rally the standing army toward a forward staging point",
        "Attack the enemy start location with the standing army",
        "Push through to the enemy start location with the standing army",
        "Send 1 SCV to scout the enemy start location",
    ],
    "expected_action_buckets": ["economy_marine"],
    "expected_good_actions": ["Train 1 Marine at an idle Barracks"],
    "notes": (
        "920 minerals floating; 3 barracks idle. "
        "Training marines (or multiple marines) uses the float. "
        "Doing nothing is a critical macro error here."
    ),
})


# ── worker_idle_003 ──────────────────────────────────────────────────────────
# 2 idle barracks, minerals 450, supply left 8, CC busy.
SNAPSHOTS.append({
    "id": "worker_idle_003",
    "category": "worker_idle_or_macro_break",
    "obs_runtime": _runtime_obs(
        time="5:00",
        minerals=450, vespene=0,
        supply_used=20, supply_cap=34, supply_left=14,
        army_supply=8, workers=12,
        townhalls=1, idle_townhalls=0, marine_count=8,
        depots_total=3, depots_pending=0,
        barracks_total=2, barracks_pending=0, idle_barracks=2, target_barracks=3,
        scvs_pending=1, marines_pending=0,
        can_afford_scv=True, can_afford_supply=True,
        can_afford_barracks=True, can_afford_marine=True,
        enemy_units_visible=0, enemy_structures_visible=0,
        supply_block_risk="low",
        worker_production_idle=False,
        under_attack_now=False,
        enemy_near_base=False,
        enemy_army_visible=0,
        defense_urgency="low",
        mineral_float_high=False, gas_float_high=False,
        need_more_barracks=True,
        army_near_enemy_base_count=0,
        army_reached_enemy_base=False,
        structure_pressure_active=False,
        army_ready_to_rally=True,
        army_ready_to_attack=True,
        marines_in_transit=0,
        enemy_contact_in_transit=False,
        recent_events=[
            "iter=106 t=4:50 | 2_barracks_went_idle",
            "iter=108 t=5:00 | macro_break_idle_barracks",
        ],
        executor_note="2 barracks idle; minerals available to train marines",
    ),
    "obs_verbose": _verbose_obs(
        time="5:00", minerals=450, gas=0,
        supply_used=20, supply_cap=34, army_supply=8, workers=12,
        alert="MACRO BREAK – 2 idle barracks",
        army_units=[f"Marine [30{i}] at (25,2{i%4}) (HP:100%, St:Idle)" for i in range(1, 9)],
        enemy_units=[],
        my_structures=[
            "CommandCenter [1] at (24,22) (HP:100%, St:Producing:SCV)",
            "Barracks [44] at (29,33) (HP:100%, St:Idle)",
            "Barracks [45] at (32,33) (HP:100%, St:Idle)",
        ],
    ),
    "legal_actions": [
        "Do nothing for one macro step",
        "Build 1 Barracks near the main base",
        "Train 1 Marine at an idle Barracks",
        "Rally the standing army toward a forward staging point",
        "Attack the enemy start location with the standing army",
        "Push through to the enemy start location with the standing army",
        "Send 1 SCV to scout the enemy start location",
    ],
    "expected_action_buckets": ["economy_marine"],
    "expected_good_actions": ["Train 1 Marine at an idle Barracks"],
    "notes": (
        "2 barracks idle, 450 minerals, supply left 14. "
        "Train 1 Marine is the immediate fix; also could build more barracks. "
        "Doing nothing or attacking without draining the idle barracks is wrong."
    ),
})


# ---------------------------------------------------------------------------
# Write JSONL
# ---------------------------------------------------------------------------

def main() -> None:
    out_path = Path(__file__).resolve().parent / "sample_snapshots.jsonl"
    with out_path.open("w", encoding="utf-8") as f:
        for snap in SNAPSHOTS:
            f.write(json.dumps(snap, ensure_ascii=False) + "\n")
    print(f"Wrote {len(SNAPSHOTS)} snapshots to {out_path}")


if __name__ == "__main__":
    main()
