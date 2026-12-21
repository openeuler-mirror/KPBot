# mem0 过滤索引下推与 LOCOMO 记忆基准回放（agent-memory 子领域）

面向 mem0 + 向量存储后端（标定案例：mem0 + Milvus）的过滤/索引下推与旁路写入 schema 对齐实现，以及 LOCOMO 四角色容器记忆基准回放与四相位结果解读。

- 发布插件：`kpbot-memory-mem0`（Claude Code：`/plugin install kpbot-memory-mem0@kpbot-marketplace`；install.sh：`--plugins kpbot-memory-mem0`）
- 所属领域：[Agent 记忆域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 组内路由

- 运行 LOCOMO trace-stress-replay 四角色容器记忆基准并解读四相位吞吐/延迟结果 → `locomo-benchmark-replay`
- 将 mem0 metadata JSON 中的高频过滤键提升为顶层标量列 + 倒排索引下推（L8） → `mem0-flatidx-scalar-index`
- collection schema 变更后修复旁路 benchmark seed 直插的列对齐崩溃 → `mem0-schema-aware-seed-insert`

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`locomo-benchmark-replay`](locomo-benchmark-replay/SKILL.md) | `kpbot-memory-mem0` | public | 运行 LOCOMO trace-stress-replay 记忆基准并解读结果：四类容器、四相位 （seed→索引构建→ingestion→qa）、结果文件字段与对比口径、复现命令与坑点 |
| [`mem0-flatidx-scalar-index`](mem0-flatidx-scalar-index/SKILL.md) | `kpbot-memory-mem0` | public | 记忆框架在向量库上的"过滤/索引下推"：把 metadata JSON 里的高频过滤键（user_id/agent_id/run_id） 提为顶层 VARCHAR 标量字段并建 INVERTED 索引，过滤从"全库 JSON 扫描"改为"顶… |
| [`mem0-schema-aware-seed-insert`](mem0-schema-aware-seed-insert/SKILL.md) | `kpbot-memory-mem0` | public | 数据接口（collection schema）变更后，旁路写入路径的 schema 感知对齐：当记忆框架把 collection 从 3 字段 扩为 6 字段后，benchmark warmup seed 直插仍写 3 列会报列数不符，用按… |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/agent-memory/mem0-locomo/**`
