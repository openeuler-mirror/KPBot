# 空白 Free 判定口径（T5-6）

冻结 T5-6 的空白定义、类型、优先级、证据与置信度。

## 1. 空白定义

窗口内同时满足：
- **kernel 覆盖率 = 0**：AI_CORE / AI_VECTOR_CORE / MIX_AIC / MIX_AIV / AI_CPU / memcpy /
  通信 kernel（hcom、allreduce、allgather、Reduce_Inline）均不与窗口重叠。
- **host 覆盖率 = 0**：Python/ATen 事件、CANN API 事件、栈帧均不与窗口重叠；`ProfilerStep#N`
  是容器事件，不参与覆盖计算。

通信进程（`Communication`）上的 `Memcpy` 与 `Reduce_Inline` 也算 kernel；硬件 `AI_CPU` 任务
不论名称都算 kernel。

以下任务**不算证据**：`EVENT_WAIT`、`EVENT_RECORD`、`NOTIFY_*`、`MEM_WAIT_VALUE`、
`MEM_WRITE_VALUE`、`*_SQE`、`NOP`、`EVENT_RESET`。只被这些任务覆盖的窗口仍然是空白窗口。

## 2. 类型与优先级

| 优先级 | blank_type | 中文 | 判定 | 典型证据 |
|---|---|---|---|---|
| 1 | `sidecar_missing` | 侧车缺失 | 既无 profiler db 也无 `profiler_info_*.json` | `capture:no_db_no_profiler_info` |
| 2 | `sampling_gap` | 采样缺口 | 窗口在 session 外、step 外、trace 事件范围外；或 db 有事件而 trace 无事件且偏移在阈值内 | `SESSION_TIME_INFO`、`ProfilerStep`、`TASK`/`PYTORCH_API` |
| 3 | `clock_offset` | 时钟偏移 | db 有事件，且估计的 host↔device 偏移绝对值 > `--clock-tol-us` | `offset=...µs`、db 事件 |
| 4 | `vacuum_idle` | 真空闲 | 覆盖完整，trace 与 db 均无 kernel/host 事件 | `no_kernel_or_host`、db 覆盖=0 |
| 5 | `unknown` | unknown | db 有事件但无法估计偏移、覆盖信息不足或证据冲突 | 说明 reason |

优先级从高到低；每窗口只取一个主类型。

### 2.1 sampling_gap 子类（`blank_subtype`）

| subtype | 含义 |
|---|---|
| `outside_session` | 窗口在 `SESSION_TIME_INFO` 之外 |
| `outside_steps` | 窗口在 step 覆盖区间之外（含捕获尾部） |
| `outside_trace_span` | 窗口在 trace 首/末事件之外 |
| `trace_missing_db_present` | db 有事件、trace 无事件，偏移正常 → trace 漏采 |

### 2.2 为什么“db 有事件”优先于“真空闲”

db `TASK`（kernel 类）与 `PYTORCH_API`/`CANN_API` 是独立于 trace 的采集面。窗口内 db 有事件而
trace 没有，说明采集面不一致：要么时钟偏了（`clock_offset`），要么 trace 漏采（`sampling_gap`）。
不能直接判成真空闲。

## 3. 偏移估计

优先级：

1. `--align-json`（T5-7）：读取 `offset_us`、`residual_us`、`confidence`；支持顶层、
   `alignment`/`align` 嵌套、`ranks[0]`。
2. **step 锚点**：`ProfilerStep#N` 起点（trace，ns）与 db `STEP_TIME.startNs` 的差值；
   ≥2 个 step 且离散度 ≤100µs 才采用。实测三份 vLLM capture 差值约 0，置信度高。
3. **launch 配对**：`Node.launch.item_id` 与设备 kernel 名匹配，取 `(device_start - launch_ts)`
   中位数；要求 ≥20 个样本且 p10-p90 ≤200µs，否则弃用。

偏移只用于解释“db 有、trace 无”，不得反向推断空白窗口在等待什么。

## 4. 覆盖来源

| 来源 | 用途 |
|---|---|
| trace kernel 事件 | kernel 覆盖；按 stream 可选 |
| trace host 事件（Python/CANN，排除 ProfilerStep） | host 覆盖 |
| db `TASK`（`KERNEL_TASK_TYPES` 或 `COMPUTE/COMMUNICATION_TASK_INFO.globalTaskId`） | db kernel 覆盖；`KERNEL_TASK_TYPES` 是 CANN 9.1 实测码值，跨版本以 `globalTaskId` 关联为主 |
| db `PYTORCH_API` + `CANN_API` | db host 覆盖 |
| `STEP_TIME` | step 与偏移锚点 |
| `SESSION_TIME_INFO` | session 覆盖 |
| `profiler_info_*.json` | 侧车存在性、schedule、频率、rank |

## 5. 置信度

| 级别 | 条件 |
|---|---|
| `high` | db + `profiler_info` + trace 齐全；偏移由 align/step 锚点给出且离散度 ≤50µs |
| `medium` | 缺 db 或 `profiler_info`、偏移离散度 50~200µs、或 align 置信度 low |
| `low` | 无 trace、无侧车、`unknown`、或无法估计偏移 |

## 6. 真实数据观察（2026-11）

| capture | Free 窗口 | 空白窗口 | 结果 |
|---|---|---|---|
| Qwen3-30B with-stack | 3447 | 0 | 无空白 |
| Mixtral-8x7B nomal | 2771 | 8（0.9µs） | 全部 `sampling_gap/outside_steps`（捕获尾部） |
| Mixtral-8x7B eager | 2844 | 0 | 无空白 |

结论：空白 Free 极少；出现时优先检查捕获尾部与侧车完整性。

## 7. 非目标

- 不判断空白窗口“本应有什么工作”，不推断等待通信/输入。
- 不做 Free 五类归类（T5-4）、不做对齐误差建模（T5-7）。
- 不做通信/H2D/下发/AICPU 归因（T5-8~T5-11）。
