# 跨领域通用工具（`Plugins/tools/`）

不绑定具体领域对象的跨领域通用工具：硬件与主机采样、eBPF 内核追踪、语言运行时剖析、系统画像与 Topdown 诊断、代码仓多维架构视图、性能优化实验纪律、A/B 对照基准与产物取证、ARM64 微架构与指令级分析，以及通用代码优化模式（见 [仓库结构与技能规范 §1.2、§4](../../docs/repo-structure.md)）。

本目录保持**物理平铺**（不建子目录，每个技能一个目录），成员通过各自 `skill.yaml` 的 `package` 归入 `Plugins/packages/kpbot-tools-*/` 下的轻量共享插件，统一登记在 [`tools.yaml`](tools.yaml) 中。这样各领域插件（如 `kpbot-db-redis` 及后续拆分的重领域）只需依赖实际用到的那一个小工具插件，不会回拉 `app-tuner` 或 `code-optimizer` 大包。

## 工具插件

<!-- BEGIN GENERATED:plugins (tools/build_domain_docs.py) -->
| 插件 | 名称 | 技能数 | 依赖插件 | 范围 |
|---|---|---|---|---|
| `kpbot-tools-profiling` | 核心硬件与主机采样 | 4 | — | ARM SPE 采样与分级、perf c2c cacheline 争用采样、进程/绑核与网络队列/IRQ/NUMA 只读采集 |
| `kpbot-tools-async` | 异步派发与批处理实现 | 2 | — | RPC 请求批处理与批大小调参、回调线程到事件循环的跨线程完成队列交接（eventfd 契约、MPSC 取舍） |
| `kpbot-tools-ebpf` | eBPF 内核追踪套件 | 9 | — | 基于 bcc/eBPF 的块 IO 延迟、短命进程风暴、内核函数耗时、内存泄漏、off-CPU 睡眠栈、文件打开风暴、调度队列延迟、系统调用频次与 TCP 建连/重传采集 |
| `kpbot-tools-runtime-profilers` | 语言运行时剖析器 | 4 | — | Java（Arthas 在线诊断、perf + JVMTI JIT 符号化采样）、Node.js（V8 CPU 火焰图）与 Python（py-spy 火焰图与 GIL 分析）运行时性能采集 |
| `kpbot-tools-sysperf` | 系统画像与 Topdown 诊断 | 12 | — | 服务器静态环境、BIOS/OS 配置、nmon 系统资源、鲲鹏 DevKit Topdown 微架构采集与质量诊断、运行期线程绑核采样分析、一键特征采集与画像报告及 USE 排查法 |
| `kpbot-tools-repo-view` | 代码仓多维架构视图 | 10 | — | 代码仓架构图、类型/类图、数据流视图、进程/线程并发视图、调用时序图与模块结构树的源码考古、IR 渲染与证据核验 |
| `kpbot-tools-opt-discipline` | 性能优化实验纪律 | 14 | `kpbot-tools-ab-bench` | 优化实验全流程方法论：陌生环境接手与基线锁定、阶段门控采集基建、分层瓶颈下钻、候选可证伪排序、实验前 spec/plan、最小变量面实现、指令级归因、防假提速、干净归因、量化决策、接受门禁、六列溯源复验与热点迁移认知 |
| `kpbot-tools-ab-bench` | A/B 对照基准与产物取证 | 14 | — | 单变量交替 A/B 测量协议、分配器对照、同进程短内核配对基准、逐项叠加验证、微服务 A/B 验证、性能数据可视化、火焰图解析与三方库优化、变体构建安全、二进制编译参数与链接布局取证、LLM 调用录制回放缓存与优化报告撰写 |
| `kpbot-tools-microarch` | ARM64 微架构与指令级分析 | 8 | `kpbot-tools-profiling` | LLVM MCA 流水线仿真与时序可视化、AArch64 寄存器压力与 spill 分析、ARM SPE 离线事件聚合、CPU 型号白名单缺口排查、跨架构移植退化审计、跨代 CPU 机制敏感度对比与代码生成硬件能力守卫 |
| `kpbot-tools-opt-patterns` | 通用优化模式与工程工具 | 7 | — | 分配路径开销优化、热点路径机制性开销消除、系统热点库版本差距核对、同步 RPC 改原生异步派发、同机 loopback TCP 迁 UDS、跨版本语义补丁移植与部署 Shell 脚本只读质检 |

整套跨领域工具一键安装用 bundle 插件 `kpbot-tools`（依赖上表全部工具插件，本身不含技能）。
<!-- END GENERATED:plugins -->

## 安装

- 单个工具插件：Claude Code 用 `/plugin install <插件>@kpbot-marketplace`；`install.sh` 用 `bash install.sh project <claude|opencode|codex> --plugins <插件>[,<插件>...]`（依赖插件会自动安装）。
- 全部跨领域工具：安装 bundle 插件 `kpbot-tools`。
- 不带 `--plugins` 时，安装器仍默认安装全部插件，与拆分前完全一致。

## 目录与准入约定

- **不绑定领域对象**：与具体引擎或硬件生态强绑定的工具（如 `kptools-ascend-profiling-*`、`mysql-*`）归入对应领域目录，不进 `Plugins/tools/`。
- **平铺存放**：本目录只放 `tools.yaml`、`README.md` 与 `<skill-id>/` 技能目录，不建子目录（由 `tools/validate_catalog.py` R14 阻断）。
- **插件归属与豁免**：新增工具技能按职责归入 `tools.yaml` 中已登记的 `kpbot-tools-*` 插件（确需新建工具插件时同步新增 `Plugins/packages/<插件>/.claude-plugin/plugin.json` 并在 `tools.yaml` 登记）；仅编排器内部子技能、与编排器强耦合的配套技能及 `common` 包技能可在 `tools.yaml` 的 `exempt` 中显式登记。
- **跨插件引用显式化**：归属 `kpbot-tools-*` 的技能在运行时文档中按名提到的其他插件技能，必须在 `skill.yaml` 的 `requires`（硬依赖，消费对方产物或委派必要步骤）或 `suggests`（软依赖，路由指路或出处说明）中声明（R12）。

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 分组 | 发布插件 | description 首句 |
|---|---|---|---|
| [`allocation-path-optimization`](allocation-path-optimization/SKILL.md) | 通用优化模式与工程工具 | `kpbot-tools-opt-patterns` | 优化热点路径上的分配与释放成本——最小分配上限与尺寸类通胀、仅元数据对象的过大申请、短生命周期对象的分配抖动、以及由分配器与内核回收（brk/systrim/页回收）主导的开销 |
| [`allocator-ab-trial`](allocator-ab-trial/SKILL.md) | A/B 对照基准与产物取证 | `kpbot-tools-ab-bench` | 工作场景：glibc / jemalloc / tcmalloc 三方分配器交替对照——换分配器 的性能效果验证 |
| [`alternating-ab-protocol`](alternating-ab-protocol/SKILL.md) | A/B 对照基准与产物取证 | `kpbot-tools-ab-bench` | 工作场景：单变量 A/B 交替基准测量协议——任何优化（补丁/配置/换库）的效果验证 |
| [`analyze-architecture`](analyze-architecture/SKILL.md) | 豁免（code-optimizer） | `code-optimizer` | 代码仓库架构分析——产出 ARCHITECTURE.md 持久化文件，记录项目结构、数据结构、头文件依赖、现有优化位置、架构特征等客观事实 |
| [`arm-spe-analysis`](arm-spe-analysis/SKILL.md) | 核心硬件与主机采样 | `kpbot-tools-profiling` | Use when needing ARM SPE (Statistical Profiling Extension) sampling on aarch64 — arm_spe keyword mentioned, traditional… |
| [`benchmark-visualization`](benchmark-visualization/SKILL.md) | A/B 对照基准与产物取证 | `kpbot-tools-ab-bench` | 将已有 CSV/TSV/JSON 性能数据绘制为可配置的散点、折线、柱状、箱线、分布和热力图 |
| [`binary-compile-forensics`](binary-compile-forensics/SKILL.md) | A/B 对照基准与产物取证 | `kpbot-tools-ab-bench` | 工作场景：对二进制/静态库/动态库做编译参数取证——不信任构建系统配置链，从产物本身 反推"现场实际编译参数" |
| [`blocking-to-async-dispatch`](blocking-to-async-dispatch/SKILL.md) | 通用优化模式与工程工具 | `kpbot-tools-opt-patterns` | 工作场景：把"事件循环线程同步等待后端 RPC"（brpc `Channel::CallMethod` 后停在 `bthread_id_join`） 改造为生命周期安全的原生异步派发，且不改协议与同连接顺序语义 |
| [`codegen-hw-capability-guard`](codegen-hw-capability-guard/SKILL.md) | ARM64 微架构与指令级分析 | `kpbot-tools-microarch` | 工作场景：生成器把向量长度、线程规模、指令扩展等硬件参数烘进产物时，需要从 写死常量改为运行期探测，或需要在硬件不支持时于生成阶段明确拒绝 |
| [`cpu-model-whitelist-gap`](cpu-model-whitelist-gap/SKILL.md) | ARM64 微架构与指令级分析 | `kpbot-tools-microarch` | 当某个库或接口在目标 CPU 上疑似没有走已编入的最优实现时使用 |
| [`cross-arch-regression-audit`](cross-arch-regression-audit/SKILL.md) | ARM64 微架构与指令级分析 | `kpbot-tools-microarch` | 工作场景：跨架构软件（x86_64 ↔ aarch64）的移植性能退化审计——盘点架构分支与架构默认值差异， 考古每个差异的引入理由，量化热点路径成本，输出"无理由差异 + 可数成本"双门槛过滤后的候选 优化点清单 |
| [`cross-cpu-generation-diff`](cross-cpu-generation-diff/SKILL.md) | ARM64 微架构与指令级分析 | `kpbot-tools-microarch` | 工作场景：同一软件栈在两台不同代 CPU 上跑出不同性能时，定位"哪类实现机制只对哪台机器敏感"， 交付机器 × 机制敏感度矩阵与已验证/待验证清单 |
| [`cross-thread-completion-handoff`](cross-thread-completion-handoff/SKILL.md) | 异步派发与批处理实现 | `kpbot-tools-async` | 回调线程到事件循环的跨线程完成投递：用 eventfd 唤醒 + 值语义完成记录 + "空→非空才通知" + "Drain 批后补通知"把每响应一次的交接收敛成一个可归因的交接点，并用"吞吐持平 + 目标 peer 指标改善"的双重判据验收 |
| [`cross-version-patch-porter`](cross-version-patch-porter/SKILL.md) | 通用优化模式与工程工具 | `kpbot-tools-opt-patterns` | 跨软件版本移植补丁文件，通过理解语义意图而非机械应用差异来完成移植 |
| [`evolve-skill`](evolve-skill/SKILL.md) | 豁免（code-optimizer） | `code-optimizer` | 持续进化优化知识库 |
| [`flamegraph-libopt`](flamegraph-libopt/SKILL.md) | A/B 对照基准与产物取证 | `kpbot-tools-ab-bench` | 生产火焰图驱动的第三方库优化通用工作流（库无关层） |
| [`flamegraph-parsing`](flamegraph-parsing/SKILL.md) | A/B 对照基准与产物取证 | `kpbot-tools-ab-bench` | 工作场景：解析 flamegraph.pl 生成的 SVG 火焰图——帧树构建、结构门禁、 去嵌户口径、库帧定位与占比 |
| [`git-track-changes`](git-track-changes/SKILL.md) | 豁免（code-optimizer） | `code-optimizer` | Git 变更记录纪律 — 环境缺 git 时按发行版安装，会话内所有代码改动都通过 git add/commit 记录，每轮问答结束前统一提交本轮全部文件变动，每个新增文件逐一判断是否适合纳入版本控制，不适合的（构建产物、缓存、日志、临时文… |
| [`go-cacheline-optimization`](../domains/microservice/go-cacheline-optimization/SKILL.md) | 核心硬件与主机采样 | `kpbot-tools-profiling` | 当 Go 服务出现 cache miss、跨核缓存行迁移或怀疑伪共享/真共享时使用 |
| [`hardware-upgrade-analysis`](hardware-upgrade-analysis/SKILL.md) | 豁免（app-tuner） | `app-tuner` | 当瓶颈证据显示当前 CPU 核数、内存容量、内存带宽、磁盘 IOPS、网卡带宽、GPU/NPU 规格或其他硬件能力不足时，输出更换高规格硬件或资源规格调整建议，作为服务器应用优化 Agent 候选优化 skill 列表中的硬件规格分析 sk… |
| [`hot-library-version-gap`](hot-library-version-gap/SKILL.md) | 通用优化模式与工程工具 | `kpbot-tools-opt-patterns` | 工作场景：perf 热点落在系统库（libcrypto/libz 等）函数里时，先核对进程实际加载的库 与版本是否落后于已知包含优化的版本，排除"优化已存在、只是没用上"，再决定动手优化 还是升级验证 |
| [`hot-path-overhead-elimination`](hot-path-overhead-elimination/SKILL.md) | 通用优化模式与工程工具 | `kpbot-tools-opt-patterns` | 消除热点路径上与算法无关的机制性开销——主导结果位于廉价早退时的调用边界开销、叶子入口拆分、按实测值分布的特化分派、观察者缺失时被丢弃的记账，以及拷贝后的别名重载 |
| [`incremental-e2e-validation`](incremental-e2e-validation/SKILL.md) | A/B 对照基准与产物取证 | `kpbot-tools-ab-bench` | 对用户选定的多个优化点执行端到端独立与逐项叠加对照，使用用户指定的性能及正确性测试框架，报告单项、增量、累计及全组合收益 |
| [`kernel-paired-benchmark`](kernel-paired-benchmark/SKILL.md) | A/B 对照基准与产物取证 | `kpbot-tools-ab-bench` | 为可重复执行的短内核设计和分析同进程配对基准，使用共享输入输出、AA/BB 自对照和平衡测量顺序检查噪声 |
| [`kpbot-4plus1-architecture`](kpbot-4plus1-architecture/SKILL.md) | 豁免（common） | `common` | Analyze and document software architecture with Kruchten's 4+1 view model |
| [`kpbot-excalidraw-diagrams`](kpbot-excalidraw-diagrams/SKILL.md) | 豁免（common） | `common` | Create clear, editable Excalidraw diagrams from user descriptions, Markdown documents, or Mermaid flowcharts |
| [`kpbot-milestone-gantt`](kpbot-milestone-gantt/SKILL.md) | 豁免（common） | `common` | 从用户提供的 Excel 事项、起止时间和里程碑生成可离线打开的 HTML 甘特图，适用于计划排期、进度跟踪和指定日期复盘，也可提供可填的 XLSX 模板 |
| [`kpbot-profiling-advisor`](kpbot-profiling-advisor/SKILL.md) | 豁免（app-tuner） | `app-tuner` | 从 KPBot 采样、分析和优化 skill 的实际运行产物生成 Profiling 与优化建议两份最终报告 |
| [`kptools-arthas`](kptools-arthas/SKILL.md) | 语言运行时剖析器 | `kpbot-tools-runtime-profilers` | 使用 Arthas 对运行中的 Java 进程做免重启只读性能分析：方法级调用链耗时分解（trace）、 入参/返回值/异常观察（watch）、调用来源栈（stack）、线程 CPU 与阻塞/锁竞争分析（thread）、 持锁者识别（thr… |
| [`kptools-bios-collector`](kptools-bios-collector/SKILL.md) | 系统画像与 Topdown 诊断 | `kpbot-tools-sysperf` | 采集 BIOS/固件配置与状态：Power Profile、SMT、C-State、Turbo、 NUMA Interleaving、DDR 内存频率、PCIe ASPM、Hardware Prefetcher、 BMC Redfish B… |
| [`kptools-devkit`](kptools-devkit/SKILL.md) | 系统画像与 Topdown 诊断 | `kpbot-tools-sysperf` | 使用华为鲲鹏 DevKit 采集 CPU core/uncore 频率、topdown 微架构指标 和 NUMA 访存分析 |
| [`kptools-ebpf-biolatency`](kptools-ebpf-biolatency/SKILL.md) | eBPF 内核追踪套件 | `kpbot-tools-ebpf` | 使用 bcc biolatency 采集块层每次 IO 的完成延迟直方图（--queue 可把 OS 排队时间计入总延迟），并附磁盘类型基线判定（rotational/NVMe 前缀），给出 IO 延迟分布与磁盘能力对照 |
| [`kptools-ebpf-execsnoop`](kptools-ebpf-execsnoop/SKILL.md) | eBPF 内核追踪套件 | `kpbot-tools-ebpf` | 使用 bcc execsnoop 实时捕获 exec 事件（父进程/命令行/返回码），识别短命进程风暴——perf/on-CPU 采样采不到的「CPU 被偷走」场景（cron 风暴、失控脚本、反复 fork-exec） |
| [`kptools-ebpf-funclatency`](kptools-ebpf-funclatency/SKILL.md) | eBPF 内核追踪套件 | `kpbot-tools-ebpf` | 使用 bcc funclatency 采集指定内核函数的单次耗时直方图（kprobe 进/出对），为火焰图中发现的厚内核函数提供延迟分布确证 |
| [`kptools-ebpf-memleak`](kptools-ebpf-memleak/SKILL.md) | eBPF 内核追踪套件 | `kpbot-tools-ebpf` | 使用 bcc memleak 追踪目标进程的 malloc/free 并输出 outstanding（未释放）分配栈排行，定位 C/C++ 内存泄漏的分配源头 |
| [`kptools-ebpf-offcpu`](kptools-ebpf-offcpu/SKILL.md) | eBPF 内核追踪套件 | `kpbot-tools-ebpf` | 使用 bcc offcputime 采集线程下 CPU 后的睡眠栈与时长分布（内核+用户栈），回答「线程为什么在睡觉」：锁等待、IO 等待、空闲 epoll、缺页等归因 |
| [`kptools-ebpf-opensnoop`](kptools-ebpf-opensnoop/SKILL.md) | eBPF 内核追踪套件 | `kpbot-tools-ebpf` | 使用 bcc opensnoop 实时捕获 open 调用流（进程/FD/错误码/路径），识别文件打开风暴（反复读配置/日志轮转风暴/缓存缺失证据） |
| [`kptools-ebpf-runqlat`](kptools-ebpf-runqlat/SKILL.md) | eBPF 内核追踪套件 | `kpbot-tools-ebpf` | 使用 bcc runqlat 采集线程从唤醒到上 CPU 的等待时长直方图，量化调度器饱和度（CPU 饱和/超购证据） |
| [`kptools-ebpf-syscount`](kptools-ebpf-syscount/SKILL.md) | eBPF 内核追踪套件 | `kpbot-tools-ebpf` | 使用 bcc syscount 统计观测窗口内的系统调用频次排行（可按进程过滤、含单次延迟），识别 syscall 热点作为批量化/减少系统调用的证据 |
| [`kptools-ebpf-tcplatecy`](kptools-ebpf-tcplatecy/SKILL.md) | eBPF 内核追踪套件 | `kpbot-tools-ebpf` | 使用 bcc tcpconnlat（建连延迟行）与 tcpretrans（重传事件）采集内核侧 TCP 层证据，区分「建连慢」与「传输丢包重传」两类网络毛刺来源 |
| [`kptools-env-collect`](kptools-env-collect/SKILL.md) | 系统画像与 Topdown 诊断 | `kpbot-tools-sysperf` | 采集服务器静态环境信息并输出统一快照目录：CPU 型号/频率/缓存/NUMA/Uncore/CPPC、 内存硬件/大页/THP/buddyinfo/slab、磁盘/分区/IO 调度器/LVM/NVMe/SMART、 网卡/ethtool/路… |
| [`kptools-jvmjit`](kptools-jvmjit/SKILL.md) | 语言运行时剖析器 | `kpbot-tools-runtime-profilers` | 使用 perf + JVMTI agent（libperf-jvmti.so）对 JVM 进程做 JIT 符号化采样分析： 方法级 CPU/指令热点（perf inject --jit 把 JIT 代码注入符号表）、JIT 代码反汇编级 下… |
| [`kptools-memory-dimm-inventory`](kptools-memory-dimm-inventory/SKILL.md) | 豁免（app-tuner） | `app-tuner` | 当性能测试前需要一步检查服务器内存条插法、Bank Locator、已安装数量、类型、单根容量、Speed 与 Configured Memory Speed 时使用 |
| [`kptools-network-collector`](kptools-network-collector/SKILL.md) | 核心硬件与主机采样 | `kpbot-tools-profiling` | 采集网络与中断性能数据：网络带宽、丢包、TCP 重传、socket 队列（Recv-Q/Send-Q）、 网卡队列数/中断聚合/ring buffer/offload、RSS/RPS/XPS 多队列配置、IRQ 亲和性、 中断分布与不均衡度… |
| [`kptools-nmon`](kptools-nmon/SKILL.md) | 系统画像与 Topdown 诊断 | `kpbot-tools-sysperf` | 采集系统性能数据（CPU 利用率、内存、磁盘 IO、网络等） |
| [`kptools-node-profiler`](kptools-node-profiler/SKILL.md) | 语言运行时剖析器 | `kpbot-tools-runtime-profilers` | 采集 Node.js 进程 CPU 性能数据：V8 火焰图（--prof/--cpu-prof 注入）、 isolate 日志解析、prof-process 热点汇总、0x 火焰图 |
| [`kptools-os-collector`](kptools-os-collector/SKILL.md) | 系统画像与 Topdown 诊断 | `kpbot-tools-sysperf` | 采集 OS/内核级配置与状态：内核版本、GRUB 启动参数、sysctl 内核参数、 THP/HugePages、ulimit、tuned/A-Tune profile、irqbalance、I/O scheduler、 numa_bala… |
| [`kptools-perf-collect`](kptools-perf-collect/SKILL.md) | 系统画像与 Topdown 诊断 | `kpbot-tools-sysperf` | 运行期性能特征一键采集工作流：按目标进程/服务采集 ps 线程快照、线程 CPU 亲和性、 perf 热点与火焰图、py-spy Python 火焰图、austin 调用栈、磁盘/网络/NUMA 三阶段基线、 NPU 利用率、UB 带宽，并… |
| [`kptools-perf-report`](kptools-perf-report/SKILL.md) | 系统画像与 Topdown 诊断 | `kpbot-tools-sysperf` | 读取运行期性能采集目录，生成统一画像报告（HTML + Markdown + JSON）： 采集项状态与降级、topdown 瓶颈判定树、热点函数 Top N、线程分布与异常、 线程迁移、CPU wait/idle/sys、NPU 利用率、… |
| [`kptools-proc-collector`](kptools-proc-collector/SKILL.md) | 核心硬件与主机采样 | `kpbot-tools-profiling` | 采集进程/线程级性能数据：线程-CPU 分布、线程均衡性、上下文切换、CPU 迁移、 CPU 亲和性掩码、进程内存映射与 DSO 依赖、进程 NUMA 归属、cgroup 资源限制、 二进制 ISA 架构、线程池环境变量（OMP/MKL_N… |
| [`kptools-py-spy`](kptools-py-spy/SKILL.md) | 语言运行时剖析器 | `kpbot-tools-runtime-profilers` | 采集 Python 进程级性能数据：Python 函数级火焰图、热点函数排名、GIL 竞争、 子进程采样（torchrun 多 rank）、线程状态与 idle 分析（off-CPU 近似）、 线程栈快照 |
| [`kptools-shell-format-quality-checker`](kptools-shell-format-quality-checker/SKILL.md) | 通用优化模式与工程工具 | `kpbot-tools-opt-patterns` | 对 Linux 部署 Shell 脚本做只读质检 |
| [`kptools-thread-affinity-analyzer`](kptools-thread-affinity-analyzer/SKILL.md) | 系统画像与 Topdown 诊断 | `kpbot-tools-sysperf` | 线程绑核分析器：读取 kptools-thread-affinity-collector 的输出目录 （samples.jsonl 采样时间序列 + topology_raw.txt 拓扑快照），按采样数据 拓扑富化（NUMA/NPU PC… |
| [`kptools-thread-affinity-collector`](kptools-thread-affinity-collector/SKILL.md) | 系统画像与 Topdown 诊断 | `kpbot-tools-sysperf` | 运行期线程绑核采集器（只读，任意进程）：对任意进程持续采样每线程的 CPU 允许掩码（Cpus_allowed_list）与实际落点（processor/utime/stime）， 产出三件配套产物——samples.jsonl（机器格式时… |
| [`link-mode-layout-sensitivity`](link-mode-layout-sensitivity/SKILL.md) | A/B 对照基准与产物取证 | `kpbot-tools-ab-bench` | 工作场景：判定“静态链接 vs 动态链接”（连同链接期带来的代码布局变化）是不是某台机器上 热点路径差异的来源——同源同 flag、只改链接方式的单变量对照，加 objdump 调用形态取证， 给出带机器边界的敏感度判定 |
| [`llm-cache-canonicalization`](llm-cache-canonicalization/SKILL.md) | A/B 对照基准与产物取证 | `kpbot-tools-ab-bench` | 规范缓存文件的版本管理与一致性：md5 定版、跨机分发、多文件合并、缓存漂移判定与每轮恢复 |
| [`llm-call-replay-cache`](llm-call-replay-cache/SKILL.md) | A/B 对照基准与产物取证 | `kpbot-tools-ab-bench` | LLM / embedding / rerank 调用的录制-回放缓存：把模型调用变成确定性输入，缓存键 = 目标名 + 方法名 + 参数 sha256（与 API key、模型地址无关） |
| [`llvm-mca-analysis`](llvm-mca-analysis/SKILL.md) | ARM64 微架构与指令级分析 | `kpbot-tools-microarch` | 基于 LLVM MCA 的 ARM64 静态性能瓶颈分析器 |
| [`llvm-mca-visualize`](llvm-mca-visualize/SKILL.md) | ARM64 微架构与指令级分析 | `kpbot-tools-microarch` | 当需要把 ARM64/AArch64 汇编或函数的 llvm-mca 流水仿真结果画成周期级视图（pipeline timeline / 流水时序 / 执行端口热力图 / 端口压力）时使用 |
| [`microservice-ab-testing`](microservice-ab-testing/SKILL.md) | A/B 对照基准与产物取证 | `kpbot-tools-ab-bench` | 当需要对配置、OS 参数、库替换或运行时补丁做性能验证，并需要固定负载、预热、指标采集、正确性检查、收益判定和回退归档时使用 |
| [`opt-acceptance-gate`](opt-acceptance-gate/SKILL.md) | 性能优化实验纪律 | `kpbot-tools-opt-discipline` | 工作场景：性能优化实验的预注册、接受/拒绝门禁与拒绝台账——把"改完看着快了"变成可机械复检的放行决定 |
| [`opt-anti-fake-speedup`](opt-anti-fake-speedup/SKILL.md) | 性能优化实验纪律 | `kpbot-tools-opt-discipline` | 防"假提速"的两层铁证：提速只有两种可能——真快了，或"少干活了" |
| [`opt-bottleneck-migration`](opt-bottleneck-migration/SKILL.md) | 性能优化实验纪律 | `kpbot-tools-opt-discipline` | 热点迁移认知：优化只搬走当前瓶颈、不消灭瓶颈 |
| [`opt-bottleneck-mining`](opt-bottleneck-mining/SKILL.md) | 性能优化实验纪律 | `kpbot-tools-opt-discipline` | 从"感觉慢"走到"明确是哪里、为什么慢"：组件→进程→函数分层下钻，用 self/cum 判据分清 谁在等谁在算，多源交叉验证，并把热点换算成算力/带宽/分配类型 |
| [`opt-candidate-falsification`](opt-candidate-falsification/SKILL.md) | 性能优化实验纪律 | `kpbot-tools-opt-discipline` | 把优化想法先写成可证伪命题，用最便宜的证据先排除不成立的，再决定是否投入重建/全量对比 |
| [`opt-clean-attribution`](opt-clean-attribution/SKILL.md) | 性能优化实验纪律 | `kpbot-tools-opt-discipline` | 优化结论的干净归因：优化无效/增益存疑时，先检查混杂因素——二进制体积或 .text 段对不上、单轮方差、 构建路径差异——判断"增益/无增益"能否干净归到改动本身，无法干净归因就诚实降级结论并放弃 |
| [`opt-experiment-spec`](opt-experiment-spec/SKILL.md) | 性能优化实验纪律 | `kpbot-tools-opt-discipline` | 性能实验的实验前文档模板：把一次优化实验写成 spec（假设、判据与测量协议）与 plan （可逐项勾选的实施计划）两份文档，给出可直接复制的骨架与逐节填写规则 |
| [`opt-instruction-attribution`](opt-instruction-attribution/SKILL.md) | 性能优化实验纪律 | `kpbot-tools-opt-discipline` | 把性能热点或优化改动落到具体指令与源码行，形成"指令→源码行→机制"归因表， 并用 build-id、objdump 与改动后重录交叉验证机制是否真的变化 |
| [`opt-measurement-infra`](opt-measurement-infra/SKILL.md) | 性能优化实验纪律 | `kpbot-tools-opt-discipline` | 搭建"阶段门控"性能采集基建：被测程序打印结构化阶段标记，采集器 tail 日志按相位起停采集， 并强制"采集与计时分离" |
| [`opt-minimal-implementation`](opt-minimal-implementation/SKILL.md) | 性能优化实验纪律 | `kpbot-tools-opt-discipline` | 用"最小变量面"落地优化：只动目标路径、逐条书面论证语义等价、两侧数据接口对齐、 补丁式落库、"只换二进制复用基座"消除混杂、新 tag 永不覆盖旧 tag、启动冒烟 |
| [`opt-onboarding-and-baseline`](opt-onboarding-and-baseline/SKILL.md) | 性能优化实验纪律 | `kpbot-tools-opt-discipline` | 接手一个没有交接文档的陌生组件/机器时，先做环境预检、搞清负载形态、再锁定一份可复现的性能基线 |
| [`opt-quantify-and-decide`](opt-quantify-and-decide/SKILL.md) | 性能优化实验纪律 | `kpbot-tools-opt-discipline` | 用 N 轮中位对比量化收益，做两层"防假提速"核验（请求计数一致 + 语义正确）， 量化尾延迟代价，过"必要非充分"的门槛后再做保留/放弃决策，并把决策固化到可执行配置 |
| [`opt-traceability-and-reverify`](opt-traceability-and-reverify/SKILL.md) | 性能优化实验纪律 | `kpbot-tools-opt-discipline` | 把结论做成可复现闭表：镜像 tag ↔ image id ↔ 基线 ↔ 补丁 ↔ 结果 ↔ 状态六列溯源（tag + image id 双锚定）、 归档分层、负结果结构化记账、等价重构实跑复验、单一事实源与契约化 |
| [`perf-attach-window-isolation`](perf-attach-window-isolation/SKILL.md) | 性能优化实验纪律 | `kpbot-tools-opt-discipline` | 工作场景：给单进程微基准做 perf 采样时，把准备阶段（分配工作集、预热、建链/建索引） 挡在采样窗口之外，只让计时主循环进入 perf.data，避免准备阶段样本稀释或扭曲主循环占比 |
| [`perf-optimization-report`](perf-optimization-report/SKILL.md) | A/B 对照基准与产物取证 | `kpbot-tools-ab-bench` | 工作场景：把一次性能优化实战（补丁/配置/架构改动 + 对照实验）写成可交付、可复现、 可评审的优化报告，并把证据资产固化进仓库 |
| [`register-pressure-analysis`](register-pressure-analysis/SKILL.md) | ARM64 微架构与指令级分析 | `kpbot-tools-microarch` | 编译到 AArch64 汇编后统计 stack spill/reload、FMA 密度和 spill_per_fma，给 SIMD、inline asm、standalone assembly 或 micro-kernel 优化提供寄存器压… |
| [`remote-runner`](remote-runner/SKILL.md) | 豁免（code-optimizer） | `code-optimizer` | 受限 SSH 远端构建/测试执行 |
| [`repo-analysis-arch`](repo-analysis-arch/SKILL.md) | 代码仓多维架构视图 | `kpbot-tools-repo-view` | 分析代码仓库并生成架构视图（组件/模块关系） |
| [`repo-analysis-class`](repo-analysis-class/SKILL.md) | 代码仓多维架构视图 | `kpbot-tools-repo-view` | 分析代码仓库并生成类型关系视图（类图/接口图） |
| [`repo-analysis-dataflow`](repo-analysis-dataflow/SKILL.md) | 代码仓多维架构视图 | `kpbot-tools-repo-view` | 分析代码仓库并生成数据流视图（数据管道/数据血缘） |
| [`repo-analysis-process`](repo-analysis-process/SKILL.md) | 代码仓多维架构视图 | `kpbot-tools-repo-view` | 分析代码仓库并生成进程/线程视图（运行时并发结构） |
| [`repo-analysis-sequence`](repo-analysis-sequence/SKILL.md) | 代码仓多维架构视图 | `kpbot-tools-repo-view` | 分析代码仓库并生成调用时序视图（一次调用链的完整交互） |
| [`repo-analysis-tree`](repo-analysis-tree/SKILL.md) | 代码仓多维架构视图 | `kpbot-tools-repo-view` | 分析代码仓库并生成模块结构树（单亲层级分解视图） |
| [`repo-view-engine`](repo-view-engine/SKILL.md) | 代码仓多维架构视图 | `kpbot-tools-repo-view` | 代码仓视图系列的考古方法论（被 repo-analysis-arch / repo-analysis-process / repo-analysis-sequence / repo-analysis-class / repo-analysi… |
| [`repo-view-render`](repo-view-render/SKILL.md) | 代码仓多维架构视图 | `kpbot-tools-repo-view` | 代码仓视图系列的渲染与报告契约 skill（被六个 repo-analysis-* 分析 skill 引用） |
| [`repo-view-skills`](repo-view-skills/SKILL.md) | 代码仓多维架构视图 | `kpbot-tools-repo-view` | repo-view / repo-analysis 代码仓视图系列的总门面与索引 |
| [`repo-view-verify`](repo-view-verify/SKILL.md) | 代码仓多维架构视图 | `kpbot-tools-repo-view` | 代码仓视图系列的证据验证 skill（被六个 repo-analysis-* 分析 skill 在 IR 落盘后引用） |
| [`rpc-request-batching`](rpc-request-batching/SKILL.md) | 异步派发与批处理实现 | `kpbot-tools-async` | 工作场景：worker 本地 RPC 请求批处理——当 worker 每处理一个请求就打一次异步 storage RPC、 后端支持 pipeline、单条命令可以原样直发时，在 worker 内积攒请求，满批立即发、未满批在本轮 事件循环… |
| [`spe-event-aggregation`](spe-event-aggregation/SKILL.md) | ARM64 微架构与指令级分析 | `kpbot-tools-microarch` | 工作场景：ARM SPE（Statistical Profiling Extension）采样后的离线事件聚合 分析——把 perf script 输出的事件流按类型统计、按函数聚合 miss 样本计数 |
| [`topdown-analysis-advisor`](topdown-analysis-advisor/SKILL.md) | 系统画像与 Topdown 诊断 | `kpbot-tools-sysperf` | 面向鲲鹏 DevKit 的 topdown 专项采集、证据分析和优化建议交付 |
| [`topdown-quality-diagnosis`](topdown-quality-diagnosis/SKILL.md) | 系统画像与 Topdown 诊断 | `kpbot-tools-sysperf` | 审核鲲鹏 DevKit Top-down 采集质量，定位采集范围、时间窗口、异常数值与运行中断问题， 制定有界复采方案并提供有证据的结果和优化建议 |
| [`unix-domain-socket-migration`](unix-domain-socket-migration/SKILL.md) | 通用优化模式与工程工具 | `kpbot-tools-opt-patterns` | 当同一台机器上的两个进程经 loopback TCP 通信、考虑迁移到 AF_UNIX（UDS）时使用 |
| [`use-analysis`](use-analysis/SKILL.md) | 系统画像与 Topdown 诊断 | `kpbot-tools-sysperf` | 基于 USE 分析法（Brendan Gregg）的 Linux 性能瓶颈排查器 |
| [`variant-build-safety`](variant-build-safety/SKILL.md) | A/B 对照基准与产物取证 | `kpbot-tools-ab-bench` | 工作场景：构建变体库时的安全防线——链接指纹验证、备份/恢复/trap 模板、 CRLF 纪律 |
<!-- END GENERATED:members -->

## Review

- 各工具插件的 owners 登记在 [`tools.yaml`](tools.yaml)（待指派，填写 GitCode 用户名）。
- 评审范围：`Plugins/tools/**`、`Plugins/packages/kpbot-tools-*/**`
