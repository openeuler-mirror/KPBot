# NebulaGraph（database-storage 子领域）

NebulaGraph 3.8 的架构、构建部署、热点分析、性能优化与验证。

- 发布插件：`kpbot-db-nebula`（Claude Code：`/plugin install kpbot-db-nebula@kpbot-marketplace`；install.sh：`--plugins kpbot-db-nebula`）
- 所属领域：[数据库与存储域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`nebula-architecture`](nebula-architecture/SKILL.md) | `kpbot-db-nebula` | public | NebulaGraph 3.8.0 源码架构与运行视图（只读知识库）：三服务（metad / graphd / storaged） 职责、standalone 与分布式进程模型、查询/写入全链路、Thrift 服务与端口、MetaClien… |
| [`nebula-build-deployment`](nebula-build-deployment/SKILL.md) | `kpbot-db-nebula` | public | NebulaGraph 3.8.0 在鲲鹏/ARM64（aarch64）与 openEuler 上的编译、部署、数据导入、备份恢复 与版本切换：系统依赖与 third-party 3.3、jemalloc 5.3.1、CMake/Ninja… |
| [`nebula-hotspot-analysis`](nebula-hotspot-analysis/SKILL.md) | `kpbot-db-nebula` | public | NebulaGraph 3.8.0 热点分析与 profiling：按场景（Go1/Go2/Go3、FindShortestPath、Insert） 采集 perf 火焰图、on/off-CPU、Topdown 微架构指标、HTTP /st… |
| [`nebula-performance-optimization`](nebula-performance-optimization/SKILL.md) | `kpbot-db-nebula` | public | NebulaGraph 3.8.0 性能优化（配置 + 源码）：部署拓扑/实例数/绑核/分区、线程与队列、 RocksDB Block Cache/写缓冲/WAL/compaction、optimizer/MemoryTracker/日志、… |
| [`nebula-test-verification`](nebula-test-verification/SKILL.md) | `kpbot-db-nebula` | public | NebulaGraph 3.8.0 的正确性与性能验证：构建验证、ctest 单元测试、TCK/pytest-bdd、 nGQL 冒烟（GO/MATCH/LOOKUP/FETCH/GET SUBGRAPH/INSERT 回读/最短路径逐对比… |
<!-- END GENERATED:members -->

## 子域说明（原 `nebula-optimize/` 分组文档，按原文保留）

> 以下为迁入前分组文档原文，标题降一级；成员与发布插件以上方生成的成员表为准。

NebulaGraph 3.8.0 这个应用从**架构理解 → 编译部署 → 正确性/性能验证 → 热点归因 →
配置/源码优化**的完整调优链路。五个成员各自独立可调用，组合起来覆盖一次完整的
Nebula 性能优化闭环。

> `nebula-optimize/` 本身是源码树中的领域分组，不是独立 skill；安装时五个成员会被
> 平铺到 `<tool>/skills/<skill-name>/`，由 Claude Code / OpenCode 一层发现。

#### 成员

| Skill | 职责 | 典型入口 |
|-------|------|---------|
| [`nebula-architecture`](nebula-architecture/SKILL.md) | 三服务架构、查询/写入链路、Thrift/端口、MetaClient、Raft、RocksDB Key 编码、线程与 folly 模型、配置地图、源码路径（被动只读知识库） | “这条查询怎么走到 RocksDB”“Key 怎么编码”“Go2 为什么瓶颈在 storaged” |
| [`nebula-build-deployment`](nebula-build-deployment/SKILL.md) | aarch64 编译、third-party 3.3/jemalloc、standalone/1P 分布式、NUMA/端口/配置模板、LDBC 导入、备份恢复、版本切换与回滚；含只读 `preflight_check.sh` | “从零部署”“恢复备份”“换二进制/升级” |
| [`nebula-test-verification`](nebula-test-verification/SKILL.md) | ctest/TCK/nGQL 冒烟/数据对账、LDBC 五场景 k6、双 k6 直连、C++/Python 基准、A/B 口径与噪声判定；含只读 `smoke_test.sh` | “优化有没有效果”“功能有没有坏”“压测怎么跑” |
| [`nebula-hotspot-analysis`](nebula-hotspot-analysis/SKILL.md) | perf/火焰图/off-CPU/Topdown/HTTP stats、线程与 folly 模型、五场景热点迁移与归因；含 dry-run `collect_profile.sh` | “慢在哪”“为什么 graphd CPU 高”“为什么 Go3 CPU 低” |
| [`nebula-performance-optimization`](nebula-performance-optimization/SKILL.md) | 部署/线程/缓存/WAL/compaction 配置、LTO/LSE/jemalloc、Value SSO/BFS flat_map/哈希/迭代器/schema 缓存及负结果；含 `verify_build_opts.sh` | “怎么调”“改哪里”“收益多少”“负收益怎么回滚” |

#### 域内路由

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

#### 与插件内其他 skill 的边界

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

#### 准入判据

新增成员须满足：

- 结论落在 **NebulaGraph 应用自身**（架构、部署、验证、热点、配置/源码优化），
  不是通用 OS/网络/编译理论。
- 有明确的输入/输出契约、停止条件、失败处理与回滚方式。
- 涉及变更的内容必须区分只读采集、dry-run、低风险在线变更、需重启变更、需重编译变更。
- 有可复现的验证入口（evals 或 skill 内 `cases/`）。
- 不写入个人环境绝对路径、私网 IP、凭据；示例统一用变量占位。

#### 安装与校验

- 领域分组只存在于源码树；`install.sh` 会将五个成员平铺安装。
- 完整性校验（结构、链接、锚点、evals、敏感信息）：
  `bash nebula-architecture/cases/skill-integrity/run.sh`
- 所有成员均提供 `evals/evals.json`；变更后应重跑完整性用例与仓库测试。

#### Review

- owners：以 [`../domain.yaml`](../domain.yaml) 为准（待指派，填写 GitCode 用户名）
- 评审范围：`skills/domains/database-storage/nebula/**`
