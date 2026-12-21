# 重放压测、相位隔离与评测任务基建（benchmark-methodology 子领域）

涵盖 mem0 + Milvus LOCOMO trace-stress-replay 基准套件的五个工程化技能（原 `benchmark/` 分组）以及把任意现有评测封装为 EAT 多轮性能优化任务的准备技能 `kpbot-eat-task-prepare`。子域级路由评估集位于 `evals/`（不参与安装）。

- 发布插件：kpbot-bench-replay-harness（Claude Code：`/plugin install kpbot-bench-replay-harness@kpbot-marketplace`；install.sh：`--plugins kpbot-bench-replay-harness`）
- 所属领域：[基准方法论域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 组内协作与相邻边界

- LOCOMO 基准套件推荐使用顺序：先定拓扑（`benchmark-multirunner-topology`）→ 切相位（`benchmark-phase-isolation`）→ 固化底库（`benchmark-golden-volume-replay`）→ 压住 seed 抖动（`benchmark-seed-stability`）→ 定统计口径（`benchmark-statistical-design`）。本组只管 harness 工程侧，框架侧运行与镜像切换见 `locomo-benchmark-replay`。
- EAT 任务接入：已有 benchmark 需要交给 EAT 执行多轮自动优化时，使用 `kpbot-eat-task-prepare` 生成 `eat/task.md` 与 `eat/eval.sh` 并核对候选评分契约。

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`benchmark-golden-volume-replay`](benchmark-golden-volume-replay/SKILL.md) | `kpbot-bench-replay-harness` | public | mem0/milvus LOCOMO benchmark harness 的黄金卷 + clone 复用轮：build 轮把 Milvus 底库 finalize （flush + compaction）后 seal 成黄金卷，复用轮 pr… |
| [`benchmark-multirunner-topology`](benchmark-multirunner-topology/SKILL.md) | `kpbot-bench-replay-harness` | public | mem0/milvus LOCOMO benchmark harness 的多 runner 分片 + NUMA 拓扑：MEM0/RUNNER 互为整数倍 （RUNNER>MEM0 共享全部 mem0 + user 均衡连续区间切分，MEM… |
| [`benchmark-phase-isolation`](benchmark-phase-isolation/SKILL.md) | `kpbot-bench-replay-harness` | public | mem0/milvus LOCOMO benchmark harness 的相位隔离：把"写与读混跑"的 trace-stress-replay 负载切成 干净的 ingestion / Milvus 索引就绪屏障 / qa 窗口，用 ba… |
| [`benchmark-seed-stability`](benchmark-seed-stability/SKILL.md) | `kpbot-bench-replay-harness` | public | mem0/milvus LOCOMO benchmark harness 的 seed 阶段稳定性工程：关闭 Milvus auto compaction 压住 seed 期写放大、 seed 资源 boost 在索引构建期临时提资源、放宽… |
| [`benchmark-statistical-design`](benchmark-statistical-design/SKILL.md) | `kpbot-bench-replay-harness` | public | mem0/milvus LOCOMO benchmark harness 的统计设计：数据池一致性优先的方案 C（每组 build+seal 存档轮不计分 + 若干黄金卷 clone 复用轮为数据点）、组内 CV 与组间 CV 分解（样本标… |
| [`kpbot-eat-task-prepare`](kpbot-eat-task-prepare/SKILL.md) | `kpbot-bench-replay-harness` | public | 当用户已有 benchmark，想让 EAT 围绕它做多轮性能优化时使用 |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/benchmark-methodology/replay-harness/**`
