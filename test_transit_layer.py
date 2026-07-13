"""Unit tests for the sc2_transit deterministic transit controller.

Tests focus on state machine transitions, not action selection (which depends
on legal_actions text patterns and is tested implicitly in integration runs).

Run:
    cd /root/sc2agent && source .venv/bin/activate
    python -m pytest test_transit_layer.py -v
"""
import pytest
from sc2_transit import (
    TRANSIT_ASSEMBLE,
    TRANSIT_AT_OBJECTIVE,
    TRANSIT_BASE_UNDER_SIEGE,
    TRANSIT_MARCHING,
    TRANSIT_ORDERLY_RETREAT,
    TRANSIT_REGROUP,
    WP_AT_ENEMY,
    WP_HOME_RALLY,
    WP_MID_TRANSIT,
    WP_NEAR_ENEMY,
    aggregate_transit_diagnostics,
    choose_transit_action,
    make_transit_state,
    step_transit_controller,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def base_ctx(**overrides) -> dict:
    """Return a minimal context dict (all False/0) with optional overrides."""
    ctx = {
        "marine_count": 0,
        "army_reached_enemy_base": False,
        "army_near_enemy_base_count": 0,
        "under_attack_now": False,
        "marines_in_transit": 0,
        "enemy_contact_in_transit": False,
        "enemy_army_visible": 0,
        "marines_pending": 0,
        "idle_barracks": 0,
        "supply_used": 0,
        "supply_cap": 16,
    }
    ctx.update(overrides)
    return ctx


def step(state, **ctx_overrides):
    """Convenience: step state machine with a context built from overrides."""
    ctx = base_ctx(**ctx_overrides)
    return step_transit_controller(state, ctx)


# ---------------------------------------------------------------------------
# 1. ASSEMBLE transitions
# ---------------------------------------------------------------------------

class TestAssembleTransitions:
    def test_stays_assemble_below_threshold(self):
        state = make_transit_state(assemble_threshold=6)
        new_state, diag = step(state, marine_count=5)
        assert new_state["transit_stage"] == TRANSIT_ASSEMBLE
        assert diag["stage_changed"] is False

    def test_transitions_to_marching_at_threshold(self):
        state = make_transit_state(assemble_threshold=6)
        new_state, diag = step(state, marine_count=6)
        assert new_state["transit_stage"] == TRANSIT_MARCHING
        assert diag["stage_changed"] is True
        assert "6" in diag["transition_reason"]

    def test_transitions_to_marching_when_forced(self):
        state = make_transit_state(assemble_threshold=6)
        ctx = base_ctx(marine_count=2)
        new_state, diag = step_transit_controller(state, ctx, army_committed=True)
        assert new_state["transit_stage"] == TRANSIT_MARCHING
        assert new_state["was_marching_this_episode"] is True
        assert "forced" in diag["transition_reason"]


# ---------------------------------------------------------------------------
# 2. MARCHING transitions
# ---------------------------------------------------------------------------

class TestMarchingTransitions:
    def _marching_state(self, threshold=6):
        """Get a state already in MARCHING."""
        state = make_transit_state(assemble_threshold=threshold)
        state, _ = step(state, marine_count=threshold)   # ASSEMBLE → MARCHING
        assert state["transit_stage"] == TRANSIT_MARCHING
        return state

    def test_stay_marching_no_threat(self):
        state = self._marching_state()
        new_state, diag = step(state, marine_count=6, marines_in_transit=6)
        assert new_state["transit_stage"] == TRANSIT_MARCHING

    def test_transitions_to_at_objective(self):
        state = self._marching_state()
        new_state, diag = step(state, marine_count=6, army_reached_enemy_base=True)
        assert new_state["transit_stage"] == TRANSIT_AT_OBJECTIVE
        assert new_state["survivors_on_base_contact"] == 6
        assert "army_reached_enemy_base" in diag["transition_reason"]

    def test_transitions_to_regroup_on_wipe(self):
        state = self._marching_state()
        new_state, diag = step(state, marine_count=0)
        assert new_state["transit_stage"] == TRANSIT_REGROUP
        assert new_state["regroup_count"] == 1
        assert "wiped_in_transit" in diag["transition_reason"]

    def test_siege_large_force_commits_all_in(self):
        """If marine_count >= base_commit_threshold AND under_attack → BASE_UNDER_SIEGE."""
        state = self._marching_state(threshold=6)
        # base_commit_threshold is now max(1, 6//4)=1; any non-zero marching force commits.
        new_state, diag = step(state, marine_count=5, under_attack_now=True)
        assert new_state["transit_stage"] == TRANSIT_BASE_UNDER_SIEGE
        assert new_state["base_siege_during_transit_count"] == 1
        assert "committed_all_in" in diag["transition_reason"]

    def test_siege_small_force_orderly_retreat(self):
        """If marine_count < base_commit_threshold AND under_attack → ORDERLY_RETREAT."""
        state = self._marching_state(threshold=8)
        # base_commit_threshold is now max(1, 8//4)=2; use 1 marine (below threshold)
        new_state, diag = step(state, marine_count=1, under_attack_now=True)
        assert new_state["transit_stage"] == TRANSIT_ORDERLY_RETREAT
        assert new_state["orderly_retreat_count"] == 1

    def test_force_weakened_in_transit_no_threat(self):
        """If marine_count < 2 AND no threat AND not near enemy → REGROUP."""
        state = self._marching_state(threshold=6)
        # force_weakened threshold is now 2 (fires when marine_count < 2, i.e. exactly 1)
        # 2 marines should now keep marching (2 < 2 = False)
        new_state_2, _ = step(state, marine_count=2, under_attack_now=False, army_near_enemy_base_count=0)
        assert new_state_2["transit_stage"] == TRANSIT_MARCHING, "2 marines should keep marching"
        # 1 marine should trigger regroup
        new_state_1, diag = step(state, marine_count=1, under_attack_now=False, army_near_enemy_base_count=0)
        assert new_state_1["transit_stage"] == TRANSIT_REGROUP
        assert new_state_1["regroup_count"] == 1
        assert "force_weakened_in_transit" in diag["transition_reason"]

    def test_force_weakened_NOT_fire_when_near_enemy(self):
        """force_weakened should NOT trigger if army is already near enemy base."""
        state = self._marching_state(threshold=6)
        # 2 marines, no attack but near enemy — commit the push, don't REGROUP
        new_state, diag = step(state, marine_count=2, under_attack_now=False, army_near_enemy_base_count=2)
        # Should stay MARCHING (near enemy, continue push)
        assert new_state["transit_stage"] == TRANSIT_MARCHING

    def test_force_weakened_NOT_fire_on_threshold_boundary(self):
        """force_weakened threshold is now 2; 2+ marines should NOT trigger."""
        state = self._marching_state(threshold=6)
        # 3 marines, no attack — 3 is NOT < 2, so no force-weakened trigger
        new_state, diag = step(state, marine_count=3, under_attack_now=False, army_near_enemy_base_count=0)
        assert new_state["transit_stage"] == TRANSIT_MARCHING
        # 2 marines also should NOT trigger (2 < 2 = False)
        state2 = self._marching_state(threshold=6)
        new_state2, _ = step(state2, marine_count=2, under_attack_now=False, army_near_enemy_base_count=0)
        assert new_state2["transit_stage"] == TRANSIT_MARCHING

    def test_medium_threat_logs_detour_stays_marching(self):
        state = self._marching_state()
        new_state, diag = step(
            state,
            marine_count=6,
            enemy_army_visible=2,
            enemy_contact_in_transit=True,
            marines_in_transit=6,
        )
        assert new_state["transit_stage"] == TRANSIT_MARCHING
        assert new_state["detour_count"] == 1
        assert new_state["enemy_contact_during_transit_steps"] == 1
        assert diag["is_detour_step"] is True

    def test_march_steps_incremented(self):
        state = self._marching_state()
        for _ in range(3):
            state, _ = step(state, marine_count=6)
        assert state["march_steps"] == 3


# ---------------------------------------------------------------------------
# 3. BASE_UNDER_SIEGE transitions
# ---------------------------------------------------------------------------

class TestBaseUnderSiegeTransitions:
    def _siege_state(self):
        """Get state into BASE_UNDER_SIEGE (large force commits all-in)."""
        state = make_transit_state(assemble_threshold=6)
        state, _ = step(state, marine_count=6)   # ASSEMBLE → MARCHING
        state, _ = step(state, marine_count=5, under_attack_now=True)  # → BASE_UNDER_SIEGE
        assert state["transit_stage"] == TRANSIT_BASE_UNDER_SIEGE
        return state

    def test_returns_to_marching_threat_passes(self):
        state = self._siege_state()
        new_state, diag = step(state, marine_count=5, under_attack_now=False)
        assert new_state["transit_stage"] == TRANSIT_MARCHING
        assert "threat_passed" in diag["transition_reason"]

    def test_transitions_to_objective_when_army_arrives(self):
        state = self._siege_state()
        new_state, diag = step(state, marine_count=4, army_reached_enemy_base=True)
        assert new_state["transit_stage"] == TRANSIT_AT_OBJECTIVE
        assert new_state["survivors_on_base_contact"] == 4

    def test_transitions_to_regroup_on_wipe(self):
        state = self._siege_state()
        new_state, diag = step(state, marine_count=0)
        assert new_state["transit_stage"] == TRANSIT_REGROUP
        assert new_state["regroup_count"] >= 1


# ---------------------------------------------------------------------------
# 4. AT_OBJECTIVE transitions
# ---------------------------------------------------------------------------

class TestAtObjectiveTransitions:
    def _at_objective_state(self):
        state = make_transit_state(assemble_threshold=4)
        state, _ = step(state, marine_count=4)   # → MARCHING
        state, _ = step(state, marine_count=4, army_reached_enemy_base=True)  # → AT_OBJECTIVE
        assert state["transit_stage"] == TRANSIT_AT_OBJECTIVE
        return state

    def test_stays_at_objective_while_army_present(self):
        state = self._at_objective_state()
        new_state, diag = step(state, marine_count=3, army_reached_enemy_base=True)
        assert new_state["transit_stage"] == TRANSIT_AT_OBJECTIVE

    def test_regroups_when_army_wiped_at_objective(self):
        state = self._at_objective_state()
        # army_reached becomes False once army is dead (it was just True because they got there)
        new_state, diag = step(state, marine_count=0, army_reached_enemy_base=False)
        assert new_state["transit_stage"] == TRANSIT_REGROUP
        assert "wiped_at_objective" in diag["transition_reason"]


# ---------------------------------------------------------------------------
# 5. REGROUP transitions
# ---------------------------------------------------------------------------

class TestRegroupTransitions:
    def _regroup_state(self, threshold=6):
        state = make_transit_state(assemble_threshold=threshold)
        state["transit_stage"] = TRANSIT_REGROUP  # force directly
        return state

    def test_stays_regroup_below_threshold(self):
        state = self._regroup_state(threshold=6)
        new_state, _ = step(state, marine_count=5)
        assert new_state["transit_stage"] == TRANSIT_REGROUP

    def test_advances_to_assemble_at_threshold(self):
        state = self._regroup_state(threshold=6)
        new_state, diag = step(state, marine_count=6)
        assert new_state["transit_stage"] == TRANSIT_ASSEMBLE
        assert "regroup_done" in diag["transition_reason"]


# ---------------------------------------------------------------------------
# 6. ORDERLY_RETREAT transitions
# ---------------------------------------------------------------------------

class TestOrderlyRetreatTransitions:
    def _retreat_state(self):
        state = make_transit_state(assemble_threshold=6)
        state["transit_stage"] = TRANSIT_ORDERLY_RETREAT
        return state

    def test_stays_retreat_while_under_attack(self):
        state = self._retreat_state()
        new_state, _ = step(state, marine_count=3, under_attack_now=True)
        assert new_state["transit_stage"] == TRANSIT_ORDERLY_RETREAT

    def test_transitions_to_regroup_when_threat_passes(self):
        state = self._retreat_state()
        new_state, diag = step(state, marine_count=3, under_attack_now=False)
        assert new_state["transit_stage"] == TRANSIT_REGROUP
        assert "orderly_retreat_complete" in diag["transition_reason"]

    def test_transitions_to_regroup_on_wipe(self):
        state = self._retreat_state()
        new_state, diag = step(state, marine_count=0, under_attack_now=True)
        assert new_state["transit_stage"] == TRANSIT_REGROUP


# ---------------------------------------------------------------------------
# 7. Waypoint inference
# ---------------------------------------------------------------------------

class TestWaypointInference:
    def test_home_rally_when_assembling(self):
        state = make_transit_state()
        _, diag = step(state, marine_count=2)
        assert diag["current_waypoint_id"] == WP_HOME_RALLY

    def test_mid_transit_when_marching_with_no_near_count(self):
        state = make_transit_state(assemble_threshold=4)
        state, _ = step(state, marine_count=4)   # → MARCHING
        _, diag = step(state, marine_count=4, marines_in_transit=4)
        assert diag["current_waypoint_id"] == WP_MID_TRANSIT

    def test_near_enemy_when_army_near_count_ge_1(self):
        state = make_transit_state(assemble_threshold=4)
        state, _ = step(state, marine_count=4)
        _, diag = step(state, marine_count=4, army_near_enemy_base_count=2)
        assert diag["current_waypoint_id"] == WP_NEAR_ENEMY

    def test_at_enemy_when_army_reached(self):
        state = make_transit_state(assemble_threshold=4)
        state, _ = step(state, marine_count=4)
        state, _ = step(state, marine_count=4, army_reached_enemy_base=True)
        assert state["current_waypoint_id"] == WP_AT_ENEMY


# ---------------------------------------------------------------------------
# 8. Aggregate diagnostics
# ---------------------------------------------------------------------------

class TestAggregateDiagnostics:
    def test_aggregate_reflects_cumulative_counts(self):
        state = make_transit_state(assemble_threshold=4)
        state, _ = step(state, marine_count=4)   # → MARCHING
        state, _ = step(state, marine_count=0)   # → REGROUP, regroup_count=1
        agg = aggregate_transit_diagnostics(state)
        assert agg["regroup_count"] == 1
        assert agg["was_marching_this_episode"] is True
        assert agg["transit_abort_reason"] == "army_wiped_in_transit"

    def test_survivors_on_base_contact_tracks_correctly(self):
        state = make_transit_state(assemble_threshold=4)
        state, _ = step(state, marine_count=4)
        state, _ = step(state, marine_count=3, army_reached_enemy_base=True)
        agg = aggregate_transit_diagnostics(state)
        assert agg["survivors_on_base_contact"] == 3

    def test_base_contact_after_regroup_flag(self):
        state = make_transit_state(assemble_threshold=4)
        # Full cycle: ASSEMBLE → MARCHING → REGROUP → ASSEMBLE → MARCHING → AT_OBJECTIVE
        state, _ = step(state, marine_count=4)          # → MARCHING
        state, _ = step(state, marine_count=0)          # → REGROUP (regroup_count=1)
        state, _ = step(state, marine_count=4)          # → ASSEMBLE
        state, _ = step(state, marine_count=4)          # → MARCHING again
        state, _ = step(state, marine_count=4, army_reached_enemy_base=True)  # → AT_OBJECTIVE
        agg = aggregate_transit_diagnostics(state)
        assert agg["base_contact_after_regroup"] is True
        assert agg["survivors_on_base_contact"] == 4


# ---------------------------------------------------------------------------
# 9. Action selector smoke tests
# ---------------------------------------------------------------------------

class TestChooseTransitAction:
    def test_assemble_returns_none(self):
        state = make_transit_state()   # ASSEMBLE
        result = choose_transit_action(state, base_ctx(marine_count=3), [])
        assert result is None

    def test_marching_selects_push_through(self):
        state = make_transit_state(assemble_threshold=4)
        state, _ = step(state, marine_count=4)  # → MARCHING
        legal = [
            "Push through to the enemy start location with the standing army",
            "Train 1 Marine at an idle Barracks",
        ]
        result = choose_transit_action(state, base_ctx(marine_count=4), legal)
        assert result is not None
        assert "push through" in result["action_text"].lower()

    def test_marching_falls_back_to_none_when_no_push(self):
        state = make_transit_state(assemble_threshold=4)
        state, _ = step(state, marine_count=4)
        legal = ["Train 1 Marine at an idle Barracks"]
        result = choose_transit_action(state, base_ctx(marine_count=4), legal)
        assert result is None  # defers to build fallback

    def test_regroup_returns_none(self):
        state = make_transit_state()
        state["transit_stage"] = TRANSIT_REGROUP
        result = choose_transit_action(state, base_ctx(marine_count=2), [])
        assert result is None

    def test_orderly_retreat_selects_defend_if_available(self):
        state = make_transit_state()
        state["transit_stage"] = TRANSIT_ORDERLY_RETREAT
        legal = [
            "Pull 4 SCVs to defend the main base",
            "Train 1 Marine at an idle Barracks",
        ]
        result = choose_transit_action(state, base_ctx(marine_count=2), legal)
        assert result is not None
        assert result["action_type"] == "DEFEND"
