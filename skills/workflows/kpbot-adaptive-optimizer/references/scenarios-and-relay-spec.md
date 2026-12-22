# S1–S5 场景编排规范与人工摆渡接力契约

## 1. 六维资产三态语法

CLI 传入的资产参数支持 `<state>` 或 `<state>:<zone_or_access>` 简写：
- `direct`：当前环境直接可用（可附修饰如 `direct:readonly`、`direct:writable`）
- `manual_relay`：存在于隔离区（建议附区域标签，如 `manual_relay:build-zone`、`manual_relay:prod-testbed`；同一 `zone` 内相邻的摆渡动作会合并为同一个摆渡包，减少人工来回次数）
- `absent`：完全缺失

## 2. 五大典型场景路由矩阵

| 原型代码 | 典型用户输入 | 交付上限 | 核心编排规则 |
|---|---|---|---|
| `S1_OFFLINE_TELEMETRY` | 只有离线火焰图 SVG/folded + Top-Down CSV | `Tier-D` | 仅选 `offline_capable=true` 的解析/顾问 skills（`flamegraph-parsing`、`topdown-analysis-advisor`、`topdown-quality-diagnosis`、`opt-quantify-and-decide`）；强制挂载 `adversarial-review`；必须输出最小补采命令单 |
| `S2_SOURCE_ONLY` | 只有源码目录，无运行机/压测 | `Tier-C` | `gather-context` → `analyze-hotspot` + `analyze-caller-context` → `decide-optimization` + `compiler-flag-tuning` → `apply-optimization`（+ 命中的领域专项 skill）→ 验证降级为 `binary-compile-forensics`（有本地交叉编译时）+ `adversarial-review` |
| `S3_RUNTIME_BLACKBOX` | 有运行环境（可采/可调参），无源码 | `Tier-B` | 过滤全部 `mutates_source=true` skills；`opt-onboarding-and-baseline` + `use-analysis` → `kptools-perf-collect` + `kptools-kperf-topdown-capture` + `binary-compile-forensics` → `allocator-ab-trial` / 配置调优 → `alternating-ab-protocol` + `opt-acceptance-gate`（无基准时降级 `adversarial-review`） |
| `S4_SOURCE_RUNTIME_NO_BUILD` | 有源码 + 有运行环境，无编译环境 | `Tier-B-DualTrack` | 白盒实机诊断（实机采集 + 源码行级映射）→ `plan` 节点之后**强制拆成双轨**：<br>• **Track A (`A_runtime_tune`)**：非编译态配置/运行时/亲和性/分配器调优 → 实机验证（`L1_MEASURED`）<br>• **Track B (`B_source_patch`)**：精准源码补丁 `git diff` → `adversarial-review` + 外部编译交付手册（`L3_INFERRED`） |
| `S5_ISOLATED_RELAY` | 源码/编译/运行齐全但处于隔离区 | `Tier-A-Relay` | 按 `zone` 边界自动切段，插入 `RELAY_CHECKPOINT`：<br>• `relay_collect`（运行区采集包）<br>• `relay_build`（编译区构建与反汇编导出包）<br>• `relay_verify`（运行区部署与 AB 压测验收包）<br>本地段全自动分析改码与静态核验，跨区段通过 `handoff/` ↔ `inbox/` 接力 |

## 3. 人工摆渡包目录规范（`handoff/<checkpoint_id>/`）

每次 `adaptive_ctl.py relay-pack` 生成如下结构：
- `manifest.json`：记录 `schema_version`、`checkpoint_id`、`zone`、`relay_kind`（`collect` / `build` / `verify` / `custom`）、`title`、`covered_skills`、`created_at`、`patches`、`inbox_dir`
- `README.md`：包含目标执行区、前置确认项、一键执行命令、回传文件清单与恢复命令
- `run_relay.sh`：自包含 Bash 脚本，支持通过环境变量覆盖目标进程/命令，运行结束自动将采集或压测产物归集到输出目录
- `expected_outputs.json`：定义必须回传的文件列表（`filename`、`required`、`min_bytes`、`description`，以及可选内容校验字段 `contains`、`contains_any`、`json_fields`）
- `patches/`：若涉及代码或配置变更，集中存放待应用的 `.patch` / 配置文件

## 4. 回传验真规范（`inbox/<checkpoint_id>/`）

执行 `adaptive_ctl.py relay-ingest` 时强制检查：
1. `expected_outputs.json` 中所有 `required: true` 文件均存在于 `inbox/<checkpoint_id>/`；
2. 每个必需文件字节数 `>= min_bytes`（默认 `>= 1` 字节），且满足可选 `contains` / `contains_any` / `json_fields` 内容与格式约束；未知额外文件单列在 `extra_files` 中，不混入 `verified_files`；
3. 为每个通过校验的文件计算 SHA-256 摘要，并自动以 `confidence: "L3_INFERRED"`、`pending_adjudication: true` 追加记录到 `evidence_ledger.json`（原始文件上传只代表完整性校验通过，须经后续本地静态核验或 `opt-acceptance-gate` 裁决节点后方可升格为 `L2_STATIC_PROVEN` / `L1_MEASURED`）；
4. 若校验不通过，返回 `status: "incomplete"` 与 `missing_required` / `invalid_format` 明细，状态保持 `RELAY_WAIT`。

## 5. 证据置信度与防幻觉规则

- `L1_MEASURED`：仅限经过 `alternating-ab-protocol` / `opt-acceptance-gate` 或同机对照压测验证的条目。
- `L2_STATIC_PROVEN`：仅限经过目标架构编译并由 `binary-compile-forensics` / `objdump` 反汇编确证指令变化的条目。
- `L3_INFERRED`：所有离线火焰图/Top-Down 归因、纯静态源码评审与未实测补丁必须标为 `L3_INFERRED`。
