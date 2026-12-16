# 基准方法论域

基准协议、统计设计、性能工程方法（领域范围见 [仓库结构与技能规范 §4](../../../docs/repo-structure.md)）。本域目录由各包目录中 `domain: benchmark-methodology` 的技能迁入而成；原先的 `benchmark/`、`benchmark-update/`、`precision/`、`perf-engineering/` 四个分组各有领域文档，其正文作为子域说明按原文保留在文末（成员链接因成员平铺在本目录下而继续有效）。技能一律按名引用，安装后与其他技能平铺同级。

## 成员

| Skill | 职责 | 取自技能 frontmatter 的 description 首句 |
|---|---|---|
| [`agent-memory-bench-matrix`](agent-memory-bench-matrix/SKILL.md) | 把客户端档位与服务端版本做成二维矩阵复测：8 组递进 × 每阶段 6 次（丢首轮）， 用 phase 而非 wall 作判据，跨架构只比趋势，并给出有效批次判定规则 |
| [`analyze-prefetch-policy`](analyze-prefetch-policy/SKILL.md) | 当需要读取 C/C++、Rust 或汇编程序的 L1/L2 软件预取策略，或比较该预取策略的 x86-64 与 AArch64 实现时使用 |
| [`benchmark-cpu-efficiency-variance`](benchmark-cpu-efficiency-variance/SKILL.md) | 当 Linux benchmark 的工作量和单位工作量指令数已可比，需要判断波动是否由同样工作在 CPU 上执行更久引起时使用 |
| [`benchmark-golden-volume-replay`](benchmark-golden-volume-replay/SKILL.md) | mem0/milvus LOCOMO benchmark harness 的黄金卷 + clone 复用轮：build 轮把 Milvus 底库 finalize （flush + compaction）后 seal 成黄金卷，复用轮 probe 校验后 clone 卷并跳过 seed，保证多轮数据池逐字节一致 |
| [`benchmark-multirunner-topology`](benchmark-multirunner-topology/SKILL.md) | mem0/milvus LOCOMO benchmark harness 的多 runner 分片 + NUMA 拓扑：MEM0/RUNNER 互为整数倍 （RUNNER>MEM0 共享全部 mem0 + user 均衡连续区间切分，MEM0>=RUNNER 独占连续块），给每角色绑 NUMA 节点 （strict/floating/none），内存节点回退避免绑到无内存节点，把 mock 负载按 LLM/embedding 分流到独立实例 |
| [`benchmark-phase-isolation`](benchmark-phase-isolation/SKILL.md) | mem0/milvus LOCOMO benchmark harness 的相位隔离：把"写与读混跑"的 trace-stress-replay 负载切成 干净的 ingestion / Milvus 索引就绪屏障 / qa 窗口，用 barrier（全量 ingest → 索引就绪 → 全量 qa）、 --phase 单相位重放与 AsyncJsonlWriter 异步事件落盘，并把精确窗口写进 phase_windows 供事后定界 |
| [`benchmark-seed-stability`](benchmark-seed-stability/SKILL.md) | mem0/milvus LOCOMO benchmark harness 的 seed 阶段稳定性工程：关闭 Milvus auto compaction 压住 seed 期写放大、 seed 资源 boost 在索引构建期临时提资源、放宽 harness 的 index-ready 超时而不动被测旋钮、 clone 复用轮用 search-recovery 等待规避 Milvus 索引就绪误判 |
| [`benchmark-statistical-design`](benchmark-statistical-design/SKILL.md) | mem0/milvus LOCOMO benchmark harness 的统计设计：数据池一致性优先的方案 C（每组 build+seal 存档轮不计分 + 若干黄金卷 clone 复用轮为数据点）、组内 CV 与组间 CV 分解（样本标准差口径）、黄金前缀组间隔离、以及 对"组内紧致但组间有系统性偏移"做描述性判读并显式标注不可归因（inconclusive，不二分定论组级效应/噪声） |
| [`benchmark-wait-variance`](benchmark-wait-variance/SKILL.md) | 当 Linux benchmark 的工作量和 CPU 执行成本已可比，需要判断波动是否由调度延迟、cgroup 节流、锁、I/O、缺页、GC 停顿或下游等待引起时使用 |
| [`benchmark-workload-variance`](benchmark-workload-variance/SKILL.md) | 当 Linux benchmark 的快慢样本已有同口径工作量和耗时记录，需要判断波动是否由实际工作量、输入混合、重试或执行路径变化引起时使用 |
| [`gemm-abi-std-testing`](gemm-abi-std-testing/SKILL.md) | 标准符合性测试框架搭建方法论：官方标准条款驱动判定 + 双槽对照（slotA 参照库 / DUT 被测库）+ 确定性 seed 派生 + 多通道判定 + 变异测试度量套件完整性 + 多平台一键 CI 与基线 CSV 回归判定 |
| [`kernel-business-performance-validation`](kernel-business-performance-validation/SKILL.md) | 在数据库查询或服务请求中，验证编解码等计算算子（kernel）优化的实际业务性能收益 |
| [`kptools-dplb-report`](kptools-dplb-report/SKILL.md) | 解析 dp_load_metrics CSV 并生成 vLLM DP 节点负载均衡分析 HTML 报告（单份分析 / A vs B 对比，如 proxy_new vs coordinator 两种路由策略对比） |
| [`kptools-ray-data-benchmark`](kptools-ray-data-benchmark/SKILL.md) | 运行本地、有限资源的 Ray Data range→NumPy map_batches 微基准 |
| [`kptools-ray-imagenet-benchmark`](kptools-ray-imagenet-benchmark/SKILL.md) | 当需要对已有 Ray/Python/torchvision 运行环境执行有界 Ray ImageNet 预处理基准 smoke、测量图像吞吐与延迟并严格核验结果时使用 |
| [`kptools-vllm-ttft-report`](kptools-vllm-ttft-report/SKILL.md) | 仅为使用已有 TTFT 采集交接 JSON 生成离线 HTML 报告的任务自动触发 |
| [`kunpeng-precision-optimization`](kunpeng-precision-optimization/SKILL.md) | 跨架构（x86 ↔ ARM/鲲鹏）计算结果不一致的定位与精度调优（只读知识库）： 四层误差栈（应用代码未定义行为 / 编译器变换 / 数学库实现 / 并行归约顺序）的判定与排查顺序， 精度优先编译选项集与 -ffp-compatibility=18/21 的等价展开，ICC 循环重结合缺陷与单文件降级， 归约算法统一（UCX_BUILTIN_ALLREDUCE_ALGORITHM / I_MPI_ADJUST_ALLREDUCE）与排序后归约， O0/O1 对照、编译选项逐项加回、插桩与数学库接口扫描等定位手法， 以及 RMSE / ME / MAE / 相关系数的验收口径与 L0–L3 一致性等级 |
| [`summarize-capture-findings`](summarize-capture-findings/SKILL.md) | 根据已有采集状态和分析产物汇总中文报告，说明结果、指标来源、数据限制和运行状态（内部子技能，父技能 `kptools-prompt-capture`） |
| [`summarize-fastokens-migration`](summarize-fastokens-migration/SKILL.md) | 根据已有探测、候选验证、回放和快照生成中文迁移报告，说明是否具备切换条件（内部子技能，父技能 `vllm-fastokens-segment-cache-migration`） |
| [`tuner-degenerate-axis`](tuner-degenerate-axis/SKILL.md) | 工作场景：参数化自动调优器的某个搜索维度在特定形状上退化时，识别退化形态、 判断是否有害，并通过补最小台阶恢复可达搜索空间 |

## 目录约定

- 技能直接平铺为 `Plugins/domains/benchmark-methodology/<skill>/SKILL.md`；本目录恒带 `DOMAIN.md`（安装器据此识别为分组）。目录内不放置共享的 `references/` 或 `scripts/`。
- `evals/` 是子域“mem0 + Milvus 基准 harness”五个成员的评估集（原 `skills/benchmark/evals/`），不参与安装。
- 用例镜像的构建上下文取 `Plugins/`（从 `cases/<case>/` 起上溯五级），路径以 `domains/benchmark-methodology/<skill>/` 为前缀。
- 新增成员只在本文件登记；`skill.yaml` 以 `domain: benchmark-methodology` 声明位置、以 `package` 声明所属发布包。

## Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/benchmark-methodology/**`

## 子域：mem0 + Milvus 基准 harness（原 `benchmark/` 分组文档）


**本域限定于 mem0 + Milvus 联调项目的 LOCOMO trace-stress-replay benchmark harness**（`AgentMemoryWorkload`
fork 的 runner 演进），不承诺对任意基准通用。回答的是这个 harness 这一侧的五个工程问题：怎么把"测起来
时快时慢、结果不可比"的 mem0/milvus 负载做成"相位干净、数据池一致、拓扑可控、统计可信"的多轮可复现结果。

与 `perf-engineering/`（优化流程的测量方法论，同批独立 PR 落地后有效）互补：本域管"怎么生成并跑出一轮可信的 mem0/milvus 负载"，
后者管"拿到负载后怎么采样、归因、证伪、决策"。

标定案例：mem0（记忆层）+ Milvus（向量库）联调项目的 benchmark 子仓，其 runner 从单实例演进到
多 runner + 相位隔离 + 黄金卷 + 统计设计，沉淀为下面五个原子 skill。所有机制（barrier、黄金卷、seed 稳定、
NUMA 拓扑、统计口径）都针对 mem0/milvus 的向量检索 + 索引构建负载形态设计。

### 适用边界

- **只覆盖 mem0 + Milvus 的 LOCOMO harness**：相位命名（ingestion/qa）、索引就绪（HNSW）、黄金卷（Milvus 卷）、
  seed（trace 重放建库）都是 mem0/milvus 特有概念。
- 迁移到其它基准（非 mem0/milvus）时，相位划分、索引就绪判据、数据池固化方式需按目标负载重行定义，
  不能直接套用本域命令/开关名。

### 与相邻域的边界

| 维度 | 本域（benchmark） | perf-engineering | vectordb | agent-memory |
|---|---|---|---|---|
| 关注点 | mem0/milvus 负载生成 / 相位划分 / 数据池一致性 / 拓扑绑定 | 采样 / 归因 / 证伪 / 量化决策 | Milvus 引擎内部优化（距离计算内核、索引构建、图遍历），专项见 `vectordb/DOMAIN.md` | 记忆框架层优化（查询/过滤/索引/写入路径）+ 框架侧基准运行（locomo-benchmark-replay） |
| 典型产出 | 一轮可比的结果（phase_windows / 分相位吞吐） | 瓶颈证据（火焰图 / 每请求成本） | 引擎内核 patch + 收益（如 SVE 距离内核、Go 分配削减） | 框架侧代码 patch + 收益 |

> **与 agent-memory 的边界（同一 LOCOMO harness 的两个视角）**：本域管 harness **工程侧**——怎么把负载切成
> 相位干净/数据池一致/拓扑可控/统计可信的多轮结果（phase-isolation / golden-volume / statistical-design
> 等）；`agent-memory/locomo-benchmark-replay` 管 harness **运行侧**——怎么跑起来、怎么换镜像、怎么读结果文件
> 与坑点。二者互补、不重复：一个"改 harness 让结果可信"，一个"用 harness 验证框架改动"。

### 成员

| Skill | 职责 |
|---|---|
| [`benchmark-multirunner-topology`](benchmark-multirunner-topology/SKILL.md) | 多 runner 分片 + NUMA 拓扑：MEM0/RUNNER 倍数关系、共享/独占形态、strict/floating/none、内存节点回退、MOCK 分流 |
| [`benchmark-phase-isolation`](benchmark-phase-isolation/SKILL.md) | 相位隔离：barrier / phase 开关 / AsyncJsonlWriter，把 mixed 模式重叠的 ingestion/qa 切成干净窗口，用 phase_windows 定界 |
| [`benchmark-golden-volume-replay`](benchmark-golden-volume-replay/SKILL.md) | 黄金卷 + clone 复用轮：build 轮 finalize+seal 固化 Milvus 底库卷，复用轮 probe→clone→跳过 seed，多轮数据池逐字节一致 |
| [`benchmark-seed-stability`](benchmark-seed-stability/SKILL.md) | mem0/milvus seed 稳定性：关闭 auto compaction、seed 资源 boost、index-ready 超时与 search-recovery 等待（规避 MilvusException code=106） |
| [`benchmark-statistical-design`](benchmark-statistical-design/SKILL.md) | mem0/milvus 统计设计：组内/组间 CV、数据池一致、黄金卷前缀隔离、方案 C（存档轮 + clone 数据点） |

> 成员逐个独立 PR 迁入：本表成员链接的 skill 目录随各自 PR 落地，合入顺序靠逐一协调（本域 DOMAIN.md 只登记一次，
> 成员 PR 不复改本文件）。

推荐使用顺序：先定拓扑 → 切相位 → 固化底库 → 压住 seed 抖动 → 定统计口径（对应上表五行，自上而下）。

### 成员登记纪律

- 新增成员只在本文件登记，不改 `skills/kpbot-code-optimizer/SKILL.md` 的全局路由表、不改插件 `README.md` 总表。
- 目录约定（已随迁移变更）：技能平铺为 `Plugins/domains/benchmark-methodology/<skill>/SKILL.md`；本域目录恒带 `DOMAIN.md`。
- 标定案例数字是 mem0/milvus 负载下收益分布/口径形态，不是对其它基准的承诺。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/benchmark-methodology/**`

## 子域：Benchmark 波动归因（原 `benchmark-update/` 分组文档）


本组提供 Linux benchmark 多轮波动的只读归因能力。三个 skill 消费同一份
`benchmark-comparison/v1` 快慢样本，分别判断波动来自工作量变化、CPU 执行效率变化，
还是关键路径等待增加。

### 成员

| Skill | 职责 |
|---|---|
| [`benchmark-workload-variance`](benchmark-workload-variance/SKILL.md) | 判断慢样本是否执行了更多或不同的有效工作，包括输入混合、重试和执行路径变化 |
| [`benchmark-cpu-efficiency-variance`](benchmark-cpu-efficiency-variance/SKILL.md) | 在工作量与单位工作量指令数可比时，判断 CPI 上升或有效频率下降等 CPU 执行效率变化 |
| [`benchmark-wait-variance`](benchmark-wait-variance/SKILL.md) | 在工作量与 CPU 成本可比时，判断调度、节流、锁、I/O 或下游等待是否增加 |

### 域内路由

1. 尚未证明每轮工作量相同，或怀疑输入、重试、回源、GC/fallback 工作变化
   → `benchmark-workload-variance`。
2. 工作量与单位工作量指令数已可比，单位工作量 `task-clock` 增加
   → `benchmark-cpu-efficiency-variance`。
3. 工作量与 CPU 执行成本已可比，但墙钟时间仍增加
   → `benchmark-wait-variance`。

三个入口各自只交付一个独立判定，不自动修改系统配置或启动现场采样。上游流程应保留三个
decision 的证据与缺项，不得把 `inconclusive` 或 `blocked` 改写成确定归因。

### 输入与输出

- 共同输入：`benchmark-comparison/v1`。
- 工作量输出：`benchmark-workload-variance-decision/v1`。
- CPU 效率输出：`benchmark-cpu-efficiency-variance-decision/v1`。
- 等待输出：`benchmark-wait-variance-decision/v1`。

当前仓库内没有生成 `benchmark-comparison/v1` 的 producer；该契约是调用方与本组 skill 的外部交接面。
调用方可由现有 benchmark harness、采集归档或手工导出的 JSON 提供输入，但必须按各 skill 的
`references/contract.md` 明确工作量口径、预声明阈值、计数范围和计数质量。缺少这些声明时返回
`blocked` 或 `inconclusive`，不能把默认值当作已验证证据。后续接入 producer 时应直接产出同一
版本化契约，不另建隐式字段映射。

阈值必须在查看结果前由实验计划声明。固定时长压测中的完成请求数属于结果变量，不能直接用来
确认工作量原因；多线程程序的全进程 `task-clock` 也不能直接从 elapsed 中相减得到等待时间。

### 准入判据

新增成员须满足：

- 只负责一个可独立验收的 benchmark 归因或证据节点；
- 使用版本化输入输出契约，明确 `confirmed`、`not_supported`、`inconclusive` 和 `blocked`；
- 至少包含一个确认路径和一个容易误判的反例；
- 现场采集、系统配置变更和 A/B 干预需要单独授权，不由离线判定脚本隐式执行。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/benchmark-methodology/**`

## 子域：精度（原 `precision/` 分组文档）


跨架构、跨编译器、跨并行规模下的**计算结果一致性**问题：差异定位、兜住手段与验收口径。

### 边界判据

- **属于本域**：结论必须落在「浮点语义/编译变换/库实现/归约顺序」上才成立的问题——
  与 x86 结果对不上、精度回归、精度验收口径。
- **不属于本域**：
  - 模型推理结果的精度评测对比（准确率、答案回归题）→ `model-precision-analysis`（同插件，平铺）。
  - 性能优化本体（热点、向量化、并行化）→ `code-optimizer` 各阶段技能。
  - **只在 NPU 侧成立**（BF16/FP16 累加、HCCL 归约顺序、CANN/算子数值）→ 归昇腾采集/算子侧。
    注意 `ascend_kunpeng/` 域的边界判据同样排除 NPU-only 话题（它只收「NPU 与 CPU 必须合看才成立」的问题），
    所以不要把这类问题推给该域，避免两边互推形成路由真空。

### 与 `model-precision-analysis` 的分界

| 维度 | 本域 `kunpeng-precision-optimization` | `model-precision-analysis` |
|---|---|---|
| 输入产物 | 应用计算结果、编译选项、MPI 参数 | 两次推理评测的 JSON 结果 |
| 判定对象 | 浮点结果是否一致（RMSE/ME/MAE/相关系数） | 模型准确率是否回归（对→错题） |
| 触发词 | 结果对不上、`-ffp-compatibility`、Allreduce 顺序 | 准确率掉了、精度评测、回归题 |

### 成员

| Skill | 职责 |
|---|---|
| [`kunpeng-precision-optimization`](kunpeng-precision-optimization/SKILL.md) | 跨架构计算结果不一致的定位与精度调优：四层误差栈（代码语义/编译器变换/库实现/归约顺序）、精度优先选项集与 `-ffp-compatibility=18/21` 展开、ICC 循环重结合缺陷、归约算法统一与排序后归约、O0/O1 与选项加回定位法、插桩与接口扫描、四指标与 L0–L3 验收等级 |

### 域内路由

```
结果与 x86 对不上、要定位差异层  → kunpeng-precision-optimization（03 章决策树）
要选编译选项把精度拉回来        → kunpeng-precision-optimization（04 章）
多进程结果不一致                → kunpeng-precision-optimization（06 章）
要给「精度达标」下验收          → kunpeng-precision-optimization（02 章）
模型准确率是否回归              → model-precision-analysis
```

### 后续迁入 / 待议

- 模型侧精度技能（`model-precision-analysis`）是否并入本域统一「精度」入口：目前**不并入**——
  它的判定对象是模型准确率（对/错题），与本域的浮点结果一致性不是一回事；两边描述已去重（本域不再用「精度回归」当触发词）。
- 昇腾侧数值一致性（BF16/FP16 累加、HCCL 归约顺序）：归昇腾采集/算子侧，本域不登记、不反向引用。

## 附：性能工程方法论（原 `perf-engineering/` 分组文档）


跨组件 / 全栈系统（尤其是含 LLM / embedding 等不确定上游、负载不可自然复现的系统）的
**测量驱动优化方法论**。本域的技能不绑定具体产品，回答的是"怎么把『感觉慢』变成『可复现、
可量化、可证伪、可溯源』的优化闭环"：接手 + 锁基线 → 阶段门控采集 → 瓶颈挖掘 →
候选证伪 → 最小实现 → 量化决策 → 溯源复验，七个阶段一一对应一个原子 skill。

> 位置说明：本文描述的 `opt-*` 技能是不绑定领域对象的通用方法，按 [仓库结构 §4](../../../docs/repo-structure.md) 已迁入 `Plugins/tools/`；`analyze-prefetch-policy` 属基准方法论域，已迁入 `Plugins/domains/benchmark-methodology/`。本文保留为方法论说明，技能一律按名引用。

### 与既有 pipeline 的边界（避免重复）

本域与 `kpbot-code-optimizer` 的既有 pipeline（`prepare-project` / `analyze-hotspot` /
`decide-optimization` / `apply-optimization` / `verify-optimization` / `adversarial-review`）
**互补不重叠**：

| 维度 | 既有 pipeline | 本域（perf-engineering） |
|---|---|---|
| 优化对象 | C/C++/Rust 单一热点函数（循环、向量化、访存） | 跨组件全栈系统（框架 + 驱动 + 存储，多种运行时） |
| 负载特性 | 确定性微基准 | 含不确定上游（LLM/embedding），需缓存回放冻结 |
| 判定重点 | 编译 + 正确性用例 + 微基加速比 | 请求计数逐位一致（防假提速）+ 语义正确性 + 尾延迟代价 |
| 瓶颈语言 | 反汇编 / 端口压力 | 组件→进程→函数分层 + self/cum + 算力/带宽分叉 |

本域七个阶段补的是既有 pipeline **未显式产品化的那部分**——系统性测量纪律（相位门控、采集/计时分离、
证伪优先、溯源闭表，以及含不确定上游负载的缓存回放冻结）。两者可组合：先用 `opt-onboarding-and-baseline`
锁住全栈基线，再用 `opt-bottleneck-mining` 定位到某个 C++ 内核后，把该内核交给 `kpbot-code-optimizer` 的
`analyze-hotspot` / `apply-vectorization` 做函数级优化。

#### 与 agent-memory-optimize（顶层枢纽）的关系

本域与该枢纽是**方法论 vs 单案例落地**的关系，互补且互指，不重叠：

- `agent-memory-optimize` = **记忆/图+向量后端**单案例的诊断方法（冻结确定性负载 → 三段归因 →
  瓶颈建模 → 分层杠杆，标定 Graphiti+Neo4j 与 mem0+Milvus）。
- 本域 = **测量纪律的跨产品泛化**：把"缓存回放冻结模型调用、请求计数防假提速、负结果记账、相位门控采集"
  这些枢纽案例里出现的纪律，抽成不绑定具体后端的原子阶段/横切 skill。

同一条纪律（如"冻结含不确定上游的负载"）在枢纽里是案例步骤，在本域是独立可复用的 `opt-onboarding-and-baseline`。
导航时：诊断某个具体记忆后端 → 走枢纽；把测量/证伪/溯源纪律套到任意全栈系统 → 走本域。

#### 与 pipeline 第一步 prepare-project 的差异

`opt-onboarding-and-baseline`（本域 0→1）与 pipeline `prepare-project`（「验证项目状态、定位优化目标函数、
建立性能基线」）职责相近但侧重不同：本域面向**无交接文档的全栈系统**，交付环境预检 + 负载理解 + 全栈规格表 +
规格临界判定（含 NUMA/磁盘/外部容器约束）；`prepare-project` 面向**代码/函数级优化**，先定位到目标函数再建
函数级基线。前者先锁全栈、后者先锁函数。

### 成员

> **占位 · 当前 0 成员**。本域成员随各自独立 PR 逐个迁入，迁入后再改为可点击链接并补职责说明。

| Skill（阶段） | 职责 |
|---|---|
| _（待迁入）_ | — |

#### 本域后续迁入（逐个独立 PR，均只动各自的 `Plugins/domains/benchmark-methodology/**`）

主链七阶段：

- `opt-onboarding-and-baseline`（0→1）—— 接手无交接文档的系统：环境预检、负载理解、锁定可复现基线四件套、规格临界判定
- `opt-measurement-infra`（1）—— 阶段门控采集基建：结构化阶段标记契约、按相位起停采集、采集/计时分离、优雅降级/停止
- `opt-bottleneck-mining`（2）—— 组件→进程→函数分层下钻，self/cum 判据，多源交叉验证，热点换算为算力/带宽/分配类型
- `opt-candidate-falsification`（3）—— 候选六字段 + 证伪优先 + 便宜证据阶梯，先排除不成立的再投入重成本验证
- `opt-minimal-implementation`（4）—— 最小变量面落地：语义等价逐条论证、两侧数据接口对齐、补丁式落库、只换二进制复用基座
- `opt-quantify-and-decide`（5）—— N 轮中位对比 + 防假提速两层铁证 + 尾延迟代价量化 + 保留/放弃决策固化
- `opt-traceability-and-reverify`（6）—— 溯源闭表、归档分层、负结果记账、等价重构实跑复验、单一事实源与契约化
- `opt-bottleneck-migration`（横切）—— 热点迁移认知：优化只搬走瓶颈，加速后必须重 profile，"仍可见"≠"还能挖"，路径过时收益为零

横切专题（从阶段中抽出、可独立复用）：

- `opt-anti-fake-speedup` —— 防"假提速"两层铁证：请求计数逐位一致 + 语义正确性核验，单一硬指标当锚，等价重构实跑复验
- `opt-clean-attribution` —— 干净归因：识别混杂因素（二进制体积/.text 段、单轮方差、构建路径差异），无法归因就诚实降级

推荐串联：`onboarding → measurement-infra → bottleneck-mining → candidate-falsification →
minimal-implementation → quantify-and-decide → traceability-and-reverify`。

### 成员登记纪律

- 新增成员只在本文件登记，不改 `skills/kpbot-code-optimizer/SKILL.md` 的全局路由表、不改插件 `README.md` 总表。
- 目录约定（已随迁移变更）：技能平铺为 `Plugins/domains/benchmark-methodology/<skill>/SKILL.md`；本域目录恒带 `DOMAIN.md`。
- 标定案例来源：mem0 + Milvus 联调优化项目（mem0 2.0.14 + Milvus 2.4.5，鲲鹏 aarch64），
  数字是**收益分布形态**，不是对其它系统的收益承诺。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/benchmark-methodology/**`
