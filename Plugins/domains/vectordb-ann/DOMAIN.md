# 向量数据库与向量检索域

Faiss、DiskANN、Milvus、VSAG、pgvector、OpenViking（领域范围见 [仓库结构与技能规范 §4](../../../docs/repo-structure.md)）。本域目录由 `code-optimizer` 与 `app-tuner` 两个包中 `domain: vectordb-ann` 的技能迁入而成；原先的 `vectordb/` 分组及其 `faiss/` 子分组各有领域文档，其正文作为子域说明按原文保留在文末。技能一律按名引用，安装后与其他技能平铺同级。

## 成员

| Skill | 所属包 | 取自技能 frontmatter 的 description 首句 |
|---|---|---|---|
| [`diskann-benchmark-baseline`](diskann-benchmark-baseline/SKILL.md) | code-optimizer | 建立和核验 DiskANN 冻结基线，运行原生性能用例并采集 CPU/I/O 证据 |
| [`diskann-optimize`](diskann-optimize/SKILL.md) | code-optimizer | 编排 DiskANN 完整性能优化，连接源码与瓶颈分析、冻结基线、候选实现、UT/ST 和独立实验验收 |
| [`diskann-source-analysis`](diskann-source-analysis/SKILL.md) | code-optimizer | 检查 DiskANN 源码与运行环境，追踪 Rust/C++ 构建或查询调用链，并结合已有 profile 诊断瓶颈 |
| [`faiss-algorithm-optimization`](faiss-algorithm-optimization/SKILL.md) | code-optimizer | 为 Faiss 算法优化选择领域技能，并将实测热点转为有适用条件、成本解释和回退方式的候选 |
| [`faiss-benchmark-baseline`](faiss-benchmark-baseline/SKILL.md) | code-optimizer | 建立和核对 Faiss 性能实验基线，冻结源码、构建、数据、索引、查询参数和运行条件 |
| [`faiss-build`](faiss-build/SKILL.md) | code-optimizer | 构建 Faiss 基线、当前检出采样版本或特性开关候选，并记录编译命令、实际宏、链接依赖和产物身份 |
| [`faiss-early-exit`](faiss-early-exit/SKILL.md) | code-optimizer | 设计 Faiss 扫描与图遍历的提前退出与剪枝：阈值/误差界/块级边界判决、分块跳过、召回与 worst-case 门禁 |
| [`faiss-hnsw-optimization`](faiss-hnsw-optimization/SKILL.md) | code-optimizer | 分析和优化 Faiss HNSW 的图遍历、距离计算、visited 状态和候选容器 |
| [`faiss-ivfpq-optimization`](faiss-ivfpq-optimization/SKILL.md) | code-optimizer | 分析和优化 Faiss IndexIVFPQ 的倒排扫描、PQ 查表、候选选择与可选精排 |
| [`faiss-ivfpqfs-optimization`](faiss-ivfpqfs-optimization/SKILL.md) | code-optimizer | 分析和优化 Faiss IndexIVFPQFastScan 的打包码字、量化 LUT、块扫描和结果处理 |
| [`faiss-lut-layout`](faiss-lut-layout/SKILL.md) | code-optimizer | 设计 Faiss 查询侧 LUT 的布局与生命周期：连续打包 vs 行指针直寻址、切片与分片、复用与 setup 摊销、生产者与消费者接口的对称扩展 |
| [`faiss-memory-latency`](faiss-memory-latency/SKILL.md) | code-optimizer | 优化 Faiss 的随机行访问延迟：按索引取行（by_idx）与精排的预取、倒排码字与图邻居的局部性、批量访问与带宽饱和判据 |
| [`faiss-optimization-selection`](faiss-optimization-selection/SKILL.md) | code-optimizer | 在 Faiss 内核优化候选之间做选择：用热点信号匹配机制、估算可移除成本上界、确定 guard 与回退形态，并用噪声带与止损规则拒绝无效改动 |
| [`faiss-optimize`](faiss-optimize/SKILL.md) | code-optimizer | 组织 Faiss 性能优化任务：识别索引类型，编排源码分析、基线、采样、候选实现、正确性验证和性能验收 |
| [`faiss-perf-profile`](faiss-perf-profile/SKILL.md) | code-optimizer | 采集 Faiss CPU 查询的性能计数与调用图，将热点映射到实际内核、源码和汇编 |
| [`faiss-pq-accumulate-kernel`](faiss-pq-accumulate-kernel/SKILL.md) | code-optimizer | 改写 Faiss pq4/QBS 类 4-bit 查表累加核：字节域半字节拆分、成对加宽累加免回偏、qbs 分组映射与寄存器预算、尾段与 scaler 交互 |
| [`faiss-pq-group-scan`](faiss-pq-group-scan/SKILL.md) | code-optimizer | 把 Faiss 8-bit PQ 逐码距离改写为"码即 lane"的分组扫描核：codes 转置、gather 取表、多组独立累加、组宽与启用阈值、尾部回退 |
| [`faiss-rabitq-optimization`](faiss-rabitq-optimization/SKILL.md) | code-optimizer | 分析和优化 Faiss RaBitQ 索引的查询预处理、量化码字、距离估计和扫描路径 |
| [`faiss-scan-loop-overhead`](faiss-scan-loop-overhead/SKILL.md) | code-optimizer | 消除 Faiss 扫描循环的非计算开销：可选过滤分支的编译期特化、统计计数批量化、间接索引改连续直取、候选容器与入口校验开销 |
| [`faiss-simd-layer-port`](faiss-simd-layer-port/SKILL.md) | code-optimizer | 为 Faiss 增加或修正定宽 SIMD 层（如 256-bit SVE）：类型层构造、层级挂载与运行时分派、能力与向量长度门控、单层与动态分发两种构建语义、按翻译单元的编译属性与显式实例化 |
| [`faiss-simd-optimization`](faiss-simd-optimization/SKILL.md) | code-optimizer | 根据采样、内核分派和数值约束评估 Faiss AArch64 的 NEON/SVE/SVE2 优化 |
| [`faiss-source-analysis`](faiss-source-analysis/SKILL.md) | code-optimizer | 从当前 Faiss 检出追踪索引训练、add、search、数据布局和内核分派，给出可定位的源码证据 |
| [`faiss-sra-test`](faiss-sra-test/SKILL.md) | code-optimizer | 构建和运行 sra_test 的 Faiss 测试适配器，核对算法注册、配置映射、加载库及 QPS/Recall 口径 |
| [`faiss-turboquant-optimization`](faiss-turboquant-optimization/SKILL.md) | code-optimizer | 分析和优化目标 Faiss 实现中的 TurboQuant 距离估计、量化查表及查询预处理 |
| [`milvus-go-alloc-reduction`](milvus-go-alloc-reduction/SKILL.md) | code-optimizer | Milvus Go 侧检索/retrieve 结果合并的分配削减：用 `typeutil.PrepareResultFieldData` 按总行数上界一次性预分配， 替换裸 make + 逐行 append 触发的 `bytes.growSlice` 倍增扩容（6 处裸 make→预分配 + 2 处容量修正，语义等价） |
| [`milvus-offline-build-packaging`](milvus-offline-build-packaging/SKILL.md) | code-optimizer | Milvus 离线构建与镜像打包：gcc-10 全量重编 + SVE 补丁 + simdjson 定制产裸离线产物，但打包成 runtime 镜像时必须 "FROM 既有 runtime 基座 + COPY 只换 bin/milvus"，不能把裸离线产物直接 tag 成 runtime（缺 etcd/minio/entrypoint， 启动即 RootCoord deadline exceeded） |
| [`milvus-sve-hnsw-kernel`](milvus-sve-hnsw-kernel/SKILL.md) | code-optimizer | Milvus/Kunpeng 的 SVE HNSW 距离内核：确认 `fvec_L2sqr_sve_pf` 走 256-bit SVE、预取距离、构建开关与 符号验证，并用"算力利用率 vs 峰值"判据理解"带宽受限"结论为何否决并行化/双累加器 |
| [`openviking-deploy`](openviking-deploy/SKILL.md) | app-tuner | OpenViking 服务端安装部署技能（Linux） |
| [`openviking-sve-optimization`](openviking-sve-optimization/SKILL.md) | code-optimizer | 使用 ARM SVE intrinsic 优化 OpenViking 向量检索的距离计算性能 |
| [`pgvector-deploy`](pgvector-deploy/SKILL.md) | app-tuner | pgvector 环境安装部署技能（Linux，aarch64/x86_64 通用） |
| [`pgvector-optimize`](pgvector-optimize/SKILL.md) | code-optimizer | 组织 pgvector 性能优化任务：识别索引类型与距离内核，编排源码分析、基线、采样、候选实现、正确性验证和性能验收 |
| [`vector-db-optimization-migration`](vector-db-optimization-migration/SKILL.md) | code-optimizer | 面向向量数据库/向量检索库任意跨版本优化迁移的通用能力：把源版本的 SIMD 内核、宏门控优化、结构使能、构建与数据布局改动，按依赖分层迁入目标版本，并完成功能等价、recall 门禁、同窗 ABBA 性能与 UT/ST 验收 |
| [`vector-experiment-methodology`](vector-experiment-methodology/SKILL.md) | code-optimizer | 定义向量检索性能对照的方法：冻结实验条件、交错测量、正确性比较、噪声处理和结果汇总 |
| [`vector-search-optimize`](vector-search-optimize/SKILL.md) | code-optimizer | 编排向量数据库与向量检索的 CP0–CP7 优化流程 |
| [`vector-ut-st-validation`](vector-ut-st-validation/SKILL.md) | code-optimizer | 为向量检索实现改动设计和核验单元/系统测试，覆盖实际路径、特性开关、边界、回退、并发和集成 |
| [`vectordbbench-deploy`](vectordbbench-deploy/SKILL.md) | app-tuner | VectorDBBench 环境安装部署技能（Linux，aarch64/x86_64 通用） |
| [`vsag-rabitq-optimization`](vsag-rabitq-optimization/SKILL.md) | code-optimizer | 工作场景：编排 VSAG HGraph RaBitQ 在 ARM 平台上的并发查询批处理迁移与优化，覆盖 OpenBLAS 后端、DynamicQueryBatcher 和 RaBitQ/HGraph 计算路径 |

## 目录约定

- 技能直接平铺为 `Plugins/domains/vectordb-ann/<skill>/SKILL.md`；本目录恒带 `DOMAIN.md`（安装器据此识别为分组）。目录内不放置共享的 `references/` 或 `scripts/`。
- 新增成员只在本文件登记；`skill.yaml` 以 `domain: vectordb-ann` 声明位置、以 `package` 声明所属发布包。

## Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/vectordb-ann/**`

## 子域：向量数据库 / 向量检索（原 vectordb/ 分组文档）


ANN 索引、向量库与检索服务的性能优化。与业务侧（搜推 DAG、embedding 服务）解耦：本域只对"向量检索这一层"负责，
换一个向量库产品仍然成立的问题属于本域。

### 成员

| Skill | 职责 |
|---|---|
| [`vsag-rabitq-optimization`](vsag-rabitq-optimization/SKILL.md) | VSAG HGraph RaBitQ 在 ARM 平台上的并发查询批处理迁移与优化：OpenBLAS 后端、DynamicQueryBatcher、RaBitQ/HGraph 计算路径，按环境与基线审计 → 后端迁移 → Batcher 实现 → 计算优化 → 编译与正确性/性能/覆盖率 → 社区提交分阶段推进 |
| Faiss 子域（见下文`子域：Faiss 性能优化`一节） | Faiss 查询路径性能优化：编排与契约、算法与候选、SIMD 选型方法；成员见该子域一节 |
| [`openviking-sve-optimization`](openviking-sve-optimization/SKILL.md) | OpenViking 本地向量检索距离内核的 SVE 优化：float L2/IP 与 int8 点积（`svdot_s32`）用 base SVE，独立编译单元 + `HWCAP_SVE` 运行时分派与无 SVE 标量回退；覆盖内核改写、构建与分派、维度/数值/尾块/int8 逐位验证，以及 `vectordb_perf` 的 QPS/延迟与召回对照 |

成员（原“后续迁入”清单，均已随本领域迁入）：

- 引擎专项子域：`diskann/`（3 个）、`milvus/`（如下三个 Milvus 专项）
  - `milvus-go-alloc-reduction` —— Milvus Go 侧检索/retrieve 结果合并的分配削减：`PrepareResultFieldData` 预分配替代逐行 append 的 growSlice 倍增扩容（4 文件 8 处，语义等价）
  - `milvus-sve-hnsw-kernel` —— Milvus/Kunpeng SVE HNSW 距离内核：确认 256-bit SVE 分发、预取与构建开关，用算力利用率判据理解带宽受限为何否决并行化
  - `milvus-offline-build-packaging` —— Milvus 离线构建 + 只换二进制复用基座：gcc-10 全量重编 + SVE 补丁，打包时 FROM 既有 runtime 基座 + COPY 只换 bin/milvus，规避裸产物缺 etcd/minio 启动即崩
- 通用方法与编排：`vector-search-optimize`（CP0–CP7）、`vector-experiment-methodology`、`vector-ut-st-validation`、`vector-db-optimization-migration`

### 成员登记纪律

- 新增成员只在本文件（或引擎子域的 `DOMAIN.md`）登记，不要改 `skills/kpbot-code-optimizer/SKILL.md` 的全局路由表——
  共享行会让并行 PR 必然冲突。
- 目录约定（已随迁移变更）：技能平铺为 `Plugins/domains/vectordb-ann/<skill>/SKILL.md`，不再按引擎再分层；
  域目录必须带 `DOMAIN.md`（安装器据此识别为分组）。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/vectordb-ann/**`

## 子域：Faiss 性能优化（原 vectordb/faiss/ 分组文档）


Faiss 查询路径性能优化的技能族：编排与契约、算法与候选、方法、执行与特征。本子域隶属 `Plugins/domains/vectordb-ann/` 域；成员按来源（成研 / 深研）分别维护。

### 成员

#### 编排与契约（6）

| Skill | 职责 | 来源 |
| --- | --- | --- |
| [`faiss-optimize`](faiss-optimize/SKILL.md) | CP0–CP7 编排、五角色交接与实验状态管理 | 成研 |
| [`faiss-source-analysis`](faiss-source-analysis/SKILL.md) | 调用链、数据布局与内核分派取证 | 成研 |
| [`faiss-build`](faiss-build/SKILL.md) | 可复现构建、开关构建与产物身份 | 成研 |
| [`faiss-benchmark-baseline`](faiss-benchmark-baseline/SKILL.md) | 实验契约、基线冻结、漂移与复用 | 成研 |
| [`faiss-perf-profile`](faiss-perf-profile/SKILL.md) | 采样命令、工作负载矩阵与热点归因纪律 | 成研 |
| [`faiss-sra-test`](faiss-sra-test/SKILL.md) | sra_test 测试适配 | 成研 |

#### 算法与候选（6）

| Skill | 职责 | 来源 |
| --- | --- | --- |
| [`faiss-algorithm-optimization`](faiss-algorithm-optimization/SKILL.md) | 算法路由、候选方向与适用条件 | 成研 |
| [`faiss-ivfpq-optimization`](faiss-ivfpq-optimization/SKILL.md) | IVFPQ 倒排扫描、PQ 查表、候选与精排 | 成研 |
| [`faiss-ivfpqfs-optimization`](faiss-ivfpqfs-optimization/SKILL.md) | FastScan 打包码字、量化 LUT、块扫描 | 成研 |
| [`faiss-hnsw-optimization`](faiss-hnsw-optimization/SKILL.md) | HNSW 图遍历、visited、候选容器与构建路径 | 成研 |
| [`faiss-rabitq-optimization`](faiss-rabitq-optimization/SKILL.md) | RaBitQ 位平面、解码归约、查询预处理与缓存 | 成研 |
| [`faiss-turboquant-optimization`](faiss-turboquant-optimization/SKILL.md) | TurboQuant MSE 查表、QJL 校正、预筛与精排 | 成研 |

#### 方法（3）

| Skill | 职责 | 来源 |
| --- | --- | --- |
| [`faiss-simd-optimization`](faiss-simd-optimization/SKILL.md) | NEON/SVE 选型决策、实际启用证据、ARM 源码导航 | 成研 |
| [`faiss-optimization-selection`](faiss-optimization-selection/SKILL.md) | 候选排序与收益止损：四道闸门、信号→机制选择矩阵、上界与摊销口径；执行与特征依赖待并入技能（见下方清单） | 深研 |
| [`faiss-simd-layer-port`](faiss-simd-layer-port/SKILL.md) | 定宽 SIMD 层落地：类型层、分派与门控、单层/动态分发语义、构建与实例化 | 深研 |

#### 待并入（深研，8）

方法 6 个（`faiss-pq-accumulate-kernel`、`faiss-pq-group-scan`、`faiss-lut-layout`、`faiss-scan-loop-overhead`、`faiss-memory-latency`、`faiss-early-exit`）与执行/特征 2 个（`faiss-benchmark-run`、`faiss-feature-capture`）将随后续阶段并入本子域。

### 路由

| 用户问题 | 技能 |
| --- | --- |
| 完整优化流程编排 | `faiss-optimize` |
| 先做哪个候选、值不值得做、何时止损 | `faiss-optimization-selection` |
| 算法选型与候选方向 | `faiss-algorithm-optimization` |
| 源码调查与调用链 | `faiss-source-analysis` |
| 构建、开关构建与产物身份 | `faiss-build` |
| 冻结基线与实验契约 | `faiss-benchmark-baseline` |
| 采样命令与热点归因 | `faiss-perf-profile` |
| sra_test 接入 | `faiss-sra-test` |
| 算法调用链、参数与热点 | 对应 `faiss-ivfpq / ivfpqfs / hnsw / rabitq / turboquant-optimization` |
| NEON/SVE 选型与启用证据 | `faiss-simd-optimization` |
| 目标 ISA 未生效、需新增向量层级 | `faiss-simd-layer-port`（选型决策看 `faiss-simd-optimization`） |

### 登记纪律

- 新增成员只在本文件登记，不改插件 README 技能总表与 `kpbot-code-optimizer` 的全局路由表——共享行会让并行 PR 必然冲突。
- 子域内技能之间、对域外技能一律按技能名引用，不引用内部文件路径。
- 成员 skill 名保持全仓唯一（安装时按 basename 平铺）。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/vectordb-ann/**`

## 子域：环境部署（app-tuner 侧，原 app-tuner 侧 vectordb/ 分组文档）


向量数据库扩展与基准环境的部署、复现与验收：PostgreSQL + pgvector 的安装、源码构建、
扩展创建/升级、离线源码与 `deploy.env` 可追溯记录；VectorDBBench 等基准环境的部署与复现：
Python 3.11+ venv、源码固定版本安装、数据库客户端 extras、离线 wheelhouse 与私有 pip 索引、
CLI/current 链接和 `deploy.env` 验收。

与本域其余技能的分工：它们负责向量检索的查询路径、索引与算法优化；
本侧只负责环境安装部署与可复现性，不执行 benchmark、不做数据库调优。

### 成员

| Skill | 职责 |
|---|---|
| [`pgvector-deploy`](pgvector-deploy/SKILL.md) | pgvector 环境部署：默认 master 并记录实际 commit，覆盖 PostgreSQL 安装/初始化/启动、源码构建、vector 扩展创建/升级、离线源码、远程数据库限制与超级用户校验；构建目录 root 私有 0700、路径拒绝 . 与 .. 段、数据库密码不落 argv/日志；含 evals 评测集与 tier-A 完整性用例 |
| [`vectordbbench-deploy`](vectordbbench-deploy/SKILL.md) | VectorDBBench 环境部署：默认固定版本 v2.0.0 并校验 commit，Python 3.11+ venv、源码 pip 安装、数据库客户端 extras、离线 wheelhouse、私有 pip 索引文件、CLI/current 链接与 `deploy.env`；含 evals 评测集与 tier-A 完整性用例 |

### 域内路由

- 安装/升级/回退 PostgreSQL + pgvector 环境，或准备离线源码 → `pgvector-deploy`
- 安装/升级/回退 VectorDBBench 环境，或准备离线 wheelhouse、私有 pip 索引 → `vectordbbench-deploy`
- 向量检索查询路径/索引/算法优化 → 本域其余技能（`faiss-optimize`、`diskann-optimize` 等）
- 实际基准测试运行、数据集下载、结果分析 → 本域不负责，部署完成后单独执行

### 准入判据

- 结论落在**向量数据库环境的部署、复现与验收**上；
- 版本与来源可追溯，固定版本与完整性校验可验证，敏感凭据不进入 argv/日志；
- 变更可回退：保留旧版本与备份（venv/备份链接），不自动删除用户数据；
- 提供 evals 评测集与 tier-A 完整性用例。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/vectordb-ann/**`
