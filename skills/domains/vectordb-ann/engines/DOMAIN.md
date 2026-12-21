# pgvector、OpenViking 与 VSAG 向量引擎部署与优化（vectordb-ann 子领域）

PostgreSQL pgvector 扩展可复现部署与索引/距离内核优化、OpenViking 服务端部署与 ARM SVE 距离计算优化，以及 VSAG HGraph RaBitQ 并发查询批处理迁移与优化。

- 发布插件：`kpbot-vectordb-engines`（Claude Code：`/plugin install kpbot-vectordb-engines@kpbot-marketplace`；install.sh：`--plugins kpbot-vectordb-engines`）
- 所属领域：[向量数据库与向量检索域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`openviking-deploy`](openviking-deploy/SKILL.md) | `kpbot-vectordb-engines` | public | OpenViking 服务端安装部署技能（Linux） |
| [`openviking-sve-optimization`](openviking-sve-optimization/SKILL.md) | `kpbot-vectordb-engines` | public | 使用 ARM SVE intrinsic 优化 OpenViking 向量检索的距离计算性能 |
| [`pgvector-deploy`](pgvector-deploy/SKILL.md) | `kpbot-vectordb-engines` | public | pgvector 环境安装部署技能（Linux，aarch64/x86_64 通用） |
| [`pgvector-optimize`](pgvector-optimize/SKILL.md) | `kpbot-vectordb-engines` | public | 组织 pgvector 性能优化任务：识别索引类型与距离内核，编排源码分析、基线、采样、候选实现、正确性验证和性能验收 |
| [`vsag-rabitq-optimization`](vsag-rabitq-optimization/SKILL.md) | `kpbot-vectordb-engines` | public | 工作场景：编排 VSAG HGraph RaBitQ 在 ARM 平台上的并发查询批处理迁移与优化，覆盖 OpenBLAS 后端、DynamicQueryBatcher 和 RaBitQ/HGraph 计算路径 |
<!-- END GENERATED:members -->

## 子领域说明

面向 pgvector、OpenViking 与 VSAG 三类向量检索服务/引擎的部署与代码优化：`pgvector-deploy` 与 `pgvector-optimize` 覆盖 PostgreSQL 向量扩展安装验收及 HNSW/IVFFlat 距离内核优化；`openviking-deploy` 与 `openviking-sve-optimization` 覆盖 OpenViking 服务部署及 float/int8 SVE 距离核优化；`vsag-rabitq-optimization` 编排 VSAG HGraph RaBitQ 在 ARM 上的 OpenBLAS 后端与 `DynamicQueryBatcher` 并发批处理优化。

### Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/vectordb-ann/engines/**`
