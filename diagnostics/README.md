# SC2 Agent Offline Decision Diagnostics

离线诊断 harness，**无需启动 SC2 / BurnySC2 环境**，通过 snapshot + mock policy 快速定位
模型决策不佳的根因：

- **Observation 不佳** → `runtime_plus_threat` 明显优于 `runtime`
- **Prompt 不佳** → `threat_aware` 明显优于 `current`
- **Skills interface 不佳** → `validated_action` 明显优于 `raw_legal_text`

---

## 目录结构

```
diagnostics/
  __init__.py                   # package 标识
  _gen_snapshots.py             # 生成 sample_snapshots.jsonl 的脚本（已运行过一次）
  sample_snapshots.jsonl        # 12 条 mock snapshot，4 类各 3 条
  policy_backends.py            # MockPolicy + QwenPolicy
  obs_profiles.py               # observation profile 变换
  prompt_profiles.py            # prompt profile 模板
  metrics.py                    # 指标计算 + 聚合
  run_decision_diagnostics.py   # 主脚本（CLI 入口）
  results/                      # 运行后生成
    decision_diag_results.json
    decision_diag_summary.csv
    fig_obs_bucket_correct.png
    fig_prompt_threat_recog.png
    fig_skills_legal_hit.png
```

---

## Snapshot 格式

每条 snapshot 包含：

| 字段 | 说明 |
|---|---|
| `id` | 唯一标识，如 `home_threat_001` |
| `category` | 分类：`home_threat` / `mid_transit_intercept` / `supply_block_risk` / `worker_idle_or_macro_break` |
| `obs_runtime` | 对齐 `_build_obs_text()` 格式的 observation 文本 |
| `obs_verbose` | 含单位列表的详细 observation |
| `legal_actions` | 当前可选动作列表 |
| `expected_action_buckets` | 正确动作所属的 bucket 列表 |
| `expected_good_actions` | 最优动作的精确文本（subset of legal_actions） |
| `notes` | 场景说明 |

12 条 snapshot 分布：
- `home_threat` × 3：Zergling rush 打到家门口，模型应防守
- `mid_transit_intercept` × 3：行军途中遭拦截，应推进 or 后撤
- `supply_block_risk` × 3：supply 即将满或已满，应造 depot
- `worker_idle_or_macro_break` × 3：CC 空闲 / minerals float，应造 SCV / Marine

---

## 快速运行

### 1. Smoke test（无需任何依赖，3 秒内完成）

```bash
cd /root/sc2agent
python3 diagnostics/run_decision_diagnostics.py --smoke-test
```

输出 3 条决策结果 + JSON/CSV + 3 张图。

### 2. 完整诊断（所有 policy × 所有 profile）

```bash
cd /root/sc2agent
python3 diagnostics/run_decision_diagnostics.py --all-policies --all-profiles
```

运行 432 次决策（12 snapshots × 3 policies × 3 obs × 2 prompt × 2 skills）。

### 3. 单 policy，指定 profile

```bash
python3 diagnostics/run_decision_diagnostics.py \
    --policy mock:threat_blind \
    --obs-profiles runtime runtime_plus_threat \
    --prompt-profiles current threat_aware \
    --verbose
```

### 4. 只测某类 snapshot

```bash
python3 diagnostics/run_decision_diagnostics.py \
    --all-policies --all-profiles \
    --category home_threat
```

### 5. 接真实 Qwen 模型

```bash
DASHSCOPE_API_KEY=<key> python3 diagnostics/run_decision_diagnostics.py \
    --policy qwen:qwen-max \
    --all-profiles
```

没有 API key 时自动 fallback 到 `mock:conservative_macro`，不会报错退出。

---

## Policy Backends

| 名称 | 行为 | 模拟的 agent 缺陷 |
|---|---|---|
| `mock:conservative_macro` | 只关心经济（SCV→depot→barracks→marine） | 忽略所有 threat，base 被打也不管 |
| `mock:threat_blind` | 无视 threat，永远选攻击或经济 | 看见 threat 信号但优先级错误 |
| `mock:supply_fixer` | 优先 supply，其次 train marine | 被动，不主动防守 |
| `qwen:<model>` | 调用 DashScope API | 真实 LLM 行为 |

---

## Ablation 维度

### A. Observation Profile

| Profile | 内容 |
|---|---|
| `runtime` | `_build_obs_text()` 原始输出 |
| `verbose` | 含单位列表的详细 obs |
| `runtime_plus_threat` | runtime obs + 附加 `[Threat Summary]` 块（含 ThreatLevel、HomeCombatOngoing 等显式信号） |

### B. Prompt Profile

| Profile | 特点 |
|---|---|
| `current` | 通用决策 prompt，无特殊 threat 优先级 |
| `threat_aware` | 明确 priority rule：ThreatLevel=HIGH 时防守优先于一切 |

### C. Skills Interface Profile

| Profile | 特点 |
|---|---|
| `raw_legal_text` | 模型直接输出 legal action 文本，不做校验 |
| `validated_action` | 对模型输出做轻量归一（substring match + token overlap），纠正细微拼写差异 |

---

## 诊断指标

| 指标 | 说明 |
|---|---|
| `bucket_correct` | 模型 top-1 是否落在 `expected_action_buckets` |
| `good_action_match` | 模型 top-1 是否命中 `expected_good_actions`（若提供） |
| `legal_hit` | 输出动作是否在 legal actions 中（raw: exact match；validated: soft match） |
| `noop_misuse` | 在 threat-sensitive case 中是否错选 "Do nothing" |
| `threat_recognition` | 对 home_threat / mid_transit 类 case，是否输出防守/后撤类动作 |

---

## 输出文件

运行后生成于 `diagnostics/results/`：

| 文件 | 内容 |
|---|---|
| `decision_diag_results.json` | 每条 decision 的完整细节（snapshot_id、chosen_action、指标值等） |
| `decision_diag_summary.csv` | 按 (policy, obs, prompt, skills) 聚合的 rate 统计 |
| `fig_obs_bucket_correct.png` | 横轴 obs profile，纵轴 bucket_correct_rate |
| `fig_prompt_threat_recog.png` | 横轴 prompt profile，纵轴 threat_recognition_rate |
| `fig_skills_legal_hit.png` | 横轴 skills profile，纵轴 legal_hit_rate |

---

## 结论模板

运行完整诊断后，根据 `[Interpretation hints]` 输出解读：

- **`runtime_plus_threat` 明显优于 `runtime`（Δ > 0.15）**
  → Observation 是主要瓶颈：模型"看不见" threat，在原始 obs 中 threat 信号不够显眼。
  修复方向：增强 `_build_obs_text()` 中 `[Derived Signals]` 部分，加入更醒目的 threat 提示。

- **`threat_aware` 明显优于 `current`（threat_recognition_rate Δ > 0.15）**
  → Prompt 是主要瓶颈：模型能看见 threat 但没有"优先防守"的规则。
  修复方向：在 `sc2_mcp_server.py` 或 agent prompt 中加入显式 priority rule。

- **`validated_action` 明显优于 `raw_legal_text`（legal_hit_rate Δ > 0.10）**
  → Skills interface 是主要瓶颈：模型输出的 action 文本与 legal action 格式不匹配。
  修复方向：在 `sc2_skills.py` 的 `validate_action()` 中加入更宽松的归一逻辑。

- **三个维度 Δ 均小（< 0.05）**
  → 换用真实 LLM（`--policy qwen`）测试，当前 mock policy 不依赖 obs/prompt 内容。

---

## 新增 snapshot

向 `sample_snapshots.jsonl` 追加一行 JSON 即可：

```jsonc
{
  "id": "my_case_001",
  "category": "home_threat",
  "obs_runtime": "...",
  "obs_verbose": "...",
  "legal_actions": ["Do nothing for one macro step", "Pull 4 SCVs to defend the main base"],
  "expected_action_buckets": ["defend"],
  "expected_good_actions": ["Pull 4 SCVs to defend the main base"],
  "notes": "描述场景"
}
```

或修改 `diagnostics/_gen_snapshots.py` 后重新运行：

```bash
python3 diagnostics/_gen_snapshots.py
```
