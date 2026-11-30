---
name: kptools-ascend-profiling-timeline-align
description: |
  T5-7：估计 Ascend/torch_npu profiling 的 host/device 时钟 offset、drift 与残差，
  输出逐 rank 对齐结果和对齐前后的 Free 覆盖变化，供其他 T5 skill 复用统一时间轴。
  当用户问“host 和 device 时间戳差多少 / 时钟漂移多少 / 多个 rank 的时间轴怎么对齐 /
  对齐后 Free 会不会变”时使用。
  Free 窗口推导走 kptools-ascend-profiling-free-windows（T5-0）；Free 归类和因果不在本 skill。
---

# 时间轴对齐（T5-7）

## 适用范围

- 估计 host ↔ device 的 `offset_us`（D−H）、`drift_ppm`、`residual_us`。
- 逐 rank：父目录自动发现多个 capture，按 `ProfilerStep#N` 的 step id 对齐到 reference rank。
- 给出 Free 窗口在更正前后的 host 活动覆盖度；不修改 T5-0 的窗口定义。
- 不做：Free 归类（T5-4）、因果链（T5-13）、采集。

## 输入

- capture 目录、`ASCEND_PROFILER_OUTPUT`、裸 `trace_view.json`，或包含多个 rank capture 的父目录。
  `--rank N` 对所有输入形式统一过滤（含直接传入单 capture 目录/trace 文件）；找不到指定
  rank 时明确报错、退出码 3，不静默交付其他 rank 的结果。
- `trace_view.json`：host `dequeue`/`cpu_op`/`ProfilerStep`，device `Ascend Hardware`/`Communication`。
- `profiler_info_*.json`：`rank_id`、`start_info.syscnt/start_monotonic/freq`、`end_info`；
  只作时钟域元数据（syscnt/monotonic/UNIX 域不同，默认不把 syscnt 偏移应用到 trace）。
- `--free-windows-json`：T5-0 输出（可选）；读不到时按 T5-0 口径从 trace OA/设备 busy 推导。

## 依赖与权限

- Python 3 标准库；只读 capture；不访问设备；输出仅写 `--json`/`--out-html`（建议 `output/`）。

## 工作流

```bash
python3 scripts/timeline_align.py <capture|parent_dir> \
  [--free-windows-json fw.json] --json align.json --out-html align.html \
  [--rank N] [--reference-rank 0] [--offset-quantile 0.01] \
  [--min-span-us 100000] [--tol-us 50] [--offset-source auto|event|profiler_info] [--top 10]
```

## 口径（冻结）

1. **host-device 锚点**：`host dequeue end → 同一 trace 内下一个 device task start`。
   `gap = device_start − dequeue_end = O + dispatch_delay`；用低分位（默认 p1）估计 O，
   单边延迟不会把 offset 抬高。无 dequeue 时退 `step first device`：只接受起点落在当前
   step 区间内的设备任务，空 step 跳过（不借用后续 step 的任务），confidence ≤ low/medium。
2. **drift**：按时间桶对 gap 取低分位，Theil-Sen 稳健斜率；只有 `span ≥ --min-span-us`
   且锚点/桶足够才置 `drift_applied=true`；否则 drift=0 且不应用。残差给 p50/p90/max。
3. **profiler_info**：解析 syscnt-vs-monotonic 偏移与 rank/version，写入 `clock_domains`；
   默认 `--offset-source auto`：事件锚点优先；无事件锚点且 `trace_compatible=true` 时才用
   profiler_info 偏移（low）。`--offset-source profiler_info` 可强制使用该偏移（low，并给
   finding 提示 UNIX 域可能失真）；该来源算不出 `domain_offset_us` 时返回空 offset
   （`method=profiler_info_unavailable`），不回退保留事件拟合值；`event` 则只用事件锚点。
4. **rank 对齐**：按 Step Id 配对 start，offset=中位数；warmup/离群点按 MAD 剔除后仅在
   ≥5 个 inlier 且 span≥100ms 时拟合 drift；残差给 inlier p90 与整体 max。
5. **Free 对齐**：host 活动 = `python_function`+`cpu_op`（+enqueue/dequeue）并集；
   计算原始 Free 与对齐后 Free 的 host 活动覆盖度；应用 drift 时 `coverage_after` 按
   实际输出（逐窗口含 drift 修正）的对齐窗口求交，而不是只减初始 offset；
   `aligned_start_ns/end_ns` 追加到窗口，不覆盖 T5-0 字段。offset 不可用时保留原始
   窗口与原始覆盖率，`shift/after/delta` 置 null（不可用），不伪造 0 偏移。
   free_alignment 只针对 reference rank，其他 rank 只输出 offset/rank 对齐。
6. **符号**：`O = D − H`；device → host 对齐为 `device_aligned = device − O(t)`；
   `offset_us` 是 `t0_us` 时刻的值，应用 drift 时按 `O(t)` 外推。

## 输出

- JSON（7.5 子集 + 对齐字段）：`skill/schema_version/inputs/ranks/alignment/free_alignment/
  free_windows/findings/summary/data_quality`。
- `ranks[*]`：`host_device`（offset/drift/residual/anchors/span/method/confidence）、
  `rank_alignment`（相对 reference rank 的 offset/drift/residual_p90/outliers/matched_steps）。
- `alignment`：reference rank 的 applied offset/drift/residual/confidence。
- `data_quality`：`anchors/drift_measurable/clock_domains/reference_rank/degraded/confidence`。

## 降级路径（始终产出报告）

| 情况 | 行为 |
|---|---|
| 无 dequeue/device 锚点 | offset=null、low；只输出 profiler_info 时钟域，不硬套 offset；Free 对齐保留原始窗口/覆盖率，after/delta=null |
| 锚点少/span 短 | offset 可给，drift=0 且不应用，confidence low/medium |
| 单 rank | `rank_alignment=null`，不报 straggler |
| 多 rank 无公共 step | 各 rank 仍给 host-device offset，rank 对齐 null/low |
| 无 Free 窗口 | 跳过 free_alignment，不失败 |
| profiler_info 与事件锚点不一致 | 事件锚点优先，`clock_domains` 标注，说明不应用 syscnt 偏移 |
| `--offset-source profiler_info` 不可用 | 返回空 offset（`profiler_info_unavailable`），不回退事件拟合值 |
| 指定 `--rank` 不存在 | 退出码 3，明确报错（含检测到的 rank 列表） |
| trace 元素/侧车条目非对象 | 跳过坏条目并降级说明，其余照常产出报告 |
| 输入不可读 | 退出码 3；其余降级退出码 0 |

## 示例（worked example）

输入：父目录 `runs/` 下两个 rank capture（`runs/rank0`、`runs/rank1`，各含
`ASCEND_PROFILER_OUTPUT/trace_view.json` 与 `profiler_info_{0,1}.json`），rank0 的
trace 里 host `dequeue` 结束后 ~12µs 出现 device 任务、跨 2 分钟存在 ~-100ppm 漂移。

```bash
python3 scripts/timeline_align.py runs/ --reference-rank 0 \
  --free-windows-json fw.json --json align.json --out-html align.html
```

`align.json`（节选，数值为示意）：

```json
{
  "skill": "kptools-ascend-profiling-timeline-align",
  "schema_version": 1,
  "inputs": {"reference_rank": 0, "offset_quantile": 0.01, "min_span_us": 100000, "tol_us": 50},
  "ranks": [
    {"rank": 0, "capture": "runs/rank0",
     "host_device": {"offset_us": 12.3, "t0_us": 4811.0, "drift_ppm": -103.2,
                      "drift_applied": true, "anchors": 1842, "span_us": 121455.0,
                      "residual": {"p50": 3.1, "p90": 9.8, "max": 41.0},
                      "method": "dequeue_next_device", "confidence": "high"},
     "rank_alignment": null},
    {"rank": 1, "capture": "runs/rank1",
     "host_device": {"offset_us": 11.9, "drift_ppm": -102.7, "drift_applied": true,
                      "anchors": 1806, "method": "dequeue_next_device", "confidence": "high"},
     "rank_alignment": {"rank": 1, "offset_us": 358.0, "drift_ppm": 1.4,
                         "drift_applied": false, "residual_p90_us": 22.5, "outliers": 1,
                         "matched_steps": 37, "method": "step_id", "confidence": "high"}}
  ],
  "alignment": {"reference_rank": 0, "offset_us": 12.3, "t0_us": 4811.0,
                 "drift_ppm": -103.2, "drift_applied": true, "residual_us": 9.8,
                 "confidence": "high"},
  "free_alignment": {"rank": 0, "window_source": "trace_view.json:OverlapAnalysis(FREE)",
                      "shift_us": 12.3, "free_total_us": 84120.0,
                      "host_activity_coverage_before": 0.4102,
                      "host_activity_coverage_after": 0.8731, "coverage_delta": 0.4629,
                      "windows_shifted": 118, "drift_applied": true, "offset_available": true},
  "summary": "共 2 个 capture；host-device offset 12.300us（dequeue_next_device，1842 锚点，"
             "drift -103.2 ppm）；reference rank=0；Free 118 个，host 覆盖 41.02%→87.31%"
}
```

读法：对齐前只有 41% 的 Free 时间与 host 活动重叠（offset 把 device 时间整体平移了
~12µs 且随时间漂移）；按 `O(t)` 校正后覆盖升至 87%，说明原 Free 窗口确实落在 host
活动中。若两个 rank 的 step 残差 p90 超过 `--tol-us`，会在 `findings` 中给出
`rank_skew_residual` 提示保留残差。

## 限制

- dequeue→device 是**单边延迟**下包络，残差反映下发/调度抖动，不是纯时钟误差。
- 该配对假定 device 不早于 host dispatch（`O + delay ≥ 0`）；负 offset 需要 correlation
  精确配对，未覆盖，会表现为残差偏大/confidence 降低。
- 短 trace 的 drift 不可测，不输出虚假 ppm；跨 rank 的 step 边界含调度 skew，残差需保留。
- 不解析 HCCL collective 做跨 rank 精细配对（后续增强）；单 capture 无法跨 rank 对齐。
- 不修改 Free 窗口定义；下游可读 `alignment.offset_us/drift_ppm` 自行平移。

## 与其他 T5 skill 的关系

- T5-0 窗口为可选输入；T5-1/2/3/4/5/8/9 可用本 skill 的 offset 做统一时间轴，缺失时自行简化并标 low。
- 不 import 未合入 skill；共享窗口推导复制并注明来源。

## 开发校验

```bash
python3 -m unittest tests.test_timeline_align -v
```
