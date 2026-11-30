# 架构与设计

## 1. 目标与测量窗口

- **测什么**：vLLM-Ascend 推理引擎单个 decode step 的宿主机 CPU 微架构指标
  （Kunpeng 920G TopDown L1：Frontend_Bound / Bad_Speculation / Retiring /
  BackEnd_Bound + IPC）。
- **窗口**：`execute_model` 开头（embedding/forward launch 前）→ `sample_tokens`
  中 `_bookkeeping_sync()` 返回后（含 NPU 等待）。窗口跨两个 worker RPC 调用。
- **只采集原始 PMU counts**，采集端零派生计算（热路径最小化，公式可演进不重采）。

## 2. kperf API 实测语义（5 条铁律，勿凭文档推断，全部真机验证过）

1. **`read()` = 距上次 read 的增量**。不是清零，不是累积总量。
   - 窗口隔离方法：`begin` 时 read 一次丢弃返回值（重置基线），`end` 时再 read，
     返回值恰好 = 本窗计数。
2. **`pidList=[pid]` 监控进程全部线程**（新线程自动继承），计数 = 全线程求和。
3. **`enable()/disable()` 极贵**：对每 fd 发 `PERF_EVENT_IOC_*` ioctl，需对 fd
   所在 CPU 的 PMU context 做同步 IPI。真实 EngineCore 里一对 ~15ms/step。
   - **绝不用于每窗门控！** 计数器 open 后永久常开。
4. **`cpuList` 语义**：`pidList+cpuList=[C]` = 只监控该进程在 CPU C 上的部分
   （已 mock 验证：双忙线程各占一核，`cpuList=[A]` 恰好只计 A 核的一半 cycles，
   read 依旧 ~0.15ms）。
5. **事件集（Kunpeng 920G TopDown L1，raw 编码）**：
   `r0011=CPU_CYCLES`, `r0008=INST_RETIRED`, `r1f21=IF_FETCH_BUBBLE`,
   `r001b=INST_SPEC`。

## 3. 三条架构铁律

1. 计数器 `start()` 时一次性 open+enable 后**永久常开**（见语义 3）。
2. 窗口隔离**只靠"两次 read 夹区间"**（见语义 1）。
3. JSONL 只存原始 counts：`{idx, phase, num_tokens, elapsed_ms, counts{...}}`，
   无任何派生指标。

## 4. 探针实现要点

### 基类 `KperfTopDownProbe`（all 模式，`kperf_topdown.py`）

- `from_env()` 是进程级单例工厂，任何异常都打印 `"[kperf-topdown] disabled: ..."`
  后返回 None —— 绝不搞挂 serving 进程。
- **时间戳口径**：`begin` 的 read 在 `_begin_ts` 之前，`end` 的 read 在 elapsed
  计算之前 —— elapsed 含 end-read 耗时、不含 begin-read；计数区间比时间戳区间
  略宽。
- 文件名 `topdown_pid<PID>.jsonl`，`"w"` 模式（同 pid 重启会覆盖），行缓冲
  (`buffering=1`)，长跑服务不积内存。
- `_write_record` 做 warmup-skip（默认丢 2 窗）后追加 JSONL；调用方需持有
  `self._lock`。
- 老库兼容：`hasattr(kperf, "EvtAttr")` 时按 group 分组事件，否则不加 evtAttr。
- `stop()` 只做 `disable/close` 与关文件；上面 5 处插桩**不调用**它——计数器常开、
  JSONL 行缓冲，进程退出即回收。保留 `stop()` 仅为手工/脚本化收尾的备用接口。

### v3 抽样版 `KperfTopDownDecode16Probe`（`kperf_topdown_decode16.py`）

- 继承基类，只对 `num_tokens == decode_tokens`（默认 16）的稳态满批 decode 窗
  做 read-interval 采样，每 N 窗采 1 窗；其余所有步**零 PMU 调用**。
- schema 与基类一致，解析脚本无感知。
- warmup 请求极小（num_tokens 1..8）永不命中门控，故 `_skip` 默认 0。
- `begin` 判定"是否开窗 + 是否采样"；`end` 只在 `_window_open` 时 close，否则
  no-op —— 避免未开窗的步误写记录。

## 5. 插桩（model_runner_v1.py，共 5 处修改）

行号是参考位置，外网按锚点文本找。

**[修改1]** `load_model()` 末尾（模型 wrap 完之后）创建探针：

```python
# kperf CPU TopDown probe: one window per real model forward
# (embedding -> logits). Dummy runs (cudagraph capture / warmup) do not
# go through execute_model's forward+compute_logits path, so they are
# naturally excluded. Each worker process gets its own probe.
# import 也必须保护：探针文件未推到实际加载的源码树（editable 陷阱）时，
# 裸 import 会在 load_model() 抛 ImportError 打挂 serving。
try:
    from vllm_ascend.worker.kperf_topdown import KperfTopDownProbe
    self._kperf_topdown = KperfTopDownProbe.from_env()
except Exception as _kperf_exc:
    self._kperf_topdown = None
    print(f"[kperf-topdown] disabled: {_kperf_exc}", flush=True)
```

锚点：`if self.compilation_config.cudagraph_mode.has_full_cudagraphs():` 那个 if
块结束后。

**[修改2]** `execute_model()` 内，"Run forward pass" 注释后、forward context 之前：

```python
# Run forward pass
if getattr(self, "_kperf_topdown", None) is not None:
    self._kperf_topdown.begin(num_input_tokens)
```

传的是 padded `num_input_tokens`；因此 P/D 门控的等值阈值也应按 padding 后的峰值设置，
不能假设它一定等于 max_num_seqs / max-num-batched-tokens。

**[修改3]** PP 中间 rank 旁路（返 hidden_states 前）：

```python
if getattr(self, "_kperf_topdown", None) is not None:
    self._kperf_topdown.end("forward_pp", num_input_tokens)
```

锚点：`if not broadcast_pp_output:` 块内，`debugger.step()` 之后。

**[修改4]** pooling 模型旁路（返 pool_output 前）：

```python
if getattr(self, "_kperf_topdown", None) is not None:
    self._kperf_topdown.end("pool", num_input_tokens)
```

锚点：`if self.input_batch.pooling_params:` 块内。

**[修改5]** 主路径 end：`sample_tokens()` 里 `_bookkeeping_sync(...)` 调用之后：

```python
# Close the kperf window opened in execute_model(): _bookkeeping_sync
# just blocked on the NPU (Event.synchronize inside _to_list), so this
# is the true end of embedding -> forward -> logits -> sample ->
# synchronize. num_tokens was stashed by begin(num_input_tokens).
if getattr(self, "_kperf_topdown", None) is not None:
    self._kperf_topdown.end("forward+logits+sync")
```

要点：
- 全部用 `getattr(self, "_kperf_topdown", None)` 防御（探针可能不存在/None），
  `from_env` 失败时零侵入。
- dummy run（cudagraph capture/warmup）不走 `execute_model` 的 forward 路径，
  天然不产生窗口，无需特殊处理。
- `begin` 传 `num_tokens` 而 `end` 不传：因为 `end` 在另一个方法里，
  `num_input_tokens` 不在作用域，由 `begin` 暂存（`_window_num_tokens`）。
- **窗口语义选择**：`end` 放 post-sync（现版，窗口含 NPU 等待，elapsed 较大且随
  用例变化）还是放 `execute_model` 内 compute_logits 入队后（旧版 v0，仅纯 host
  入队工作，elapsed 明显更小）—— 两种口径各有用途，现行冻结为 post-sync。历史
  观测数值见 [overhead-findings.md](overhead-findings.md)。

## 6. prefill/decode 区分原理（重要，勿混淆）

唯一信号 = 每个 forward 的 padded 输入 token 数（`num_tokens`）：

- `D`（= 用户 `max_num_seqs`，每序列 1 token）= 稳态满批 decode
- `P`（= 用户 `max-num-batched-tokens`，预算顶满）= 顶满 prefill
- 其他 = 混批/爬坡/尾部，一律排除

`D` / `P` **由用户用例决定，必须向用户确认，勿沿用任何示例值**。这是**启发式**
（非调度器真相位信号）。换 bench 并发必须同步改 `DECODE_TOK`（采集端）和
`--decode-tok`（解析端），否则门控永不命中（JSONL 空/0 条）。

## 7. 版本演进与判死记录（为什么是现在这个样子）

| 版本 | 形态 | 结果 |
|------|------|------|
| v0 旧 all-mode | 每窗 2 read，end 在 execute_model 内，在线算派生指标 | TPOT 38-39，废弃（教训：派生指标别在采集端算） |
| v1 门控版 | 每窗 enable/disable + read | TPOT 65，判死：enable/disable 一对 ~15ms/step（语义铁律 3） |
| v2 读区间版 | 常开 + 每窗 2 read | TPOT 50，被 v3 覆盖 |
| v3 抽样版（现行） | v2 + 每 16 窗采 1 窗 | TPOT 49（税没消，只是 read 摊薄了 1ms） |
| v4 绑核+cpuList | 主线程 `sched_setaffinity` + `kperf.open` 加 `cpuList=[该核]` | **已设计未实现** |

v4 药方（消税，未实现）：`probe.start()` 里主线程 `sched_setaffinity` 到核 C
+ `kperf.open` 加 `cpuList=[C]` → CANN 线程不背事件，预期税消失 TPOT 回
~29-30，且数据变纯主线程口径（接近 v0 旧窗 IPC 3.58 的纯净度）。注意：
`os.sched_getcpu` 在服务器 python 不可用，取当前核要解析 `/proc/self/stat`；
风险 = 主线程被钉死单核，共享机上核被占满时无法迁移。
