# AI 运行时域

vLLM、TensorFlow、ONNX Runtime、PyTorch、llama.cpp、Ray、KV cache（领域范围见 [仓库结构与技能规范 §4](../../../docs/repo-structure.md)）。本域目录由 `app-tuner`、`code-optimizer`、`common` 三个包中 `domain: ai-runtime` 的技能迁入而成；其中 20 个是内部子技能（父技能为 `kptools-prompt-capture`、`kptools-ascend-pd-env` 等），安装后与其他技能平铺同级，父技能按 ID 路由。原先的 `ascend_kunpeng/`、`ascend_kunpeng/layerwise/`、`mathlib/`、`pytorch-inference/`、`onnxruntime-e2e-build-test/` 分组各有一份 `DOMAIN.md`，其正文作为子域说明保留在文末。技能一律按名引用。

## 成员

| Skill | 所属包 | 取自技能 frontmatter 的 description 首句 |
|---|---|---|
| [`accelerator-optimization`](accelerator-optimization/SKILL.md) | app-tuner | 分析 HPRE/KAE 密码加速卡瓶颈：用 UADK/ASF（e_sse、uadk_engine）把 TLS 握手 RSA 卸载到硬件，覆盖 uacce 设备与引擎判定、依赖与 ASF 使能、quota 与 worker 调优、SQE 计数与 A/B 验证、回滚，已实现完整采集/使能/验证脚本（内部子技能，父技能 `kpbot-app-tuner`） |
| [`adapt-proxy-capture`](adapt-proxy-capture/SKILL.md) | app-tuner | 为未接入采集的 Python proxy 准备并验证 prompt 采集改造（内部子技能，父技能 `kptools-prompt-capture`） |
| [`analyze-environment`](analyze-environment/SKILL.md) | app-tuner | 离线分析一份 vLLM-Ascend P 或 D 容器快照，检查采集完整性并按角色解读 资源、软件栈和启动配置（内部子技能，父技能 `kptools-ascend-pd-env`） |
| [`analyze-request-distribution`](analyze-request-distribution/SKILL.md) | app-tuner | 对已有 prompt 采集分段做宏观分析，交付请求结构、会话规模、缓存与可用时延指标的分布（内部子技能，父技能 `kptools-prompt-capture`） |
| [`analyze-session-prompts`](analyze-session-prompts/SKILL.md) | app-tuner | 从已有 prompt 采集分段分析指定或抽样会话的轮次、内容结构和前缀复用，交付逐轮报告（内部子技能，父技能 `kptools-prompt-capture`） |
| [`ascend-pd-p2p-layerwise-admission`](ascend-pd-p2p-layerwise-admission/SKILL.md) | app-tuner | 昇腾 vLLM-Ascend PD 分离启用公开版 P2P Layerwise（MooncakeLayerwiseConnector / MultiConnector）前的准入检查 |
| [`ascend-pd-p2p-layerwise-config`](ascend-pd-p2p-layerwise-config/SKILL.md) | app-tuner | 生成和校验公开版昇腾 vLLM-Ascend PD 分离 P2P Layerwise 的 Mode A MultiConnector 配置 |
| [`ascend-pd-p2p-layerwise-troubleshooting`](ascend-pd-p2p-layerwise-troubleshooting/SKILL.md) | app-tuner | 排查公开版昇腾 vLLM-Ascend PD 分离 P2P Layerwise Mode A 的启动失败、传输超时、block 映射异常、FirstWin 冲突和精度问题 |
| [`ascend-pd-p2p-layerwise-verification`](ascend-pd-p2p-layerwise-verification/SKILL.md) | app-tuner | 验证昇腾 vLLM-Ascend PD 分离 P2P Layerwise 是否真正生效且结果正确 |
| [`ascend-pd-p2p-layerwise-workflow`](ascend-pd-p2p-layerwise-workflow/SKILL.md) | app-tuner | 编排昇腾 vLLM-Ascend PD 分离 P2P Layerwise 的一键适配流程，把准入、配置、验证和排障串成有停止条件的阶段 |
| [`ascend-vllm-src`](ascend-vllm-src/SKILL.md) | app-tuner | vllm / vllm-ascend 源码解读子 skill（kptools-ascend-profiling-analysis 的配套）（内部子技能，父技能 `kptools-ascend-profiling-analysis`） |
| [`capture-prompts`](capture-prompts/SKILL.md) | app-tuner | 在已接入采集的 proxy 上按授权和时限采集 prompt，确认 worker 开关及写盘状态，交付采集分段（内部子技能，父技能 `kptools-prompt-capture`） |
| [`collect-environment`](collect-environment/SKILL.md) | app-tuner | 只读采集用户指定的 vLLM-Ascend 容器，按 P、D 分别保存环境快照（内部子技能，父技能 `kptools-ascend-pd-env`） |
| [`compare-d-over-time`](compare-d-over-time/SKILL.md) | app-tuner | 离线对比旧 D 与新 D 的 vLLM-Ascend 容器快照，以旧 D 为基线定位环境漂移（内部子技能，父技能 `kptools-ascend-pd-env`） |
| [`compare-p-and-d`](compare-p-and-d/SKILL.md) | app-tuner | 离线比较指定的 vLLM-Ascend P 与 D 容器快照，区分角色差异和待核实的环境差异（内部子技能，父技能 `kptools-ascend-pd-env`） |
| [`compare-p-over-time`](compare-p-over-time/SKILL.md) | app-tuner | 离线对比旧 P 与新 P 的 vLLM-Ascend 容器快照，以旧 P 为基线定位环境漂移（内部子技能，父技能 `kptools-ascend-pd-env`） |
| [`correlate-vllm-logs`](correlate-vllm-logs/SKILL.md) | app-tuner | 将已有 prompt 分析请求表与 vLLM 日志按请求 ID 对齐，交付匹配覆盖率和可用耗时分布（内部子技能，父技能 `kptools-prompt-capture`） |
| [`generate-replay-sessions`](generate-replay-sessions/SKILL.md) | app-tuner | 生成参数可复现的合成多轮会话 JSONL，作为 fastokens 分词回放的输入（内部子技能，父技能 `vllm-fastokens-segment-cache-migration`） |
| [`inspect-proxy-capture`](inspect-proxy-capture/SKILL.md) | app-tuner | 检查指定 proxy 的运行入口和采集接入情况，判断当前实例是否已支持 prompt 采集，并列出判断依据和待确认项（内部子技能，父技能 `kptools-prompt-capture`） |
| [`inspect-tokenizer-backend`](inspect-tokenizer-backend/SKILL.md) | app-tuner | 检查 vLLM 当前生效的分词后端、段缓存配置和迁移条件（内部子技能，父技能 `vllm-fastokens-segment-cache-migration`） |
| [`kml-fft-tuning`](kml-fft-tuning/SKILL.md) | app-tuner | KML_FFT 使用与调优：plan/flags、线程数、MPI 本地尺寸、3D 扩展、FFTW 迁移 |
| [`kpbot-cannlab-webide`](kpbot-cannlab-webide/SKILL.md) | common | 当用户指定 Chrome 标签页、CANNLab「我的环境」、WebIDE 或 CodeArts IDE 时，通过已授权的浏览器会话连接实例、检查 NPU 或恢复任务 |
| [`kpbot-ray-data-performance-analysis`](kpbot-ray-data-performance-analysis/SKILL.md) | app-tuner | 当用户提供 Ray Data Dataset 代码、运行日志、stats 或 profile，或希望采集 Ray Data 性能基线时使用 |
| [`kpbot-ray-imagenet-setup`](kpbot-ray-imagenet-setup/SKILL.md) | app-tuner | 安装并验收 CPU 模式的 Ray ImageNet 图像预处理测试环境 |
| [`kptools-ascend-pd-env`](kptools-ascend-pd-env/SKILL.md) | app-tuner | 采集并对比 vLLM-Ascend P/D 容器环境：系统内核、cgroup 配额、CPU/NUMA 拓扑、 CANN 与驱动版本、npu-smi 快照、进程命令行与环境变量、Python 包清单 |
| [`kptools-cannlab-env`](kptools-cannlab-env/SKILL.md) | app-tuner | 连接并操作 cannlab 分设环境，用于远程调试代码：本机（Windows/SSH 客户端） → CPU dev 容器（持久层，代码与产出的最终保存地）→ 昇腾 NPU Pod（算力 租用层，自动关机/文件清理/IP 不固定） |
| [`kptools-cpuoffload-analyzer`](kptools-cpuoffload-analyzer/SKILL.md) | app-tuner | CPU offload 内存分析器：读取 kptools-cpuoffload-collector 产出的 bundle 目录（L0 probe 快照序列，每 tag 一份 JSON + 可选 L1 alloc/ marks 埋点），执行三条自检（node 映射自洽 / L1 存活配对交叉核对 / 采样比例放大一致），自动判定：总量时间演化、nova slab 是否每步 重建（按共同 rank 对齐）、内存 node 亲和、pinned 骤降（候选解释： 空 slab 驱逐，需 L1 free 佐证） |
| [`kptools-cpuoffload-collector`](kptools-cpuoffload-collector/SKILL.md) | app-tuner | torchtitan-npu CPU offload 内存采集器（L0 外部快照，零侵入） |
| [`kptools-dplb-optimization`](kptools-dplb-optimization/SKILL.md) | app-tuner | 连接远端机器部署 MindIE Motor 负载均衡器（配置/启动/注册/LB 策略调整） |
| [`kptools-dplb-optimization-install`](kptools-dplb-optimization-install/SKILL.md) | app-tuner | MindIE Motor 软件本体的安装/编译/升级/重装：方式 A 自备 whl 直装（空壳 whl 拦截）、 方式 B 源码编译（官方入口 bash build.sh，严禁 pip3 wheel 空壳包）、cargo 离线安装、 运行依赖按上游 requirements.txt 全量补装（whl 无 Requires-Dist）、重装前停旧 coordinator 停服纪律 |
| [`kptools-kperf-topdown-capture`](kptools-kperf-topdown-capture/SKILL.md) | app-tuner | 用 libkperf COUNTING 模式在 vLLM-Ascend 的 model_runner 里埋探针，以 "两次 read 夹区间"采集每个 engine step 的 Kunpeng 920G TopDown L1 原始 PMU 计数（CPU_CYCLES/INST_RETIRED/IF_FETCH_BUBBLE/INST_SPEC），落盘 JSONL， IPC/TopDown 全部离线计算 |
| [`kptools-kvc-bench-matrix`](kptools-kvc-bench-matrix/SKILL.md) | app-tuner | 执行 KVC 传输特征压测矩阵（输入长度档 × 并发档 × 发送模式 × 场景开关），逐请求记录 t0/ttft epoch 与 usage 实测 token 数，与 RoCE 计数器采集窗口联动启停 |
| [`kptools-kvc-concurrency-analyzer`](kptools-kvc-concurrency-analyzer/SKILL.md) | app-tuner | KVC 传输并发弹性分析：在多并发档 get 打点序列上验证"单条耗时 = 传输量 ÷ 有效带宽 + 固定项"仿射两段式管道，由脚本拟合各档斜率带宽/固定项/每 key 斜率并检验跨档重合， 计算聚合吞吐曲线、隐含在传流数（= 聚合 ÷ 单条 p50 带宽，不是 ÷ 并发数）、封顶点、 "带宽 vs 时延"两工作区分界，以及 load_kv ÷ m_store_get 双口径自洽（按 (ts, rank) 配对的耗时比、仅可比样本——调度开销） |
| [`kptools-kvc-crosscheck-analyzer`](kptools-kvc-crosscheck-analyzer/SKILL.md) | app-tuner | KVC 传输总量跨源对账：RoCE 实收 vs P/D offload 双写 vs mooncake master 记账 vs 池 ΔMem/ΔKeys 四源交叉，产出每传输段量级区间（下界/上界）、排除法判定、线上放大倍数及基数口径修正 |
| [`kptools-kvc-packet-size-analyzer`](kptools-kvc-packet-size-analyzer/SKILL.md) | app-tuner | 分析 RoCE chip 计数器差分得出 KVC 报文特征：每方向平均报文大小（Δbytes/Δpackets）、 MTU 净荷拟合、RX 满帧混合比、PFC 帧增量、错包校验、TX/RX 窗口总量对账，全部差分与 拟合计算由 scripts/analyze_packet_size.py 完成，禁止手算 Δ/Δ |
| [`kptools-kvc-rate-profile-analyzer`](kptools-kvc-rate-profile-analyzer/SKILL.md) | app-tuner | 分析 KVC 传输速率时间线与带宽利用率：时间平均 vs 峰值样本双口径（峰值必标采样下界）、0.2s 桶速率剖面、突发窗口检测与 bench epoch 请求归属、链路利用率（口径必声明）、聚合封顶点定位与判别据 |
| [`kptools-kvc-report-builder`](kptools-kvc-report-builder/SKILL.md) | app-tuner | 生成并填充 KVC 特征测试 HTML 报告：骨架生成（结论卡片 card/kpi/src/note 样式系统 + nav + 修订记录区）与证据链规范化落卡（每个数字配原始数据路径或章节锚、口径注模板、交叉引用、修订记录同步），含每次改动的安全编辑流程（基线确认 → 锚点唯一 → 配平校验 → 写盘）与独立体检脚本 |
| [`kptools-kvc-structure-analyzer`](kptools-kvc-structure-analyzer/SKILL.md) | app-tuner | 从引擎打点还原 KV 传输应用层结构：get→key→token 层级、nkeys 分布与 get_token_len 全量性、 每 token 字节数与两栈口径、rank 等量对账（MLA 复制 vs TP 分片判定）、block 对账闭环、 connector 聚合与总量闭环，全部定量计算由 scripts/analyze_structure.py 完成，禁止手算 众数/闭环/ceil 验证 |
| [`kptools-mooncake-instrumentation`](kptools-mooncake-instrumentation/SKILL.md) | app-tuner | 给 Mooncake KV 传输层（mooncake-store 客户端 C++ 源码）打点并在目标容器内编译成 .so： 探测容器现役版本 → 按版本拉取源码 → 应用 [MKT_TTF]/[MKT_FINE]（get 链）与 [MKT_PUT]/[MKT_PFINE]（put 链）传输耗时打点 → 容器内编译 → 产物校验（strings 验 MKT 串 + sha256 清单） |
| [`kptools-mooncake-log-trace`](kptools-mooncake-log-trace/SKILL.md) | app-tuner | 把已编译好的带 MKT 打点 Mooncake .so 部署替换到远端 vLLM 容器并校验生效：产物预检 （MKT 串 + sha256 清单双重门禁）→ 定位容器内现役 .so → 备份 → docker cp 替换 → 回读校验 → 重启指引 → smoke 验证 MKT 成对输出（D 侧 [MKT_TTF]/[MKT_FINE]，P 侧 [MKT_PUT]/[MKT_PFINE]）→ 回滚 |
| [`kptools-prompt-capture`](kptools-prompt-capture/SKILL.md) | app-tuner | 采集并分析 Python proxy 转发给 vLLM 的 prompt：根据用户提供的节点、容器、源码与启动方式接入采集模块，经授权替换并重启 proxy，按指定时间采集请求，分析宏观分布与多轮会话，生成报告，并在用户授权后恢复原版 |
| [`kptools-pypto-deploy`](kptools-pypto-deploy/SKILL.md) | app-tuner | Use when starting or troubleshooting PyPTO Serving without a simulator on real Ascend hardware, including ordinary serving, P/D, Router setup, and CannLab NPU deployment. |
| [`kptools-pypto-monitor`](kptools-pypto-monitor/SKILL.md) | app-tuner | Use when adding or auditing PyPTO Serving P-node timing, PD_DIAG logs, Step and TP attribution, or request timeline continuity. |
| [`kptools-pypto-monitor-viz`](kptools-pypto-monitor-viz/SKILL.md) | app-tuner | Use when rendering PyPTO Serving PD_DIAG v2 prefill logs as standalone HTML or investigating blank phase and TP cells. |
| [`kptools-pypto-sim-deploy`](kptools-pypto-sim-deploy/SKILL.md) | app-tuner | Use when running PyPTO Serving with a2a3sim or a CPU test executor, checking simulated kernels, or validating P-node timing with test doubles. |
| [`kptools-ray-data-environment-check`](kptools-ray-data-environment-check/SKILL.md) | app-tuner | 只读检查本机 Ray Data 环境 |
| [`kptools-ray-imagenet-environment-check`](kptools-ray-imagenet-environment-check/SKILL.md) | app-tuner | 当需要在 Ray ImageNet 预处理基准前只读检查现有 Python/Ray/torchvision 安装、非默认 Ray 端点、认证或 CPU/共享内存/内存/磁盘前置时使用 |
| [`kptools-torchtitan-deploy`](kptools-torchtitan-deploy/SKILL.md) | app-tuner | torchtitan-npu（torchtitan 的昇腾后端扩展插件）部署手册与踩坑指导： 安装、配置系统、启动与排障 |
| [`kptools-tpsplit-check`](kptools-tpsplit-check/SKILL.md) | app-tuner | 根据线上 vLLM-Ascend 部署的实测显存数据，测算「当前 TP 能否在单卡显存约束下继续切分成更多 DP」，并生成可行性分析报告（Markdown） |
| [`kptools-tpsplit-log-analysis`](kptools-tpsplit-log-analysis/SKILL.md) | app-tuner | 解析本地 TTFT 打点日志（一次压测一套 4 份）生成 TTFT breakdown Excel（毫秒）+ 文字结论，并按 ttft_table.csv 契约导出供下游收益对比消费 |
| [`kptools-tpsplit-log-collector`](kptools-tpsplit-log-collector/SKILL.md) | app-tuner | 从远端 P/D/proxy/压测端宿主机定位、校验、暂存并回传 TTFT 打点日志（一次压测一套 4 份：P prefill.log（多 P 每台一份）/ D decode.log / proxy load_balance.log / 压测端 manual_*_dumpjsonl.json），产物统一落到本地同一目录交下游解析 |
| [`kptools-tpsplit-log-trace`](kptools-tpsplit-log-trace/SKILL.md) | app-tuner | 把 TTFT breakdown 打点 patch 部署到远端 vLLM Ascend 容器（PD 分离）并校验生效 |
| [`kptools-tpsplit-optimization`](kptools-tpsplit-optimization/SKILL.md) | app-tuner | TP 拆分、TP size 变更、张量并行度调整、单机 TP 闭环、去 Ray 化、显式 DP 组网（rpc-port 16600）、单机双实例 9000/9001 分流：连接远端把跨机 TP32+Ray Prefill 迁移为新 TP size（TP8/TP4/TP16）+ Mooncake tp/dp 对齐，按 tpsplit 可行性报告或用户给定值部署，含配置调用链梳理与拉起验证（L0-L3） |
| [`kptools-tpsplit-optimization-verify`](kptools-tpsplit-optimization-verify/SKILL.md) | app-tuner | TP 拆分 / TP 拓扑迁移部署完成后的交付验证（L4-L6）：L4 功能测试（正确性 / max-model-len 边界 / 解析器）、L5 性能对比（Prefill 吞吐 / TTFT / KV 传输带宽，对比部署时停服前归档的旧基线，同口径）、L6 稳定性观察（KV 报错率 / 偶发 NPU 错误 / DP 掉员 / 实例重启） |
| [`kptools-tpsplit-report`](kptools-tpsplit-report/SKILL.md) | app-tuner | 分析 TP 拆分（tpsplit）前后两套 TTFT 分阶段表格与打点日志，生成收益分析对比报告（Markdown + HTML），明确收益点并给出三级证据链（claim → 表格分位数 → 原始日志行） |
| [`kptools-train-mem-affinity`](kptools-train-mem-affinity/SKILL.md) | app-tuner | 训练场景的内存亲和性分析：对 torchrun/mpirun/HCCL world 的每个 rank 进程聚合 /proc numa_maps，输出"每个 rank 的驻留内存分布在哪些 NUMA node"并按方法论判据给出亲和性分析 |
| [`kptools-vllm-ascend-ttft-instrumentation`](kptools-vllm-ascend-ttft-instrumentation/SKILL.md) | app-tuner | 只为 vLLM-Ascend 源码预检、应用或回滚 v0.27.1rc TTFT Python 打点 |
| [`kptools-vllm-offline-cann`](kptools-vllm-offline-cann/SKILL.md) | app-tuner | 用动态证据（/proc/PID/maps 加载清单）收敛精简 CANN 离线包：按 soname 搜索的库扁平进 libflat，按路径 dlopen 的 opp 算子保结构，配套工具链与空壳骨架补齐 |
| [`kptools-vllm-offline-env-src`](kptools-vllm-offline-env-src/SKILL.md) | app-tuner | 精简 baseline 离线包中的 env_src 与配套小件：拷 editable 源码（去 .git/tests）、只留 pyACL 的 acl.so、model 只留元数据、root_cache 只留命中 key |
| [`kptools-vllm-offline-pyvenv`](kptools-vllm-offline-pyvenv/SKILL.md) | app-tuner | 离线精简 Python 运行环境（conda env → 免 conda 的 conda-pack venv），按真实运行证据删整包、裁剪包内文件、重定向 editable finder，保留 TPOT 不变 |
| [`kptools-vllm-src-analysis`](kptools-vllm-src-analysis/SKILL.md) | app-tuner | vLLM / vLLM-Ascend 源码侧版本知识：回答“某个特性/架构（如 ModelRunner V1、ModelRunner V2） 是哪版引入、哪版默认开启、哪版移除”，提取每个成熟版本（vllm-ascend 有 tag 的版本）的 源码锚点（文件:行号、类/方法、版本间漂移）供 profiling 分析 skill 做调用栈定位， 并给出各版本更新内容与性能条目的证据等级 |
| [`kptools-vllm-ttft`](kptools-vllm-ttft/SKILL.md) | app-tuner | 诊断 vLLM / vLLM-Ascend v0.27.1rc 的首 token 延迟（TTFT），预检已有 Prefill 日志并生成按请求、执行步和 TP 展示的 HTML 报告 |
| [`kptools-vllm-ttft-instrumentation`](kptools-vllm-ttft-instrumentation/SKILL.md) | app-tuner | 只为 vLLM v0.27.1 源码预检、应用或回滚 TTFT Python 打点 |
| [`kptools-vllm-ttft-workflow`](kptools-vllm-ttft-workflow/SKILL.md) | app-tuner | 编排跨两个或更多阶段的 vLLM TTFT 任务，检查打点、采集和报告之间的证据与授权 |
| [`kunpeng-llama-cpp-tuning`](kunpeng-llama-cpp-tuning/SKILL.md) | code-optimizer | 工作场景：在 Kunpeng/Linux AArch64 CPU 上优化 llama.cpp 本地 Embedding 性能，通过接入新的 CPU 算子库、优化 ggml 后端接入/路由层，或优化 llama.cpp/ggml 的 C/C++ 实现，降低端到端延迟或提高吞吐量， 并保证 Embedding 正确性 |
| [`model-precision-analysis`](model-precision-analysis/SKILL.md) | app-tuner | 模型精度分析（model precision analysis）— 对比优化前后两次推理运行（torch / torch_npu 精度评测工具输出）的合并结果，计算准确率、定位“优化前答对、优化后答错”的回归题，并判定精度是否达标 |
| [`operator-cache-prepack`](operator-cache-prepack/SKILL.md) | code-optimizer | 为推理算子减少执行对象构造和重复权重打包，设计实例缓存、权重身份与版本失效、线程内独占使用及有界内存 |
| [`operator-stage-profiling`](operator-stage-profiling/SKILL.md) | code-optimizer | 对 CPU 推理算子进行热点采样与内部阶段归因，区分构造、分配清零、布局转换、权重打包、计算和线程调度成本 |
| [`ort-build-test`](ort-build-test/SKILL.md) | code-optimizer | 构建、编译和测试 ONNX Runtime 源码，选择配置与增量构建目标，定位 C++/Python 测试失败，并检查或修复代码格式 |
| [`ort-kdnn-attention-opt`](ort-kdnn-attention-opt/SKILL.md) | code-optimizer | Optimize ONNX Runtime CPU attention and surrounding subgraphs through bottleneck analysis, aggressive fusion, custom kernels, layout and scheduling changes, and benchmark validation. Includes optional KDNN/AArch64 integration examples; useful with other CPU backends as well. |
| [`parallel-unique-pytorch`](parallel-unique-pytorch/SKILL.md) | code-optimizer | 工作场景：优化 embedding lookup 流水线（host 侧 raw_id → unique → hashmap → gather）中 CPU 侧的 unique/sort 瓶颈，用 __gnu_parallel::sort + OpenMP 手写并行 unique 替代单线程的 np.unique/torch.unique， 并以 TORCH_LIBRARY + register_fake 整合为支持 torch.compile 的 torch.ops.* 自定义算子 |
| [`prepare-fastokens-candidate`](prepare-fastokens-candidate/SKILL.md) | app-tuner | 在独立目录准备指定 fastokens 官方版本，并用 vLLM 的分词器入口验证版本和后端是否生效（内部子技能，父技能 `vllm-fastokens-segment-cache-migration`） |
| [`pytorch-compile-analysis`](pytorch-compile-analysis/SKILL.md) | code-optimizer | 分析 PyTorch torch.compile 的图捕获、graph break、重编译、算子分解融合、布局转换和生成代码，关联实际运行后端 |
| [`pytorch-kdnn-compile`](pytorch-kdnn-compile/SKILL.md) | code-optimizer | 将 PyTorch FX 图中的受支持算子接入 KDNN 严格入口，设计 Fake/Meta 推导、Inductor 外部调用和布局约束 |
| [`pytorch-kdnn-dispatch`](pytorch-kdnn-dispatch/SKILL.md) | code-optimizer | 为 PyTorch CPU 推理算子接入 KDNN，处理已有 ATen 算子的 Dispatcher 替换、原生入口保存、透明回退与严格调用 |
| [`pytorch-operator-accuracy`](pytorch-operator-accuracy/SKILL.md) | code-optimizer | 为 PyTorch CPU 后端算子建立独立参考精度测试，覆盖布局、广播、参数边界、多输出和特殊值，并区分严格后端执行与 eager 原生回退 |
| [`snapshot-tokenizer-environment`](snapshot-tokenizer-environment/SKILL.md) | app-tuner | 记录 vLLM 迁移前的依赖、相关环境变量和 fastokens 原构建，生成回退说明（内部子技能，父技能 `vllm-fastokens-segment-cache-migration`） |
| [`summarize-environment-findings`](summarize-environment-findings/SKILL.md) | app-tuner | 根据已有的 vLLM-Ascend P/D 单环境分析和环境对比结果生成汇总报告，列出证据、 缺口和待核实项（内部子技能，父技能 `kptools-ascend-pd-env`） |
| [`tf-benchmark`](tf-benchmark/SKILL.md) | code-optimizer | 运行 TF 推理端到端压测（benchmark_test.sh），后台 nohup 跑 + 轮询 results.csv，解析 QPS/P99/CPU，并做 QPS 容量扫描找饱和点 |
| [`tf-env-verify`](tf-env-verify/SKILL.md) | code-optimizer | 验证 TF 推理优化的环境（本地/远程环境询问与记录、测试方法确认、远程执行链路、binary 部署与 kernel 符号检查、进程/端口/gflags 状态、编译产物核对、server 启动与 ready 判定），用于鲲鹏 aarch64 服务器 |
| [`tf-graph-optimize`](tf-graph-optimize/SKILL.md) | code-optimizer | 编写 TF 图优化规则（Grappler remapper / graph_optimizer PatternRewriter），实现算子融合（MatMul、QKV、激活、bias 等），含 matcher 模式匹配、门控注册和匹配验证 |
| [`tf-inference-opt`](tf-inference-opt/SKILL.md) | code-optimizer | Optimize TensorFlow CPU inference and serving through profiling, graph rewrites, operator-library integration, thread scheduling, serialization, and build tuning. Use for TF latency/throughput diagnosis, fusion, prepacking, or benchmark validation, especially C++ Session-based serving and recommendation models. Encourages new fusion patterns, workload specialization, and cross-layer optimization; use kernel-specific guidance when needed. |
| [`tf-inference-optimizer`](tf-inference-optimizer/SKILL.md) | code-optimizer | TF 推理优化统一工作流（主入口），编排「环境验证 → 基线建立(极限测试) → 多维 profiling(静态图/trace/perf) → 优化迭代(逐优化点 subagent) → 报告」全流程，含滚动 baseline、候选池多维路由、外部构建协作、正确性用例硬门控、负收益根因分析 |
| [`tf-kernel-optimize`](tf-kernel-optimize/SKILL.md) | code-optimizer | 编写 TF 自定义 fused op/kernel（REGISTER_OP + REGISTER_KERNEL_BUILDER、grouped GEMM、KDNN 后端），并处理 BUILD 依赖、链接和编译选项，让 kernel 真正编译进 binary 且能在同步/异步环境运行 |
| [`tf-profile-collector`](tf-profile-collector/SKILL.md) | code-optimizer | TF 推理多维性能采集编排 |
| [`tf-result-verify`](tf-result-verify/SKILL.md) | code-optimizer | 验证 TF 推理优化的正确性和收益，从三个维度交叉印证：正确性用例测试（正确性）、op 级 trace 对比、端到端 QPS/P99/CPU 对比，并做收益归因 |
| [`validate-prompt-tokenization`](validate-prompt-tokenization/SKILL.md) | app-tuner | 使用已有后端 golden 与本地 tokenizer 核对 prompt 分词一致性，报告比对范围和不一致项（内部子技能，父技能 `kptools-prompt-capture`） |
| [`verify-tokenizer-replay`](verify-tokenizer-replay/SKILL.md) | app-tuner | 对比 vLLM 当前分词配置与候选 fastokens 段缓存开启组，检查 token ID、并发、缓存命中、耗时和 RSS（内部子技能，父技能 `vllm-fastokens-segment-cache-migration`） |
| [`vllm-eplb-analysis`](vllm-eplb-analysis/SKILL.md) | app-tuner | 用多个独立指标判断 vLLM MoE 推理服务到底有没有专家负载不均衡，再决定要不要上 EPLB |
| [`vllm-eplb-benefit-analysis`](vllm-eplb-benefit-analysis/SKILL.md) | app-tuner | 基于 EPLB 三组对照压测的原始测量，计算 dynamic 相对 off 的收益、距 force 上限的剩余空间，并判定保留 dynamic、回退 off、重调参数还是结论不足 |
| [`vllm-eplb-deploy-validate`](vllm-eplb-deploy-validate/SKILL.md) | app-tuner | 把 EPLB 参数方案确定性落到 vLLM P 节点启动模板，并组织 off/dynamic/force 三态对照压测、采集原始数据 |
| [`vllm-eplb-optimization`](vllm-eplb-optimization/SKILL.md) | app-tuner | 在 vLLM 的 P/D 分离部署里启用、切换或还原 MoE 专家负载均衡（EPLB），并验证它到底有没有收益 |
| [`vllm-eplb-parameter-analysis`](vllm-eplb-parameter-analysis/SKILL.md) | app-tuner | 把 vLLM MoE 的 EPLB 诊断结论收敛成一套确定、可解释的参数方案（模式、ep_size、num_redundant_experts、window_size、step_interval、显存预算） |
| [`vllm-fastokens-segment-cache-migration`](vllm-fastokens-segment-cache-migration/SKILL.md) | app-tuner | 评估 vLLM 部署将分词后端切换为 fastokens 官方最新发行版并启用段缓存（segment cache）的可行性：以合成多轮会话对比基线组与段缓存开启组，验证 token ID 一致性与并发稳定性，测量分词耗时与内存占用，并生成迁移前快照与回退说明 |

## 目录约定

- 技能直接平铺为 `Plugins/domains/ai-runtime/<skill>/SKILL.md`；本目录恒带 `DOMAIN.md`（安装器据此识别为分组）。目录内不放置共享的 `references/` 或 `scripts/`。
- 用例镜像的构建上下文取 `Plugins/`，路径以 `domains/ai-runtime/<skill>/` 为前缀。
- 新增成员只在本文件登记；`skill.yaml` 以 `domain: ai-runtime` 声明位置、以 `package` 声明所属发布包。

## Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/ai-runtime/**`

## 子域：Layerwise（原 ascend_kunpeng/layerwise/ 分组文档）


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

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/ai-runtime/**`

## 子域：MathLib（原 mathlib/ 分组文档）


鲲鹏数学库 KML（HPCKit / BoostKit 数学库）各个子库的**接口用法、配置与调优判定**：
FFT、BLAS、SPARSE、SVML 等。只回答「这个库怎么用、参数怎么定、为什么慢」，
不判断跨架构结果一致性。

### 边界判据

- **属于本域**：结论只涉及某个 KML 子库自身的接口语义、参数约束、线程/MPI 配置与性能口径
  （例：`plan_with_nthreads` 必须在建 plan 之前调、R2C 的 out 按半复数尺寸开）。
- **不属于本域**：
  - 跨架构（x86 ↔ ARM）浮点结果是否一致、误差分层与验收 → **precision 域**（独立领域，负责一致性判定）。
  - 只在昇腾 NPU 侧成立的算子/CANN 数值话题 → 昇腾采集/算子侧。
  - 应用层热点定位与代码改写 → `code-optimizer` 各阶段技能。
  - 第三方库（FFTW / OpenBLAS / cuFFT）自身的选型与调优：不入本域，本域只写「迁移到 KML 要改什么」。

### 成员

| Skill | 职责 |
|---|---|
| [`kml-fft-tuning`](kml-fft-tuning/SKILL.md) | KML_FFT 的使用与调优：plan 建立/destroy 与 rank、n 约束，flags 只有 ESTIMATE/PATIENT 两档（无 MEASURE、本版无 wisdom 序列化），线程数在建 plan 时快照（init_threads → plan_with_nthreads → 建 plan → cleanup_threads），guru/guru_split/guru64/many 的 dims·stride·embed 语义，MPI local_size 家族与 SCRAMBLED/TRANSPOSED 标志，分布式转置，3D 扩展接口的 SCALFFT_* 环境变量，以及 FFTW→KML 迁移的五处必改 |

### 域内路由

```
KML_FFT 的 plan/flags/约束怎么用        → kml-fft-tuning（references/02）
线程数设了不生效 / 多线程               → kml-fft-tuning（references/05）
MPI 下本地缓冲、转置、scrambled         → kml-fft-tuning（references/06）
3D FFT 不满速，要调进程排布/转置算法    → kml-fft-tuning（references/07 + 08）
FFTW 代码要迁到 KML                     → kml-fft-tuning（references/09）
两边结果对不上、要判精度                → 不属本域：交 precision 域（跨架构一致性判定）
```

### 后续迁入 / 待议

- `KML_BLAS` / `KML_SPARSE` / `KML_SVML` 的使用与调优待沉淀，按同一体例（接口表 + 硬约束 + 判定表）并入本域。
- 数学库侧的「同一个库不同版本性能/精度行为」对比暂不入库：需要实测数据支撑，先留在 experiment 记录里。

## 子域：PyTorch 推理（原 code-optimizer 侧 pytorch-inference/ 分组文档）


面向 PyTorch CPU 推理场景的算子后端接入、编译集成、执行复用、数值验证与性能归因。技能根据使用者目标环境的接口、版本与支持范围实施，可独立用于算子后端开发和验证；其中 `operator-cache-prepack` 与 `operator-stage-profiling` 同样可复用于其他 C++ CPU 推理后端。

### 成员

#### 成员（原“计划迁入”清单，均已随本领域迁入）

- `pytorch-kdnn-dispatch` —— 替换 ATen CPU 算子，设计原生回退和严格 KDNN 入口
- `pytorch-kdnn-compile` —— FX 图选择、Fake/Meta 和 Inductor 外部调用接入
- `operator-cache-prepack` —— 复用后端执行实例和权重打包数据（不限于 PyTorch）
- `pytorch-operator-accuracy` —— 独立参考、边界输入和严格路径的算子精度验证
- `pytorch-compile-analysis` —— 编译图、布局转换、生成代码与实际后端调用分析
- `operator-stage-profiling` —— CPU 算子热点采样、阶段耗时与并行成本归因（不限于 PyTorch）

每个技能可独立使用。开发接入时按当前问题选取技能，不强制运行全部流程。已有 `parallel-unique-pytorch` 面向并行 unique 和新增自定义算子；本域的 dispatch 技能面向已有 ATen 算子的后端替换。

### Review

- owners: []（待指派）
- 评审范围：`Plugins/domains/ai-runtime/**`
- 成员登记在本文件；安装时技能展开为平铺目录，不依赖分组之间的相对引用。

## 子域：ONNX Runtime 端到端构建测试（原 code-optimizer 侧 onnxruntime-e2e-build-test/ 分组文档）


负责 ONNX Runtime 的构建、测试、代码检查及框架接入验证。与搜推业务 DAG、向量检索和应用运行参数调优分别归档。

### 成员

| Skill | 职责 |
|---|---|
| [`ort-build-test`](ort-build-test/SKILL.md) | ONNX Runtime 源码配置与增量构建、C++/Python 定向测试、lint；附 KPBench/KDNN 分支的验证边界 |

### 域内路由

- 请求编译 ORT、配置 EP、生成 wheel、运行或排查测试、检查格式时，使用 `ort-build-test`。
- 请求设计或实现 attention 融合、布局或算子优化时，使用已安装的 `ort-kdnn-attention-opt`；本域技能负责相应构建和测试，不替代优化设计。
- 原有推理相关 skill 尚在其他目录，本次不移动或复制它们。安装器按 `DOMAIN.md` 发现本域，将技能展开到目标工具的 `skills/ort-build-test/`。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/ai-runtime/**`。
- 新成员在本文件登记，不改插件 README 的总表或全局路由表。

## 子域：Ascend + Kunpeng 异构协同（原 app-tuner 侧 ascend_kunpeng/ 分组文档）

同一套部署里**同时**涉及昇腾 NPU 与鲲鹏 CPU 的问题：P/D 两侧环境一致性、Host 侧 KV/内存分层与 offload、NUMA 绑核与 NPU/HCCS 亲和、Host 侧预处理与 tokenizer 并行、RoCE 网卡亲和与 HCCL 联动。

### 边界判据

- **属于本子域**：结论只有把 NPU 与 CPU 两侧放在一起看才成立（例：P/D 两侧 cpuset 配额不一致导致 decode 抖动；Host 侧 NUMA 跨 node 取 KV 拖慢 TTFT；RoCE 网卡与 NPU device 不在同一 NUMA node）。
- **不属于本子域**：只在 NPU 侧成立（单卡/集群状态采集、CANN/算子、HCCL 通信自身）→ 归昇腾采集/算子侧；只在 CPU 侧成立（Kunpeng 上的算子与系统调优）→ 归 `code-optimizer` 的鲲鹏侧或 `microservice/`。

### 成员（按领域分置）

| Skill | 职责 |
|---|---|
| [`kptools-ascend-pd-env`](kptools-ascend-pd-env/SKILL.md) | 采集并对比 vLLM-Ascend P/D 容器环境：内核、cgroup 配额、CPU/NUMA 拓扑、CANN 与驱动版本、npu-smi 快照、进程命令行与环境变量、Python 包清单。单容器出单环境报告，多容器或搭配已有采集包则自动对比并标差异 |
| [`kptools-shell-format-quality-checker`](../../tools/kptools-shell-format-quality-checker/SKILL.md)（已迁入 `Plugins/tools/`） | 只读检查 Linux 部署 Shell 脚本的 CRLF/BOM、续行、解释器语法和 ShellCheck 告警；不执行脚本或验证 P/D 拓扑 |
| [`kptools-ascend-profiling-analysis`](../profiling-observability/kptools-ascend-profiling-analysis/SKILL.md)（已迁入 `profiling-observability` 领域目录） | 昇腾 NPU profiling trace 的深度分析：`build_index` / `query` 工作流解析 chrome trace，拆 step、算子级耗时、AI Core / AICPU / HCCL 占比与空泡，配合 `calltree` 与 HTML 报告定位 P/D 两侧的算子与通信瓶颈 |

### 域内路由

- 怀疑 **P/D 两侧环境不一致**（版本漂移、cpuset/cgroup 配额、HCCL 变量、跨机跨时间快照对比）→ `kptools-ascend-pd-env`。
- 已有 NPU **profiling trace，要拆 step / 算占比 / 找空泡与通信瓶颈** → `kptools-ascend-profiling-analysis`。
- 要在 A+K 上做**端到端调优**（PD 分离部署参数、Host 侧瓶颈归因、NUMA/亲和、HCCL 与 RoCE 联动）→ 规划中的主线 skill `ascend-kunpeng-pd-disaggregation-tuning`。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/ai-runtime/**`（跨领域成员随所在领域评审）
