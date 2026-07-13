# SC2 Agent Repo Audit and Detailed Guide

## Purpose

This document records a full audit of the `sc2agent` repository as of `2026-05-16`.
It serves four goals:

1. Confirm that all relevant `sc2agent` project assets have been gathered into this repo.
2. Explain what is inside the repo and how the pieces fit together.
3. Record what was intentionally excluded from version control.
4. Provide a practical index for future development, evaluation, and reporting.

## Audit Summary

### Included in the Repo

The repository now includes all of the following project-relevant asset groups:

- Core runtime and agent logic
  - `serve_burny_adapter.py`
  - `run_agent_multiturn_bailian.py`
  - `run_local_strategy_eval.py`
  - `sc2_controller.py`
  - `sc2_strategy.py`
  - `sc2_hierarchy.py`
  - `sc2_transit.py`
  - `sc2_state_workspace.py`

- Architecture and design documentation
  - `SYSTEM_ARCHITECTURE.md`
  - `SC2_ARCHITECTURE_STATE_CENTRIC_ZH.mmd`
  - `SC2_ARCHITECTURE_STATE_CENTRIC_ZH.svg`
  - `sc2agent_architecture.mmd`
  - `sc2agent_architecture.svg`
  - `CURRENT_ARCH_SUMMARY_300_ZH.md`

- Benchmark and experiment assets
  - `benchmark_infiagent_state_externalization.py`
  - `plot_infiagent_state_benchmark.py`
  - `benchmark_reports/infiagent_state_benchmark.{json,md,png,svg}`
  - existing April 2026 benchmark figures and reports

- Diagnostics framework and outputs
  - `diagnostics/`
  - `diagnostics/results/`

- Operational and user-facing docs
  - `README_DOCUMENTATION.md`
  - `QUICKSTART.md`
  - `API_GUIDE.md`
  - `PARAMETER_OPTIMIZATION_LOG.md`

- Imported external notes that were previously outside the repo
  - `notes/sc2agent-win-strategy.md`
  - `notes/sc2agent_mechanics.md`

### Intentionally Excluded

The audit found a few SC2-related or environment-related files outside the repo that were intentionally not versioned:

- StarCraft II game binaries and installation files
  - Example: `/root/StarCraftII/...`
  - Reason: external runtime dependency, not repository source

- Editor-generated memory/cache artifacts
  - Example: VS Code / Copilot workspace storage
  - Reason: tool-specific metadata, not canonical project source

- Python environment and cache directories
  - `.venv/`
  - `__pycache__/`
  - `.pytest_cache/`
  - Reason: reproducible local artifacts, not source assets

- Runtime workspaces and transient traces covered by `.gitignore`
  - `workspaces/`
  - `trace_*.json`
  - `result_*.json`
  - Reason: run-specific outputs, not stable project assets

## Repo Structure

### 1. Core Agent Runtime

- `run_agent_multiturn_bailian.py`
  - Main multi-turn agent entrypoint
  - Supports standard, skills, and strict-skills modes
  - Now uses `workspace snapshot first` prompt routing

- `run_local_strategy_eval.py`
  - Local evaluation runner
  - Useful for tactical regression testing and threshold experiments

- `serve_burny_adapter.py`
  - Environment adapter around the SC2 runtime
  - Exposes observation, legal actions, status, apply, and reset surfaces

### 2. Decision Layers

- `sc2_controller.py`
  - Hard-rule gatekeeper
  - Phase detection, cooldown handling, tactical locks, action filtering

- `sc2_strategy.py`
  - Compact context extraction
  - Local retrieval / RAG
  - Strategic reranking
  - Reflection memory integration

- `sc2_hierarchy.py`
  - Opponent belief inference
  - Strategy directive inference
  - Hierarchy-aware reranking bonuses

- `sc2_transit.py`
  - Deterministic transit state machine for committed pushes
  - March / regroup / siege / retreat staging

### 3. Persistent State Layer

- `sc2_state_workspace.py`
  - Adds InfiAgent-style externalized state
  - Persists:
    - `current_state.json`
    - `current_state.md`
    - per-step pre/post snapshots
    - action history journal
    - step events journal
  - Supports loading recent history and current snapshot text back into the policy loop

### 4. Benchmarking and Visualization

- `benchmark_infiagent_state_externalization.py`
  - Measures prompt footprint and online latency for state-centric prompting

- `plot_infiagent_state_benchmark.py`
  - Produces a presentation-ready benchmark chart

- `benchmark_reports/`
  - Stores generated benchmark reports and figures

### 5. Diagnostics

- `diagnostics/run_decision_diagnostics.py`
  - Diagnostic runner

- `diagnostics/policy_backends.py`
  - Backend abstraction for evaluation backends

- `diagnostics/prompt_profiles.py`
  - Prompt profile templates

- `diagnostics/obs_profiles.py`
  - Observation profile definitions

- `diagnostics/metrics.py`
  - Metrics utilities for scoring and summarization

## Architecture Status

The current architecture is best described as:

`SC2 Env -> Adapter -> Controller / Strategy / Hierarchy -> Action`

with an additional persistent side-channel:

`Workspace State <-> Runner`

Key architectural properties:

- Environment truth remains in the adapter and SC2 runtime.
- Long-horizon agent state is now externalized to the workspace.
- Prompt construction is state-centric rather than purely history-centric.
- Controller logic still enforces hard safety and tactical rules.
- Retrieval, hierarchy, and world model scoring remain plug-in enhancements.

## State-Centric Upgrade Status

The project previously had only partial state externalization.
The repo now contains a fuller implementation:

- Workspace persistence is active in the main multi-turn runner.
- Policy prompt generation reads `current_state.md` first.
- Skills mode and strict-skills mode also receive the snapshot.
- World-model prompts include the authoritative state snapshot.

This means the project has moved from:

- `hierarchical + retrieval-augmented agent`

to:

- `hierarchical + retrieval-augmented + state-externalized agent`

## Imported External Notes

Two project-relevant notes were found outside the repo in editor memory storage and imported into `notes/`:

- `notes/sc2agent-win-strategy.md`
  - Winning strategy notes from early successful marine-rush experiments

- `notes/sc2agent_mechanics.md`
  - Concise system-mechanics summary of legal actions and transit behavior

These are included as historical engineering notes, not as canonical specifications.

## Validation Performed

### Syntax Validation

The following were compiled successfully with `python3 -m py_compile` during audit:

- core runners
- controller / transit / workspace modules
- benchmark scripts
- diagnostics scripts
- visualization scripts

### Test Validation

Regression test run:

```bash
cd /root/sc2agent && pytest -q test_transit_layer.py
```

Result:

- `35 passed`

## Recommended Entry Points

If you are trying to understand the system quickly, read in this order:

1. `SYSTEM_ARCHITECTURE.md`
2. `SC2_ARCHITECTURE_STATE_CENTRIC_ZH.svg`
3. `run_agent_multiturn_bailian.py`
4. `sc2_state_workspace.py`
5. `sc2_controller.py`
6. `sc2_strategy.py`
7. `sc2_hierarchy.py`
8. `benchmark_reports/infiagent_state_benchmark.md`

## Practical Commands

### Run transit tests

```bash
cd /root/sc2agent && pytest -q test_transit_layer.py
```

### Re-run the InfiAgent benchmark

```bash
cd /root/sc2agent && python3 benchmark_infiagent_state_externalization.py \
  --api-key '<KEY>' \
  --base-url 'https://dashscope-intl.aliyuncs.com/compatible-mode/v1' \
  --model 'qwen-plus' \
  --online-repeats 1 \
  --online-max-tokens 120
```

### Re-render the benchmark figure

```bash
cd /root/sc2agent && python3 plot_infiagent_state_benchmark.py
```

## Final Audit Conclusion

After scanning the repository and likely external project locations, the only additional project-relevant files discovered outside the repo were the two imported engineering notes now stored under `notes/`.

No other canonical `sc2agent` source, benchmark, architecture, or report artifact remains outside the repository.
