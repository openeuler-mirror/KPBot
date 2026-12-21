# Agentic Infra 域

AgentENV、CubeSandbox、microVM 沙箱与 Agent 会话轨迹回放压测（领域范围见 [仓库结构与技能规范 §4](../../../docs/governance/repo-structure.md)）。

本域已按子领域拆分（[仓库结构 §1.2](../../../docs/governance/repo-structure.md)）：**每个子领域是一个目录、一个可单独安装的插件，也是一个负责人边界**。子领域在 [`domain.yaml`](domain.yaml) 中登记（插件名、范围、owners），各子领域目录下的 `DOMAIN.md` 记录其成员、域内路由与评审口径。技能一律按名引用，安装后与其他技能平铺同级。

## 子领域

<!-- BEGIN GENERATED:subdomains (tools/build_domain_docs.py) -->
| 子领域 | 目录 | 插件 | 技能数 | 范围 |
|---|---|---|---|---|
| [AgentENV 沙箱内核调优与基准观测](agentenv/DOMAIN.md) | `agentenv/` | `kpbot-agentic-agentenv` | 12 | AgentENV 沙箱的内核适配与性能调优入口（含 TLBI/DVMBM、内核 HZ、PV spinlock、快照文件系统与写粒度、内核切换、Chrome Trace 导出与 BoostKit 轨迹回放 8 个子技能）、KVM 定向 stage-2 TLBI（PR #30652）以及短时基准火焰图与 Top-Down 采集 |
| [Agent 负载会话轨迹回放压测协议（agbench）](agbench/DOMAIN.md) | `agbench/` | `kpbot-agentic-agbench` | 11 | CodeClash、GAIA、GenArtist、PaperQA、PinchBench、SWE-bench、TerminalBench、ToolBench、UniVA、VitaBench 与 WebArena 共 11 套 Agent 会话轨迹在 AgentENV / E2B / Docker 三后端上的 continuous 与 pause-resume 回放及内存超分压测协议 |
| [CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化](cubesandbox/DOMAIN.md) | `cubesandbox/` | `kpbot-agentic-cubesandbox` | 40 | CubeSandbox（类 Firecracker microVM 沙箱）单机在线部署预检/安装/验收、29 档生命周期基准总入口与 10 个单项压测、创建/回滚/脏页快照阶段时序剖析与 Gantt/Excel 报表，以及 CubeMaster / Cubelet / VMM 创建与快照恢复关键路径源码优化 |

整域安装用 bundle 插件 `kpbot-agentic-infra`（依赖上表全部插件，本身不含技能）。
<!-- END GENERATED:subdomains -->

## 安装

- 单个子领域：Claude Code 用 `/plugin install <插件>@kpbot-marketplace`；install.sh 用 `bash install.sh project <claude|opencode|codex|dsh> --plugins <插件>[,<插件>...]`。插件声明的依赖会一并安装。
- 整个领域：安装 bundle 插件 `kpbot-agentic-infra`。
- 不带 `--plugins` 时，安装器仍安装全部插件（含本域全部子领域），行为与拆分前一致。
- 内部子技能遵循父技能随包规则（`tools/validate_catalog.py` R11）：`kptools-agentenv-tuning` 的 8 个内部子技能随父技能同处 `agentenv/` 子领域并随 `kpbot-agentic-agentenv` 发布。
- 原归本域的通用评测接入技能 `kpbot-eat-task-prepare` 已归位至 [基准方法论域](../benchmark-methodology/DOMAIN.md)。

## 目录约定

- 领域根目录只放 `domain.yaml`、`DOMAIN.md` 与已登记的子领域目录；子领域目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（`tools/validate_catalog.py` R10）。
- 用例镜像的构建上下文取 `skills/`，路径以 `domains/agentic-infra/<子领域>/<skill>/` 为前缀。
- 新增技能：放进对应子领域目录，`skill.yaml` 声明 `domain: agentic-infra`、`subdomain: <子领域>`、`package: <子领域插件>`（R11）；正文按名提到的其他插件的技能写进 `requires`（硬依赖，安装时一并装上）或 `suggests`（软依赖，运行时提示）（R12）。
- 新增子领域：新建目录、目录下的 `DOMAIN.md`（含 `<!-- BEGIN GENERATED:members -->` 生成区块）与 `.claude-plugin/plugin.json`，在 `domain.yaml` 登记，再依次运行 `tools/build_catalog.py`、`tools/build_domain_docs.py`、`tools/build_claude_plugins.py`。

## 全部成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 子领域 | 发布插件 | description 首句 |
|---|---|---|---|
| [`agent-benchmark`](agentenv/agent-benchmark/SKILL.md) | AgentENV 沙箱内核调优与基准观测 | `kpbot-agentic-agentenv` | 当需要用 BoostKit agent-benchmark 在 AgentENV 上回放仓库自带的 55 条轨迹或自选用例集、规划或测试 1:n 内存超分，或排查已有回放时使用 |
| [`agentenv-chrome-trace`](agentenv/agentenv-chrome-trace/SKILL.md) | AgentENV 沙箱内核调优与基准观测 | `kpbot-agentic-agentenv` | 将 AgentENV create/pause/resume profiling 的 chain-summary.json 导出为可导入 Perfetto UI 或 chrome://tracing 的 Chrome Trace JSON |
| [`agentenv-cluster-tlbi`](agentenv/agentenv-cluster-tlbi/SKILL.md) | AgentENV 沙箱内核调优与基准观测 | `kpbot-agentic-agentenv` | 评估 AgentENV 的 ARM TLBI/DVMBM 广播范围优化 |
| [`agentenv-dtlbi-pr30652`](agentenv/agentenv-dtlbi-pr30652/SKILL.md) | AgentENV 沙箱内核调优与基准观测 | `kpbot-agentic-agentenv` | AgentENV coding 负载 KVM TLB 切换开销优化（KVM 软件定向 stage-2 失效，非 DVMBM/cluster-tlbi 的硬件位图方案）：先用 perf 确认宿主机存在 __tlb_switch_to_host… |
| [`agentenv-kernel-hz`](agentenv/agentenv-kernel-hz/SKILL.md) | AgentENV 沙箱内核调优与基准观测 | `kpbot-agentic-agentenv` | 评估 AgentENV 沙箱恢复场景中的内核 HZ 调优 |
| [`agentenv-pvspinlock`](agentenv/agentenv-pvspinlock/SKILL.md) | AgentENV 沙箱内核调优与基准观测 | `kpbot-agentic-agentenv` | 分析 AgentENV 在 ARM 虚拟化环境中的自旋锁争用和 vCPU 无效自旋 |
| [`agentenv-snapshot-create-optimize`](agentenv/agentenv-snapshot-create-optimize/SKILL.md) | AgentENV 沙箱内核调优与基准观测 | `kpbot-agentic-agentenv` | 优化 AgentENV snapshot_creation（pause 落盘）的写路径调用粒度 |
| [`agentenv-snapshot-fs`](agentenv/agentenv-snapshot-fs/SKILL.md) | AgentENV 沙箱内核调优与基准观测 | `kpbot-agentic-agentenv` | 评估 AgentENV 快照与批量落盘的文件系统写入路径性能 |
| [`benchmark-codeclash-protocol`](agbench/benchmark-codeclash-protocol/SKILL.md) | Agent 负载会话轨迹回放压测协议（agbench） | `kpbot-agentic-agbench` | CodeClash benchmark（agbench 5 case 会话轨迹）的 Agent 负载回放压测协议：准备 codeclash 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做… |
| [`benchmark-gaia-protocol`](agbench/benchmark-gaia-protocol/SKILL.md) | Agent 负载会话轨迹回放压测协议（agbench） | `kpbot-agentic-agbench` | GAIA benchmark（agbench 6 case 会话轨迹）的 Agent 负载回放压测协议：准备 gaia 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做 continuou… |
| [`benchmark-genartist-protocol`](agbench/benchmark-genartist-protocol/SKILL.md) | Agent 负载会话轨迹回放压测协议（agbench） | `kpbot-agentic-agbench` | GenArtist benchmark（agbench 13 case 会话轨迹）的 Agent 负载回放压测协议：准备 genartist 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上… |
| [`benchmark-paperqa-protocol`](agbench/benchmark-paperqa-protocol/SKILL.md) | Agent 负载会话轨迹回放压测协议（agbench） | `kpbot-agentic-agbench` | PaperQA benchmark（agbench 6 case 会话轨迹）的 Agent 负载回放压测协议：准备 paperqa 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做 con… |
| [`benchmark-pinchbench-protocol`](agbench/benchmark-pinchbench-protocol/SKILL.md) | Agent 负载会话轨迹回放压测协议（agbench） | `kpbot-agentic-agbench` | PinchBench benchmark（agbench 3 case 会话轨迹）的 Agent 负载回放压测协议：准备 pinchbench 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端… |
| [`benchmark-swebench-protocol`](agbench/benchmark-swebench-protocol/SKILL.md) | Agent 负载会话轨迹回放压测协议（agbench） | `kpbot-agentic-agbench` | SWE-bench benchmark（agbench 3 case 会话轨迹）的 Agent 负载回放压测协议：准备 swebench 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做… |
| [`benchmark-terminalbench-protocol`](agbench/benchmark-terminalbench-protocol/SKILL.md) | Agent 负载会话轨迹回放压测协议（agbench） | `kpbot-agentic-agbench` | TerminalBench benchmark（agbench 4 case 会话轨迹）的 Agent 负载回放压测协议：准备 terminalbench 轨迹子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docke… |
| [`benchmark-toolbench-protocol`](agbench/benchmark-toolbench-protocol/SKILL.md) | Agent 负载会话轨迹回放压测协议（agbench） | `kpbot-agentic-agbench` | ToolBench benchmark（agbench 3 case 会话轨迹）的 Agent 负载回放压测协议：准备 toolbench 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做… |
| [`benchmark-univa-protocol`](agbench/benchmark-univa-protocol/SKILL.md) | Agent 负载会话轨迹回放压测协议（agbench） | `kpbot-agentic-agbench` | UniVA benchmark（agbench 6 case 会话轨迹）的 Agent 负载回放压测协议：准备 univa 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做 continu… |
| [`benchmark-vitabench-protocol`](agbench/benchmark-vitabench-protocol/SKILL.md) | Agent 负载会话轨迹回放压测协议（agbench） | `kpbot-agentic-agbench` | VitaBench benchmark（agbench 4 case 会话轨迹）的 Agent 负载回放压测协议：准备 vitabench 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做… |
| [`benchmark-webarena-protocol`](agbench/benchmark-webarena-protocol/SKILL.md) | Agent 负载会话轨迹回放压测协议（agbench） | `kpbot-agentic-agbench` | WebArena benchmark（agbench 4 case 会话轨迹）的 Agent 负载回放压测协议：准备 webarena 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做 c… |
| [`cubesandbox-agent-preconnect`](cubesandbox/cubesandbox-agent-preconnect/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 诊断并优化 CubeSandbox 快照恢复中的 Guest agent 预连接、监控连接复用与 restore runtime 复用 |
| [`cubesandbox-async-spec-write`](cubesandbox/cubesandbox-async-spec-write/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 缩短 CubeSandbox CubeMaster 创建应答前等待 sandbox spec UPSERT 的时间 |
| [`cubesandbox-bench-preflight`](cubesandbox/cubesandbox-bench-preflight/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 当需要在 CubeSandbox 基准前只读检查服务、API、模板、资源独占、NUMA、TAP、SDK 和所选官方工具时使用 |
| [`cubesandbox-bench-prepare`](cubesandbox/cubesandbox-bench-prepare/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 当用户已明确授权 CubeSandbox 基准前的独立 NUMA/TAP 准备时使用 |
| [`cubesandbox-bench-protocol`](cubesandbox/cubesandbox-bench-protocol/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 工作场景：CubeSandbox（microVM 沙箱，类 Firecracker 架构）生命周期性能的基准测量 工程协议——创建/恢复吞吐与延迟的标准化场景、纪元纪律（跨重启数字不可比）、多轮 连跑防冷窗口、轮间清理清单、结果文件判读（轮… |
| [`cubesandbox-clone-bench`](cubesandbox/cubesandbox-clone-bench/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 当需要只测量从一个运行中源沙箱并发 Clone 的总数、并发和轮数矩阵时使用 |
| [`cubesandbox-create-optimize`](cubesandbox/cubesandbox-create-optimize/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 编排 CubeSandbox 完整创建路径与多机制组合调优，核对 Guest 预连接、Master 解析缓存与异步 spec、rootfs 影子预派生池之间的交互，并做组合消融 |
| [`cubesandbox-density-bench`](cubesandbox/cubesandbox-density-bench/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 当需要只测量分批 create-only、保持存活时的累计沙箱密度与 Host MemAvailable 变化时使用 |
| [`cubesandbox-deployment`](cubesandbox/cubesandbox-deployment/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | CubeSandbox 单机在线部署的一键 Workflow 与共享实现路由 |
| [`cubesandbox-deployment-preflight`](cubesandbox/cubesandbox-deployment-preflight/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 对计划全新安装 CubeSandbox 单机 all-in-one 的 Linux 主机执行只读部署预检 |
| [`cubesandbox-deployment-verify`](cubesandbox/cubesandbox-deployment-verify/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 对已安装的 CubeSandbox 单机 all-in-one 节点执行独立、只读健康验收 |
| [`cubesandbox-dirty-page-bench`](cubesandbox/cubesandbox-dirty-page-bench/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 当需要只测量指定 `/dev/shm` 脏页量下的 Snapshot 制作与恢复时使用 |
| [`cubesandbox-guest-rpc-overlap`](cubesandbox/cubesandbox-guest-rpc-overlap/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | Evaluate whether CubeSandbox snapshot restores can overlap the SetGuestDateTime and ReseedRandomDev guest RPCs |
| [`cubesandbox-lifecycle-bench`](cubesandbox/cubesandbox-lifecycle-bench/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | CubeSandbox 核心生命周期性能的一键 Workflow 与路由入口：在已部署 Linux 主机上统一完成 show-plan、只读预检、可选 NUMA/TAP 准备、冒烟和 Template create、density、Snap… |
| [`cubesandbox-master-create-path`](cubesandbox/cubesandbox-master-create-path/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 优化 CubeSandbox CubeMaster 创建关键路径中的模板解析 TTL 缓存、同键查询合并及 best-effort spec 异步落库 |
| [`cubesandbox-monitor-connection-reuse`](cubesandbox/cubesandbox-monitor-connection-reuse/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 优化 CubeSandbox 中 monitor_vm 启动时重复连接 Guest agent 的开销 |
| [`cubesandbox-origin-fsync-group-commit`](cubesandbox/cubesandbox-origin-fsync-group-commit/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | Batch directory fsyncs when concurrent Cubelet rootfs renames share an origin and each successful create must wait for i… |
| [`cubesandbox-pause-resume-bench`](cubesandbox/cubesandbox-pause-resume-bench/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 当需要只测量并发 Pause 后再并发 Resume 的生命周期性能时使用 |
| [`cubesandbox-replica-metadata-ttl`](cubesandbox/cubesandbox-replica-metadata-ttl/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | Reduce repeated CubeMaster READY replica list reads for successive CubeSandbox creates that use the same template |
| [`cubesandbox-replica-query-singleflight`](cubesandbox/cubesandbox-replica-query-singleflight/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | Diagnose simultaneous READY replica list queries in CubeMaster and verify that one in-flight read can serve overlapping… |
| [`cubesandbox-restore-runtime-reuse`](cubesandbox/cubesandbox-restore-runtime-reuse/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 优化 CubeSandbox VMM 中重复构造 Tokio 多线程 runtime 的恢复成本 |
| [`cubesandbox-restore-source-negative-cache`](cubesandbox/cubesandbox-restore-source-negative-cache/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | Cache confirmed missing restore sources for repeated CubeMaster locality probes when bounded visibility delay is accepta… |
| [`cubesandbox-rollback-bench`](cubesandbox/cubesandbox-rollback-bench/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 当需要只测量各沙箱回滚到自己 checkpoint 的并发 Rollback 性能时使用 |
| [`cubesandbox-rootfs-origin-lookup`](cubesandbox/cubesandbox-rootfs-origin-lookup/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | Resolve Cubelet rootfs create retries by snapshot name when a backend can verify the existing object and its origin with… |
| [`cubesandbox-rootfs-refill-budget`](cubesandbox/cubesandbox-rootfs-refill-budget/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | Bound rootfs pool inventory and concurrent background derives when multiple template generations refill pools on the sam… |
| [`cubesandbox-rootfs-shadow-pool`](cubesandbox/cubesandbox-rootfs-shadow-pool/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 优化 CubeSandbox Cubelet/cubecow 的模板 rootfs 派生，通过后台预派生、rename 领养和目录批量 fsync 降低并发创建存储开销 |
| [`cubesandbox-single-node-install`](cubesandbox/cubesandbox-single-node-install/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 在用户明确授权后，全新安装单机 CubeSandbox（Cube Sandbox）all-in-one 环境 |
| [`cubesandbox-snapshot-bench`](cubesandbox/cubesandbox-snapshot-bench/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 当需要只测量多个独立沙箱并发制作 Snapshot 的整批 wall 与均摊耗时时使用 |
| [`cubesandbox-snapshot-binding-read`](cubesandbox/cubesandbox-snapshot-binding-read/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | Reuse one snapshot metadata read for CubeMaster binding when readiness and placement share a fixed view |
| [`cubesandbox-snapshot-create-bench`](cubesandbox/cubesandbox-snapshot-create-bench/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 当需要只测量多个沙箱从同一 Snapshot 并发恢复/创建的整批 wall 与均摊耗时时使用 |
| [`cubesandbox-spec-final-encoding`](cubesandbox/cubesandbox-spec-final-encoding/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | Encode the final CubeMaster sandbox spec once when normalizing an explicit storage backend would otherwise serialize the… |
| [`cubesandbox-template-cache-encoding`](cubesandbox/cubesandbox-template-cache-encoding/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | Cache the encoded CubeMaster template definition when repeated cache hits clone the same request through JSON |
| [`cubesandbox-template-create-bench`](cubesandbox/cubesandbox-template-create-bench/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 当需要只测量从 Template 创建并删除沙箱的端到端延迟、并发分布和错误时使用 |
| [`kptools-agentenv-tuning`](agentenv/kptools-agentenv-tuning/SKILL.md) | AgentENV 沙箱内核调优与基准观测 | `kpbot-agentic-agentenv` | AgentENV 沙箱的内核适配、性能调优与链路导出入口 |
| [`kptools-kernel-switch`](agentenv/kptools-kernel-switch/SKILL.md) | AgentENV 沙箱内核调优与基准观测 | `kpbot-agentic-agentenv` | 当 AgentENV Host 或 Firecracker Guest 需要验证新内核、补丁、配置或已有镜像，或对照 HZ、PV spinlock、DVMBM 时使用 |
| [`sandbox-bench-flame`](agentenv/sandbox-bench-flame/SKILL.md) | AgentENV 沙箱内核调优与基准观测 | `kpbot-agentic-agentenv` | 解决 AgentENV 官方 snapshot/resume/concurrent benchmark 单项时延过短、无法采集火焰图的问题 |
| [`sandbox-bench-topdown`](agentenv/sandbox-bench-topdown/SKILL.md) | AgentENV 沙箱内核调优与基准观测 | `kpbot-agentic-agentenv` | 解决 AgentENV 官方 benchmark 单项时延过短、无法采集 top-down 比例分析的问题（与 sandbox-bench-flame 同思路，采集工具换为鲲鹏 DevKit Tuner CLI 的 top-down PMU… |
| [`sandbox-dirty-page-timeline-profile`](cubesandbox/sandbox-dirty-page-timeline-profile/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 沙箱脏页快照（Dirty Page Snapshot）时序图采集与分析——在脏页量扫描基准 （examples/snapshot-rollback-clone/bench_snapshot_dirty.py，每档位向 guest /dev/… |
| [`sandbox-profile-evidence-collect`](cubesandbox/sandbox-profile-evidence-collect/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 围绕调用方给定的 CubeSandbox 外部 workload 采集一次创建性能证据 |
| [`sandbox-profile-report`](cubesandbox/sandbox-profile-report/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 直接复用既有 CubeSandbox analysis.json 生成多 sheet Excel、阶段/分批/Host 三类 PNG 和 report-manifest.json |
| [`sandbox-rollback-timeline-profile`](cubesandbox/sandbox-rollback-timeline-profile/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 沙箱回滚（Rollback）时序图采集与分析——在并发回滚的基准测试过程中，通过对 Cubelet/CubeShim/CubeMaster/CubeAPI 各组件日志做前后偏移切割提取增量，解析每个回滚请求在各子阶段（Rollback AP… |
| [`sandbox-stage-latency-analyze`](cubesandbox/sandbox-stage-latency-analyze/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 将 CubeSandbox evidence 与 startup-latency 结果解析为 Cubelet/Shim/CubeMaster 阶段统计、CreateContainer 详细子阶段和父子拓扑 |
| [`sandbox-timeline-profile`](cubesandbox/sandbox-timeline-profile/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | CubeSandbox 创建性能剖析的一键 Workflow、路由与共享实现 |
| [`sandbox-timeline-svg-render`](cubesandbox/sandbox-timeline-svg-render/SKILL.md) | CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化 | `kpbot-agentic-cubesandbox` | 直接消费 sandbox-stage-latency-analyze 的 analysis.json 与 stage-latency.csv，渲染 Gantt 风格嵌套 timeline.svg 和渲染元数据 |
<!-- END GENERATED:members -->

## Review

- 域级 owners: 见 [`domain.yaml`](domain.yaml) 顶层 `owners`（跨子领域变更、拆合子领域）
- 子领域 owners: 见 [`domain.yaml`](domain.yaml) 各子领域的 `owners`（评审范围 `skills/domains/agentic-infra/<子领域>/**`）
