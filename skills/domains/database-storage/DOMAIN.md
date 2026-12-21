# 数据库与存储域

MySQL / MariaDB / OceanBase / PostgreSQL 系 / NebulaGraph、RocksDB、Redis 协议族 KV、ClickHouse、Doris、Ceph、3FS、Lustre（领域范围见 [仓库结构与技能规范 §4](../../../docs/governance/repo-structure.md)）。

本域已按子领域拆分（[仓库结构 §1.2](../../../docs/governance/repo-structure.md)）：**每个子领域是一个目录、一个可单独安装的插件，也是一个负责人边界**。子领域在 [`domain.yaml`](domain.yaml) 中登记（插件名、范围、owners），各子领域目录下的 `DOMAIN.md` 记录其成员、域内路由与验收口径。技能一律按名引用，安装后与其他技能平铺同级。

## 子领域

<!-- BEGIN GENERATED:subdomains (tools/build_domain_docs.py) -->
| 子领域 | 目录 | 插件 | 技能数 | 范围 |
|---|---|---|---|---|
| [MySQL](mysql/DOMAIN.md) | `mysql/` | `kpbot-db-mysql` | 11 | MySQL 8.0（兼容 Percona Server）的架构、物理机/容器/虚机部署、热点分析、配置/OS/源码优化与验证 |
| [MariaDB](mariadb/DOMAIN.md) | `mariadb/` | `kpbot-db-mariadb` | 5 | MariaDB 10.11（兼容 10.3）的架构、构建部署、热点分析、性能优化与验证 |
| [OceanBase](oceanbase/DOMAIN.md) | `oceanbase/` | `kpbot-db-oceanbase` | 5 | OceanBase CE 4.3 的架构、构建部署、热点分析、性能优化与验证 |
| [PostgreSQL](postgresql/DOMAIN.md) | `postgresql/` | `kpbot-db-postgresql` | 5 | PostgreSQL 17/18 的架构、源码构建部署、热点分析、性能优化与验证 |
| [pgGraph](pggraph/DOMAIN.md) | `pggraph/` | `kpbot-db-pggraph` | 5 | pgGraph（PostgreSQL 的 Rust/pgrx 图扩展）的架构、构建部署、热点分析、性能优化与验证 |
| [NebulaGraph](nebula/DOMAIN.md) | `nebula/` | `kpbot-db-nebula` | 5 | NebulaGraph 3.8 的架构、构建部署、热点分析、性能优化与验证 |
| [RocksDB](rocksdb/DOMAIN.md) | `rocksdb/` | `kpbot-db-rocksdb` | 7 | RocksDB 嵌入式 KV 引擎的基线部署与测试、瓶颈诊断，以及 CRC 与内存分配热点优化 |
| [Redis 与 Kvrocks](redis/DOMAIN.md) | `redis/` | `kpbot-db-redis` | 8 | Redis 与 Kvrocks 派生 KV 服务（Redis 协议族）的部署、架构、热点分析、性能优化、YCSB 验证与接口微基准 |
| [Ceph](ceph/DOMAIN.md) | `ceph/` | `kpbot-storage-ceph` | 11 | Ceph 块/文件/对象存储的源码编译、安装、部署、扩容与参数调优 |
| [并行文件系统（3FS / Lustre）](parallel-fs/DOMAIN.md) | `parallel-fs/` | `kpbot-storage-parallel-fs` | 4 | DeepSeek 3FS 与 Lustre 并行文件系统的部署、参数调优与热点代码优化 |
| [OLAP 分析引擎](olap/DOMAIN.md) | `olap/` | `kpbot-db-olap` | 6 | ClickHouse 与 Apache Doris 的部署、环境检查与有界只读基准 |

整域安装用 bundle 插件 `kpbot-database-storage`（依赖上表全部插件，本身不含技能）。
<!-- END GENERATED:subdomains -->

## 安装

- 单个子领域：Claude Code 用 `/plugin install <插件>@kpbot-marketplace`；install.sh 用 `bash install.sh project <claude|opencode|codex|dsh> --plugins <插件>[,<插件>...]`。插件声明的依赖会一并安装。
- 整个领域：安装 bundle 插件 `kpbot-database-storage`。
- 不带 `--plugins` 时，安装器仍安装全部插件（含本域全部子领域），行为与拆分前一致。
- 两个内部子技能 `ceph-optimization`、`database-workload-analysis` 的目录分别在 `ceph/`、`mysql/`，由对应子领域负责人维护，但随父技能 `kpbot-app-tuner` 所在的 `app-tuner` 包发布，保证编排器总能派发它们。

## 目录约定

- 领域根目录只放 `domain.yaml`、`DOMAIN.md` 与已登记的子领域目录；子领域目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（`tools/validate_catalog.py` R10）。
- 新增技能：放进对应子领域目录，`skill.yaml` 声明 `domain: database-storage`、`subdomain: <子领域>`、`package: <子领域插件>`（R11）；正文按名提到的其他插件的技能写进 `requires`（硬依赖，安装时一并装上）或 `suggests`（软依赖，运行时提示）（R12）。
- 新增子领域：新建目录、目录下的 `DOMAIN.md`（含 `<!-- BEGIN GENERATED:members -->` 生成区块）与 `.claude-plugin/plugin.json`，在 `domain.yaml` 登记，再依次运行 `tools/build_catalog.py`、`tools/build_domain_docs.py`、`tools/build_claude_plugins.py`。
- 用例镜像的构建上下文取 `skills/`，路径以 `domains/database-storage/<子领域>/<skill>/` 为前缀。
- 成员表与子领域索引由 `tools/build_domain_docs.py` 生成，不手改；手写内容放在生成区块之外。

## 准入判据

新增成员须满足：结论落在**存储引擎或存储服务自身机制**上（LSM/cache/compaction/副本与一致性、SQL 执行与事务、存储集群的部署与参数），且带可复现的基线口径（数据集规模、读写比例、SLA 目标）；落在系统栈或业务代码的，去对应域。

构建/部署类成员另须满足：构建动作可重建、产物可清理（附产物清单与清理路径），写入/部署类操作必须附回退方案与现场证据留存口径。纯只读体检类成员按各自目标系统定义验收口径，具体口径见各子领域 `DOMAIN.md`，不跨族套用基线。

## 与其他领域的边界

- 图数据库客户端与服务端读路径的四个分层杠杆 `graph-server-flamegraph`、`graph-store-readpath-patch`、`bolt-decode-offload`、`temporal-hydration-offload` 是 `agent-memory-optimize` 链路（L2/L3/L5）的组成部分，已迁到 [agent-memory 域](../agent-memory/DOMAIN.md)。
- 系统存储栈（块层调度、文件系统挂载、NVMe 多队列与 IRQ 亲和、页缓存回写、io_uring/libaio）归 [os-system-tuning 域](../os-system-tuning/DOMAIN.md) 与 `code-optimizer` 的对应技能；业务代码的存储访问模式归 `code-optimizer`。

## 附：code-optimizer 侧原 storage/ 分组文档（占位，写于本域尚无成员时）

块设备 / 文件系统 / NVMe / 分布式存储与对象存储这一层的性能优化技能归属地。原文"没有存储专项 skill / 均不搬"的结论已作废：存储类成员（Ceph、Lustre、3FS、RocksDB 等）均已迁入本域并按子领域存放。

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 子领域 | 发布插件 | description 首句 |
|---|---|---|---|
| [`3fs-deployment-installation`](parallel-fs/3fs-deployment-installation/SKILL.md) | 并行文件系统（3FS / Lustre） | `kpbot-storage-parallel-fs` | 鲲鹏平台（aarch64，920 实测）/ openEuler 24.03 上 DeepSeek 3FS (hf3fs) 分布式存储的部署安装与 日常变更：全集群组件部署（mgmtd / meta / storage / FUSE / Cl… |
| [`3fs-hotspot-code-optimization`](parallel-fs/3fs-hotspot-code-optimization/SKILL.md) | 并行文件系统（3FS / Lustre） | `kpbot-storage-parallel-fs` | 3FS 热点识别与代码级优化：对 DeepSeek 3FS 分布式存储（storage_main / meta_main / hf3fs_fuse_main）的性能热点与慢点，提供火焰图与 ClickHouse 写路径耗时取证、天花板归因、… |
| [`3fs-parameter-tuning`](parallel-fs/3fs-parameter-tuning/SKILL.md) | 并行文件系统（3FS / Lustre） | `kpbot-storage-parallel-fs` | 3FS 分布式存储集群参数调优：覆盖 storage/FUSE/meta/mgmtd 配置项（sync_when_write、 enableChecksum、traffic_control 等）、拓扑与数据放置（副本数、chain tabl… |
| [`ceph-ansible-deployment`](ceph/ceph-ansible-deployment/SKILL.md) | Ceph | `kpbot-storage-ceph` | 鲲鹏平台 Ceph ceph-ansible 部署全链路（CentOS 7.6 / openEuler 20.03，Ansible 2.9.0 + ceph-ansible stable-4.0）：部署环境配置、安装 ceph-ansibl… |
| [`ceph-block-expansion`](ceph/ceph-block-expansion/SKILL.md) | Ceph | `kpbot-storage-ceph` | 鲲鹏平台 Ceph 块存储扩容 SOP：鲲鹏节点加入既有 x86 集群（扩容基线 Ceph 12.2.11 + ceph-deploy 2.0.1，CentOS 7.6/RHEL 7.5） |
| [`ceph-block-storage-deployment`](ceph/ceph-block-storage-deployment/SKILL.md) | Ceph | `kpbot-storage-ceph` | 鲲鹏平台 Ceph 块存储手工部署 SOP（CentOS 7.6 / openEuler 20.03&22.03，ceph-deploy 2.0.1/2.1.0， Ceph 14.2.8/16.2.7）：镜像源配置与 ceph-deploy… |
| [`ceph-build`](ceph/ceph-build/SKILL.md) | Ceph | `kpbot-storage-ceph` | 鲲鹏平台 Ceph 14.2.8 源码编译 SOP：CentOS 7.6 / openEuler 20.03&22.03 三条编译路径的依赖 环境、openEuler 22.03 路径的 isa-l 升级与 22.03_adaptation… |
| [`ceph-file-expansion`](ceph/ceph-file-expansion/SKILL.md) | Ceph | `kpbot-storage-ceph` | 鲲鹏平台 Ceph 文件存储扩容 SOP：鲲鹏节点加入既有 x86 集群（扩容基线 Ceph 12.2.11 + ceph-deploy 2.0.1，CentOS 7.6/RHEL 7.5） |
| [`ceph-file-storage-deployment`](ceph/ceph-file-storage-deployment/SKILL.md) | Ceph | `kpbot-storage-ceph` | 鲲鹏平台 Ceph 文件存储手工部署 SOP（CentOS 7.6 / openEuler 20.03&22.03，ceph-deploy 2.0.1/2.1.0，Ceph 14.2.8/16.2.7）：镜像源配置与 ceph-deploy… |
| [`ceph-install`](ceph/ceph-install/SKILL.md) | Ceph | `kpbot-storage-ceph` | 鲲鹏平台 Ceph 16.2.7 repo 安装 SOP：openEuler 22.03 上基于系统镜像源（已集成 Ceph 16.2.7 Pacific）的本地源/在线源两种安装路径——备份 openEuler.repo、挂载 openE… |
| [`ceph-object-expansion`](ceph/ceph-object-expansion/SKILL.md) | Ceph | `kpbot-storage-ceph` | 鲲鹏平台 Ceph 对象存储扩容 SOP：鲲鹏节点加入既有 x86 集群（扩容基线 Ceph 12.2.11 + ceph-deploy 2.0.1，CentOS 7.6/RHEL 7.5） |
| [`ceph-object-storage-deployment`](ceph/ceph-object-storage-deployment/SKILL.md) | Ceph | `kpbot-storage-ceph` | 鲲鹏平台 Ceph 对象存储 RGW 部署双路径：路径一 ceph-deploy（CentOS 7.6 / openEuler 20.03&22.03，Ceph 14.2.8/16.2.7，civetweb 多实例：存储池 crush ru… |
| [`ceph-optimization`](ceph/ceph-optimization/SKILL.md) | Ceph | `app-tuner` | 针对 Ceph 存储集群（RBD 块存储 / RGW 对象存储 / CephFS 文件存储）的系统级与集群级调优体检，输出调优候选动作或已达标结论 |
| [`ceph-parameter-tuning`](ceph/ceph-parameter-tuning/SKILL.md) | Ceph | `kpbot-storage-ceph` | Ceph 存储集群参数调优：OS 系统层（vm.swappiness/MTU/pid_max/file_max/read_ahead/IO 调度器/ nr_requests）、Ceph 配置层（ceph.conf 全量参数：副本/PG 阈值… |
| [`clickhouse-deployment-benchmark`](olap/clickhouse-deployment-benchmark/SKILL.md) | OLAP 分析引擎 | `kpbot-db-olap` | 部署或验证 ClickHouse，运行连接检查、正确性验证与可复现的性能基准 |
| [`database-workload-analysis`](mysql/database-workload-analysis/SKILL.md) | MySQL | `app-tuner` | 用于数据库或数据库驱动型工作负载的专项分析子 skill，当前提供数据库通用框架与 MySQL/InnoDB 示例，帮助判断数据库内部状态是否足以解释当前瓶颈 |
| [`doris-deployment-benchmark`](olap/doris-deployment-benchmark/SKILL.md) | OLAP 分析引擎 | `kpbot-db-olap` | 部署或验证 Apache Doris，运行健康检查、正确性验证与可复现的性能基准 |
| [`interface-microbench-suite`](redis/interface-microbench-suite/SKILL.md) | Redis 与 Kvrocks | `kpbot-db-redis` | 在 libevent 源码树内接入并运行 5 个按 Kvrocks 真实 RESP 负载构造的 C 库接口微基准 （evbuffer_add / evbuffer_readln / evbuffer_drain / bufferevent_… |
| [`kptools-clickhouse-benchmark`](olap/kptools-clickhouse-benchmark/SKILL.md) | OLAP 分析引擎 | `kpbot-db-olap` | 当需要对已有 ClickHouse 服务执行有界、可复现的合成 SELECT 只读基准时使用 |
| [`kptools-clickhouse-environment-check`](olap/kptools-clickhouse-environment-check/SKILL.md) | OLAP 分析引擎 | `kpbot-db-olap` | 当需要在 ClickHouse 基准测试前只读检查已有安装、非默认端点、认证、版本接口和必要资源时使用 |
| [`kptools-doris-benchmark`](olap/kptools-doris-benchmark/SKILL.md) | OLAP 分析引擎 | `kpbot-db-olap` | 当用户要求对已有 Doris 实例实际运行有界、只读 SELECT 合成查询测量，采集多轮客户端往返时延、吞吐和精确结果计数时使用 |
| [`kptools-doris-environment-check`](olap/kptools-doris-environment-check/SKILL.md) | OLAP 分析引擎 | `kpbot-db-olap` | 当用户要求在 Doris 查询基准前只读检查已有实例、MySQL 客户端、非默认 FE 端点、认证、版本或 FE/BE 前置条件时使用 |
| [`kv-service-architecture`](redis/kv-service-architecture/SKILL.md) | Redis 与 Kvrocks | `kpbot-db-redis` | KV 服务（XBase = Apache Kvrocks 派生的 proxy + datanode 双角色，客户端走 Redis RESP）的 进程/线程架构、请求与响应链路、代理层与存储层职责切分、瓶颈分层判据、配置与容量配比 知识库（只… |
| [`kv-service-build-deployment`](redis/kv-service-build-deployment/SKILL.md) | Redis 与 Kvrocks | `kpbot-db-redis` | KV 双角色服务（kvrocks fork：kvrocks-proxy + kvrocks-datanode）的可复现构建、部署与快照恢复： kvrocks 与本地 rocksdb/brpc 联编及构建噪声治理、aarch64/工具链条件化… |
| [`kv-service-hotspot-analysis`](redis/kv-service-hotspot-analysis/SKILL.md) | Redis 与 Kvrocks | `kpbot-db-redis` | KV 代理服务（kvrocks-proxy + kvrocks-datanode）的分层瓶颈归因与缓存一致性证据链： 进程→线程→函数→机制逐层下钻，用 self/cum 判断谁在等谁在算，六路观测 （mpstat/pidstat/perf… |
| [`kv-service-performance-optimization`](redis/kv-service-performance-optimization/SKILL.md) | Redis 与 Kvrocks | `kpbot-db-redis` | KV 代理服务（Kvrocks 派生 proxy + datanode 双角色）的性能优化 playbook：按“异步派发 → 完成队列交接 → worker-local 批处理 → accept 轮转 → 消 epoll_ctl → br… |
| [`kv-service-test-verification`](redis/kv-service-test-verification/SKILL.md) | Redis 与 Kvrocks | `kpbot-db-redis` | KV 服务（XBase proxy + datanode 双角色）YCSB 基线的执行、验收与归档：固定数据快照、 warmup（只采 CPU）与 formal（不采监控）相位、多 JVM HDR 直方图合并分位、运行有效性门禁 （操作总数… |
| [`lustre-deployment`](parallel-fs/lustre-deployment/SKILL.md) | 并行文件系统（3FS / Lustre） | `kpbot-storage-parallel-fs` | 鲲鹏平台 Lustre 2.13.0 集群文件系统部署 SOP（CentOS 8.0 aarch64）：服务端依赖安装与 SELinux permissive 配置、Lustre 2.13.0 源码准备（固定 commit 4e05f3b7… |
| [`mariadb-architecture`](mariadb/mariadb-architecture/SKILL.md) | MariaDB | `kpbot-db-mariadb` | MariaDB 10.11.16 源码架构与运行视图（只读知识库）：Server 层与存储引擎 handler 分层、 InnoDB/Aria/MyISAM/MyRocks/ColumnStore 的定位、连接与线程模型（one-threa… |
| [`mariadb-build-deployment`](mariadb/mariadb-build-deployment/SKILL.md) | MariaDB | `kpbot-db-mariadb` | MariaDB 10.11.16（兼容 10.3.x 案例）在鲲鹏/ARM64（aarch64）与 x86_64 上的编译、部署、 数据装载、备份恢复与升级回滚：三方依赖及各自作用、CMake 选项与 LSE/jemalloc 构建、 初始… |
| [`mariadb-hotspot-analysis`](mariadb/mariadb-hotspot-analysis/SKILL.md) | MariaDB | `kpbot-db-mariadb` | MariaDB 10.11.16（兼容 10.3.x 案例）的热点分析与 profiling：按场景（只读/点查/只写/ 非索引更新/TPC-C）采集 perf 火焰图、on/off-CPU、Topdown 微架构指标、pidstat/mp… |
| [`mariadb-performance-optimization`](mariadb/mariadb-performance-optimization/SKILL.md) | MariaDB | `kpbot-db-mariadb` | MariaDB 10.11.16（兼容 10.3.x 案例）性能优化：OS/虚拟化层（governor、THP/大页、 dirty_ratio/swappiness、IO 调度、grub、网卡中断与绑核、NUMA）、部署层（实例/绑核/ 内… |
| [`mariadb-test-verification`](mariadb/mariadb-test-verification/SKILL.md) | MariaDB | `kpbot-db-mariadb` | MariaDB 10.11.16（兼容 10.3.x 案例）的正确性与性能验证：构建验证、mysql-test-run（mtr） 单元/回归/suite、复制与 Galera 一致性、数据装载对账、mariabackup 可恢复性、sysb… |
| [`mysql-app-config-optimization`](mysql/mysql-app-config-optimization/SKILL.md) | MySQL | `kpbot-db-mysql` | MySQL my.cnf 场景化配置优化子技能：连接/表缓存/PS、Buffer Pool（大小/实例/chunk）、 redo/log buffer、binlog/durability（sync_binlog、flush_log_at_t… |
| [`mysql-architecture`](mysql/mysql-architecture/SKILL.md) | MySQL | `kpbot-db-mysql` | MySQL 8.0（8.0.25/8.0.28）源码架构与运行视图（只读知识库）：Server 层与 InnoDB 分层、 连接线程与后台线程模型、查询执行与写入提交全链路、MVCC/Read View、redo/binlog 两阶段与 g… |
| [`mysql-build-deployment`](mysql/mysql-build-deployment/SKILL.md) | MySQL | `kpbot-db-mysql` | MySQL 8.0（8.0.25/8.0.28，兼容 Percona Server 5.7/8.0）在鲲鹏/ARM64（aarch64）与 x86_64 Linux 上的依赖准备、源码编译、安装、初始化、基线配置、物理机单实例部署、验收、… |
| [`mysql-container-deployment`](mysql/mysql-container-deployment/SKILL.md) | MySQL | `kpbot-db-mysql` | MySQL 容器形态部署子技能（Kunpeng/aarch64 与 x86_64 Linux）：supermin 制作轻量镜像、 docker import、`docker run` 的 `--cpuset-cpus/--cpuset-me… |
| [`mysql-hotspot-analysis`](mysql/mysql-hotspot-analysis/SKILL.md) | MySQL | `kpbot-db-mysql` | MySQL 8.0 热点分析与 profiling：按场景（Point、只读、读写、只写）采集 perf 火焰图、 on/off-CPU、Topdown/PMU、`performance_schema` 等待、`SHOW ENGINE IN… |
| [`mysql-os-optimization`](mysql/mysql-os-optimization/SKILL.md) | MySQL | `kpbot-db-mysql` | MySQL 场景的 OS/固件相邻优化子技能（鲲鹏/ARM 与 x86 Linux）：关闭 irqbalance、网卡 buffer/coalesce/队列/hash、从目标网卡 sysfs 枚举并核实 IRQ 后写 smp_affinit… |
| [`mysql-performance-optimization`](mysql/mysql-performance-optimization/SKILL.md) | MySQL | `kpbot-db-mysql` | MySQL 8.0 性能优化（配置 + 编译 + 源码）：按瓶颈证据选择唯一杠杆，覆盖部署/绑核、 Buffer Pool/redo/binlog/IO/刷脏/线程/自旋/AHI、my.cnf 场景矩阵（Point/RO vs RW/WO、… |
| [`mysql-source-optimization`](mysql/mysql-source-optimization/SKILL.md) | MySQL | `kpbot-db-mysql` | MySQL 8.0 源码优化子技能：从 perf 热点到源码的挖掘方法、补丁实施与验证 |
| [`mysql-test-verification`](mysql/mysql-test-verification/SKILL.md) | MySQL | `kpbot-db-mysql` | MySQL 8.0 的正确性与性能验证：构建产物核对、MTR（mysql-test-run.pl 全量/单例/suite、 参数、失败定位、用例编写、debug sync、告警抑制、core 调试）、功能冒烟（DDL/DML/事务/ 隔离/… |
| [`mysql-vm-deployment`](mysql/mysql-vm-deployment/SKILL.md) | MySQL | `kpbot-db-mysql` | MySQL 虚机形态部署子技能（KVM/libvirt，Kunpeng/aarch64 与 x86_64）：宿主机依赖与网桥、 qcow2 镜像、libvirt XML（hugepages、numatune、vcpupin、emulator… |
| [`nebula-architecture`](nebula/nebula-architecture/SKILL.md) | NebulaGraph | `kpbot-db-nebula` | NebulaGraph 3.8.0 源码架构与运行视图（只读知识库）：三服务（metad / graphd / storaged） 职责、standalone 与分布式进程模型、查询/写入全链路、Thrift 服务与端口、MetaClien… |
| [`nebula-build-deployment`](nebula/nebula-build-deployment/SKILL.md) | NebulaGraph | `kpbot-db-nebula` | NebulaGraph 3.8.0 在鲲鹏/ARM64（aarch64）与 openEuler 上的编译、部署、数据导入、备份恢复 与版本切换：系统依赖与 third-party 3.3、jemalloc 5.3.1、CMake/Ninja… |
| [`nebula-hotspot-analysis`](nebula/nebula-hotspot-analysis/SKILL.md) | NebulaGraph | `kpbot-db-nebula` | NebulaGraph 3.8.0 热点分析与 profiling：按场景（Go1/Go2/Go3、FindShortestPath、Insert） 采集 perf 火焰图、on/off-CPU、Topdown 微架构指标、HTTP /st… |
| [`nebula-performance-optimization`](nebula/nebula-performance-optimization/SKILL.md) | NebulaGraph | `kpbot-db-nebula` | NebulaGraph 3.8.0 性能优化（配置 + 源码）：部署拓扑/实例数/绑核/分区、线程与队列、 RocksDB Block Cache/写缓冲/WAL/compaction、optimizer/MemoryTracker/日志、… |
| [`nebula-test-verification`](nebula/nebula-test-verification/SKILL.md) | NebulaGraph | `kpbot-db-nebula` | NebulaGraph 3.8.0 的正确性与性能验证：构建验证、ctest 单元测试、TCK/pytest-bdd、 nGQL 冒烟（GO/MATCH/LOOKUP/FETCH/GET SUBGRAPH/INSERT 回读/最短路径逐对比… |
| [`oceanbase-architecture`](oceanbase/oceanbase-architecture/SKILL.md) | OceanBase | `kpbot-db-oceanbase` | OceanBase CE 4.3.5 源码架构与运行视图（只读知识库）：obproxy 无状态转发、observer 单进程 多线程 + OMT 多租户、资源单元/租户/Zone、Paxos/PALF 与三副本、LS 与分区、LSM-Tre… |
| [`oceanbase-build-deployment`](oceanbase/oceanbase-build-deployment/SKILL.md) | OceanBase | `kpbot-db-oceanbase` | OceanBase CE 4.3.5 在鲲鹏/ARM64 与 x86_64 上的编译、部署、租户创建、验收与运维： clang/LLVM 工具链与 deps/init 三方依赖（protobuf、boost、isa-l、openssl、li… |
| [`oceanbase-hotspot-analysis`](oceanbase/oceanbase-hotspot-analysis/SKILL.md) | OceanBase | `kpbot-db-oceanbase` | OceanBase 热点分析与 profiling：按场景（write_only、read_only、point_select、insert、 update、交易类业务模型）采集 perf/火焰图、on/off-CPU、Topdown/PM… |
| [`oceanbase-performance-optimization`](oceanbase/oceanbase-performance-optimization/SKILL.md) | OceanBase | `kpbot-db-oceanbase` | OceanBase 性能优化（OS/部署 + 配置 + 编译 + 源码）：cgroup 绑 NUMA 与 1NPS、numa_distance/ node_reclaim_distance、migratepages、grub（nohz/id… |
| [`oceanbase-test-verification`](oceanbase/oceanbase-test-verification/SKILL.md) | OceanBase | `kpbot-db-oceanbase` | OceanBase 的正确性与性能验证：编译/部署验收、DBA 视图与 GV$ 指标核对、SQL 冒烟 （计数/抽样/写回读/事务/主副本）、sysbench 1.0.20 五场景（write_only、read_only、 point_s… |
| [`pggraph-architecture`](pggraph/pggraph-architecture/SKILL.md) | pgGraph | `kpbot-db-pggraph` | pgGraph 0.1.8（PostgreSQL 14–18 的 Rust/pgrx 图扩展）源码架构与运行视图（只读知识库）： “源表为真相、图为派生状态”的模型，pgrx 后端进程与 thread_local Engine，前向/反向… |
| [`pggraph-build-deployment`](pggraph/pggraph-build-deployment/SKILL.md) | pgGraph | `kpbot-db-pggraph` | pgGraph 0.1.8（PostgreSQL 14–18 的 Rust/pgrx 图扩展）在 aarch64/鲲鹏与 x86_64 Linux 上的 编译、安装、部署、数据导入与运维：Rust 1.96.0 + cargo-pgrx 0… |
| [`pggraph-hotspot-analysis`](pggraph/pggraph-hotspot-analysis/SKILL.md) | pgGraph | `kpbot-db-pggraph` | pgGraph 0.1.8 热点分析与 profiling：按查询场景（component_stats、1-hop/2-hop traverse、 search、shortest_path、GQL、build/load、并发吞吐）采集 pe… |
| [`pggraph-performance-optimization`](pggraph/pggraph-performance-optimization/SKILL.md) | pgGraph | `kpbot-db-pggraph` | pgGraph 0.1.8 性能优化（配置 + 编译 + 源码）：连接/并发与连接池、PostgreSQL shared_buffers/ work_mem/jit/synchronous_commit、csr_readonly vs mu… |
| [`pggraph-test-verification`](pggraph/pggraph-test-verification/SKILL.md) | pgGraph | `kpbot-db-pggraph` | pgGraph 0.1.8 的正确性与性能验证：pgrx `cargo pgrx test`/Rust 单测/Heavy 测试、最小冒烟 SQL、 LDBC SNB SF1 与 Panama 的 cold/warmup/hot 基准、多连接… |
| [`pgsql-architecture`](postgresql/pgsql-architecture/SKILL.md) | PostgreSQL | `kpbot-db-postgresql` | PostgreSQL 17/18（重点 17.5/18.3）源码架构与运行视图（只读知识库）：一连接一进程与 fork 共享内存语义、PostgresMain 命令循环与 epoll 等待、解析/计划缓存/执行器链路、 缓冲区管理器（Buf… |
| [`pgsql-build-deployment`](postgresql/pgsql-build-deployment/SKILL.md) | PostgreSQL | `kpbot-db-postgresql` | PostgreSQL 17/18 源码编译与部署：依赖预检、configure/make 安装布局（ARM aarch64/鲲鹏、 LTO/LSE/outline-atomics 编译选项）、contrib 扩展开发与安装（Makefile… |
| [`pgsql-hotspot-analysis`](postgresql/pgsql-hotspot-analysis/SKILL.md) | PostgreSQL | `kpbot-db-postgresql` | PostgreSQL 17/18 热点分析与 profiling：perf 火焰图（on-CPU，多 PID 逗号口径）与 LTO 帧名归因伪影、ARM PMU Topdown（IPC/Retiring/原子串行化/L3_Bound）、等待… |
| [`pgsql-performance-optimization`](postgresql/pgsql-performance-optimization/SKILL.md) | PostgreSQL | `kpbot-db-postgresql` | PostgreSQL 17/18 性能优化实施：GUC 调参（计划缓存 plan_cache_mode、提交链 commit_delay/synchronous_commit、bgwriter/checkpoint 组、autovacuum… |
| [`pgsql-test-verification`](postgresql/pgsql-test-verification/SKILL.md) | PostgreSQL | `kpbot-db-postgresql` | PostgreSQL 17/18 正确性与性能验证：只读 SQL 冒烟（版本/扩展/计数/等待事件，含 smoke_test.sh）、源码 ST/UT 测试（make check / check-world / src/test 的 iso… |
| [`redis-deploy`](redis/redis-deploy/SKILL.md) | Redis 与 Kvrocks | `kpbot-db-redis` | Redis 环境部署技能（Linux，aarch64/x86_64 通用） |
| [`redis-optimize`](redis/redis-optimize/SKILL.md) | Redis 与 Kvrocks | `kpbot-db-redis` | Redis 场景专属性能优化技能（鲲鹏/ARM 与 x86 Linux 通用） |
| [`rocksdb-bottleneck-analysis`](rocksdb/rocksdb-bottleneck-analysis/SKILL.md) | RocksDB | `kpbot-db-rocksdb` | 当 RocksDB 慢读慢写、P99 尾延迟、写停顿、compaction 抖动原因不明或用户要求热点分析时使用 |
| [`rocksdb-crc-optimization`](rocksdb/rocksdb-crc-optimization/SKILL.md) | RocksDB | `kpbot-db-rocksdb` | 当瓶颈定位到 CRC32C/校验热点，或用户要求 checksum 硬件加速、ISA-L/SVE2 选型、修复 RocksDB CRC 构建未启用硬件路径时使用 |
| [`rocksdb-deploy-baseline`](rocksdb/rocksdb-deploy-baseline/SKILL.md) | RocksDB | `kpbot-db-rocksdb` | 部署 RocksDB 单实例基线测试所需的依赖和构建产物 |
| [`rocksdb-perf-diagnostics`](rocksdb/rocksdb-perf-diagnostics/SKILL.md) | RocksDB | `kpbot-db-rocksdb` | 诊断并实际执行 RocksDB 性能优化 |
| [`rocksdb-tcmalloc-optimization`](rocksdb/rocksdb-tcmalloc-optimization/SKILL.md) | RocksDB | `kpbot-db-rocksdb` | 当瓶颈定位到 malloc/free 内存分配热点时使用 |
| [`rocksdb-test-baseline`](rocksdb/rocksdb-test-baseline/SKILL.md) | RocksDB | `kpbot-db-rocksdb` | 使用已部署的 RocksDB/YCSB 产物执行 RocksDB 单实例基线性能测试 |
| [`rocksdb-workflow-baseline`](rocksdb/rocksdb-workflow-baseline/SKILL.md) | RocksDB | `kpbot-db-rocksdb` | 总工作流：先调用 rocksdb-deploy-baseline 构建基线产物，再调用 rocksdb-test-baseline 完成 RocksDB 单实例基线性能测试 |
<!-- END GENERATED:members -->

## Review

- 领域与各子领域的 owners 登记在 [`domain.yaml`](domain.yaml)（待指派，填写 GitCode 用户名）；子领域目录内的改动由该子领域 owners 评审。
- 评审范围：`skills/domains/database-storage/**`
