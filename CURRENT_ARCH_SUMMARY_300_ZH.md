# 当前 SC2 Agent 架构 300 字总结

当前 SC2 Agent 采用“环境适配器 + 分层控制 + 检索增强 + 状态外部化”的混合架构。底层由 `serve_burny_adapter.py` 将 StarCraft II 运行时封装为 `obs / legal_actions / status / apply / reset` 接口，提供环境真值与派生信号；中层由 `sc2_controller.py` 负责阶段门控、冷却管理和 `attack_push` 战术锁，保证策略执行的稳定性；`sc2_strategy.py` 负责上下文提取、RAG 检索与动作重排，使系统具备外部知识调用能力，这一设计与 RAG 的“参数记忆 + 非参数记忆”思想一致 [1]。在决策组织上，系统通过 `sc2_hierarchy.py` 维护 `opponent_belief` 与 `strategy_directive`，再叠加到候选动作评分中，体现出类似 ReAct 所强调的“推理与行动交替耦合”特征 [2]。近期新增的 `sc2_state_workspace.py` 则将历史动作、步级快照和当前状态摘要持久化到 workspace，使长期状态不再依赖单次上下文窗口，这与 MemGPT 的分层记忆管理 [3] 及 InfiAgent 的 state-centric 设计 [4] 高度一致。整体而言，该架构兼顾了可控性、可解释性与长期任务扩展能力 [5]。

## 参考文献

1. Lewis, P., Perez, E., Piktus, A., et al. *Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks*. NeurIPS 2020. https://arxiv.org/abs/2005.11401
2. Yao, S., Zhao, J., Yu, D., et al. *ReAct: Synergizing Reasoning and Acting in Language Models*. ICLR 2023. https://arxiv.org/abs/2210.03629
3. Packer, C., Fang, V., Patil, S. G., et al. *MemGPT: Towards LLMs as Operating Systems*. 2023. https://arxiv.org/abs/2310.08560
4. *InfiAgent: An Infinite-Horizon Framework for General-Purpose Autonomous Agents*. 2026. https://arxiv.org/abs/2601.03204
5. 本地实现参考：[SC2_ARCHITECTURE_STATE_CENTRIC_ZH.svg](/root/sc2agent/SC2_ARCHITECTURE_STATE_CENTRIC_ZH.svg), [run_agent_multiturn_bailian.py](/root/sc2agent/run_agent_multiturn_bailian.py), [sc2_state_workspace.py](/root/sc2agent/sc2_state_workspace.py)
