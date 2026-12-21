# 通用循环、访存与 SIMD/汇编优化（simd-codegen 子领域）

承载通用 C/C++/Rust 热点循环的 12 个核心优化方法技能，既可独立安装使用，也作为 code-optimizer 主流水线 `apply-optimization` / `decide-optimization` 的默认策略依赖随主流水线一并安装。

- 发布插件：kpbot-simd-loop-vec（Claude Code：`/plugin install kpbot-simd-loop-vec@kpbot-marketplace`；install.sh：`--plugins kpbot-simd-loop-vec`）
- 所属领域：[向量化与代码生成域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 组内协作

- 向量化与指令生成：编译器 missed-vectorization 低风险改写走 `source-transform-autovec`；手写 NEON/SVE/SME intrinsic 与汇编循环走 `apply-vectorization`；标量与向量流水线混排走 `scalar-vector-hybrid`；指令级 LDP/STP、后索引、宏融合与调度走 `asm-optimization`。
- 循环依赖链与控制流：归约串行依赖链拆分走 `parallel-accumulator`；展开系数计算走 `loop-unrolling`；不可预测分支转条件选择走 `branch-elimination`；相邻循环/缓冲融合走 `operation-fusion`。
- 访存、精度与快路径：AoS→SoA、缓存行对齐与分块走 `memory-access-optimization`；规律访存软件预取走 `prefetch-optimization`；受控升/降精度与 subnormal 规避走 `precision-transform`；边界与高频输入快路径特化走 `special-case-optimization`。

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`apply-vectorization`](apply-vectorization/SKILL.md) | `kpbot-simd-loop-vec` | public | 将 C/C++ 或 AArch64 汇编中的循环评估并改写为 ARM NEON、SVE 或 SME 向量化方案，输出规范化 JSON 结果 |
| [`asm-optimization`](asm-optimization/SKILL.md) | `kpbot-simd-loop-vec` | public | ARM 汇编指令级优化，支持 LDP/STP 合并、后索引寻址、冗余 mov 消除、循环展开、流式成对加载展开、预取增强、循环计数器优化、指令惯用法优化、多向量合并测零和宏融合适配 |
| [`branch-elimination`](branch-elimination/SKILL.md) | `kpbot-simd-loop-vec` | public | 将循环体内不可预测分支改写为 ARM 条件选择指令，消除分支预测失败开销 |
| [`loop-unrolling`](loop-unrolling/SKILL.md) | `kpbot-simd-loop-vec` | public | 对标量和 SIMD 代码执行循环展开优化，自行计算最优展开系数，提升流水线吞吐率 |
| [`memory-access-optimization`](memory-access-optimization/SKILL.md) | `kpbot-simd-loop-vec` | public | 优化访存模式（AoS→SoA、缓存行对齐、矩阵分块、循环重排），改善缓存利用率 |
| [`operation-fusion`](operation-fusion/SKILL.md) | `kpbot-simd-loop-vec` | public | 融合通用 producer-consumer、map+reduce、scale+add、copy+transform、normalize/update 等相邻操作，减少中间 buffer、重复遍历、函数调用和 load/store |
| [`parallel-accumulator`](parallel-accumulator/SKILL.md) | `kpbot-simd-loop-vec` | public | 把归约循环中的串行累加器（sum += a[i]*b[i]、acc = fma(...)、total += x[i]、max/min）改写为多个独立累加器，重叠依赖链、隐藏浮点延迟，提升 IPC |
| [`precision-transform`](precision-transform/SKILL.md) | `kpbot-simd-loop-vec` | public | 对通用热点函数进行受控精度变换，包括升精度累加、低精度计算、宽窄转换融合、denormal/subnormal 规避 |
| [`prefetch-optimization`](prefetch-optimization/SKILL.md) | `kpbot-simd-loop-vec` | public | 对规律访存模式插入软件预取指令，减少内存延迟 |
| [`scalar-vector-hybrid`](scalar-vector-hybrid/SKILL.md) | `kpbot-simd-loop-vec` | public | 标矢量混合决策 Skill |
| [`source-transform-autovec`](source-transform-autovec/SKILL.md) | `kpbot-simd-loop-vec` | public | 对编译器 missed vectorization 的热点循环执行一次低风险源码变形，让编译器重新尝试自动向量化 |
| [`special-case-optimization`](special-case-optimization/SKILL.md) | `kpbot-simd-loop-vec` | public | 为通用热点函数生成特殊情况快路径、局部特化和局部等价改写，包括边界快路径、固定约束专用路径、形式替换、硬件契约路径和数值域候选 |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/simd-codegen/loop-vectorization/**`
