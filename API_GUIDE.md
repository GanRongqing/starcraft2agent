# SC2 Agent API 和集成指南

## 1. 适配器 API 参考

### 1.1 基础端点

#### GET /status
获取适配器运行状态

**请求**：
```bash
curl http://127.0.0.1:9000/status
```

**响应**：
```json
{
  "ok": true,
  "game_running": true,
  "game_loop": 234,
  "agent_alive": true,
  "message": "Game in progress"
}
```

---

#### GET /game_loop_num
获取当前游戏帧号（0-based）

**请求**：
```bash
curl http://127.0.0.1:9000/game_loop_num
```

**响应**：
```json
{
  "game_loop_num": 234
}
```

---

#### GET /obs_text
获取当前观察文本（人类可读格式）

**请求**：
```bash
curl http://127.0.0.1:9000/obs_text
```

**响应**：
```
[Resources]
Minerals: 450 (pending: 0)
Vespene: 100 (pending: 0)
Supply (Used/Cap/Left): 42/48/6

[Military]
Marines: 8 (in_rally_forward: 3)
SCVs: 16 (idle: 2)
Barracks: 1 (rally: forward_base)

[Visible Hostiles]
- Zergling (main base)
- Drone scouts (2 count)

[Info]
Under Attack: True
Defense Urgency: HIGH
Enemy Race: Zerg
Army Ready: False
```

---

#### GET /action_legal_mask
获取当前合法动作列表

**请求**：
```bash
curl http://127.0.0.1:9000/action_legal_mask
```

**响应**：
```json
{
  "legal_actions": [
    "attack_with_army",
    "defend_with_workers",
    "build_supply_depot",
    "train_scv",
    "scout_with_unit",
    "do_nothing"
  ]
}
```

---

### 1.2 操作端点

#### POST /step
执行一个游戏步骤

**请求**：
```bash
curl -X POST http://127.0.0.1:9000/step \
  -H "Content-Type: application/json" \
  -d '{
    "action": "train_scv",
    "reason": "需要更多工人来收集资源"
  }'
```

**参数**：
- `action` (string, 必需)：动作名称，必须在合法动作列表中
- `reason` (string, 可选)：动作推理（用于日志）

**响应**：
```json
{
  "ok": true,
  "game_loop": 235,
  "action_executed": "train_scv",
  "next_obs_snippet": "[Resources]\nMinerals: 425...",
  "game_status": "running"
}
```

**错误响应**：
```json
{
  "ok": false,
  "error": "Action 'invalid_action' not in legal_mask",
  "legal_actions": ["attack_with_army", "do_nothing"]
}
```

---

#### POST /reset
重置游戏到初始状态

**请求**：
```bash
curl -X POST http://127.0.0.1:9000/reset
```

**响应**：
```json
{
  "ok": true,
  "message": "Game reset to frame 0",
  "game_loop": 0,
  "obs_text": "[Resources]..."
}
```

---

#### POST /set_difficulty
设置对手难度

**请求**：
```bash
curl -X POST http://127.0.0.1:9000/set_difficulty \
  -H "Content-Type: application/json" \
  -d '{"difficulty": "Hard"}'
```

**参数**：
- `difficulty` (string)：`VeryEasy` | `Easy` | `Medium` | `Hard` | `VeryHard` | `CheatVision` | `CheatMoney`

**响应**：
```json
{
  "ok": true,
  "difficulty": "Hard"
}
```

---

## 2. 技能层 API

### 2.1 导入

```python
from sc2_skills import (
    get_status,
    get_action_legal_mask,
    execute_action,
    get_game_loop_num,
    get_threat_assessment,
    get_macro_decision,
    retrieve_strategy_docs,
    rerank_scored_actions,
)
```

### 2.2 核心函数

#### get_status()
获取系统状态

```python
status = get_status()
print(status)
# {
#   'ok': True,
#   'game_running': True,
#   'game_loop': 234,
#   'agent_alive': True
# }
```

---

#### get_action_legal_mask()
获取当前合法动作

```python
actions = get_action_legal_mask()
print(actions)
# ['attack_with_army', 'defend_with_workers', 'do_nothing', ...]
```

---

#### execute_action(action_text: str, reason: str = "")
执行动作

```python
result = execute_action(
    action="train_scv",
    reason="补充工人以加快资源采集"
)
print(result)
# {
#   'ok': True,
#   'game_loop': 235,
#   'action_executed': 'train_scv'
# }
```

---

#### get_game_loop_num()
获取当前游戏帧号

```python
loop_num = get_game_loop_num()
print(loop_num)  # 234
```

---

#### retrieve_strategy_docs(query: str, topk: int = 3)
从 RAG 数据库检索相关策略文档

```python
docs = retrieve_strategy_docs(
    query="如何对抗快速 Zergling 进攻",
    topk=5
)
for doc in docs:
    print(f"- {doc['title']}: {doc['content'][:100]}...")
```

**返回格式**：
```python
[
    {
        'id': 'strategy_001',
        'title': 'Early Game Defense Strategy',
        'content': '...',
        'relevance_score': 0.87
    },
    ...
]
```

---

#### rerank_scored_actions(actions: List[Dict]) -> List[Dict]
基于策略重排序动作

```python
actions_with_scores = [
    {'action': 'attack_with_army', 'score': 0.5},
    {'action': 'expand', 'score': 0.3},
    {'action': 'defend', 'score': 0.8},
]

reranked = rerank_scored_actions(actions_with_scores)
# 可能重排为 defend > attack_with_army > expand
```

---

### 2.3 LLM 决策函数（可选）

#### get_threat_assessment(obs_text: str) -> Dict
获取威胁评估

```python
threat = get_threat_assessment(obs_text)
# {
#   'threat_level': 'HIGH',
#   'threat_type': 'rush_attack',
#   'recommended_action': 'defend_workers',
#   'confidence': 0.92
# }
```

---

#### get_macro_decision(context: Dict) -> str
获取宏观决策

```python
decision = get_macro_decision({
    'phase': 'MACRO_EXPAND',
    'resources': 'abundant',
    'enemy_threat': 'low'
})
# '建立第二个基地'
```

---

## 3. 控制器层 API

### 3.1 导入

```python
from sc2_controller import (
    make_controller_state,
    detect_phase,
    select_skill,
    advance_controller,
    set_attack_plan_config,
)
```

### 3.2 核心函数

#### make_controller_state() -> Dict
创建新的控制器状态

```python
controller = make_controller_state()
print(controller)
# {
#   'current_phase': 'BUILD_ORDER',
#   'cooldowns': {},
#   'tactical_lock': {...}
# }
```

---

#### detect_phase(context: Dict) -> str
检测当前游戏阶段

```python
phase = detect_phase({
    'under_attack_now': False,
    'army_supply': 8,
    'time_seconds': 180,
    'townhalls': 1,
    'army_ready_to_attack': False
})
print(phase)
# 'PHASE_MACRO_EXPAND' 或 'PHASE_AGGRESSION' 等
```

**返回值**：
- `PHASE_BUILD_ORDER`：初期建筑（0-120秒）
- `PHASE_MACRO_EXPAND`：扩张阶段（120-300秒）
- `PHASE_AGGRESSION`：进攻准备（300+秒，军队充足）
- `PHASE_CRISIS_DEFEND`：防守危机（敌人进攻或威胁高）

---

#### select_skill(controller: Dict, context: Dict) -> str
根据状态选择技能

```python
skill = select_skill(controller, context)
print(skill)
# 'SCOUT' 或 'ATTACK_ARMY' 等
```

---

#### set_attack_plan_config(controller: Dict, **kwargs) -> Dict
设置攻击计划配置

```python
controller = set_attack_plan_config(
    controller,
    threshold_marines=4,           # 攻击需要的海军数
    timing_override_step=180,      # 强制推进的步数
    timing_override_min=3          # 强制推进的最少兵力
)
```

---

## 4. 过渡层 API

### 4.1 导入

```python
from sc2_transit import (
    make_transit_state,
    advance_transit_state,
    get_march_action,
    detect_regroup_reason,
)
```

### 4.2 核心函数

#### make_transit_state(assemble_threshold: int = 4) -> Dict
创建新的过渡状态

```python
transit = make_transit_state(assemble_threshold=4)
print(transit)
# {
#   'transit_stage': 'ASSEMBLE',
#   'march_steps': 0,
#   'current_waypoint_id': 0,
#   'detour_count': 0,
#   ...
# }
```

---

#### advance_transit_state(transit: Dict, context: Dict) -> Dict
推进过渡状态机

```python
transit = advance_transit_state(transit, {
    'marine_count': 4,
    'under_attack_now': False,
    'army_reached_enemy_base': False,
    'enemy_army_visible': 2
})
# 根据输入更新 transit_stage 和相关计数器
```

---

#### get_march_action(transit: Dict) -> str
根据过渡状态获取行军动作

```python
action = get_march_action(transit)
# 'march_to_enemy' 或 'regroup' 或 'assemble_more' 等
```

---

## 5. 层级层 API

### 5.1 导入

```python
from sc2_hierarchy import (
    StrategyDirective,
    OpponentBelief,
    generate_strategy_directive,
    infer_opponent_belief,
)
```

### 5.2 数据类

#### StrategyDirective
```python
@dataclass
class StrategyDirective:
    primary_goal: str
    secondary_goal: str
    phase_anchor: str
    commit_for_steps: int
    trigger_condition: str
    preferred_families: List[str] = field(default_factory=list)
    avoid_families: List[str] = field(default_factory=list)
    success_signals: List[str] = field(default_factory=list)
    rationale: str = ""
    generated_at_step: int = 0
```

**使用示例**：
```python
directive = StrategyDirective(
    primary_goal="AGGRESSIVE_EXPAND",
    secondary_goal="SCOUT_ENEMY",
    phase_anchor="PHASE_MACRO_EXPAND",
    commit_for_steps=60,
    trigger_condition="army_supply >= 14 AND time_seconds >= 300",
    preferred_families=["BUILD_STRUCTURE", "TRAIN_UNIT"],
    success_signals=["townhall_count >= 2"]
)
```

---

#### OpponentBelief
```python
@dataclass
class OpponentBelief:
    likely_strategy: str
    confidence: float
    threat_window: str
    expected_units_next: List[str] = field(default_factory=list)
    recommended_response: str = ""
```

**使用示例**：
```python
belief = OpponentBelief(
    likely_strategy="EARLY_RUSH",
    confidence=0.85,
    threat_window="3:00-4:00",
    expected_units_next=["Zergling", "Ling x2"],
    recommended_response="Build supply depot and Marines for defense"
)
```

---

### 5.3 核心函数

#### generate_strategy_directive(obs_text: str, phase: str) -> StrategyDirective
生成策略指令

```python
directive = generate_strategy_directive(
    obs_text="[Resources]...",
    phase="PHASE_AGGRESSION"
)
print(directive)
# StrategyDirective(
#     primary_goal='AGGRESSIVE_EXPAND',
#     ...
# )
```

---

#### infer_opponent_belief(obs_text: str, history: List[Dict]) -> OpponentBelief
推理对手信念

```python
belief = infer_opponent_belief(
    obs_text="[Visible Hostiles]...",
    history=[
        {'step': 100, 'action_text': 'Zergling scouting'},
        {'step': 120, 'action_text': 'Multiple Zerglings advancing'}
    ]
)
print(belief)
# OpponentBelief(
#     likely_strategy='EARLY_RUSH',
#     confidence=0.85,
#     ...
# )
```

---

## 6. 策略层 API

### 6.1 导入

```python
from sc2_strategy import (
    extract_strategy_context,
    normalize_action_text,
    infer_action_family,
    build_prompt_strategy_brief,
    retrieve_strategy_docs,
)
```

### 6.2 观察解析

#### extract_strategy_context(obs_text: str) -> Dict
从观察中提取策略上下文

```python
context = extract_strategy_context(obs_text)
print(context)
# {
#   'resources': {'minerals': 450, 'vespene': 100},
#   'supply': {'used': 42, 'cap': 48},
#   'under_attack': True,
#   'threat_level': 'HIGH',
#   'phase_suggestion': 'CRISIS_DEFEND'
# }
```

---

#### normalize_action_text(action_text: str) -> str
规范化动作文本

```python
normalized = normalize_action_text("  attack   with   army  ")
print(normalized)
# 'attack with army'
```

---

#### infer_action_family(action_text: str) -> str
推理动作族

```python
family = infer_action_family("train 3 marines")
print(family)
# 'TRAIN'
```

**支持的动作族**：
- `NO_OP`：无操作
- `TRAIN`：训练单位
- `BUILD`：建造建筑
- `SCOUT`：侦察
- `ATTACK`：进攻
- `DEFEND`：防守
- `EXPAND`：扩张
- `MACRO`：宏观操作

---

### 6.3 提示词构建

#### build_prompt_strategy_brief(obs_text: str, strategy_docs: List[Dict] = None) -> str
构建策略提示词

```python
prompt = build_prompt_strategy_brief(
    obs_text=obs_text,
    strategy_docs=[...]
)
print(prompt)
# """
# 您是星际争霸 II 的专家玩家。
# 
# 当前观察：
# [Resources]
# ...
# 
# 相关策略文档：
# - Early Game Defense: ...
# 
# 请选择最优动作。
# """
```

---

## 7. 诊断工具 API

### 7.1 离线决策诊断

```bash
# 在 /root/sc2agent 目录下运行

# 快速验证（3 个快照）
python3 diagnostics/run_decision_diagnostics.py --smoke-test

# 完整诊断（所有快照 × 所有配置）
python3 diagnostics/run_decision_diagnostics.py \
    --all-policies \
    --all-profiles \
    --verbose

# 测试特定快照类型
python3 diagnostics/run_decision_diagnostics.py \
    --category home_threat \
    --policy mock:threat_aware

# 测试真实 LLM（Qwen）
DASHSCOPE_API_KEY=<key> python3 diagnostics/run_decision_diagnostics.py \
    --policy qwen:qwen-plus \
    --obs-profiles runtime runtime_plus_threat \
    --prompt-profiles current threat_aware
```

---

### 7.2 诊断结果查询

```python
import json

# 读取完整结果
with open('diagnostics/results/decision_diag_results.json') as f:
    results = json.load(f)

for result in results:
    print(f"Snapshot: {result['snapshot_id']}")
    print(f"  Policy: {result['policy']}")
    print(f"  Correct: {result['is_correct']}")
    print(f"  Expected: {result['expected_actions']}")
    print(f"  Chosen: {result['chosen_action']}")
    print()
```

**结果字段**：
- `snapshot_id`：快照 ID
- `policy`：使用的策略后端
- `obs_profile`：观察配置
- `prompt_profile`：提示词配置
- `is_correct`：是否正确
- `expected_actions`：正确动作列表
- `chosen_action`：模型选择的动作
- `decision_reason`：模型的推理
- `confidence`：置信度

---

## 8. 集成示例

### 8.1 完整决策循环

```python
from sc2_skills import (
    get_status,
    get_action_legal_mask,
    execute_action
)
from sc2_controller import make_controller_state, detect_phase
from sc2_transit import make_transit_state, advance_transit_state
from sc2_strategy import extract_strategy_context

# 初始化
controller = make_controller_state()
transit = make_transit_state()
step_count = 0

# 主循环
while True:
    # 1. 获取游戏状态
    status = get_status()
    if not status['ok']:
        break
    
    # 2. 获取观察和合法动作
    legal_actions = get_action_legal_mask()
    
    # 3. 分析上下文
    context = extract_strategy_context(obs_text)
    phase = detect_phase(context)
    
    # 4. 更新控制器
    controller['current_phase'] = phase
    
    # 5. 更新过渡状态
    transit = advance_transit_state(transit, context)
    
    # 6. 选择动作（简化逻辑）
    if 'attack_with_army' in legal_actions and transit['transit_stage'] == 'MARCHING':
        action = 'attack_with_army'
        reason = '继续行军进攻'
    elif 'defend' in legal_actions and context.get('under_attack_now'):
        action = 'defend'
        reason = '防守敌人进攻'
    else:
        action = legal_actions[0]
        reason = '采取合法动作'
    
    # 7. 执行动作
    result = execute_action(action, reason=reason)
    
    # 8. 更新步数
    step_count += 1
    if step_count >= 1000:  # 游戏时间约 16:40
        break
    
    print(f"Step {step_count}: {action} ({reason})")
```

---

### 8.2 参数调优工作流

```python
from sc2_controller import set_attack_plan_config
import json

# 读取当前配置
with open('current_config.json') as f:
    config = json.load(f)

# 修改参数
new_config = set_attack_plan_config(
    config,
    threshold_marines=4,           # 降低门槛
    timing_override_step=180,      # 更早推进
    timing_override_min=3
)

# 保存新配置
with open('new_config.json', 'w') as f:
    json.dump(new_config, f, indent=2)

# 运行诊断测试
import subprocess
result = subprocess.run([
    'python3', 'diagnostics/run_decision_diagnostics.py',
    '--all-policies', '--all-profiles'
], capture_output=True)

# 对比结果
with open('diagnostics/results/decision_diag_summary.csv') as f:
    print(f.read())
```

---

## 9. 错误处理

### 常见错误和解决方案

```python
try:
    result = execute_action('invalid_action')
except Exception as e:
    print(f"错误: {e}")
    # 错误: Action 'invalid_action' not in legal_mask
    
    # 解决: 获取合法动作并选择
    legal_actions = get_action_legal_mask()
    result = execute_action(legal_actions[0])

# API 连接错误
try:
    status = get_status()
except ConnectionError:
    print("适配器未运行！启动命令: python3 serve_burny_adapter.py")

# 超时错误
try:
    result = execute_action('attack_with_army', timeout=30)
except TimeoutError:
    print("游戏响应超时，检查系统负载")
```

---

## 10. 性能优化建议

### 10.1 批量决策

```python
# ❌ 不推荐：逐个执行
for step in range(100):
    legal = get_action_legal_mask()
    result = execute_action(legal[0])

# ✅ 推荐：缓存法律动作
legal_actions = None
for step in range(100):
    if not legal_actions or step % 10 == 0:
        legal_actions = get_action_legal_mask()
    result = execute_action(legal_actions[0])
```

### 10.2 异步操作

```python
import asyncio
from concurrent.futures import ThreadPoolExecutor

async def run_parallel_diagnostics():
    with ThreadPoolExecutor(max_workers=4) as executor:
        tasks = [
            executor.submit(run_diagnostic, policy)
            for policy in ['mock:threat_blind', 'mock:threat_aware', 'qwen:qwen-plus']
        ]
        results = await asyncio.gather(*tasks)
    return results
```

---

**API 文档版本**：1.0  
**最后更新**：2026-04-24
