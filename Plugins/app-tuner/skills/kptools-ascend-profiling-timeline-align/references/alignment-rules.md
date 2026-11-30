# 时间轴对齐口径（T5-7）

## 1. 符号与对齐

```
O(t) = D(t) − H(t) = O0 + drift × (t − t0)
device_aligned = device − O(t)
```

- `O>0` 表示 device 时钟读数比 host 大。
- 所有时间内部整数纳秒；`*_us` 仅展示。
- `offset_us` 是 `t0_us` 时刻的偏移；应用 drift 时用 `O(t)=offset+drift_ppm×1e-6×(t−t0)`。
- `t0` 默认取首个锚点（dequeue end 或首个 step）。

## 2. host-device 锚点

主锚点：host `dequeue` 结束 → 同一 trace 内下一个 device task start。

```
gap_i = device_start_i − dequeue_end_i = O + dispatch_delay_i   (dispatch_delay ≥ 0)
O0    = quantile(gap, p1)          # 默认 0.01，避免被调度延迟抬高
drift = Theil-Sen slope over per-bin p1 gaps
residual_i = gap_i − O(t_i)
```

- 单边延迟只会让 gap 变大，低分位/下包络是 offset 的稳健估计。
- 无 dequeue：退 `ProfilerStep start → 首个 device op`，confidence ≤ low/medium。
- `Event::synchronize end − last device end` 是同步开销 + 时钟差，只作交叉校验。
- 不用平均：平均值会被长尾调度延迟抬高。
- 局限：按“dequeue 后下一个 device start”配对，假定 `O + delay ≥ 0`；若 device 时钟明显
  落后 host，需要 correlation 精确配对，本实现不覆盖，残差/置信度会提示。

## 3. drift

- 按 `max(10ms, span/12)` 分桶，每桶取 gap 低分位，再对桶点做 Theil-Sen。
- 只有 `span ≥ --min-span-us`（默认 100ms）且锚点/桶足够才 `drift_applied=true`。
- 否则 `drift_ppm=0`，并在 findings 说明“不可测”，不造 ppm。

## 4. profiler_info

`start_info`/`end_info` 示例字段：

```
syscnt_enable, freq, start_cnt, start_monotonic
collectionTimeEnd, MonotonicTimeEnd
```

- `syscnt_ns = start_cnt / (freq × 1e6) × 1e9`（freq 按 MHz 解释，与 start_monotonic 量级校验）。
- `domain_offset_us = (syscnt_ns − start_monotonic_ns)/1000`；这是 **syscnt vs monotonic**。
- trace 的 host/device ts 通常是 UNIX µs；检测到域不同（量级差 >1e9µs）时
  `trace_compatible=false`，**不应用**该偏移；在 `clock_domains` 和 findings 中说明。
- 默认 `--offset-source auto`：事件锚点优先；无事件锚点且 `trace_compatible=true` 时用
  profiler_info 值（low）；否则只报告 clock_domains。
- `--offset-source profiler_info` 可强制使用该偏移（low，并写 finding）；`event` 只用事件锚点。

## 5. 逐 rank

- 父目录下按 `profiler_info_*.json` 识别 rank；reference rank 默认 0。
- 每个 rank 先独立算 host-device offset。
- rank 对齐：按相同 `ProfilerStep#N` 的 start 求差：
  - offset = median(diff)；
  - 用 MAD 剔除 warmup/step0 等离群点；
  - 仅 ≥5 个 inlier 且 span≥100ms 才拟合 drift；
  - 报告 inlier p90 (`residual_p90_us`) 与整体 max (`residual_us`)，保留 step0 离群；
    drift 应用时给 `t0_us`。
- 单 rank → `rank_alignment=null`，不报 straggler。

## 6. Free 对齐

- Free 窗口来自 `--free-windows-json`（优先）或 trace OA/设备 busy 补集。
- host 活动 = `python_function` + `cpu_op` + `enqueue` + `dequeue` 的并集。
- `coverage_before`：原始 Free ∩ host 活动 / Free 总时长；
  `coverage_after`：Free 平移 `−O(t)` 后重算。
- 真实数据 host 活动可能连续（覆盖 100%），此时 delta=0 不代表对齐无效；以 offset/rank 对齐为准。
- free_alignment 只针对 reference rank；其他 rank 的 offset/rank 对齐单独输出。

## 7. 真实数据观察（Qwen3-30B with-stack nomal）

- 单 rank：676 个 dequeue 锚点；p1 gap ≈ **0.035µs**（最小 0.006µs），
  residual p90 ≈ **69.94µs**；span 约 100ms，drift 不可测 → 0，confidence medium。
- 多 rank：rank1 host-device offset ≈ 0.053µs，residual p90 ≈ 1.5ms（调度抖动）；
  rank1 相对 rank0 step offset ≈ **−2.83µs**，inlier p90 ≈ **77.8µs**，step0 离群；
  confidence medium。
- `profiler_info`：`domain_offset_us ≈ 32,838,140µs`（syscnt vs monotonic），
  `trace_compatible=false`（trace 是 UNIX µs）；finding 中标注，不应用。
- Free 3447 个、24.505ms；host 活动覆盖 before/after 均 100%（host 栈连续），
  对齐 shift 0.035µs。
- 无锚点时 offset=null、low；仅 profiler_info 时只输出 clock_domains。

## 8. 下游

- 下游读 `alignment.offset_us/drift_ppm` 自行对齐 device 时间；不要改写 T5-0 窗口。
- `free_windows[*].aligned_start_ns/end_ns` 是参考 rank 的平移副本，保留原字段。
