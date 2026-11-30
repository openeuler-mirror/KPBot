# prev_op 规则与推导口径（T5-1）

本文件冻结 T5-1 的 `prev_op` 语义，供下游（T5-2/T5-4/T5-13）与人工复核使用。

## 1. 什么是 prev_op

Free 窗口起点前**最后完成的 Computing 算子**：

```
prev_op = argmax_over(op.end_ns)  { op | op.end_ns <= window.start_ns,
                                          op.kind == compute,
                                          stream/step 约束满足 }
prev_gap_ns = window.start_ns - prev_op.end_ns
```

- 边界算子本身不属于 Free；窗口起点仍在执行的算子（`end > start`）不算“已完成”。
- 通信与拷贝不计入候选：只看 Computing（`AI_CORE/AI_VECTOR_CORE/MIX_AIC/MIX_AIV/AI_CPU/DSA_SQE`）。
- 注意：**窗口推导**仍沿用 T5-0 的 busy 口径（compute + communication + copy 取补集）；
  只有 **prev_op 候选**限制为 Computing，两者不要混用。
  `AI_CPU`（如 `allreduceAicpuKernel`）按 CANN 的 `OVERLAP_ANALYSIS` 归类多数落在 COMPUTE，故保留。

## 2. Computing 的判定

| 来源 | 字段 | 判定 |
|---|---|---|
| trace | `args["Task Type"]` | ∈ 上述集合 |
| kernel_details.csv | `Accelerator Core` | ∈ 上述集合 |
| task_time.csv | `kernel_type` | ∈ 上述集合 |

`hcom*`、`Communication`、`SDMA_SQE/PCIE_DMA_SQE`、`Memcpy*` 一律排除。
`AI_CPU`（如 `allreduceAicpuKernel`）按 CANN 的 Computing 口径保留。

## 3. stream 与 step 作用域

- `device_wide=true`：跨所有 stream 选 `end` 最大者；`prev_op.stream` 指出它落在哪个 stream。
- 消费 T5-0 JSON 时以窗口自带的 `stream/device_wide` 为准；`--stream/--device` 只影响本地推导窗口。
- `device_wide=false`：只在该窗口的 `stream` 内选；该 stream 无候选时 `null + no_compute_on_stream`。
- 多设备来源按窗口 `device` 加入索引键过滤；窗口 device 未知时标 `缺证`，不跨设备猜前驱。
- step 优先：先在同 step 内选；同 step 无候选时才用上一 step 的算子，`prev_relation=cross_step`。
  - Preparing 窗口（step 起点到首个 Computing 算子）通常得到上一 step 的算子或 `null`。
  - 窗口无 step / 算子无 step：`prev_relation=unknown_step`，置信度 low。

## 4. 并列裁决（确定性）

对同一窗口的候选按以下顺序取最大值：

1. `end_ns` 最大；
2. `start_ns` 最大（更短、更贴近窗口）；
3. `stream` 最小；
4. `task_id` 最小。

## 5. 数据源与富化

1. 算子主源：`trace_view.json` 的 `Ascend Hardware` 事件；trace 不可用时用 `kernel_details.csv`，
   再退 `task_time.csv`。
2. shape/op_type/Step Id：始终尝试从 `kernel_details.csv` 按 `(Stream ID, Start Time)` 精确对齐富化；
   同 key 重复行取首行并记录。
3. correlation：trace 的 `Task Id / connection_id / Model Id` 原样输出；缺失时用 db
   `TASK` 按 `(streamId, taskId, startNs)` 补 `connection_id`，仍缺则为 `null`。
4. step：优先 kernel_details 的 `Step Id`；否则按 step 区间归属（`step_source=step_range`）。

## 6. 置信度

| 条件 | 每窗口 `prev_confidence` |
|---|---|
| 同 step 命中，算子来自 trace | high |
| 跨 step 命中 / 算子来自 kernel_details / step 由区间推断 | medium |
| step 未知 | low |
| 无候选 | low（`prev_reason` 说明原因） |

报告级 `data_quality.confidence`：无窗口/无算子/0 命中 = low；task_time 主源或无 step = low；
kernel_details 主源、跨 step 过半、多数窗口无前序或窗口由 busy 补集推导 = medium；其余 high。

## 7. 真实数据观察（Qwen3-30B with-stack nomal，输入 T5-0 的 free_windows JSON）

- 3447 个窗口：3446 个命中前序 Computing 算子（同 step 3443、跨 step 3、无前序 1）。
- 跨 step 的 3 个窗口都是 Preparing 窗口，prev 是上一 step 末尾的 `Cast`，gap 143–246µs。
- 无前序的 `free-0001` 是 step0 的 Preparing 窗口，其前没有已完成的 Computing 算子。
- 同一 capture 的 trace 路径与仅 CSV（kernel_details + db STEP_TIME）路径逐窗口对比：
  3447 个窗口的 prev 名称/起止/stream **完全一致**，可互为回归。
- 对 3447 个窗口按“end 最大、start 最大、stream/task 最小”暴力枚举复核：0 处不一致。
- 20k 窗口级样本（Qwen3.8-27B）单次运行约 2.4s（trace 为 LFS 指针，走 CSV 兜底）。

## 8. 边界与下游

- 本 skill 只给“前一个算子 + gap”，不解释因果；`next_op` 与依赖边由 T5-2 填充。
- 下游合并时按 `window.id` 对齐，保留本 skill 追加的 `prev_*` 字段；不得改写 T5-0 的窗口边界。
