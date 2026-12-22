# code-optimizer

鲲鹏/ARM 代码优化插件 — 自动化 C/C++ 性能分析与优化 Pipeline。

同时支持 **Claude Code**、**OpenCode**、**Codex**、**DSH** 等 AI 编码工具，并支持通过 `--plugins` 按需只装核心流水线与目标子领域插件。

## 概述

`code-optimizer` 核心包（自身公开描述约 3.7k tokens，默认随装 `kpbot-simd-loop-vec`、`kpbot-tools-profiling`、`kpbot-tools-microarch`、`kpbot-tools-async`）提供覆盖从热点分析到代码优化完整 Pipeline 的核心能力，并可按需组合各专项子领域插件（完整清单见 [`catalog/README.md`](../../catalog/README.md) 所述的派生清单与 [`domain-plugins.md`](../../skills/workflows/kpbot-code-optimizer/references/domain-plugins.md)）：

- **性能分析**: 热点分析、火焰图解析、Top-down 分析、SPE 分析、寄存器压力与调用上下文分析
- **优化决策**: 意图解析、任务分解、优化策略决策、架构分析
- **通用循环与代码优化**（随装 `kpbot-simd-loop-vec`）: NEON/SVE/SME 向量化、汇编优化、循环展开、分支消除、操作融合、预取优化、访存优化、精度变换与特例快路径
- **平台支持与 ARM 指令**: Kunpeng-0xd01/0xd03/0xd06 微架构知识库、型号级 PMU 事件修正映射与 ARM 指令集查询（Base/SVE/NEON/SME，1527+ 条指令）
- **质量保障**: 对抗性审查、优化验证、修复代码、技能演化
- **按需组合的子领域专项插件**: 向量检索（`kpbot-vectordb-*`）、TF / PyTorch / ORT 推理优化（`kpbot-ai-tensorflow` / `kpbot-ai-pytorch-ort`）、CubeSandbox 创建路径（`kpbot-agentic-cubesandbox`）、Agent 记忆图后端（`kpbot-memory-graph`）、GEMM/代码生成与序列化格式（`kpbot-simd-gemm-codegen` / `kpbot-simd-data-formats` / `kpbot-simd-media-containers`）等

## 诊断反馈流程

通用优化编排新增 **DesignExperiment（假设与实验设计）** 和 **ValidateExperiment（执行实验与反馈）** 两个模板阶段，沿用现有编排和叶子技能。

```mermaid
flowchart LR
    A[热点分析] --> D[DesignExperiment]
    D --> V[ValidateExperiment]
    V -->|证据不足| D
    V -->|假设被反驳| A
    V -->|证据支持| O[优化决策]
    O --> R[对抗审查与修改]
    R --> T[完整验证]
    T -->|实现错误| F[FixCode]
    F --> T
    T -->|性能未达标| V
    T -->|正确性与系统验收通过| E[交付]
```

Agent 在目标环境执行实验并保存原始证据；局部性能结果与最终项目验收分开判断。目标不可用时返回 `awaiting_target_evidence`。

| 验收层次 | 当前状态 |
| --- | --- |
| 本机逻辑与安装测试 | 已通过：30 个顶层测试、两平台各 28 个安装产物测试、8 项既有安装检查 |
| 用户真实历史回放 | pending：尚未提供案例；逻辑 fixture 不算历史回放结果 |
| 鲲鹏实测结果 | pending：尚未提供目标机器及真实实验，尚未完成整体验收 |

复现命令、逐轮揭示证据的方法及真实目标验收清单见 [反馈回放指引](feedback-replay.md)。

## 安装

> 跨平台完整安装矩阵（含 **AI Install-Agent 自动安装协议**、`kpbot install` CLI、[Codex](../platforms/codex.md)、[DSH](../platforms/dsh.md)、Windows PowerShell、离线部署及存量 `requested_plugins` 增量并集追加）统一见仓库根 [`INSTALL.md`](../../INSTALL.md)。卸载受管安装集可执行 `kpbot uninstall <project|global> <platform>`。

### OpenCode

```bash
# 克隆 KPBot 仓库
git clone https://gitcode.com/openeuler/KPBot.git

# 安装到你的项目（全量，或通过 --plugins 只装 code-optimizer 核心闭包与目标专项插件）
cd /path/to/your-c-project
/path/to/KPBot/install.sh project opencode
# 按需安装示例：只装 code-optimizer 核心流水线（自动随装 kpbot-simd-loop-vec 等依赖）
/path/to/KPBot/install.sh project opencode --plugins code-optimizer
/path/to/KPBot/install.sh project opencode --list-plugins

# 启动
opencode
```

安装后 `install.sh` 会自动：
1. 将适用于 OpenCode 的技能安装到 `.opencode/skills/`
2. 生成 `AGENTS.md` 系统提示词（若仓库根存在 `CLAUDE.md`，不存在则跳过）

验证安装：

```bash
opencode debug skill | grep optimize   # 确认 skills 已注册
```

### Claude Code

```bash
# 方式一：通过 marketplace 原生安装（直接读取 .claude-plugin/marketplace.json）
claude plugins marketplace add https://gitcode.com/openeuler/KPBot.git
claude plugins install code-optimizer@kpbot-marketplace

# 方式二：本地 --plugin-dir 会话加载（从 catalog 构建自包含插件目录，不入库）
python3 /path/to/KPBot/tools/build_claude_plugins.py --bundle /path/to/KPBot/dist/claude --package code-optimizer
claude --plugin-dir /path/to/KPBot/dist/claude/code-optimizer
```

安装后，Claude Code 会根据上下文自动激活相关 skills。

## 技能分类

### 领域分组

`code-optimizer` 的主源技能已按 [仓库结构与技能规范](../governance/repo-structure.md) 归入 `skills/domains/<domain>/`、`skills/workflows/` 与 `skills/tools/`，每个领域目录带 `DOMAIN.md`（范围、成员登记、域内路由、reviewer）。安装器依据 `catalog/skills.json` 一律展开为 `<tool>/skills/<skill>/`，Claude Code 与 OpenCode 侧的可见性保持一致。

| 领域 / 工具集 | 目录 | 范围 | 当前成员与插件形态 |
|---|---|---|---|
| AI 推理与训练运行时 | [`domains/ai-runtime/`](../../skills/domains/ai-runtime/DOMAIN.md) | vLLM、昇腾 PD/训练、KV cache、PyTorch/ORT、TensorFlow、Ray Data | 102 个技能（拆为 8 个子领域插件，整域 `kpbot-ai-runtime`），成员表见该领域文档 |
| 存储与数据库 | [`domains/database-storage/`](../../skills/domains/database-storage/DOMAIN.md) | 块层 / 文件系统 / NVMe / 分布式存储与 MySQL / PostgreSQL / Nebula / OceanBase / RocksDB / Redis 等 | 72 个技能（拆为 11 个子领域插件，整域 `kpbot-database-storage`），成员表见该领域文档 |
| Agentic Infra | [`domains/agentic-infra/`](../../skills/domains/agentic-infra/DOMAIN.md) | microVM 沙箱（CubeSandbox）与 AgentENV 的创建路径与压测 | 63 个技能（拆为 3 个子领域插件，整域 `kpbot-agentic-infra`），成员表见该领域文档 |
| 大数据与流处理（含 SRA） | [`domains/bigdata-stream/`](../../skills/domains/bigdata-stream/DOMAIN.md) | Spark / Flink + Velox、列存 SQL 执行算子、Kafka、搜推 DAG | 46 个技能（拆为 7 个子领域插件，整域 `kpbot-bigdata-stream`），成员表见该领域文档 |
| 性能剖析与可观测性 | [`domains/profiling-observability/`](../../skills/domains/profiling-observability/DOMAIN.md) | 昇腾 Profiling 采集/对比/空闲窗口/瓶颈定位与宿主机热点可观测性 | 41 个技能（拆为 5 个子领域插件，整域 `kpbot-profiling-observability`），成员表见该领域文档 |
| 向量数据库 / 检索 | [`domains/vectordb-ann/`](../../skills/domains/vectordb-ann/DOMAIN.md) | 向量数据库与向量检索（Faiss、DiskANN、Milvus、VSAG、pgvector、OpenViking） | 37 个技能（拆为 5 个子领域插件，整域 `kpbot-vectordb-ann`），成员表见该领域文档 |
| 向量化与代码生成 | [`domains/simd-codegen/`](../../skills/domains/simd-codegen/DOMAIN.md) | 通用循环与 NEON/SVE/SME 向量化、GEMM/SME 微内核与算子代码生成、列存/序列化与字符串 SIMD 加速、媒体算子与哈希表/定时器热路径优化 | 25 个技能（拆为 4 个子领域插件，整域 `kpbot-simd-codegen`，其中 `kpbot-simd-loop-vec` 作为 `code-optimizer` 默认依赖随装），成员表见该领域文档 |
| 微服务与数据面 | [`domains/microservice/`](../../skills/domains/microservice/DOMAIN.md) | Kitex、Nginx、Go / Sonic、DPDK 等服务进程与数据面性能 | 23 个技能（拆为 4 个子领域插件，整域 `kpbot-microservice`），成员表见该领域文档 |
| Agent 记忆系统 | [`domains/agent-memory/`](../../skills/domains/agent-memory/DOMAIN.md) | Agent 记忆系统、图数据库读路径、mem0、LOCOMO 基准 | 21 个技能（拆为 2 个子领域插件，整域 `kpbot-agent-memory`），成员表见该领域文档 |
| 基准方法论与精度 | [`domains/benchmark-methodology/`](../../skills/domains/benchmark-methodology/DOMAIN.md) | 重放压测与相位隔离基建、Benchmark 多轮波动归因、算子业务收益验证与跨架构精度一致性 | 14 个技能（拆为 3 个子领域插件，整域 `kpbot-benchmark-methodology`），成员表见该领域文档 |
| 并发与异步运行时 | [`domains/concurrency-runtime/`](../../skills/domains/concurrency-runtime/DOMAIN.md) | libco AArch64 协程上下文切换与共享栈拷贝优化、Meta Folly Future/Promise 异步链路性能优化 | 10 个技能（4 个公开技能与 6 个内部子技能拆为 2 个子领域插件，整域 `kpbot-concurrency-runtime`），成员表见该领域文档 |
| 压缩与编解码 | [`domains/compression-codec/`](../../skills/domains/compression-codec/DOMAIN.md) | OpenZL / ZipNN / FP8 模型与熵编码压缩、ISA-L CRC32/igzip 与 LZ4 通用编解码（另含 1 个 `app-tuner` 内部 UADK 卸载评估子技能） | 9 个技能（8 个公开技能拆为 2 个子领域插件，整域 `kpbot-compression-codec`，另 1 个随 `app-tuner` 发布），成员表见该领域文档 |
| 核心底座域（3 个） | [`compiler-toolchain/`](../../skills/domains/compiler-toolchain/DOMAIN.md) · [`knowledge-meta/`](../../skills/domains/knowledge-meta/DOMAIN.md) · [`os-system-tuning/`](../../skills/domains/os-system-tuning/DOMAIN.md) | 编译选项/PGO/覆盖率/Rust、ARM 指令与鲲鹏微架构知识库、系统调优底座 | 共 19 个领域目录技能，平铺保留在 `code-optimizer` / `app-tuner` / `common` 核心包中 |
| 跨领域共享工具 | [`skills/tools/`](../../skills/tools/README.md) | 采样剖析、eBPF、Top-down、交错 A/B、实验纪律、微架构、仓库视图与通用优化模式 | 94 个技能（84 个拆为 10 个 `kpbot-tools-*` 共享插件，整套 `kpbot-tools`；10 个豁免随核心包/`common` 发布） |

新增 skill 请登记在所属域的 `DOMAIN.md`，不要改本文件的技能总表，也不要改 `skills/workflows/kpbot-code-optimizer/SKILL.md` 的全局路由表——共享行会让并行 PR 必然冲突。

### 分析类 (Analysis)
| 技能 | 描述 |
|------|------|
| `analyze-hotspot` | 热点函数分析 |
| `analyze-architecture` | 代码架构分析 |
| `analyze-caller-context` | 调用上下文分析 |
| `analyze-testcase` | 测试用例分析 |
| `arm-spe-analysis` | ARM SPE (Statistical Profiling Extension) 分析 |
| `gcov-coverage-analysis` | gcov/lcov 覆盖率驱动的性能优化点识别（热点行/冷路径/循环画像/函数调用计数） |
| `register-pressure-analysis` | 寄存器压力分析 |
| `hot-library-version-gap` | 热点库版本差距核对(进程实际加载库与版本 vs 已知含优化的版本，只读诊断) |

### 优化类 (Optimization)
| 技能 | 描述 |
|------|------|
| [cubesandbox-agent-preconnect](../../skills/domains/agentic-infra/cubesandbox/cubesandbox-agent-preconnect/SKILL.md) | CubeSandbox Guest 预连接与连接/runtime 复用；自带实施、回退、验证协议和工具，不依赖其他 skill（随 `kpbot-agentic-cubesandbox` 插件发布） |
| `apply-optimization` | 应用优化方案 |
| `apply-generic-optimization` | 通用优化应用 |
| [cubesandbox-master-create-path](../../skills/domains/agentic-infra/cubesandbox/cubesandbox-master-create-path/SKILL.md) | 模板解析 TTL 缓存、同键查询合并与 best-effort spec 异步落库，附一致性、构建部署和独立复现工具；不依赖其他 skill（随 `kpbot-agentic-cubesandbox` 插件发布） |
| `apply-vectorization` | 向量化优化（NEON/SVE/SME，随默认依赖 `kpbot-simd-loop-vec` 安装） |
| `asm-optimization` | 汇编级优化 |
| `branch-elimination` | 分支消除 |
| `loop-unrolling` | 循环展开 |
| `operation-fusion` | 操作融合 |
| `prefetch-optimization` | 预取优化 |
| `memory-access-optimization` | 访存优化 |
| [cubesandbox-rootfs-shadow-pool](../../skills/domains/agentic-infra/cubesandbox/cubesandbox-rootfs-shadow-pool/SKILL.md) | rootfs 后台预派生、rename 领养与目录合并持久化，附混合构建、生命周期、容量和独立复现工具；不依赖其他 skill（随 `kpbot-agentic-cubesandbox` 插件发布） |
| `scalar-vector-hybrid` | 标量-向量混合优化 |
| `source-transform-autovec` | 源码变换辅助自动向量化 |
| `precision-transform` | 精度变换优化 |
| `special-case-optimization` | 特例优化 |
| `compiler-flag-tuning` | 编译选项调优 |

### 推理框架优化 (Inference)
| 技能 | 描述 |
|------|------|
| [`ort-kdnn-attention-opt`](../../skills/domains/ai-runtime/pytorch-ort-cpu/ort-kdnn-attention-opt/SKILL.md) | ONNX Runtime + KDNN 的 Attention/MHA 子图识别、融合内核、框架接入、正确性验证与 A/B 基准（所属插件：`kpbot-ai-pytorch-ort`） |
| [`tf-inference-opt`](../../skills/domains/ai-runtime/tensorflow/tf-inference-opt/SKILL.md) | TensorFlow CPU 推理与 Serving 的图优化、算子库接入、线程调度、序列化与构建调优（所属插件：`kpbot-ai-tensorflow`） |

两个技能共用 canonical 内容，全量安装时自动包含；使用 `--plugins` 按需安装时请显式追加 `kpbot-ai-pytorch-ort` 或 `kpbot-ai-tensorflow`（或整域 `kpbot-ai-runtime`）。
ORT 技能的模型扫描脚本依赖 Python `onnx` 包；A/B 脚本需已有的 ORT/KDNN benchmark 和模型，
从目标 ORT 源码根目录运行，或用 `REPO_ROOT` 指定该目录。技能内的源码相对路径指向待优化项目；
TF 历史报告中的绝对路径仅用于追溯原实验，不是 KPBot 的运行依赖。

这两个技能可独立调用，尚未接入通用代码优化流水线内部的策略路由。

### 向量数据库与向量检索

> 向量检索技能族已按 5 个子领域插件拆分发布（整域 bundle 为 `kpbot-vectordb-ann`）：通用路由与实验方法归属 `kpbot-vectordb-common`，Faiss 归属 `kpbot-vectordb-faiss`，DiskANN 归属 `kpbot-vectordb-diskann`，Milvus 归属 `kpbot-vectordb-milvus`，pgvector / VSAG / OpenViking 归属 `kpbot-vectordb-engines`。使用 `--plugins` 按需安装时请一并指定对应插件。

`kpbot-code-optimizer` 将检索优化任务交给 [`vector-search-optimize`](../../skills/domains/vectordb-ann/common/vector-search-optimize/SKILL.md)（`kpbot-vectordb-common`）。该入口定义一套 [通用 CP0–CP7](../../skills/domains/vectordb-ann/common/vector-search-optimize/references/cp0-cp7.md)，按实际库和执行层级路由。Faiss、DiskANN、pgvector 复用各自的角色、构建入口和实验状态。其他引擎和数据库服务层可直接使用通用流程。

#### Faiss

Faiss 专项由 [`faiss-optimize`](../../skills/domains/vectordb-ann/faiss/faiss-optimize/SKILL.md) 编排。

| 技能 | 职责 |
|------|------|
| `faiss-optimize` | CP0–CP7 编排、五角色交接与实验状态管理 |
| `faiss-source-analysis` / `faiss-algorithm-optimization` | 源码取证、算法路由与候选选择 |
| `faiss-build` / `faiss-benchmark-baseline` / `faiss-perf-profile` | 构建清单、冻结基线与性能采样 |
| `faiss-simd-optimization` | 根据实际后端与指令路径选择 SIMD 方案 |
| `faiss-sra-test` | 使用 sra_test 作为可选测试适配器 |
| `faiss-ivfpq-optimization` / `faiss-ivfpqfs-optimization` | IVFPQ 与 FastScan 的数据布局、热点和验证 |
| `faiss-hnsw-optimization` / `faiss-rabitq-optimization` / `faiss-turboquant-optimization` | HNSW、RaBitQ 与 TurboQuant 的算法专项指导 |
| `vector-experiment-methodology` / `vector-ut-st-validation` | 交错性能对照、正确性验证与报告契约 |

安装沿用现有 `install.sh`，同时注册五个 Faiss 角色。运行产物保存在独立目录；算法、版本、数据和资源限制由当前任务决定。

Faiss 技能族收在 [`vectordb-ann/faiss`](../../skills/domains/vectordb-ann/faiss/DOMAIN.md) 子领域下（“子域：Faiss 性能优化”一节，插件 `kpbot-vectordb-faiss`，自动依赖 `kpbot-vectordb-common`）；完整成员清单与路由见该 `DOMAIN.md`，此处不逐项重复。

#### DiskANN

DiskANN 专项由 [`diskann-optimize`](../../skills/domains/vectordb-ann/diskann/diskann-optimize/SKILL.md) 编排基线、候选实现和复验。安装器同时注册五个专业子 Agent。

| 技能 | 职责 |
|------|------|
| [`diskann-optimize`](../../skills/domains/vectordb-ann/diskann/diskann-optimize/SKILL.md) | CP0–CP7 编排和实验状态管理 |
| [`diskann-source-analysis`](../../skills/domains/vectordb-ann/diskann/diskann-source-analysis/SKILL.md) | 确认版本、索引后端、调用链和瓶颈 |
| [`diskann-benchmark-baseline`](../../skills/domains/vectordb-ann/diskann/diskann-benchmark-baseline/SKILL.md) | 冻结基线、运行原生基准和采样 |

三个技能复用 `vector-experiment-methodology` 与 `vector-ut-st-validation`。安装和运行方式见 [DiskANN 快速入门](../../skills/domains/vectordb-ann/diskann/diskann-optimize/references/quickstart.md)。

#### pgvector

pgvector 专项由 [`pgvector-optimize`](../../skills/domains/vectordb-ann/engines/pgvector-optimize/SKILL.md) 编排，覆盖 HNSW/IVFFlat 索引、vector / halfvec / bit / sparsevec 距离内核与精确最近邻。安装器同时注册五个专业子 Agent。

| 技能 | 职责 |
|------|------|
| [`pgvector-optimize`](../../skills/domains/vectordb-ann/engines/pgvector-optimize/SKILL.md) | CP0–CP7 编排、五角色交接与实验状态管理 |
| `pgvector-analyzer` / `pgvector-profiler` | 源码取证、性能采样与基线与复验证据 |
| `pgvector-candidate-planner` / `pgvector-implementer` / `pgvector-reviewer` | 候选计划、实现、构建测试与独立验收 |

状态契约 `kpbot-pgvector-opt-run.v1` 由 `init_run` / `validate_state` / `validate_handoff` 校验。复用 `vector-experiment-methodology` 与 `vector-ut-st-validation`，初始化与运行方式见 [pgvector 快速入门](../../skills/domains/vectordb-ann/engines/pgvector-optimize/references/quickstart.md)。

### 向量数据库 (Vector DB)
| 技能 | 描述 |
|------|------|
| `vector-db-optimization-migration` | 向量数据库/检索库跨版本优化迁移（引擎中立流程、Faiss/DiskANN 按需路由、资产分型、分层 patch、G0–G5 等价性门禁、同窗 ABBA；所属插件：`kpbot-vectordb-common`） |

### Agent 记忆系统与图数据库 (Memory / Graph DB)

> 以下 18 个领域技能已随 `kpbot-memory-graph` 子领域插件发布（2 个 LLM 调用录制回放缓存工具随其硬依赖 `kpbot-tools-ab-bench` 一并安装），完整领域说明见 [`skills/domains/agent-memory/DOMAIN.md`](../../skills/domains/agent-memory/DOMAIN.md)。

| 技能 | 描述 |
|------|------|
| [`agent-memory-optimize`](../../skills/domains/agent-memory/graph-memory/agent-memory-optimize/SKILL.md) | 编排入口：五阶段流程、职责边界与客户端运行时适配 |
| [`agent-memory-workload-freeze`](../../skills/domains/agent-memory/graph-memory/agent-memory-workload-freeze/SKILL.md) | 负载口径固化（写入/查询集、绑核、清库、预热、波动门限） |
| [`llm-call-replay-cache`](../../skills/tools/llm-call-replay-cache/SKILL.md) | 模型调用录制-回放缓存（record/replay/auto，含脚本与自测） |
| [`llm-cache-canonicalization`](../../skills/tools/llm-cache-canonicalization/SKILL.md) | 缓存 md5 定版、合并、漂移判定与跨机一致性 |
| [`agent-memory-bench-gate`](../../skills/domains/agent-memory/graph-memory/agent-memory-bench-gate/SKILL.md) | 门禁：0 miss + 图规模校验和 + 结果指纹等价 |
| [`agent-memory-cost-attribution`](../../skills/domains/agent-memory/graph-memory/agent-memory-cost-attribution/SKILL.md) | 框架/驱动/服务端三段归因与封闭轴声明 |
| [`agent-memory-read-scale-curve`](../../skills/domains/agent-memory/graph-memory/agent-memory-read-scale-curve/SKILL.md) | 读路径扩展曲线与容量模型（副本数 ↔ 核预算） |
| [`agent-memory-topdown-analysis`](../../skills/domains/agent-memory/graph-memory/agent-memory-topdown-analysis/SKILL.md) | 客户端 top-down（L1/L2/L3）与四象限判读 |
| [`agent-memory-cache-miss-analysis`](../../skills/domains/agent-memory/graph-memory/agent-memory-cache-miss-analysis/SKILL.md) | 跨级与指令侧缓存缺失率（含平台口径差异） |
| [`graph-server-flamegraph`](../../skills/domains/agent-memory/graph-memory/graph-server-flamegraph/SKILL.md) | 服务端火焰图（JVM/Go/C++/Python）与三类热点占比 |
| [`agent-memory-bottleneck-classification`](../../skills/domains/agent-memory/graph-memory/agent-memory-bottleneck-classification/SKILL.md) | 瓶颈判定树、证据链与常见误判 |
| [`agent-memory-payload-slimming`](../../skills/domains/agent-memory/graph-memory/agent-memory-payload-slimming/SKILL.md) | L1 载荷瘦身：查询投影去掉不回传的大字段 |
| [`bolt-decode-offload`](../../skills/domains/agent-memory/graph-memory/bolt-decode-offload/SKILL.md) | L2 解码下沉：官方原生扩展替换纯 Python 反序列化 |
| [`temporal-hydration-offload`](../../skills/domains/agent-memory/graph-memory/temporal-hydration-offload/SKILL.md) | L3 水合下沉：类型转换挪到原生扩展并可控开关 |
| [`agent-memory-read-scaling`](../../skills/domains/agent-memory/graph-memory/agent-memory-read-scaling/SKILL.md) | L4 读路径多进程扩展与写入串行约束 |
| [`graph-store-readpath-patch`](../../skills/domains/agent-memory/graph-memory/graph-store-readpath-patch/SKILL.md) | L5 服务端读路径补丁（累积版本 + 产物 md5） |
| [`agent-memory-runtime-config`](../../skills/domains/agent-memory/graph-memory/agent-memory-runtime-config/SKILL.md) | L6 运行配置：绑核、连接池、JDK、预热 |
| [`agent-memory-retrieval-recipe`](../../skills/domains/agent-memory/graph-memory/agent-memory-retrieval-recipe/SKILL.md) | L7 检索配方：候选倍数、多路召回、rerank |
| [`agent-memory-bench-matrix`](../../skills/domains/agent-memory/graph-memory/agent-memory-bench-matrix/SKILL.md) | 8 组矩阵复测、phase 判据与有效批次规则 |
| [`agent-memory-negative-results`](../../skills/domains/agent-memory/graph-memory/agent-memory-negative-results/SKILL.md) | 负结果台账：结构性无效、反转与测量陷阱 |

服务端优化对象是 Neo4j 等图数据库的读路径与存储解码，不是向量索引库内部算法：索引库（Faiss/DiskANN/VSAG）内部优化仍走上面的向量检索入口。

### 媒体库优化 (Media)
| 技能 | 描述 |
|------|------|
| [`multimedia-code-optimizer`](../../skills/domains/simd-codegen/media-containers/multimedia-code-optimizer/SKILL.md) | 面向 Linux AArch64 的媒体计算密集型代码优化，结合领域优化知识与微架构性能建模，改进关键代码片段的实现，提供统一成本评估、独立正确性验证与代码集成能力（所属插件：`kpbot-simd-media-containers`）。 |

支持指定函数、循环或局部代码片段优化，也可依据已有 Top-down／perf 报告确定优化目标。当前适配 Claude Code（按需安装时传入 `--plugins kpbot-simd-media-containers`；OpenCode / Codex / DSH / Trae 暂未包含该技能，已在包清单 `exclude` 中排除），可直接调用，或从 `kpbot-code-optimizer` 的“媒体库优化”进入。

### Pipeline 类 (Workflow)

> `cubesandbox-create-optimize` 已归入 [Agentic Infra 域](../../skills/domains/agentic-infra/DOMAIN.md)，成员与职责见该域 `DOMAIN.md`。
| 技能 | 描述 |
|------|------|
| `kpbot-code-optimizer` | 优化 Pipeline 编排 |
| `kpbot-code-optimizer-workflow` | 优化 Pipeline 工作流 |
| `drive-claude-optimize-pipeline` | 驱动 Claude 执行优化 Pipeline |
| `batch-drive-optimize-pipeline` | 批量驱动优化 Pipeline |
| `interactive-optimizer` | 交互式优化器 |
| `parse-intent` | 意图解析 |
| `decompose-tasks` | 任务分解 |
| `decide-optimization` | 优化策略决策 |
| `gather-context` | 上下文收集 |
| `prepare-project` | 项目准备 |

### 平台知识 (Platform)
| 技能 | 描述 |
|------|------|
| `kunpeng-microarch` | Kunpeng-0xd01/0xd03/0xd06 微架构知识库 |
| `arm-instructions-query` | ARM 指令集查询工具 |
| `kunpeng-pmu-event-remap` | 鲲鹏型号级 PMU 事件修正映射（修正事件/编码与配套公式，已收录 Kunpeng-920B L1i cache miss 口径） |

### 质量保障 (Quality)
| 技能 | 描述 |
|------|------|
| `verify-optimization` | 优化验证 |
| `adversarial-review` | 对抗性审查 |
| `fix-code` | 代码修复 |
| `evolve-skill` | 技能演化 |

### TF 推理优化 (TF Inference)

> 以下 OpenCode 专项执行技能随 `kpbot-ai-tensorflow` 子领域插件发布（按需安装时传入 `--plugins kpbot-ai-tensorflow`）。

| 技能 | 描述 |
|------|------|
| `tf-inference-optimizer` | TF 推理优化统一工作流（主入口） |
| `tf-env-verify` | 环境验证 |
| `tf-profile-collector` | 多维 profiling（静态图/trace/perf） |
| `tf-graph-optimize` | 图优化（remapper/rewriter） |
| `tf-kernel-optimize` | 自定义 fused kernel |
| `tf-result-verify` | 结果验证与归因 |
| `tf-benchmark` | 端到端基准测试 |

## 使用方式

### 在 OpenCode 中

安装后直接在 OpenCode 中用自然语言描述优化需求：

```
> 帮我优化 src/math/matrix.c 中的 matmul 函数，目标平台 Kunpeng-0xd01
```

```
> 用 NEON 指令向量化这个求和循环
```

```
> 查询 vmlaq_f32 和 vfmaq_f32 的区别
```

主要入口（自然语言描述需求，底层自动调用对应技能）：

| 场景 | 告诉 OpenCode | 底层技能 |
|------|-------------|---------|
| 完整优化流程 | "帮我优化这个项目的性能" | `kpbot-code-optimizer` |
| 逐函数交互优化 | "逐函数分析并优化这个模块" | `interactive-optimizer` |
| 查 ARM 指令 | "查询 vaddq_f32 的用法" | `arm-instructions-query` |
| SPE 采样分析 | "用 ARM SPE 分析缓存 miss" | `arm-spe-analysis` |
| TF 推理优化 | "帮我优化这个 TF 模型的推理性能" | `tf-inference-optimizer`（需安装 `kpbot-ai-tensorflow`） |

### 在 Claude Code 中

安装后，Claude Code 会根据上下文自动激活相关 skills。

## 支持平台

- Kunpeng-0xd01
- Kunpeng-0xd03
- Kunpeng-0xd06
- 通用 AArch64 平台

## License

[Mulan PSL v2](../../LICENSE)
