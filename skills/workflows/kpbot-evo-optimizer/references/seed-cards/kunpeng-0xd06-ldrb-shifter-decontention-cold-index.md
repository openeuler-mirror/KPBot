---
schema_version: 1
id: kunpeng-0xd06-ldrb-shifter-decontention-cold-index
kind: strategy-card
domain: simd
topics: [aarch64-asm, barrel-shifter-contention, ldrb-vs-ubfx, cold-index-recovery]
aliases: [鲲鹏0xd06直接字节加载消除桶形移位争用与冷分支索引恢复, ldrb_decontention_cold_idx]
scope:
  arch: aarch64
  cpu_part: ["0xd06", "0xd03", "0xd01"]
  isa: ["neon", "sve", "sve2"]
  compiler: ["gcc>=10", "clang>=15", "bisheng>=3.0"]
  lang: ["c", "cpp"]
polarity_assertions:
  must_recommend: ["用立即数偏移 ldrb 直接加载字节替代 64 位宽载入加 ubfx 解包", "将每步自增游标下沉至命中冷出口一次性补偿"]
  must_forbid: ["在含移位递推的热循环内叠加 SVE ld1d Gather 或成倍增加移位寄存器指令"]
evidence:
  status: verified
  verified_runs: 2
  counterexample_runs: 5
  source_sha256: "7158b469ff453f00f3a65eb17c63a45247530dd93280f38ba63618a3448666ba"
---

## When to use
- **Match**: AArch64 字节流查表递推循环（每字节查 1~2 张 L1D 常驻表并执行 `eor/add ..., ror/lsl #imm` 移位递推与早退比较），Tier-1 PMU 显示高 IPC（`> 5.0`）、L1D 未命中极低（`MPKI < 0.1`），但每字节动态指令数偏高（`>= 10 insns/byte`）。
- **Check**: 统计单轮循环内桶形移位器指令密度（`ubfx` + 带移位操作数的 `eor/add ..., ror/lsl #imm`）与串行游标自增数；确认查表工作集常驻 L1D 且早退命中为低频路径。
- **Skip / Counterexample**: 严禁在含移位递推的热循环内叠加 SVE ld1d Gather 或成倍增加移位寄存器指令——Kunpeng `0xd06` 真机 11 对 AB/BA 实测表明：① SVE2 `ld1d` 64 位索引 Gather 因微操作拆解与跨管线搬移退化 `-68.6%`；② 用代数树把移位 `eor ..., ror` 翻倍并串联 `ccmp`/NEON 搬移会导致 `r0024` 后端停顿暴涨 `4.35x`、退化 `-32.6% ~ -35.3%`；③ 保留 `ubfx` 仅做跨分支预取退化 `-13.2%`。注意 `.req` 寄存器别名勿使用 `p0..p15`（与 SVE 谓词寄存器冲突）。

## Why it works
- **微架构不变量**: Kunpeng `0xd06` 超标量核的移位 ALU 端口数量少于通用 ALU 与多端口 LSU；原式 `ldr x + 16*ubfx` 让 16 条 `ubfx` 与 8 条 `eor ..., ror` 挤占同一组桶形移位器端口。用立即数偏移 ldrb 直接加载字节替代 64 位宽载入加 ubfx 解包，可将移位端口指令砍掉 `2/3` 并卸载至空闲 LSU 端口；同时将每步自增游标下沉至命中冷出口一次性补偿，可彻底消除热路径每字节的串行 `add` 与 `sxtw` 寻址拆裂。
- **同单位代价对比**: 每 8 字节移位端口操作从 `24` 条（`16 ubfx + 8 ror`）降至 `8` 条，总动态指令下降 `~11.2%`，`r0024` 后端停顿下降 `~22.1%`，Teacher 与 Clean Student 真机 11 对 AB/BA 稳定提速 `+6.0% ~ +6.2%`。

## Before and after
```armasm
// Before: 64-bit load + ubfx barrel-shifter unpack + per-byte cursor increment & sxtw addressing
// ldr x9, [x4, w8, sxtw]
// ubfx x13, x9, #8, #8       // contends with shifted-register ror on shifter ALU pipes!
// ldr x13, [x2, x13, lsl #3]
// eor x6, x13, x6, ror #63
// and x14, x6, x7; cmp x14, x12; b.eq .Lexit
// add w8, w8, #1             // redundant per-byte serial cursor update on hot non-hit path

// After: 8x/16x unrolled imm-disp ldrb (zero ubfx, zero sxtw) + cold-exit cursor compensation
// Base pointers ptr_a = base_a + cursor, ptr_b = base_b + cursor; alternate (x13,x14) and (x15,x16):
// ldrb w13, [ptr_a, #0]; ldrb w14, [ptr_b, #0]
// ldr  x13, [tbl_a, x13, lsl #3]; ldr x14, [tbl_b, x14, lsl #3]
// eor  x13, x13, x14; eor state, x13, state, ror #63
// and  x14, state, mask; cmp x14, target; b.eq .Lhit_0
// ... repeat for #1..#15 (only advance cursor += 16 & pointers += 16 once at loop bottom; .Lhit_k adds #k on cold exit)
```

## How to verify
- **Tier-2 Isolation Check (`audit_arm_binary.py`)**: 反汇编确认热循环中 `ubfx` 完全消失（`must_absent_patterns: ["ubfx"]`），`stack_spill_instructions <= 2`，无内层 `[sp, #imm]` 栈溢出。
- **Tier-3 Transfer Check (`verify_binding.py`)**: 全量边界与随机掩码正确性测试通过，独占物理核 11 对 AB/BA 正反序配对均呈正向提速且净收益 `> 4%`。
