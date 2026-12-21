# 媒体算子、哈希表与通用定时器热路径优化（simd-codegen 子领域）

覆盖 Linux AArch64 媒体计算密集型算子工作流、通用哈希表四阶段优化及高频自旋/轮询热路径的 ARM 通用定时器指令替换。

- 发布插件：kpbot-simd-media-containers（Claude Code：`/plugin install kpbot-simd-media-containers@kpbot-marketplace`；install.sh：`--plugins kpbot-simd-media-containers`）
- 所属领域：[向量化与代码生成域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 组内协作

- 媒体算子工作流：音视频/图像处理等计算密集型算子的 `origin` / `summary` / `optimize` 三模式优化走 `multimedia-code-optimizer`（仅在支持其执行协议的 `claude` 与 `workbuddy` 平台分发）。
- 哈希表与容器查找：自研或 `absl::flat_hash_map` / `robin_hood` / F14 等哈希表按“链路识别 → 瓶颈建模 → 仿真测试 → 杠杆实施”四阶段优化走 `hashmap-optimization`。
- 自旋与超时轮询热路径：循环内高频 `Clock::now()` / `clock_gettime` 替换为 `mrs cntvct_el0` + `cntfrq_el0` 寄存器直读走 `generic-timer-optimization`。

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`generic-timer-optimization`](generic-timer-optimization/SKILL.md) | `kpbot-simd-media-containers` | public | 在 aarch64 热路径（自旋等待、轮询、超时判定循环）中用 ARM 通用定时器寄存器（mrs cntvct_el0 + cntfrq_el0）直接读取时间，替换循环内每轮迭代的 Clock::now()/clock_gettime vD… |
| [`hashmap-optimization`](hashmap-optimization/SKILL.md) | `kpbot-simd-media-containers` | public | 哈希表性能优化标准流程 — 按"识别调用链路 → 瓶颈建模 → 仿真测试 → 杠杆实施"四阶段优化 hashmap，基于 PMU/top-down/SPE 数据判定访存延迟、计算、带宽三类瓶颈，查杠杆知识库 （预取流水线/锁行写意图预取/S… |
| [`multimedia-code-optimizer`](multimedia-code-optimizer/SKILL.md) | `kpbot-simd-media-containers` | public | Linux AArch64 媒体与计算密集型代码优化的统一入口，每次调用都先让用户重新选择 origin／summary／optimize 三种模式（不复用上次选择，也不因请求里提到某个模式而跳过确认）：origin 用领域优化知识与微架构… |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/simd-codegen/media-containers/**`
