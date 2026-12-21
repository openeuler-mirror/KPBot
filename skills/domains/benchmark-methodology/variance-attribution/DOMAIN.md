# Benchmark 多轮波动归因（benchmark-methodology 子领域）

提供 Linux benchmark 多轮快慢样本的只读波动归因能力（原 `benchmark-update/` 分组）。三个波动归因技能消费同一份 `benchmark-comparison/v1` 快慢样本契约，分别判定波动来自工作量变化、CPU 执行效率变化还是关键路径等待增加。

- 发布插件：kpbot-bench-variance-attribution（支持 `claude / opencode / codex / trae / workbuddy`，不含 `dsh`；Claude Code：`/plugin install kpbot-bench-variance-attribution@kpbot-marketplace`；install.sh：`--plugins kpbot-bench-variance-attribution`）
- 所属领域：[基准方法论域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 域内路由与准入纪律

1. 尚未证明每轮工作量相同，或怀疑输入混合、重试、回源、GC/fallback 工作变化 → `benchmark-workload-variance`（输出 `benchmark-workload-variance-decision/v1`）。
2. 工作量与单位工作量指令数已可比，单位工作量 `task-clock` 增加 → `benchmark-cpu-efficiency-variance`（输出 `benchmark-cpu-efficiency-variance-decision/v1`）。
3. 工作量与 CPU 执行成本已可比，但墙钟时间仍增加 → `benchmark-wait-variance`（输出 `benchmark-wait-variance-decision/v1`）。

三个波动归因入口各自只交付独立只读判定，不自动修改系统配置或隐式发起现场采样；缺少预声明阈值与计数质量声明时必须返回 `blocked` 或 `inconclusive`。

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`benchmark-cpu-efficiency-variance`](benchmark-cpu-efficiency-variance/SKILL.md) | `kpbot-bench-variance-attribution` | public | 当 Linux benchmark 的工作量和单位工作量指令数已可比，需要判断波动是否由同样工作在 CPU 上执行更久引起时使用 |
| [`benchmark-wait-variance`](benchmark-wait-variance/SKILL.md) | `kpbot-bench-variance-attribution` | public | 当 Linux benchmark 的工作量和 CPU 执行成本已可比，需要判断波动是否由调度延迟、cgroup 节流、锁、I/O、缺页、GC 停顿或下游等待引起时使用 |
| [`benchmark-workload-variance`](benchmark-workload-variance/SKILL.md) | `kpbot-bench-variance-attribution` | public | 当 Linux benchmark 的快慢样本已有同口径工作量和耗时记录，需要判断波动是否由实际工作量、输入混合、重试或执行路径变化引起时使用 |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/benchmark-methodology/variance-attribution/**`
