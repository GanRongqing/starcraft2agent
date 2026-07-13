# SC2 Agent 文档中心

## 📚 完整文档导航

### 🏗️ 架构文档

#### [SYSTEM_ARCHITECTURE.md](./SYSTEM_ARCHITECTURE.md) **⭐ 从这里开始**
**长度**：~800 行 | **难度**：中级 | **耗时**：30-40 分钟

核心系统架构完整说明，包括：
- 5 层分层设计（策略层 → 过渡层 → 控制器层 → 层级层 → 技能层 → 适配器层）
- 各层详细职责和关键函数
- 数据流和观察格式
- 诊断工具链
- 参数调优指南
- 最近的优化总结

**适合人群**：想全面理解系统的开发者

---

### 🚀 快速入门

#### [QUICKSTART.md](./QUICKSTART.md) **⭐ 新手推荐**
**长度**：~400 行 | **难度**：初级 | **耗时**：15-20 分钟

快速启动和基本工作流，包括：
- 系统需求和安装步骤
- 4 种快速开始方式
- 常见工作流（参数优化、问题诊断、游戏评估）
- 故障排查指南
- 学习资源和快速参考

**适合人群**：想快速上手的新手，或想快速查找命令的老手

---

### 📖 API 参考

#### [API_GUIDE.md](./API_GUIDE.md) **⭐ 开发者必读**
**长度**：~600 行 | **难度**：中级 | **耗时**：30 分钟（速查） / 1-2 小时（完整学习）

完整 API 参考和集成示例，包括：
- 适配器 API（6 个端点）
- 技能层 API（13+ 函数）
- 控制器层 API（5 个函数）
- 过渡层 API（4 个函数）
- 层级层 API（2 个数据类 + 2 个函数）
- 策略层 API（5+ 函数）
- 诊断工具 API
- 集成示例和性能优化建议

**适合人群**：想调用 API 或集成系统的开发者

---

### 🔧 参数优化

#### [PARAMETER_OPTIMIZATION_LOG.md](./PARAMETER_OPTIMIZATION_LOG.md) **⭐ 优化工程师推荐**
**长度**：~500 行 | **难度**：高级 | **耗时**：20-30 分钟

参数优化详细记录和指南，包括：
- 当前版本的所有参数修改（v0.5.4）
- 详细修改说明和预期影响
- 验证方法
- 预期效果指标
- 调整理由和根本原因分析
- 回滚方法
- 进一步优化方向
- 参数版本控制

**适合人群**：想优化性能或理解参数调优流程的工程师

---

## 📋 文档使用矩阵

| 您的需求 | 推荐文档 | 耗时 |
|---------|--------|------|
| 想快速启动系统 | QUICKSTART.md | 5 min |
| 想烟雾测试 | QUICKSTART.md → 第 3 节 | 3 sec |
| 想理解整体架构 | SYSTEM_ARCHITECTURE.md | 40 min |
| 想调用特定 API | API_GUIDE.md | 10-30 min |
| 想优化参数 | PARAMETER_OPTIMIZATION_LOG.md | 30 min |
| 想排查问题 | QUICKSTART.md → 第 5 节 | 5-15 min |
| 想学习完整设计 | 全部文档顺序阅读 | 2-3 小时 |

---

## 🗂️ 按场景推荐的阅读顺序

### 场景 1：我是新手，想快速开始（15 分钟）
1. [QUICKSTART.md](./QUICKSTART.md) - 第 1-3 节
2. 运行：`python3 diagnostics/run_decision_diagnostics.py --smoke-test`
3. 查看结果

### 场景 2：我想完全理解系统（2 小时）
1. [SYSTEM_ARCHITECTURE.md](./SYSTEM_ARCHITECTURE.md) - 全部（40 min）
2. [QUICKSTART.md](./QUICKSTART.md) - 快速参考部分（10 min）
3. [API_GUIDE.md](./API_GUIDE.md) - 浏览 API 摘要（20 min）
4. 动手：修改一个参数并测试（50 min）

### 场景 3：我要优化系统性能（1 小时）
1. [PARAMETER_OPTIMIZATION_LOG.md](./PARAMETER_OPTIMIZATION_LOG.md) - 前 3 节（20 min）
2. [SYSTEM_ARCHITECTURE.md](./SYSTEM_ARCHITECTURE.md) - 第 6 节 "参数调优指南"（15 min）
3. [QUICKSTART.md](./QUICKSTART.md) - 工作流 1 "参数优化"（10 min）
4. 动手：实施参数调整（15 min）

### 场景 4：我要集成 SC2 Agent 到我的代码（1.5 小时）
1. [API_GUIDE.md](./API_GUIDE.md) - 全部（40 min）
2. [SYSTEM_ARCHITECTURE.md](./SYSTEM_ARCHITECTURE.md) - 第 3-5 节（25 min）
3. [QUICKSTART.md](./QUICKSTART.md) - 方式 4 "集成到代码"（15 min）
4. 动手：编写集成代码（30 min）

### 场景 5：我需要排查问题（30 分钟）
1. [QUICKSTART.md](./QUICKSTART.md) - 第 5 节 "故障排查"（10 min）
2. 如果未解决：[SYSTEM_ARCHITECTURE.md](./SYSTEM_ARCHITECTURE.md) - 第 9 节 "常见工作流"（10 min）
3. 动手：应用解决方案（10 min）

---

## 📊 文档关键内容一览

### SYSTEM_ARCHITECTURE.md 包含

- ✅ 5 层架构完整视图
- ✅ 每层的职责、关键函数、数据结构
- ✅ 单步决策流程图
- ✅ 过渡状态机完整说明（5 个状态）
- ✅ 游戏阶段分类
- ✅ 诊断工具链详解
- ✅ 参数调优指南
- ✅ 测试套件
- ✅ 最新优化总结

### QUICKSTART.md 包含

- ✅ 5 步安装指南
- ✅ 4 种快速开始方式
- ✅ 3 个常见工作流
- ✅ 5 个常见问题的排查
- ✅ 学习路径（5 天）
- ✅ 快速参考速查表

### API_GUIDE.md 包含

- ✅ 适配器 API 参考（完整端点说明）
- ✅ 技能层 API（所有函数 + 示例）
- ✅ 控制器层 API
- ✅ 过渡层 API
- ✅ 层级层 API
- ✅ 策略层 API
- ✅ 诊断工具 API
- ✅ 2 个完整的集成示例
- ✅ 错误处理和性能优化

### PARAMETER_OPTIMIZATION_LOG.md 包含

- ✅ 完整修改记录（6 处参数）
- ✅ 修改前后对比表
- ✅ 验证方法（3 种）
- ✅ 预期效果指标
- ✅ 根本原因分析
- ✅ 调整理由
- ✅ 回滚方法
- ✅ 进一步优化方向

---

## 🎯 文档难度等级

```
初级 ━━━━━━━━━━━━━━━━━━━━━━━ 高级

QUICKSTART.md ★★☆☆☆
↓
API_GUIDE.md ★★★☆☆
↓
SYSTEM_ARCHITECTURE.md ★★★★☆
↓
PARAMETER_OPTIMIZATION_LOG.md ★★★★★
```

---

## 🔍 快速查找

### 我想找...

#### **安装和设置**
→ [QUICKSTART.md - 安装](./QUICKSTART.md#安装)

#### **诊断工具的使用**
→ [SYSTEM_ARCHITECTURE.md - 诊断工具链](./SYSTEM_ARCHITECTURE.md#5-诊断工具链)  
或 [QUICKSTART.md - 快速开始](./QUICKSTART.md#快速开始)

#### **API 端点**
→ [API_GUIDE.md - 适配器 API 参考](./API_GUIDE.md#1-适配器-api-参考)

#### **参数调优方法**
→ [PARAMETER_OPTIMIZATION_LOG.md - 调整理由](./PARAMETER_OPTIMIZATION_LOG.md#调整理由)

#### **故障排查**
→ [QUICKSTART.md - 故障排查](./QUICKSTART.md#故障排查)

#### **状态机说明**
→ [SYSTEM_ARCHITECTURE.md - 过渡层](./SYSTEM_ARCHITECTURE.md#32-过渡层-sc2_transitpy)

#### **LLM 集成**
→ [API_GUIDE.md - 策略层 API](./API_GUIDE.md#6-策略层-api)

#### **性能优化**
→ [API_GUIDE.md - 性能优化建议](./API_GUIDE.md#10-性能优化建议)

---

## 📈 文档维护

### 最后更新

| 文档 | 版本 | 更新时间 | 状态 |
|------|------|--------|------|
| SYSTEM_ARCHITECTURE.md | v0.5.4 | 2026-04-24 | ✅ 最新 |
| QUICKSTART.md | v1.0 | 2026-04-24 | ✅ 最新 |
| API_GUIDE.md | v1.0 | 2026-04-24 | ✅ 最新 |
| PARAMETER_OPTIMIZATION_LOG.md | v0.5.4 | 2026-04-24 | ✅ 最新 |

### 文档路线图

- [x] 系统架构文档
- [x] 快速入门指南
- [x] API 参考
- [x] 参数优化日志
- [x] 文档中心（本文件）
- [ ] 故障排查深度指南
- [ ] 性能基准报告
- [ ] 高级扩展指南

---

## 💡 贡献指南

### 如何更新文档

1. **找到相关文件**（例如 `SYSTEM_ARCHITECTURE.md`）
2. **定位要修改的部分**（使用章节标题）
3. **修改或补充内容**
4. **更新"最后更新"时间和版本号**
5. **更新本文档的维护表**

### 文档格式约定

- 使用 Markdown 格式
- 标题层级：`#` 一级 → `###` 三级（避免超过四级）
- 代码块使用三反引号和语言标记
- 表格使用管道语法
- 重要提示使用 `✅`, `❌`, `⚠️` 等符号

---

## 🤝 支持

### 获取帮助

1. **快速问题** → 查看 [QUICKSTART.md 故障排查](./QUICKSTART.md#故障排查)
2. **API 相关** → 查看 [API_GUIDE.md](./API_GUIDE.md)
3. **架构相关** → 查看 [SYSTEM_ARCHITECTURE.md](./SYSTEM_ARCHITECTURE.md)
4. **参数优化** → 查看 [PARAMETER_OPTIMIZATION_LOG.md](./PARAMETER_OPTIMIZATION_LOG.md)
5. **其他问题** → 检查所有文档的目录

---

## 📌 核心文件清单

生成的文档文件：

```
/root/sc2agent/
├── SYSTEM_ARCHITECTURE.md          ✅ 系统架构完全指南
├── QUICKSTART.md                   ✅ 快速入门指南
├── API_GUIDE.md                    ✅ API 参考文档
├── PARAMETER_OPTIMIZATION_LOG.md   ✅ 参数优化记录
└── README_DOCUMENTATION.md         ✅ 本文件（文档导航）
```

所有文档都存放在项目根目录 `/root/sc2agent/`，方便查找。

---

## 🎓 学习目标

### 阅读这些文档后，您应该能够：

✅ 理解 SC2 Agent 的分层架构  
✅ 运行离线诊断工具  
✅ 使用任何公开的 API  
✅ 调整参数优化性能  
✅ 排查常见问题  
✅ 将系统集成到您的代码  
✅ 理解决策流程和状态机  
✅ 实施参数调优循环  

---

**文档中心版本**：1.0  
**最后更新**：2026-04-24  
**状态**：✅ 完成
