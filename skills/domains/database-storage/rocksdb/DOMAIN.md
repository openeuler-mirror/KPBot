# RocksDB（database-storage 子领域）

RocksDB 嵌入式 KV 引擎的基线部署与测试、瓶颈诊断，以及 CRC 与内存分配热点优化。

- 发布插件：`kpbot-db-rocksdb`（Claude Code：`/plugin install kpbot-db-rocksdb@kpbot-marketplace`；install.sh：`--plugins kpbot-db-rocksdb`）
- 所属领域：[数据库与存储域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`rocksdb-bottleneck-analysis`](rocksdb-bottleneck-analysis/SKILL.md) | `kpbot-db-rocksdb` | public | 当 RocksDB 慢读慢写、P99 尾延迟、写停顿、compaction 抖动原因不明或用户要求热点分析时使用 |
| [`rocksdb-crc-optimization`](rocksdb-crc-optimization/SKILL.md) | `kpbot-db-rocksdb` | public | 当瓶颈定位到 CRC32C/校验热点，或用户要求 checksum 硬件加速、ISA-L/SVE2 选型、修复 RocksDB CRC 构建未启用硬件路径时使用 |
| [`rocksdb-deploy-baseline`](rocksdb-deploy-baseline/SKILL.md) | `kpbot-db-rocksdb` | public | 部署 RocksDB 单实例基线测试所需的依赖和构建产物 |
| [`rocksdb-perf-diagnostics`](rocksdb-perf-diagnostics/SKILL.md) | `kpbot-db-rocksdb` | public | 诊断并实际执行 RocksDB 性能优化 |
| [`rocksdb-tcmalloc-optimization`](rocksdb-tcmalloc-optimization/SKILL.md) | `kpbot-db-rocksdb` | public | 当瓶颈定位到 malloc/free 内存分配热点时使用 |
| [`rocksdb-test-baseline`](rocksdb-test-baseline/SKILL.md) | `kpbot-db-rocksdb` | public | 使用已部署的 RocksDB/YCSB 产物执行 RocksDB 单实例基线性能测试 |
| [`rocksdb-workflow-baseline`](rocksdb-workflow-baseline/SKILL.md) | `kpbot-db-rocksdb` | public | 总工作流：先调用 rocksdb-deploy-baseline 构建基线产物，再调用 rocksdb-test-baseline 完成 RocksDB 单实例基线性能测试 |
<!-- END GENERATED:members -->

## 域内路由（取自原 `storage/` 分组文档）

- 问题落在引擎参数与读写路径（stall、compaction、cache 命中）→ `rocksdb-perf-diagnostics`；原因不明、需要先做热点分析 → `rocksdb-bottleneck-analysis`
- 瓶颈定位到 CRC32C/校验热点 → `rocksdb-crc-optimization`；定位到 malloc/free 分配热点 → `rocksdb-tcmalloc-optimization`
- 需要基线构建、部署产物或 `deploy.env` → `rocksdb-deploy-baseline`
- 需要执行 100W 基线测试、报告或数据备份 → `rocksdb-test-baseline`
- 需要完整基线流程或只部署/只测试调度 → `rocksdb-workflow-baseline`
- 问题落在系统栈（磁盘 IO 调度、挂载参数、页缓存、NVMe 队列）→ [os-system-tuning 域](../../os-system-tuning/DOMAIN.md) 对应技能；落在业务代码的存储访问模式 → `code-optimizer`
- 以 RocksDB 为存储层的 Redis 协议服务（Kvrocks 派生）→ 子领域 [`redis`](../redis/DOMAIN.md)；MariaDB 的 MyRocks 引擎问题从 [`mariadb`](../mariadb/DOMAIN.md) 路由过来

## 验收口径

基线口径：100W 记录、YCSB 默认 value、固定 RocksDB 6.26.1 / YCSB commit `19e885f7`，报告包含分操作延迟和数据备份路径。纯只读体检类成员沿用该基线。
