---
name: kptools-ascend-profiling-free-window-stats
description: |
  T5-12：Free 窗口集合统计画像——时长分布/分位数（p50/p95/p99）、log 直方图、ACF 周期、
  时长聚类、Top-N、Pareto/Gini，并按 free-classify 的五分类（下发/通信/H2D/AICPU/else）分组。
  当用户问“Free 时长分布什么样 / p95/p99 多少 / 长短窗口各占多少 / 有没有周期性 /
  按五分类分别统计 / Pareto 集中度 / 哪些窗口最长”时使用。
  五分类标签来自 free-classify（free_class），本 skill 不重新分类；
  Free 窗口列表走 free-windows；空白 Free 判定走 blank-free；通信/H2D/下发/AICPU 细节分别走
  comm/h2d/dispatch/aicpu-bottleneck；两份 trace 对比走 compare-hub。
  缺标签时归为 unlabeled 并给出 finding，不静默失败。
---

# Free 窗口统计画像（T5-12）

## 适用范围

- 只对 Free 窗口集合做统计：分位数、直方图、ACF 周期、聚类、Top-N、Pareto/Gini。
- **按五分类分组**：`dispatch/comm/h2d/aicpu/else`；标签来自 T5-4 的 `free_class`，
  本 skill **不重新分类**；缺标签的窗口归 `unlabeled`。
- **不重新定义窗口**：优先读取 `--free-windows-json`；缺失时按 T5-0 冻结口径本地推导（只读回退）。
- 不做：五类占比归因（T5-4）、空白 Free 细分（T5-6）、通信/H2D/下发/AICPU 专项、两份对比。

## 输入

- capture 目录、`ASCEND_PROFILER_OUTPUT`、或裸 `trace_view.json`；`--rank N` 对最终选中的
  capture 校验 profiler_info 的 `rank_id`：不一致时报错退出 3，无法核实时在报告中单独说明。
- `--free-windows-json`：T5-4 输出（推荐，含 `free_class`）或 T5-0 窗口；缺失时本地推导。
  窗口元素加载器只接受以下**字段组合**（二选一），时长由加载器自行计算：
  - `start_ns` + `end_ns`（纳秒，整数或可转 int 的值），或
  - `start_us` + `end_us`（微秒，数值）。
  可直接使用的最小窗口示例：
  ```json
  {"free_windows": [
      {"id": "free-0001", "step": 0, "start_ns": 4811000000, "end_ns": 4812500000,
       "stream": 1, "free_class": "kernel_gap", "phase": "decode"}
  ]}
  ```
  `id` 缺省时按序生成 `free-0001...`；`step`/`stream`/`device`/`free_class`/`phase` 可选。
- `--phase-json`：可选，`{"0":"prefill","1":"decode"}` 或 `{"steps":{...}}`。
- 同时给 `--free-windows-json` 与 `--device/--stream` 时，按窗口标注的
  `stream`/`device` 过滤外部窗口（未标注的 device-wide 窗口保留）；全部窗口无标注时
  明确降级为全量统计并在报告中说明。

## 工作流

```bash
python3 scripts/free_window_stats.py <capture> \
  [--free-windows-json fw.json] [--phase-json phase.json] \
  --json stats.json --out-html stats.html \
  [--rank N] [--device N] [--stream N] [--min-free-us 0] \
  [--bins 12] [--max-lag 50] [--clusters 3] [--top 20]
```

脚本直接打印 Markdown 摘要；`--json` 与 `--out-html` 可选，至少保留其一。

## 统计口径（冻结）

1. **分位数**：p25/p50/p75/p90/p95/p99/max，线性插值；同时给 mean/std/CV。
2. **直方图**：默认 log10 等距分箱（`--bins 12`），输出每箱区间/count/占比。
3. **Pareto**：duration 降序，Top-1/5/10/20/50/100 累计占比 + Gini。
4. **周期**：每 `(free_class, step)` 内对 duration 序列做去均值 ACF；
   `lag ≤ min(--max-lag, n/2)`，**跨 step 边界不作为 lag**；
   显著阈值 `max(0.2, 2/sqrt(n))`；输出 Top-3 lag/acf。
5. **聚类**：log10(duration) 的确定性 1D k-means（`--clusters 3`，分位初始化）；
   输出每簇数量/占比/区间/均值。
6. **分组**：overall + 五分类 + `unlabeled`；另给 by_step/by_stream/by_phase 简表。
7. **降级**：0 窗口 → 空报告 + finding；1 窗口 → 分位=原值、跳过周期、聚类退化；
   缺 `free_class` → `unlabeled` + finding。

## 输出

- JSON（7.5 契约子集）：`skill`、`schema_version`、`inputs`、`steps`、`free_windows`、
  `statistics`、`periodicity`、`top_windows`、`findings`、`summary`、`data_quality`。
- `statistics.overall`：describe + histogram + pareto + clusters。
- `statistics.by_class[]`：class/label + 同一套统计（含 pareto/clusters）。
- `statistics.by_step/by_stream/by_phase`：n/总时长/占比/p50/p95/max。
- `periodicity.by_class_step[]`：每类每 step 的 ACF 峰值与显著性。
- `top_windows[]`：id/class/step/stream/start/duration。

## 降级路径（始终产出报告）

| 缺失 | 行为 |
|---|---|
| 无 `--free-windows-json` / 非法 / 与 trace 无任何窗口相交 | 按 T5-0 口径本地推导，窗口标 `unlabeled`；部分相交时丢弃无交集窗口并说明 |
| 缺 `free_class` | 归 `unlabeled`，输出 finding，置信度 medium |
| 外部窗口与 `--device/--stream` 范围不符 | 按标注过滤并说明；无标注则明确降级全量统计 |
| 0 窗口（含 `--min-free-us` 筛空外部窗口） | 空统计 + high finding，退出码 0 |
| 1 窗口 | 分位=原值，跳过周期，聚类单簇，low finding |
| trace 解析失败但存在 db/task_time 侧车或外部窗口 | 降级统计，退出码 0，`data_quality.degraded` 说明 |
| 路径不存在 / trace 不可读且无任何侧车与 `--free-windows-json` | 错误信息 + 退出码 3 |
| `--rank` 与所选 capture 不一致 | 错误信息 + 退出码 3 |

## 限制

- 五分类统计依赖 T5-4 的标签；本 skill 不推断类别。
- ACF 是**窗口序号**上的自相关，lag 单位是窗口数，不是时间；不同 step 不拼接。
- 聚类是 1D log 时长聚类，只描述分布形态，不代表原因。
- 直方图使用 log 分箱；极小/极大窗口会造成稀疏箱，属正常。
- Pareto/Gini 只描述集中度，不做因果或优化建议。

## 与其他 T5 skill 的关系

- 与 T5-4 是“先分类、再统计”的关系；分类口径归 T5-4。
- 可**可选**读取 T5-0 窗口与 T5-4 标签；不 import 其他 skill。

## 开发校验

```bash
python3 -m unittest tests.test_free_window_stats -v
```
