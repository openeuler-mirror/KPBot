# AICPU 归因口径（T5-11）

## 1. AICPU 集合

- trace：`Task Type=AI_CPU`，保留 Task Id、Physic Stream Id、connection_id、Model Id。
- `kernel_details.csv`：补 Step Id、OP State、Accelerator Core、Input Shapes、
  Input Data Types；trace 无 AI_CPU 时整表回退。
- 两源按 `(Task ID, Name)` 或同 Name 且 start 相差 ≤1µs 合并；不重复计数。
- `Memcpy`/SQE/HCCL host op 不是 AICPU，不进入本 skill。

## 2. queue / execution

```
execution_us = AICPU duration
stream_gap_us = start − 同 Physic Stream 上一个设备 task end
queue_wait_us = communication Wait Time（配对上）
                else stream_gap_us
```

- `communication.json` 配对：同 step、同通信族、条目数一致 → 按 start 排序一一配对；
  数量不一致 → 全部 `ambiguous`，不硬配。
- `comm_wait_us`、`comm_sync_us`、`comm_transit_us` 分开输出；Wait 与 Sync 在
  真实数据中近似相等，不能相加成“总等待”。
- 通信 size 取各 link `Transit Size(MB)` 最大值（同一条记录里 SDMA/SIO 可能重复），
  带宽取对应 link，避免重复字节。

## 3. fallback 原因

| 顺序 | 条件 | reason | fallback |
|---|---|---|---|
| 1 | op 名命中通信关键词 | `communication_aicpu` | false |
| 2 | 非通信且 `OP State=dynamic` | `dynamic_shape` | true |
| 3 | 非通信、AI Core 对照数据可用、无同 step 同族 AI Core | `unsupported` | true |
| 4 | 非通信、同族 AI Core、shape 元素数 < 1024 | `small_shape` | true |
| 5 | 其余（含 AI Core 对照数据整体缺失） | `unknown` | null |

- 通信优先于 dynamic：真实 allgather 的 OP State 是 dynamic，但原因仍是
  `communication_aicpu`，同时保留 `op_state` 证据。
- `unsupported` 只表示没有同 step 同族 AI Core，不是硬件能力结论；且仅在
  AI Core 对照数据可用（trace/CSV 中存在 AI Core 任务）时才允许判定。
- AI Core 对照整体缺失（如 AI_CPU-only capture）时，"无同族对照"不足以支撑
  `unsupported`，按 `unknown`/`fallback=null` 输出。
- shape 缺失时不能落 `small_shape`，只能 `unknown`。

## 4. Free 重叠

- 每窗口：`overlap_us = union(AICPU task ∩ window)`，不是 sum(task)；
  多 stream 并发时尤其不能相加。
- `overlap_pct = overlap_us / window duration`；`aicpu_in_free=true` 仅表示窗口内
  有 AICPU 活动，不修改窗口、不改变 Free 归类。
- 全局 `free_overlap_us` 是所有窗口交集的并集；`free_overlap_pct` 以 Free 总时长
  （窗口并集）为分母。
- 真实数据中 OA FREE 会切出极短间隙，AICPU 可跨这些间隙；因此必须显式标出，
  不能把整段 Free 当空闲。

## 5. AI Core 对照

- 归一化：camel/分隔符切分后去掉 `aclnn`、`aicpu`、`aicpuKernel`、`aicore`、
  `ai`、`core`、`kernel` 等后端 token，取首个业务 token。
- 例：`aclnnAdd_AicpuKernel` 与 `aclnnAdd_AddAiCore_Add` → `add`；
  `allreduceAicpuKernel` → `allreduce`。
- 按 `(step, family)` 建 AI Core 索引；无同 step 同族 → `aicpu_only=true`。
- `duration_ratio = median(AICPU duration) / median(AI Core duration)`；
  无对照或分母为 0 → null。
- AICPU busy 只用于 AICPU 汇总，绝不并入 AI Core/compute 时间。

## 6. 真实数据观察（Qwen3-30B with-stack nomal，rank0）

- AICPU 392：`allreduceAicpuKernel` 388（static，stream 136）、
  `allgatherAicpuKernel` 4（dynamic，stream 12）。
- duration min/median/p90/max = 122.18/156.44/178.84/419.76µs；
  合计 execution 63.302ms，约 15.5ms/step。
- 374 个任务与 Free 窗口重叠，重叠并集 2.804ms，占 24.505ms Free 的 11.4%；
  最长 `free-1766` 285.8µs。
- `communication.json` 每 step 97 条 `hcom_allReduce` + 2 条 `hcom_allGather`；
  allreduce 可一一配对，allgather 1 vs 2 保持 ambiguous。
- AICPU shape/dtype 全 `N/A`，`shape_known_pct=0`。
- 无 AI Core 同族 allreduce/allgather → 两个族均 `aicpu_only`。
- 结论：这些 AICPU 是通信类，不是 AI Core fallback；但其 execution 与 Free 重叠，
  需要按“Free 内 AICPU 活动”单独说明。

## 7. 下游

- T5-4 可用 `free_windows[*].aicpu_bottleneck` 判断 Free 是否真的空闲。
- T5-8 可继续分析 HCCL 通信等待/rank skew；T5-11 只到 AICPU 任务级。
- T5-3/T5-5 负责 host 侧调用栈，不把 AICPU execution 当 host 时间。
