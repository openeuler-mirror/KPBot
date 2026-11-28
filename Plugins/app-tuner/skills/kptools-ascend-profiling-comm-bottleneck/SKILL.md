---
name: kptools-ascend-profiling-comm-bottleneck
description: |
  T5-8：通信瓶颈窗口定位。把 HCCL 通信拆成 wait / transit / sync / idle，输出暴露等待
  （exposed wait）、与计算重叠、group/algo/size/带宽、多 rank 起始/结束/等待 skew 与 straggler，
  给出可行动的通信等待窗口 Top-N。
  当用户问“通信等待在哪 / HCCL wait 和 transit 怎么分 / 哪个 allreduce 最慢 / rank 之间谁拖后腿 /
  通信和计算重叠了吗 / 通信 group/algo 是什么”时使用。
  Free 五类/重叠走 kptools-ascend-profiling-compare-free；H2D/D2H 走
  kptools-ascend-profiling-compare-h2d-d2h；下发走 kptools-ascend-profiling-host-dispatch；
  两份 trace 对比走 kptools-ascend-profiling-compare-hub。缺通信数据时降级为 unsupported，不静默失败。
---

# 通信瓶颈窗口定位（T5-8）

## 适用范围

- 以 **HCCL op** 为粒度（`CommAnalyzerTime` 一行 / `communication.json` 一个 entry）分析：
  `elapse / transit / wait / sync / idle`、暴露等待、与计算重叠、group/algo/size/带宽。
- 多 rank：按**同名 HCCL op** 配对，输出 start/end/wait skew 与 straggler。
- **不重复 Free 总占比**：只做通信 op/窗口级结论；Free 窗口仅用于可选标注。
- 不做：Free 五类占比（T5-4）、H2D/下发/AICPU（T5-9/10/11）、因果链（T5-13）、两份对比（compare-hub）。

## 输入

- capture 目录、`ASCEND_PROFILER_OUTPUT`、或裸 `trace_view.json`。
- 通信数据优先级：
  1. `analysis.db:CommAnalyzerTime`（每 op 的 elapse/transit/wait/sync/idle/step/group/type）
  2. `communication.json`（per-step 快照，字段同上）
  3. trace `Communication` 进程的 hcom 事件（仅 elapse + wait 下界，低置信度）
- `communication_matrix.json`：algo（键 `algo@group`）、`src-dst` 的 size/transit/bandwidth。
- `--peers`：其他 rank 的 capture 目录（显式传入，不自动扫描兄弟目录）。
- `--align-json`：T5-7 对齐输出（可选）；支持 `offsets/ranks/rank_offsets` 映射。
- `--free-windows-json`：T5-0 窗口（可选，仅做 op ∩ Free 标注，不统计 Free 占比）。

## 工作流

```bash
python3 scripts/comm_bottleneck.py <capture> \
  [--rank N] [--peers DIR [DIR ...]] [--align-json align.json] \
  [--free-windows-json free_windows.json] \
  --json comm.json --out-html comm.html \
  [--min-elapse-ms 0.05] [--wait-ratio 0.5] [--transit-ratio 0.3] \
  [--skew-tol-us 100] [--top 20]
```

脚本直接打印 Markdown 摘要；`--json` 与 `--out-html` 可选，至少保留其一。

## 口径（冻结）

1. **wait / transit / sync / idle** 直接取采集值；`elapse ≈ wait + transit + idle`，
   **sync 是 wait 的子集**，两者不能相加。trace 来源未采到 transit/sync 时保留为 `null`
   （未知），汇总不把未知项当 0。
2. **暴露等待**：已知等待子区间时按 `wait ∩ op \ Computing` 精确计算；只有 op 级汇总时给
   `[max(0, wait - op ∩ Computing), wait]` 上下界，分类用下界、展示保留上界；
   `exposed_ratio = exposed_wait / elapse`。缺少 OA Computing 时暴露等待不可判定
   （`null`），**不把全部 wait 当成暴露**。Top-N 按暴露等待下界排序。
3. **重叠率** `overlap_ratio = (op 区间 ∩ OA Computing) / elapse`；op 区间为
   `[start_timestamp, start_timestamp + elapse]`。缺少 OA Computing 时 `overlap_ratio=null`，
   不参与 `overlap_low` 判定。
4. **归类优先级**：`skew`（多 rank start skew > `--skew-tol-us` 且对齐可信）→ `wait`
   （exposed_ratio 已知且 ≥ `--wait-ratio`）→ `transit`（transit_ratio 已知且 ≥
   `--transit-ratio`）→ `overlap_low`（overlap_ratio < 0.2 且 elapse ≥ `--min-elapse-ms`）
   → `normal`。
5. **多 rank 对齐**：
   - `--align-json` 优先；
   - 否则用各 rank `ProfilerStep` 起点差的 **MAD 剔除中位数**；残差 ≤50µs 为 high、≤200µs 为 medium，
     否则 low（skew 仅作参考，不参与主分类/告警）；
   - skew 定义：`start_skew = max(start_adj) - min(start_adj)`，`start_adj = start + offset`；
     `end_skew` 同理；`straggler_rank` 取最晚 start 的 rank；
   - 按 `(op_name, step)` 复合键配对，同名 op 跨 step 保留为多条，不按名字去重。
6. **单 rank**：`multi_rank=unsupported`，只做单 rank 分解，不输出 skew。
7. **证据**：每个 op 带 source、overlap、matrix、rank_skew 证据；缺失字段为 `null`，不伪造。

## 输出

- JSON（7.5 契约子集）：`skill`、`schema_version`、`inputs`、`steps`、`free_windows`、
  `comm_windows`、`rank_skew`、`comm_summary`、`findings`、`summary`、`data_quality`。
- `comm_windows[*]`：op 名、step、group、type、algo、start、elapse/transit/wait/sync/idle、
  `wait_ratio/transit_ratio/sync_ratio/exposed_ratio/overlap_ratio`、`exposed_wait_us`、
  `exposed_wait_upper_us/exposed_upper_ratio/exposed_basis`（未知字段为 `null`）、
  `size_mb/bandwidth_gbps/transport`、`free_window_ids/free_overlap_us`、
  `bottleneck`、`rank_skew`（紧凑）、`evidence`、`confidence`。
- `rank_skew[*]`：per-rank start/end/wait、`start_skew_us/end_skew_us/wait_skew_us`、
  `straggler_rank`、`alignment`。
- `comm_summary`：op 数/总 elapse、wait/exposed/transit/sync 总量、按瓶颈分布、group/algo、
  Top-N（按暴露等待/传输/skew）、`matrix_matched`。

## 降级路径（始终产出报告）

| 缺失 | 行为 |
|---|---|
| 无 `CommAnalyzerTime` | 用 `communication.json`，置信度 medium |
| 无 db 且无 json | 用 trace hcom 事件，仅 elapse + wait 下界，置信度 low |
| 三者都无 | `unsupported` 空报告 + high finding，退出码 0 |
| 无矩阵 | algo/size/带宽留空 + low finding |
| 单 rank / 无 peers | `multi_rank=unsupported`，不输出 skew |
| 无 `--align-json` | 用 step 锚点；无法对齐的 rank 跳过 skew 并标注 |
| trace 缺 `Communication` 进程元数据 | 按事件名匹配 hcom 并降级说明，可能重复计数；`Notify_Wait` 不可归属，wait 记 `null`（不按 0） |
| 无 OA Computing | `overlap_ratio`/暴露等待为 `null`，不参与 wait/overlap_low 判定 |
| `--rank` 与所选 capture 不一致 / 多 rank 目录无请求 rank | 错误信息 + 退出码 3 |
| 输入不可读 | 错误信息 + 退出码 3 |

## 限制

- `communication_matrix.json` 只覆盖部分 op（实测 17/396），未匹配 op 的 algo/size/带宽为空属正常。
- `sync` 是 `wait` 的子集，报告同时给出但不可相加。
- Free 标注仅在 `--free-windows-json` 提供且时间重叠时输出；通信 busy 通常不与 Free 重叠，
  空标注不代表异常。
- 多 rank 依赖同名 op 配对；名称不一致的 op 不参与 skew（不猜测配对）。
- 不做通信优化建议的参数级推导；只给窗口与证据。

## 与其他 T5 skill 的关系

- 与 T5-4 是“先归类、再通信专项”的关系；Free 占比归 T5-4。
- 可**可选**读取 T5-0 窗口、T5-7 对齐结果；缺失时自行处理，不 import 代码。

## 开发校验

```bash
python3 -m unittest tests.test_comm_bottleneck -v
```
