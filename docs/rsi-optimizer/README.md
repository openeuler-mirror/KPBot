# rsi-optimizer

鲲鹏/ARM 自治进化性能优化插件 — 基于 **EAT（Evolving Agent Teams）** 与 **RSI（Recursive Self-Improvement）** 的双环全栈性能优化工作流。

支持 **Claude Code**、**OpenCode**、**Codex**、**DSH**、**Trae** 与 **WorkBuddy** 六端平台，可通过 `--plugins rsi-optimizer` 按需轻量化安装。

## 概述

`rsi-optimizer` 核心工作流包（主入口技能 [`kpbot-rsi-optimizer`](../../skills/workflows/kpbot-rsi-optimizer/SKILL.md)，默认随装 `kpbot-tools-sysperf`、`kpbot-tools-opt-discipline`、`kpbot-tools-ab-bench`、`kpbot-tools-profiling`）面向**固定流水线撞平台期、瓶颈跨系统配置与业务源码多层耦合、或需多轮预算驱动自治突破**的深水区优化场景：

- **零命令行全托管交互**：用户只需加载技能说一句话，Agent 自动静默探测硬件拓扑、仓库构建压测入口、已装插件与可用执行器，带着推荐默认值向用户确认一次后，自动合成评测脚本、锁定基线并托管执行全流程（包括长跑后台守护与自然语言查进度/暂停/恢复）。
- **动态角色进化（EAT 内环）**：Supervisor 只审阅证据与重构团队（角色划分、Phase 拓扑、技能入口与交接契约），绝不直接写解法代码；每遇平台期即针对测量盲区或瓶颈迁移发明新攻关角色。
- **跨节点同窗取证与交接校验（P0-1 / P1-1）**：统一绑定实验 ID、尝试 ID 与负载测量时间窗，自动核验目标实例身份、SHA-256 摘要、退出码与跨节点时钟偏差，拦截错副本、过期文件、半写产物与上游超时。
- **USE 资源上界与业务双轨算账（P0-2）**：从原始计数独立复算 `可持续供给 ÷ 单位业务需求`，拒绝不可比标称参照（标为 `unknown` 并输出最小补测项），严格区分局部算子加速与端到端业务 SLA（吞吐 + P99 + 错误率）收益。
- **Harness 独立四态基线裁决（P0-3 / P1-2）**：严格分离已接受基线 `accepted_baseline.json` 与现场观测态 `observed_target_state.json`，按 `ACCEPT` / `REJECT` / `INCONCLUSIVE` / `RECOVERY_FAILED` 四态转移、字节级快照 + LIFO 自动回退与同方向 3 次失败止损守护生产现场。
- **环境感知技能路由与跨服务晋级（P1-1 / P1-3）**：运行时联合派生能力索引 `catalog/capabilities.json`（见 [`catalog/README.md`](../../catalog/README.md)，干净源码树自动推导，安装态支持实时扫描回退）与本机 `kpbot-manifest.json` 校验可加载技能及 `source_ref` 版本；运行结束后支持经用户确认入库 [`memoryhub`](../../skills/public/memoryhub/skills/memoryhub/SKILL.md)，并在跨服务独立复验后桥接 [`evolve-skill`](../../skills/tools/evolve-skill/SKILL.md) 修订升级技能。

## 与 `code-optimizer`、`app-tuner` 的协同关系

| 工作流包 | 适用层级 | 典型使用时机 |
|---|---|---|
| [`app-tuner`](../app-tuner/README.md) | `tune`（不改源码） | 需要标准化服务器环境体检、全覆盖子技能清点与合规审计报告 |
| [`code-optimizer`](../code-optimizer/README.md) | `optimize`（改源码） | 已知 C/C++/Rust 库或函数热点，执行确定性 5 层微架构与向量化 SOP |
| **`rsi-optimizer`** | **`both`（系统+运行时+源码）** | **固定阶段流水线连续多轮停滞、跨节点/跨层复合瓶颈、长跑预算自治攻关与跨服务经验自进化** |

## 双环架构流程

```mermaid
flowchart LR
    G0["Gate 0: 自动摸底 + 一次确认 + 冻结基线 A"] --> SUP["Supervisor: 反思平台期 + 查 capabilities 目录"]
    SUP --> CFG["生成 TEAM_CONFIG (动态角色 + 独占锁消解 Phase DAG)"]
    CFG --> TEAM["TeamAgent: 同窗取证 / USE 算账 / 候选实现部署"]
    TEAM --> JUDGE["Harness: 现场身份回读 + 官方评测 + 四态裁决"]
    JUDGE -->|"ACCEPT: 晋级 B"| SUP
    JUDGE -->|"REJECT / INCONCLUSIVE: 快照回滚并核验 A"| SUP
    JUDGE -->|"实测突破 (经用户确认)"| MEM["MemoryHub 跨服务召回与复验"]
    MEM -->|"独立服务复现 + 留出集通过"| EVO["evolve-skill 发布新版并刷新目录"]
```

## 安装

> 跨平台完整安装指南（含 **AI Install-Agent 自动安装协议**、`kpbot` CLI、[Codex](../platforms/codex.md)、[DSH](../platforms/dsh.md)、Windows PowerShell 与离线安装）统一见仓库根 [`INSTALL.md`](../../INSTALL.md)。

```bash
# 按需只装 rsi-optimizer 核心工作流及其 4 个轻量工具伴生插件
bash install.sh project claude /path/to/target-project --plugins rsi-optimizer

# 如目标为算子向量化、Ceph 或 TensorFlow 推理服务，可一并按需组合对应子领域插件
bash install.sh project opencode /path/to/target-project --plugins rsi-optimizer,kpbot-simd-loop-vec
bash install.sh project claude /path/to/target-project --plugins rsi-optimizer,app-tuner,kpbot-storage-ceph
```

## 快速上手（全程对话驱动，无需手动敲命令行）

在目标项目目录下打开任意已安装插件的宿主工具（`claude` / `opencode` / `codex` / `trae` / `workbuddy`），直接输入一句话需求即可：

```text
用 kpbot-rsi-optimizer 帮我优化当前项目（或服务）的性能。
```

随后整个生命周期均由 AI 自动完成：

1. **自动摸底与智能提问（Gate 0）**：AI 自动探测鲲鹏 CPU/NUMA/NPU 拓扑、识别项目的编译与压测入口、检查已装技能包与可用执行器，并给出带推荐默认值的选项供你一键确认（主指标与 P99/错误率护栏、授权边界、跑 3~5 轮即时攻关还是 15+ 轮后台深度长跑）。
2. **自动建桩测基线并启动进化**：确认后 AI 自动编写并校验 `.kpbot/rsi/eval.sh`、实测锁定父基线 `A`，短轮次直接在会话内推进，长轮次自动在后台拉起独立 CLI 守护进程（自动适配本机 `claude` / `opencode` / `codex`）。
3. **自然语言随时查控进度**：后台长跑期间，直接在聊天窗口说 **“看看跑到第几轮了”**、**“先暂停一下”**、**“继续跑”**、**“备注：压测绑在 0-3 核”** 或 **“停下来做最终复验”**，AI 即自动完成状态审计、安全暂停、备注注入与 3 次独立复验交付。

详细 JSON 契约、四态裁决转移表与双模托管细则见：
- [Supervisor 哲学与派工规范](../../skills/workflows/kpbot-rsi-optimizer/references/supervisor-prompt.md)
- [核心数据契约与四态裁决规范](../../skills/workflows/kpbot-rsi-optimizer/references/contracts-and-verdict.md)
- [全托管双模执行拓扑与安全隔离指南](../../skills/workflows/kpbot-rsi-optimizer/references/execution-modes.md)
