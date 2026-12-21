# 昇腾 Profiling 采集与基础 Trace 分析（profiling-observability 子领域）

昇腾 NPU 与服务框架级 profiling/npu-smi 采集、有栈/无栈 trace 解析、step 自动切分、stream 并发与跨流依赖、Host 下发耗时统计、vLLM prefill/decode 阶段打标与 host/device 时间轴对齐。

- 发布插件：`kpbot-prof-ascend-core`（Claude Code：`/plugin install kpbot-prof-ascend-core@kpbot-marketplace`；install.sh：`--plugins kpbot-prof-ascend-core`）
- 所属领域：[Profiling 采集与分析域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`kptools-ascend-profiling`](kptools-ascend-profiling/SKILL.md) | `kpbot-prof-ascend-core` | public | 采集 NPU 算子级与服务框架级性能数据：算子执行时间、kernel 数据、HCCL 通信 分析、CPU-NPU 异构 trace、训练迭代分解、请求生命周期/KVCache/Batch 调度 |
| [`kptools-ascend-profiling-analysis`](kptools-ascend-profiling-analysis/SKILL.md) | `kpbot-prof-ascend-core` | public | 分析 torch_npu/Ascend profiler 的有栈 trace（trace_view.json 含 python_function，LLM/vLLM 推理场景） |
| [`kptools-ascend-profiling-analysis-nostack`](kptools-ascend-profiling-analysis-nostack/SKILL.md) | `kpbot-prof-ascend-core` | public | 分析 torch_npu/Ascend profiler 的无栈 trace（trace_view.json 中无 python_function） |
| [`kptools-ascend-profiling-host-dispatch`](kptools-ascend-profiling-host-dispatch/SKILL.md) | `kpbot-prof-ascend-core` | public | 统计单份 Ascend/torch_npu profiling 的 Host 下发耗时：per-op enqueue 时延分布 （p50/p95/p99）、enqueue→dequeue 队列等待、下发→设备启动延迟、每 step 下发总量… |
| [`kptools-ascend-profiling-prefill-decode`](kptools-ascend-profiling-prefill-decode/SKILL.md) | `kpbot-prof-ascend-core` | public | 在没有阶段提示词的 vLLM Ascend trace 上，给每个 step 打 prefill / decode / mixed / unknown 标签：用 attention/GEMM/通信/采样/量化类 kernel 签名、平均 k… |
| [`kptools-ascend-profiling-step-split`](kptools-ascend-profiling-step-split/SKILL.md) | `kpbot-prof-ascend-core` | public | 对没有可用 step 标识的 Ascend/torch_npu trace 做深度 step 切分：多信号投票 （设备 sync、设备忙闲周期、host 下发批次、idle gap 分层），输出每个边界的时间、 置信度与依据 |
| [`kptools-ascend-profiling-stream`](kptools-ascend-profiling-stream/SKILL.md) | `kpbot-prof-ascend-core` | public | NPU stream 维度画像：每条 stream 的忙碌占比、流间并发度时间线与逐 step 并发度、 Event Record→Wait 跨流依赖配对 |
| [`kptools-ascend-profiling-timeline-align`](kptools-ascend-profiling-timeline-align/SKILL.md) | `kpbot-prof-ascend-core` | public | T5-7：估计 Ascend/torch_npu profiling 的 host/device 时钟 offset、drift 与残差， 输出逐 rank 对齐结果和对齐前后的 Free 覆盖变化，供其他 T5 skill 复用统一时间轴 |
| [`kptools-ascend-smi`](kptools-ascend-smi/SKILL.md) | `kpbot-prof-ascend-core` | public | 使用 npu-smi 采集昇腾 NPU 设备状态：健康状态、功耗、温度、HBM/AICore 利用率、内存带宽、轮询监测、芯片映射、拓扑结构和 HCCS 链路信息 |
| [`vllm-ascend-profiling`](vllm-ascend-profiling/SKILL.md) | `app-tuner` | internal（随父技能 `kpbot-app-tuner` 所在的 `app-tuner` 发布） | 用于自动化 vllm-ascend / vLLM Ascend NPU 的 profiling 数据采集与报告生成 |
<!-- END GENERATED:members -->

## 子领域说明

面向昇腾 NPU（torch_npu / msprof / msserviceprofiler / npu-smi）的采集入口与单份 trace 基础解析工具链：覆盖设备状态快照、有栈与无栈 trace 结构化分析、无标记 trace 的 step 切分与 vLLM 推理阶段识别、stream 并发画像、Host 下发统计以及跨 rank 时钟对齐。内部子技能 `vllm-ascend-profiling` 供主调优工作流按 ID 调用。

### Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/profiling-observability/ascend-trace-core/**`
