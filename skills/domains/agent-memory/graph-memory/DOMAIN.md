# Agent 记忆系统与图数据库后端分层优化（agent-memory 子领域）

面向 Graphiti / Zep / Letta / MemoRAG / Cognee 等 Agent 记忆系统与图/向量数据库后端的五阶段优化技能族：确定性负载冻结 → 客户端/驱动/服务端三段归因 → 微架构 top-down、缓存缺失与图服务端火焰图归因 → L1–L7 分层优化杠杆 → 二维矩阵复测与负结果台账。

- 发布插件：`kpbot-memory-graph`（Claude Code：`/plugin install kpbot-memory-graph@kpbot-marketplace`；install.sh：`--plugins kpbot-memory-graph`）
- 所属领域：[Agent 记忆域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 五阶段组内路由

1. **编排总入口**：`agent-memory-optimize`
2. **阶段 0 冻结确定性负载**：`agent-memory-workload-freeze` → `llm-call-replay-cache` / `llm-cache-canonicalization`（位于 `kpbot-tools-ab-bench`，随本插件硬依赖自动安装）→ `agent-memory-bench-gate`
3. **阶段 1 三段归因**：`agent-memory-cost-attribution`（配合 `agent-memory-read-scale-curve`）
4. **阶段 2 瓶颈建模**：`agent-memory-topdown-analysis` → `agent-memory-cache-miss-analysis` → `graph-server-flamegraph` → `agent-memory-bottleneck-classification`
5. **阶段 3 分层杠杆（L1–L7）**：`agent-memory-payload-slimming`（L1）→ `bolt-decode-offload`（L2）→ `temporal-hydration-offload`（L3）→ `agent-memory-read-scaling`（L4）→ `graph-store-readpath-patch`（L5）→ `agent-memory-runtime-config`（L6）→ `agent-memory-retrieval-recipe`（L7）；L8 过滤索引下推转 [`mem0-locomo/`](../mem0-locomo/DOMAIN.md) 的 `mem0-flatidx-scalar-index`
6. **阶段 4 矩阵复测与台账**：`agent-memory-bench-matrix`、`agent-memory-negative-results`

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`agent-memory-bench-gate`](agent-memory-bench-gate/SKILL.md) | `kpbot-memory-graph` | public | 给记忆系统基准装自动门禁：模型调用 0 miss、图规模校验和一致、查询结果指纹逐字节等价， 不满足即作废重跑 |
| [`agent-memory-bench-matrix`](agent-memory-bench-matrix/SKILL.md) | `kpbot-memory-graph` | public | 把客户端档位与服务端版本做成二维矩阵复测：8 组递进 × 每阶段 6 次（丢首轮）， 用 phase 而非 wall 作判据，跨架构只比趋势，并给出有效批次判定规则 |
| [`agent-memory-bottleneck-classification`](agent-memory-bottleneck-classification/SKILL.md) | `kpbot-memory-graph` | public | 把采集到的证据归成统一的瓶颈模型：bottleneck_class（latency/bandwidth/compute/frontend）、 binding_constraint（到函数或访存）、证据链原始值与封闭轴，并给出下一步该用哪类杠… |
| [`agent-memory-cache-miss-analysis`](agent-memory-cache-miss-analysis/SKILL.md) | `kpbot-memory-graph` | public | 跨级缓存缺失率分析：按 REFILL/ACCESS 口径算 L1D/L2D/L3D/DRAM 归因，并单独算指令侧 L1I/L2I， 识别"数据上移"与"指令足迹变大"两类信号 |
| [`agent-memory-cost-attribution`](agent-memory-cost-attribution/SKILL.md) | `kpbot-memory-graph` | public | 把记忆系统每次查询的墙钟时间切成"框架 / 驱动解码 / 服务端"三段，给出各层占比与可优化余量， 并显式声明已排除的方向（封闭轴） |
| [`agent-memory-negative-results`](agent-memory-negative-results/SKILL.md) | `kpbot-memory-graph` | public | 记忆后端优化的负结果台账：哪些杠杆结构性无效、哪些收益会随并发度或架构反转、 哪些"变快"其实是测量陷阱 |
| [`agent-memory-optimize`](agent-memory-optimize/SKILL.md) | `kpbot-memory-graph` | public | 编排 Agent 记忆系统 / 图数据库后端的整体优化流程：冻结确定性负载 → 客户端/驱动/服务端三段归因 → 瓶颈建模 → 分层杠杆实施 → 矩阵复测与跨架构对照 |
| [`agent-memory-payload-slimming`](agent-memory-payload-slimming/SKILL.md) | `kpbot-memory-graph` | public | L1 载荷瘦身：把"传上来就被丢弃"的字段从查询投影里去掉（典型是整份向量），不改 schema、不改语义， 是记忆后端 ROI 最高的第一步 |
| [`agent-memory-read-scale-curve`](agent-memory-read-scale-curve/SKILL.md) | `kpbot-memory-graph` | public | 测读路径扩展曲线：1..N 副本下的 phase 时间、吞吐、CPU%、峰值内存与连接重试，据此定副本数与 容量模型，并判断该走多进程还是服务端优化 |
| [`agent-memory-read-scaling`](agent-memory-read-scaling/SKILL.md) | `kpbot-memory-graph` | public | L4 并发模型：在解释型运行时用"串行写入 + N 个查询副本进程"做读扩展，含副本数、信号量、 错峰启动、内存与重试预算 |
| [`agent-memory-retrieval-recipe`](agent-memory-retrieval-recipe/SKILL.md) | `kpbot-memory-graph` | public | L7 检索配方层：候选倍数、返回字段、多路召回并发方式与 rerank 命中率，在框架内改动即可见效 |
| [`agent-memory-runtime-config`](agent-memory-runtime-config/SKILL.md) | `kpbot-memory-graph` | public | L6 运行配置：绑核、连接池、JDK/运行时版本、预热轮数——不改代码但常被误报为"优化收益" |
| [`agent-memory-topdown-analysis`](agent-memory-topdown-analysis/SKILL.md) | `kpbot-memory-graph` | public | 对记忆框架客户端做 top-down 微架构分析（L1/L2/L3），判断瓶颈在 Retiring / Core / Memory / Frontend 哪一侧，并据此决定继续做算法优化还是转向载荷与解码 |
| [`agent-memory-workload-freeze`](agent-memory-workload-freeze/SKILL.md) | `kpbot-memory-graph` | public | 把 Agent 记忆系统基准的写入集、查询集、阶段划分、并发度、绑核与清库口径固定下来， 使同一配置的重跑 phase 波动 < 2% |
| [`bolt-decode-offload`](bolt-decode-offload/SKILL.md) | `kpbot-memory-graph` | public | L2 解码下沉：用官方/社区已有的编译语言实现替换驱动层纯 Python 协议反序列化， 单项收益最大 |
| [`graph-server-flamegraph`](graph-server-flamegraph/SKILL.md) | `kpbot-memory-graph` | public | 对图数据库/存储服务端做火焰图分析，按"每行必走"的通用例程区分解码、相似度计算与查询执行三类占比， 为服务端读路径补丁提供依据 |
| [`graph-store-readpath-patch`](graph-store-readpath-patch/SKILL.md) | `kpbot-memory-graph` | public | L5 服务端读路径补丁：在可重建的图库/存储引擎上，按火焰图对"每行必走"的解码与相似度例程做 快路径、记忆化与单遍就地，按累积版本管理并记录产物 md5 |
| [`temporal-hydration-offload`](temporal-hydration-offload/SKILL.md) | `kpbot-memory-graph` | public | L3 水合下沉：把"存储类型 → 领域对象"的字段级转换（时间戳、向量、JSON、数组）挪到原生扩展， L2 之后客户端仍钉满单核时的下一步 |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/agent-memory/graph-memory/**`
