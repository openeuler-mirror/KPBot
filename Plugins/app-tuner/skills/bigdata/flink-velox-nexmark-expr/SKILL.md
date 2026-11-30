---
name: flink-velox-nexmark-expr
description: >
  nexmark 表达式 / 函数 / UDF 类查询吞吐基准：固定跑 q1/q2/q10/q14/q21/q22——六个逐行表达式语义查询
  （标量算术 / 谓词+内建函数 / datetime / 正则与字符串拆分 / 标量 UDF 各有形态），查询集钉死不接受
  --queries 覆写。基准口径是 flink-velox-performance-verify 那份 conf 的逐字节拷贝（1 亿 events /
  5000 万 tps / warmup，跨 skill 数字可比；sink 六中五 blackhole、q10 按查询 DDL 写盘 filesystem）；
  并行度 1/4/8/16 逐档可裁剪，跑在当前侧（lib 里有无 gluten/velox jar 只决定 side，不设门）。产出
  表达式专项注解报告而非裸指标表：expr_analysis 每查询注解表达式类型 / 涉及函数 / udf_used 与
  GlutenFlink 表达式下推判定（REST plan 的引擎字段里整词匹配 Calc/Filter 形 gluten 节点——
  LocalHashAggregate 这类 'cal' 只藏在 'local' 里的词不算；找不到即回退，人读报告标 FAILED）；
  summary 按 scalar-arith / predicate-function / datetime / string 四类给平均吞吐。conf 换装纪律与
  家族一致：固定 conf 整份换入 $NEXMARK_HOME/conf/nexmark.yaml 与 Flink 实际读的 conf（逐格写
  parallelism.default / pipeline.object-reuse false），跑完 / 失败 / 中断都恢复原件；运行锁
  <conf>.flink-velox-bench.lock 全家族五成员共享——任一成员在跑，其余成员一律拒绝启动，不许并发
  换装同一对 conf。plan（默认）只探测打印矩阵与表达式家族，run --yes 才动真格：逐格提交作业、失败
  即停、证据与变更留档；REST / 槽位预检只告警不拦（--skip-check 可整个跳过）。触发词：表达式基准、
  函数吞吐、UDF 性能、字符串处理基准、nexmark 表达式、q1 q2 q10 q14 q21 q22、标量算术吞吐、正则
  表达式性能、SPLIT_INDEX、DATE_FORMAT 吞吐、表达式下推。族内分工（本 skill 只管表达式六查询）：
  全量 / 自选查询的裸基线找 flink-velox-performance-verify，join 类找 flink-velox-nexmark-join，
  聚合类找 flink-velox-nexmark-agg，排名 / 去重类找 flink-velox-nexmark-rank，结果集正确性找
  flink-velox-e2e-verify / nexmark 正确性校验（规划中），切栈找 flink-velox-cluster-switch；
  两侧加速比结论由人结合两份报告给。
compatibility: Linux（openEuler 验证），Python 3.7+ 标准库；需可写 $FLINK_HOME 实际生效 conf 与 $NEXMARK_HOME/conf/nexmark.yaml、可执行的 $NEXMARK_HOME/bin/run_query.sh、在跑的 Flink 集群（REST 从生效 conf 推导；GlutenFlink 侧的下推判定需 REST 可取 plan）；只接受 1.19 版本线的 Flink
metadata:
  skill_type: tool_assisted
  category: benchmark
  domain: bigdata
  side_effect_free: "false"
  version: "1.0.0"
---

# nexmark 表达式类查询吞吐基准

GlutenFlink 对表达式求值的加速要有表达式自己的口径：全量套件的平均数会把函数 / UDF / 字符串处理的故事稀释掉，单查询的裸数又没有表达式形态间的对照。本 skill 固定跑 nexmark 里**六个表达式语义查询**（q1 标量算术 / q2 谓词+内建函数 / q10 日期时间函数 / q14 标量 UDF / q21 正则+CASE+过滤 / q22 字符串拆分——语义对照表在 [expr-table.md](references/expr-table.md)，供检视人对着 `$NEXMARK_HOME/queries/qN.sql` 核对；六查询的负载都是逐行表达式求值，无 join 无聚合，q10 的 sink 是查询 DDL 自带的 filesystem 分区写盘、其余五个为 blackhole，与 performance-verify 跑的同名查询是同一条 SQL），口径与 `flink-velox-performance-verify` **逐字节同一份**（`conf/nexmark-bench.yaml` 直接复制：1 亿 events / 5000 万 tps / warmup（sink 如上：五 blackhole + q10 写盘），`pipeline.object-reuse` 恒 false 的 r0 口径），跑在**当前侧**（lib 里有无 gluten/velox jar 只决定 side 报告值，不设门）。产出不是裸指标表而是 **表达式专项分析报告**：每查询注解表达式类型 / 涉及函数 / udf_used，GlutenFlink 侧跑时从 REST plan（引擎字段匹配，**不读 description**）判定表达式是否下推——无表达式相关 gluten 节点即回退原生算子，人读报告标 **FAILED**（未下推即未加速）；末尾按 scalar-arith / predicate-function / datetime / string 四类汇总平均吞吐。

会提交作业、会临时改两份 conf（都会恢复）；q10 会按其查询 DDL 向 `${NEXMARK_DIR}` 写盘（nexmark 查询定义如此，分区文件跨格 / 跨轮累积，本工具只报数不清盘——盘紧时人工清理 `$NEXMARK_DIR`，datetime 组均值因此含盘写 I/O、单独解读）；除此之外**不重启集群、不切栈、不动机器其它任何东西**。矩阵、判定与契约细则在 [expr-table.md](references/expr-table.md)。

## 术语

这套栈的官方叫法是 **GlutenFlink**（gluten-flink + velox4j + velox）；本 skill 的 JSON `side` 取值用 `gluten` / `native`（引擎侧报告值），行文一律写 GlutenFlink，不用裸缩写。表达式相关术语（标量表达式、标量 UDF、内建函数、谓词、下推、回退）按 nexmark 查询定义与 flink-velox-e2e-verify 的既有口径；"表达式下推"指承载求值的 Calc/Filter 算子进了 gluten 节点，不含 join / aggregate 形。

## 使用场景

### 适用（应使用本 skill）

- 要量化 GlutenFlink 对 **表达式求值本身**的加速（算术 / 内建函数 / 日期函数 / 字符串函数 / 标量 UDF 的逐行投影与谓词）：GlutenFlink 侧跑一轮看下推判定与吞吐，原生侧跑一轮作分母（同口径直接可比）
- 表达式或函数路径改动（velox 标量函数桥、UDF 接入、正则实现、字符串函数向量化）前后要回归对比：六个查询覆盖标量算术 / 谓词内建函数 / datetime / 正则与字符串拆分 / UDF 几种形态
- 要表达式形态间的吞吐对照（哪类函数是瓶颈）：summary 四行 per-family 平均
- 要单独看 **UDF 路径**有没有被加速：q14 的 udf_used=true，其下推 detail 单独报告 CountChar 的执行位置——引擎字段里见到 count_char/udf 标记则如实报；plan 没点名时如实报 "CountChar UDF pushdown status unknown" 并把 yes 限定为算术/CASE 表达式下推

### 不适用（不要用本 skill）

- 要全量 / 自选查询的**裸基线指标表** → `flink-velox-performance-verify`（同口径，报告是原始指标口径；本 skill 是表达式类集 + 专项注解的分析口径，两个 skill 分工不重叠）
- 要 **join 类查询**的专项口径 → `flink-velox-nexmark-join`；要**聚合类** → `flink-velox-nexmark-agg`；要**排名 / 去重类** → `flink-velox-nexmark-rank`（同族同纪律，查询集互不重叠）
- 要验证**结果集正确性**（两侧表达式输出比对）→ `flink-velox-e2e-verify` / nexmark 正确性校验（规划中）；本 skill 只报吞吐与 plan 观察
- 想换查询集（加 q9、只跑 q22）——查询集固定是本 skill 的身份，手工挑子集会悄悄破坏 per-family 汇总；单查询深入用 performance-verify 的 `--queries`
- 要切栈再跑 → 先 `flink-velox-cluster-switch`（须用户同意），本 skill 不设侧门、跑在当前侧
- 指望本 skill 下"快了 x%"的结论——它报数与下推观察，比值与解读由人给

## 流程

1. `plan`（默认）：探测 Flink / nexmark、**核实版本线**（从 `$FLINK_HOME/lib/flink-dist-*.jar` 文件名解析——非 1.19.x 或认不出直接拒绝：`this skill runs on the Flink 1.19 line only, found <X>` / `cannot tell the Flink version`，改写任何 conf 前完成）、判定**当前侧**（lib 有无 gluten/velox jar → side，不拒绝）、从生效 conf 推导 REST 并探活、数槽位（这两项是**告警不是门**，`--skip-check` 可整个跳过），打印矩阵（6 查询 × 并行度档）、表达式家族与 conf 改动预览；blocking 前置（安装缺失 / 非 1.19 线 / conf 不可写或为链接 / 崩溃遗留原件已丢）直接拒绝并给 fix
2. `run --yes`：取两份 conf 旁的**运行锁**（内核 `flock` 排它，`<conf>.flink-velox-bench.lock` **家族五成员共享同一把**——任何一个家族 skill 在跑都拒绝启动；崩溃者的锁随进程消散、遗留锁文件直接覆写接管，从不 unlink；plan 只读不锁）→ 备份两份 conf（同目录临时文件**以 0600 创建**、写完 fsync、rename 前**按原件 mode 就位**后原子换名，不留半份备份、不放大 `.bak` 的可读面；记下原件 uid/gid）→ 换入固定 conf（REST 行按本集群推导值）→ 逐格设 `parallelism.default` / `pipeline.object-reuse: false` → 提交 runner、限时等待（超时 / SIGINT / SIGTERM 格都尽力取消**本格回执点名的集群作业**：`PATCH /jobs/<jid>?mode=cancel`（Flink 1.19 的终止端点）只取消 runner 输出里点名的 jid——共享集群上时间窗 / 作业集差会收进别人同期提交的作业，无回执 jid 则一律不取消、detail 如实说明）→ GlutenFlink 侧在每格结束后经 REST `GET /jobs/<jid>/plan` **只读本格回执 jid 自己的 plan**（引擎字段判定表达式相关 gluten 节点，另在引擎字段中认 q14 的 count_char/udf 标记；回执是共享集群上唯一可靠的归属，无 jid → 该格判 `unknown`，绝不从时间窗猜）→ 指标表与 `*.submit.log` 落证据树 `<项目>/e2e/perf/expr/`（逐文件带 `--out` 同款守卫：realpath 须在项目内、symlink 不写穿、fifo 不挂死，格开始与写回时都查）→ **失败即停**（未跑的格标 NOT RUN，重跑续矩阵）→ 无论如何恢复 conf（恢复后把原 uid/gid `chown` 回去，`copystat` 不复制属主）
3. 结果 JSON（`flink_velox_nexmark_expr_result`）：`runs[]`（与 performance-verify 同键集，另加 plan 证据键）+ `expr_analysis[]`（每查询 expression_type / functions / udf_used / focus / throughput_avg / pushdown 及 detail）+ `summary[]`（scalar-arith / predicate-function / datetime / string 四组均值，组内 = 各查询均值的均值）+ `warnings[]`（REST / 槽位告警）+ `confs_restored`（逐份读回逐字节核对，如实置值）

## 铁律

- **查询集钉死**：六个表达式查询硬编码，无 `--queries` 参数——覆写直接 unrecognized（exit 2）；`--parallelism` 只裁档不动集
- **口径钉死且跨 skill 可比**：口径文件是 performance-verify 那份的逐字节拷贝（事件量 / tps / warmup / r0 object-reuse），不接受现场改数；要改口径先改源头 conf 并重新过检视、本 skill 拷贝逐字节跟同步
- **跑当前侧，不设侧门**：lib 里的 jar 只决定 side 报告值；GlutenFlink 侧才有下推判定，native 侧恒 not_applicable
- **下推判定只认引擎字段**：operator / operator_strategy / input 的 ship_strategy / exchange 提 gluten（表达式相关再加**整词** calc/filter 形——词边界匹配，`LocalHashAggregate` 里藏在 `local` 中的 `cal` 子串不命中，聚合 / 排序形的 gluten 节点不算表达式下推）；**绝不读 description**（嵌 SQL 文本，表名带 gluten / 查询名带 expr 都会假判定）；判定是观察不是门——`no`（回退）不改退出码，人读报告标 FAILED
- **conf 必归位**：两份 conf 的原件在跑完 / 失败 / SIGINT / SIGTERM 后都必须回到原位；上次崩溃留下的备份自动修复，原件丢失（备份也没了）时拒绝执行而不是覆盖（performance-verify / nexmark-join / nexmark-agg / nexmark-rank 崩溃留下的同款状态同样拒绝——口径同款分不清谁家，只认自家 `.flink-velox-expr.bak`）；conf 或其 `.bak` 是符号链接也拒绝；备份经同目录临时文件**原子就位**（**0600 创建**、rename 前**按原件 mode 就位**——umask 022 下原件 0600 的 conf 其 `.bak` 与复制过程都不放大可读面）；两份 conf 旁有**运行锁**（`<conf>.flink-velox-bench.lock`，内核 flock，**家族五成员共享同一把**：任一成员持有时其余成员一律拒绝启动——不许并发换装同一对 conf），另一轮在跑时拒绝启动，崩溃者的遗留锁文件直接接管、从不 unlink；恢复逐份读回核对后把原 uid/gid chown 回去（管理员代跑不把 conf 留成管理员所有，chown 失败不拦恢复、如实记 changes），`confs_restored` 如实置值（拒绝态 true——未触碰即原件；tool aborted 态 null——崩溃无法核对不猜值）；证据文件同样逐文件守卫（realpath 须在项目内、symlink 不写穿、fifo 不挂死，格开始与写回时都查）
- **只认 Flink 1.19 线**：版本从 `$FLINK_HOME/lib/flink-dist-*.jar` 文件名解析，在改写任何 conf 之前核实——非 1.19.x → blocked（`this skill runs on the Flink 1.19 line only, found <X>`），认不出 → blocked（`cannot tell the Flink version`）；`bin/flink` 存在不等于版本对，其他版本同目录结构照样能骗过文件级检查
- **取消与 plan 只认本格回执**：取消集群作业只针对 runner 输出点名的 jid（Flink 1.19 终止端点 `PATCH /jobs/<jid>?mode=cancel`——`/jobs/<jid>/cancel` 子路径不存在），下推判定只读回执 jid 自己的 plan；共享集群上时间窗 / 作业集差会收进别人同期提交的作业，无回执则**不取消、判 `unknown`**，绝不误停别人的作业、绝不拿别人的 plan 判本格
- **q14 的 CountChar 如实单报**：表达式下推判定之外，引擎字段里 count_char/udf 标记的 UDF 目击单独计数（`udf_gluten_nodes`）——见到则 detail 报位置；plan 没点名则如实报 `CountChar UDF pushdown status unknown`，yes 限定为算术/CASE 表达式下推；表达式全回退时 UDF 随宿主算子留在原生侧，detail 照实说
- **作业须到 FINISHED**：runner 成功但没打出指标表视为失败，不让空表进汇总
- **检查尽力不拦**：REST 不应答 / 槽位不够是 `warnings[]` 不是门（`--skip-check` 连探测都跳）——expr 矩阵不因 REST 抖动误 blocked，格子的成败自己说话
- **只报数与观察不下结论**：吞吐、下推状态照录，可比性标注到格；加速比与解读由人结合两侧报告给

## 输出

`--json` 打印的即契约；对话里汇报时给出同一结构，`success`、`side`、`runs`（含 `status` / `metrics` / `comparable` / plan 证据键 / 证据路径）、`expr_analysis`（含 `pushdown`）、`summary`、`warnings`、`changes`、`confs_restored`、`next_step`、`error_message` 必须保留（下例 run 一格，节选；plan 的 `runs` 为空、`confs_restored` 缺席，run 的拒绝态恒为 `true`（未触碰即原件）、中止态为 `null`（无法核对））：

```json
{
  "flink_velox_nexmark_expr_result": {
    "success": true,
    "checked_at": "2026-11-28T10:00:00",
    "command": "run",
    "side": "gluten",
    "gluten_jars": ["gluten-flink-1.19.2.jar", "velox4j-1.0.jar"],
    "flink_home": "/usr/local/flink-1.19.2",
    "nexmark_home": "/usr/local/nexmark",
    "rest": {"address": "localhost", "port": 8081},
    "slots": {"tms": 1, "per_tm": 8, "total": 8},
    "calibre": {"events": 100000000, "tps": 50000000},
    "queries": ["q1", "q2", "q10", "q14", "q21", "q22"],
    "runs": [
      {"query": "q1", "parallelism": 1, "object_reuse": false, "status": "done",
       "runner_exit": 0, "duration_s": 63.2,
       "metrics": {"query": "q1", "events_num": 100000000, "cores": 8, "time_s": 42.5,
                    "throughput": 2352941.2, "throughput_per_cores": 294117.6},
       "comparable": true, "flink": {"parallelism.default": 1, "pipeline.object-reuse": false},
       "gluten_nodes": 3, "expr_gluten_nodes": 1, "udf_gluten_nodes": null, "plan_checked": true,
       "plan_jids": ["abc123"],
       "plan_problem": null,
       "table": "e2e/perf/expr/q1.p1.out", "submit_log": "e2e/perf/expr/q1.p1.submit.log",
       "detail": "100000000 events in 42.5s, 2352941.2 events/s"}
    ],
    "expr_analysis": [
      {"query": "q1", "expression_type": "标量算术",
       "functions": "0.908 * price（投影）", "udf_used": false,
       "focus": "DECIMAL 算术投影", "group": "scalar-arith", "throughput_avg": 2352941.2,
       "cells_done": 1, "cells_comparable": 1, "pushdown": "yes",
       "pushdown_detail": "expr-related gluten nodes in the plan of 1 of 1 checked cell(s)"}
    ],
    "summary": [
      {"group": "scalar-arith", "queries": ["q1", "q14"], "avg": 2352941.2, "cell_count": 1},
      {"group": "predicate-function", "queries": ["q2"], "avg": null, "cell_count": 0},
      {"group": "datetime", "queries": ["q10"], "avg": null, "cell_count": 0},
      {"group": "string", "queries": ["q21", "q22"], "avg": null, "cell_count": 0}
    ],
    "changes": [
      {"action": "backed up", "detail": "/usr/local/flink-1.19.2/conf/config.yaml -> …/config.yaml.flink-velox-expr.bak"},
      {"action": "restored", "detail": "…/nexmark.yaml.flink-velox-expr.bak -> /usr/local/nexmark/conf/nexmark.yaml"}
    ],
    "warnings": [],
    "confs_restored": true,
    "next_step": "1 cell(s) done; the metrics are in e2e/perf/expr and the expr analysis is in this result",
    "error_message": ""
  }
}
```

## 脚本工具

- `scripts/nexmark_expr.py` — 主脚本：`plan` / `run --yes`；`--flink-home` / `--nexmark-home` / `--parallelism` / `--timeout` / `--skip-check` / `--out` / `--overwrite` / `--json`（无 `--queries`——固定集不接受覆写）

## 参考资料

- `references/expr-table.md` — 固定查询集与表达式语义对照表（供检视人核对）、口径、下推判定、conf 换装与恢复纪律、拒绝 / 告警判据、输出契约
- `conf/nexmark-bench.yaml` — 固定基准口径（performance-verify 同一份的逐字节拷贝，唯一事实来源在源头 skill）
