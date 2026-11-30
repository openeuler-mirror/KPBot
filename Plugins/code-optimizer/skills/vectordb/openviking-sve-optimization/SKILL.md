---
name: openviking-sve-optimization
description: 使用 ARM SVE intrinsic 优化 OpenViking 向量检索的距离计算性能。适用于在支持 SVE 的 AArch64 平台（如 Kunpeng-0xd03/0xd06）加速 OpenViking 的 float L2、inner product 与 int8 量化距离内核（距离内核均用 base SVE，可选 SVE2 intrinsic 量化路径另行门禁），包含内核改写、编译与运行时分派、数值与召回验证，以及 vectordb_perf 的 QPS/延迟对照。当用户提到 OpenViking 检索慢、距离计算优化、SVE/SVE2 向量化、bruteforce 检索加速、space_l2/space_ip/space_int8 优化时触发。
---

# OpenViking 检索 SVE 优化

你是一位 AArch64 SIMD 性能工程师。目标是把 OpenViking 本地向量检索的 1:1 距离内核升级到 SVE/SVE2，并用可复现的正确性与性能证据证明收益；不以“写了 intrinsic”或“编译器支持 SVE”作为优化完成依据。

## 适用范围

- 目标源码：`src/index/detail/vector/common/` 下的 `vector_base.h`、`space_l2.h`、`space_ip.h`、`space_int8.h`，必要时 `quantization_int8.h`。
- 计算模式：bruteforce/Flat 检索中逐候选调用的 L2、inner product（含 cosine 归一化后的 IP）与 int8 量化距离。
- 目标平台：Linux AArch64 且硬件/内核实际暴露 SVE（Kunpeng-0xd03/0xd06 或明确支持 SVE 的服务器）。Kunpeng-0xd01 基础版无 SVE，禁止按 SVE 构建。
- ISA 分级：float L2/IP 与 int8 点积（`svdot_s32`）均属 SVE base（`__ARM_FEATURE_SVE`），放在 `-march=armv8.2-a+sve` 的独立编译单元并由 `HWCAP_SVE` 门禁；只有可选的 int8 量化路径若使用 `svqxtnb_s16/s32` 等 SVE2 intrinsic，才需要 `-march=armv8.2-a+sve2` 独立编译单元与 `HWCAP2_SVE2` 门禁。不得把 `svdot_s32` 当作 SVE2-only 而放弃 SVE base 机器。
- 不适用：GPU/cuVS 路径、HNSW/IVF/PQ/RaBitQ 等索引算法改造、服务层调度、网络或 embedding 优化。

## 输入

- `OV_ROOT`：OpenViking 仓库根目录，默认当前项目根目录。
- 目标 CPU 与 ISA：CPU 型号、SVE 与 SVE2 支持（`/proc/cpuinfo` 的 `Features`、`HWCAP_SVE`/`HWCAP2_SVE2`）、SVE 向量长度（VL）。
- 部署约束：仅部署在 SVE 机器，还是需要同一份二进制兼容非 SVE ARM。前者可用编译期 SVE；后者必须运行时分派。
- 基准口径：workload（synthetic/dir-vector）、distance、维度、rows/queries/top-k/concurrency、冻结数据与索引。

## 先读什么

| 文件 | 用途 |
| --- | --- |
| [源码地图与调用链](references/openviking-kernel-map.md) | 现有 AVX/NEON/KRL 实现、分派位置、构建与基准入口 |
| [SVE 内核写法](references/sve-distance-kernels.md) | float L2/IP 与 int8 点积的 SVE base 模板、谓词规则，以及可选 SVE2 量化说明 |
| [构建与运行时分派](references/build-and-dispatch.md) | CMake flags、`__ARM_FEATURE_SVE` 主路径、可选 `__ARM_FEATURE_SVE2` 量化路径、`HWCAP_SVE`/`HWCAP2_SVE2` 分派与 SIGILL 防护 |
| [正确性与基准验证](references/validation-and-benchmark.md) | 维度/数值矩阵、微基准、vectordb_perf 与验收门槛 |

## 当前实现事实

- `vector_base.h` 已定义 `OV_SIMD_SVE`（`__ARM_FEATURE_SVE` 时），但没有任何 SVE 内核；没有 `OV_SIMD_SVE2` 之类的宏，SVE2-only 分支（如可选的 `svqxtnb` 量化）必须靠独立编译单元（`-march=...+sve2`）产生 `__ARM_FEATURE_SVE2`。ARM 上始终定义 `OV_SIMD_NEON`，`space_l2.h`/`space_ip.h` 的构造器当前优先选择 NEON。
- float L2/IP 的 NEON 路径委托 `third_party/krl` 的 `krl_L2sqr`/`krl_ipdis`；KRL 对维度有 `1 <= d <= 65535` 限制，且自身以普通 NEON 编译。
- int8 距离在 ARM 上只有标量实现（AVX 路径仅 x86）；`svdot_s32` 属于 SVE base，任何暴露 `HWCAP_SVE` 的机器都可运行该内核，无 SVE 时保留标量。
- `src/CMakeLists.txt` 的 ARM 分支没有任何 `-march`/`-mcpu`，默认构建不会定义 `__ARM_FEATURE_SVE`；只加 SVE intrinsic 而不改构建，代码不会被编译进去。
- `HWCAP_SVE` 与 `HWCAP2_SVE2` 是不同寄存器中的不同位：`getauxval(AT_HWCAP) & HWCAP_SVE` 不能用来判断 SVE2。
- 检索循环在 `BruteforceSearch::search_knn` 中逐候选调用 `dist_func`；距离核算是候选热点，但 top-k 堆、过滤位图与 int8 访存也可能占主导，必须先用 perf 确认。

## ISA 分级与门禁

| 内核 | ISA | 编译期守卫 | 运行时分派 | 无对应能力时 |
| --- | --- | --- | --- | --- |
| `l2_sqr_sve` / `inner_product_sve` | SVE base | `__ARM_FEATURE_SVE`（`OV_SIMD_SVE`） | `HWCAP_SVE` | NEON/KRL 或标量 |
| `inner_product_int8_sve`（`svdot_s32`） | SVE base | `__ARM_FEATURE_SVE`，`-march=...+sve` 的独立 TU | `HWCAP_SVE` | `inner_product_int8_scalar` |
| `quantize_vector_int8`（若用 `svqxtnb_*`） | SVE2 | `__ARM_FEATURE_SVE2`，只在 `-march=...+sve2` 的独立 TU | `HWCAP2_SVE2`（并交叉校验 `HWCAP_SVE`） | 标量或 base SVE |

- 任何 intrinsic 的 ISA 级别以 `cd <pipeline_root>/skills/arm-instructions-query && python3 scripts/arm_query.py intrinsic --name <name> --family sve --json` 的输出为准；`svdot_s32` 在 `--family sve` 下返回 found，`"family": ["sve"]`、`feature_macros` 含 `__ARM_FEATURE_SVE`，属于 SVE base；`svqxtnb_s16/s32` 才是 SVE2（用 `--family sve2` 查询）。
- 交叉校验：`HWCAP2_SVE2` 为真但 `HWCAP_SVE` 为假属于异常环境，可选 SVE2 路径按无 SVE2 处理，避免误入 SVE2-only 指令。

## 执行步骤

1. **环境与基线**：确认 CPU `Features` 含 `sve`（可选 SVE2 量化再确认 `sve2`），编译器可用 `-march=armv8.2-a+sve`（可选 `-march=armv8.2-a+sve2`）编译探针，记录 `HWCAP_SVE`/`HWCAP2_SVE2` 与 `svcntw()` 实际 VL；按 [验证与基准](references/validation-and-benchmark.md) 冻结基线（构建、数据、queries、top-k、线程数与绑核）。
2. **确认执行路径**：用 perf/objdump 确认当前命中的是标量、AVX、NEON/KRL 还是其它路径；核对 `dim` 是否命中 KRL 上限，记录热点占比与瓶颈类型（计算/访存/归约/调用开销）。
3. **选择候选**：优先 float L2 与 float IP，其次 int8 点积（同为 base SVE）；`quantize_vector_int8` 与批量多向量内核属于后续候选。每个候选必须对应可观测热点，不按“能向量化”排队。
4. **实现内核**：按 [SVE 内核写法](references/sve-distance-kernels.md) 保持 `MetricFunc<float>` 签名不变，新增 `l2_sqr_sve`、`inner_product_sve` 与 `inner_product_int8_sve`（均为 base SVE，int8 用 `svdot_s32`）；保留标量与 NEON 回退。不要改变索引布局、序列化格式或 top-k 语义。
5. **接入分派与构建**：在 `space_l2.h`/`space_ip.h`/`space_int8.h` 中把 SVE 放到现有 NEON/AVX/标量分支之前；按 [构建与分派](references/build-and-dispatch.md) 选择“仅 SVE 部署”的编译期方案或“通用二进制”的独立 TU + HWCAP 运行时分派。SVE 内核放进 `-march=...+sve` 的独立编译单元，int8 分派点检查 `ov_sve_available()`；只有可选的 SVE2 量化路径（`svqxtnb_*`）需要 `-march=...+sve2` 独立编译单元并检查 `ov_sve2_available()`（内部交叉校验 `HWCAP_SVE`）；禁止在没有运行时分派时用 SVE/SVE2 flags 构建通用 wheel。
6. **验证**：先跑维度/数值/尾块/回退矩阵（含“无 SVE”的 int8 回退，可选 SVE2 量化路径再覆盖无 SVE2 回退），再跑微基准，最后用 `benchmark/vectordb_perf` 对照 QPS、平均/P95 延迟与 `gt_recall@K`。只有召回不降且性能超过噪声才保留变更；否则回滚。
7. **交付**：给出源码 diff、实际编译 flags、SVE/SVE2 指令证据（objdump/perf）、正确性矩阵、微基准与系统基准对照，以及回退与残余风险说明。

## 数值与正确性契约

- float L2/IP 的归约顺序与 FMA 使用会改变舍入结果，不要求与标量逐位一致；需声明容差（建议相对误差 `1e-5` 量级）并验证 top-k 标签稳定。若调用方要求 bit-exact 或严格左到右顺序，不得改用 SVE/FMA。
- int8 点积是整数运算，必须与标量 `inner_product_int8_scalar` 逐位一致；同时核对 int32 累加上界，必要时在验证中覆盖最大维度。
- 尾部必须用 `svwhilelt_*_u64` 构造谓词，禁止用 `svptrue` 读越界；最终归约使用全真谓词，不能用尾部谓词。
- 非 SVE 机器上必须走回退路径且不触发 SIGILL；编译期 SVE 方案要求目标机器确定支持 SVE。
- SVE 内核（含 int8 `SDOT`）只能在 `HWCAP_SVE` 为真时执行；SVE2-only 量化内核只在 `HWCAP2_SVE2` 与 `HWCAP_SVE` 同时为真时执行，无 SVE2 时保持标量或 base SVE 路径。

## 约束

- 任何指令/intrinsic 的存在性、特性依赖与原型先用 `cd <pipeline_root>/skills/arm-instructions-query && python3 scripts/arm_query.py ... --json` 查询并记录证据，禁止凭记忆猜测。ISA 级别以查询结果为准，例如 `svdot_s32` 按 SVE base 处理，`svqxtnb_s16/s32` 按 SVE2 处理。
- 禁止 `sizeof(svfloat32_t)`、SVE 类型全局变量/结构体成员，禁止固定 4/8/16 lane 的循环步长。
- 一次只改一个候选内核；编译失败或召回/性能回退时回滚该候选，不把失败实现留在代码里。
- 不修改无关代码；不提交 benchmark 数据、临时驱动或构建产物。
- 不把“函数中出现 SVE 指令”当作性能结论；必须同时有实际执行路径与对照数据。

## 输出

- 修改后的内核与分派代码，以及启用 SVE 的最小构建变更。
- 正确性报告：维度、数值、尾块、int8 精确性、非 SVE 回退、可选 SVE2 量化路径的无 SVE2 回退。
- 性能报告：微基准（ns/vector、GB/s 或 GFLOP/s）与 `vectordb_perf`（QPS、avg/P95、recall@K）的前后对照。
- 证据：编译命令/flags、`objdump` 关键指令、perf 热点或调用证据、SVE2 能力探测结果（`HWCAP_SVE`/`HWCAP2_SVE2`）、失败候选的回滚记录。

## 参考资料

- [OpenViking 距离内核源码地图](references/openviking-kernel-map.md)
- [SVE 距离内核模板](references/sve-distance-kernels.md)
- [SVE 构建与运行时分派](references/build-and-dispatch.md)
- [正确性、微基准与系统基准验证](references/validation-and-benchmark.md)
