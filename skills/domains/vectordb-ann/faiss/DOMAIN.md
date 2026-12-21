# Faiss 向量检索索引、扫描核与 SIMD 优化（vectordb-ann 子领域）

Faiss 查询与构建路径的完整性能优化技能族：CP0–CP7 编排、源码调查、构建与采样、冻结基线、sra_test 适配、IVFPQ/FastScan/HNSW/RaBitQ/TurboQuant 算法优化，以及 PQ 查表累加核、分组扫描、LUT 布局、访存延迟、提前退出与 AArch64 NEON/SVE 定宽层移植。

- 发布插件：`kpbot-vectordb-faiss`（Claude Code：`/plugin install kpbot-vectordb-faiss@kpbot-marketplace`；install.sh：`--plugins kpbot-vectordb-faiss`）
- 所属领域：[向量数据库与向量检索域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`faiss-algorithm-optimization`](faiss-algorithm-optimization/SKILL.md) | `kpbot-vectordb-faiss` | public | 为 Faiss 算法优化选择领域技能，并将实测热点转为有适用条件、成本解释和回退方式的候选 |
| [`faiss-benchmark-baseline`](faiss-benchmark-baseline/SKILL.md) | `kpbot-vectordb-faiss` | public | 建立和核对 Faiss 性能实验基线，冻结源码、构建、数据、索引、查询参数和运行条件 |
| [`faiss-build`](faiss-build/SKILL.md) | `kpbot-vectordb-faiss` | public | 构建 Faiss 基线、当前检出采样版本或特性开关候选，并记录编译命令、实际宏、链接依赖和产物身份 |
| [`faiss-early-exit`](faiss-early-exit/SKILL.md) | `kpbot-vectordb-faiss` | public | 设计 Faiss 扫描与图遍历的提前退出与剪枝：阈值/误差界/块级边界判决、分块跳过、召回与 worst-case 门禁 |
| [`faiss-hnsw-optimization`](faiss-hnsw-optimization/SKILL.md) | `kpbot-vectordb-faiss` | public | 分析和优化 Faiss HNSW 的图遍历、距离计算、visited 状态和候选容器 |
| [`faiss-ivfpq-optimization`](faiss-ivfpq-optimization/SKILL.md) | `kpbot-vectordb-faiss` | public | 分析和优化 Faiss IndexIVFPQ 的倒排扫描、PQ 查表、候选选择与可选精排 |
| [`faiss-ivfpqfs-optimization`](faiss-ivfpqfs-optimization/SKILL.md) | `kpbot-vectordb-faiss` | public | 分析和优化 Faiss IndexIVFPQFastScan 的打包码字、量化 LUT、块扫描和结果处理 |
| [`faiss-lut-layout`](faiss-lut-layout/SKILL.md) | `kpbot-vectordb-faiss` | public | 设计 Faiss 查询侧 LUT 的布局与生命周期：连续打包 vs 行指针直寻址、切片与分片、复用与 setup 摊销、生产者与消费者接口的对称扩展 |
| [`faiss-memory-latency`](faiss-memory-latency/SKILL.md) | `kpbot-vectordb-faiss` | public | 优化 Faiss 的随机行访问延迟：按索引取行（by_idx）与精排的预取、倒排码字与图邻居的局部性、批量访问与带宽饱和判据 |
| [`faiss-optimization-selection`](faiss-optimization-selection/SKILL.md) | `kpbot-vectordb-faiss` | public | 在 Faiss 内核优化候选之间做选择：用热点信号匹配机制、估算可移除成本上界、确定 guard 与回退形态，并用噪声带与止损规则拒绝无效改动 |
| [`faiss-optimize`](faiss-optimize/SKILL.md) | `kpbot-vectordb-faiss` | public | 组织 Faiss 性能优化任务：识别索引类型，编排源码分析、基线、采样、候选实现、正确性验证和性能验收 |
| [`faiss-perf-profile`](faiss-perf-profile/SKILL.md) | `kpbot-vectordb-faiss` | public | 采集 Faiss CPU 查询的性能计数与调用图，将热点映射到实际内核、源码和汇编 |
| [`faiss-pq-accumulate-kernel`](faiss-pq-accumulate-kernel/SKILL.md) | `kpbot-vectordb-faiss` | public | 改写 Faiss pq4/QBS 类 4-bit 查表累加核：字节域半字节拆分、成对加宽累加免回偏、qbs 分组映射与寄存器预算、尾段与 scaler 交互 |
| [`faiss-pq-group-scan`](faiss-pq-group-scan/SKILL.md) | `kpbot-vectordb-faiss` | public | 把 Faiss 8-bit PQ 逐码距离改写为"码即 lane"的分组扫描核：codes 转置、gather 取表、多组独立累加、组宽与启用阈值、尾部回退 |
| [`faiss-rabitq-optimization`](faiss-rabitq-optimization/SKILL.md) | `kpbot-vectordb-faiss` | public | 分析和优化 Faiss RaBitQ 索引的查询预处理、量化码字、距离估计和扫描路径 |
| [`faiss-scan-loop-overhead`](faiss-scan-loop-overhead/SKILL.md) | `kpbot-vectordb-faiss` | public | 消除 Faiss 扫描循环的非计算开销：可选过滤分支的编译期特化、统计计数批量化、间接索引改连续直取、候选容器与入口校验开销 |
| [`faiss-simd-layer-port`](faiss-simd-layer-port/SKILL.md) | `kpbot-vectordb-faiss` | public | 为 Faiss 增加或修正定宽 SIMD 层（如 256-bit SVE）：类型层构造、层级挂载与运行时分派、能力与向量长度门控、单层与动态分发两种构建语义、按翻译单元的编译属性与显式实例化 |
| [`faiss-simd-optimization`](faiss-simd-optimization/SKILL.md) | `kpbot-vectordb-faiss` | public | 根据采样、内核分派和数值约束评估 Faiss AArch64 的 NEON/SVE/SVE2 优化 |
| [`faiss-source-analysis`](faiss-source-analysis/SKILL.md) | `kpbot-vectordb-faiss` | public | 从当前 Faiss 检出追踪索引训练、add、search、数据布局和内核分派，给出可定位的源码证据 |
| [`faiss-sra-test`](faiss-sra-test/SKILL.md) | `kpbot-vectordb-faiss` | public | 构建和运行 sra_test 的 Faiss 测试适配器，核对算法注册、配置映射、加载库及 QPS/Recall 口径 |
| [`faiss-turboquant-optimization`](faiss-turboquant-optimization/SKILL.md) | `kpbot-vectordb-faiss` | public | 分析和优化目标 Faiss 实现中的 TurboQuant 距离估计、量化查表及查询预处理 |
<!-- END GENERATED:members -->

## 子域：Faiss 性能优化（原 vectordb/faiss/ 分组文档）

Faiss 查询路径性能优化的技能族：编排与契约、算法与候选、方法、执行与特征。本子域隶属 `skills/domains/vectordb-ann/faiss/`；成员按来源（成研 / 深研）分别维护。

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

方法 6 个（`faiss-pq-accumulate-kernel`、`faiss-pq-group-scan`、`faiss-lut-layout`、`faiss-scan-loop-overhead`、`faiss-memory-latency`、`faiss-early-exit`，文件已落入本子领域目录）与执行/特征 2 个（`faiss-benchmark-run`、`faiss-feature-capture`，后续 PR 提交 / 尚未就绪）随阶段并入上表。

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
| 算法调用链、参数与热点 | 对应 `faiss-ivfpq-optimization` / `faiss-ivfpqfs-optimization` / `faiss-hnsw-optimization` / `faiss-rabitq-optimization` / `faiss-turboquant-optimization` |
| NEON/SVE 选型与启用证据 | `faiss-simd-optimization` |
| 目标 ISA 未生效、需新增向量层级 | `faiss-simd-layer-port`（选型决策看 `faiss-simd-optimization`） |


### Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/vectordb-ann/faiss/**`
