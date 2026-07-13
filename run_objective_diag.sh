#!/usr/bin/env bash
# =============================================================================
# run_objective_diag.sh — Objective-attack hypothesis test presets
#
# Three presets for diagnosing the push_through / attack_base_objective pipeline.
# Original presets (forced/controller/comparison) assume the adapter is already
# running.  New presets (very_easy_forced/very_easy_controller/easy_prod_bias)
# restart the adapter themselves so they can control difficulty.
#
# Usage:
#   bash run_objective_diag.sh forced              # Preset A (easy, existing adapter)
#   bash run_objective_diag.sh controller          # Preset B (easy, existing adapter)
#   bash run_objective_diag.sh comparison          # Preset C (easy, existing adapter)
#   bash run_objective_diag.sh very_easy_forced    # Preset D (restarts adapter → very_easy)
#   bash run_objective_diag.sh very_easy_controller # Preset E (restarts adapter → very_easy)
#   bash run_objective_diag.sh easy_prod_bias      # Preset F (easy + production_biased build)
#   bash run_objective_diag.sh batch               # A+B+C sequentially
# =============================================================================

set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ADAPTER_URL="http://127.0.0.1:9000"
TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
REPORT_DIR="${SCRIPT_DIR}/benchmark_reports"
mkdir -p "${REPORT_DIR}"

# Activate venv so all python calls use the correct environment
source "${SCRIPT_DIR}/.venv/bin/activate"

# ---------------------------------------------------------------------------
# Adapter lifecycle helpers
# ---------------------------------------------------------------------------

wait_for_adapter() {
    # Poll /status until it responds or 90-second timeout expires.
    local deadline=$(( $(date +%s) + 90 ))
    echo "    Waiting for adapter on ${ADAPTER_URL} ..."
    while [[ $(date +%s) -lt ${deadline} ]]; do
        if curl -sf "${ADAPTER_URL}/status" > /dev/null 2>&1; then
            echo "    Adapter ready."
            return 0
        fi
        sleep 2
    done
    echo "ERROR: adapter did not become ready within 90 seconds." >&2
    exit 1
}

restart_adapter() {
    # Usage: restart_adapter <difficulty>  e.g. restart_adapter very_easy
    local DIFFICULTY="${1:-easy}"
    echo "=== Restarting adapter with difficulty=${DIFFICULTY} ==="
    # Kill any existing adapter process (ignore failure if none running)
    pkill -f "serve_burny_adapter.py" 2>/dev/null || true
    sleep 3
    cd "${SCRIPT_DIR}"
    nohup python serve_burny_adapter.py \
        --map AbyssalReefLE \
        --enemy-difficulty "${DIFFICULTY}" \
        > "${REPORT_DIR}/adapter_${DIFFICULTY}_${TIMESTAMP}.log" 2>&1 &
    echo "    Adapter PID=$! launched, waiting for readiness..."
    sleep 10
    wait_for_adapter
}

# ---------------------------------------------------------------------------
# PRESET A — forced_objective_diagnostic
# ---------------------------------------------------------------------------
# Goal: Answer "if we FORCE the system to execute push_through + attack_base,
#        does the army physically reach the enemy base and hit structures?"
#
# Design rationale:
#   - max_steps=200: need ~3 min game time to build army + march across map
#   - forced_commit_threshold=3: attack the moment we have 3 marines
#     (army_ready_to_attack requires supply_army>=3, so 3 marines is the floor)
#   - disable-controller-gate=False: still run controller for tracking, but
#     forced mode uses raw legal actions for selection (bypasses filter)
#   - No LLM/RAG calls — pure deterministic
#
# What it validates:
#   push_through adapter semantics (MOVE to objective) → armies reach base?
#   attack_base adapter semantics (ATTACK structures) → killed_value_structures?
#
# If army_reached_enemy_base=False after 200 steps: problem is in MOVE semantics
# If reached but killed_value_structures=0: problem is in ATTACK struct targeting
# ---------------------------------------------------------------------------
preset_forced() {
    local OUT="${REPORT_DIR}/forced_objective_diag_${TIMESTAMP}.json"
    echo "=== PRESET A: forced_objective_diagnostic ==="
    echo "    max_steps=200 | threshold=3 marines | no LLM/RAG | raw legal actions"
    echo "    Output: ${OUT}"
    cd "${SCRIPT_DIR}"
    python run_local_strategy_eval.py \
        --mode forced_objective_diagnostic \
        --max-steps 200 \
        --forced-commit-threshold 3 \
        --attack-threshold-marines 3 \
        --attack-timing-override-step 60 \
        --attack-timing-override-min 3 \
        --out-trace "${OUT}" \
        --obs-url "${ADAPTER_URL}/obs" \
        --legal-actions-url "${ADAPTER_URL}/legal_actions" \
        --status-url "${ADAPTER_URL}/status" \
        --apply-url "${ADAPTER_URL}/apply"
    echo "=== PRESET A DONE. Key fields to check ==="
    python -c "
import json, sys
data = json.load(open('${OUT}'))
diag = data.get('selection_diagnostics', {})
print(json.dumps({
  'army_reached_enemy_base': data.get('army_reached_enemy_base'),
  'first_enemy_base_contact_step': data.get('first_enemy_base_contact_step'),
  'killed_value_structures': data.get('killed_value_structures'),
  'structure_pressure_steps': data.get('structure_pressure_steps'),
  'attack_mode_counts': data.get('attack_mode_counts'),
  'push_through_selected_steps': diag.get('push_through_selected_steps'),
  'push_through_not_in_adapter_steps': diag.get('push_through_not_in_adapter_steps'),
  'push_through_not_in_adapter_reasons': diag.get('push_through_not_in_adapter_reasons'),
  'attack_base_selected_steps': diag.get('attack_base_selected_steps'),
  'army_ready_to_attack_true_steps': diag.get('army_ready_to_attack_true_steps'),
}, indent=2))
"
}

# ---------------------------------------------------------------------------
# PRESET B — controller_path_validation (attack_package_local)
# ---------------------------------------------------------------------------
# Goal: Keep the full controller/FSM path, but give it a reasonable window.
#       Validate whether the controller correctly routes to push_through/attack_base
#       when the army builds up, WITHOUT the forced bypass.
#
# Design rationale:
#   - max_steps=180: sufficient time for build + attack with controller overhead
#   - attack_threshold_marines=4: commit sooner than default (6), less wait
#   - attack_timing_override_step=180: force commit at ~3-min mark regardless
#   - attack_timing_override_min=3: only needs 3 marines at override time
#   - Controller gate ON: tests whether controller correctly gates actions
#
# What it validates:
#   Does the FSM reach commit_attack/sustain stage?
#   Does it correctly select push_through in PUSH_THROUGH substage?
#   Does committed_substage transition PUSH_THROUGH→ATTACK_BASE?
#
# Compare with Preset A: if A works but B doesn't, problem is in controller gating.
# ---------------------------------------------------------------------------
preset_controller() {
    local OUT="${REPORT_DIR}/controller_path_validation_${TIMESTAMP}.json"
    echo "=== PRESET B: controller_path_validation ==="
    echo "    max_steps=180 | threshold=4 | override@step_180 | controller ON"
    echo "    Output: ${OUT}"
    cd "${SCRIPT_DIR}"
    python run_local_strategy_eval.py \
        --mode attack_package_local \
        --max-steps 180 \
        --attack-threshold-marines 4 \
        --attack-timing-override-step 180 \
        --attack-timing-override-min 3 \
        --out-trace "${OUT}" \
        --obs-url "${ADAPTER_URL}/obs" \
        --legal-actions-url "${ADAPTER_URL}/legal_actions" \
        --status-url "${ADAPTER_URL}/status" \
        --apply-url "${ADAPTER_URL}/apply"
    echo "=== PRESET B DONE. Key fields to check ==="
    python -c "
import json, sys
data = json.load(open('${OUT}'))
diag = data.get('selection_diagnostics', {})
print(json.dumps({
  'army_reached_enemy_base': data.get('army_reached_enemy_base'),
  'first_enemy_base_contact_step': data.get('first_enemy_base_contact_step'),
  'killed_value_structures': data.get('killed_value_structures'),
  'attack_mode_counts': data.get('attack_mode_counts'),
  'committed_attack_substage_counts': data.get('committed_attack_substage_counts'),
  'push_through_eligible_steps': diag.get('push_through_eligible_steps'),
  'push_through_selected_steps': diag.get('push_through_selected_steps'),
  'push_through_not_in_adapter_steps': diag.get('push_through_not_in_adapter_steps'),
  'push_through_not_in_adapter_reasons': diag.get('push_through_not_in_adapter_reasons'),
  'push_through_controller_blocked_steps': diag.get('push_through_controller_blocked_steps'),
  'attack_lock_active_steps': diag.get('attack_lock_active_steps'),
  'defend_interrupt_during_commit_count': diag.get('defend_interrupt_during_commit_count'),
}, indent=2))
"
}

# ---------------------------------------------------------------------------
# PRESET C — regular comparison (attack_package_local, original config)
# ---------------------------------------------------------------------------
# Goal: Baseline-comparable run to see before/after difference with the changes
#       made in this patch (controller eligibility trace, new diagnostics).
#
# Design rationale:
#   - max_steps=150: same ballpark as prior runs
#   - attack_threshold_marines=6: original default
#   - attack_timing_override_step=320: original default (late-game override)
#   - attack_timing_override_min=4: original default
#
# What it validates:
#   Does the existing attack_package_local pipeline, unrestricted, ever reach
#   commit_attack and execute push_through? How often?
#   Compare negative trace counts vs Preset B to see if lower threshold helps.
# ---------------------------------------------------------------------------
preset_comparison() {
    local OUT="${REPORT_DIR}/regular_comparison_${TIMESTAMP}.json"
    echo "=== PRESET C: regular_comparison ==="
    echo "    max_steps=150 | threshold=6 | override@step_320 | original config"
    echo "    Output: ${OUT}"
    cd "${SCRIPT_DIR}"
    python run_local_strategy_eval.py \
        --mode attack_package_local \
        --max-steps 150 \
        --attack-threshold-marines 6 \
        --attack-timing-override-step 320 \
        --attack-timing-override-min 4 \
        --out-trace "${OUT}" \
        --obs-url "${ADAPTER_URL}/obs" \
        --legal-actions-url "${ADAPTER_URL}/legal_actions" \
        --status-url "${ADAPTER_URL}/status" \
        --apply-url "${ADAPTER_URL}/apply"
    echo "=== PRESET C DONE. Key fields to check ==="
    python -c "
import json, sys
data = json.load(open('${OUT}'))
diag = data.get('selection_diagnostics', {})
print(json.dumps({
  'army_reached_enemy_base': data.get('army_reached_enemy_base'),
  'killed_value_structures': data.get('killed_value_structures'),
  'attack_mode_counts': data.get('attack_mode_counts'),
  'committed_attack_substage_counts': data.get('committed_attack_substage_counts'),
  'push_through_eligible_steps': diag.get('push_through_eligible_steps'),
  'push_through_selected_steps': diag.get('push_through_selected_steps'),
  'push_through_not_in_adapter_steps': diag.get('push_through_not_in_adapter_steps'),
  'push_through_not_in_adapter_reasons': diag.get('push_through_not_in_adapter_reasons'),
  'attack_lock_active_steps': diag.get('attack_lock_active_steps'),
}, indent=2))
"
}

# ---------------------------------------------------------------------------
# BATCH — runs A+B+C sequentially (useful for multi-episode batch eval)
# ---------------------------------------------------------------------------
preset_batch() {
    echo "=== Running all three presets sequentially ==="
    preset_forced
    echo ""
    echo "Sleeping 5s before next preset..."
    sleep 5

    preset_controller
    echo ""
    echo "Sleeping 5s before next preset..."
    sleep 5

    preset_comparison
    echo ""
    echo "=== All presets complete ==="
}

# ---------------------------------------------------------------------------
# PRESET D — very_easy_forced
# ---------------------------------------------------------------------------
# Goal: Force army to physically reach enemy base on VeryEasy Zerg.
#       If army_reached_enemy_base is still False here, the problem is in
#       the MOVE semantics / map pathfinding — nothing to do with gating.
#
# Design:
#   - Restarts adapter at very_easy difficulty before each run
#   - forced_commit_threshold=3 (attack as soon as 3 marines up)
#   - production_biased build fallback disabled (standard heuristic is fine
#     vs VeryEasy — Zerg barely attacks back)
#   - max_steps=220: ample time on very_easy to build and march
# ---------------------------------------------------------------------------
preset_very_easy_forced() {
    restart_adapter very_easy
    local OUT="${REPORT_DIR}/very_easy_forced_${TIMESTAMP}.json"
    echo "=== PRESET D: forced_objective_diagnostic @ very_easy ==="
    echo "    max_steps=220 | threshold=3 | production_biased=off"
    echo "    Output: ${OUT}"
    cd "${SCRIPT_DIR}"
    python run_local_strategy_eval.py \
        --mode forced_objective_diagnostic \
        --max-steps 220 \
        --forced-commit-threshold 3 \
        --attack-threshold-marines 3 \
        --attack-timing-override-step 60 \
        --attack-timing-override-min 3 \
        --out-trace "${OUT}" \
        --obs-url "${ADAPTER_URL}/obs" \
        --legal-actions-url "${ADAPTER_URL}/legal_actions" \
        --status-url "${ADAPTER_URL}/status" \
        --apply-url "${ADAPTER_URL}/apply"
    echo "=== PRESET D DONE ==="
    python -c "
import json
data = json.load(open('${OUT}'))
diag = data.get('selection_diagnostics', {})
print(json.dumps({
  'difficulty': 'very_easy',
  'army_reached_enemy_base': data.get('army_reached_enemy_base'),
  'first_enemy_base_contact_step': data.get('first_enemy_base_contact_step'),
  'killed_value_structures': data.get('killed_value_structures'),
  'structure_pressure_steps': data.get('structure_pressure_steps'),
  'attack_mode_counts': data.get('attack_mode_counts'),
  'push_through_selected_steps': diag.get('push_through_selected_steps'),
  'push_through_not_in_adapter_steps': diag.get('push_through_not_in_adapter_steps'),
  'push_through_not_in_adapter_reasons': diag.get('push_through_not_in_adapter_reasons'),
  'attack_base_selected_steps': diag.get('attack_base_selected_steps'),
  'army_ready_to_attack_true_steps': diag.get('army_ready_to_attack_true_steps'),
}, indent=2))
"
}

# ---------------------------------------------------------------------------
# PRESET E — very_easy_controller
# ---------------------------------------------------------------------------
# Goal: Validate full controller path on VeryEasy.  If D works but E doesn't,
#       the controller gating is too conservative for this scenario.
# ---------------------------------------------------------------------------
preset_very_easy_controller() {
    restart_adapter very_easy
    local OUT="${REPORT_DIR}/very_easy_controller_${TIMESTAMP}.json"
    echo "=== PRESET E: controller_path_validation @ very_easy ==="
    echo "    max_steps=200 | threshold=4 | override@step_180,min=3 | controller ON"
    echo "    Output: ${OUT}"
    cd "${SCRIPT_DIR}"
    python run_local_strategy_eval.py \
        --mode attack_package_local \
        --max-steps 200 \
        --attack-threshold-marines 4 \
        --attack-timing-override-step 180 \
        --attack-timing-override-min 3 \
        --out-trace "${OUT}" \
        --obs-url "${ADAPTER_URL}/obs" \
        --legal-actions-url "${ADAPTER_URL}/legal_actions" \
        --status-url "${ADAPTER_URL}/status" \
        --apply-url "${ADAPTER_URL}/apply"
    echo "=== PRESET E DONE ==="
    python -c "
import json
data = json.load(open('${OUT}'))
diag = data.get('selection_diagnostics', {})
print(json.dumps({
  'difficulty': 'very_easy',
  'army_reached_enemy_base': data.get('army_reached_enemy_base'),
  'first_enemy_base_contact_step': data.get('first_enemy_base_contact_step'),
  'killed_value_structures': data.get('killed_value_structures'),
  'attack_mode_counts': data.get('attack_mode_counts'),
  'committed_attack_substage_counts': data.get('committed_attack_substage_counts'),
  'push_through_eligible_steps': diag.get('push_through_eligible_steps'),
  'push_through_selected_steps': diag.get('push_through_selected_steps'),
  'push_through_not_in_adapter_steps': diag.get('push_through_not_in_adapter_steps'),
  'push_through_not_in_adapter_reasons': diag.get('push_through_not_in_adapter_reasons'),
  'push_through_controller_blocked_steps': diag.get('push_through_controller_blocked_steps'),
  'attack_lock_active_steps': diag.get('attack_lock_active_steps'),
}, indent=2))
"
}

# ---------------------------------------------------------------------------
# PRESET F — easy_prod_bias
# ---------------------------------------------------------------------------
# Goal: Test production-biased build path on Easy Zerg (default difficulty).
#       Faster 2-barracks ramp → marines accumulate before Zerg destroys them.
#       No adapter restart — assumes existing easy adapter is running.
#
# If army_reached_enemy_base becomes True with prod_bias but was False without
# it (Presets A/B), the bottleneck is confirmed to be production throughput vs
# Easy Zerg pressure.
# ---------------------------------------------------------------------------
preset_easy_prod_bias() {
    local OUT="${REPORT_DIR}/easy_prod_bias_forced_${TIMESTAMP}.json"
    echo "=== PRESET F: forced_objective_diagnostic @ easy + production_biased build ==="
    echo "    max_steps=220 | threshold=3 | forced-production-bias=ON"
    echo "    Output: ${OUT}"
    cd "${SCRIPT_DIR}"
    python run_local_strategy_eval.py \
        --mode forced_objective_diagnostic \
        --max-steps 220 \
        --forced-commit-threshold 3 \
        --forced-production-bias \
        --attack-threshold-marines 3 \
        --attack-timing-override-step 60 \
        --attack-timing-override-min 3 \
        --out-trace "${OUT}" \
        --obs-url "${ADAPTER_URL}/obs" \
        --legal-actions-url "${ADAPTER_URL}/legal_actions" \
        --status-url "${ADAPTER_URL}/status" \
        --apply-url "${ADAPTER_URL}/apply"
    echo "=== PRESET F DONE ==="
    python -c "
import json
data = json.load(open('${OUT}'))
diag = data.get('selection_diagnostics', {})
print(json.dumps({
  'difficulty': 'easy (production_biased)',
  'army_reached_enemy_base': data.get('army_reached_enemy_base'),
  'first_enemy_base_contact_step': data.get('first_enemy_base_contact_step'),
  'killed_value_structures': data.get('killed_value_structures'),
  'structure_pressure_steps': data.get('structure_pressure_steps'),
  'attack_mode_counts': data.get('attack_mode_counts'),
  'push_through_selected_steps': diag.get('push_through_selected_steps'),
  'push_through_not_in_adapter_steps': diag.get('push_through_not_in_adapter_steps'),
  'push_through_not_in_adapter_reasons': diag.get('push_through_not_in_adapter_reasons'),
  'attack_base_selected_steps': diag.get('attack_base_selected_steps'),
  'army_ready_to_attack_true_steps': diag.get('army_ready_to_attack_true_steps'),
}, indent=2))
"
}

# ---------------------------------------------------------------------------
# PRESET G — transit_very_easy
# ---------------------------------------------------------------------------
# Goal: Validate transit controller on VeryEasy Zerg.  Transit state machine
#       should hold in ASSEMBLE until 6 marines are up, then march.
#       With higher threshold vs Preset D (3→6), more marines should survive
#       the transit and actually contact the enemy base.
#
# Design:
#   - Restarts adapter at very_easy difficulty
#   - assemble_threshold=6 (wait for 6 marines before committing)
#   - production_biased build fallback ON (faster 2-barracks ramp in ASSEMBLE)
#   - forced_commit_threshold=6 (controller commits when transit says MARCHING)
#   - max_steps=220: ample time on very_easy
#
# Key metrics to watch:
#   transit_diagnostics.survivors_on_base_contact    (>0 means army reached)
#   transit_diagnostics.regroup_count                (0 = smoother march path)
#   transit_diagnostics.march_steps                  (how long in transit)
#   army_reached_enemy_base                          (ultimate gate check)
# ---------------------------------------------------------------------------
preset_transit_very_easy() {
    restart_adapter very_easy
    local OUT="${REPORT_DIR}/transit_very_easy_${TIMESTAMP}.json"
    echo "=== PRESET G: transit_controller @ very_easy + prod_bias, threshold=6 ==="
    echo "    max_steps=220 | assemble_threshold=6 | transit=ON | prod_bias=ON"
    echo "    Output: ${OUT}"
    cd "${SCRIPT_DIR}"
    python run_local_strategy_eval.py \
        --mode forced_objective_diagnostic \
        --max-steps 220 \
        --forced-commit-threshold 6 \
        --forced-transit-control \
        --forced-assemble-threshold 6 \
        --forced-production-bias \
        --attack-threshold-marines 6 \
        --attack-timing-override-step 80 \
        --attack-timing-override-min 6 \
        --out-trace "${OUT}" \
        --obs-url "${ADAPTER_URL}/obs" \
        --legal-actions-url "${ADAPTER_URL}/legal_actions" \
        --status-url "${ADAPTER_URL}/status" \
        --apply-url "${ADAPTER_URL}/apply"
    echo "=== PRESET G DONE ==="
    python -c "
import json
data = json.load(open('${OUT}'))
diag = data.get('selection_diagnostics', {})
td = data.get('transit_diagnostics', {}) or {}
print(json.dumps({
  'difficulty': 'very_easy + transit_control',
  'army_reached_enemy_base': data.get('army_reached_enemy_base'),
  'first_enemy_base_contact_step': data.get('first_enemy_base_contact_step'),
  'killed_value_structures': data.get('killed_value_structures'),
  'attack_mode_counts': data.get('attack_mode_counts'),
  'transit_final_stage': td.get('current_transit_stage'),
  'transit_march_steps': td.get('march_steps'),
  'transit_regroup_count': td.get('regroup_count'),
  'transit_survivors_on_base_contact': td.get('survivors_on_base_contact'),
  'transit_abort_reason': td.get('transit_abort_reason'),
  'transit_base_siege_count': td.get('base_siege_during_transit_count'),
  'transit_detour_count': td.get('detour_count'),
  'push_through_selected_steps': diag.get('push_through_selected_steps'),
}, indent=2))
"
}

# ---------------------------------------------------------------------------
# PRESET H — transit_easy
# ---------------------------------------------------------------------------
# Goal: Production scenario — transit controller on Easy Zerg (default).
#       Easy Zerg attacks around step 9-11.  Transit BASE_UNDER_SIEGE decision:
#         if marines >= 4 at attack moment → commit all-in (continue march)
#         if marines < 4 → ORDERLY_RETREAT → rebuild
#       This preset reveals whether the commit threshold is calibrated correctly.
#
# Design:
#   - No adapter restart (assumes easy adapter already running or use existing)
#   - production_biased build fallback ON (ramp speed matters on easy)
#   - assemble_threshold=6 (same as G, cross-comparable)
#   - max_steps=220
# ---------------------------------------------------------------------------
preset_transit_easy() {
    local OUT="${REPORT_DIR}/transit_easy_${TIMESTAMP}.json"
    echo "=== PRESET H: transit_controller @ easy + prod_bias, threshold=6 ==="
    echo "    max_steps=220 | assemble_threshold=6 | transit=ON | prod_bias=ON"
    echo "    Output: ${OUT}"
    cd "${SCRIPT_DIR}"
    python run_local_strategy_eval.py \
        --mode forced_objective_diagnostic \
        --max-steps 220 \
        --forced-commit-threshold 6 \
        --forced-transit-control \
        --forced-assemble-threshold 6 \
        --forced-production-bias \
        --attack-threshold-marines 6 \
        --attack-timing-override-step 120 \
        --attack-timing-override-min 6 \
        --out-trace "${OUT}" \
        --obs-url "${ADAPTER_URL}/obs" \
        --legal-actions-url "${ADAPTER_URL}/legal_actions" \
        --status-url "${ADAPTER_URL}/status" \
        --apply-url "${ADAPTER_URL}/apply"
    echo "=== PRESET H DONE ==="
    python -c "
import json
data = json.load(open('${OUT}'))
diag = data.get('selection_diagnostics', {})
td = data.get('transit_diagnostics', {}) or {}
print(json.dumps({
  'difficulty': 'easy + transit_control + prod_bias',
  'army_reached_enemy_base': data.get('army_reached_enemy_base'),
  'first_enemy_base_contact_step': data.get('first_enemy_base_contact_step'),
  'killed_value_structures': data.get('killed_value_structures'),
  'attack_mode_counts': data.get('attack_mode_counts'),
  'transit_final_stage': td.get('current_transit_stage'),
  'transit_march_steps': td.get('march_steps'),
  'transit_regroup_count': td.get('regroup_count'),
  'transit_orderly_retreat_count': td.get('orderly_retreat_count'),
  'transit_survivors_on_base_contact': td.get('survivors_on_base_contact'),
  'transit_abort_reason': td.get('transit_abort_reason'),
  'transit_base_siege_count': td.get('base_siege_during_transit_count'),
  'transit_regroup_reasons': td.get('regroup_reason_counts'),
  'transit_retreat_reasons': td.get('retreat_reason_counts'),
  'push_through_selected_steps': diag.get('push_through_selected_steps'),
}, indent=2))
"
}

# ---------------------------------------------------------------------------
# PRESET I — transit_easy_baseline
# ---------------------------------------------------------------------------
# Goal: Comparison baseline — same conditions as Preset F (easy + prod_bias)
#       but WITHOUT transit control, so we can directly compare the effect of
#       the transit state machine on army survival and base contact rate.
#
# This runs the same forced_objective_diagnostic path but with transit control
# off and threshold=6 to match the assemble_threshold semantics (i.e. agent
# still won't push until marine_count >= 6 via the forced_commit_threshold).
# ---------------------------------------------------------------------------
preset_transit_easy_baseline() {
    local OUT="${REPORT_DIR}/transit_easy_baseline_${TIMESTAMP}.json"
    echo "=== PRESET I: forced_objective_diagnostic @ easy + prod_bias, threshold=6, NO transit ==="
    echo "    max_steps=220 | forced_commit=6 | transit=OFF | prod_bias=ON"
    echo "    Output: ${OUT}"
    cd "${SCRIPT_DIR}"
    python run_local_strategy_eval.py \
        --mode forced_objective_diagnostic \
        --max-steps 220 \
        --forced-commit-threshold 6 \
        --forced-production-bias \
        --attack-threshold-marines 6 \
        --attack-timing-override-step 120 \
        --attack-timing-override-min 6 \
        --out-trace "${OUT}" \
        --obs-url "${ADAPTER_URL}/obs" \
        --legal-actions-url "${ADAPTER_URL}/legal_actions" \
        --status-url "${ADAPTER_URL}/status" \
        --apply-url "${ADAPTER_URL}/apply"
    echo "=== PRESET I DONE ==="
    python -c "
import json
data = json.load(open('${OUT}'))
diag = data.get('selection_diagnostics', {})
print(json.dumps({
  'difficulty': 'easy (no transit, prod_bias, threshold=6)',
  'army_reached_enemy_base': data.get('army_reached_enemy_base'),
  'first_enemy_base_contact_step': data.get('first_enemy_base_contact_step'),
  'killed_value_structures': data.get('killed_value_structures'),
  'attack_mode_counts': data.get('attack_mode_counts'),
  'push_through_selected_steps': diag.get('push_through_selected_steps'),
  'push_through_not_in_adapter_steps': diag.get('push_through_not_in_adapter_steps'),
  'push_through_not_in_adapter_reasons': diag.get('push_through_not_in_adapter_reasons'),
  'attack_base_selected_steps': diag.get('attack_base_selected_steps'),
}, indent=2))
"
}

# Entry point
PRESET="${1:-forced}"
case "${PRESET}" in
    forced)                preset_forced ;;
    controller)            preset_controller ;;
    comparison)            preset_comparison ;;
    batch)                 preset_batch ;;
    very_easy_forced)      preset_very_easy_forced ;;
    very_easy_controller)  preset_very_easy_controller ;;
    easy_prod_bias)        preset_easy_prod_bias ;;
    transit_very_easy)     preset_transit_very_easy ;;
    transit_easy)          preset_transit_easy ;;
    transit_easy_baseline) preset_transit_easy_baseline ;;
    *)
        echo "Unknown preset: ${PRESET}"
        echo "Usage: $0 [forced|controller|comparison|batch|very_easy_forced|very_easy_controller|easy_prod_bias|transit_very_easy|transit_easy|transit_easy_baseline]"
        exit 1
        ;;
esac
