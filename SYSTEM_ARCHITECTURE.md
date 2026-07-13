# SC2 Agent 系统架构文档

## 1. 系统概述

SC2 Agent 是一个为星际争霸 II 游戏设计的分层决策控制系统，采用模块化架构，将复杂的游戏决策分解为多个独立的层级，从而实现高度可测试和可维护的智能体设计。

### 核心目标
- **分层决策**：通过策略层 → 层级层 → 控制器层 → 过渡层的分离，实现决策的清晰传递
- **可观测性**：详细的状态追踪和诊断能力，支持离线分析
- **可扩展性**：支持多种 LLM 后端（Mock、Qwen、其他 API）
- **实验友好**：完整的诊断工具链，支持 A/B 测试和参数调优

---

## 2. 分层架构设计

系统采用**5 层架构**，自下而上为：

```
┌─────────────────────────────────────────────┐
│  5. 适配器层 (Adapter Layer)                  │
│     serve_burny_adapter.py                  │
│     - FastAPI 服务                           │
│     - 环境状态管理                           │
│     - 观察构建（Observation Building）       │
└─────────────────────────────────────────────┘
                      ▲
                      │ 状态反馈
                      ▼
┌─────────────────────────────────────────────┐
│  4. 技能层 (Skills Layer)                     │
│     sc2_skills.py                           │
│     - 适配器调用包装                         │
│     - 策略文档检索 (RAG)                    │
│     - 动作重排序 (Action Reranking)          │
└─────────────────────────────────────────────┘
                      ▲
                      │ 决策执行
                      ▼
┌─────────────────────────────────────────────┐
│  3. 层级层 (Hierarchy Layer)                  │
│     sc2_hierarchy.py                        │
│     - 策略指令生成 (StrategyDirective)      │
│     - 对手信念推理 (OpponentBelief)         │
│     - 多轮对话管理                           │
└─────────────────────────────────────────────┘
                      ▲
                      │ 策略指导
                      ▼
┌─────────────────────────────────────────────┐
│  2. 控制器层 (Controller Layer)               │
│     sc2_controller.py                       │
│     - 游戏阶段检测 (Phase Detection)        │
│     - 技能选择 (Skill Selection)            │
│     - 冷却时间管理 (Cooldown Management)     │
│     - 攻击推进 FSM (Attack Push FSM)        │
└─────────────────────────────────────────────┘
                      ▲
                      │ 状态转换
                      ▼
┌─────────────────────────────────────────────┐
│  1. 过渡层 (Transit Layer)                    │
│     sc2_transit.py                          │
│     - 行军状态机 (March State Machine)      │
│     - 路点追踪 (Waypoint Tracking)          │
│     - 威胁评估 (Threat Assessment)          │
└─────────────────────────────────────────────┘
                      ▲
                      │ 可观测状态
                      ▼
┌─────────────────────────────────────────────┐
│  0. 策略层 (Strategy Layer)                   │
│     sc2_strategy.py                         │
│     - 提示词构建 (Prompt Building)          │
│     - 动作族推理 (Action Family Inference)   │
│     - RAG 数据库查询                        │
│     - 观察解析 (Observation Parsing)        │
└─────────────────────────────────────────────┘
```

---

## 3. 各层详细说明

### 3.1 策略层 (sc2_strategy.py)

**职责**：
- 从观察文本中提取关键信息
- 构建 LLM 提示词
- 推理和规范化动作
- 管理 RAG 知识库

**关键函数**：
```python
# 观察解析
_section_text(obs_text, name)          # 提取命名的观察块
_extract_int/bool/token(...)           # 正则提取关键信息

# 提示词构建
build_prompt_strategy_brief()          # 构建简洁的策略提示
extract_strategy_context()             # 从观察中提取上下文

# 动作处理
normalize_action_text(action_text)     # 规范化动作文本
infer_action_family(action_text)       # 推理动作族（NO_OP/TRAIN/DEFEND 等）

# RAG（检索增强生成）
retrieve_strategy_docs(query, topk)    # 检索相关的策略文档
rerank_scored_actions(actions)         # 根据策略重排序动作
```

**数据结构**：
- `obs_text`：观察块格式 `[Resources][Military][Visible Hostiles][Info]...`
- 策略文档库：SQLite 数据库 + JSON 向量化

---

### 3.2 过渡层 (sc2_transit.py)

**职责**：
- 管理行军状态机（从基地到敌人基地）
- 追踪路点进度
- 记录威胁级别和分流事件

**状态机**：
```
ASSEMBLE         → 在基地集结足够的军队
  ↓
MARCHING         → 向敌人基地行军
  ├→ MID_TRANSIT    (在行军中接触敌人)
  ├→ NEAR_ENEMY     (接近敌人基地)
  └→ AT_ENEMY       (到达敌人基地)
  
行军中如果威胁：
  ├→ BASE_UNDER_SIEGE (家里遭进攻，决定是否回防)
  └→ ORDERLY_RETREAT  (重新集结)

关键阈值（已优化）：
- assemble_threshold = 4       # 最少 4 个海军陆战队启动行军
- base_commit_threshold = 1    # 家被打后有 1 个就能推进
- march_steps 计数器            # 行军耗时
```

**路点追踪**：
```
WP0: HOME_RALLY        (基地集结)
WP1: MID_TRANSIT       (行军中，未接近)
WP2: NEAR_ENEMY        (接近敌人基地)
WP3: AT_ENEMY          (到达并进攻)
```

**关键输出**：
```
transit_state = {
    'transit_stage': 'MARCHING',
    'march_steps': 42,
    'detour_count': 2,
    'enemy_contact_during_transit_steps': 15,
    ...
}
```

---

### 3.3 控制器层 (sc2_controller.py)

**职责**：
- 检测当前游戏阶段
- 选择合适的技能（Scout/Defend/Attack/Expand）
- 管理技能冷却
- 驱动攻击推进 FSM

**游戏阶段**：
```python
PHASE_BUILD_ORDER      # 0-2:00, 初期建筑/工人建设
PHASE_MACRO_EXPAND     # 第二个基地扩张阶段
PHASE_AGGRESSION       # 军队集结与进攻准备
PHASE_CRISIS_DEFEND    # 敌人进攻或家里被打
```

**技能冷却管理**：
```python
DEFAULT_TTL_BY_KEY = {
    "SCOUT": 40,
    "DEFEND_WORKERS": 28,
    "ATTACK_ARMY": 24,
    "EXPAND": 100,
    "BUILD_BARRACKS": 18,
    "BUILD_SUPPLY_DEPOT": 8,
    "NO_OP": 4,
}
```

**攻击推进 FSM（已优化）**：
```
关键阈值（攻击参数）：
- ATTACK_PUSH_COMMIT_THRESHOLD = 4 ↓ (from 6)
  # 需要 4 个海军进入 rally_forward 状态

- ATTACK_PUSH_TIMING_OVERRIDE_STEP = 180 ↓ (from 320)
  # 在第 180 步强制推进（游戏时间 3:00）

- ATTACK_PUSH_TIMING_OVERRIDE_MIN = 3 ↓ (from 4)
  # 最少 3 个海军可强制推进

- ATTACK_PUSH_REPUSH_THRESHOLD = 3 ↓ (from 8)
  # 军队消耗回 3 个后可重新推进

- ATTACK_PUSH_REBUILD_THRESHOLD = 2 ↓ (from 8)
  # 军队回归基地重建的阈值
```

**状态追踪**：
```python
tactical_lock = {
    'locked_skill': 'ATTACK_PUSH_THROUGH',
    'remaining_steps': 24,
    'commit_threshold': 4,
    'intent_committed': True,  # 是否锁定进攻
    'stage': 'FORCE_ADVANCE',
    ...
}
```

---

### 3.4 层级层 (sc2_hierarchy.py)

**职责**：
- 生成高层策略指令
- 推理对手意图和威胁
- 管理多轮对话上下文

**数据结构**：

#### StrategyDirective
```python
@dataclass
class StrategyDirective:
    primary_goal: str           # 主要目标，如 "AGGRESSIVE_EXPAND"
    secondary_goal: str         # 次要目标
    phase_anchor: str           # 对应的游戏阶段
    commit_for_steps: int       # 承诺执行步数
    trigger_condition: str      # 触发条件
    preferred_families: List[str]  # 优选动作族
    avoid_families: List[str]      # 避免的动作族
    success_signals: List[str]     # 成功信号列表
    source: str                 # 来源（heuristic/llm_generated）
    ...
```

#### OpponentBelief
```python
@dataclass
class OpponentBelief:
    likely_strategy: str        # 推理出的对手策略
    confidence: float           # 置信度 [0, 1]
    threat_window: str          # 威胁时间窗
    expected_units_next: List[str]  # 预期下一批单位
    recommended_response: str   # 建议的应对方式
    ...
```

**关键函数**：
```python
# 策略解析
_extract_first_json(text)       # 从 LLM 回复中提取 JSON
_section_text(obs_text, name)   # 提取观察块

# 对手分析
_enemy_race(obs_text)           # 提取敌人种族
_visible_hostile_lines(obs_text) # 提取可见敌人列表
_history_action_families(history) # 历史动作族统计
```

---

### 3.5 技能层 (sc2_skills.py)

**职责**：
- 包装适配器 API 调用
- 实现 RAG 检索和重排序
- 提供可复用的技能函数

**关键技能**：
```python
def get_status() -> Dict             # 获取适配器状态
def get_action_legal_mask() -> List  # 获取合法动作
def execute_action(action: str)      # 执行动作
def get_game_loop_num() -> int       # 获取当前游戏帧

# RAG 相关
def retrieve_strategy_docs(query)    # 检索策略文档
def rerank_scored_actions(actions)   # 基于策略重排序

# LLM 调用
def get_threat_assessment()          # 威胁评估
def get_macro_decision()             # 宏观决策
def get_micro_decision()             # 微观决策
```

**环境配置**：
```bash
SC2_ADAPTER_BASE=http://127.0.0.1:9000    # BurnySC2 适配器
SC2_STARWM_BASE=http://127.0.0.1:8000     # 星际争霸 WM 服务
SC2_STRATEGY_RAG_DB=data/sc2_strategy_rag.sqlite3
SC2_STRATEGY_RAG_CORPUS=data/sc2_strategy_corpus.json
```

---

### 3.6 适配器层 (serve_burny_adapter.py)

**职责**：
- FastAPI 服务，暴露游戏接口
- 管理游戏状态和观察
- 提供"合法动作"、"游戏状态"等端点

**主要端点**：
```
GET /status                 # 返回适配器运行状态
GET /game_loop_num          # 当前游戏帧号
GET /obs_text               # 当前观察文本
GET /action_legal_mask      # 合法动作列表
POST /step                  # 执行一步游戏
POST /reset                 # 重置游戏
```

**观察结构**：
```python
ResourceSnapshot:
  - minerals, vespene       # 资源
  - supply_used/cap/left    # 补给
  - workers, army_supply    # 单位
  - townhalls, idle_townhalls

DerivedSignals:
  - supply_block_risk       # 补给风险
  - can_afford_*            # 能否购买
  - enemy_visible_total     # 敌人可见数量
  - under_attack_now        # 是否被进攻
  - defense_urgency         # 防守紧急度
```

---

## 4. 数据流

### 4.1 单步决策流程

```
游戏状态 (Frame N)
    ↓
[适配器] 生成 obs_text (资源/单位/敌人)
    ↓
[策略层] 解析观察，提取上下文
    ↓
[过渡层] 更新行军状态机
    ↓
[控制器] 检测阶段，选择技能
    ↓
[层级层] 生成策略指令和对手信念
    ↓
[技能层] 调用 LLM (Qwen / Mock)
    ↓
LLM 回复 (决策理由 + 建议动作)
    ↓
[策略层] 重排序动作，选择最佳
    ↓
[适配器] 执行动作
    ↓
游戏状态 (Frame N+1)
```

### 4.2 观察格式示例

```
[Resources]
Minerals: 450
Vespene: 100
Supply (Used/Cap): 42/48

[Military]
Marines: 8 (in_rally_forward)
SCVs: 16
Enemy Visible: 2

[Visible Hostiles]
- Zergling at main base
- Drone scouts

[Info]
Under Attack: True
Defense Urgency: HIGH
Phase: CRISIS_DEFEND
```

---

## 5. 诊断工具链

### 5.1 离线诊断框架

位置：`diagnostics/` 目录

**核心文件**：
```
_gen_snapshots.py           # 生成测试快照
policy_backends.py          # Mock 和 Qwen 后端
obs_profiles.py             # 观察配置变体
prompt_profiles.py          # 提示词变体
metrics.py                  # 评估指标
run_decision_diagnostics.py # CLI 入口
```

**快照格式** (`sample_snapshots.jsonl`)：
```json
{
  "id": "home_threat_001",
  "category": "home_threat",
  "obs_runtime": "[Resources]...",
  "legal_actions": ["attack", "defend", "do_nothing"],
  "expected_good_actions": ["defend"],
  "expected_action_buckets": ["DEFEND"],
  "notes": "Zergling rush detected at home"
}
```

### 5.2 诊断模式

```bash
# 1. 烟雾测试（3 条快照，快速验证）
python3 diagnostics/run_decision_diagnostics.py --smoke-test

# 2. 完整诊断（432 个决策）
python3 diagnostics/run_decision_diagnostics.py --all-policies --all-profiles

# 3. 测试特定快照类型
python3 diagnostics/run_decision_diagnostics.py \
    --category home_threat \
    --policy mock:threat_aware

# 4. 接真实 Qwen API
DASHSCOPE_API_KEY=<key> python3 diagnostics/run_decision_diagnostics.py \
    --policy qwen:qwen-plus \
    --all-profiles
```

### 5.3 评估指标

```python
# 正确率指标
threat_recognition      # 威胁识别准确率
action_correctness      # 动作正确率
legal_action_hit        # 合法动作命中率

# 覆盖率指标
obs_profile_coverage    # 观察配置覆盖率
prompt_profile_coverage # 提示词覆盖率
skill_profile_coverage  # 技能覆盖率

# 输出
results/
  decision_diag_results.json     # 完整决策结果
  decision_diag_summary.csv      # 汇总表格
  fig_obs_bucket_correct.png     # 观察对比图
  fig_prompt_threat_recog.png    # 提示词对比图
  fig_skills_legal_hit.png       # 技能对比图
```

---

## 6. 参数调优指南

### 6.1 攻击参数（sc2_controller.py）

```python
# 更激进的进攻
ATTACK_PUSH_COMMIT_THRESHOLD = 4        # ↓ 降低需要的海军数量
ATTACK_PUSH_TIMING_OVERRIDE_STEP = 180  # ↓ 更早强制推进
ATTACK_PUSH_REPUSH_THRESHOLD = 3        # ↓ 更快恢复推进
ATTACK_PUSH_REBUILD_THRESHOLD = 2       # ↓ 更快回归基地

# 更保守的进攻
ATTACK_PUSH_COMMIT_THRESHOLD = 8        # ↑ 等待更多海军
ATTACK_PUSH_TIMING_OVERRIDE_STEP = 300  # ↑ 延迟推进
```

### 6.2 过渡参数（sc2_transit.py）

```python
# 更激进的行军
assemble_threshold = 3                  # ↓ 最少兵力出发
base_commit_threshold = max(1, t // 6)  # ↓ 允许单个海军推进

# 更保守的行军
assemble_threshold = 6                  # ↑ 等待更多兵力
base_commit_threshold = max(2, t // 2)  # ↑ 需要更多兵力才推进
```

### 6.3 调优工作流

1. **识别问题**：运行诊断，找出失败的决策
2. **修改参数**：根据根因调整阈值
3. **离线测试**：用诊断工具验证快照上的改进
4. **基准测试**：运行完整游戏评估赢率变化
5. **分析结果**：对比 JSON 输出中的关键指标

---

## 7. 测试套件

### 7.1 单元测试

```bash
# 过渡层测试
pytest test_transit_layer.py -xvs

# 控制器层测试
pytest test_controller_layer.py -xvs

# 层级层测试
pytest test_hierarchy_layer.py -xvs

# 策略层测试
pytest test_strategy_layer.py -xvs

# 完整集成测试
pytest test_orchestration_view_layer.py -xvs
```

### 7.2 基准测试

```bash
# Marine Rush 评估
python3 benchmark_strategy.py --mode marine_rush --episodes 5

# 完整策略评估
python3 evaluate_local_modes.py --all-modes

# 攻击推进参数扫描
python3 evaluate_attack_threshold_ablation.py --sweep
```

---

## 8. 配置和环保量

### 8.1 环境变量

```bash
# 适配器
SC2_ADAPTER_BASE=http://127.0.0.1:9000
SC2_STARWM_BASE=http://127.0.0.1:8000
SC2_STARWM_API_KEY=<key>
SC2_STARWM_MODEL=starwm

# RAG 和策略
SC2_STRATEGY_RAG_DB=data/sc2_strategy_rag.sqlite3
SC2_STRATEGY_RAG_CORPUS=data/sc2_strategy_corpus.json
SC2_STRATEGY_RAG_TOPK=3

# LLM API
DASHSCOPE_API_KEY=<key>  # 用于 Qwen 诊断
```

### 8.2 性能调整

```python
# 延迟控制（诊断工具中）
delay_between_calls = 0.5  # API 调用间隔（秒）

# 超时
adapter_timeout = 20.0     # 适配器响应超时
llm_timeout = 30.0         # LLM 响应超时
```

---

## 9. 常见工作流

### 9.1 快速启动开发

```bash
cd /root/sc2agent

# 1. 运行烟雾测试（验证环境）
python3 diagnostics/run_decision_diagnostics.py --smoke-test

# 2. 运行完整诊断（评估所有组件）
python3 diagnostics/run_decision_diagnostics.py --all-policies --all-profiles

# 3. 查看结果
cat diagnostics/results/decision_diag_summary.csv
open diagnostics/results/fig_*.png
```

### 9.2 参数优化循环

```bash
# 1. 测试当前参数
python3 benchmark_strategy.py --mode marine_rush --episodes 3

# 2. 分析结果
python3 analyze_gate_calibration_v54.py

# 3. 修改参数（编辑 sc2_controller.py 或 sc2_transit.py）

# 4. 重新测试
python3 benchmark_strategy.py --mode marine_rush --episodes 3

# 5. 对比结果
diff marine_rush_old.json marine_rush_new.json
```

### 9.3 集成和调试

```bash
# 启动服务
python3 serve_burny_adapter.py &
python3 sc2_mcp_server.py &

# 运行游戏
python3 run_local_strategy_eval.py --game-count 5

# 检查日志
tail -f adapter_9000.log
```

---

## 10. 架构优势和权衡

### 优势
✅ **模块化**：每层独立测试和修改  
✅ **可观测性**：详细的状态追踪和诊断  
✅ **灵活性**：支持多个 LLM 后端  
✅ **离线测试**：无需启动 SC2 环境快速迭代  
✅ **参数调优**：明确的阈值和易于修改的配置

### 权衡
⚠️ **计算开销**：5 层架构增加延迟  
⚠️ **状态复杂度**：多层状态同步需要谨慎  
⚠️ **错误传播**：下层错误可能影响上层决策  

---

## 11. 最近的优化（当前版本）

### 11.1 攻击推进激进化

为了提高赢率，系统已调整以下参数以启用更激进的进攻：

| 参数 | 旧值 | 新值 | 目的 |
|------|------|------|------|
| `ATTACK_PUSH_COMMIT_THRESHOLD` | 6 | 4 | 用更少兵力进攻 |
| `ATTACK_PUSH_TIMING_OVERRIDE_STEP` | 320 | 180 | 更早强制推进 |
| `ATTACK_PUSH_TIMING_OVERRIDE_MIN` | 4 | 3 | 最少兵力降低 |
| `ATTACK_PUSH_REPUSH_THRESHOLD` | 8 | 3 | 更快恢复推进 |
| `ATTACK_PUSH_REBUILD_THRESHOLD` | 8 | 2 | 更快回防重建 |
| `assemble_threshold` (transit) | 6 | 4 | 更快启动行军 |
| `base_commit_threshold` | `max(2, t//3)` | `max(1, t//4)` | 允许小兵力推进 |

### 11.2 LLM 集成升级

- 从 `http.client` + DashScope 原生 API 升级到 `requests` + OpenAI 兼容端点
- 添加速率限制防止 API 节流
- 支持 `qwen-plus` 和 `qwen-max` 模型

---

## 12. 下一步建议

1. **性能监控**：添加性能指标收集（延迟、QPS）
2. **自适应参数**：根据游戏进度动态调整阈值
3. **更多后端**：支持 Claude、GPT-4 等其他 LLM
4. **分布式测试**：并行运行多个游戏评估
5. **在线学习**：基于游戏结果自动调优参数

---

## 附录 A：关键数据结构速查

### 资源快照
```python
{
    "minerals": int,
    "vespene": int,
    "supply_used": int,
    "supply_cap": int,
    "workers": int,
    "army_supply": int,
}
```

### 策略指令
```python
StrategyDirective(
    primary_goal: str,
    secondary_goal: str,
    phase_anchor: str,
    commit_for_steps: int,
    trigger_condition: str,
)
```

### 过渡状态
```python
{
    "transit_stage": str,  # ASSEMBLE|MARCHING|AT_OBJECTIVE|REGROUP
    "march_steps": int,
    "detour_count": int,
    "current_waypoint_id": int,  # 0-3
}
```

### 控制器状态
```python
{
    "current_phase": str,  # BUILD_ORDER|MACRO_EXPAND|AGGRESSION|CRISIS_DEFEND
    "tactical_lock": dict,
    "cooldowns": dict,
}
```

---

**文档更新时间**：2026-04-24  
**系统版本**：v0.5.4（攻击激进化优化）
