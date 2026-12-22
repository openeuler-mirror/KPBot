---
schema_version: 1
id: kunpeng-sve-whilelt-short-trip-guard
kind: strategy-card
domain: simd
topics: [sve, tail-loop, whilelt, short-trip-regression]
aliases: [SVE谓词化短循环分流守卫, whilelt_small_n_guard]
scope:
  arch: aarch64
  cpu_part: ["0xd01", "0xd03", "0xd06"]
  isa: ["sve", "sve2"]
  compiler: ["gcc>=10", "clang>=15", "bisheng>=3.0"]
  lang: ["c", "cpp", "rust"]
polarity_assertions:
  must_recommend: ["按向量宽度阈值分流短输入快路径"]
  must_forbid: ["无条件对极短输入统一走 SVE whilelt"]
evidence:
  status: verified
  verified_runs: 3
  counterexample_runs: 2
  source_sha256: "203382756478c6293d0166d11938a31676a5204628d5b35d2c79d16667028e88"
---

## When to use
- **Match**: 动态长度数组内核使用 SVE `svwhilelt_b*` 谓词化循环处理变长输入，且调用侧存在高频短切片调用。
- **Check**: 统计运行时输入长度 `n` 的分位数；若存在 `n <= 2 * VL_lanes`（如 256-bit SVE `fp32` 下 `n <= 16`）的调用流量，必须检查谓词构建与横向归约固定开销。
- **Skip / Counterexample**: 严禁无条件对极短输入统一走 SVE whilelt；实测在 Kunpeng `0xd01` 上当 `n < 8` 时，无条件 `whilelt + svaddv` 比 128-bit NEON/标量直通慢 `14% ~ 22%`。若输入长度恒定 `>= 256` 则无需额外分支守卫。

## Why it works
- **微架构不变量**: `whilelt` 每轮迭代引入标量索引比较到谓词寄存器 `Pn` 的跨管线写依赖，配合 `svaddv` 全宽归约在极短迭代下无法摊薄固定延迟；按向量宽度阈值分流短输入快路径可同时保住短尾低延迟与长块高吞吐。
- **同单位代价对比**: `n=8 (fp32)` 下无谓词 NEON 快路径约 `10~12 cycles` vs 单路 SVE `whilelt + svaddv` `> 20 cycles`。

## Before and after
```c
// Before: 无条件对极短输入统一走 SVE whilelt，短尾请求延迟退化
float sum_slice(const float* buf, size_t len) {
    return sum_sve_whilelt_loop(buf, len);
}

// After: 按向量宽度阈值分流短输入快路径与长序列 SVE 主路径
float sum_slice(const float* buf, size_t len) {
    if (__builtin_expect(len < 2 * svcntw(), 0)) {
        return sum_short_neon_or_scalar(buf, len);
    }
    return sum_unrolled_sve_whilelt(buf, len);
}
```

## How to verify
- **Tier-2 Isolation Check (`audit_arm_binary.py`)**: 函数入口存在长度比较分流（`cmp` + `b.lo`/`b.ls`），短分支不含 `whilelt`，长分支保留 SVE 向量主循环。
- **Tier-3 Transfer Check (`verify_binding.py`)**: 尺寸矩阵（`len=7, 15, 64, 4096`）AB/BA 交替测速：短尺寸消除退化（`speedup >= 1.00`），长尺寸保持正向加速。
