# 通信指标与判定口径（T5-8）

冻结 T5-8 的数据来源、公式、阈值、多 rank 对齐与证据要求。

## 1. 数据来源

| 优先级 | 来源 | 字段 | 置信度 |
|---|---|---|---|
| 1 | `analysis.db:CommAnalyzerTime` | hccl_op_name / group_name / start_timestamp(µs) / elapse_time(ms) / transit_time / wait_time / synchronization_time / idle_time / step / type | high |
| 2 | `communication.json`（per-step） | `Communication Time Info` 同名毫秒字段，key 形如 `op@group` | medium |
| 3 | trace `Communication` 进程 hcom 事件 | elapse=dur；wait=与 `Notify_Wait` 的重叠（下界，仅当进程元数据可归属时）；transit/sync **未知（null）**；缺 `Communication` 进程元数据时 wait 也是 null | low |

- `communication.json` 的 key 含 `@group`，统一归一化为 `op_name` + `group`。
- trace 来源必须按**进程归属**取事件：只有 `Communication` 进程内的 hcom/AllReduce/AllGather
  才计入，避免 Python 侧框架包装事件与 hcom 事件重叠导致同一段通信/等待被累计两次。
  缺少 `process_name` 元数据时按事件名匹配并显式降级说明。
- 同一 `op_name` 在不同 `step` 出现时按 `(op_name, step)` 复合键保留，不得按名字去重坍缩。
- `communication_matrix.json`：键 `algo@group`，`src-dst` 项含 `Transit Size(MB)` /
  `Transit Time(ms)` / `Bandwidth(GB/s)` / `Op Name`；按 `Op Name` 聚合：size/transit 求和，
  `bandwidth = size_mb / transit_ms`（MB/ms = GB/s）。
- 实测矩阵只覆盖部分 op（17/396），未匹配留空。

## 2. 指标公式

```
wait_ratio    = wait_ms / elapse_ms
transit_ratio = transit_ms / elapse_ms       # transit_ms 未知时为 null
sync_ratio    = sync_ms / elapse_ms          # sync ⊆ wait；未知时为 null
idle_ratio    = idle_ms / elapse_ms
op_interval   = [start_timestamp, start_timestamp + elapse]
overlap_us    = op_interval ∩ OA Computing
overlap_ratio = overlap_us / elapse_us
exposed_wait  = wait ∩ op_interval \ OA Computing
exposed_ratio = exposed_wait / elapse_us
```

- `wait ≈ sync + 其它等待`；`elapse ≈ wait + transit + idle`。`sync` 不能与 `wait` 相加。
- `exposed_wait` 是行动依据：与计算重叠的 wait 已经被隐藏，不应优先优化。
- **暴露等待的估计优先级**：
  1. 已知等待子区间（trace `Notify_Wait`）时，用 `wait ∩ op` 与 Computing 求交，得到精确值
     `exposed_basis="wait_interval∩computing"`。
  2. 只有 op 级汇总（db/json）时给上下界：
     `lower = max(0, wait_us - overlap_us)`，`upper = wait_us`，
     `exposed_basis="aggregate_bounds"`；分类用于判定的值取 `lower`，同时保留 `upper`
     与 `exposed_upper_ratio`，排序/展示保留这份不确定性。
  3. 无 OA Computing 数据时 `overlap_ratio=null`、`exposed_wait=null`、`exposed_ratio=null`
     （`exposed_basis="unknown_no_computing"`），**不把暴露等待强行按 0 重叠计算**，
     也不判定 `wait`/`overlap_low`。
- trace 来源未采到 transit/sync 时保留为 `null`，汇总的 `total_transit_ms/total_sync_ms`
  在有任一未知项时为 `null`，报告中显示“未知”。

## 3. 归类优先级

| 优先级 | bottleneck | 条件 |
|---|---|---|
| 1 | `skew` | 多 rank `start_skew_us > --skew-tol-us`（默认 100µs）且对齐质量为 high/medium |
| 2 | `wait` | `exposed_ratio` 已知且 `≥ --wait-ratio`（默认 0.5） |
| 3 | `transit` | `transit_ratio` 已知且 `≥ --transit-ratio`（默认 0.3） |
| 4 | `overlap_low` | `overlap_ratio < 0.2` 且 `elapse ≥ --min-elapse-ms`（默认 0.05ms） |
| 5 | `normal` | 其它（含与计算充分重叠的 wait、exposed 不可判定） |

`sync` 是高 `sync_ratio` 的说明字段，不单独作为主类；`sync_ratio` 接近 1 时仍按 exposed wait 判定。
对齐质量为 `low` 时，skew 测量值只用于参考展示，不参与主瓶颈分类和 straggler 告警。

## 4. 多 rank 对齐与 skew

1. `--align-json` 优先：支持
   `{"offsets": {"0": 1.2, "1": -0.3}}`、`{"ranks": [{"rank":0,"offset_us":...}]}` 等映射形式；
   若主 rank 也有 offset，peer offset 先减去主 rank offset。
2. 否则用 **step 锚点**：各 rank `ProfilerStep#N` 起点（µs）差值，取 MAD 剔除后的中位数：
   - 残差 ≤50µs → `high`；≤200µs → `medium`；否则 `low`；
   - 样本 <2 个 step → `low`。
3. skew：

```
start_adj = start_us + offset_us
end_adj   = start_adj + elapse_ms*1000
start_skew_us = max(start_adj) - min(start_adj)
end_skew_us   = max(end_adj)   - min(end_adj)
wait_skew_us  = (max(wait_ms) - min(wait_ms)) * 1000
straggler_rank = argmax(start_adj)  # 起得最晚的 rank
```

- 只用**同名 op 且同 step** 配对（`(hccl_op_name, step)` 完全一致）；名称不一致不猜。
- 对齐 `low` 时 skew 仅作参考：保留测量值，但不用于主瓶颈分类与 straggler 告警。
- `--rank N` 必须与最终选中 capture 的 `profiler_info.rank_id` 一致；多 rank 目录找不到
  请求 rank 时明确报错退出（退出码 3），不把其它 rank 数据标成请求 rank。

## 5. 阈值与可配置项

| 参数 | 默认 | 说明 |
|---|---|---|
| `--wait-ratio` | 0.5 | exposed wait 占 elapse 的比例下限 |
| `--transit-ratio` | 0.3 | transit 占 elapse 的比例下限 |
| `--skew-tol-us` | 100 | start skew 判定阈值 |
| `--min-elapse-ms` | 0.05 | 参与 overlap_low 判定的最小 op 时长 |
| `overlap_ratio` | 0.2 | overlap_low 的重叠率上限（固定） |

## 6. 真实数据观察（Qwen3-30B vLLM，rank0+rank1）

- 396 个 collective op（allReduce/allGather），单 group；两 rank op 名 396/396 完全一致。
- 总 elapse 14.156ms，wait 14.057ms，**暴露等待 13.198ms（93.2%）**，transit 仅 0.029ms。
- 最大暴露等待：`hcom_allReduce__503_0_1` 1.366ms（rank skew 1.13ms，straggler=rank1）。
- 大多数 op 等待远大于传输 → 瓶颈以“等 peer/负载不均”为主，而非带宽。
- 矩阵仅覆盖 17/396 op，algo 以 allreduce-top1/bottom1/middle 为主。

## 7. 非目标

- 不输出 Free 五类占比（T5-4）。
- 不做 H2D/下发/AICPU（T5-9/10/11）、不做因果链（T5-13）。
- 不推断“应该优化哪个 kernel/参数”，只给通信窗口、证据与 Top-N。
