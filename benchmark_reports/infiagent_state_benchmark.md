# InfiAgent State Externalization Benchmark

## 结论

- 当前实际 runner 路径：prompt 估计 token 数从 `1427` 到 `1240`，**降幅约 13.1%**。
- 原因：当前实现已经改成 `workspace snapshot first`，真实 policy prompt 会优先读取 `current_state.md`，并在有快照时省略原始 observation 大段文本。
- 额外构造的 Infi-style 对照基准显示：若把“完整历史塞进 prompt”改为“状态快照 + 最近 4 步”，上下文规模会显著下降。

## 基准表

| 历史步数 | Full-History Token 估计 | State-Snapshot Token 估计 | Token 降幅 | 理论注意力负载降幅 | Full Prompt 构造耗时(ms) | State Prompt 构造耗时(ms) |
|---:|---:|---:|---:|---:|---:|---:|
| 10 | 1954 | 1656 | 15.3% | 28.2% | 0.137 | 0.055 |
| 20 | 3122 | 1656 | 47.0% | 71.9% | 0.257 | 0.058 |
| 50 | 6608 | 1648 | 75.1% | 93.8% | 0.673 | 0.064 |
| 100 | 12400 | 1648 | 86.7% | 98.2% | 1.430 | 0.073 |

## 在线模型时延测试

- Provider Base URL: `https://dashscope-intl.aliyuncs.com/compatible-mode/v1`
- Model: `qwen-plus`
- Repeats per prompt: `1`

| 历史步数 | Full-History 平均时延(ms) | State-Snapshot 平均时延(ms) | 时延改善比例 |
|---:|---:|---:|---:|
| 10 | 3644.5 | 2667.1 | 26.8% |
| 20 | 2772.0 | 2701.4 | 2.5% |
| 50 | 3059.3 | 2917.0 | 4.7% |
| 100 | 3288.3 | 2752.7 | 16.3% |

## 方法说明

- `Full-History`：将完整动作历史直接串进 policy prompt，模拟典型 context-centric 长期 Agent。
- `State-Snapshot`：使用 `sc2_state_workspace.py` 生成的紧凑状态快照，加上最近 4 步历史，模拟 Infi-style state-centric 提示组织。
- `Token` 为离线估计值；若环境可用 `tiktoken` 则使用 `cl100k_base`，否则使用规则化近似。
- `理论注意力负载降幅` 采用 token 数平方近似，仅作为上下文负担代理指标，不等同于真实 API 延迟。

## 结果解释

- 对当前代码而言，`workspace` 既提供了“长期状态可审计、可回读、可裁剪”的能力，也已经开始缩短真实 policy prompt。
- 更大幅度的收益仍然来自把更长的上下文历史替换成状态快照；历史越长，Infi-style 的优势越明显。
