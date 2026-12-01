# 产物契约：run 目录、metadata、summary 与配置记录

本文件固定“一轮测试留下什么、字段什么含义、报告怎么写”。字段集合以基准仓库
`lib/ycsb.sh`（写 `metadata.json`）与 `python/parse_run.py`（写 `summary.json`）为准；
口径解释见 [validity-and-metrics.md](validity-and-metrics.md)。

## 1. run 目录树

一轮一个目录：`${BENCH_ROOT}/results/runs/<run_id>/`，`run_id` 形态为
`<workload>-<split>-j<jvms>-t<threads>-<kind>-<index>-<timestamp>`。

```text
results/runs/<run_id>/
  metadata.json          # 运行条件（JVM 启动前写入）
  proxy.conf             # 当轮实际 proxy 配置副本
  datanode.conf          # 当轮实际 datanode 配置副本
  log-offsets.tsv        # 运行前日志文件大小（用于截取增量）
  start-epoch-ns         # 整轮开始时间（纳秒）
  end-epoch-ns           # 整轮结束时间（纳秒）
  ycsb-<i>.log           # 每个 JVM 的 YCSB 输出（含 HDR 直方图桶）
  jvm-<i>.exit           # 每个 JVM 的退出码
  mpstat.log             # 仅 warmup（cpu-only）存在
  xbase-new.log          # 运行窗口内 XBase 日志增量
  summary.json           # parse_run.py 生成，含 valid/invalid_reasons
```

约定：

- `proxy.conf` / `datanode.conf` 是当轮实际生效配置的副本，传输方式、端口、绑核以它们为准。
- `jvm-<i>.exit` 由每个 JVM 子 shell 写入，失败轮也必须存在（否则门禁报 `missing`）。
- `log-offsets.tsv` 决定 `xbase-new.log` 的窗口；手工补日志时必须同步更新，否则会漏掉或重复。

## 2. metadata.json（21 个字段）

| 字段 | 含义 | 备注 |
| --- | --- | --- |
| `run_id` | 本轮唯一标识 | 与目录名一致 |
| `workload` | `workloada|workloadc|workloadg` | 文件快照按 workload 选择 |
| `split` | proxy/datanode 核数分配，如 `4-12` | 必须与 active split 一致 |
| `proxy_count` | Proxy 进程数 | 本案例固定 1 |
| `proxy_pid` / `datanode_pid` | 双角色进程 PID | 用于核对亲和与 NUMA |
| `jvms` | YCSB JVM 数 | 决定 `ycsb-<i>.log` 与 `jvm-<i>.exit` 个数 |
| `threads_per_jvm` | 每 JVM 线程数 | 与 profile 串一致 |
| `expected_operations` | 本轮期望操作总数 | 门禁基准；被覆盖即失去基线资格 |
| `recordcount` | 数据集记录数 | 与快照一致 |
| `data_dir` | 本轮数据目录 | 与 active data dir 一致 |
| `baseline_eligible` | 参数是否满足基线资格 | 覆盖操作数/记录数后为 false |
| `monitor_mode` | `none` 或 `cpu-only` | formal=none、warmup=cpu-only；解析器必须校验 kind 与 monitor_mode 配对，错配拒收 |
| `monitor_cpu` | 采集进程绑定的 CPU | 来自基准仓库环境变量（`lib/env.sh`，素材未含该文件） |
| `kind` | `warmup` 或 `formal` | 只允许两种 |
| `index` | 轮次索引（`baseline-warmup-<ts>` / `baseline-perf-<ts>`） | 便于按批组织 |
| `iostat_device` | 数据盘块设备名 | 由 `/nosql-data` 挂载源解析 |
| `xbase_cpus` | 服务绑核集合 | 来自基准仓库环境变量（`lib/env.sh`，素材未含该文件） |
| `ycsb_cpus` | YCSB 绑核集合 | 来自基准仓库环境变量（`lib/env.sh`，素材未含该文件） |
| `xbase_membind` | 服务 NUMA 节点 | 本案例 0 |
| `ycsb_membind` | YCSB NUMA 节点 | 本案例 1 |

> 变体记录：`4-12 2 64 4 4 8 4` 的实测轮即 proxy 绑 `32-35`、datanode 绑 `36-47`；
> `xbase_membind=0`、`ycsb_membind=1` 是素材脚本写死的值，换机器要重核 NUMA 规划。

## 3. summary.json

`summary.json` 在 `metadata.json` 全字段基础上增加 11 项；`valid` 与 `invalid_reasons`
是报告必须引用的两个字段。

| 字段 | 口径 |
| --- | --- |
| `operations` | 各 JVM 各操作 `Operations` 之和，必须等于 `expected_operations` |
| `operation_counts` | 按操作类型分组的操作数 |
| `returns` | 按操作类型 × 返回码的计数；`OK` 必须等于对应操作数 |
| `round_wall_ms` | 整轮墙钟跨度（各 JVM 最早开始 → 最晚结束）；启动偏差 >1% 时必须用它作吞吐分母 |
| `runtime_ms` | 各 JVM `RunTime(ms)` 的最大值；仅当启动偏差可忽略时作墙钟近似 |
| `throughput_ops_sec` | `operations / (round_wall_ms / 1000)`；缺起止时间时用 `runtime_ms` 近似并标注 |
| `gc_time_percent` | 各 JVM `TOTAL_GC_TIME_%` 的最大值 |
| `latency.<op>` | 合并直方图后的分位：`count`、`p50`、`p95`、`p99`、`p99.9`、`p99.99` |
| `xbase_cpu_average` | warmup 采样的服务 CPU 均值；formal 为 `null` |
| `xbase_per_cpu_average` | 逐核均值（`XBASE_CPUS`） |
| `valid` | `invalid_reasons` 为空时为 true |
| `invalid_reasons` | 门禁失败原因列表，原样引用 |

`latency` 的键是操作类型（`READ`/`UPDATE`/`INSERT`/`SCAN`/`READ-MODIFY-WRITE` 等），
只覆盖本轮日志里出现且能解析桶的操作；缺键要在报告说明，不能补 0。

## 4. 证据目录与命名

| 证据类型 | 路径形态 | 内容 |
| --- | --- | --- |
| 单轮结果 | `results/runs/<run_id>/` | §1 的目录树 |
| 剖面 | `results/profile/<YYYYMMDD-HHMMSS>-<XBase 短 commit>/` | `manifest.json` + `summary.md` |
| 诊断（SPE/c2c） | `results/diagnostic/current-best-<短 commit>-<时间戳>/{spe,c2c}/` | 归因原始数据 |

实测样例（用于核对命名，不是规范模板）：

- `results/profile/20260725-145945-5be3874a12b0/`
- `results/runs/workloada-4-12-j2-t64-formal-baseline-perf-20260728-152033-20260728-152033/`
- `results/diagnostic/current-best-592df06-20260730-200050/c2c/`

约定：目录名带时间戳与短 commit，便于把“配置记录的一行”反查到具体证据；剖面与诊断目录
不能替代 formal 的 run 目录，两类数字分开引用。

## 5. 配置记录模板

配置记录一行 = **配置元组 × 版本三元组 × N 轮结果 × 统计 × 证据目录**：

| 列 | 内容 |
| --- | --- |
| 配置元组 | 7 字段 profile 串 + 传输方式（TCP/UDS）+ 非默认参数（如 `storage-rpc-batch-size`） |
| 版本三元组 | 服务（XBase commit）/ 代理（brpc commit）/ benchmark commit；YCSB 版本单列 |
| 轮次 | 计划轮数 / valid 轮数；invalid 轮单独注明原因 |
| 吞吐 | 逐轮 ops/s + 均值（均值只对 valid 轮计算） |
| CPU | 角色 CPU 利用率（如 proxy 97-98%、datanode 77-80%），注明采集轮次 |
| 分位 | 合并直方图口径的 p50/p99（按操作类型），注明单位 |
| 错误 | 非 OK 返回计数、`invalid_reasons` |
| CV | 跨轮吞吐变异系数；素材只在五轮组记录（0.208%、0.278%），两轮组未记录 |
| 证据目录 | 每轮的 `results/runs/<run_id>/`；剖面/诊断另列 |

示例行（数字均来自素材，条件见列内）：

| 配置元组 | 版本三元组 | 轮次 | 吞吐（ops/s） | CV | 证据 |
| --- | --- | --- | --- | --- | --- |
| `4-12 2 64 4 4 8 4` + UDS | XBase `adfafa1` / brpc `0d0863d6` / benchmark 提交未记录 | 5/5 | 145,640.966；146,177.459；145,751.348；145,471.473；146,109.114；均值 145,830.072 | 0.208% | 时间索引 `113155`、`113331`、`113505`、`113639`、`113815` |
| `4-12 2 64 4 4 8 4` + UDS | XBase `592df063` / brpc `0d0863d6` / benchmark `ed455843` | 2/2 | 153,280.196；153,200.355；均值 153,240.276 | 未记录 | `results/runs/workloada-4-12-j2-t64-formal-baseline-perf-20260804-100248-…` |

模板纪律：

- 缺 benchmark commit 的行必须标“未记录”，不能补猜；这直接决定该行能否与其他版本对比。跨版本“性能持平/提升”结论在 benchmark 提交补齐前只能标“待补证”。
- CV 只在轮数足够时填（建议 ≥3 轮）；两轮只能给逐轮值与均值，不给 CV 结论。
- 每行至少挂一个 run 目录；报告里的分位/吞吐必须能追到该目录的 `summary.json`。

## 6. 归档与引用规则

- 一轮一目录，按时间戳命名；**不覆盖**既有目录，失败轮也保留。
- 报告引用“目录名 + 字段名”，不把数字复制到多处形成第二份事实来源。
- 结论必须挂证据：每个“提升/持平/劣化”后面至少跟一条 run 目录或配置记录行。
- 剖面（profile/SPE/c2c）作为归因材料与 formal 结果分列，不混入同一张吞吐表。
- 跨轮比较前先核对版本三元组、配置元组、快照与轮次是否一致；不一致的行只能各自陈述，
  不能合并成一条趋势。
