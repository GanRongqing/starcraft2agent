from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sc2_controller import (  # noqa: E402
    PHASE_BUILD_ORDER,
    PHASE_CRISIS_DEFEND,
    activate_attack_push_lock,
    build_controller_summary,
    detect_phase,
    filter_legal_actions,
    make_controller_state,
    register_dispatched_action,
)


class ControllerLayerTests(unittest.TestCase):
    def test_detect_phase_crisis(self) -> None:
        phase = detect_phase(
            {
                "time_seconds": 220,
                "under_attack_now": True,
                "enemy_near_base": True,
                "defense_urgency": "high",
            }
        )
        self.assertEqual(phase, PHASE_CRISIS_DEFEND)

    def test_detect_phase_build_order(self) -> None:
        phase = detect_phase(
            {
                "time_seconds": 90,
                "townhalls": 1,
                "army_supply": 0,
                "under_attack_now": False,
                "enemy_near_base": False,
                "defense_urgency": "low",
            }
        )
        self.assertEqual(phase, PHASE_BUILD_ORDER)

    def test_scout_action_blocked_by_cooldown(self) -> None:
        state = make_controller_state()
        state = register_dispatched_action(
            state,
            action_text="Send 1 SCV to scout the enemy start location",
            step_idx=3,
            context_before={"enemy_visible_total": 0},
            context_after={"enemy_visible_total": 0},
            outcome={"ok": True},
        )
        gate = filter_legal_actions(
            [
                "Send 1 SCV to scout the enemy start location",
                "Train 1 SCV at an idle Command Center",
            ],
            controller_state=state,
            context={
                "time_seconds": 110,
                "under_attack_now": False,
                "enemy_near_base": False,
                "defense_urgency": "low",
                "legal_actions": [],
            },
            step_idx=8,
        )
        self.assertNotIn("Send 1 SCV to scout the enemy start location", gate["filtered_actions"])
        self.assertIn("Train 1 SCV at an idle Command Center", gate["filtered_actions"])

    def test_defend_success_shortens_cooldown(self) -> None:
        state = make_controller_state()
        state = register_dispatched_action(
            state,
            action_text="Pull 4 SCVs to defend the main base",
            step_idx=10,
            context_before={"under_attack_now": True, "enemy_near_base": True},
            context_after={"under_attack_now": False, "enemy_near_base": False},
            outcome={"ok": True},
        )
        entry = state["cooldowns"]["DEFEND_WORKERS"]
        self.assertEqual(entry["blocked_until_step"], 26)

    def test_no_op_suppressed_when_other_actions_exist(self) -> None:
        state = make_controller_state()
        gate = filter_legal_actions(
            [
                "Do nothing for one macro step",
                "Train 1 SCV at an idle Command Center",
            ],
            controller_state=state,
            context={
                "time_seconds": 200,
                "under_attack_now": False,
                "enemy_near_base": False,
                "defense_urgency": "low",
                "legal_actions": [
                    "Do nothing for one macro step",
                    "Train 1 SCV at an idle Command Center",
                ],
            },
            step_idx=5,
        )
        self.assertNotIn("Do nothing for one macro step", gate["filtered_actions"])
        self.assertIn("Train 1 SCV at an idle Command Center", gate["filtered_actions"])

    def test_attack_dispatch_registers_tactical_lock(self) -> None:
        state = make_controller_state()
        state = register_dispatched_action(
            state,
            action_text="Attack the enemy start location with the standing army",
            step_idx=12,
            context_before={
                "time_seconds": 320,
                "army_supply": 14,
                "army_ready_to_attack": True,
                "under_attack_now": False,
                "enemy_near_base": False,
            },
            context_after={
                "time_seconds": 330,
                "army_supply": 12,
                "army_ready_to_attack": True,
                "under_attack_now": False,
                "enemy_near_base": False,
            },
            outcome={"ok": True},
        )
        summary = build_controller_summary(
            state,
            13,
            {
                "time_seconds": 330,
                "army_supply": 12,
                "marine_count": 12,
                "marines_pending": 0,
                "idle_barracks": 0,
                "army_ready_to_attack": True,
                "under_attack_now": False,
                "enemy_near_base": False,
            },
        )
        self.assertEqual(summary["tactical_lock"]["locked_skill"], "attack_push")
        self.assertGreater(summary["tactical_lock"]["remaining_steps"], 0)
        self.assertTrue(summary["tactical_lock"]["intent_committed"])
        self.assertEqual(summary["tactical_lock"]["owner"], "attack_agent")

    def test_attack_tactical_lock_blocks_scout_but_keeps_attack(self) -> None:
        state = make_controller_state()
        state = activate_attack_push_lock(
            state,
            step_idx=12,
            stage="sustain",
            reason="attack_commit_registered",
            context={"marine_count": 6, "marines_pending": 1, "idle_barracks": 1},
        )
        gate = filter_legal_actions(
            [
                "Attack the enemy start location with the standing army",
                "Send 1 SCV to scout the enemy start location",
                "Train 1 SCV at an idle Command Center",
                "Train 1 Marine at a ready Barracks",
            ],
            controller_state=state,
            context={
                "time_seconds": 340,
                "army_supply": 12,
                "marine_count": 6,
                "marines_pending": 1,
                "idle_barracks": 1,
                "supply_left": 2,
                "supply_used": 20,
                "supply_cap": 23,
                "under_attack_now": False,
                "enemy_near_base": False,
                "enemy_army_visible": 0,
                "army_ready_to_attack": True,
            },
            step_idx=14,
        )
        self.assertIn("Attack the enemy start location with the standing army", gate["filtered_actions"])
        self.assertIn("Train 1 Marine at a ready Barracks", gate["filtered_actions"])
        self.assertNotIn("Send 1 SCV to scout the enemy start location", gate["filtered_actions"])
        self.assertNotIn("Train 1 SCV at an idle Command Center", gate["filtered_actions"])

    def test_attack_tactical_lock_overrides_build_order_attack_phase_gate(self) -> None:
        state = make_controller_state()
        state = activate_attack_push_lock(
            state,
            step_idx=6,
            stage="commit_attack",
            reason="attack_commit_registered",
            context={"marine_count": 6, "marines_pending": 1, "idle_barracks": 1},
        )
        gate = filter_legal_actions(
            [
                "Attack the enemy start location with the standing army",
                "Train 1 Marine at an idle Barracks",
            ],
            controller_state=state,
            context={
                "time_seconds": 150,
                "townhalls": 1,
                "army_supply": 6,
                "marine_count": 6,
                "marines_pending": 1,
                "idle_barracks": 1,
                "under_attack_now": False,
                "enemy_near_base": False,
                "army_ready_to_attack": False,
            },
            step_idx=7,
        )
        self.assertIn("Attack the enemy start location with the standing army", gate["filtered_actions"])

    def test_attack_tactical_lock_hard_blocks_scv(self) -> None:
        state = make_controller_state()
        state = activate_attack_push_lock(
            state,
            step_idx=8,
            stage="build_army",
            reason="attack_plan_activated",
            context={"marine_count": 0, "marines_pending": 0, "idle_barracks": 1},
        )
        gate = filter_legal_actions(
            [
                "Train 1 SCV at an idle Command Center",
                "Train 1 Marine at an idle Barracks",
            ],
            controller_state=state,
            context={
                "time_seconds": 220,
                "marine_count": 0,
                "marines_pending": 0,
                "idle_barracks": 1,
                "workers": 15,
                "under_attack_now": False,
                "enemy_near_base": False,
            },
            step_idx=9,
        )
        self.assertNotIn("Train 1 SCV at an idle Command Center", gate["filtered_actions"])
        self.assertIn("Train 1 Marine at an idle Barracks", gate["filtered_actions"])

    def test_attack_tactical_lock_switches_to_attack_base_on_objective_contact(self) -> None:
        state = make_controller_state()
        state = activate_attack_push_lock(
            state,
            step_idx=10,
            stage="commit_attack",
            reason="attack_commit_registered",
            context={"marine_count": 6, "marines_pending": 1, "idle_barracks": 1},
        )
        summary = build_controller_summary(
            state,
            11,
            {
                "time_seconds": 330,
                "marine_count": 6,
                "marines_pending": 1,
                "idle_barracks": 1,
                "army_reached_enemy_base": True,
                "army_near_enemy_base_count": 3,
                "under_attack_now": False,
                "enemy_near_base": False,
                "enemy_army_visible": 0,
            },
        )
        self.assertEqual(summary["tactical_lock"]["committed_substage"], "ATTACK_BASE")

    def test_attack_tactical_lock_does_not_block_followup_attack_commands_with_attack_cooldown(self) -> None:
        state = make_controller_state()
        state = activate_attack_push_lock(
            state,
            step_idx=10,
            stage="sustain",
            reason="attack_commit_registered",
            context={"marine_count": 6, "marines_pending": 1, "idle_barracks": 1},
        )
        state["cooldowns"]["ATTACK_ARMY"] = {
            "action_text": "Rally the standing army toward a forward staging point",
            "blocked_until_step": 30,
            "applied_at_step": 10,
            "ttl": 20,
            "reason": "cooldown_registry_dispatch",
        }
        gate = filter_legal_actions(
            [
                "Push through to the enemy start location with the standing army",
                "Attack visible enemy structures at the enemy base objective with the standing army",
            ],
            controller_state=state,
            context={
                "time_seconds": 340,
                "army_supply": 12,
                "marine_count": 6,
                "marines_pending": 1,
                "idle_barracks": 1,
                "under_attack_now": False,
                "enemy_near_base": False,
                "enemy_army_visible": 0,
                "army_reached_enemy_base": False,
            },
            step_idx=14,
        )
        self.assertIn("Push through to the enemy start location with the standing army", gate["filtered_actions"])
        self.assertIn("Attack visible enemy structures at the enemy base objective with the standing army", gate["filtered_actions"])

    def test_minor_harass_does_not_enable_defend_during_committed_push(self) -> None:
        state = make_controller_state()
        state = activate_attack_push_lock(
            state,
            step_idx=12,
            stage="sustain",
            reason="attack_commit_registered",
            context={"marine_count": 6, "marines_pending": 1, "idle_barracks": 1},
        )
        gate = filter_legal_actions(
            [
                "Attack visible enemy structures at the enemy base objective with the standing army",
                "Pull 4 SCVs to defend the main base",
            ],
            controller_state=state,
            context={
                "time_seconds": 340,
                "army_supply": 12,
                "marine_count": 6,
                "marines_pending": 1,
                "idle_barracks": 1,
                "under_attack_now": True,
                "enemy_near_base": True,
                "enemy_army_visible": 2,
                "army_reached_enemy_base": True,
            },
            step_idx=14,
        )
        self.assertIn("Attack visible enemy structures at the enemy base objective with the standing army", gate["filtered_actions"])
        self.assertNotIn("Pull 4 SCVs to defend the main base", gate["filtered_actions"])

    def test_attack_tactical_lock_aborts_when_base_under_attack(self) -> None:
        state = make_controller_state()
        state = activate_attack_push_lock(
            state,
            step_idx=12,
            stage="sustain",
            reason="attack_commit_registered",
            context={"marine_count": 0, "marines_pending": 0, "idle_barracks": 0},
        )
        summary = build_controller_summary(
            state,
            14,
            {
                "time_seconds": 350,
                "army_supply": 0,
                "marine_count": 0,
                "marines_pending": 0,
                "idle_barracks": 0,
                "under_attack_now": False,
                "enemy_near_base": False,
                "enemy_army_visible": 0,
                "army_ready_to_attack": False,
            },
        )
        self.assertIsNone(summary["tactical_lock"]["locked_skill"])
        self.assertEqual(summary["tactical_lock"]["reason"], "attack_push_aborted_army_wipe_no_reinforcements")


if __name__ == "__main__":
    unittest.main()
