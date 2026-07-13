from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from run_local_strategy_eval import _choose_attack_fsm_action
from sc2_controller import activate_attack_push_lock, make_controller_state


class AttackFSMLayerTests(unittest.TestCase):
    def test_build_army_hands_off_to_attack_agent_when_rally_available(self) -> None:
        controller_state = activate_attack_push_lock(
            make_controller_state(),
            step_idx=8,
            stage="build_army",
            reason="test_lock",
            context={
                "marine_count": 3,
                "marines_pending": 1,
                "idle_barracks": 1,
            },
        )
        decision = _choose_attack_fsm_action(
            [
                "Train 1 Marine at an idle Barracks",
                "Rally the standing army toward a forward staging point",
            ],
            context={
                "marine_count": 3,
                "marines_pending": 1,
                "idle_barracks": 1,
                "time_seconds": 230,
                "supply_used": 16,
                "supply_cap": 23,
                "workers": 15,
                "under_attack_now": False,
            },
            controller_state=controller_state,
            history=[
                {"action_text": "Train 1 Marine at an idle Barracks"},
                {"action_text": "Train 1 Marine at an idle Barracks"},
            ],
        )
        self.assertIsNotNone(decision)
        self.assertEqual(decision.get("selected_agent"), "attack_agent")
        self.assertIn("Rally the standing army", str(decision.get("action_text", "")))
        self.assertIn(str(decision.get("handoff_reason", "")), {"early_handoff_ready", "break_build_loop"})

    def test_rally_forward_uses_configured_commit_threshold(self) -> None:
        controller_state = activate_attack_push_lock(
            make_controller_state(),
            step_idx=12,
            stage="rally_forward",
            reason="test_lock",
            context={
                "marine_count": 6,
                "marines_pending": 1,
                "idle_barracks": 1,
            },
        )
        decision = _choose_attack_fsm_action(
            [
                "Train 1 Marine at an idle Barracks",
                "Attack the enemy start location with the standing army",
            ],
            context={
                "marine_count": 6,
                "marines_pending": 1,
                "idle_barracks": 1,
                "time_seconds": 250,
                "supply_used": 18,
                "supply_cap": 23,
                "workers": 16,
            },
            controller_state=controller_state,
            history=[{"action_text": "Rally the standing army toward a forward staging point"}],
        )
        self.assertIsNotNone(decision)
        self.assertIn("Attack the enemy start location", str(decision.get("action_text", "")))
        self.assertEqual(decision.get("selected_agent"), "attack_agent")
        self.assertTrue(bool(decision.get("commit_latched")))


if __name__ == "__main__":
    unittest.main()
