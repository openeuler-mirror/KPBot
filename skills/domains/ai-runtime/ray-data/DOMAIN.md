# Ray Data 预处理与性能分析（ai-runtime 子领域）

Ray Data 数据集代码与运行 profile 性能分析、环境只读体检，以及 CPU 模式 Ray ImageNet 图像预处理基准环境搭建与前置检查。

- 发布插件：`kpbot-ai-ray-data`（Claude Code：`/plugin install kpbot-ai-ray-data@kpbot-marketplace`；install.sh：`--plugins kpbot-ai-ray-data`）
- 所属领域：[AI 运行时域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`kpbot-ray-data-performance-analysis`](kpbot-ray-data-performance-analysis/SKILL.md) | `kpbot-ai-ray-data` | public | 当用户提供 Ray Data Dataset 代码、运行日志、stats 或 profile，或希望采集 Ray Data 性能基线时使用 |
| [`kpbot-ray-imagenet-setup`](kpbot-ray-imagenet-setup/SKILL.md) | `kpbot-ai-ray-data` | public | 安装并验收 CPU 模式的 Ray ImageNet 图像预处理测试环境 |
| [`kptools-ray-data-benchmark`](kptools-ray-data-benchmark/SKILL.md) | `kpbot-ai-ray-data` | public | 运行本地、有限资源的 Ray Data range→NumPy map_batches 微基准 |
| [`kptools-ray-data-environment-check`](kptools-ray-data-environment-check/SKILL.md) | `kpbot-ai-ray-data` | public | 只读检查本机 Ray Data 环境 |
| [`kptools-ray-imagenet-benchmark`](kptools-ray-imagenet-benchmark/SKILL.md) | `kpbot-ai-ray-data` | public | 当需要对已有 Ray/Python/torchvision 运行环境执行有界 Ray ImageNet 预处理基准 smoke、测量图像吞吐与延迟并严格核验结果时使用 |
| [`kptools-ray-imagenet-environment-check`](kptools-ray-imagenet-environment-check/SKILL.md) | `kpbot-ai-ray-data` | public | 当需要在 Ray ImageNet 预处理基准前只读检查现有 Python/Ray/torchvision 安装、非默认 Ray 端点、认证或 CPU/共享内存/内存/磁盘前置时使用 |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/ai-runtime/ray-data/**`
