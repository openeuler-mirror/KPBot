# Free 归因规则

## 1. 窗口定义

- 设备 busy = Overlap Analysis 的 `Computing` + `Communication` 区间；
  缺失时退化为设备任务区间（`args["Task Type"]` 或 `args.task id` / AI 类 cat / `Memcpy`）。同步证据不限于 host_pid，包含 CANN pid 的 `aclrtSynchronizeDevice*`。
- 每个 step 内 `Free 窗口 = step 区间 − 设备 busy`。
- step 起点处的第一个空窗，**仅当本步存在设备活动、且该窗口不归 host_busy/sync_wait**
  （直接复用归因优先级：host 覆盖 ≥50% 或 sync 覆盖 ≥20% 时交给对应类）时才视为 **Preparing**（host 侧准备下发），
  不计入 Free；其时长在 `per_step[*].preparing_ms` 单独给出。
  否则交给正常归因，避免把 step 起点的 host_busy/sync_wait 藏进 Preparing。
- 短于 `--min-window-ms`（默认 0.05ms）的窗口忽略。

- 没有 `cpu_op/enqueue/dequeue` 等 host 证据时不把首个事件 PID 当 host：`host_pid=None`，
  只对已识别的 host 统计覆盖，避免同 PID 的设备 kernel 被误排除出设备忙区间。

## 2. 归因优先级

按顺序匹配，命中即停：

| 优先级 | 类别 | 判定条件 | 含义 |
|---|---|---|---|
| 1 | `host_busy` | host 叶子事件（`cpu_op`/`aten::`/host_api 等）覆盖 ≥ 50% 窗口，且 sync 覆盖 < 30%；排除 `ProfilerStep#`、`python_function`、`user_annotation` 等跨整步包装/栈帧 | host 在跑 python/框架/其他 CPU 工作，设备无事可做 |
| 2 | `sync_wait` | host 阻塞类事件（名称含 `synchroniz/query/wait`）覆盖 ≥ 20% 窗口 | host 在等设备/等结果 |
| 3 | `dispatch_gap` | 最近一次 enqueue 发生在上一个设备任务之后、窗口结束前，其后仍有设备任务启动，host 覆盖 < 30% | 下发已完成但设备未启动（队列空/启动间隙） |
| 4 | `comm_align` | 窗口到最近通信事件的距离 ≤ `max(0.3ms, 20% 窗口)` | 通信依赖对齐造成的等待 |
| 5 | `memcpy_gap` | 窗口到最近 Memcpy/Memset/H2D/D2H 事件的距离 ≤ 同上阈值 | 与数据搬运衔接的空隙 |
| 6 | `unknown` | 以上都不满足 | 无法归因，显式列出，不给结论 |

说明：

- `host_busy` 的覆盖统计包含 host 的 enqueue/dequeue 事件；因为它们本身也是 host 在忙。
  因此 enqueue 密集的窗口也可能落到 `host_busy`，需要结合 `unknown` 与 Top 窗口复核。
  若窗口主要由 sync 类事件覆盖，则优先归为 `sync_wait`。
- `dispatch_gap` 在优先级上高于通信/拷贝对齐：因为“已下发但设备没启动”是更直接的证据。
  判定会排除“很早以前、已经被设备消费掉”的 stale enqueue。
- 通信事件来源：OA `Communication` 区间、设备任务名含 `hcom/allreduce/...`；
  拷贝事件来源：设备 `Memcpy/Memset`、trace 的 `HostToDevice/DeviceToHost`、名含 `memcpy/memset/copy`。

## 3. 输出与告警

- 每 step 输出六类时长与 `free_ratio`，overall 汇总同为六类 + `free_unknown_pct`。
- `free_unknown_pct > 30%`：
  - `data_quality.degraded` 追加说明；
  - `free_unknown_pct` 指标 `verdict=regressed`；
  - `confidence` 降为 `medium`（纯侧车模式为 `low`）。
- `free_windows` 给出 Top 窗口（step、start_ms、dur_ms、class），便于回 trace 定位。

## 4. 纯侧车模式（无 trace 且无 kernel_details.csv）

只有 `analysis.db:StepTraceTime`、既没有 trace 也没有 `kernel_details.csv` 时：

- 用 `StepTraceTime` 的 `step/free/preparing/stage` 构造 per-step；
  `stage` 缺失时用 `free + preparing` 近似；
- 无法得到事件级证据，全部 Free 计入 `unknown`；`Free>0` 时 `free_unknown_pct=1`（Free=0 时为 0）、`free_ratio=free_total/stage`；
- `start_ms/end_ms` 由 `stage` 累加重建，不是 trace 绝对时间戳；
- `free_windows` 为空；
- `confidence=low`，`degraded` 明确说明，仍输出报告。
- 若存在 `kernel_details.csv`（即使没有 trace），设备忙区间来自 CSV 逐条 kernel（见输入表/§2），不属于本节纯侧车模式。

## 5. 交叉核对

- 同时有 trace 与 `analysis.db` 时，计算 Free 总量会与 `StepTraceTime.free` 对比；
  偏差超过 `max(20%, 0.5ms)` 时追加 `degraded`，并把 `confidence` 从 high 降到 medium。

## 6. 限制

- 归因以窗口为单位：窗口内只要 host 覆盖过半就整体算 `host_busy`，不再细分窗口内部。
- 通信/拷贝的“距离”阈值是启发式；跨模型/跨版本可能需调大 `--min-window-ms` 或人工复核。
- `ProfilerStep#`、`python_function` 最外层帧、`user_annotation` 这类跨整步的包装/栈帧不参与 host 覆盖（只统计叶子 host 事件），否则有栈 trace 的 Free 会几乎全被判成 host_busy。
- 纯侧车模式的时间戳是重建值，不能直接当 trace 时间使用。
- 本 skill 回答“Free 由什么构成”；窗口级气泡定位与前后对比分别走
  `kptools-ascend-profiling-compare-bubble`、`kptools-ascend-profiling-compare-free`。
