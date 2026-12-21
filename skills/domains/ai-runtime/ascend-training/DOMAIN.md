# 昇腾训练、亲和性与开发云环境（ai-runtime 子领域）

torchtitan-npu 部署与排障、CPU offload 内存采集与分析、分布式训练 rank NUMA 内存亲和性、模型优化前后精度回归判定，以及 CANNLab 分设容器/WebIDE 远程调试与硬件加速子技能。

- 发布插件：`kpbot-ai-ascend-training`（Claude Code：`/plugin install kpbot-ai-ascend-training@kpbot-marketplace`；install.sh：`--plugins kpbot-ai-ascend-training`）
- 所属领域：[AI 运行时域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`accelerator-optimization`](accelerator-optimization/SKILL.md) | `app-tuner` | internal（随父技能 `kpbot-app-tuner` 所在的 `app-tuner` 发布） | 分析 HPRE/KAE 密码加速卡瓶颈：用 UADK/ASF（e_sse、uadk_engine）把 TLS 握手 RSA 卸载到硬件，覆盖 uacce 设备与引擎判定、依赖与 ASF 使能、quota 与 worker 调优、SQE 计数… |
| [`kpbot-cannlab-webide`](kpbot-cannlab-webide/SKILL.md) | `kpbot-ai-ascend-training` | public | 当用户指定 Chrome 标签页、CANNLab「我的环境」、WebIDE 或 CodeArts IDE 时，通过已授权的浏览器会话连接实例、检查 NPU 或恢复任务 |
| [`kptools-cannlab-env`](kptools-cannlab-env/SKILL.md) | `kpbot-ai-ascend-training` | public | 连接并操作 cannlab 分设环境，用于远程调试代码：本机（Windows/SSH 客户端） → CPU dev 容器（持久层，代码与产出的最终保存地）→ 昇腾 NPU Pod（算力 租用层，自动关机/文件清理/IP 不固定） |
| [`kptools-cpuoffload-analyzer`](kptools-cpuoffload-analyzer/SKILL.md) | `kpbot-ai-ascend-training` | public | CPU offload 内存分析器：读取 kptools-cpuoffload-collector 产出的 bundle 目录（L0 probe 快照序列，每 tag 一份 JSON + 可选 L1 alloc/ marks 埋点），执行三… |
| [`kptools-cpuoffload-collector`](kptools-cpuoffload-collector/SKILL.md) | `kpbot-ai-ascend-training` | public | torchtitan-npu CPU offload 内存采集器（L0 外部快照，零侵入） |
| [`kptools-torchtitan-deploy`](kptools-torchtitan-deploy/SKILL.md) | `kpbot-ai-ascend-training` | public | torchtitan-npu（torchtitan 的昇腾后端扩展插件）部署手册与踩坑指导： 安装、配置系统、启动与排障 |
| [`kptools-train-mem-affinity`](kptools-train-mem-affinity/SKILL.md) | `kpbot-ai-ascend-training` | public | 训练场景的内存亲和性分析：对 torchrun/mpirun/HCCL world 的每个 rank 进程聚合 /proc numa_maps，输出"每个 rank 的驻留内存分布在哪些 NUMA node"并按方法论判据给出亲和性分析 |
| [`model-precision-analysis`](model-precision-analysis/SKILL.md) | `kpbot-ai-ascend-training` | public | 模型精度分析（model precision analysis）— 对比优化前后两次推理运行（torch / torch_npu 精度评测工具输出）的合并结果，计算准确率、定位“优化前答对、优化后答错”的回归题，并判定精度是否达标 |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/ai-runtime/ascend-training/**`
