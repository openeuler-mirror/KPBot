# DPDK 数据面调优与转发热路径优化（microservice 子领域）

覆盖 DPDK 应用从不改业务源码的环境/配置分层调优到转发热路径 C 代码五阶段优化的完整闭环（实战串联见 [`dpdk-tuning-runbook.md`](dpdk-tuning-runbook.md)）。

- 发布插件：`kpbot-ms-dpdk`（Claude Code：`/plugin install kpbot-ms-dpdk@kpbot-marketplace`；install.sh：`--plugins kpbot-ms-dpdk`）
- 所属领域：[微服务与数据面域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json`、实操手册 `dpdk-tuning-runbook.md` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 组内协作

- 应用尚未建立 testpmd/业务基线，或需排查 BIOS / 内核大页与隔离核 / EAL / mbuf 内存池 / PMD 网卡队列 / 功耗低时延配置 → `kptools-dpdk-tuning`（诊断 + 顾问双模式，不改业务源码）
- 配置层体检通过、热点确认在业务转发/收发包代码 → `dpdk-optimization`（线速预算与基线冻结 → worker 核 PMU 瓶颈建模 → 双循环预取/per-lcore 布局/查表解析/NEON/无锁环/mbuf 复用 → 交错 A/B 验证）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`dpdk-optimization`](dpdk-optimization/SKILL.md) | `kpbot-ms-dpdk` | public | DPDK 数据面业务代码性能优化标准流程 — 按"口径确认与线速预算 → 基线冻结 → 热点定位与 瓶颈建模 → 杠杆实施 → A/B 验证与记账"五阶段优化 DPDK 应用转发/收发包热路径代码， 基于 worker 核 PMU（top-… |
| [`kptools-dpdk-tuning`](kptools-dpdk-tuning/SKILL.md) | `kpbot-ms-dpdk` | public | DPDK 应用性能调优 Skill：双模式工作流 |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/microservice/dpdk/**`
