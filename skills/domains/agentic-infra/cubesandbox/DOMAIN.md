# CubeSandbox 微虚拟机沙箱部署、压测、时序剖析与源码优化（agentic-infra 子领域）

CubeSandbox（类 Firecracker microVM 沙箱）单机在线部署预检/安装/验收、29 档生命周期基准总入口与 10 个单项压测、创建/回滚/脏页快照阶段时序剖析与 Gantt/Excel 报表，以及 CubeMaster / Cubelet / VMM 创建与快照恢复关键路径源码优化。

- 发布插件：`kpbot-agentic-cubesandbox`（Claude Code：`/plugin install kpbot-agentic-cubesandbox@kpbot-marketplace`；install.sh：`--plugins kpbot-agentic-cubesandbox`）
- 所属领域：[Agentic Infra 域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`cubesandbox-agent-preconnect`](cubesandbox-agent-preconnect/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 诊断并优化 CubeSandbox 快照恢复中的 Guest agent 预连接、监控连接复用与 restore runtime 复用 |
| [`cubesandbox-async-spec-write`](cubesandbox-async-spec-write/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 缩短 CubeSandbox CubeMaster 创建应答前等待 sandbox spec UPSERT 的时间 |
| [`cubesandbox-bench-preflight`](cubesandbox-bench-preflight/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 当需要在 CubeSandbox 基准前只读检查服务、API、模板、资源独占、NUMA、TAP、SDK 和所选官方工具时使用 |
| [`cubesandbox-bench-prepare`](cubesandbox-bench-prepare/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 当用户已明确授权 CubeSandbox 基准前的独立 NUMA/TAP 准备时使用 |
| [`cubesandbox-bench-protocol`](cubesandbox-bench-protocol/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 工作场景：CubeSandbox（microVM 沙箱，类 Firecracker 架构）生命周期性能的基准测量 工程协议——创建/恢复吞吐与延迟的标准化场景、纪元纪律（跨重启数字不可比）、多轮 连跑防冷窗口、轮间清理清单、结果文件判读（轮… |
| [`cubesandbox-clone-bench`](cubesandbox-clone-bench/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 当需要只测量从一个运行中源沙箱并发 Clone 的总数、并发和轮数矩阵时使用 |
| [`cubesandbox-create-optimize`](cubesandbox-create-optimize/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 编排 CubeSandbox 完整创建路径与多机制组合调优，核对 Guest 预连接、Master 解析缓存与异步 spec、rootfs 影子预派生池之间的交互，并做组合消融 |
| [`cubesandbox-density-bench`](cubesandbox-density-bench/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 当需要只测量分批 create-only、保持存活时的累计沙箱密度与 Host MemAvailable 变化时使用 |
| [`cubesandbox-deployment`](cubesandbox-deployment/SKILL.md) | `kpbot-agentic-cubesandbox` | public | CubeSandbox 单机在线部署的一键 Workflow 与共享实现路由 |
| [`cubesandbox-deployment-preflight`](cubesandbox-deployment-preflight/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 对计划全新安装 CubeSandbox 单机 all-in-one 的 Linux 主机执行只读部署预检 |
| [`cubesandbox-deployment-verify`](cubesandbox-deployment-verify/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 对已安装的 CubeSandbox 单机 all-in-one 节点执行独立、只读健康验收 |
| [`cubesandbox-dirty-page-bench`](cubesandbox-dirty-page-bench/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 当需要只测量指定 `/dev/shm` 脏页量下的 Snapshot 制作与恢复时使用 |
| [`cubesandbox-guest-rpc-overlap`](cubesandbox-guest-rpc-overlap/SKILL.md) | `kpbot-agentic-cubesandbox` | public | Evaluate whether CubeSandbox snapshot restores can overlap the SetGuestDateTime and ReseedRandomDev guest RPCs |
| [`cubesandbox-lifecycle-bench`](cubesandbox-lifecycle-bench/SKILL.md) | `kpbot-agentic-cubesandbox` | public | CubeSandbox 核心生命周期性能的一键 Workflow 与路由入口：在已部署 Linux 主机上统一完成 show-plan、只读预检、可选 NUMA/TAP 准备、冒烟和 Template create、density、Snap… |
| [`cubesandbox-master-create-path`](cubesandbox-master-create-path/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 优化 CubeSandbox CubeMaster 创建关键路径中的模板解析 TTL 缓存、同键查询合并及 best-effort spec 异步落库 |
| [`cubesandbox-monitor-connection-reuse`](cubesandbox-monitor-connection-reuse/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 优化 CubeSandbox 中 monitor_vm 启动时重复连接 Guest agent 的开销 |
| [`cubesandbox-origin-fsync-group-commit`](cubesandbox-origin-fsync-group-commit/SKILL.md) | `kpbot-agentic-cubesandbox` | public | Batch directory fsyncs when concurrent Cubelet rootfs renames share an origin and each successful create must wait for i… |
| [`cubesandbox-pause-resume-bench`](cubesandbox-pause-resume-bench/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 当需要只测量并发 Pause 后再并发 Resume 的生命周期性能时使用 |
| [`cubesandbox-replica-metadata-ttl`](cubesandbox-replica-metadata-ttl/SKILL.md) | `kpbot-agentic-cubesandbox` | public | Reduce repeated CubeMaster READY replica list reads for successive CubeSandbox creates that use the same template |
| [`cubesandbox-replica-query-singleflight`](cubesandbox-replica-query-singleflight/SKILL.md) | `kpbot-agentic-cubesandbox` | public | Diagnose simultaneous READY replica list queries in CubeMaster and verify that one in-flight read can serve overlapping… |
| [`cubesandbox-restore-runtime-reuse`](cubesandbox-restore-runtime-reuse/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 优化 CubeSandbox VMM 中重复构造 Tokio 多线程 runtime 的恢复成本 |
| [`cubesandbox-restore-source-negative-cache`](cubesandbox-restore-source-negative-cache/SKILL.md) | `kpbot-agentic-cubesandbox` | public | Cache confirmed missing restore sources for repeated CubeMaster locality probes when bounded visibility delay is accepta… |
| [`cubesandbox-rollback-bench`](cubesandbox-rollback-bench/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 当需要只测量各沙箱回滚到自己 checkpoint 的并发 Rollback 性能时使用 |
| [`cubesandbox-rootfs-origin-lookup`](cubesandbox-rootfs-origin-lookup/SKILL.md) | `kpbot-agentic-cubesandbox` | public | Resolve Cubelet rootfs create retries by snapshot name when a backend can verify the existing object and its origin with… |
| [`cubesandbox-rootfs-refill-budget`](cubesandbox-rootfs-refill-budget/SKILL.md) | `kpbot-agentic-cubesandbox` | public | Bound rootfs pool inventory and concurrent background derives when multiple template generations refill pools on the sam… |
| [`cubesandbox-rootfs-shadow-pool`](cubesandbox-rootfs-shadow-pool/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 优化 CubeSandbox Cubelet/cubecow 的模板 rootfs 派生，通过后台预派生、rename 领养和目录批量 fsync 降低并发创建存储开销 |
| [`cubesandbox-single-node-install`](cubesandbox-single-node-install/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 在用户明确授权后，全新安装单机 CubeSandbox（Cube Sandbox）all-in-one 环境 |
| [`cubesandbox-snapshot-bench`](cubesandbox-snapshot-bench/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 当需要只测量多个独立沙箱并发制作 Snapshot 的整批 wall 与均摊耗时时使用 |
| [`cubesandbox-snapshot-binding-read`](cubesandbox-snapshot-binding-read/SKILL.md) | `kpbot-agentic-cubesandbox` | public | Reuse one snapshot metadata read for CubeMaster binding when readiness and placement share a fixed view |
| [`cubesandbox-snapshot-create-bench`](cubesandbox-snapshot-create-bench/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 当需要只测量多个沙箱从同一 Snapshot 并发恢复/创建的整批 wall 与均摊耗时时使用 |
| [`cubesandbox-spec-final-encoding`](cubesandbox-spec-final-encoding/SKILL.md) | `kpbot-agentic-cubesandbox` | public | Encode the final CubeMaster sandbox spec once when normalizing an explicit storage backend would otherwise serialize the… |
| [`cubesandbox-template-cache-encoding`](cubesandbox-template-cache-encoding/SKILL.md) | `kpbot-agentic-cubesandbox` | public | Cache the encoded CubeMaster template definition when repeated cache hits clone the same request through JSON |
| [`cubesandbox-template-create-bench`](cubesandbox-template-create-bench/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 当需要只测量从 Template 创建并删除沙箱的端到端延迟、并发分布和错误时使用 |
| [`sandbox-dirty-page-timeline-profile`](sandbox-dirty-page-timeline-profile/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 沙箱脏页快照（Dirty Page Snapshot）时序图采集与分析——在脏页量扫描基准 （examples/snapshot-rollback-clone/bench_snapshot_dirty.py，每档位向 guest /dev/… |
| [`sandbox-profile-evidence-collect`](sandbox-profile-evidence-collect/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 围绕调用方给定的 CubeSandbox 外部 workload 采集一次创建性能证据 |
| [`sandbox-profile-report`](sandbox-profile-report/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 直接复用既有 CubeSandbox analysis.json 生成多 sheet Excel、阶段/分批/Host 三类 PNG 和 report-manifest.json |
| [`sandbox-rollback-timeline-profile`](sandbox-rollback-timeline-profile/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 沙箱回滚（Rollback）时序图采集与分析——在并发回滚的基准测试过程中，通过对 Cubelet/CubeShim/CubeMaster/CubeAPI 各组件日志做前后偏移切割提取增量，解析每个回滚请求在各子阶段（Rollback AP… |
| [`sandbox-stage-latency-analyze`](sandbox-stage-latency-analyze/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 将 CubeSandbox evidence 与 startup-latency 结果解析为 Cubelet/Shim/CubeMaster 阶段统计、CreateContainer 详细子阶段和父子拓扑 |
| [`sandbox-timeline-profile`](sandbox-timeline-profile/SKILL.md) | `kpbot-agentic-cubesandbox` | public | CubeSandbox 创建性能剖析的一键 Workflow、路由与共享实现 |
| [`sandbox-timeline-svg-render`](sandbox-timeline-svg-render/SKILL.md) | `kpbot-agentic-cubesandbox` | public | 直接消费 sandbox-stage-latency-analyze 的 analysis.json 与 stage-latency.csv，渲染 Gantt 风格嵌套 timeline.svg 和渲染元数据 |
<!-- END GENERATED:members -->

## 子领域说明

面向 CubeSandbox 微虚拟机沙箱的端到端全栈能力，统一收口在单一产品插件内：

- **单机部署与验收**：`cubesandbox-deployment`、`cubesandbox-deployment-preflight`、`cubesandbox-single-node-install`、`cubesandbox-deployment-verify`；
- **生命周期基准压测**：测量协议 `cubesandbox-bench-protocol`、29 档一键总入口 `cubesandbox-lifecycle-bench`，以及只读预检、NUMA/TAP 准备、Template 创建、密度、快照制作/恢复、脏页、回滚、克隆、暂停/恢复共 10 个单项压测入口；
- **组件日志阶段时序剖析**：`sandbox-timeline-profile`、`sandbox-profile-evidence-collect`、`sandbox-stage-latency-analyze`、`sandbox-timeline-svg-render`、`sandbox-profile-report`、`sandbox-dirty-page-timeline-profile`、`sandbox-rollback-timeline-profile`；
- **创建与恢复关键路径源码优化**：多机制组合消融总入口 `cubesandbox-create-optimize`，以及 CubeMaster 元数据缓存/单飞/异步 spec 编码、Cubelet rootfs 影子预派生池/批量 fsync 与 VMM/Guest 预连接及 runtime 复用共 17 个代码优化技能。

### Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/agentic-infra/cubesandbox/**`
