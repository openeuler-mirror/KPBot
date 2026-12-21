# 搜推业务链路与 DAG 全栈优化（bigdata-stream 子领域）

搜索、推荐与广告（SRA）业务链路的场景架构梳理报告与鲲鹏全栈 DAG 优化使能方法总表。

- 发布插件：`kpbot-bigdata-sra`（Claude Code：`/plugin install kpbot-bigdata-sra@kpbot-marketplace`；install.sh：`--plugins kpbot-bigdata-sra`）
- 所属领域：[大数据与流处理域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`sra-dag-tuning`](sra-dag-tuning/SKILL.md) | `kpbot-bigdata-sra` | public | 鲲鹏搜推DAG场景全栈优化方法总表与分类使能指南 |
| [`sra-scenario-analysis`](sra-scenario-analysis/SKILL.md) | `kpbot-bigdata-sra` | public | 从已有文档、源码、配置、测试与运行记录编写中文搜推场景报告，说明业务用例、架构、部署、时序、上下游关系，以及测试方法、业务指标和系统性能 |
<!-- END GENERATED:members -->

## 子域说明（原 `sra/` 分组文档）

> 以下为迁入前分组文档正文；完整成员与发布插件以上方生成的成员表为准。

搜索 / 推荐 / 广告链路的场景分析、架构文档与业务层性能优化技能：优化召回、粗排、精排和重排中的关键路径并行、批量打分、Top-K、特征缓存与锁竞争；可结合 `app-tuner` 完成绑核、系统配置和性能库调优。

- 向量检索层已独立至 [vectordb-ann 域](../../vectordb-ann/DOMAIN.md)（Faiss / DiskANN / VSAG / 通用 CP0–CP7 归该域），本子领域只保留业务链路层；
- Embedding 侧 CPU 推理调优（`parallel-unique-pytorch`、`kunpeng-llama-cpp-tuning`）归 [ai-runtime 域 PyTorch/ORT/CPU 子领域](../../ai-runtime/pytorch-ort-cpu/DOMAIN.md)。

### Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/bigdata-stream/sra-dag/**`
