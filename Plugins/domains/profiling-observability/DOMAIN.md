# Profiling 采集与分析域

profiling 采集与分析、eBPF、环境信息收集、topdown（领域范围见 [仓库结构与技能规范 §4](../../../docs/repo-structure.md)）。本域目录由 `app-tuner` 与 `code-optimizer` 两个包中 `domain: profiling-observability` 的技能迁入而成；其中 `vllm-ascend-profiling` 等是 `kpbot-app-tuner` 的内部子技能，安装后与其他技能平铺同级，主流程按 ID 路由。技能一律按名引用。

## 成员

| Skill | 职责 | 所属包 | 取自技能 frontmatter 的 description 首句 |
|---|---|---|---|
| [`agent-memory-topdown-analysis`](agent-memory-topdown-analysis/SKILL.md) | code-optimizer | 对记忆框架客户端做 top-down 微架构分析（L1/L2/L3），判断瓶颈在 Retiring / Core / Memory / Frontend 哪一侧，并据此决定继续做算法优化还是转向载荷与解码 |
| [`kptools-ascend-profiling`](kptools-ascend-profiling/SKILL.md) | app-tuner | 采集 NPU 算子级与服务框架级性能数据：算子执行时间、kernel 数据、HCCL 通信 分析、CPU-NPU 异构 trace、训练迭代分解、请求生命周期/KVCache/Batch 调度 |
| [`kptools-ascend-profiling-aicpu-bottleneck`](kptools-ascend-profiling-aicpu-bottleneck/SKILL.md) | app-tuner | T5-11：在 Free 窗口与 step 内定位 Ascend/torch_npu profiling 的 AICPU 瓶颈—— AICPU 任务数量/执行/排队、为什么走 AICPU（communication/dynamic shape/small shape/ unsupported）、与 AI Core 的对照，以及 AICPU 落在 Free 窗口内的部分 |
| [`kptools-ascend-profiling-analysis`](kptools-ascend-profiling-analysis/SKILL.md) | app-tuner | 分析 torch_npu/Ascend profiler 的有栈 trace（trace_view.json 含 python_function，LLM/vLLM 推理场景） |
| [`kptools-ascend-profiling-analysis-nostack`](kptools-ascend-profiling-analysis-nostack/SKILL.md) | app-tuner | 分析 torch_npu/Ascend profiler 的无栈 trace（trace_view.json 中无 python_function） |
| [`kptools-ascend-profiling-blank-free`](kptools-ascend-profiling-blank-free/SKILL.md) | app-tuner | T5-6：判定 Ascend/torch_npu profiling 的空白 Free 窗口——窗口内既无 kernel 也无 host 事件/栈—— 属于真空闲、采样缺口、时钟偏移还是侧车缺失，输出 blank_type、证据与置信度 |
| [`kptools-ascend-profiling-comm-bottleneck`](kptools-ascend-profiling-comm-bottleneck/SKILL.md) | app-tuner | T5-8：通信瓶颈窗口定位 |
| [`kptools-ascend-profiling-compare`](kptools-ascend-profiling-compare/SKILL.md) | app-tuner | 对比两份 Ascend/torch_npu profiling（优化前后、配置/版本差异、或同负载两次采集）， 输出步耗时、四分类、算子/通信/Host API 的变化与瓶颈迁移，并区分“实质变化”和“数据波动” |
| [`kptools-ascend-profiling-compare-bubble`](kptools-ascend-profiling-compare-bubble/SKILL.md) | app-tuner | 设备气泡窗口专项：在 Ascend/torch_npu profiling 的设备时间轴上定位「应执行而空闲」的窗口， 给出位置（绝对起止时间戳）、时长与三类归因（不可归因空窗 / 通信等待 / 同步），并支持两份采集前后对比 |
| [`kptools-ascend-profiling-compare-dequeue`](kptools-ascend-profiling-compare-dequeue/SKILL.md) | app-tuner | 专项对比：两份 Ascend/torch_npu profiling 的 host dequeue（排队等待）时延—— 下发完成到设备 kernel 启动的等待分布（p50/p95）、每步等待总量、等待在运行时间中的占比 |
| [`kptools-ascend-profiling-compare-enqueue`](kptools-ascend-profiling-compare-enqueue/SKILL.md) | app-tuner | 专项对比：两份 Ascend/torch_npu profiling 的 host 下发（enqueue）时延—— 每算子下发耗时分布（p50/p95）、下发→设备启动延迟、每步下发总量、下发与设备执行的重叠比 |
| [`kptools-ascend-profiling-compare-free`](kptools-ascend-profiling-compare-free/SKILL.md) | app-tuner | 专项分析/对比：把 profiling 里的设备空闲（Free）拆成可行动的子类—— host_busy（host 忙但没下发）、sync_wait（等同步）、dispatch_gap（下发完成但设备没启动）、 comm_align（通信依赖对齐）、memcpy_gap（拷贝衔接空隙）、unknown |
| [`kptools-ascend-profiling-compare-fusion`](kptools-ascend-profiling-compare-fusion/SKILL.md) | app-tuner | 专项对比：验证算子融合效果——融合前后算子数量变化、kernel 序列「N 个旧 kernel → 1 个新 kernel」 的合并证据（三级证据等级）、kernel 时长与收益归因 |
| [`kptools-ascend-profiling-compare-h2d-d2h`](kptools-ascend-profiling-compare-h2d-d2h/SKILL.md) | app-tuner | 专项对比：两份 Ascend/torch_npu profiling 的主机-设备数据搬运（H2D/D2H/D2D）—— 拷贝次数、字节数、带宽、方向分布、与计算的重叠率、同步（阻塞型）拷贝占比 |
| [`kptools-ascend-profiling-compare-hub`](kptools-ascend-profiling-compare-hub/SKILL.md) | app-tuner | NPU profiling 对比体系的统一入口（`kptools-ascend-profiling-*` 工具家族内）：接收 1~2 份 Ascend/torch_npu profiling，自动调度算子、拷贝、流结构、气泡、融合、调用栈、step 组等专项分析， 聚合成一份总报告 |
| [`kptools-ascend-profiling-compare-opstats`](kptools-ascend-profiling-compare-opstats/SKILL.md) | app-tuner | 专项对比：两份 Ascend/torch_npu profiling 的算子维度差异——算子种类数、每步调用次数、 shape 漂移、单算子时延分位数（p50/p95/p99）、新增/消失算子清单 |
| [`kptools-ascend-profiling-compare-stack`](kptools-ascend-profiling-compare-stack/SKILL.md) | app-tuner | 只做两份有栈 NPU trace 的 Python 调用栈 diff：函数新增/消失、self 时间变化的双向 Top N、 关键调用路径变化，并显式给出名称归一化与机械层折叠口径 |
| [`kptools-ascend-profiling-compare-steps`](kptools-ascend-profiling-compare-steps/SKILL.md) | app-tuner | 单份采集内的 step / step 组对比：在同一份 Ascend/torch_npu profiling 里比较两组 step （或任意两步），用 MAD 噪声判定（逐对 Δ 中位数 + 相对下限 + 方向检查 |
| [`kptools-ascend-profiling-dispatch-bottleneck`](kptools-ascend-profiling-dispatch-bottleneck/SKILL.md) | app-tuner | T5-10：下发瓶颈窗口定位 |
| [`kptools-ascend-profiling-free-breakdown`](kptools-ascend-profiling-free-breakdown/SKILL.md) | app-tuner | 把单份 Ascend/torch_npu profiling 四分类里的 Free（设备空闲）拆成可行动子类： host_busy（host 计算/框架占用）、sync_wait（host 阻塞等设备）、dispatch_gap （已下发未启动）、comm_align（通信对齐等待）、memcpy_gap（拷贝衔接空隙）、unknown |
| [`kptools-ascend-profiling-free-classify`](kptools-ascend-profiling-free-classify/SKILL.md) | app-tuner | T5-4：把单份 Ascend/torch_npu profiling 的 Free 窗口归类为「下发 / 通信 / H2D / AICPU / else」 五类，输出每类占比、时长分布、Top-N、Pareto 与 else 子原因 |
| [`kptools-ascend-profiling-free-function-behavior`](kptools-ascend-profiling-free-function-behavior/SKILL.md) | app-tuner | T5-5：分析 Free 窗口内 host 函数在做什么（attention / MoE / MLP / norm / kv-cache / sync / lock / 前端开销…），并把窗口/算子关联到 layer、模块、op 类型和 shape |
| [`kptools-ascend-profiling-free-host-stack`](kptools-ascend-profiling-free-host-stack/SKILL.md) | app-tuner | T5-3：取与 Free 窗口重叠的 host 调用栈，按线程 / 函数 self / 调用路径 / 类别聚合， 输出每窗口 top 栈、线程分布、syscall/锁/GIL/分配/HCCL/同步/前端等类别与覆盖度 |
| [`kptools-ascend-profiling-free-next-op`](kptools-ascend-profiling-free-next-op/SKILL.md) | app-tuner | T5-2：给定 Free 窗口，找窗口结束之后第一个 Computing 算子，输出算子名、op type、耗时、 stream、step，以及“Free 结束 → 该算子开始”的 gap |
| [`kptools-ascend-profiling-free-prev-op`](kptools-ascend-profiling-free-prev-op/SKILL.md) | app-tuner | T5-1：给定 Free 窗口，找窗口起点前最近完成的 Computing 算子（AI_CORE / AI_VECTOR_CORE / MIX_AIC / MIX_AIV / AI_CPU / DSA_SQE），输出算子名、op type、shape、耗时、stream、step、 correlation，以及“算子结束→Free 起点”的 gap |
| [`kptools-ascend-profiling-free-window-stats`](kptools-ascend-profiling-free-window-stats/SKILL.md) | app-tuner | T5-12：Free 窗口集合统计画像——时长分布/分位数（p50/p95/p99）、log 直方图、ACF 周期、 时长聚类、Top-N、Pareto/Gini，并按 free-classify 的五分类（下发/通信/H2D/AICPU/else）分组 |
| [`kptools-ascend-profiling-free-windows`](kptools-ascend-profiling-free-windows/SKILL.md) | app-tuner | T5-0：单份 Ascend/torch_npu profiling 的 Free 窗口统一推导，按冻结口径输出带 step/时间戳/来源/证据的窗口列表（JSON），供人工查看或 T5-1~T5-16 画像分析作为可选输入 |
| [`kptools-ascend-profiling-h2d-bottleneck`](kptools-ascend-profiling-h2d-bottleneck/SKILL.md) | app-tuner | T5-9：在 Free 窗口与全局定位 Ascend/torch_npu profiling 的 H2D/D2H 拷贝瓶颈—— 方向、bytes/带宽、同步占比、与计算/Free 重叠、queue wait、copy engine 争用 |
| [`kptools-ascend-profiling-host-dispatch`](kptools-ascend-profiling-host-dispatch/SKILL.md) | app-tuner | 统计单份 Ascend/torch_npu profiling 的 Host 下发耗时：per-op enqueue 时延分布 （p50/p95/p99）、enqueue→dequeue 队列等待、下发→设备启动延迟、每 step 下发总量、 下发与设备执行的重叠比、下发耗时/阻塞 Top 算子，并给出配对率与口径说明 |
| [`kptools-ascend-profiling-prefill-decode`](kptools-ascend-profiling-prefill-decode/SKILL.md) | app-tuner | 在没有阶段提示词的 vLLM Ascend trace 上，给每个 step 打 prefill / decode / mixed / unknown 标签：用 attention/GEMM/通信/采样/量化类 kernel 签名、平均 kernel 时长、小 kernel 占比、单步 kernel 数、enqueue 密度多信号打分，输出阶段时间线、步数与时长占比、各阶段 四分类构成、每步置信度 |
| [`kptools-ascend-profiling-step-split`](kptools-ascend-profiling-step-split/SKILL.md) | app-tuner | 对没有可用 step 标识的 Ascend/torch_npu trace 做深度 step 切分：多信号投票 （设备 sync、设备忙闲周期、host 下发批次、idle gap 分层），输出每个边界的时间、 置信度与依据 |
| [`kptools-ascend-profiling-stream`](kptools-ascend-profiling-stream/SKILL.md) | app-tuner | NPU stream 维度画像：每条 stream 的忙碌占比、流间并发度时间线与逐 step 并发度、 Event Record→Wait 跨流依赖配对 |
| [`kptools-ascend-profiling-timeline-align`](kptools-ascend-profiling-timeline-align/SKILL.md) | app-tuner | T5-7：估计 Ascend/torch_npu profiling 的 host/device 时钟 offset、drift 与残差， 输出逐 rank 对齐结果和对齐前后的 Free 覆盖变化，供其他 T5 skill 复用统一时间轴 |
| [`kptools-ascend-smi`](kptools-ascend-smi/SKILL.md) | app-tuner | 使用 npu-smi 采集昇腾 NPU 设备状态：健康状态、功耗、温度、HBM/AICore 利用率、内存带宽、轮询监测、芯片映射、拓扑结构和 HCCS 链路信息 |
| [`kptools-dplb-profiler`](kptools-dplb-profiler/SKILL.md) | app-tuner | 采集 vLLM DP 节点负载指标，产出统一的 dp_load_metrics CSV（v2 口径 30 数据列） |
| [`kptools-htop-all-cpu-meters`](kptools-htop-all-cpu-meters/SKILL.md) | app-tuner | 当需要用 htop 查看所有逻辑 CPU 的实时使用率，并要把用户 htoprc 的左右 CPU 仪表改为 LeftCPUs4/RightCPUs4 时使用（内部子技能，父技能 `kpbot-app-tuner`） |
| [`kptools-kvc-engine-log-collect`](kptools-kvc-engine-log-collect/SKILL.md) | app-tuner | KVC 测试的引擎与存储层日志定向收集与打包（SSH 远程驱动：本机起命令，收远端 P/D 宿主机，tar.gz 回传本地） |
| [`kptools-kvc-roce-counter-poll`](kptools-kvc-roce-counter-poll/SKILL.md) | app-tuner | 在 P/D 机器上按芯片轮询 RoCE 驱动级计数器（tx/rx octets、packets、PFC、错包），产出差分就绪的 chip CSV |
| [`kptools-numa-lmbench-bandwidth`](kptools-numa-lmbench-bandwidth/SKILL.md) | app-tuner | 当怀疑服务器内存或 NUMA 本地访问异常，需要对指定 NUMA 节点执行有界 lmbench bw_mem rd/wr 带宽压测时使用（内部子技能，父技能 `kpbot-app-tuner`） |
| [`kptools-vllm-kernel-analysis`](kptools-vllm-kernel-analysis/SKILL.md) | app-tuner | 分析 vLLM 场景下指定线程的内核态占比为什么高：从带调用栈的 perf.data 中按 TID 过滤目标线程（acl_thread、VLLM::EngineCor、DPCoordinator、Worker、release_thread、 RT_RECYCLE 等），解析内核叶子函数与调用链，归因到来源（mmap/内存池、syscall、 eventfd、调度、fd、锁、驱动等），并给出功能说明、高占比原因与下一步 |
| [`kptools-vllm-step-insn-mix`](kptools-vllm-step-insn-mix/SKILL.md) | app-tuner | 采集 vLLM / vLLM-Ascend 单个 engine step 的宿主机（host CPU）指令类型构成（五类 dp-gpr / ld-st / br / asimd / scalar-fp），基于 DynamoRIO app 模式（dr_app_setup 休眠装载 → 第 N 步 dr_app_start 协作接管 → orr marker 开窗逐 bb 计数 → 下一入口写盘并 dr_app_stop_and_cleanup 脱离） |
| [`kptools-vllm-thread-hotspots`](kptools-vllm-thread-hotspots/SKILL.md) | app-tuner | 从带调用栈的 perf.data 中提取 vLLM 关键线程的热点，输出两份扁平 txt 报告： 热点函数（--sort symbol）和热点库（--sort dso），均使用 -g none --no-children， 并按目标线程过滤、重新计算占比 |
| [`kptools-vllm-ttft-collect`](kptools-vllm-ttft-collect/SKILL.md) | app-tuner | 为已经运行的 vLLM P/D 服务采集一次可关联的 TTFT 请求证据并生成 JSON 交接 |
| [`vllm-ascend-profiling`](vllm-ascend-profiling/SKILL.md) | app-tuner | 用于自动化 vllm-ascend / vLLM Ascend NPU 的 profiling 数据采集与报告生成（内部子技能，父技能 `kpbot-app-tuner`） |

## 目录约定

- 技能直接平铺为 `Plugins/domains/profiling-observability/<skill>/SKILL.md`；本目录恒带 `DOMAIN.md`（安装器据此识别为分组）。目录内不放置共享的 `references/` 或 `scripts/`。
- 用例镜像的构建上下文取 `Plugins/`，路径以 `domains/profiling-observability/<skill>/` 为前缀。
- 新增成员只在本文件登记；`skill.yaml` 以 `domain: profiling-observability` 声明位置、以 `package` 声明所属发布包。

## Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/profiling-observability/**`
