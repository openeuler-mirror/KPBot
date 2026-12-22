# KPBot 文档导航（`docs/`）

> 顶层入口：[项目总览](../README.md) · [安装手册](../INSTALL.md) · [变更记录](../CHANGELOG.md) · [测试套件](../tests/README.md)

---

## 1. 仓库治理与开发规范（`docs/governance/`）

| 文档 | 说明 |
| --- | --- |
| [repo-structure.md](governance/repo-structure.md) | 顶层布局、技能目录规范、`catalog/` 事实源、子领域拆分与长期维护约束 |
| [STANDARDS.md](governance/STANDARDS.md) | Skills 四类分类体系、命名规范、可见性与描述预算标准 |
| [skill-manifest-schema.md](governance/skill-manifest-schema.md) | `skill.yaml` 与 `catalog/{skills,packages}.json` Schema 定义及严格校验规则 |
| [skills-development-guide.md](governance/skills-development-guide.md) | 按类型拆解的技能开发清单、提交流程与校验命令 |
| [case-spec.md](governance/case-spec.md) | 技能离线契约与 A/B 评测用例规范（`cases/`） |
| [agent-case-security-notes.md](governance/agent-case-security-notes.md) | 容器化 Agent A/B 用例的凭证脱敏与安全隔离要求 |

---

## 2. 宿主平台适配与安装（`docs/platforms/`）

| 文档 | 说明 |
| --- | --- |
| [platform-adapters.md](platforms/platform-adapters.md) | 六大宿主平台（Claude Code / OpenCode / Codex / DSH / Trae / WorkBuddy）的适配协议与能力对照 |
| [codex.md](platforms/codex.md) | OpenAI Codex 目录驱动安装与技能映射指南 |
| [dsh.md](platforms/dsh.md) | DSH 平台原生 Provider、覆盖层与目录发现机制 |
| [dsh-validation.md](platforms/dsh-validation.md) | DSH 集成与安装回滚验证流程 |

---

## 3. 核心优化工作流（`docs/code-optimizer/`、`docs/app-tuner/`、`docs/rsi-optimizer/` & `docs/adaptive-optimizer/`）

| 模块 | 文档 | 说明 |
| --- | --- | --- |
| **代码级优化** | [code-optimizer/README.md](code-optimizer/README.md) | `code-optimizer` 核心包能力边界、子领域插件导航与工作流说明 |
| **代码级优化** | [code-optimizer/feedback-replay.md](code-optimizer/feedback-replay.md) | 优化实验记录与反馈回放闭环说明 |
| **应用/系统调优** | [app-tuner/README.md](app-tuner/README.md) | `app-tuner` 核心包架构概览与领域技能导航 |
| **应用/系统调优** | [app-tuner/usage-guide.md](app-tuner/usage-guide.md) | 端到端调优使用指南、内部子技能与交付产物清单 |
| **应用/系统调优** | [app-tuner/architecture-4plus1.md](app-tuner/architecture-4plus1.md) | 4+1 视图架构设计与状态流转 |
| **应用/系统调优** | [app-tuner/report-template.md](app-tuner/report-template.md) | 调优交付报告字段模板与 Schema 映射 |
| **自治进化优化** | [rsi-optimizer/README.md](rsi-optimizer/README.md) | `rsi-optimizer`（EAT + 鲲鹏 RSI 双环优化工作流）架构与使用说明 |
| **自适应动态编排** | [adaptive-optimizer/README.md](adaptive-optimizer/README.md) | `kpbot-adaptive-optimizer` 资产感知动态工作流编排与隔离/残缺场景指南 |
| **自适应动态编排** | [adaptive-optimizer/DESIGN.md](adaptive-optimizer/DESIGN.md) | 自适应工作流编排与安全摆渡协议设计文档 |

---

## 4. 其他目录索引

- 技能工作流索引：[skills/workflows/README.md](../skills/workflows/README.md)
- 跨领域工具技能索引：[skills/tools/README.md](../skills/tools/README.md)
- 构建与治理工具索引：[tools/README.md](../tools/README.md)
- 测试目录与运行方式：[tests/README.md](../tests/README.md)
