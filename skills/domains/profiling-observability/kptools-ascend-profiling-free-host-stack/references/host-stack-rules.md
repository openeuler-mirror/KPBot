# host 调用栈归因规则（T5-3）

本文件冻结 T5-3 的栈解析、时间归属、类别与降级语义。

## 1. 两种时间口径

| 口径 | 定义 | 取值范围 |
|---|---|---|
| `wall_coverage_pct` | 所有线程 self 区间的**并集** ∩ 窗口 ÷ 窗口时长 | 0–100% |
| `thread_cpu_us` | 各线程 self 区间 ∩ 窗口之和 | 可 > 窗口时长（多线程并行） |
| `cpu_wall_ratio` | `thread_cpu_us ÷ 窗口时长` | 通常 1–N（N=活跃线程数） |
| `outside_stack_us` | 窗口时长 − wall 覆盖 | ≥0 |
| `self_overlap_pct` | 同线程 self 区间重叠占 self 总和的比例 | 0–100% |

不要把 `thread_cpu_us` 当 wall；也不要把多线程 CPU 相加后与窗口时长直接比较。
`self_overlap_pct > 0` 表示 trace 里存在时间上重叠的兄弟帧（记录伪影），此时
`thread_cpu_us` 可能超过“线程数 × 窗口时长”；报告会给出 `self_overlap` finding，结论需复核。

## 2. 建树与 self

- 统一用区间嵌套建树（同 `kptools-ascend-profiling-compare-stack/scripts/stack_diff.py`
  的 `build_tree` 思路）：按 `(pid,tid)` 分组，按 `(start, -end)` 排序，用栈维护父子关系。
- 不用 `Python parent id` 直接建树：在 C/Python 交叠的 trace 中，同 parent 的兄弟帧在时间上
  可能重叠，按 parent id 压缩会让 self 求和远超线程 wall（实测 4×）。区间树保证同线程 self
  互不重叠。
- `self` = 本区间扣除直接子区间并集后的剩余区间列表；`total` = 本区间 ∩ 窗口（inclusive，
  可被祖先/子节点重复计数，仅作参考）。

## 3. 折叠（collapse）

`MECHANICAL_SUBSTR`（复制自 compare-stack，按本 skill 调整）：

```
": _call_impl"、"_record_function_enter_new"、"_record_function_exit"、
"pybind11_detail_function_record"、"_dispatcher"、"profiler_interface.py"、
": decorate_context"、"torch/_ops.py"、"torch/autograd/profiler.py"
```

- 命中的节点不进入 top 栈；其 self 区间上提给最近的保留祖先（同线程、同 wall 时间）。
- **不要**照搬 `<built-in method` 宽规则：它会把 `_thread.lock.acquire`、`_npu_synchronize`
  等关键诊断帧一起折叠。
- 折叠后的 self 在 `data_quality.collapsed_self_us` 中统计（仅窗口内部分），
  `collapsed_frames` 记录全 trace 折叠节点数。

## 4. 归一化

- 去掉 ` at 0x...`、`object>` 前的实例地址、目录前缀；
- `.py(line)` → `.py(*)`，保留“文件(*): 函数”形态；
- 残余 `0x...` → `0xADDR`；
- 同一锁的多个实例因此合并为一个函数；`raw` 保留首个原始名作为证据。

## 5. 类别（按顺序裁决）

```
comm → sync → gil → lock → syscall → alloc → memcpy → logging → frontend → framework → other
```

- `comm`：hccl/allreduce/allgather/reducescatter/broadcast/nccl/ProcessGroup/torch.distributed
- `sync`：`_npu_synchronize`/synchronize/`Event::`/wait_event/stream wait/record stream/ack event
- `gil`：take_gil/drop_gil/PyGILState/ceval/_PyEval
- `lock`：lock/acquire/release/queue./condition/semaphore/futex/notify/wait
- `syscall`：select/epoll/poll/socket/recv/send/os.read/os.write/read(/write(/ioctl/syscall/nanosleep
- `alloc`：malloc/calloc/realloc/free/alloc/empty_cache/caching_allocator/mem_pool
- `memcpy`：memcpy/memset/copy_/_to_copy/copy_to_gpu/h2d/d2h
- `logging`：logging/logger/print/tqdm/log(
- `frontend`：vllm/transformers/tokenizer/attention/model_runner/forward/prefill/decode/sampling
- `framework`：torch/torch_npu/aten/c10/pybind/aclrt/acl/runtime
- perf 的 `[kernel.kallsyms]` 记 `kernel`；其余未命中记 `other`，不默认成 lock/comm。

## 6. 数据源与优先级

1. `python_function`：每个事件是一个 Python 帧；按区间树聚合。完整栈覆盖时 confidence high。
2. `cpu_op` 的 `args["Call stack"]`：列表（字符串或 `{name/file/line}` 字典）或分号/换行字符串；
   默认按 `leaf_first` 解释，可用 `--cpu-op-stack-order root_first`；confidence medium。
3. perf script：`--perf-script` 文本或 `--perf-data` 由 `perf script` 转换；按样点时间戳归入窗口，
   `metric_basis=samples`，**不把 cycles/period 当毫秒**。时间戳与 trace 不同钟时需
   `--perf-time-offset-us`，否则写 `degraded`，不硬归因。
4. 都没有：`stack_source=none`，`confidence=low`，不产出假栈。

## 7. 真实数据观察（Qwen3-30B with-stack nomal）

- python_function 14,875 个、2 线程（main=149、worker=313）；区间树 self 合计 177.35ms，
  与线程 wall 一致（不再出现 parent-id 树的 354.7ms 重叠膨胀）。
- Free 窗口（3447 个，wall 24.505ms）：host CPU 48.551ms（1.98×，两个线程），
  wall 栈覆盖 100%，0 个窗口无栈。
- Free 期间 top self：`_thread.lock.acquire` 15.91ms、`threading.wait` 6.13ms、
  `graphs.replay` 2.20ms、`_prepare_inputs` 1.82ms、`_npu_synchronize` 1.57ms。
- 类别占比（占 host CPU）：lock 46.7%、frontend 17.8%、other 13.7%、framework 9.8%、
  sync 6.4%、memcpy 2.9%、logging 1.1%、syscall 1.0%、comm 0.6%。
- 折叠机械帧 1,328 个；窗口内折叠 self 5.35ms（全 trace 26.65ms）。
- 单窗口校验：`wall_coverage_pct ≤ 100%`，类别 self 之和 = `thread_cpu_us`；
  该样本 `self_overlap_pct = 0`，3447 个窗口均满足 `thread_cpu_us ≤ 活跃线程数 × 窗口时长`。
- 无栈 capture：`stack_source=none`、confidence low、全部窗口 `windows_without_stack`；
  Qwen3.8-27B（trace 为 LFS 指针）20,415 个窗口同样走 `none`，不报错。

## 8. 下游

- T5-4 可直接消费每窗口 `categories` 与 `top_functions`；T5-5 可用 `top_stacks.path` 做层/模块映射。
- 合并按 `window.id` 对齐；不得改写 T5-0 的窗口边界与本 skill 的 `host_stack` 统计口径。
