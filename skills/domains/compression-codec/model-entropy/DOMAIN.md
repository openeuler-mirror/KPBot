# 模型张量与熵编码压缩（compression-codec 子领域）

聚焦模型权重与 KV Cache 等结构化浮点张量的无损熵编码压缩，覆盖 OpenZL（Huffman/FSE 内核与 `unitBench` 基准协议）、ZipNN（C 扩展热路径与多机 ABBA 基准协议）及 FP8/BF16 字节流分解与 dtype 选型判据。

- 发布插件：kpbot-codec-model-entropy（Claude Code：`/plugin install kpbot-codec-model-entropy@kpbot-marketplace`；install.sh：`--plugins kpbot-codec-model-entropy`）
- 所属领域：[压缩编解码域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 组内协作

- OpenZL codec 内核与场景层优化归 `openzl-compression-tuning`；`unitBench` 构建、自定义场景注册、KV 数据准备、绑核与多机部署复测归 `openzl-bench-protocol`。
- ZipNN `csrc/zipnn_core.c` 分块 worker、位重排与 vendored FSE 调用边界优化归 `zipnn-compression-optimization`；负载熵画像、单核/并发带宽与交错 A/B 测量归 `zipnn-bench-protocol`。
- 浮点张量（FP8 E4M3/E5M2、BF16、FP16、FP32）在整字节单流、字节平面分流与子字节字段分流之间的定量选型判据归只读知识库 `fp8-lossless-compression-selection`。

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`fp8-lossless-compression-selection`](fp8-lossless-compression-selection/SKILL.md) | `kpbot-codec-model-entropy` | public | 工作场景：为浮点张量（FP8 E4M3/E5M2、BF16、FP16、FP32）的无损压缩选择字节流分解方式 与 dtype 格式——整字节单流 Huffman、字节平面分流、指数/尾数字段分流、子字节位打包之间 的取舍 |
| [`openzl-bench-protocol`](openzl-bench-protocol/SKILL.md) | `kpbot-codec-model-entropy` | public | 工作场景：为 OpenZL 建立可复现的性能基线与调优证据——unitBench 构建与运行、自定义场景注册 （KV Cache / 新 codec / kernel 与 graph 两类）、熵模式切换、真实数据准备（torch .pt →… |
| [`openzl-compression-tuning`](openzl-compression-tuning/SKILL.md) | `kpbot-codec-model-entropy` | public | 工作场景：在鲲鹏/ARM CPU（含 x86 跨架构复测）上优化 OpenZL 压缩框架的 codec 内核与场景层吞吐—— 熵编码（Huffman/FSE）、位拆包、float deconstruct、直方图统计等 C 内核，以及 cod… |
| [`zipnn-bench-protocol`](zipnn-bench-protocol/SKILL.md) | `kpbot-codec-model-entropy` | public | 工作场景：为 ZipNN 无损压缩库建立可复现的性能基线与调优证据——负载画像（dtype → 实际 Huffman 输入流 → 每流熵 → 压缩率估算）、单核吞吐与无损门禁、多轮波动与 ABBA 交错 A/B、整机每核绑定并发带宽、小载荷… |
| [`zipnn-compression-optimization`](zipnn-compression-optimization/SKILL.md) | `kpbot-codec-model-entropy` | public | 工作场景：在鲲鹏/ARM CPU（含 x86 跨架构复测）上优化 ZipNN 无损压缩库的 C 扩展热路径—— `csrc/zipnn_core.c` 的 pthread 分块 worker、dtype 字节分组与位重排（BF16/FP16… |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/compression-codec/model-entropy/**`
