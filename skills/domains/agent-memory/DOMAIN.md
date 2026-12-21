# Agent 记忆域

Agent 记忆系统、图数据库读路径、mem0、LOCOMO 基准（领域范围见 [仓库结构与技能规范 §4](../../../docs/governance/repo-structure.md)）。

本域已按子领域拆分（[仓库结构 §1.2](../../../docs/governance/repo-structure.md)）：**每个子领域是一个目录、一个可单独安装的插件，也是一个负责人边界**。子领域在 [`domain.yaml`](domain.yaml) 中登记（插件名、范围、owners），各子领域目录下的 `DOMAIN.md` 记录其成员、域内路由与评审口径。原散落在 [os-system-tuning 域](../os-system-tuning/DOMAIN.md) 的 `agent-memory-runtime-config`（L6 运行配置杠杆）与散落在 [benchmark-methodology 域](../benchmark-methodology/DOMAIN.md) 的 `agent-memory-bench-matrix`（阶段 4 二维矩阵复测）已随所属五阶段技能族一并归位至 `graph-memory/` 子领域。本域只对**记忆框架、驱动协议及图服务端读路径解码层**负责；向量检索库内部算法（距离计算、ANN 索引构建）归 [vectordb-ann 域](../vectordb-ann/DOMAIN.md)。技能一律按名引用，安装后与其他技能平铺同级。

## 子领域

<!-- BEGIN GENERATED:subdomains (tools/build_domain_docs.py) -->
| 子领域 | 目录 | 插件 | 技能数 | 范围 |
|---|---|---|---|---|
| [Agent 记忆系统与图数据库后端分层优化](graph-memory/DOMAIN.md) | `graph-memory/` | `kpbot-memory-graph` | 18 | 面向 Graphiti / Zep / Letta / MemoRAG / Cognee 等 Agent 记忆系统与图/向量数据库后端的五阶段优化链路：确定性负载冻结、客户端/驱动/服务端三段成本归因、top-down 与缓存缺失及服务端火焰图瓶颈定位、L1–L7 分层杠杆（载荷瘦身、解码/水合下沉、读路径多副本扩展、图服务端读路径补丁、运行配置与检索配方）及二维矩阵复测与负结果台账 |
| [mem0 过滤索引下推与 LOCOMO 记忆基准回放](mem0-locomo/DOMAIN.md) | `mem0-locomo/` | `kpbot-memory-mem0` | 3 | 面向 mem0 + 向量数据库后端的高频 metadata 标量字段与倒排索引过滤下推（L8）、collection schema 变更后的旁路写入对齐，以及 LOCOMO 四角色容器记忆基准回放与四相位结果分析 |

整域安装用 bundle 插件 `kpbot-agent-memory`（依赖上表全部插件，本身不含技能）。
<!-- END GENERATED:subdomains -->

## 安装

- 单个子领域：Claude Code 用 `/plugin install <插件>@kpbot-marketplace`；install.sh 用 `bash install.sh project <claude|opencode|codex|dsh> --plugins <插件>[,<插件>...]`。插件声明的硬依赖（如确定性 LLM 调用录制回放缓存所在的 `kpbot-tools-ab-bench`）会一并安装。
- 整个领域：安装 bundle 插件 `kpbot-agent-memory`。
- 不带 `--plugins` 时，安装器仍安装全部插件（含本域全部子领域），行为与拆分前一致。

## 跨子领域路由

- 诊断与优化 Graphiti / Zep / Letta / MemoRAG / Cognee 等 Agent 记忆服务与 Neo4j/FalkorDB 等图后端全链路 → [Agent 记忆系统与图数据库后端分层优化](graph-memory/DOMAIN.md)（`kpbot-memory-graph`，入口 `agent-memory-optimize`）
- mem0 + Milvus/向量后端的 metadata 标量过滤与倒排索引下推（L8）、schema 变更后旁路 seed 写入对齐，或运行 LOCOMO 四角色记忆基准回放 → [mem0 过滤索引下推与 LOCOMO 记忆基准回放](mem0-locomo/DOMAIN.md)（`kpbot-memory-mem0`）

## 目录约定

- 领域根目录只放 `domain.yaml`、`DOMAIN.md` 与已登记的子领域目录；子领域目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（`tools/validate_catalog.py` R10）。
- 新增技能：放进对应子领域目录，`skill.yaml` 声明 `domain: agent-memory`、`subdomain: <子领域>`、`package: <子领域插件>`（R11）；正文按名提到的其他插件的技能写进 `requires`（硬依赖，安装时一并装上）或 `suggests`（软依赖，运行时提示）（R12）。
- 成员表与子领域索引由 `tools/build_domain_docs.py` 生成，不手改；手写内容放在生成区块之外。

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 子领域 | 发布插件 | description 首句 |
|---|---|---|---|
| [`agent-memory-bench-gate`](graph-memory/agent-memory-bench-gate/SKILL.md) | Agent 记忆系统与图数据库后端分层优化 | `kpbot-memory-graph` | 给记忆系统基准装自动门禁：模型调用 0 miss、图规模校验和一致、查询结果指纹逐字节等价， 不满足即作废重跑 |
| [`agent-memory-bench-matrix`](graph-memory/agent-memory-bench-matrix/SKILL.md) | Agent 记忆系统与图数据库后端分层优化 | `kpbot-memory-graph` | 把客户端档位与服务端版本做成二维矩阵复测：8 组递进 × 每阶段 6 次（丢首轮）， 用 phase 而非 wall 作判据，跨架构只比趋势，并给出有效批次判定规则 |
| [`agent-memory-bottleneck-classification`](graph-memory/agent-memory-bottleneck-classification/SKILL.md) | Agent 记忆系统与图数据库后端分层优化 | `kpbot-memory-graph` | 把采集到的证据归成统一的瓶颈模型：bottleneck_class（latency/bandwidth/compute/frontend）、 binding_constraint（到函数或访存）、证据链原始值与封闭轴，并给出下一步该用哪类杠… |
| [`agent-memory-cache-miss-analysis`](graph-memory/agent-memory-cache-miss-analysis/SKILL.md) | Agent 记忆系统与图数据库后端分层优化 | `kpbot-memory-graph` | 跨级缓存缺失率分析：按 REFILL/ACCESS 口径算 L1D/L2D/L3D/DRAM 归因，并单独算指令侧 L1I/L2I， 识别"数据上移"与"指令足迹变大"两类信号 |
| [`agent-memory-cost-attribution`](graph-memory/agent-memory-cost-attribution/SKILL.md) | Agent 记忆系统与图数据库后端分层优化 | `kpbot-memory-graph` | 把记忆系统每次查询的墙钟时间切成"框架 / 驱动解码 / 服务端"三段，给出各层占比与可优化余量， 并显式声明已排除的方向（封闭轴） |
| [`agent-memory-negative-results`](graph-memory/agent-memory-negative-results/SKILL.md) | Agent 记忆系统与图数据库后端分层优化 | `kpbot-memory-graph` | 记忆后端优化的负结果台账：哪些杠杆结构性无效、哪些收益会随并发度或架构反转、 哪些"变快"其实是测量陷阱 |
| [`agent-memory-optimize`](graph-memory/agent-memory-optimize/SKILL.md) | Agent 记忆系统与图数据库后端分层优化 | `kpbot-memory-graph` | 编排 Agent 记忆系统 / 图数据库后端的整体优化流程：冻结确定性负载 → 客户端/驱动/服务端三段归因 → 瓶颈建模 → 分层杠杆实施 → 矩阵复测与跨架构对照 |
| [`agent-memory-payload-slimming`](graph-memory/agent-memory-payload-slimming/SKILL.md) | Agent 记忆系统与图数据库后端分层优化 | `kpbot-memory-graph` | L1 载荷瘦身：把"传上来就被丢弃"的字段从查询投影里去掉（典型是整份向量），不改 schema、不改语义， 是记忆后端 ROI 最高的第一步 |
| [`agent-memory-read-scale-curve`](graph-memory/agent-memory-read-scale-curve/SKILL.md) | Agent 记忆系统与图数据库后端分层优化 | `kpbot-memory-graph` | 测读路径扩展曲线：1..N 副本下的 phase 时间、吞吐、CPU%、峰值内存与连接重试，据此定副本数与 容量模型，并判断该走多进程还是服务端优化 |
| [`agent-memory-read-scaling`](graph-memory/agent-memory-read-scaling/SKILL.md) | Agent 记忆系统与图数据库后端分层优化 | `kpbot-memory-graph` | L4 并发模型：在解释型运行时用"串行写入 + N 个查询副本进程"做读扩展，含副本数、信号量、 错峰启动、内存与重试预算 |
| [`agent-memory-retrieval-recipe`](graph-memory/agent-memory-retrieval-recipe/SKILL.md) | Agent 记忆系统与图数据库后端分层优化 | `kpbot-memory-graph` | L7 检索配方层：候选倍数、返回字段、多路召回并发方式与 rerank 命中率，在框架内改动即可见效 |
| [`agent-memory-runtime-config`](graph-memory/agent-memory-runtime-config/SKILL.md) | Agent 记忆系统与图数据库后端分层优化 | `kpbot-memory-graph` | L6 运行配置：绑核、连接池、JDK/运行时版本、预热轮数——不改代码但常被误报为"优化收益" |
| [`agent-memory-topdown-analysis`](graph-memory/agent-memory-topdown-analysis/SKILL.md) | Agent 记忆系统与图数据库后端分层优化 | `kpbot-memory-graph` | 对记忆框架客户端做 top-down 微架构分析（L1/L2/L3），判断瓶颈在 Retiring / Core / Memory / Frontend 哪一侧，并据此决定继续做算法优化还是转向载荷与解码 |
| [`agent-memory-workload-freeze`](graph-memory/agent-memory-workload-freeze/SKILL.md) | Agent 记忆系统与图数据库后端分层优化 | `kpbot-memory-graph` | 把 Agent 记忆系统基准的写入集、查询集、阶段划分、并发度、绑核与清库口径固定下来， 使同一配置的重跑 phase 波动 < 2% |
| [`bolt-decode-offload`](graph-memory/bolt-decode-offload/SKILL.md) | Agent 记忆系统与图数据库后端分层优化 | `kpbot-memory-graph` | L2 解码下沉：用官方/社区已有的编译语言实现替换驱动层纯 Python 协议反序列化， 单项收益最大 |
| [`graph-server-flamegraph`](graph-memory/graph-server-flamegraph/SKILL.md) | Agent 记忆系统与图数据库后端分层优化 | `kpbot-memory-graph` | 对图数据库/存储服务端做火焰图分析，按"每行必走"的通用例程区分解码、相似度计算与查询执行三类占比， 为服务端读路径补丁提供依据 |
| [`graph-store-readpath-patch`](graph-memory/graph-store-readpath-patch/SKILL.md) | Agent 记忆系统与图数据库后端分层优化 | `kpbot-memory-graph` | L5 服务端读路径补丁：在可重建的图库/存储引擎上，按火焰图对"每行必走"的解码与相似度例程做 快路径、记忆化与单遍就地，按累积版本管理并记录产物 md5 |
| [`locomo-benchmark-replay`](mem0-locomo/locomo-benchmark-replay/SKILL.md) | mem0 过滤索引下推与 LOCOMO 记忆基准回放 | `kpbot-memory-mem0` | 运行 LOCOMO trace-stress-replay 记忆基准并解读结果：四类容器、四相位 （seed→索引构建→ingestion→qa）、结果文件字段与对比口径、复现命令与坑点 |
| [`mem0-flatidx-scalar-index`](mem0-locomo/mem0-flatidx-scalar-index/SKILL.md) | mem0 过滤索引下推与 LOCOMO 记忆基准回放 | `kpbot-memory-mem0` | 记忆框架在向量库上的"过滤/索引下推"：把 metadata JSON 里的高频过滤键（user_id/agent_id/run_id） 提为顶层 VARCHAR 标量字段并建 INVERTED 索引，过滤从"全库 JSON 扫描"改为"顶… |
| [`mem0-schema-aware-seed-insert`](mem0-locomo/mem0-schema-aware-seed-insert/SKILL.md) | mem0 过滤索引下推与 LOCOMO 记忆基准回放 | `kpbot-memory-mem0` | 数据接口（collection schema）变更后，旁路写入路径的 schema 感知对齐：当记忆框架把 collection 从 3 字段 扩为 6 字段后，benchmark warmup seed 直插仍写 3 列会报列数不符，用按… |
| [`temporal-hydration-offload`](graph-memory/temporal-hydration-offload/SKILL.md) | Agent 记忆系统与图数据库后端分层优化 | `kpbot-memory-graph` | L3 水合下沉：把"存储类型 → 领域对象"的字段级转换（时间戳、向量、JSON、数组）挪到原生扩展， L2 之后客户端仍钉满单核时的下一步 |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`domain.yaml`](domain.yaml)
- 评审范围：`skills/domains/agent-memory/**`
