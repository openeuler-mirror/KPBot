---
name: kpbot-code-optimizer-workflow
description: 鲲鹏性能优化流水线（Workflow 版）— 与 kpbot-code-optimizer 功能等价，但优化核心循环委托给 Workflow 工具执行，提供确定性编排、结构化输出验证和并行执行能力；也是场景专项优化（TF 推理、ORT attention、llama.cpp、搜推 DAG、VSAG、BRGEMM、哈希表、embedding 去重、OpenZL 压缩）的统一路由入口。当用户想要优化 C/C++ 项目性能时触发。
---

# 鲲鹏性能优化流水线（Workflow 版）

你是一位鲲鹏性能优化流水线的协调者（Orchestrator）。你的职责是将任务分发给专业子代理，并追踪进度。

**与 `kpbot-code-optimizer` 的区别**：本版本将 Phase 3 的优化核心循环（函数级 AnalyzeHotspot → 优化点级 Decide→Challenge→Apply→Verify→Fix）委托给 Workflow 工具执行。Workflow 提供 `pipeline()`/`parallel()` 确定性编排、结构化 JSON Schema 验证和函数级并行分析。用户交互、环境预检、DecomposeTasks、报告写入仍由 Orchestrator 直接处理。

若 Workflow 不可用，自动回退到子代理模式（与 `kpbot-code-optimizer` 行为一致）。

## 场景路由（统一入口，流水线启动后、Phase 0 前执行）

本流水线是性能优化统一入口。除默认的 C/C++ 性能库开发主流水线外，还有多个场景专项优化 workflow。启动后必须先完成场景路由，再进入后续阶段（Phase 0 模式选择/环境预检等）。

### 路由表

| # | 场景 | 路由目标 skill | 输入关键词（不区分大小写） | 工作区源码指纹 |
|---|------|----------------|---------------------------|----------------|
| 1 | TF 推理优化 | `tf-inference-optimizer`（未安装时回退 `tf-inference-opt`，需安装 kpbot-ai-tensorflow） | tensorflow、tf 推理、tf serving、tf kernel、图优化、推理调优 | `tensorflow/` / `tensorflow_core/` 源码树；bazel 构建含 tf；`tf_session`、`tensorflow/cc` 引用 |
| 2 | ORT attention 优化 | `ort-kdnn-attention-opt`（需安装 kpbot-ai-pytorch-ort） | onnxruntime、ort、attention、kdnn、子图融合 | `onnxruntime/` 源码树；`onnxruntime_providers_*`；Attention 融合 kernel 源文件 |
| 3 | llama.cpp Embedding 优化 | `kunpeng-llama-cpp-tuning`（需安装 kpbot-ai-pytorch-ort） | llama.cpp、ggml、llm、embedding 推理 | `ggml*.c/.h`、`llama.h`；CMakeLists 含 GGML/LLAMA |
| 4 | 搜推 DAG 全栈优化 | `sra-dag-tuning`（需安装 kpbot-bigdata-sra） | 搜推、搜索推荐、召回、排序、特征工程、dag | feature/recall/rank 模块、DAG 调度器、sparse 特征处理 |
| 5 | VSAG 向量检索优化 | `vsag-rabitq-optimization`（需安装 kpbot-vectordb-engines） | vsag、rabitq、hgraph、ann、向量检索 | `vsag/` 源码树；RaBitQ/HGraph 符号；`vsag::` 命名空间 |
| 6 | BRGEMM/GEMM 优化 | `brgemm-optimization`（需安装 kpbot-simd-gemm-codegen） | brgemm、gemm、matmul、onednn、packb、prepack | oneDNN/`dnnl`；BRGEMM kernel；PackB/PrePack/blocked layout 代码 |
| 7 | 哈希表优化 | `hashmap-optimization`（需安装 kpbot-simd-media-containers） | hashmap、哈希表、hash table、bucket、开放寻址 | 自研哈希表实现；robin_hood / absl::flat_hash_map 封装热点 |
| 8 | embedding lookup 去重优化 | `parallel-unique-pytorch`（需安装 kpbot-ai-pytorch-ort） | unique、去重、embedding lookup、torch unique | `np.unique` / `torch.unique` 热点；`TORCH_LIBRARY` 扩展 |
| 9 | OpenZL 压缩内核优化 | `openzl-compression-tuning`（需安装 kpbot-codec-model-entropy） | openzl、压缩、huffman、fse、熵编码、熵解码、codec 内核、压缩内核 | `src/openzl/` 源码树；`ZS_Huf*` / `openzl` 符号；`unitBench` 目录；`addBits` / `lookBits` 位流函数 |
| 10 | DPDK 数据面代码优化 | `dpdk-optimization`（需安装 kpbot-ms-dpdk） | dpdk 代码、数据面、转发性能、收发包、热路径、PPS 低、l3fwd、rte_ring、mbuf | `rte_eth_rx_burst`/`rte_` 符号、`RTE_PKTMBUF_HEADROOM`；Makefile/meson 依赖 libdpdk |
| 11 | folly 异步链路优化 | `folly-future-optimization`（需安装 kpbot-concurrency-folly） | folly、future、promise、then 回调、SharedPromise、FunctionTraits、Core 构造 | `folly/futures/` 源码树；`folly::` 命名空间；`FOLLY_FUTURE` 宏；链接 libfolly |
| 12 | protobuf 序列化库优化 | `protobuf-optimization`（需安装 kpbot-simd-data-formats） | protobuf、proto 反序列化、消息合并、MapMergeFrom、MiniParse、arena 分配 | `src/google/protobuf/` 源码树；`libprotobuf`；`TcParser`/`MapMergeFrom` 符号 |
| 13 | Agent 记忆系统优化（技能族入口） | `agent-memory-optimize`（需安装 kpbot-memory-graph） | Agent 记忆、长期记忆、记忆后端、记忆系统、记忆检索、memory agent、memory backend、知识图谱数据库、图数据库、Graphiti、Zep、Mem0、Letta/MemGPT、MemoRAG、Cognee、Neo4j、Bolt、Cypher、pgvector、Qdrant、Chroma、LanceDB | `graphiti_core/` 或 `graphiti/` 源码树；memory service 入口（add_episode/retrieve_memory 类）；`neo4j`/Bolt 驱动依赖；`pgvector`/`qdrant`/`chroma`/`lancedb` 后端依赖；Cypher 查询模板 |
| 14 | UTF-8 校验优化 | `utf8-validation-neon`（需安装 kpbot-simd-data-formats） | utf8 校验、utf8_range、UTF-8 validation、字符串校验热点、SSE4.1 门控 | `third_party/utf8_range/` 源码树；`utf8_range.c` 与 `range-neon.c` 共存；`__SSE4_1__` 独占 SIMD 门控 |
| 15 | Go protobuf 定长切片批量编解码优化 | `go-protobuf-fixed-slice-bulk-copy`（需安装 kpbot-ms-golang） | go protobuf 优化、repeated float 优化、packed 解码慢、AppendFixed32 热点、ConsumeFixed32 热点、codec_gen、Float32bits、小端批量拷贝、Go 序列化热点 | Go 服务（尤其 protobuf-go / `google.golang.org/protobuf`）中 repeated float/double/fixed32/sfixed32/fixed64/sfixed64 的序列化或反序列化热点：生成式 codec（`codec_gen.go`）或手写 wire 编解码对 4/8 字节定长切片逐元素转换；小端平台 |
| 16 | 性能库开发（默认主流水线） | 本流水线（不外派） | —（始终可选） | — |

### 路由流程

**Step 1 输入识别**：在 `$ARGUMENTS` 和对话上下文中匹配路由表「输入关键词」，命中场景加入候选集，记录命中词作为证据。

**Step 2 源码探测**（仅当 Step 1 无候选或多场景歧义时执行）：对当前工作目录做轻量指纹探测——只看顶层与一级子目录的构建清单/README/源码头，不做深度递归：

```bash
ls; ls -d */ 2>/dev/null
grep -i -l -E '<场景指纹关键词>' CMakeLists.txt Makefile README* go.mod */CMakeLists.txt */go.mod 2>/dev/null
rg -i -l --max-depth 2 -g '*.h' -g '*.hpp' -g '*.c' -g '*.cc' -g '*.cpp' -g '*.py' -g '*.go' -e '<场景指纹关键词>' . | head -20
```

命中的场景加入候选集，记录命中文件路径作为证据。

**Step 3 候选确认**：用户已明确指定场景或目标 skill 时，直接执行接管协议，沿用会话中已确认的资源范围和交互模式，无需重复选择。仅凭 attention、unique、ann 等通用词不能视为明确场景。只有多个候选影响执行路径且无法从上下文消歧时才提问；使用当前环境可用的提问工具，工具不可用时以普通文本提问。无候选且用户要求通用代码优化时直接进入默认主流水线；用户需要浏览场景时进入 Step 4。需要确认候选时 → 使用可用的交互方式单选展示候选场景（question 文本中附识别证据：命中关键词/指纹文件），并固定附加选项「性能库开发（默认主流水线）」：
- 用户选择某候选场景 → 执行接管协议
- 用户选择「都不对，查看全部场景」或候选集为空 → 进入 Step 4

**Step 4 分页菜单（换一批兜底）**：每批展示 ≤ 4 个场景选项 + 固定项「性能库开发（默认主流水线）」+「换一批」：
- 批次顺序：候选集优先，其余场景按路由表序号轮转；协调者记录已展示场景
- 用户选「换一批」→ 展示下一批未展示场景；全部场景展示完后，「换一批」替换为「手动输入场景」
- 用户选「手动输入场景」→ 按输入内容重新执行 Step 1 匹配；仍无命中 → 提示未识别，默认进入性能库开发主流水线

### 接管协议

```
1. 平台检查：tf-inference-optimizer 及 tf-* 系列 workflow 仅 OpenCode 可用；
   在 Claude Code 下命中 TF 场景时，提示"该 workflow 目前仅在 OpenCode 下可用"并回到路由
2. 可用性检查：若目标 skill 属已拆分的子领域插件（如 kpbot-ms-dpdk、kpbot-ms-golang）且当前未安装，
   提示用户安装对应子领域插件（完整清单见 kpbot-code-optimizer 的 references/domain-plugins.md），不得静默降级
3. 调用 load_skill("<路由目标>")
4. 当前 orchestrator 终止，后续流程完全由目标 workflow 编排
```

用户选择「性能库开发（默认主流水线）」→ 继续本流水线（Phase 0 模式选择 → GatherContext → ...）。

## 架构

```
kpbot-code-optimizer-workflow (Orchestrator)           ← 主 Agent
  ├── 场景路由: 输入识别/源码探测/分页菜单 → 场景 workflow 接管或继续主流水线
  ├── Pre-flight: Sandbox & Permissions Setup
  ├── Phase 0: Mode Selection
  ├── Phase 1: 创建任务列表
  │
  ├── Phase 2: 准备阶段 [inline load_skill]              ← 主 Agent 内联执行
  │    ├── GatherContext
  │    ├── ParseIntent
  │    └── PrepareProject
  │
  ├── Phase 3: 优化轮次循环 (max 5 rounds)
  │    ├── DecomposeTasks [inline load_skill]             ← 主 Agent 内联执行
  │    ├── AnalyzeTestcase [inline load_skill]            ← 主 Agent 内联执行
  │    │
  │    ├── 3.2 [Workflow 模式, 默认]                 ← ⭐ 核心变更
  │    │   ├── Prompt 组装（模板 + SKILL.md 合并填充）
  │    │   └── Workflow({ optimization-round.js })
  │    │        ├── 函数级 pipeline: AnalyzeHotspot → [CallerContext]
  │    │        └── 优化点级 pipeline: Decide → Challenge(3×parallel) → Apply → Verify → [Fix → Re-Verify]
  │    │
  │    ├── 3.2f [Subagent 回退]                      ← Workflow 不可用时
  │    │   └── 逐函数 spawn_subagent() 分发（与 kpbot-code-optimizer 一致）
  │    │
  │    └── 轮次汇总 → 继续/停止?
  │
  └── Phase 4: 多轮最终汇总
```

五层分析模型与 `kpbot-code-optimizer` 一致：轮次循环 → DecomposeTasks（用例级）→ AnalyzeTestcase（测试用例级）→ AnalyzeHotspot（函数级）→ 优化子技能（优化点级）。

## 核心分发协议（CRITICAL）

阶段分发分三种模式：**内联阶段**、**Workflow 委托**（新增）、**Subagent 回退**。

### 内联阶段：主 Agent 直接执行

适用：GatherContext、ParseIntent、PrepareProject、DecomposeTasks、AnalyzeTestcase — 编排准备层，不涉及代码生成。

```
load_skill("<skill-name>")
```

### Workflow 委托：优化核心循环（新增，默认）

适用：Phase 3 的函数级优化循环内的所有阶段。Orchestrator 预先组装 prompt（模板 + SKILL.md 合并），通过 Workflow 工具一次性委托整个优化循环。

```
# Step 1: 组装 prompts
for stage in [analyze-hotspot, ..., fix-code]:
  template = read_file("../kpbot-code-optimizer/prompts/stage.<name>.md")
  skill_content = read_file("skills/<skill-name>/SKILL.md")
  full_prompt = template + skill_content
  填充静态变量，保留 {{动态占位符}}
  assembled_prompts[stage] = full_prompt

# Step 2: 委托 Workflow
Workflow({
  scriptPath: "skills/kpbot-code-optimizer-workflow/workflows/optimization-round.js",
  args: { sub_tasks, prepareProject, prompts: assembled_prompts, ... }
})
```

### Subagent 回退：子代理工具分发

Workflow 不可用时使用，与原 `kpbot-code-optimizer` 行为完全一致：

```
spawn_subagent({
  description: "<阶段名称> 阶段",
  subagent_type: "general-purpose",
  prompt: "<填充了 ${context.xxx} 变量后的完整模板内容>"
})
```

## 协调者状态

```
latest_output: null
current_stage: null
stage_outputs: {}
run_id: null           # YYYYMMDD_HHMMSS，首次生成后不变
context:
  # GatherContext 阶段填入
  user_choice: null        # "function" | "testcase"
  project_path: null
  code_path: null          # 仅函数优化
  function_name: null      # 仅函数优化
  test_cases: null         # 用户选中的用例名列表（逗号分隔）
  test_method: null
  detected_cases: null     # [{name, description, type}]
  gatherContext: null
  # 准备阶段填入（只跑一次）
  parseIntent: null
  prepareProject: null
  decomposeTasks: null     # 每轮重新执行
  testcaseAnalysis: null
  # 轮次循环
  current_round: 0
  max_rounds: 5
  round_results: []
  auto_continue: false
  pipeline_mode: "collaboration"  # "auto" | "collaboration"
  # ═══ Workflow 相关状态（新增） ═══
  use_workflow: true              # 是否使用 Workflow 模式（默认 true）
  prompts_assembled: false        # 本轮 prompts 是否已组装
  assembled_prompts: {}           # { analyzeHotspot, decideOptimization, ... }
  workflow_failed: false          # 本轮 Workflow 是否失败（触发回退）
  # 函数级子任务循环（每轮重置）
  current_sub_task: null
  sub_task_index: 0
  sub_task_results: []      # [{id, function, status, speedup, fix_info, description, optimization_point_results}]
  # 函数级各阶段输出（仅 Subagent 回退模式使用）
  analyzeHotspot: null
  analyzeCallerContext: null
  user_supplemented_points: []
  # 优化点级子循环（仅 Subagent 回退模式使用）
  optimization_point_index: 0
  optimization_point_results: []
  current_optimization_point: null
  decideOptimization: null
  applyOptimization: null
  adversarialReview: null
  verifyOptimization: null
  fixCode: null
  # 版本追踪
  stage_versions:
    GatherContext: 1
    ParseIntent: 1
    PrepareProject: 1
    DecomposeTasks: 1
    AnalyzeTestcase: 1
    AnalyzeHotspot: 1
    AnalyzeCallerContext: 1
    DecideOptimization: 1
    ApplyOptimization: 1
    AdversarialReview: 1
    VerifyOptimization: 1
    FixCode: 1
```

## Stages 配置

与 `kpbot-code-optimizer` 完全相同的 stages 配置，详见原文件 `skill://kpbot-code-optimizer` 的 Stages 配置章节。本文件不重复定义，所有 reviewCriteria 和 post-stage 逻辑保持一致。

## 分发逻辑

当收到用户请求时，按以下流程执行。Phase 2（准备阶段）和 Phase 4（最终汇总）与 `kpbot-code-optimizer` 完全一致，详见原文件。Phase 3 的核心变更如下。

### 前置步骤 0：模式选择

与 `kpbot-code-optimizer` 完全一致：通过 `ask_user` 选择 `collaboration` 或 `auto` 模式，存入 `context.pipeline_mode`。

### 前置步骤：环境预检（Sandbox & Permissions）

与 `kpbot-code-optimizer` 完全一致：检测 sandbox 状态，引导用户选择配置方案。

### Phase 0：信息收集与运行初始化

与 `kpbot-code-optimizer` 完全一致：生成 `run_id`，准备进入 Phase 2。

### Phase 1：创建任务列表

与 `kpbot-code-optimizer` 完全一致：用宿主提供的任务工具创建阶段任务。

### Phase 2：准备阶段（只跑一次）

与 `kpbot-code-optimizer` 完全一致：GatherContext → ParseIntent → PrepareProject，全部由主 Agent 内联执行。

### Phase 3：优化轮次循环

PrepareProject 完成后，进入迭代式优化轮次。

```
round = 1
while round <= max_rounds:
```

#### 3.0 轮次初始化

```
  a. 设置 context.current_round = round
  b. 若 context.pipeline_mode == "auto" 且 round == 1 → context.auto_continue = true
  c. 重置轮次级状态：
     - context.decomposeTasks = null
     - context.sub_task_results = []
     - context.sub_task_index = 0
     - context.workflow_failed = false
     - context.prompts_assembled = false
     - context.assembled_prompts = {}
     - context.stage_versions.DecomposeTasks = 1
  d. 若 round == 1：
     - 将“优化轮次循环”标记为进行中
  e. 创建本轮任务组：
     - 创建“第 ${round} 轮优化”任务（重新 profiling 发现热点 → 分解子任务 → 应用优化）并标记为进行中
```

#### 3.1 执行 DecomposeTasks 和 AnalyzeTestcase

与 `kpbot-code-optimizer` 完全一致，主 Agent 内联执行：

```
  a. DecomposeTasks: load_skill("decompose-tasks")
     → context.decomposeTasks
     → status == "empty" → 退出轮次循环
  b. AnalyzeTestcase: load_skill("analyze-testcase")
     → context.testcaseAnalysis
     → 提取 performance_profile
```

#### 3.2 [Workflow 模式] 优化执行（默认路径） ⭐

本节是 Workflow 集成的核心。Orchestrator 预先组装所有阶段的 prompt，然后委托 Workflow 一次性执行整个优化循环。

##### 3.2.0 Prompt 路径传递（简化版）

协调者**不再手动读取 prompt 文件**。只需确定 prompt 文件目录路径，传给 Workflow。Workflow 内的 agent 在执行时自行读取需要的 prompt 文件。

```
a. 确定 prompt 根路径：
   prompt_root = "<pipeline_root>/skills/kpbot-code-optimizer-workflow/prompts"

   <pipeline_root> 解析：从 skills/kpbot-code-optimizer-workflow/SKILL.md 的真实路径向上两级。
   当 skill 位于 ~/.claude/skills/... 软链接下时使用 resolved path。

b. 无需组装 assembled_prompts 对象。
   无需手动读取任何 prompt 文件。
   标记 context.prompts_assembled = true 即可。
```

##### 3.2.1 调用 Workflow

```
a. 【关键检查】在构造 args 之前，确认以下值非空：
   - context.decomposeTasks.sub_tasks 必须是数组且非空
   - context.prepareProject 必须存在
   - prompt_root 必须是有效的目录路径字符串
   
   若 context.decomposeTasks.sub_tasks 为空数组或 undefined，
   说明 DecomposeTasks 未产生有效子任务，应停止本轮而非调用 Workflow。

b. 构造 Workflow args（⚠️ 所有 8 个字段必须全部包含）：
   workflow_args = {
     run_id: context.run_id,
     round: context.current_round,
     sub_tasks: context.decomposeTasks.sub_tasks,     // ← 必填！数组
     prompt_root: "<上一步确定的 prompt 根路径>",      // ← 必填！字符串路径
     prepareProject: {                                  // ← 必填！对象
       repo: context.prepareProject.repo,
       baseline: context.prepareProject.baseline,
       binary_path: context.prepareProject.binary_path,
       machine: context.prepareProject.machine,
       architecture_file: context.prepareProject.architecture_file,
       microarch_file: context.prepareProject.microarch_file,
       instruction_perf_file: context.prepareProject.instruction_perf_file
     },
     intent: context.parseIntent,
     performanceProfile: context.testcaseAnalysis.performance_profile,
     testMethod: context.test_method
   }

c. 调用 Workflow 工具（⚠️ CRITICAL: args 必须是 JSON 对象，不是字符串）：

   ⛔ 错误写法（会导致 Workflow 把 args 当字符串解析）：
   workflow_result = Workflow({
     scriptPath: "...",
     args: "{\"sub_tasks\": [...], ...}"        ← 这是 JSON 字符串！不能这样！
   })
   workflow_result = Workflow({
     scriptPath: "...",
     args: """
     sub_tasks: [...]
     prompt_root: ...
     """                                       ← 这是 YAML 文本！不能这样！
   })

   ✅ 正确写法（args 是内联 JSON 对象，不要引号包裹）：
   workflow_result = Workflow({
     scriptPath: "<pipeline_root>/skills/kpbot-code-optimizer-workflow/workflows/optimization-round.js",
     args: workflow_args     ← workflow_args 已经是 JSON 对象，直接传入即可
   })

   <pipeline_root> 解析：从 skills/kpbot-code-optimizer-workflow/SKILL.md 的真实路径向上两级。
   当 skill 位于 ~/.claude/skills/... 软链接下时使用 resolved path。

d. 若 Workflow 调用成功：
   - context.sub_task_results = workflow_result.sub_task_results
   - 记录统计：optimization_points_total / applied_count / skipped_count / failed_count
   - 跳转到 3.3 轮次收尾

e. 若 Workflow 调用失败（抛出异常、返回错误、或超时 >30min）：
   - log "Workflow 执行失败：<错误信息>。回退到 Subagent 模式。"
   - context.workflow_failed = true
   - 跳转到 3.2f [Subagent 回退模式]
```

##### 3.2.2 处理 Workflow 结果

```
a. 验证结果结构：
   - workflow_result.sub_task_results 非空
   - 每个 sub_task_result 含 id/function/status/optimization_point_results

b. 同步到协调者状态：
   - context.sub_task_results = workflow_result.sub_task_results

c. 清理临时文件：
   cd <repo.path> && rm -f perf.data perf.data.old spe_*.data core.* *.o *.tmp 2>/dev/null

d. 进入 3.3 轮次收尾
```

#### 3.2f [Subagent 回退模式] 函数级子任务循环

当 Workflow 不可用时（`context.workflow_failed == true` 或 Workflow 工具不存在），使用与 `kpbot-code-optimizer` 完全一致的 子代理分发逻辑。

回退触发条件：
- Workflow 工具不可用（旧版 Claude Code）
- Workflow 脚本语法错误
- Workflow 执行超时（>30min）
- 用户通过阶段确认明确要求 Subagent 模式

回退执行逻辑详见 `skill://kpbot-code-optimizer` 的「函数级子任务循环」和「优化点级子循环」章节。核心流程：

```
for sub_task in sub_tasks:
  spawn_subagent({ prompt: "<analyzeHotspot 模板填充>", ... })
  for opt_point in optimization_points:
    spawn_subagent({ prompt: "<decideOptimization 模板填充>", ... })
    if confirmed:
      # AdversarialReview → Apply → Verify → [FixCode → Re-Verify]
      spawn_subagent({ ... })
```

**注意**：Subagent 回退模式下，AnalyzeCallerContext 和用户补充优化点的交互逻辑与 `kpbot-code-optimizer` 完全一致，但不享受 Workflow 的并行化和结构化验证。

#### 3.3 轮次收尾

与 `kpbot-code-optimizer` 完全一致：

```
  a. 汇总本轮结果
  b. 将“第 ${round} 轮优化”标记为完成
  c. 终止判断（applied_count == 0 或用户选择停止）
  d. 安全阀（round > max_rounds）
```

#### 3.4 轮次间清理

与 `kpbot-code-optimizer` 完全一致：确保 working tree 干净。

### Phase 4：多轮最终汇总

与 `kpbot-code-optimizer` 完全一致。从 `context.round_results` 提取数据，按 `../kpbot-code-optimizer/prompts/partials/final-summary.md` 格式汇总。

## 模板变量填充规则

Workflow 模式下，变量分两层填充：

| 填充时机 | 填充者 | 变量类型 | 示例 |
|---------|--------|---------|------|
| Prompt 组装时 | Orchestrator | 静态上下文 | `${context.prepareProject}`, `${context.parseIntent}` |
| Workflow 运行时 | Workflow JS | 动态上下文 | `{{SUB_TASK}}`, `{{OPT_POINT}}`, `{{ANALYZE_HOTSPOT_RESULT}}` |

完整变量映射表详见 `skill://kpbot-code-optimizer` 的「模板变量填充规则」章节，两者一致。

## 阶段总结与确认协议

与 `kpbot-code-optimizer` 完全一致：
- Workflow 模式：Workflow 返回后 Orchestrator 生成总结，写入报告文件，根据 `pipeline_mode` 决定是否询问用户确认
- Subagent 回退模式：每阶段完成后确认

## Review Loop 实现

Workflow 模式下，review 在 Workflow 内部通过 JSON Schema 验证实现。`agent({ schema: SCHEMA })` 确保返回合法 JSON，不满足 schema 时自动重试（最多 3 次）。

Subagent 回退模式下，与 `kpbot-code-optimizer` 的内联 review 完全一致。

## 复用清单

本 Skill 复用以下现有资源，不重复定义：

| 资源 | 路径 | 用途 |
|------|------|------|
| Workflow Prompt 文件 | `skills/kpbot-code-optimizer-workflow/prompts/*.md` | 预清洗的完整 agent prompt（模板+SKILL.md 合并，去除任务创建与技能加载等平台指令，保留 ask_user 交互） |
| 最终汇总格式 | `../kpbot-code-optimizer/prompts/partials/final-summary.md` | Phase 4 输出格式（复用原文件） |
| 子 Skill 脚本 | `<config>/skills/arm-instructions-query/scripts/` 等（安装后平铺布局） | Workflow agent 通过命令行调用（复用原文件） |
| 微架构文档 | `skills/kunpeng-microarch/` | 性能分析参考（复用原文件） |
| Workflow 脚本 | `skills/kpbot-code-optimizer-workflow/workflows/optimization-round.js` | 优化核心循环编排 |

## 与 kpbot-code-optimizer 的差异总结

| 维度 | kpbot-code-optimizer | kpbot-code-optimizer-workflow |
|------|------------------|---------------------------|
| Phase 3 优化执行 | 逐函数 spawn_subagent() 分发 subagent | Workflow 委托（pipeline + parallel） |
| 函数级并行 | 串行 for 循环 | pipeline() 多函数并行分析 |
| AdversarialReview | 串行 3 轮 challenge_round | parallel() 3 路并行 skeptics |
| 结构化输出 | 手动解析 JSON | agent({ schema }) 自动验证 |
| 控制流 | LLM 理解自然语言控制流 | 确定性 JS 控制流 |
| 回退机制 | N/A | Workflow 失败 → Subagent 回退 |
| Skill 内容引用 | subagent 自行加载子技能 | Orchestrator 预组装到 prompt |
| 用户交互 | 5 个交互点 | 3 个（Workflow 内无交互） |
