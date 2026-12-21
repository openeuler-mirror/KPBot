# OLAP 分析引擎（database-storage 子领域）

ClickHouse 与 Apache Doris 的部署、环境检查与有界只读基准。

- 发布插件：`kpbot-db-olap`（Claude Code：`/plugin install kpbot-db-olap@kpbot-marketplace`；install.sh：`--plugins kpbot-db-olap`）
- 所属领域：[数据库与存储域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`clickhouse-deployment-benchmark`](clickhouse-deployment-benchmark/SKILL.md) | `kpbot-db-olap` | public | 部署或验证 ClickHouse，运行连接检查、正确性验证与可复现的性能基准 |
| [`doris-deployment-benchmark`](doris-deployment-benchmark/SKILL.md) | `kpbot-db-olap` | public | 部署或验证 Apache Doris，运行健康检查、正确性验证与可复现的性能基准 |
| [`kptools-clickhouse-benchmark`](kptools-clickhouse-benchmark/SKILL.md) | `kpbot-db-olap` | public | 当需要对已有 ClickHouse 服务执行有界、可复现的合成 SELECT 只读基准时使用 |
| [`kptools-clickhouse-environment-check`](kptools-clickhouse-environment-check/SKILL.md) | `kpbot-db-olap` | public | 当需要在 ClickHouse 基准测试前只读检查已有安装、非默认端点、认证、版本接口和必要资源时使用 |
| [`kptools-doris-benchmark`](kptools-doris-benchmark/SKILL.md) | `kpbot-db-olap` | public | 当用户要求对已有 Doris 实例实际运行有界、只读 SELECT 合成查询测量，采集多轮客户端往返时延、吞吐和精确结果计数时使用 |
| [`kptools-doris-environment-check`](kptools-doris-environment-check/SKILL.md) | `kpbot-db-olap` | public | 当用户要求在 Doris 查询基准前只读检查已有实例、MySQL 客户端、非默认 FE 端点、认证、版本或 FE/BE 前置条件时使用 |
<!-- END GENERATED:members -->

## 域内路由

- 部署或验证 ClickHouse / Doris 并跑可复现基准 → `clickhouse-deployment-benchmark` / `doris-deployment-benchmark`
- 对已有实例做只读前置检查 → `kptools-clickhouse-environment-check` / `kptools-doris-environment-check`
- 对已有实例跑有界、只读的合成 SELECT 基准 → `kptools-clickhouse-benchmark` / `kptools-doris-benchmark`
