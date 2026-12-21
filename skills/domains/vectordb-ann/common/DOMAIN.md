# 向量检索通用编排、实验方法与基准部署（vectordb-ann 子领域）

向量数据库与向量检索的 CP0–CP7 通用优化编排入口、交错 A/B 实验对照方法、单元/系统测试与 Recall 门禁契约、跨版本优化分层迁移，以及 VectorDBBench 基准环境部署。

- 发布插件：`kpbot-vectordb-common`（Claude Code：`/plugin install kpbot-vectordb-common@kpbot-marketplace`；install.sh：`--plugins kpbot-vectordb-common`）
- 所属领域：[向量数据库与向量检索域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`vector-db-optimization-migration`](vector-db-optimization-migration/SKILL.md) | `kpbot-vectordb-common` | public | 面向向量数据库/向量检索库任意跨版本优化迁移的通用能力：把源版本的 SIMD 内核、宏门控优化、结构使能、构建与数据布局改动，按依赖分层迁入目标版本，并完成功能等价、recall 门禁、同窗 ABBA 性能与 UT/ST 验收 |
| [`vector-experiment-methodology`](vector-experiment-methodology/SKILL.md) | `kpbot-vectordb-common` | public | 定义向量检索性能对照的方法：冻结实验条件、交错测量、正确性比较、噪声处理和结果汇总 |
| [`vector-search-optimize`](vector-search-optimize/SKILL.md) | `kpbot-vectordb-common` | public | 编排向量数据库与向量检索的 CP0–CP7 优化流程 |
| [`vector-ut-st-validation`](vector-ut-st-validation/SKILL.md) | `kpbot-vectordb-common` | public | 为向量检索实现改动设计和核验单元/系统测试，覆盖实际路径、特性开关、边界、回退、并发和集成 |
| [`vectordbbench-deploy`](vectordbbench-deploy/SKILL.md) | `kpbot-vectordb-common` | public | VectorDBBench 环境安装部署技能（Linux，aarch64/x86_64 通用） |
<!-- END GENERATED:members -->

## 子领域说明

面向跨引擎复用的向量检索工程底座：`vector-search-optimize` 定义 CP0–CP7 通用优化流程并按目标库路由到各引擎子领域；`vector-experiment-methodology` 与 `vector-ut-st-validation` 提供 Faiss、DiskANN、pgvector 共用的交错测量、噪声判定与 UT/ST 门禁；`vector-db-optimization-migration` 编排跨版本优化补丁分层迁移；`vectordbbench-deploy` 负责基准环境可复现部署。

### Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/vectordb-ann/common/**`
