---
name: kpbot-rsi-optimizer
description: 基于进化智能体团队（EAT）与递归自我改进（RSI）的鲲鹏全栈性能优化工作流。当单轮或固定阶段流水线遭遇性能平台期、瓶颈跨系统调优与源码改动多层耦合、需要在预算边界内自主演化多角色诊断与攻关团队、要求跨节点同窗取证与 USE 业务容量上界算账、或需要 Harness 独立四态基线裁决与跨服务经验复验晋级时使用。交付经官方评测核验的晋级基线、演进账本与可复验经验候选。
---

# 鲲鹏自治进化性能优化工作流（EAT-RSI）

本工作流实现 **Supervisor 动态角色进化 + TeamAgent 分阶段执行 + Harness 独立四态基线裁决 + 跨服务经验复验晋级** 的双环性能优化闭环，统一覆盖不改源码的系统/运行时调优（`tune`）与源码/算子级深度优化（`optimize`）。

## 核心铁律

1. **零命令行全托管交互**：`${SKILL_DIR}/scripts/*.py` 均为 Agent 内部确定性工具——**严禁把命令行操作、手写 `eval.sh` 或手工启停后台进程甩给用户**；环境摸底、评测脚本合成、基线锁定、循环启动及暂停/查进度均由当前 Agent 自动代劳。
2. **Supervisor 只产团队配置，绝不手写解法或代跑验证**：Supervisor 回合仅执行只读证据审阅与技能目录查询，唯一产出为 `TEAM_CONFIG.md`；严禁在 Mode B 下亲自跑 `perf`、改业务源码或在实现角色交卷后手动重跑全量单测（二次护栏直接编入 `eval.sh` + `eval_spec.yaml` 的 `guardrails` 由 Harness 统一裁决）。
3. **角色职责边界与时间盒防重复**：只读诊断角色限时 10~15 min（只做归因与轻量探针，禁止做完整原型实现与全量 sweep）；实现角色限时 20~30 min（直接落盘 `<iter_dir>/candidate_manifest.json`，不重复做 Harness 已覆盖的评测）。
4. **Harness 独立四态裁决与裁判只读红线**：禁止采信角色自报分数，禁止未过裁决就 `git commit`（严禁任何角色自行 `git commit` 或 `git push`），**更严禁在运行中途修改 `${SKILL_DIR}/scripts/*.py` 裁判/Harness 脚本源码**（若需调整护栏口径，仅能经用户授权通过 `init` 参数或修订 `eval_spec.yaml` 配置，且 `eval_spec.yaml` 为 JSON 兼容格式，勿用 `sed` 文本编辑）。唯有 `rsi_adjudicate.py` 核验目标现场身份并跑过冻结官方评测判为 **`ACCEPT`** 时，才推进 `accepted_baseline.json` 并按轮自动沉淀**独立可复验成果**（代码仓变更默认自动切出独立本地分支 `kpbot/rsi/<run_id>` 提交 `git commit` + `.patch`，**绝不直接提交到 `master`/`main` 或原基线分支**；不便提交时保存独立补丁；非代码系统/参数调优生成每轮 `OPTIMIZATION_RECORD.md` 与总索引 `OPTIMIZATION_INDEX.md`，并由裁决器自动重渲染 `EVOLUTION_HISTORY.md`）。
5. **平台期即当前团队结构的局限**：未获可比参照与对照实验证实达到硬件资源上限前，不得轻信“已无优化空间”；Supervisor 须通过重构诊断/测量/实现角色打破平台期。

## 起点与 Gate 0（静默摸底 → 智能带默认值提问 → 自动建桩启动）

用户只需一句话加载本技能，Agent 按以下三步全自动衔接（若用户意图为查询/控制运行中的后台任务，直接执行文末「自然语言运维托管」）：

1. **Step 0.1 静默摸底（提问前先自动探测实情）**：立即运行一键预检并快速查看识别出的构建/压测文件（遵循 [陌生环境接手与基线锁定](skill://opt-onboarding-and-baseline) 规范）：

```bash
python3 "${SKILL_DIR}/scripts/rsi_harness.py" preflight --project-dir "<project_dir>"
```

   从返回的 JSON 中提取硬件拓扑（含无内存 NUMA 节点、NPU、`perf_event_paranoid` 权限与空闲绑核建议 `recommended_pin_core`）、跨模块均衡识别的 `repo_modules` 与构建/压测候选入口、语言特征、已装插件包、历史优化用例列表 `existing_runs` 及本机可用的无头 CLI（`recommended_runner`）。**严禁在用户选定具体优化目标前，私自批量编译或长时间试跑多个候选 benchmark**。

   - **多用例分流门禁（当 `requires_continue_or_new_choice == true` 时必问，严禁默认直接续跑旧用例）**：若仓库中已存在历史优化记录（`existing_runs` 非空），先用 `ask_user` 明确询问用户：
     1. **继续探索已有用例**：列出已有用例（`run_id`、`task`、当前分数、已跑轮数、对应分支 `git_branch`），用户选中后调用 `rsi_harness.py select-run --project-dir "<project_dir>" --run-id "<run_id>"` 恢复该用例配置并继续下一轮；
     2. **在该仓库开启新的优化用例**：走 Step 0.2 让用户从 `repo_modules` / `benchmark_candidates` 中选择或**自定义输入任意目标用例**（若当前处于旧用例的 `kpbot/rsi/<old_run>` 分支，顺带确认是否先切回基线分支再开新用例），并带 `--new-case` 调用 `init`，为新用例生成完全独立的 `.kpbot/rsi/runs/<new_run_id>/{eval.sh,eval_spec.yaml,task.md}` 与新分支 `kpbot/rsi/<new_run_id>`，绝不覆盖旧用例配置。

2. **Step 0.2 带推荐默认值向用户一次确认（`ask_user`）**：结合静态摸底结论给出具体选项与默认值（未获确认前停在 Gate 0，不派发修改类角色，也不对未选中模块做耗时试跑）：
   - **目标用例、指标、压测方式与硬护栏**：基于 `repo_modules` 与 `benchmark_candidates` 列出主要候选模块/压测入口，**且必须显式保留「自定义目标用例（由用户输入模块/函数、压测命令与目标指标）」一栏**（因为静态探测不可能穷举所有自定义场景或外部脚本）；同步确认主高优分数（优先绑定 `recommended_pin_core`）、P99/错误率及自定义业务护栏（如 `decode_mbps` 不退化，可配入 `eval_spec.yaml` 的 `guardrails`；若基线指标贴边抖动可启用 `--p99-stat-mode median` 或 guardrail `"stat_mode":"median"`），默认 `repeats=3`、`min_gain_pct=2.0%`。
   - **优化作用面边界（`--opt-scope`）与动作授权档位（`action_policy`）**：必须明确允许改动的边界——① `core_code_and_build`（默认推荐：只改核心引擎/库源码、编译与分配器，**冻结 `tools/db_bench*`、`bench/*` 等压测工具默认参数**）；② `config_tuning_only`（只改运行/系统配置，记录可逆调参）；③ `code_and_bench_defaults`（显式授权同时开放非契约压测默认值）。授权档位默认推荐 `preflight` 给出的 `repo_isolated_opt` 或 `readonly_diagnose`；允许在线改参或全栈部署时选 `target_config_tune` / `full_service_opt`（远端无 Agent 主机由 Agent 按 [远端执行器](skill://remote-runner) 完成免密预检）。
   - **迭代规模、每轮 TeamAgent 上限与预算**：提供 **快速交互攻关（默认 3~5 轮，当前对话直接跑完）** 与 **深度无人值守长跑（如 15~30 轮，由 Agent 自动后台拉起独立 CLI 守护进程）** 供点选，并确认**每轮最大 TeamAgent 角色数 `max_team_size`（默认 `3`，可按需指定如 `1~5`，持久化至 `eval_spec.yaml`）**；若 `suggested_optional_plugins` 提示缺少高匹配领域插件包，可顺带询问是否代为安装。

3. **Step 0.3 自动合成 `eval.sh`、冻结基线 A 并立即启动**：
   - 用户确认后，**由 Agent 自动编写并验证真实可执行的 `.kpbot/rsi/eval.sh`**（先校验正确性，失败打 `SCORE: 0`；再输出稳态 `SCORE: <float>` 与 `$RSI_METRICS_OUT` JSON，**严禁保留模板 `SCORE: 1.0` 占位符**；新建未跟踪构建产物写入 `.git/info/exclude` 保持工作树干净），随后一键锁定父基线 `A`（`init` 会自动将 `.kpbot/` 写入 `.git/info/exclude`，绝不污染受跟踪 `.gitignore`）：

```bash
python3 "${SKILL_DIR}/scripts/rsi_harness.py" init --project-dir "<project_dir>" --task "<task_name>" --min-gain-pct 2.0 --repeats 3 [--max-p99-ms <ms>] [--p99-stat-mode per_repeat|median] [--max-error-rate 0.0] [--opt-scope core_code_and_build|config_tuning_only|code_and_bench_defaults] --overwrite-eval [--new-case]
```

   - 核验 `is_placeholder_eval == false` 且 `accepted_baseline.json` 生成成功后，运行中严禁任何角色私自篡改 `eval.sh` 或 `eval_spec.yaml`。向用户简报实测父基线 `A` 分数并**自动启动进化循环**（双模与权限隔离细则见 `references/execution-modes.md`）：
     - **短跑（`<= 5` 轮或无外部独立 CLI）**：直接在当前会话内按模式 B 循环执行直至复验交付；
     - **长跑（`> 5` 轮且 `supports_headless_cli == true`）**：由 Agent 直接调用 `python3 "${SKILL_DIR}/scripts/rsi_harness.py" start-daemon --project-dir "<project_dir>" --runner auto --max-iters <N> --action-policy <policy>` 自动后台拉起模式 A 守护进程，告知用户可直接在对话中查进度、暂停或结束。

## 单轮迭代节点与交接契约

每轮迭代严格按以下五步推进（模式 A 由 `rsi_harness.py` 自动驱动；模式 B 直接查阅 `references/execution-modes.md` 的「1 页 CLI 速查表」，无需反复阅读脚本源码）：

1. **现场核验与断点恢复**：运行 `rsi_adjudicate.py status --project-dir "<project_dir>" --run-dir "<run_dir>"`（存在中断尝试先跑 `recover`）；`can_start_next_iter=false` 时立即停机上报现场差异。
2. **Supervisor 反思、技能查询与派工**：读取 `references/supervisor-prompt.md` 与上轮 `TEAM_OUTPUT.md`（已配置 [经验记忆](skill://memoryhub) 时可调 `rsi_experience_bridge.py recall` 获取不可信历史先验），调用环境感知技能检索器：

```bash
python3 "${SKILL_DIR}/scripts/query_kpbot_skills.py" --problem "<本轮待证伪问题与瓶颈线索>" --evidence "<已有证据>" --allowed-actions "<action_policy>" --project-dir "<project_dir>" --format prompt
```

   仅将返回 `loadable` 的条目（如 [USE 分析](skill://use-analysis)、[Ceph 调优体检](skill://ceph-optimization)、[TF 采样](skill://tf-profile-collector) 等）连同 `source_ref`、预期原件与 `Target Lock` 编入 `team_config.md`，经 `parse_team_config.py <iter>/team_config.md <iter> <task> [max_team_size]` 校验 Phase 依赖、落盘 `<iter>/team_plan.json` 与 `<iter>/<role>_prompt.txt` 并自动消解独占锁冲突。
3. **跨节点取证与 USE 空间算账（P0-1 / P0-2 / P1-1）**：
   - 模式 B 按 `team_plan.json` 的 `phases` 依次调用 `spawn_subagent`（同 Phase 并行、跨 Phase 串行）。
   - 采集角色通过 `rsi_collect_coordinator.py` 登记时间窗与原件 SHA-256；下游角色启动前必跑 `verify-handoff` 拦截错节点、半写文件、超时或跨机时钟失步。
   - 分析角色调用 `rsi_ceiling_calc.py estimate` 从原始计数复算 `可持续供给 ÷ 单位业务需求`（标称口径不可比时必须输出 `unknown` 与最小补测项）。
4. **候选登记与 Harness 四态正式裁决（P1-2 / P0-3）**：
   - 动手前调用 `rsi_adjudicate.py begin-attempt --direction <dir_tag>` 立项并保存工作树快照（省略 `--direction` 时自动读取 `<iter>/team_config.md` 的 `## Direction`）；实现角色在 `candidate_manifest.json` 交付候选 `B` 与 LIFO `reverse_cmds` / `restore_cmd`（若便宜证据已证伪假设则恢复基线并写 `"no_change_round": true`，裁决器将直接短路跳过耗时官方评测并干净闭环）。
   - 全部 Phase 结束后，调用 `rsi_adjudicate.py adjudicate` 独占租约回读评前/评后身份、运行官方评测（结合 [交替 A/B](skill://alternating-ab-protocol) 与 [接受门禁](skill://opt-acceptance-gate) 口径）并落盘 `verdict.json`（自动重渲染结构规整的 `EVOLUTION_HISTORY.md`）。
5. **账本更新与方向止损**：将本轮成本与各角色的 `Skill Usage Receipt` 汇总写入 `TEAM_OUTPUT.md` 与 `BUDGET.md`（`EVOLUTION_HISTORY.md` 已由裁决器自动生成，无需手工拼表）。

## 分支判据与异常处理

| 裁决 / 交接状态 | 触发判据 | 强制动作与下一轮入口 |
|---|---|---|
| `ACCEPT`（接受） | 评前评后现场身份确认为 `B`、退出码为 0、正确性与 P99/错误率护栏全过、收益达阈值且 95% CI > 0、父基线仍为 `A` | 原子更新 `accepted_baseline.json` 指向 `B`，由 Harness 自动生成本轮独立交付件（代码级：`git commit` + `.patch` + `OPTIMIZATION_RECORD.md`；非代码调优：`OPTIMIZATION_RECORD.md` 详录调优参数/命令与复验方式，并追加 `OPTIMIZATION_INDEX.md`）；下轮基于干净基线 `B` 重算瓶颈迁移 |
| `REJECT`（拒绝） | 正确性失败（或 `SCORE <= 0`）、P99/错误率违约、或低噪声下收益未达阈值 | 自动执行 `reverse_cmds` + 二进制快照回滚并核验 `A`；**同一方向累计 3 次失败即标记 `direction_exhausted`，下轮必须切换新假设** |
| `INCONCLUSIVE`（待定） | 评测非零退出、现场仍跑 `A`（身份错配）、CV 过大 / CI 跨 0、或只读诊断轮 | 归档日志，基线保持 `A`；若现场已改动则无损恢复并核验 `A`；复测须建新 `attempt_id` |
| `RECOVERY_FAILED`（恢复失败） | 回退脚本中断/失败，或恢复后回读身份与健康检查不等于 `A` | 写入 `recovery_blocker.json` 保留 `A` 与现场差异，**硬阻断后续一切轮次**，交用户/运维处置 |
| `handoff=partial` | 部分节点超时、缺采样路或时钟误差超限 | 仅放行可独立判定的节点内分支，输出 `recollect_plan` |

## 自然语言运维托管、终止复验与跨服务晋级（P1-3）

- **对话式后台托管（无需用户敲命令）**：当用户在对话中表达“查看进度/状态”、“暂停”、“继续”、“补充现场信息：...”或“停止并复验”时，由 Agent 自动调用 `rsi_harness.py` 的 `daemon-status`、`pause`、`resume`、`note` 或 `stop-daemon` 并用自然语言汇报结果。
- **终止与 3 次独立复验**：达到目标、触及已验证硬件资源上限、达到最大轮数或预算耗尽时停止派发新轮次（已启动的当前轮必须完成裁决与恢复核验），由 Agent 自动运行 `rsi_harness.py verify --project-dir "<project_dir>"` 完成 3 次独立复验，并交付四问核对单与演进曲线。
- **跨服务经验沉淀（P1-3）**：若存在实测归因突破，Agent 调用 `rsi_experience_bridge.py distill` 生成本地经验候选 `candidate_experiences.json`：
  - 先检查返回的 `memoryhub_cli_available`：仅当为 `true` 时展示候选全文并经**用户显式确认后**调用 `rsi_experience_bridge.py remember --user-confirmed` 存入 [经验记忆](skill://memoryhub) 并核验可召回；若为 `false`（本机未装 `memoryhub` CLI），直接告知用户本地经验候选已持久化，**不弹无效的远程入库确认窗**；
  - 跨 $\ge 2$ 个独立服务复验通过且留出集无退化后，经 `evaluate-promotion` 移交 [技能进化](skill://evolve-skill) 与 [质量评审](skill://kpbot-skill-quality-review) 发布新版并刷新 `catalog/capabilities.json`。
