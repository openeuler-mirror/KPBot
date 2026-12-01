---
name: flink-nexmark-bench
description: >
  Flink + GlutenFlink（velox 向量化栈）nexmark 基准的**引擎**：一份 runner 跑固定口径
  （1 亿 events / 5e7 tps / blackhole / warmup，口径文件 conf/nexmark-bench.yaml 与家族五成员逐字节相同），
  按查询集 × 并行度逐格提交 nexmark 作业、REST 跟到结束、捕获 "Nexmark Results" 指标表，
  每格记录**回执 jid**（runner 自己打印的 JobID——共享集群上唯一的归属凭据，消费方据此去取 plan）。
  plan（默认）只探测不碰机器；run --yes 换装两份 conf（nexmark.yaml 整份换成固定口径，
  parallelism.default / pipeline.object-reuse 逐格设）、跑完逐字节校验恢复。
  它**不做**的事：下推判定、类别分析、侧门、平均——那是上层 skill 的事。
  上层消费方式：子进程 `python3 nexmark_bench.py run --yes --queries q3,q7 --parallelism 1 --json`
  读首个 *_result 键；runs[] 键集恒定（含 jid / metrics / comparable / table / submit_log）。
  触发词：跑 nexmark 基准、nexmark 吞吐、跑几条 nexmark 查询拿指标、给类别报告准备格子。
  不负责：环境 → flink-velox-env 检查家族 / flink-velox-install 安装家族；下推与类别结论 →
  flink-velox-performance-verify / flink-velox-nexmark-join / -agg / -expr / -rank。
compatibility: Linux（openEuler 验证），Python 3.7+ 标准库；须 Flink 1.19.x（版本从 lib/flink-dist-*.jar
  文件名读取）与可运行的 nexmark 树（bin/run_query.sh、conf/nexmark.yaml）；apply 类动作会改两份 conf 并提交集群作业
metadata:
  skill_type: tool_assisted
  category: benchmark
  domain: bigdata
  side_effect_free: "false"
  version: "1.0.0"
---

# nexmark 基准引擎（一份 runner，家族共用）

nexmark 家族的五个 skill（performance-verify、nexmark-join / agg / expr / rank）此前各带一份 ~800 行的
runner：提交作业、REST 跟踪、捕获指标表、conf 换装与恢复、家族锁、超时杀作业……同一个 bug 要在五份里各修一次。
本 skill 把公共 runner 抽成**一份引擎**，口径只定义一次，上层 skill 以子进程调它拿 JSON、再做各自的分析。

它只做"跑"：**换装 conf → 逐格提交 → 捕获指标 → 恢复 conf**，每格给消费方三样东西——指标行、证据文件、回执 jid。
下推判定（gluten 节点在不在 plan 里）、类别分析（join 类型 / 窗口族 / 排名去重）、平均与结论，都不在这里。
判定口径与边界见 [bench-table.md](references/bench-table.md)。

## 术语

这套栈的官方叫法是 GlutenFlink；本 skill 自身不使用该缩写。侧别只**记录**不**门禁**：结果里 `side` 为
`native`（lib 里没有 gluten / velox jar）或 `gluten`（有，`gluten_jars` 点名），哪一侧该跑是消费方的事。
`native` 不是缩写：指 lib 里没有 gluten/velox jar 的普通 Flink 构建。

## 使用场景

### 适用（应使用本 skill）

- 类别 skill 要一组格子的指标与回执 jid（它自己再做下推 / 类别判定）
- 任意可运行 nexmark 查询在**当前侧**的裸吞吐（`--queries q3,q19 --parallelism 1,4`）
- 固定口径的 r0 / r1 基线（`--object-reuse` 在每个 r0 格后加跑 r1）

### 不适用（不要用本 skill）

- 要"原生侧基线"的结论与槽位 / 侧别门禁 → `flink-velox-performance-verify`
- 要 join / 聚合 / 表达式 / 排名去重的专项报告 → 对应的 `flink-velox-nexmark-*`
- 机器上还没有 Flink 或 nexmark → `flink-velox-runtime-install`（本 skill 在缺件时 BLOCKED 并指向它）
- 两侧结果集是否一致 → `flink-velox-e2e-verify`（正确性），本 skill 只报吞吐数、不下结论

## 命令

```
python3 scripts/nexmark_bench.py plan --queries q0 [--parallelism 1,4,8,16] [--object-reuse]
python3 scripts/nexmark_bench.py run --yes --queries q0 [--parallelism 1,4,8,16] [--object-reuse]
                 [--flink-home DIR] [--nexmark-home DIR] [--timeout SEC] [--evidence-dir DIR]
                 [--skip-check] [--out FILE [--overwrite]] [--json]
```

- `--queries`：逗号分隔的 nexmark 查询，默认 `q0`；可运行集 q0–q23 除 q6（nexmark 源码标注 q6 不可运行），q6 或未知名字 exit 2
- `--parallelism`：默认 `1,4,8,16`，正整数
- `--object-reuse`：每个 r0 格（pipeline.object-reuse=false，可比口径）之后加跑一个 r1 格（true）
- `--timeout`：单格 runner 超时，默认 3600s，**必须为正**——0 / 负值在提交任何作业前拒绝（exit 2）
- plan 零执行零写盘；run 须 `--yes`（`--y` 等前缀不认：`allow_abbrev=False`）

## 流程

1. `plan`：探测（Flink home / bin/flink / **版本从 flink-dist jar 文件名读，非 1.19 线或认不出即 BLOCKED** /
   conf 可写且不是链接 / nexmark runner 与 conf 在 / 上次崩溃遗留），REST 与槽位只出 `warnings[]` 不拦
   （`--skip-check` 跳过两项探测）；打印矩阵（查询 × 并行度 × r0/r1）与 conf 预览，**不碰任何文件**
2. `run --yes`：复核 conf 与备份路径不是链接 → 取**家族唯一锁** `<conf>.flink-velox-bench.lock`（内核 flock；performance-verify / nexmark-join / agg / expr / rank 与本引擎锁的是同一个文件，谁持有谁挡住其它——本 PR 把 performance-verify 的独占创建锁与 nexmark-join 的自家锁名一并统一到这把锁）→
   修复上次崩溃遗留（有本引擎 `.bak` 就先放回）→ 备份两份 conf（同目录临时文件 → fsync → 以原件 mode chmod
   → rename；创建即 0600，任何 umask 下都不短暂可读）→ nexmark.yaml 整份换成固定口径（REST 地址端口来自
   Flink 实际读的那份 conf）→ 逐格：设 parallelism.default 与 object-reuse → 子进程跑 `bin/run_query.sh oa <q>`
   （自有会话；超时 / Ctrl-C / SIGTERM **杀整个进程组**）→ 解析 "Nexmark Results" 表 → 写证据
3. 失败即停：第一格失败后其余格 NOT RUN；超时格 / 中断格把 runner 被杀前已打印的输出落为 `*.submit.log`，并经
   `PATCH /jobs/<jid>?mode=cancel`（Flink 1.19 的终止端点）**只取消 runner 自己输出点名的 jid**——
   没有回执 jid 就一个都不取消（时间窗会误伤共享集群上别人的作业），detail 如实说明；
   **落日志与取消解耦**：日志写失败（磁盘满等）只写进 detail，回执 jid 照样取消。失败后的重跑**从第一格重新开始**
   （已完成的格会被重新测量、证据原位刷新），不按格续跑
4. 退出前逐字节校验恢复两份 conf（原件 uid/gid chown 回去）；`confs_restored` 按实际核对置值，
   恢复不了的名字进 error_message，锁 fd 握到恢复校验完成为止

## 输出契约（键集恒定）

`--json` 打印的即契约；对话里汇报时给出同一结构。顶层键：`success` / `checked_at` / `command` / `side` /
`gluten_jars` / `flink_home` / `nexmark_home` / `effective_conf` / `rest` / `slots` / `calibre` / `queries` /
`parallelism` / `object_reuse` / `timeout` / `skip_check` / `evidence_dir` / `runs` / `changes` / `warnings` /
`next_step` / `error_message`，另加 `confs_restored`（plan 不带；run / 拒绝 / 中止都带——拒绝为 true，
工具中止为 null：崩溃无法知道，须人工核对）。**没有** analysis / summary / pushdown 字段。

`runs[]` 每格 13 个键恒定，失败或未跑的格在没走到的槽位给 None / ''：

| 键 | 含义 |
|---|---|
| `query` / `parallelism` / `object_reuse` | 格坐标（r0：object_reuse=false） |
| `status` | `done` / `failed` / `pending`（未跑） |
| `jid` | **回执**：runner 输出里 "Job has been submitted with ID" 的 JobID；没有则 None——消费方取 plan 只认它 |
| `metrics` | 指标行：`query` / `events_num` / `cores` / `time_s` / `throughput` / `throughput_per_cores` |
| `comparable` | events 等于口径且 time 为正且 throughput 在表里；偏离口径的行如实标 false，解释留给读者 |
| `runner_exit` / `duration_s` / `flink` | runner 退出码 / 耗时 / 本格设进 conf 的两个键 |
| `table` / `submit_log` | 证据路径：`qNN.p<P>.r<N>.out`（指标表节选）与 `*.submit.log`（runner 全输出） |
| `detail` | 人读说明（含取消结果 / 为什么没取消） |

- 拒绝态（`refused:`，完整契约 JSON）：缺件、锁被占、`run` 不带 `--yes`、**Flink conf 含本引擎读不了的 YAML 形态**（行内映射 / 序列 `parallelism: {default: 4}`、锚点 / 别名、合并键 `<<`、引号键——plan 阶段就拒绝，否则会追加扁平键却把该格记为已设置）——零子进程，`confs_restored: true`
- 用法级拒绝（q6 / 未知查询、`--timeout` 非正、`--out` 或证据目录违反路径规则）：在契约之前——stderr 说明、exit 2、无 JSON、零子进程
- 中止态（`tool aborted:`）：`confs_restored: null`，退出码 2
- 退出码：0 全部格子完成且 conf 已恢复；1 有格失败 / 未跑 / 中断 / conf 未恢复；2 拒绝 / 中止
- 人读报告：WARN / REFUSED 行、PLAN 行（格数）、逐格 DONE / FAILED / NOT RUN、confs 恢复结论、BENCHMARK / NOT DONE + `next:` 行

## 环境约定

- **只跑不判**：本 skill 不取 plan、不判下推、不做平均；侧别只记录
- **路径规则**（`--out` 与每个证据路径同一条，启动前查、每次写再查；`--evidence-dir` 按原始参数逐段检查，不先 abspath 折叠 `..`——折叠会藏掉符号链接）：对**原始参数逐段** lstat，任何一段是符号链接即拒
  （内核先解析链接再处理 `..`，所以 `link/../x.json` 不能靠词法折叠放行）；完整解析后的目标须在项目目录（当前工作目录）内；
  非普通文件不开；写入用 `os.open(... O_NOFOLLOW ...)` 打开解析后的路径。`run` 的证据目录在启动前就按此检查。
  **`--out` 不得是本轮换装 / 备份 / 锁定的任一文件**（两种形态的 Flink conf、nexmark.yaml 及其 `.bak` / `.lock`；按解析后路径与 inode 比对，硬链接也算）——`--out` 在恢复校验之后才写盘，指向 conf 会用 JSON 把它覆盖掉而结果仍报 `confs_restored: true`
- 子 skill 定位不适用：本 skill 只依赖 `$FLINK_HOME`（或 `--flink-home`）与 `$NEXMARK_HOME`（或 `--nexmark-home`，默认 /opt/nexmark）
- 证据默认落 `<project>/e2e/perf/bench/`，`--evidence-dir` 可改（仍受路径规则约束）
- 固定口径 conf：`conf/nexmark-bench.yaml`，与 performance-verify / nexmark-join / agg / expr / rank 的同名文件逐字节相同
- 锁的覆盖面：`.flink-velox-bench.lock` 由五成员与本引擎共用（tier-A 用例读五个兄弟脚本的 `LOCK_SUFFIX` 钉死这张锁名表，谁改了锁名用例会红）；锁文件永不删除，管理员代跑后可能以 0644 留在原地——**已有锁文件只读也能取 flock**（`O_RDWR` 被拒则退到 `O_RDONLY`，pid 诊断文本写不进去就不写）

## 边界与相邻 skill

- `flink-velox-performance-verify`：任意查询的原生侧基线与侧别门禁；它是口径源头，本引擎的 conf 是它的逐字节拷贝
- `flink-velox-nexmark-join` / `-agg` / `-expr` / `-rank`：类别分析报告（下推判定 / 窗口族 / 排名去重）；本引擎给它们格子、指标与回执 jid
- `flink-velox-runtime-install`：Flink 与 nexmark 可运行树的安装；`flink-velox-cluster-switch`：换侧（本 skill 不换侧）
- `flink-velox-env-check`：跑前的环境诊断
