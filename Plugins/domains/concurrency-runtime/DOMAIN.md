# 并发运行时域

libco、folly、跨线程交接、异步化（领域范围见 [仓库结构与技能规范 §4](../../../docs/repo-structure.md)）。本域目录由各包目录中 `domain: concurrency-runtime` 的技能迁入而成；其中 libco 家族原先以 `skills/libco/` 分组的领域文档为约定，该约定在“子域：libco”一节保留并按新布局改写。技能一律按名引用，安装后与其他技能平铺同级。

## 成员

| Skill | 职责 | 取自技能 frontmatter 的 description 首句 |
|---|---|---|
| [`folly-future-optimization`](folly-future-optimization/SKILL.md) | folly future/promise 异步链路性能优化 — 按"生产画像 → 上游 diff → 单变量 A/B → 归属判决 → 分配器对照"五步流程优化 C++ 服务中的 folly 依赖热点，覆盖 Core/SharedPromise 构造分配、类型擦除开销、线程池调度三类热点家族 |
| [`libco-aarch64-context-switch`](libco-aarch64-context-switch/SKILL.md) | 用于 libco 在 AArch64 上的上下文切换移植与排障：处理协程切换后整数寄存器、 栈指针或首次启动异常 |
| [`libco-schedule-tier-optimization`](libco-schedule-tier-optimization/SKILL.md) | 用于 libco 共享栈拷贝的指令调度与块大小档位调优 |
| [`libco-stack-copy-align64`](libco-stack-copy-align64/SKILL.md) | 用于 libco 共享栈/大块拷贝的目标地址未对齐（内部子技能，父技能 `libco-stack-copy-optimization`） |
| [`libco-stack-copy-block-kernels`](libco-stack-copy-block-kernels/SKILL.md) | 用于 libco 共享栈的 NEON 块拷贝（内部子技能，父技能 `libco-stack-copy-optimization`） |
| [`libco-stack-copy-instruction-schedule`](libco-stack-copy-instruction-schedule/SKILL.md) | 用于 libco NEON 块拷贝受 load 延迟/依赖链限制（内部子技能，父技能 `libco-schedule-tier-optimization`） |
| [`libco-stack-copy-optimization`](libco-stack-copy-optimization/SKILL.md) | 用于 libco 共享栈切换的栈拷贝优化 |
| [`libco-stack-copy-remainder`](libco-stack-copy-remainder/SKILL.md) | 用于 libco 共享栈拷贝的尾部或小尺寸余数（内部子技能，父技能 `libco-stack-copy-optimization`） |
| [`libco-stack-copy-save-swap`](libco-stack-copy-save-swap/SKILL.md) | 用于 libco 共享栈切换的栈换出/换入拷贝（内部子技能，父技能 `libco-stack-copy-optimization`） |
| [`libco-stack-copy-tier-tuning`](libco-stack-copy-tier-tuning/SKILL.md) | 用于 libco 共享栈拷贝的块大小/tier 选择（内部子技能，父技能 `libco-schedule-tier-optimization`） |

## 目录约定

- 技能直接平铺为 `Plugins/domains/concurrency-runtime/<skill>/SKILL.md`；本目录恒带 `DOMAIN.md`（安装器据此识别为分组）。目录内不放置共享的 `references/` 或 `scripts/`：安装器会把它们回退复制给本域每个缺少该目录的技能，改变安装产物；共享资料由各成员自带副本。
- 域级用例放在 `cases/`，不参与安装。
- 新增成员只在本文件登记，不修改全局路由表或插件 `README.md`；`skill.yaml` 以 `domain: concurrency-runtime` 声明位置、以 `package` 声明所属发布包。

## 子域：libco

libco 及其衍生库的上下文切换、共享栈拷贝与验证。默认目标是 libco；其他栈式协程应用只有在共享栈、用户态切换、AArch64 等特征匹配时才作为次级参考，不承诺通用优化。

### 成员登记纪律（libco）

- 每个 libco 成员必须包含 `SKILL.md` 和 `evals/evals.json`；描述写明 libco。
- 描述只写“何时使用 + 作用”，实现细节放在正文与 `references/`。
- 两份共享资料由公开成员自带副本：`other-applicability.md` 在 `libco-aarch64-context-switch`、`libco-schedule-tier-optimization`、`libco-stack-copy-optimization` 中各有一份相同副本；`libco-baseline-and-method-map.md` 在后两者中一致，`libco-aarch64-context-switch` 持有面向上下文切换的版本。修改时同步对应的副本。
- libco 成员之间不互相依赖；跨领域复用只作为次级参考。内部子技能通过安装后同级路径 `../<父技能>/references/…` 引用父技能的共享资料，父技能自带这些资料。
- 修改 libco 成员时同步更新 `cases/skill-contract` 的检查范围。

## Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/concurrency-runtime/**`
