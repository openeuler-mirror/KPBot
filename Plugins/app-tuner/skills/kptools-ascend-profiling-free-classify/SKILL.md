---
name: kptools-ascend-profiling-free-classify
description: |
  T5-4：把单份 Ascend/torch_npu profiling 的 Free 窗口归类为「下发 / 通信 / H2D / AICPU / else」
  五类，输出每类占比、时长分布、Top-N、Pareto 与 else 子原因。
  当用户问“这些空闲时间是下发、通信、H2D 还是 AICPU 造成的 / 每类 Free 占比多少 /
  Free 归类汇总 / else 都是什么 / 最大的一类瓶颈是什么”时使用。
  通信细节走 kptools-ascend-profiling-comm-bottleneck（同批 PR，合入前用
  kptools-ascend-profiling-analysis 承接）；H2D/D2H 走 kptools-ascend-profiling-compare-h2d-d2h；
  下发走 kptools-ascend-profiling-host-dispatch；两份 trace 对比走 kptools-ascend-profiling-compare-hub。
  其余 T5 兄弟（Free 窗口列表/后序算子/窗口集统计/空白 Free/AICPU）在仓库 master 中暂未提供，
  合入前统一用 kptools-ascend-profiling-analysis / -analysis-nostack 承接。
  缺 Free 窗口输入或无 Overlap Analysis 时自行推导或降级并标注置信度，不静默失败。
---

# Free 窗口五类归类（T5-4）

## 适用范围

- 把每个 Free 窗口归到一个主类：`dispatch`（下发）、`comm`（通信）、`h2d`、`aicpu`、`else`。
- 输出类级占比、窗口数、p50/p90/max、Top-N、Pareto、`else_reason` 分布和求和校验。
- 不做：单个瓶颈的窗口级细节（T5-8/9/10/11）、窗口集直方图/自相关/聚类（T5-12）、
  空白 Free 的细分判定（T5-6）、两份 trace 对比（compare-hub）。

## 输入

- capture 目录、`ASCEND_PROFILER_OUTPUT`、或裸 `trace_view.json`。
- `--free-windows-json`：T5-0 输出（可选，推荐）；读不到/非法/时间不重叠时按 T5-0 口径本地推导。
- 信号来源：trace `Overlap Analysis`/db `OVERLAP_ANALYSIS`（Computing/Communication/Free）、
  `Ascend Hardware` 设备任务（AI_CPU、同步、hcom、memcpy）、`Communication` 进程
  （Notify_Wait/Inter_Rank）、`Python`/`CANN` 主机事件（launch、H2D、graph replay、host 忙）、
  `kernel_details.csv`（Computing 算子定位与下发时序）。

## 工作流

```bash
python3 scripts/free_classify.py <capture> \
  [--free-windows-json free_windows.json] \
  --json classify.json --out-html classify.html \
  [--rank N] [--device N] [--stream N] \
  [--min-free-us 0] [--release-tol-us 2] \
  [--unknown-warn-pct 20] [--top 20]
```

脚本直接打印 Markdown 摘要；`--json` 与 `--out-html` 可选，至少保留其一。

## 口径（冻结）

1. **一个窗口一个主类**；多信号重叠时按优先级裁决：通信 → H2D → 下发 → AICPU → else。
2. **通信**：跨 rank/通信等待在窗口内结束并释放下一个算子，或窗口结束即进入通信窗口。
   通信等待覆盖率很高但跨越窗口、不释放下一算子的，不计为通信（避免全量误判）。
3. **H2D**：Host→Device 拷贝覆盖窗口 ≥50% 或在窗口内完成；D2H/D2D 归 `else`。
   仅在窗口内出现零散拷贝点、不构成主要占用的，不计为 H2D。
4. **下发**：下一算子的 host launch 未提前入队，且在窗口内/结束后 1ms 内下发；
   或 graph replay 覆盖 ≥30%；或窗口内存在显著 launch/enqueue 活动。已提前入队的算子在设备侧
   等待归 `else/scheduler_gap`。
5. **AICPU**：AICPU 任务（非跨 rank 等待部分）覆盖窗口 ≥50%。
6. **else**：其余窗口，`else_reason` 取 `host_busy | sync_wait | scheduler_gap | blank_idle | unknown`，
   只作审计，不改主类。
7. **阈值**：H2D/AICPU/sync/host 覆盖率 0.5，graph/launch 0.3，下发滞后 1000µs，释放容差 2µs；
   集中在脚本常量中，改口径需同步 `references/free-taxonomy.md` 与测试。
8. **证据**：每个窗口带 `class_evidence`（文件/字段/事件类型）和 `class_candidates`（各信号覆盖率），
   无法解释的 else 标 `unknown`，不允许默认归到某一类。

## 输出

- JSON（7.5 契约子集）：`skill`、`schema_version`、`inputs`、`steps`、`free_windows`、
  `classification`、`findings`、`summary`、`data_quality`。
- 每个窗口新增：`free_class`、`class_label`、`cause`、`class_evidence`、`class_confidence`、
  `class_candidates`、`else_reason`。
- `classification`：`classes[]`（窗口数/总时长/占比/p50/p90/max/Top）、`pareto[]`、
  `else_reasons[]`、`unknown{pct,warn}`、`sum_check`、`top_windows[]`。
- `sum_check`：类别时长之和必须与 Free 总量完全一致（整数纳秒），否则报告标注不可用。

## 降级路径（始终产出报告）

| 缺失 | 行为 |
|---|---|
| 无 `--free-windows-json` / 非法 / 不重叠 | 本地按 T5-0 口径推导窗口 |
| 无 Overlap Analysis / db 窗口 | 设备任务补集推导窗口，置信度降为 medium |
| 无 trace 事件 | 仅 db/csv 推导窗口，host/同步/拷贝信号缺失，归因受限并标注 |
| 无 Computing 算子 | 下发/调度时序不可判，相关窗口归 else/unknown，置信度 low |
| 无 Free 窗口 | 空报告 + high finding，退出码 0（不静默失败） |
| 输入不可读 | 错误信息 + 退出码 3 |

## 限制

- 五类口径是用户冻结的 T5-4 分类，不等同于计划 7.2 的 12 类枚举；映射关系见
  `references/free-taxonomy.md`。
- 只给主类与类级汇总；某类内部为什么慢（HCCL wait/transit、拷贝方向、下发阻塞点）由
  T5-8/9/10/11 回答。
- 不把共享 `connection_id` 或时间相邻当因果；下发判定基于 launch 时序与入队关系。
- `--stream` 只过滤设备任务（AICPU/H2D/同步），host 下发与通信等待仍是 device-wide；
  stream 级归因结论为粗粒度，报告会写入降级说明。
- 多 rank 需逐 rank capture；本 skill 不做跨 rank 汇总。

## 与其他 T5 skill 的关系

- 可**可选**读取 T5-0 的 `free_windows`；读不到时自行推导，规则不变。
- 与 T5-8/9/10/11 是“先归类、再专项”的关系；跨 skill 合并按 `window.id` 对齐。

## 开发校验

```bash
python3 -m unittest tests.test_free_classify -v
```
