# SC2 Agent — Project Documentation

## Overview

StarCraft II agent evaluation harness using burnysc2 REST adapter + strategy policy.
The agent controls a Terran bot via HTTP API (`/status`, `/obs`, `/legal_actions`, `/apply`, `/reset`).

## Quick Start

```bash
cd /home/coder/sc2agent
python3 -u quick_eval.py \
  --strategy-profile hard_marine_flood_v1 \
  --disable-controller-gate \
  --enemy-difficulty hard \
  --max-steps 1200 \
  --games 1
```

Logs auto-saved to `/root/reports/{profile}_{timestamp}.log` and `.json`.

## Architecture

```
quick_eval.py          — main eval harness (profiles, action selection, diagnostics)
serve_burny_adapter.py — FastAPI server wrapping burnysc2 BotAI (HTTP API)
sc2_strategy.py        — strategy engine (RAG retrieval, context extraction, scoring)
sc2_controller.py      — FSM-based action controller (phase detection, push lock)
sc2_transit.py          — army transit state machine (march/regroup/retreat)
sc2_skills.py           — reusable server-side skill wrappers
sc2_enemy_tracker.py    — fog-of-war enemy unit memory
sc2_hierarchy.py        — strategic hierarchy (directives, opponent beliefs)
postcommit_noop_helper.py — replaces post-commit NOOPs with useful actions
```

## Supported Tech Tree (16 actions)

```
Supply Depot → Barracks → Marine
Refinery → Factory → Hellion
Bunker, Command Center (expansion)
Attack/Rally/Scout/Defend variants
```

**Not supported**: Tech Lab, Marauder, Stimpack, Combat Shield, Siege Tank, Medivac, Starport, Engineering Bay, upgrades.

## Best Profile

### hard_marine_flood_v1 (48 Marine commit)
- 20 games: 10W / 8L / 2T = **50% win rate** vs Hard Zerg
- Commit: 48 Marines, step ~300-340
- Targets: 6 Barracks, 2 Bunkers, pure Marine

## Rejected Directions (all worse than 50%)

| Direction | Win Rate | Root Cause |
|-----------|----------|------------|
| 46 Marine | 20% | Too thin; below Zerg kill threshold |
| 56 Marine | ~0% | Commit delayed to step 368+; timing lost |
| 48M + Hellion | ~0% | Refinery/Factory tech costs delay timing |
| 48M + EBay/IW1 | ~0% | Tech costs + gas diversion > marginal DPS gain |
| 48M + Marauder | ~0% | Tech Lab + gas costs make 48M unreachable |
| Regroup mode | 0% | 4-barracks production insufficient in collapse window |

**Conclusion**: 48 Marine pure flood is the local optimum in the current shallow tech tree.
To exceed 50%, the adapter would need deeper tech (Stim/Combat Shield/Tank) — not yet implemented.

## Key Bug Fixes (all applied)

- **Bunker cap**: `bunker_pending` now patched from derived_signals → prevents overbuild
- **Barracks target**: reads from profile instead of hardcoded 4
- **Infrastructure no-action**: fixed `infra_used=True` blocking rebuild when no action produced
- **Rebuild counter**: `all_in_cleanup` counter now actually increments
- **Context merge**: runtime path uses `extract_strategy_context(obs, status=status)` for accurate derived signals
- **Precommit attack guard**: prevents attack leakage before commit for all hard/medium profiles
- **DEFEND after commit**: blocked by omission in committed action paths

## Experiment Log

See `/root/reports/` for full game logs with `[diag]` output including:
- Strategy profile, commit step/reason, marine/hellion at commit
- After-commit attack/defend/noop/train counts
- Infrastructure, rebuild, supply cap, bunker, barracks diagnostics
- Attack apply success/failure rates
