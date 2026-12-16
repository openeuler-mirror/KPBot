---
name: kptools-ascend-profiling-prefill-decode
description: |
  在没有阶段提示词的 vLLM Ascend trace 上，给每个 step 打 prefill / decode / mixed /
  unknown 标签：用 attention/GEMM/通信/采样/量化类 kernel 签名、平均 kernel 时长、小 kernel
  占比、单步 kernel 数、enqueue 密度多信号打分，输出阶段时间线、步数与时长占比、各阶段
  四分类构成、每步置信度；提供 labels 时输出混淆矩阵与 accuracy，可按 --vllm-version
  做版本校准降置信。
  当用户问“哪些 step 是 prefill、哪些是 decode、阶段怎么分布、prefill/decode 各占多少”时使用。
  两份 trace 的阶段对比走 kptools-ascend-profiling-compare-hub 及其子 skill；
  通用 trace 分析走 kptools-ascend-profiling-analysis-nostack / kptools-ascend-profiling；
  需要先切 step 走 kptools-ascend-profiling-step-split。
  注：free-breakdown 与本 skill 为同批 PR 交付，合入前相关请求暂用
  kptools-ascend-profiling-analysis-nostack 承接；step-split / compare-hub / host-dispatch 已合入 master，可直接使用。
---

# Prefill / Decode 阶段标注

## 适用

- vLLM 推理 trace 里没有阶段标记，想知道每个 step 属于 prefill 还是 decode。
- 需要阶段时间线、prefill/decode 的步数与时长占比。
- 有标注结果时做一次校准（混淆矩阵 + accuracy）。

不适用：

- 先把无标识 trace 切出 step → `kptools-ascend-profiling-step-split`（已合入 master）。
- 通用 trace 分析（P1/P2/P3、Free 去向）→ `kptools-ascend-profiling-analysis-nostack`。
- 两份 trace 的整体/阶段对比 → `kptools-ascend-profiling-compare-hub`（已合入 master）。
- 设备气泡/stream/算子统计 → 各自的 compare 专项 skill（均已合入 master）。

## 输入

| 输入 | 作用 |
|---|---|
| `trace_view.json` | `ProfilerStep#N`、设备任务、host enqueue |
| `kernel_details.csv` | 每 step kernel 名称/时长（首选） |
| `ascend_pytorch_profiler_*.db` | `STEP_TIME` step 边界 |
| `analysis.db` | 无 trace 时的 step 兜底（按 StepTraceTime stage 累加构造相对边界） |

## 工作流

```bash
python3 scripts/prefill_decode.py <capture|trace_view.json> \
  --json result.json --out-html report.html [--truth labels.json] [--vllm-version 0.23.0rc1]
```

1. 先看 `phase_summary` 与 `metrics` 里的 prefill/decode 步数、时长占比。
2. 看 `per_step[*].prefill_score/decode_score/confidence`，判断标签是否稳定。
3. `unknown_ratio > 30%` 时按 `degraded` 排查（缺 kernel 明细、算子名无特征等）。
4. 有 ground truth 时用 `--truth` 得到混淆矩阵。

## 判定信号

- attention 类 kernel 时长占比（prefill 高）；
- GEMM 时长占比与平均 kernel 时长（prefill 长而少）；
- 通信类 kernel 时长占比（prefill 的 TP allreduce 数据量大）；
- 采样类、量化类（quant/dequant/w8a8 等）kernel 占比、小 kernel（<50µs）占比、单步 kernel 数（decode 多而短）；
- host enqueue 密度（decode 更密）。

权重与阈值见 [references/signals.md](references/signals.md)。

## 输出

- 终端：各标签步数与 unknown 比例。
- `--json`：附录 A.1 信封（`mode=single`）+ `per_step` 特征/评分/标签 + `phase_summary`（含各阶段四分类 `four_class`）+ `calibration` + `confusion`。
- `--out-html`：阶段时间条、判定指标、每步特征表、各阶段四分类、混淆矩阵、降级与口径。

## 降级路径

| 情况 | 行为 |
|---|---|
| 无 `ProfilerStep` | 退 `STEP_TIME` → `kernel_details.csv` Step Id → `analysis.db:StepTraceTime` → `detect_steps.py` → 整窗，`confidence` 降级；无任何边界则明确报缺失 |
| 无 `kernel_details.csv` | 用 trace 设备任务按 step 归属，且只接受落在该步起止区间内的事件（enqueue 同理） |
| 无任何 kernel | 全部标 `unknown`，`degraded` 说明 |
| 仅 1~2 个 step | 中位数统计不稳定，标签仅供参考 |
| unknown > 30% | 告警 + `unknown_ratio` 判 `regressed` + confidence 降级 |
| 输入不可读 | HTML 错误页 + 退出码 3 |

## 口径与限制

- 标签是运行形态近似，不是源码级阶段；`mixed` 表示 prefill/decode 信号同时较强（如 chunked prefill）。
- 算子名称映射参考 vllm/vllm-ascend 0.23.0rc1；`--vllm-version` 与参考版本不一致时自动下调置信度为 medium 并在 `notes` 说明。
- 各阶段四分类由 kernel 名称与 step 时长推导：设备忙 = 该步内 kernel 起止区间**并集**（重叠 kernel 不重复计时），Communication 按通信类 kernel 区间并集识别，Computing = 设备忙 − Communication，Free = step 时长 − 设备忙；`Communication(Not Overlapped)` 固定为 0。
- 无 host 证据时不假设首个事件 PID 为 host，设备事件按 task id / cat 识别。
- step 边界来源会写入 `inputs.steps`，阶段结论只在该边界定义下成立。
- 本 skill 只分析单份采集；输出确定，同一输入重复运行结果一致。

## 依赖

- 仅 python3 标准库；打分、四分类与输出自带，运行时不依赖其他 skill。
- 可选软依赖：`kptools-ascend-profiling-analysis-nostack/scripts/detect_steps.py`，仅在无 `ProfilerStep` / `STEP_TIME` / `kernel_details.csv` 时兜底切 step。缺失或失败时自动退化为整窗并降级置信度，不影响运行。

## 参考资料

- [references/signals.md](references/signals.md) — 特征、权重、阈值、典型算子与校准方式。

## 开发校验

```bash
python3 -m unittest tests.test_prefill_decode -v
```

合成夹具覆盖：纯 prefill、纯 decode、交错、chunked mixed（accuracy≥0.9）、无 kernel（unknown 告警降级）、无 ProfilerStep 走 kernel_details、四分类、通信/量化信号、版本校准、混淆矩阵与信封契约。
