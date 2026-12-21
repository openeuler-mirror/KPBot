# 向量化与代码生成域

向量化、循环变换、操作融合、分支消除、预取、访存布局、汇编优化及算子/格式代码生成（领域范围见 [仓库结构与技能规范 §4](../../../docs/governance/repo-structure.md)）。

本域已按子领域拆分（[仓库结构 §1.2](../../../docs/governance/repo-structure.md)）：**每个子领域是一个目录、一个可单独安装的插件，也是一个负责人边界**。子领域在 [`domain.yaml`](domain.yaml) 中登记（插件名、范围、owners），各子领域目录下的 `DOMAIN.md` 记录其成员、域内路由与评审口径。其中通用循环与 SIMD/汇编核心方法子领域（kpbot-simd-loop-vec）已作为 code-optimizer 的默认插件依赖自动随主流水线安装，其余 3 个垂直专项插件按需独立安装。技能一律按名引用，安装后与其他技能平铺同级。

## 子领域

<!-- BEGIN GENERATED:subdomains (tools/build_domain_docs.py) -->
| 子领域 | 目录 | 插件 | 技能数 | 范围 |
|---|---|---|---|---|
| [通用循环、访存与 SIMD/汇编优化](loop-vectorization/DOMAIN.md) | `loop-vectorization/` | `kpbot-simd-loop-vec` | 12 | C/C++/Rust 通用热点循环的 NEON/SVE/SME 向量化、源码变形辅助自动向量化、标矢量混合、多累加器并行归约、循环展开、分支消除、操作融合、软件预取、访存布局（AoS→SoA/分块）、受控精度变换、特例快路径与 AArch64 汇编级优化 |
| [GEMM/SME 微内核与配置驱动算子代码生成](gemm-codegen/DOMAIN.md) | `gemm-codegen/` | `kpbot-simd-gemm-codegen` | 5 | 鲲鹏/ARM 上 BRGEMM/MatMul（PackB/PrePack/blocked layout/parallel-K/框架集成）与 SME 小 M GEMM ZA 整窗融合读取优化，以及配置驱动代码生成器的生成期/运行期语义分支、语义参数贯通与 OpenMP 多线程接入 |
| [列存、序列化与文本格式 SIMD 加速](data-formats/DOMAIN.md) | `data-formats/` | `kpbot-simd-data-formats` | 5 | Lance 列存 Bit-Packing（NEON）与 RLE（SVE）解码优化、Protobuf 解析与 MapMerge 六步优化、simdjson stage1 结构索引加速，以及 utf8_range 平台分发复用 NEON UTF-8 校验 |
| [媒体算子、哈希表与通用定时器热路径优化](media-containers/DOMAIN.md) | `media-containers/` | `kpbot-simd-media-containers` | 3 | Linux AArch64 媒体与计算密集型代码三模式优化工作流、哈希表四阶段瓶颈建模与杠杆实施（预取流水线/SoA/SeqLock/NEON/压缩），以及自旋/轮询热路径 cntvct_el0 通用定时器替换 |

整域安装用 bundle 插件 `kpbot-simd-codegen`（依赖上表全部插件，本身不含技能）。
<!-- END GENERATED:subdomains -->

## 安装

- 单个子领域：Claude Code 用 `/plugin install <插件>@kpbot-marketplace`；install.sh 用 `bash install.sh project <claude|opencode|codex|dsh> --plugins <插件>[,<插件>...]`。
- 整个领域：安装 bundle 插件 kpbot-simd-codegen。
- 不带 `--plugins` 时，安装器仍安装全部插件（含本域全部子领域），行为与拆分前一致。

## 跨子领域路由

- C/C++/Rust 通用热点循环的 NEON/SVE/SME 向量化、辅助自动向量化、多累加器、展开、预取、访存布局、分支消除、操作融合、精度变换、特例快路径或汇编调度 → [通用循环与 SIMD/汇编子领域](loop-vectorization/DOMAIN.md)（kpbot-simd-loop-vec）
- BRGEMM/MatMul（oneDNN/PackB/PrePack/parallel-K）、SME 小 M GEMM ZA 整窗读取或配置驱动算子代码生成器（语义分支/参数贯通/OpenMP 接入） → [GEMM/SME 与算子代码生成子领域](gemm-codegen/DOMAIN.md)（kpbot-simd-gemm-codegen）
- Lance 列存 Bit-Packing/RLE 解码、Protobuf 解析/MapMerge、simdjson 结构索引或 `utf8_range` NEON UTF-8 校验路由 → [列存、序列化与文本格式子领域](data-formats/DOMAIN.md)（kpbot-simd-data-formats）
- Linux AArch64 媒体算子三模式优化、哈希表四阶段瓶颈建模优化或自旋/轮询热路径 `cntvct_el0` 定时器替换 → [媒体算子、哈希表与定时器热路径子领域](media-containers/DOMAIN.md)（kpbot-simd-media-containers）

## 目录约定

- 领域根目录只放 `domain.yaml`、`DOMAIN.md` 与已登记的子领域目录；子领域目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（`tools/validate_catalog.py` R10）。
- 用例镜像的构建上下文取 `skills/`（从 `cases/<case>/` 起上溯六级 `../../../../../..`），`dockerfile` 与 `COPY` 路径以 `domains/simd-codegen/<subdomain>/<skill>/` 为前缀。
- 新增技能：放进对应子领域目录，`skill.yaml` 声明 `domain: simd-codegen`、`subdomain: <子领域>`、`package: <子领域插件>`（R11）；正文按名提到的其他插件技能写进 `requires` 或 `suggests`（R12）。
- 成员表与子领域索引由 `tools/build_domain_docs.py` 生成，不手改；手写内容放在生成区块之外。

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 子领域 | 发布插件 | description 首句 |
|---|---|---|---|
| [`apply-vectorization`](loop-vectorization/apply-vectorization/SKILL.md) | 通用循环、访存与 SIMD/汇编优化 | `kpbot-simd-loop-vec` | 将 C/C++ 或 AArch64 汇编中的循环评估并改写为 ARM NEON、SVE 或 SME 向量化方案，输出规范化 JSON 结果 |
| [`asm-optimization`](loop-vectorization/asm-optimization/SKILL.md) | 通用循环、访存与 SIMD/汇编优化 | `kpbot-simd-loop-vec` | ARM 汇编指令级优化，支持 LDP/STP 合并、后索引寻址、冗余 mov 消除、循环展开、流式成对加载展开、预取增强、循环计数器优化、指令惯用法优化、多向量合并测零和宏融合适配 |
| [`branch-elimination`](loop-vectorization/branch-elimination/SKILL.md) | 通用循环、访存与 SIMD/汇编优化 | `kpbot-simd-loop-vec` | 将循环体内不可预测分支改写为 ARM 条件选择指令，消除分支预测失败开销 |
| [`brgemm-optimization`](gemm-codegen/brgemm-optimization/SKILL.md) | GEMM/SME 微内核与配置驱动算子代码生成 | `kpbot-simd-gemm-codegen` | 工作场景：鲲鹏/ARM 上 BRGEMM MatMul/Gemm 的性能调查、PackB/PrePack 与 blocked layout、 scratch、parallel-K、blocking、JIT 缓存和推理框架集成优化 |
| [`codegen-interface-threading`](gemm-codegen/codegen-interface-threading/SKILL.md) | GEMM/SME 微内核与配置驱动算子代码生成 | `kpbot-simd-gemm-codegen` | 工作场景：为配置驱动的代码生成器新增一个算子语义参数，或把已有语义从编译期 固定改为运行期可传入 |
| [`codegen-openmp-integration`](gemm-codegen/codegen-openmp-integration/SKILL.md) | GEMM/SME 微内核与配置驱动算子代码生成 | `kpbot-simd-gemm-codegen` | 工作场景：为已调优的单线程内核接入多线程运行时，或排查多线程版本的性能与 正确性异常 |
| [`codegen-semantic-path-split`](gemm-codegen/codegen-semantic-path-split/SKILL.md) | GEMM/SME 微内核与配置驱动算子代码生成 | `kpbot-simd-gemm-codegen` | 工作场景：配置驱动的代码生成器需要决定某个语义分支落在生成期还是运行期， 典型情形是纯 GEMM 与累加 GEMM 的区分 |
| [`generic-timer-optimization`](media-containers/generic-timer-optimization/SKILL.md) | 媒体算子、哈希表与通用定时器热路径优化 | `kpbot-simd-media-containers` | 在 aarch64 热路径（自旋等待、轮询、超时判定循环）中用 ARM 通用定时器寄存器（mrs cntvct_el0 + cntfrq_el0）直接读取时间，替换循环内每轮迭代的 Clock::now()/clock_gettime vD… |
| [`hashmap-optimization`](media-containers/hashmap-optimization/SKILL.md) | 媒体算子、哈希表与通用定时器热路径优化 | `kpbot-simd-media-containers` | 哈希表性能优化标准流程 — 按"识别调用链路 → 瓶颈建模 → 仿真测试 → 杠杆实施"四阶段优化 hashmap，基于 PMU/top-down/SPE 数据判定访存延迟、计算、带宽三类瓶颈，查杠杆知识库 （预取流水线/锁行写意图预取/S… |
| [`lance-bp-neon-optimize`](data-formats/lance-bp-neon-optimize/SKILL.md) | 列存、序列化与文本格式 SIMD 加速 | `kpbot-simd-data-formats` | 在 AArch64 平台上分析并优化 Lance 的 BP 解码，通过 NEON 加速位打包数据还原 |
| [`lance-rle-sve-optimize`](data-formats/lance-rle-sve-optimize/SKILL.md) | 列存、序列化与文本格式 SIMD 加速 | `kpbot-simd-data-formats` | 在 AArch64 平台上分析并优化 Lance 的 RLE 解码，通过 SVE 加速重复值展开 |
| [`loop-unrolling`](loop-vectorization/loop-unrolling/SKILL.md) | 通用循环、访存与 SIMD/汇编优化 | `kpbot-simd-loop-vec` | 对标量和 SIMD 代码执行循环展开优化，自行计算最优展开系数，提升流水线吞吐率 |
| [`memory-access-optimization`](loop-vectorization/memory-access-optimization/SKILL.md) | 通用循环、访存与 SIMD/汇编优化 | `kpbot-simd-loop-vec` | 优化访存模式（AoS→SoA、缓存行对齐、矩阵分块、循环重排），改善缓存利用率 |
| [`multimedia-code-optimizer`](media-containers/multimedia-code-optimizer/SKILL.md) | 媒体算子、哈希表与通用定时器热路径优化 | `kpbot-simd-media-containers` | Linux AArch64 媒体与计算密集型代码优化的统一入口，每次调用都先让用户重新选择 origin／summary／optimize 三种模式（不复用上次选择，也不因请求里提到某个模式而跳过确认）：origin 用领域优化知识与微架构… |
| [`operation-fusion`](loop-vectorization/operation-fusion/SKILL.md) | 通用循环、访存与 SIMD/汇编优化 | `kpbot-simd-loop-vec` | 融合通用 producer-consumer、map+reduce、scale+add、copy+transform、normalize/update 等相邻操作，减少中间 buffer、重复遍历、函数调用和 load/store |
| [`parallel-accumulator`](loop-vectorization/parallel-accumulator/SKILL.md) | 通用循环、访存与 SIMD/汇编优化 | `kpbot-simd-loop-vec` | 把归约循环中的串行累加器（sum += a[i]*b[i]、acc = fma(...)、total += x[i]、max/min）改写为多个独立累加器，重叠依赖链、隐藏浮点延迟，提升 IPC |
| [`precision-transform`](loop-vectorization/precision-transform/SKILL.md) | 通用循环、访存与 SIMD/汇编优化 | `kpbot-simd-loop-vec` | 对通用热点函数进行受控精度变换，包括升精度累加、低精度计算、宽窄转换融合、denormal/subnormal 规避 |
| [`prefetch-optimization`](loop-vectorization/prefetch-optimization/SKILL.md) | 通用循环、访存与 SIMD/汇编优化 | `kpbot-simd-loop-vec` | 对规律访存模式插入软件预取指令，减少内存延迟 |
| [`protobuf-optimization`](data-formats/protobuf-optimization/SKILL.md) | 列存、序列化与文本格式 SIMD 加速 | `kpbot-simd-data-formats` | C++ 服务中 protobuf 序列化库的性能优化 — 按"生产画像与路径分流 → 画像对齐微基 → 上游 diff 与形态前提核对 → 单变量 A/B → 生产外推封顶 → SPE 硬件确证"六步流程， 覆盖 parse（TcParse… |
| [`scalar-vector-hybrid`](loop-vectorization/scalar-vector-hybrid/SKILL.md) | 通用循环、访存与 SIMD/汇编优化 | `kpbot-simd-loop-vec` | 标矢量混合决策 Skill |
| [`simdjson-optimization`](data-formats/simdjson-optimization/SKILL.md) | 列存、序列化与文本格式 SIMD 加速 | `kpbot-simd-data-formats` | simdjson 解析器在 Kunpeng/AArch64 上的热点性能优化：定位并优化 stage1（结构索引）热点， 提升 parse 基准的 stage1 c/b 与 GB/s |
| [`sme-small-m-fused-read`](gemm-codegen/sme-small-m-fused-read/SKILL.md) | GEMM/SME 微内核与配置驱动算子代码生成 | `kpbot-simd-gemm-codegen` | 工作场景：在鲲鹏 SME 上优化小 M 的 GEMM 算子，判断算力瓶颈是否落在操作数读取， 并用“整窗载入空闲 ZA 切片 + 按列提取”替代跨行 gather |
| [`source-transform-autovec`](loop-vectorization/source-transform-autovec/SKILL.md) | 通用循环、访存与 SIMD/汇编优化 | `kpbot-simd-loop-vec` | 对编译器 missed vectorization 的热点循环执行一次低风险源码变形，让编译器重新尝试自动向量化 |
| [`special-case-optimization`](loop-vectorization/special-case-optimization/SKILL.md) | 通用循环、访存与 SIMD/汇编优化 | `kpbot-simd-loop-vec` | 为通用热点函数生成特殊情况快路径、局部特化和局部等价改写，包括边界快路径、固定约束专用路径、形式替换、硬件契约路径和数值域候选 |
| [`utf8-validation-neon`](data-formats/utf8-validation-neon/SKILL.md) | 列存、序列化与文本格式 SIMD 加速 | `kpbot-simd-data-formats` | 把捆绑 utf8_range.c 中仅以 __SSE4_1__ 门控的 SIMD 校验改路由到库内自带 NEON 实现——AArch64 上 utf8_range_Validate/IsValid 全部落到 naive 标量逐字节循环时，通… |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`domain.yaml`](domain.yaml)
- 评审范围：`skills/domains/simd-codegen/**`
