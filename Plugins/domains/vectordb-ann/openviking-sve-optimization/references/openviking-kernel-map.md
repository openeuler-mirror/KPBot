# OpenViking 距离内核源码地图

本文件只描述当前仓库的实现事实与接入点；行号会随版本变化，定位时以符号名为准。

## 1. 检索调用链

```text
Collection / backend search
  → IndexManager / VectorIndexAdapter
  → vectordb::BruteforceSearch::search_knn
       src/index/detail/vector/common/bruteforce.h
       ├─ quantizer_->encode(query_data, dim, encoded_query)
       ├─ space_->get_metric_function() / get_metric_params()
       ├─ for each candidate:
       │    ptr = data_buffer_ + i * element_byte_size_
       │    dist = compute_score(encoded_query, ptr, ...)
       │      └─ dist_func(encoded_query, ptr, params)
       │    pq.emplace / pq.pop（top-k 堆）
       └─ 输出 labels/scores（L2 与 cosine 有分数变换）
```

- `MetricFunc<T>` 的签名是 `T (*)(const void* vec1, const void* vec2, const void* params)`；`params` 实际指向 `size_t dim`。
- 检索循环每次只比较一个候选向量，没有批量距离接口；SVE 内核仍是 1:1 调用。
- 只有本地/Flat 后端走这条链；远端 VikingDB、cuVS 或 OpenGauss 后端有各自实现，优化前先确认实际后端。

## 2. 距离内核与分派

| 文件 | 主要符号 | 说明 |
| --- | --- | --- |
| `vector_base.h` | `MetricFunc`、`VectorSpace<T>`、`OV_PLATFORM_ARM`、`OV_SIMD_NEON`、`OV_SIMD_SVE` | 平台/SIMD 检测；`OV_SIMD_SVE` 已定义但未被任何内核使用；ARM 上 `OV_SIMD_NEON` 始终定义 |
| `space_l2.h` | `l2_sqr_ref`、`l2_sqr_avx512`、`l2_sqr_avx`、`l2_sqr_sse`、`l2_sqr_neon`、`L2Space` | float 平方 L2；NEON 调用 `krl_L2sqr`；构造器当前按 NEON → AVX512 → AVX → SSE → 标量选择 |
| `space_ip.h` | `inner_product_ref`、`inner_product_avx512`、`inner_product_avx`、`inner_product_sse`、`inner_product_neon`、`InnerProductSpace` | float 内积；NEON 调用 `krl_ipdis`；分派顺序同 L2 |
| `space_int8.h` | `inner_product_int8_scalar`、`inner_product_int8_avx`、`inner_product_distance_int8`、`l2_distance_int8`、`InnerProductSpaceInt8`、`L2SpaceInt8` | int8 点积与量化距离；ARM 只有标量；AVX 仅 x86 |
| `quantization_int8.h` | `quantize_vector_int8`、`dequantize_vector_int8` | 写入/查询编码时的 int8 量化；标量实现 |
| `quantizer.h` | `Float32Quantizer`、`Int8Quantizer`、`createQuantizer` | 编码器选择；int8 的编码尺寸依赖 distance 类型 |

## 3. 数据布局与语义

- float：连续 `dim` 个 `float`，无额外元数据；`get_vector_byte_size()` 为 `dim * sizeof(float)`。
- int8（IP）：`dim` 个 `int8_t` + 1 个 `float scale`。
- int8（L2）：`dim` 个 `int8_t` + `float scale` + `float norm_sq`。
- int8 量化：`scale = max_abs / 127`，量化值 clamp 到 `[-127, 127]` 后按 `std::round` 取整；`norm_sq` 用原始 float 向量计算。
- int8 距离：
  - IP：`dot(int8) * scale1 * scale2`。
  - L2：`norm_sq1 + norm_sq2 - 2 * dot(int8) * scale1 * scale2`，最后 clamp 到 `>= 0`。
- `bruteforce.h` 的分数变换：L2 使用 `1 - dense_raw`；cosine 使用 `clamp((ip + 1) * 0.5, 0, 1)`。因此距离数值的微小变化可能影响接近并列的 top-k 顺序，必须有召回验证。

## 4. 现有加速实现

### 4.1 float AVX/SSE（x86）

- AVX512：16 float/步，`_mm512_*`，最后 `_mm512_reduce_add_ps`。
- AVX：8 float/步，最后先把 256 位折成 128 位，再 `_mm_hadd_ps`。
- SSE：4 float/步，`_mm_hadd_ps`。
- 尾段：标量循环补齐。
- 这些实现使用“先乘后加”的写法，但编译器是否收缩为 FMA 取决于 flags；不要假设它们与标量逐位一致。

### 4.2 float NEON（ARM，KRL）

- `space_l2.h`/`space_ip.h` 在 `OV_SIMD_NEON` 下包含 `krl.h`，调用：
  - `krl_L2sqr(pv1, pv2, dim, &dis, 1)`
  - `krl_ipdis(pv1, pv2, dim, &dis, 1)`
- KRL 位于 `third_party/krl`，只构建 `L2distance_simd.cpp` 与 `IPdistance_simd.cpp`；CMake 使用 `-O2 -fPIC -fvisibility=hidden`，没有 SVE flags。
- `krl_L2sqr`/`krl_ipdis` 是 NEON intrinsic 实现（4 个 `float32x4_t` 累加器、`vmlaq_f32`、`vaddvq_f32`、可选预取）。
- 两者都要求 `1 <= d <= 65535`，超出会打印错误并返回错误码；SVE 内核应支持任意 `size_t dim`（或明确记录新的维度约束），不要继承该限制。

### 4.3 int8（ARM）

- `space_int8.h` 的 `inner_product_distance_int8` 和 `l2_distance_int8` 只在 `OV_SIMD_AVX` 下调用 AVX 点积，否则走 `inner_product_int8_scalar`。
- 因此 ARM 上 int8 检索是纯标量，是 base SVE `svdot_s32` 的候选；无 SVE 的机器仍应保持标量。

## 5. SVE 接入点

### 5.1 新增内核

- `space_l2.h`：新增 `l2_sqr_sve`，返回平方 L2，签名与 `l2_sqr_ref` 相同。
- `space_ip.h`：新增 `inner_product_sve`。
- `space_int8.h`：新增内部 `int32_t inner_product_int8_sve(const void*, const void*, const void*)`，由 `inner_product_distance_int8`/`l2_distance_int8` 在 `ov_sve_available()` 为真时选择；外层仍返回 `float` 量化距离。
- float 与 int8 内核的守卫都用 `#if defined(OV_SIMD_SVE)`（base SVE），int8 内核放在用 `-march=...+sve` 编译的独立单元里。只有可选的 `svqxtnb_*` 量化路径才需要 `-march=...+sve2` 独立单元与 `__ARM_FEATURE_SVE2` 守卫。

### 5.2 调整分派顺序

当前 `space_l2.h`/`space_ip.h` 构造器是 NEON 优先：

```cpp
#if defined(OV_SIMD_NEON)
    metric_func_ = l2_sqr_neon;
#elif defined(OV_SIMD_AVX512)
    ...
```

接入 SVE 后必须把 SVE 放在最前：

```cpp
#if defined(OV_SIMD_SVE)
    metric_func_ = l2_sqr_sve;
#elif defined(OV_SIMD_NEON)
    metric_func_ = l2_sqr_neon;
#elif defined(OV_SIMD_AVX512)
    ...
```

`space_int8.h` 当前在距离函数内部按 `OV_SIMD_AVX` 分支，需改成 SVE（运行时 `ov_sve_available()`）→ AVX → 标量。int8 与 float 共用 SVE 能力位，不需要额外的 SVE2 门禁。

### 5.3 构建

- `src/CMakeLists.txt` 的非 x86 分支创建 `engine_index_native`，并在 ARM 上链接 `krl`；目前没有 `-march`。
- 只添加 SVE 内核而不加编译 flags，`__ARM_FEATURE_SVE` 不会定义，对应分支不会参与编译。
- float 与 int8 距离内核使用 `+sve`（base）目标，运行时检查 `HWCAP_SVE`；只有可选的 `svqxtnb_*` 量化路径需要 `+sve2` 独立 TU，并在运行时检查 `HWCAP2_SVE2`。
- `setup.py` 通过 CMake 构建 Python 扩展，`Makefile` 的目标是 `build_ext --inplace`；构建选项必须在 `src/CMakeLists.txt` 或 CMake cache 中落地，不能只依赖临时环境变量。
- 通用 ARM wheel 与 SVE-only 部署的差异见 [构建与运行时分派](build-and-dispatch.md)。

## 6. 基准与测试入口

- 系统基准：`benchmark/vectordb_perf/run.py`
  - 数据：`--workload synthetic` 或 `--workload dir-vector`（Wiki/arXiv 均为 1024 维）。
  - 距离：`--distance ip|l2|cosine`。
  - 规模：`--profile smoke|standard|stress`，也可覆盖 `--rows`、`--queries`、`--top-k`、`--concurrency`。
  - 读写分离：先 `--mode write-only` 固定 `--run-id` 建库，再 `--mode read-only` 反复测读。
  - 报告：`summary_zh.md`、`run_summary.json`、`phase_summary.csv`、`events.jsonl`、`environment.json`。
- 功能测试：`tests/vectordb/`（如 `test_openviking_vectordb.py`、`test_recall.py`），以及 `tests/retrieve/` 的相关用例。
- 当前没有看到专门覆盖 `space_l2.h`/`space_ip.h`/`space_int8.h` 的 C++ 单元测试；需要按 [验证与基准](validation-and-benchmark.md) 增加候选驱动的对照测试（不要提交到仓库，除非仓库已有对应测试目录约定）。

## 7. 成本模型与优化判断

假设 dim=1024：

- float 每个候选读取约 4 KB 基向量（查询向量会命中 cache）；扫描 100 万候选约 4 GB 流量。距离计算是 1024 次乘加，SVE 每轮处理 `svcntw()` 个元素。
- int8 每个候选约 1 KB，带宽是 float 的 1/4，但多了量化 scale 与整数点积。
- `search_knn` 每候选还有 label 读取、堆操作和函数指针调用；当 N 很大、dim 较小时，这些开销可能超过距离计算。
- 因此先用 perf 判断瓶颈：
  - 距离函数占比高且 IPC 低 → SVE 内核有空间。
  - `cache-misses` 高、距离函数占比不高 → 优先考虑 int8、布局或索引策略，而不是继续加宽 SIMD。
  - 距离函数占比高但内存带宽已饱和 → SVE 计算提升有限，需用对照数据判断。
- 微基准的收益不能替代系统 QPS/召回结论。
