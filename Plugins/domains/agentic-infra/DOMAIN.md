# Agentic Infra 域

AgentENV、CubeSandbox、microVM 沙箱（领域范围见 [仓库结构与技能规范 §4](../../../docs/repo-structure.md)）。本域目录由 `app-tuner` 与 `code-optimizer` 两个包中 `domain: agentic-infra` 的技能迁入而成；两个包各有一份 `agentic-infra/` 分组文档，其正文作为子域说明按原文保留在文末。其中 `kptools-agentenv-tuning` 的 8 个内部子技能安装后与其他技能平铺同级，父技能按 ID 路由。技能一律按名引用。

## 成员

| Skill | 所属包 | 取自技能 frontmatter 的 description 首句 |
|---|---|---|
| [`agent-benchmark`](agent-benchmark/SKILL.md) | app-tuner | 当需要用 BoostKit agent-benchmark 在 AgentENV 上回放仓库自带的 55 条轨迹或自选用例集、规划或测试 1:n 内存超分，或排查已有回放时使用（内部子技能，父技能 `kptools-agentenv-tuning`） |
| [`agentenv-chrome-trace`](agentenv-chrome-trace/SKILL.md) | app-tuner | 将 AgentENV create/pause/resume profiling 的 chain-summary.json 导出为可导入 Perfetto UI 或 chrome://tracing 的 Chrome Trace JSON（内部子技能，父技能 `kptools-agentenv-tuning`） |
| [`agentenv-cluster-tlbi`](agentenv-cluster-tlbi/SKILL.md) | app-tuner | 评估 AgentENV 的 ARM TLBI/DVMBM 广播范围优化（内部子技能，父技能 `kptools-agentenv-tuning`） |
| [`agentenv-dtlbi-pr30652`](agentenv-dtlbi-pr30652/SKILL.md) | app-tuner | AgentENV coding 负载 KVM TLB 切换开销优化（KVM 软件定向 stage-2 失效，非 DVMBM/cluster-tlbi 的硬件位图方案）：先用 perf 确认宿主机存在 __tlb_switch_to_host 热点，再按 openEuler PR #30652（KVM arm64 directed stage-2 TLB invalidation）构建 6.6.0-pr30652-dtlbi 内核并重启生效（有重启风险，须提示使用者），重启后二选一使能 kvm.direct_tlbi=1（cmdline）或 echo 1 > /sys/module/kvm/parameters/direct_tlbi（运行时） |
| [`agentenv-kernel-hz`](agentenv-kernel-hz/SKILL.md) | app-tuner | 评估 AgentENV 沙箱恢复场景中的内核 HZ 调优（内部子技能，父技能 `kptools-agentenv-tuning`） |
| [`agentenv-pvspinlock`](agentenv-pvspinlock/SKILL.md) | app-tuner | 分析 AgentENV 在 ARM 虚拟化环境中的自旋锁争用和 vCPU 无效自旋（内部子技能，父技能 `kptools-agentenv-tuning`） |
| [`agentenv-snapshot-create-optimize`](agentenv-snapshot-create-optimize/SKILL.md) | app-tuner | 优化 AgentENV snapshot_creation（pause 落盘）的写路径调用粒度（内部子技能，父技能 `kptools-agentenv-tuning`） |
| [`agentenv-snapshot-fs`](agentenv-snapshot-fs/SKILL.md) | app-tuner | 评估 AgentENV 快照与批量落盘的文件系统写入路径性能（内部子技能，父技能 `kptools-agentenv-tuning`） |
| [`benchmark-codeclash-protocol`](benchmark-codeclash-protocol/SKILL.md) | app-tuner | CodeClash benchmark（agbench 5 case 会话轨迹）的 Agent 负载回放压测协议：准备 codeclash 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做 continuous（全后端） 与 pause-resume（仅 aenv）回放压测与超分，采集沙箱耗时与宿主观测并产出报告 |
| [`benchmark-gaia-protocol`](benchmark-gaia-protocol/SKILL.md) | app-tuner | GAIA benchmark（agbench 6 case 会话轨迹）的 Agent 负载回放压测协议：准备 gaia 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做 continuous（全后端） 与 pause-resume（仅 aenv）回放压测与超分，采集沙箱耗时与宿主观测并产出报告 |
| [`benchmark-genartist-protocol`](benchmark-genartist-protocol/SKILL.md) | app-tuner | GenArtist benchmark（agbench 13 case 会话轨迹）的 Agent 负载回放压测协议：准备 genartist 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做 continuous（全后端） 与 pause-resume（仅 aenv）回放压测与超分，采集沙箱耗时与宿主观测并产出报告 |
| [`benchmark-paperqa-protocol`](benchmark-paperqa-protocol/SKILL.md) | app-tuner | PaperQA benchmark（agbench 6 case 会话轨迹）的 Agent 负载回放压测协议：准备 paperqa 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做 continuous（全后端） 与 pause-resume（仅 aenv）回放压测与超分，采集沙箱耗时与宿主观测并产出报告 |
| [`benchmark-pinchbench-protocol`](benchmark-pinchbench-protocol/SKILL.md) | app-tuner | PinchBench benchmark（agbench 3 case 会话轨迹）的 Agent 负载回放压测协议：准备 pinchbench 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做 continuous（全后端） 与 pause-resume（仅 aenv）回放压测与超分，采集沙箱耗时与宿主观测并产出报告 |
| [`benchmark-swebench-protocol`](benchmark-swebench-protocol/SKILL.md) | app-tuner | SWE-bench benchmark（agbench 3 case 会话轨迹）的 Agent 负载回放压测协议：准备 swebench 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做 continuous（全后端） 与 pause-resume（仅 aenv）回放压测与超分，采集沙箱耗时与宿主观测并产出报告 |
| [`benchmark-terminalbench-protocol`](benchmark-terminalbench-protocol/SKILL.md) | app-tuner | TerminalBench benchmark（agbench 4 case 会话轨迹）的 Agent 负载回放压测协议：准备 terminalbench 轨迹子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做 continuous/pause-resume 回放压测与超分，采集沙箱耗时与宿主观测并产出报告 |
| [`benchmark-toolbench-protocol`](benchmark-toolbench-protocol/SKILL.md) | app-tuner | ToolBench benchmark（agbench 3 case 会话轨迹）的 Agent 负载回放压测协议：准备 toolbench 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做 continuous（全后端） 与 pause-resume（仅 aenv）回放压测与超分，采集沙箱耗时与宿主观测并产出报告 |
| [`benchmark-univa-protocol`](benchmark-univa-protocol/SKILL.md) | app-tuner | UniVA benchmark（agbench 6 case 会话轨迹）的 Agent 负载回放压测协议：准备 univa 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做 continuous（全后端） 与 pause-resume（仅 aenv）回放压测与超分，采集沙箱耗时与宿主观测并产出报告 |
| [`benchmark-vitabench-protocol`](benchmark-vitabench-protocol/SKILL.md) | app-tuner | VitaBench benchmark（agbench 4 case 会话轨迹）的 Agent 负载回放压测协议：准备 vitabench 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做 continuous（全后端） 与 pause-resume（仅 aenv）回放压测与超分，采集沙箱耗时与宿主观测并产出报告 |
| [`benchmark-webarena-protocol`](benchmark-webarena-protocol/SKILL.md) | app-tuner | WebArena benchmark（agbench 4 case 会话轨迹）的 Agent 负载回放压测协议：准备 webarena 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做 continuous（全后端） 与 pause-resume（仅 aenv）回放压测与超分，采集沙箱耗时与宿主观测并产出报告 |
| [`cubesandbox-agent-preconnect`](cubesandbox-agent-preconnect/SKILL.md) | code-optimizer | 诊断并优化 CubeSandbox 快照恢复中的 Guest agent 预连接、监控连接复用与 restore runtime 复用 |
| [`cubesandbox-async-spec-write`](cubesandbox-async-spec-write/SKILL.md) | code-optimizer | 缩短 CubeSandbox CubeMaster 创建应答前等待 sandbox spec UPSERT 的时间 |
| [`cubesandbox-bench-preflight`](cubesandbox-bench-preflight/SKILL.md) | app-tuner | 当需要在 CubeSandbox 基准前只读检查服务、API、模板、资源独占、NUMA、TAP、SDK 和所选官方工具时使用 |
| [`cubesandbox-bench-prepare`](cubesandbox-bench-prepare/SKILL.md) | app-tuner | 当用户已明确授权 CubeSandbox 基准前的独立 NUMA/TAP 准备时使用 |
| [`cubesandbox-bench-protocol`](cubesandbox-bench-protocol/SKILL.md) | app-tuner | 工作场景：CubeSandbox（microVM 沙箱，类 Firecracker 架构）生命周期性能的基准测量 工程协议——创建/恢复吞吐与延迟的标准化场景、纪元纪律（跨重启数字不可比）、多轮 连跑防冷窗口、轮间清理清单、结果文件判读（轮内分布形态分类） |
| [`cubesandbox-clone-bench`](cubesandbox-clone-bench/SKILL.md) | app-tuner | 当需要只测量从一个运行中源沙箱并发 Clone 的总数、并发和轮数矩阵时使用 |
| [`cubesandbox-create-optimize`](cubesandbox-create-optimize/SKILL.md) | code-optimizer | 编排 CubeSandbox 完整创建路径与多机制组合调优，核对 Guest 预连接、Master 解析缓存与异步 spec、rootfs 影子预派生池之间的交互，并做组合消融 |
| [`cubesandbox-density-bench`](cubesandbox-density-bench/SKILL.md) | app-tuner | 当需要只测量分批 create-only、保持存活时的累计沙箱密度与 Host MemAvailable 变化时使用 |
| [`cubesandbox-deployment`](cubesandbox-deployment/SKILL.md) | app-tuner | CubeSandbox 单机在线部署的一键 Workflow 与共享实现路由 |
| [`cubesandbox-deployment-preflight`](cubesandbox-deployment-preflight/SKILL.md) | app-tuner | 对计划全新安装 CubeSandbox 单机 all-in-one 的 Linux 主机执行只读部署预检 |
| [`cubesandbox-deployment-verify`](cubesandbox-deployment-verify/SKILL.md) | app-tuner | 对已安装的 CubeSandbox 单机 all-in-one 节点执行独立、只读健康验收 |
| [`cubesandbox-dirty-page-bench`](cubesandbox-dirty-page-bench/SKILL.md) | app-tuner | 当需要只测量指定 `/dev/shm` 脏页量下的 Snapshot 制作与恢复时使用 |
| [`cubesandbox-guest-rpc-overlap`](cubesandbox-guest-rpc-overlap/SKILL.md) | code-optimizer | Evaluate whether CubeSandbox snapshot restores can overlap the SetGuestDateTime and ReseedRandomDev guest RPCs. Use when both waits occur on the create critical path after connection establishment and the target can trace guest handler execution and isolate failed restores. |
| [`cubesandbox-lifecycle-bench`](cubesandbox-lifecycle-bench/SKILL.md) | app-tuner | CubeSandbox 核心生命周期性能的一键 Workflow 与路由入口：在已部署 Linux 主机上统一完成 show-plan、只读预检、可选 NUMA/TAP 准备、冒烟和 Template create、density、Snapshot、 dirty_page、Snapshot create、Rollback、Clone、Pause/Resume 全矩阵，归档报告并做差集清理 |
| [`cubesandbox-master-create-path`](cubesandbox-master-create-path/SKILL.md) | code-optimizer | 优化 CubeSandbox CubeMaster 创建关键路径中的模板解析 TTL 缓存、同键查询合并及 best-effort spec 异步落库 |
| [`cubesandbox-monitor-connection-reuse`](cubesandbox-monitor-connection-reuse/SKILL.md) | code-optimizer | 优化 CubeSandbox 中 monitor_vm 启动时重复连接 Guest agent 的开销 |
| [`cubesandbox-origin-fsync-group-commit`](cubesandbox-origin-fsync-group-commit/SKILL.md) | code-optimizer | Batch directory fsyncs when concurrent Cubelet rootfs renames share an origin and each successful create must wait for its rename to become durable. |
| [`cubesandbox-pause-resume-bench`](cubesandbox-pause-resume-bench/SKILL.md) | app-tuner | 当需要只测量并发 Pause 后再并发 Resume 的生命周期性能时使用 |
| [`cubesandbox-replica-metadata-ttl`](cubesandbox-replica-metadata-ttl/SKILL.md) | code-optimizer | Reduce repeated CubeMaster READY replica list reads for successive CubeSandbox creates that use the same template. Use when tracing shows a replica metadata query on consecutive requests and the deployment can tolerate a short-lived process-local view of replica metadata. Validate SQL call counts, request-time placement, update visibility, and end-to-end creation time. |
| [`cubesandbox-replica-query-singleflight`](cubesandbox-replica-query-singleflight/SKILL.md) | code-optimizer | Diagnose simultaneous READY replica list queries in CubeMaster and verify that one in-flight read can serve overlapping requests. Use when concurrent sandbox creates target the same template, database traces show overlapping duplicate reads, and placement must still be evaluated per request. |
| [`cubesandbox-restore-runtime-reuse`](cubesandbox-restore-runtime-reuse/SKILL.md) | code-optimizer | 优化 CubeSandbox VMM 中重复构造 Tokio 多线程 runtime 的恢复成本 |
| [`cubesandbox-restore-source-negative-cache`](cubesandbox-restore-source-negative-cache/SKILL.md) | code-optimizer | Cache confirmed missing restore sources for repeated CubeMaster locality probes when bounded visibility delay is acceptable. Check local readiness on every request. |
| [`cubesandbox-rollback-bench`](cubesandbox-rollback-bench/SKILL.md) | app-tuner | 当需要只测量各沙箱回滚到自己 checkpoint 的并发 Rollback 性能时使用 |
| [`cubesandbox-rootfs-origin-lookup`](cubesandbox-rootfs-origin-lookup/SKILL.md) | code-optimizer | Resolve Cubelet rootfs create retries by snapshot name when a backend can verify the existing object and its origin without enumerating sibling snapshots. |
| [`cubesandbox-rootfs-refill-budget`](cubesandbox-rootfs-refill-budget/SKILL.md) | code-optimizer | Bound rootfs pool inventory and concurrent background derives when multiple template generations refill pools on the same Cubelet storage node. |
| [`cubesandbox-rootfs-shadow-pool`](cubesandbox-rootfs-shadow-pool/SKILL.md) | code-optimizer | 优化 CubeSandbox Cubelet/cubecow 的模板 rootfs 派生，通过后台预派生、rename 领养和目录批量 fsync 降低并发创建存储开销 |
| [`cubesandbox-single-node-install`](cubesandbox-single-node-install/SKILL.md) | app-tuner | 在用户明确授权后，全新安装单机 CubeSandbox（Cube Sandbox）all-in-one 环境 |
| [`cubesandbox-snapshot-bench`](cubesandbox-snapshot-bench/SKILL.md) | app-tuner | 当需要只测量多个独立沙箱并发制作 Snapshot 的整批 wall 与均摊耗时时使用 |
| [`cubesandbox-snapshot-binding-read`](cubesandbox-snapshot-binding-read/SKILL.md) | code-optimizer | Reuse one snapshot metadata read for CubeMaster binding when readiness and placement share a fixed view. Keep the second read when binding requires the latest commit. |
| [`cubesandbox-snapshot-create-bench`](cubesandbox-snapshot-create-bench/SKILL.md) | app-tuner | 当需要只测量多个沙箱从同一 Snapshot 并发恢复/创建的整批 wall 与均摊耗时时使用 |
| [`cubesandbox-spec-final-encoding`](cubesandbox-spec-final-encoding/SKILL.md) | code-optimizer | Encode the final CubeMaster sandbox spec once when normalizing an explicit storage backend would otherwise serialize the same request twice. |
| [`cubesandbox-template-cache-encoding`](cubesandbox-template-cache-encoding/SKILL.md) | code-optimizer | Cache the encoded CubeMaster template definition when repeated cache hits clone the same request through JSON. Decode a private request for each caller. |
| [`cubesandbox-template-create-bench`](cubesandbox-template-create-bench/SKILL.md) | app-tuner | 当需要只测量从 Template 创建并删除沙箱的端到端延迟、并发分布和错误时使用 |
| [`kpbot-eat-task-prepare`](kpbot-eat-task-prepare/SKILL.md) | code-optimizer | 当用户已有 benchmark，想让 EAT 围绕它做多轮性能优化时使用 |
| [`kptools-agentenv-tuning`](kptools-agentenv-tuning/SKILL.md) | app-tuner | AgentENV 沙箱的内核适配、性能调优与链路导出入口 |
| [`kptools-kernel-switch`](kptools-kernel-switch/SKILL.md) | app-tuner | 当 AgentENV Host 或 Firecracker Guest 需要验证新内核、补丁、配置或已有镜像，或对照 HZ、PV spinlock、DVMBM 时使用（内部子技能，父技能 `kptools-agentenv-tuning`） |
| [`sandbox-bench-flame`](sandbox-bench-flame/SKILL.md) | app-tuner | 解决 AgentENV 官方 snapshot/resume/concurrent benchmark 单项时延过短、无法采集火焰图的问题 |
| [`sandbox-bench-topdown`](sandbox-bench-topdown/SKILL.md) | app-tuner | 解决 AgentENV 官方 benchmark 单项时延过短、无法采集 top-down 比例分析的问题（与 sandbox-bench-flame 同思路，采集工具换为鲲鹏 DevKit Tuner CLI 的 top-down PMU 分析） |
| [`sandbox-dirty-page-timeline-profile`](sandbox-dirty-page-timeline-profile/SKILL.md) | app-tuner | 沙箱脏页快照（Dirty Page Snapshot）时序图采集与分析——在脏页量扫描基准 （examples/snapshot-rollback-clone/bench_snapshot_dirty.py，每档位向 guest /dev/shm 写入 N MB 纯内存脏页后打快照并两度恢复）过程中，对 Cubelet/CubeShim/CubeMaster/CubeAPI/CubeVmm 各组件日志做前后偏移切割提取增量， 解析每次快照在 API、组件子阶段（snapshot-service、derive-metadata、 CreateSnapshot、PauseVm、SnapshotVm、ResumeVm、persist-snapshot 等）的耗时， 并从 CubeVmm 日志提取 soft-dirty 机制证据（clear_refs(4) PTE 遍历停顿、 PagemapAnon/Soft-dirty 两种路径的实际写入字节与节省率、快速/慢速恢复分支）， 派生脏页放大系数、有效写带宽、clear_refs 停顿占比等归因指标，建立阶段父子 拓扑并绘制 Gantt 风格嵌套时序图（SVG）、脏页量-时延缩放曲线与 Excel 报表 |
| [`sandbox-profile-evidence-collect`](sandbox-profile-evidence-collect/SKILL.md) | app-tuner | 围绕调用方给定的 CubeSandbox 外部 workload 采集一次创建性能证据 |
| [`sandbox-profile-report`](sandbox-profile-report/SKILL.md) | app-tuner | 直接复用既有 CubeSandbox analysis.json 生成多 sheet Excel、阶段/分批/Host 三类 PNG 和 report-manifest.json |
| [`sandbox-rollback-timeline-profile`](sandbox-rollback-timeline-profile/SKILL.md) | app-tuner | 沙箱回滚（Rollback）时序图采集与分析——在并发回滚的基准测试过程中，通过对 Cubelet/CubeShim/CubeMaster/CubeAPI 各组件日志做前后偏移切割提取增量，解析每个回滚请求在各子阶段（Rollback API latency、rollback-service、resolve-targets、derive-rootfs、RollbackSnapshot、DeleteVm、RestoreVm、ResetVm、ConnectAgent、restore-memory、persist-rootfs、network-bump、master 的 job-validate/runtime-ref 等）的耗时，建立阶段父子拓扑与顺序关系，最终绘制 Gantt 风格嵌套时序图（SVG）和 Excel 统计报表 |
| [`sandbox-stage-latency-analyze`](sandbox-stage-latency-analyze/SKILL.md) | app-tuner | 将 CubeSandbox evidence 与 startup-latency 结果解析为 Cubelet/Shim/CubeMaster 阶段统计、CreateContainer 详细子阶段和父子拓扑 |
| [`sandbox-timeline-profile`](sandbox-timeline-profile/SKILL.md) | app-tuner | CubeSandbox 创建性能剖析的一键 Workflow、路由与共享实现 |
| [`sandbox-timeline-svg-render`](sandbox-timeline-svg-render/SKILL.md) | app-tuner | 直接消费 sandbox-stage-latency-analyze 的 analysis.json 与 stage-latency.csv，渲染 Gantt 风格嵌套 timeline.svg 和渲染元数据 |

## 目录约定

- 技能直接平铺为 `Plugins/domains/agentic-infra/<skill>/SKILL.md`；本目录恒带 `DOMAIN.md`（安装器据此识别为分组）。目录内不放置共享的 `references/` 或 `scripts/`。
- 用例镜像的构建上下文取 `Plugins/`，路径以 `domains/agentic-infra/<skill>/` 为前缀。
- 新增成员只在本文件登记；`skill.yaml` 以 `domain: agentic-infra` 声明位置、以 `package` 声明所属发布包。

## Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/agentic-infra/**`

## 子域：Agentic Infra（app-tuner 侧，原 app-tuner 侧 agentic-infra/ 分组文档）


Agent 运行时基础设施的性能优化：AgentENV 沙箱的安装部署、内核适配与场景调优，
以及 CubeSandbox 的部署、基准协议与生命周期压测。
本插件侧负责**部署、基准协议、生命周期压测、时序分析与场景调优**；创建路径与内核
机制属于 code-optimizer 侧的同名域（`Plugins/domains/agentic-infra/`，两侧已并入同一领域目录，
见 !155）。

### 成员

- [`kptools-agentenv-tuning`](kptools-agentenv-tuning/SKILL.md) — AgentENV 沙箱内核适配与调优入口，含 pvspinlock / kernel-hz / cluster-tlbi / snapshot-fs / chrome-trace 五个专项子技能包
- [`sandbox-bench-flame`](sandbox-bench-flame/SKILL.md) — AgentENV 官方 benchmark 短时延单项的火焰图采集：长时化 + 连续核绑定脚本生成与 perf 全系统采样
- [`agentenv-dtlbi-pr30652`](agentenv-dtlbi-pr30652/SKILL.md) — AgentENV coding 负载 KVM 定向 stage-2 TLB 失效优化（openEuler PR #30652）：__tlb_switch_to_host 热点确认门禁 → 换核 → 使能 kvm.direct_tlbi
- [`cubesandbox-deployment`](cubesandbox-deployment/SKILL.md) — CubeSandbox 单机在线部署：x86_64/ARM64 资产选择、部署预检、SHA-256 校验、官方 one-click 安装与服务健康检查；不含模板或性能测试
- `cubesandbox-lifecycle-bench`（现居 `../cubesandbox-lifecycle-bench/`）— 一键 29 档 Workflow、路由与共享执行器
- CubeSandbox 十个单项基准入口（现居本插件 `skills/` 顶层）：
  `cubesandbox-bench-preflight`、`cubesandbox-bench-prepare`、
  `cubesandbox-template-create-bench`、`cubesandbox-density-bench`、
  `cubesandbox-snapshot-bench`、`cubesandbox-dirty-page-bench`、
  `cubesandbox-snapshot-create-bench`、`cubesandbox-rollback-bench`、
  `cubesandbox-clone-bench`、`cubesandbox-pause-resume-bench`

> `cubesandbox-deployment` 的定位（原插件 README 技能表条目）：先沙箱装得上、装得对，才谈得上
> 基准与压测；装不上、装错版本、资产校验失败都从这里查。

### 域内路由

- 沙箱装不上 / 装错版本 / 资产校验失败 → `cubesandbox-deployment`
- 只要只读环境证据 → `cubesandbox-bench-preflight`；只做已授权 NUMA/TAP 准备 →
  `cubesandbox-bench-prepare`
- 只测一个生命周期场景 → 对应 `cubesandbox-*-bench` 单项入口；要完整 29 档或跨章节自定义子集 →
  `cubesandbox-lifecycle-bench`
- AgentENV 内核适配与专项调优（TLBI、kernel-hz、pvspinlock、snapshot-fs）→ `kptools-agentenv-tuning`
- 官方 benchmark 单项要采火焰图（时延太短采不到）→ `sandbox-bench-flame`
- coding 负载 TLB 切换开销高（__tlb_switch_to_host 热点）→ `agentenv-dtlbi-pr30652`
- AgentENV create/pause/resume profiling 导出 Chrome Trace/Perfetto → `agentenv-chrome-trace`
- 改创建路径与内核机制本身 → `code-optimizer` 侧 `agentic-infra/`

### 后续迁入（各自独立 PR）

- `kptools-openeuler-agentenv`（现居 `../kptools-openeuler-agentenv/`）
- `cubesandbox-bench-protocol`、`cubesandbox-lifecycle-bench` 及上述十个单项基准入口、
  `sandbox-timeline-profile`（现居本插件 `skills/` 顶层）

迁入注意：含 docker build 用例（`cases/*/case.yaml` 带 `build.context`）的技能深一层
后需同步修正 `context` 层数、`dockerfile` 前缀、Dockerfile COPY 路径与
`evals/test_case_contract.py` 的 `PLUGIN` 解析深度。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/agentic-infra/**`

## 子域：Agentic Infra（code-optimizer 侧，原 code-optimizer 侧 agentic-infra/ 分组文档）


Agent 运行时基础设施的性能优化：microVM 沙箱（CubeSandbox）与 AgentENV 沙箱的创建/恢复路径。
本插件侧负责**创建路径与内核机制**；部署、基准协议、生命周期压测、时序分析属于 app-tuner 侧的同名域（另一个 PR 迁入）。

### 成员

| Skill | 职责 |
|---|---|
| [`cubesandbox-guest-rpc-overlap`](cubesandbox-guest-rpc-overlap/SKILL.md) | Evaluate concurrent guest clock setup and RNG reseeding during snapshot restore, including the create barrier and failure semantics. |
| [`cubesandbox-create-optimize`](cubesandbox-create-optimize/SKILL.md) | CubeSandbox 完整创建路径与多机制组合调优：核对 Guest 预连接、Master 解析缓存与异步 spec、rootfs 影子预派生池之间的交互，做组合消融与端到端归因 |
| [`cubesandbox-replica-metadata-ttl`](cubesandbox-replica-metadata-ttl/SKILL.md) | Opt-in, process-local reuse of READY replica metadata by template for one second, with per-request placement checks. The reference patch is mutually exclusive with `scheme2-rsi-cache.patch`. |
| [`cubesandbox-async-spec-write`](cubesandbox-async-spec-write/SKILL.md) | Opt-in spec persistence with pending reads and queue tracing. Use this variant or the Scheme 2 writer exclusively. |

**场景收益 / 定位**（原插件 README 技能表条目）：`cubesandbox-create-optimize` 面向完整创建路径与多机制组合调优，自带修订参考补丁、实施手册与消融工具；单项仅作为组合实验臂，不作为单一症状的专项入口。

本域后续迁入（逐个独立 PR）：

- code-optimizer 侧：`cubesandbox-master-create-path`、`cubesandbox-rootfs-shadow-pool`、`cubesandbox-agent-preconnect`
- app-tuner 侧（原 `Plugins/app-tuner/skills/agentic-infra/`，已迁入本域）：`cubesandbox-deployment`、`cubesandbox-bench-protocol`、
  `cubesandbox-lifecycle-bench`、`sandbox-timeline-profile`、`kptools-agentenv-tuning`（含 3 个专项子技能包）、`kptools-openeuler-agentenv`

快照恢复创建时，若 SetGuestDateTime 与 ReseedRandomDev 串行占用关键路径，且失败实例可隔离，选择 [`cubesandbox-guest-rpc-overlap`](cubesandbox-guest-rpc-overlap/SKILL.md)。

路由：多阶段联调/组合消融走 `cubesandbox-create-optimize`；单阶段（创建路径、rootfs、预连接）后续各自成 skill 后直接进对应条目。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/agentic-infra/**`
