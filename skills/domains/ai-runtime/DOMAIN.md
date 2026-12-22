# AI 运行时域

vLLM、vLLM-Ascend、PyPTO Serving、Mooncake KV Cache、torchtitan-npu、PyTorch、ONNX Runtime、TensorFlow、llama.cpp、KML、Ray Data（领域范围见 [仓库结构与技能规范 §4](../../../docs/governance/repo-structure.md)）。

本域已按子领域拆分（[仓库结构 §1.2](../../../docs/governance/repo-structure.md)）：**每个子领域是一个目录、一个可单独安装的插件，也是一个负责人边界**。子领域在 [`domain.yaml`](domain.yaml) 中登记（插件名、范围、owners），各子领域目录下的 `DOMAIN.md` 记录其成员、域内路由与评审口径。技能一律按名引用，安装后与其他技能平铺同级。

## 子领域

<!-- BEGIN GENERATED:subdomains (tools/build_domain_docs.py) -->
| 子领域 | 目录 | 插件 | 技能数 | 范围 |
|---|---|---|---|---|
| [vLLM 推理与服务](vllm-serving/DOMAIN.md) | `vllm-serving/` | `kpbot-ai-vllm-serving` | 40 | vLLM 与 vLLM-Ascend 首 token 延迟（TTFT）打点与诊断、源码版本锚点、CANN/Python 离线包裁剪、libkperf TopDown 采集、MoE 专家负载均衡（EPLB）、fastokens 段缓存迁移、Proxy Prompt 采集分析与 P/D 容器环境对比 |
| [vLLM TP 拆分与拓扑迁移](vllm-tpsplit/DOMAIN.md) | `vllm-tpsplit/` | `kpbot-ai-vllm-tpsplit` | 7 | vLLM-Ascend 张量并行（TP）切分可行性测算、跨机到单机 TP+DP 拓扑迁移与去 Ray 化部署、TTFT 打点日志采集解析与 L4-L6 收益验证 |
| [昇腾 PD 分离、Layerwise 与 PyPTO Serving](ascend-pd-serving/DOMAIN.md) | `ascend-pd-serving/` | `kpbot-ai-ascend-pd` | 13 | vLLM-Ascend PD 分离 P2P Layerwise 准入/配置/验证/排障、MindIE Motor（DPLB）编译安装与负载均衡部署，以及 PyPTO Serving 真机/模拟器部署与 PD_DIAG 监控 |
| [KV Cache 传输与 Mooncake 分析](kv-cache-transport/DOMAIN.md) | `kv-cache-transport/` | `kpbot-ai-kv-cache` | 9 | Mooncake KV 传输层 C++ 源码打点编译与容器部署，以及 KV Cache 传输压测矩阵、RoCE 报文特征、速率剖面、并发弹性、应用层结构、四源总量对账与 HTML 报告构建 |
| [昇腾训练、亲和性与开发云环境](ascend-training/DOMAIN.md) | `ascend-training/` | `kpbot-ai-ascend-training` | 8 | torchtitan-npu 部署与排障、CPU offload 内存采集与分析、分布式训练 rank NUMA 内存亲和性、模型优化前后精度回归判定，以及 CANNLab 分设容器/WebIDE 远程调试与硬件加速子技能 |
| [PyTorch、ONNX Runtime、llama.cpp 与 KML CPU 推理](pytorch-ort-cpu/DOMAIN.md) | `pytorch-ort-cpu/` | `kpbot-ai-pytorch-ort` | 11 | 鲲鹏/ARM CPU 上的 PyTorch 算子 KDNN 接入与 torch.compile 分析、并行 unique 自定义算子、ONNX Runtime 构建测试与 KDNN Attention 融合、推理算子实例缓存/阶段归因、llama.cpp Embedding 调优与 KML_FFT 数学库调优 |
| [TensorFlow CPU 推理优化](tensorflow/DOMAIN.md) | `tensorflow/` | `kpbot-ai-tensorflow` | 8 | 鲲鹏/ARM CPU 上 TensorFlow 推理与 Serving 的端到端优化工作流：环境核验、多维 profiling、Grappler 图重写融合、自定义 fused kernel（含 KDNN 接入）、正确性/收益三重验证与容量压测 |
| [Ray Data 预处理与性能分析](ray-data/DOMAIN.md) | `ray-data/` | `kpbot-ai-ray-data` | 6 | Ray Data 数据集代码与运行 profile 性能分析、环境只读体检，以及 CPU 模式 Ray ImageNet 图像预处理基准环境搭建与前置检查 |

整域安装用 bundle 插件 `kpbot-ai-runtime`（依赖上表全部插件，本身不含技能）。
<!-- END GENERATED:subdomains -->

## 安装

- 单个子领域：Claude Code 用 `/plugin install <插件>@kpbot-marketplace`；install.sh 用 `bash install.sh project <claude|opencode|codex|dsh> --plugins <插件>[,<插件>...]`。插件声明的依赖会一并安装。
- 整个领域：安装 bundle 插件 `kpbot-ai-runtime`。
- 不带 `--plugins` 时，安装器仍安装全部插件（含本域全部子领域），行为与拆分前一致。
- 内部子技能遵循父技能随包规则（`tools/validate_catalog.py` R11）：父技能在本域内的 20 个内部子技能（`kptools-prompt-capture`、`kptools-ascend-pd-env`、`vllm-fastokens-segment-cache-migration` 的子技能，含原误归于基准方法论域的 `summarize-capture-findings` 与 `summarize-fastokens-migration`）均随 `kpbot-ai-vllm-serving` 发布；父技能在外部包的 `accelerator-optimization`（父技能 `kpbot-app-tuner`）与 `ascend-vllm-src`（父技能 `kptools-ascend-profiling-analysis`）目录分别由 `ascend-training/`、`vllm-serving/` 维护，分别随父技能所在的 `app-tuner` 与 [profiling-observability 域](../profiling-observability/DOMAIN.md) 子领域插件发布。

## 目录约定

- 领域根目录只放 `domain.yaml`、`DOMAIN.md` 与已登记的子领域目录；子领域目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（`tools/validate_catalog.py` R10）。
- 新增技能：放进对应子领域目录，`skill.yaml` 声明 `domain: ai-runtime`、`subdomain: <子领域>`、`package: <子领域插件>`（R11）；正文按名提到的其他插件的技能写进 `requires`（硬依赖，安装时一并装上）或 `suggests`（软依赖，运行时提示）（R12）。
- 新增子领域：新建目录、目录下的 `DOMAIN.md`（含 `<!-- BEGIN GENERATED:members -->` 生成区块）与 `.claude-plugin/plugin.json`，在 `domain.yaml` 登记，再依次运行 `tools/build_catalog.py`、`tools/build_domain_docs.py`、`tools/build_claude_plugins.py`。
- 用例镜像的构建上下文取 `skills/`（从 `cases/<case>/` 起上溯六级），路径以 `domains/ai-runtime/<子领域>/<skill>/` 为前缀。
- 成员表与子领域索引由 `tools/build_domain_docs.py` 生成，不手改；手写内容放在生成区块之外。

## 与其他领域的边界

- 昇腾 NPU profiling trace 解析、msprof / msserviceprofiler / triton-ascend 算子采集分析归 [profiling-observability 域](../profiling-observability/DOMAIN.md)。
- 跨栈通用基准协议与跨架构精度一致性判定（如 `kunpeng-precision-optimization`、`kernel-business-performance-validation`、`gemm-abi-std-testing`）归 [benchmark-methodology 域](../benchmark-methodology/DOMAIN.md)；专属本域各运行时的采集、报告与微基准技能（vLLM TTFT 采集/报告、DPLB 指标采集/报告、Ray Data/ImageNet 微基准）随对应子领域插件一并收录。
- Agent 环境（OpenClaw / AgentENV / CubeSandbox / Docker 沙箱）归 [agentic-infra 域](../agentic-infra/DOMAIN.md)。

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 子领域 | 发布插件 | description 首句 |
|---|---|---|---|
| [`accelerator-optimization`](ascend-training/accelerator-optimization/SKILL.md) | 昇腾训练、亲和性与开发云环境 | `app-tuner` | 分析 HPRE/KAE 密码加速卡瓶颈：用 UADK/ASF（e_sse、uadk_engine）把 TLS 握手 RSA 卸载到硬件，覆盖 uacce 设备与引擎判定、依赖与 ASF 使能、quota 与 worker 调优、SQE 计数… |
| [`adapt-proxy-capture`](vllm-serving/adapt-proxy-capture/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 为未接入采集的 Python proxy 准备并验证 prompt 采集改造 |
| [`analyze-environment`](vllm-serving/analyze-environment/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 离线分析一份 vLLM-Ascend P 或 D 容器快照，检查采集完整性并按角色解读 资源、软件栈和启动配置 |
| [`analyze-request-distribution`](vllm-serving/analyze-request-distribution/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 对已有 prompt 采集分段做宏观分析，交付请求结构、会话规模、缓存与可用时延指标的分布 |
| [`analyze-session-prompts`](vllm-serving/analyze-session-prompts/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 从已有 prompt 采集分段分析指定或抽样会话的轮次、内容结构和前缀复用，交付逐轮报告 |
| [`ascend-pd-p2p-layerwise-admission`](ascend-pd-serving/ascend-pd-p2p-layerwise-admission/SKILL.md) | 昇腾 PD 分离、Layerwise 与 PyPTO Serving | `kpbot-ai-ascend-pd` | 昇腾 vLLM-Ascend PD 分离启用公开版 P2P Layerwise（MooncakeLayerwiseConnector / MultiConnector）前的准入检查 |
| [`ascend-pd-p2p-layerwise-config`](ascend-pd-serving/ascend-pd-p2p-layerwise-config/SKILL.md) | 昇腾 PD 分离、Layerwise 与 PyPTO Serving | `kpbot-ai-ascend-pd` | 生成和校验公开版昇腾 vLLM-Ascend PD 分离 P2P Layerwise 的 Mode A MultiConnector 配置 |
| [`ascend-pd-p2p-layerwise-troubleshooting`](ascend-pd-serving/ascend-pd-p2p-layerwise-troubleshooting/SKILL.md) | 昇腾 PD 分离、Layerwise 与 PyPTO Serving | `kpbot-ai-ascend-pd` | 排查公开版昇腾 vLLM-Ascend PD 分离 P2P Layerwise Mode A 的启动失败、传输超时、block 映射异常、FirstWin 冲突和精度问题 |
| [`ascend-pd-p2p-layerwise-verification`](ascend-pd-serving/ascend-pd-p2p-layerwise-verification/SKILL.md) | 昇腾 PD 分离、Layerwise 与 PyPTO Serving | `kpbot-ai-ascend-pd` | 验证昇腾 vLLM-Ascend PD 分离 P2P Layerwise 是否真正生效且结果正确 |
| [`ascend-pd-p2p-layerwise-workflow`](ascend-pd-serving/ascend-pd-p2p-layerwise-workflow/SKILL.md) | 昇腾 PD 分离、Layerwise 与 PyPTO Serving | `kpbot-ai-ascend-pd` | 编排昇腾 vLLM-Ascend PD 分离 P2P Layerwise 的一键适配流程，把准入、配置、验证和排障串成有停止条件的阶段 |
| [`ascend-vllm-src`](vllm-serving/ascend-vllm-src/SKILL.md) | vLLM 推理与服务 | `kpbot-prof-ascend-core` | vllm / vllm-ascend 源码解读子 skill（kptools-ascend-profiling-analysis 的配套） |
| [`capture-prompts`](vllm-serving/capture-prompts/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 在已接入采集的 proxy 上按授权和时限采集 prompt，确认 worker 开关及写盘状态，交付采集分段 |
| [`collect-environment`](vllm-serving/collect-environment/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 只读采集用户指定的 vLLM-Ascend 容器，按 P、D 分别保存环境快照 |
| [`compare-d-over-time`](vllm-serving/compare-d-over-time/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 离线对比旧 D 与新 D 的 vLLM-Ascend 容器快照，以旧 D 为基线定位环境漂移 |
| [`compare-p-and-d`](vllm-serving/compare-p-and-d/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 离线比较指定的 vLLM-Ascend P 与 D 容器快照，区分角色差异和待核实的环境差异 |
| [`compare-p-over-time`](vllm-serving/compare-p-over-time/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 离线对比旧 P 与新 P 的 vLLM-Ascend 容器快照，以旧 P 为基线定位环境漂移 |
| [`correlate-vllm-logs`](vllm-serving/correlate-vllm-logs/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 将已有 prompt 分析请求表与 vLLM 日志按请求 ID 对齐，交付匹配覆盖率和可用耗时分布 |
| [`generate-replay-sessions`](vllm-serving/generate-replay-sessions/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 生成参数可复现的合成多轮会话 JSONL，作为 fastokens 分词回放的输入 |
| [`inspect-proxy-capture`](vllm-serving/inspect-proxy-capture/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 检查指定 proxy 的运行入口和采集接入情况，判断当前实例是否已支持 prompt 采集，并列出判断依据和待确认项 |
| [`inspect-tokenizer-backend`](vllm-serving/inspect-tokenizer-backend/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 检查 vLLM 当前生效的分词后端、段缓存配置和迁移条件 |
| [`kml-fft-tuning`](pytorch-ort-cpu/kml-fft-tuning/SKILL.md) | PyTorch、ONNX Runtime、llama.cpp 与 KML CPU 推理 | `kpbot-ai-pytorch-ort` | KML_FFT 使用与调优：plan/flags、线程数、MPI 本地尺寸、3D 扩展、FFTW 迁移 |
| [`kpbot-cannlab-webide`](ascend-training/kpbot-cannlab-webide/SKILL.md) | 昇腾训练、亲和性与开发云环境 | `kpbot-ai-ascend-training` | 当用户指定 Chrome 标签页、CANNLab「我的环境」、WebIDE 或 CodeArts IDE 时，通过已授权的浏览器会话连接实例、检查 NPU 或恢复任务 |
| [`kpbot-ray-data-performance-analysis`](ray-data/kpbot-ray-data-performance-analysis/SKILL.md) | Ray Data 预处理与性能分析 | `kpbot-ai-ray-data` | 当用户提供 Ray Data Dataset 代码、运行日志、stats 或 profile，或希望采集 Ray Data 性能基线时使用 |
| [`kpbot-ray-imagenet-setup`](ray-data/kpbot-ray-imagenet-setup/SKILL.md) | Ray Data 预处理与性能分析 | `kpbot-ai-ray-data` | 安装并验收 CPU 模式的 Ray ImageNet 图像预处理测试环境 |
| [`kptools-ascend-pd-env`](vllm-serving/kptools-ascend-pd-env/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 采集并对比 vLLM-Ascend P/D 容器环境：系统内核、cgroup 配额、CPU/NUMA 拓扑、 CANN 与驱动版本、npu-smi 快照、进程命令行与环境变量、Python 包清单 |
| [`kptools-cannlab-env`](ascend-training/kptools-cannlab-env/SKILL.md) | 昇腾训练、亲和性与开发云环境 | `kpbot-ai-ascend-training` | 连接并操作 cannlab 分设环境，用于远程调试代码：本机（Windows/SSH 客户端） → CPU dev 容器（持久层，代码与产出的最终保存地）→ 昇腾 NPU Pod（算力 租用层，自动关机/文件清理/IP 不固定） |
| [`kptools-cpuoffload-analyzer`](ascend-training/kptools-cpuoffload-analyzer/SKILL.md) | 昇腾训练、亲和性与开发云环境 | `kpbot-ai-ascend-training` | CPU offload 内存分析器：读取 kptools-cpuoffload-collector 产出的 bundle 目录（L0 probe 快照序列，每 tag 一份 JSON + 可选 L1 alloc/ marks 埋点），执行三… |
| [`kptools-cpuoffload-collector`](ascend-training/kptools-cpuoffload-collector/SKILL.md) | 昇腾训练、亲和性与开发云环境 | `kpbot-ai-ascend-training` | torchtitan-npu CPU offload 内存采集器（L0 外部快照，零侵入） |
| [`kptools-dplb-optimization`](ascend-pd-serving/kptools-dplb-optimization/SKILL.md) | 昇腾 PD 分离、Layerwise 与 PyPTO Serving | `kpbot-ai-ascend-pd` | 连接远端机器部署 MindIE Motor 负载均衡器（配置/启动/注册/LB 策略调整） |
| [`kptools-dplb-optimization-install`](ascend-pd-serving/kptools-dplb-optimization-install/SKILL.md) | 昇腾 PD 分离、Layerwise 与 PyPTO Serving | `kpbot-ai-ascend-pd` | MindIE Motor 软件本体的安装/编译/升级/重装：方式 A 自备 whl 直装（空壳 whl 拦截）、 方式 B 源码编译（官方入口 bash build.sh，严禁 pip3 wheel 空壳包）、cargo 离线安装、 运行依… |
| [`kptools-dplb-profiler`](ascend-pd-serving/kptools-dplb-profiler/SKILL.md) | 昇腾 PD 分离、Layerwise 与 PyPTO Serving | `kpbot-ai-ascend-pd` | 采集 vLLM DP 节点负载指标，产出统一的 dp_load_metrics CSV（v2 口径 30 数据列） |
| [`kptools-dplb-report`](ascend-pd-serving/kptools-dplb-report/SKILL.md) | 昇腾 PD 分离、Layerwise 与 PyPTO Serving | `kpbot-ai-ascend-pd` | 解析 dp_load_metrics CSV 并生成 vLLM DP 节点负载均衡分析 HTML 报告（单份分析 / A vs B 对比，如 proxy_new vs coordinator 两种路由策略对比） |
| [`kptools-kperf-topdown-capture`](vllm-serving/kptools-kperf-topdown-capture/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 用 libkperf COUNTING 模式在 vLLM-Ascend 的 model_runner 里埋探针，以 "两次 read 夹区间"采集每个 engine step 的 Kunpeng 920G TopDown L1 原始 PMU… |
| [`kptools-kvc-bench-matrix`](kv-cache-transport/kptools-kvc-bench-matrix/SKILL.md) | KV Cache 传输与 Mooncake 分析 | `kpbot-ai-kv-cache` | 执行 KVC 传输特征压测矩阵（输入长度档 × 并发档 × 发送模式 × 场景开关），逐请求记录 t0/ttft epoch 与 usage 实测 token 数，与 RoCE 计数器采集窗口联动启停 |
| [`kptools-kvc-concurrency-analyzer`](kv-cache-transport/kptools-kvc-concurrency-analyzer/SKILL.md) | KV Cache 传输与 Mooncake 分析 | `kpbot-ai-kv-cache` | KVC 传输并发弹性分析：在多并发档 get 打点序列上验证"单条耗时 = 传输量 ÷ 有效带宽 + 固定项"仿射两段式管道，由脚本拟合各档斜率带宽/固定项/每 key 斜率并检验跨档重合， 计算聚合吞吐曲线、隐含在传流数（= 聚合 ÷ 单… |
| [`kptools-kvc-crosscheck-analyzer`](kv-cache-transport/kptools-kvc-crosscheck-analyzer/SKILL.md) | KV Cache 传输与 Mooncake 分析 | `kpbot-ai-kv-cache` | KVC 传输总量跨源对账：RoCE 实收 vs P/D offload 双写 vs mooncake master 记账 vs 池 ΔMem/ΔKeys 四源交叉，产出每传输段量级区间（下界/上界）、排除法判定、线上放大倍数及基数口径修正 |
| [`kptools-kvc-packet-size-analyzer`](kv-cache-transport/kptools-kvc-packet-size-analyzer/SKILL.md) | KV Cache 传输与 Mooncake 分析 | `kpbot-ai-kv-cache` | 分析 RoCE chip 计数器差分得出 KVC 报文特征：每方向平均报文大小（Δbytes/Δpackets）、 MTU 净荷拟合、RX 满帧混合比、PFC 帧增量、错包校验、TX/RX 窗口总量对账，全部差分与 拟合计算由 script… |
| [`kptools-kvc-rate-profile-analyzer`](kv-cache-transport/kptools-kvc-rate-profile-analyzer/SKILL.md) | KV Cache 传输与 Mooncake 分析 | `kpbot-ai-kv-cache` | 分析 KVC 传输速率时间线与带宽利用率：时间平均 vs 峰值样本双口径（峰值必标采样下界）、0.2s 桶速率剖面、突发窗口检测与 bench epoch 请求归属、链路利用率（口径必声明）、聚合封顶点定位与判别据 |
| [`kptools-kvc-report-builder`](kv-cache-transport/kptools-kvc-report-builder/SKILL.md) | KV Cache 传输与 Mooncake 分析 | `kpbot-ai-kv-cache` | 生成并填充 KVC 特征测试 HTML 报告：骨架生成（结论卡片 card/kpi/src/note 样式系统 + nav + 修订记录区）与证据链规范化落卡（每个数字配原始数据路径或章节锚、口径注模板、交叉引用、修订记录同步），含每次改动… |
| [`kptools-kvc-structure-analyzer`](kv-cache-transport/kptools-kvc-structure-analyzer/SKILL.md) | KV Cache 传输与 Mooncake 分析 | `kpbot-ai-kv-cache` | 从引擎打点还原 KV 传输应用层结构：get→key→token 层级、nkeys 分布与 get_token_len 全量性、 每 token 字节数与两栈口径、rank 等量对账（MLA 复制 vs TP 分片判定）、block 对账闭… |
| [`kptools-mooncake-instrumentation`](kv-cache-transport/kptools-mooncake-instrumentation/SKILL.md) | KV Cache 传输与 Mooncake 分析 | `kpbot-ai-kv-cache` | 给 Mooncake KV 传输层（mooncake-store 客户端 C++ 源码）打点并在目标容器内编译成 .so： 探测容器现役版本 → 按版本拉取源码 → 应用 [MKT_TTF]/[MKT_FINE]（get 链）与 [MKT_… |
| [`kptools-mooncake-log-trace`](kv-cache-transport/kptools-mooncake-log-trace/SKILL.md) | KV Cache 传输与 Mooncake 分析 | `kpbot-ai-kv-cache` | 把已编译好的带 MKT 打点 Mooncake .so 部署替换到远端 vLLM 容器并校验生效：产物预检 （MKT 串 + sha256 清单双重门禁）→ 定位容器内现役 .so → 备份 → docker cp 替换 → 回读校验 →… |
| [`kptools-prompt-capture`](vllm-serving/kptools-prompt-capture/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 采集并分析 Python proxy 转发给 vLLM 的 prompt：根据用户提供的节点、容器、源码与启动方式接入采集模块，经授权替换并重启 proxy，按指定时间采集请求，分析宏观分布与多轮会话，生成报告，并在用户授权后恢复原版 |
| [`kptools-pypto-deploy`](ascend-pd-serving/kptools-pypto-deploy/SKILL.md) | 昇腾 PD 分离、Layerwise 与 PyPTO Serving | `kpbot-ai-ascend-pd` | Use when starting or troubleshooting PyPTO Serving without a simulator on real Ascend hardware, including ordinary servi… |
| [`kptools-pypto-monitor`](ascend-pd-serving/kptools-pypto-monitor/SKILL.md) | 昇腾 PD 分离、Layerwise 与 PyPTO Serving | `kpbot-ai-ascend-pd` | Use when adding or auditing PyPTO Serving P-node timing, PD_DIAG logs, Step and TP attribution, or request timeline cont… |
| [`kptools-pypto-monitor-viz`](ascend-pd-serving/kptools-pypto-monitor-viz/SKILL.md) | 昇腾 PD 分离、Layerwise 与 PyPTO Serving | `kpbot-ai-ascend-pd` | Use when rendering PyPTO Serving PD_DIAG v2 prefill logs as standalone HTML or investigating blank phase and TP cells. |
| [`kptools-pypto-sim-deploy`](ascend-pd-serving/kptools-pypto-sim-deploy/SKILL.md) | 昇腾 PD 分离、Layerwise 与 PyPTO Serving | `kpbot-ai-ascend-pd` | Use when running PyPTO Serving with a2a3sim or a CPU test executor, checking simulated kernels, or validating P-node tim… |
| [`kptools-ray-data-benchmark`](ray-data/kptools-ray-data-benchmark/SKILL.md) | Ray Data 预处理与性能分析 | `kpbot-ai-ray-data` | 运行本地、有限资源的 Ray Data range→NumPy map_batches 微基准 |
| [`kptools-ray-data-environment-check`](ray-data/kptools-ray-data-environment-check/SKILL.md) | Ray Data 预处理与性能分析 | `kpbot-ai-ray-data` | 只读检查本机 Ray Data 环境 |
| [`kptools-ray-imagenet-benchmark`](ray-data/kptools-ray-imagenet-benchmark/SKILL.md) | Ray Data 预处理与性能分析 | `kpbot-ai-ray-data` | 当需要对已有 Ray/Python/torchvision 运行环境执行有界 Ray ImageNet 预处理基准 smoke、测量图像吞吐与延迟并严格核验结果时使用 |
| [`kptools-ray-imagenet-environment-check`](ray-data/kptools-ray-imagenet-environment-check/SKILL.md) | Ray Data 预处理与性能分析 | `kpbot-ai-ray-data` | 当需要在 Ray ImageNet 预处理基准前只读检查现有 Python/Ray/torchvision 安装、非默认 Ray 端点、认证或 CPU/共享内存/内存/磁盘前置时使用 |
| [`kptools-torchtitan-deploy`](ascend-training/kptools-torchtitan-deploy/SKILL.md) | 昇腾训练、亲和性与开发云环境 | `kpbot-ai-ascend-training` | torchtitan-npu（torchtitan 的昇腾后端扩展插件）部署手册与踩坑指导： 安装、配置系统、启动与排障 |
| [`kptools-tpsplit-check`](vllm-tpsplit/kptools-tpsplit-check/SKILL.md) | vLLM TP 拆分与拓扑迁移 | `kpbot-ai-vllm-tpsplit` | 根据线上 vLLM-Ascend 部署的实测显存数据，测算「当前 TP 能否在单卡显存约束下继续切分成更多 DP」，并生成可行性分析报告（Markdown） |
| [`kptools-tpsplit-log-analysis`](vllm-tpsplit/kptools-tpsplit-log-analysis/SKILL.md) | vLLM TP 拆分与拓扑迁移 | `kpbot-ai-vllm-tpsplit` | 解析本地 TTFT 打点日志（一次压测一套 4 份）生成 TTFT breakdown Excel（毫秒）+ 文字结论，并按 ttft_table.csv 契约导出供下游收益对比消费 |
| [`kptools-tpsplit-log-collector`](vllm-tpsplit/kptools-tpsplit-log-collector/SKILL.md) | vLLM TP 拆分与拓扑迁移 | `kpbot-ai-vllm-tpsplit` | 从远端 P/D/proxy/压测端宿主机定位、校验、暂存并回传 TTFT 打点日志（一次压测一套 4 份：P prefill.log（多 P 每台一份）/ D decode.log / proxy load_balance.log / 压测… |
| [`kptools-tpsplit-log-trace`](vllm-tpsplit/kptools-tpsplit-log-trace/SKILL.md) | vLLM TP 拆分与拓扑迁移 | `kpbot-ai-vllm-tpsplit` | 把 TTFT breakdown 打点 patch 部署到远端 vLLM Ascend 容器（PD 分离）并校验生效 |
| [`kptools-tpsplit-optimization`](vllm-tpsplit/kptools-tpsplit-optimization/SKILL.md) | vLLM TP 拆分与拓扑迁移 | `kpbot-ai-vllm-tpsplit` | TP 拆分、TP size 变更、张量并行度调整、单机 TP 闭环、去 Ray 化、显式 DP 组网（rpc-port 16600）、单机双实例 9000/9001 分流：连接远端把跨机 TP32+Ray Prefill 迁移为新 TP s… |
| [`kptools-tpsplit-optimization-verify`](vllm-tpsplit/kptools-tpsplit-optimization-verify/SKILL.md) | vLLM TP 拆分与拓扑迁移 | `kpbot-ai-vllm-tpsplit` | TP 拆分 / TP 拓扑迁移部署完成后的交付验证（L4-L6）：L4 功能测试（正确性 / max-model-len 边界 / 解析器）、L5 性能对比（Prefill 吞吐 / TTFT / KV 传输带宽，对比部署时停服前归档的旧基… |
| [`kptools-tpsplit-report`](vllm-tpsplit/kptools-tpsplit-report/SKILL.md) | vLLM TP 拆分与拓扑迁移 | `kpbot-ai-vllm-tpsplit` | 分析 TP 拆分（tpsplit）前后两套 TTFT 分阶段表格与打点日志，生成收益分析对比报告（Markdown + HTML），明确收益点并给出三级证据链（claim → 表格分位数 → 原始日志行） |
| [`kptools-train-mem-affinity`](ascend-training/kptools-train-mem-affinity/SKILL.md) | 昇腾训练、亲和性与开发云环境 | `kpbot-ai-ascend-training` | 训练场景的内存亲和性分析：对 torchrun/mpirun/HCCL world 的每个 rank 进程聚合 /proc numa_maps，输出"每个 rank 的驻留内存分布在哪些 NUMA node"并按方法论判据给出亲和性分析 |
| [`kptools-vllm-ascend-ttft-instrumentation`](vllm-serving/kptools-vllm-ascend-ttft-instrumentation/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 只为 vLLM-Ascend 源码预检、应用或回滚 v0.27.1rc TTFT Python 打点 |
| [`kptools-vllm-offline-cann`](vllm-serving/kptools-vllm-offline-cann/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 用动态证据（/proc/PID/maps 加载清单）收敛精简 CANN 离线包：按 soname 搜索的库扁平进 libflat，按路径 dlopen 的 opp 算子保结构，配套工具链与空壳骨架补齐 |
| [`kptools-vllm-offline-env-src`](vllm-serving/kptools-vllm-offline-env-src/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 精简 baseline 离线包中的 env_src 与配套小件：拷 editable 源码（去 .git/tests）、只留 pyACL 的 acl.so、model 只留元数据、root_cache 只留命中 key |
| [`kptools-vllm-offline-pyvenv`](vllm-serving/kptools-vllm-offline-pyvenv/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 离线精简 Python 运行环境（conda env → 免 conda 的 conda-pack venv），按真实运行证据删整包、裁剪包内文件、重定向 editable finder，保留 TPOT 不变 |
| [`kptools-vllm-src-analysis`](vllm-serving/kptools-vllm-src-analysis/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | vLLM / vLLM-Ascend 源码侧版本知识：回答“某个特性/架构（如 ModelRunner V1、ModelRunner V2） 是哪版引入、哪版默认开启、哪版移除”，提取每个成熟版本（vllm-ascend 有 tag 的版本… |
| [`kptools-vllm-ttft`](vllm-serving/kptools-vllm-ttft/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 诊断 vLLM / vLLM-Ascend v0.27.1rc 的首 token 延迟（TTFT），预检已有 Prefill 日志并生成按请求、执行步和 TP 展示的 HTML 报告 |
| [`kptools-vllm-ttft-collect`](vllm-serving/kptools-vllm-ttft-collect/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 为已经运行的 vLLM P/D 服务采集一次可关联的 TTFT 请求证据并生成 JSON 交接 |
| [`kptools-vllm-ttft-instrumentation`](vllm-serving/kptools-vllm-ttft-instrumentation/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 只为 vLLM v0.27.1 源码预检、应用或回滚 TTFT Python 打点 |
| [`kptools-vllm-ttft-report`](vllm-serving/kptools-vllm-ttft-report/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 仅为使用已有 TTFT 采集交接 JSON 生成离线 HTML 报告的任务自动触发 |
| [`kptools-vllm-ttft-workflow`](vllm-serving/kptools-vllm-ttft-workflow/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 编排跨两个或更多阶段的 vLLM TTFT 任务，检查打点、采集和报告之间的证据与授权 |
| [`kunpeng-llama-cpp-tuning`](pytorch-ort-cpu/kunpeng-llama-cpp-tuning/SKILL.md) | PyTorch、ONNX Runtime、llama.cpp 与 KML CPU 推理 | `kpbot-ai-pytorch-ort` | 工作场景：在 Kunpeng/Linux AArch64 CPU 上优化 llama.cpp 本地 Embedding 性能，通过接入新的 CPU 算子库、优化 ggml 后端接入/路由层，或优化 llama.cpp/ggml 的 C/C+… |
| [`model-precision-analysis`](ascend-training/model-precision-analysis/SKILL.md) | 昇腾训练、亲和性与开发云环境 | `kpbot-ai-ascend-training` | 模型精度分析（model precision analysis）— 对比优化前后两次推理运行（torch / torch_npu 精度评测工具输出）的合并结果，计算准确率、定位“优化前答对、优化后答错”的回归题，并判定精度是否达标 |
| [`operator-cache-prepack`](pytorch-ort-cpu/operator-cache-prepack/SKILL.md) | PyTorch、ONNX Runtime、llama.cpp 与 KML CPU 推理 | `kpbot-ai-pytorch-ort` | 为推理算子减少执行对象构造和重复权重打包，设计实例缓存、权重身份与版本失效、线程内独占使用及有界内存 |
| [`operator-stage-profiling`](pytorch-ort-cpu/operator-stage-profiling/SKILL.md) | PyTorch、ONNX Runtime、llama.cpp 与 KML CPU 推理 | `kpbot-ai-pytorch-ort` | 对 CPU 推理算子进行热点采样与内部阶段归因，区分构造、分配清零、布局转换、权重打包、计算和线程调度成本 |
| [`ort-build-test`](pytorch-ort-cpu/ort-build-test/SKILL.md) | PyTorch、ONNX Runtime、llama.cpp 与 KML CPU 推理 | `kpbot-ai-pytorch-ort` | 构建、编译和测试 ONNX Runtime 源码，选择配置与增量构建目标，定位 C++/Python 测试失败，并检查或修复代码格式 |
| [`ort-kdnn-attention-opt`](pytorch-ort-cpu/ort-kdnn-attention-opt/SKILL.md) | PyTorch、ONNX Runtime、llama.cpp 与 KML CPU 推理 | `kpbot-ai-pytorch-ort` | Optimize ONNX Runtime CPU attention and surrounding subgraphs through bottleneck analysis, aggressive fusion, custom ker… |
| [`parallel-unique-pytorch`](pytorch-ort-cpu/parallel-unique-pytorch/SKILL.md) | PyTorch、ONNX Runtime、llama.cpp 与 KML CPU 推理 | `kpbot-ai-pytorch-ort` | 工作场景：优化 embedding lookup 流水线（host 侧 raw_id → unique → hashmap → gather）中 CPU 侧的 unique/sort 瓶颈，用 __gnu_parallel::sort +… |
| [`prepare-fastokens-candidate`](vllm-serving/prepare-fastokens-candidate/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 在独立目录准备指定 fastokens 官方版本，并用 vLLM 的分词器入口验证版本和后端是否生效 |
| [`pytorch-compile-analysis`](pytorch-ort-cpu/pytorch-compile-analysis/SKILL.md) | PyTorch、ONNX Runtime、llama.cpp 与 KML CPU 推理 | `kpbot-ai-pytorch-ort` | 分析 PyTorch torch.compile 的图捕获、graph break、重编译、算子分解融合、布局转换和生成代码，关联实际运行后端 |
| [`pytorch-kdnn-compile`](pytorch-ort-cpu/pytorch-kdnn-compile/SKILL.md) | PyTorch、ONNX Runtime、llama.cpp 与 KML CPU 推理 | `kpbot-ai-pytorch-ort` | 将 PyTorch FX 图中的受支持算子接入 KDNN 严格入口，设计 Fake/Meta 推导、Inductor 外部调用和布局约束 |
| [`pytorch-kdnn-dispatch`](pytorch-ort-cpu/pytorch-kdnn-dispatch/SKILL.md) | PyTorch、ONNX Runtime、llama.cpp 与 KML CPU 推理 | `kpbot-ai-pytorch-ort` | 为 PyTorch CPU 推理算子接入 KDNN，处理已有 ATen 算子的 Dispatcher 替换、原生入口保存、透明回退与严格调用 |
| [`pytorch-operator-accuracy`](pytorch-ort-cpu/pytorch-operator-accuracy/SKILL.md) | PyTorch、ONNX Runtime、llama.cpp 与 KML CPU 推理 | `kpbot-ai-pytorch-ort` | 为 PyTorch CPU 后端算子建立独立参考精度测试，覆盖布局、广播、参数边界、多输出和特殊值，并区分严格后端执行与 eager 原生回退 |
| [`snapshot-tokenizer-environment`](vllm-serving/snapshot-tokenizer-environment/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 记录 vLLM 迁移前的依赖、相关环境变量和 fastokens 原构建，生成回退说明 |
| [`summarize-capture-findings`](vllm-serving/summarize-capture-findings/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 根据已有采集状态和分析产物汇总中文报告，说明结果、指标来源、数据限制和运行状态 |
| [`summarize-environment-findings`](vllm-serving/summarize-environment-findings/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 根据已有的 vLLM-Ascend P/D 单环境分析和环境对比结果生成汇总报告，列出证据、 缺口和待核实项 |
| [`summarize-fastokens-migration`](vllm-serving/summarize-fastokens-migration/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 根据已有探测、候选验证、回放和快照生成中文迁移报告，说明是否具备切换条件 |
| [`tf-benchmark`](tensorflow/tf-benchmark/SKILL.md) | TensorFlow CPU 推理优化 | `kpbot-ai-tensorflow` | 运行 TF 推理端到端压测（benchmark_test.sh），后台 nohup 跑 + 轮询 results.csv，解析 QPS/P99/CPU，并做 QPS 容量扫描找饱和点 |
| [`tf-env-verify`](tensorflow/tf-env-verify/SKILL.md) | TensorFlow CPU 推理优化 | `kpbot-ai-tensorflow` | 验证 TF 推理优化的环境（本地/远程环境询问与记录、测试方法确认、远程执行链路、binary 部署与 kernel 符号检查、进程/端口/gflags 状态、编译产物核对、server 启动与 ready 判定），用于鲲鹏 aarch64… |
| [`tf-graph-optimize`](tensorflow/tf-graph-optimize/SKILL.md) | TensorFlow CPU 推理优化 | `kpbot-ai-tensorflow` | 编写 TF 图优化规则（Grappler remapper / graph_optimizer PatternRewriter），实现算子融合（MatMul、QKV、激活、bias 等），含 matcher 模式匹配、门控注册和匹配验证 |
| [`tf-inference-opt`](tensorflow/tf-inference-opt/SKILL.md) | TensorFlow CPU 推理优化 | `kpbot-ai-tensorflow` | Optimize TensorFlow CPU inference and serving through profiling, graph rewrites, operator-library integration, thread sc… |
| [`tf-inference-optimizer`](tensorflow/tf-inference-optimizer/SKILL.md) | TensorFlow CPU 推理优化 | `kpbot-ai-tensorflow` | TF 推理优化统一工作流（主入口），编排「环境验证 → 基线建立(极限测试) → 多维 profiling(静态图/trace/perf) → 优化迭代(逐优化点 subagent) → 报告」全流程，含滚动 baseline、候选池多维路… |
| [`tf-kernel-optimize`](tensorflow/tf-kernel-optimize/SKILL.md) | TensorFlow CPU 推理优化 | `kpbot-ai-tensorflow` | 编写 TF 自定义 fused op/kernel（REGISTER_OP + REGISTER_KERNEL_BUILDER、grouped GEMM、KDNN 后端），并处理 BUILD 依赖、链接和编译选项，让 kernel 真正编译… |
| [`tf-profile-collector`](tensorflow/tf-profile-collector/SKILL.md) | TensorFlow CPU 推理优化 | `kpbot-ai-tensorflow` | TF 推理多维性能采集编排 |
| [`tf-result-verify`](tensorflow/tf-result-verify/SKILL.md) | TensorFlow CPU 推理优化 | `kpbot-ai-tensorflow` | 验证 TF 推理优化的正确性和收益，从三个维度交叉印证：正确性用例测试（正确性）、op 级 trace 对比、端到端 QPS/P99/CPU 对比，并做收益归因 |
| [`validate-prompt-tokenization`](vllm-serving/validate-prompt-tokenization/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 使用已有后端 golden 与本地 tokenizer 核对 prompt 分词一致性，报告比对范围和不一致项 |
| [`verify-tokenizer-replay`](vllm-serving/verify-tokenizer-replay/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 对比 vLLM 当前分词配置与候选 fastokens 段缓存开启组，检查 token ID、并发、缓存命中、耗时和 RSS |
| [`vllm-eplb-analysis`](vllm-serving/vllm-eplb-analysis/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 用多个独立指标判断 vLLM MoE 推理服务到底有没有专家负载不均衡，再决定要不要上 EPLB |
| [`vllm-eplb-benefit-analysis`](vllm-serving/vllm-eplb-benefit-analysis/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 基于 EPLB 三组对照压测的原始测量，计算 dynamic 相对 off 的收益、距 force 上限的剩余空间，并判定保留 dynamic、回退 off、重调参数还是结论不足 |
| [`vllm-eplb-deploy-validate`](vllm-serving/vllm-eplb-deploy-validate/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 把 EPLB 参数方案确定性落到 vLLM P 节点启动模板，并组织 off/dynamic/force 三态对照压测、采集原始数据 |
| [`vllm-eplb-optimization`](vllm-serving/vllm-eplb-optimization/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 在 vLLM 的 P/D 分离部署里启用、切换或还原 MoE 专家负载均衡（EPLB），并验证它到底有没有收益 |
| [`vllm-eplb-parameter-analysis`](vllm-serving/vllm-eplb-parameter-analysis/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 把 vLLM MoE 的 EPLB 诊断结论收敛成一套确定、可解释的参数方案（模式、ep_size、num_redundant_experts、window_size、step_interval、显存预算） |
| [`vllm-fastokens-segment-cache-migration`](vllm-serving/vllm-fastokens-segment-cache-migration/SKILL.md) | vLLM 推理与服务 | `kpbot-ai-vllm-serving` | 评估 vLLM 部署将分词后端切换为 fastokens 官方最新发行版并启用段缓存（segment cache）的可行性：以合成多轮会话对比基线组与段缓存开启组，验证 token ID 一致性与并发稳定性，测量分词耗时与内存占用，并生成迁… |
<!-- END GENERATED:members -->
