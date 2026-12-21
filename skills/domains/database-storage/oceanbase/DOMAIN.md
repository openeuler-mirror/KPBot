# OceanBase（database-storage 子领域）

OceanBase CE 4.3 的架构、构建部署、热点分析、性能优化与验证。

- 发布插件：`kpbot-db-oceanbase`（Claude Code：`/plugin install kpbot-db-oceanbase@kpbot-marketplace`；install.sh：`--plugins kpbot-db-oceanbase`）
- 所属领域：[数据库与存储域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`oceanbase-architecture`](oceanbase-architecture/SKILL.md) | `kpbot-db-oceanbase` | public | OceanBase CE 4.3.5 源码架构与运行视图（只读知识库）：obproxy 无状态转发、observer 单进程 多线程 + OMT 多租户、资源单元/租户/Zone、Paxos/PALF 与三副本、LS 与分区、LSM-Tre… |
| [`oceanbase-build-deployment`](oceanbase-build-deployment/SKILL.md) | `kpbot-db-oceanbase` | public | OceanBase CE 4.3.5 在鲲鹏/ARM64 与 x86_64 上的编译、部署、租户创建、验收与运维： clang/LLVM 工具链与 deps/init 三方依赖（protobuf、boost、isa-l、openssl、li… |
| [`oceanbase-hotspot-analysis`](oceanbase-hotspot-analysis/SKILL.md) | `kpbot-db-oceanbase` | public | OceanBase 热点分析与 profiling：按场景（write_only、read_only、point_select、insert、 update、交易类业务模型）采集 perf/火焰图、on/off-CPU、Topdown/PM… |
| [`oceanbase-performance-optimization`](oceanbase-performance-optimization/SKILL.md) | `kpbot-db-oceanbase` | public | OceanBase 性能优化（OS/部署 + 配置 + 编译 + 源码）：cgroup 绑 NUMA 与 1NPS、numa_distance/ node_reclaim_distance、migratepages、grub（nohz/id… |
| [`oceanbase-test-verification`](oceanbase-test-verification/SKILL.md) | `kpbot-db-oceanbase` | public | OceanBase 的正确性与性能验证：编译/部署验收、DBA 视图与 GV$ 指标核对、SQL 冒烟 （计数/抽样/写回读/事务/主副本）、sysbench 1.0.20 五场景（write_only、read_only、 point_s… |
<!-- END GENERATED:members -->

## 子域说明（原 `oceanbase-optimize/` 分组文档，按原文保留）

> 以下为迁入前分组文档原文，标题降一级；成员与发布插件以上方生成的成员表为准。

OceanBase CE 4.3.5（源码树 4.3.5_CE_BP5_HF2）从**架构理解 → 编译部署 → 正确性/性能验证 → 热点归因 →
OS/配置/编译/源码优化**的完整调优链路。五个成员各自独立可调用，组合起来覆盖一次完整的
OceanBase 性能优化闭环。

> `oceanbase-optimize/` 本身是源码树中的领域分组，不是独立 skill；安装时五个成员会被
> 平铺到 `<tool>/skills/<skill-name>/`，由 Claude Code / OpenCode 一层发现。

#### 成员

| Skill | 职责 | 典型入口 |
|-------|------|---------|
| [`oceanbase-architecture`](oceanbase-architecture/SKILL.md) | 源码架构与运行视图的只读知识库：obproxy 无状态转发、observer 单进程多线程 + OMT 多租户、资源单元/租户/Zone、Paxos/PALF 三副本、LS 与分区、LSM-Tree（MemTable + mini/minor/major SSTable）与转储合并、SQL 解析/改写/优化/执行全链路、DML → MemTable → Redo → 2PC、五层内存与分配器、TG 线程组（sql_nio/worker/ApplySrv/ReplaySrv）、锁与事务、参数地图、关键源码路径 | “这条 SQL 怎么走到 MemTable”“LSM 怎么转储合并”“线程组怎么划分” |
| [`oceanbase-build-deployment`](oceanbase-build-deployment/SKILL.md) | clang/LLVM 工具链与 deps/init 三方依赖、build.sh 模式（release/perf/rpm；LTO、AutoFDO、HOTFUNC、BOLT、LSE/NOLSE）、mydeploy install.cfg 与 cluster_install.sh、单机/三副本部署、租户与资源单元（primary_zone/locality）、NUMA/cgroup/绑核、OS 基线（THP、swap、sysctl、64K 页、nf_conntrack、sockmap）、验收、启停顺序、备份恢复、升级与回滚 | “从零部署”“建租户”“升级/回滚” |
| [`oceanbase-test-verification`](oceanbase-test-verification/SKILL.md) | 编译/部署验收、DBA 视图与 GV$ 指标核对、SQL 冒烟（计数/抽样/写回读/事务/主副本）、sysbench 1.0.20 五场景（write_only、read_only、point_select、insert、update_non_index）、交易类业务模型、32U/64U/128U 与单实例/多实例/三副本、obproxy 连接、指标口径（QPS/TPS、成功率、avg/P95/P99、CPU、客户端瓶颈）、A/B 同口径复测与噪声判定、结果归档 | “优化有没有效果”“功能有没有坏”“压测怎么跑” |
| [`oceanbase-hotspot-analysis`](oceanbase-hotspot-analysis/SKILL.md) | 按场景（write_only、read_only、point_select、insert、update、交易类业务模型）采集 perf/火焰图、on/off-CPU、Topdown/PMU、SPE topdelay、htop/pidstat/mpstat、obproxy 火焰图、GV$SYSSTAT 与线程状态视图、sockmap/eBPF；结合 sql_nio/worker/ApplySrv/ReplaySrv/冻结合并线程做归因，覆盖排序与字符比较、微块解码、DAS 归并、内存分配、锁与 KV Cache、redo/转储、跨 NUMA/跨 P、L3 Bound 等机制 | “慢在哪”“为什么 P99 高”“CPU 利用率为什么低” |
| [`oceanbase-performance-optimization`](oceanbase-performance-optimization/SKILL.md) | OS/部署（cgroup 绑 NUMA 与 1NPS、numa_distance/node_reclaim_distance、migratepages、grub nohz/idle=poll/kpti、nf_conntrack、64K 页、sockmap/SMC-D、uncore turbo、网卡中断与 VF、obproxy/sysbench 亲和）+ OB 配置（cpu/memory/net_thread_count、租户 Unit、freeze_trigger、memstore、限流、排序内存、审计）+ 编译（LLVM for openEuler、LSE/NOLSE、LTO/AutoFDO/HOTFUNC/BOLT/CSPGO、-mtune）+ 源码（ApplySrv 自适应线程、sql_nio-worker 多队列亲和、gettimeofday 消除、serialize/prefetch/false sharing）及其适用条件、风险与回滚 | “怎么调”“改哪里”“收益多少”“负收益怎么回滚” |

#### 域内路由

```
只想理解系统            → oceanbase-architecture
要从零装/建租户/升级     → oceanbase-build-deployment
要证明对/证明快         → oceanbase-test-verification
要知道慢在哪/为什么慢   → oceanbase-hotspot-analysis
要把证据变成改动        → oceanbase-performance-optimization
```

一次典型的优化闭环：

```
architecture（理解链路）
  → build-deployment（起环境、建租户、验收）
  → test-verification（基线 + 正确性门禁）
  → hotspot-analysis（定位瓶颈机制）
  → performance-optimization（单变量优化）
  → test-verification（同口径 A/B）
  → 保留或回滚
```

#### 与插件内其他 skill 的边界

| 问题 | 去哪里 |
|------|--------|
| 通用 OS governor/THP/大页/irqbalance/ulimit | `kpbot-app-tuner` 的 `os-optimization` |
| BIOS SMT/C-State/NUMA/内存频率 | `bios-optimization` |
| 网卡队列/RSS/RPS/中断 | `network-optimization` |
| CPU 绑核/NUMA 布局/线程亲和 | `cpu-affinity-optimization` |
| 通用 C/C++ 向量化/循环/汇编/微架构开发 | `kpbot-code-optimizer` |
| OceanBase 专属配置/编译选项/源码改动 | 本域 `oceanbase-performance-optimization` |
| 纯编译/部署/建租户/备份恢复 | 本域 `oceanbase-build-deployment` |
| 纯压测/正确性/A/B | 本域 `oceanbase-test-verification` |

#### 准入判据

新增成员须满足：

- 结论落在 **OceanBase 应用自身**（架构、部署、验证、热点、OS/配置/编译/源码优化），
  不是通用 OS/网络/编译理论。
- 有明确的输入/输出契约、停止条件、失败处理与回滚方式。
- 涉及变更的内容必须区分只读采集、dry-run、低风险在线变更、需重启变更、需重编译变更。
- 有可复现的验证入口（`evals/` 或 skill 内 `cases/`）。
- 只读知识库成员保持被动调用与无副作用（参见 `oceanbase-architecture`）。
