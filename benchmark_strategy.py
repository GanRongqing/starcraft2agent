#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List

from sc2_skills import score_future_state
from sc2_strategy import ensure_strategy_db, infer_action_family, rerank_scored_actions


ROOT = Path(__file__).resolve().parent
DEFAULT_REPORT_PATH = ROOT / "benchmark_reports" / "strategy_benchmark_report.json"


def make_obs(
    *,
    time_str: str,
    minerals: int,
    vespene: int,
    supply_used: int,
    supply_cap: int,
    army_supply: int,
    workers: int,
    townhalls: int = 1,
    idle_townhalls: int = 0,
    scvs_pending: int = 0,
    marines_pending: int = 0,
    enemy_visible_total: int = 0,
    enemy_army_visible: int = 0,
    supply_block_risk: str = "low",
    worker_production_idle: bool = False,
    under_attack_now: bool = False,
    enemy_near_base: bool = False,
    defense_urgency: str = "low",
    mineral_float_high: bool = False,
    gas_float_high: bool = False,
    need_more_barracks: bool = False,
    army_ready_to_attack: bool = False,
    queue_lines: List[str] | None = None,
) -> str:
    queue_lines = queue_lines or []
    return "\n".join(
        [
            "[Info]",
            f"Race: Terran | Time: {time_str}",
            "",
            "[Resources]",
            f"Minerals: {minerals}",
            f"Vespene: {vespene}",
            f"Supply: {supply_used}/{supply_cap}",
            f"SupplyUsed: {supply_used}",
            f"SupplyCap: {supply_cap}",
            f"SupplyLeft: {max(0, supply_cap - supply_used)}",
            f"ArmySupply: {army_supply}",
            f"Workers: {workers}",
            f"Townhalls: {townhalls}",
            f"IdleTownhalls: {idle_townhalls}",
            "",
            "[Production]",
            f"SCVsPending: {scvs_pending}",
            f"MarinesPending: {marines_pending}",
            "",
            "[Visible Hostiles]",
            f"EnemyVisibleTotal: {enemy_visible_total}",
            "",
            "[Derived Signals]",
            f"SupplyBlockRisk: {supply_block_risk}",
            f"WorkerProductionIdle: {str(worker_production_idle)}",
            f"UnderAttackNow: {str(under_attack_now)}",
            f"EnemyNearBase: {str(enemy_near_base)}",
            f"EnemyArmyVisible: {enemy_army_visible}",
            f"DefenseUrgency: {defense_urgency}",
            f"MineralFloatHigh: {str(mineral_float_high)}",
            f"GasFloatHigh: {str(gas_float_high)}",
            f"NeedMoreBarracks: {str(need_more_barracks)}",
            f"ArmyReadyToAttack: {str(army_ready_to_attack)}",
            "",
            "[Queue]",
            *[f"- {line}" for line in queue_lines],
        ]
    ).strip()


SCENARIOS: List[Dict[str, Any]] = [
    {
        "id": "timing_push_ready",
        "title": "Army timing should convert into pressure",
        "history": [
            {"action_text": "Build 1 Supply Depot near the main base"},
            {"action_text": "Build 1 Barracks near the main base"},
        ],
        "legal_actions": [
            "Build 1 Barracks near the main base",
            "Train 1 Marine at an idle Barracks",
            "Attack the enemy start location with the standing army",
        ],
        "expected_best_actions": [
            "Attack the enemy start location with the standing army",
        ],
        "current_obs": make_obs(
            time_str="07:20",
            minerals=420,
            vespene=50,
            supply_used=46,
            supply_cap=62,
            army_supply=18,
            workers=35,
            enemy_visible_total=0,
            worker_production_idle=False,
            defense_urgency="low",
            need_more_barracks=True,
            army_ready_to_attack=True,
        ),
        "predictions": [
            {
                "action_text": "Build 1 Barracks near the main base",
                "predicted_obs": make_obs(
                    time_str="07:25",
                    minerals=270,
                    vespene=50,
                    supply_used=46,
                    supply_cap=62,
                    army_supply=18,
                    workers=35,
                    need_more_barracks=False,
                    queue_lines=["Barracks: Build (22%)"],
                ),
            },
            {
                "action_text": "Train 1 Marine at an idle Barracks",
                "predicted_obs": make_obs(
                    time_str="07:25",
                    minerals=370,
                    vespene=50,
                    supply_used=47,
                    supply_cap=62,
                    army_supply=19,
                    workers=35,
                    marines_pending=1,
                    queue_lines=["Barracks: Marine (18%)"],
                ),
            },
            {
                "action_text": "Attack the enemy start location with the standing army",
                "predicted_obs": make_obs(
                    time_str="07:25",
                    minerals=420,
                    vespene=50,
                    supply_used=46,
                    supply_cap=62,
                    army_supply=18,
                    workers=35,
                    enemy_visible_total=3,
                    enemy_army_visible=3,
                    defense_urgency="medium",
                    army_ready_to_attack=False,
                ),
            },
        ],
    },
    {
        "id": "early_scout_window",
        "title": "Early calm opening should allow scouting",
        "history": [],
        "legal_actions": [
            "Train 1 SCV at an idle Command Center",
            "Build 1 Barracks near the main base",
            "Send 1 SCV to scout the enemy start location",
        ],
        "expected_best_actions": [
            "Send 1 SCV to scout the enemy start location",
        ],
        "current_obs": make_obs(
            time_str="01:35",
            minerals=170,
            vespene=0,
            supply_used=15,
            supply_cap=23,
            army_supply=0,
            workers=18,
            idle_townhalls=1,
            worker_production_idle=True,
            need_more_barracks=True,
        ),
        "predictions": [
            {
                "action_text": "Train 1 SCV at an idle Command Center",
                "predicted_obs": make_obs(
                    time_str="01:40",
                    minerals=120,
                    vespene=0,
                    supply_used=16,
                    supply_cap=23,
                    army_supply=0,
                    workers=19,
                    scvs_pending=1,
                    idle_townhalls=0,
                ),
            },
            {
                "action_text": "Build 1 Barracks near the main base",
                "predicted_obs": make_obs(
                    time_str="01:40",
                    minerals=20,
                    vespene=0,
                    supply_used=15,
                    supply_cap=23,
                    army_supply=0,
                    workers=18,
                    need_more_barracks=False,
                    queue_lines=["Barracks: Build (12%)"],
                ),
            },
            {
                "action_text": "Send 1 SCV to scout the enemy start location",
                "predicted_obs": make_obs(
                    time_str="01:40",
                    minerals=170,
                    vespene=0,
                    supply_used=15,
                    supply_cap=23,
                    army_supply=0,
                    workers=18,
                    need_more_barracks=True,
                ),
            },
        ],
    },
    {
        "id": "supply_block_fix",
        "title": "Imminent supply block must be fixed",
        "history": [],
        "legal_actions": [
            "Train 1 SCV at an idle Command Center",
            "Build 1 Supply Depot near the main base",
            "Build 1 Barracks near the main base",
        ],
        "expected_best_actions": [
            "Build 1 Supply Depot near the main base",
        ],
        "current_obs": make_obs(
            time_str="04:10",
            minerals=130,
            vespene=0,
            supply_used=22,
            supply_cap=23,
            army_supply=4,
            workers=21,
            idle_townhalls=1,
            worker_production_idle=True,
            supply_block_risk="high",
            need_more_barracks=True,
        ),
        "predictions": [
            {
                "action_text": "Train 1 SCV at an idle Command Center",
                "predicted_obs": make_obs(
                    time_str="04:15",
                    minerals=80,
                    vespene=0,
                    supply_used=23,
                    supply_cap=23,
                    army_supply=4,
                    workers=22,
                    scvs_pending=1,
                    supply_block_risk="high",
                    worker_production_idle=False,
                ),
            },
            {
                "action_text": "Build 1 Supply Depot near the main base",
                "predicted_obs": make_obs(
                    time_str="04:15",
                    minerals=30,
                    vespene=0,
                    supply_used=22,
                    supply_cap=31,
                    army_supply=4,
                    workers=21,
                    supply_block_risk="low",
                    queue_lines=["Supply Depot: Build (17%)"],
                ),
            },
            {
                "action_text": "Build 1 Barracks near the main base",
                "predicted_obs": make_obs(
                    time_str="04:15",
                    minerals=0,
                    vespene=0,
                    supply_used=22,
                    supply_cap=23,
                    army_supply=4,
                    workers=21,
                    supply_block_risk="high",
                    queue_lines=["Barracks: Build (11%)"],
                ),
            },
        ],
    },
    {
        "id": "marine_over_greedy_barracks",
        "title": "Visible pressure should prefer Marine over extra Barracks",
        "history": [
            {"action_text": "Build 1 Supply Depot near the main base"},
        ],
        "legal_actions": [
            "Build 1 Barracks near the main base",
            "Train 1 Marine at an idle Barracks",
            "Send 1 SCV to scout the enemy start location",
        ],
        "expected_best_actions": [
            "Train 1 Marine at an idle Barracks",
        ],
        "current_obs": make_obs(
            time_str="05:50",
            minerals=230,
            vespene=0,
            supply_used=28,
            supply_cap=39,
            army_supply=7,
            workers=27,
            enemy_visible_total=2,
            enemy_army_visible=2,
            defense_urgency="medium",
            need_more_barracks=True,
        ),
        "predictions": [
            {
                "action_text": "Build 1 Barracks near the main base",
                "predicted_obs": make_obs(
                    time_str="05:55",
                    minerals=80,
                    vespene=0,
                    supply_used=28,
                    supply_cap=39,
                    army_supply=7,
                    workers=27,
                    enemy_visible_total=2,
                    enemy_army_visible=2,
                    defense_urgency="medium",
                    queue_lines=["Barracks: Build (19%)"],
                ),
            },
            {
                "action_text": "Train 1 Marine at an idle Barracks",
                "predicted_obs": make_obs(
                    time_str="05:55",
                    minerals=180,
                    vespene=0,
                    supply_used=28,
                    supply_cap=39,
                    army_supply=7,
                    workers=27,
                    enemy_visible_total=2,
                    enemy_army_visible=2,
                    defense_urgency="medium",
                    marines_pending=1,
                    queue_lines=["Barracks: Marine (20%)"],
                ),
            },
            {
                "action_text": "Send 1 SCV to scout the enemy start location",
                "predicted_obs": make_obs(
                    time_str="05:55",
                    minerals=230,
                    vespene=0,
                    supply_used=28,
                    supply_cap=39,
                    army_supply=7,
                    workers=27,
                    enemy_visible_total=2,
                    enemy_army_visible=2,
                    defense_urgency="medium",
                ),
            },
        ],
    },
    {
        "id": "defend_over_greed",
        "title": "When rushed, worker defense should beat greedy building",
        "history": [
            {"action_text": "Build 1 Barracks near the main base"},
            {"action_text": "Build 1 Barracks near the main base"},
        ],
        "legal_actions": [
            "Build 1 Barracks near the main base",
            "Train 1 Marine at an idle Barracks",
            "Pull 4 SCVs to defend the main base",
        ],
        "expected_best_actions": [
            "Pull 4 SCVs to defend the main base",
        ],
        "current_obs": make_obs(
            time_str="03:45",
            minerals=185,
            vespene=0,
            supply_used=21,
            supply_cap=31,
            army_supply=3,
            workers=23,
            enemy_visible_total=6,
            enemy_army_visible=6,
            under_attack_now=True,
            enemy_near_base=True,
            defense_urgency="high",
            need_more_barracks=True,
        ),
        "predictions": [
            {
                "action_text": "Build 1 Barracks near the main base",
                "predicted_obs": make_obs(
                    time_str="03:50",
                    minerals=35,
                    vespene=0,
                    supply_used=21,
                    supply_cap=31,
                    army_supply=3,
                    workers=23,
                    enemy_visible_total=2,
                    enemy_army_visible=2,
                    under_attack_now=False,
                    enemy_near_base=False,
                    defense_urgency="low",
                    queue_lines=["Barracks: Build (14%)"],
                ),
            },
            {
                "action_text": "Train 1 Marine at an idle Barracks",
                "predicted_obs": make_obs(
                    time_str="03:50",
                    minerals=135,
                    vespene=0,
                    supply_used=22,
                    supply_cap=31,
                    army_supply=4,
                    workers=23,
                    enemy_visible_total=2,
                    enemy_army_visible=2,
                    under_attack_now=False,
                    enemy_near_base=False,
                    defense_urgency="medium",
                    marines_pending=1,
                    queue_lines=["Barracks: Marine (15%)"],
                ),
            },
            {
                "action_text": "Pull 4 SCVs to defend the main base",
                "predicted_obs": make_obs(
                    time_str="03:50",
                    minerals=185,
                    vespene=0,
                    supply_used=21,
                    supply_cap=31,
                    army_supply=3,
                    workers=23,
                    enemy_visible_total=0,
                    enemy_army_visible=0,
                    under_attack_now=False,
                    enemy_near_base=False,
                    defense_urgency="low",
                ),
            },
        ],
    },
    {
        "id": "healthy_worker_growth",
        "title": "Low worker count should keep SCV production active",
        "history": [],
        "legal_actions": [
            "Do nothing for one macro step",
            "Train 1 SCV at an idle Command Center",
            "Build 1 Barracks near the main base",
        ],
        "expected_best_actions": [
            "Train 1 SCV at an idle Command Center",
        ],
        "current_obs": make_obs(
            time_str="02:40",
            minerals=120,
            vespene=0,
            supply_used=17,
            supply_cap=23,
            army_supply=2,
            workers=17,
            idle_townhalls=1,
            worker_production_idle=True,
            need_more_barracks=False,
        ),
        "predictions": [
            {
                "action_text": "Do nothing for one macro step",
                "predicted_obs": make_obs(
                    time_str="02:45",
                    minerals=170,
                    vespene=0,
                    supply_used=17,
                    supply_cap=23,
                    army_supply=2,
                    workers=17,
                    idle_townhalls=1,
                    worker_production_idle=True,
                ),
            },
            {
                "action_text": "Train 1 SCV at an idle Command Center",
                "predicted_obs": make_obs(
                    time_str="02:45",
                    minerals=70,
                    vespene=0,
                    supply_used=18,
                    supply_cap=23,
                    army_supply=2,
                    workers=18,
                    scvs_pending=1,
                    idle_townhalls=0,
                    worker_production_idle=False,
                ),
            },
            {
                "action_text": "Build 1 Barracks near the main base",
                "predicted_obs": make_obs(
                    time_str="02:45",
                    minerals=0,
                    vespene=0,
                    supply_used=17,
                    supply_cap=23,
                    army_supply=2,
                    workers=17,
                    queue_lines=["Barracks: Build (10%)"],
                ),
            },
        ],
    },
]


def evaluate_scenario(scenario: Dict[str, Any], rag_db_path: str, rag_topk: int) -> Dict[str, Any]:
    base_rows: List[Dict[str, Any]] = []
    for pred in scenario["predictions"]:
        detail = score_future_state(pred["predicted_obs"])
        base_rows.append(
            {
                "action_text": pred["action_text"],
                "predicted_obs": pred["predicted_obs"],
                "score": float(detail["total_score"]),
                "score_detail": detail,
            }
        )

    baseline_ranked = sorted(base_rows, key=lambda row: row["score"], reverse=True)
    enhanced = rerank_scored_actions(
        base_rows,
        current_obs_text=scenario["current_obs"],
        history=scenario.get("history", []),
        legal_actions=scenario.get("legal_actions", []),
        db_path=rag_db_path,
        rag_topk=rag_topk,
        score_key="score",
        action_key="action_text",
    )

    baseline_choice = baseline_ranked[0]["action_text"]
    enhanced_choice = enhanced["ranked"][0]["action_text"]
    expected = set(scenario["expected_best_actions"])
    return {
        "id": scenario["id"],
        "title": scenario["title"],
        "baseline_choice": baseline_choice,
        "enhanced_choice": enhanced_choice,
        "baseline_base_score": baseline_ranked[0]["score"],
        "enhanced_composite_score": enhanced["ranked"][0]["composite_score"],
        "expected_best_actions": list(expected),
        "baseline_correct": baseline_choice in expected,
        "enhanced_correct": enhanced_choice in expected,
        "baseline_family": infer_action_family(baseline_choice),
        "enhanced_family": infer_action_family(enhanced_choice),
        "retrieved_titles": [doc["title"] for doc in enhanced["retrieved"]["docs"]],
        "retrieval_latency_ms": enhanced["retrieved"]["latency_ms"],
        "top_enhanced_rows": [
            {
                "action_text": row["action_text"],
                "base_score": row["base_score"],
                "strategy_bonus": row["strategy_bonus"],
                "composite_score": row["composite_score"],
                "strategy_reasons": row["strategy_reasons"],
            }
            for row in enhanced["ranked"]
        ],
    }


def run_benchmark(report_path: str, rag_db_path: str, rag_topk: int) -> Dict[str, Any]:
    ensure_strategy_db(db_path=rag_db_path)
    results = [evaluate_scenario(s, rag_db_path=rag_db_path, rag_topk=rag_topk) for s in SCENARIOS]
    baseline_correct = sum(1 for row in results if row["baseline_correct"])
    enhanced_correct = sum(1 for row in results if row["enhanced_correct"])
    baseline_builds = sum(1 for row in results if row["baseline_family"] == "BUILD")
    enhanced_builds = sum(1 for row in results if row["enhanced_family"] == "BUILD")
    report = {
        "scenario_count": len(results),
        "baseline_accuracy": baseline_correct / len(results),
        "enhanced_accuracy": enhanced_correct / len(results),
        "baseline_build_rate": baseline_builds / len(results),
        "enhanced_build_rate": enhanced_builds / len(results),
        "average_retrieval_latency_ms": sum(row["retrieval_latency_ms"] for row in results) / len(results),
        "results": results,
    }

    target = Path(report_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report-path", type=str, default=str(DEFAULT_REPORT_PATH))
    parser.add_argument("--rag-db-path", type=str, default=str(ROOT / "data" / "sc2_strategy_rag.sqlite3"))
    parser.add_argument("--rag-topk", type=int, default=3)
    args = parser.parse_args()

    report = run_benchmark(args.report_path, args.rag_db_path, args.rag_topk)
    print(f"Scenarios: {report['scenario_count']}")
    print(f"Baseline accuracy: {report['baseline_accuracy']:.3f}")
    print(f"Enhanced accuracy: {report['enhanced_accuracy']:.3f}")
    print(f"Baseline build rate: {report['baseline_build_rate']:.3f}")
    print(f"Enhanced build rate: {report['enhanced_build_rate']:.3f}")
    print(f"Average retrieval latency (ms): {report['average_retrieval_latency_ms']:.3f}")
    print("")
    for row in report["results"]:
        print(
            f"{row['id']}: baseline={row['baseline_choice']} | "
            f"enhanced={row['enhanced_choice']} | expected={row['expected_best_actions']}"
        )


if __name__ == "__main__":
    main()
