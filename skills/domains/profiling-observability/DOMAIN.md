# Profiling 采集与分析域

昇腾 NPU profiling 采集与 trace 解析、优化前后专项 diff、设备空闲（Free）窗口归因与瓶颈定位、宿主机线程热点/指令混合与集群遥测采集（领域范围见 [仓库结构与技能规范 §4](../../../docs/governance/repo-structure.md)）。

本域已按子领域拆分（[仓库结构 §1.2](../../../docs/governance/repo-structure.md)）：**每个子领域是一个目录、一个可单独安装的插件，也是一个负责人边界**。子领域在 [`domain.yaml`](domain.yaml) 中登记（插件名、范围、owners），各子领域目录下的 `DOMAIN.md` 记录其成员、域内说明与评审口径。技能一律按名引用，安装后与其他技能平铺同级。

## 子领域

<!-- BEGIN GENERATED:subdomains (tools/build_domain_docs.py) -->
| 子领域 | 目录 | 插件 | 技能数 | 范围 |
|---|---|---|---|---|
| [昇腾 Profiling 采集与基础 Trace 分析](ascend-trace-core/DOMAIN.md) | `ascend-trace-core/` | `kpbot-prof-ascend-core` | 10 | 昇腾 NPU 与服务框架级 profiling/npu-smi 采集、有栈/无栈 trace 解析、step 自动切分、stream 并发与跨流依赖、Host 下发耗时统计、vLLM prefill/decode 阶段打标与 host/device 时间轴对齐 |
| [昇腾 Profiling 前后对比与专项 Diff](ascend-trace-compare/DOMAIN.md) | `ascend-trace-compare/` | `kpbot-prof-ascend-compare` | 11 | 两份或多步昇腾 NPU profiling 的统一对比编排入口（compare-hub）、步耗时与四分类总览对比，以及算子统计、enqueue/dequeue 下发排队、设备气泡、Free 子类、算子融合、H2D/D2H 拷贝、Python 调用栈与单采集内 step 组专项对比 |
| [昇腾 Profiling 设备空闲（Free）窗口归因](ascend-free-window/DOMAIN.md) | `ascend-free-window/` | `kpbot-prof-ascend-free` | 8 | 单份昇腾 NPU profiling 的 Free 空闲窗口统一推导、窗口前后相邻算子定位、重叠 Host 调用栈与函数行为分析、五分类与可行动六子类拆解，以及窗口集合统计画像（分位数、周期性、Pareto） |
| [昇腾 Profiling 专项瓶颈窗口定位](ascend-bottlenecks/DOMAIN.md) | `ascend-bottlenecks/` | `kpbot-prof-ascend-bottleneck` | 5 | 昇腾 NPU profiling 在 Free 窗口与 step 内的五类专项瓶颈深挖：空白 Free 窗口真伪判定、HCCL 通信等待/传输/失衡定位、H2D/D2H 同步拷贝与引擎争用、Host 下发阻塞以及 AICPU 算子回退与排队定位 |
| [宿主机线程热点、指令构成与集群遥测采集](host-observability/DOMAIN.md) | `host-observability/` | `kpbot-prof-host-observability` | 7 | vLLM 宿主机关键线程 perf 用户态热点与内核态高占比归因、DynamoRIO 单 step 指令类型构成采集、KVC 引擎/存储日志与 RoCE 网卡驱动计数器远程采集，以及全核 htop 与 NUMA lmbench 带宽子技能 |

整域安装用 bundle 插件 `kpbot-profiling-observability`（依赖上表全部插件，本身不含技能）。
<!-- END GENERATED:subdomains -->

## 安装

- 单个子领域：Claude Code 用 `/plugin install <插件>@kpbot-marketplace`；install.sh 用 `bash install.sh project <claude|opencode|codex|dsh> --plugins <插件>[,<插件>...]`。插件声明的依赖会一并安装。
- 整个领域：安装 bundle 插件 `kpbot-profiling-observability`。
- 不带 `--plugins` 时，安装器仍安装全部插件（含本域全部子领域），行为与拆分前一致。
- 内部子技能遵循父技能随包规则（`tools/validate_catalog.py` R11）：父技能为 `kpbot-app-tuner` 的 3 个内部子技能（`vllm-ascend-profiling`、`kptools-htop-all-cpu-meters`、`kptools-numa-lmbench-bandwidth`）目录由本域对应子领域维护，随 `app-tuner` 包发布；位于 [AI 运行时域](../ai-runtime/vllm-serving/DOMAIN.md) 的内部子技能 `ascend-vllm-src`（父技能 `kptools-ascend-profiling-analysis`）随父技能所在的子领域插件发布。
- 原归本域的 `agent-memory-topdown-analysis` 已随所属技能族归位至 [Agent 记忆域](../agent-memory/DOMAIN.md)。

## 目录约定

- 领域根目录只放 `domain.yaml`、`DOMAIN.md` 与已登记的子领域目录；子领域目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（`tools/validate_catalog.py` R10）。
- 用例镜像的构建上下文取 `skills/`，路径以 `domains/profiling-observability/<子领域>/<skill>/` 为前缀。
- 新增技能：放进对应子领域目录，`skill.yaml` 声明 `domain: profiling-observability`、`subdomain: <子领域>`、`package: <子领域插件>`（R11）；正文按名提到的其他插件的技能写进 `requires`（硬依赖，安装时一并装上）或 `suggests`（软依赖，运行时提示）（R12）。
- 新增子领域：新建目录、目录下的 `DOMAIN.md`（含 `<!-- BEGIN GENERATED:members -->` 生成区块）与 `.claude-plugin/plugin.json`，在 `domain.yaml` 登记，再依次运行 `tools/build_catalog.py`、`tools/build_domain_docs.py`、`tools/build_claude_plugins.py`。

## 跨域边界

- 跨领域通用 `perf` / 火焰图 / eBPF / 系统基线采集与微架构工具归 [通用工具集](../../tools/) 下的共享工具插件；
- vLLM TTFT 打点与推理服务调优、MindIE Motor（DPLB）与 Mooncake KV 传输层分析归 [AI 运行时域](../ai-runtime/DOMAIN.md)；
- 记忆框架客户端 top-down 微架构分析归 [Agent 记忆域](../agent-memory/DOMAIN.md)。

## 全部成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 子领域 | 发布插件 | description 首句 |
|---|---|---|---|
| [`kptools-ascend-profiling`](ascend-trace-core/kptools-ascend-profiling/SKILL.md) | 昇腾 Profiling 采集与基础 Trace 分析 | `kpbot-prof-ascend-core` | 采集 NPU 算子级与服务框架级性能数据：算子执行时间、kernel 数据、HCCL 通信 分析、CPU-NPU 异构 trace、训练迭代分解、请求生命周期/KVCache/Batch 调度 |
| [`kptools-ascend-profiling-aicpu-bottleneck`](ascend-bottlenecks/kptools-ascend-profiling-aicpu-bottleneck/SKILL.md) | 昇腾 Profiling 专项瓶颈窗口定位 | `kpbot-prof-ascend-bottleneck` | T5-11：在 Free 窗口与 step 内定位 Ascend/torch_npu profiling 的 AICPU 瓶颈—— AICPU 任务数量/执行/排队、为什么走 AICPU（communication/dynamic shap… |
| [`kptools-ascend-profiling-analysis`](ascend-trace-core/kptools-ascend-profiling-analysis/SKILL.md) | 昇腾 Profiling 采集与基础 Trace 分析 | `kpbot-prof-ascend-core` | 分析 torch_npu/Ascend profiler 的有栈 trace（trace_view.json 含 python_function，LLM/vLLM 推理场景） |
| [`kptools-ascend-profiling-analysis-nostack`](ascend-trace-core/kptools-ascend-profiling-analysis-nostack/SKILL.md) | 昇腾 Profiling 采集与基础 Trace 分析 | `kpbot-prof-ascend-core` | 分析 torch_npu/Ascend profiler 的无栈 trace（trace_view.json 中无 python_function） |
| [`kptools-ascend-profiling-blank-free`](ascend-bottlenecks/kptools-ascend-profiling-blank-free/SKILL.md) | 昇腾 Profiling 专项瓶颈窗口定位 | `kpbot-prof-ascend-bottleneck` | T5-6：判定 Ascend/torch_npu profiling 的空白 Free 窗口——窗口内既无 kernel 也无 host 事件/栈—— 属于真空闲、采样缺口、时钟偏移还是侧车缺失，输出 blank_type、证据与置信度 |
| [`kptools-ascend-profiling-comm-bottleneck`](ascend-bottlenecks/kptools-ascend-profiling-comm-bottleneck/SKILL.md) | 昇腾 Profiling 专项瓶颈窗口定位 | `kpbot-prof-ascend-bottleneck` | T5-8：通信瓶颈窗口定位 |
| [`kptools-ascend-profiling-compare`](ascend-trace-compare/kptools-ascend-profiling-compare/SKILL.md) | 昇腾 Profiling 前后对比与专项 Diff | `kpbot-prof-ascend-compare` | 对比两份 Ascend/torch_npu profiling（优化前后、配置/版本差异、或同负载两次采集）， 输出步耗时、四分类、算子/通信/Host API 的变化与瓶颈迁移，并区分“实质变化”和“数据波动” |
| [`kptools-ascend-profiling-compare-bubble`](ascend-trace-compare/kptools-ascend-profiling-compare-bubble/SKILL.md) | 昇腾 Profiling 前后对比与专项 Diff | `kpbot-prof-ascend-compare` | 设备气泡窗口专项：在 Ascend/torch_npu profiling 的设备时间轴上定位「应执行而空闲」的窗口， 给出位置（绝对起止时间戳）、时长与三类归因（不可归因空窗 / 通信等待 / 同步），并支持两份采集前后对比 |
| [`kptools-ascend-profiling-compare-dequeue`](ascend-trace-compare/kptools-ascend-profiling-compare-dequeue/SKILL.md) | 昇腾 Profiling 前后对比与专项 Diff | `kpbot-prof-ascend-compare` | 专项对比：两份 Ascend/torch_npu profiling 的 host dequeue（排队等待）时延—— 下发完成到设备 kernel 启动的等待分布（p50/p95）、每步等待总量、等待在运行时间中的占比 |
| [`kptools-ascend-profiling-compare-enqueue`](ascend-trace-compare/kptools-ascend-profiling-compare-enqueue/SKILL.md) | 昇腾 Profiling 前后对比与专项 Diff | `kpbot-prof-ascend-compare` | 专项对比：两份 Ascend/torch_npu profiling 的 host 下发（enqueue）时延—— 每算子下发耗时分布（p50/p95）、下发→设备启动延迟、每步下发总量、下发与设备执行的重叠比 |
| [`kptools-ascend-profiling-compare-free`](ascend-trace-compare/kptools-ascend-profiling-compare-free/SKILL.md) | 昇腾 Profiling 前后对比与专项 Diff | `kpbot-prof-ascend-compare` | 专项分析/对比：把 profiling 里的设备空闲（Free）拆成可行动的子类—— host_busy（host 忙但没下发）、sync_wait（等同步）、dispatch_gap（下发完成但设备没启动）、 comm_align（通信依… |
| [`kptools-ascend-profiling-compare-fusion`](ascend-trace-compare/kptools-ascend-profiling-compare-fusion/SKILL.md) | 昇腾 Profiling 前后对比与专项 Diff | `kpbot-prof-ascend-compare` | 专项对比：验证算子融合效果——融合前后算子数量变化、kernel 序列「N 个旧 kernel → 1 个新 kernel」 的合并证据（三级证据等级）、kernel 时长与收益归因 |
| [`kptools-ascend-profiling-compare-h2d-d2h`](ascend-trace-compare/kptools-ascend-profiling-compare-h2d-d2h/SKILL.md) | 昇腾 Profiling 前后对比与专项 Diff | `kpbot-prof-ascend-compare` | 专项对比：两份 Ascend/torch_npu profiling 的主机-设备数据搬运（H2D/D2H/D2D）—— 拷贝次数、字节数、带宽、方向分布、与计算的重叠率、同步（阻塞型）拷贝占比 |
| [`kptools-ascend-profiling-compare-hub`](ascend-trace-compare/kptools-ascend-profiling-compare-hub/SKILL.md) | 昇腾 Profiling 前后对比与专项 Diff | `kpbot-prof-ascend-compare` | NPU profiling 对比体系的统一入口（`kptools-ascend-profiling-*` 工具家族内）：接收 1~2 份 Ascend/torch_npu profiling，自动调度算子、拷贝、流结构、气泡、融合、调用栈、… |
| [`kptools-ascend-profiling-compare-opstats`](ascend-trace-compare/kptools-ascend-profiling-compare-opstats/SKILL.md) | 昇腾 Profiling 前后对比与专项 Diff | `kpbot-prof-ascend-compare` | 专项对比：两份 Ascend/torch_npu profiling 的算子维度差异——算子种类数、每步调用次数、 shape 漂移、单算子时延分位数（p50/p95/p99）、新增/消失算子清单 |
| [`kptools-ascend-profiling-compare-stack`](ascend-trace-compare/kptools-ascend-profiling-compare-stack/SKILL.md) | 昇腾 Profiling 前后对比与专项 Diff | `kpbot-prof-ascend-compare` | 只做两份有栈 NPU trace 的 Python 调用栈 diff：函数新增/消失、self 时间变化的双向 Top N、 关键调用路径变化，并显式给出名称归一化与机械层折叠口径 |
| [`kptools-ascend-profiling-compare-steps`](ascend-trace-compare/kptools-ascend-profiling-compare-steps/SKILL.md) | 昇腾 Profiling 前后对比与专项 Diff | `kpbot-prof-ascend-compare` | 单份采集内的 step / step 组对比：在同一份 Ascend/torch_npu profiling 里比较两组 step （或任意两步），用 MAD 噪声判定（逐对 Δ 中位数 + 相对下限 + 方向检查 |
| [`kptools-ascend-profiling-dispatch-bottleneck`](ascend-bottlenecks/kptools-ascend-profiling-dispatch-bottleneck/SKILL.md) | 昇腾 Profiling 专项瓶颈窗口定位 | `kpbot-prof-ascend-bottleneck` | T5-10：下发瓶颈窗口定位 |
| [`kptools-ascend-profiling-free-breakdown`](ascend-free-window/kptools-ascend-profiling-free-breakdown/SKILL.md) | 昇腾 Profiling 设备空闲（Free）窗口归因 | `kpbot-prof-ascend-free` | 把单份 Ascend/torch_npu profiling 四分类里的 Free（设备空闲）拆成可行动子类： host_busy（host 计算/框架占用）、sync_wait（host 阻塞等设备）、dispatch_gap （已下发未… |
| [`kptools-ascend-profiling-free-classify`](ascend-free-window/kptools-ascend-profiling-free-classify/SKILL.md) | 昇腾 Profiling 设备空闲（Free）窗口归因 | `kpbot-prof-ascend-free` | T5-4：把单份 Ascend/torch_npu profiling 的 Free 窗口归类为「下发 / 通信 / H2D / AICPU / else」 五类，输出每类占比、时长分布、Top-N、Pareto 与 else 子原因 |
| [`kptools-ascend-profiling-free-function-behavior`](ascend-free-window/kptools-ascend-profiling-free-function-behavior/SKILL.md) | 昇腾 Profiling 设备空闲（Free）窗口归因 | `kpbot-prof-ascend-free` | T5-5：分析 Free 窗口内 host 函数在做什么（attention / MoE / MLP / norm / kv-cache / sync / lock / 前端开销…），并把窗口/算子关联到 layer、模块、op 类型和 s… |
| [`kptools-ascend-profiling-free-host-stack`](ascend-free-window/kptools-ascend-profiling-free-host-stack/SKILL.md) | 昇腾 Profiling 设备空闲（Free）窗口归因 | `kpbot-prof-ascend-free` | T5-3：取与 Free 窗口重叠的 host 调用栈，按线程 / 函数 self / 调用路径 / 类别聚合， 输出每窗口 top 栈、线程分布、syscall/锁/GIL/分配/HCCL/同步/前端等类别与覆盖度 |
| [`kptools-ascend-profiling-free-next-op`](ascend-free-window/kptools-ascend-profiling-free-next-op/SKILL.md) | 昇腾 Profiling 设备空闲（Free）窗口归因 | `kpbot-prof-ascend-free` | T5-2：给定 Free 窗口，找窗口结束之后第一个 Computing 算子，输出算子名、op type、耗时、 stream、step，以及“Free 结束 → 该算子开始”的 gap |
| [`kptools-ascend-profiling-free-prev-op`](ascend-free-window/kptools-ascend-profiling-free-prev-op/SKILL.md) | 昇腾 Profiling 设备空闲（Free）窗口归因 | `kpbot-prof-ascend-free` | T5-1：给定 Free 窗口，找窗口起点前最近完成的 Computing 算子（AI_CORE / AI_VECTOR_CORE / MIX_AIC / MIX_AIV / AI_CPU / DSA_SQE），输出算子名、op type、… |
| [`kptools-ascend-profiling-free-window-stats`](ascend-free-window/kptools-ascend-profiling-free-window-stats/SKILL.md) | 昇腾 Profiling 设备空闲（Free）窗口归因 | `kpbot-prof-ascend-free` | T5-12：Free 窗口集合统计画像——时长分布/分位数（p50/p95/p99）、log 直方图、ACF 周期、 时长聚类、Top-N、Pareto/Gini，并按 free-classify 的五分类（下发/通信/H2D/AICPU/… |
| [`kptools-ascend-profiling-free-windows`](ascend-free-window/kptools-ascend-profiling-free-windows/SKILL.md) | 昇腾 Profiling 设备空闲（Free）窗口归因 | `kpbot-prof-ascend-free` | T5-0：单份 Ascend/torch_npu profiling 的 Free 窗口统一推导，按冻结口径输出带 step/时间戳/来源/证据的窗口列表（JSON），供人工查看或 T5-1~T5-16 画像分析作为可选输入 |
| [`kptools-ascend-profiling-h2d-bottleneck`](ascend-bottlenecks/kptools-ascend-profiling-h2d-bottleneck/SKILL.md) | 昇腾 Profiling 专项瓶颈窗口定位 | `kpbot-prof-ascend-bottleneck` | T5-9：在 Free 窗口与全局定位 Ascend/torch_npu profiling 的 H2D/D2H 拷贝瓶颈—— 方向、bytes/带宽、同步占比、与计算/Free 重叠、queue wait、copy engine 争用 |
| [`kptools-ascend-profiling-host-dispatch`](ascend-trace-core/kptools-ascend-profiling-host-dispatch/SKILL.md) | 昇腾 Profiling 采集与基础 Trace 分析 | `kpbot-prof-ascend-core` | 统计单份 Ascend/torch_npu profiling 的 Host 下发耗时：per-op enqueue 时延分布 （p50/p95/p99）、enqueue→dequeue 队列等待、下发→设备启动延迟、每 step 下发总量… |
| [`kptools-ascend-profiling-prefill-decode`](ascend-trace-core/kptools-ascend-profiling-prefill-decode/SKILL.md) | 昇腾 Profiling 采集与基础 Trace 分析 | `kpbot-prof-ascend-core` | 在没有阶段提示词的 vLLM Ascend trace 上，给每个 step 打 prefill / decode / mixed / unknown 标签：用 attention/GEMM/通信/采样/量化类 kernel 签名、平均 k… |
| [`kptools-ascend-profiling-step-split`](ascend-trace-core/kptools-ascend-profiling-step-split/SKILL.md) | 昇腾 Profiling 采集与基础 Trace 分析 | `kpbot-prof-ascend-core` | 对没有可用 step 标识的 Ascend/torch_npu trace 做深度 step 切分：多信号投票 （设备 sync、设备忙闲周期、host 下发批次、idle gap 分层），输出每个边界的时间、 置信度与依据 |
| [`kptools-ascend-profiling-stream`](ascend-trace-core/kptools-ascend-profiling-stream/SKILL.md) | 昇腾 Profiling 采集与基础 Trace 分析 | `kpbot-prof-ascend-core` | NPU stream 维度画像：每条 stream 的忙碌占比、流间并发度时间线与逐 step 并发度、 Event Record→Wait 跨流依赖配对 |
| [`kptools-ascend-profiling-timeline-align`](ascend-trace-core/kptools-ascend-profiling-timeline-align/SKILL.md) | 昇腾 Profiling 采集与基础 Trace 分析 | `kpbot-prof-ascend-core` | T5-7：估计 Ascend/torch_npu profiling 的 host/device 时钟 offset、drift 与残差， 输出逐 rank 对齐结果和对齐前后的 Free 覆盖变化，供其他 T5 skill 复用统一时间轴 |
| [`kptools-ascend-smi`](ascend-trace-core/kptools-ascend-smi/SKILL.md) | 昇腾 Profiling 采集与基础 Trace 分析 | `kpbot-prof-ascend-core` | 使用 npu-smi 采集昇腾 NPU 设备状态：健康状态、功耗、温度、HBM/AICore 利用率、内存带宽、轮询监测、芯片映射、拓扑结构和 HCCS 链路信息 |
| [`kptools-htop-all-cpu-meters`](host-observability/kptools-htop-all-cpu-meters/SKILL.md) | 宿主机线程热点、指令构成与集群遥测采集 | `app-tuner` | 当需要用 htop 查看所有逻辑 CPU 的实时使用率，并要把用户 htoprc 的左右 CPU 仪表改为 LeftCPUs4/RightCPUs4 时使用 |
| [`kptools-kvc-engine-log-collect`](host-observability/kptools-kvc-engine-log-collect/SKILL.md) | 宿主机线程热点、指令构成与集群遥测采集 | `kpbot-prof-host-observability` | KVC 测试的引擎与存储层日志定向收集与打包（SSH 远程驱动：本机起命令，收远端 P/D 宿主机，tar.gz 回传本地） |
| [`kptools-kvc-roce-counter-poll`](host-observability/kptools-kvc-roce-counter-poll/SKILL.md) | 宿主机线程热点、指令构成与集群遥测采集 | `kpbot-prof-host-observability` | 在 P/D 机器上按芯片轮询 RoCE 驱动级计数器（tx/rx octets、packets、PFC、错包），产出差分就绪的 chip CSV |
| [`kptools-numa-lmbench-bandwidth`](host-observability/kptools-numa-lmbench-bandwidth/SKILL.md) | 宿主机线程热点、指令构成与集群遥测采集 | `app-tuner` | 当怀疑服务器内存或 NUMA 本地访问异常，需要对指定 NUMA 节点执行有界 lmbench bw_mem rd/wr 带宽压测时使用 |
| [`kptools-vllm-kernel-analysis`](host-observability/kptools-vllm-kernel-analysis/SKILL.md) | 宿主机线程热点、指令构成与集群遥测采集 | `kpbot-prof-host-observability` | 分析 vLLM 场景下指定线程的内核态占比为什么高：从带调用栈的 perf.data 中按 TID 过滤目标线程（acl_thread、VLLM::EngineCor、DPCoordinator、Worker、release_thread、… |
| [`kptools-vllm-step-insn-mix`](host-observability/kptools-vllm-step-insn-mix/SKILL.md) | 宿主机线程热点、指令构成与集群遥测采集 | `kpbot-prof-host-observability` | 采集 vLLM / vLLM-Ascend 单个 engine step 的宿主机（host CPU）指令类型构成（五类 dp-gpr / ld-st / br / asimd / scalar-fp），基于 DynamoRIO app 模… |
| [`kptools-vllm-thread-hotspots`](host-observability/kptools-vllm-thread-hotspots/SKILL.md) | 宿主机线程热点、指令构成与集群遥测采集 | `kpbot-prof-host-observability` | 从带调用栈的 perf.data 中提取 vLLM 关键线程的热点，输出两份扁平 txt 报告： 热点函数（--sort symbol）和热点库（--sort dso），均使用 -g none --no-children， 并按目标线程过滤… |
| [`vllm-ascend-profiling`](ascend-trace-core/vllm-ascend-profiling/SKILL.md) | 昇腾 Profiling 采集与基础 Trace 分析 | `app-tuner` | 用于自动化 vllm-ascend / vLLM Ascend NPU 的 profiling 数据采集与报告生成 |
<!-- END GENERATED:members -->

## Review

- 域级 owners: 见 [`domain.yaml`](domain.yaml) 顶层 `owners`（跨子领域变更、拆合子领域）
- 子领域 owners: 见 [`domain.yaml`](domain.yaml) 各子领域的 `owners`（评审范围 `skills/domains/profiling-observability/<子领域>/**`）
