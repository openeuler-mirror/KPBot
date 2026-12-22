# `kpbot-adaptive-optimizer` 详细架构与设计文档

> **版本**：v1.0 (MVP Design)  
> **定位**：KPBot 资产感知动态工作流合成与性能优化探索编排器（Adaptive Skill Composer）  
> **核心理念**：不假设环境全要素齐全；按“已有资产三态画像 → 能力硬过滤 → 动态 DAG 合成 → 环境边界自动切段接力 → 执行期按新证据重规划”完成任意残缺/隔离条件下的性能优化探索。

---

## 1. 背景、痛点与定位边界

### 1.1 现有工作流的刚性假设
KPBot 已沉淀 600+ 领域与工具 skills，但现有主力工作流大多假定“全要素直连”：
- `kpbot-code-optimizer` / `kpbot-code-optimizer-workflow`：要求本地源码可构建、可运行测试与基准。
- `kpbot-app-tuner`：要求可直连运行环境采集与调优。
- `kpbot-evo-optimizer` / `kpbot-rsi-optimizer`：要求独占物理核、本地编译或冻结的官方 `eval.sh` 闭环评测。

在真实客户现场和鲲鹏性能攻关中，最常见的是**部分资产缺失**或**物理隔离**的场景：
1. **S1**：只有离线火焰图 + Top-Down 数据（无源码、无运行机、无编译机）。
2. **S2**：只有源代码，没有运行环境（甚至没有目标架构编译环境）。
3. **S3**：有运行环境（可采/可调参），但是没有源代码。
4. **S4**：有源代码和运行环境，但是没有编译环境（不能重编二进制）。
5. **S5**：源码、编译环境、运行环境三者齐全，但处于隔离区（堡垒机/跨网段/独立编译机），必须通过**人工摆渡操作**打通全流程。

### 1.2 与现有工作流的协作关系
`kpbot-adaptive-optimizer` 是**顶层探索与动态编排元工作流（Meta-Orchestrator）**：
- **资产残缺、物理隔离或瓶颈不明时**：动态检索并拼装 KPBot 原子 skills 生成专属 DAG 执行。
- **资产全部 `direct` 且命中成熟闭环时**：可一键委托给对应重型流水线（如源码全闭环 → `kpbot-code-optimizer-workflow`，黑盒全闭环调参 → `kpbot-app-tuner`），避免重复造轮子。

---

## 2. 核心数据模型

### 2.1 六维资产 × 三态可达性矩阵（`context_manifest.json`）

每项核心能力不再用布尔值（有/无），而是采用**三态可达性（Reachability）**：
- `direct`：当前 Agent 会话可直接读取/执行。
- `manual_relay`：能力存在于物理隔离环境，Agent 生成标准化**人工摆渡包（Handoff Bundle）**，由用户带到目标区执行并回传结果。
- `absent`：完全缺失，触发能力过滤与验证降级。

六维资产定义如下：

| 资产键 | 含义 | 可选权限/细分修饰 (`access` / `details`) |
|---|---|---|
| `source` | 业务/组件源码 | `readonly` / `writable`，语言、源码路径、是否 Git 仓库 |
| `build` | 构建与编译链 | `target_arch`（`aarch64` / `x86_64` / `cross`）、构建命令 |
| `binary` | 编译产物（ELF/SO/JAR） | 是否有符号表/debuginfo、二进制路径 |
| `runtime` | 运行环境/目标机 | `readonly` / `config_writable` / `deployable`、是否远端 SSH |
| `telemetry` | 性能观测数据 | `offline_files`（已有火焰图/Top-Down/perf/日志）或 `live_collect`（可实时采集） |
| `benchmark` | 压测与正确性验证 | `unit_only` / `microbench` / `e2e_ab`、压测与回滚命令 |

`context_manifest.json` Schema 示例：
```json
{
  "schema_version": "1.0",
  "run_id": "20261221-183000-a1b2c3",
  "interaction_mode": "guided-pipeline",
  "problem_statement": "排查服务 CPU 利用率高且 P99 延迟抖动",
  "domain_hints": ["cpp", "protobuf"],
  "assets": {
    "source":    {"state": "direct",       "access": "writable",        "paths": ["./src"]},
    "build":     {"state": "manual_relay", "access": "target_aarch64",  "zone": "build-zone"},
    "binary":    {"state": "manual_relay", "access": "with_symbols",    "zone": "build-zone"},
    "runtime":   {"state": "manual_relay", "access": "config_writable", "zone": "prod-testbed"},
    "telemetry": {"state": "manual_relay", "access": "live_collect",    "zone": "prod-testbed"},
    "benchmark": {"state": "manual_relay", "access": "e2e_ab",          "zone": "prod-testbed"}
  },
  "deliverable_tier": "Tier-A-Relay",
  "scenario_archetype": "S5_ISOLATED_RELAY"
}
```

### 2.2 四级交付上限（Deliverable Tier）与证据置信度标签

编排器根据 `assets` 自动计算本次任务的**交付上限**，在开局明确告知用户，杜绝超范围承诺：

| 等级 | 触发条件 | 交付物形态 | 强制置信度标签 |
|---|---|---|---|
| **Tier-A** | `source` + `build` + `runtime` + `benchmark` 均非 `absent`（全 `direct` 为 `Tier-A`，含 `manual_relay` 为 `Tier-A-Relay`） | 经实测 AB/BA 验收的源码/全栈最优补丁与配置 | `L1_MEASURED` |
| **Tier-B** | `runtime` 非 `absent` 且 `source` 或 `build` 为 `absent` | （S3）实测验收的系统/运行时配置调优；（S4）**A 轨**当场实测调参闭环 + **B 轨**待外部编译的源码补丁包 | A 轨 `L1_MEASURED` / B 轨 `L2_STATIC_PROVEN` 或 `L3_INFERRED` |
| **Tier-C** | `source` 或 `binary` 为 `direct`，但 `runtime` 为 `absent` | 静态/反汇编确证的源码补丁或编译器选项包 + 编译与实测操作手册 | `L2_STATIC_PROVEN`（有静态编译/反汇编）/ `L3_INFERRED` |
| **Tier-D** | 仅 `telemetry`（离线数据）为 `direct` 或纯只读诊断 | 分层根因假设树 + 优先级调优清单 + 最小补采命令单 | `L3_INFERRED`（离线实证归因，未实测验收） |

**证据分级铁律**：在 `evidence_ledger.json` 和最终交付报告中，每一条结论与改动建议都必须携带 `L1_MEASURED` / `L2_STATIC_PROVEN` / `L3_INFERRED` 标签；凡无 `L1_MEASURED` 实测验收的方案，验证槽位**强制挂载 `adversarial-review`** 做反方质询。

---

## 3. 双交互模式与运行时状态机

启动时由用户二选一，且执行过程中允许随时切换（`switch-mode`）：

1. **`interactive`（交互式探索模式）**
   - 每完成一个 Phase（`probe` / `diagnose` / `plan` / `act` / `verify`）自动停在 `PHASE_PAUSE`；
   - 展示当前黑板证据、待消歧假设、推荐的下一批 skill，由用户确认、修改或追加新材料后推进。
2. **`guided-pipeline`（半自动流水线模式）**
   - 开局完成 `INIT_PROBE` 与 `PLAN_DAG`，用户一次性确认专属工作流后，自动连续跑完所有 `direct` 节点；
   - 仅在以下两类硬断点自动挂起并落盘 checkpoint：
     - **`RELAY_WAIT`**：跨环境边界需要人工执行摆渡包；
     - **`REPLAN_GATE`**：中间诊断命中高价值领域专项 skill（如发现热点在 Protobuf / RocksDB / vLLM），请求确认动态改写下游 DAG。

```mermaid
stateDiagram-v2
    [*] --> INIT_PROBE: 启动并探测资产三态
    INIT_PROBE --> PLAN_DAG: 生成 context_manifest.json
    PLAN_DAG --> USER_CONFIRM: 输出动态 DAG + 交付 Tier + 选交互模式
    USER_CONFIRM --> EXEC_SEGMENT: 确认启动
    USER_CONFIRM --> INIT_PROBE: 补充资产或修改目标

    EXEC_SEGMENT --> EXEC_SEGMENT: 同段 direct 节点连续执行
    EXEC_SEGMENT --> PHASE_PAUSE: interactive 模式阶段结束
    EXEC_SEGMENT --> RELAY_WAIT: 触达 manual_relay 边界（生成摆渡包）
    EXEC_SEGMENT --> REPLAN_GATE: 新证据触发领域路由或资产升级
    EXEC_SEGMENT --> DELIVER: 所有节点完成

    PHASE_PAUSE --> EXEC_SEGMENT: 用户确认继续
    PHASE_PAUSE --> REPLAN_GATE: 用户调整方向或补充新资产

    RELAY_WAIT --> EXEC_SEGMENT: 用户回传产物并通过 inbox 校验
    RELAY_WAIT --> REPLAN_GATE: 摆渡失败或需调整采集项

    REPLAN_GATE --> USER_CONFIRM: 重算增量 DAG（保留已有黑板）
    DELIVER --> [*]
```

---

## 4. 能力索引扩展与动态工作流合成算法

### 4.1 `capabilities.json` 增量 Schema（向后兼容）
在 `tools/build_capability_index.py` 中为每条 skill 记录增量生成 `adaptive` 元数据块（支持 `skill.yaml` 中的 `adaptive:` 字段显式覆写，未显式声明时基于 `execution`、`layer`、`domain`、`tags` 与 `SKILL.md` 正文做确定性规则推导）：

```json
"adaptive": {
  "phase_roles": ["diagnose"],
  "requires_assets": ["telemetry"],
  "optional_assets": ["source", "binary"],
  "provides": ["microarch_diagnosis", "bottleneck_classification"],
  "offline_capable": true,
  "relay_scriptable": false,
  "degrades_to": []
}
```

5 个标准槽位（`phase_roles`）与典型 KPBot Skill 映射：

| 槽位 | 职责 | 典型 KPBot Skills |
|---|---|---|
| `probe` | 环境摸底、资产与源码指纹识别 | `opt-onboarding-and-baseline`, `use-analysis`, `binary-compile-forensics`, `gather-context` |
| `diagnose` | 离线解析、实时采集、微架构/热点归因 | `flamegraph-parsing`, `flamegraph-libopt`, `topdown-analysis-advisor`, `topdown-quality-diagnosis`, `kptools-perf-collect`, `kptools-kperf-topdown-capture`, `kunpeng-pmu-event-remap`, `arm-spe-analysis`, `analyze-hotspot`, `analyze-caller-context`, `opt-instruction-attribution`, `register-pressure-analysis`, `kunpeng-microarch` |
| `plan` | 方案决策、收益量化、库选型、调优策略 | `decide-optimization`, `opt-quantify-and-decide`, `performance-library-selection`, `compiler-flag-tuning`, `compiler-optimization`, `allocator-ab-trial` |
| `act` | 代码改写、系统/运行时参数调优、脚本生成 | `apply-optimization`, `apply-generic-optimization`, `apply-vectorization`, `fix-code` + 各领域专项 skill（如 `protobuf-optimization`、`hashmap-optimization`、`rocksdb-*`） |
| `verify` | AB 实测验收、静态反汇编门控、对抗评审 | `alternating-ab-protocol`, `opt-acceptance-gate`, `opt-anti-fake-speedup`, `verify-optimization`, `adversarial-review` |

### 4.2 三态检索与两阶段 DAG 合成

**阶段 1：确定性硬过滤（`query_adaptive_skills`）**
对 `capabilities.json` 中的 600+ skills 按当前 `context_manifest.json` 分类：
- `runnable_direct`：所有 `requires_assets` 均为 `direct`（且满足只读/写权限约束）；
- `runnable_relay`：存在至少一项 `requires_assets` 为 `manual_relay`（且无 `absent`），且该 skill 为 `relay_scriptable=true` 或属于 `probe/diagnose/verify` 阶段；
- `blocked_missing_asset`：至少一项 `requires_assets` 为 `absent`（记录缺失原因供用户查看“补齐什么就能解锁”）。

**阶段 2：骨架拼装 + 降级替换 + 环境切段（`workflow_composer.py`）**
1. 按 `probe → diagnose → plan → act → verify` 骨架选取 Top 候选项，并检查**双轨规则**（如 S4 自动把 `act` 拆成 `act_runtime_tune` 与 `act_source_patch` 两条并行分支，把 `verify` 拆成实测验收与对抗评审）。
2. 若 `verify` 槽位因缺失 `benchmark`/`runtime` 无法选入 `alternating-ab-protocol`，自动降级为 `binary-compile-forensics`（静态/反汇编核验）+ `adversarial-review`。
3. **自动切段（Segment Partitioning）**：遍历拓扑序节点，每当相邻节点的 `execution_zone` 从 `local` 切换到隔离 `zone`（即 `execution_mode == "manual_relay"`）时，自动生成一段 `RELAY_CHECKPOINT` 节点，串联成可执行、可挂起、可续传的 `dynamic_workflow.json`。

---

## 5. 人工摆渡接力协议与共享证据黑板

### 5.1 标准化摆渡包（`handoff/<checkpoint_id>/`）
每次进入 `RELAY_WAIT`，执行 `python3 adaptive_ctl.py relay-pack --run-dir <run_dir> --checkpoint-id <id>`（内部调用 `relay_bundle.py:pack_handoff`），在 `.kpbot/adaptive/<run_id>/handoff/<checkpoint_id>/` 生成自包含目录：

```text
handoff/relay_01_collect/
├── manifest.json          # schema_version、checkpoint_id、zone、relay_kind、title、covered_skills、created_at、patches、inbox_dir
├── README.md              # 人类可读操作卡：在哪里执行、怎么执行、把什么放回哪里
├── run_relay.sh           # 自包含可执行脚本（含安全只读/回滚说明与产物打包）
├── patches/               # （可选）源码补丁 diff 或配置文件变更包
└── expected_outputs.json  # 约定回传文件名、非空最小字节及可选 contains / contains_any / json_fields 校验规则
```

### 5.2 回传验真与断点续传（`inbox/<checkpoint_id>/`）
用户在隔离环境执行完毕后，将产物放入 `.kpbot/adaptive/<run_id>/inbox/<checkpoint_id>/`（或在对话中贴出路径/文本），执行 `python3 adaptive_ctl.py relay-ingest --run-dir <run_dir> --checkpoint-id <id>`（内部调用 `relay_bundle.py:ingest_inbox`）：
1. 对照 `expected_outputs.json` 校验必需文件是否存在、字节数 `>= min_bytes`、满足可选 `contains` / `contains_any` / `json_fields` 格式契约，并计算 SHA-256；未知额外文件单列为 `extra_files`，不混入 `verified_files`；
2. 校验通过 → 按 `confidence: "L3_INFERRED"` 与 `pending_adjudication: true` 写入 `evidence_ledger.json`（仅在后续本地静态审计或 `opt-acceptance-gate` 裁决节点完成后才可升格为 `L2_STATIC_PROVEN` / `L1_MEASURED`），标记该 `RELAY_CHECKPOINT` 为 `completed`，将状态机从 `RELAY_WAIT` 恢复为 `EXEC_SEGMENT`；
3. 校验缺失或格式异常 → 精确报告 `missing_required` 与 `invalid_format` 明细，保持 `RELAY_WAIT` 等待补齐，绝不带着脏数据推进下游。

### 5.3 共享证据黑板（`evidence_ledger.json`）
为避免改造 600+ 既有 skills 的 I/O 格式，所有节点执行完毕后由编排器按统一信封写入黑板，下游节点只读黑板摘要与挂载的原件路径：

```json
{
  "run_id": "...",
  "entries": [
    {
      "entry_id": "ev-001",
      "node_id": "n2_diagnose_offline",
      "skill_id": "topdown-analysis-advisor",
      "phase": "diagnose",
      "confidence": "L3_INFERRED",
      "summary": "Backend Bound 62%（Memory Bound 48% + Core Bound 14%），火焰图热点集中在 ParseMessage (34%)",
      "artifacts": [{"path": "inbox/flamegraph.svg", "sha256": "..."}],
      "hypotheses": ["L3 cache miss 导致访存停顿", "小对象高频分配触发锁竞争"],
      "open_questions": ["缺少 L3/DRAM 实测带宽与 LLC-load-misses 占比"],
      "replan_triggers": ["protobuf"]
    }
  ]
}
```

---

## 6. 五大核心场景（S1–S5）动态 DAG 示例

### S1：离线火焰图 + Top-Down（Tier-D）
```mermaid
flowchart LR
    P["Probe: 盘点离线文件指纹 (direct)"] --> D1["Diagnose: flamegraph-parsing (direct)"]
    P --> D2["Diagnose: topdown-analysis-advisor (direct)"]
    D1 --> PL["Plan: opt-quantify-and-decide (direct)"]
    D2 --> PL
    PL --> V["Verify: adversarial-review (direct, 降级门控)"]
    V --> O["交付: 根因归因 + 调优清单 + 最小补采单 (L3_INFERRED)"]
```

### S2：只有源码，无运行环境（Tier-C）
```mermaid
flowchart LR
    P["Probe: 源码与构建指纹识别 (direct)"] --> D["Diagnose: analyze-hotspot + analyze-caller-context (direct)"]
    D --> PL["Plan: decide-optimization + compiler-flag-tuning (direct)"]
    PL --> A["Act: apply-optimization / 领域专项补丁 (direct)"]
    A --> V["Verify: binary-compile-forensics(可选) + adversarial-review (direct)"]
    V --> O["交付: 源码补丁集 + 编译与实测手册 (L2/L3)"]
```

### S3：有运行环境，无源码（Tier-B）
```mermaid
flowchart LR
    P["Probe: opt-onboarding-and-baseline + use-analysis (direct)"] --> D1["Diagnose: kptools-perf-collect + kptools-kperf-topdown-capture (direct)"]
    D1 --> D2["Diagnose: binary-compile-forensics (direct, 符号/反汇编)"]
    D2 --> PL["Plan: allocator-ab-trial + 系统/运行时调优决策 (direct)"]
    PL --> A["Act: 系统内核/NUMA/运行时配置调优 (direct, 含回滚脚本)"]
    A --> V["Verify: alternating-ab-protocol + opt-acceptance-gate (direct)"]
```

### S4：有源码 + 运行环境，无编译环境（Tier-B 双轨交付）
```mermaid
flowchart LR
    P["Probe: 源码指纹 + 运行环境基线 (direct)"] --> D["Diagnose: 实机 perf/火焰图 + 源码白盒映射 (direct)"]
    D --> PL["Plan: 双轨分流决策 (direct)"]
    PL --> A1["A轨 Act: 非编译态配置/参数/亲和性调优 (direct)"]
    A1 --> V1["A轨 Verify: alternating-ab-protocol 实测验收 (L1_MEASURED)"]
    PL --> A2["B轨 Act: 精准源码补丁 git diff (direct)"]
    A2 --> V2["B轨 Verify: adversarial-review + 外部编译验证包 (L3_INFERRED)"]
```

### S5：源码 / 编译 / 运行齐全但物理隔离（Tier-A-Relay 分段接力）
```mermaid
flowchart LR
    S0["Seg-0 本地: 源码指纹 + 采集方案 (direct)"] --> R1["RELAY_01: 运行区采集包 (manual_relay)"]
    R1 --> S1["Seg-1 本地: 白盒归因 + 生成源码补丁 (direct)"]
    S1 --> R2["RELAY_02: 编译区构建与反汇编包 (manual_relay)"]
    R2 --> S2["Seg-2 本地: 二进制静态核验 (direct)"]
    S2 --> R3["RELAY_03: 运行区部署 + 交替 AB 压测包 (manual_relay)"]
    R3 --> S3["Seg-3 本地: opt-acceptance-gate 统计裁决 (direct)"]
```

---

## 7. MVP 工程架构与目录规划

在 `KPBot-adaptive-optimizer` 中落地以下模块（严格遵守 KPBot 包管理与目录治理规范）：

- **能力索引增强**：
  - `tools/build_capability_index.py`：构建 `catalog/capabilities.json`，内置 `adaptive` 三态资产元数据推导与 `--check` 幂等校验。
- **插件包与工作流 Skill**：
  - `skills/packages/kpbot-adaptive-optimizer/.claude-plugin/plugin.json`
  - `skills/workflows/kpbot-adaptive-optimizer/skill.yaml`
  - `skills/workflows/kpbot-adaptive-optimizer/SKILL.md`（完整编排规范、双模式协议、门控铁律与 CLI 用法）
  - `skills/workflows/kpbot-adaptive-optimizer/references/scenarios-and-relay-spec.md`（S1–S5 参考路由、摆渡包规范、证据分级准则）
  - `skills/workflows/kpbot-adaptive-optimizer/scripts/adaptive_ctl.py`（统一 CLI 入口：`init` / `plan` / `status` / `next` / `record` / `relay-pack` / `relay-ingest` / `replan` / `switch-mode` / `render-html`）
  - `skills/workflows/kpbot-adaptive-optimizer/scripts/asset_probe.py`（工作区与资产三态探测、领域指纹识别、S1–S5 场景与 Tier 判定）
  - `skills/workflows/kpbot-adaptive-optimizer/scripts/workflow_composer.py`（三态能力检索、硬过滤、5 槽位 DAG 合成、S4 双轨分流、S5 自动切段、降级替换与 HTML 拓扑可视化导出）
  - `skills/workflows/kpbot-adaptive-optimizer/scripts/relay_bundle.py`（标准化摆渡包打包、回传校验与共享证据黑板更新）
- **自动化测试**：
  - `tests/workflows/test_adaptive_optimizer.py`：覆盖能力索引 `adaptive` 字段与无 PyYAML 字节幂等性、S1–S5 五大场景动态 DAG 合成断言、双交互模式切换、S4 双轨拆分、S5 全流程人工摆渡打包→内容/格式/SHA-256 校验→断点续传、DAG 依赖门控、HTML 防 XSS，以及中途新增资产/领域触发 `replan`。
