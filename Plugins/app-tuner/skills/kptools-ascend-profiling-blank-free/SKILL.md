---
name: kptools-ascend-profiling-blank-free
description: |
  T5-6：判定 Ascend/torch_npu profiling 的空白 Free 窗口——窗口内既无 kernel 也无 host 事件/栈——
  属于真空闲、采样缺口、时钟偏移还是侧车缺失，输出 blank_type、证据与置信度；证据不足输出 unknown。
  当用户问“这个空闲窗口是真的空闲吗 / 空白 Free 是采样丢了还是时钟偏了 / 为什么窗口里没有任何事件 /
  Free 里没数据是不是侧车缺失 / 有多少空白空闲”时使用。
  Free 窗口列表走 kptools-ascend-profiling-free-windows；五类归类走 free-classify；
  时间轴对齐残差走 timeline-align；因果链走 free-causal-chain；通信/H2D/下发/AICPU 细节分别走
  comm/h2d/dispatch/aicpu-bottleneck；两份 trace 对比走 kptools-ascend-profiling-compare-hub。
  缺侧车或 trace 时降级并标注置信度，不静默失败，也不推断“在等通信/输入”。
---

# 空白 Free 窗口判定（T5-6）

## 适用范围

- 只处理**空白 Free 窗口**：窗口内既无 kernel（AI Core / AIV / MIX / AICPU / memcpy / 通信），
  也无 host 事件/栈（Python/ATen/CANN API + 栈帧）。
- 同步/控制任务（`EVENT_*`、`NOTIFY_*`、`MEM_*`、`*_SQE`、`NOP`）**不算证据**，不影响空白判定。
- 输出空白类型、证据、置信度；不做因果推断（不得写“在等通信/输入”），不做 Free 五类归类。
- 非空白窗口只输出 `is_blank=false`，`blank_type=null`。

## 输入

- capture 目录、`ASCEND_PROFILER_OUTPUT`、或裸 `trace_view.json`。
- `--free-windows-json`：T5-0 输出（可选，推荐）；缺失/非法/时间不重叠时按 T5-0 口径本地推导。
- `--align-json`：T5-7 对齐输出（可选）；读取 `offset_us / residual_us / confidence`。
- 侧车：`ascend_pytorch_profiler_*.db`（`SESSION_TIME_INFO`、`STEP_TIME`、`TASK`、
  `PYTORCH_API`/`CANN_API`、`COMPUTE_TASK_INFO`/`COMMUNICATION_TASK_INFO`）、
  `profiler_info_*.json`（session/采样配置/rank）、`analysis.db`（可选）。

## 工作流

```bash
python3 scripts/blank_free.py <capture> \
  [--free-windows-json free_windows.json] [--align-json align.json] \
  --json blank.json --out-html blank.html \
  [--rank N] [--device N] [--stream N] \
  [--min-free-us 0] [--clock-tol-us 5] [--blank-warn-pct 5] [--top 20]
```

脚本直接打印 Markdown 摘要；`--json` 与 `--out-html` 可选，至少保留其一。

## 口径（冻结）

1. **空白定义**：window 内 kernel 覆盖率 = 0 且 host 覆盖率 = 0；控制/同步任务不参与覆盖计算。
2. **覆盖来源**：trace 事件、db `TASK`（仅 kernel 类与 `COMPUTE/COMMUNICATION_TASK_INFO` 关联任务）、
   db `PYTORCH_API`/`CANN_API`、step 边界、`SESSION_TIME_INFO`。
3. **偏移估计**：优先 `--align-json`；否则用 `ProfilerStep` 起点与 db `STEP_TIME` 的差值（step 锚点），
   离散度 >100µs 视为不可用；再退到 `Node.launch` 与设备 kernel 的配对中位数（≥20 样本且 p10-p90
   ≤200µs 才采用）。
4. **判定优先级**：
   - `sidecar_missing`：无 db 且无 `profiler_info`，无法核对覆盖；
   - `sampling_gap`：窗口在 session 之外、step 之外、trace 事件范围之外，或 db 有事件而 trace 无事件
     且偏移在阈值内；
   - `clock_offset`：db 有事件，且估计偏移超过 `--clock-tol-us`（默认 5µs）；
   - `vacuum_idle`：覆盖完整，trace 与 db 均无 kernel/host 事件；
   - `unknown`：证据不足或冲突。
5. **禁止**：不得把“空白”解释成等待通信/输入；不得用控制任务覆盖来否定空白。
6. **证据**：每个空白窗口带 `blank_evidence`（文件/表/字段/数值）与 `coverage`
   （kernel/host/db_kernel/db_host/in_session/in_steps）。

## 输出

- JSON（7.5 契约子集）：`skill`、`schema_version`、`inputs`、`steps`、`free_windows`、
  `blank_summary`、`findings`、`summary`、`data_quality`。
- 每个窗口新增：`is_blank`（`true/false/null`）、`blank_type`、`blank_label`、`blank_cause`、
  `blank_evidence`、`blank_confidence`、`blank_subtype`、`coverage`。
- `blank_summary`：空白窗口数/总时长/占 Free 比例、按类型分布、最大空白窗口、Top-N。
- 无 trace 时 `is_blank=null`、`blank_type=unknown`，summary 明确“无法判定”。

## 降级路径（始终产出报告）

| 缺失 | 行为 |
|---|---|
| 无 `--free-windows-json` / 非法 / 不重叠 | 本地按 T5-0 口径推导窗口 |
| 无 profiler db 且无 profiler_info | 空白窗口标 `sidecar_missing`，置信度 low |
| 无 db（有 profiler_info） | 用 step/trace 覆盖判定，置信度最高 medium |
| 无 trace 事件 | 所有窗口 `is_blank=null` / `unknown` + high finding，退出码 0 |
| 无对齐数据且 step 锚点不可用 | 偏移置 `unknown`；db 有事件时空白标 `unknown`，不猜 |
| 无 Free 窗口 | 空报告 + high finding，退出码 0 |
| 输入不可读 | 错误信息 + 退出码 3 |

## 限制

- 空白判定依赖 trace/db 的完整性；两者都缺时只能 `sidecar_missing`/`unknown`。
- `--stream` 只影响窗口推导；kernel 覆盖按窗口的 `device_wide/stream` 选择，host 覆盖始终 device-wide。
- 不分析空白窗口内“应该有什么工作”，也不做通信/拷贝/下发归因。
- 多 rank 需逐 rank capture。

## 与其他 T5 skill 的关系

- 可**可选**读取 T5-0 窗口与 T5-7 对齐结果；缺失时自行推导，不 import 代码。
- T5-4 的 `else/blank_idle` 是粗分类；本 skill 是空白判定的权威来源，后续可由 T5-4 可选消费。

## 开发校验

```bash
python3 -m unittest tests.test_blank_free -v
```
