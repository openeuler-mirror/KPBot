---
name: libco-schedule-tier-optimization
description: >
  用于 libco 共享栈拷贝的指令调度与块大小档位调优。当块循环受 load 延迟/依赖链限制，
  或需要按目标尺寸分布选择 1KB 阈值附近的块大小时使用。
  其他栈式协程应用仅在具备共享栈拷贝特征时作为次级参考。
  触发词：libco、栈拷贝、NEON 调度、块大小、tier。
  不适用：非栈式协程、没有 PMU/反汇编证据的纸面调度、只测单一尺寸就调参。
---

# libco 调度与档位调优

本 skill 服务 libco 及其衍生库；其他应用只在具备共享栈拷贝特征时参考。

## 1. 适用对象

- 默认目标：libco 共享栈拷贝的 NEON 块循环与块大小选择。
- 次级目标：其他 AArch64 大块拷贝，但需要按目标微架构和尺寸分布重测。
- 上游 Tencent/libco 没有本方法集的拷贝内核；以下内容适用于带 AArch64 拷贝实现的派生版。

## 2. libco 文件与结构

| 文件/结构 | 作用 |
|---|---|
| `lib/memcpy_def.h` | 块宏、余数与 ld/st 选择 |
| `lib/memcpy_neon_impl.h` | NEON 块内核与寄存器分组 |
| `lib/co_memcpy.c` | save/swap 入口与块大小分发 |

完整基线、派生差异和文件地图见
[references/libco-baseline-and-method-map.md](references/libco-baseline-and-method-map.md)。

## 3. 使用流程

1. 先确认块内核正确，再用 PMU/反汇编判断 load 延迟、依赖链或寄存器压力。
2. 调整 load-store 交错、间距和寄存器分组；不同微架构结论不同。
3. 统计目标尺寸分布，扫描 1KB 阈值及临界尺寸，再决定是否保留两档。
4. 用 cycles/instructions/cache miss 与 ns/switch 验收；无差异就不采纳。

## 4. 子 skill

| 子 skill | 何时用 | 核心动作 |
|---|---|---|
| `libco-stack-copy-instruction-schedule` | libco NEON 块循环受 load 延迟/依赖链限制 | 指令调度与寄存器复用检查 |
| `libco-stack-copy-tier-tuning` | libco 栈拷贝的块大小/tier 选择 | 按尺寸分布扫描阈值 |

## 5. 验证与门禁

- 调度改动必须有 PMU/反汇编证据，收益在噪声内不作默认。
- tier 选择必须有目标尺寸分布和临界 ±1 数据；不能只测一个尺寸。
- 所有性能结论以目标机复测为准，不固化参考实现数字。

## 共享参考

- [references/libco-baseline-and-method-map.md](references/libco-baseline-and-method-map.md)
- [references/other-applicability.md](references/other-applicability.md)
