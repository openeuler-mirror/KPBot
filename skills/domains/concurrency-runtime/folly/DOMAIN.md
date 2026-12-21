# Meta Folly C++ 异步链路性能优化（concurrency-runtime 子领域）

面向以 Meta Folly 为异步基础设施的 C++ 服务，覆盖 `folly::Future` / `Promise` / `SharedPromise` / `Function` 回调链的热点画像、上游基线对比、单变量交替 A/B、镜像微基归属判决及三方分配器对照收尾。

- 发布插件：kpbot-concurrency-folly（Claude Code：`/plugin install kpbot-concurrency-folly@kpbot-marketplace`；install.sh：`--plugins kpbot-concurrency-folly`，自动安装硬依赖 kpbot-tools-ab-bench）
- 所属领域：[并发运行时域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 组内协作与外部工具联动

- 单变量交替 A/B 测量协议、分配器三方 LD_PRELOAD 对照与产物编译参数取证分别复用 kpbot-tools-ab-bench 插件中的 `alternating-ab-protocol`、`allocator-ab-trial` 与 `binary-compile-forensics`（已声明为硬依赖随插件自动安装）。
- 编译参数选型与指令流水线分析可按需联动 `compiler-flag-tuning` 与 `llvm-mca-analysis`；不涉及 folly 链路的独立分配器/加速库选型见 app-tuner 的 `performance-library-selection`。

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`folly-future-optimization`](folly-future-optimization/SKILL.md) | `kpbot-concurrency-folly` | public | folly future/promise 异步链路性能优化 — 按"生产画像 → 上游 diff → 单变量 A/B → 归属判决 → 分配器对照"五步流程优化 C++ 服务中的 folly 依赖热点，覆盖 Core/SharedPromi… |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/concurrency-runtime/folly/**`
