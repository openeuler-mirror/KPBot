# 昇腾 Profiling 专项瓶颈窗口定位（profiling-observability 子领域）

昇腾 NPU profiling 在 Free 窗口与 step 内的五类专项瓶颈深挖：空白 Free 窗口真伪判定、HCCL 通信等待/传输/失衡定位、H2D/D2H 同步拷贝与引擎争用、Host 下发阻塞以及 AICPU 算子回退与排队定位。

- 发布插件：`kpbot-prof-ascend-bottleneck`（Claude Code：`/plugin install kpbot-prof-ascend-bottleneck@kpbot-marketplace`；install.sh：`--plugins kpbot-prof-ascend-bottleneck`）
- 所属领域：[Profiling 采集与分析域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`kptools-ascend-profiling-aicpu-bottleneck`](kptools-ascend-profiling-aicpu-bottleneck/SKILL.md) | `kpbot-prof-ascend-bottleneck` | public | T5-11：在 Free 窗口与 step 内定位 Ascend/torch_npu profiling 的 AICPU 瓶颈—— AICPU 任务数量/执行/排队、为什么走 AICPU（communication/dynamic shap… |
| [`kptools-ascend-profiling-blank-free`](kptools-ascend-profiling-blank-free/SKILL.md) | `kpbot-prof-ascend-bottleneck` | public | T5-6：判定 Ascend/torch_npu profiling 的空白 Free 窗口——窗口内既无 kernel 也无 host 事件/栈—— 属于真空闲、采样缺口、时钟偏移还是侧车缺失，输出 blank_type、证据与置信度 |
| [`kptools-ascend-profiling-comm-bottleneck`](kptools-ascend-profiling-comm-bottleneck/SKILL.md) | `kpbot-prof-ascend-bottleneck` | public | T5-8：通信瓶颈窗口定位 |
| [`kptools-ascend-profiling-dispatch-bottleneck`](kptools-ascend-profiling-dispatch-bottleneck/SKILL.md) | `kpbot-prof-ascend-bottleneck` | public | T5-10：下发瓶颈窗口定位 |
| [`kptools-ascend-profiling-h2d-bottleneck`](kptools-ascend-profiling-h2d-bottleneck/SKILL.md) | `kpbot-prof-ascend-bottleneck` | public | T5-9：在 Free 窗口与全局定位 Ascend/torch_npu profiling 的 H2D/D2H 拷贝瓶颈—— 方向、bytes/带宽、同步占比、与计算/Free 重叠、queue wait、copy engine 争用 |
<!-- END GENERATED:members -->

## 子领域说明

承接 Free 窗口分类或基础 trace 诊断后的五类专项瓶颈定位（T5-6、T5-8 ~ T5-11）：分别判定无事件空白 Free 窗口的成因（真空闲/采样缺口/时钟偏移/侧车缺失），并量化 HCCL 通信暴露等待、H2D/D2H 阻塞拷贝、Host 下发掉队与 AICPU 算子回退。

### Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/profiling-observability/ascend-bottlenecks/**`
