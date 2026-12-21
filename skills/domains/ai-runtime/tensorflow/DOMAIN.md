# TensorFlow CPU 推理优化（ai-runtime 子领域）

鲲鹏/ARM CPU 上 TensorFlow 推理与 Serving 的端到端优化工作流：环境核验、多维 profiling、Grappler 图重写融合、自定义 fused kernel（含 KDNN 接入）、正确性/收益三重验证与容量压测。

- 发布插件：`kpbot-ai-tensorflow`（Claude Code：`/plugin install kpbot-ai-tensorflow@kpbot-marketplace`；install.sh：`--plugins kpbot-ai-tensorflow`）
- 所属领域：[AI 运行时域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`tf-benchmark`](tf-benchmark/SKILL.md) | `kpbot-ai-tensorflow` | public | 运行 TF 推理端到端压测（benchmark_test.sh），后台 nohup 跑 + 轮询 results.csv，解析 QPS/P99/CPU，并做 QPS 容量扫描找饱和点 |
| [`tf-env-verify`](tf-env-verify/SKILL.md) | `kpbot-ai-tensorflow` | public | 验证 TF 推理优化的环境（本地/远程环境询问与记录、测试方法确认、远程执行链路、binary 部署与 kernel 符号检查、进程/端口/gflags 状态、编译产物核对、server 启动与 ready 判定），用于鲲鹏 aarch64… |
| [`tf-graph-optimize`](tf-graph-optimize/SKILL.md) | `kpbot-ai-tensorflow` | public | 编写 TF 图优化规则（Grappler remapper / graph_optimizer PatternRewriter），实现算子融合（MatMul、QKV、激活、bias 等），含 matcher 模式匹配、门控注册和匹配验证 |
| [`tf-inference-opt`](tf-inference-opt/SKILL.md) | `kpbot-ai-tensorflow` | public | Optimize TensorFlow CPU inference and serving through profiling, graph rewrites, operator-library integration, thread sc… |
| [`tf-inference-optimizer`](tf-inference-optimizer/SKILL.md) | `kpbot-ai-tensorflow` | public | TF 推理优化统一工作流（主入口），编排「环境验证 → 基线建立(极限测试) → 多维 profiling(静态图/trace/perf) → 优化迭代(逐优化点 subagent) → 报告」全流程，含滚动 baseline、候选池多维路… |
| [`tf-kernel-optimize`](tf-kernel-optimize/SKILL.md) | `kpbot-ai-tensorflow` | public | 编写 TF 自定义 fused op/kernel（REGISTER_OP + REGISTER_KERNEL_BUILDER、grouped GEMM、KDNN 后端），并处理 BUILD 依赖、链接和编译选项，让 kernel 真正编译… |
| [`tf-profile-collector`](tf-profile-collector/SKILL.md) | `kpbot-ai-tensorflow` | public | TF 推理多维性能采集编排 |
| [`tf-result-verify`](tf-result-verify/SKILL.md) | `kpbot-ai-tensorflow` | public | 验证 TF 推理优化的正确性和收益，从三个维度交叉印证：正确性用例测试（正确性）、op 级 trace 对比、端到端 QPS/P99/CPU 对比，并做收益归因 |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/ai-runtime/tensorflow/**`
