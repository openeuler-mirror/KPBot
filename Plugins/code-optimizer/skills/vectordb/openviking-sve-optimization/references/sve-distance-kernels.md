# SVE 距离内核写法

本文件给出与 OpenViking 现有 `MetricFunc<float>` 签名兼容的 SVE 内核模板。float L2/IP 与 int8 点积（`svdot_s32`）都使用 SVE base，放在 `-march=armv8.2-a+sve` 的独立编译单元并做 `HWCAP_SVE` 运行时门禁（见 §4、§5.2）。只有可选的量化路径使用 `svqxtnb_s16/s32` 等 SVE2 intrinsic 时，才需要额外的 `-march=armv8.2-a+sve2` 编译单元与 `HWCAP2_SVE2` 门禁。

## 1. 通用规则

| 规则 | 说明 |
| --- | --- |
| 长度无关 | 用 `svcntw()`/`svcntb()` 作为步长，禁止写死 4/8/16 lane |
| 谓词尾部 | 用 `svwhilelt_b32_u64(i, dim)` / `svwhilelt_b8_u64(i, dim)`；`dim` 是 `size_t`，使用 `_u64` 变体 |
| 完整块 | 用 `svptrue_b32()` / `svptrue_b8()`，避免每轮构造谓词 |
| 最终归约 | 用全真谓词 `svptrue_b32()`；不能用尾部谓词，否则漏掉前面的 lane |
| 非活跃 lane | `svld1` 会把非活跃 lane 清零；加乘中无效元素为 0，配合 `_m` 保留累加值 |
| 类型限制 | SVE 类型只能做局部变量，禁止 `sizeof(svfloat32_t)`、全局变量和结构体成员 |
| 头文件 | `<arm_sve.h>` 只在 SVE 编译单元中包含；编译单元由 `-march=...+sve`/`...+sve2` 决定 `__ARM_FEATURE_SVE`/`__ARM_FEATURE_SVE2` |
| 指令事实 | intrinsic 的 ISA 级别先用 `arm-instructions-query` 查询并记录输出。`svdot_s32` 在 `--family sve` 下返回 found，`"family": ["sve"]`、`feature_macros` 含 `__ARM_FEATURE_SVE`，属于 SVE base；`svqxtnb_s16/s32` 属于 SVE2（`__ARM_FEATURE_SVE2`） |

## 2. float L2

```cpp
#if defined(OV_SIMD_SVE)
#include <arm_sve.h>

static float l2_sqr_sve(const void* v1, const void* v2, const void* params) {
  const float* pv1 = static_cast<const float*>(v1);
  const float* pv2 = static_cast<const float*>(v2);
  const size_t dim = *static_cast<const size_t*>(params);

  const svbool_t ptrue = svptrue_b32();
  const size_t vl = svcntw();
  svfloat32_t acc0 = svdup_f32(0.0f);
  svfloat32_t acc1 = svdup_f32(0.0f);
  size_t i = 0;

  for (; i + 2 * vl <= dim; i += 2 * vl) {
    const svfloat32_t a0 = svld1_f32(ptrue, pv1 + i);
    const svfloat32_t b0 = svld1_f32(ptrue, pv2 + i);
    const svfloat32_t d0 = svsub_f32_x(ptrue, a0, b0);
    acc0 = svmla_f32_m(ptrue, acc0, d0, d0);

    const svfloat32_t a1 = svld1_f32(ptrue, pv1 + i + vl);
    const svfloat32_t b1 = svld1_f32(ptrue, pv2 + i + vl);
    const svfloat32_t d1 = svsub_f32_x(ptrue, a1, b1);
    acc1 = svmla_f32_m(ptrue, acc1, d1, d1);
  }

  for (; i < dim; i += vl) {
    const svbool_t pg = svwhilelt_b32_u64(i, dim);
    const svfloat32_t a = svld1_f32(pg, pv1 + i);
    const svfloat32_t b = svld1_f32(pg, pv2 + i);
    const svfloat32_t d = svsub_f32_x(pg, a, b);
    acc0 = svmla_f32_m(pg, acc0, d, d);
  }

  acc0 = svadd_f32_x(ptrue, acc0, acc1);
  return svaddv_f32(ptrue, acc0);
}
#endif
```

要点：

- 主循环处理两个完整向量（`2 * vl`），尾部循环用谓词处理剩余 `vl` 的整数倍；`dim < vl` 时主循环跳过，尾部循环仍能工作。
- 尾部 `svld1` 对非活跃 lane 清零，`a - b` 在这两个 lane 上是 `0 - 0 = 0`；`svmla_f32_m` 又只为活跃 lane 更新 `acc0`。不要改成 `svsub_f32_z` 之外的未谓词运算来试图“省指令”。
- 两个累加器用于打断 `FMLA` 依赖链。VL 较窄（如 128 位）或维度很大时，可试 4 个累加器；VL 较宽时 2 个通常足够。展开因子必须由实测决定，不能只凭代码长度。
- 若数值契约要求避免 FMA，可把 `svmla_f32_m` 改成 `svmul_f32_x` + `svadd_f32_x`，但归约顺序仍与标量不同，不能因此声称 bit-exact。

## 3. float inner product

```cpp
#if defined(OV_SIMD_SVE)
#include <arm_sve.h>

static float inner_product_sve(const void* v1, const void* v2,
                               const void* params) {
  const float* pv1 = static_cast<const float*>(v1);
  const float* pv2 = static_cast<const float*>(v2);
  const size_t dim = *static_cast<const size_t*>(params);

  const svbool_t ptrue = svptrue_b32();
  const size_t vl = svcntw();
  svfloat32_t acc0 = svdup_f32(0.0f);
  svfloat32_t acc1 = svdup_f32(0.0f);
  size_t i = 0;

  for (; i + 2 * vl <= dim; i += 2 * vl) {
    const svfloat32_t a0 = svld1_f32(ptrue, pv1 + i);
    const svfloat32_t b0 = svld1_f32(ptrue, pv2 + i);
    acc0 = svmla_f32_m(ptrue, acc0, a0, b0);

    const svfloat32_t a1 = svld1_f32(ptrue, pv1 + i + vl);
    const svfloat32_t b1 = svld1_f32(ptrue, pv2 + i + vl);
    acc1 = svmla_f32_m(ptrue, acc1, a1, b1);
  }

  for (; i < dim; i += vl) {
    const svbool_t pg = svwhilelt_b32_u64(i, dim);
    const svfloat32_t a = svld1_f32(pg, pv1 + i);
    const svfloat32_t b = svld1_f32(pg, pv2 + i);
    acc0 = svmla_f32_m(pg, acc0, a, b);
  }

  acc0 = svadd_f32_x(ptrue, acc0, acc1);
  return svaddv_f32(ptrue, acc0);
}
#endif
```

IP 没有平方，因此不需要 `svsub`；尾部无效 lane 的乘积为 0，`_m` 保留累加值。

## 4. int8 点积（base SVE；量化距离的内层）

`svdot_s32` 属于 SVE base，可在 `-march=armv8.2-a+sve` 的编译单元中使用，并由运行时 `HWCAP_SVE` 门禁选择。本模板可以放在 `space_sve.cpp` 中，用 `-march=armv8.2-a+sve` 编译；如果实现选择把它与 float 内核分文件，则同样使用 `+sve` 目标。下面的 `static` 写法对应方案 A（头文件内联）；方案 B 中把函数体移入独立 TU，去掉 `static` 并导出 `ov_inner_product_int8_dot_sve`。

```cpp
// space_sve.cpp —— 此文件用 -march=armv8.2-a+sve 编译
#if defined(__ARM_FEATURE_SVE)
#include <arm_sve.h>

static int32_t inner_product_int8_sve(const void* v1, const void* v2,
                                      const void* params) {
  const int8_t* pv1 = static_cast<const int8_t*>(v1);
  const int8_t* pv2 = static_cast<const int8_t*>(v2);
  const size_t dim = *static_cast<const size_t*>(params);

  const svbool_t ptrue8 = svptrue_b8();
  const svbool_t ptrue32 = svptrue_b32();
  const size_t vl = svcntb();
  svint32_t acc = svdup_s32(0);
  size_t i = 0;

  for (; i + vl <= dim; i += vl) {
    const svint8_t a = svld1_s8(ptrue8, pv1 + i);
    const svint8_t b = svld1_s8(ptrue8, pv2 + i);
    acc = svdot_s32(acc, a, b);
  }

  for (; i < dim; i += vl) {
    const svbool_t pg = svwhilelt_b8_u64(i, dim);
    const svint8_t a = svld1_s8(pg, pv1 + i);
    const svint8_t b = svld1_s8(pg, pv2 + i);
    acc = svdot_s32(acc, a, b);
  }

  const int64_t total = svaddv_s32(ptrue32, acc);
  // OpenViking int8 点积满足 |total| <= 127 * 127 * dim；dim <= 131071 时仍在 int32 范围内。
  return static_cast<int32_t>(total);
}
#endif
```

要点：

- 前置证据：`cd <pipeline_root>/skills/arm-instructions-query && python3 scripts/arm_query.py intrinsic --name svdot_s32 --family sve --json` 返回 found，`"family": ["sve"]`、`"feature_macros"` 含 `__ARM_FEATURE_SVE`（记录 `matches[0]` 的 `prototype` 与 `mapped_instructions`）。`--family sve2` 会返回 `not_found`；`svqxtnb_s16/s32` 才是 SVE2，用 `--family sve2` 查询。查询结果与本文不一致时，以查询结果为准。
- `svdot_s32` 是无谓词 intrinsic，每 4 个 byte 乘积累加到一个 32 位 lane；SVE 向量长度是 128 位的整数倍，lane 分组总是完整。
- 尾部 `svld1_s8` 把无效 byte 清零，`svdot_s32` 对这些 byte 的贡献为 0，因此不需要额外掩码。
- `svaddv_s32` 的 ACLE 原型是 `int64_t svaddv_s32(svbool_t, svint32_t)`（`SADDV`，加宽归约）。先以 `int64_t` 接收，再在窄化前确认范围：OpenViking 的 int8 输入范围为 `[-127,127]`，dim=1024 时上界约 `1.65e7`，安全；dim 上限约 13 万（`127 * 127 * 131071 < 2^31`）。若允许更大维度，需要单独证明或把内核返回类型改为 `int64_t`。
- 如果点积链成为延迟瓶颈，可用两个 `svint32_t` 累加器（各自 `svdot_s32`），最后 `svadd_s32_x(ptrue32, acc0, acc1)` 再归约；是否收益由微基准决定。
- `svaddv_s32` 与 `svaddv_f32` 的归约顺序不同；整数和是精确的，这一点与 float 不同。
- 若目标机器没有 SVE（只有 NEON），int8 保持标量（或既有 NEON）路径，不要为了“统一实现”把 int8 内核降级成语义/精度不同的写法；也不要假设 NEON 一定有 `vdotq_s32`（那同样属于 dot-product 扩展，需要独立探测）。

## 5. 分派接入

### 5.1 float L2 / IP

```cpp
#if defined(OV_SIMD_SVE)
    metric_func_ = l2_sqr_sve;
#elif defined(OV_SIMD_NEON)
    metric_func_ = l2_sqr_neon;
#elif defined(OV_SIMD_AVX512)
    metric_func_ = l2_sqr_avx512;
#elif defined(OV_SIMD_AVX)
    metric_func_ = l2_sqr_avx;
#elif defined(OV_SIMD_SSE)
    metric_func_ = l2_sqr_sse;
#else
    metric_func_ = l2_sqr_ref;
#endif
```

`inner_product_sve` 的接入位置相同。

### 5.2 int8（base SVE）

在 `inner_product_distance_int8` 与 `l2_distance_int8` 的公共点积选择处：

```cpp
  int32_t ip;
#if defined(OV_SIMD_SVE)
  // 仅方案 A：当前编译单元本身就是 +sve 目标，部署前提为整机支持 SVE
  ip = inner_product_int8_sve(v1, v2, params);
#elif defined(OV_HAVE_SVE_RUNTIME)
  // 通用二进制：HWCAP_SVE 为真才进 SVE 内核，否则标量回退
  static const bool has_sve = ov_sve_available();
  ip = has_sve ? ov_inner_product_int8_dot_sve(v1, v2, params)
               : inner_product_int8_scalar(v1, v2, params);
#elif defined(OV_SIMD_AVX)
  if (dim >= 32) {
    ip = inner_product_int8_avx(v1, v2, params);
  } else {
    ip = inner_product_int8_scalar(v1, v2, params);
  }
#else
  ip = inner_product_int8_scalar(v1, v2, params);
#endif
```

- `OV_HAVE_SVE_RUNTIME` 只表示“这份二进制可选地包含 SVE 内核”，不是运行时能力；每次选择都要过 `ov_sve_available()`。
- int8 点积用 `OV_SIMD_SVE`/`__ARM_FEATURE_SVE` 与 float 内核同一能力位是正确的；不要额外要求 SVE2。只有 `svqxtnb_*` 等 SVE2-only intrinsic 才需要独立 `+sve2` TU 与 `ov_sve2_available()`。
- 小维度是否回退标量由微基准决定；如果加阈值，阈值必须实测，不要凭经验写死。无论是否加阈值，正确性矩阵都要覆盖阈值两侧、尾部长度和“无 SVE”回退。

## 6. 可选：int8 量化（低优先级）

`quantize_vector_int8` 在写入与查询编码时调用，不是逐候选距离内核；只有 perf 证明它是热点时才处理。若实现 SVE 版本：

- `max_abs` 可用 `svabs_f32_x` + `svmaxv_f32` 归约，但标量实现是 `if (abs_val > max_abs)`，NaN 不会更新最大值；SVE `FMAXV` 的 NaN 语义需要单独验证。NaN/Inf 输入不在当前契约内时，应在测试中固定行为或保持标量。
- `std::round` 是“四舍五入、远离零”，对应 SVE `svrinta_f32_x`（FRINTA）；随后 `svcvt_s32_f32_x`（FCVTZS）做截断转换。必须先 clamp 到 `[-127, 127]`，再转换。
- SVE base 没有 `svqxtnb_s16/s32`（这是 SVE2）；若只用 base，可在 clamp 后用 `svst1b_s32`（ST1B 截断存储）写回 int8，或保留标量收尾。使用 `svqxtnb_*` 时必须把编译目标提升到对应 `-march`（`+sve2`），在独立编译单元中实现，并由 `HWCAP2_SVE2` 门禁。
- 量化后的 `norm_sq` 是原始 float 向量的平方和，可用 SVE 归约计算；它不参与点积，但必须与标量结果在容差内一致。

## 7. 反模式

| 反模式 | 后果 |
| --- | --- |
| `for (i = 0; i < dim; i += 4)` 或 `+= 8` | 在 VL 不是 128 位时漏算或越界 |
| 用 `svptrue_b32()` 读尾部 | 越过向量末尾，可能 SIGSEGV 或读到相邻数据 |
| 用尾部谓词做 `svaddv` | 只归约最后一轮的活跃 lane，丢结果 |
| 在 `dim < vl` 时直接 `svld1(ptrue)` | 越界读取 |
| `sizeof(svfloat32_t)` 或把 SVE 类型放进结构体 | 无固定大小，编译失败或未定义行为 |
| 未 `#include <arm_sve.h>` 就使用 `sv*` | 编译失败；头文件必须位于 SVE 守卫内 |
| 只改 intrinsic 不改 `-march` | `__ARM_FEATURE_SVE` 未定义，分支不参与编译 |
| 在通用二进制中全局加 `-march=...+sve` | 非 SVE 机器执行到自动向量化代码时 SIGILL |
| 把 `svdot_s32` 当作 SVE2-only，要求 `+sve2`/`__ARM_FEATURE_SVE2` | base SVE 机器上 int8 内核无法编译或启用，白白错失 `SDOT` 优化 |
| 在 base SVE TU 中使用 `svqxtnb_*` 等 SVE2-only intrinsic | 编译失败；若绕过守卫则可能在无 SVE2 的机器上执行非法指令 |
| 把 `__ARM_FEATURE_SVE2` 当成 `svdot_s32` 的必需守卫 | int8 内核被错误排除在 base SVE 构建之外 |
| 用 `svdot_s32` 后忘记 `dim` 尾部 byte 清零 | 读到越界 byte 会改变点积（必须用谓词 load） |
| 把 SVE 指令出现当作收益 | 可能未执行、被内联到非热点路径，或内存受限 |
