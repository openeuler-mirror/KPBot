# 宿主机线程热点、指令构成与集群遥测采集（profiling-observability 子领域）

vLLM 宿主机关键线程 perf 用户态热点与内核态高占比归因、DynamoRIO 单 step 指令类型构成采集、KVC 引擎/存储日志与 RoCE 网卡驱动计数器远程采集，以及全核 htop 与 NUMA lmbench 带宽子技能。

- 发布插件：`kpbot-prof-host-observability`（Claude Code：`/plugin install kpbot-prof-host-observability@kpbot-marketplace`；install.sh：`--plugins kpbot-prof-host-observability`）
- 所属领域：[Profiling 采集与分析域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`kptools-htop-all-cpu-meters`](kptools-htop-all-cpu-meters/SKILL.md) | `app-tuner` | internal（随父技能 `kpbot-app-tuner` 所在的 `app-tuner` 发布） | 当需要用 htop 查看所有逻辑 CPU 的实时使用率，并要把用户 htoprc 的左右 CPU 仪表改为 LeftCPUs4/RightCPUs4 时使用 |
| [`kptools-kvc-engine-log-collect`](kptools-kvc-engine-log-collect/SKILL.md) | `kpbot-prof-host-observability` | public | KVC 测试的引擎与存储层日志定向收集与打包（SSH 远程驱动：本机起命令，收远端 P/D 宿主机，tar.gz 回传本地） |
| [`kptools-kvc-roce-counter-poll`](kptools-kvc-roce-counter-poll/SKILL.md) | `kpbot-prof-host-observability` | public | 在 P/D 机器上按芯片轮询 RoCE 驱动级计数器（tx/rx octets、packets、PFC、错包），产出差分就绪的 chip CSV |
| [`kptools-numa-lmbench-bandwidth`](kptools-numa-lmbench-bandwidth/SKILL.md) | `app-tuner` | internal（随父技能 `kpbot-app-tuner` 所在的 `app-tuner` 发布） | 当怀疑服务器内存或 NUMA 本地访问异常，需要对指定 NUMA 节点执行有界 lmbench bw_mem rd/wr 带宽压测时使用 |
| [`kptools-vllm-kernel-analysis`](kptools-vllm-kernel-analysis/SKILL.md) | `kpbot-prof-host-observability` | public | 分析 vLLM 场景下指定线程的内核态占比为什么高：从带调用栈的 perf.data 中按 TID 过滤目标线程（acl_thread、VLLM::EngineCor、DPCoordinator、Worker、release_thread、… |
| [`kptools-vllm-step-insn-mix`](kptools-vllm-step-insn-mix/SKILL.md) | `kpbot-prof-host-observability` | public | 采集 vLLM / vLLM-Ascend 单个 engine step 的宿主机（host CPU）指令类型构成（五类 dp-gpr / ld-st / br / asimd / scalar-fp），基于 DynamoRIO app 模… |
| [`kptools-vllm-thread-hotspots`](kptools-vllm-thread-hotspots/SKILL.md) | `kpbot-prof-host-observability` | public | 从带调用栈的 perf.data 中提取 vLLM 关键线程的热点，输出两份扁平 txt 报告： 热点函数（--sort symbol）和热点库（--sort dso），均使用 -g none --no-children， 并按目标线程过滤… |
<!-- END GENERATED:members -->

## 子领域说明

聚焦鲲鹏/ARM 宿主机侧与集群网络侧的可观测采集与热点分析：覆盖 vLLM 关键线程的 `perf.data` 用户态热点与内核态调用链归因、单 engine step 的 DynamoRIO 指令混合比统计、P/D 节点引擎日志与 RoCE 计数器轮询采集。内部子技能 `kptools-htop-all-cpu-meters` 与 `kptools-numa-lmbench-bandwidth` 供主调优工作流调用。

### Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/profiling-observability/host-observability/**`
