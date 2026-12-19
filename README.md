# KPBot

[![License: Mulan PSL v2](https://img.shields.io/badge/License-Mulan%20PSL%20v2-blue.svg)](LICENSE)
[![Scenarios: 18](https://img.shields.io/badge/Scenarios-18-brightgreen.svg)](#optimization-scenarios)

面向鲲鹏/ARM 生态的性能优化Agent，为 Claude Code、OpenCode、Codex 和 DSH 提供专业的性能分析与优化插件。





## 🎯 优化场景

**app-tuner** 在不修改业务源码的前提下，通过系统与 OS 配置、运行环境、编译参数、性能库替换和应用参数进行调优；**code-optimizer** 通过修改源码优化算法、数据结构、算子和框架执行路径。两者可以围绕同一业务场景协同使用。

当前按下表业务场景去重统计，共覆盖 **18 类场景**；场景数不等同于 SKILL 数，具体模型、硬件与验证范围以链接中的说明为准。

<!-- 增删场景时同步更新顶部 Scenarios 徽章及上方场景数。 -->

| 优化场景 | 场景优化简介 |
|----------|--------------|
| [Qwen2.5-1.5B 模型 @ 鲲鹏 + 昇腾 vLLM 推理](skills/domains/os-system-tuning/application-config-optimization/references/ascend-vllm-config.md) | **app-tuner**：围绕 vLLM-Ascend 推理吞吐与首 Token 延迟，调整 Host 线程、CPU/NUMA 亲和性、任务队列、内存分配及 KV cache/batch 配置。 |
| [DeepSeek-V4 debug 模型 @ ARM Host + 昇腾 torchtitan-npu 训练](skills/domains/os-system-tuning/application-config-optimization/references/ascend-torchtitan-training-config.md) | **app-tuner**：面向训练 Host 瓶颈，结合绑核、分配器选型、编译与 wheel 打包，调优 optimizer swap、activation checkpoint 和 FSDP 配置；已有案例为 307M 参数 debug 模型。 |
| [TensorFlow CPU 推理 / Serving @ 鲲鹏](skills/domains/ai-runtime/tensorflow/tf-inference-optimizer/SKILL.md) | **kpbot-ai-tensorflow**：通过图与运行时 profiling 定位瓶颈，进行图重写、算子融合、自定义 fused kernel 和性能库接入，并验证端到端吞吐与延迟。 |
| [ONNX Runtime Attention / MHA @ 鲲鹏 + KDNN](skills/domains/ai-runtime/pytorch-ort-cpu/ort-kdnn-attention-opt/SKILL.md) | **kpbot-ai-pytorch-ort**：识别 Attention/MHA 子图，实施融合内核与 ORT 框架接入，配套模型扫描、正确性验证和 A/B 基准。 |
| [llama.cpp Embedding 推理 @ 鲲鹏 CPU](skills/domains/ai-runtime/pytorch-ort-cpu/kunpeng-llama-cpp-tuning/SKILL.md) | **kpbot-ai-pytorch-ort**：优化 llama.cpp/ggml 的 CPU 后端路由、权重转换缓存和点积实现，按短、中、长输入验证 Embedding 精度与延迟。 |
| [GEMM / BRGEMM 框架集成 @ 鲲鹏](skills/domains/simd-codegen/gemm-codegen/brgemm-optimization/SKILL.md) | **kpbot-simd-gemm-codegen**：面向 oneDNN adapter、ONNX Runtime EP 与自研 runtime，优化 PackB/PrePack、blocked layout、scratch、parallel-K、分块和 primitive cache。 |
| [PyTorch Embedding lookup @ ARM CPU](skills/domains/ai-runtime/pytorch-ort-cpu/parallel-unique-pytorch/SKILL.md) | **kpbot-ai-pytorch-ort**：针对 raw_id → unique → hashmap → gather 链路，使用并行排序与 OpenMP 优化 Host 侧去重，并注册兼容 `torch.compile` 的自定义算子。 |
| [向量数据库与向量检索](skills/domains/vectordb-ann/common/vector-search-optimize/SKILL.md) | **kpbot-vectordb-common**：使用通用 CP0–CP7 执行环境调查、基线、候选优化与复验，并按目标路由到 Faiss 或 DiskANN 专项工作流。 |
| [Agent 记忆系统 / 图数据库后端 @ 鲲鹏 / x86_64](skills/domains/agent-memory/graph-memory/agent-memory-optimize/SKILL.md) | **kpbot-memory-graph**：以 LLM 缓存回放冻结确定性负载，把 ingest/search 耗时拆成客户端、驱动、服务端三段，再按 top-down 与缓存缺失率建模，分层实施载荷瘦身、解码下沉、读路径多副本扩展与服务端解码快路径；要求缓存 0 未命中 + 图规模校验和 + 结果等价，负结果入台账。 |
| [哈希表与特征 / KV 查表 @ 鲲鹏](skills/domains/simd-codegen/media-containers/hashmap-optimization/SKILL.md) | **kpbot-simd-media-containers**：从查询链路与负载特征出发，区分计算、带宽和延迟瓶颈，通过数据布局与查询实现等改动优化查表热点。 |
| [MySQL / InnoDB OLTP @ 鲲鹏](skills/domains/database-storage/mysql/database-workload-analysis/SKILL.md) | **app-tuner**：结合 sysbench 与数据库内部指标，调优 NUMA/IRQ 亲和性、buffer pool、线程与表缓存、OS 参数及 PGO 编译配置。 |
| [Spark / Flink 大数据处理 @ ARM](skills/domains/os-system-tuning/application-config-optimization/references/bigdata-playbook.md) | **app-tuner**：根据物理机或容器的 CPU、内存配额，调整 executor、TaskManager、并行度、内存与框架参数，并结合性能库选型优化运行环境。 |
| [DPDK 应用 @ 鲲鹏 / ARM](skills/domains/microservice/dpdk/kptools-dpdk-tuning/SKILL.md) | **kpbot-ms-dpdk**（调优层）：DPDK 应用性能调优双模式 — 现象驱动的分层诊断（PPS/时延/丢包/启动内存排查树）与硬件+场景驱动的分层配置建议（BIOS/内核/EAL/mbuf 内存池/PMD 网卡/功耗低时延）；不修改业务源码，改码需求移交同插件 dpdk-optimization。 |
| [DPDK 数据面转发代码 @ 鲲鹏 / ARM](skills/domains/microservice/dpdk/dpdk-optimization/SKILL.md) | **kpbot-ms-dpdk**（代码层）：DPDK 业务热路径代码五阶段优化 — 线速预算与基线冻结、worker 核 PMU 瓶颈建模（compute/访存延迟/带宽/同步四类）、分层代码杠杆（双循环预取、per-lcore 布局、查表解析、无锁统计、mbuf 复用）与交错 A/B 验证；配置层联动同插件 kptools-dpdk-tuning。 |
| [通用服务器应用与 Java 服务 @ 鲲鹏](docs/app-tuner/README.md) | **app-tuner**：使用 DevKit、nmon、进程与网络采集定位 CPU、内存、I/O 和网络瓶颈，调优 BIOS、OS、NUMA、网卡队列、编译参数与性能库。 |
| [分配路径 @ 鲲鹏 / ARM](skills/tools/allocation-path-optimization/SKILL.md) | **kpbot-tools-opt-patterns**：针对"每操作都在申请/释放"的热点，用每操作申请字节、峰值活字节与分配器对照实验定位成本，把仅元数据对象的分配下限改为精确申请，并识别抖动、成对释放与内核回收（brk/trim/页回收）成本；配分配计数探针做确定性核对。 |
| [热点路径机制开销 @ 鲲鹏 / ARM](skills/tools/hot-path-overhead-elimination/SKILL.md) | **kpbot-tools-opt-patterns**：针对"函数算法已足够短、成本来自调用与分派机制"的热点，用实测分布与反汇编证据消除调用边界开销、叶子入口栈帧、通用例程调用与无消费者的记账，并以 guard 完备性对照表约束 fallback。 |
| [C/C++ 性能库与热点代码 @ 鲲鹏 / ARM](skills/workflows/kpbot-code-optimizer/SKILL.md) | **code-optimizer**（默认携带 `kpbot-simd-loop-vec`）：覆盖 NEON/SVE/SME 向量化、循环展开、分支消除、操作融合、预取、访存布局、精度变换与汇编优化；部分知识型 SKILL 已扩展 Rust 支持。 |

> 已按领域归并的 skill 不再在本表逐条列出，其成员、收益与域内路由见对应域目录的 `DOMAIN.md`：
> [ai-runtime](skills/domains/ai-runtime/DOMAIN.md) · [database-storage](skills/domains/database-storage/DOMAIN.md) · [bigdata-stream](skills/domains/bigdata-stream/DOMAIN.md) ·
> [profiling-observability](skills/domains/profiling-observability/DOMAIN.md) · [vectordb-ann](skills/domains/vectordb-ann/DOMAIN.md) · [microservice](skills/domains/microservice/DOMAIN.md) ·
> [simd-codegen](skills/domains/simd-codegen/DOMAIN.md) · [agentic-infra](skills/domains/agentic-infra/DOMAIN.md) · [benchmark-methodology](skills/domains/benchmark-methodology/DOMAIN.md) ·
> [agent-memory](skills/domains/agent-memory/DOMAIN.md) · [compression-codec](skills/domains/compression-codec/DOMAIN.md) · [concurrency-runtime](skills/domains/concurrency-runtime/DOMAIN.md)。本表因此只在**场景层**变更时才需要改动，避免每个新 skill 都来抢同一张表。

## 🧩 插件列表

KPBot 在 `catalog/packages.json` 中共登记 **87 个可安装插件包**（**74 个轻量功能插件** + **13 个整域 / 整套聚合 bundle**；其中 `.claude-plugin/marketplace.json` 按 `claude` 平台过滤收录 **85 个**，不含 Codex 专属 `common` 与 OpenCode 专属 `kunpeng-knowledge`）：不带 `--plugins` 时默认安装目标平台全部适用技能；使用 `--plugins <name>` 或 Claude Code Marketplace 时可按需只装目标子领域插件及其依赖闭包，除在 `domain.yaml` 显式登记 `size_exception` 的 `kpbot-agentic-cubesandbox`（约 4.9k tokens）外，单插件描述均控制在 **< 4k tokens** 以内。

### 核心工作流与独立插件

| 插件 | 类别 | 描述 |
|------|------|------|
| **[code-optimizer](docs/code-optimizer/README.md)** | performance | 鲲鹏/ARM 代码优化核心流水线（自身约 3.7k tokens，默认随装 `kpbot-simd-loop-vec`、`kpbot-tools-profiling`、`kpbot-tools-microarch`、`kpbot-tools-async`），并按需路由至各子领域专项插件 |
| **[app-tuner](docs/app-tuner/README.md)** | performance | 应用级调优核心流水线（自身约 1.2k tokens，默认随装 `kpbot-tools-profiling`），覆盖 BIOS/OS/网络/亲和性/编译与性能库选型并按需路由至各领域插件 |
| **[common](skills/packages/common/.claude-plugin/plugin.json)** | — | Codex 专属共享基础技能包（版本跟踪、工作流日志与报告查询等通用基础技能；不入 Claude Code Marketplace，无 Marketplace 类别） |
| **[openwiki-sync](skills/public/openwiki-sync/)** | documentation | OpenWiki 代码仓文档生成与同步 — 独立 wiki 仓托管 + commit 级联动更新 + 关联恢复，支持 GitCode/Gitee/GitHub |
| **[kunpeng-knowledge](skills/public/kunpeng-knowledge/skills/kunpeng-knowledge/SKILL.md)** | — | 鲲鹏知识库只读查询 — 搜索 Wiki、读取页面并返回来源；OpenCode 专属（通过 WeKnora 账号授权；不入 Claude Code Marketplace，无 Marketplace 类别） |
| **[memoryhub](skills/public/memoryhub/skills/memoryhub/SKILL.md)** | memory | MemoryHub 经验记忆检索与沉淀插件 |
| **[kpbot-pr-maintainer](skills/public/kpbot-pr-maintainer/skills/kpbot-pr-maintainer/SKILL.md)** | development | KPBot PR 维护与治理辅助插件 |
| **[kpbot-skill-quality-review](skills/public/kpbot-skill-quality-review/skills/kpbot-skill-quality-review/SKILL.md)** | development | KPBot 技能静态质量评审插件 |

### 12 个子领域插件族与跨领域共享工具插件

| 领域 / 工具集 | 整域 / 整套 Bundle | 子插件数 | 代表子插件与涵盖范围 |
|---|---|---:|---|
| [database-storage](skills/domains/database-storage/DOMAIN.md) | `kpbot-database-storage` | 11 | `kpbot-db-mysql`、`kpbot-db-postgresql`、`kpbot-db-rocksdb`、`kpbot-db-redis`、`kpbot-storage-ceph`、`kpbot-storage-parallel-fs`、`kpbot-db-olap` 等数据库与分布式存储 |
| [ai-runtime](skills/domains/ai-runtime/DOMAIN.md) | `kpbot-ai-runtime` | 8 | `kpbot-ai-vllm-serving`、`kpbot-ai-vllm-tpsplit`、`kpbot-ai-ascend-pd`、`kpbot-ai-kv-cache`、`kpbot-ai-ascend-training`、`kpbot-ai-pytorch-ort`、`kpbot-ai-tensorflow`、`kpbot-ai-ray-data` |
| [bigdata-stream](skills/domains/bigdata-stream/DOMAIN.md) | `kpbot-bigdata-stream` | 7 | `kpbot-bigdata-flink-velox-env`、`kpbot-bigdata-flink-velox-install`、`kpbot-bigdata-flink-nexmark`、`kpbot-bigdata-flink-native`、`kpbot-bigdata-columnar-sql`、`kpbot-bigdata-kafka`、`kpbot-bigdata-sra` |
| [profiling-observability](skills/domains/profiling-observability/DOMAIN.md) | `kpbot-profiling-observability` | 5 | `kpbot-prof-ascend-core`、`kpbot-prof-ascend-compare`、`kpbot-prof-ascend-free`、`kpbot-prof-ascend-bottleneck`、`kpbot-prof-host-observability` |
| [vectordb-ann](skills/domains/vectordb-ann/DOMAIN.md) | `kpbot-vectordb-ann` | 5 | `kpbot-vectordb-common`、`kpbot-vectordb-faiss`、`kpbot-vectordb-diskann`、`kpbot-vectordb-milvus`、`kpbot-vectordb-engines` |
| [microservice](skills/domains/microservice/DOMAIN.md) | `kpbot-microservice` | 4 | `kpbot-ms-kitex`、`kpbot-ms-nginx`、`kpbot-ms-golang`、`kpbot-ms-dpdk` |
| [simd-codegen](skills/domains/simd-codegen/DOMAIN.md) | `kpbot-simd-codegen` | 4 | `kpbot-simd-loop-vec`、`kpbot-simd-gemm-codegen`、`kpbot-simd-data-formats`、`kpbot-simd-media-containers` |
| [agentic-infra](skills/domains/agentic-infra/DOMAIN.md) | `kpbot-agentic-infra` | 3 | `kpbot-agentic-agentenv`、`kpbot-agentic-agbench`、`kpbot-agentic-cubesandbox` |
| [benchmark-methodology](skills/domains/benchmark-methodology/DOMAIN.md) | `kpbot-benchmark-methodology` | 3 | `kpbot-bench-replay-harness`、`kpbot-bench-variance-attribution`、`kpbot-bench-kernel-precision` |
| [agent-memory](skills/domains/agent-memory/DOMAIN.md) | `kpbot-agent-memory` | 2 | `kpbot-memory-graph`、`kpbot-memory-mem0` |
| [compression-codec](skills/domains/compression-codec/DOMAIN.md) | `kpbot-compression-codec` | 2 | `kpbot-codec-model-entropy`、`kpbot-codec-general` |
| [concurrency-runtime](skills/domains/concurrency-runtime/DOMAIN.md) | `kpbot-concurrency-runtime` | 2 | `kpbot-concurrency-libco`、`kpbot-concurrency-folly` |
| [skills/tools/](skills/tools/README.md) | `kpbot-tools` | 10 | `kpbot-tools-profiling`、`kpbot-tools-ebpf`、`kpbot-tools-sysperf`、`kpbot-tools-ab-bench`、`kpbot-tools-opt-discipline`、`kpbot-tools-microarch`、`kpbot-tools-repo-view`、`kpbot-tools-opt-patterns`、`kpbot-tools-runtime-profilers`、`kpbot-tools-async` |

### 即将推出

| 插件 | 类别 | 描述 |
|------|------|------|
| **system-profiler** | analysis | 系统 profiling — 系统级性能分析与瓶颈定位 |
| **x86-to-arm** | migration | x86 到 ARM 平台迁移 — 代码移植、指令映射、兼容性分析 |

---

## 📥 安装

KPBot 提供两种安装方式：npm 包（推荐，正式版本）和 git clone（开发者，获取最新 HEAD）。

### 方式一：npm 安装（推荐）

```bash
# 全局安装 CLI
npm install -g @kunpengbot/kpbot

# 安装 skills 到目标工具
kpbot install global opencode      # 全局安装到 OpenCode
kpbot install project codex        # 项目级安装到 Codex
kpbot install global codex         # 全局安装到 Codex
kpbot install project claude       # 项目级安装到 Claude Code
kpbot install project opencode /path/to/project  # 指定路径
kpbot list-plugins                 # 查看可用插件、技能数与依赖（可选 claude/opencode/codex/dsh）
kpbot install project claude --plugins kpbot-ai-vllm-serving  # 按需只装指定插件及依赖
```

安装后验证：
```bash
npm ls -g @kunpengbot/kpbot         # 确认版本
opencode debug skill | grep optimize  # 确认 skills 注册（OpenCode）
```

卸载：
```bash
kpbot uninstall global opencode
```

### 方式二：git clone（开发者，获取最新 HEAD）

从源码安装时，Linux 和 macOS 使用 `install.sh`，支持 Claude Code、OpenCode、Codex 和 DSH；Windows 原生 `install.ps1` 支持 Claude Code、OpenCode 和 DSH。Codex 的安装、卸载与 Windows 使用方式见 [Codex 指南](docs/codex.md)。

### 前置条件

```bash
git clone https://atomgit.com/openEuler/KPBot.git
# 已 clone 的仓库：cd KPBot && git pull
```

`install.sh` 对所有目标都要求 Python 3：catalog 选择、安装清单校验，以及 OpenCode 的平台渲染（安装期调用 `tools/render_skills.py`）都使用它。`install.ps1` 只有 OpenCode 目标需要 Python 3（同样用于平台渲染），Claude Code 与 DSH 目标不需要。Codex 入口与 DSH 各自的要求见对应章节。

### 用法

```bash
install.sh [level] [tool] [install_path] [--plugins <a,b,...>] [--list-plugins]
```

| 参数 | 可选值 | 默认值 | 说明 |
|------|--------|--------|------|
| `level` | `project` / `global` | `project` | 安装级别：项目级或全局级 |
| `tool` | `claude` / `opencode` / `codex` / `dsh` | `claude` | 目标 AI 编码工具（Codex 使用 Bash/Python 入口） |
| `install_path` | 任意路径 | 当前目录（项目级） | 项目根目录，或全局 DSH 安装目录 |
| `--plugins <a,b,...>` | 插件名（见 `--list-plugins`） | 全部插件 | 只安装所列插件及其依赖（Claude Code / OpenCode / Codex / DSH）；列表即完整安装集合，未列出的插件会被卸载 |
| `--list-plugins` | — | — | 列出目标工具可用的插件、技能数与依赖后退出 |

重领域按子领域拆成了可单独安装的插件与整域 bundle（如 [database-storage](skills/domains/database-storage/DOMAIN.md) 11 个子插件：`kpbot-db-mysql`、`kpbot-db-rocksdb`、`kpbot-storage-ceph` 等，整域 bundle `kpbot-database-storage`；[ai-runtime](skills/domains/ai-runtime/DOMAIN.md) 8 个子插件；[bigdata-stream](skills/domains/bigdata-stream/DOMAIN.md) 7 个子插件），跨领域通用工具也拆成了 10 个轻量共享插件（`kpbot-tools-profiling`、`kpbot-tools-ebpf`、`kpbot-tools-sysperf`、`kpbot-tools-ab-bench`、`kpbot-tools-opt-discipline`、`kpbot-tools-microarch`、`kpbot-tools-repo-view` 等，整套 bundle `kpbot-tools`）。只装需要的插件可以显著减少每次加载的技能 description，完整清单可通过 `--list-plugins` 或 `kpbot list-plugins` 查看；规则见 [仓库结构 §1.2](docs/repo-structure.md)。

### 安装示例

```bash
# 项目级安装（Claude Code，当前目录）
bash /path/to/KPBot/install.sh project claude

# 项目级安装（OpenCode，指定路径）
cd /path/to/your-c-project
bash /path/to/KPBot/install.sh project opencode

# 全局安装（Claude Code）
bash /path/to/KPBot/install.sh global claude

# 全局安装（OpenCode）
bash /path/to/KPBot/install.sh global opencode

# 只安装 MySQL、vLLM 推理服务或 Flink+Velox 子领域插件（依赖会一并安装）
bash /path/to/KPBot/install.sh project claude --plugins kpbot-db-mysql
bash /path/to/KPBot/install.sh project codex --plugins kpbot-ai-vllm-serving
bash /path/to/KPBot/install.sh project claude --plugins kpbot-bigdata-flink-velox-install

# 按需安装到 DSH
bash /path/to/KPBot/install.sh project dsh --plugins kpbot-ai-pytorch-ort

# 安装整个数据库与存储域
bash /path/to/KPBot/install.sh project opencode --plugins kpbot-database-storage

# 查看目标工具可用插件（支持 claude / opencode / codex / dsh）
bash /path/to/KPBot/install.sh project claude --list-plugins
```

### Windows PowerShell 安装

在 KPBot 仓库目录下，用 Windows PowerShell 5.1 或 PowerShell 7 运行。Claude Code 安装仅需 PowerShell。OpenCode 还需要 Python 3：安装时调用 `tools/render_skills.py` 做平台渲染，找不到可用的 `python3` / `python` 时安装会报错终止。DSH 还需要 Node.js 18 或更新版本，并先在仓库目录运行 `npm ci --ignore-scripts`。

Claude Code 和 OpenCode 的技能目录使用 Win32 扩展路径复制和清理，允许技能资源的绝对路径超过 260 个字符，无需修改系统的长路径设置。

```powershell
# 将 Claude Code 技能安装到指定项目
.\install.ps1 project claude 'C:\Work\My Project'

# 为当前用户安装 OpenCode 技能
.\install.ps1 global opencode

# 将 DSH 技能安装到指定项目（先安装 npm 依赖）
.\install.ps1 project dsh 'C:\Work\My Project'

# 按需安装指定子领域插件及依赖，或查看可用插件
.\install.ps1 project claude 'C:\Work\My Project' --plugins kpbot-db-mysql
.\install.ps1 global opencode --list-plugins
```

### 安装路径

| 工具 | 项目级 | 全局 |
|------|--------|------|
| Claude Code | `.claude/skills/` + `CLAUDE.md` | `~/.claude/skills/` + `~/.claude/CLAUDE.md` |
| OpenCode | `.opencode/skills/` + `AGENTS.md` | `~/.config/opencode/skills/` + `AGENTS.md` |
| Codex | `.agents/skills/` | `~/.agents/skills/` |
| DSH | `.dsh/skills/` | `$env:DSH_HOME/skills/` 或 `~/.dsh/skills/` |

PowerShell 入口在设置了 `XDG_CONFIG_HOME` 时，将 OpenCode 全局技能装到该目录下的 `opencode/skills/`。

### 安装脚本自动完成

1. **Skills 拷贝** — 将插件技能拷贝到目标工具的 skills 目录
    - Claude Code：拷贝各插件的 skills（claude 格式）；其中 code-optimizer 包含其全部技能（数量随仓库演进，以安装生成的 `kpbot-manifest.json` 为准）
    - OpenCode：先把主源拷贝到配置目录下的暂存目录，再由 `python3 tools/render_skills.py --installed-root <暂存目录> --platform opencode --skill <id> …` 就地渲染 `SKILL.md` 与 `agents/*.md`，最后按各插件 `opencode.exclude` 过滤；code-optimizer 跳过 3 个 claude-only skill，安装其余全部技能（数量以 `kpbot-manifest.json` 为准）
2. **配置文件** — 当仓库根目录存在 `CLAUDE.md` 时生成 `CLAUDE.md`（Claude Code）或 `AGENTS.md`（OpenCode）；不存在则跳过
3. **冲突处理** — 已有文件时支持覆盖/合并/跳过（全局模式交互选择）
4. **健康检查** — 验证安装完整性并生成 `kpbot-manifest.json`

Claude/OpenCode 安装的用户技能保留范围：新版生成的清单只记录 KPBot 管理的技能。
旧版曾把用户自建目录一并写入清单，缺少归属信息；首次升级安装或卸载时，旧清单中名称合规的用户技能
仍会按清单清理。升级前请备份安装目录并核对旧清单；如包含误记的用户技能，备份后移除
`<配置目录>/kpbot-manifest.json` 再重装。名称含空格、中文等不合规条目会停止操作并给出具体恢复提示，
不会自动删除清单。与当前 KPBot 技能同名的目录仍会被重装替换。

### 验证安装

```bash
# OpenCode
opencode debug skill | grep optimize   # 确认 skills 已注册

# Claude Code
# 启动 claude 后，skills 会根据上下文自动激活
```

### 平台过滤回归测试

```bash
bash tests/test_install_platform.sh
```

该测试在临时目录分别执行 `install.sh project claude` 和 `install.sh project opencode`，验证：

- OpenCode 模式不安装 `opencode.exclude` 声明的 claude-only skill

PowerShell 入口的安装和重装回归在临时目录运行。

```powershell
powershell.exe -NoProfile -NonInteractive -File .\tests\test_install_platform.ps1
```

---

## 🚀 使用指南

### 快速上手：一句话优化

安装后直接在 Claude Code、OpenCode 或 Codex 中用自然语言描述你的优化需求：

```
帮我优化 matrix_multiply 函数，目标平台是 Kunpeng-0xd01
```

```
分析这个热点函数的性能瓶颈，给出优化建议
```

```
用 NEON 指令向量化这个循环
```

### 主要入口

| 场景 | 告诉 AI | 底层技能 |
|------|---------|---------|
| 完整优化流程 | "帮我优化这个项目的性能" | `kpbot-code-optimizer` |
| 逐函数交互优化 | "逐函数分析并优化这个模块" | `interactive-optimizer` |
| 查 ARM 指令 | "查询 vaddq_f32 的用法" | `arm-instructions-query` |
| SPE 采样分析 | "用 ARM SPE 分析缓存 miss" | `arm-spe-analysis` |

### 优化 Pipeline 流程

完整优化 Pipeline 分 6 个阶段自动执行：

```
准备阶段          分析阶段          决策阶段          执行阶段          验证阶段          审查阶段
┌─────────────┐  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐
│ gather-     │  │ analyze-    │  │ decide-     │  │ apply-      │  │ verify-     │  │ adversarial │
│ context     │→ │ hotspot     │→ │ optimization│→ │ optimization│→ │ optimization│→ │ review      │
│ parse-intent│  │ analyze-    │  │             │  │ (向量化/    │  │ (编译/测试/ │  │ (挑战所有   │
│ prepare-    │  │ caller      │  │             │  │  循环展开/  │  │  性能对比)  │  │  声明)      │
│ project     │  │             │  │             │  │  预取/...)  │  │             │  │             │
└─────────────┘  └─────────────┘  └─────────────┘  └─────────────┘  └─────────────┘  └─────────────┘
```

每个阶段对应一个独立的 skill，由 LLM 按序调用。

### 可用技能列表

`--plugins code-optimizer` 按需安装时包含其核心流水线技能与默认随装伴生插件（`kpbot-simd-loop-vec`、`kpbot-tools-profiling`、`kpbot-tools-microarch`、`kpbot-tools-async`）；在 OpenCode 中跳过 claude-only 技能，实际数量以安装后生成的 `kpbot-manifest.json` 为准（各专项领域技能见上方 12 个子领域插件族）。

<details>
<summary>点击展开 code-optimizer 默认随装核心技能列表</summary>

**分析类**
- `analyze-hotspot` — 热点函数动态+静态分析
- `analyze-architecture` — 代码仓库架构分析
- `analyze-caller-context` — 调用上下文 14 维度分析
- `analyze-testcase` — 测试用例性能画像分析
- `arm-spe-analysis` — ARM SPE 采样分析
- `gcov-coverage-analysis` — gcov/lcov 覆盖率驱动的性能优化点识别（热点行/冷路径/循环画像/函数调用计数）
- `register-pressure-analysis` — 寄存器压力诊断

**优化类**
- `apply-vectorization` — NEON/SVE/SME 向量化
- `apply-optimization` — 优化策略路由执行
- `apply-generic-optimization` — 通用优化（兜底）
- `asm-optimization` — 汇编级优化（LDP/STP/后索引等）
- `loop-unrolling` — 循环展开
- `branch-elimination` — 分支消除
- `operation-fusion` — 操作融合
- `prefetch-optimization` — 软件预取
- `memory-access-optimization` — 访存模式优化（AoS→SoA 等）
- `scalar-vector-hybrid` — 标量/矢量混合决策
- `source-transform-autovec` — 源码变形辅助自动向量化
- `precision-transform` — 精度变换
- `special-case-optimization` — 特例快路径
- `compiler-flag-tuning` — 编译选项调优
- `parallel-accumulator` — 串行累加器并行化（多累加器展开、NEON 向量累加器，重叠依赖链隐藏浮点延迟）

**Pipeline/编排类**
- `kpbot-code-optimizer` — 完整优化 Pipeline（Subagent 编排）
- `kpbot-code-optimizer-workflow` — 完整 Pipeline（Workflow 工具版）
- `interactive-optimizer` — 交互式逐函数优化
- `gather-context` — 上下文收集
- `parse-intent` — 意图解析
- `prepare-project` — 项目准备与基线建立
- `decompose-tasks` — 任务分解与排序
- `decide-optimization` — 优化策略门控
- `drive-claude-optimize-pipeline` — 驱动 Claude 执行 Pipeline _(claude-only)_
- `batch-drive-optimize-pipeline` — 批量自动化评估 _(claude-only)_

**平台知识**
- `kunpeng-microarch` — Kunpeng-0xd01/0xd03/0xd06 微架构知识库（含目标平台 ISA 能力矩阵，供向量化选型判断 SVE/SME/DotProd/BF16 等是否可用）
- `arm-instructions-query` — ARM 指令集查询（1527+ 条）
- `kunpeng-pmu-event-remap` — 鲲鹏型号级 PMU 事件修正映射（标准事件统计不准时按型号返回修正事件/编码与配套公式，已收录 Kunpeng-920B 的 L1i cache miss 口径 `(R0001-R102F)/R0014`）

**质量保障**
- `verify-optimization` — 编译+测试+性能验证
- `adversarial-review` — 对抗性审核
- `fix-code` — 编译/测试错误修复
- `evolve-skill` — 技能持续进化

</details>

### 常用操作示例

#### 1. 完整 Pipeline 优化

```
> 帮我用 kpbot-code-optimizer 优化 src/math/matrix.c 中的 matmul 函数，
  测试用例是 tests/test_matmul，目标平台 Kunpeng-0xd01
```

Pipeline 会自动执行：项目准备 → 性能基线 → 热点分析 → 策略决策 → 代码优化 → 验证 → 审查。

#### 2. 查询 ARM 指令

```
> vmlaq_f32 和 vfmaq_f32 有什么区别？哪个在 Kunpeng-0xd01 上更快？
```

#### 3. 热点函数分析

```
> 用 perf record 采样 ./my_app，找到 CPU 热点函数和调用链
```

#### 4. 向量化一个循环

```
> 用 NEON intrinsics 向量化下面这个求和循环：
  for (int i = 0; i < n; i++) sum += a[i] * b[i];
```

#### 5. 微架构分析

```
> 用 perf stat 分析 ./my_app 的 IPC、缓存 miss 和分支预测失败
```

---

## 🔌 插件机制

KPBot 采用插件化架构，每个插件独立封装，通过 marketplace 统一管理。

### 架构概览

```
KPBot/
├── catalog/                            ← 唯一事实源（skills.json + packages.json）
├── .claude-plugin/
│   └── marketplace.json                ← Claude Code 顶层 Marketplace 索引（由 catalog 生成，收录 85 个 claude 可用包）
└── skills/
    ├── domains/<domain>[/<subdomain>]/ ← 12 个已拆分领域的 56 个子领域插件 + 3 个平铺核心底座域
    ├── tools/                          ← 跨领域通用工具源目录（tools.yaml 划分为 10 个共享工具插件）
    ├── packages/                       ← app-tuner / code-optimizer / common 与 10 个 kpbot-tools-* 插件清单
    ├── workflows/                      ← 优化流水线入口与阶段技能
    └── public/                         ← 5 个独立单技能发布插件
```

- **Catalog**（[`catalog/skills.json`](catalog/skills.json)、[`catalog/packages.json`](catalog/packages.json)）：全仓 602 个技能与 87 个插件包（含 13 个聚合 bundle）的唯一事实源，跨包 `requires` 自动汇总为插件级 `dependencies`
- **Marketplace**（[`.claude-plugin/marketplace.json`](.claude-plugin/marketplace.json)）：由 `tools/build_claude_plugins.py` 从 catalog 自动生成的 Claude Code 插件索引
- **Plugin 清单**（`.claude-plugin/plugin.json`）：位于子领域目录 `skills/domains/<domain>/<subdomain>/`、`skills/packages/<plugin>/` 或 `skills/public/<plugin>/`

### Claude Code Marketplace

```bash
# 安装整个 marketplace
claude plugins marketplace add https://atomgit.com/openEuler/KPBot.git

# 安装单个插件
claude plugins install code-optimizer@kpbot-marketplace

# 安装单个子领域插件（marketplace 中声明的 dependencies 会自动安装）
claude plugins install kpbot-db-mysql@kpbot-marketplace
```

---

## 🗑️ 卸载

### OpenCode

```bash
# 项目级：删除 skills 目录和配置文件
rm -rf .opencode/skills/
rm -f AGENTS.md

# 全局级
rm -rf ~/.config/opencode/skills/
rm -f ~/.config/opencode/AGENTS.md
```

### Claude Code

```bash
claude plugins uninstall code-optimizer
claude plugins marketplace remove kpbot-marketplace
```

---

## ❓ 常见问题

### Q: 安装后技能没有被发现？

```bash
opencode debug skill | grep optimize
```

### Q: 全局安装后路径不对？

全局安装时 `install.sh` 会自动将相对路径重写为绝对路径。如果 KPBot 仓库移动了位置，需要重新安装：

```bash
/path/to/KPBot/install.sh global claude
# 或
/path/to/KPBot/install.sh global opencode
```

### Q: 安装时已有配置文件被覆盖？

`install.sh` 在覆盖前会自动备份原文件（`*.bak.<timestamp>`）。全局模式下还支持交互选择：
- **[O] 覆盖** — 用插件内容替换（原内容已备份）
- **[M] 合并** — 插件内容置顶，保留原自定义内容
- **[S] 跳过** — 保持现有文件不变

### Q: 如何更新到最新版本？

重新运行安装脚本即可（会覆盖旧文件并保留备份）：

```bash
cd /path/to/KPBot && git pull
/path/to/KPBot/install.sh
```

---

## 📂 目录结构

```
KPBot/
├── .claude-plugin/
│   └── marketplace.json           # Claude Code Marketplace 索引（由 catalog 生成）
├── catalog/
│   ├── skills.json                # 全部技能注册表（唯一事实源）
│   └── packages.json              # 发布包、平台过滤与插件依赖图
├── skills/
│   ├── workflows/                 # 优化工作流入口与阶段技能（kpbot-app-tuner、kpbot-code-optimizer 等）
│   ├── domains/                   # 15 个领域目录（12 个拆为子领域插件，每域/子域含 DOMAIN.md）
│   ├── tools/                     # 跨领域通用工具（平铺 + tools.yaml 划分为 10 个共享插件）
│   ├── packages/                  # 核心包与共享工具插件元数据（app-tuner、code-optimizer、common、kpbot-tools-*）
│   ├── public/                    # 独立单技能插件（openwiki-sync、kunpeng-knowledge 等）
│   ├── shared/                    # 跨领域公共脚本资源
│   └── platform/                  # 6 平台适配声明（claude / opencode / codex / dsh / trae / workbuddy）
├── adapters/                      # Codex / DSH / Windows 平台安装适配器
├── tools/                         # catalog 构建、校验、平台渲染与插件治理脚本
├── docs/                          # 仓库结构、清单 schema、平台适配与开发规范
├── install.sh                     # Linux / macOS 安装脚本
├── install.ps1                    # Windows PowerShell 安装脚本
├── README.md
└── LICENSE
```

## 🛠️ 新增技能或子领域插件

1. 按 [仓库结构与技能规范](docs/repo-structure.md) 将新技能放入对应 `skills/domains/<domain>/<subdomain>/<skill-id>/`（或 `skills/tools/`），编写平台中立的 `SKILL.md` 与完整的 `skill.yaml`（参见 [技能清单 schema](docs/skill-manifest-schema.md)）
2. 如需新增子领域插件，在所属域的 `domain.yaml` 登记子领域与插件名，并在子领域目录下创建 `DOMAIN.md` 与 `.claude-plugin/plugin.json`
3. 依次运行生成器与严格校验（切勿手改 `catalog/*.json` 或 `.claude-plugin/marketplace.json`）：
   ```bash
   python3 tools/build_catalog.py && python3 tools/build_domain_docs.py && python3 tools/build_claude_plugins.py
   python3 tools/validate_catalog.py --strict
   python3 tools/plugin_governance.py --budget --strict-budget
   ```
4. 提交 PR

## 📄 License

KPBot 采用 [木兰宽松许可证，第2版（Mulan PSL v2）](http://license.coscl.org.cn/MulanPSL2) 开源许可证。

详见 [LICENSE](LICENSE) 文件。
