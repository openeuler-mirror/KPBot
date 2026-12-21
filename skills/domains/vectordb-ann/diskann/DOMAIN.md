# DiskANN 图向量索引分析与性能优化（vectordb-ann 子领域）

DiskANN（Rust/C++）源码与运行环境调用链诊断、冻结基线与原生 CPU/I/O 证据采集，以及 CP0–CP7 端到端性能优化编排。

- 发布插件：`kpbot-vectordb-diskann`（Claude Code：`/plugin install kpbot-vectordb-diskann@kpbot-marketplace`；install.sh：`--plugins kpbot-vectordb-diskann`）
- 所属领域：[向量数据库与向量检索域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`diskann-benchmark-baseline`](diskann-benchmark-baseline/SKILL.md) | `kpbot-vectordb-diskann` | public | 建立和核验 DiskANN 冻结基线，运行原生性能用例并采集 CPU/I/O 证据 |
| [`diskann-optimize`](diskann-optimize/SKILL.md) | `kpbot-vectordb-diskann` | public | 编排 DiskANN 完整性能优化，连接源码与瓶颈分析、冻结基线、候选实现、UT/ST 和独立实验验收 |
| [`diskann-source-analysis`](diskann-source-analysis/SKILL.md) | `kpbot-vectordb-diskann` | public | 检查 DiskANN 源码与运行环境，追踪 Rust/C++ 构建或查询调用链，并结合已有 profile 诊断瓶颈 |
<!-- END GENERATED:members -->

## 子领域说明

面向 DiskANN 内存/SSD 图向量索引的专项优化套件：`diskann-optimize` 编排五角色工作流与状态契约，`diskann-source-analysis` 追踪构建与查询调用链瓶颈，`diskann-benchmark-baseline` 负责冻结基线与 CPU/I/O 证据采集。

### Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/vectordb-ann/diskann/**`
