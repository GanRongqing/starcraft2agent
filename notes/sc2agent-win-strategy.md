# SC2 Agent Win Strategy Notes

Imported from external editor memory storage during repo audit on `2026-05-16`.

## Commit: `da0ad0d` - First Wins

### Root Causes of 0% Win Rate (Fixed)

1. `push_through` uses `unit.move()` not `unit.attack()` so marines do not fight during transit.
2. `under_attack_now` gated `army_ready_to_attack`, causing attack actions to disappear when the base was raided.
3. `target_barracks` capped at `2`, which limited production rate.
4. Marines were sent as singletons instead of waiting for critical mass.

### Winning Configuration (`marine_rush` mode)

```bash
python run_local_strategy_eval.py --mode marine_rush \
  --forced-commit-threshold 20 --disable-controller-gate --max-steps 400
```

Observed outcomes:

- `VeryEasy`: `70%` win rate (`7/10`)
- `Easy`: `40%` win rate (`2/5`)

### Key Design Decisions

- Use a `3:1` train-to-attack ratio (`step_idx % 4 == 0` for attack reissue).
- `_exec_train_marine` trains at only one barracks per call, so multiple train steps are required.
- Once marines are above the threshold, the committed latch stays on.
- Force-inject `"Attack the enemy start"` even when not present in `legal_actions`.
- At the enemy base, use `"Attack visible enemy structures"` for structure targeting.
- In the adapter:
  - set `target_barracks=3` at `10` workers
  - let `army_ready_to_attack` ignore `under_attack_now`

### Win Pattern

- Reach `3` barracks by around step `40`
- Marine flow begins around step `50`
- Attack begins around step `65` with threshold `20`
- Reach enemy base around step `78-85`
- Structure pressure lasts `13-25` steps
- KVS reaches roughly `875-950`
- Game ends around step `103-117`

### Loss Pattern

- Transit attrition reduces force below critical mass
- Structure pressure lasts fewer than `8` steps
- Marines die before destroying all buildings
- Recovery is too slow after barracks losses
