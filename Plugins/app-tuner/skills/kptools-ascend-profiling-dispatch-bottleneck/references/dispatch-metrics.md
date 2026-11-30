# 下发指标与判定口径（T5-10）

## 1. 数据来源

| 来源 | 用途 | 置信度 |
|---|---|---|
| db `CANN_API` + `TASK`（connectionId 唯一） | launch→start 延迟、API 耗时 | high |
| db `CANN_API` 全部类别 | sync/other API、acl_thread 忙时、excluded 统计 | high |
| db `PYTORCH_API` | host API 耗时 Top（host_api/blocking_top） | high |
| trace `async_task_queue` flow | enqueue→dequeue 队列延迟、queue depth | high（配对数明确） |
| trace `Node.launch.item_id` + 设备任务名 | trace-only launch 配对 | medium（配对率低） |
| trace graph replay 事件 | graph/eager 模式 | medium |
| OA Computing/Free | 重叠比、Free 标注 | high（有 OA 时） |

`CANN_API.name` / `PYTORCH_API.name` 是指向 `STRING_IDS.id` 的字符串 ID，必须 join 解析。
`CANN_API.type` 区分 node（10000）/ acl（20000）等层级。

## 2. 配对规则

### 2.1 db launch → task

```
按 connectionId 分组 TASK：
  - 该 conn 对应 1 个 task → 可配对（取 task.startNs）
  - 该 conn 对应 >1 个 task → shared_conn，不猜
  - 无 task → no_task
  - |task.start - api.start| > match_tol(2ms) → out_of_tol
```

- 仅 `category=launch` 的 API 参与；
- `pair_rate = paired / launch_apis`；
- 共享 model 级 conn（如 14548 对应 6138 个 task）一律跳过。
- `--rank N`：只选该 rank 的 profiler db，缺失时停用 db 并降级说明；所选 trace 与 db 的
  rank 标注必须一致，不一致时降级说明，不把不同 rank 混入同一报告。

### 2.2 trace Node.launch → task

- `Node.launch.args.item_id` 对应 kernel 名；
- 配对前先应用与 db 路径一致的类别排除：`COPY_TASK_TYPES`（SDMA/PCIE_DMA）与
  `comm`（hccl/hcom/allreduce/allgather/broadcast）任务不计入 launch 延迟，
  计入 `excluded_copy_comm`；
- 取同名的最近 launch，`-tol ≤ task.start - launch ≤ tol`；
- 融合算子/名称变化会导致部分 kernel 无匹配，`pair_rate` 如实报告。

### 2.3 enqueue → dequeue

- flow `cat=async_task_queue`，`ph=s` 为 enqueue，`ph=f` 为 dequeue；
- 同 `id` 会跨轮复用，必须按时间顺序把每个 `s` 配到其后的第一个 `f`。

## 3. 指标

```
launch_to_start_us = (task.startNs - api.startNs) / 1000
enqueue_to_dequeue_us = (f.ts - s.ts) / 1000
api_duration_us = (endNs - startNs) / 1000
blocked = |launch_to_start_us| > slow_us
overlap_ratio = ([api_start, task_start] ∩ Computing) / window
negative_ratio = negative_latency / all_latency
queue_depth = 未出队 enqueue 峰值/均值
```

- 百分位只使用**非负样本**；负延迟保留原值并计入 `negative_ratio`（时钟/异步导致，需 T5-7）。
  全局与逐 step 统计复用同一百分位函数；逐 step 单独报告 `negative_ratio`，不得对延迟取绝对值。
- 无样本/全负样本时百分位为 `null`，报告中显示“不可用”，并保留 `samples` 与 `negative_ratio`
  解释原因（如 DB-only 无 queue 样本）。
- `queue_depth` 与 flow 延迟使用同一有效时间窗（step 过滤后）计算，step 外积压不计入。
- `hidden_ratio` = 重叠率 ≥0.5 的窗口占比，表示下发延迟被计算隐藏的比例。
- `host_api`：按 `PYTORCH_API.name` 聚合的次数/总时长/最大时长 Top；
  `blocking_top`：launch 窗口与 ≥`slow_us` 的 host API 合并后的阻塞 Top。

## 4. 类别与排除

| category | 处理 |
|---|---|
| `launch` | 参与 launch 延迟（node launch / aclrtLaunchKernel / aclmdlRIExecuteAsync） |
| `memcpy` | 排除，计入 `excluded.memcpy`（不与 T5-9 重复） |
| `comm` | 排除，计入 `excluded.comm`（不与 T5-8 重复） |
| `sync` | 单独汇总，不参与 launch 延迟 |
| `graph_capture` | 只用于 mode 判定，不参与 launch 延迟 |
| `other` | 计入 excluded，不参与 launch 延迟 |

## 5. 模式判定

1. `--meta` 显式 `mode/eager/graph`；
2. 否则 trace 出现 graph replay 事件（`aclmdlRIExecuteAsync`/`capturetask`/`graph_task`）→ graph；
3. 否则存在 `Node.launch` → eager；
4. 否则 unknown。

## 6. 真实数据观察（Qwen3-30B rank0，2026-11）

- db 配对：316 个 launch 窗口（launch API 744，pair_rate 42.7%，shared/缺 task 占多数），
  **launch→start p50 9.19µs / p95 77.23µs / p99 91.30µs**，负延迟约 7%。
- trace queue：676 对 enqueue→dequeue，**p50 9.23µs / p95 69.96µs / p99 152.45µs**。
- mode=graph（1204 个 graph replay 事件）。
- sync API（RecordEvent/StreamWaitEvent）p50≈5–6µs，非主要瓶颈。
- 结论：该 trace 的下发瓶颈以 **p95 段 70–90µs 的尾部延迟** 为主，需结合 host 线程与 graph replay 观察。

## 7. 阈值

| 参数 | 默认 | 说明 |
|---|---|---|
| `--match-tol-us` | 2000 | API↔task / Node.launch↔task 配对容差 |
| `--slow-us` | 50 | blocked 判定 |
| `--p95-warn-us` | 100 | p95 告警阈值（launch 与 queue） |

## 8. 非目标

- 不做 Free 五类占比（T5-4）。
- 不做 H2D/通信/AICPU 专项（T5-9/T5-8/T5-11）。
- 不做跨 rank 下发 skew、因果链或两份对比。
