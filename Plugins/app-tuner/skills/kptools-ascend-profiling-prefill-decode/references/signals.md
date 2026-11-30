# Prefill / Decode 判定信号与阈值

## 1. 目标与边界

给每个 step 打 `prefill / decode / mixed / unknown` 标签并给置信度。
这是**运行形态级**近似判定，不是源码级阶段还原；结论需结合模型、vLLM 版本和请求形态复核。

## 2. step 边界优先级

1. trace 内 `ProfilerStep#N`（≥2 个时）；
2. `ascend_pytorch_profiler_*.db:STEP_TIME`；
3. `kernel_details.csv` 的 `Step Id` + `Start Time(us)`；
4. `analysis.db:StepTraceTime`（step/free/preparing/stage，按 stage 累加构造相对边界）；
5. `kptools-ascend-profiling-analysis-nostack/scripts/detect_steps.py`（可选软依赖）；
6. 整窗（`window`，置信度降为 low）；若既无 trace 也无任何侧车边界，明确报告「未切出 step」，不伪造 0~0 步。

没有 `cpu_op/enqueue/dequeue` 等 host 证据时不把首个事件 PID 当 host：`host_pid=None`，
设备事件改按 `task id` / `cat ∈ AI_*` / `Memcpy/Memset` 识别，避免把设备 kernel 误过滤。

## 3. kernel 数据来源

1. `kernel_details.csv`（`Step Id` + `Name` + `Duration(us)`）；
2. trace 设备任务事件：必须落在该步 `[start,end)` 内才归属；预热、步间空档、收尾事件排除（enqueue 同理）；
3. 无 kernel 时该 step 标 `unknown`。

## 4. 特征

| 特征 | 计算 |
|---|---|
| `kernel_count` | 该 step 的 kernel 数 |
| `mean_kernel_us` | kernel 总时长 / kernel 数 |
| `attention_dur_share` | 名称含 `attention/flash/paged/infer_attention/prompt_flash/mla/_pa_` 的 kernel 时长占比 |
| `gemm_dur_share` | 名称含 `matmul/gemm/linear` 的时长占比 |
| `sample_ratio` | 名称含 `topk/top_k/softmax/argmax/multinomial/sampler/sampling/sort/randomuniform/penalty/logits` 的数量占比 |
| `quant_ratio` | 名称含 `quant/dequant/dynamicquant/w8a8/w4a8/antiquant` 的数量占比 |
| `small_kernel_ratio` | `dur < 50µs` 的 kernel 占比 |
| `comm_dur_share` | `hcom/allreduce/allgather/reducescatter/alltoall/broadcast` 时长占比 |
| `enqueue_count` | 该 step 内 host enqueue 次数（step 特征辅助） |

相对量：

- `dur_ratio = mean_kernel_us / 全部 step 平均 kernel 时长的中位数`
- `count_ratio = kernel_count / 全部 step kernel 数的中位数`
- `enq_score = enqueue_count / (全部 step enqueue 中位数 × 2)`（封顶 1）

## 5. 打分

```
size_score   = clamp((dur_ratio - 0.7) / 1.3)
small_score  = clamp(small_kernel_ratio * 1.4)
count_score  = clamp((count_ratio - 0.8) / 1.2)
sample_score = clamp(sample_ratio * 3.0)
quant_score  = clamp(quant_ratio * 3.0)
attn_score   = clamp(attention_dur_share * 2.0)
gemm_score   = clamp(gemm_dur_share * 2.0)
comm_score   = clamp(comm_dur_share * 1.5)

prefill = 0.30*attn_score + 0.26*size_score + 0.16*gemm_score
        + 0.10*(1-small_score) + 0.10*(1-count_score) + 0.08*comm_score

decode  = 0.24*sample_score + 0.24*(1-size_score) + 0.20*small_score
        + 0.14*count_score + 0.10*enq_score + 0.08*quant_score
```

判定：

| 条件 | 标签 | 置信度 |
|---|---|---|
| `max < 0.35` | `unknown` | max |
| `|prefill-decode| < 0.15` 且 `min ≥ 0.4` | `mixed` | `0.5 + |diff|` |
| `prefill > decode` | `prefill` | `clamp(prefill-decode+0.4)` |
| 否则 | `decode` | `clamp(decode-prefill+0.4)` |

## 6. 典型算子形态

| 阶段 | 典型 kernel | 说明 |
|---|---|---|
| prefill | `FusedInferAttentionScore` / `PromptFlashAttention` / 大 `MatMulV2` / `AddRmsNorm` | kernel 少而长，attention/GEMM 时长占比高 |
| decode | 小 `MatMulV2`、`Softmax`、`TopK`、`Sort`、采样类、`DynamicQuant`/`Dequant` 类 | kernel 多而短，小 kernel 与量化/采样算子占比高 |
| chunked/mixed | 大 attention + 采样类同时出现 | 两类分数接近，判 `mixed` |

版本差异：上述名称参考 vllm/vllm-ascend 0.23.0rc1 的常见算子；
其他版本需核对 `kptools-ascend-profiling-analysis/vllm-src/knowledge/`，未校准版本结论降置信度。

## 7. 校准

- `--truth labels.json`（`{"0":"prefill","1":"decode",...}`）可输出混淆矩阵与 accuracy。
- `label_accuracy < 0.9` 时 `verdict=regressed`，`data_quality.confidence` 最高为 `medium`。
- `unknown` 步占比 > 30% 时显式告警并降置信度；不会静默给出全量标签。
- `--vllm-version` 与参考版本 `0.23.0rc1` 不一致时，`calibration.calibrated=false`，`confidence` 下调为 `medium` 并写入 `notes`；不传则按参考版本处理。

## 8. 各阶段四分类

`phase_summary.four_class[label]` 汇总该阶段所有 step 的设备时间构成：

- `Communication`：通信类 kernel（见 §4 `comm_dur_share` 的匹配规则）区间并集时长；
- `Computing`：其余设备忙时间 = 设备忙 − Communication；设备忙取该步内 kernel 起止区间的**并集**（不同流上重叠的 kernel 不重复计时）；
- `Free`：step 时长 − 设备忙时间（不小于 0）；
- `Communication(Not Overlapped)`：固定 0（需 OA 事件才能细分）；
- 同时给出 `total_ms` 与 `ratios`。四分类由 kernel 名称与 step 时长推导，属近似。

## 9. 限制

- 只有 1~2 个 step 时，中位数统计不稳定，标签仅供粗看：实现会写入 degraded 说明并把 confidence 降为 medium（1 步为 low），不再报 high。
- kernel 名称不含语义（如自定义融合算子）时可能落入 `unknown`；可结合 `enqueue_count` 与时长分布人工确认。
- 不还原真实 Python 调用栈；需要栈级阶段划分请用有栈分析 skill。
