# 列式 SQL 引擎算子与 Shuffle 优化（bigdata-stream 子领域）

Spark / Gluten / Velox 列式 SQL 引擎的哈希连接快路径、字符串物化、运行时过滤下推、ROLLUP 聚合复用、TPC-DS Q51/Q72 专项算子剪枝与原生 Shuffle 字符串序列化优化。

- 发布插件：`kpbot-bigdata-columnar-sql`（Claude Code：`/plugin install kpbot-bigdata-columnar-sql@kpbot-marketplace`；install.sh：`--plugins kpbot-bigdata-columnar-sql`）
- 所属领域：[大数据与流处理域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`sql-hash-join-fast-path`](sql-hash-join-fast-path/SKILL.md) | `kpbot-bigdata-columnar-sql` | public | 优化列式 SQL 引擎中重复的哈希连接探测和键判等 |
| [`sql-join-string-materialization`](sql-join-string-materialization/SKILL.md) | `kpbot-bigdata-columnar-sql` | public | 优化 Velox 等列式引擎连接输出中的字符串物化 |
| [`sql-q51-cumulative-window`](sql-q51-cumulative-window/SKILL.md) | `kpbot-bigdata-columnar-sql` | public | 诊断和优化 TPC-DS SQL51 的累计 SUM、累计 MAX 和窗口前排序 |
| [`sql-q51-daily-preaggregation`](sql-q51-daily-preaggregation/SKILL.md) | `kpbot-bigdata-columnar-sql` | public | 诊断和优化 TPC-DS SQL51 两条销售分支的日聚合与 Shuffle |
| [`sql-q51-final-topn`](sql-q51-final-topn/SKILL.md) | `kpbot-bigdata-columnar-sql` | public | 诊断和优化 TPC-DS SQL51 在累计过滤之后的 ORDER BY 与 LIMIT 100 |
| [`sql-q51-full-outer-alignment`](sql-q51-full-outer-alignment/SKILL.md) | `kpbot-bigdata-columnar-sql` | public | 诊断和验证 TPC-DS SQL51 两条渠道累计结果的全外连接与对齐 |
| [`sql-q72-bloom-partition-binding`](sql-q72-bloom-partition-binding/SKILL.md) | `kpbot-bigdata-columnar-sql` | public | 从 Gluten/Velox 扫描剩余过滤提取可独立否决 split 的原生 Bloom 必要条件，并绑定整型分区列 |
| [`sql-q72-join-filter-bitmask`](sql-q72-join-filter-bitmask/SKILL.md) | `kpbot-bigdata-columnar-sql` | public | 优化 Velox 内哈希连接执行剩余条件后的输出压缩 |
| [`sql-q72-join-quantity-pruning`](sql-q72-join-quantity-pruning/SKILL.md) | `kpbot-bigdata-columnar-sql` | public | 为 Spark、Gluten、Velox 的内哈希连接评估整数数量上界预筛 |
| [`sql-q72-parquet-split-pruning`](sql-q72-parquet-split-pruning/SKILL.md) | `kpbot-bigdata-columnar-sql` | public | 消费已验证的分区 Bloom 绑定，在 Gluten 提交普通 Hive Parquet split 前求值并剪枝 |
| [`sql-rollup-reuse`](sql-rollup-reuse/SKILL.md) | `kpbot-bigdata-columnar-sql` | public | 优化列式 SQL 引擎的 ROLLUP 与按组聚合，复用同一批输入的确定性表达式、共享分组键前缀和同组定位，并验证定点 SUM 的快路径和回退 |
| [`sql-runtime-filter-pushdown`](sql-runtime-filter-pushdown/SKILL.md) | `kpbot-bigdata-columnar-sql` | public | 排查并优化列式 SQL 引擎中从哈希连接到扫描端的运行时过滤 |
| [`sql-shuffle-fixed-width-copy`](sql-shuffle-fixed-width-copy/SKILL.md) | `kpbot-bigdata-columnar-sql` | public | 优化原生 Shuffle 序列化热路径中的短字符串拷贝 |
| [`sql-shuffle-string-codec`](sql-shuffle-string-codec/SKILL.md) | `kpbot-bigdata-columnar-sql` | public | 定位列式 SQL 连接输出与原生 Shuffle 跨阶段的字符串和压缩瓶颈，并选择专用技能组织组合验收 |
| [`sql-shuffle-string-reconstruction`](sql-shuffle-string-reconstruction/SKILL.md) | `kpbot-bigdata-columnar-sql` | public | 优化原生 Shuffle 解压后逐条字符串视图重建 |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/bigdata-stream/columnar-sql/**`
