from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sc2_strategy import ensure_strategy_db, retrieve_strategy_docs, rerank_scored_actions


def make_obs(
    *,
    under_attack: bool = False,
    enemy_near_base: bool = False,
    defense_urgency: str = "low",
    need_more_barracks: bool = False,
    army_ready_to_attack: bool = False,
    workers: int = 28,
    army_supply: int = 10,
    time_str: str = "05:00",
) -> str:
    return "\n".join(
        [
            "[Info]",
            f"Race: Terran | Time: {time_str}",
            "",
            "[Resources]",
            "Minerals: 220",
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
            f"EnemyVisibleTotal: {6 if under_attack else 0}",
            "",
            "[Derived Signals]",
            "SupplyBlockRisk: low",
            "WorkerProductionIdle: false",
            f"UnderAttackNow: {str(under_attack)}",
            f"EnemyNearBase: {str(enemy_near_base)}",
            f"EnemyArmyVisible: {6 if under_attack else 0}",
            f"DefenseUrgency: {defense_urgency}",
            "MineralFloatHigh: false",
            "GasFloatHigh: false",
            f"NeedMoreBarracks: {str(need_more_barracks)}",
            f"ArmyReadyToAttack: {str(army_ready_to_attack)}",
            "",
            "[Queue]",
        ]
    ).strip()


class StrategyLayerTests(unittest.TestCase):
    def test_retrieval_returns_relevant_memory(self) -> None:
        db_path = ensure_strategy_db()
        obs = make_obs(under_attack=True, enemy_near_base=True, defense_urgency="high")
        retrieved = retrieve_strategy_docs(obs, legal_actions=["Pull 4 SCVs to defend the main base"], db_path=db_path, topk=2)
        titles = [doc["title"] for doc in retrieved["docs"]]
        self.assertTrue(titles)
        self.assertIn("Defend Before Greed", titles)

    def test_defense_rerank_beats_build(self) -> None:
        obs = make_obs(under_attack=True, enemy_near_base=True, defense_urgency="high", need_more_barracks=True)
        base_rows = [
            {"action_text": "Build 1 Barracks near the main base", "score": 10.0},
            {"action_text": "Pull 4 SCVs to defend the main base", "score": 9.8},
        ]
        reranked = rerank_scored_actions(base_rows, current_obs_text=obs, legal_actions=[row["action_text"] for row in base_rows])
        self.assertEqual(reranked["ranked"][0]["action_text"], "Pull 4 SCVs to defend the main base")

    def test_attack_rerank_beats_build_when_army_is_ready(self) -> None:
        obs = make_obs(army_ready_to_attack=True, army_supply=18, workers=36, need_more_barracks=True, time_str="07:00")
        base_rows = [
            {"action_text": "Build 1 Barracks near the main base", "score": 15.2},
            {"action_text": "Attack the enemy start location with the standing army", "score": 14.7},
        ]
        reranked = rerank_scored_actions(base_rows, current_obs_text=obs, legal_actions=[row["action_text"] for row in base_rows])
        self.assertEqual(reranked["ranked"][0]["action_text"], "Attack the enemy start location with the standing army")


if __name__ == "__main__":
    unittest.main()
