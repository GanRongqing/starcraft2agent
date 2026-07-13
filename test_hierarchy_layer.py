from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sc2_hierarchy import (
    apply_hierarchy_rerank,
    heuristic_opponent_belief,
    heuristic_strategy_directive,
)
from sc2_strategy import append_reflection_lessons, retrieve_strategy_docs


def make_obs(
    *,
    under_attack: bool = False,
    enemy_near_base: bool = False,
    defense_urgency: str = "low",
    army_ready_to_attack: bool = False,
    workers: int = 28,
    army_supply: int = 10,
    time_str: str = "05:00",
    enemy_visible_total: int = 0,
    hostiles: list[str] | None = None,
) -> str:
    hostile_lines = hostiles if hostiles is not None else []
    if not hostile_lines and enemy_visible_total > 0:
        hostile_lines = [f"- EnemyUnit{i}" for i in range(enemy_visible_total)]
    return "\n".join(
        [
            "[Info]",
            f"Race: Terran | Enemy Race: Zerg | Time: {time_str}",
            "",
            "[Resources]",
            "Minerals: 320",
            "Vespene: 0",
            "SupplyUsed: 26",
            "SupplyCap: 39",
            "SupplyLeft: 13",
            f"ArmySupply: {army_supply}",
            f"Workers: {workers}",
            "Townhalls: 1",
            "IdleTownhalls: 0",
            "",
            "[Production]",
            "SCVsPending: 0",
            "MarinesPending: 0",
            "",
            "[Visible Hostiles]",
            f"EnemyVisibleTotal: {enemy_visible_total}",
            *hostile_lines,
            "",
            "[Derived Signals]",
            "SupplyBlockRisk: low",
            "WorkerProductionIdle: false",
            f"UnderAttackNow: {str(under_attack)}",
            f"EnemyNearBase: {str(enemy_near_base)}",
            f"EnemyArmyVisible: {enemy_visible_total}",
            f"DefenseUrgency: {defense_urgency}",
            "MineralFloatHigh: false",
            "GasFloatHigh: false",
            "NeedMoreBarracks: false",
            f"ArmyReadyToAttack: {str(army_ready_to_attack)}",
            "",
            "[Queue]",
        ]
    ).strip()


class HierarchyLayerTests(unittest.TestCase):
    def test_opponent_belief_detects_early_pressure(self) -> None:
        obs = make_obs(
            under_attack=True,
            enemy_near_base=True,
            defense_urgency="high",
            enemy_visible_total=6,
            hostiles=["- Zergling", "- Zergling", "- Queen"],
        )
        belief = heuristic_opponent_belief(obs, step_idx=3)
        self.assertEqual(belief["likely_strategy"], "early_pressure")
        self.assertEqual(belief["threat_window"], "immediate")

    def test_strategy_directive_prefers_timing_attack_when_army_ready(self) -> None:
        obs = make_obs(army_ready_to_attack=True, army_supply=18, workers=34, time_str="07:00")
        directive = heuristic_strategy_directive(
            obs,
            current_phase="aggression",
            opponent_belief={"likely_strategy": "greedy_or_expanding"},
            step_idx=12,
        )
        self.assertEqual(directive["primary_goal"], "timing_attack")
        self.assertIn("ATTACK", directive["preferred_families"])

    def test_hierarchy_rerank_boosts_attack_under_timing_attack(self) -> None:
        rows = [
            {"action_text": "Build 1 Barracks near the main base", "composite_score": 12.0},
            {"action_text": "Attack the enemy start location with the standing army", "composite_score": 11.5},
        ]
        ranked = apply_hierarchy_rerank(
            rows,
            directive={
                "primary_goal": "timing_attack",
                "preferred_families": ["ATTACK", "TRAIN"],
                "avoid_families": ["NO_OP"],
            },
            opponent_belief={"likely_strategy": "greedy_or_expanding"},
            context={"army_ready_to_attack": True, "enemy_visible_total": 1},
        )
        self.assertEqual(ranked[0]["action_text"], "Attack the enemy start location with the standing army")
        self.assertGreater(ranked[0]["hierarchy_bonus"], 0.0)

    def test_reflection_lessons_are_written_into_rag(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            memory_path = Path(tmpdir) / "reflection.jsonl"
            db_path = Path(tmpdir) / "rag.sqlite3"
            lessons = [
                {
                    "title": "Test Reflection Lesson",
                    "content": "When mineral spending is low, favor marine production over passive macro drift.",
                    "tags": ["reflection", "marine", "tempo"],
                    "metadata": {
                        "trigger": "Low spend efficiency in mid game.",
                        "boost_families": ["TRAIN"],
                        "penalize_families": ["NO_OP"],
                        "boost": 2.2,
                        "penalty": 2.0,
                    },
                }
            ]
            append_reflection_lessons(
                lessons,
                memory_path=str(memory_path),
                db_path=str(db_path),
            )
            retrieved = retrieve_strategy_docs(
                "Low spend efficiency. Marine production is needed to convert minerals into tempo.",
                legal_actions=["Train 1 Marine at an idle Barracks"],
                db_path=str(db_path),
                reflection_memory_path=str(memory_path),
                topk=3,
            )
            titles = [doc["title"] for doc in retrieved["docs"]]
            self.assertIn("Test Reflection Lesson", titles)


if __name__ == "__main__":
    unittest.main()
