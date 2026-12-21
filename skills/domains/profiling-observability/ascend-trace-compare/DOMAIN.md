# 昇腾 Profiling 前后对比与专项 Diff（profiling-observability 子领域）

两份或多步昇腾 NPU profiling 的统一对比编排入口（compare-hub）、步耗时与四分类总览对比，以及算子统计、enqueue/dequeue 下发排队、设备气泡、Free 子类、算子融合、H2D/D2H 拷贝、Python 调用栈与单采集内 step 组专项对比。

- 发布插件：`kpbot-prof-ascend-compare`（Claude Code：`/plugin install kpbot-prof-ascend-compare@kpbot-marketplace`；install.sh：`--plugins kpbot-prof-ascend-compare`）
- 所属领域：[Profiling 采集与分析域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`kptools-ascend-profiling-compare`](kptools-ascend-profiling-compare/SKILL.md) | `kpbot-prof-ascend-compare` | public | 对比两份 Ascend/torch_npu profiling（优化前后、配置/版本差异、或同负载两次采集）， 输出步耗时、四分类、算子/通信/Host API 的变化与瓶颈迁移，并区分“实质变化”和“数据波动” |
| [`kptools-ascend-profiling-compare-bubble`](kptools-ascend-profiling-compare-bubble/SKILL.md) | `kpbot-prof-ascend-compare` | public | 设备气泡窗口专项：在 Ascend/torch_npu profiling 的设备时间轴上定位「应执行而空闲」的窗口， 给出位置（绝对起止时间戳）、时长与三类归因（不可归因空窗 / 通信等待 / 同步），并支持两份采集前后对比 |
| [`kptools-ascend-profiling-compare-dequeue`](kptools-ascend-profiling-compare-dequeue/SKILL.md) | `kpbot-prof-ascend-compare` | public | 专项对比：两份 Ascend/torch_npu profiling 的 host dequeue（排队等待）时延—— 下发完成到设备 kernel 启动的等待分布（p50/p95）、每步等待总量、等待在运行时间中的占比 |
| [`kptools-ascend-profiling-compare-enqueue`](kptools-ascend-profiling-compare-enqueue/SKILL.md) | `kpbot-prof-ascend-compare` | public | 专项对比：两份 Ascend/torch_npu profiling 的 host 下发（enqueue）时延—— 每算子下发耗时分布（p50/p95）、下发→设备启动延迟、每步下发总量、下发与设备执行的重叠比 |
| [`kptools-ascend-profiling-compare-free`](kptools-ascend-profiling-compare-free/SKILL.md) | `kpbot-prof-ascend-compare` | public | 专项分析/对比：把 profiling 里的设备空闲（Free）拆成可行动的子类—— host_busy（host 忙但没下发）、sync_wait（等同步）、dispatch_gap（下发完成但设备没启动）、 comm_align（通信依… |
| [`kptools-ascend-profiling-compare-fusion`](kptools-ascend-profiling-compare-fusion/SKILL.md) | `kpbot-prof-ascend-compare` | public | 专项对比：验证算子融合效果——融合前后算子数量变化、kernel 序列「N 个旧 kernel → 1 个新 kernel」 的合并证据（三级证据等级）、kernel 时长与收益归因 |
| [`kptools-ascend-profiling-compare-h2d-d2h`](kptools-ascend-profiling-compare-h2d-d2h/SKILL.md) | `kpbot-prof-ascend-compare` | public | 专项对比：两份 Ascend/torch_npu profiling 的主机-设备数据搬运（H2D/D2H/D2D）—— 拷贝次数、字节数、带宽、方向分布、与计算的重叠率、同步（阻塞型）拷贝占比 |
| [`kptools-ascend-profiling-compare-hub`](kptools-ascend-profiling-compare-hub/SKILL.md) | `kpbot-prof-ascend-compare` | public | NPU profiling 对比体系的统一入口（`kptools-ascend-profiling-*` 工具家族内）：接收 1~2 份 Ascend/torch_npu profiling，自动调度算子、拷贝、流结构、气泡、融合、调用栈、… |
| [`kptools-ascend-profiling-compare-opstats`](kptools-ascend-profiling-compare-opstats/SKILL.md) | `kpbot-prof-ascend-compare` | public | 专项对比：两份 Ascend/torch_npu profiling 的算子维度差异——算子种类数、每步调用次数、 shape 漂移、单算子时延分位数（p50/p95/p99）、新增/消失算子清单 |
| [`kptools-ascend-profiling-compare-stack`](kptools-ascend-profiling-compare-stack/SKILL.md) | `kpbot-prof-ascend-compare` | public | 只做两份有栈 NPU trace 的 Python 调用栈 diff：函数新增/消失、self 时间变化的双向 Top N、 关键调用路径变化，并显式给出名称归一化与机械层折叠口径 |
| [`kptools-ascend-profiling-compare-steps`](kptools-ascend-profiling-compare-steps/SKILL.md) | `kpbot-prof-ascend-compare` | public | 单份采集内的 step / step 组对比：在同一份 Ascend/torch_npu profiling 里比较两组 step （或任意两步），用 MAD 噪声判定（逐对 Δ 中位数 + 相对下限 + 方向检查 |
<!-- END GENERATED:members -->

## 子领域说明

面向优化前后、版本/配置变更或单份采集内不同 step 组的 A/B profiling 对比套件：`kptools-ascend-profiling-compare-hub` 作为统一编排器按 A.1 信封协议聚合各章节，`kptools-ascend-profiling-compare` 给出步耗时与四分类总览，其余专项技能分别定位算子时延与 shape 漂移、Host 下发与队列等待、设备气泡、Free 构成变化、算子融合证据、H2D/D2H 带宽重叠及有栈 Python 调用树差异。

### Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/profiling-observability/ascend-trace-compare/**`
