---
name: kptools-ascend-profiling-free-host-stack
description: |
  T5-3：取与 Free 窗口重叠的 host 调用栈，按线程 / 函数 self / 调用路径 / 类别聚合，
  输出每窗口 top 栈、线程分布、syscall/锁/GIL/分配/HCCL/同步/前端等类别与覆盖度。
  当用户问“这段空闲时 host 在干什么 / Free 期间 CPU 花在哪些函数 / 锁等待还是同步等待 /
  空闲窗口的调用栈”时使用。
  栈来源优先 trace 的 python_function（with_stack=true），其次 cpu_op Call stack；
  无栈时可用 perf script 文本（--perf-script / --perf-data）。
  Free 窗口列表走 kptools-ascend-profiling-free-windows（T5-0）；Free 归类走
  kptools-ascend-profiling-compare-free；空闲前/后算子走 free-prev-op / free-next-op。
---

# Free 窗口 host 调用栈归因（T5-3）

## 适用范围

- 每个 Free 窗口内 host 侧的 Python/C 调用栈：线程、函数 self/inclusive、完整路径、类别。
- 给出两种口径（不要混用）：
  - `wall_coverage_pct`：窗口内至少有一个线程在栈上的时间占窗口时长（≤100%）；
  - `thread_cpu_us`：各线程 self 之和（可 > 窗口时长，表示多线程并行）。
- 不做：Free 归类（T5-4）、prev/next 算子（T5-1/2）、因果链（T5-13）；不伪造栈。

## 输入

- capture 目录、`ASCEND_PROFILER_OUTPUT`、或裸 `trace_view.json`。
- `--free-windows-json`：T5-0 输出（可选，推荐）；读不到/不匹配时按 T5-0 口径本地推导。
  外部窗口允许 ns-only，加载时补齐 `id/step/start_us/end_us/duration_us` 等渲染字段；
  非对象/缺 start-end 的窗口跳过并写入 `degraded`。
- 栈来源优先级：
  1. `trace_view.json` 的 `cat=python_function`（`with_stack=true` 时存在）；
  2. `cpu_op` 事件的 `args["Call stack"]`（无 python_function 时）；
  3. `--perf-script` 文本，或 `--perf-data` 经 `perf script` 转换；
  4. 都不可用 → `unsupported/no_stack`，confidence low。

## 依赖与权限

- 依赖：Python 3 标准库；`--perf-data` 额外需要 PATH 中有 `perf`（可用 `--perf-script` 免依赖）。
- 权限：只读 capture/perf 文件；不采集、不访问设备、不修改输入。
- 写入：仅写 `--json` / `--out-html` 指定路径（建议写到被 `.gitignore` 忽略的 `output/`）。

## 工作流

```bash
python3 scripts/host_stack.py <capture> \
  [--free-windows-json fw.json] \
  --json host_stack.json --out-html host_stack.html \
  [--rank N] [--top-functions 10] [--top-stacks 5] [--min-self-us 0] \
  [--no-collapse] [--cpu-op-stack-order leaf_first|root_first] \
  [--perf-script perf.txt | --perf-data perf.data] [--perf-time-offset-us 0]
```

脚本直接打印 Markdown 摘要；`--json` / `--out-html` 可选，至少保留其一。
`--stream/--device` 只影响本地推导窗口；消费 T5-0 JSON 时以窗口自带 `stream/device_wide` 为准。

## 口径（冻结）

1. **建树**：python_function 统一按 `(pid,tid)` 的**区间嵌套**建树（保证同线程 self 不重叠）；
   每个节点的 self = 本区间扣除直接子区间并集后的剩余区间。
2. **折叠**：`MECHANICAL_SUBSTR` 命中的机械帧（pybind record / record_function / `_call_impl` /
   `_dispatcher` / profiler_interface / `torch/_ops.py` 等）折叠，其 self 上提给最近的保留祖先；
   `_thread.lock`、`_npu_synchronize` 等有诊断价值的内置方法**保留**。`--no-collapse` 可关闭。
3. **归一化**：去掉 ` at 0x...`、对象地址、目录前缀，`.py(line)` → `.py(*)`；同一锁的多个实例合并。
4. **类别**（按优先级裁决）：`comm → sync → gil → lock → syscall → alloc → memcpy → logging →
   frontend → framework → other`（perf 的 `[kernel.kallsyms]` 记 `kernel`）。未命中只归 `other`。
5. **归属**：self 区间与窗口 `[start,end)` 求交；跨窗口长帧分别计入；wall 覆盖取所有线程并集。
6. **perf**：按样点时间戳归入窗口，指标是 **sample 计数**，不把 cycles/period 冒充毫秒；
   时间戳与 trace 不同钟时需 `--perf-time-offset-us`，否则 `degraded` 不硬归因。

## 输出

- JSON（7.5 子集）：`skill/schema_version/inputs/steps/free_windows/findings/summary/data_quality`；
  顶层另给 `threads`、`categories`、`top_functions` 全局汇总。
- 每窗口新增 `host_stack`：`stack_source/metric_basis/coverage/top_functions/top_stacks/
  top_threads/categories/confidence`；`confidence` 仍表示窗口推导置信度，栈归因置信度在
  `host_stack.confidence`。
- `data_quality`：`stack_source/metric_basis/stack_present/with_stack/collapsed_frames/
  collapsed_self_us/collapsed_self_total_us/self_overlap_pct/counters/degraded`；
  perf 额外记录 `metric_basis=samples`。`self_overlap_pct > 0` 表示同线程 self 重叠
  （记录伪影），CPU 口径可能超过“线程数 × wall”，报告会给 `self_overlap` finding。
- Markdown：全局 top 函数/类别、窗口 Top；HTML：按主导类别着色的时间轴 + Top 表。

## 降级路径（始终产出报告）

| 情况 | 行为 |
|---|---|
| 无 `--free-windows-json` | 本地按 T5-0 口径推导窗口 |
| JSON 与 capture 不匹配 | 忽略 JSON、`degraded`、本地重推 |
| 无 python_function | 退 `cpu_op` Call stack；再退 perf；都没有 → `no_stack` |
| 有栈但窗口无帧 | 该窗口 `host_stack.confidence=low`，与 `host_stack_confidence` 一致；`windows_without_stack` 计数 |
| perf 样点未落入窗口 | `degraded` 提示用 `--perf-time-offset-us` 对齐，不硬归因 |
| 输入不可读 | 错误信息 + 退出码 3；其余降级退出码 0 |

## 限制

- 只读已有栈数据；`with_stack=false` 且无 perf 时无法回答 host 行为。
- 栈时间来自 profiler 记录/采样，不等于内核 CPU 时间；多线程 CPU 可超过窗口 wall。
- 因果判断（为什么等锁/等同步）不在本 skill；只给证据与占比。

## 与其他 T5 skill 的关系

- T5-0 的 `free_windows` 为可选加速输入；读不到时本 skill 自行推导。
- T5-4 可消费本 skill 的类别/函数摘要做归类；T5-1/T5-2 负责前后算子。
- 不 import 未合入 skill；共享逻辑复制并注明来源。

## 开发校验

```bash
python3 -m unittest tests.test_free_host_stack -v
```
