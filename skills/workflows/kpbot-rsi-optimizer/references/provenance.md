# 架构溯源与开源许可说明（Provenance）

## 1. 设计来源

`kpbot-rsi-optimizer` 工作流由两部分思想与工程规范融合构建：

1. **外层团队自进化循环思想（EAT — Evolving Agent Teams）**：
   - 上游参考项目：`https://github.com/caoshiyi/EAT`（论文 *Evolving Agent Teams*，NeurIPS 2026，arXiv:2610.36848，许可证 **Apache-2.0**）。
   - 借鉴概念：Supervisor“只产出 `TEAM_CONFIG`、不直接修改解法代码”的职责分离、“平台期归因于团队结构而非问题本身”的反思进化循环，以及 `---BEGIN TEAM_CONFIG---` / `### Role:` / `## Workflow` 分阶段自由格式 Markdown 契约。
2. **鲲鹏服务与全栈性能优化 RSI 体系（KPBot 原生设计与上游改编件）**：
   - **上游改编组件（Apache-2.0，已修改）**：`scripts/parse_team_config.py` 改编自上游 `caoshiyi/EAT` 的 `agent_team/parse_team_config.py`（Apache-2.0），主要修改摘要：新增 `Produces` / `Consumes` 产物依赖校验、`Target Lock`（`shared_read` / `exclusive`）冲突检测与自动串行重排、`Recommended Skills` 提取及标准 `team_plan.json` 落盘。
   - **KPBot 全新编写组件（Mulan PSL v2）**：其余 Python 引擎（`scripts/rsi_harness.py`、`scripts/rsi_adjudicate.py`、`scripts/rsi_collect_coordinator.py`、`scripts/rsi_ceiling_calc.py`、`scripts/rsi_resource_guard.py`、`scripts/rsi_experience_bridge.py`、`scripts/query_kpbot_skills.py`）均为面向 KPBot 多平台架构全新编写，新增了：
     - 跨节点同窗取证与 SHA-256 交接核验（P0-1 / P1-1）；
     - 基于 USE 方法论的资源容量上界与机制/业务 SLA 双轨核算（P0-2）；
     - 父基线 `A` 与现场观测态分离、`ACCEPT / REJECT / INCONCLUSIVE / RECOVERY_FAILED` 四态裁决、LIFO 回退恢复及断点幂等重启（P0-3 / P1-2）；
     - 联动 `catalog/capabilities.json` 与 `kpbot-manifest.json` 的环境感知技能推荐（P1-1）；
     - 联动 `skill://memoryhub` 与 `skill://evolve-skill` 的跨服务经验复验与晋级闭环（P1-3）。

## 2. 许可证合规

- 上游 EAT 声明（`NOTICE`）：`EAT: Evolving Agent Teams — Copyright 2026 the EAT authors`。
- 上游 EAT 采用 **Apache License, Version 2.0**（全文见同目录 `LICENSE-Apache-2.0.txt`，与 KPBot 仓库的 **Mulan PSL v2** 兼容）。
- 相关第三方开源声明已同步登记于仓库根目录 `THIRD PARTY OPEN SOURCE SOFTWARE NOTICE`。
