---
name: kptools-ascend-profiling-aicpu-bottleneck
description: |
  T5-11：在 Free 窗口与 step 内定位 Ascend/torch_npu profiling 的 AICPU 瓶颈——
  AICPU 任务数量/执行/排队、为什么走 AICPU（communication/dynamic shape/small shape/
  unsupported）、与 AI Core 的对照，以及 AICPU 落在 Free 窗口内的部分。
  当用户问“AICPU 为什么这么多 / AICPU 有没有 fallback / AICPU 排队多久 /
  AICPU 和 AI Core 差多少 / Free 里是不是在跑 AICPU”时使用。
  Free 窗口走 kptools-ascend-profiling-free-windows（T5-0）；Free 归类走
  kptools-ascend-profiling-compare-free（T5-4）；通信瓶颈走 T5-8；
  host 函数行为走 T5-3/T5-5；H2D/D2H 走 T5-9。
---

# AICPU 瓶颈（T5-11）

## 适用范围

- 每个 Free 窗口 + step + 全局：AICPU 任务数量、execution、busy、stream gap、
  communication wait/sync/transit、fallback 原因、Top-N。
- AICPU 与 Free 窗口的重叠：`free_windows[*].aicpu_bottleneck` 标注
  “窗口内仍有 AICPU 活动”，不修改 Free 窗口本身。
- AICPU 与 AI Core 的对照：同 step、同归一化 op family 的 count/busy/duration ratio；
  无同族 AI Core 时标记 `aicpu_only`。
- 不做：Free 归类（T5-4）、HCCL 通信瓶颈的完整分析（T5-8）、host 调用栈（T5-3/T5-5）、
  两份 trace 对比。

## 输入

- capture / `ASCEND_PROFILER_OUTPUT` / 裸 `trace_view.json`。
- AICPU 主源：trace `Task Type=AI_CPU`（Task Id、Physic Stream Id、connection_id）。
- `kernel_details.csv`：补充 Step Id、OP State、Accelerator Core、Input Shapes、Input Data Types；
  也用于 trace 无 AI_CPU 时回退。
- `communication.json`：可选，按 step + 通信族配对 `Wait Time`/`Synchronization Time`/
  `Transit Time`/size/bandwidth；配对键两侧统一归一化（剥 `hcom_` 前缀、忽略大小写后取
  op family）；分组数量不一致时保持 ambiguous，不硬配。
- `--free-windows-json`：T5-0 输出（可选）；读不到或与 capture 不匹配时按 T5-0/T5-9
  口径从 trace Overlap Analysis 或设备 busy 补集推导。
- AI Core 对照：`kernel_details.csv` 的 AI_CORE/AI_VECTOR_CORE/MIX_AIC/MIX_AIV；
  无 CSV 时用 trace 同 Task Type。

## 依赖与权限

- Python 3 标准库；只读 capture；不访问设备；输出仅写 `--json`/`--out-html`（建议 `output/`）。

## 工作流

```bash
python3 scripts/aicpu_bottleneck.py <capture> \
  [--free-windows-json fw.json] \
  --json aicpu.json --out-html aicpu.html \
  [--rank N] [--small-shape-elements 1024] [--top 10]
```

## 口径（冻结）

1. **AICPU 识别**：trace `Task Type=AI_CPU`；无 trace 时用 `kernel_details.csv` 的
   `Accelerator Core=AI_CPU`。两者不重复计数。
2. **queue / execution**：
   - `execution_us = AICPU duration`。
   - `stream_gap_us = start − 同 Physic Stream 上一个设备任务 end`。
   - 通信 AICPU 若 `communication.json` 同 step、同族条目数量一致，按 start 排序一一配对，
     `queue_wait_us = Wait Time`；否则退 `stream_gap_us`，记录 `queue_source`。
   - 分组数量不一致（如 1 个 AICPU allgather vs 2 条通信记录）不硬配，标 `ambiguous`；
     配对率分母只含与 AICPU 通信任务同 (step, family) 的候选通信条目
     （`candidate_entries`），无关条目不计入。
3. **fallback 原因**（通信优先）：
   - `communication_aicpu`：allreduce/allgather/reducescatter/broadcast/alltoall/hcom/hccl/c10d；
     `fallback=false`，通信不按 AI Core fallback 计。
   - `dynamic_shape`：非通信且 `OP State=dynamic`。
   - `small_shape`：非通信、同 step 有同族 AI Core、shape 元素数 <
     `--small-shape-elements`（默认 1024）。
   - `unsupported`：非通信、AI Core 对照数据可用、且无同 step 同族 AI Core。
   - `unknown`：证据不足（含 AI Core 对照整体缺失）；不把“没 shape”或“无对照数据”猜成 small/unsupported。
4. **Free 重叠**：`overlap_us` 为 AICPU busy 与窗口交集的并集（不是逐任务相加）；
   `overlap_pct = overlap_us / window duration`；`aicpu_in_free` 只做标注，
   不改写窗口、不把 AICPU 当普通 Free 或 AI Core。
5. **AI Core 对照**：op family 归一化（去 aclnn/aicpu/aicore/kernel 等后端 token），
   按同 step 建索引；输出 count、busy、duration ratio——ratio 只在两侧都有对照的 step 上
   取 median（`ratio_basis=median:pairs_in_steps_with_both_sides`），无同族则 `aicpu_only=true`。
   AICPU busy 永不加到 AI Core。
6. **shape/dtype**：优先 `Input Shapes`/`Input Data Types`；`N/A`/空 → null；
   输出 `shape_known_pct`/`dtype_known_pct`，不用缺失值推断 fallback。
7. **通信类与计算类分开**：`by_reason` 同时给通信和 fallback；通信 AICPU 的
   wait/sync 只作 queue 上下文，不并入 AI Core 计算时间。

## 输出

- JSON（7.5 子集）：`skill/schema_version/inputs/steps/free_windows/aicpu_summary/
  aicpu_windows/ai_core_comparison/findings/summary/data_quality`。
- 每窗口 `aicpu_bottleneck`：`overlap_us/overlap_pct/task_count/aicpu_in_free/
  top_ops/top_reasons`。
- `aicpu_summary`：`count/busy_us/execution_us/stream_gap_us/queue_wait_*/
  comm_wait_us/comm_sync_us/comm_transit_us/by_reason/by_reason_detail/by_op/by_step/
  free_overlap_us/free_overlap_pct/shape_known_pct/dtype_known_pct/comm`。
- `aicpu_windows`：Top-N 任务，含 start/duration/stream/queue/reason/comm/op_state/
  shape/dtype/ai_core_counterpart/evidence。
- `ai_core_comparison`：family、aicpu/ai_core count/busy、duration_ratio、aicpu_only。
- `data_quality`：`aicpu_source/kernel_csv_available/kernel_csv_matched/shape_known_pct/
  dtype_known_pct/ai_core_available/comm_source/comm/window_source/degraded/confidence`。

## 降级路径（始终产出报告）

| 情况 | 行为 |
|---|---|
| 无 AICPU | 空结果 + `no_aicpu` 告警，confidence low；不用 AI Core 冒充 |
| 无 kernel_details.csv | 仅 trace；OP State/shape/dtype null，confidence medium |
| 无 trace AI_CPU | 用 kernel_details.csv 的 AI_CPU 行，标记来源 |
| 无 communication.json | comm wait/sync/size null，queue 退 stream gap |
| 通信分组数量不一致 | 逐任务保持 ambiguous，不硬配；step 汇总仍输出 |
| 通信条目与 AICPU 任务不同 (step, family) | 不计入配对率分母（候选集口径） |
| 无 AI Core 同族 | `aicpu_only=true`，duration_ratio=null |
| AI Core 对照整体缺失 | 非通信任务 reason=unknown/fallback=null；ratio=null |
| 仅 kernel_details.csv 有 Step Id | `by_step` 覆盖 CSV 步号，步边界未知时 start/end 为 null |
| `--json/--out-html` 指向输入文件或互为同一文件 | 拒绝写入，退出码 3 |
| `--rank` 与所选 capture 不一致 | 报错退出码 3；无法核实时降级说明 |
| 侧车 JSON 顶层/元素非对象 | 跳过并降级说明，不崩溃 |
| 无 shape/dtype | 全部 null，`shape_known_pct=0`，不推断 fallback |
| 无 Free 窗口 | 只输出全局/step 汇总，不失败 |
| 输入不可读 | 退出码 3；其余降级退出码 0 |

## 限制

- `communication.json` 的 Wait/Sync 是通信侧时间，和 AICPU execution 不可直接相加；
  本 skill 分开输出，不做“总耗时”相加。
- allgather 在真实 capture 中 AICPU 1 条 / communication 2 条，数量不一致时保持
  ambiguous；不要用一个数字强行配对。
- AICPU 事件可能落在 OA FREE 的细小间隙内；本 skill 会标出重叠，但不判断 OA 分类是否正确。
- `unsupported` 只表示“没有同 step 同族 AI Core”，不等于“硬件不支持”。
- shape 元素数是按分号/逗号维度相乘的启发式，只用于 small_shape 候选。

## 与其他 T5 skill 的关系

- T5-0 提供 Free 窗口；T5-4 负责 Free 归类；T5-8 负责通信瓶颈；
  T5-3/T5-5 解释 host 行为；T5-9 负责 H2D/D2H。
- 不 import 未合入 skill；窗口/step 推导复制自 T5-0/T5-9 并注明来源。

## 开发校验

```bash
python3 -m unittest tests.test_aicpu_bottleneck -v
```
