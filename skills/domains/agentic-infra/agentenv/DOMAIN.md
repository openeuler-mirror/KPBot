# AgentENV 沙箱内核调优与基准观测（agentic-infra 子领域）

AgentENV 沙箱的内核适配与性能调优入口（含 TLBI/DVMBM、内核 HZ、PV spinlock、快照文件系统与写粒度、内核切换、Chrome Trace 导出与 BoostKit 轨迹回放 8 个子技能）、KVM 定向 stage-2 TLBI（PR #30652）以及短时基准火焰图与 Top-Down 采集。

- 发布插件：`kpbot-agentic-agentenv`（Claude Code：`/plugin install kpbot-agentic-agentenv@kpbot-marketplace`；install.sh：`--plugins kpbot-agentic-agentenv`）
- 所属领域：[Agentic Infra 域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`agent-benchmark`](agent-benchmark/SKILL.md) | `kpbot-agentic-agentenv` | internal（随父技能 `kptools-agentenv-tuning` 所在的 `kpbot-agentic-agentenv` 发布） | 当需要用 BoostKit agent-benchmark 在 AgentENV 上回放仓库自带的 55 条轨迹或自选用例集、规划或测试 1:n 内存超分，或排查已有回放时使用 |
| [`agentenv-chrome-trace`](agentenv-chrome-trace/SKILL.md) | `kpbot-agentic-agentenv` | internal（随父技能 `kptools-agentenv-tuning` 所在的 `kpbot-agentic-agentenv` 发布） | 将 AgentENV create/pause/resume profiling 的 chain-summary.json 导出为可导入 Perfetto UI 或 chrome://tracing 的 Chrome Trace JSON |
| [`agentenv-cluster-tlbi`](agentenv-cluster-tlbi/SKILL.md) | `kpbot-agentic-agentenv` | internal（随父技能 `kptools-agentenv-tuning` 所在的 `kpbot-agentic-agentenv` 发布） | 评估 AgentENV 的 ARM TLBI/DVMBM 广播范围优化 |
| [`agentenv-dtlbi-pr30652`](agentenv-dtlbi-pr30652/SKILL.md) | `kpbot-agentic-agentenv` | public | AgentENV coding 负载 KVM TLB 切换开销优化（KVM 软件定向 stage-2 失效，非 DVMBM/cluster-tlbi 的硬件位图方案）：先用 perf 确认宿主机存在 __tlb_switch_to_host… |
| [`agentenv-kernel-hz`](agentenv-kernel-hz/SKILL.md) | `kpbot-agentic-agentenv` | internal（随父技能 `kptools-agentenv-tuning` 所在的 `kpbot-agentic-agentenv` 发布） | 评估 AgentENV 沙箱恢复场景中的内核 HZ 调优 |
| [`agentenv-pvspinlock`](agentenv-pvspinlock/SKILL.md) | `kpbot-agentic-agentenv` | internal（随父技能 `kptools-agentenv-tuning` 所在的 `kpbot-agentic-agentenv` 发布） | 分析 AgentENV 在 ARM 虚拟化环境中的自旋锁争用和 vCPU 无效自旋 |
| [`agentenv-snapshot-create-optimize`](agentenv-snapshot-create-optimize/SKILL.md) | `kpbot-agentic-agentenv` | internal（随父技能 `kptools-agentenv-tuning` 所在的 `kpbot-agentic-agentenv` 发布） | 优化 AgentENV snapshot_creation（pause 落盘）的写路径调用粒度 |
| [`agentenv-snapshot-fs`](agentenv-snapshot-fs/SKILL.md) | `kpbot-agentic-agentenv` | internal（随父技能 `kptools-agentenv-tuning` 所在的 `kpbot-agentic-agentenv` 发布） | 评估 AgentENV 快照与批量落盘的文件系统写入路径性能 |
| [`kptools-agentenv-tuning`](kptools-agentenv-tuning/SKILL.md) | `kpbot-agentic-agentenv` | public | AgentENV 沙箱的内核适配、性能调优与链路导出入口 |
| [`kptools-kernel-switch`](kptools-kernel-switch/SKILL.md) | `kpbot-agentic-agentenv` | internal（随父技能 `kptools-agentenv-tuning` 所在的 `kpbot-agentic-agentenv` 发布） | 当 AgentENV Host 或 Firecracker Guest 需要验证新内核、补丁、配置或已有镜像，或对照 HZ、PV spinlock、DVMBM 时使用 |
| [`sandbox-bench-flame`](sandbox-bench-flame/SKILL.md) | `kpbot-agentic-agentenv` | public | 解决 AgentENV 官方 snapshot/resume/concurrent benchmark 单项时延过短、无法采集火焰图的问题 |
| [`sandbox-bench-topdown`](sandbox-bench-topdown/SKILL.md) | `kpbot-agentic-agentenv` | public | 解决 AgentENV 官方 benchmark 单项时延过短、无法采集 top-down 比例分析的问题（与 sandbox-bench-flame 同思路，采集工具换为鲲鹏 DevKit Tuner CLI 的 top-down PMU… |
<!-- END GENERATED:members -->

## 子领域说明

面向 AgentENV 沙箱的宿主机/Guest 内核适配、性能调优与短时基准采样：`kptools-agentenv-tuning` 作为总编排入口按需路由 8 个内部专项子技能（`agent-benchmark`、`agentenv-chrome-trace`、`agentenv-cluster-tlbi`、`agentenv-kernel-hz`、`agentenv-pvspinlock`、`agentenv-snapshot-create-optimize`、`agentenv-snapshot-fs`、`kptools-kernel-switch`）；`agentenv-dtlbi-pr30652` 处理 coding 负载下 KVM 定向 stage-2 TLB 失效；`sandbox-bench-flame` 与 `sandbox-bench-topdown` 解决官方短时基准无法稳定采集火焰图与 Top-Down PMU 指标的问题。

### Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/agentic-infra/agentenv/**`
