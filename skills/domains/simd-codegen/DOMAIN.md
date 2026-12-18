# 向量化与代码生成域

向量化、循环变换、操作融合、分支消除、预取、访存布局、汇编优化（领域范围见 [仓库结构与技能规范 §4](../../../docs/repo-structure.md)）。本域目录由 `Plugins/code-optimizer/skills/` 中 `domain: simd-codegen` 的技能迁入而成；技能一律按名引用，安装后与其他技能平铺同级。

## 成员

| Skill | 职责 | 取自技能 frontmatter 的 description 首句 |
|---|---|---|
| [`apply-vectorization`](apply-vectorization/SKILL.md) | 将 C/C++ 或 AArch64 汇编中的循环评估并改写为 ARM NEON、SVE 或 SME 向量化方案，输出规范化 JSON 结果 |
| [`asm-optimization`](asm-optimization/SKILL.md) | ARM 汇编指令级优化，支持 LDP/STP 合并、后索引寻址、冗余 mov 消除、循环展开、流式成对加载展开、预取增强、循环计数器优化、指令惯用法优化、多向量合并测零和宏融合适配 |
| [`branch-elimination`](branch-elimination/SKILL.md) | 将循环体内不可预测分支改写为 ARM 条件选择指令，消除分支预测失败开销 |
| [`brgemm-optimization`](brgemm-optimization/SKILL.md) | 工作场景：鲲鹏/ARM 上 BRGEMM MatMul/Gemm 的性能调查、PackB/PrePack 与 blocked layout、 scratch、parallel-K、blocking、JIT 缓存和推理框架集成优化 |
| [`codegen-interface-threading`](codegen-interface-threading/SKILL.md) | 工作场景：为配置驱动的代码生成器新增一个算子语义参数，或把已有语义从编译期 固定改为运行期可传入 |
| [`codegen-openmp-integration`](codegen-openmp-integration/SKILL.md) | 工作场景：为已调优的单线程内核接入多线程运行时，或排查多线程版本的性能与 正确性异常 |
| [`codegen-semantic-path-split`](codegen-semantic-path-split/SKILL.md) | 工作场景：配置驱动的代码生成器需要决定某个语义分支落在生成期还是运行期， 典型情形是纯 GEMM 与累加 GEMM 的区分 |
| [`generic-timer-optimization`](generic-timer-optimization/SKILL.md) | 在 aarch64 热路径（自旋等待、轮询、超时判定循环）中用 ARM 通用定时器寄存器（mrs cntvct_el0 + cntfrq_el0）直接读取时间，替换循环内每轮迭代的 Clock::now()/clock_gettime vDSO 调用，消除时间检查开销 |
| [`hashmap-optimization`](hashmap-optimization/SKILL.md) | 哈希表性能优化标准流程 — 按"识别调用链路 → 瓶颈建模 → 仿真测试 → 杠杆实施"四阶段优化 hashmap，基于 PMU/top-down/SPE 数据判定访存延迟、计算、带宽三类瓶颈，查杠杆知识库 （预取流水线/锁行写意图预取/SoA 布局/SeqLock 无锁读/owner 分片/NEON SIMD/value 压缩） 实施并 A/B 交错验证，负结果回滚记账 |
| [`lance-bp-neon-optimize`](lance-bp-neon-optimize/SKILL.md) | 在 AArch64 平台上分析并优化 Lance 的 BP 解码，通过 NEON 加速位打包数据还原 |
| [`lance-rle-sve-optimize`](lance-rle-sve-optimize/SKILL.md) | 在 AArch64 平台上分析并优化 Lance 的 RLE 解码，通过 SVE 加速重复值展开 |
| [`loop-unrolling`](loop-unrolling/SKILL.md) | 对标量和 SIMD 代码执行循环展开优化，自行计算最优展开系数，提升流水线吞吐率 |
| [`memory-access-optimization`](memory-access-optimization/SKILL.md) | 优化访存模式（AoS→SoA、缓存行对齐、矩阵分块、循环重排），改善缓存利用率 |
| [`multimedia-code-optimizer`](multimedia-code-optimizer/SKILL.md) | Linux AArch64 媒体与计算密集型代码优化的统一入口，每次调用都先让用户重新选择 origin／summary／optimize 三种模式（不复用上次选择，也不因请求里提到某个模式而跳过确认）：origin 用领域优化知识与微架构性能建模改进实现并做独立验证 |
| [`operation-fusion`](operation-fusion/SKILL.md) | 融合通用 producer-consumer、map+reduce、scale+add、copy+transform、normalize/update 等相邻操作，减少中间 buffer、重复遍历、函数调用和 load/store |
| [`parallel-accumulator`](parallel-accumulator/SKILL.md) | 把归约循环中的串行累加器（sum += a[i]*b[i]、acc = fma(...)、total += x[i]、max/min）改写为多个独立累加器，重叠依赖链、隐藏浮点延迟，提升 IPC |
| [`precision-transform`](precision-transform/SKILL.md) | 对通用热点函数进行受控精度变换，包括升精度累加、低精度计算、宽窄转换融合、denormal/subnormal 规避 |
| [`prefetch-optimization`](prefetch-optimization/SKILL.md) | 对规律访存模式插入软件预取指令，减少内存延迟 |
| [`protobuf-optimization`](protobuf-optimization/SKILL.md) | C++ 服务中 protobuf 序列化库的性能优化 — 按"生产画像与路径分流 → 画像对齐微基 → 上游 diff 与形态前提核对 → 单变量 A/B → 生产外推封顶 → SPE 硬件确证"六步流程， 覆盖 parse（TcParser 调度层）与 map merge（MapMergeFrom）两大热点路径 |
| [`scalar-vector-hybrid`](scalar-vector-hybrid/SKILL.md) | 标矢量混合决策 Skill |
| [`simdjson-optimization`](simdjson-optimization/SKILL.md) | simdjson 解析器在 Kunpeng/AArch64 上的热点性能优化：定位并优化 stage1（结构索引）热点， 提升 parse 基准的 stage1 c/b 与 GB/s |
| [`sme-small-m-fused-read`](sme-small-m-fused-read/SKILL.md) | 工作场景：在鲲鹏 SME 上优化小 M 的 GEMM 算子，判断算力瓶颈是否落在操作数读取， 并用“整窗载入空闲 ZA 切片 + 按列提取”替代跨行 gather |
| [`source-transform-autovec`](source-transform-autovec/SKILL.md) | 对编译器 missed vectorization 的热点循环执行一次低风险源码变形，让编译器重新尝试自动向量化 |
| [`special-case-optimization`](special-case-optimization/SKILL.md) | 为通用热点函数生成特殊情况快路径、局部特化和局部等价改写，包括边界快路径、固定约束专用路径、形式替换、硬件契约路径和数值域候选 |
| [`utf8-validation-neon`](utf8-validation-neon/SKILL.md) | 把捆绑 utf8_range.c 中仅以 __SSE4_1__ 门控的 SIMD 校验改路由到库内自带 NEON 实现——AArch64 上 utf8_range_Validate/IsValid 全部落到 naive 标量逐字节循环时，通过平台分发复用 range-neon.c 的现成实现，不手写 SIMD |

## 目录约定

- 技能直接平铺为 `skills/domains/simd-codegen/<skill>/SKILL.md`；本目录恒带 `DOMAIN.md`（安装器据此识别为分组）。目录内不放置共享的 `references/` 或 `scripts/`。
- 用例镜像的构建上下文取 `skills/`（从 `cases/<case>/` 起上溯五级），`dockerfile` 与 `COPY` 路径以 `domains/simd-codegen/<skill>/` 为前缀。
- 新增成员只在本文件登记；`skill.yaml` 以 `domain: simd-codegen` 声明位置、以 `package` 声明所属发布包。

## Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`skills/domains/simd-codegen/**`
