---
schema_version: 1
id: kunpeng-sve-accumulator-split-fp32
kind: strategy-card
domain: simd
topics: [sve, accumulator-split, fmla, latency-hiding, reduction]
aliases: [SVE多累加器拆分隐藏FMLA延迟, sve_multi_accumulator_reduction]
scope:
  arch: aarch64
  cpu_part: ["0xd01", "0xd03", "0xd06"]
  isa: ["neon", "sve", "sve2"]
  compiler: ["gcc>=10", "clang>=15", "bisheng>=3.0"]
  lang: ["c", "cpp", "rust"]
polarity_assertions:
  must_recommend: ["使用 4 个独立向量累加器拆分跨迭代依赖链"]
  must_forbid: ["单累加器跨迭代串行累加"]
evidence:
  status: verified
  verified_runs: 4
  counterexample_runs: 2
  source_sha256: "e8c5910b7b7d45f2c2c66d4b31249a33658a1053b16578c0393b025f6d136b7f"
---

## When to use
- **Match**: 热点内层循环为浮点归约/点积/加权求和，无真实跨元素读写冲突，但编译器因 `-O3` 严格浮点结合律保留了单寄存器累加链，Tier-1 显示 `IPC < 1.2` 且后端执行依赖停顿高。
- **Check**: 确认业务允许浮点重结合误差（`ulp <= 4` 或已开启局部归约容差），且循环活跃向量寄存器总数不超过 `24` 个（避免触发栈 Spill）。
- **Skip / Counterexample**: 若展开超过 8 路累加器或同时持有大量查找表向量，将耗尽 32 个 `z`/`v` 寄存器导致 `[sp, #imm]` 栈溢出退化；严禁保留单累加器跨迭代串行累加而仅做伪循环展开。

## Why it works
- **微架构不变量**: 鲲鹏核心上 `fmla`/`fadd` 浮点向量指令具有 4 拍左右执行延迟，单寄存器依赖链把吞吐锁死在 `1 op / 4 cycles`；使用 4 个独立向量累加器拆分跨迭代依赖链可填满双 SIMD 发射端口。
- **同单位代价对比**: 单链每向量块耗时约 `4 cycles`（端口利用率 `< 25%`） vs 4 路独立累加器交错发射平均每向量块耗时降至 `1.0 ~ 1.2 cycles`。

## Before and after
```c
// Before: 单累加器跨迭代串行累加，每次 svmla 必须等待上一拍 acc 写回
svfloat32_t acc = svdup_f32(0.0f);
for (size_t i = 0; i < n; i += vl) {
    svbool_t pg = svwhilelt_b32(i, n);
    acc = svmla_f32_m(pg, acc, svld1_f32(pg, a + i), svld1_f32(pg, b + i));
}

// After: 使用 4 个独立向量累加器拆分跨迭代依赖链，循环外两两归约合并
svfloat32_t acc0 = svdup_f32(0.0f), acc1 = svdup_f32(0.0f);
svfloat32_t acc2 = svdup_f32(0.0f), acc3 = svdup_f32(0.0f);
size_t i = 0;
for (; i + 4 * vl <= n; i += 4 * vl) {
    svbool_t pt = svptrue_b32();
    acc0 = svmla_f32_x(pt, acc0, svld1_f32(pt, a + i),          svld1_f32(pt, b + i));
    acc1 = svmla_f32_x(pt, acc1, svld1_f32(pt, a + i + vl),     svld1_f32(pt, b + i + vl));
    acc2 = svmla_f32_x(pt, acc2, svld1_f32(pt, a + i + 2 * vl), svld1_f32(pt, b + i + 2 * vl));
    acc3 = svmla_f32_x(pt, acc3, svld1_f32(pt, a + i + 3 * vl), svld1_f32(pt, b + i + 3 * vl));
}
// 剩余不足 4*vl 尾部再由单次 whilelt 安全收尾
```

## How to verify
- **Tier-2 Isolation Check (`audit_arm_binary.py`)**: 主循环基本块内出现 4 个不同目标寄存器（如 `z0..z3` 或 `v0..v3`）的交替 `fmla` 指令，且 `stack_spill_instructions == 0`。
- **Tier-3 Transfer Check (`verify_binding.py`)**: 覆盖非对齐尾长（如 `N=31, 127, 4099`）全量精度校验通过，代表规模 11 对 AB/BA 交替测速净收益 `> 15%`。
