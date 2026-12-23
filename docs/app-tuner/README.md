# app-tuner

应用级调优插件 — 服务器应用性能优化的端到端 Agent 工作流。

同时支持 **Claude Code**、**OpenCode**、**Codex**、**DSH**（分域子插件）等 AI 编码工具，并支持通过 `--plugins` 按需只装核心编排包或目标子领域插件。

> 📖 配套文档：[使用指南](usage-guide.md) · [4+1 架构设计](architecture-4plus1.md) · [报告模板](report-template.md) · [安装指南](../../INSTALL.md) · [脱敏输出示例](../../examples/app-tuner/)

## 概述

`app-tuner` 核心包（自身公开描述约 1.2k tokens，默认随装 `kpbot-tools-profiling`）围绕 1 个主编排 skill（`kpbot-app-tuner`）与系统层内部子技能组织，并按目标负载对接各子领域独立插件与共享工具插件：

- **主编排**: `skills/workflows/kpbot-app-tuner/` — 环境采集 → 瓶颈识别 → 动态路由 → 迭代验证 → 报告输出（完整插件索引见 [`references/domain-plugins.md`](../../skills/workflows/kpbot-app-tuner/references/domain-plugins.md)）
- **分析型内部子 skill**: BIOS/OS/网络/CPU 亲和性/编译/性能库/应用配置/加速卡/UADK 卸载/硬件升级/数据库与 Ceph 负载预筛等，随 `app-tuner` 一并发布，路由表见主 skill 的 `SKILL.md`
- **AgentENV 专项插件**（`kpbot-agentic-agentenv`）: `skills/domains/agentic-infra/agentenv/kptools-agentenv-tuning/` — 独立入口及按需安装的专项 skill
- **验证与专项领域插件**: 如模型精度回归验证 `skills/domains/ai-runtime/ascend-training/model-precision-analysis/`（`kpbot-ai-ascend-training`）、数据库/存储（`kpbot-db-*` / `kpbot-storage-*`）、vLLM 与昇腾剖析（`kpbot-ai-*` / `kpbot-prof-*`）等，按需安装对应插件即可使用

## 安装

> 跨平台完整安装矩阵（含 **AI Install-Agent 自动安装协议**、`kpbot install` CLI、[Codex](../platforms/codex.md)、Windows PowerShell、离线部署及存量 `requested_plugins` 增量并集追加）统一见仓库根 [`INSTALL.md`](../../INSTALL.md)。

### OpenCode

```bash
# 克隆 KPBot 仓库
git clone https://gitcode.com/openeuler/KPBot.git

# 安装到你的项目（全量，或通过 --plugins 只装 app-tuner 与目标领域插件）
cd /path/to/your-app-project
/path/to/KPBot/install.sh project opencode
# 按需安装示例：只装 app-tuner 核心与 MySQL / vLLM 推理调优插件
/path/to/KPBot/install.sh project opencode --plugins app-tuner,kpbot-db-mysql
/path/to/KPBot/install.sh project opencode --list-plugins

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
| 主编排与子技能路由 | [`skills/workflows/kpbot-app-tuner/SKILL.md`](../../skills/workflows/kpbot-app-tuner/SKILL.md) 路由表与 [`domain-plugins.md`](../../skills/workflows/kpbot-app-tuner/references/domain-plugins.md) | 主编排器的瓶颈路由目标、职责边界与全部可按需安装的子领域/工具插件索引 |
| 分域独立 skill | `skills/domains/<domain>/DOMAIN.md` | 各技术领域的成员表与路由（完整域目录列表以 `skills/domains/` 为准）：[ai-runtime](../../skills/domains/ai-runtime/DOMAIN.md)、[database-storage](../../skills/domains/database-storage/DOMAIN.md)、[agentic-infra](../../skills/domains/agentic-infra/DOMAIN.md)、[bigdata-stream](../../skills/domains/bigdata-stream/DOMAIN.md)、[profiling-observability](../../skills/domains/profiling-observability/DOMAIN.md)、[vectordb-ann](../../skills/domains/vectordb-ann/DOMAIN.md)、[simd-codegen](../../skills/domains/simd-codegen/DOMAIN.md)、[microservice](../../skills/domains/microservice/DOMAIN.md)、[agent-memory](../../skills/domains/agent-memory/DOMAIN.md)、[benchmark-methodology](../../skills/domains/benchmark-methodology/DOMAIN.md)、[concurrency-runtime](../../skills/domains/concurrency-runtime/DOMAIN.md)、[compression-codec](../../skills/domains/compression-codec/DOMAIN.md)、[os-system-tuning](../../skills/domains/os-system-tuning/DOMAIN.md)、[compiler-toolchain](../../skills/domains/compiler-toolchain/DOMAIN.md)、[knowledge-meta](../../skills/domains/knowledge-meta/DOMAIN.md) |
| 跨领域通用工具 skill | [`skills/tools/README.md`](../../skills/tools/README.md) | 10 个轻量共享工具插件（`kpbot-tools-*`，整套 bundle `kpbot-tools`）与核心编排配套工具 |
| 全部归属 `app-tuner` 的技能清单 | [`catalog/README.md`](../../catalog/README.md)（`catalog/skills.json`） | 派生清单，按 `package: "app-tuner"` 过滤（`npm run build:catalog` 可本地物化） |

## 目录结构

`app-tuner` 发布包对应的主源技能已按 [仓库结构与技能规范](../governance/repo-structure.md) 迁入顶层目录，由 `catalog/skills.json` 与 `catalog/packages.json` 统一登记：

```
skills/
├── workflows/kpbot-app-tuner/   # 主编排 skill（内部子技能已拉平为同级技能，由 skill.yaml parent 关联）
├── domains/<domain>/            # 按 15 个领域归类的技能，每域带 DOMAIN.md
├── tools/                       # 跨领域通用工具（kptools-* 等）
└── packages/app-tuner/          # 发布包元数据（.claude-plugin/plugin.json；文档、示例与测试位于仓库根 docs/app-tuner/、examples/app-tuner/、tests/）
```

## 卸载

```bash
/path/to/KPBot/bin/kpbot uninstall project opencode /path/to/your-app-project
/path/to/KPBot/bin/kpbot uninstall project claude /path/to/your-app-project
/path/to/KPBot/bin/kpbot uninstall project codex /path/to/your-app-project
/path/to/KPBot/bin/kpbot uninstall project dsh /path/to/your-app-project
```
