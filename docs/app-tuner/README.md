# app-tuner

应用级调优插件 — 服务器应用性能优化的端到端 Agent 工作流。

同时支持 **Claude Code** 和 **OpenCode** 两种 AI 编码工具。

## 概述

app-tuner 围绕 1 个主编排 skill（`kpbot-app-tuner`）组织，外加分域独立 skill 和工具辅助 skill，形成完整的应用性能调优体系：

- **主编排**: `skills/workflows/kpbot-app-tuner/` — 环境采集 → 瓶颈识别 → 动态路由 → 迭代验证 → 报告输出
- **分析型子 skill**（subskills）: BIOS/OS/网络/CPU 亲和性/编译/性能库/应用配置/加速卡/硬件升级/瓶颈预筛/数据库专项等，路由表见主 skill 的 `SKILL.md`
- **AgentENV 专项技能包**: `skills/domains/agentic-infra/agentenv/kptools-agentenv-tuning/` — 独立入口及按需安装的专项 skill
- **验证类 skill**: `skills/domains/ai-runtime/ascend-training/model-precision-analysis/` — 模型优化后的精度回归验证

## 安装

### OpenCode

```bash
# 克隆 KPBot 仓库
git clone https://atomgit.com/openeuler/KPBot.git

# 安装到你的项目
cd /path/to/your-app-project
/path/to/KPBot/install.sh project opencode

# 启动
opencode
```

安装后 `install.sh` 会自动:
1. 将 skill 拷贝到 `.opencode/skills/`
2. 生成 `AGENTS.md` 系统提示词(若仓库根有 CLAUDE.md)

验证安装:

```bash
opencode debug skill | grep app-tuner
```

### Claude Code

```bash
# 方式一：通过 marketplace 原生安装（直接读取 .claude-plugin/marketplace.json）
claude plugins marketplace add https://gitcode.com/openeuler/KPBot.git
claude plugins install app-tuner@kpbot-marketplace

# 方式二：本地 --plugin-dir 会话加载（从 catalog 构建自包含插件目录，不入库）
python3 /path/to/KPBot/tools/build_claude_plugins.py --bundle /path/to/KPBot/dist/claude --package app-tuner
claude --plugin-dir /path/to/KPBot/dist/claude/app-tuner
```

## 技能组成

完整 skill 清单不在此文件逐项维护（避免每次新增 skill 都修改本文件）。按以下方式查阅：

| 类别 | 查阅位置 | 说明 |
|------|----------|------|
| 主编排与子技能路由 | [`skills/workflows/kpbot-app-tuner/SKILL.md`](../../skills/workflows/kpbot-app-tuner/SKILL.md) 路由表 | 主编排器的瓶颈路由目标，含职责边界 |
| 分域独立 skill | `skills/domains/<domain>/DOMAIN.md` | [ai-runtime](../../skills/domains/ai-runtime/DOMAIN.md)、[database-storage](../../skills/domains/database-storage/DOMAIN.md)、[bigdata-stream](../../skills/domains/bigdata-stream/DOMAIN.md)、[profiling-observability](../../skills/domains/profiling-observability/DOMAIN.md)、[agentic-infra](../../skills/domains/agentic-infra/DOMAIN.md)、[os-system-tuning](../../skills/domains/os-system-tuning/DOMAIN.md)、[microservice](../../skills/domains/microservice/DOMAIN.md)、[benchmark-methodology](../../skills/domains/benchmark-methodology/DOMAIN.md) 等域的成员表 |
| 跨领域通用工具 skill | `skills/tools/` | 采集器、分析器与实验纪律工具 |
| 全部归属 `app-tuner` 的技能清单 | [`catalog/skills.json`](../../catalog/skills.json) | 唯一事实源，按 `package: "app-tuner"` 过滤 |

## 目录结构

`app-tuner` 发布包对应的主源技能已按 [仓库结构与技能规范](../repo-structure.md) 迁入顶层目录，由 `catalog/skills.json` 与 `catalog/packages.json` 统一登记：

```
skills/
├── workflows/kpbot-app-tuner/   # 主编排 skill（内部子技能已拉平为同级技能，由 skill.yaml parent 关联）
├── domains/<domain>/            # 按 15 个领域归类的技能，每域带 DOMAIN.md
├── tools/                       # 跨领域通用工具（kptools-* 等）
└── packages/app-tuner/          # 发布包元数据（.claude-plugin/plugin.json；文档、示例与测试位于仓库根 docs/app-tuner/、examples/app-tuner/、tests/）
```

## 卸载



```bash
/path/to/KPBot/bin/kpbot uninstall project opencode
```
