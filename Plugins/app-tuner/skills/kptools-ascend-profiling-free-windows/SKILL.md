---
name: kptools-ascend-profiling-free-windows
description: |
  T5-0：单份 Ascend/torch_npu profiling 的 Free 窗口统一推导，按冻结口径输出带
  step/时间戳/来源/证据的窗口列表（JSON），供人工查看或 T5-1~T5-16 画像分析作为可选输入。
  当用户问“这份 trace 有哪些 Free 窗口 / 空闲区间列表 / 设备空闲时间轴 / 每 step 的空闲片段 /
  先算出 Free 窗口再分析原因”时使用。
  Free 归类与构成走 kptools-ascend-profiling-compare-free（T5-4 free-classify 合入后走它）；
  “空闲前/后是哪个算子”走 free-prev-op / free-next-op；空白 Free 判定走 blank-free；
  两份 trace 对比走 kptools-ascend-profiling-compare-hub；通用有栈/无栈 trace 分析走
  kptools-ascend-profiling-analysis / -analysis-nostack。
  注：free-prev-op / free-next-op / blank-free 为同批 PR 交付；合入前相关请求暂用本 skill
  的 free_windows + kptools-ascend-profiling-analysis-nostack 承接。与
  kptools-ascend-profiling-free-breakdown（T5-4 六类归因）分工：本 skill 输出全量 ns 级窗口
  （free_windows 含 evidence，供下游对齐），free-breakdown 输出 Top50 ms 级六类构成；
  两者 free_windows 字段同名不同构，按 skill 选用、不要混读。
---

# Free 窗口统一推导（T5-0）

## 适用范围

- 输入一份 capture，产出计划 7.2 冻结口径的 Free 窗口：`[start_us, end_us]`、`step`、`device_wide`、来源与证据。
- 作为 T5-1~T5-16 的公共窗口提供方：下游可**可选**读取本 skill 的 JSON；读不到时必须自行从原始 trace 推导（其他 skill 的自包含规则不变）。
- 不做：Free 归类/占比、prev/next 算子、因果链、空白 Free 判定、多 rank straggler、两份对比。

## 输入

- capture 目录、`ASCEND_PROFILER_OUTPUT` 目录，或裸 `trace_view.json`。
- 自动识别侧车（有则用并写入 `data_quality.sidecars`）：
  - `ascend_pytorch_profiler_*.db`：`OVERLAP_ANALYSIS(FREE)`、`STEP_TIME`
  - `trace_view.json`：`ProfilerStep#N`、`Overlap Analysis` 轨道的 `Free`
  - `analysis.db:StepTraceTime`、`step_trace_time.csv`：Free/Preparing 交叉校验
  - `kernel_details.csv`：Step Id 兜底
  - `task_time.csv`：设备任务兜底
  - `profiler_info_*.json` / `profiler_metadata.json`：rank/版本信息

## 工作流

```bash
python3 scripts/free_windows.py <capture> \
  --json free_windows.json --out-html free_windows.html \
  [--min-free-us 0] [--merge-epsilon-us 0] \
  [--rank N] [--device N] [--stream N] [--tol-pct 15]
```

脚本直接打印 Markdown 摘要；`--json` 与 `--out-html` 可选，至少应保留其中之一。

## 口径（冻结）

1. **窗口来源优先级**（报告标 `window_source`）：
   1. `ascend_pytorch_profiler_*.db:OVERLAP_ANALYSIS(FREE)`
   2. `trace_view.json:OverlapAnalysis(FREE)`
   3. `device_busy_complement`：计算/通信/拷贝任务并集取补集（trace 或 `task_time.csv`）
   4. 都不可用 → 空窗口 + `data_quality.degraded` 说明
2. **step 来源优先级**（报告标 `step_source`）：
   1. `trace_view.json:ProfilerStep`
   2. `ascend_pytorch_profiler_*.db:STEP_TIME`
   3. `kernel_details.csv:Step Id`（Start Time + Duration 聚合）
   4. 无锚点 → 整 trace 单 scope，`step=null`、`confidence=low`
3. **Preparing 标记**：step 起点到首个计算/通信任务之间的空闲标 `is_preparing=true`，**保留在 `free_windows` 中**（保证下游覆盖每个区间），同时在 `data_quality.preparing` 汇总。
4. **不丢窗口**：`--min-free-us` 默认 0，保留全部窗口；只有显式设置 >0 才丢弃更短的窗口，并写入 `data_quality.dropped_windows/dropped_total_us`。
5. **交叉校验**：Overlap Analysis 的 FREE 通常覆盖 `StepTraceTime` 的 Free + Preparing，因此用区间 `[free, free+preparing]` 校验；超出 `--tol-pct` 才告警，不据此修改窗口。以 `analysis.db:StepTraceTime` 为权威校验源；`step_trace_time.csv` 的 `Free` 口径不同（实测可差 20%~90%），仅展示偏差、写 `free_total_check.note`，不触发告警。
6. **device-wide vs stream**：默认合并所有 stream 取 device-wide；`--stream N` 改为该 stream 的计算/通信/拷贝并集补集，两者不混用。

## 输出

- JSON（7.5 契约子集）：`skill`、`schema_version`、`inputs`、`steps`、`free_windows`、`findings`、`summary`、`data_quality`。
- 每个窗口：`id`、`step`、`start_us`、`end_us`、`duration_us`、`start_ns`、`end_ns`、`duration_ns`、`stream`、`device`、`device_wide`、`is_preparing`、`evidence`、`confidence`；`prev_op/next_op/free_class` 留 `null`，由下游 skill 填。时间以整数纳秒为准，`*_us` 仅用于展示。
- `id` 宽度随窗口数自适应（至少 4 位；超过 9999 个窗口统一 5 位），保证字典序与时间序一致。
- HTML 时间轴 + 窗口 Top 表 + 降级说明。

## 降级路径（始终产出报告）

| 缺失 | 行为 |
|---|---|
| 无 trace，仅 db | 用 db `OVERLAP_ANALYSIS` + `STEP_TIME`；`sidecars` 标注 |
| 无 Overlap Analysis/db 窗口 | 用设备任务补集；`window_source=device_busy_complement`，置信度 medium |
| `--device` 用于 trace/补集来源 | 该来源不携带 deviceId，窗口 `device=null` 并写 `degraded`，不伪造归属 |
| 无 ProfilerStep | 依次退到 db STEP_TIME / kernel_details Step Id；再退到单 scope + low |
| 无设备任务且无窗口数据 | 空窗口 + 明确 `degraded`，退出码 0（不静默失败） |
| 输入不可读 | 错误信息 + 退出码 3 |

## 限制

- 只推导窗口，不判断“为什么空闲”或“谁造成”，这些由 T5-1~T5-16 分别回答。
- Overlap Analysis 的 FREE 可能包含 memcpy 间隙；本 skill 不做二次归类。
- 多 rank 需逐 rank capture；`--rank/--device` 仅在同一 capture 内选择，跨 rank 合并不在本 skill 范围。指定 `--rank` 时会优先选择该 rank 的 capture，找不到或与 `profiler_info` 标注不一致会写入 `data_quality.degraded`（并将置信度上限压到 medium），不静默串 rank。

## 与其他 T5 skill 的关系

- 本 skill 是**可选加速输入**，不是硬依赖：其他 skill 读不到 `free_windows.json` 时必须自行推导，规则不变。
- 下游按 `window.id` 对齐；合并工具不在本批范围。

## 开发校验

```bash
python3 -m unittest tests.test_free_windows -v
```
