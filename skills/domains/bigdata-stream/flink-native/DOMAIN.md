# Flink Native 向量化算子优化与语义校验（bigdata-stream 子领域）

Flink SQL 在 Velox C++ 向量化栈上的有状态流算子优化、JVM↔native JNI 传输税消除、双端对比基准协议，以及双栈端到端与单侧快速 changelog 语义等价校验。

- 发布插件：`kpbot-bigdata-flink-native`（Claude Code：`/plugin install kpbot-bigdata-flink-native@kpbot-marketplace`；install.sh：`--plugins kpbot-bigdata-flink-native`）
- 所属领域：[大数据与流处理域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`flink-native-bench-protocol`](flink-native-bench-protocol/SKILL.md) | `kpbot-bigdata-flink-native` | public | 工作场景：Flink SQL 流作业在 native 向量化栈与原生 Flink 之间做性能对比、或 为向量化栈优化工作建立可信基线时使用 |
| [`flink-native-jni-transport-tax`](flink-native-jni-transport-tax/SKILL.md) | `kpbot-bigdata-flink-native` | public | 工作场景：JVM 与 native（C/C++）混合引擎中，跨语言数据桥成为性能瓶颈——算子或 内核已优化、端到端仍差数倍，或每行/每批的固定开销占比异常时使用 |
| [`flink-native-stateful-operator-tuning`](flink-native-stateful-operator-tuning/SKILL.md) | `kpbot-bigdata-flink-native` | public | 工作场景：Flink SQL 有状态流算子（Top-N、ROW_NUMBER 去重、分组聚合、Join 等 keyed 算子）运行在向量化执行栈（Flink planner 影子翻译 + velox C++ 引擎）上，出现内存占用 数倍于原… |
| [`flink-velox-e2e-verify`](flink-velox-e2e-verify/SKILL.md) | `kpbot-bigdata-flink-native` | public | Flink SQL 双栈端到端等价性验证——同一条 SQL 在原生 Flink 与 GlutenFlink （velox 向量化栈）上以完全相同的固定输入双跑，把 print sink 的 changelog 输出（+I/-U/+U/-D）… |
| [`flink-velox-quick-verify`](flink-velox-quick-verify/SKILL.md) | `kpbot-bigdata-flink-native` | public | Flink SQL 单侧快速语义校验：内置场景库（v1：datetime-expr 十个时间提取函数、 agg-changelog GROUP BY 聚合折叠、filter-project 谓词投影、two-way-join 双流 join… |
<!-- END GENERATED:members -->

## 子域说明（原 `flink-native/` 分组文档）

> 以下为迁入前分组文档正文；完整成员与发布插件以上方生成的成员表为准。

Flink SQL 流作业在 native 向量化执行栈（Flink planner 影子翻译 + velox C++ 执行引擎 + 跨语言数据桥）上的**算子与执行层**性能优化及语义等价校验技能。覆盖：有状态算子（Top-N/去重/聚合/Join）的状态形态优化、跨语言数据桥传输开销消除、双端对比基准协议、原生语义对照、以及改码收益的 changelog 行为冻结核验。

### 与其他领域的边界

- **Nexmark 吞吐压测执行** → [Flink + GlutenFlink Nexmark 吞吐基准](../flink-nexmark/DOMAIN.md)；
- **JVM JIT / 纯 Java 热点**（不涉及 native 边界的 Java 代码优化）→ `kptools-jvmjit` 采样 + 通用优化技能；
- **纯列式批处理 SQL 内核优化**（不涉及流语义与跨语言桥的 Velox/Gluten 批式算子）→ [列式 SQL 引擎算子与 Shuffle 优化](../columnar-sql/DOMAIN.md)。

### Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/bigdata-stream/flink-native/**`
