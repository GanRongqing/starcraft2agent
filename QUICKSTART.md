# SC2 Agent 快速入门指南

## 目录
1. [系统需求](#系统需求)
2. [安装](#安装)
3. [快速开始](#快速开始)
4. [常见工作流](#常见工作流)
5. [故障排查](#故障排查)

---

## 系统需求

### 硬件
- CPU：4+ 核
- 内存：8GB+
- 存储：10GB+

### 软件
- Python 3.8+
- StarCraft II（游戏本体）
- BurnySC2（自定义 SC2 适配器）
- Node.js（可选，用于 MCP 服务）

### 网络
- Qwen API 密钥（可选，用于真实 LLM）

---

## 安装

### 1. 克隆和初始化

```bash
cd /root/sc2agent

# 创建虚拟环境
python3 -m venv .venv
source .venv/bin/activate

# 安装依赖
pip install -r requirements.txt
```

### 2. 配置环境变量

```bash
# 创建 .env 文件
cat > .env << EOF
# 适配器配置
SC2_ADAPTER_BASE=http://127.0.0.1:9000
SC2_STARWM_BASE=http://127.0.0.1:8000

# 策略数据库
SC2_STRATEGY_RAG_DB=data/sc2_strategy_rag.sqlite3
SC2_STRATEGY_RAG_CORPUS=data/sc2_strategy_corpus.json

# LLM API（可选）
DASHSCOPE_API_KEY=sk-xxxxxxxxxxxxxxx

# 日志级别
LOG_LEVEL=INFO
EOF

source .env
```

### 3. 启动依赖服务

```bash
# 终端 1：启动 BurnySC2 适配器
python3 serve_burny_adapter.py

# 终端 2：启动 SC2 MCP 服务（可选）
python3 sc2_mcp_server.py

# 终端 3：您的主程序（见下文）
```

---

## 快速开始

### 方式 1：离线诊断（无需 SC2）

**这是最快的方式来验证系统！**

```bash
cd /root/sc2agent

# 烟雾测试（3 秒内完成，无需任何依赖）
python3 diagnostics/run_decision_diagnostics.py --smoke-test

# 查看结果
cat diagnostics/results/decision_diag_summary.csv
open diagnostics/results/fig_*.png  # 或 xdg-open / eog（Linux）
```

**预期输出**：
```
CSV 摘要：
snapshot_id,policy,obs_profile,prompt_profile,is_correct
home_threat_001,mock:conservative_macro,runtime,current,True
home_threat_001,mock:threat_aware,runtime_plus_threat,threat_aware,True
...

图表：
- fig_obs_bucket_correct.png      观察对比
- fig_prompt_threat_recog.png     提示词对比
- fig_skills_legal_hit.png        技能对比
```

---

### 方式 2：完整诊断（所有组件）

```bash
# 运行 432 个诊断决策（~30-60 秒）
python3 diagnostics/run_decision_diagnostics.py \
    --all-policies \
    --all-profiles \
    --verbose

# 结果位置：
# diagnostics/results/decision_diag_results.json  （完整数据）
# diagnostics/results/decision_diag_summary.csv   （汇总表）
# diagnostics/results/fig_*.png                   （可视化图表）
```

---

### 方式 3：连接真实 Qwen API

```bash
# 设置 API 密钥（从阿里云 DashScope 获取）
export DASHSCOPE_API_KEY=sk-xxxxxxxxxxxxxxx

# 运行诊断，使用真实 LLM
python3 diagnostics/run_decision_diagnostics.py \
    --policy qwen:qwen-plus \
    --all-profiles \
    --verbose

# 会看到 API 调用和响应：
# qwen:qwen-plus 评估 snapshot home_threat_001...
# 威胁识别：100%  可操作正确性：92%
```

---

### 方式 4：集成到您的代码

```python
# my_agent.py
from sc2_controller import make_controller_state, detect_phase
from sc2_strategy import extract_strategy_context, infer_action_family
from sc2_skills import get_action_legal_mask, execute_action

# 初始化
controller = make_controller_state()

# 决策循环
for step in range(1000):
    # 获取合法动作
    legal_actions = get_action_legal_mask()
    
    if not legal_actions:
        break
    
    # 这里添加您的决策逻辑
    chosen_action = legal_actions[0]  # 简单起见
    
    # 执行动作
    result = execute_action(chosen_action)
    
    if not result.get('ok'):
        print(f"错误: {result}")
        break

print("完成！")
```

运行您的代码：
```bash
python3 my_agent.py
```

---

## 常见工作流

### 工作流 1：参数优化（最常见）

**目标**：提高赢率，增加海军推进

#### 步骤 1：识别问题
```bash
# 运行诊断
python3 diagnostics/run_decision_diagnostics.py --smoke-test

# 查看输出
cat diagnostics/results/decision_diag_summary.csv
# 看到：海军推进选择率 = 0%
```

#### 步骤 2：修改参数

编辑 `sc2_controller.py`：
```python
# 原值
ATTACK_PUSH_COMMIT_THRESHOLD = 6

# 新值（更激进）
ATTACK_PUSH_COMMIT_THRESHOLD = 4
```

#### 步骤 3：测试修改

```bash
# 重新运行诊断
python3 diagnostics/run_decision_diagnostics.py --smoke-test

# 检查改进
python3 analyze_gate_calibration_v54.py
```

#### 步骤 4：对比结果

```bash
# 对比新旧结果
diff marine_rush_old_20260421.json marine_rush_new_20260421.json

# 查看关键指标变化
python3 compare_gate_tuning_v54.py
```

### 工作流 2：诊断特定问题

```bash
# 只测试家园防守场景
python3 diagnostics/run_decision_diagnostics.py \
    --category home_threat \
    --policy mock:threat_aware \
    --verbose

# 只测试特定 LLM
python3 diagnostics/run_decision_diagnostics.py \
    --policy qwen:qwen-plus \
    --obs-profiles runtime runtime_plus_threat \
    --verbose
```

### 工作流 3：完整游戏评估

```bash
# 运行完整游戏基准测试
python3 benchmark_strategy.py \
    --mode marine_rush \
    --episodes 5 \
    --difficulty Hard

# 生成报告
python3 generate_report_viz.py marine_rush_20260424_120000.json

# 查看可视化
open benchmark_reports/report_*.png
```

---

## 故障排查

### 问题 1：诊断工具找不到快照

**症状**：
```
FileNotFoundError: diagnostics/sample_snapshots.jsonl not found
```

**解决方案**：
```bash
# 重新生成快照
cd /root/sc2agent
python3 diagnostics/_gen_snapshots.py

# 验证生成
ls -la diagnostics/sample_snapshots.jsonl
```

---

### 问题 2：API 连接错误

**症状**：
```
ConnectionError: Failed to connect to http://127.0.0.1:9000
```

**解决方案**：
```bash
# 检查适配器是否运行
curl http://127.0.0.1:9000/status

# 如果失败，启动适配器
python3 serve_burny_adapter.py

# 检查日志
tail -f adapter_9000.log
```

---

### 问题 3：Qwen API 认证失败

**症状**：
```
HTTP 401: Authentication failed for Qwen API
```

**解决方案**：
```bash
# 验证 API 密钥设置
echo $DASHSCOPE_API_KEY

# 重新设置（从阿里云获取新密钥）
export DASHSCOPE_API_KEY=sk-xxxxxxxxxxxxxxx

# 测试连接
python3 -c "from diagnostics.policy_backends import QwenPolicy; p = QwenPolicy(); print(p.policy_config)"
```

---

### 问题 4：内存不足

**症状**：
```
MemoryError: Unable to allocate memory
```

**解决方案**：
```bash
# 减少诊断并行度
python3 diagnostics/run_decision_diagnostics.py \
    --all-policies \
    --all-profiles \
    --max-workers 2  # 降低并发

# 或只运行烟雾测试
python3 diagnostics/run_decision_diagnostics.py --smoke-test
```

---

### 问题 5：游戏进程未响应

**症状**：
```
Timeout: Game process did not respond after 30 seconds
```

**解决方案**：
```bash
# 增加超时时间
export SC2_ADAPTER_TIMEOUT=60

python3 diagnostics/run_decision_diagnostics.py --smoke-test

# 检查系统负载
top  # 查看 CPU/内存使用

# 重启适配器
pkill -f "serve_burny_adapter.py"
python3 serve_burny_adapter.py
```

---

## 学习资源

### 文档
- [SYSTEM_ARCHITECTURE.md](./SYSTEM_ARCHITECTURE.md) - 详细架构说明
- [API_GUIDE.md](./API_GUIDE.md) - API 参考文档

### 示例代码
```python
# 查看诊断工具源代码
cat diagnostics/run_decision_diagnostics.py

# 查看策略层实现
cat sc2_strategy.py  # ~500 行

# 查看过渡状态机
cat sc2_transit.py   # ~400 行

# 查看单元测试（学习如何使用 API）
cat test_transit_layer.py
cat test_controller_layer.py
```

### 快速参考

#### 导入关键模块
```python
# 完整导入
from sc2_controller import make_controller_state, detect_phase
from sc2_transit import make_transit_state, advance_transit_state
from sc2_strategy import extract_strategy_context
from sc2_skills import execute_action, get_action_legal_mask
from sc2_hierarchy import StrategyDirective, OpponentBelief

# 诊断工具
from diagnostics.run_decision_diagnostics import run_diagnostics
from diagnostics.metrics import calculate_accuracy
```

#### 最常用的函数
```python
# 1. 获取游戏状态
legal_actions = get_action_legal_mask()  # 可做的动作

# 2. 分析
phase = detect_phase(context)            # 当前游戏阶段
family = infer_action_family(action)     # 动作类型

# 3. 执行
result = execute_action(chosen_action)   # 执行并返回结果

# 4. 诊断
run_diagnostics(policy='mock:threat_aware', verbose=True)
```

---

## 下一步

### 建议的学习路径

1. **Day 1**：运行烟雾测试，理解诊断工具
   ```bash
   python3 diagnostics/run_decision_diagnostics.py --smoke-test
   ```

2. **Day 2**：读完整架构文档，理解 5 层设计
   - [SYSTEM_ARCHITECTURE.md](./SYSTEM_ARCHITECTURE.md)

3. **Day 3**：修改一个参数并测试
   ```python
   # 编辑 sc2_controller.py
   ATTACK_PUSH_COMMIT_THRESHOLD = 4  # 从 6 改为 4
   # 重新测试
   ```

4. **Day 4**：运行完整诊断（432 个决策）
   ```bash
   python3 diagnostics/run_decision_diagnostics.py --all-policies --all-profiles
   ```

5. **Day 5**：集成到您的代码并运行游戏

---

## 关键概念速查

| 概念 | 说明 | 文件 |
|------|------|------|
| **状态机** | 游戏状态的分层表示 | `sc2_transit.py` |
| **阶段检测** | 识别当前游戏阶段 | `sc2_controller.py` |
| **策略指令** | 高层游戏目标 | `sc2_hierarchy.py` |
| **快照** | 离线诊断的测试用例 | `diagnostics/` |
| **观察** | 游戏状态的文本表示 | `sc2_strategy.py` |
| **合法动作** | 当前可执行的游戏动作 | `serve_burny_adapter.py` |
| **指标** | 决策质量的评估指标 | `diagnostics/metrics.py` |

---

## 支持和反馈

- **问题**：检查 [故障排查](#故障排查) 部分
- **文档**：查看 [SYSTEM_ARCHITECTURE.md](./SYSTEM_ARCHITECTURE.md) 和 [API_GUIDE.md](./API_GUIDE.md)
- **示例**：运行 `diagnostics/run_decision_diagnostics.py` 查看完整示例
- **测试**：运行 `pytest test_*.py` 查看单元测试

---

**文档版本**：1.0  
**最后更新**：2026-04-24  
**难度**：初级 → 中级
