# SC2 Data Assets

This document inventories the current StarCraft II data assets in this repository and classifies them by role, source of truth, and lifecycle.

## Summary

- **Environment truth** lives in the runtime adapter and is exposed through `obs`, `status`, `legal_actions`, and `apply`.
- **Strategic knowledge assets** live under `data/` and feed the local RAG pipeline.
- **Evaluation and diagnostics assets** live under `diagnostics/`, `real_eval/`, and `benchmark_reports/`.
- **State-externalized agent assets** are now generated under `workspaces/` at runtime and are intentionally ignored by git.

## 1. Runtime State Assets

These are generated while the agent is running and should be treated as task-scoped operational state rather than checked-in benchmarks.

| Asset | Path Pattern | Role | Authority | Git Policy |
|---|---|---|---|---|
| Adapter snapshot | adapter HTTP `/status` and `/obs` | Current environment state and derived signals | Runtime adapter | Not versioned directly |
| State workspace | `workspaces/<runner>_<mode>_<timestamp>/` | Persistent task state for long-horizon execution | Runner-managed agent state | Ignored |
| Current state snapshot | `workspaces/.../current_state.json` and `.md` | Latest compact task state | Workspace | Ignored |
| Step snapshots | `workspaces/.../state/steps/step_XXXX_pre.json`, `step_XXXX_post.json` | Pre/post decision snapshots | Workspace | Ignored |
| Action journal | `workspaces/.../journals/action_history.jsonl` | Recent action window for state-centric replay | Workspace | Ignored |
| Step events journal | `workspaces/.../journals/step_events.jsonl` | Audit trail of per-step state events | Workspace | Ignored |

## 2. Strategic Knowledge Assets

These are the core persistent data sources used by the strategy/RAG layer.

| Asset | Path | Type | Used By | Notes |
|---|---|---|---|---|
| Strategy corpus | `data/sc2_strategy_corpus.json` | Curated JSON corpus | `sc2_strategy.py` | Human-readable canonical strategic memory source |
| Strategy vector DB | `data/sc2_strategy_rag.sqlite3` | SQLite retrieval DB | `sc2_strategy.py` | Derived retrieval index built from corpus and optional reflection memory |
| Reflection memory | configurable JSON/JSONL path | Incremental lessons | `append_reflection_lessons()` | Optional long-term memory overlay, not committed by default |

## 3. Diagnostic Assets

These support offline testing of prompt quality, observation shaping, and policy correctness.

| Asset Group | Path | Contents |
|---|---|---|
| Diagnostic runner | `diagnostics/run_decision_diagnostics.py` | Main offline diagnostic entrypoint |
| Snapshot generator | `diagnostics/_gen_snapshots.py` | Synthetic scenario generation |
| Prompt/obs profiles | `diagnostics/obs_profiles.py`, `diagnostics/prompt_profiles.py` | Controlled ablation variants |
| Diagnostic fixtures | `diagnostics/sample_snapshots.jsonl` | Stored scenario set |
| Diagnostic outputs | `diagnostics/results/` | CSV summaries, JSON outputs, figures |

## 4. Evaluation Trace Assets

These are per-run or per-mode traces used to inspect agent behavior after execution.

| Asset Group | Path | Purpose |
|---|---|---|
| Local evaluation traces | `real_eval/*.json` | Episode-level decision traces and gate comparisons |
| Objective patch traces | `real_eval/attack_objective_patch_*.json` | Focused attack/transit debugging |
| Local mode comparisons | `real_eval/*gate_compare.json` | Compare controller-gated behavior across modes |

## 5. Benchmark Report Assets

These are presentation-oriented or aggregate benchmark results.

| Asset Group | Path | Purpose |
|---|---|---|
| Aggregate reports | `benchmark_reports/*.json` | Win rate summaries, ablation reports, benchmark tables |
| Plots and figures | `benchmark_reports/*.png` | Presentation-ready report outputs |
| Adapter logs | `benchmark_reports/*.log` | Captured runtime logs from benchmark sessions |

## 6. Sample / Fixture Assets

These support local testing or documentation.

| Asset | Path | Purpose |
|---|---|---|
| Observation sample | `sample_obs.txt` | Example structured observation |
| Legal action sample | `sample_legal_actions.json` | Example legal action list |
| Fixture server | `serve_sample_fixture.py` | Mock environment endpoint for local development |

## 7. Code-Generated Visualization Assets

| Asset | Path | Purpose |
|---|---|---|
| Report generators | `generate_report_viz.py`, `generate_report_viz_en.py` | Create benchmark report figures |
| Score plot tool | `plot_burny_score.py` | Plot score traces |
| Baseline demo outputs | `score_trace_baseline_demo.csv`, `score_trace_baseline_demo.png` | Example plotting artifacts |

## 8. Recommended Asset Boundaries

The repository is easier to maintain if assets are interpreted using these boundaries:

- **Source assets**: `data/sc2_strategy_corpus.json`, code fixtures, curated documentation.
- **Derived persistent assets**: `data/sc2_strategy_rag.sqlite3`, optional reflection memory.
- **Experimental outputs**: `diagnostics/results/`, `real_eval/`, `benchmark_reports/`.
- **Ephemeral runtime state**: `workspaces/`, ad hoc traces, temporary local plots.

## 9. Current Architectural Interpretation

After the state externalization change, the data model is best thought of as:

- **Environment truth**: adapter snapshot.
- **Agent decision truth**: controller state + directive + belief + action journal inside the workspace.
- **Long-term strategic memory**: corpus + retrieval DB + optional reflection lessons.
- **Offline evidence**: diagnostics, traces, benchmark reports.

This split keeps long-horizon task state auditable without forcing the prompt context to carry the full decision history.
