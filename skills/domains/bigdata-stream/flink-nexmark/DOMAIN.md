# Flink + GlutenFlink Nexmark 吞吐基准（bigdata-stream 子领域）

Flink 与 GlutenFlink（velox 向量化栈）Nexmark 固定口径基准引擎、原生侧吞吐基线核验，以及窗口聚合、表达式/UDF、双流 Join 与 Top-N/排名四类语义查询专项吞吐基准。

- 发布插件：`kpbot-bigdata-flink-nexmark`（Claude Code：`/plugin install kpbot-bigdata-flink-nexmark@kpbot-marketplace`；install.sh：`--plugins kpbot-bigdata-flink-nexmark`）
- 所属领域：[大数据与流处理域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`flink-nexmark-bench`](flink-nexmark-bench/SKILL.md) | `kpbot-bigdata-flink-nexmark` | public | Flink + GlutenFlink（velox 向量化栈）nexmark 基准的**引擎**：一份 runner 跑固定口径 （1 亿 events / 5e7 tps / blackhole / warmup，口径文件 conf/ne… |
| [`flink-velox-nexmark-agg`](flink-velox-nexmark-agg/SKILL.md) | `kpbot-bigdata-flink-nexmark` | public | 测 GlutenFlink 对窗口聚合本身的加速：nexmark 七个聚合语义查询 q4（MAX(price) 嵌套 AVG(final) 两层聚合）/ q5（hopping 2s/10s）/ q11（session gap 10s）/ q… |
| [`flink-velox-nexmark-expr`](flink-velox-nexmark-expr/SKILL.md) | `kpbot-bigdata-flink-nexmark` | public | nexmark 表达式 / 函数 / UDF 类查询吞吐基准：固定跑 q1/q2/q10/q14/q21/q22——六个逐行表达式语义查询 （标量算术 / 谓词+内建函数 / datetime / 正则与字符串拆分 / 标量 UDF 各有形… |
| [`flink-velox-nexmark-join`](flink-velox-nexmark-join/SKILL.md) | `kpbot-bigdata-flink-nexmark` | public | nexmark Join 类查询吞吐基准：固定跑 q3/q7/q8/q13/q20/q23 六个 join 语义查询（不接受 --queries 覆写）， 口径与 flink-velox-performance-verify 逐字节同一份（… |
| [`flink-velox-nexmark-rank`](flink-velox-nexmark-rank/SKILL.md) | `kpbot-bigdata-flink-nexmark` | public | 要量化 GlutenFlink 对排名 / Top-N / 去重本身的加速时使用：固定跑 nexmark 三个排名语义查询—— q9（join 之上 ROW_NUMBER rank≤1 取赢家出价）、q18（按 (bidder, aucti… |
| [`flink-velox-performance-verify`](flink-velox-performance-verify/SKILL.md) | `kpbot-bigdata-flink-nexmark` | public | 在 Flink 原生侧（lib 里没有 gluten/velox jar 的纯 Apache Flink）跑 nexmark 吞吐基准——固定口径 1 亿 events / 5000 万 tps / blackhole sink / war… |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/bigdata-stream/flink-nexmark/**`
