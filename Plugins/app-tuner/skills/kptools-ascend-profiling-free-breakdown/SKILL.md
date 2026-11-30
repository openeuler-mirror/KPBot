---
name: kptools-ascend-profiling-free-breakdown
description: |
  把单份 Ascend/torch_npu profiling 四分类里的 Free（设备空闲）拆成可行动子类：
  host_busy（host 计算/框架占用）、sync_wait（host 阻塞等设备）、dispatch_gap
  （已下发未启动）、comm_align（通信对齐等待）、memcpy_gap（拷贝衔接空隙）、unknown。
  输出每 step 构成、overall 占比与 Top Free 窗口，unknown 超 30% 显式告警。
  当用户问“Free 时间到底在等什么、设备空闲是因为 host 慢还是通信/拷贝/同步”时使用。
  两份 trace 的 Free 变化对比走 kptools-ascend-profiling-compare-free；窗口级气泡定位走
  kptools-ascend-profiling-compare-bubble；通用 trace 分析走
  kptools-ascend-profiling-analysis / -nostack。
  与 kptools-ascend-profiling-free-windows（同批 PR 交付，T5-0 窗口推导）分工：本 skill
  输出 Top50 ms 级六类构成，free-windows 输出全量 ns 级窗口（含 evidence）；两者
  free_windows 字段同名不同构，按 skill 选用、不要混读。
---

# NPU Free 时间细化分类

## 适用

- 四分类里 Free 占比高，想知道构成（host 计算？同步等待？下发间隙？通信/拷贝对齐？）。
- 需要按 step 看 Free 构成，并定位最长的 Free 窗口。

不适用：

- 两份 trace 的 Free 占比/构成变化 → `kptools-ascend-profiling-compare-free`。
- 设备时间轴上的气泡窗口分类与前后对比 → `kptools-ascend-profiling-compare-bubble`。
- 通用单份 trace 阶段分析 → `kptools-ascend-profiling-analysis` / `-analysis-nostack`。
- Host 下发时延专项 → `kptools-ascend-profiling-host-dispatch`。

## 与 compare-free 的分工与口径

- 本 skill：**单份 trace 的细粒度 Free 归因**，host 覆盖只统计叶子事件（排除 `ProfilerStep#`、`python_function` 最外层帧、`user_annotation`），设备任务接受 `args["Task Type"]`，同步证据覆盖 CANN pid 的 `aclrtSynchronizeDevice*`。
- `kptools-ascend-profiling-compare-free`：家族双份/单份汇总入口（hub 的 Free 章节）；其 host_busy 口径包含 `python_function`。两者在 host_busy 上可能不同：**单份细粒度归因以本 skill 为准**，跨采集对比走 compare-free。
- 指标统一使用 `free_` 前缀：`free_total_ms`、`free_host_busy_ms`、`free_sync_wait_ms`、`free_dispatch_gap_ms`、`free_comm_align_ms`、`free_memcpy_gap_ms`、`free_unknown_ms`、`free_unknown_pct`、`free_ratio`。

## 输入

| 输入 | 作用 |
|---|---|
| `trace_view.json` | OA busy/通信/拷贝、host 活动、enqueue、sync 事件 |
| `ascend_pytorch_profiler_*.db` | `STEP_TIME` step 边界 |
| `kernel_details.csv` | 无 `STEP_TIME` 时的 step；trace 缺设备事件/Overlap 时用逐条 kernel 区间算设备 busy |
| `analysis.db:StepTraceTime` | 纯侧车降级时的 per-step Free/Preparing/Stage；有 trace 时用于交叉核对 |

路径支持 capture 目录、`ASCEND_PROFILER_OUTPUT` 目录或裸 `trace_view.json`。

## 工作流

```bash
python3 scripts/free_breakdown.py <capture|trace_view.json> \
  --json result.json --out-html report.html [--min-window-ms 0.05]
```

1. 先看 `free_total_ms` / `free_ratio` 与六类构成。
2. `free_unknown_pct` > 30% 时按 `degraded` 说明排查（是否缺 trace、是否事件缺失）。
3. 用 `free_windows` Top 列表回到 trace 定位具体时间窗；纯侧车模式没有窗口列表，按 `per_step` 看。
4. 同时有 trace 与 `analysis.db` 时，注意 `degraded` 里是否有 Free 总量偏差告警。

## 归因规则（优先级从高到低）

1. `host_busy`：host 事件覆盖 ≥ 50% 窗口且 sync 覆盖 < 30%。
2. `sync_wait`：host 阻塞类事件（`synchroniz/query/wait`）覆盖 ≥ 20%。
3. `dispatch_gap`：最近一次 enqueue 发生在上一个设备任务之后、窗口结束前，
   其后仍有设备任务启动，且 host 覆盖 < 30%。
4. `comm_align`：窗口到最近通信事件 ≤ `max(0.3ms, 20% 窗口)`。
5. `memcpy_gap`：窗口到最近 Memcpy/H2D/D2H 事件 ≤ 同上阈值。
6. `unknown`：其余。

- Free 窗口 = step 内设备 busy 补集。
- step 起点首个空窗**仅当本步有设备活动、且该窗口不是 host/sync 主导时**才按 Preparing
  处理；否则交给正常归因，避免把 step 起点的 host_busy/sync_wait 藏进 Preparing。
- `ProfilerStep#` 等跨整步包装事件不参与 host 覆盖。

## 输出

- 终端：Free 总量、占比、主要构成、unknown 比例与降级项。
- `--json`：附录 A.1 信封（`mode=single`）+ `per_step` 六类构成 + `free_windows` Top 50。
- `--out-html`：堆叠时间条、判定指标、每 step 构成、Top Free 窗口、降级与归因优先级。

## 降级路径

| 情况 | 行为 |
|---|---|
| 无 trace 且无 `kernel_details.csv`，仅 `analysis.db` | 用 `StepTraceTime` 构造 per-step，Free 全部计入 unknown，`Free>0` 时 `free_unknown_pct=1`、`confidence=low`，报告仍生成 |
| 无 OA 事件 | 用设备任务区间作为 busy |
| 无设备 busy 且无 OA | 不把整步当 Preparing；按 host/sync 活动归因，`confidence` 最高 medium |
| 无 `STEP_TIME` | 用 `kernel_details.csv` → `detect_steps.py` → 整窗依次降级 |
| unknown > 30% | `degraded` 告警 + `free_unknown_pct` 判 `regressed` + confidence 降级 |
| 计算 Free 与 `analysis.db` 偏差 > `max(20%,0.5ms)`（有效零值也核对，缺列为 NULL 才跳过） | `degraded` 告警，`confidence` 最高 medium |
| 输入不可读 | HTML 错误页 + 退出码 3 |

## 口径与限制

- 归因以 Free 窗口为单位，不细分窗口内部；窗口内 host 覆盖过半即整体算 `host_busy`。
- `comm_align` / `memcpy_gap` 用“窗口到事件的距离”启发式判定，跨模型/版本可能需人工复核。
- Preparing（host 准备下发）单独统计；只有本步存在设备活动且起始空窗不是 host/sync 主导时才归 Preparing。
- 纯侧车模式的 `start_ms/end_ms` 由 `StepTraceTime.stage` 累加重建，不是 trace 绝对时间戳。
- 有 trace 且有 `analysis.db` 时，Free 总量会与 `StepTraceTime.free` 做偏差检查；`Free=0` 是有效值也检查，仅 NULL/缺列跳过。
- 无 host 证据（无 cpu_op/enqueue/dequeue）时不假设首个事件 PID 为 host，只对已识别 host 统计覆盖，设备忙区间不被误排除。
- 本 skill 只分析单份采集；输出确定，同一输入重复运行结果一致。

## 参考资料

- [references/free_attribution.md](references/free_attribution.md) — 六类定义、阈值、告警与限制。

## 开发校验

```bash
python3 -m unittest tests.test_free_breakdown -v
```

合成夹具覆盖：六类优先级归因、dispatch_gap（含 stale enqueue 反例）、comm_align、memcpy_gap、unknown 告警、无 busy/host-only、step 起点 host_busy 不误判 Preparing、纯侧车单步/多步（含 stage 与 unknown 比例）、空输入摘要、信封契约。
