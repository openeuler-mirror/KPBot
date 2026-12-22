---
schema_version: 1
id: kunpeng-domain-mechanism-slug
kind: strategy-card
domain: simd-codegen
topics: [topic-a, topic-b]
aliases: [策略中文简称, english_alias]
scope:
  arch: aarch64
  cpu_part: ["0xd01", "0xd03", "0xd06"]
  isa: ["neon", "sve"]
  compiler: ["gcc>=10", "clang>=15", "bisheng>=3.0"]
  lang: ["c", "cpp", "rust"]
polarity_assertions:
  must_recommend: ["核心推荐动作短语"]
  must_forbid: ["典型误用或无条件退化做法短语"]
evidence:
  status: draft
  verified_runs: 0
  counterexample_runs: 0
  source_sha256: ""
---

## When to use
- **Match**: 触发该机制的代码结构与 Tier-1 PMU 瓶颈特征。
- **Check**: 实施前必须核实的输入规模、对齐、寄存器预算或核数门槛。
- **Skip / Counterexample**: 明确不适用场景与实测退化反例（必须包含 `must_forbid` 短语并给出退化机理）。

## Why it works
- **微架构不变量**: 鲲鹏执行端口、流水线延迟隐藏或缓存行/TLB 搬运减少的物理不变量。
- **同单位代价对比**: 优化前 vs 优化后每元素/每缓存行周期数或访存字节估算。

## Before and after
```c
// Before: 来自通用教学计算（严禁包含目标仓库私有符号或代码行）的自包含反例
// After: 应用核心推荐动作后的通用自包含正例（含安全回退分支）
```

## How to verify
- **Tier-2 Isolation Check (`audit_arm_binary.py`)**: 预期出现/消失的 AArch64 指令模式与栈 Spill 上限。
- **Tier-3 Transfer Check (`verify_binding.py`)**: 覆盖快路径与回退边界的 AB/BA 交替配对验收口径。
