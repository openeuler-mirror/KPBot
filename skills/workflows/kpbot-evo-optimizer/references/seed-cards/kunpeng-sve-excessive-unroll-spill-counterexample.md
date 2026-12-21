---
schema_version: 1
id: kunpeng-sve-excessive-unroll-spill-counterexample
kind: counterexample-card
domain: simd
topics: [sve, accumulator-split, unroll, register-spill]
aliases: [过度展开导致AArch64向量寄存器溢出反例, sve_unroll8_spill_regression]
scope:
  arch: aarch64
  cpu_part: ["0xd01", "0xd03", "0xd06"]
  isa: ["neon", "sve", "sve2"]
  compiler: ["gcc>=10", "clang>=15", "bisheng>=3.0"]
  lang: ["c", "cpp", "rust"]
polarity_assertions:
  must_recommend: ["将并发活跃向量寄存器控制在 24 个以内"]
  must_forbid: ["盲目做 8 路以上多累加器展开"]
evidence:
  status: verified
  verified_runs: 2
  counterexample_runs: 3
  source_sha256: "8f31c6c6564551d494957e50821242d1a000409714974616a298643a40a95188"
---

## When to use
- **Match**: 在多输入数组融合内核或二维微内核（如双路权重 + 偏置 + 缩放因子）中尝试循环展开与多累加器拆分时作为负例边界核对。
- **Check**: 估算 `活跃累加器数 + 预载入数据向量数 + 常量/掩码向量数 <= 24`（AArch64 共 32 个 SIMD 寄存器 `z0..z31` / `v0..v31`）。
- **Skip / Counterexample**: 严禁在多流输入循环中盲目做 8 路以上多累加器展开；实测 8 路展开叠加 3 路系数向量时活跃寄存器超 32 个，编译器在内层循环插入 `str/ldr zN, [sp, #imm]` 栈溢出，同机 AB/BA 实测退化 `-18.6%`。

## Why it works
- **微架构不变量**: 内层循环一旦发生栈帧 Spill，每次迭代增加额外 L1D Load/Store 端口争用与 Store-to-Load Forwarding 延迟，完全抵消指令级并行收益；将并发活跃向量寄存器控制在 24 个以内可留足编译器调度余量。
- **同单位代价对比**: 4 路展开（0 Spill）完全驻留寄存器 vs 8 路展开（每轮 12 条栈读写指令）多消耗 `6~10 cycles/iter`。

## Before and after
```c
// Before: 盲目做 8 路以上多累加器展开，在多系数循环中挤爆 32 个向量寄存器触发栈 Spill
// acc0..acc7 + a0..a7 + b0..b7 + scale0..scale7 > 32 regs -> inner-loop [sp] spills!

// After: 将并发活跃向量寄存器控制在 24 个以内（采用 4 路累加器 + 系数复用）
// acc0..acc3 (4) + a0..a3 (4) + b0..b3 (4) + shared_scale (2) = 14 regs -> 0 spills
```

## How to verify
- **Tier-2 Isolation Check (`audit_arm_binary.py`)**: 核查 `stack_spill_instructions == 0`；一旦出现热循环 `[sp, #imm]` 向量存取立即退回 4 路或 2 路展开。
- **Tier-3 Transfer Check (`verify_binding.py`)**: 对比 4 路与 8 路变体的 AB/BA 配对均值与 `L1-dcache-loads` 计数器。
