# 并发运行时域

libco、folly、跨线程交接、异步化（领域范围见 [仓库结构与技能规范 §4](../../../docs/governance/repo-structure.md)）。

本域已按子领域拆分（[仓库结构 §1.2](../../../docs/governance/repo-structure.md)）：**每个子领域是一个目录、一个可单独安装的插件，也是一个负责人边界**。子领域在 [`domain.yaml`](domain.yaml) 中登记（插件名、范围、owners），各子领域目录下的 `DOMAIN.md` 记录其成员、域内路由与评审口径。跨领域通用的 RPC 批处理与跨线程 eventfd 完成队列交接位于 [`skills/tools/`](../../tools/README.md)（随 kpbot-tools-async 发布）。技能一律按名引用，安装后与其他技能平铺同级。

## 子领域

<!-- BEGIN GENERATED:subdomains (tools/build_domain_docs.py) -->
| 子领域 | 目录 | 插件 | 技能数 | 范围 |
|---|---|---|---|---|
| [libco AArch64 协程切换与共享栈拷贝优化](libco/DOMAIN.md) | `libco/` | `kpbot-concurrency-libco` | 9 | libco 及栈式协程库在 AArch64 上的上下文切换移植排障、共享栈换入换出与 NEON 块拷贝优化（含对齐/余数/块核子技能）、指令调度与块大小档位调优 |
| [Meta Folly C++ 异步链路性能优化](folly/DOMAIN.md) | `folly/` | `kpbot-concurrency-folly` | 1 | C++ 服务中 folly::Future/Promise 异步热路径的五步优化流程：生产 self 火焰图画像、上游版本 diff、单变量交替 A/B、镜像微基归属判决与 glibc/jemalloc/tcmalloc 三方分配器对照 |

整域安装用 bundle 插件 `kpbot-concurrency-runtime`（依赖上表全部插件，本身不含技能）。
<!-- END GENERATED:subdomains -->

## 安装

- 单个子领域：Claude Code 用 `/plugin install <插件>@kpbot-marketplace`；install.sh 用 `bash install.sh project <claude|opencode|codex|dsh> --plugins <插件>[,<插件>...]`。安装 kpbot-concurrency-folly 时会自动带上硬依赖 kpbot-tools-ab-bench（含分配器三方对照、单变量交替 A/B 与二进制编译参数取证）；kpbot-concurrency-libco 零外部插件依赖。
- 整个领域：安装 bundle 插件 kpbot-concurrency-runtime。
- 不带 `--plugins` 时，安装器仍安装全部插件（含本域全部子领域），行为与拆分前一致。

## 跨子领域路由

- libco 在 AArch64 上的上下文切换排障、共享栈换入换出与 NEON 块拷贝优化、指令调度与块档位调优 → [libco 子领域](libco/DOMAIN.md)（kpbot-concurrency-libco）
- C++ 服务中 Meta Folly `Future`/`Promise`/`SharedPromise`/`then` 回调链热点画像、归属判决与分配器三方对照 → [Folly 子领域](folly/DOMAIN.md)（kpbot-concurrency-folly）
- 跨领域通用 RPC 请求批处理或回调线程到事件循环的跨线程完成队列交接 → kpbot-tools-async（位于 [`skills/tools/`](../../tools/README.md)）

## 目录约定

- 领域根目录只放 `domain.yaml`、`DOMAIN.md` 与已登记的子领域目录；子领域目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（`tools/validate_catalog.py` R10）。
- 新增技能：放进对应子领域目录，`skill.yaml` 声明 `domain: concurrency-runtime`、`subdomain: <子领域>`、`package: <子领域插件>`（R11）；正文按名提到的其他插件技能写进 `requires` 或 `suggests`（R12）。
- 成员表与子领域索引由 `tools/build_domain_docs.py` 生成，不手改；手写内容放在生成区块之外。

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 子领域 | 发布插件 | description 首句 |
|---|---|---|---|
| [`folly-future-optimization`](folly/folly-future-optimization/SKILL.md) | Meta Folly C++ 异步链路性能优化 | `kpbot-concurrency-folly` | folly future/promise 异步链路性能优化 — 按"生产画像 → 上游 diff → 单变量 A/B → 归属判决 → 分配器对照"五步流程优化 C++ 服务中的 folly 依赖热点，覆盖 Core/SharedPromi… |
| [`libco-aarch64-context-switch`](libco/libco-aarch64-context-switch/SKILL.md) | libco AArch64 协程切换与共享栈拷贝优化 | `kpbot-concurrency-libco` | 用于 libco 在 AArch64 上的上下文切换移植与排障：处理协程切换后整数寄存器、 栈指针或首次启动异常 |
| [`libco-schedule-tier-optimization`](libco/libco-schedule-tier-optimization/SKILL.md) | libco AArch64 协程切换与共享栈拷贝优化 | `kpbot-concurrency-libco` | 用于 libco 共享栈拷贝的指令调度与块大小档位调优 |
| [`libco-stack-copy-align64`](libco/libco-stack-copy-align64/SKILL.md) | libco AArch64 协程切换与共享栈拷贝优化 | `kpbot-concurrency-libco` | 用于 libco 共享栈/大块拷贝的目标地址未对齐 |
| [`libco-stack-copy-block-kernels`](libco/libco-stack-copy-block-kernels/SKILL.md) | libco AArch64 协程切换与共享栈拷贝优化 | `kpbot-concurrency-libco` | 用于 libco 共享栈的 NEON 块拷贝 |
| [`libco-stack-copy-instruction-schedule`](libco/libco-stack-copy-instruction-schedule/SKILL.md) | libco AArch64 协程切换与共享栈拷贝优化 | `kpbot-concurrency-libco` | 用于 libco NEON 块拷贝受 load 延迟/依赖链限制 |
| [`libco-stack-copy-optimization`](libco/libco-stack-copy-optimization/SKILL.md) | libco AArch64 协程切换与共享栈拷贝优化 | `kpbot-concurrency-libco` | 用于 libco 共享栈切换的栈拷贝优化 |
| [`libco-stack-copy-remainder`](libco/libco-stack-copy-remainder/SKILL.md) | libco AArch64 协程切换与共享栈拷贝优化 | `kpbot-concurrency-libco` | 用于 libco 共享栈拷贝的尾部或小尺寸余数 |
| [`libco-stack-copy-save-swap`](libco/libco-stack-copy-save-swap/SKILL.md) | libco AArch64 协程切换与共享栈拷贝优化 | `kpbot-concurrency-libco` | 用于 libco 共享栈切换的栈换出/换入拷贝 |
| [`libco-stack-copy-tier-tuning`](libco/libco-stack-copy-tier-tuning/SKILL.md) | libco AArch64 协程切换与共享栈拷贝优化 | `kpbot-concurrency-libco` | 用于 libco 共享栈拷贝的块大小/tier 选择 |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`domain.yaml`](domain.yaml)
- 评审范围：`skills/domains/concurrency-runtime/**`
