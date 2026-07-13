from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from run_agent_multiturn_bailian import (
    build_orchestrated_final_prompt,
    build_orchestrated_skills_prompt,
    collect_skill_bundle,
    derive_orchestration_view,
)
from sc2_controller import activate_attack_push_lock, make_controller_state


def make_obs(
    *,
    time_str: str = "05:20",
    under_attack: bool = False,
    enemy_near_base: bool = False,
    army_ready_to_attack: bool = True,
    workers: int = 16,
    army_supply: int = 6,
    marine_count: int = 6,
    barracks_total: int = 2,
    idle_barracks: int = 1,
    target_barracks: int = 2,
    army_ready_to_rally: bool = True,
) -> str:
    return "\n".join(
        [
            "[Info]",
            f"Race: Terran | Enemy Race: Zerg | Time: {time_str}",
            "",
            "[Resources]",
            "Minerals: 240",
            "Vespene: 0",
            "SupplyUsed: 18",
            "SupplyCap: 23",
            "SupplyLeft: 5",
            f"ArmySupply: {army_supply}",
            f"Workers: {workers}",
            "Townhalls: 1",
            "IdleTownhalls: 0",
            "",
            "[Production]",
            "SCVsPending: 0",
            "MarinesPending: 1",
            f"BarracksTotal: {barracks_total}",
            f"IdleBarracks: {idle_barracks}",
            f"MarineCount: {marine_count}",
            "",
            "[Visible Hostiles]",
            "EnemyVisibleTotal: 0",
            "",
            "[Derived Signals]",
            "SupplyBlockRisk: low",
            "WorkerProductionIdle: false",
            f"UnderAttackNow: {str(under_attack)}",
            f"EnemyNearBase: {str(enemy_near_base)}",
            "EnemyArmyVisible: 0",
            "DefenseUrgency: low",
            "MineralFloatHigh: false",
            "GasFloatHigh: false",
            "NeedMoreBarracks: false",
            f"ArmyReadyToAttack: {str(army_ready_to_attack)}",
            f"ArmyReadyToRally: {str(army_ready_to_rally)}",
            f"MarineCount: {marine_count}",
            f"IdleBarracks: {idle_barracks}",
            f"BarracksTotal: {barracks_total}",
            f"TargetBarracks: {target_barracks}",
            "",
            "[Queue]",
        ]
    ).strip()


class OrchestrationViewTests(unittest.TestCase):
    def test_derive_orchestration_view_exposes_attack_skill_view(self) -> None:
        orchestration_view = derive_orchestration_view(
            controller_summary={
                "phase": "aggression",
                "tactical_lock": {"locked_skill": "attack_push", "stage": "rally_forward"},
                "blocked_actions": [],
            },
            context={
                "under_attack_now": False,
                "enemy_near_base": False,
                "need_more_barracks": False,
                "barracks_total": 2,
            },
            legal_actions=[
                "Train 1 Marine at an idle Barracks",
                "Rally the standing army toward a forward staging point",
                "Attack the enemy start location with the standing army",
            ],
            strategy_directive={"primary_goal": "timing_attack"},
            opponent_belief={"likely_strategy": "greedy_or_expanding"},
        )
        self.assertEqual(orchestration_view["active_skill"], "rally_forward")
        self.assertIn("commit_attack", orchestration_view["available_skills"])
        self.assertIn("commit_attack", orchestration_view["recommended_next_skills"])
        blocked_skill_names = [item["name"] for item in orchestration_view["blocked_skills"]]
        self.assertIn("resume_macro", blocked_skill_names)
        self.assertIn("opening_worker_ramp", blocked_skill_names)

    def test_collect_bundle_includes_orchestration_view(self) -> None:
        obs_text = make_obs()
        legal_actions = [
            "Train 1 Marine at an idle Barracks",
            "Rally the standing army toward a forward staging point",
            "Attack the enemy start location with the standing army",
            "Build 1 Supply Depot near the main base",
            "Do nothing for one macro step",
        ]
        controller_state = activate_attack_push_lock(
            make_controller_state(),
            step_idx=12,
            stage="rally_forward",
            reason="test_lock",
            context={
                "time_seconds": 240,
                "marine_count": 4,
                "army_supply": 4,
                "marines_pending": 1,
                "idle_barracks": 1,
            },
        )
        bundle = collect_skill_bundle(
            obs_text=obs_text,
            legal_actions=legal_actions,
            obs_url=None,
            legal_actions_url=None,
            status_url=None,
            status=None,
            history=[],
            controller_state=controller_state,
            step_idx=12,
            rag_db_path=None,
            rag_corpus_path=None,
            reflection_memory_path=None,
            rag_topk=0,
            strategy_directive={"primary_goal": "timing_attack"},
            opponent_belief={"likely_strategy": "greedy_or_expanding"},
            use_controller_gate=True,
        )
        self.assertIn("orchestration_view", bundle)
        self.assertIn("active_skill", bundle["orchestration_view"])
        self.assertIn("available_skills", bundle["orchestration_view"])

    def test_prompts_include_orchestration_view_contract(self) -> None:
        bundle = {
            "observation": make_obs(),
            "legal_actions": [
                "Train 1 Marine at an idle Barracks",
                "Attack the enemy start location with the standing army",
            ],
            "strategy_directive_brief": "Primary goal: timing_attack",
            "opponent_belief_brief": "Likely strategy: greedy_or_expanding",
            "controller": {"phase": "aggression", "blocked_actions": []},
            "orchestration_view": {
                "active_skill": "commit_attack",
                "available_skills": ["commit_attack", "sustain_pressure"],
                "recommended_next_skills": ["commit_attack", "sustain_pressure"],
                "blocked_skills": [],
                "blocked_actions": [],
            },
        }
        ranked = {
            "ranked_candidates": [
                {"action_text": "Attack the enemy start location with the standing army", "score": 12.0},
                {"action_text": "Train 1 Marine at an idle Barracks", "score": 10.0},
            ]
        }
        candidate_prompt = build_orchestrated_skills_prompt(bundle, history=[], topk=2)
        final_prompt = build_orchestrated_final_prompt(bundle, ranked, history=[])
        self.assertIn("orchestration_view", candidate_prompt)
        self.assertIn("\"skill_decision\"", candidate_prompt)
        self.assertIn("continue the active skill", candidate_prompt)
        self.assertIn("orchestration_view", final_prompt)
        self.assertIn("\"skill_decision\"", final_prompt)
        self.assertIn("continue the active skill", final_prompt)


if __name__ == "__main__":
    unittest.main()
