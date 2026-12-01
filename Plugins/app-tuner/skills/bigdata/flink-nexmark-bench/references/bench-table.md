# 引擎判据表（bench-table）

> `flink-nexmark-bench` 的口径、矩阵、纪律与契约判据。事实来源：`scripts/nexmark_bench.py`（实现）、
> `conf/nexmark-bench.yaml`（口径）。本表给检视人与消费方对照，不重复 SKILL.md 的用法。

## 1. 固定口径（唯一定义处）

| 项 | 值 | 来源 |
|---|---|---|
| events | 100,000,000 | `nexmark.workload.suite.bench.events.num` |
| tps | 50,000,000 | `nexmark.workload.suite.bench.tps` |
| 查询集（suite） | q0–q23 除 q6 | `nexmark.workload.suite.bench.queries`（q6 在 nexmark 源码里标注不可运行） |
| warmup | 120s / 1e8 events / 5e7 tps | `nexmark.workload.suite.bench.warmup.*` |
| sink | blackhole | 上游 run_query.sh 的 `oa` 模式 |
| r0 | `pipeline.object-reuse: false` | 可比口径，每格必跑 |
| r1 | `pipeline.object-reuse: true` | 仅 `--object-reuse`，在每个 r0 格之后 |
| REST | 来自 Flink 实际读的 conf | `flink.rest.address` / `flink.rest.port` 按本机填入 |

口径文件与 flink-velox-performance-verify / nexmark-join / nexmark-agg / nexmark-expr / nexmark-rank 的
`conf/nexmark-bench.yaml` 逐字节相同（tier-A 用例钉死）；上层 skill 将来迁移到引擎后不再各带副本。

## 2. 矩阵

`cells = 查询 × 并行度 × (r0 [, r1])`，执行顺序：查询外层、并行式中层、r0 → r1 内层。
默认 `--queries q0`、`--parallelism 1,4,8,16`。第一格失败即停，其余格 `pending`。

## 3. 引擎 vs 上层（边界）

| 事 | 谁做 |
|---|---|
| 探测环境、版本门禁（1.19 线）、conf 换装与恢复、家族锁、提交、REST 跟踪、捕获指标表、证据、超时取消 | **引擎** |
| 取 plan 判下推（gluten 节点）、类别分析（join 类型 / 窗口族 / 表达式 / 排名去重）、平均与结论 | 上层 skill |
| 哪一侧该跑（侧别门禁） | 上层 skill（引擎只记录 `side` 与 `gluten_jars`） |
| 归属凭据 | 引擎给 **回执 jid**（`runs[].jid`），上层只认它去 `GET /jobs/<jid>/plan`；jid 为 None 的格不得归属任何 plan |

引擎在两侧都**不**请求 `/jobs/<jid>/plan`（tier-A 用例钉死：native 与 gluten 各跑一次，RestStub 零 plan 请求）。

## 4. conf 纪律

- 备份：`<conf>.flink-nexmark-bench.bak`，同目录临时文件 → fsync → 以原件 `mode & 0o777` chmod → rename；临时文件创建即 0600
- 锁：`<conf>.flink-velox-bench.lock`，**家族唯一**——performance-verify / nexmark-join / nexmark-agg / nexmark-expr / nexmark-rank 与本引擎 flock 同一个文件（名字不带 skill 名；本 PR 把 performance-verify 的 `O_EXCL`+pid 独占锁换成内核 flock、nexmark-join 的自家锁名改名，否则互斥只有一个方向）。tier-A 读五个兄弟脚本的 `LOCK_SUFFIX` 钉死这张表。fd 握到恢复校验完成为止；崩溃持有者的 flock 随进程消亡，文件本身永不删除——所以管理员代跑后锁文件可能以 0644 留在原地、安装属主只读：`O_RDWR` 被拒时退到 `O_RDONLY` 取 flock（flock 不要求可写），pid 诊断文本尽力而为
- 恢复：读备份 → rename 回位 → 读回逐字节相同才算恢复；原件 uid/gid chown 回去（copystat 不复制属主）
- 遗留：有本引擎 `.bak` → run 开始时先放回；conf 里是固定口径而没有 `.bak` → 拒绝，并点名旁边其它成员后缀的备份（原件可能在它下面）
- 链接：conf / 备份 / 锁任一是符号链接 → 拒绝

## 5. 超时与中断

| 情形 | 动作 |
|---|---|
| runner 超时 | 杀整个进程组（自有会话，SIGKILL）；部分输出落 `*.submit.log`；`PATCH /jobs/<jid>?mode=cancel` **只取消回执 jid** |
| 无回执 jid | 一个都不取消（时间窗会误伤共享集群上别人的作业），detail 写明 |
| 部分日志写失败 | 只写进 detail（"could not be written: …"），**取消照做**——落日志是证据，取消是作业，二者解耦 |
| SIGINT / SIGTERM | 同上杀进程组；runner 被杀前已打印的输出落 `*.submit.log`，其中的回执 jid 同样只取消它自己；没有 jid 一个都不取消，detail 写明；conf 照常恢复（`_no_interrupts` 守住恢复段） |
| 取消被拒 / REST 不通 | 不致命（格子已经因超时失败），detail 如实说明可能仍在跑、请手工取消 |

## 6. 路径规则（`--out` 与证据同一条）

1. 对**原始参数逐段** lstat，任一段是符号链接即拒（`link/../x` 不能靠词法折叠放行；`--evidence-dir` 也按原始参数检查，不先 `abspath`）
2. 完整解析后的目标须在项目目录（realpath(cwd)）内
3. 已存在的非普通文件不开（fifo 会卡住写入）；`--out` 已存在需 `--overwrite`；**`--out` 不得是本轮换装 / 备份 / 锁定的任一文件**（解析后路径或 inode 相同即拒，硬链接也算）
4. 写入用 `os.open(real, O_WRONLY|O_CREAT|O_NOFOLLOW, O_EXCL / O_TRUNC)` 打开解析后的路径
5. 启动前查一次（`run` 的证据目录、`--out`），每格开始与每次写再查

## 7. 输出契约

- 顶层 22 键 + `confs_restored`（plan 不带）；**无** analysis / summary / pushdown
- `runs[]` 13 键恒定：`query` `parallelism` `object_reuse` `status` `runner_exit` `duration_s` `metrics` `comparable`
  `jid` `table` `submit_log` `flink` `detail`
- 拒绝态 `refused:`（exit 2，`confs_restored: true`，零子进程；含 Flink conf 的 YAML 形态检查：行内映射 / 序列、锚点 / 别名 / 标签、合并键、引号键一律拒绝——本引擎的逐行读写器看不见它们，plan 阶段即拒）；中止态 `tool aborted:`（exit 2，`confs_restored: null`）
- 失败后的重跑从第一格重新开始（已完成格重新测量、证据原位刷新），不按格续跑——next_step 如实这样说
- `run` 不带 `--yes` 是拒绝态的契约分支（`refused:` JSON、exit 2、`confs_restored: true`、零子进程）
- 用法级拒绝（q6 / 未知查询、`--timeout` 非正、`--out` 或证据目录违反路径规则）在契约之前：stderr 说明、exit 2、无 JSON、零子进程

## 8. 退出码

0 全部格子完成且 conf 已恢复；1 有格失败 / 未跑 / 中断 / conf 未恢复；2 拒绝 / 中止 / 用法错误。
