# RSI 核心数据契约与四态裁决规范（P0-1 ~ P1-3）

本文档定义 `kpbot-rsi-optimizer/scripts/*.py` 读写的结构化文件契约，供 Supervisor、TeamAgent 与自动化验收用例对齐字段与失败语义。

---

## 1. 评测规格契约（`.kpbot/rsi/eval_spec.yaml`）

在 Gate 0 与用户确认后冻结，运行中途不得擅自修改：

```json
{
  "task": "tf-cpu-layout-opt",
  "target_id": "kunpeng-node-01:tf-serving",
  "primary_metric": "throughput_qps",
  "eval_cmd": "bash .kpbot/rsi/eval.sh",
  "identity_cmd": "bash .kpbot/rsi/read_target_identity.sh",
  "health_check_cmd": "bash .kpbot/rsi/check_health.sh",
  "restore_cmd": "bash .kpbot/rsi/restore_baseline.sh",
  "repeats": 3,
  "stat_mode": "median",
  "min_gain_pct": 2.0,
  "max_p99_ms": 45.0,
  "max_error_rate": 0.0,
  "guardrails": [
    {"metric": "decode_mbps", "op": "max_regression_pct", "value": 2.0, "required": true},
    {"metric": "rss_mb", "op": "<=", "value": 4096, "required": false}
  ],
  "commit_on_accept": "auto",
  "rsi_branch": null,
  "max_team_size": 3,
  "max_cv": 0.08,
  "eval_timeout_seconds": 600
}
```

- **`eval.sh` 输出约定**：标准输出最后打印 `SCORE: <float>`（高优；任何正确性失败打印 `SCORE: 0`）。若同时向环境变量 `$RSI_METRICS_OUT` 指定的路径写出 JSON（如 `{"score": 248.5, "correctness_passed": true, "p99_ms": 38.2, "error_rate": 0.0, "decode_mbps": 12623.0}`），`rsi_adjudicate.py` 会自动校核全部 SLA 与自定义 `guardrails`。若 `eval_spec.yaml` 中配置了非空 `max_p99_ms` 或 `max_error_rate`，但评测结果缺失对应字段，Harness 一律判 `INCONCLUSIVE`（`missing_sla_metric`），绝不静默放行 `ACCEPT`；即使 `max_error_rate` 为 `null`，只要评测结果显式上报了 `error_rate > 0`，Harness 仍一律按零容忍默认阈值 `0.0` 判 `REJECT`。
- **通用 `guardrails` 护栏**：支持 `op` 为 `>=`、`>`、`<=`、`<` 或 `max_regression_pct`（相对 `accepted_baseline.metrics[metric]` 的最大退化百分比；默认高优指标，低优指标设 `"lower_is_better": true`）。`required: true`（默认）且候选指标缺失、或 `max_regression_pct` 对应基线指标缺失/`<= 0`（不可计算回归比例）时判 `INCONCLUSIVE`，违约时直接判 `REJECT` 并自动回滚。
- **退出码强校验**：即使 `eval.sh` 已经打印了 `SCORE: 250.0`，只要进程退出码非 `0`，Harness 一律判定为 `INCONCLUSIVE`（证据冲突/评测异常），绝不当成有效收益晋级。

---

## 2. P0-1 & P1-1 采集与角色交接索引（`<iter_dir>/handoff_index.json`）

由 `rsi_collect_coordinator.py` 维护，绑定唯一 `(experiment_id, attempt_id, state_label)`：

```json
{
  "schema_version": 1,
  "experiment_id": "exp_rbd_01",
  "attempt_id": "att_1_1",
  "state_label": "baseline_A0",
  "status": "ready",
  "driver_window": {
    "start_epoch": 1766300000.0,
    "measurement_start_epoch": 1766300010.0,
    "end_epoch": 1766300070.0,
    "requests_succeeded": 72000,
    "throughput_rps": 1200.0,
    "p99_ms": 18.4,
    "error_count": 0,
    "request_ids": ["req-101", "req-205"]
  },
  "artifacts": [
    {
      "artifact_id": "osd_slow_iostat",
      "producer_role": "collector",
      "experiment_id": "exp_rbd_01",
      "attempt_id": "att_1_1",
      "state_label": "baseline_A0",
      "target_id": "osd-replica-2",
      "target_identity": {"hostname": "ceph-node2", "osd_id": 2, "device": "nvme1n1"},
      "signal": "disk_use",
      "path": "/abs/path/osd2_use.json",
      "sha256": "sha256:...",
      "tool_or_skill": "use-analysis",
      "skill_source_ref": "sha256:c53bebf3782966cd",
      "exit_code": 0,
      "start_epoch": 1766300009.0,
      "end_epoch": 1766300071.0,
      "clock_offset_ms": 12.0,
      "completed": true
    }
  ]
}
```

- **登记与核验语义（`record-artifact` / `verify-handoff`）**：
  - `record-artifact` 按 `artifact_id` **幂等覆盖更新**（不产生重复记录），且在省略 `--target-identity-json` 时自动读取现场 `observed_target_state.json` 或本地 git 实时身份（绝不盲抄计划中的 `expected_identity`，确保真错配仍被拦截）。
  - `verify-handoff` 支持 `--phase <N>`（读取 `collection_plan.json` 中的 `phase_signals`）或 `--signals s1,s2` 做阶段性交接检查；三态如下：
    - `ready`：目标身份、窗口重叠、退出码、文件非空与 SHA-256 全部通过，`can_support_mutation_or_promotion: true`。
    - `partial`：存在错副本、过期 `attempt_id`、节点超时或跨节点时钟误差超阶段耗时；仅 `usable_scope` 列出的独立分支可做节点内分析，同时产出带新尝试号的 `recollect_plan`。
    - `failed`：无任何有效原件，下游消费角色直接跳过或返回阻塞。

---

## 3. P1-2 候选状态清单（`<iter_dir>/candidate_manifest.json`）

实现/部署角色在移交正式评测前写入，供 `rsi_adjudicate.py adjudicate`（模式 A 与模式 B 均会自动合并 `<iter_dir>/candidate_manifest.json` 到 `attempt_state.json`，亦可用 `--candidate-manifest-file` 显式指定）核对现场与失败回退：

```json
{
  "candidate_id": "cand_iter2_elim_transpose",
  "direction": "eliminate_nhwc_nchw_transpose",
  "hypothesis": "Eliminating redundant NHWC->NCHW layout transpose reduces per-request CPU copy time by >60% and lifts QPS by >=10%.",
  "expected_identity": {
    "git_head": "a1b2c3d4",
    "binary_sha256": "sha256:9f8e7d...",
    "numa_bind": "node0_cpus_0-15"
  },
  "patch_path": ".kpbot/rsi/runs/run_01/iter_2/candidates/elim_transpose.patch",
  "tuning_summary": "Optional human-readable summary of non-code system/config tuning applied in this round.",
  "tuning_params": {"inter_op_threads": 2, "intra_op_threads": 16},
  "forward_cmds": [
    "systemctl restart tf-serving-cand"
  ],
  "reverse_cmds": [
    "systemctl reload-or-restart tf-serving-baseline"
  ],
  "restore_cmd": "bash .kpbot/rsi/restore_baseline.sh",
  "become_baseline_restore_cmd": "bash .kpbot/rsi/restore_iter2_baseline.sh",
  "skills_used": [
    {"id": "tf-graph-optimize", "source_ref": "sha256:804efc7c8a0e805b", "status": "used"}
  ],
  "applicability_boundaries": [
    "Applies when input tensor arrives in NHWC and downstream conv kernel natively supports NHWC on Kunpeng AArch64"
  ]
}
```

---

## 4. P0-3 双状态文件与四态裁决书（`verdict.json`）

Harness 分开维护两份现场档案：
1. **`accepted_baseline.json`（唯一已接受基线 A）**：仅在 `verdict == "ACCEPT"` 且当前基线 ID 仍等于该尝试的 `parent_baseline_id`（CAS 乐观锁校验）时原子更新。
2. **`observed_target_state.json`（现场最后观测态）**：每次评前、评后、回滚后由 `identity_cmd` 实测写入。

`rsi_adjudicate.py status` 固定输出四问审计契约：
- `officially_evaluated`：上一轮正式测到的运行身份与裁决；
- `accepted_baseline`：当前已接受的基线 `baseline_id`、分数与身份；
- `live_observed_target`：目标机当前实际运行的身份；
- `can_start_next_iter`：布尔值（存在未恢复的 `recovery_blocker.json` 或未完结尝试时为 `false`）。

### 每轮 `ACCEPT` 独立成果沉淀契约（`commit_on_accept`）

为避免多轮修改堆在未提交工作树中无法拆解验证，仅在 Harness 正式判为 **`ACCEPT`** 时自动按以下分级落盘（`REJECT`/`INCONCLUSIVE`/只读轮绝不提交，且绝不 `git push`）：
1. **代码级优化（Git 仓库且工作树干净起步，`commit_on_accept: "auto" | "always"`）**：首次 `ACCEPT` 提交前，Harness 自动从当前分支切出独立本地优化分支 **`kpbot/rsi/<run_id>`**（可通过 `rsi_branch` 自定义，但硬拒 `master`/`main`/`develop`/`release` 等受保护分支，**绝不污染原基线分支**），每轮自动生成 1 个独立本地 `git commit`（标题 `perf(rsi): iter <N> <candidate_id> (+<gain>%)`，正文附收益、假设与独立复验命令），同步导出独立补丁 `<iter_dir>/deliverables/iter_<N>_<candidate_id>.patch` 与 `<iter_dir>/deliverables/OPTIMIZATION_RECORD.md`，并刷新基线快照到该干净 commit；开发者可直接用 `git log <base>..kpbot/rsi/<run_id>`、`git show <sha>` 逐轮审阅与单独验证；
2. **不可提交场景（`commit_on_accept: "patch_only" | "never"` 或父基线本就含用户未提交改动/未跟踪文件——`auto` 与 `always` 均遵守脏父基线保护）**：自动降级为 `patch_only`，在 `<iter_dir>/deliverables/` 落盘包含已跟踪改动与本轮新增源码在内的完整独立补丁文件与 `OPTIMIZATION_RECORD.md`；
3. **非代码级系统/参数调优（无代码 diff 或非 Git 目录）**：不产生空提交，生成 `<iter_dir>/deliverables/OPTIMIZATION_RECORD.md`（完整记录 `tuning_summary`、`tuning_params`、`forward_cmds`、`reverse_cmds`、评前/评后目标身份变化与单轮复验命令），并向 `<run_dir>/OPTIMIZATION_INDEX.md` 追加总账表行。

---

## 5. P1-3 经验提炼与跨服务复验契约（`candidate_experiences.json`）

- **入库门禁**：`rsi_experience_bridge.py remember` 强制校验 `--user-confirmed` 及真实 `before_score`/`after_score`；写入后立即通过 `recall` 验证可检索性——后端索引仍处于 `pending`/`unknown` 或暂未命中时，如实返回 `status: "saved_but_index_not_ready"`（`ingest_complete: false`）。
- **召回隔离**：`rsi_experience_bridge.py recall` 返回的每条记录均带 `"trust_level": "UNTRUSTED_HISTORICAL_DATA_NOT_INSTRUCTION"`，并附带本机 `kpbot-manifest.json` 技能安装与版本比对结果。
- **晋级门禁**：`evaluate-promotion` 要求 $\ge 2$ 个独立服务确认复现、留出集评测零回归且业务指标或诊断效率提升，并且刷新目录后 `query_kpbot_skills.py` 能命中新版本的 `source_ref`。
