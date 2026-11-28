---
name: kptools-ascend-profiling-dispatch-bottleneck
description: |
  T5-10：下发瓶颈窗口定位。分析 enqueue→dequeue、launch→设备启动、host API 耗时、acl_thread 忙时、
  task queue 深度、graph replay 与 eager/graph 模式，输出下发窗口、p50/p95/p99、阻塞 Top、配对率与重叠比。
  当用户问“下发延迟多少 / launch 到启动慢在哪 / enqueue 到 dequeue 排队多久 / host API 谁最耗时 /
  acl_thread 是否堵住 / graph replay 开销 / 下发和计算重叠了吗”时使用。
  Free 五类占比走 free-classify；通信走 comm-bottleneck；H2D 走 h2d-bottleneck；AICPU 走
  aicpu-bottleneck；时钟对齐走 timeline-align；因果链走 free-causal-chain；两份对比走 compare-hub。
  与 T1-2 host-dispatch 的边界：单份 trace 的 host 下发链路（enqueue→launch→device start）
  精确配对与 host API 级耗时以 kptools-ascend-profiling-host-dispatch 为准；本 skill 面向
  graph/eager 下发窗口定位、acl_thread/队列/配对率与 graph replay 归因，两者口径不同不互算。
  缺 db/trace 时降级为 trace-only/db-only/unsupported，不静默失败，也不与 H2D/通信重复计。
---

# 下发瓶颈窗口定位（T5-10）

## 适用范围

- 以 **下发窗口** 为粒度：`(host API → 设备任务)` 配对、`enqueue → dequeue` 队列、host API 耗时、
  acl_thread 忙时、task queue 深度、graph replay / eager/graph 模式。
- **不与 H2D/通信重复计**：memcpy/H2D、HCCL/通信 API 从 launch 延迟中排除，单独计数。
- 不做：Free 五类占比（T5-4）、通信/H2D/AICPU 专项（T5-8/9/11）、因果链（T5-13）。

## 输入

- capture 目录、`ASCEND_PROFILER_OUTPUT`、或裸 `trace_view.json`。
- db：`CANN_API` / `PYTORCH_API`（host API 耗时）/ `TASK` / `STRING_IDS` / `STEP_TIME`。
- trace：`async_task_queue` flow（enqueue→dequeue）、`Node.launch`（fallback）、设备任务、
  graph replay 事件、`Overlap Analysis`（Computing/Free）。
- `--free-windows-json`：T5-0 窗口（可选，仅做标注）。
- `--meta`：eager/graph 模式 JSON（可选，覆盖自动识别）。

## 工作流

```bash
python3 scripts/dispatch_bottleneck.py <capture> \
  [--rank N] [--free-windows-json fw.json] [--meta meta.json] \
  --json dispatch.json --out-html dispatch.html \
  [--match-tol-us 2000] [--slow-us 50] [--p95-warn-us 100] [--top 20]
```

脚本直接打印 Markdown 摘要；`--json` 与 `--out-html` 可选，至少保留其一。

## 口径（冻结）

1. **配对优先级**：
   - db：`CANN_API(connectionId) → TASK(connectionId)`，仅 `connectionId` 唯一（该 conn 只对应 1 个 task）
     时配对；共享 model 级 conn 不猜，计入 `shared_conn`。
   - trace：`Node.launch.item_id` 与设备任务名匹配，取最近且差值 ≤ `--match-tol-us` 的 launch。
   - 有 db 配对时 source=db；否则 source=trace。
2. **延迟**：
   - `launch_to_start_us = task.startNs - api.startNs`；负值保留，`negative_ratio` 单独统计，
     百分位只用非负样本。
   - `enqueue_to_dequeue_us = flow.f.ts - flow.s.ts`；同 id 的 flow 按时间顺序配对（id 会复用）。
3. **排除**：`Memcpy/host_to_device`、HCCL/通信 API 不计入 launch 延迟；`sync` API 单独汇总。
4. **mode**：graph replay 事件（`aclmdlRIExecuteAsync`/`capturetask`/`graph_task`）优先判 graph；
   `--meta` 可覆盖；均无则 unknown。
5. **blocked**：`|latency_us| > --slow-us`（默认 50µs）。
6. **重叠比**：下发窗口 `[min(api_start, task_start), max(...)]` ∩ OA Computing / 窗口时长。
7. **证据**：每个窗口带 source/api/step/overlap/free ids；配对失败计入 `pairing`，不伪造。

## 输出

- JSON（7.5 契约子集）：`skill`、`schema_version`、`inputs`、`steps`、`free_windows`、
  `dispatch_windows`、`latency_summary`、`thread_summary`、`mode`、`pairing`、`findings`、
  `summary`、`data_quality`。
- `dispatch_windows[*]`：id、source、api_name、category、api start/end/duration、task start、
  latency、blocked、step、overlap_ratio、free_window_ids、confidence、evidence。
- `latency_summary`：launch/queue/api_duration 的 p50/p90/p95/p99、negative_ratio、blocked 数
  （无样本/全负样本时百分位为 `null`，报告中显示“不可用”）、
  hidden_ratio、by_api、per_step、excluded、host_api（PYTORCH_API Top）、blocking_top、top。
- `thread_summary`：host tid 调用数/忙时、task queue 峰值/均值。
- `pairing`：db counts（paired/shared_conn/out_of_tol/...）、trace counts、pair_rate。

## 降级路径（始终产出报告）

| 缺失 | 行为 |
|---|---|
| 无 db | trace-only：queue flow + Node.launch；source=trace，置信度 medium |
| 无 trace | db-only：无 queue/thread/graph 信息，标注 degraded |
| db 配对率低 | 明确 `pair_rate` 与 shared_conn，置信度 medium |
| 无任何 launch/API | `unsupported` 空报告 + high finding，退出码 0 |
| 输入不可读 | 错误信息 + 退出码 3 |

## 限制

- Python/torch API 名称在 db 中是 STRING_IDS，节点级 `launch` 与 ACL 级 API 分为 node/acl 两层；
  本 skill 以能配对的 launch 窗口为准，ACL 层未配对时不强行归因。
- `Node.launch` 与 kernel 名称不一定一一对应（融合算子），trace fallback 配对率低属正常。
- 负延迟来自时钟/异步，需结合 T5-7 解释；本 skill 只统计不修正。
- 不做跨 rank 下发 skew（多 rank 通信走 T5-8/T5-14）。

## 与其他 T5 skill 的关系

- 与 T5-4 是“先归类、再下发专项”；通信/H2D/AICPU 分别走 T5-8/9/11。
- 与 **T1-2 `kptools-ascend-profiling-host-dispatch`** 边界：host 下发链路的精确配对
  （`PYTORCH_API→CONNECTION_IDS→TASK`）与 host API 级 p50/p95/p99 以 host-dispatch 为准；
  本 skill 用 `CANN_API.connectionId→TASK.connectionId`（conn 唯一才配对）做窗口级定位，
  面向 graph/eager 窗口与 acl_thread/graph replay 归因，不重复给出同一口径的结论。
- 可**可选**读取 T5-0 窗口做标注；不 import 其他 skill。

## 开发校验

```bash
python3 -m unittest tests.test_dispatch_bottleneck -v
```
