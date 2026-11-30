# 向量数据库 / 向量检索域

ANN 索引、向量库与检索服务的性能优化。与业务侧（搜推 DAG、embedding 服务）解耦：本域只对"向量检索这一层"负责，
换一个向量库产品仍然成立的问题属于本域。

## 成员

| Skill | 职责 |
|---|---|
| [`vsag-rabitq-optimization`](vsag-rabitq-optimization/SKILL.md) | VSAG HGraph RaBitQ 在 ARM 平台上的并发查询批处理迁移与优化：OpenBLAS 后端、DynamicQueryBatcher、RaBitQ/HGraph 计算路径，按环境与基线审计 → 后端迁移 → Batcher 实现 → 计算优化 → 编译与正确性/性能/覆盖率 → 社区提交分阶段推进 |
| [`faiss/`](faiss/DOMAIN.md)（子域） | Faiss 查询路径性能优化：编排与契约、算法与候选、SIMD 选型方法；成员见子域 `DOMAIN.md` |
| [`openviking-sve-optimization`](openviking-sve-optimization/SKILL.md) | OpenViking 本地向量检索距离内核的 SVE 优化：float L2/IP 与 int8 点积（`svdot_s32`）用 base SVE，独立编译单元 + `HWCAP_SVE` 运行时分派与无 SVE 标量回退；覆盖内核改写、构建与分派、维度/数值/尾块/int8 逐位验证，以及 `vectordb_perf` 的 QPS/延迟与召回对照 |

本域后续迁入（逐个独立 PR，均只动各自的 `skills/vectordb/**`）：

- 引擎专项子域：`diskann/`（3 个）、`milvus/`（如下三个 Milvus 专项）
  - `milvus-go-alloc-reduction` —— Milvus Go 侧检索/retrieve 结果合并的分配削减：`PrepareResultFieldData` 预分配替代逐行 append 的 growSlice 倍增扩容（4 文件 8 处，语义等价）
  - `milvus-sve-hnsw-kernel` —— Milvus/Kunpeng SVE HNSW 距离内核：确认 256-bit SVE 分发、预取与构建开关，用算力利用率判据理解带宽受限为何否决并行化
  - `milvus-offline-build-packaging` —— Milvus 离线构建 + 只换二进制复用基座：gcc-10 全量重编 + SVE 补丁，打包时 FROM 既有 runtime 基座 + COPY 只换 bin/milvus，规避裸产物缺 etcd/minio 启动即崩
- 通用方法与编排：`vector-search-optimize`（CP0–CP7）、`vector-experiment-methodology`、`vector-ut-st-validation`、`vector-db-optimization-migration`

## 成员登记纪律

- 新增成员只在本文件（或引擎子域的 `DOMAIN.md`）登记，不要改 `skills/kpbot-code-optimizer/SKILL.md` 的全局路由表——
  共享行会让并行 PR 必然冲突。
- 目录约定：`skills/vectordb/<skill>/SKILL.md`，引擎专项再深一层 `skills/vectordb/<engine>/<skill>/SKILL.md`；
  域目录必须带 `DOMAIN.md`（安装器据此识别为分组）。

## Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/code-optimizer/skills/vectordb/**`
