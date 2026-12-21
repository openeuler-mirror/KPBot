# 领域插件索引

> 由 `tools/build_domain_docs.py` 从各领域的 `domain.yaml`、`skills/tools/tools.yaml` 与 `catalog/packages.json` 生成，请勿手改。

已拆分为子领域插件的领域及跨领域共享工具插件，其技能**只在安装了对应插件时**才存在。诊断确定目标系统后，
若下表中对应插件的技能不在当前可用技能里，不得静默跳过该方向：在报告与交互中明确提示用户
安装该插件（或整域 bundle），并说明缺失插件对结论的影响。

安装方式：

- Claude Code：`/plugin install <插件>@kpbot-marketplace`（依赖会一并安装）
- install.sh：`bash install.sh project <claude|opencode|codex|dsh> --plugins <插件>[,<插件>...]`

## 子领域插件

| 插件 | 领域 / 子领域 | 适用场景 | 依赖插件 |
|---|---|---|---|
| `kpbot-memory-graph` | agent-memory / graph-memory | 面向 Graphiti / Zep / Letta / MemoRAG / Cognee 等 Agent 记忆系统与图/向量数据库后端的五阶段优化链路：确定性负载冻结、客户端/驱动/服务端三段成本归因、top-down 与缓存缺失及服务端火焰图瓶颈定位、L1–L7 分层杠杆（载荷瘦身、解码/水合下沉、读路径多副本扩展、图服务端读路径补丁、运行配置与检索配方）及二维矩阵复测与负结果台账 | `kpbot-tools-ab-bench` |
| `kpbot-memory-mem0` | agent-memory / mem0-locomo | 面向 mem0 + 向量数据库后端的高频 metadata 标量字段与倒排索引过滤下推（L8）、collection schema 变更后的旁路写入对齐，以及 LOCOMO 四角色容器记忆基准回放与四相位结果分析 | — |
| `kpbot-agentic-agentenv` | agentic-infra / agentenv | AgentENV 沙箱的内核适配与性能调优入口（含 TLBI/DVMBM、内核 HZ、PV spinlock、快照文件系统与写粒度、内核切换、Chrome Trace 导出与 BoostKit 轨迹回放 8 个子技能）、KVM 定向 stage-2 TLBI（PR #30652）以及短时基准火焰图与 Top-Down 采集 | — |
| `kpbot-agentic-agbench` | agentic-infra / agbench | CodeClash、GAIA、GenArtist、PaperQA、PinchBench、SWE-bench、TerminalBench、ToolBench、UniVA、VitaBench 与 WebArena 共 11 套 Agent 会话轨迹在 AgentENV / E2B / Docker 三后端上的 continuous 与 pause-resume 回放及内存超分压测协议 | — |
| `kpbot-agentic-cubesandbox` | agentic-infra / cubesandbox | CubeSandbox（类 Firecracker microVM 沙箱）单机在线部署预检/安装/验收、29 档生命周期基准总入口与 10 个单项压测、创建/回滚/脏页快照阶段时序剖析与 Gantt/Excel 报表，以及 CubeMaster / Cubelet / VMM 创建与快照恢复关键路径源码优化 | — |
| `kpbot-ai-vllm-serving` | ai-runtime / vllm-serving | vLLM 与 vLLM-Ascend 首 token 延迟（TTFT）打点与诊断、源码版本锚点、CANN/Python 离线包裁剪、libkperf TopDown 采集、MoE 专家负载均衡（EPLB）、fastokens 段缓存迁移、Proxy Prompt 采集分析与 P/D 容器环境对比 | — |
| `kpbot-ai-vllm-tpsplit` | ai-runtime / vllm-tpsplit | vLLM-Ascend 张量并行（TP）切分可行性测算、跨机到单机 TP+DP 拓扑迁移与去 Ray 化部署、TTFT 打点日志采集解析与 L4-L6 收益验证 | — |
| `kpbot-ai-ascend-pd` | ai-runtime / ascend-pd-serving | vLLM-Ascend PD 分离 P2P Layerwise 准入/配置/验证/排障、MindIE Motor（DPLB）编译安装与负载均衡部署，以及 PyPTO Serving 真机/模拟器部署与 PD_DIAG 监控 | — |
| `kpbot-ai-kv-cache` | ai-runtime / kv-cache-transport | Mooncake KV 传输层 C++ 源码打点编译与容器部署，以及 KV Cache 传输压测矩阵、RoCE 报文特征、速率剖面、并发弹性、应用层结构、四源总量对账与 HTML 报告构建 | — |
| `kpbot-ai-ascend-training` | ai-runtime / ascend-training | torchtitan-npu 部署与排障、CPU offload 内存采集与分析、分布式训练 rank NUMA 内存亲和性、模型优化前后精度回归判定，以及 CANNLab 分设容器/WebIDE 远程调试与硬件加速子技能 | — |
| `kpbot-ai-pytorch-ort` | ai-runtime / pytorch-ort-cpu | 鲲鹏/ARM CPU 上的 PyTorch 算子 KDNN 接入与 torch.compile 分析、并行 unique 自定义算子、ONNX Runtime 构建测试与 KDNN Attention 融合、推理算子实例缓存/阶段归因、llama.cpp Embedding 调优与 KML_FFT 数学库调优 | — |
| `kpbot-ai-tensorflow` | ai-runtime / tensorflow | 鲲鹏/ARM CPU 上 TensorFlow 推理与 Serving 的端到端优化工作流：环境核验、多维 profiling、Grappler 图重写融合、自定义 fused kernel（含 KDNN 接入）、正确性/收益三重验证与容量压测 | — |
| `kpbot-ai-ray-data` | ai-runtime / ray-data | Ray Data 数据集代码与运行 profile 性能分析、环境只读体检，以及 CPU 模式 Ray ImageNet 图像预处理基准环境搭建与前置检查 | — |
| `kpbot-bench-replay-harness` | benchmark-methodology / replay-harness | mem0+Milvus LOCOMO 基准套件的多 runner NUMA 拓扑分片、ingestion/qa 相位隔离、Milvus 黄金卷 clone 复用、seed 期写放大与索引就绪稳定、组内/组间 CV 统计设计，以及现有评测接成 EAT 多轮优化任务入口 | — |
| `kpbot-bench-variance-attribution` | benchmark-methodology / variance-attribution | 基于 benchmark-comparison/v1 快慢样本只读归因工作量差异、CPU 执行效率（CPI/频率）变化与关键路径等待（调度/节流/锁/I/O） | — |
| `kpbot-bench-kernel-precision` | benchmark-methodology / kernel-precision | 计算算子在真实查询/请求中的端到端业务收益验证、官方标准条款驱动的双槽 ABI/标准符合性测试框架、跨架构（x86↔ARM/鲲鹏）四层浮点误差定位与精度验收、自动调优器退化轴修复及软件预取策略只读调查 | — |
| `kpbot-bigdata-flink-velox-env` | bigdata-stream / flink-velox-env | Flink + GlutenFlink（velox 向量化执行栈）开发与运行环境的只读检查：统筹诊断与工具链、构建工具、C++ 依赖、JDK、Flink 发行版、源码仓、lib 部署状态、集群状态与 Nexmark 准备度检查 | — |
| `kpbot-bigdata-flink-velox-install` | bigdata-stream / flink-velox-install | Flink + GlutenFlink（velox 向量化执行栈）全链调度、构建环境准备、Flink 运行时与 Nexmark 安装、源码编译部署以及原生 Flink 与 GlutenFlink 双栈切换 | `kpbot-bigdata-flink-velox-env` |
| `kpbot-bigdata-flink-nexmark` | bigdata-stream / flink-nexmark | Flink 与 GlutenFlink（velox 向量化栈）Nexmark 固定口径基准引擎、原生侧吞吐基线核验，以及窗口聚合、表达式/UDF、双流 Join 与 Top-N/排名四类语义查询专项吞吐基准 | — |
| `kpbot-bigdata-flink-native` | bigdata-stream / flink-native | Flink SQL 在 Velox C++ 向量化栈上的有状态流算子优化、JVM↔native JNI 传输税消除、双端对比基准协议，以及双栈端到端与单侧快速 changelog 语义等价校验 | — |
| `kpbot-bigdata-columnar-sql` | bigdata-stream / columnar-sql | Spark / Gluten / Velox 列式 SQL 引擎的哈希连接快路径、字符串物化、运行时过滤下推、ROLLUP 聚合复用、TPC-DS Q51/Q72 专项算子剪枝与原生 Shuffle 字符串序列化优化 | — |
| `kpbot-bigdata-kafka` | bigdata-stream / kafka | Apache Kafka 集群只读环境探针、部署与健康校验，以及可复现的多轮合成负载吞吐与延迟基准测试 | — |
| `kpbot-bigdata-sra` | bigdata-stream / sra-dag | 搜索、推荐与广告（SRA）业务链路的场景架构梳理报告与鲲鹏全栈 DAG 优化使能方法总表 | — |
| `kpbot-codec-model-entropy` | compression-codec / model-entropy | OpenZL 熵编解码内核调优与 unitBench 基准协议、ZipNN 浮点张量无损压缩热路径优化与多机 ABBA 基准协议、FP8/BF16 无损压缩字节流分解选型 | — |
| `kpbot-codec-general` | compression-codec / general-codec | ISA-L CRC32/CRC32C 多流折叠内核优化、ISA-L igzip inflate 解压状态机与汇编优化、LZ4 压缩候选哈希定位与四向兼容验证，以及随 app-tuner 发布的 UADK 压缩/密码卸载评估内部子技能 | — |
| `kpbot-concurrency-libco` | concurrency-runtime / libco | libco 及栈式协程库在 AArch64 上的上下文切换移植排障、共享栈换入换出与 NEON 块拷贝优化（含对齐/余数/块核子技能）、指令调度与块大小档位调优 | — |
| `kpbot-concurrency-folly` | concurrency-runtime / folly | C++ 服务中 folly::Future/Promise 异步热路径的五步优化流程：生产 self 火焰图画像、上游版本 diff、单变量交替 A/B、镜像微基归属判决与 glibc/jemalloc/tcmalloc 三方分配器对照 | `kpbot-tools-ab-bench` |
| `kpbot-db-mysql` | database-storage / mysql | MySQL 8.0（兼容 Percona Server）的架构、物理机/容器/虚机部署、热点分析、配置/OS/源码优化与验证 | — |
| `kpbot-db-mariadb` | database-storage / mariadb | MariaDB 10.11（兼容 10.3）的架构、构建部署、热点分析、性能优化与验证 | — |
| `kpbot-db-oceanbase` | database-storage / oceanbase | OceanBase CE 4.3 的架构、构建部署、热点分析、性能优化与验证 | — |
| `kpbot-db-postgresql` | database-storage / postgresql | PostgreSQL 17/18 的架构、源码构建部署、热点分析、性能优化与验证 | — |
| `kpbot-db-pggraph` | database-storage / pggraph | pgGraph（PostgreSQL 的 Rust/pgrx 图扩展）的架构、构建部署、热点分析、性能优化与验证 | — |
| `kpbot-db-nebula` | database-storage / nebula | NebulaGraph 3.8 的架构、构建部署、热点分析、性能优化与验证 | — |
| `kpbot-db-rocksdb` | database-storage / rocksdb | RocksDB 嵌入式 KV 引擎的基线部署与测试、瓶颈诊断，以及 CRC 与内存分配热点优化 | — |
| `kpbot-db-redis` | database-storage / redis | Redis 与 Kvrocks 派生 KV 服务（Redis 协议族）的部署、架构、热点分析、性能优化、YCSB 验证与接口微基准 | `kpbot-tools-async`, `kpbot-tools-profiling` |
| `kpbot-storage-ceph` | database-storage / ceph | Ceph 块/文件/对象存储的源码编译、安装、部署、扩容与参数调优 | — |
| `kpbot-storage-parallel-fs` | database-storage / parallel-fs | DeepSeek 3FS 与 Lustre 并行文件系统的部署、参数调优与热点代码优化 | — |
| `kpbot-db-olap` | database-storage / olap | ClickHouse 与 Apache Doris 的部署、环境检查与有界只读基准 | — |
| `kpbot-ms-kitex` | microservice / kitex | CloudWeGo/Kitex Go RPC 框架的证据采集、症状分诊、传输与连接形态调优、Thrift 编解码与传输协议选型、请求路径高频分配削减、版本升级审计与框架热路径静态分析 | `kpbot-tools-ab-bench` |
| `kpbot-ms-nginx` | microservice / nginx | Nginx 服务从部署基线建立、7 类瓶颈判定树与 PMU/火焰图归因，到环境级（网卡多队列/RSS/IRQ 绑核）、配置级（四场景 nginx.conf 与 TLS 模板）与鲲鹏加速级（KAL/KAE/tcmalloc/xcall）的闭环调优链 | — |
| `kpbot-ms-golang` | microservice / golang | Go 服务的 pprof 五类画像、gctrace+GOMEMLIMIT GC 瓶颈诊断、容器配额与运行时参数调优、sync.Pool 与 Sonic JSON 编解码池复用、编译器级内联/逃逸/BCE/PGO 优化、Protobuf 定长切片批量拷贝与私有 runtime 补丁构建 | `kpbot-tools-ab-bench` |
| `kpbot-ms-dpdk` | microservice / dpdk | DPDK 应用的双模式配置诊断与分层调优（BIOS/内核/EAL/mbuf/PMD 网卡/低时延功耗）以及数据面转发热路径代码的五阶段 PMU 瓶颈建模与代码杠杆优化 | — |
| `kpbot-prof-ascend-core` | profiling-observability / ascend-trace-core | 昇腾 NPU 与服务框架级 profiling/npu-smi 采集、有栈/无栈 trace 解析、step 自动切分、stream 并发与跨流依赖、Host 下发耗时统计、vLLM prefill/decode 阶段打标与 host/device 时间轴对齐 | — |
| `kpbot-prof-ascend-compare` | profiling-observability / ascend-trace-compare | 两份或多步昇腾 NPU profiling 的统一对比编排入口（compare-hub）、步耗时与四分类总览对比，以及算子统计、enqueue/dequeue 下发排队、设备气泡、Free 子类、算子融合、H2D/D2H 拷贝、Python 调用栈与单采集内 step 组专项对比 | `kpbot-prof-ascend-core` |
| `kpbot-prof-ascend-free` | profiling-observability / ascend-free-window | 单份昇腾 NPU profiling 的 Free 空闲窗口统一推导、窗口前后相邻算子定位、重叠 Host 调用栈与函数行为分析、五分类与可行动六子类拆解，以及窗口集合统计画像（分位数、周期性、Pareto） | `kpbot-prof-ascend-core` |
| `kpbot-prof-ascend-bottleneck` | profiling-observability / ascend-bottlenecks | 昇腾 NPU profiling 在 Free 窗口与 step 内的五类专项瓶颈深挖：空白 Free 窗口真伪判定、HCCL 通信等待/传输/失衡定位、H2D/D2H 同步拷贝与引擎争用、Host 下发阻塞以及 AICPU 算子回退与排队定位 | — |
| `kpbot-prof-host-observability` | profiling-observability / host-observability | vLLM 宿主机关键线程 perf 用户态热点与内核态高占比归因、DynamoRIO 单 step 指令类型构成采集、KVC 引擎/存储日志与 RoCE 网卡驱动计数器远程采集，以及全核 htop 与 NUMA lmbench 带宽子技能 | — |
| `kpbot-simd-loop-vec` | simd-codegen / loop-vectorization | C/C++/Rust 通用热点循环的 NEON/SVE/SME 向量化、源码变形辅助自动向量化、标矢量混合、多累加器并行归约、循环展开、分支消除、操作融合、软件预取、访存布局（AoS→SoA/分块）、受控精度变换、特例快路径与 AArch64 汇编级优化 | — |
| `kpbot-simd-gemm-codegen` | simd-codegen / gemm-codegen | 鲲鹏/ARM 上 BRGEMM/MatMul（PackB/PrePack/blocked layout/parallel-K/框架集成）与 SME 小 M GEMM ZA 整窗融合读取优化，以及配置驱动代码生成器的生成期/运行期语义分支、语义参数贯通与 OpenMP 多线程接入 | — |
| `kpbot-simd-data-formats` | simd-codegen / data-formats | Lance 列存 Bit-Packing（NEON）与 RLE（SVE）解码优化、Protobuf 解析与 MapMerge 六步优化、simdjson stage1 结构索引加速，以及 utf8_range 平台分发复用 NEON UTF-8 校验 | `kpbot-tools-ab-bench`, `kpbot-tools-microarch` |
| `kpbot-simd-media-containers` | simd-codegen / media-containers | Linux AArch64 媒体与计算密集型代码三模式优化工作流、哈希表四阶段瓶颈建模与杠杆实施（预取流水线/SoA/SeqLock/NEON/压缩），以及自旋/轮询热路径 cntvct_el0 通用定时器替换 | — |
| `kpbot-vectordb-common` | vectordb-ann / common | 向量数据库与向量检索的 CP0–CP7 通用优化编排入口、交错 A/B 实验对照方法、单元/系统测试与 Recall 门禁契约、跨版本优化分层迁移，以及 VectorDBBench 基准环境部署 | — |
| `kpbot-vectordb-faiss` | vectordb-ann / faiss | Faiss 查询与构建路径的完整性能优化技能族：CP0–CP7 编排、源码调查、构建与采样、冻结基线、sra_test 适配、IVFPQ/FastScan/HNSW/RaBitQ/TurboQuant 算法优化，以及 PQ 查表累加核、分组扫描、LUT 布局、访存延迟、提前退出与 AArch64 NEON/SVE 定宽层移植 | `kpbot-vectordb-common` |
| `kpbot-vectordb-diskann` | vectordb-ann / diskann | DiskANN（Rust/C++）源码与运行环境调用链诊断、冻结基线与原生 CPU/I/O 证据采集，以及 CP0–CP7 端到端性能优化编排 | `kpbot-vectordb-common` |
| `kpbot-vectordb-milvus` | vectordb-ann / milvus | Milvus 在鲲鹏/ARM 平台上的 256-bit SVE HNSW 距离内核验证与带宽判据、Go 侧检索结果合并内存预分配削减，以及离线全量重编与复用既有 runtime 基座镜像打包 | — |
| `kpbot-vectordb-engines` | vectordb-ann / engines | PostgreSQL pgvector 扩展可复现部署与索引/距离内核优化、OpenViking 服务端部署与 ARM SVE 距离计算优化，以及 VSAG HGraph RaBitQ 并发查询批处理迁移与优化 | `kpbot-vectordb-common` |

## 跨领域工具插件（tools）

| 插件 | 名称 | 适用场景 | 依赖插件 |
|---|---|---|---|
| `kpbot-tools-profiling` | 核心硬件与主机采样 | ARM SPE 采样与分级、perf c2c cacheline 争用采样、进程/绑核与网络队列/IRQ/NUMA 只读采集 | — |
| `kpbot-tools-async` | 异步派发与批处理实现 | RPC 请求批处理与批大小调参、回调线程到事件循环的跨线程完成队列交接（eventfd 契约、MPSC 取舍） | — |
| `kpbot-tools-ebpf` | eBPF 内核追踪套件 | 基于 bcc/eBPF 的块 IO 延迟、短命进程风暴、内核函数耗时、内存泄漏、off-CPU 睡眠栈、文件打开风暴、调度队列延迟、系统调用频次与 TCP 建连/重传采集 | — |
| `kpbot-tools-runtime-profilers` | 语言运行时剖析器 | Java（Arthas 在线诊断、perf + JVMTI JIT 符号化采样）、Node.js（V8 CPU 火焰图）与 Python（py-spy 火焰图与 GIL 分析）运行时性能采集 | — |
| `kpbot-tools-sysperf` | 系统画像与 Topdown 诊断 | 服务器静态环境、BIOS/OS 配置、nmon 系统资源、鲲鹏 DevKit Topdown 微架构采集与质量诊断、运行期线程绑核采样分析、一键特征采集与画像报告及 USE 排查法 | — |
| `kpbot-tools-repo-view` | 代码仓多维架构视图 | 代码仓架构图、类型/类图、数据流视图、进程/线程并发视图、调用时序图与模块结构树的源码考古、IR 渲染与证据核验 | — |
| `kpbot-tools-opt-discipline` | 性能优化实验纪律 | 优化实验全流程方法论：陌生环境接手与基线锁定、阶段门控采集基建、分层瓶颈下钻、候选可证伪排序、实验前 spec/plan、最小变量面实现、指令级归因、防假提速、干净归因、量化决策、接受门禁、六列溯源复验与热点迁移认知 | `kpbot-tools-ab-bench` |
| `kpbot-tools-ab-bench` | A/B 对照基准与产物取证 | 单变量交替 A/B 测量协议、分配器对照、同进程短内核配对基准、逐项叠加验证、微服务 A/B 验证、性能数据可视化、火焰图解析与三方库优化、变体构建安全、二进制编译参数与链接布局取证、LLM 调用录制回放缓存与优化报告撰写 | — |
| `kpbot-tools-microarch` | ARM64 微架构与指令级分析 | LLVM MCA 流水线仿真与时序可视化、AArch64 寄存器压力与 spill 分析、ARM SPE 离线事件聚合、CPU 型号白名单缺口排查、跨架构移植退化审计、跨代 CPU 机制敏感度对比与代码生成硬件能力守卫 | `kpbot-tools-profiling` |
| `kpbot-tools-opt-patterns` | 通用优化模式与工程工具 | 分配路径开销优化、热点路径机制性开销消除、系统热点库版本差距核对、同步 RPC 改原生异步派发、同机 loopback TCP 迁 UDS、跨版本语义补丁移植与部署 Shell 脚本只读质检 | — |

## 整域 / 整套 bundle

| 插件 | 范围 | 说明 |
|---|---|---|
| `kpbot-agent-memory` | agent-memory | Agent 记忆域全部子领域插件：Graphiti/图数据库后端五阶段与 L1–L7 分层优化技能族、mem0 标量过滤下推与 LOCOMO 记忆基准回放 |
| `kpbot-agentic-infra` | agentic-infra | Agentic Infra 域全部子领域插件：AgentENV 沙箱内核调优与基准观测、agbench 11 套 Agent 轨迹回放压测协议，以及 CubeSandbox 微虚拟机沙箱部署、生命周期压测、阶段时序剖析与源码优化 |
| `kpbot-ai-runtime` | ai-runtime | AI 运行时域全部子领域插件：vLLM 推理与服务、vLLM TP 拆分、昇腾 PD 分离/Layerwise/PyPTO、KV Cache 传输、昇腾训练与亲和性、PyTorch/ORT/llama.cpp/KML CPU 推理、TensorFlow CPU 推理、Ray Data |
| `kpbot-benchmark-methodology` | benchmark-methodology | 基准方法论域全部子领域插件：重放压测与相位隔离基建（LOCOMO 黄金卷/拓扑/seed/统计设计与 EAT 评测封装）、Benchmark 多轮波动归因、算子业务验证与跨架构精度一致性 |
| `kpbot-bigdata-stream` | bigdata-stream | 大数据与流处理域全部子领域插件：Flink+GlutenFlink 环境检查、安装构建与切栈、Nexmark 吞吐基准、Flink Native 向量化算子与语义校验、Spark/Gluten/Velox 列式 SQL 算子与 Shuffle、Kafka、搜推 SRA DAG |
| `kpbot-compression-codec` | compression-codec | 压缩编解码域全部子领域插件：模型张量与熵编码压缩（OpenZL / ZipNN / FP8）、通用压缩与校验（ISA-L CRC32/igzip、LZ4） |
| `kpbot-concurrency-runtime` | concurrency-runtime | 并发运行时域全部子领域插件：libco AArch64 协程上下文切换与共享栈拷贝优化、Meta Folly Future/Promise 异步链路性能优化 |
| `kpbot-database-storage` | database-storage | 数据库与存储域全部子领域插件：MySQL、MariaDB、OceanBase、PostgreSQL、pgGraph、NebulaGraph、RocksDB、Redis/Kvrocks、Ceph、3FS/Lustre、ClickHouse/Doris |
| `kpbot-microservice` | microservice | 微服务与数据面域全部子领域插件：CloudWeGo Kitex RPC 框架调优、Nginx 分级性能调优与鲲鹏加速、Go 运行时/编译器与 Sonic 序列化优化、DPDK 数据面调优与转发热路径代码优化 |
| `kpbot-profiling-observability` | profiling-observability | Profiling 采集与分析域全部子领域插件：昇腾 NPU 采集与基础 trace 解析、前后对比与专项 diff、设备空闲（Free）窗口归因、五类专项瓶颈定位，以及宿主机线程热点/指令混合与集群遥测采集 |
| `kpbot-simd-codegen` | simd-codegen | 向量化与代码生成域全部子领域插件：通用循环与 SIMD/汇编优化、GEMM/SME 微内核与算子代码生成、列存/序列化与字符串格式 SIMD 加速、媒体算子/哈希表与定时器热路径优化 |
| `kpbot-vectordb-ann` | vectordb-ann | 向量数据库与向量检索域全部子领域插件：通用 CP0–CP7 编排与实验/UT-ST 方法、Faiss、DiskANN、Milvus 以及 pgvector / OpenViking / VSAG 引擎部署与优化 |
| `kpbot-tools` | tools | KPBot 跨领域通用工具全部插件：采样/eBPF/语言剖析/系统画像/代码仓视图/实验纪律/A-B 基准与取证/ARM64 微架构/通用优化模式 |
