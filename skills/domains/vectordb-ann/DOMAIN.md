# 向量数据库与向量检索域

Faiss、DiskANN、Milvus、VSAG、pgvector、OpenViking（领域范围见 [仓库结构与技能规范 §4](../../../docs/governance/repo-structure.md)）。

本域已按子领域拆分（[仓库结构 §1.2](../../../docs/governance/repo-structure.md)）：**每个子领域是一个目录、一个可单独安装的插件，也是一个负责人边界**。子领域在 [`domain.yaml`](domain.yaml) 中登记（插件名、范围、owners），各子领域目录下的 `DOMAIN.md` 记录其成员、域内路由与评审口径。技能一律按名引用，安装后与其他技能平铺同级。

## 子领域

<!-- BEGIN GENERATED:subdomains (tools/build_domain_docs.py) -->
| 子领域 | 目录 | 插件 | 技能数 | 范围 |
|---|---|---|---|---|
| [向量检索通用编排、实验方法与基准部署](common/DOMAIN.md) | `common/` | `kpbot-vectordb-common` | 5 | 向量数据库与向量检索的 CP0–CP7 通用优化编排入口、交错 A/B 实验对照方法、单元/系统测试与 Recall 门禁契约、跨版本优化分层迁移，以及 VectorDBBench 基准环境部署 |
| [Faiss 向量检索索引、扫描核与 SIMD 优化](faiss/DOMAIN.md) | `faiss/` | `kpbot-vectordb-faiss` | 21 | Faiss 查询与构建路径的完整性能优化技能族：CP0–CP7 编排、源码调查、构建与采样、冻结基线、sra_test 适配、IVFPQ/FastScan/HNSW/RaBitQ/TurboQuant 算法优化，以及 PQ 查表累加核、分组扫描、LUT 布局、访存延迟、提前退出与 AArch64 NEON/SVE 定宽层移植 |
| [DiskANN 图向量索引分析与性能优化](diskann/DOMAIN.md) | `diskann/` | `kpbot-vectordb-diskann` | 3 | DiskANN（Rust/C++）源码与运行环境调用链诊断、冻结基线与原生 CPU/I/O 证据采集，以及 CP0–CP7 端到端性能优化编排 |
| [Milvus 向量数据库内核、分配削减与离线构建](milvus/DOMAIN.md) | `milvus/` | `kpbot-vectordb-milvus` | 3 | Milvus 在鲲鹏/ARM 平台上的 256-bit SVE HNSW 距离内核验证与带宽判据、Go 侧检索结果合并内存预分配削减，以及离线全量重编与复用既有 runtime 基座镜像打包 |
| [pgvector、OpenViking 与 VSAG 向量引擎部署与优化](engines/DOMAIN.md) | `engines/` | `kpbot-vectordb-engines` | 5 | PostgreSQL pgvector 扩展可复现部署与索引/距离内核优化、OpenViking 服务端部署与 ARM SVE 距离计算优化，以及 VSAG HGraph RaBitQ 并发查询批处理迁移与优化 |

整域安装用 bundle 插件 `kpbot-vectordb-ann`（依赖上表全部插件，本身不含技能）。
<!-- END GENERATED:subdomains -->

## 安装

- 单个子领域：Claude Code 用 `/plugin install <插件>@kpbot-marketplace`；install.sh 用 `bash install.sh project <claude|opencode|codex|dsh> --plugins <插件>[,<插件>...]`。插件声明的依赖会一并安装。
- 整个领域：安装 bundle 插件 `kpbot-vectordb-ann`。
- 不带 `--plugins` 时，安装器仍安装全部插件（含本域全部子领域），行为与拆分前一致。

## 目录约定

- 领域根目录只放 `domain.yaml`、`DOMAIN.md` 与已登记的子领域目录；子领域目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（`tools/validate_catalog.py` R10）。
- 新增技能：放进对应子领域目录，`skill.yaml` 声明 `domain: vectordb-ann`、`subdomain: <子领域>`、`package: <子领域插件>`（R11）；正文按名提到的其他插件的技能写进 `requires`（硬依赖，安装时一并装上）或 `suggests`（软依赖，运行时提示）（R12）。
- 新增子领域：新建目录、目录下的 `DOMAIN.md`（含 `<!-- BEGIN GENERATED:members -->` 生成区块）与 `.claude-plugin/plugin.json`，在 `domain.yaml` 登记，再依次运行 `tools/build_catalog.py`、`tools/build_domain_docs.py`、`tools/build_claude_plugins.py`。

## 全部成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 子领域 | 发布插件 | description 首句 |
|---|---|---|---|
| [`diskann-benchmark-baseline`](diskann/diskann-benchmark-baseline/SKILL.md) | DiskANN 图向量索引分析与性能优化 | `kpbot-vectordb-diskann` | 建立和核验 DiskANN 冻结基线，运行原生性能用例并采集 CPU/I/O 证据 |
| [`diskann-optimize`](diskann/diskann-optimize/SKILL.md) | DiskANN 图向量索引分析与性能优化 | `kpbot-vectordb-diskann` | 编排 DiskANN 完整性能优化，连接源码与瓶颈分析、冻结基线、候选实现、UT/ST 和独立实验验收 |
| [`diskann-source-analysis`](diskann/diskann-source-analysis/SKILL.md) | DiskANN 图向量索引分析与性能优化 | `kpbot-vectordb-diskann` | 检查 DiskANN 源码与运行环境，追踪 Rust/C++ 构建或查询调用链，并结合已有 profile 诊断瓶颈 |
| [`faiss-algorithm-optimization`](faiss/faiss-algorithm-optimization/SKILL.md) | Faiss 向量检索索引、扫描核与 SIMD 优化 | `kpbot-vectordb-faiss` | 为 Faiss 算法优化选择领域技能，并将实测热点转为有适用条件、成本解释和回退方式的候选 |
| [`faiss-benchmark-baseline`](faiss/faiss-benchmark-baseline/SKILL.md) | Faiss 向量检索索引、扫描核与 SIMD 优化 | `kpbot-vectordb-faiss` | 建立和核对 Faiss 性能实验基线，冻结源码、构建、数据、索引、查询参数和运行条件 |
| [`faiss-build`](faiss/faiss-build/SKILL.md) | Faiss 向量检索索引、扫描核与 SIMD 优化 | `kpbot-vectordb-faiss` | 构建 Faiss 基线、当前检出采样版本或特性开关候选，并记录编译命令、实际宏、链接依赖和产物身份 |
| [`faiss-early-exit`](faiss/faiss-early-exit/SKILL.md) | Faiss 向量检索索引、扫描核与 SIMD 优化 | `kpbot-vectordb-faiss` | 设计 Faiss 扫描与图遍历的提前退出与剪枝：阈值/误差界/块级边界判决、分块跳过、召回与 worst-case 门禁 |
| [`faiss-hnsw-optimization`](faiss/faiss-hnsw-optimization/SKILL.md) | Faiss 向量检索索引、扫描核与 SIMD 优化 | `kpbot-vectordb-faiss` | 分析和优化 Faiss HNSW 的图遍历、距离计算、visited 状态和候选容器 |
| [`faiss-ivfpq-optimization`](faiss/faiss-ivfpq-optimization/SKILL.md) | Faiss 向量检索索引、扫描核与 SIMD 优化 | `kpbot-vectordb-faiss` | 分析和优化 Faiss IndexIVFPQ 的倒排扫描、PQ 查表、候选选择与可选精排 |
| [`faiss-ivfpqfs-optimization`](faiss/faiss-ivfpqfs-optimization/SKILL.md) | Faiss 向量检索索引、扫描核与 SIMD 优化 | `kpbot-vectordb-faiss` | 分析和优化 Faiss IndexIVFPQFastScan 的打包码字、量化 LUT、块扫描和结果处理 |
| [`faiss-lut-layout`](faiss/faiss-lut-layout/SKILL.md) | Faiss 向量检索索引、扫描核与 SIMD 优化 | `kpbot-vectordb-faiss` | 设计 Faiss 查询侧 LUT 的布局与生命周期：连续打包 vs 行指针直寻址、切片与分片、复用与 setup 摊销、生产者与消费者接口的对称扩展 |
| [`faiss-memory-latency`](faiss/faiss-memory-latency/SKILL.md) | Faiss 向量检索索引、扫描核与 SIMD 优化 | `kpbot-vectordb-faiss` | 优化 Faiss 的随机行访问延迟：按索引取行（by_idx）与精排的预取、倒排码字与图邻居的局部性、批量访问与带宽饱和判据 |
| [`faiss-optimization-selection`](faiss/faiss-optimization-selection/SKILL.md) | Faiss 向量检索索引、扫描核与 SIMD 优化 | `kpbot-vectordb-faiss` | 在 Faiss 内核优化候选之间做选择：用热点信号匹配机制、估算可移除成本上界、确定 guard 与回退形态，并用噪声带与止损规则拒绝无效改动 |
| [`faiss-optimize`](faiss/faiss-optimize/SKILL.md) | Faiss 向量检索索引、扫描核与 SIMD 优化 | `kpbot-vectordb-faiss` | 组织 Faiss 性能优化任务：识别索引类型，编排源码分析、基线、采样、候选实现、正确性验证和性能验收 |
| [`faiss-perf-profile`](faiss/faiss-perf-profile/SKILL.md) | Faiss 向量检索索引、扫描核与 SIMD 优化 | `kpbot-vectordb-faiss` | 采集 Faiss CPU 查询的性能计数与调用图，将热点映射到实际内核、源码和汇编 |
| [`faiss-pq-accumulate-kernel`](faiss/faiss-pq-accumulate-kernel/SKILL.md) | Faiss 向量检索索引、扫描核与 SIMD 优化 | `kpbot-vectordb-faiss` | 改写 Faiss pq4/QBS 类 4-bit 查表累加核：字节域半字节拆分、成对加宽累加免回偏、qbs 分组映射与寄存器预算、尾段与 scaler 交互 |
| [`faiss-pq-group-scan`](faiss/faiss-pq-group-scan/SKILL.md) | Faiss 向量检索索引、扫描核与 SIMD 优化 | `kpbot-vectordb-faiss` | 把 Faiss 8-bit PQ 逐码距离改写为"码即 lane"的分组扫描核：codes 转置、gather 取表、多组独立累加、组宽与启用阈值、尾部回退 |
| [`faiss-rabitq-optimization`](faiss/faiss-rabitq-optimization/SKILL.md) | Faiss 向量检索索引、扫描核与 SIMD 优化 | `kpbot-vectordb-faiss` | 分析和优化 Faiss RaBitQ 索引的查询预处理、量化码字、距离估计和扫描路径 |
| [`faiss-scan-loop-overhead`](faiss/faiss-scan-loop-overhead/SKILL.md) | Faiss 向量检索索引、扫描核与 SIMD 优化 | `kpbot-vectordb-faiss` | 消除 Faiss 扫描循环的非计算开销：可选过滤分支的编译期特化、统计计数批量化、间接索引改连续直取、候选容器与入口校验开销 |
| [`faiss-simd-layer-port`](faiss/faiss-simd-layer-port/SKILL.md) | Faiss 向量检索索引、扫描核与 SIMD 优化 | `kpbot-vectordb-faiss` | 为 Faiss 增加或修正定宽 SIMD 层（如 256-bit SVE）：类型层构造、层级挂载与运行时分派、能力与向量长度门控、单层与动态分发两种构建语义、按翻译单元的编译属性与显式实例化 |
| [`faiss-simd-optimization`](faiss/faiss-simd-optimization/SKILL.md) | Faiss 向量检索索引、扫描核与 SIMD 优化 | `kpbot-vectordb-faiss` | 根据采样、内核分派和数值约束评估 Faiss AArch64 的 NEON/SVE/SVE2 优化 |
| [`faiss-source-analysis`](faiss/faiss-source-analysis/SKILL.md) | Faiss 向量检索索引、扫描核与 SIMD 优化 | `kpbot-vectordb-faiss` | 从当前 Faiss 检出追踪索引训练、add、search、数据布局和内核分派，给出可定位的源码证据 |
| [`faiss-sra-test`](faiss/faiss-sra-test/SKILL.md) | Faiss 向量检索索引、扫描核与 SIMD 优化 | `kpbot-vectordb-faiss` | 构建和运行 sra_test 的 Faiss 测试适配器，核对算法注册、配置映射、加载库及 QPS/Recall 口径 |
| [`faiss-turboquant-optimization`](faiss/faiss-turboquant-optimization/SKILL.md) | Faiss 向量检索索引、扫描核与 SIMD 优化 | `kpbot-vectordb-faiss` | 分析和优化目标 Faiss 实现中的 TurboQuant 距离估计、量化查表及查询预处理 |
| [`milvus-go-alloc-reduction`](milvus/milvus-go-alloc-reduction/SKILL.md) | Milvus 向量数据库内核、分配削减与离线构建 | `kpbot-vectordb-milvus` | Milvus Go 侧检索/retrieve 结果合并的分配削减：用 `typeutil.PrepareResultFieldData` 按总行数上界一次性预分配， 替换裸 make + 逐行 append 触发的 `bytes.growS… |
| [`milvus-offline-build-packaging`](milvus/milvus-offline-build-packaging/SKILL.md) | Milvus 向量数据库内核、分配削减与离线构建 | `kpbot-vectordb-milvus` | Milvus 离线构建与镜像打包：gcc-10 全量重编 + SVE 补丁 + simdjson 定制产裸离线产物，但打包成 runtime 镜像时必须 "FROM 既有 runtime 基座 + COPY 只换 bin/milvus"，不… |
| [`milvus-sve-hnsw-kernel`](milvus/milvus-sve-hnsw-kernel/SKILL.md) | Milvus 向量数据库内核、分配削减与离线构建 | `kpbot-vectordb-milvus` | Milvus/Kunpeng 的 SVE HNSW 距离内核：确认 `fvec_L2sqr_sve_pf` 走 256-bit SVE、预取距离、构建开关与 符号验证，并用"算力利用率 vs 峰值"判据理解"带宽受限"结论为何否决并行化/双… |
| [`openviking-deploy`](engines/openviking-deploy/SKILL.md) | pgvector、OpenViking 与 VSAG 向量引擎部署与优化 | `kpbot-vectordb-engines` | OpenViking 服务端安装部署技能（Linux） |
| [`openviking-sve-optimization`](engines/openviking-sve-optimization/SKILL.md) | pgvector、OpenViking 与 VSAG 向量引擎部署与优化 | `kpbot-vectordb-engines` | 使用 ARM SVE intrinsic 优化 OpenViking 向量检索的距离计算性能 |
| [`pgvector-deploy`](engines/pgvector-deploy/SKILL.md) | pgvector、OpenViking 与 VSAG 向量引擎部署与优化 | `kpbot-vectordb-engines` | pgvector 环境安装部署技能（Linux，aarch64/x86_64 通用） |
| [`pgvector-optimize`](engines/pgvector-optimize/SKILL.md) | pgvector、OpenViking 与 VSAG 向量引擎部署与优化 | `kpbot-vectordb-engines` | 组织 pgvector 性能优化任务：识别索引类型与距离内核，编排源码分析、基线、采样、候选实现、正确性验证和性能验收 |
| [`vector-db-optimization-migration`](common/vector-db-optimization-migration/SKILL.md) | 向量检索通用编排、实验方法与基准部署 | `kpbot-vectordb-common` | 面向向量数据库/向量检索库任意跨版本优化迁移的通用能力：把源版本的 SIMD 内核、宏门控优化、结构使能、构建与数据布局改动，按依赖分层迁入目标版本，并完成功能等价、recall 门禁、同窗 ABBA 性能与 UT/ST 验收 |
| [`vector-experiment-methodology`](common/vector-experiment-methodology/SKILL.md) | 向量检索通用编排、实验方法与基准部署 | `kpbot-vectordb-common` | 定义向量检索性能对照的方法：冻结实验条件、交错测量、正确性比较、噪声处理和结果汇总 |
| [`vector-search-optimize`](common/vector-search-optimize/SKILL.md) | 向量检索通用编排、实验方法与基准部署 | `kpbot-vectordb-common` | 编排向量数据库与向量检索的 CP0–CP7 优化流程 |
| [`vector-ut-st-validation`](common/vector-ut-st-validation/SKILL.md) | 向量检索通用编排、实验方法与基准部署 | `kpbot-vectordb-common` | 为向量检索实现改动设计和核验单元/系统测试，覆盖实际路径、特性开关、边界、回退、并发和集成 |
| [`vectordbbench-deploy`](common/vectordbbench-deploy/SKILL.md) | 向量检索通用编排、实验方法与基准部署 | `kpbot-vectordb-common` | VectorDBBench 环境安装部署技能（Linux，aarch64/x86_64 通用） |
| [`vsag-rabitq-optimization`](engines/vsag-rabitq-optimization/SKILL.md) | pgvector、OpenViking 与 VSAG 向量引擎部署与优化 | `kpbot-vectordb-engines` | 工作场景：编排 VSAG HGraph RaBitQ 在 ARM 平台上的并发查询批处理迁移与优化，覆盖 OpenBLAS 后端、DynamicQueryBatcher 和 RaBitQ/HGraph 计算路径 |
<!-- END GENERATED:members -->

## Review

- 域级 owners: 见 [`domain.yaml`](domain.yaml) 顶层 `owners`（跨子领域变更、拆合子领域）
- 子领域 owners: 见 [`domain.yaml`](domain.yaml) 各子领域的 `owners`（评审范围 `skills/domains/vectordb-ann/<子领域>/**`）
