# Milvus 向量数据库内核、分配削减与离线构建（vectordb-ann 子领域）

Milvus 在鲲鹏/ARM 平台上的 256-bit SVE HNSW 距离内核验证与带宽判据、Go 侧检索结果合并内存预分配削减，以及离线全量重编与复用既有 runtime 基座镜像打包。

- 发布插件：`kpbot-vectordb-milvus`（Claude Code：`/plugin install kpbot-vectordb-milvus@kpbot-marketplace`；install.sh：`--plugins kpbot-vectordb-milvus`）
- 所属领域：[向量数据库与向量检索域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`milvus-go-alloc-reduction`](milvus-go-alloc-reduction/SKILL.md) | `kpbot-vectordb-milvus` | public | Milvus Go 侧检索/retrieve 结果合并的分配削减：用 `typeutil.PrepareResultFieldData` 按总行数上界一次性预分配， 替换裸 make + 逐行 append 触发的 `bytes.growS… |
| [`milvus-offline-build-packaging`](milvus-offline-build-packaging/SKILL.md) | `kpbot-vectordb-milvus` | public | Milvus 离线构建与镜像打包：gcc-10 全量重编 + SVE 补丁 + simdjson 定制产裸离线产物，但打包成 runtime 镜像时必须 "FROM 既有 runtime 基座 + COPY 只换 bin/milvus"，不… |
| [`milvus-sve-hnsw-kernel`](milvus-sve-hnsw-kernel/SKILL.md) | `kpbot-vectordb-milvus` | public | Milvus/Kunpeng 的 SVE HNSW 距离内核：确认 `fvec_L2sqr_sve_pf` 走 256-bit SVE、预取距离、构建开关与 符号验证，并用"算力利用率 vs 峰值"判据理解"带宽受限"结论为何否决并行化/双… |
<!-- END GENERATED:members -->

## 子领域说明

面向 Milvus 分布式向量数据库的引擎级优化与构建交付：覆盖 Knowhere SVE HNSW 距离内核启用验证与算力/带宽瓶颈判据、Proxy/QueryNode Go 结果合并路径的 `PrepareResultFieldData` 预分配改造，以及离线编译二进制替换 runtime 镜像的交付规范。

### Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/vectordb-ann/milvus/**`
