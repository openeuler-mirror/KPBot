# KPBot 工作流技能索引（`skills/workflows/`）

> 本目录平铺存放 KPBot 的核心优化工作流入口、流水线驱动与阶段子技能（共 26 个技能），按 `skill.yaml` 中的 `package` 归属发布到 `code-optimizer`、`app-tuner`、`rsi-optimizer`、`kpbot-evo-optimizer` 与 `kpbot-adaptive-optimizer` 工作流包。
>
> 📖 配套文档：[code-optimizer 指南](../../docs/code-optimizer/README.md) · [app-tuner 指南](../../docs/app-tuner/README.md) · [rsi-optimizer 指南](../../docs/rsi-optimizer/README.md) · [adaptive-optimizer 指南](../../docs/adaptive-optimizer/README.md) · [仓库结构规范](../../docs/governance/repo-structure.md)

---

## 1. `app-tuner` 工作流（3 个技能）

| 技能 ID | 角色 | 可见性 | 入口 |
| --- | --- | --- | --- |
| `kpbot-app-tuner` | 主入口工作流（环境采集 → 瓶颈定位 → 路由调优 → 报告交付） | `public` | [SKILL.md](kpbot-app-tuner/SKILL.md) |
| `other-optimization` | 通用/兜底优化路由阶段（`parent: kpbot-app-tuner`） | `internal` | [SKILL.md](other-optimization/SKILL.md) |
| `performance-library-selection` | 鲲鹏加速库选型阶段（`parent: kpbot-app-tuner`） | `internal` | [SKILL.md](performance-library-selection/SKILL.md) |

---

## 2. `code-optimizer` 工作流（18 个技能）

### 2.1 主入口与端到端编排（5 个）

| 技能 ID | 角色 | 入口 |
| --- | --- | --- |
| `kpbot-code-optimizer` | 主入口路由器（场景识别、领域插件发现与主链路调度） | [SKILL.md](kpbot-code-optimizer/SKILL.md) |
| `kpbot-code-optimizer-workflow` | 完整阶段编排工作流 | [SKILL.md](kpbot-code-optimizer-workflow/SKILL.md) |
| `interactive-optimizer` | 交互式分步优化向导 | [SKILL.md](interactive-optimizer/SKILL.md) |
| `drive-claude-optimize-pipeline` | Claude Code 自动化优化流水线驱动 | [SKILL.md](drive-claude-optimize-pipeline/SKILL.md) |
| `batch-drive-optimize-pipeline` | 批量项目优化流水线驱动 | [SKILL.md](batch-drive-optimize-pipeline/SKILL.md) |

### 2.2 核心阶段子技能（13 个）

| 技能 ID | 阶段职责 | 入口 |
| --- | --- | --- |
| `parse-intent` | 解析优化目标、约束与验收口径 | [SKILL.md](parse-intent/SKILL.md) |
| `prepare-project` | 环境/硬件微架构探测与工程准备 | [SKILL.md](prepare-project/SKILL.md) |
| `gather-context` | 源码、构建与依赖上下文采集 | [SKILL.md](gather-context/SKILL.md) |
| `analyze-testcase` | 测试用例与可复现基准分析 | [SKILL.md](analyze-testcase/SKILL.md) |
| `analyze-hotspot` | 性能热点剖析与瓶颈定位 | [SKILL.md](analyze-hotspot/SKILL.md) |
| `analyze-caller-context` | 热点函数的调用链与数据流分析 | [SKILL.md](analyze-caller-context/SKILL.md) |
| `decompose-tasks` | 优化任务拆解与候选排序 | [SKILL.md](decompose-tasks/SKILL.md) |
| `decide-optimization` | 结合证据与策略选择具体优化方案 | [SKILL.md](decide-optimization/SKILL.md) |
| `apply-optimization` | 按领域策略实施代码级优化 | [SKILL.md](apply-optimization/SKILL.md) |
| `apply-generic-optimization` | 通用代码结构/访存/算法优化实施 | [SKILL.md](apply-generic-optimization/SKILL.md) |
| `fix-code` | 编译/单测失败时的定向代码修复 | [SKILL.md](fix-code/SKILL.md) |
| `verify-optimization` | 正确性对拍与多轮重复性能验证 | [SKILL.md](verify-optimization/SKILL.md) |
| `adversarial-review` | 对抗式审校（反作弊、防伪加速与边界检查） | [SKILL.md](adversarial-review/SKILL.md) |

---

## 3. `rsi-optimizer` 工作流（1 个技能）

| 技能 ID | 角色 | 可见性 | 入口 |
| --- | --- | --- | --- |
| `kpbot-rsi-optimizer` | EAT + 鲲鹏 RSI 双环全栈自治优化工作流入口 | `public` | [SKILL.md](kpbot-rsi-optimizer/SKILL.md) |

---

## 4. `kpbot-evo-optimizer` 工作流（3 个技能）

| 技能 ID | 角色 | 可见性 | 入口 |
| --- | --- | --- | --- |
| `kpbot-evo-optimizer` | 双环自进化性能优化工作流主入口 | `public` | [SKILL.md](kpbot-evo-optimizer/SKILL.md) |
| `evo-candidate-worker` | 候选优化实现与验证执行子技能（`parent: kpbot-evo-optimizer`） | `internal` | [SKILL.md](evo-candidate-worker/SKILL.md) |
| `evo-rsi-teacher` | 外环策略卡提炼与零泄漏审计子技能（`parent: kpbot-evo-optimizer`） | `internal` | [SKILL.md](evo-rsi-teacher/SKILL.md) |

---

## 5. `kpbot-adaptive-optimizer` 工作流（1 个技能）

| 技能 ID | 角色 | 可见性 | 入口 |
| --- | --- | --- | --- |
| `kpbot-adaptive-optimizer` | 资产感知动态工作流编排与残缺/隔离环境调优入口 | `public` | [SKILL.md](kpbot-adaptive-optimizer/SKILL.md) |
