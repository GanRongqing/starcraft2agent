你现在接手的是一个 SC2 Agent 项目。当前 committed executor 已经修复：

* committed 后 `DEFEND after commit = 0`
* attack apply 成功率 100%
* Easy 可以通过 pure marine rush 取胜
* Medium 失败主要因为 pure marine rush 推不到敌方基地，且 supply emergency 过多

这次任务不是重构全项目，也不是加入完整 SC2 科技树。目标是实现一个 **profile-driven Terran Tech Tree Lite**，用于 Medium 难度的 mixed timing push。

---

## 一、当前问题判断

当前 Medium 2 局 × 1000 步结果显示：

```text
DEFEND after commit = 0
Attack apply success = 100%
attack_pulse:structures = 0
supply_emergency = 22 / 44
```

这说明：

1. committed executor 已经忠实执行攻击协议；
2. 攻击动作没有失败；
3. 问题不是 committed 阶段犹豫，而是 pre-commit buildup 不够强；
4. 纯 Marine rush 在 Medium Zerg 面前推不到敌方基地；
5. supply manager 太被动，大量宏步被 supply emergency 吃掉。

所以本次不要继续修 committed executor。
请重点修改 **pre-commit 阶段**，加入 proactive supply manager 和 medium timing tech profile。

---

## 二、核心目标

实现一个新的策略 profile，例如：

```bash
--strategy-profile medium_timing
```

或者：

```bash
--strategy-profile marine_hellion_timing
```

该 profile 的目标是：

```text
Supply Depot 主动提前补
Barracks 3-4 个
Bunker 1 个，最多 2 个
Refinery 1 个
Factory 1 个
Hellion 2-4 个
Marine 14-20 个
达到 mixed army timing 后再 committed
```

不要加入完整 SC2 科技树。
不要引入 Starport、Medivac、Siege Tank、Cyclone、Thor、Battlecruiser、升级科技、Reactor/TechLab 全组合等复杂逻辑。

当前只需要这条最小有效科技链：

```text
Supply Depot
  → Barracks
      → Marine
      → Refinery
          → Factory
              → Hellion
  → limited Bunker defense
  → effective army commit
```

---

## 三、需要阅读的文件

请先阅读以下文件，理解现有逻辑后再改：

```text
quick_eval.py
run_local_strategy_eval.py
serve_burny_adapter.py
sc2_strategy.py
sc2_controller.py
sc2_transit.py
```

重点关注：

```text
quick_eval.py 当前 Tier 0-4 pre-commit priority chain
quick_eval.py 当前 committed latch 逻辑
quick_eval.py 当前 committed executor
sc2_strategy.py 的 extract_strategy_context()
serve_burny_adapter.py 的 legal actions 枚举
serve_burny_adapter.py 的 Factory / Hellion / Refinery / Bunker 支持情况
```

请尽量复用现有函数，不要从零重写整个策略系统。

---

## 四、实现 Tech Tree Lite Profile

请在 `quick_eval.py` 或合适的配置位置新增 profile 配置，例如：

```python
STRATEGY_PROFILES = {
    "marine_rush": {
        "targets": {
            "barracks": 4,
            "bunker": 0,
            "refinery": 0,
            "factory": 0,
            "hellion": 0,
            "command_center": 1,
        },
        "commit": {
            "min_marine": 12,
            "min_hellion": 0,
            "min_effective_power": 12,
            "fallback_marine": 18,
        },
        "supply": {
            "precommit_supply_left_threshold": 4,
            "committed_supply_left_threshold": 2,
        },
    },

    "medium_timing": {
        "targets": {
            "barracks": 3,
            "bunker": 1,
            "refinery": 1,
            "factory": 1,
            "hellion": 4,
            "command_center": 1,
            "starport": 0,
        },
        "caps": {
            "bunker": 2,
            "refinery": 1,
            "factory": 1,
            "command_center": 1,
        },
        "commit": {
            "min_marine": 14,
            "min_hellion": 2,
            "min_effective_power": 18,
            "fallback_marine": 22,
        },
        "supply": {
            "precommit_supply_left_threshold": 4,
            "high_production_supply_left_threshold": 6,
            "committed_supply_left_threshold": 2,
        },
    },
}
```

字段命名可以按项目风格调整，但必须保持含义清楚。

---

## 五、加入 proactive supply manager

当前 supply emergency 太多，说明系统等到 `supply_left == 0` 才造补给站，已经太晚。

请新增一个 helper，例如：

```python
def should_build_supply_proactively(context, profile, committed=False):
    ...
```

推荐逻辑：

### pre-commit 阶段

```python
if pending_supply_depots == 0 and supply_left <= profile["supply"]["precommit_supply_left_threshold"]:
    return True
```

如果生产建筑较多：

```python
if barracks_total >= 3 and pending_supply_depots <= 1 and supply_left <= profile["supply"]["high_production_supply_left_threshold"]:
    return True
```

### committed 阶段

不要只在 `supply_left == 0` 才补。建议：

```python
if pending_supply_depots == 0 and supply_left <= profile["supply"]["committed_supply_left_threshold"]:
    return True
```

要求：

1. supply manager 不能无限造补给站；
2. 必须检查 pending / already building supply depot，如果项目中已有类似字段请复用；
3. 如果没有 pending 字段，请从 `obs_text` / `status` / adapter 中补一个最小字段；
4. 日志 reason 使用：

```text
precommit:proactive_supply
committed:supply_preventive
committed:supply_emergency
```

目标是让 Medium 下 `supply_emergency` 从 22/44 降到明显更低，最好 < 10。

---

## 六、实现 medium_timing pre-commit tech path

在 `committed=False` 阶段，按照 profile 控制 tech path。不要让所有科技动作随意竞争。

建议优先链如下：

```text
P0: 危机最低限度防守
P1: proactive supply
P2: Barracks 到目标数量
P3: limited Bunker
P4: Refinery unlock
P5: Factory unlock
P6: Hellion production
P7: Marine production
P8: SCV / fallback
```

具体建议：

### 1. Barracks

```python
if barracks_total < profile["targets"]["barracks"]:
    build_barracks
```

但不要抢 supply emergency。

### 2. Bunker

```python
if under_attack_now or enemy_near_base:
    if bunker_total < profile["targets"]["bunker"]:
        build_bunker
```

如果不是危机局，可以只造 1 个，不要无限造。

### 3. Refinery

```python
if profile["targets"]["refinery"] > 0:
    if barracks_total >= 1 and refinery_total < profile["targets"]["refinery"]:
        build_refinery
```

不要超过 cap。

### 4. Factory

```python
if profile["targets"]["factory"] > 0:
    if refinery_total >= 1 and barracks_total >= 1 and factory_total < profile["targets"]["factory"]:
        build_factory
```

如果项目里需要 gas 条件，请依赖 legal actions，而不是手写不准确资源判断。

### 5. Hellion

```python
if factory_total >= 1 and hellion_count < profile["targets"]["hellion"]:
    train_hellion
```

需要检查 idle factory。

### 6. Marine

Marine 生产应该持续存在：

```python
if idle_barracks > 0 and train_marine_action_available:
    train_marine
```

注意：Marine production 不应该被 tech path 完全饿死。
即使在做 Refinery/Factory，也要尽量保持 Marine 生产。

---

## 七、commit 条件改为 effective army power

Medium 不应该继续只用：

```python
committed = marine_count >= 12
```

请新增 helper：

```python
def compute_effective_army_power(context):
    marine_count = context.get("marine_count", 0)
    hellion_count = context.get("hellion_count", 0)
    return marine_count + 1.5 * hellion_count
```

然后 medium profile 下 commit 条件改为：

```python
effective_power = compute_effective_army_power(context)

if (
    marine_count >= profile["commit"]["min_marine"]
    and hellion_count >= profile["commit"]["min_hellion"]
    and effective_power >= profile["commit"]["min_effective_power"]
):
    committed = True

elif marine_count >= profile["commit"]["fallback_marine"]:
    committed = True
```

日志需要输出：

```text
commit_reason=effective_power
commit_reason=fallback_marine
marine_count=...
hellion_count=...
effective_power=...
```

对于 `marine_rush` profile，可以继续使用原本 Marine 阈值，但最好也统一走 profile commit config。

---

## 八、committed executor 不要大改

当前 committed executor 已经达标。请不要重新引入 P1/P2 复杂条件网。

但需要做两点小修：

### 1. committed supply 从 emergency 改成 preventive

如果 `supply_left <= 2` 且没有 pending supply depot，可以允许建 Supply Depot。

不要等到 `supply_left == 0`。

### 2. attack unit 判断支持 mixed army

如果 committed executor 内部有：

```python
if marine_count >= 2:
    attack
```

medium_timing 下应改为：

```python
effective_power >= 4
```

或者：

```python
marine_count + hellion_count >= 2
```

不要因为 Marine 少但 Hellion 存在而拒绝 attack pulse。

---

## 九、确认 adapter 支持 Hellion / mixed army attack

检查 `serve_burny_adapter.py`。

如果这些函数只认 Marine：

```python
_exec_push_through_army_to_enemy_objective()
_exec_attack_with_army()
_exec_attack_enemy_start_location()
```

请改成支持 mixed army：

```python
Marine + Hellion
```

要求：

1. Marine-only 正常；
2. Hellion-only 不应返回 `no_marine_army`；
3. Marine+Hellion 应一起 attack / push；
4. 没有任何军队时返回清晰 reason，例如：

```text
no_army_units
```

5. 日志中记录 army composition：

```text
marine_count=...
hellion_count=...
army_units=...
```

如果当前 sc2 API 不支持直接 `|` 合并 unit selection，请用项目里兼容的写法实现，不要写不可运行的伪代码。

---

## 十、不要把完整科技树塞进主循环

明确不要做：

```text
Starport
Medivac
Siege Tank
Cyclone
Thor
Battlecruiser
Ghost
Armory
Fusion Core
Engineering Bay upgrades
Reactor / Tech Lab full logic
multi-base macro economy
```

这些可以以后做成 RAG knowledge 或 full terran profile，但本次不要进入 Medium 胜率突破路径。

本次只做：

```text
Supply
Barracks
Marine
Bunker
Refinery
Factory
Hellion
effective commit
```

---

## 十一、增加指标日志

请在每局 summary 中加入或确认已有以下指标：

```text
strategy_profile
committed_reached
committed_step
commit_reason
marine_count_at_commit
hellion_count_at_commit
effective_power_at_commit

supply_proactive_count
supply_emergency_count
supply_preventive_count

refinery_build_count
factory_build_count
hellion_train_count
marine_train_count

attack_count_after_commit
attack_apply_success_count
attack_apply_failure_count
attack_pulse_attack_move
attack_pulse_structures
army_reached_enemy_base

defend_count_after_commit
build_count_after_commit
noop_count_after_commit
top_action_reasons
```

重点看：

```text
supply_emergency 是否下降
hellion_count_at_commit 是否 >= 2
effective_power_at_commit 是否 >= 18
attack_pulse:structures 是否从 0 变成 > 0
army_reached_enemy_base 是否出现
```

---

## 十二、验证实验

### Experiment 0：确认 Easy baseline 不破坏

```bash
python quick_eval.py \
  --strategy-profile marine_rush \
  --forced-commit-threshold 12 \
  --disable-controller-gate \
  --enemy-difficulty easy \
  --max-steps 400
```

目标：

```text
Easy baseline 仍能接近原 marine_rush 表现
committed executor 未被破坏
```

---

### Experiment 1：Medium supply-only ablation

如果方便，请加一个临时 profile 或 flag，只启用 proactive supply，不启用 Hellion tech。

目标是验证 supply 是不是独立瓶颈。

```bash
python quick_eval.py \
  --strategy-profile marine_rush \
  --enable-proactive-supply \
  --enemy-difficulty medium \
  --max-steps 1000
```

观察：

```text
supply_emergency 是否明显下降
marine_count 是否明显提高
attack_pulse:structures 是否仍为 0
```

---

### Experiment 2：Medium timing profile

```bash
python quick_eval.py \
  --strategy-profile medium_timing \
  --disable-controller-gate \
  --enemy-difficulty medium \
  --max-steps 1000
```

至少跑 2 局，最好跑 5 局。

观察：

```text
committed_step
marine_count_at_commit
hellion_count_at_commit
effective_power_at_commit
attack_pulse:structures
army_reached_enemy_base
supply_emergency
win/loss
```

---

### Experiment 3：打开 Controller Gate

在 Experiment 2 表现合理后，再打开 Controller Gate：

```bash
python quick_eval.py \
  --strategy-profile medium_timing \
  --enemy-difficulty medium \
  --max-steps 1000
```

如果表现变差，说明 gate 对 attack / tech / commit 有干扰，需要单独诊断。

---

## 十三、接受标准

本次修改完成后，至少满足：

1. 新增 `medium_timing` 或 `marine_hellion_timing` profile；
2. 不破坏 `marine_rush` Easy baseline；
3. pre-commit 阶段可以主动补 supply；
4. Medium 下 `supply_emergency` 明显下降；
5. pre-commit 阶段可以稳定建 1 Refinery + 1 Factory；
6. 可以训练 Hellion；
7. commit 条件支持 `effective_army_power`；
8. committed executor 不重新引入 DEFEND/P1/P2 条件竞争；
9. attack/push 支持 Marine + Hellion mixed army；
10. summary 日志能输出 commit composition 和 attack reach 指标。

---

## 十四、最终输出要求

完成后请汇报：

1. 修改了哪些文件；
2. 新增了哪些 profile；
3. Tech Tree Lite 的实际执行顺序；
4. proactive supply 的触发条件；
5. effective army power 的计算方式；
6. commit 条件；
7. adapter 是否已支持 mixed army；
8. 运行了哪些实验命令；
9. 每局关键指标；
10. 如果 Medium 仍然失败，请判断是：

    * supply 仍然卡；
    * Hellion 没造出来；
    * commit 太早；
    * attack 仍然到不了敌方基地；
    * Controller Gate 干扰；
    * 还是 pure strategy 本身需要升级到更强 timing。
"""Unit tests for choose_committed_marine_rush_action() in quick_eval.py."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from quick_eval import choose_committed_marine_rush_action
from sc2_strategy import infer_action_family


def _make_context(**overrides) -> Dict[str, Any]:
    ctx = {
        "marine_count": 12,
        "barracks_total": 3,
        "idle_barracks": 1,
        "workers": 16,
        "supply_used": 14,
        "supply_cap": 23,
        "supply_left": 9,
        "army_reached_enemy_base": False,
        "structure_pressure_active": False,
        "army_near_enemy_base_count": 0,
    }
    ctx.update(overrides)
    return ctx


def _make_legal(non_combat_actions: bool = True) -> List[str]:
    """Simulate a typical legal action list."""
    actions = [
        "Train 1 Marine at an idle Barracks",
        "Train 1 SCV at an idle Command Center",
        "Attack the enemy start location with the standing army",
        "Push through to the enemy start location with the standing army",
        "Attack visible enemy structures at the enemy base objective with the standing army",
        "Do nothing for one macro step",
    ]
    if non_combat_actions:
        actions.extend([
            "Build 1 Supply Depot near the main base",
            "Build 1 Barracks near the main base",
            "Pull 4 SCVs to defend the main base",
            "Send 1 SCV to scout the enemy start location",
            "Rally the standing army toward a forward staging point",
            "Build 1 Bunker near the main base ramp",
            "Build 1 Refinery at a Vespene Geyser",
            "Build 1 Factory near the main base",
            "Train 1 Hellion at an idle Factory",
            "Build 1 Command Center at the natural expansion",
        ])
    return actions


class CommittedMarineRushTests(unittest.TestCase):
    """Verify that the committed executor follows the 5-priority spec."""

    def _call(self, committed_tick: int = 0, **ctx_overrides) -> Dict[str, Any]:
        return choose_committed_marine_rush_action(
            context=_make_context(**ctx_overrides),
            legal_actions=_make_legal(),
            raw_legal_actions=_make_legal(),
            committed_tick=committed_tick,
        )

    # ── Priority 1: supply emergency ──────────────────────────
    def test_supply_emergency_when_supply_zero(self):
        decision = self._call(supply_left=0, supply_used=23, supply_cap=23)
        self.assertIn("supply depot", decision["action_text"].lower())
        self.assertEqual(decision["why"], "committed:supply_emergency")

    def test_supply_emergency_when_very_tight(self):
        decision = self._call(supply_left=1, supply_used=22, supply_cap=23)
        self.assertIn("supply depot", decision["action_text"].lower())
        self.assertEqual(decision["why"], "committed:supply_emergency")

    def test_no_supply_when_not_tight(self):
        decision = self._call(supply_left=9, supply_used=14, supply_cap=23, committed_tick=0)
        # At tick 0 with marines >= 2, should be an attack pulse
        self.assertTrue(
            decision["why"].startswith("committed:attack_pulse"),
            f"Expected attack pulse, got: {decision['why']}",
        )

    # ── Priority 2: attack pulse on tick % 4 == 0 ────────────
    def test_attack_pulse_on_tick_0(self):
        decision = self._call(committed_tick=0, marine_count=10)
        self.assertTrue(decision["why"].startswith("committed:attack_pulse"))
        self.assertEqual(decision["action_type"], "ATTACK")

    def test_attack_pulse_on_tick_4(self):
        decision = self._call(committed_tick=4, marine_count=10)
        self.assertTrue(decision["why"].startswith("committed:attack_pulse"))

    def test_attack_pulse_on_tick_8(self):
        decision = self._call(committed_tick=8, marine_count=10)
        self.assertTrue(decision["why"].startswith("committed:attack_pulse"))

    def test_no_attack_pulse_when_marine_count_low(self):
        decision = self._call(committed_tick=0, marine_count=1)
        # Should fall through to train marine or scv, not attack
        self.assertFalse(
            decision["why"].startswith("committed:attack_pulse"),
            f"Should not attack with only 1 marine, got: {decision['why']}",
        )

    def test_no_attack_pulse_on_tick_1(self):
        decision = self._call(committed_tick=1, marine_count=10)
        self.assertFalse(decision["why"].startswith("committed:attack_pulse"))
        # Should be train_marine (has idle_barracks > 0)
        self.assertEqual(decision["why"], "committed:train_marine")

    def test_no_attack_pulse_on_tick_2(self):
        decision = self._call(committed_tick=2, marine_count=10)
        self.assertFalse(decision["why"].startswith("committed:attack_pulse"))

    # ── Priority 3: train marine ─────────────────────────────
    def test_train_marine_on_non_pulse_tick(self):
        decision = self._call(committed_tick=1, marine_count=10, idle_barracks=2)
        self.assertEqual(decision["why"], "committed:train_marine")
        self.assertIn("marine", decision["action_text"].lower())

    def test_no_train_marine_when_no_idle_barracks(self):
        decision = self._call(committed_tick=1, marine_count=10, idle_barracks=0)
        # Should skip to train_scv
        self.assertEqual(decision["why"], "committed:train_scv")

    # ── Priority 4: train scv ────────────────────────────────
    def test_train_scv_when_no_marine_possible(self):
        decision = self._call(committed_tick=1, marine_count=10, idle_barracks=0, workers=15)
        self.assertEqual(decision["why"], "committed:train_scv")

    def test_no_train_scv_when_workers_high(self):
        # Above 60, P5 fallback should skip scv
        decision = self._call(committed_tick=1, marine_count=10, idle_barracks=0, workers=65)
        self.assertNotEqual(decision["why"], "committed:train_scv")
        self.assertTrue(decision["why"].startswith("committed:fallback"))

    # ── Attack structure preference when at base ──────────────
    def test_attack_base_when_reached_enemy_base(self):
        decision = self._call(
            committed_tick=0, marine_count=10,
            army_reached_enemy_base=True, structure_pressure_active=True,
        )
        self.assertEqual(decision["why"], "committed:attack_pulse:structures")

    def test_push_through_when_near_base(self):
        decision = self._call(
            committed_tick=0, marine_count=10,
            army_near_enemy_base_count=3,
        )
        self.assertEqual(decision["why"], "committed:attack_pulse:near_push")

    def test_force_structures_when_no_legal_attack_base(self):
        decision = choose_committed_marine_rush_action(
            context=_make_context(marine_count=10, army_reached_enemy_base=True, structure_pressure_active=True),
            legal_actions=["Train 1 Marine at an idle Barracks", "Do nothing for one macro step"],
            raw_legal_actions=["Train 1 Marine at an idle Barracks", "Do nothing for one macro step"],
            committed_tick=0,
        )
        self.assertEqual(decision["why"], "committed:attack_pulse:force_structures")
        self.assertIn("visible enemy structures", decision["action_text"])

    def test_force_attack_move_when_no_attack_actions_at_all(self):
        decision = choose_committed_marine_rush_action(
            context=_make_context(marine_count=10),
            legal_actions=["Train 1 Marine at an idle Barracks", "Do nothing for one macro step"],
            raw_legal_actions=["Train 1 Marine at an idle Barracks", "Do nothing for one macro step"],
            committed_tick=0,
        )
        self.assertEqual(decision["why"], "committed:attack_pulse:force_attack_move")
        self.assertIn("enemy start location", decision["action_text"])

    # ── No DEFEND / Bunker / Refinery / Factory in output ─────
    def test_no_defend_in_any_scenario(self):
        """DEFEND must NEVER appear in committed executor output."""
        for tick in range(10):
            for marine in [2, 8, 15]:
                for idle in [0, 2]:
                    decision = self._call(
                        committed_tick=tick,
                        marine_count=marine,
                        idle_barracks=idle,
                    )
                    self.assertNotIn(
                        "defend", decision["action_text"].lower(),
                        f"DEFEND appeared at tick={tick} marine={marine} idle={idle}: {decision['why']}",
                    )

    def test_no_bunker_refinery_factory_hellion_cc_in_output(self):
        """Bunker/Refinery/Factory/Hellion/CommandCenter must never appear in committed output."""
        for tick in range(10):
            decision = self._call(committed_tick=tick, marine_count=10)
            low = decision["action_text"].lower()
            self.assertNotIn("bunker", low, f"bunker at tick={tick}: {decision['why']}")
            self.assertNotIn("refinery", low, f"refinery at tick={tick}: {decision['why']}")
            self.assertNotIn("factory", low, f"factory at tick={tick}: {decision['why']}")
            self.assertNotIn("hellion", low, f"hellion at tick={tick}: {decision['why']}")
            self.assertNotIn("command center", low, f"cc at tick={tick}: {decision['why']}")

    # ── All why labels use committed: prefix ──────────────────
    def test_all_why_labels_have_committed_prefix(self):
        for tick in range(12):
            for marine in [2, 8, 20]:
                decision = self._call(committed_tick=tick, marine_count=marine)
                self.assertTrue(
                    decision["why"].startswith("committed:"),
                    f"Bad why label at tick={tick} marine={marine}: {decision['why']}",
                )

    # ── Fallback cycle ───────────────────────────────────────
    def test_train_scv_when_no_units_no_buildings(self):
        """When everything is broken, train SCV is the best bootstrap move."""
        decision = self._call(
            committed_tick=0,
            marine_count=1,
            idle_barracks=0,
            workers=0,
            barracks_total=0,
            supply_left=20,
        )
        # P4 fires: train_scv because workers < 60
        self.assertEqual(decision["why"], "committed:train_scv")

    def test_fallback_train_marine_when_exists(self):
        decision = self._call(
            committed_tick=0,
            marine_count=1,
            idle_barracks=0,
            workers=65,
            barracks_total=3,
        )
        # Workers are high so P4 is skipped, P5 should find train_marine (even without idle)
        self.assertEqual(decision["why"], "committed:fallback:train_marine")

    def test_fallback_rebuild_rax(self):
        # No train_marine at all, but build_barracks available
        decision = choose_committed_marine_rush_action(
            context=_make_context(marine_count=1, idle_barracks=0, workers=65, barracks_total=1),
            legal_actions=["Build 1 Barracks near the main base", "Build 1 Supply Depot near the main base",
                           "Train 1 SCV at an idle Command Center", "Do nothing for one macro step"],
            raw_legal_actions=None,
            committed_tick=0,
        )
        self.assertEqual(decision["why"], "committed:fallback:rebuild_rax")


if __name__ == "__main__":
    unittest.main()