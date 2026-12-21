# Apache Kafka 部署检查与性能基准（bigdata-stream 子领域）

Apache Kafka 集群只读环境探针、部署与健康校验，以及可复现的多轮合成负载吞吐与延迟基准测试。

- 发布插件：`kpbot-bigdata-kafka`（Claude Code：`/plugin install kpbot-bigdata-kafka@kpbot-marketplace`；install.sh：`--plugins kpbot-bigdata-kafka`）
- 所属领域：[大数据与流处理域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`kafka-deployment-benchmark`](kafka-deployment-benchmark/SKILL.md) | `kpbot-bigdata-kafka` | public | 部署或验证 Apache Kafka，运行健康检查、正确性验证与可复现的性能基准 |
| [`kptools-kafka-benchmark`](kptools-kafka-benchmark/SKILL.md) | `kpbot-bigdata-kafka` | public | Kafka 压测、Kafka 性能基准、producer 吞吐与延迟测量、消息正确性核对、 配置变更前后可复现多轮对比、已有 Kafka 服务合成负载测试时使用 |
| [`kptools-kafka-environment-check`](kptools-kafka-environment-check/SKILL.md) | `kpbot-bigdata-kafka` | public | Kafka 环境检查、压测前置检查、已有 Kafka 服务只读探针、客户端版本/JDK 兼容性核查、SASL/SSL 连接与认证排查、非默认 bootstrap 端点核查时使用 |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/bigdata-stream/kafka/**`
