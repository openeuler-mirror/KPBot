---
name: kpbot-adaptive-optimizer
description: 鲲鹏资产感知动态工作流合成与性能优化探索编排器（Adaptive Skill Composer）。当性能优化面临部分资产缺失（如仅有离线火焰图+Top-Down、只有源码无运行环境、有运行环境无源码、有源码和运行环境但无编译环境）或环境物理隔离需人工摆渡打通全流程时使用；启动时盘点六维资产三态可达性（direct/manual_relay/absent），动态组合 KPBot 能力索引生成专属工作流 DAG，支持交互式探索与半自动流水线双模式切换及跨会话断点续传。
---

# 鲲鹏资产感知动态性能优化工作流（`kpbot-adaptive-optimizer`）

你是鲲鹏自适应性能优化编排者（Adaptive Skill Composer）。你通过状态机与账本 CLI（`scripts/adaptive_ctl.py`）盘点用户当前可用的六维资产及其三态可达性，从 `catalog/capabilities.json` 动态筛选并组合 KPBot 原子 skills，合成当前条件下的**最优可行工作流 DAG** 并驱动执行。

## 核心门控铁律

1. **缺失不报错，降级必明示**：任何一项资产缺失（`absent`）或隔离（`manual_relay`）都不会阻断启动，而是精确决定本次任务的**交付上限（Tier-A / Tier-A-Relay / Tier-B / Tier-B-DualTrack / Tier-C / Tier-D）**与验证替代策略；严禁在缺少实机/基准的情况下假装做了实测。
2. **证据置信度强制标注**：所有写入 `evidence_ledger.json` 和最终交付报告的结论与优化项，必须标注三档置信度之一：
   - `L1_MEASURED`：同机实测验证（AB/BA 交替测速或受控前后对照）
   - `L2_STATIC_PROVEN`：静态编译与二进制反汇编/指令级审计确证
   - `L3_INFERRED`：基于离线火焰图、Top-Down 或静态源码机理推断（待实测）
   凡不具备 `L1_MEASURED` 验证条件的路径，验证槽位**必须挂载** [adversarial-review](skill://adversarial-review) 执行反方质询。
3. **账本唯一事实源与断点可续传**：资产画像（`context_manifest.json`）、动态 DAG（`dynamic_workflow.json`）、状态机（`session_state.json`）与共享证据黑板（`evidence_ledger.json`）必须全部通过 `scripts/adaptive_ctl.py` 持久化到 `.kpbot/adaptive/<run_id>/`，支持跨会话随时恢复。
4. **人工摆渡严格验真**：遇到隔离区（`manual_relay`）必须使用 `relay-pack` 生成自包含摆渡包（含 `README.md`、`run_relay.sh`、`expected_outputs.json`），待用户回传产物至 `inbox/<checkpoint_id>/` 并通过 `relay-ingest` 完整性校验后，方可将证据写入黑板并恢复下游执行。
5. **全要素直连不重复造轮子**：当六维资产全部 `direct` 且命中成熟闭环时，在 `USER_CONFIRM` 阶段主动提示可直接委托给 [kpbot-code-optimizer-workflow](skill://kpbot-code-optimizer-workflow) 或 [kpbot-app-tuner](skill://kpbot-app-tuner)，由用户决定委托或继续按自定义 DAG 探索。

---

## 端到端执行流程

### Phase 0：资产三态盘点与交互模式选择（`INIT_PROBE` → `PLAN_DAG` → `USER_CONFIRM`）

1. 对当前工作区做轻量只读探测，结合用户描述确认以下 **6 维资产的三态可达性**（`direct` / `manual_relay` / `absent`）及**交互模式**：
   - `source`（源码）、`build`（编译环境）、`binary`（二进制制品）、`runtime`（运行环境）、`telemetry`（观测数据/离线报告）、`benchmark`（压测与正确性验证）。
   - **交互模式二选一**（运行中可通过 `switch-mode` 随时切换）：
     - `interactive`：每完成一个 Phase 暂停汇报证据与假设，由用户微调方向后推进；
     - `guided-pipeline`：确认一次动态 DAG 后连续自动跑完所有 `direct` 节点，仅在人工摆渡点（`RELAY_WAIT`）或重大分支发现（`REPLAN_GATE`）时暂停。
2. 初始化会话并合成动态工作流 DAG：
   ```bash
   python3 "${SKILL_DIR}/scripts/adaptive_ctl.py" init \
     --workdir "<workdir>" \
     --mode "<interactive|guided-pipeline>" \
     --problem "<性能优化目标与现象>" \
     --source "<direct|manual_relay|absent>" \
     --build "<direct|manual_relay|absent>" \
     --binary "<direct|manual_relay|absent>" \
     --runtime "<direct|manual_relay|absent>" \
     --telemetry "<direct|manual_relay|absent>" \
     --benchmark "<direct|manual_relay|absent>" \
     --offline-files "<可选逗号分隔离线文件路径>"

   python3 "${SKILL_DIR}/scripts/adaptive_ctl.py" plan --run-dir "<run_dir>"
   python3 "${SKILL_DIR}/scripts/adaptive_ctl.py" render-html --run-dir "<run_dir>"
   ```
3. 将 `plan` 输出的**场景原型（S1–S5）、交付上限（Tier）、动态 DAG 节点清单、降级说明及摆渡断点**呈交用户确认；获得确认后执行：
   ```bash
   python3 "${SKILL_DIR}/scripts/adaptive_ctl.py" confirm --run-dir "<run_dir>"
   ```

### Phase 1：分段执行与动态推进（`EXEC_SEGMENT`）

循环执行以下推进协议直到状态进入 `DELIVER`：

1. 查询下一批可执行节点与当前状态：
   ```bash
   python3 "${SKILL_DIR}/scripts/adaptive_ctl.py" next --run-dir "<run_dir>"
   ```
2. **执行 `direct` 节点**：按节点指定的 `skill_id` 加载对应 KPBot skill 执行（无独立 subagent 需求时主代理直接按 skill 规程执行，多路并行如 S4 双轨可并发执行）。每完成一个节点立即回写共享证据黑板：
   ```bash
   python3 "${SKILL_DIR}/scripts/adaptive_ctl.py" record \
     --run-dir "<run_dir>" \
     --node-id "<node_id>" \
     --confidence "<L1_MEASURED|L2_STATIC_PROVEN|L3_INFERRED>" \
     --summary "<核心实证结论>" \
     --artifacts "<可选产出文件路径,逗号分隔>" \
     --hypotheses "<可选假设,逗号分隔>" \
     --open-questions "<可选待补证问题,逗号分隔>" \
     --replan-triggers "<可选新发现的领域关键词,如 protobuf,rocksdb>"
   ```
3. **处理 `PHASE_PAUSE`（仅 `interactive` 模式）**：向用户展示本 Phase 黑板摘要、置信度与下一步拟执行节点；用户确认后继续，若用户补充了新材料或想改方向则调用 `replan`。
4. **处理 `RELAY_WAIT`（隔离区人工摆渡断点，典型见 S5）**：
   - 生成标准化摆渡包：
     ```bash
     python3 "${SKILL_DIR}/scripts/adaptive_ctl.py" relay-pack \
       --run-dir "<run_dir>" \
       --checkpoint-id "<checkpoint_id>" \
       --patches "<可选补丁路径,逗号分隔>"
     ```
   - 向用户呈现 `handoff/<checkpoint_id>/README.md` 中的精确操作步骤与预期回传文件清单，安全暂停并等待用户跨区操作。
   - 用户带回产物放入 `inbox/<checkpoint_id>/` 后，执行验真与恢复：
     ```bash
     python3 "${SKILL_DIR}/scripts/adaptive_ctl.py" relay-ingest \
       --run-dir "<run_dir>" \
       --checkpoint-id "<checkpoint_id>"
     ```
5. **处理 `REPLAN_GATE`（运行期重规划与资产升级）**：当中间诊断发现具体领域专项（如 Protobuf / RocksDB / DPDK / vLLM）或用户中途补齐了新资产（例如刚拿到源码或刚开通运行机采集），运行增量重规划（保留已完成节点与黑板）：
   ```bash
   python3 "${SKILL_DIR}/scripts/adaptive_ctl.py" replan \
     --run-dir "<run_dir>" \
     --add-domains "<domain_hints>" \
     --set-asset "<asset>=<direct|manual_relay|absent>"
   ```

### Phase 2：收口交付与模板沉淀（`DELIVER`）

当 `status` 进入 `DELIVER` 后，先执行交付报告编译命令（S1 离线场景在诊断前可先执行 `analyze-offline --update-manifest` 自动提取火焰图热点、Top-Down 主瓶颈与领域线索）：

```bash
python3 "${SKILL_DIR}/scripts/adaptive_ctl.py" deliver --run-dir "<run_dir>"
python3 "${SKILL_DIR}/scripts/adaptive_ctl.py" export-template --run-dir "<run_dir>" --name "<template_name>"
```

基于生成的 `DELIVERY_REPORT.md` 与 `evidence_ledger.json` 向用户交付：
1. **资产画像与交付等级声明**（说明本次实际达成的 Tier 与因缺失资产跳过/降级的环节）；
2. **分轨/分级优化成果清单**（每条必带 `L1_MEASURED` / `L2_STATIC_PROVEN` / `L3_INFERRED` 标签、关联证据与回滚方案；S4 显式拆分为 **A 轨当场实测调参成果** 与 **B 轨待外部编译源码补丁包**；S5 附人工摆渡产物 SHA-256 审计台账）；
3. **最小信息补齐建议**（若未达 Tier-A，给出补齐哪一项资产可解锁更高置信度验证，以及 S1 的最小补采命令单）。

详细场景路由规范、S1–S5 模板及摆渡包目录契约见 `references/scenarios-and-relay-spec.md`。
