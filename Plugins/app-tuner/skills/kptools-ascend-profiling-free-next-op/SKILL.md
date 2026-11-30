---
name: kptools-ascend-profiling-free-next-op
description: |
  T5-2：给定 Free 窗口，找窗口结束之后第一个 Computing 算子，输出算子名、op type、耗时、
  stream、step，以及“Free 结束 → 该算子开始”的 gap；若可唯一配对，再补一跳依赖源
  （另一个 Computing 算子）。Free 窗口只作时间锚点，前后 Computing 算子不要求在窗口内、
  也不要求与窗口相邻。
  当用户问“这个空闲窗口后面是哪个算子 / 下一个 Computing 算子是什么 / 空闲结束后多久才开始
  计算 / 后一个 kernel 是哪个 / 算子之间隔了多久”时使用。
  窗口列表走 kptools-ascend-profiling-free-windows；前一个算子走 free-prev-op；
  Free 归类/占比走 kptools-ascend-profiling-compare-free / free-classify；
  空白 Free 判定走 blank-free；因果链/关键路径走 free-causal-chain；
  两份 trace 对比走 kptools-ascend-profiling-compare-hub。
  缺 Free 窗口输入、无 Overlap Analysis 或无 Computing 数据时自行推导或降级并标注置信度，不静默失败。
---

# Free 后序 Computing 算子（T5-2）

## 适用范围

- 只找 **Computing 算子**：优先取 Overlap Analysis 的 `Computing` / db `OVERLAP_ANALYSIS(COMPUTE)`
  区间与设备 kernel 的交集；`memcpy`、通信、同步任务**不参与** next_op 候选，也不进入输出。
- 每个 Free 窗口输出一个 `next_op` + `next_gap`；找不到时显式 `null + reason`，不猜测。
- 可选补一跳：若该算子被同步原语阻塞，且能**唯一配对**到触发它的记录方，则输出
  `dep_source_op`（另一个 Computing 算子）；配不上则 `unknown`。同步/通信事件只在内部配对，
  不作为算子、不作为原因输出。
- 不做：上一算子（T5-1）、Free 归类/占比（T5-4）、空白 Free（T5-6）、时间轴对齐（T5-7）、
  通信/H2D/下发/AICPU 瓶颈归因（T5-8~T5-11）、多跳因果链（T5-13）、两份对比（compare-hub）。

## 输入

- capture 目录、`ASCEND_PROFILER_OUTPUT`、或裸 `trace_view.json`。
- `--free-windows-json`：T5-0 输出（可选，推荐）。合法的空 `free_windows` 列表按零窗口保留，
  不重新推导；读不到、与当前 capture 时间范围不重叠或格式
  非法时，按 T5-0 冻结口径本地推导（db `OVERLAP_ANALYSIS(FREE)` → trace Overlap Analysis →
  设备 busy 补集）。
- Computing 来源优先级：db `OVERLAP_ANALYSIS(COMPUTE)` → trace `Overlap Analysis:Computing`
  → 与 `kernel_details.csv` / 设备任务求交；无 OA 时按 Task Type/kernel 名称推断并降级。
- 可选侧车：`kernel_details.csv`（算子名/shape/Stream/Step）、`task_time.csv`（兜底）、
  `analysis.db`（StepTraceTime 仅用于 step 兜底）。

## 工作流

```bash
python3 scripts/free_next_op.py <capture> \
  [--free-windows-json free_windows.json] \
  --json next_op.json --out-html next_op.html \
  [--rank N] [--device N] [--stream N] \
  [--match-tol-us 2] [--min-free-us 0] [--top 20]
```

脚本直接打印 Markdown 摘要；`--json` 与 `--out-html` 可选，至少保留其一。

## 口径（冻结）

1. **候选**：只看 Computing。`memcpy`/通信/同步任务即使紧跟窗口也不选。
2. **选择**：按时间向后取 `start_ns >= window.end_ns - tol` 的第一个 Computing 算子。
   中间隔着哪些忙碌窗口不参与判断；不要求相邻，不要求在窗口内。
3. **gap**：`next_gap_ns = max(0, next_op.start_ns - window.end_ns)`，包含中间所有其他窗口，
   不拆分、不归因；内部整数纳秒，`*_us` 仅展示。
4. **device-wide vs stream**：`device_wide=true` 的窗口跨所有 stream 取时间最近者；
   `device_wide=false` 只看窗口的 `stream`。
5. **并列裁决（确定性）**：`start` 小 → `end` 小 → `name` 字典序 → stream 小。
6. **step 关系**：同 step 标 `same_step`；无 step 标 `unknown_step`；跨 step 仍输出并标
   `cross_step`（Preparing/step 边界窗口需要）。
7. **依赖一跳**：仅当满足全部条件才输出 `dep_source_op`：
   - next_op 同流前驱在窗口内结束，且结束时刻与 next_op 开始对齐（±`--match-tol-us`）；
   - 该前驱带 `connection_id`，且该 id 在设备任务中**只被 2 个任务使用**（wait + record）；
   - 对应的 record 前驱任务能唯一匹配到一个 Computing 算子。
   共享 model 级 `connection_id`（大量任务共用）一律 `unknown`，不把时间相邻当因果。
8. **证据**：每个结论带文件/字段；不编造算子名、shape 或原因。

## 输出

- JSON（7.5 契约子集）：`skill`、`schema_version`、`inputs`、`steps`、`free_windows`、
  `findings`、`summary`、`data_quality`。
- 每个窗口：保留 T5-0 字段（`id/step/start/end/stream/device_wide/evidence/confidence`），新增
  `next_op`、`next_gap_ns/us`、`next_relation`、`next_confidence`、`next_reason`、
  `dependency`、`dep_source_op`。
- `next_op`：`id/name/op_type/kind/stream/step/start/end/duration/task_id/source/matched`。
- `dependency`：`type`（`computing_wait|none|unknown`）、`source_op_id`、`matched_by`、`reason`、
  `confidence`、`evidence`；`dep_source_op` 为对应的 Computing 算子（无则 `null`）。
- HTML/Markdown：间隔 Top-N、覆盖率、依赖解析率、降级说明。

## 降级路径（始终产出报告）

| 缺失 | 行为 |
|---|---|
| 无 `--free-windows-json` / 非法 / 时间不重叠 | 本地按 T5-0 口径推导窗口，`windows_from_external=false` |
| 无 Overlap Analysis / db COMPUTE | 按 Task Type/kernel 名称推断 Computing；置信度压到 low |
| 无 `kernel_details.csv` | 用 trace 设备任务；算子名缺失时标 `Computing#n` |
| 无设备任务 | `dependency=unknown`，next_op 仍可按 OA 区间给出 |
| 无任何 Computing | `next_op` 全为 `null` + high finding，退出码 0（不静默失败） |
| 输入不可读 | 错误信息 + 退出码 3 |

## 限制

- 只回答“下一个 Computing 算子是谁、隔了多久”，不解释 gap 里发生了什么；通信/下发/拷贝类
  归因分别由 T5-8/T5-10/T5-9 负责。
- 共享 `connection_id` 的场景不做依赖推断：只报 `unknown`，避免把模型级 id 当因果。
- 多 rank 需逐 rank capture；`--rank` 先在所有来源（trace / 侧车目录）中查找请求 rank，
  找不到时明确报错退出，不静默交付其他 rank；跨 rank 合并不在本 skill 范围。
- 有 step 锚点时，设备 busy 补集按完整 step 区间计算，保留 step 两端空闲窗口。
- 与 T5-1 独立实现，公共窗口逻辑为复制并注明来源，不 import 其他 skill。

## 与其他 T5 skill 的关系

- 可**可选**读取 T5-0 的 `free_windows` 作为输入；读不到时自行推导，规则不变。
- `next_op` 与 T5-1 的 `prev_op` 不互相依赖；跨 skill 合并按 `window.id` 对齐。

## 开发校验

```bash
python3 -m unittest tests.test_free_next_op -v
```
