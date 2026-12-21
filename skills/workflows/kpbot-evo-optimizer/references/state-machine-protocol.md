# 双环自进化状态机与账本契约（`state-machine-protocol`）

本文件定义 `kpbot-evo-optimizer` 中央事务控制器 `scripts/evo_ctl.py` 的状态集合、迁移门禁与 `evo-ledger.json` 字段规范。

## 1. 状态集合与合法迁移

| 当前状态 | 触发命令 | 前置门禁条件 | 下一状态 |
| :--- | :--- | :--- | :--- |
| `INIT_BASELINE` | `evo_ctl.py register-baseline` | 基线指标 `> 0` 且跨轮离散度 `cv_pct <= 5.0%` | `DIAGNOSE_AND_RETRIEVE` |
| `DIAGNOSE_AND_RETRIEVE` | `evo_ctl.py plan-round` | `current_round < max_rounds`、未超时且所选 `direction` 未被冻结 | `CANDIDATE_ROLLOUTS` |
| `CANDIDATE_ROLLOUTS` | `evo_ctl.py record-attempt` + `decide-round` | 各席位已完成编译、Tier-2 静态反汇编与（通过者）独占核 AB/BA 测速 | `RSI_CARD_SYNTHESIS` / `DIAGNOSE_AND_RETRIEVE` / `AUTO_CLOSEOUT` |
| `RSI_CARD_SYNTHESIS` | `evo_ctl.py issue-card` | `card_compiler.py` Schema/极性通过 且 `audit_public_only.py` 零泄漏通过 | `STUDENT_CLEAN_REVERIFY` |
| `STUDENT_CLEAN_REVERIFY` | `evo_ctl.py verify-card` | 至少一路在独立 Subagent 上下文、基于本轮前置父版 `round.parent_sha` 且未覆盖契约 `bench_cmd` 的 Clean Student 通过 Tier-2 `pass` 且 Tier-3 `accepted`（`gain_pct >= min_gain_pct`） | `DIAGNOSE_AND_RETRIEVE` 或 `AUTO_CLOSEOUT` |
| `STUDENT_CLEAN_REVERIFY` | `evo_ctl.py verify-card` | 两路学生均未复现 且 `revision <= max_card_revisions` | `CARD_REPAIR_OR_SPLIT` |
| `CARD_REPAIR_OR_SPLIT` | `evo_ctl.py issue-card` | 经 `breakpoint_diagnose.py` 拆卡或补齐 `Skip` 反例后重新过零泄漏扫描 | `STUDENT_CLEAN_REVERIFY` |
| `AUTO_CLOSEOUT` | `evo_ctl.py finish` | 导出 `EVO_REPORT.md` 与 `memoryhub_candidates.json` | `COMPLETED` |

## 2. 熔断与收敛硬上限

- **同方向连续失败熔断**：同一机制方向累计 `3` 个轮次被拒（`same_direction_fail_limit = 3`），该方向自动进入 `frozen_directions`，后续轮次必须切换其他瓶颈域。
- **收益平台期自动收口**：连续 `3` 个具有有效配对测速的轮次净加速比 `< 1.0%`（`stagnation_limit = 3`），状态自动跳转至 `AUTO_CLOSEOUT`。
- **外环修订上限**：单张策略卡最多允许 `2` 次断点修订（共 `3` 版冻结卡）；仍无法让无辅助学生独立复现时记入 `unverified_cards` 并丢弃，严禁写入策略卡包。
