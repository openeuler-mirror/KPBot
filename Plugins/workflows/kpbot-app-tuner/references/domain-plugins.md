# 领域插件索引

> 由 `tools/build_domain_docs.py` 从各领域的 `domain.yaml` 与 `catalog/packages.json` 生成，请勿手改。

已拆分为子领域插件的领域，其技能**只在安装了对应插件时**才存在。诊断确定目标系统后，
若下表中对应插件的技能不在当前可用技能里，不得静默跳过该方向：在报告与交互中明确提示用户
安装该插件（或整域 bundle），并说明缺失插件对结论的影响。

安装方式：

- Claude Code：`/plugin install <插件>@kpbot-marketplace`（依赖会一并安装）
- install.sh：`bash install.sh project <claude|opencode|codex> --plugins <插件>[,<插件>...]`

## 子领域插件

| 插件 | 领域 / 子领域 | 适用场景 | 依赖插件 |
|---|---|---|---|
| `kpbot-db-mysql` | database-storage / mysql | MySQL 8.0（兼容 Percona Server）的架构、物理机/容器/虚机部署、热点分析、配置/OS/源码优化与验证 | — |
| `kpbot-db-mariadb` | database-storage / mariadb | MariaDB 10.11（兼容 10.3）的架构、构建部署、热点分析、性能优化与验证 | — |
| `kpbot-db-oceanbase` | database-storage / oceanbase | OceanBase CE 4.3 的架构、构建部署、热点分析、性能优化与验证 | — |
| `kpbot-db-postgresql` | database-storage / postgresql | PostgreSQL 17/18 的架构、源码构建部署、热点分析、性能优化与验证 | — |
| `kpbot-db-pggraph` | database-storage / pggraph | pgGraph（PostgreSQL 的 Rust/pgrx 图扩展）的架构、构建部署、热点分析、性能优化与验证 | — |
| `kpbot-db-nebula` | database-storage / nebula | NebulaGraph 3.8 的架构、构建部署、热点分析、性能优化与验证 | — |
| `kpbot-db-rocksdb` | database-storage / rocksdb | RocksDB 嵌入式 KV 引擎的基线部署与测试、瓶颈诊断，以及 CRC 与内存分配热点优化 | — |
| `kpbot-db-redis` | database-storage / redis | Redis 与 Kvrocks 派生 KV 服务（Redis 协议族）的部署、架构、热点分析、性能优化、YCSB 验证与接口微基准 | `kpbot-tools-async`, `kpbot-tools-profiling` |
| `kpbot-storage-ceph` | database-storage / ceph | Ceph 块/文件/对象存储的源码编译、安装、部署、扩容与参数调优 | — |
| `kpbot-storage-parallel-fs` | database-storage / parallel-fs | DeepSeek 3FS 与 Lustre 并行文件系统的部署、参数调优与热点代码优化 | — |
| `kpbot-db-olap` | database-storage / olap | ClickHouse 与 Apache Doris 的部署、环境检查与有界只读基准 | — |

## 整域 bundle

| 插件 | 领域 | 说明 |
|---|---|---|
| `kpbot-database-storage` | database-storage | 数据库与存储域全部子领域插件：MySQL、MariaDB、OceanBase、PostgreSQL、pgGraph、NebulaGraph、RocksDB、Redis/Kvrocks、Ceph、3FS/Lustre、ClickHouse/Doris |
