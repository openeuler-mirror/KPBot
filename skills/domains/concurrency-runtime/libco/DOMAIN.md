# libco AArch64 协程切换与共享栈拷贝优化（concurrency-runtime 子领域）

libco 及其衍生栈式协程库在 AArch64 上的上下文切换、共享栈拷贝与验证。默认目标是 libco；其他栈式协程应用只有在共享栈、用户态切换、AArch64 等特征匹配时才作为次级参考，不承诺通用优化。

- 发布插件：kpbot-concurrency-libco（Claude Code：`/plugin install kpbot-concurrency-libco@kpbot-marketplace`；install.sh：`--plugins kpbot-concurrency-libco`）
- 所属领域：[并发运行时域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)

## 目录约定

- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/` 或 `scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）。
- 3 个公开入口技能与 6 个内部方法子技能同级平铺存放，安装后与其他技能平铺同级；内部子技能通过安装后同级路径 `../<父技能>/references/…` 引用父技能自带的共享资料。

## 成员登记纪律

- 每个 libco 成员必须包含 `SKILL.md` 和 `evals/evals.json`；描述写明 libco。
- 描述只写“何时使用 + 作用”，实现细节放在正文与 `references/`。
- 两份共享资料由公开成员自带副本：`other-applicability.md` 在 `libco-aarch64-context-switch`、`libco-schedule-tier-optimization`、`libco-stack-copy-optimization` 中各有一份相同副本；`libco-baseline-and-method-map.md` 在后两者中一致，`libco-aarch64-context-switch` 持有面向上下文切换的版本。修改时同步对应的副本。
- 修改 libco 成员时同步运行并更新各自 `cases/skill-contract/` 下的契约检查。

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`libco-aarch64-context-switch`](libco-aarch64-context-switch/SKILL.md) | `kpbot-concurrency-libco` | public | 用于 libco 在 AArch64 上的上下文切换移植与排障：处理协程切换后整数寄存器、 栈指针或首次启动异常 |
| [`libco-schedule-tier-optimization`](libco-schedule-tier-optimization/SKILL.md) | `kpbot-concurrency-libco` | public | 用于 libco 共享栈拷贝的指令调度与块大小档位调优 |
| [`libco-stack-copy-align64`](libco-stack-copy-align64/SKILL.md) | `kpbot-concurrency-libco` | internal（随父技能 `libco-stack-copy-optimization` 所在的 `kpbot-concurrency-libco` 发布） | 用于 libco 共享栈/大块拷贝的目标地址未对齐 |
| [`libco-stack-copy-block-kernels`](libco-stack-copy-block-kernels/SKILL.md) | `kpbot-concurrency-libco` | internal（随父技能 `libco-stack-copy-optimization` 所在的 `kpbot-concurrency-libco` 发布） | 用于 libco 共享栈的 NEON 块拷贝 |
| [`libco-stack-copy-instruction-schedule`](libco-stack-copy-instruction-schedule/SKILL.md) | `kpbot-concurrency-libco` | internal（随父技能 `libco-schedule-tier-optimization` 所在的 `kpbot-concurrency-libco` 发布） | 用于 libco NEON 块拷贝受 load 延迟/依赖链限制 |
| [`libco-stack-copy-optimization`](libco-stack-copy-optimization/SKILL.md) | `kpbot-concurrency-libco` | public | 用于 libco 共享栈切换的栈拷贝优化 |
| [`libco-stack-copy-remainder`](libco-stack-copy-remainder/SKILL.md) | `kpbot-concurrency-libco` | internal（随父技能 `libco-stack-copy-optimization` 所在的 `kpbot-concurrency-libco` 发布） | 用于 libco 共享栈拷贝的尾部或小尺寸余数 |
| [`libco-stack-copy-save-swap`](libco-stack-copy-save-swap/SKILL.md) | `kpbot-concurrency-libco` | internal（随父技能 `libco-stack-copy-optimization` 所在的 `kpbot-concurrency-libco` 发布） | 用于 libco 共享栈切换的栈换出/换入拷贝 |
| [`libco-stack-copy-tier-tuning`](libco-stack-copy-tier-tuning/SKILL.md) | `kpbot-concurrency-libco` | internal（随父技能 `libco-schedule-tier-optimization` 所在的 `kpbot-concurrency-libco` 发布） | 用于 libco 共享栈拷贝的块大小/tier 选择 |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/concurrency-runtime/libco/**`
