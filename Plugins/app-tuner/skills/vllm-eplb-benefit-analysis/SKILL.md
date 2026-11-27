---
name: vllm-eplb-benefit-analysis
description: 基于 EPLB 三组对照压测的原始测量，计算 dynamic 相对 off 的收益、距 force 上限的剩余空间，并判定保留 dynamic、回退 off、重调参数还是结论不足。当用户问"EPLB 到底有没有收益""收益多少""off/dynamic/force 怎么对比""第 1 轮预热能不能算""要不要保留/回退 EPLB""负收益怎么办"时，使用本技能。只做收益计算与结论，不改模板、不重新定参数（只给回参数分析的建议）。
license: MulanPSL-2.0
metadata:
  skill_type: tool_assisted
  category: tuning
  domain: vllm_moe_eplb
  activation_mode: active
  side_effect_free: "true"
  version: "1.0.1"
---

# EPLB 最终收益分析（vLLM MoE）

本技能可**独立使用**：输入逐轮测量（可选一份运行清单），算出收益并给出最终判定；不依赖任何尚未合入的技能。

```
逐轮测量（可选 manifest）--> 本技能 --> benefit_report（达标保留 / 不达标回参数分析）
```

## 输入契约（manifest 可选）

- `eplb_run_manifest.json`（可选）：`experiment.groups`、`experiment.rounds`、`experiment.drop_warmup_round`、参数。未提供时默认剔除首轮、轮数以实际为准。
- 数据集类型：优先用 `--dataset-kind`；未显式指定时，脚本从 manifest 的 `experiment.dataset` 推断（含 `unbalanced`/`non-balanced`/`not_balanced`/`imbalanc`/`skew` → `imbalanced`；否则含 `balanced`/`online`/`mixed` → `balanced`）；仍无法推断则为 `unknown`。
- `eplb_measurements.json`：

```json
{"groups": {"off": [3691.3, 3700.0, 3680.0, 3695.0],
            "dynamic": [8920.0, 3350.0, 3355.0, 3347.0],
            "force": [3300.0, 3265.0, 3270.0, 3260.0]}}
```

每组给逐轮原始 TTFT（越低越好），**不要预先求均值**。也可从 `vllm bench serve --save-result`
的结果目录归一化成上面的形态（上游 vLLM 0.32 起 `benchmarks/benchmark_serving.py` 已废弃为转发存根，
直接运行会退出，`--save-result` 现在位于 `vllm bench serve`）。

## 收益口径（务必方向正确）

- **首轮预热必须剔除**：开 EPLB 后第 1 轮引擎在做专家统计与首次重平衡（实测可达数十秒），算进均值会
  直接毁掉结论。每组 4 轮，剔除第 1 轮、取后 3 轮均值。
- 绝对收益：`off_mean − dynamic_mean`（正值 = TTFT 下降 = 改善）
- 相对收益：`(off_mean − dynamic_mean) / off_mean`
- 距上限：`dynamic_mean − force_mean`（force 完全均衡，正值表示还有空间）

**不要写成 `dynamic − off`**，否则方向相反。TTFT 低者优。

## 判定矩阵

| decision | 条件 | 下一步 |
|---|---|---|
| `keep_dynamic` | 相对收益 ≥ 门槛（默认 1%） | 保留 dynamic；若 force 仍明显更快，回参数分析调大冗余/窗口 |
| `revert_off` | 相对收益 ≤ −门槛 | 回退 off；先确认是否误用了均衡流量 |
| `rerun_params` | 收益不显著但 force 仍有 ≥2% 空间 | 回到参数环节调整冗余/窗口后复测 |
| `inconclusive` | off/dynamic 缺一组，或差异在噪声门槛内，或波动过大 | 补测/复测，不下上线结论 |

`force` 只是上限参照，**永远不是交付配置**。

`dataset_kind=unknown`（manifest 无法推断且未显式指定）时，脚本仍会按收益给出 `keep_dynamic`/`revert_off`，
但会在 `notes` 里要求先人工确认实际流量形态：均衡流量上的收益不可复现，负收益也可能只是流量形态不匹配。

## 怎么算

```bash
python3 <skill>/scripts/compute_benefit.py \
    --measurements eplb_measurements.json \
    --dataset-kind imbalanced \
    --out eplb_benefit_report.json --md eplb_benefit_report.md
```

脚本输出各组剔预热均值、绝对/相对收益、force 剩余空间、方差告警，以及 `decision`。`--md` 对无可用测量的组用 `—` 占位，不影响报告生成与退出码。报告里的结论必须
能对回原始测量；不要在报告里补充脚本没观测到的数字。

## 参考结果（32 并发，vLLM 0.32.0，DeepSeek-V4.1-Flash P/D，剔首轮后 3 轮均值）

| 数据集 | off | dynamic | force |
|---|---|---|---|
| 100 条 ~100k 重复长前缀（不均衡） | 3691.7 ms | 3350.7 ms（**收益 9.2%**） | 3265.0 ms（off−force 11.6%，dynamic−force 2.6%） |
| 230 请求在线混合形态（接近均衡） | 3035.0 ms | 3851.7 ms（劣化 26.9%，预期内） | 3005.0 ms（持平） |

## 负收益排查

| 现象 | 先查什么 |
|---|---|
| dynamic 在不均衡数据上仍无收益 | `window_size/step_interval` 是否大于压测步数、压测期内根本没触发重平衡 |
| 均值被一个巨大的首轮拉高 | 是否剔除了第 1 轮预热 |
| 在混合在线流量上变慢 | 流量本身接近均衡，dynamic 变慢是预期；不能据此判定部署失败 |
| force 与 off 几乎一样 | 瓶颈不在专家摆放；回到 `vllm-eplb-analysis` 查排队/KV/通信 |
| force 探针"没效果" | 确认运行的是本站点分支：上游 vLLM 不认识 `enable_force_eplb`，探针会静默失效 |
| 波动超过均值 20% | 复测；确认并发、绑核、数据集一致 |

## 边界

- **不改模板、不改参数、不重跑压测本身**。
- 收益不足需要调参时，把结论交回参数环节（例如提高冗余、缩小 window/step）。
- 结论只对本次数据集与实验口径成立；换数据集/流量形态要重测。
