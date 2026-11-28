# 聚合家族查询表与口径（agg-table）

> `flink-velox-nexmark-agg` 的判据细则：固定查询集、窗口 / 聚合语义对照、下推判定、conf 换装与恢复、拒绝与告警、输出契约。
> 事实来源：`scripts/nexmark_agg.py`（实现）、`conf/nexmark-bench.yaml`（口径，与 flink-velox-performance-verify **逐字节同一份**）。

## 1. 固定口径（数字可比的前提）

| 项 | 值 | 出处 |
|---|---|---|
| events 数 | `100000000`（1 亿） | conf `nexmark.workload.suite.bench.events.num` |
| 生成速率 | `50000000`（5000 万 tps） | conf `...tps` |
| sink | blackhole（查询 DDL 自带，无 changelog 可收） | nexmark 查询定义 |
| warmup | 120s / 1 亿 events / 5000 万 tps | conf `...warmup.*` |
| object-reuse | 恒 false（r0 口径） | 每格写 `pipeline.object-reuse: false` |
| REST 端点 | 从 Flink **实际读的那份 conf** 推导 `rest.address`（缺省 localhost）/ `rest.port`（缺省 8081），写进固定 conf 的 `flink.rest.*` | 两份 conf 并存时只认 `flink-conf.yaml`，不合并（Flink 1.19 实证） |

口径文件是 performance-verify 那份的**逐字节拷贝**（suite 名 bench、1 亿 / 5000 万 / blackhole / warmup 全不动）——两个 skill 的数字跨报告可比；要改口径改那份 conf 并重新过检视，本 skill 的拷贝必须跟着逐字节同步。命令行不接受现场改数。

## 2. 固定查询集（聚合家族，不接受 `--queries` 覆写）

七个查询的语义对照（供检视人核对；SQL 原文在 `$NEXMARK_HOME/queries/qN.sql`，下表按其真实窗口与聚合整理）：

| 查询 | 窗口类型 | 聚合 | 分组键 / distinct | 语义焦点 | summary 分组 |
|---|---|---|---|---|---|
| q4 | 无窗口（嵌套两层聚合） | MAX(price) → AVG(final)（按 Q.category 分组） | 内层 A.id, A.category；外层 Q.category | 嵌套 group 聚合链 | no-window |
| q5 | hopping window（2s/10s）+ 窗口自 join | COUNT → 每窗最大 | auction, window_start, window_end | hopping 窗口聚合 | hopping |
| q11 | session window（gap 10s） | COUNT(bidder) | bidder, SESSION(dateTime, 10s) | session 窗口语义 | session |
| q12 | processing-time tumble（10s） | COUNT | bidder, window_start, window_end | proc-time 窗口 | tumbling |
| q15 | 无窗口 | 15 个 count/filter 聚合 | DATE_FORMAT(dateTime, 'yyyy-MM-dd')；含 distinct | 聚合广度（含 distinct） | no-window |
| q16 | 无窗口 | q15 + channel 维度 | channel, DATE_FORMAT(dateTime, 'yyyy-MM-dd')；含 distinct | 高基数分组聚合 | no-window |
| q17 | 无窗口（按天分组） | count/min/max/avg/sum | auction, DATE_FORMAT(dateTime, 'yyyy-MM-dd') | 基础聚合全家桶 | no-window |

- 查询集**硬编码**在脚本里（`AGG_QUERIES`），没有 `--queries` 参数：聚合家族是本 skill 的身份，手工挑子集会悄悄破坏 per-family 汇总
- 每格一个 cell（query × parallelism）；`--parallelism` 只能裁剪档位（默认 1,4,8,16），不能动查询

## 3. 运行矩阵

- 单元格（cell）=（query，parallelism）。执行顺序：query → parallelism；object-reuse 恒 false；默认矩阵 7 查询 × 4 档 = 28 格
- 每格 runner 限时 `--timeout`（默认 3600s）：超时 = 该格 failed（保留已完成的格与变更清单），不挂死整个矩阵；超时格与**中断格（SIGINT / SIGTERM，路径对称）**同时**尽力经 REST 取消本格自己的作业**：只取消 runner 自己输出里点名的 jid（`Job has been submitted with ID` 行——提交回执），端点用 Flink 1.19 的终止接口 `PATCH /jobs/<jid>?mode=cancel`（`/jobs/<jid>/cancel` 子路径在本线不存在）。共享集群上时间窗 / 作业集差会收进**别人同期提交的作业**——即使本查询全回退也可能误停别人的 RUNNING 作业——所以无回执 jid 一律不取消，detail 如实说明（`named no JobID … nothing was cancelled`），可疑作业请人工在 web UI / `flink cancel` 处理。取消结果记进 detail（REST 不可达 / 取消失败如实记，不改变该格 failed 的判定）
- **失败即停**：第一格失败后其余格不提交，标 NOT RUN；`run` 重跑时矩阵从头再来（证据树原地刷新），不会漏口径

## 4. conf 换装与恢复纪律

| 动作 | 对象 | 纪律 |
|---|---|---|
| 运行锁 | 两份 conf 旁的 `<conf>.flink-velox-bench.lock`（**全家族共用同一把**，锁名不带 skill 名） | 进入修复 / 换装前对锁文件加**内核排它锁**（`fcntl.flock(fd, LOCK_EX\|LOCK_NB)`，fd 持有到恢复核对完成；文件内容只写 pid+时间做诊断，锁本身在内核）。**五个成员——performance-verify / nexmark-join / nexmark-agg / nexmark-expr / nexmark-rank——flock 同一个文件**：任一成员持锁时其它成员一律拒绝（各 skill 私有锁名互不仲裁，两成员交错换装同一对 conf 会静默丢失用户原件，故锁必须是 conf 上唯一的那把 flock）。任一轮持有（flock 失败）→ 拒绝（exit 2，"another run holds the lock"）；持有进程崩溃 → 内核自动释放 flock，遗留的锁文件由下一轮直接 truncate 覆写接管（**从不 unlink，不存在 check-then-unlink 竞态**；空文件、残文本都一样）；锁文件本身是符号链接 → 拒绝不穿透；plan 只读不锁 |
| 备份 | `$NEXMARK_HOME/conf/nexmark.yaml` 与 Flink 生效 conf | 整文件复制到 `<原路径>.flink-velox-agg.bak`：临时文件 `<bak>.tmp-<pid>` **以 0600 创建**（umask 022 也不会以 0644 短暂可读——原件 0600 时复制期间其他用户不可读）、写完 fsync、**rename 前按原件权限 mode 就位**（`.bak` 落地即携带原件自己的权限位，不放大可读面），原子 rename 就位（中断 / 盘满不留半份备份，写失败则 conf 未动、无 `.bak` 产生），进 `changes` 清单；备份时记下原文件的 uid/gid |
| 换入 | nexmark conf | 固定 conf 整份写入（REST 行已按本集群推导） |
| 逐格设置 | Flink 生效 conf | `parallelism.default: <p>`、`pipeline.object-reuse: false`（已有行替换、没有追加） |
| 恢复 | 两份 conf | `run` 结束 / 失败 / SIGINT / SIGTERM 都把 `.bak` 原地换回（`os.replace`）；恢复关键段内 SIGINT/SIGTERM 暂蔽（不被二次中断劈成两半），逐份**读回与备份逐字节核对**后置 `confs_restored`——未恢复 / 核对失败 → `false`，error 列明 `confs NOT restored: <path>`；核对通过后把**备份时记下的 uid/gid `os.chown` 回去**（`copystat` 不复制属主/属组，管理员代跑不能把 conf 留成管理员所有；chown 失败不拦恢复，记进 `changes` 的 `owner NOT restored`） |
| 崩溃遗留 | `.bak` 还在 | 下次 `run` 先自动把 `.bak` 恢复回去（那本来就是用户原件），并记进 `changes`（在运行锁保护下） |
| 原件已丢 | conf 内容就是基准口径且无 `.bak` | **拒绝执行**（提示手工恢复），绝不覆盖——含家族任一成员（performance-verify / nexmark-join / nexmark-expr / nexmark-rank）崩溃留下的同款状态（五 skill 固定口径逐字节相同，谁的 `.bak` 都不认领，只拒绝） |

锁与备份分工：**锁是全家族共用的**（`<conf>.flink-velox-bench.lock`，五成员同一把、任一成员持锁其它成员拒绝——见上表第一行）；**备份后缀仍各成员自有**（本 skill `.flink-velox-agg.bak`、performance-verify `.flink-velox-perf.bak`、nexmark-join `.flink-velox-join.bak`、nexmark-expr `.flink-velox-expr.bak`、nexmark-rank `.flink-velox-rank.bak`），互不认领——锁拦住并发换装后，谁的原件就在谁的 `.bak` 里，恢复各认各的。

## 5. GlutenFlink 聚合下推判定（agg_analysis 的核心）

- **只跑当前侧**：lib 里有无 gluten/velox jar 只决定 `side`（gluten / native），不设门——两侧都能跑；**GlutenFlink 侧**才做下推判定，native 侧恒 `not_applicable`（基线侧没有 gluten 节点这一说）
- 判定对象：本格 runner 结束后（含超时取消后）经 REST `GET /jobs/<jid>/plan` 取**本格提交回执点名的 jid** 的 plan——回执是共享集群上唯一可靠的作业归属（时间窗 / 作业集差会收进别人同期提交的作业，别人 plan 里的 gluten 节点会把本格误判成 pushdown=yes）；runner 没点名 jid → 该格不读任何 plan，下推判 `unknown` 并如实说明（`named no JobID … job ownership could not be confirmed`）
- **gluten 节点 = 引擎字段匹配**（与 flink-velox-e2e-verify 的 `gluten_mention` 同法）：节点 `operator` / `operator_strategy`，或其 input 的 `ship_strategy` / `exchange` 提到 "gluten"（不区分大小写；实测形态如 ship strategy `GlutenHASH`、算子名 `Gluten cal`）。**绝不读 `description`**——它嵌用户 SQL 文本，表名带 gluten、查询名带 aggregate 都会造成假判定
- **聚合相关 gluten 节点**：在 gluten 节点之上，`operator` / `operator_strategy` 再提到 "aggreg"（GroupAggregate / WindowAggregate / gluten 聚合形态都命中）——即聚合本体下推了；只有 calc / filter 形的 gluten 节点不算
- 判定结果进 `agg_analysis[].pushdown`：`yes`（有聚合相关 gluten 节点）/ `no`（查过的 plan 都没有 → 回退原生算子，人读报告标 **FAILED**：未下推即未加速）/ `unknown`（REST 取不到 plan，如实说明原因）/ `not_applicable`（native 侧）/ `not_run`（矩阵没跑到）
- 下推判定是**观察不是门**：`no` 不改退出码、不判格失败——分析口径照报，裁决留给人

## 6. agg_analysis 与 summary 契约

- `agg_analysis[]` 每查询一条：`query` / `window_type` / `aggregate_functions` / `group_keys` / `has_distinct` / `focus`（语义字段硬编码自查询定义，§2 表即同款）/ `group`（summary 分组）/ `throughput_avg`（该查询 **comparable 格**的吞吐均值，events/s）/ `cells_done` / `cells_comparable` / `pushdown` / `pushdown_detail`
- `summary[]` 每窗口家族一条：**组内 = 各查询均值的均值**（tumbling = q12；hopping = q5；session = q11；no-window = q4、q15、q16、q17）；无可比格的查询不进组均值，组内全无 → `avg: null`；`cell_count` 记组内参与计算的 comparable 格数
- 人读报告：每查询一行（q / 窗口类型 / avg 吞吐 K/s / 下推状态），`pushdown: no` 的行带 **FAILED** 前缀；末尾四行 summary（"tumbling avg X K/s …"）

## 7. 探测与拒绝判据（blocking）与告警（warn，不拦）

**blocking（拒绝，exit 2）**：

| 判据 | 拒绝条件 | fix 提示 |
|---|---|---|
| Flink 安装 | 目录不存在或缺 `bin/flink` / conf | 指对 `--flink-home` |
| Flink 版本 | 从 `$FLINK_HOME/lib/flink-dist-*.jar` 文件名解析不出版本，或非 1.19.x（改写任何 conf 前核实） | `this skill runs on the Flink 1.19 line only, found <X>`；认不出 → `cannot tell the Flink version`。装 Flink 1.19.x 或指对 `--flink-home`——不给其他线换装配置、不提交基准作业 |
| nexmark | 缺 `bin/run_query.sh` / `conf/nexmark.yaml` | 装 nexmark 可运行树（flink-velox-runtime-install）或指对 `--nexmark-home` |
| conf 可写 | Flink 生效 conf 或 nexmark conf 不可写 | 换到能写该 conf 的用户（如安装属主）运行，或请管理员调整属主/权限后重试——工具不拼装 root 命令、不预置 `--yes` |
| conf / 备份形态 | 生效 conf、`conf/nexmark.yaml` 或其 `.bak` 是符号链接 | 换普通文件（或属主手工换装 / 人工确认后移除 `.bak` 链接）再重跑；不穿透链接换装、不把链接 rename 进位 |
| 崩溃遗留 | conf 内容就是基准口径且无 `.bak`（家族任一成员——本 skill / performance-verify / nexmark-join / nexmark-expr / nexmark-rank——的都算） | 手工恢复 conf/nexmark.yaml 后重跑 |
| `--out` | realpath 不在项目目录（cwd）内 / symlink / 已存在且非普通文件 / 已存在未带 `--overwrite` | 退出 2，**任何动作之前**完成校验 |
| 运行锁 | 另一轮正持有运行锁（内核 flock；全家族共用 `<conf>.flink-velox-bench.lock`，任一成员持锁都算） | 等在跑的那轮（可能是任一家族成员）结束并恢复 conf 后重跑 |
| 参数 | `--queries` 一律 unrecognized（exit 2）；`--parallelism` 非正整数 | 固定查询集不接受覆写；档位只能裁剪 |

**warn（`warnings[]`，检查尽力不拦——REST 抖动 / 槽位偏紧不误 blocked，格子的成败自己说话）**：

| 判据 | 告警条件 | 提示 |
|---|---|---|
| REST | 推导端点 `/overview` 不应答 | 起集群——没有它格会失败，下推判定也取不到 plan |
| 槽位 | workers × `taskmanager.numberOfTaskSlots` < 最大并行度 | 调低 `--parallelism`，或调大槽位重启集群 |

`--skip-check` 把这两项探测整个跳过（连告警都不出）；REST 地址推导仍来自生效 conf（换装固定 conf 需要）。

## 8. 退出码与输出契约

| 退出码 | 含义 |
|---|---|
| 0 | plan 通过；run 所有格 done 且两份 conf 核对恢复（下推 `no` 不影响 0——那是观察，不是失败） |
| 1 | run 有格 failed（报告点名）；或 conf 未能恢复 / 核对失败（`confs_restored=false`，error 列明路径） |
| 2 | 拒绝（缺前置 / 无 `--yes` / `--out` 不合法 / **另一轮持有运行锁** / 参数不合法含 `--queries`）；工具自身异常（`tool aborted`，`confs_restored` 为 `null`——崩溃时无法核对，不猜值，next_step 提示人工核对） |

JSON 顶层键 `flink_velox_nexmark_agg_result`：`success` / `checked_at` / `command` / `side`（native\|gluten，探测自 lib）/ `gluten_jars` / `flink_home` / `nexmark_home` / `effective_conf` / `rest` / `slots` / `calibre` / `queries`（恒七查询）/ `parallelism` / `timeout` / `skip_check` / `evidence_dir` / `runs[]`（query、parallelism、object_reuse 恒 false、status=done\|failed\|pending、runner_exit、duration_s、metrics、comparable、gluten_nodes、agg_gluten_nodes、plan_checked、plan_jids、plan_problem、table、submit_log、flink、detail）/ `agg_analysis[]`（§6）/ `summary[]`（§6）/ `changes[]` / `warnings[]` / `confs_restored`（**run 恒有**：正常态按逐字节核对如实置值；拒绝态未触碰即原件 → `true`；中止态 `null` 无法核对；plan 缺席）/ `next_step` / `error_message`。中止态输出**同一套键**（观测位空值、`tool aborted:` 开头、`agg_analysis` / `summary` 为空数组）。`runs[]` 键集**构造时即恒定**（17 键全量，performance-verify 的键集恒定模式推到全部键）：失败 / 未跑的格 `runner_exit` / `duration_s` / `metrics` / `gluten_nodes` / `agg_gluten_nodes` / `table` / `submit_log` / `flink` 为 null、`comparable` / `plan_checked` 为 false，被尝试到的键由该格实际路径覆盖（超时格的 `submit_log` 文件只在该格有部分输出时存在，detail 落了才指），消费方读 `run['table']` / `run['flink']` 不会 KeyError。

证据树 `<项目>/e2e/perf/agg/`（跨任务沉淀、原地刷新）：`qNN.p<P>.out`（指标表）与 `*.submit.log`（runner 全输出），**逐文件带 `--out` 同款守卫且在格开始与每次写回时都查**：realpath 必须落在项目目录内（上级目录是指向项目外的 symlink 直接判该格 failed——只查末级文件拦不住的逃逸；指向项目内的 symlink 经 realpath 归一后允许）、symlink 不写穿、fifo / 非普通文件不挂死；**格中途被换成 symlink / fifo 的路径在写回时复检拒绝**，不穿透不挂死，该格 failed。指标表解析与 performance-verify 同口径（千分位逗号、K/M/G/T/P/E 单元、Total 行不算数、n/a 记 None）；events ≠ 1 亿、time 非正、吞吐 n/a → 该格 `comparable: false`（detail 点名缺什么，数据仍留）。

## 9. 与其它 skill 的关系

同族五成员（同一固定口径、同一 conf 换装纪律、同一把 `<conf>.flink-velox-bench.lock` 运行锁、查询集互不重叠）：

- `flink-velox-performance-verify`：全量 / 自选查询的原生侧**裸指标表口径**（口径源头——本 skill 的 conf 逐字节拷贝自它）；两份报告数字可比
- `flink-velox-nexmark-join`：join 六查询专项口径（q3/q7/q8/q13/q20/q23）；与本 skill 查询集不重叠，两侧对照分别看各自的报告
- `flink-velox-nexmark-expr`：表达式六查询专项口径（q1/q2/q10/q14/q21/q22）；同上，不重叠
- `flink-velox-nexmark-rank`：排名去重三查询专项口径（q9/q18/q19）；同上，不重叠
- `flink-velox-nexmark-agg`（本 skill）：聚合七查询专项口径（q4/q5/q11/q12/q15/q16/q17）+ 窗口家族汇总

其它相邻：
- `flink-velox-e2e-verify`：单条 SQL 的两侧正确性（本 skill 只报吞吐与 plan 观察，不做结果比对）；本 skill 的 gluten 节点判定与它共用引擎字段匹配法
- `flink-velox-cluster-switch`：切栈工单（本 skill 不设侧门、不重启集群，跑在当前侧）
- `flink-velox-runtime-install`：nexmark 可运行树的安装来源
- nexmark 正确性校验（规划中）：查询集语义的验证
