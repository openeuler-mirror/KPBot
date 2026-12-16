# 数据库与存储域

MySQL / MariaDB / PostgreSQL 系 / Nebula / OceanBase、RocksDB、ClickHouse、Doris（领域范围见 [仓库结构与技能规范 §4](../../../docs/repo-structure.md)）。本域目录由 `app-tuner` 与 `code-optimizer` 两个包中 `domain: database-storage` 的技能迁入而成；原先的 `storage/`、`mysql-optimize/` 等七个分组各有一份 `DOMAIN.md`，其正文作为子域说明按原文保留在文末（`bigdata/` 分组仍留有 `bigdata-stream` 领域的成员，其文档保留在原处）。技能一律按名引用，安装后与其他技能平铺同级。

## 成员

| Skill | 所属包 | 取自技能 frontmatter 的 description 首句 |
|---|---|---|
| [`3fs-deployment-installation`](3fs-deployment-installation/SKILL.md) | app-tuner | 鲲鹏平台（aarch64，920 实测）/ openEuler 24.03 上 DeepSeek 3FS (hf3fs) 分布式存储的部署安装与 日常变更：全集群组件部署（mgmtd / meta / storage / FUSE / ClickHouse / FoundationDB / monitor_collector）、3FS 与 USRBIO（hf3fs_usrbio.so）源码编译、chain table 与 target 创建、 部署验收、FUSE 客户端扩容、二进制滚动替换与回滚、admin_cli 日常运维（服务启停、配置下发、 chain/target 管理），配套部署前置检查与滚动替换脚本 |
| [`3fs-hotspot-code-optimization`](3fs-hotspot-code-optimization/SKILL.md) | code-optimizer | 3FS 热点识别与代码级优化：对 DeepSeek 3FS 分布式存储（storage_main / meta_main / hf3fs_fuse_main）的性能热点与慢点，提供火焰图与 ClickHouse 写路径耗时取证、天花板归因、 checksum/crc32c 实现选型、ABI 落地与二进制核验、in-situ 验收与回滚记账能力，配套火焰图采集、 RDMA 带宽监控、写路径耗时收集、裸盘 fdatasync 定界、crc32c 正确性/稳定性核验等 8 个脚本 |
| [`3fs-parameter-tuning`](3fs-parameter-tuning/SKILL.md) | app-tuner | 3FS 分布式存储集群参数调优：覆盖 storage/FUSE/meta/mgmtd 配置项（sync_when_write、 enableChecksum、traffic_control 等）、拓扑与数据放置（副本数、chain table、HEAD 分布）、 BIOS/NVMe 固件核对、ClickHouse 观测与 fio 标准压测的调优与 A/B 对比，产出可回滚的 变更记录与带证据的结论 |
| [`bolt-decode-offload`](bolt-decode-offload/SKILL.md) | code-optimizer | L2 解码下沉：用官方/社区已有的编译语言实现替换驱动层纯 Python 协议反序列化， 单项收益最大 |
| [`ceph-ansible-deployment`](ceph-ansible-deployment/SKILL.md) | app-tuner | 鲲鹏平台 Ceph ceph-ansible 部署全链路（CentOS 7.6 / openEuler 20.03，Ansible 2.9.0 + ceph-ansible stable-4.0）：部署环境配置、安装 ceph-ansible、块/文件/对象三场景 group_vars （all.yml ceph_conf_overrides、osds.yml 两种 OSD 定义）、部署集群（site.yml）、MON/OSD/MDS 扩容、purge 删除集群、repo 源压缩包制作 |
| [`ceph-block-expansion`](ceph-block-expansion/SKILL.md) | app-tuner | 鲲鹏平台 Ceph 块存储扩容 SOP：鲲鹏节点加入既有 x86 集群（扩容基线 Ceph 12.2.11 + ceph-deploy 2.0.1，CentOS 7.6/RHEL 7.5） |
| [`ceph-block-storage-deployment`](ceph-block-storage-deployment/SKILL.md) | app-tuner | 鲲鹏平台 Ceph 块存储手工部署 SOP（CentOS 7.6 / openEuler 20.03&22.03，ceph-deploy 2.0.1/2.1.0， Ceph 14.2.8/16.2.7）：镜像源配置与 ceph-deploy 适配（liboath、Ceph 镜像源、源码安装）、 系统配置七项（SMMU/防火墙/主机名/NTP/免密/SELINUX/umask）、部署前环境分析与配置、 MON/MGR/OSD 部署、存储池/块设备/映射使能（rbd）、常见问题五则、故障排除三则 |
| [`ceph-build`](ceph-build/SKILL.md) | app-tuner | 鲲鹏平台 Ceph 14.2.8 源码编译 SOP：CentOS 7.6 / openEuler 20.03&22.03 三条编译路径的依赖 环境、openEuler 22.03 路径的 isa-l 升级与 22.03_adaptation.patch 补丁、rpmdev-setuptree + rpmbuild -ba ceph.spec 编译、编译产物 local_ceph 本地源安装与 ceph -v 验证、故障排除三则 |
| [`ceph-file-expansion`](ceph-file-expansion/SKILL.md) | app-tuner | 鲲鹏平台 Ceph 文件存储扩容 SOP：鲲鹏节点加入既有 x86 集群（扩容基线 Ceph 12.2.11 + ceph-deploy 2.0.1，CentOS 7.6/RHEL 7.5） |
| [`ceph-file-storage-deployment`](ceph-file-storage-deployment/SKILL.md) | app-tuner | 鲲鹏平台 Ceph 文件存储手工部署 SOP（CentOS 7.6 / openEuler 20.03&22.03，ceph-deploy 2.0.1/2.1.0，Ceph 14.2.8/16.2.7）：镜像源配置与 ceph-deploy 适配、系统配置七项、节点本地源 同步与 MON/MGR/OSD/MDS 部署（ps -ef 过滤 ceph-mds 验证）、创建存储池和文件系统（ceph fs new， 元数据池在前数据池在后，fs_data 分配更多 pg）、客户机挂载（mount -t ceph，MON 默认端口 6789， stat -f 验证 type=ceph）、常见问题与故障排除三则 |
| [`ceph-install`](ceph-install/SKILL.md) | app-tuner | 鲲鹏平台 Ceph 16.2.7 repo 安装 SOP：openEuler 22.03 上基于系统镜像源（已集成 Ceph 16.2.7 Pacific）的本地源/在线源两种安装路径——备份 openEuler.repo、挂载 openEuler-22.03-LTS-SP4 iso 配 local.repo 或配置指向 repo.openeuler.org 的七段在线源、刷新 Yum 缓存、yum 安装并以 ceph -v 验证 |
| [`ceph-object-expansion`](ceph-object-expansion/SKILL.md) | app-tuner | 鲲鹏平台 Ceph 对象存储扩容 SOP：鲲鹏节点加入既有 x86 集群（扩容基线 Ceph 12.2.11 + ceph-deploy 2.0.1，CentOS 7.6/RHEL 7.5） |
| [`ceph-object-storage-deployment`](ceph-object-storage-deployment/SKILL.md) | app-tuner | 鲲鹏平台 Ceph 对象存储 RGW 部署双路径：路径一 ceph-deploy（CentOS 7.6 / openEuler 20.03&22.03，Ceph 14.2.8/16.2.7，civetweb 多实例：存储池 crush rule/EC、RGW 实例、 radosgw-admin 账户、压缩放置策略、常见问题与故障排除） |
| [`ceph-optimization`](ceph-optimization/SKILL.md) | app-tuner | 针对 Ceph 存储集群（RBD 块存储 / RGW 对象存储 / CephFS 文件存储）的系统级与集群级调优体检，输出调优候选动作或已达标结论（内部子技能，父技能 `kpbot-app-tuner`） |
| [`ceph-parameter-tuning`](ceph-parameter-tuning/SKILL.md) | app-tuner | Ceph 存储集群参数调优：OS 系统层（vm.swappiness/MTU/pid_max/file_max/read_ahead/IO 调度器/ nr_requests）、Ceph 配置层（ceph.conf 全量参数：副本/PG 阈值/debug 开关/throttle/rocksdb/ bluestore cache）、PG 分布与 balancer upmap、OSD NUMA 绑核 |
| [`clickhouse-deployment-benchmark`](clickhouse-deployment-benchmark/SKILL.md) | app-tuner | 部署或验证 ClickHouse，运行连接检查、正确性验证与可复现的性能基准 |
| [`database-workload-analysis`](database-workload-analysis/SKILL.md) | app-tuner | 用于数据库或数据库驱动型工作负载的专项分析子 skill，当前提供数据库通用框架与 MySQL/InnoDB 示例，帮助判断数据库内部状态是否足以解释当前瓶颈（内部子技能，父技能 `kpbot-app-tuner`） |
| [`doris-deployment-benchmark`](doris-deployment-benchmark/SKILL.md) | app-tuner | 部署或验证 Apache Doris，运行健康检查、正确性验证与可复现的性能基准 |
| [`graph-server-flamegraph`](graph-server-flamegraph/SKILL.md) | code-optimizer | 对图数据库/存储服务端做火焰图分析，按"每行必走"的通用例程区分解码、相似度计算与查询执行三类占比， 为服务端读路径补丁提供依据 |
| [`graph-store-readpath-patch`](graph-store-readpath-patch/SKILL.md) | code-optimizer | L5 服务端读路径补丁：在可重建的图库/存储引擎上，按火焰图对"每行必走"的解码与相似度例程做 快路径、记忆化与单遍就地，按累积版本管理并记录产物 md5 |
| [`interface-microbench-suite`](interface-microbench-suite/SKILL.md) | code-optimizer | 在 libevent 源码树内接入并运行 5 个按 Kvrocks 真实 RESP 负载构造的 C 库接口微基准 （evbuffer_add / evbuffer_readln / evbuffer_drain / bufferevent_readcb / bufferevent_writecb），统一以 ns/op 计分，按固定核与 NUMA、预热 + 5 轮串行采集， 报告离散度并给出基线与优化后的可比口径 |
| [`kptools-clickhouse-benchmark`](kptools-clickhouse-benchmark/SKILL.md) | app-tuner | 当需要对已有 ClickHouse 服务执行有界、可复现的合成 SELECT 只读基准时使用 |
| [`kptools-clickhouse-environment-check`](kptools-clickhouse-environment-check/SKILL.md) | app-tuner | 当需要在 ClickHouse 基准测试前只读检查已有安装、非默认端点、认证、版本接口和必要资源时使用 |
| [`kptools-doris-benchmark`](kptools-doris-benchmark/SKILL.md) | app-tuner | 当用户要求对已有 Doris 实例实际运行有界、只读 SELECT 合成查询测量，采集多轮客户端往返时延、吞吐和精确结果计数时使用 |
| [`kptools-doris-environment-check`](kptools-doris-environment-check/SKILL.md) | app-tuner | 当用户要求在 Doris 查询基准前只读检查已有实例、MySQL 客户端、非默认 FE 端点、认证、版本或 FE/BE 前置条件时使用 |
| [`kv-service-architecture`](kv-service-architecture/SKILL.md) | app-tuner | KV 服务（XBase = Apache Kvrocks 派生的 proxy + datanode 双角色，客户端走 Redis RESP）的 进程/线程架构、请求与响应链路、代理层与存储层职责切分、瓶颈分层判据、配置与容量配比 知识库（只读：不执行构建、采集、压测或优化） |
| [`kv-service-build-deployment`](kv-service-build-deployment/SKILL.md) | app-tuner | KV 双角色服务（kvrocks fork：kvrocks-proxy + kvrocks-datanode）的可复现构建、部署与快照恢复： kvrocks 与本地 rocksdb/brpc 联编及构建噪声治理、aarch64/工具链条件化、proxy 与 datanode 两份配置、 端口与目录规划、CPU/NUMA 绑核、启动顺序与就绪校验、start/stop/status/smoke 契约、 TCP 与 UDS 连接方式切换、固定数据快照恢复（确认变量/sha256/文件系统/reflink 复验）与常见失败排查 |
| [`kv-service-hotspot-analysis`](kv-service-hotspot-analysis/SKILL.md) | app-tuner | KV 代理服务（kvrocks-proxy + kvrocks-datanode）的分层瓶颈归因与缓存一致性证据链： 进程→线程→函数→机制逐层下钻，用 self/cum 判断谁在等谁在算，六路观测 （mpstat/pidstat/perf stat/on-CPU/off-CPU/sar）交叉验证，按 IPC/Memory Bound/ Store Bound/load share 与 L1/L2/LLC/DRAM 分层公式拆分 load stall，用 SPE memory level 与 c2c 共享 cacheline 证据确认 cacheline ownership 迁移，最后给出 算力/带宽/分配/IO 分型与可复验的证据边界 |
| [`kv-service-performance-optimization`](kv-service-performance-optimization/SKILL.md) | app-tuner | KV 代理服务（Kvrocks 派生 proxy + datanode 双角色）的性能优化 playbook：按“异步派发 → 完成队列交接 → worker-local 批处理 → accept 轮转 → 消 epoll_ctl → brpc 热路径”的顺序 选杠杆，给出每项的适用判据与不适用反例，并以单变量同口径 A/B、正确性/ASAN、旧阻塞栈 从采样中消失作为验收门禁，失败可按配置开关或单提交回退 |
| [`kv-service-test-verification`](kv-service-test-verification/SKILL.md) | app-tuner | KV 服务（XBase proxy + datanode 双角色）YCSB 基线的执行、验收与归档：固定数据快照、 warmup（只采 CPU）与 formal（不采监控）相位、多 JVM HDR 直方图合并分位、运行有效性门禁 （操作总数 / Return=OK / runtime / 日志错误签名 / 退出码 → valid + invalid_reasons）、 配置记录（配置元组 × 版本三元组 × N 轮结果 × CV × 证据目录）与 A/B 同口径噪声判定 |
| [`lustre-deployment`](lustre-deployment/SKILL.md) | app-tuner | 鲲鹏平台 Lustre 2.13.0 集群文件系统部署 SOP（CentOS 8.0 aarch64）：服务端依赖安装与 SELinux permissive 配置、Lustre 2.13.0 源码准备（固定 commit 4e05f3b7 的 snapshot 包）、 内核合入 Lustre 补丁（4.18-rhel8 series、IO 调度改 deadline、ext4 模块随内核安装、 SPEC 增加 Patch99995）与 kernel RPM 构建安装（rpmbuild -ba --target aarch64、 buildid=_lustre、uname -r 验证 4.18.0-80.11.2.el8_lustre.aarch64）、 ./configure --with-linux 后 make rpms 生成并安装 Lustre RPM、mkfs.lustre 创建 MGS/MDT 与两个 OST 并挂载 |
| [`mariadb-architecture`](mariadb-architecture/SKILL.md) | app-tuner | MariaDB 10.11.16 源码架构与运行视图（只读知识库）：Server 层与存储引擎 handler 分层、 InnoDB/Aria/MyISAM/MyRocks/ColumnStore 的定位、连接与线程模型（one-thread-per-connection 与 pool-of-threads）、SQL 解析→优化器→执行器→handler→InnoDB 的查询链路、redo/binlog 两阶段提交与组提交、MVCC/undo/purge、行锁/MDL 与 rw_lock/srw_lock/sux_lock、buffer pool/ doublewrite/adaptive hash、change buffer（10.11 默认 none、10.9 起弃用、11.0 移除）、内存与文件布局、参数地图、关键源码路径 |
| [`mariadb-build-deployment`](mariadb-build-deployment/SKILL.md) | app-tuner | MariaDB 10.11.16（兼容 10.3.x 案例）在鲲鹏/ARM64（aarch64）与 x86_64 上的编译、部署、 数据装载、备份恢复与升级回滚：三方依赖及各自作用、CMake 选项与 LSE/jemalloc 构建、 初始化与 systemd/多实例、NUMA 绑核与大页、端口与目录规划、配置模板、TPC-C 数据装载、 验收检查、mariabackup 全量备份/恢复、二进制滚动替换与回滚 |
| [`mariadb-hotspot-analysis`](mariadb-hotspot-analysis/SKILL.md) | app-tuner | MariaDB 10.11.16（兼容 10.3.x 案例）的热点分析与 profiling：按场景（只读/点查/只写/ 非索引更新/TPC-C）采集 perf 火焰图、on/off-CPU、Topdown 微架构指标、pidstat/mpstat/ iostat，结合连接线程/线程池与 InnoDB 后台线程做归因 |
| [`mariadb-performance-optimization`](mariadb-performance-optimization/SKILL.md) | app-tuner | MariaDB 10.11.16（兼容 10.3.x 案例）性能优化：OS/虚拟化层（governor、THP/大页、 dirty_ratio/swappiness、IO 调度、grub、网卡中断与绑核、NUMA）、部署层（实例/绑核/ 内存交错）、配置层（buffer pool/redo/flush_method/io_capacity/doublewrite/线程与表缓存/ Aria/binlog 组提交/优化器开关）、编译与三方库（LSE、jemalloc、tcmalloc、-march、LTO/PGO）、 源码层（伪共享 padding、顺序锁、lock_word 拆分、NUMA interleave node mask、cache-miss） 及其实测影响、适用条件、版本差异、风险与回滚 |
| [`mariadb-test-verification`](mariadb-test-verification/SKILL.md) | app-tuner | MariaDB 10.11.16（兼容 10.3.x 案例）的正确性与性能验证：构建验证、mysql-test-run（mtr） 单元/回归/suite、复制与 Galera 一致性、数据装载对账、mariabackup 可恢复性、sysbench 场景（oltp_read_only/point_select/write_only/update_non_index/read_write）、TPC-C （TPCCRunner 五类事务与固定占比）、指标口径（TPS/QPS/p50/p99/错误率/CPU/IO）、 同口径 A/B 复测与噪声判定、结果归档 |
| [`mysql-app-config-optimization`](mysql-app-config-optimization/SKILL.md) | app-tuner | MySQL my.cnf 场景化配置优化子技能：连接/表缓存/PS、Buffer Pool（大小/实例/chunk）、 redo/log buffer、binlog/durability（sync_binlog、flush_log_at_trx_commit）、刷脏/IO、 自旋、AHI、读写 IO 线程、purge、thread pool、large pages/NUMA、doublewrite/原子写 |
| [`mysql-architecture`](mysql-architecture/SKILL.md) | app-tuner | MySQL 8.0（8.0.25/8.0.28）源码架构与运行视图（只读知识库）：Server 层与 InnoDB 分层、 连接线程与后台线程模型、查询执行与写入提交全链路、MVCC/Read View、redo/binlog 两阶段与 group commit、Buffer Pool/LRU/刷脏、锁与等待、排序与 collation 路径、redo/undo/doublewrite、 配置参数地图、关键源码路径与线程名 |
| [`mysql-build-deployment`](mysql-build-deployment/SKILL.md) | app-tuner | MySQL 8.0（8.0.25/8.0.28，兼容 Percona Server 5.7/8.0）在鲲鹏/ARM64（aarch64）与 x86_64 Linux 上的依赖准备、源码编译、安装、初始化、基线配置、物理机单实例部署、验收、 备份/升级/回滚：GCC/CMake/Boost/OpenSSL/libaio/ncurses 等依赖作用，CMake 基线与 `-O3 -march=armv8-a+crypto+lse+crc` 优化构建，`--initialize-insecure`，my.cnf 基线， datadir/socket/日志目录规划，NUMA/IRQ/大页前置，常见启动与压测故障 |
| [`mysql-container-deployment`](mysql-container-deployment/SKILL.md) | app-tuner | MySQL 容器形态部署子技能（Kunpeng/aarch64 与 x86_64 Linux）：supermin 制作轻量镜像、 docker import、`docker run` 的 `--cpuset-cpus/--cpuset-mems/--memory/--net=host/--privileged/-v` 参数、宿主机网卡 IRQ 与容器核映射、容器内 mysqld 绑核、按线程 TID 识别 worker/log 线程并设置亲和、Point/RO/RW/WO 线程数基线、写场景 IO 归零等待、验收与回滚 |
| [`mysql-hotspot-analysis`](mysql-hotspot-analysis/SKILL.md) | app-tuner | MySQL 8.0 热点分析与 profiling：按场景（Point、只读、读写、只写）采集 perf 火焰图、 on/off-CPU、Topdown/PMU、`performance_schema` 等待、`SHOW ENGINE INNODB STATUS`、 `SHOW GLOBAL STATUS`、慢日志，结合连接/后台线程（handle_connection、log_writer/ log_flusher、page_cleaner、purge）与 InnoDB 结构做归因 |
| [`mysql-os-optimization`](mysql-os-optimization/SKILL.md) | app-tuner | MySQL 场景的 OS/固件相邻优化子技能（鲲鹏/ARM 与 x86 Linux）：关闭 irqbalance、网卡 buffer/coalesce/队列/hash、从目标网卡 sysfs 枚举并核实 IRQ 后写 smp_affinity_list （任何情况下都不停止宿主防火墙）、sysctl 四组基线（net 网络、io 的 vm.dirty*/fs.aio-max-nr、 memory 的 overcommit/swappiness/min_free、scheduler 的 numa_balancing）、THP 与标准大页 （裸机 vs 虚机 |
| [`mysql-performance-optimization`](mysql-performance-optimization/SKILL.md) | app-tuner | MySQL 8.0 性能优化（配置 + 编译 + 源码）：按瓶颈证据选择唯一杠杆，覆盖部署/绑核、 Buffer Pool/redo/binlog/IO/刷脏/线程/自旋/AHI、my.cnf 场景矩阵（Point/RO vs RW/WO、 8U32G 20t/64t、2C8G/8C16G/32C256G 容器）、`-O3 -march=armv8-a+crypto+lse+crc`/LTO 编译、NVMe 原子写，以及 fast-tuple、Read View version、space-skipping+NEON collation、 binlog ordered、rec_get_offsets、binlog preallocate 等源码补丁 |
| [`mysql-source-optimization`](mysql-source-optimization/SKILL.md) | app-tuner | MySQL 8.0 源码优化子技能：从 perf 热点到源码的挖掘方法、补丁实施与验证 |
| [`mysql-test-verification`](mysql-test-verification/SKILL.md) | app-tuner | MySQL 8.0 的正确性与性能验证：构建产物核对、MTR（mysql-test-run.pl 全量/单例/suite、 参数、失败定位、用例编写、debug sync、告警抑制、core 调试）、功能冒烟（DDL/DML/事务/ 隔离/字符集/回滚）、数据对账、sysbench point/只读/读写/只写四场景（参数、数据集、 预热、并发、轮次）、指标口径（TPS/QPS、latency min/avg/max/P95、errors、CPU）、 客户端/服务端瓶颈判别、A/B 同口径与噪声判定、结果归档 |
| [`mysql-vm-deployment`](mysql-vm-deployment/SKILL.md) | app-tuner | MySQL 虚机形态部署子技能（KVM/libvirt，Kunpeng/aarch64 与 x86_64）：宿主机依赖与网桥、 qcow2 镜像、libvirt XML（hugepages、numatune、vcpupin、emulatorpin/iothreadpin）、 virtio 磁盘/网络、磁盘/网卡/VF 直通（SMMU 与 iommu.passthrough）、宿主机与 guest IRQ 布局、guest 内 MySQL 绑核、验收与回滚 |
| [`nebula-architecture`](nebula-architecture/SKILL.md) | app-tuner | NebulaGraph 3.8.0 源码架构与运行视图（只读知识库）：三服务（metad / graphd / storaged） 职责、standalone 与分布式进程模型、查询/写入全链路、Thrift 服务与端口、MetaClient 缓存、 Raft 与 TOSS 事务、RocksDB Key/值编码、索引查找转换、线程池与 folly Future 模型、 配置参数地图、关键源码路径 |
| [`nebula-build-deployment`](nebula-build-deployment/SKILL.md) | app-tuner | NebulaGraph 3.8.0 在鲲鹏/ARM64（aarch64）与 openEuler 上的编译、部署、数据导入、备份恢复 与版本切换：系统依赖与 third-party 3.3、jemalloc 5.3.1、CMake/Ninja 构建（standalone 与 多进程分布式）、LTO/LSE 优化构建、NUMA/绑核布局、端口规划、配置模板、LDBC 数据导入、 验收检查、全量备份/恢复、二进制滚动替换与回滚 |
| [`nebula-hotspot-analysis`](nebula-hotspot-analysis/SKILL.md) | app-tuner | NebulaGraph 3.8.0 热点分析与 profiling：按场景（Go1/Go2/Go3、FindShortestPath、Insert） 采集 perf 火焰图、on/off-CPU、Topdown 微架构指标、HTTP /stats 时间分解，结合线程池 （graphd netio/worker，storaged IOThreadPool/executor-pri3/reader-pool）与 folly Future 模型做归因 |
| [`nebula-performance-optimization`](nebula-performance-optimization/SKILL.md) | app-tuner | NebulaGraph 3.8.0 性能优化（配置 + 源码）：部署拓扑/实例数/绑核/分区、线程与队列、 RocksDB Block Cache/写缓冲/WAL/compaction、optimizer/MemoryTracker/日志、NUMA |
| [`nebula-test-verification`](nebula-test-verification/SKILL.md) | app-tuner | NebulaGraph 3.8.0 的正确性与性能验证：构建验证、ctest 单元测试、TCK/pytest-bdd、 nGQL 冒烟（GO/MATCH/LOOKUP/FETCH/GET SUBGRAPH/INSERT 回读/最短路径逐对比对）、 数据导入对账、LDBC 五场景压测（Go1/Go2/Go3/FindShortestPath/Insert）、双 k6 直连、 C++ 微基准与 Python 端到端基准、指标口径（QPS/成功率/latency/responseTime/CPU）、 A/B 同口径复测与噪声判定、结果归档 |
| [`oceanbase-architecture`](oceanbase-architecture/SKILL.md) | app-tuner | OceanBase CE 4.3.5 源码架构与运行视图（只读知识库）：obproxy 无状态转发、observer 单进程 多线程 + OMT 多租户、资源单元/租户/Zone、Paxos/PALF 与三副本、LS 与分区、LSM-Tree （MemTable + mini/minor/major SSTable）与转储合并、SQL 解析/改写/优化/执行全链路、 DML → MemTable → Redo → 2PC 链路、五层内存与分配器、TG 线程组与 sql_nio/worker/ ApplySrv/ReplaySrv、锁与事务、参数地图、关键源码路径 |
| [`oceanbase-build-deployment`](oceanbase-build-deployment/SKILL.md) | app-tuner | OceanBase CE 4.3.5 在鲲鹏/ARM64 与 x86_64 上的编译、部署、租户创建、验收与运维： clang/LLVM 工具链与 deps/init 三方依赖（protobuf、boost、isa-l、openssl、libaio、 mariadb-connector-c、arrow/orc、rocksdb、oblogmsg、obshell 等）、build.sh 模式 （release/perf/rpm |
| [`oceanbase-hotspot-analysis`](oceanbase-hotspot-analysis/SKILL.md) | app-tuner | OceanBase 热点分析与 profiling：按场景（write_only、read_only、point_select、insert、 update、交易类业务模型）采集 perf/火焰图、on/off-CPU、Topdown/PMU、SPE topdelay、 htop/pidstat/mpstat、obproxy 火焰图、GV$SYSSTAT 与线程状态视图、sockmap/eBPF |
| [`oceanbase-performance-optimization`](oceanbase-performance-optimization/SKILL.md) | app-tuner | OceanBase 性能优化（OS/部署 + 配置 + 编译 + 源码）：cgroup 绑 NUMA 与 1NPS、numa_distance/ node_reclaim_distance、migratepages、grub（nohz/idle=poll/kpti）、nf_conntrack、64K 页、 sockmap/SMC-D、uncore turbo、网卡中断与 VF、obproxy/sysbench 亲和 |
| [`oceanbase-test-verification`](oceanbase-test-verification/SKILL.md) | app-tuner | OceanBase 的正确性与性能验证：编译/部署验收、DBA 视图与 GV$ 指标核对、SQL 冒烟 （计数/抽样/写回读/事务/主副本）、sysbench 1.0.20 五场景（write_only、read_only、 point_select、insert、update_non_index）、交易创建/交易支付/账务业务模型、32U/64U/128U 与单实例/多实例/三副本、obproxy 连接、指标口径（QPS/TPS、成功率、avg/P95/P99、CPU、 客户端瓶颈）、A/B 同口径复测与噪声判定、结果归档 |
| [`pggraph-architecture`](pggraph-architecture/SKILL.md) | app-tuner | pgGraph 0.1.8（PostgreSQL 14–18 的 Rust/pgrx 图扩展）源码架构与运行视图（只读知识库）： “源表为真相、图为派生状态”的模型，pgrx 后端进程与 thread_local Engine，前向/反向 CSR， NodeStore/ResolutionIndex/FilterIndex/RoaringBitmap，`.pggraph` 工件与只读 mmap， 注册→构建→遍历→搜索→GQL/Cypher→最短路径→连通分量→同步/维护的完整链路， PostgreSQL 后端/后台 worker/触发器/SPI 交互，GUC 与关键源码路径 |
| [`pggraph-build-deployment`](pggraph-build-deployment/SKILL.md) | app-tuner | pgGraph 0.1.8（PostgreSQL 14–18 的 Rust/pgrx 图扩展）在 aarch64/鲲鹏与 x86_64 Linux 上的 编译、安装、部署、数据导入与运维：Rust 1.96.0 + cargo-pgrx 0.19.1 + pg_config/服务端头文件， `cargo pgrx install`/Makefile、pgNN feature 匹配、graph.so/control/sql 产物、PostgreSQL 初始化与启动、CREATE EXTENSION graph、本地/容器两种基准入口、LDBC SNB SF1 与 Panama 数据准备/COPY/注册/建图、工件与日志、备份恢复、clean-graph、版本切换与回滚 |
| [`pggraph-hotspot-analysis`](pggraph-hotspot-analysis/SKILL.md) | app-tuner | pgGraph 0.1.8 热点分析与 profiling：按查询场景（component_stats、1-hop/2-hop traverse、 search、shortest_path、GQL、build/load、并发吞吐）采集 perf/flamegraph、on/off-CPU、 Topdown/PMU、`pg_stat_activity`、`pg_stat_statements`、`EXPLAIN (ANALYZE, BUFFERS)`、 backend 进程的 `proc` `smaps_rollup` 与 NUMA/CCL 指标 |
| [`pggraph-performance-optimization`](pggraph-performance-optimization/SKILL.md) | app-tuner | pgGraph 0.1.8 性能优化（配置 + 编译 + 源码）：连接/并发与连接池、PostgreSQL shared_buffers/ work_mem/jit/synchronous_commit、csr_readonly vs mutable_overlay、graph.memory_limit_mb/ build_batch_size/edge_buffer_size/persist_on_build/auto_load/query_freshness、NUMA/CCL/SMT |
| [`pggraph-test-verification`](pggraph-test-verification/SKILL.md) | app-tuner | pgGraph 0.1.8 的正确性与性能验证：pgrx `cargo pgrx test`/Rust 单测/Heavy 测试、最小冒烟 SQL、 LDBC SNB SF1 与 Panama 的 cold/warmup/hot 基准、多连接 throughput、官方 LDBC Interactive v2 Java driver（实现/驱动补丁、14 复杂读/7 短读/更新流、Schedule Audit）、QPS/延迟/TOTAL 口径、 result_checksum 的真实含义与局限、SQL JOIN 独立 Oracle、图不变量对账、最短路径对照、 A/B 同口径复测与噪声判定、结果归档 |
| [`pgsql-architecture`](pgsql-architecture/SKILL.md) | app-tuner | PostgreSQL 17/18（重点 17.5/18.3）源码架构与运行视图（只读知识库）：一连接一进程与 fork 共享内存语义、PostgresMain 命令循环与 epoll 等待、解析/计划缓存/执行器链路、 缓冲区管理器（BufferAlloc→BufTableLookup dynahash→PinBuffer CAS、clock-sweep 淘汰、 NUM_BUFFER_PARTITIONS 分区锁）、LWLock 体系与 Lock Hash Table 重量级锁/fastpath、 WAL 插入与提交刷盘链路、MVCC 与 heap_page_prune、GUC 与源码路径 |
| [`pgsql-build-deployment`](pgsql-build-deployment/SKILL.md) | app-tuner | PostgreSQL 17/18 源码编译与部署：依赖预检、configure/make 安装布局（ARM aarch64/鲲鹏、 LTO/LSE/outline-atomics 编译选项）、contrib 扩展开发与安装（Makefile 模型、自研观测扩展 pg_buffer_stats 的部署与 shared_preload_libraries 重启语义）、补丁管理与回退 （git apply --check / -R）、initdb/pg_ctl 生命周期、postgresql.conf 关键 GUC 模板、 二进制备份与版本切换回滚 |
| [`pgsql-hotspot-analysis`](pgsql-hotspot-analysis/SKILL.md) | app-tuner | PostgreSQL 17/18 热点分析与 profiling：perf 火焰图（on-CPU，多 PID 逗号口径）与 LTO 帧名归因伪影、ARM PMU Topdown（IPC/Retiring/原子串行化/L3_Bound）、等待事件 采样（BufferMapping/WALSync 等与机制对应）、off-CPU 与锁等待判别（on-CPU 火焰图 看不到锁等待）、sysbench 三负载（ro/rw/wo）画像与 MySQL 分层对照、 LWLockWaitListLock/WAL 提交自旋/buffer 淘汰刷脏链/epoll 等待等竞争机制归因 |
| [`pgsql-performance-optimization`](pgsql-performance-optimization/SKILL.md) | app-tuner | PostgreSQL 17/18 性能优化实施：GUC 调参（计划缓存 plan_cache_mode、提交链 commit_delay/synchronous_commit、bgwriter/checkpoint 组、autovacuum）、 NUM_BUFFER_PARTITIONS 编译期扩容（生日碰撞数学、补丁与重编）、shared_buffers 元数据代价（哈希表/描述符工作集）、HNSW/pgvector 检索路径优化（ef_search、 pg_prewarm、CAS 竞争观测）、编译选项（LTO/LSE/outline-atomics） |
| [`pgsql-test-verification`](pgsql-test-verification/SKILL.md) | app-tuner | PostgreSQL 17/18 正确性与性能验证：只读 SQL 冒烟（版本/扩展/计数/等待事件，含 smoke_test.sh）、源码 ST/UT 测试（make check / check-world / src/test 的 isolation 与 recovery、t/*.pl TAP 测试）、sysbench 三负载（oltp_read_only/read_write/ write_only）基准与预热口径、观测扩展对账（pg_stat_statements 的 top SQL 与 plans/total_calls、pg_buffercache、自研 pg_buffer_stats 视图）、A/B 同口径 复测与噪声判定（≥3 轮、逐轮归档、<5% 视为噪声） |
| [`redis-deploy`](redis-deploy/SKILL.md) | app-tuner | Redis 环境部署技能（Linux，aarch64/x86_64 通用） |
| [`redis-optimize`](redis-optimize/SKILL.md) | app-tuner | Redis 场景专属性能优化技能（鲲鹏/ARM 与 x86 Linux 通用） |
| [`rocksdb-bottleneck-analysis`](rocksdb-bottleneck-analysis/SKILL.md) | app-tuner | 当 RocksDB 慢读慢写、P99 尾延迟、写停顿、compaction 抖动原因不明或用户要求热点分析时使用 |
| [`rocksdb-crc-optimization`](rocksdb-crc-optimization/SKILL.md) | app-tuner | 当瓶颈定位到 CRC32C/校验热点，或用户要求 checksum 硬件加速、ISA-L/SVE2 选型、修复 RocksDB CRC 构建未启用硬件路径时使用 |
| [`rocksdb-deploy-baseline`](rocksdb-deploy-baseline/SKILL.md) | app-tuner | 部署 RocksDB 单实例基线测试所需的依赖和构建产物 |
| [`rocksdb-perf-diagnostics`](rocksdb-perf-diagnostics/SKILL.md) | app-tuner | 诊断并实际执行 RocksDB 性能优化 |
| [`rocksdb-tcmalloc-optimization`](rocksdb-tcmalloc-optimization/SKILL.md) | app-tuner | 当瓶颈定位到 malloc/free 内存分配热点时使用 |
| [`rocksdb-test-baseline`](rocksdb-test-baseline/SKILL.md) | app-tuner | 使用已部署的 RocksDB/YCSB 产物执行 RocksDB 单实例基线性能测试 |
| [`rocksdb-workflow-baseline`](rocksdb-workflow-baseline/SKILL.md) | app-tuner | 总工作流：先调用 rocksdb-deploy-baseline 构建基线产物，再调用 rocksdb-test-baseline 完成 RocksDB 单实例基线性能测试 |
| [`temporal-hydration-offload`](temporal-hydration-offload/SKILL.md) | code-optimizer | L3 水合下沉：把"存储类型 → 领域对象"的字段级转换（时间戳、向量、JSON、数组）挪到原生扩展， L2 之后客户端仍钉满单核时的下一步 |

## 目录约定

- 技能直接平铺为 `Plugins/domains/database-storage/<skill>/SKILL.md`；本目录恒带 `DOMAIN.md`（安装器据此识别为分组）。目录内不放置共享的 `references/` 或 `scripts/`。
- 用例镜像的构建上下文取 `Plugins/`，路径以 `domains/database-storage/<skill>/` 为前缀。
- 新增成员只在本文件登记；`skill.yaml` 以 `domain: database-storage` 声明位置、以 `package` 声明所属发布包。

## Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/database-storage/**`

## 子域：存储（app-tuner 侧，原 storage/ 分组文档）


存储**引擎与服务层**的性能诊断、调优与构建部署支撑：LSM 引擎的读写路径、compaction、写入停顿与尾延迟，以及分布式存储（Ceph）的参数调优、源码编译、安装部署与扩容等工程化环节。

与 `code-optimizer` 侧的同名域分工：那边负责**系统存储栈**（块层调度、文件系统挂载、NVMe 多队列与 IRQ 亲和、
页缓存回写、io_uring/libaio、分布式存储客户端），本侧负责**引擎自身机制**（LSM/compaction/block cache）。
两侧 `DOMAIN.md` 互相指路。

### 成员

| Skill | 职责 |
|---|---|
| [`rocksdb-perf-diagnostics`](rocksdb-perf-diagnostics/SKILL.md) | RocksDB 性能诊断与优化：读 LOG / properties / Statistics / perf 上下文，定位慢读慢写、p99 尾延迟、写停顿（write stall）、compaction 抖动与 backlog，给出 ColumnFamilyOptions / DBOptions、block cache、bloom filter 等参数动作 |
| [`rocksdb-deploy-baseline`](rocksdb-deploy-baseline/SKILL.md) | RocksDB 基线部署：安装依赖、构建 RocksDB jar 与 YCSB distribution，产出 `deploy.env` |
| [`rocksdb-test-baseline`](rocksdb-test-baseline/SKILL.md) | RocksDB 100W 数据量基线测试：load、warmup、workload a-f、报告和数据备份 |
| [`rocksdb-workflow-baseline`](rocksdb-workflow-baseline/SKILL.md) | 基线测试总工作流：串联 deploy 和 test，支持只部署、只测试和完整流程 |
| [`ceph-parameter-tuning`](ceph-parameter-tuning/SKILL.md) | Ceph 存储集群参数调优：OS 系统层、ceph.conf 全量参数、PG 分布与 balancer、OSD NUMA 绑核，含备份/持久化/逐节点/重启窗口/回退变更流程 |
| [`ceph-build`](ceph-build/SKILL.md) | Ceph 14.2.8 源码编译：三路径依赖环境、isa-l 升级与 22.03 补丁、rpmbuild 编译、编译产物本地源安装与验证、故障排除三则 |
| [`ceph-install`](ceph-install/SKILL.md) | Ceph 16.2.7 repo 安装（openEuler 22.03 本地源/在线源）与 ceph -v 版本验证 |
| [`ceph-ansible-deployment`](ceph-ansible-deployment/SKILL.md) | ceph-ansible 自动化部署：all.yml/hosts 清单、MON/MGR/OSD/RGW 编排与 ansible-playbook 验收 |
| [`ceph-block-storage-deployment`](ceph-block-storage-deployment/SKILL.md) | RBD 块存储集群部署：MON/MGR/OSD、pool/capability 配置与 rbd 映射验收 |
| [`ceph-object-storage-deployment`](ceph-object-storage-deployment/SKILL.md) | RGW 对象存储部署（ceph-deploy / cephadm 双路径）：rgw 前端部署、radosgw-admin 用户创建与网关服务验证 |
| [`ceph-file-storage-deployment`](ceph-file-storage-deployment/SKILL.md) | CephFS 文件存储部署：MDS 部署、文件系统创建与 mount 验收 |
| [`ceph-block-expansion`](ceph-block-expansion/SKILL.md) | 块存储扩容：鲲鹏节点加入既有 x86 集群（Monitor/OSD 扩容与验证） |
| [`ceph-file-expansion`](ceph-file-expansion/SKILL.md) | 文件存储扩容：鲲鹏节点加入既有 x86 集群（MDS/CephFS 扩容与验证） |
| [`ceph-object-expansion`](ceph-object-expansion/SKILL.md) | 对象存储扩容：鲲鹏节点加入既有 x86 集群（RGW 实例扩容与验证） |

### 域内路由

- 问题落在引擎参数与读写路径（stall、compaction、cache 命中）→ 本侧 `rocksdb-perf-diagnostics`
- 需要基线构建、部署产物或 `deploy.env` → `rocksdb-deploy-baseline`
- 需要执行 100W 基线测试、报告或数据备份 → `rocksdb-test-baseline`
- 需要完整基线流程或只部署/只测试调度 → `rocksdb-workflow-baseline`
- Ceph 集群参数/PG/绑核/OS 层调优 → `ceph-parameter-tuning`
- Ceph 14.2.8 源码编译 → `ceph-build`
- Ceph 16.2.7 repo 安装 → `ceph-install`
- Ceph 集群 ceph-ansible 自动化部署 → `ceph-ansible-deployment`
- Ceph RBD 块存储部署 → `ceph-block-storage-deployment`
- Ceph RGW 对象存储部署 → `ceph-object-storage-deployment`
- Ceph CephFS 文件存储部署 → `ceph-file-storage-deployment`
- Ceph 块存储扩容 → `ceph-block-expansion`
- Ceph 文件存储扩容 → `ceph-file-expansion`
- Ceph 对象存储扩容 → `ceph-object-expansion`
- 问题落在系统栈（磁盘 IO 调度、挂载参数、页缓存、NVMe 队列、网络存储）→ 本域的存储类成员（成员表见开头）
- 问题落在业务代码的存储访问模式 → `code-optimizer` 现有 skill

### 准入判据

新增成员须满足：结论落在**存储引擎或存储服务自身机制**上（LSM/cache/compaction/副本与一致性），
且带可复现的基线口径（数据集规模、读写比例、SLA 目标）；落在系统栈或业务代码的，去对应域。

本组基线口径：100W 记录、YCSB 默认 value、固定 RocksDB 6.26.1 / YCSB commit `19e885f7`，报告包含分操作延迟和数据备份路径。

构建/部署类成员另须满足：构建动作可重建、产物可清理（附产物清单与清理路径），写入/部署类操作必须附回退方案与现场证据留存口径；纯只读体检类成员按各自目标系统定义验收口径——RocksDB 族沿用 100W 记录 / YCSB / RocksDB 6.26.1 基线；Ceph 参数体检以目标集群版本（ceph -v）、ceph -s 健康状态与 ceph daemon config show 配置快照为验收口径，不跨族套用基线。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/database-storage/**`

## 子域：MySQL（原 mysql-optimize/ 分组文档）


MySQL 8.0（8.0.25 / 8.0.28，兼容 Percona Server 5.7/8.0 常见路径）从**架构理解 → 编译部署 →
正确性/性能验证 → 热点归因 → 配置/源码优化**的完整调优链路。域内成员各自独立可调用，
组合起来覆盖一次完整的 MySQL 性能优化闭环。

>
> `mysql-optimize/` 本身是源码树中的领域分组（以本 DOMAIN.md 登记），不是独立 skill；
> `install.sh` 递归进入本分组后，把**已合入**的成员平铺安装到 `<tool>/skills/<skill-name>/`，
> 由 Claude Code / OpenCode 一层发现。十个成员在本源码树中即以平铺目录存放，
> 安装后目录名与源码树一致。

### 成员

| Skill | 层级 | 职责 | 典型入口 |
| --- | --- | --- | --- |
| `mysql-architecture` | 一级 | Server 层/InnoDB 分层、连接与线程模型、查询/写入全链路、MVCC/Read View、redo/binlog group commit、Buffer Pool/LRU/刷脏、锁与等待、排序与 collation 路径、配置地图、源码路径（被动只读知识库） | “一条 point select 怎么走到 Buffer Pool”“redo 和 binlog 谁先落盘”“为什么 ORDER BY 慢” |
| `mysql-build-deployment` | 一级 | 依赖与 Boost/OpenSSL/libaio 作用、CMake 基线/`-O3` 构建、初始化与基线配置、物理机 1P 部署、验收、备份/升级/回滚；含只读 `preflight_check.sh` | “从源码编译”“初始化 datadir”“换二进制升级” |
| `mysql-container-deployment` | 二级（部署子技能） | supermin 镜像、docker 导入、cpuset/mems/memory、host 网络、host IRQ 与容器核映射、容器内绑核与线程数、写场景 IO 等待 | “8U32G 容器怎么搭”“容器里 MySQL 绑哪些核” |
| `mysql-vm-deployment` | 二级（部署子技能） | libvirt/qemu、网桥、qcow2、hugepages/NUMA、vcpupin、virtio、磁盘/网卡直通、host/guest 中断布局、验收 | “虚机怎么配大页和绑核”“virtio 性能波动” |
| `mysql-test-verification` | 一级 | 构建验证、MTR（全量/单例/suite、失败定位、用例编写）、功能冒烟、sysbench point/RO/RW/WO、指标口径、A/B 与噪声判定；含只读 `smoke_test.sh` | “优化有没有效果”“功能有没有坏”“MTR 怎么跑” |
| `mysql-hotspot-analysis` | 一级 | perf/火焰图/off-CPU/Topdown/PMU、`performance_schema`、`SHOW ENGINE INNODB STATUS`、慢日志；Point/RO/RW/WO 热点迁移、锁/刷脏/排序/group commit 归因；含 dry-run `collect_profile.sh` | “慢在哪”“为什么 CPU 高但 TPS 低”“ut_delay 高怎么办” |
| `mysql-performance-optimization` | 一级 | 决策矩阵、配置/编译/源码三类杠杆、场景化参数、负结果与回滚；含 `verify_build_opts.sh` | “怎么调”“改哪里”“收益多少”“负收益怎么回滚” |
| `mysql-os-optimization` | 二级（优化子技能） | BIOS 相邻项、IRQ/网卡、THP/大页、ulimit/SELinux、内核启动参数、sysctl、磁盘/文件系统；dry-run 默认、执行需审批 | “中断绑核”“THP 开还是关”“sysctl 怎么给” |
| `mysql-app-config-optimization` | 二级（优化子技能） | my.cnf 参数原理与场景矩阵（Point/RO vs RW/WO、8U32G 20t/64t、2C8G/8C16G/32C256G 容器）、在线 vs 重启生效、渲染与回滚 | “buffer pool 设多少”“log file 设多大”“AHI 开关” |
| `mysql-source-optimization` | 二级（优化子技能） | 源码优化点挖掘与已交付 patch：fast-tuple、Read View version、space-skipping+NEON collation、binlog ordered、`rec_get_offsets`、binlog preallocate；机制/适用/风险/验证/回滚 | “源码还能改哪”“这个 patch 收益和风险” |

### 域内路由

```
只想理解系统                  → mysql-architecture
要从零装/初始化/升级          → mysql-build-deployment
  容器形态                    → mysql-container-deployment
  虚机形态                    → mysql-vm-deployment
要证明对/证明快               → mysql-test-verification
要知道慢在哪/为什么慢         → mysql-hotspot-analysis
要把证据变成改动              → mysql-performance-optimization
  OS/BIOS/中断/大页/sysctl    → mysql-os-optimization
  my.cnf/参数/连接/缓存       → mysql-app-config-optimization
  补丁/容器/拷贝/比较路径     → mysql-source-optimization
```

一次典型的优化闭环：

```
architecture（理解链路与线程）
  → build-deployment（起环境、初始化、验收）
  → test-verification（MTR/冒烟 + 基线 + 正确性门禁）
  → hotspot-analysis（进程/线程/函数/机制归因）
  → performance-optimization（单变量：OS / 配置 / 编译 / 源码）
  → test-verification（同口径 A/B + 正确性门禁）
  → 保留或回滚
```

### 与插件内其他 skill 的边界

| 问题 | 去哪里 |
| --- | --- |
| 通用 OS governor/THP/大页/irqbalance/ulimit | 先用本域 `mysql-os-optimization`（MySQL 场景画像），通用原理回到 `kpbot-app-tuner` 的 `os-optimization` |
| BIOS SMT/C-State/NUMA/内存频率/预取 | `bios-optimization`；本域只列 MySQL 实测相关项并交回 BIOS skill 执行 |
| 网卡队列/RSS/RPS/中断通用调优 | `network-optimization`；本域给 MySQL 绑定布局与验证口径 |
| CPU 绑核/NUMA 布局/线程亲和 | `cpu-affinity-optimization`；本域给 mysqld/worker/log 线程的具体识别方法 |
| 编译选项/LTO/PGO/工具链通用评估 | `compiler-optimization`；本域给 MySQL `-O3 -march=...` 基线与已证伪项 |
| 通用 C/C++ 微架构/向量化开发 | `kpbot-code-optimizer`；本域只承接 MySQL 专属补丁与验证 |
| 数据库通用状态判断（AHI 决策等） | `kpbot-app-tuner` 的 `database-workload-analysis`；本域提供更深的 MySQL 实现与参数落地 |
| MySQL 专属架构/部署/验证/热点/配置/源码 | 本域对应成员 |

### 准入判据

新增成员须满足：

- 结论落在 **MySQL 应用自身**（架构、部署、验证、热点、配置/源码优化），不是通用
OS/网络/编译理论，也不是泛数据库方法论。
- 有明确的输入/输出契约、停止条件、失败处理与回滚方式。
- 涉及变更的内容必须区分只读采集、dry-run、低风险在线变更、需重启变更、需重编译变更。
- 有可复现的验证入口（evals 或 skill 内 `cases/`）。
- 不写入个人环境绝对路径、私网 IP、凭据；示例统一用 `${MYSQL_HOME}`、`${DATA_ROOT}`、
`${CLIENT_HOST}` 等变量占位。
- 所有性能数字标注环境、数据集身份、轮次与场景；不同文档/不同数据集的数字不可直接横比。
- 参数与补丁结论必须说明“来自哪份实测/经验”，并给出适用条件与反例。

### 安装与校验

- 领域分组只存在于源码树；`install.sh` 将一级成员与二级 `skills/` 子包平铺安装。
- 完整性校验（结构、链接、锚点、evals、敏感信息）：
`bash mysql-architecture/cases/skill-integrity/run.sh`
- 所有成员均提供 `evals/evals.json`；变更后应重跑完整性用例与仓库测试。
- 领域内脚本默认只读或 dry-run；任何写操作必须显式 `--execute`，高风险变更还要
`--approved-change-id`、备份与回滚说明。

### 版本与实测基线

- 主要覆盖 MySQL 8.0.25 / 8.0.28；容器/虚机流程验证过 Percona Server 5.7.44 与 MySQL 8.0.25。
- 平台：Kunpeng 920/920B/920G（aarch64，96C/192T、80C/160T×2 等）、openEuler 22.03/24.03，
以及 x86_64 压测客户端。其他机型只改变量纲与 NUMA 布局，不改变方法。
- 文档中的线程数、参数值、百分比均为特定实测，使用前必须按目标环境复测。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/database-storage/**`

## 子域：MariaDB（原 mariadb-optimize/ 分组文档）


MariaDB（源码基线 10.11.16，案例基线 10.3.x 鲲鹏 4P / KVM 虚拟化）这个应用从
**架构理解 → 编译部署 → 正确性/性能验证 → 热点归因 → OS/配置/源码优化**的完整调优链路。
五个成员各自独立可调用，组合起来覆盖一次完整的 MariaDB 性能优化闭环。

> `mariadb-optimize/` 本身是源码树中的领域分组，不是独立 skill；安装时五个成员会被
> 平铺到 `<tool>/skills/<skill-name>/`，由 Claude Code / OpenCode 一层发现。

### 成员

| Skill | 职责 | 典型入口 |
| --- | --- | --- |
| [`mariadb-architecture`](mariadb-architecture/SKILL.md) | Server 层 + 存储引擎 handler 分层、InnoDB/Aria/MyISAM/MyRocks/ColumnStore 定位、连接/线程模型、SQL→优化器→执行器→InnoDB 读路径、redo/binlog 2PC、MVCC/undo/purge、锁与 latch（rw_lock/srw_lock/sux_lock）、内存/文件布局、参数地图、源码路径（被动只读知识库） | “这条 SQL 怎么走到磁盘”“buffer pool 和 redo 谁负责持久化”“10.11 的 rw_lock 为什么和 10.3 不一样” |
| [`mariadb-build-deployment`](mariadb-build-deployment/SKILL.md) | aarch64/x86 源码编译、三方依赖与作用、jemalloc/tcmalloc、LSE 编译、单实例/多实例/主从/Galera、NUMA 绑核与大页、配置模板、数据装载、mariabackup 备份恢复、升级回滚；含只读 `preflight_check.sh` | “从零部署”“换二进制/升级”“恢复备份”“多实例端口怎么排” |
| [`mariadb-test-verification`](mariadb-test-verification/SKILL.md) | mtr 单元/回归、sysbench 场景、TPC-C（TPCCRunner）、mariadb-backup 校验、复制一致性、指标口径（TPS/QPS/p99/错误率/CPU）、A/B 同口径复测与噪声判定；含只读 `smoke_test.sh` | “优化有没有效果”“功能有没有坏”“压测怎么跑才可复现” |
| [`mariadb-hotspot-analysis`](mariadb-hotspot-analysis/SKILL.md) | perf/火焰图/off-CPU/Topdown、pidstat/mpstat/iostat、InnoDB 内部计数器（INNODB_METRICS/MUTEX/TRX/LOCK_WAITS）、performance_schema、场景热点迁移与归因；含 dry-run `collect_profile.sh` | “慢在哪”“为什么 CPU 不饱和”“为什么 P99 抖动”“锁热点是谁” |
| [`mariadb-performance-optimization`](mariadb-performance-optimization/SKILL.md) | OS/虚拟化/绑核/大页、InnoDB 缓存/redo/IO/双写、线程与表缓存、binlog 组提交、Aria、编译与三方库（LSE/jemalloc/tcmalloc）、源码（伪共享、顺序锁、lock_word 拆分、NUMA interleave mask）及负结果；含 `verify_build_opts.sh` | “怎么调”“改哪里”“收益多少”“负收益怎么回滚” |

### 域内路由

```
只想理解系统            → mariadb-architecture
要从零装/恢复/升级      → mariadb-build-deployment
要证明对/证明快         → mariadb-test-verification
要知道慢在哪/为什么慢   → mariadb-hotspot-analysis
要把证据变成改动        → mariadb-performance-optimization
```

一次典型的优化闭环：

```
architecture（理解链路）
  → build-deployment（起环境、建库、验收）
  → test-verification（基线 + 正确性门禁）
  → hotspot-analysis（定位瓶颈机制）
  → performance-optimization（单变量优化）
  → test-verification（同口径 A/B）
  → 保留或回滚
```

### 版本与适用性

- 源码视图以 **MariaDB 10.11.16**（`VERSION`：10.11.16，stable）为真源；目录已按
`storage/innobase/{buf,log,trx,lock,sync,row,...}` 拆分，与 10.3/10.4 的单层目录不同。
- 性能案例（历史集采案例 C3〔TPC-C〕、KVM 虚拟化、LSE/顺序锁/lock_word 拆分）来自 **10.3.x + 鲲鹏**
实测，属于**历史证据**，不是 10.11 的现成补丁：10.6 起 InnoDB 的 `rw_lock_t` 已重写为
`std::atomic<uint32_t>` 的 `rw_lock` 类（`storage/innobase/include/rw_lock.h`），
老的 `lock_word`/`s_lock_word` 字段在 10.11 不存在，移植必须重新做热点验证。
- 结论必须由目标版本、目标硬件的证据确认；文档中的数值标“实测基线”，不写成通用规格。

### 与插件内其他 skill 的边界

| 问题 | 去哪里 |
| --- | --- |
| OS governor/THP/大页/irqbalance/ulimit/grub | `kpbot-app-tuner` 的 `os-optimization` |
| BIOS SMT/C-State/NUMA/内存刷新/预取 | `bios-optimization` |
| 网卡队列/RSS/RPS/中断绑定 | `network-optimization` |
| CPU 绑核/NUMA 布局/线程亲和 | `cpu-affinity-optimization` |
| 磁盘/文件系统/IO 调度器专项 | `io-optimization` |
| malloc/memcpy/压缩/加密库选型 | `performance-library-selection` |
| 通用编译参数/LTO/PGO/向量化 | `compiler-optimization` |
| 通用应用配置（线程/连接/批量/缓存） | `application-config-optimization` |
| MySQL/InnoDB 通用工作负载分析 | `database-workload-analysis` |
| MyRocks/RocksDB 引擎自身写停顿/compaction | `rocksdb-perf-diagnostics` |
| 通用 C/C++ 微架构/算法改造 | `kpbot-code-optimizer` |
| MariaDB 专属架构/部署/验证/热点/配置与源码优化 | 本域五个成员 |

### 准入判据

新增成员须满足：

- 结论落在 **MariaDB 应用自身**（架构、部署、验证、热点、配置/源码优化），
不是通用 OS/网络/编译理论。
- 有明确的输入/输出契约、停止条件、失败处理与回滚方式。
- 涉及变更的内容必须区分只读采集、dry-run、低风险在线变更、需重启变更、需重编译变更。
- 有可复现的验证入口（evals 或 skill 内 `cases/`）。
- 不写入个人环境绝对路径、私网 IP、凭据；示例统一用变量占位。

### 安装与校验

- 领域分组只存在于源码树；`install.sh` 会将五个成员平铺安装。
- 完整性校验（结构、链接、锚点、evals、敏感信息）：
`bash mariadb-architecture/cases/skill-integrity/run.sh`
- 所有成员均提供 `evals/evals.json`；变更后应重跑完整性用例与仓库测试。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/database-storage/**`

## 子域：Nebula Graph（原 nebula-optimize/ 分组文档）


NebulaGraph 3.8.0 这个应用从**架构理解 → 编译部署 → 正确性/性能验证 → 热点归因 →
配置/源码优化**的完整调优链路。五个成员各自独立可调用，组合起来覆盖一次完整的
Nebula 性能优化闭环。

> `nebula-optimize/` 本身是源码树中的领域分组，不是独立 skill；安装时五个成员会被
> 平铺到 `<tool>/skills/<skill-name>/`，由 Claude Code / OpenCode 一层发现。

### 成员

| Skill | 职责 | 典型入口 |
|-------|------|---------|
| [`nebula-architecture`](nebula-architecture/SKILL.md) | 三服务架构、查询/写入链路、Thrift/端口、MetaClient、Raft、RocksDB Key 编码、线程与 folly 模型、配置地图、源码路径（被动只读知识库） | “这条查询怎么走到 RocksDB”“Key 怎么编码”“Go2 为什么瓶颈在 storaged” |
| [`nebula-build-deployment`](nebula-build-deployment/SKILL.md) | aarch64 编译、third-party 3.3/jemalloc、standalone/1P 分布式、NUMA/端口/配置模板、LDBC 导入、备份恢复、版本切换与回滚；含只读 `preflight_check.sh` | “从零部署”“恢复备份”“换二进制/升级” |
| [`nebula-test-verification`](nebula-test-verification/SKILL.md) | ctest/TCK/nGQL 冒烟/数据对账、LDBC 五场景 k6、双 k6 直连、C++/Python 基准、A/B 口径与噪声判定；含只读 `smoke_test.sh` | “优化有没有效果”“功能有没有坏”“压测怎么跑” |
| [`nebula-hotspot-analysis`](nebula-hotspot-analysis/SKILL.md) | perf/火焰图/off-CPU/Topdown/HTTP stats、线程与 folly 模型、五场景热点迁移与归因；含 dry-run `collect_profile.sh` | “慢在哪”“为什么 graphd CPU 高”“为什么 Go3 CPU 低” |
| [`nebula-performance-optimization`](nebula-performance-optimization/SKILL.md) | 部署/线程/缓存/WAL/compaction 配置、LTO/LSE/jemalloc、Value SSO/BFS flat_map/哈希/迭代器/schema 缓存及负结果；含 `verify_build_opts.sh` | “怎么调”“改哪里”“收益多少”“负收益怎么回滚” |

### 域内路由

```
只想理解系统            → nebula-architecture
要从零装/恢复/升级      → nebula-build-deployment
要证明对/证明快         → nebula-test-verification
要知道慢在哪/为什么慢   → nebula-hotspot-analysis
要把证据变成改动        → nebula-performance-optimization
```

一次典型的优化闭环：

```
architecture（理解链路）
  → build-deployment（起环境、导数据、验收）
  → test-verification（基线 + 正确性门禁）
  → hotspot-analysis（定位瓶颈机制）
  → performance-optimization（单变量优化）
  → test-verification（同口径 A/B）
  → 保留或回滚
```

### 与插件内其他 skill 的边界

| 问题 | 去哪里 |
|------|--------|
| OS governor/THP/大页/irqbalance/ulimit | `kpbot-app-tuner` 的 `os-optimization` |
| BIOS SMT/C-State/NUMA/内存频率 | `bios-optimization` |
| 网卡队列/RSS/RPS/中断 | `network-optimization` |
| CPU 绑核/NUMA 布局/线程亲和 | `cpu-affinity-optimization` |
| 通用 C/C++ 向量化/循环/汇编 | `kpbot-code-optimizer` |
| Nebula 专属 Key/容器/Value/迭代器/schema 改动 | 本域 `nebula-performance-optimization` |
| 纯部署/编译/导数据 | 本域 `nebula-build-deployment` |
| 纯压测/正确性/A/B | 本域 `nebula-test-verification` |

### 准入判据

新增成员须满足：

- 结论落在 **NebulaGraph 应用自身**（架构、部署、验证、热点、配置/源码优化），
  不是通用 OS/网络/编译理论。
- 有明确的输入/输出契约、停止条件、失败处理与回滚方式。
- 涉及变更的内容必须区分只读采集、dry-run、低风险在线变更、需重启变更、需重编译变更。
- 有可复现的验证入口（evals 或 skill 内 `cases/`）。
- 不写入个人环境绝对路径、私网 IP、凭据；示例统一用变量占位。

### 安装与校验

- 领域分组只存在于源码树；`install.sh` 会将五个成员平铺安装。
- 完整性校验（结构、链接、锚点、evals、敏感信息）：
  `bash nebula-architecture/cases/skill-integrity/run.sh`
- 所有成员均提供 `evals/evals.json`；变更后应重跑完整性用例与仓库测试。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/database-storage/**`

## 子域：OceanBase（原 oceanbase-optimize/ 分组文档）


OceanBase CE 4.3.5（源码树 4.3.5_CE_BP5_HF2）从**架构理解 → 编译部署 → 正确性/性能验证 → 热点归因 →
OS/配置/编译/源码优化**的完整调优链路。五个成员各自独立可调用，组合起来覆盖一次完整的
OceanBase 性能优化闭环。

> `oceanbase-optimize/` 本身是源码树中的领域分组，不是独立 skill；安装时五个成员会被
> 平铺到 `<tool>/skills/<skill-name>/`，由 Claude Code / OpenCode 一层发现。

### 成员

| Skill | 职责 | 典型入口 |
|-------|------|---------|
| [`oceanbase-architecture`](oceanbase-architecture/SKILL.md) | 源码架构与运行视图的只读知识库：obproxy 无状态转发、observer 单进程多线程 + OMT 多租户、资源单元/租户/Zone、Paxos/PALF 三副本、LS 与分区、LSM-Tree（MemTable + mini/minor/major SSTable）与转储合并、SQL 解析/改写/优化/执行全链路、DML → MemTable → Redo → 2PC、五层内存与分配器、TG 线程组（sql_nio/worker/ApplySrv/ReplaySrv）、锁与事务、参数地图、关键源码路径 | “这条 SQL 怎么走到 MemTable”“LSM 怎么转储合并”“线程组怎么划分” |
| [`oceanbase-build-deployment`](oceanbase-build-deployment/SKILL.md) | clang/LLVM 工具链与 deps/init 三方依赖、build.sh 模式（release/perf/rpm；LTO、AutoFDO、HOTFUNC、BOLT、LSE/NOLSE）、mydeploy install.cfg 与 cluster_install.sh、单机/三副本部署、租户与资源单元（primary_zone/locality）、NUMA/cgroup/绑核、OS 基线（THP、swap、sysctl、64K 页、nf_conntrack、sockmap）、验收、启停顺序、备份恢复、升级与回滚 | “从零部署”“建租户”“升级/回滚” |
| [`oceanbase-test-verification`](oceanbase-test-verification/SKILL.md) | 编译/部署验收、DBA 视图与 GV$ 指标核对、SQL 冒烟（计数/抽样/写回读/事务/主副本）、sysbench 1.0.20 五场景（write_only、read_only、point_select、insert、update_non_index）、交易类业务模型、32U/64U/128U 与单实例/多实例/三副本、obproxy 连接、指标口径（QPS/TPS、成功率、avg/P95/P99、CPU、客户端瓶颈）、A/B 同口径复测与噪声判定、结果归档 | “优化有没有效果”“功能有没有坏”“压测怎么跑” |
| [`oceanbase-hotspot-analysis`](oceanbase-hotspot-analysis/SKILL.md) | 按场景（write_only、read_only、point_select、insert、update、交易类业务模型）采集 perf/火焰图、on/off-CPU、Topdown/PMU、SPE topdelay、htop/pidstat/mpstat、obproxy 火焰图、GV$SYSSTAT 与线程状态视图、sockmap/eBPF；结合 sql_nio/worker/ApplySrv/ReplaySrv/冻结合并线程做归因，覆盖排序与字符比较、微块解码、DAS 归并、内存分配、锁与 KV Cache、redo/转储、跨 NUMA/跨 P、L3 Bound 等机制 | “慢在哪”“为什么 P99 高”“CPU 利用率为什么低” |
| [`oceanbase-performance-optimization`](oceanbase-performance-optimization/SKILL.md) | OS/部署（cgroup 绑 NUMA 与 1NPS、numa_distance/node_reclaim_distance、migratepages、grub nohz/idle=poll/kpti、nf_conntrack、64K 页、sockmap/SMC-D、uncore turbo、网卡中断与 VF、obproxy/sysbench 亲和）+ OB 配置（cpu/memory/net_thread_count、租户 Unit、freeze_trigger、memstore、限流、排序内存、审计）+ 编译（LLVM for openEuler、LSE/NOLSE、LTO/AutoFDO/HOTFUNC/BOLT/CSPGO、-mtune）+ 源码（ApplySrv 自适应线程、sql_nio-worker 多队列亲和、gettimeofday 消除、serialize/prefetch/false sharing）及其适用条件、风险与回滚 | “怎么调”“改哪里”“收益多少”“负收益怎么回滚” |

### 域内路由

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

### 与插件内其他 skill 的边界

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

### 准入判据

新增成员须满足：

- 结论落在 **OceanBase 应用自身**（架构、部署、验证、热点、OS/配置/编译/源码优化），
  不是通用 OS/网络/编译理论。
- 有明确的输入/输出契约、停止条件、失败处理与回滚方式。
- 涉及变更的内容必须区分只读采集、dry-run、低风险在线变更、需重启变更、需重编译变更。
- 有可复现的验证入口（`evals/` 或 skill 内 `cases/`）。
- 只读知识库成员保持被动调用与无副作用（参见 `oceanbase-architecture`）。

## 子域：PostgreSQL 图（原 pggraph-optimize/ 分组文档）


pgGraph 0.1.8（PostgreSQL 的 Rust/pgrx 图扩展）从**架构理解 → 编译部署 → 正确性/性能验证 →
热点归因 → 配置/源码优化**的完整调优链路。域共五个成员，按系列 PR 交付（见下表状态列），
各自独立可调用，组合起来覆盖一次完整的 pgGraph 性能优化闭环。

> `pggraph-optimize/` 本身是源码树中的领域分组（以本 DOMAIN.md 登记），不是独立 skill；
> `install.sh` 递归进入本分组后，把**当时已合入**的成员平铺安装到
> `<tool>/skills/<skill-name>/`，由 Claude Code / OpenCode 一层发现。

### 成员

| Skill | 状态 | 职责 | 典型入口 |
|-------|------|------|---------|
| [`pggraph-architecture`](pggraph-architecture/SKILL.md) | 已交付（随本 PR） | 源表/派生图模型、pgrx 后端进程、CSR/反向 CSR、ResolutionIndex、FilterIndex、`.pggraph` 工件、同步覆盖层、查询/构建/搜索/GQL/连通分量链路、GUC 与源码路径（被动只读知识库） | “pgGraph 怎么把表变成图”“为什么每 backend 一份内存”“`.pggraph` 里有什么” |
| [`pggraph-build-deployment`](pggraph-build-deployment/SKILL.md) | 待合入（系列 PR） | PostgreSQL 14–18 + Rust 1.96 + pgrx 0.19.1 编译、cargo pgrx install、本地/容器部署、PG 参数与连接模型、LDBC/Panama 数据导入与注册、建图、备份恢复、版本切换与回滚；含只读 `preflight_check.sh` | “从零编译”“装扩展”“导入 LDBC”“graph.build 卡住” |
| [`pggraph-test-verification`](pggraph-test-verification/SKILL.md) | 待合入（系列 PR） | pgrx/Rust 单测、冒烟 SQL、LDBC/Panama hot/throughput 基准、result_checksum、SQL JOIN 独立 Oracle、图不变量对账、A/B 口径与噪声判定；含临时库隔离冒烟 `smoke_test.sh`（自建并清理一次性数据库，CREATEDB 权限，非只读采集） | “优化有没有效果”“结果对不对”“压测怎么跑”“checksum 一致就够吗” |
| [`pggraph-hotspot-analysis`](pggraph-hotspot-analysis/SKILL.md) | 待合入（系列 PR） | perf/flamegraph、off-CPU、Topdown、`pg_stat_activity`、`pg_stat_statements`、`EXPLAIN ANALYZE`、per-backend 内存与加载开销；component/traverse/search/path 场景热点，客户端 GIL 与缓存争用的判别；含 dry-run `collect_profile.sh` | “慢在哪”“为什么 96 并发 CPU 只有 40%”“为什么 component_stats 慢” |
| [`pggraph-performance-optimization`](pggraph-performance-optimization/SKILL.md) | 待合入（系列 PR） | 部署/连接/缓存/GUC、csr_readonly 与 mutable_overlay、Rust release/LTO/target-cpu、UnionFind/node_deleted/component_sizes/数值排序、hydrate/String/SPI、反向 CSR 共享与 checksum 跳过等候选及负结果；含 `verify_build_opts.sh` | “怎么调”“改哪里”“收益多少”“负收益怎么回滚” |

### 域内路由

```
只想理解系统            → pggraph-architecture
要装扩展/导数据/建图    → pggraph-build-deployment
要证明对/证明快         → pggraph-test-verification
要知道慢在哪/为什么慢   → pggraph-hotspot-analysis
要把证据变成改动        → pggraph-performance-optimization
```

一次典型的优化闭环：

```
architecture（理解源表/CSR/后端进程）
  → build-deployment（编译、起 PG、导数据、build）
  → test-verification（SQL JOIN Oracle + 基线 + checksum）
  → hotspot-analysis（perf/等待/内存归因）
  → performance-optimization（单变量优化）
  → test-verification（同口径 A/B + 正确性门禁）
  → 保留或回滚
```

数据路径在此闭环中分两条且**互不兼容**：基准/导入用 LDBC v1 `CsvBasic`
（build-deployment §1，`postgres` 库）；driver 验证用 v2
`composite-merged-fk`（test-verification，另建 `ldbcsnb` 库）。

### 与插件内其他 skill 的边界

| 问题 | 去哪里 |
|------|--------|
| OS governor/THP/大页/irqbalance/ulimit | `kpbot-app-tuner` 的 `os-optimization` |
| BIOS SMT/C-State/NUMA/内存频率 | `bios-optimization` |
| 网卡队列/RSS/RPS/中断 | `network-optimization` |
| CPU 绑核/NUMA 布局/线程亲和 | `cpu-affinity-optimization` |
| 通用 C/C++/Rust 向量化、循环、汇编 | `kpbot-code-optimizer` |
| PostgreSQL 通用调参/索引/执行计划 | 先用本域 `pggraph-performance-optimization` 的 PG 段，再回到通用 DB 方法 |
| pgGraph 专属 CSR/工件/注册/同步/源码改动 | 本域 `pggraph-performance-optimization` |
| 纯编译/部署/导数据 | 本域 `pggraph-build-deployment` |
| 纯压测/正确性/A/B | 本域 `pggraph-test-verification` |

### 准入判据

新增成员须满足：

- 结论落在 **pgGraph 应用自身**（架构、部署、验证、热点、配置/源码优化），
  不是通用 PostgreSQL 调优或通用 Rust 微架构理论。
- 有明确的输入/输出契约、停止条件、失败处理与回滚方式。
- 涉及变更的内容必须区分只读采集、dry-run、低风险在线变更、需重启变更、需重编译变更。
- 有可复现的验证入口（evals 或 skill 内 `cases/`）。
- 不写入个人环境绝对路径、私网 IP、凭据；示例统一用变量占位。
- 所有性能数字标注环境、数据集身份与轮次；不同文档/不同数据集的数字不可直接横比。

### 安装与校验

- `install.sh` 依赖本 DOMAIN.md 识别领域分组，随后把已合入的成员平铺安装（含本文件的一并合入）。
- 完整性校验（结构、链接、锚点、evals、敏感信息；位于 pggraph-architecture，随系列首 PR 交付）：
  `bash pggraph-architecture/cases/skill-integrity/run.sh`（缺失的姊妹 skill 记为 pending 而非失败）
- 所有成员均提供 `evals/evals.json`；变更后应重跑完整性用例与仓库测试。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/database-storage/**`

## 子域：PostgreSQL（原 pgsql-optimize/ 分组文档）


PostgreSQL 17/18（重点 17.5/18.3，ARM aarch64/鲲鹏实测口径）从**架构理解 → 编译部署 →
正确性/性能验证 → 热点归因 → 配置/源码优化**的完整调优链路。域共五个成员，按系列 PR
交付（见下表状态列），各自独立可调用，组合起来覆盖一次完整的 PostgreSQL 性能优化闭环。

> `pgsql-optimize/` 本身是源码树中的领域分组（以本 DOMAIN.md 登记），不是独立 skill；
> `install.sh` 递归进入本分组后，把**当时已合入**的成员平铺安装到
> `<tool>/skills/<skill-name>/`，由 Claude Code / OpenCode 一层发现。

### 成员

| Skill | 状态 | 职责 | 典型入口 |
|-------|------|------|---------|
| [`pgsql-architecture`](pgsql-architecture/SKILL.md) | 已交付（随本 PR） | 一连接一进程模型与 fork 共享内存语义、SQL 引擎链路（计划缓存/执行器）、缓冲区管理器（BufferAlloc/dynahash/分区锁）、LWLock 与 Lock Hash Table、WAL/MVCC/提交链路、GUC 与源码路径（被动只读知识库） | “ReadBuffer 里面到底做了什么”“为什么每个连接一个进程”“BufMappingLock 锁的是什么” |
| [`pgsql-build-deployment`](pgsql-build-deployment/SKILL.md) | 待合入（系列 PR） | 源码编译（configure/make、LTO/LSE/outline-atomics）、contrib 扩展开发与安装（pg_buffer_stats 等自研观测扩展、补丁管理）、initdb/部署/GUC 模板、版本切换与二进制备份回滚；含只读 `preflight_check.sh` | “从零编译 PG”“装 contrib 扩展”“打补丁后怎么部署回滚” |
| [`pgsql-test-verification`](pgsql-test-verification/SKILL.md) | 待合入（系列 PR） | 只读 SQL 冒烟、源码 ST/UT 测试（src/test/**、t/*.pl）、sysbench 三负载基准与预热口径、pg_stat_statements/pg_buffercache/pg_buffer_stats 观测对账、A/B 同口径与噪声判定；含只读 `smoke_test.sh` | “优化有没有效果”“结果对不对”“三负载基线怎么跑” |
| [`pgsql-hotspot-analysis`](pgsql-hotspot-analysis/SKILL.md) | 待合入（系列 PR） | perf 火焰图/Topdown/等待事件采样/off-CPU 采集方法，ro/rw/wo 三负载热点画像（网络 epoll、计划缓存、buffer 淘汰刷脏链、WAL 提交自旋、LWLock 等待队列锁）；含 dry-run `collect_profile.sh` | “慢在哪”“为什么写负载 IPC 只有 0.23”“LWLockWaitListLock 是什么” |
| [`pgsql-performance-optimization`](pgsql-performance-optimization/SKILL.md) | 待合入（系列 PR） | 计划缓存/GUC 调参、NUM_BUFFER_PARTITIONS 分区数扩容（生日碰撞数学与补丁）、shared_buffers 元数据代价、HNSW/pgvector 检索路径优化与 CAS 竞争观测、WAL/提交参数、编译选项（LTO/LSE）；含 `verify_build_opts.sh` | “怎么调”“分区数为什么从 128 到 512”“shared_buffers 为什么不是越大越好” |

### 域内路由

```
只想理解系统/源码机制   → pgsql-architecture
要编译/装扩展/打补丁    → pgsql-build-deployment
要证明对/证明快         → pgsql-test-verification
要知道慢在哪/为什么慢   → pgsql-hotspot-analysis
要把证据变成改动        → pgsql-performance-optimization
```

一次典型的优化闭环：

```
architecture（理解进程/缓冲区/锁模型）
  → build-deployment（编译、起库、装观测扩展、打补丁）
  → test-verification（冒烟 + sysbench 三负载基线）
  → hotspot-analysis（perf/Topdown/等待事件归因）
  → performance-optimization（单变量优化：GUC/补丁/编译）
  → test-verification（同口径 A/B + 正确性门禁）
  → 保留或回滚
```

### 与插件内其他 skill 的边界

| 问题 | 去哪里 |
|------|--------|
| OS governor/THP/大页/irqbalance/ulimit | `kpbot-app-tuner` 的 `os-optimization` |
| BIOS SMT/C-State/NUMA/内存频率 | `bios-optimization` |
| CPU 绑核/NUMA 布局/线程亲和 | `cpu-affinity-optimization` |
| 通用 C/C++ 向量化、循环、汇编 | `kpbot-code-optimizer` |
| pgGraph（Rust/pgrx 图扩展）专属优化 | `pggraph-optimize` 域 |
| NebulaGraph 图数据库 | `nebula-optimize` 域 |
| PostgreSQL 本体（GUC/锁/缓冲区/源码补丁/扩展开发） | 本域 |
| 纯编译/部署/装扩展 | 本域 `pgsql-build-deployment` |
| 纯压测/正确性/A/B | 本域 `pgsql-test-verification` |

### 准入判据

新增成员须满足：

1. 与既有成员职责不重叠（新场景先在本表登记再动笔）；
2. 被动知识类 skill 只描述事实与机制，不含可执行步骤；
3. 主动类 skill 的可执行内容全部走“变量化路径 + 只读优先 + 破坏性操作显式确认”；
4. 实测数字必须带口径（版本/环境/负载/轮次），负结果与未验证候选明确区分；
5. 交付物通过 `pgsql-architecture/cases/skill-integrity/` 的完整性检查。

### Review owners

- 源码/机制表述（architecture/performance 的源码引文）：以目标版本源码为准
  （`src/backend/`、`src/include/`），检视时逐条核对函数名与行号口径；
- 脚本纪律：与 nebula/pggraph 家族同款（shebang、bash -n、退出码 2=用法/3=目录冲突、
  输出目录已存在即拒绝、凭据不落盘不进 argv）。

## 附：code-optimizer 侧原 storage/ 分组文档（占位，写于本域尚无成员时）


块设备 / 文件系统 / NVMe / 分布式存储与对象存储这一层的性能优化技能归属地。

### 当前状态

本附录只保留 code-optimizer 侧占位文档的准入判据与候选方向；成员与路由见本文件开头的成员表。存储类成员（Ceph、Lustre、3FS、RocksDB 等）已随本域迁入，原文“没有存储专项 skill / 均不搬”的结论作废。

## 准入判据

新增成员须满足：结论落在**存储引擎或存储服务自身机制**上（LSM/cache/compaction/副本与一致性），
且带可复现的基线口径（数据集规模、读写比例、SLA 目标）；落在系统栈或业务代码的，去对应域。

本组基线口径：100W 记录、YCSB 默认 value、固定 RocksDB 6.26.1 / YCSB commit `19e885f7`，报告包含分操作延迟和数据备份路径。

构建/部署类成员另须满足：构建动作可重建、产物可清理（附产物清单与清理路径），写入/部署类操作必须附回退方案与现场证据留存口径；纯只读体检类成员按各自目标系统定义验收口径——RocksDB 族沿用 100W 记录 / YCSB / RocksDB 6.26.1 基线；Ceph 参数体检以目标集群版本（ceph -v）、ceph -s 健康状态与 ceph daemon config show 配置快照为验收口径，不跨族套用基线。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/database-storage/**`

## 子域：MySQL（原 mysql-optimize/ 分组文档）


MySQL 8.0（8.0.25 / 8.0.28，兼容 Percona Server 5.7/8.0 常见路径）从**架构理解 → 编译部署 →
正确性/性能验证 → 热点归因 → 配置/源码优化**的完整调优链路。域内成员各自独立可调用，
组合起来覆盖一次完整的 MySQL 性能优化闭环。

>
> `mysql-optimize/` 本身是源码树中的领域分组（以本 DOMAIN.md 登记），不是独立 skill；
> `install.sh` 递归进入本分组后，把**已合入**的成员平铺安装到 `<tool>/skills/<skill-name>/`，
> 由 Claude Code / OpenCode 一层发现。十个成员在本源码树中即以平铺目录存放，
> 安装后目录名与源码树一致。

### 成员

| Skill | 层级 | 职责 | 典型入口 |
| --- | --- | --- | --- |
| `mysql-architecture` | 一级 | Server 层/InnoDB 分层、连接与线程模型、查询/写入全链路、MVCC/Read View、redo/binlog group commit、Buffer Pool/LRU/刷脏、锁与等待、排序与 collation 路径、配置地图、源码路径（被动只读知识库） | “一条 point select 怎么走到 Buffer Pool”“redo 和 binlog 谁先落盘”“为什么 ORDER BY 慢” |
| `mysql-build-deployment` | 一级 | 依赖与 Boost/OpenSSL/libaio 作用、CMake 基线/`-O3` 构建、初始化与基线配置、物理机 1P 部署、验收、备份/升级/回滚；含只读 `preflight_check.sh` | “从源码编译”“初始化 datadir”“换二进制升级” |
| `mysql-container-deployment` | 二级（部署子技能） | supermin 镜像、docker 导入、cpuset/mems/memory、host 网络、host IRQ 与容器核映射、容器内绑核与线程数、写场景 IO 等待 | “8U32G 容器怎么搭”“容器里 MySQL 绑哪些核” |
| `mysql-vm-deployment` | 二级（部署子技能） | libvirt/qemu、网桥、qcow2、hugepages/NUMA、vcpupin、virtio、磁盘/网卡直通、host/guest 中断布局、验收 | “虚机怎么配大页和绑核”“virtio 性能波动” |
| `mysql-test-verification` | 一级 | 构建验证、MTR（全量/单例/suite、失败定位、用例编写）、功能冒烟、sysbench point/RO/RW/WO、指标口径、A/B 与噪声判定；含只读 `smoke_test.sh` | “优化有没有效果”“功能有没有坏”“MTR 怎么跑” |
| `mysql-hotspot-analysis` | 一级 | perf/火焰图/off-CPU/Topdown/PMU、`performance_schema`、`SHOW ENGINE INNODB STATUS`、慢日志；Point/RO/RW/WO 热点迁移、锁/刷脏/排序/group commit 归因；含 dry-run `collect_profile.sh` | “慢在哪”“为什么 CPU 高但 TPS 低”“ut_delay 高怎么办” |
| `mysql-performance-optimization` | 一级 | 决策矩阵、配置/编译/源码三类杠杆、场景化参数、负结果与回滚；含 `verify_build_opts.sh` | “怎么调”“改哪里”“收益多少”“负收益怎么回滚” |
| `mysql-os-optimization` | 二级（优化子技能） | BIOS 相邻项、IRQ/网卡、THP/大页、ulimit/SELinux、内核启动参数、sysctl、磁盘/文件系统；dry-run 默认、执行需审批 | “中断绑核”“THP 开还是关”“sysctl 怎么给” |
| `mysql-app-config-optimization` | 二级（优化子技能） | my.cnf 参数原理与场景矩阵（Point/RO vs RW/WO、8U32G 20t/64t、2C8G/8C16G/32C256G 容器）、在线 vs 重启生效、渲染与回滚 | “buffer pool 设多少”“log file 设多大”“AHI 开关” |
| `mysql-source-optimization` | 二级（优化子技能） | 源码优化点挖掘与已交付 patch：fast-tuple、Read View version、space-skipping+NEON collation、binlog ordered、`rec_get_offsets`、binlog preallocate；机制/适用/风险/验证/回滚 | “源码还能改哪”“这个 patch 收益和风险” |

### 域内路由

```
只想理解系统                  → mysql-architecture
要从零装/初始化/升级          → mysql-build-deployment
  容器形态                    → mysql-container-deployment
  虚机形态                    → mysql-vm-deployment
要证明对/证明快               → mysql-test-verification
要知道慢在哪/为什么慢         → mysql-hotspot-analysis
要把证据变成改动              → mysql-performance-optimization
  OS/BIOS/中断/大页/sysctl    → mysql-os-optimization
  my.cnf/参数/连接/缓存       → mysql-app-config-optimization
  补丁/容器/拷贝/比较路径     → mysql-source-optimization
```

一次典型的优化闭环：

```
architecture（理解链路与线程）
  → build-deployment（起环境、初始化、验收）
  → test-verification（MTR/冒烟 + 基线 + 正确性门禁）
  → hotspot-analysis（进程/线程/函数/机制归因）
  → performance-optimization（单变量：OS / 配置 / 编译 / 源码）
  → test-verification（同口径 A/B + 正确性门禁）
  → 保留或回滚
```

### 与插件内其他 skill 的边界

| 问题 | 去哪里 |
| --- | --- |
| 通用 OS governor/THP/大页/irqbalance/ulimit | 先用本域 `mysql-os-optimization`（MySQL 场景画像），通用原理回到 `kpbot-app-tuner` 的 `os-optimization` |
| BIOS SMT/C-State/NUMA/内存频率/预取 | `bios-optimization`；本域只列 MySQL 实测相关项并交回 BIOS skill 执行 |
| 网卡队列/RSS/RPS/中断通用调优 | `network-optimization`；本域给 MySQL 绑定布局与验证口径 |
| CPU 绑核/NUMA 布局/线程亲和 | `cpu-affinity-optimization`；本域给 mysqld/worker/log 线程的具体识别方法 |
| 编译选项/LTO/PGO/工具链通用评估 | `compiler-optimization`；本域给 MySQL `-O3 -march=...` 基线与已证伪项 |
| 通用 C/C++ 微架构/向量化开发 | `kpbot-code-optimizer`；本域只承接 MySQL 专属补丁与验证 |
| 数据库通用状态判断（AHI 决策等） | `kpbot-app-tuner` 的 `database-workload-analysis`；本域提供更深的 MySQL 实现与参数落地 |
| MySQL 专属架构/部署/验证/热点/配置/源码 | 本域对应成员 |

### 准入判据

新增成员须满足：

- 结论落在 **MySQL 应用自身**（架构、部署、验证、热点、配置/源码优化），不是通用
OS/网络/编译理论，也不是泛数据库方法论。
- 有明确的输入/输出契约、停止条件、失败处理与回滚方式。
- 涉及变更的内容必须区分只读采集、dry-run、低风险在线变更、需重启变更、需重编译变更。
- 有可复现的验证入口（evals 或 skill 内 `cases/`）。
- 不写入个人环境绝对路径、私网 IP、凭据；示例统一用 `${MYSQL_HOME}`、`${DATA_ROOT}`、
`${CLIENT_HOST}` 等变量占位。
- 所有性能数字标注环境、数据集身份、轮次与场景；不同文档/不同数据集的数字不可直接横比。
- 参数与补丁结论必须说明“来自哪份实测/经验”，并给出适用条件与反例。

### 安装与校验

- 领域分组只存在于源码树；`install.sh` 将一级成员与二级 `skills/` 子包平铺安装。
- 完整性校验（结构、链接、锚点、evals、敏感信息）：
`bash mysql-architecture/cases/skill-integrity/run.sh`
- 所有成员均提供 `evals/evals.json`；变更后应重跑完整性用例与仓库测试。
- 领域内脚本默认只读或 dry-run；任何写操作必须显式 `--execute`，高风险变更还要
`--approved-change-id`、备份与回滚说明。

### 版本与实测基线

- 主要覆盖 MySQL 8.0.25 / 8.0.28；容器/虚机流程验证过 Percona Server 5.7.44 与 MySQL 8.0.25。
- 平台：Kunpeng 920/920B/920G（aarch64，96C/192T、80C/160T×2 等）、openEuler 22.03/24.03，
以及 x86_64 压测客户端。其他机型只改变量纲与 NUMA 布局，不改变方法。
- 文档中的线程数、参数值、百分比均为特定实测，使用前必须按目标环境复测。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/database-storage/**`

## 子域：MariaDB（原 mariadb-optimize/ 分组文档）


MariaDB（源码基线 10.11.16，案例基线 10.3.x 鲲鹏 4P / KVM 虚拟化）这个应用从
**架构理解 → 编译部署 → 正确性/性能验证 → 热点归因 → OS/配置/源码优化**的完整调优链路。
五个成员各自独立可调用，组合起来覆盖一次完整的 MariaDB 性能优化闭环。

> `mariadb-optimize/` 本身是源码树中的领域分组，不是独立 skill；安装时五个成员会被
> 平铺到 `<tool>/skills/<skill-name>/`，由 Claude Code / OpenCode 一层发现。

### 成员

| Skill | 职责 | 典型入口 |
| --- | --- | --- |
| [`mariadb-architecture`](mariadb-architecture/SKILL.md) | Server 层 + 存储引擎 handler 分层、InnoDB/Aria/MyISAM/MyRocks/ColumnStore 定位、连接/线程模型、SQL→优化器→执行器→InnoDB 读路径、redo/binlog 2PC、MVCC/undo/purge、锁与 latch（rw_lock/srw_lock/sux_lock）、内存/文件布局、参数地图、源码路径（被动只读知识库） | “这条 SQL 怎么走到磁盘”“buffer pool 和 redo 谁负责持久化”“10.11 的 rw_lock 为什么和 10.3 不一样” |
| [`mariadb-build-deployment`](mariadb-build-deployment/SKILL.md) | aarch64/x86 源码编译、三方依赖与作用、jemalloc/tcmalloc、LSE 编译、单实例/多实例/主从/Galera、NUMA 绑核与大页、配置模板、数据装载、mariabackup 备份恢复、升级回滚；含只读 `preflight_check.sh` | “从零部署”“换二进制/升级”“恢复备份”“多实例端口怎么排” |
| [`mariadb-test-verification`](mariadb-test-verification/SKILL.md) | mtr 单元/回归、sysbench 场景、TPC-C（TPCCRunner）、mariadb-backup 校验、复制一致性、指标口径（TPS/QPS/p99/错误率/CPU）、A/B 同口径复测与噪声判定；含只读 `smoke_test.sh` | “优化有没有效果”“功能有没有坏”“压测怎么跑才可复现” |
| [`mariadb-hotspot-analysis`](mariadb-hotspot-analysis/SKILL.md) | perf/火焰图/off-CPU/Topdown、pidstat/mpstat/iostat、InnoDB 内部计数器（INNODB_METRICS/MUTEX/TRX/LOCK_WAITS）、performance_schema、场景热点迁移与归因；含 dry-run `collect_profile.sh` | “慢在哪”“为什么 CPU 不饱和”“为什么 P99 抖动”“锁热点是谁” |
| [`mariadb-performance-optimization`](mariadb-performance-optimization/SKILL.md) | OS/虚拟化/绑核/大页、InnoDB 缓存/redo/IO/双写、线程与表缓存、binlog 组提交、Aria、编译与三方库（LSE/jemalloc/tcmalloc）、源码（伪共享、顺序锁、lock_word 拆分、NUMA interleave mask）及负结果；含 `verify_build_opts.sh` | “怎么调”“改哪里”“收益多少”“负收益怎么回滚” |

### 域内路由

```
只想理解系统            → mariadb-architecture
要从零装/恢复/升级      → mariadb-build-deployment
要证明对/证明快         → mariadb-test-verification
要知道慢在哪/为什么慢   → mariadb-hotspot-analysis
要把证据变成改动        → mariadb-performance-optimization
```

一次典型的优化闭环：

```
architecture（理解链路）
  → build-deployment（起环境、建库、验收）
  → test-verification（基线 + 正确性门禁）
  → hotspot-analysis（定位瓶颈机制）
  → performance-optimization（单变量优化）
  → test-verification（同口径 A/B）
  → 保留或回滚
```

### 版本与适用性

- 源码视图以 **MariaDB 10.11.16**（`VERSION`：10.11.16，stable）为真源；目录已按
`storage/innobase/{buf,log,trx,lock,sync,row,...}` 拆分，与 10.3/10.4 的单层目录不同。
- 性能案例（历史集采案例 C3〔TPC-C〕、KVM 虚拟化、LSE/顺序锁/lock_word 拆分）来自 **10.3.x + 鲲鹏**
实测，属于**历史证据**，不是 10.11 的现成补丁：10.6 起 InnoDB 的 `rw_lock_t` 已重写为
`std::atomic<uint32_t>` 的 `rw_lock` 类（`storage/innobase/include/rw_lock.h`），
老的 `lock_word`/`s_lock_word` 字段在 10.11 不存在，移植必须重新做热点验证。
- 结论必须由目标版本、目标硬件的证据确认；文档中的数值标“实测基线”，不写成通用规格。

### 与插件内其他 skill 的边界

| 问题 | 去哪里 |
| --- | --- |
| OS governor/THP/大页/irqbalance/ulimit/grub | `kpbot-app-tuner` 的 `os-optimization` |
| BIOS SMT/C-State/NUMA/内存刷新/预取 | `bios-optimization` |
| 网卡队列/RSS/RPS/中断绑定 | `network-optimization` |
| CPU 绑核/NUMA 布局/线程亲和 | `cpu-affinity-optimization` |
| 磁盘/文件系统/IO 调度器专项 | `io-optimization` |
| malloc/memcpy/压缩/加密库选型 | `performance-library-selection` |
| 通用编译参数/LTO/PGO/向量化 | `compiler-optimization` |
| 通用应用配置（线程/连接/批量/缓存） | `application-config-optimization` |
| MySQL/InnoDB 通用工作负载分析 | `database-workload-analysis` |
| MyRocks/RocksDB 引擎自身写停顿/compaction | `rocksdb-perf-diagnostics` |
| 通用 C/C++ 微架构/算法改造 | `kpbot-code-optimizer` |
| MariaDB 专属架构/部署/验证/热点/配置与源码优化 | 本域五个成员 |

### 准入判据

新增成员须满足：

- 结论落在 **MariaDB 应用自身**（架构、部署、验证、热点、配置/源码优化），
不是通用 OS/网络/编译理论。
- 有明确的输入/输出契约、停止条件、失败处理与回滚方式。
- 涉及变更的内容必须区分只读采集、dry-run、低风险在线变更、需重启变更、需重编译变更。
- 有可复现的验证入口（evals 或 skill 内 `cases/`）。
- 不写入个人环境绝对路径、私网 IP、凭据；示例统一用变量占位。

### 安装与校验

- 领域分组只存在于源码树；`install.sh` 会将五个成员平铺安装。
- 完整性校验（结构、链接、锚点、evals、敏感信息）：
`bash mariadb-architecture/cases/skill-integrity/run.sh`
- 所有成员均提供 `evals/evals.json`；变更后应重跑完整性用例与仓库测试。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/database-storage/**`

## 子域：Nebula Graph（原 nebula-optimize/ 分组文档）


NebulaGraph 3.8.0 这个应用从**架构理解 → 编译部署 → 正确性/性能验证 → 热点归因 →
配置/源码优化**的完整调优链路。五个成员各自独立可调用，组合起来覆盖一次完整的
Nebula 性能优化闭环。

> `nebula-optimize/` 本身是源码树中的领域分组，不是独立 skill；安装时五个成员会被
> 平铺到 `<tool>/skills/<skill-name>/`，由 Claude Code / OpenCode 一层发现。

### 成员

| Skill | 职责 | 典型入口 |
|-------|------|---------|
| [`nebula-architecture`](nebula-architecture/SKILL.md) | 三服务架构、查询/写入链路、Thrift/端口、MetaClient、Raft、RocksDB Key 编码、线程与 folly 模型、配置地图、源码路径（被动只读知识库） | “这条查询怎么走到 RocksDB”“Key 怎么编码”“Go2 为什么瓶颈在 storaged” |
| [`nebula-build-deployment`](nebula-build-deployment/SKILL.md) | aarch64 编译、third-party 3.3/jemalloc、standalone/1P 分布式、NUMA/端口/配置模板、LDBC 导入、备份恢复、版本切换与回滚；含只读 `preflight_check.sh` | “从零部署”“恢复备份”“换二进制/升级” |
| [`nebula-test-verification`](nebula-test-verification/SKILL.md) | ctest/TCK/nGQL 冒烟/数据对账、LDBC 五场景 k6、双 k6 直连、C++/Python 基准、A/B 口径与噪声判定；含只读 `smoke_test.sh` | “优化有没有效果”“功能有没有坏”“压测怎么跑” |
| [`nebula-hotspot-analysis`](nebula-hotspot-analysis/SKILL.md) | perf/火焰图/off-CPU/Topdown/HTTP stats、线程与 folly 模型、五场景热点迁移与归因；含 dry-run `collect_profile.sh` | “慢在哪”“为什么 graphd CPU 高”“为什么 Go3 CPU 低” |
| [`nebula-performance-optimization`](nebula-performance-optimization/SKILL.md) | 部署/线程/缓存/WAL/compaction 配置、LTO/LSE/jemalloc、Value SSO/BFS flat_map/哈希/迭代器/schema 缓存及负结果；含 `verify_build_opts.sh` | “怎么调”“改哪里”“收益多少”“负收益怎么回滚” |

### 域内路由

```
只想理解系统            → nebula-architecture
要从零装/恢复/升级      → nebula-build-deployment
要证明对/证明快         → nebula-test-verification
要知道慢在哪/为什么慢   → nebula-hotspot-analysis
要把证据变成改动        → nebula-performance-optimization
```

一次典型的优化闭环：

```
architecture（理解链路）
  → build-deployment（起环境、导数据、验收）
  → test-verification（基线 + 正确性门禁）
  → hotspot-analysis（定位瓶颈机制）
  → performance-optimization（单变量优化）
  → test-verification（同口径 A/B）
  → 保留或回滚
```

### 与插件内其他 skill 的边界

| 问题 | 去哪里 |
|------|--------|
| OS governor/THP/大页/irqbalance/ulimit | `kpbot-app-tuner` 的 `os-optimization` |
| BIOS SMT/C-State/NUMA/内存频率 | `bios-optimization` |
| 网卡队列/RSS/RPS/中断 | `network-optimization` |
| CPU 绑核/NUMA 布局/线程亲和 | `cpu-affinity-optimization` |
| 通用 C/C++ 向量化/循环/汇编 | `kpbot-code-optimizer` |
| Nebula 专属 Key/容器/Value/迭代器/schema 改动 | 本域 `nebula-performance-optimization` |
| 纯部署/编译/导数据 | 本域 `nebula-build-deployment` |
| 纯压测/正确性/A/B | 本域 `nebula-test-verification` |

### 准入判据

新增成员须满足：

- 结论落在 **NebulaGraph 应用自身**（架构、部署、验证、热点、配置/源码优化），
  不是通用 OS/网络/编译理论。
- 有明确的输入/输出契约、停止条件、失败处理与回滚方式。
- 涉及变更的内容必须区分只读采集、dry-run、低风险在线变更、需重启变更、需重编译变更。
- 有可复现的验证入口（evals 或 skill 内 `cases/`）。
- 不写入个人环境绝对路径、私网 IP、凭据；示例统一用变量占位。

### 安装与校验

- 领域分组只存在于源码树；`install.sh` 会将五个成员平铺安装。
- 完整性校验（结构、链接、锚点、evals、敏感信息）：
  `bash nebula-architecture/cases/skill-integrity/run.sh`
- 所有成员均提供 `evals/evals.json`；变更后应重跑完整性用例与仓库测试。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/database-storage/**`

## 子域：OceanBase（原 oceanbase-optimize/ 分组文档）


OceanBase CE 4.3.5（源码树 4.3.5_CE_BP5_HF2）从**架构理解 → 编译部署 → 正确性/性能验证 → 热点归因 →
OS/配置/编译/源码优化**的完整调优链路。五个成员各自独立可调用，组合起来覆盖一次完整的
OceanBase 性能优化闭环。

> `oceanbase-optimize/` 本身是源码树中的领域分组，不是独立 skill；安装时五个成员会被
> 平铺到 `<tool>/skills/<skill-name>/`，由 Claude Code / OpenCode 一层发现。

### 成员

| Skill | 职责 | 典型入口 |
|-------|------|---------|
| [`oceanbase-architecture`](oceanbase-architecture/SKILL.md) | 源码架构与运行视图的只读知识库：obproxy 无状态转发、observer 单进程多线程 + OMT 多租户、资源单元/租户/Zone、Paxos/PALF 三副本、LS 与分区、LSM-Tree（MemTable + mini/minor/major SSTable）与转储合并、SQL 解析/改写/优化/执行全链路、DML → MemTable → Redo → 2PC、五层内存与分配器、TG 线程组（sql_nio/worker/ApplySrv/ReplaySrv）、锁与事务、参数地图、关键源码路径 | “这条 SQL 怎么走到 MemTable”“LSM 怎么转储合并”“线程组怎么划分” |
| [`oceanbase-build-deployment`](oceanbase-build-deployment/SKILL.md) | clang/LLVM 工具链与 deps/init 三方依赖、build.sh 模式（release/perf/rpm；LTO、AutoFDO、HOTFUNC、BOLT、LSE/NOLSE）、mydeploy install.cfg 与 cluster_install.sh、单机/三副本部署、租户与资源单元（primary_zone/locality）、NUMA/cgroup/绑核、OS 基线（THP、swap、sysctl、64K 页、nf_conntrack、sockmap）、验收、启停顺序、备份恢复、升级与回滚 | “从零部署”“建租户”“升级/回滚” |
| [`oceanbase-test-verification`](oceanbase-test-verification/SKILL.md) | 编译/部署验收、DBA 视图与 GV$ 指标核对、SQL 冒烟（计数/抽样/写回读/事务/主副本）、sysbench 1.0.20 五场景（write_only、read_only、point_select、insert、update_non_index）、交易类业务模型、32U/64U/128U 与单实例/多实例/三副本、obproxy 连接、指标口径（QPS/TPS、成功率、avg/P95/P99、CPU、客户端瓶颈）、A/B 同口径复测与噪声判定、结果归档 | “优化有没有效果”“功能有没有坏”“压测怎么跑” |
| [`oceanbase-hotspot-analysis`](oceanbase-hotspot-analysis/SKILL.md) | 按场景（write_only、read_only、point_select、insert、update、交易类业务模型）采集 perf/火焰图、on/off-CPU、Topdown/PMU、SPE topdelay、htop/pidstat/mpstat、obproxy 火焰图、GV$SYSSTAT 与线程状态视图、sockmap/eBPF；结合 sql_nio/worker/ApplySrv/ReplaySrv/冻结合并线程做归因，覆盖排序与字符比较、微块解码、DAS 归并、内存分配、锁与 KV Cache、redo/转储、跨 NUMA/跨 P、L3 Bound 等机制 | “慢在哪”“为什么 P99 高”“CPU 利用率为什么低” |
| [`oceanbase-performance-optimization`](oceanbase-performance-optimization/SKILL.md) | OS/部署（cgroup 绑 NUMA 与 1NPS、numa_distance/node_reclaim_distance、migratepages、grub nohz/idle=poll/kpti、nf_conntrack、64K 页、sockmap/SMC-D、uncore turbo、网卡中断与 VF、obproxy/sysbench 亲和）+ OB 配置（cpu/memory/net_thread_count、租户 Unit、freeze_trigger、memstore、限流、排序内存、审计）+ 编译（LLVM for openEuler、LSE/NOLSE、LTO/AutoFDO/HOTFUNC/BOLT/CSPGO、-mtune）+ 源码（ApplySrv 自适应线程、sql_nio-worker 多队列亲和、gettimeofday 消除、serialize/prefetch/false sharing）及其适用条件、风险与回滚 | “怎么调”“改哪里”“收益多少”“负收益怎么回滚” |

### 域内路由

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

### 与插件内其他 skill 的边界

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

### 准入判据

新增成员须满足：

- 结论落在 **OceanBase 应用自身**（架构、部署、验证、热点、OS/配置/编译/源码优化），
  不是通用 OS/网络/编译理论。
- 有明确的输入/输出契约、停止条件、失败处理与回滚方式。
- 涉及变更的内容必须区分只读采集、dry-run、低风险在线变更、需重启变更、需重编译变更。
- 有可复现的验证入口（`evals/` 或 skill 内 `cases/`）。
- 只读知识库成员保持被动调用与无副作用（参见 `oceanbase-architecture`）。

## 子域：PostgreSQL 图（原 pggraph-optimize/ 分组文档）


pgGraph 0.1.8（PostgreSQL 的 Rust/pgrx 图扩展）从**架构理解 → 编译部署 → 正确性/性能验证 →
热点归因 → 配置/源码优化**的完整调优链路。域共五个成员，按系列 PR 交付（见下表状态列），
各自独立可调用，组合起来覆盖一次完整的 pgGraph 性能优化闭环。

> `pggraph-optimize/` 本身是源码树中的领域分组（以本 DOMAIN.md 登记），不是独立 skill；
> `install.sh` 递归进入本分组后，把**当时已合入**的成员平铺安装到
> `<tool>/skills/<skill-name>/`，由 Claude Code / OpenCode 一层发现。

### 成员

| Skill | 状态 | 职责 | 典型入口 |
|-------|------|------|---------|
| [`pggraph-architecture`](pggraph-architecture/SKILL.md) | 已交付（随本 PR） | 源表/派生图模型、pgrx 后端进程、CSR/反向 CSR、ResolutionIndex、FilterIndex、`.pggraph` 工件、同步覆盖层、查询/构建/搜索/GQL/连通分量链路、GUC 与源码路径（被动只读知识库） | “pgGraph 怎么把表变成图”“为什么每 backend 一份内存”“`.pggraph` 里有什么” |
| [`pggraph-build-deployment`](pggraph-build-deployment/SKILL.md) | 待合入（系列 PR） | PostgreSQL 14–18 + Rust 1.96 + pgrx 0.19.1 编译、cargo pgrx install、本地/容器部署、PG 参数与连接模型、LDBC/Panama 数据导入与注册、建图、备份恢复、版本切换与回滚；含只读 `preflight_check.sh` | “从零编译”“装扩展”“导入 LDBC”“graph.build 卡住” |
| [`pggraph-test-verification`](pggraph-test-verification/SKILL.md) | 待合入（系列 PR） | pgrx/Rust 单测、冒烟 SQL、LDBC/Panama hot/throughput 基准、result_checksum、SQL JOIN 独立 Oracle、图不变量对账、A/B 口径与噪声判定；含临时库隔离冒烟 `smoke_test.sh`（自建并清理一次性数据库，CREATEDB 权限，非只读采集） | “优化有没有效果”“结果对不对”“压测怎么跑”“checksum 一致就够吗” |
| [`pggraph-hotspot-analysis`](pggraph-hotspot-analysis/SKILL.md) | 待合入（系列 PR） | perf/flamegraph、off-CPU、Topdown、`pg_stat_activity`、`pg_stat_statements`、`EXPLAIN ANALYZE`、per-backend 内存与加载开销；component/traverse/search/path 场景热点，客户端 GIL 与缓存争用的判别；含 dry-run `collect_profile.sh` | “慢在哪”“为什么 96 并发 CPU 只有 40%”“为什么 component_stats 慢” |
| [`pggraph-performance-optimization`](pggraph-performance-optimization/SKILL.md) | 待合入（系列 PR） | 部署/连接/缓存/GUC、csr_readonly 与 mutable_overlay、Rust release/LTO/target-cpu、UnionFind/node_deleted/component_sizes/数值排序、hydrate/String/SPI、反向 CSR 共享与 checksum 跳过等候选及负结果；含 `verify_build_opts.sh` | “怎么调”“改哪里”“收益多少”“负收益怎么回滚” |

### 域内路由

```
只想理解系统            → pggraph-architecture
要装扩展/导数据/建图    → pggraph-build-deployment
要证明对/证明快         → pggraph-test-verification
要知道慢在哪/为什么慢   → pggraph-hotspot-analysis
要把证据变成改动        → pggraph-performance-optimization
```

一次典型的优化闭环：

```
architecture（理解源表/CSR/后端进程）
  → build-deployment（编译、起 PG、导数据、build）
  → test-verification（SQL JOIN Oracle + 基线 + checksum）
  → hotspot-analysis（perf/等待/内存归因）
  → performance-optimization（单变量优化）
  → test-verification（同口径 A/B + 正确性门禁）
  → 保留或回滚
```

数据路径在此闭环中分两条且**互不兼容**：基准/导入用 LDBC v1 `CsvBasic`
（build-deployment §1，`postgres` 库）；driver 验证用 v2
`composite-merged-fk`（test-verification，另建 `ldbcsnb` 库）。

### 与插件内其他 skill 的边界

| 问题 | 去哪里 |
|------|--------|
| OS governor/THP/大页/irqbalance/ulimit | `kpbot-app-tuner` 的 `os-optimization` |
| BIOS SMT/C-State/NUMA/内存频率 | `bios-optimization` |
| 网卡队列/RSS/RPS/中断 | `network-optimization` |
| CPU 绑核/NUMA 布局/线程亲和 | `cpu-affinity-optimization` |
| 通用 C/C++/Rust 向量化、循环、汇编 | `kpbot-code-optimizer` |
| PostgreSQL 通用调参/索引/执行计划 | 先用本域 `pggraph-performance-optimization` 的 PG 段，再回到通用 DB 方法 |
| pgGraph 专属 CSR/工件/注册/同步/源码改动 | 本域 `pggraph-performance-optimization` |
| 纯编译/部署/导数据 | 本域 `pggraph-build-deployment` |
| 纯压测/正确性/A/B | 本域 `pggraph-test-verification` |

### 准入判据

新增成员须满足：

- 结论落在 **pgGraph 应用自身**（架构、部署、验证、热点、配置/源码优化），
  不是通用 PostgreSQL 调优或通用 Rust 微架构理论。
- 有明确的输入/输出契约、停止条件、失败处理与回滚方式。
- 涉及变更的内容必须区分只读采集、dry-run、低风险在线变更、需重启变更、需重编译变更。
- 有可复现的验证入口（evals 或 skill 内 `cases/`）。
- 不写入个人环境绝对路径、私网 IP、凭据；示例统一用变量占位。
- 所有性能数字标注环境、数据集身份与轮次；不同文档/不同数据集的数字不可直接横比。

### 安装与校验

- `install.sh` 依赖本 DOMAIN.md 识别领域分组，随后把已合入的成员平铺安装（含本文件的一并合入）。
- 完整性校验（结构、链接、锚点、evals、敏感信息；位于 pggraph-architecture，随系列首 PR 交付）：
  `bash pggraph-architecture/cases/skill-integrity/run.sh`（缺失的姊妹 skill 记为 pending 而非失败）
- 所有成员均提供 `evals/evals.json`；变更后应重跑完整性用例与仓库测试。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/database-storage/**`

## 子域：PostgreSQL（原 pgsql-optimize/ 分组文档）


PostgreSQL 17/18（重点 17.5/18.3，ARM aarch64/鲲鹏实测口径）从**架构理解 → 编译部署 →
正确性/性能验证 → 热点归因 → 配置/源码优化**的完整调优链路。域共五个成员，按系列 PR
交付（见下表状态列），各自独立可调用，组合起来覆盖一次完整的 PostgreSQL 性能优化闭环。

> `pgsql-optimize/` 本身是源码树中的领域分组（以本 DOMAIN.md 登记），不是独立 skill；
> `install.sh` 递归进入本分组后，把**当时已合入**的成员平铺安装到
> `<tool>/skills/<skill-name>/`，由 Claude Code / OpenCode 一层发现。

### 成员

| Skill | 状态 | 职责 | 典型入口 |
|-------|------|------|---------|
| [`pgsql-architecture`](pgsql-architecture/SKILL.md) | 已交付（随本 PR） | 一连接一进程模型与 fork 共享内存语义、SQL 引擎链路（计划缓存/执行器）、缓冲区管理器（BufferAlloc/dynahash/分区锁）、LWLock 与 Lock Hash Table、WAL/MVCC/提交链路、GUC 与源码路径（被动只读知识库） | “ReadBuffer 里面到底做了什么”“为什么每个连接一个进程”“BufMappingLock 锁的是什么” |
| [`pgsql-build-deployment`](pgsql-build-deployment/SKILL.md) | 待合入（系列 PR） | 源码编译（configure/make、LTO/LSE/outline-atomics）、contrib 扩展开发与安装（pg_buffer_stats 等自研观测扩展、补丁管理）、initdb/部署/GUC 模板、版本切换与二进制备份回滚；含只读 `preflight_check.sh` | “从零编译 PG”“装 contrib 扩展”“打补丁后怎么部署回滚” |
| [`pgsql-test-verification`](pgsql-test-verification/SKILL.md) | 待合入（系列 PR） | 只读 SQL 冒烟、源码 ST/UT 测试（src/test/**、t/*.pl）、sysbench 三负载基准与预热口径、pg_stat_statements/pg_buffercache/pg_buffer_stats 观测对账、A/B 同口径与噪声判定；含只读 `smoke_test.sh` | “优化有没有效果”“结果对不对”“三负载基线怎么跑” |
| [`pgsql-hotspot-analysis`](pgsql-hotspot-analysis/SKILL.md) | 待合入（系列 PR） | perf 火焰图/Topdown/等待事件采样/off-CPU 采集方法，ro/rw/wo 三负载热点画像（网络 epoll、计划缓存、buffer 淘汰刷脏链、WAL 提交自旋、LWLock 等待队列锁）；含 dry-run `collect_profile.sh` | “慢在哪”“为什么写负载 IPC 只有 0.23”“LWLockWaitListLock 是什么” |
| [`pgsql-performance-optimization`](pgsql-performance-optimization/SKILL.md) | 待合入（系列 PR） | 计划缓存/GUC 调参、NUM_BUFFER_PARTITIONS 分区数扩容（生日碰撞数学与补丁）、shared_buffers 元数据代价、HNSW/pgvector 检索路径优化与 CAS 竞争观测、WAL/提交参数、编译选项（LTO/LSE）；含 `verify_build_opts.sh` | “怎么调”“分区数为什么从 128 到 512”“shared_buffers 为什么不是越大越好” |

### 域内路由

```
只想理解系统/源码机制   → pgsql-architecture
要编译/装扩展/打补丁    → pgsql-build-deployment
要证明对/证明快         → pgsql-test-verification
要知道慢在哪/为什么慢   → pgsql-hotspot-analysis
要把证据变成改动        → pgsql-performance-optimization
```

一次典型的优化闭环：

```
architecture（理解进程/缓冲区/锁模型）
  → build-deployment（编译、起库、装观测扩展、打补丁）
  → test-verification（冒烟 + sysbench 三负载基线）
  → hotspot-analysis（perf/Topdown/等待事件归因）
  → performance-optimization（单变量优化：GUC/补丁/编译）
  → test-verification（同口径 A/B + 正确性门禁）
  → 保留或回滚
```

### 与插件内其他 skill 的边界

| 问题 | 去哪里 |
|------|--------|
| OS governor/THP/大页/irqbalance/ulimit | `kpbot-app-tuner` 的 `os-optimization` |
| BIOS SMT/C-State/NUMA/内存频率 | `bios-optimization` |
| CPU 绑核/NUMA 布局/线程亲和 | `cpu-affinity-optimization` |
| 通用 C/C++ 向量化、循环、汇编 | `kpbot-code-optimizer` |
| pgGraph（Rust/pgrx 图扩展）专属优化 | `pggraph-optimize` 域 |
| NebulaGraph 图数据库 | `nebula-optimize` 域 |
| PostgreSQL 本体（GUC/锁/缓冲区/源码补丁/扩展开发） | 本域 |
| 纯编译/部署/装扩展 | 本域 `pgsql-build-deployment` |
| 纯压测/正确性/A/B | 本域 `pgsql-test-verification` |

### 准入判据

新增成员须满足：

1. 与既有成员职责不重叠（新场景先在本表登记再动笔）；
2. 被动知识类 skill 只描述事实与机制，不含可执行步骤；
3. 主动类 skill 的可执行内容全部走“变量化路径 + 只读优先 + 破坏性操作显式确认”；
4. 实测数字必须带口径（版本/环境/负载/轮次），负结果与未验证候选明确区分；
5. 交付物通过 `pgsql-architecture/cases/skill-integrity/` 的完整性检查。

### Review owners

- 源码/机制表述（architecture/performance 的源码引文）：以目标版本源码为准
  （`src/backend/`、`src/include/`），检视时逐条核对函数名与行号口径；
- 脚本纪律：与 nebula/pggraph 家族同款（shebang、bash -n、退出码 2=用法/3=目录冲突、
  输出目录已存在即拒绝、凭据不落盘不进 argv）。

## 附：code-optimizer 侧原 storage/ 分组文档（占位，写于本域尚无成员时）


块设备 / 文件系统 / NVMe / 分布式存储与对象存储这一层的性能优化技能归属地。

### 当前状态

本仓库目前**没有**存储专项 skill。存储经验只以三种形态零散存在，均**不搬**：

| 现存位置 | 内容 | 为什么不搬 |
|---|---|---|
| `sra-dag-tuning`（方法总表 4.8 / 1.20 / 6.2 与 3.x 节） | 磁盘 IO 调度器与文件系统、在线特征存储、分级存储、`libaio`/`io_uring` 批量提交示例 | 它们是搜推 DAG 全栈方法里的**一层**，脱离业务链路没有独立使能流程 |
| `use-analysis` | USE 分析法里的磁盘 IO 使用率/饱和度/错误率检查（`iostat`/`vmstat`） | 它是跨资源的**排查器**，不承担某一层的优化方法 |
| `Plugins/domains/os-system-tuning/io-optimization`、`hardware-upgrade-analysis` | 磁盘 IO 瓶颈分支、`fio`/IOPS 选型 | 是 `kpbot-app-tuner` 主框架的内部子技能（PR14 起为同级目录，由 `skill.yaml` 的 parent 关联），独立成 skill 会切断主框架的候选路由 |

压缩层（`openzl-compression-tuning`、`openzl-bench-protocol`）属于数据格式 codec 吞吐，**不属于本域**。

### 准入判据（新 skill 落本域的条件）

1. 结论落在**存储栈的某一层**：块层调度与队列（`nr_requests`、`mq-deadline`/`none`）、文件系统与挂载参数（ext4/xfs、`noatime`、`data=`）、
   NVMe 多队列与中断/IRQ 亲和、页缓存与回写（`dirty_ratio`、`dirty_expire`）、异步 IO 接口（`io_uring`/`libaio` 批量提交）、
   分布式存储客户端（Ceph RBD/CephFS、NFS、对象存储 SDK 并发）；
2. 有可复现的基线口径：`fio` 三档（4K 随机读 IOPS/时延、顺序带宽、混合读写 70/30）+ 设备型号/固件/文件系统/挂载参数；
   没有基线先立 issue 写方法论，不先落 skill；
3. 与邻域的边界：结论落在**业务代码**归 `code-optimizer` 现有 skill 或 `microservice/`；落在**业务配置**归 `app-tuner`；
   落在 **HBM→Host→SSD 分层**归 `ascend_kunpeng/`（跨 NPU/CPU 的存储分层由该域裁定）；落在**向量索引落盘/预取**归 `vectordb/`。

### 候选成员方向（未立项，等素材）

- `storage-io-stack-tuning`（规划中的 skill，尚未提交）：块层 → NVMe 多队列/中断亲和 → 挂载参数 → 页缓存/回写 → `io_uring` 批量提交，配 `fio` 基线口径。
- `feature-store-tiering`：从 `sra-dag-tuning` 的 1.20/6.2 抽出特征库内存/SSD 分层的独立使能流程。

两条都需要真实压测记录（设备型号、`fio` 原始输出、业务侧收益）才能写成 skill；只有方法论骨架的不建。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/database-storage/**`
- 首个成员落地时，把「当前状态」一节替换为成员路由表。
