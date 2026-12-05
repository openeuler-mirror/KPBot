---
name: libco-stack-copy-instruction-schedule
description: >
  用于 libco NEON 块拷贝受 load 延迟/依赖链限制；提供指令调度与寄存器复用检查。
  适用于 libco 共享栈、块循环受 load 延迟影响、展开后未达预期的 NEON 拷贝。
  触发词：libco 栈拷贝、NEON 调度、load 延迟、寄存器压力、块循环。
  不适用：没有 PMU/反汇编证据的纸面调度、小尺寸余数路径。
---

# 指令调度与寄存器复用

## 适用条件

- 块内核已经正确，但 `perf` 显示 load 延迟/依赖链/寄存器溢出限制。
- 反汇编中出现 load 后立即使用、长串连续 load、或寄存器 spill。
- 展开深度增加后需要判断是否受 I-cache/寄存器压力限制。

不适用：
- 没有 `objdump`/PMU 证据；调度是微架构相关的，不能凭感觉。
- 小尺寸余数路径（见 remainder）。

## 方法

### 1. load-store 交错

不要连续发一长串 load 再统一 store；按寄存器组交错：

```asm
ldp q0, q1, [src]
ldp q2, q3, [src, #32]
stp q0, q1, [dst]
ldp q4, q5, [src, #64]
stp q2, q3, [dst, #32]
...
```

### 2. load 与使用间距

有效做法：块循环中把 load 与对应 store 的间距增加到
**≥3 条指令**，以隐藏 Cortex-A72/A76 一类核的 load 延迟。间距不是越大越好；
寄存器压力会上升。

### 3. 寄存器分组复用

- 128B 块：q0-q7。
- 384B：q0-q7 + q16-q31（或 q16-q23）分组复用；两档版只用 128B/384B。
- 不使用 q8-q15（callee-saved SIMD）。

### 4. 控制展开与代码尺寸

展开减少循环次数，但会增加 I-cache 压力和寄存器分配难度。先用
`objdump` 看 spill/寄存器使用，再决定是否加深。

## 验证

- 同一尺寸、同一绑核，对比调度前后；5 轮 ABBA。
- `perf stat` 看 cycles、instructions、L1 miss、branch-miss；`perf record` 看内核。
- `objdump` 检查 load/store 间距与寄存器 spill。
- 若目标负载/微架构不同，可能有效；必须用目标机 PMU 证据决定。

## 反例

- 不要在没有反汇编/PMU 证据时大改调度。
- 不要为了“看起来更并行”使用全部 q0-q31，导致 spill。
- 不要把调度收益与块大小/余数收益混在一起报。
- 不要在 NEON 内联汇编里使用 q8-q15 而不保存。

## 迁移到其他应用

- 只有 PMU/反汇编显示 load 延迟或依赖链是瓶颈时才做；不同微架构收益不同。
- 把 load-store 间距和寄存器分组映射到目标内核；不要复制固定间距，按目标核重测。
- 用 cycles/instructions/L1 miss 验证；测量无差异时不要作为默认步骤。

## 证据

- 指令调度只在 PMU/反汇编显示 load 延迟时采用；参考实现作为可选微架构调优。
- 本 skill 固化方法与门禁，不固化性能数字；目标应用需按自身负载复测。
- 共享参考：包级 `../libco-schedule-tier-optimization/references/libco-baseline-and-method-map.md`、`../libco-schedule-tier-optimization/references/other-applicability.md`。
