# SC2Agent System Mechanics

Imported from external editor memory storage during repo audit on `2026-05-16`.

## Key Defaults

- `macro_step_iters`: `22`
- `enemy_difficulty`: `"easy"`
- `enemy_race`: `"zerg"`
- `bot_race`: `"terran"`

## Legal Actions

From `_enumerate_legal_actions()`:

1. `Do nothing for one macro step`
2. `Train 1 SCV at an idle Command Center`
3. `Build 1 Supply Depot near the main base`
4. `Build 1 Barracks near the main base`
5. `Train 1 Marine at an idle Barracks`
6. `Pull 4 SCVs to defend the main base`
7. `Rally the standing army toward a forward staging point`
8. `Attack the enemy start location with the standing army`
9. `Push through to the enemy start location with the standing army`
10. `Attack visible enemy structures at the enemy base objective with the standing army`
11. `Send 1 SCV to scout the enemy start location`

## Unit Production Model

- Marines must be explicitly trained with `Train 1 Marine at an idle Barracks`.
- There is no auto-production.
- There is no auto-attacking.
- Every attack order must be explicitly issued.

## Attack Action Mapping

| Action Text | Normalized Op | SC2 Command | Notes |
|---|---|---|---|
| `Attack the enemy start location with the standing army` | `attack_with_army` | `unit.attack(target)` | Hits closest structure or enemy start location |
| `Push through to the enemy start location with the standing army` | `push_through_army_to_enemy_objective` | `unit.move(target)` | Move command, bypasses path skirmishes |
| `Attack visible enemy structures at the enemy base objective with the standing army` | `attack_enemy_base_objective` | `unit.attack(target)` | Targets visible structures or base objective point |
| `Rally the standing army toward a forward staging point` | `rally_army_forward` | `unit.move(target)` | Moves army to forward rally point |

## Transit State Machine Stages

- `ASSEMBLE`: build army at home
- `MARCHING`: army moving toward enemy
- `AT_OBJECTIVE`: army at enemy base
- `REGROUP`: army wiped, rebuilding
- `BASE_UNDER_SIEGE`: home attacked while marching, decide commit vs pullback
- `ORDERLY_RETREAT`: force too small, pull back to rebuild

## Forced Objective Diagnostic Mode

Two sub-modes:

1. `forced_transit_control`
2. `forced_transit_control=False`

In both modes, the system builds until `marine_count >= force_threshold`, then commits an attack sequence.
