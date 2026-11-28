# Free 窗口定义与推导口径（T5-0）

本文件冻结 T5-0 的输出语义。T5-1~T5-16 可读取本 skill 的 JSON，但不得改写这里的定义；
读不到时必须按同一口径自行推导。

## 1. 什么是 Free 窗口

设备在某个时间区间内没有计算/通信任务在跑；step 起始的 Preparing 也属于空闲区间，但会单独标记：

```
Free 窗口 = [prev_busy_end, next_busy_start]
```

- 边界上的 busy 任务本身不计入 Free。
- 默认 device-wide：所有 stream 的 busy 并集取补集；`--stream N` 才切换到单 stream 口径。
- `--device N` 只对 `db:OVERLAP_ANALYSIS` 生效（该表带 `deviceId`）；trace Overlap 轨道与
  busy 补集来源不携带 deviceId，此时窗口 `device=null` 并写 `degraded`，不伪造设备归属。
- Preparing（step 起点到首个计算/通信任务）用 `is_preparing=true` 标记，但仍保留在 `free_windows` 中。

## 2. 窗口来源优先级

| 优先级 | 来源 | 说明 |
|---|---|---|
| 1 | `ascend_pytorch_profiler_*.db:OVERLAP_ANALYSIS` type=FREE | CANN 原始四分类区间，ns 精度，带 deviceId |
| 2 | `trace_view.json` Overlap Analysis 轨道 `name=Free` | 与 db 同源的可视化轨道 |
| 3 | 设备 busy 补集 | 计算/AI Core + 通信 + 拷贝任务并集取补集；无窗口侧车时使用 |
| 4 | 无 | 输出空窗口 + `degraded`，不静默失败 |

识别设备 busy 任务：
- `args["Task Type"]` ∈ `AI_CORE / AI_VECTOR_CORE / MIX_AIC / MIX_AIV / AI_CPU / DSA_SQE` → compute
- `SDMA_SQE / PCIE_DMA_SQE / Memcpy*` → memcpy
- `hcom*`、`Reduce_Inline`、pid 为 `Communication` 的通信任务 → communication
- `EVENT_* / NOTIFY_* / NOP / MEM_* / PROFILING_*` 等控制任务不计入 busy（它们是同步，不是计算/通信）

## 3. step 来源优先级

| 优先级 | 来源 | 说明 |
|---|---|---|
| 1 | `trace_view.json:ProfilerStep#N` | `ts/dur` 直接给出 step 区间 |
| 2 | `ascend_pytorch_profiler_*.db:STEP_TIME(startNs,endNs)` | ns → µs |
| 3 | `kernel_details.csv:Step Id + Start Time/Duration` | 每 step 取 `[min start, max start+duration]` |
| 4 | 无 | 单 scope，`step=null`，`confidence=low` |

窗口会按 step 区间裁剪；跨 step 的窗口切成多段。落在所有 step 之外的窗口保留但 `step=null`。

## 4. Preparing 的识别

- 对每个 step，取首个 `compute` 或 `communication` 任务的起点 `first_busy`。
- 结束时间 `<= first_busy` 的 Free 段标 `is_preparing=true`，同时汇总到 `data_quality.preparing`；**不从窗口列表删除**。
- 不使用 memcpy 判定 Preparing：Overlap Analysis 的 FREE 不把 memcpy 计为忙碌，memcpy 前的空闲仍是 Free。

## 5. 窗口保留策略（默认不丢）

- `--min-free-us` 默认 0：保留全部窗口，保证下游覆盖每一个 Free 区间。
- 只有显式设置 `>0` 才丢弃更短窗口，并写入 `data_quality.dropped_windows / dropped_total_us`。
- `data_quality.preparing` 只统计保留下来的窗口；被丢弃的 Preparing 段计入 `dropped_*`，不再累加到 `preparing`。
- `--merge-epsilon-us` 仅合并同一 step 内间隔不超过 eps 的 Free 段；默认 0 只合并严格重叠的区间，相接的两段仍各自独立（保证每个 Free 段可见、可单独归类）。

## 6. 交叉校验

`analysis.db:StepTraceTime` 的 `Free` 不含 Preparing，而 Overlap Analysis 的 FREE 通常覆盖
`Free + Preparing`，因此可接受区间为：

```
[sidecar.Free, sidecar.Free + sidecar.Preparing]
```

- 实测窗口总量落在区间内 → 不告警。
- 超出区间且偏差 > `--tol-pct`（默认 15%）→ `free_total_check.warn=true` 并写入 `degraded`，但不修改窗口。
- **只有 `analysis.db:StepTraceTime` 参与告警**。`step_trace_time.csv` 的 `Free` 与
  `analysis.db` 口径不同（实测同 step 可差 20%~90%，甚至大于窗口总量），仅展示偏差并写
  `free_total_check.note`，`warn` 恒为 false，避免把正确窗口误标为降级。

## 7. 输出字段

```json
{
  "skill": "kptools-ascend-profiling-free-windows",
  "schema_version": 1,
  "inputs": {"capture": "...", "trace": "...", "rank": 0, "stream": null, "device_wide": true},
  "steps": [{"id": 0, "start_us": 0, "end_us": 0, "start_ns": 0, "end_ns": 0, "source": "trace_view.json:ProfilerStep"}],
  "free_windows": [
    {
      "id": "free-0001", "step": 0,
      "start_us": 0, "end_us": 0, "duration_us": 0,
      "start_ns": 0, "end_ns": 0, "duration_ns": 0,
      "stream": null, "device": 0, "device_wide": true, "is_preparing": false,
      "prev_op": null, "next_op": null, "free_class": null, "cause": null,
      "evidence": ["ascend_pytorch_profiler_0.db:OVERLAP_ANALYSIS(FREE)"],
      "confidence": "high"
    }
  ],
  "findings": [{"severity": "info", "metric": "...", "rule": "...", "recommendation": "...", "evidence": "..."}],
  "summary": "...",
  "data_quality": {
    "sidecars": [], "degraded": [], "confidence": "high",
    "step_source": "...", "window_source": "...",
    "min_free_us": 0, "merge_epsilon_us": 0,
    "dropped_windows": 0, "dropped_total_us": 0,
    "preparing": {"windows": 0, "total_us": 0, "per_step": []},
    "free_total_check": {"source": "...", "per_step": [], "max_abs_pct": 0, "warn": false, "tol": 15}
  }
}
```

- `prev_op / next_op / free_class / cause` 由 T5-1 / T5-2 / T5-4 填写，本 skill 一律 `null`。
- 每个窗口必须带 `evidence`，指向实际使用的文件/表/事件。
- `id` 宽度随窗口数自适应（至少 4 位；超过 9999 个窗口统一 5 位），保证字典序与时间序一致。
- `free_total_check` 在仅使用 `step_trace_time.csv` 时带 `note`，`warn` 恒为 false。

## 8. 下游消费约定

- 其他 T5 skill 可用 `--free-windows-json <本 skill 输出>`（或等价参数）读取 `free_windows`。
- 读取失败或字段缺失时，必须回到原始 trace 自行推导，不得因缺少本 skill 而失败。
- 合并多个 skill 的 JSON 时按窗口 `id`/`start_us+end_us` 对齐。

## 9. 真实数据观察（vllm 样本）

- vLLM capture 的 `trace_view.json` 通常有 `ProfilerStep#N`，设备任务分 `Ascend Hardware`、
  `Communication`、`Overlap Analysis` 三类 pid。
- Overlap Analysis 的 FREE 总量与 `StepTraceTime.Free + Preparing` 基本一致；按第 6 节区间校验，
  32 份样本全部通过。
- 默认 `--min-free-us 0` 保留全部区间；Qwen3 样本约 3447 个窗口，最小 20ns，避免亚微秒窗口丢失。
