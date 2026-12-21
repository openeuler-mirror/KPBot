# 昇腾 PD 分离、Layerwise 与 PyPTO Serving（ai-runtime 子领域）

vLLM-Ascend PD 分离 P2P Layerwise 准入/配置/验证/排障、MindIE Motor（DPLB）编译安装与负载均衡部署，以及 PyPTO Serving 真机/模拟器部署与 PD_DIAG 监控。

- 发布插件：`kpbot-ai-ascend-pd`（Claude Code：`/plugin install kpbot-ai-ascend-pd@kpbot-marketplace`；install.sh：`--plugins kpbot-ai-ascend-pd`）
- 所属领域：[AI 运行时域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`ascend-pd-p2p-layerwise-admission`](ascend-pd-p2p-layerwise-admission/SKILL.md) | `kpbot-ai-ascend-pd` | public | 昇腾 vLLM-Ascend PD 分离启用公开版 P2P Layerwise（MooncakeLayerwiseConnector / MultiConnector）前的准入检查 |
| [`ascend-pd-p2p-layerwise-config`](ascend-pd-p2p-layerwise-config/SKILL.md) | `kpbot-ai-ascend-pd` | public | 生成和校验公开版昇腾 vLLM-Ascend PD 分离 P2P Layerwise 的 Mode A MultiConnector 配置 |
| [`ascend-pd-p2p-layerwise-troubleshooting`](ascend-pd-p2p-layerwise-troubleshooting/SKILL.md) | `kpbot-ai-ascend-pd` | public | 排查公开版昇腾 vLLM-Ascend PD 分离 P2P Layerwise Mode A 的启动失败、传输超时、block 映射异常、FirstWin 冲突和精度问题 |
| [`ascend-pd-p2p-layerwise-verification`](ascend-pd-p2p-layerwise-verification/SKILL.md) | `kpbot-ai-ascend-pd` | public | 验证昇腾 vLLM-Ascend PD 分离 P2P Layerwise 是否真正生效且结果正确 |
| [`ascend-pd-p2p-layerwise-workflow`](ascend-pd-p2p-layerwise-workflow/SKILL.md) | `kpbot-ai-ascend-pd` | public | 编排昇腾 vLLM-Ascend PD 分离 P2P Layerwise 的一键适配流程，把准入、配置、验证和排障串成有停止条件的阶段 |
| [`kptools-dplb-optimization`](kptools-dplb-optimization/SKILL.md) | `kpbot-ai-ascend-pd` | public | 连接远端机器部署 MindIE Motor 负载均衡器（配置/启动/注册/LB 策略调整） |
| [`kptools-dplb-optimization-install`](kptools-dplb-optimization-install/SKILL.md) | `kpbot-ai-ascend-pd` | public | MindIE Motor 软件本体的安装/编译/升级/重装：方式 A 自备 whl 直装（空壳 whl 拦截）、 方式 B 源码编译（官方入口 bash build.sh，严禁 pip3 wheel 空壳包）、cargo 离线安装、 运行依… |
| [`kptools-dplb-profiler`](kptools-dplb-profiler/SKILL.md) | `kpbot-ai-ascend-pd` | public | 采集 vLLM DP 节点负载指标，产出统一的 dp_load_metrics CSV（v2 口径 30 数据列） |
| [`kptools-dplb-report`](kptools-dplb-report/SKILL.md) | `kpbot-ai-ascend-pd` | public | 解析 dp_load_metrics CSV 并生成 vLLM DP 节点负载均衡分析 HTML 报告（单份分析 / A vs B 对比，如 proxy_new vs coordinator 两种路由策略对比） |
| [`kptools-pypto-deploy`](kptools-pypto-deploy/SKILL.md) | `kpbot-ai-ascend-pd` | public | Use when starting or troubleshooting PyPTO Serving without a simulator on real Ascend hardware, including ordinary servi… |
| [`kptools-pypto-monitor`](kptools-pypto-monitor/SKILL.md) | `kpbot-ai-ascend-pd` | public | Use when adding or auditing PyPTO Serving P-node timing, PD_DIAG logs, Step and TP attribution, or request timeline cont… |
| [`kptools-pypto-monitor-viz`](kptools-pypto-monitor-viz/SKILL.md) | `kpbot-ai-ascend-pd` | public | Use when rendering PyPTO Serving PD_DIAG v2 prefill logs as standalone HTML or investigating blank phase and TP cells. |
| [`kptools-pypto-sim-deploy`](kptools-pypto-sim-deploy/SKILL.md) | `kpbot-ai-ascend-pd` | public | Use when running PyPTO Serving with a2a3sim or a CPU test executor, checking simulated kernels, or validating P-node tim… |
<!-- END GENERATED:members -->

## 子域说明：Layerwise（原 `ascend_kunpeng/layerwise/` 分组文档）

> 以下为迁入前分组文档正文；成员与发布插件以上方生成的成员表为准。

本子域聚焦昇腾 vLLM-Ascend PD 分离下的 P2P Layerwise / KV 逐层传输，不负责通用 P/D 环境采集或 profiling trace 分析。

### 边界判据

- 属于本域：`MooncakeLayerwiseConnector`、`MultiConnector`、PD KV 逐层传输、`AscendStoreConnector` 非 layerwise 组合、`remote_block_ids` 映射异常、layerwise 精度验证。
- 不属于本域：
  - P/D 两侧环境差异、CANN/驱动/torch_npu 版本漂移 → `kptools-ascend-pd-env`
  - 已有 profiling trace，需要拆 step / 算占比 / 找空泡 → `kptools-ascend-profiling-analysis`
  - 纯 CPU 侧算子、系统或微服务调优 → `code-optimizer` 或 `app-tuner` 的其他子域

### 成员

| Skill | 职责 |
|---|---|
| [`ascend-pd-p2p-layerwise-workflow`](ascend-pd-p2p-layerwise-workflow/SKILL.md) | 一键适配编排：串起准入、配置、验证、排障和 closeout，只在多阶段任务中使用 |
| [`ascend-pd-p2p-layerwise-admission`](ascend-pd-p2p-layerwise-admission/SKILL.md) | 判断能不能开：模型/KV cache 契约、6 个 go/no-go gate、支持矩阵、已验证/未验证边界 |
| [`ascend-pd-p2p-layerwise-config`](ascend-pd-p2p-layerwise-config/SKILL.md) | 怎么配：公开 Mode A、MultiConnector 子项、Store/Mooncake 非 layerwise、配置合法性检查 |
| [`ascend-pd-p2p-layerwise-verification`](ascend-pd-p2p-layerwise-verification/SKILL.md) | 怎么验证：证据采集、启动与日志检查、P2P 传输、精度和失败注入 |
| [`ascend-pd-p2p-layerwise-troubleshooting`](ascend-pd-p2p-layerwise-troubleshooting/SKILL.md) | 出问题怎么查：启动失败、block 映射、FirstWin 冲突、超时、社区版本门禁 |

### 域内路由

- 用户要求端到端适配或一键流程 → `ascend-pd-p2p-layerwise-workflow`
- 只判断目标形态、模型/KV cache 结构是否可以开 → `ascend-pd-p2p-layerwise-admission`
- 已确认可开，需要生成或校验配置 → `ascend-pd-p2p-layerwise-config`
- 已启动，需要验证传输、精度或失败处理 → `ascend-pd-p2p-layerwise-verification`
- 启动失败、请求超时、`IndexError`、输出异常 → `ascend-pd-p2p-layerwise-troubleshooting`

### Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/ai-runtime/ascend-pd-serving/**`
