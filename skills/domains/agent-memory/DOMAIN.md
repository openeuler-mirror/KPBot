# Agent 记忆域

LLM Agent 记忆框架（mem0、Zep、Letta/MemGPT、MemoRAG、Cognee 及自研 memory service）在
「框架层 → 驱动/协议 → 向量/图存储后端」这条链上的性能优化。本域只对**记忆框架这一层**
负责：框架如何构造查询/过滤/索引、如何写入后端、如何跑基准；后端引擎内部的算法
（距离计算、索引构建、图遍历）归 `vectordb/` 或 `agent-memory-optimize` 的边界表。

本域与 `agent-memory-optimize`（顶层枢纽 skill）的关系：枢纽给**诊断方法**（冻结负载 →
三段归因 → 瓶颈建模 → 分层杠杆），本域给**落在特定记忆框架（标定案例：mem0）上的可复用实现**。

## 成员

| Skill | 职责 |
|---|---|
| [`agent-memory-bench-gate`](agent-memory-bench-gate/SKILL.md) | 门禁：0 miss + 图规模校验和 + 结果指纹等价 |
| [`agent-memory-bottleneck-classification`](agent-memory-bottleneck-classification/SKILL.md) | 瓶颈判定树、证据链与常见误判 |
| [`agent-memory-cache-miss-analysis`](agent-memory-cache-miss-analysis/SKILL.md) | 跨级与指令侧缓存缺失率（含平台口径差异） |
| [`agent-memory-cost-attribution`](agent-memory-cost-attribution/SKILL.md) | 框架/驱动/服务端三段归因与封闭轴声明 |
| [`agent-memory-negative-results`](agent-memory-negative-results/SKILL.md) | 负结果台账：结构性无效、反转与测量陷阱 |
| [`agent-memory-optimize`](agent-memory-optimize/SKILL.md) | 编排入口：五阶段流程、职责边界与客户端运行时适配 |
| [`agent-memory-payload-slimming`](agent-memory-payload-slimming/SKILL.md) | L1 载荷瘦身：查询投影去掉不回传的大字段 |
| [`agent-memory-read-scale-curve`](agent-memory-read-scale-curve/SKILL.md) | 读路径扩展曲线与容量模型（副本数 ↔ 核预算） |
| [`agent-memory-read-scaling`](agent-memory-read-scaling/SKILL.md) | L4 读路径多进程扩展与写入串行约束 |
| [`agent-memory-retrieval-recipe`](agent-memory-retrieval-recipe/SKILL.md) | L7 检索配方：候选倍数、多路召回、rerank |
| [`agent-memory-topdown-analysis`](agent-memory-topdown-analysis/SKILL.md) | 对记忆框架客户端做 top-down 微架构分析（L1/L2/L3），判断瓶颈在 Retiring / Core / Memory / Frontend 哪一侧，并据此决定继续做算法优化还是转向载荷与解码（原属 profiling-observability 域） |
| [`agent-memory-workload-freeze`](agent-memory-workload-freeze/SKILL.md) | 负载口径固化（写入/查询集、绑核、清库、预热、波动门限） |
| [`bolt-decode-offload`](bolt-decode-offload/SKILL.md) | L2 解码下沉：官方原生扩展替换驱动层纯 Python 协议反序列化（原属 database-storage 域） |
| [`graph-server-flamegraph`](graph-server-flamegraph/SKILL.md) | 服务端火焰图（JVM/Go/C++/Python）与解码/相似度/查询执行三类热点占比，为 L5 读路径补丁提供依据（原属 database-storage 域） |
| [`graph-store-readpath-patch`](graph-store-readpath-patch/SKILL.md) | L5 服务端读路径补丁：快路径、记忆化与单遍就地，累积版本 + 产物 md5（原属 database-storage 域） |
| [`locomo-benchmark-replay`](locomo-benchmark-replay/SKILL.md) | 运行 LOCOMO trace-stress-replay 记忆基准并解读四相位结果：四角色容器、manifest 单一版本源、结果文件字段与坑点 |
| [`mem0-flatidx-scalar-index`](mem0-flatidx-scalar-index/SKILL.md) | 记忆检索的过滤/索引下推：把 metadata JSON 里的高频过滤键提为顶层标量字段 + INVERTED 索引，候选集从全库收窄到每租户分片；标定案例 mem0 + Milvus（QA 检索吞吐 +179.6%） |
| [`mem0-schema-aware-seed-insert`](mem0-schema-aware-seed-insert/SKILL.md) | 数据接口（collection schema）变更后，旁路写入路径（benchmark seed 直插）的 schema 感知对齐，避免"列数不符"崩溃 |
| [`temporal-hydration-offload`](temporal-hydration-offload/SKILL.md) | L3 水合下沉：字段级类型转换挪到原生扩展并可控开关（原属 database-storage 域） |

## 成员登记纪律

- 新增成员只在本文件登记，不改成魔法入口：不改 `skills/workflows/kpbot-code-optimizer/SKILL.md` 的全局路由表、
  不改插件 `README.md` 的总表（共享行会让并行 PR 必然冲突）。
- 目录约定：`skills/domains/agent-memory/<skill>/SKILL.md`（本域已按 [仓库结构 §1](../../../docs/repo-structure.md) 搬迁）；本域目录恒带 `DOMAIN.md`（安装器据此识别为分组）。
- 跨域引用：本域 skill 可引用 `vectordb/`（引擎内部，基线已有）、`perf-engineering/`（测量方法论，
  同批独立 PR 落地后有效）与 `agent-memory-optimize`（诊断方法），安装后统一平铺，
  按 skill 名引用即可，不写路径。

## Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`skills/domains/agent-memory/**`