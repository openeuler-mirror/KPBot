# Redis 与 Kvrocks（database-storage 子领域）

Redis 与 Kvrocks 派生 KV 服务（Redis 协议族）的部署、架构、热点分析、性能优化、YCSB 验证与接口微基准。

- 发布插件：`kpbot-db-redis`（Claude Code：`/plugin install kpbot-db-redis@kpbot-marketplace`；install.sh：`--plugins kpbot-db-redis`）
- 所属领域：[数据库与存储域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`interface-microbench-suite`](interface-microbench-suite/SKILL.md) | `kpbot-db-redis` | public | 在 libevent 源码树内接入并运行 5 个按 Kvrocks 真实 RESP 负载构造的 C 库接口微基准 （evbuffer_add / evbuffer_readln / evbuffer_drain / bufferevent_… |
| [`kv-service-architecture`](kv-service-architecture/SKILL.md) | `kpbot-db-redis` | public | KV 服务（XBase = Apache Kvrocks 派生的 proxy + datanode 双角色，客户端走 Redis RESP）的 进程/线程架构、请求与响应链路、代理层与存储层职责切分、瓶颈分层判据、配置与容量配比 知识库（只… |
| [`kv-service-build-deployment`](kv-service-build-deployment/SKILL.md) | `kpbot-db-redis` | public | KV 双角色服务（kvrocks fork：kvrocks-proxy + kvrocks-datanode）的可复现构建、部署与快照恢复： kvrocks 与本地 rocksdb/brpc 联编及构建噪声治理、aarch64/工具链条件化… |
| [`kv-service-hotspot-analysis`](kv-service-hotspot-analysis/SKILL.md) | `kpbot-db-redis` | public | KV 代理服务（kvrocks-proxy + kvrocks-datanode）的分层瓶颈归因与缓存一致性证据链： 进程→线程→函数→机制逐层下钻，用 self/cum 判断谁在等谁在算，六路观测 （mpstat/pidstat/perf… |
| [`kv-service-performance-optimization`](kv-service-performance-optimization/SKILL.md) | `kpbot-db-redis` | public | KV 代理服务（Kvrocks 派生 proxy + datanode 双角色）的性能优化 playbook：按“异步派发 → 完成队列交接 → worker-local 批处理 → accept 轮转 → 消 epoll_ctl → br… |
| [`kv-service-test-verification`](kv-service-test-verification/SKILL.md) | `kpbot-db-redis` | public | KV 服务（XBase proxy + datanode 双角色）YCSB 基线的执行、验收与归档：固定数据快照、 warmup（只采 CPU）与 formal（不采监控）相位、多 JVM HDR 直方图合并分位、运行有效性门禁 （操作总数… |
| [`redis-deploy`](redis-deploy/SKILL.md) | `kpbot-db-redis` | public | Redis 环境部署技能（Linux，aarch64/x86_64 通用） |
| [`redis-optimize`](redis-optimize/SKILL.md) | `kpbot-db-redis` | public | Redis 场景专属性能优化技能（鲲鹏/ARM 与 x86 Linux 通用） |
<!-- END GENERATED:members -->

## 域内路由

- Redis 单机/同机多实例的部署、升级、卸载 → `redis-deploy`；Redis 场景性能优化 → `redis-optimize`
- Kvrocks 派生 KV 服务（proxy + datanode 双角色）：架构与瓶颈分层知识 → `kv-service-architecture`；构建部署与快照恢复 → `kv-service-build-deployment`；分层瓶颈归因 → `kv-service-hotspot-analysis`；优化 playbook → `kv-service-performance-optimization`；YCSB 基线执行与验收 → `kv-service-test-verification`
- libevent 接口层微基准（按 Kvrocks RESP 负载构造）→ `interface-microbench-suite`
- 问题落在 RocksDB 引擎本身（compaction、write stall、block cache）→ 子领域 [`rocksdb`](../rocksdb/DOMAIN.md)
