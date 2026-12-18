# Free 窗口五类归类口径（T5-4）

本文冻结 T5-4 的分类枚举、优先级、阈值与证据要求。T5-4 采用**用户指定的五类口径**
（下发 / 通信 / H2D / AICPU / else），与计划 7.2 的 12 类、以及 T5-8~T5-11 的专项分析是
“先归类、再专项”的关系。

## 1. 枚举与优先级

一个 Free 窗口只允许一个主类；多信号重叠时按下列顺序取第一个命中：

```
comm（通信） → h2d → dispatch（下发） → aicpu → else
```

| 主类 | 中文 | 含义 | 下限证据 |
|---|---|---|---|
| `comm` | 通信 | 跨 rank/通信等待释放了下一个算子，或窗口结束即进入通信窗口 | `Notify_Wait`/`Inter_Rank`/`OverlapAnalysis:Communication` |
| `h2d` | H2D | Host→Device 拷贝是窗口的主要占用或在窗口内完成 | `acl_memcpy_host_to_device`/H2D 事件、带 HOST/PCIE 的拷贝任务 |
| `dispatch` | 下发 | 下一算子未提前入队，host 在窗口内/结束后不久才下发；或 graph replay 空档 | `Node@launch`/`LaunchKernel`/`Enqueue`/graph replay |
| `aicpu` | AICPU | AICPU 任务（非跨 rank 等待）覆盖窗口 | `Task Type=AI_CPU` |
| `else` | 其他 | 其余窗口；`else_reason` 说明是哪一类非五类原因 | 见第 4 节 |

## 2. 判定细节

### 2.1 通信
- **释放型**：`Notify_Wait` 等通信等待在窗口结束 ±`release_tol_us` 内结束，且下一个 Computing
  算子随即开始 → 高置信度。
- **相邻型**：Overlap Analysis 的 Communication 区间在窗口结束处开始 → 中等置信度。
- **反例**：通信等待覆盖率很高但跨过整个窗口、不释放下一算子（长等待背景）不计为通信，
  否则会把绝大多数窗口误判为通信。

### 2.2 H2D
- 主机 H2D 拷贝事件或设备拷贝任务（`link type/transport type` 含 HOST/PCIE）覆盖窗口 ≥
  `h2d_cov`（默认 0.5），或拷贝在窗口内完成。
- 窗口内出现零散 H2D 流量点（trace flow）不作为主类证据：流量点只表示发生过拷贝，
  不代表占满窗口。
- D2H/D2D（`ON_CHIP`/`SIO` 等）不计入 H2D，归 `else`；PCIe 链路本身不区分方向，
  显式标注 D2H/D2D 的拷贝先排除，方向未知的 PCIe 拷贝按 H2D 候选计入并在 `degraded` 保留不确定性。

### 2.3 下发
- 找到窗口结束后的首个 Computing 算子，取其 host launch 时间：
  - `launch ∈ [窗口开始 - tol, 窗口结束 + dispatch_lag]` → 下发；
  - `launch` 早于窗口开始或早于窗口结束 `dispatch_lag` 以上 → 已提前入队，不算下发
    （设备侧仍空闲则归 `else/scheduler_gap`）；
  - `launch` 晚于窗口结束 `dispatch_lag` 以上 → 不是即时下发空档，归 `else`。
- `graph replay` 事件覆盖 ≥ `graph_cov`（默认 0.3）计入下发。
- 无 Computing 算子时，若窗口内 launch/enqueue 活动覆盖 ≥ `launch_cov`（默认 0.3）按下发处理。

### 2.4 AICPU
- `Task Type=AI_CPU` 的设备任务覆盖窗口 ≥ `aicpu_cov`（默认 0.5）。
- 若同一窗口已按通信/下发命中，AICPU 不再抢占主类（AICPU 时间在 `class_candidates` 中保留）。

### 2.5 else 子原因

| else_reason | 判定 |
|---|---|
| `host_busy` | Python/ATen 主机事件覆盖 ≥ `host_cov`（0.5），且非下发路径 |
| `sync_wait` | 本地 `EVENT_WAIT`/`MEM_WAIT_VALUE` 覆盖 ≥ `sync_cov`（0.5） |
| `scheduler_gap` | 下一算子已提前入队，设备仍空闲 |
| `blank_idle` | 窗口内无任何 host/device 信号 |
| `unknown` | 有少量信号但均未达阈值，或证据冲突 |

`else_reason` 只作审计，不改变主类。`unknown` 占比（按时长）超过 `--unknown-warn-pct`
（默认 20%）时输出告警 finding。

## 3. 阈值与容差

| 常量 | 默认 | 说明 |
|---|---|---|
| `h2d_cov` | 0.5 | H2D 覆盖窗口比例下限 |
| `aicpu_cov` | 0.5 | AICPU 覆盖窗口比例下限 |
| `sync_cov` | 0.5 | 本地同步等待覆盖下限 |
| `host_cov` | 0.5 | host_busy 覆盖下限 |
| `launch_cov` | 0.3 | 无下一算子时的下发活动下限 |
| `graph_cov` | 0.3 | graph replay 覆盖下限 |
| `dispatch_lag_us` | 1000 | 下发判定允许的滞后 |
| `release_tol_us` | 2 | 边界释放对齐容差 |

修改阈值必须同步本文件、SKILL.md 与测试夹具。

## 4. 与 7.2 十二类的映射（仅追溯用，不作为输出）

| 7.2 类 | T5-4 五类 |
|---|---|
| `comm_align` | `comm` |
| `memcpy_gap`（H2D 部分） | `h2d` |
| `dispatch_gap`、`graph_replay_gap` | `dispatch` |
| `memcpy_gap`（D2H/D2D 部分）、`host_busy`、`sync_wait`、`scheduler_gap`、`blank_idle`、`profiling_gap`、`measurement_gap`、`input_starvation`、`unknown` | `else`（细分写 `else_reason`） |

## 5. 置信度

| 级别 | 条件 |
|---|---|
| `high` | 释放/边界对齐成立，或覆盖率 ≥0.8 且来源为 Overlap Analysis/db |
| `medium` | 相邻型、覆盖率 0.5~0.8、或依赖 launch 覆盖 |
| `low` | 无 trace 事件、无 Computing、仅补集推导、或无信号 |

整个 capture 的 `data_quality.confidence` 取窗口/类置信度与降级情况的下界。
`aicpu` 的证据记录实际来源（trace `Task Type=AI_CPU`），不写未读取的 `kernel_details.csv`。

## 6. stream 模式

`--stream` 只过滤设备任务（AICPU/H2D/同步/设备通信），host 下发与跨 rank 通信等待仍是
device-wide；此时类级结论为粗粒度，`data_quality.degraded` 会写明。默认 device-wide 模式
（不传 `--stream`）是推荐用法。

## 7. 非目标

- 不分析通信 wait/transit/sync 的具体构成（T5-8）。
- 不分析拷贝方向、带宽、重叠率（T5-9）。
- 不分析下发 p50/p95/p99、task queue、acl_thread（T5-10）。
- 不分析 AICPU fallback 原因、shape/dtype（T5-11）。
- 不做窗口集直方图/自相关/聚类/Pareto 之外的深度统计（T5-12）。
