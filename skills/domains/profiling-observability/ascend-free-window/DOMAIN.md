# 昇腾 Profiling 设备空闲（Free）窗口归因（profiling-observability 子领域）

单份昇腾 NPU profiling 的 Free 空闲窗口统一推导、窗口前后相邻算子定位、重叠 Host 调用栈与函数行为分析、五分类与可行动六子类拆解，以及窗口集合统计画像（分位数、周期性、Pareto）。

- 发布插件：`kpbot-prof-ascend-free`（Claude Code：`/plugin install kpbot-prof-ascend-free@kpbot-marketplace`；install.sh：`--plugins kpbot-prof-ascend-free`）
- 所属领域：[Profiling 采集与分析域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`kptools-ascend-profiling-free-breakdown`](kptools-ascend-profiling-free-breakdown/SKILL.md) | `kpbot-prof-ascend-free` | public | 把单份 Ascend/torch_npu profiling 四分类里的 Free（设备空闲）拆成可行动子类： host_busy（host 计算/框架占用）、sync_wait（host 阻塞等设备）、dispatch_gap （已下发未… |
| [`kptools-ascend-profiling-free-classify`](kptools-ascend-profiling-free-classify/SKILL.md) | `kpbot-prof-ascend-free` | public | T5-4：把单份 Ascend/torch_npu profiling 的 Free 窗口归类为「下发 / 通信 / H2D / AICPU / else」 五类，输出每类占比、时长分布、Top-N、Pareto 与 else 子原因 |
| [`kptools-ascend-profiling-free-function-behavior`](kptools-ascend-profiling-free-function-behavior/SKILL.md) | `kpbot-prof-ascend-free` | public | T5-5：分析 Free 窗口内 host 函数在做什么（attention / MoE / MLP / norm / kv-cache / sync / lock / 前端开销…），并把窗口/算子关联到 layer、模块、op 类型和 s… |
| [`kptools-ascend-profiling-free-host-stack`](kptools-ascend-profiling-free-host-stack/SKILL.md) | `kpbot-prof-ascend-free` | public | T5-3：取与 Free 窗口重叠的 host 调用栈，按线程 / 函数 self / 调用路径 / 类别聚合， 输出每窗口 top 栈、线程分布、syscall/锁/GIL/分配/HCCL/同步/前端等类别与覆盖度 |
| [`kptools-ascend-profiling-free-next-op`](kptools-ascend-profiling-free-next-op/SKILL.md) | `kpbot-prof-ascend-free` | public | T5-2：给定 Free 窗口，找窗口结束之后第一个 Computing 算子，输出算子名、op type、耗时、 stream、step，以及“Free 结束 → 该算子开始”的 gap |
| [`kptools-ascend-profiling-free-prev-op`](kptools-ascend-profiling-free-prev-op/SKILL.md) | `kpbot-prof-ascend-free` | public | T5-1：给定 Free 窗口，找窗口起点前最近完成的 Computing 算子（AI_CORE / AI_VECTOR_CORE / MIX_AIC / MIX_AIV / AI_CPU / DSA_SQE），输出算子名、op type、… |
| [`kptools-ascend-profiling-free-window-stats`](kptools-ascend-profiling-free-window-stats/SKILL.md) | `kpbot-prof-ascend-free` | public | T5-12：Free 窗口集合统计画像——时长分布/分位数（p50/p95/p99）、log 直方图、ACF 周期、 时长聚类、Top-N、Pareto/Gini，并按 free-classify 的五分类（下发/通信/H2D/AICPU/… |
| [`kptools-ascend-profiling-free-windows`](kptools-ascend-profiling-free-windows/SKILL.md) | `kpbot-prof-ascend-free` | public | T5-0：单份 Ascend/torch_npu profiling 的 Free 窗口统一推导，按冻结口径输出带 step/时间戳/来源/证据的窗口列表（JSON），供人工查看或 T5-1~T5-16 画像分析作为可选输入 |
<!-- END GENERATED:members -->

## 子领域说明

聚焦昇腾 NPU 时间轴上设备空闲（Free）窗口的细粒度归因链路（T5-0 ~ T5-5、T5-12 及可行动子类拆解）：从冻结口径提取 Free 窗口列表出发，串联窗口边界前后算子、重叠 Host 调用栈、模块/算子层函数行为、五分类（下发/通信/H2D/AICPU/else）与集合统计画像，定位导致 NPU 断流的 Host 侧或同步根因。

### Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/profiling-observability/ascend-free-window/**`
