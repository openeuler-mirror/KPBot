---
name: kptools-ascend-profiling-free-prev-op
description: |
  T5-1：给定 Free 窗口，找窗口起点前最近完成的 Computing 算子（AI_CORE / AI_VECTOR_CORE /
  MIX_AIC / MIX_AIV / AI_CPU / DSA_SQE），输出算子名、op type、shape、耗时、stream、step、
  correlation，以及“算子结束→Free 起点”的 gap。
  当用户问“这个空闲窗口前面是哪个算子 / 前一个 kernel 是什么 / 前面算子结束多久后才空闲”时使用。
  Free 窗口列表走 kptools-ascend-profiling-free-windows（T5-0）；空闲后第一个算子与依赖边
  走 free-next-op（T5-2，同批交付）；Free 归类/占比走 kptools-ascend-profiling-compare-free。
---

# Free 前序 Computing 算子（T5-1）

## 适用范围

- 只找 **Computing 类算子**：`AI_CORE / AI_VECTOR_CORE / MIX_AIC / MIX_AIV / AI_CPU / DSA_SQE`。
  通信（hcom/Communication）与拷贝（SDMA/PCIE/Memcpy）**不参与** prev_op 选择。
- 每个窗口输出一个 `prev_op` + `gap`；找不到时显式 `null + reason`，不猜测。
- 不解释“为什么下一个算子没有更早开始”（T5-2），不做 Free 归类（T5-4），不做两份对比。

## 输入

- capture 目录、`ASCEND_PROFILER_OUTPUT`、或裸 `trace_view.json`。
- `--free-windows-json`：T5-0 输出（可选，推荐）。读不到或与当前 capture 不匹配时按 T5-0
  冻结口径本地推导（db `OVERLAP_ANALYSIS(FREE)` → trace Overlap Analysis → 设备 busy 补集）。
- 算子来源优先级：`trace_view.json` 设备事件 → `kernel_details.csv` → `task_time.csv`；
  shape/op_type/Step Id 始终尝试用 `kernel_details.csv` 按 `(Stream ID, Start Time)` 富化。
- 可选 db `TASK`：按 `(streamId, taskId, startNs)` 补充缺失的 `connection_id`；不作为主路径。

## 依赖与权限

- 依赖：Python 3 标准库（`argparse/bisect/csv/html/json/re/sqlite3/pathlib`），无需安装第三方包。
- 权限：只读 capture 文件（trace/csv/db）；不访问设备、不采集、不修改输入。
- 写入：仅写 `--json` / `--out-html` 指定的路径（建议写到已被 `.gitignore` 忽略的 `output/`）。

## 工作流

```bash
python3 scripts/prev_op.py <capture> \
  [--free-windows-json free_windows.json] \
  --json prev_op.json --out-html prev_op.html \
  [--rank N] [--device N] [--stream N] [--top 20]
```

脚本直接打印 Markdown 摘要；`--json` 与 `--out-html` 可选，至少保留其一。
`--stream/--device` 只影响本地推导窗口；消费 `--free-windows-json` 时以窗口自带的
`stream/device_wide` 为准（`--rank` 仍用于选择 capture）。

## 口径（冻结）

1. **候选**：`end_ns <= window.start_ns`（严格）。窗口起点仍在跑的算子不算“已完成”，
   不进入候选；没有候选时 `prev_op=null`。
2. **设备级 vs 单 stream**：`device_wide=true` 的窗口跨所有 stream 取 `end` 最大者；
   `device_wide=false` 只看窗口的 `stream`。
3. **step 优先**：先在同 step 内找；同 step 无候选时才取上一 step 的算子并标
   `prev_relation=cross_step`；窗口/算子无 step 时标 `unknown_step`。跨 step 仍输出（Preparing 窗口需要）。
4. **并列裁决**（确定性）：`end` 最大 → `start` 最大（更贴近窗口）→ stream 小 → task_id 小。
5. **gap**：`prev_gap_ns = window.start_ns - prev.end_ns`，内部整数纳秒，`*_us` 仅展示。
6. **shape**：`kernel_details.csv` 按 `(stream, start_ns)` 精确对齐后填入；缺失则留空，
   不伪造。trace 的 `connection_id / Model Id / Task Id` 原样保留。

## 输出

- JSON（7.5 契约子集）：`skill`、`schema_version`、`inputs`、`steps`、`free_windows`、
  `findings`、`summary`、`data_quality`。
- 每个窗口：保留 T5-0 字段（`id/step/start/end/stream/device_wide/evidence/confidence`），新增
  `prev_op`、`prev_gap_ns/us`、`prev_relation`、`prev_confidence`、`prev_reason`。
  `confidence` 仍表示窗口推导置信度；本 skill 的归因置信度写在 `prev_confidence`，两者不互相覆盖。
- `prev_op`：`name/op_type/task_type/kind/stream/device/step/start/end/duration/task_id/
  connection_id/model_id/shape/op_state/evidence`，`kind` 恒为 `compute`。
- `data_quality`：`window_source/windows_from/step_source/op_source/shape_source`、计数
  （`prev_found/same_step/cross_step/unknown_step/no_prev/shape_missing`）与 `confidence`。
- Markdown：指标表、Top gap、无前序窗口、降级说明；HTML：时间轴 + Top gap 表 + 降级说明。

## 输出一致性

- 同一 capture 下，trace 路径与仅 CSV 路径（`kernel_details.csv` + db `STEP_TIME`）逐窗口对比，
  prev 名称/起止/stream 应一致；不一致时以 trace 为准并在 `degraded` 说明。
- 已用 3447 窗口样本核对：两条路径 0 差异；对 3447 个窗口暴力枚举复核 0 不一致。

## 降级路径（始终产出报告）

| 缺失 | 行为 |
|---|---|
| 无 `--free-windows-json` | 本地按 T5-0 口径推导窗口，`windows_from=self_derived` |
| JSON 与 capture 不匹配 | 忽略 JSON、写 `degraded`、本地重推（不混用两份数据） |
| trace 不可用（如 LFS 指针） | 退 `kernel_details.csv` / `task_time.csv`，`op_source` 标注，置信度 ≤ medium |
| 无 shape | `prev_op` 照出，shape 字段缺省，计 `shape_missing` |
| 无 step | `step=null`、`prev_relation=unknown_step`、置信度 low |
| 窗口前无 Computing 算子 | `prev_op=null + reason`（`no_completed_compute_op` / `no_compute_on_stream` / `no_compute_op`） |
| 输入不可读 | 错误信息 + 退出码 3 |
| 正常（含降级） | 退出码 0；降级原因写入 `data_quality.degraded` |

## 限制

- 只看 Computing 算子；通信/拷贝的等待与重叠归 T5-8/T5-9。
- 不判断因果：`prev_op` 与 Free 的关系只由时间和 step 归属给出，依赖边由 T5-2 分析。
- 多 rank 需逐 rank capture；`--rank` 对所有输入形式生效，找不到请求 rank 时明确报错退出
  （退出码 3），无法核实 rank 时写入 `degraded` 并报告实际上使用的 rank。
- 多设备（`kernel_details.csv` 的 `Device_id` 多于一个）时，窗口 `device` 已知才按设备过滤候选；
  窗口未标注 device 时标明前序算子归属缺证，不把其他设备算子静默当作本设备前驱。
- 本地推导窗口的 `is_preparing` 按 step 起点与首个 busy 任务判定（step 起点到首个任务为 Preparing）。

## 与其他 T5 skill 的关系

- T5-0 的 `free_windows` 为可选加速输入；读不到时本 skill 自行推导，规则不变。
- T5-2 复用本 skill 的窗口与算子索引思路，但独立实现；不 import 未合入 skill。

## 开发校验

```bash
python3 -m unittest tests.test_free_prev_op -v
```
