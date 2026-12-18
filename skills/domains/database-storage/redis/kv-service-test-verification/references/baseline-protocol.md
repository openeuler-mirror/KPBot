# 基线执行协议：相位、快照、轮次与预检

本文件固定一轮 KV 压测的执行顺序与输入条件。所有条目对应基准仓库的
`bin/baseline`、`lib/{validate,env,data,xbase,ycsb}.sh`；其中 `env.sh`、`data.sh`、
`xbase.sh` 未随素材提供，涉及它们的行为只写调用点与契约，不写内部实现。

## 1. 相位与时序

`bin/baseline <workloada|workloadc|workloadg>` 的固定顺序（脚本用 `set -euo pipefail`，
任一步非零即终止本轮）：

| # | 相位 | 关键动作 | 失败处理 |
| --- | --- | --- | --- |
| 1 | 解析参数 | `BASELINE_PROFILE` 覆盖，否则用 `baseline_profile <workload>` 的默认 7 元组；workload 不在白名单 `exit 1` | 立即退出 |
| 2 | 选快照数据集 | `workloadg` 用 `workloadg` 数据集，其余 workload 用 `workloada` 数据集 | — |
| 3 | 起始预检 | `preflight "<workload>/start"` | 非零终止，不恢复数据 |
| 4 | 恢复数据 | `restore_snapshot`，并以 `CONFIRM_STAGE2_RESTORE="$(data_dir <workload>)"` 显式声明目标目录 | 非零终止，不进 warmup |
| 5 | 启动服务 | `start_xbase <split> <data_dir> <proxy_workers> <proxy_brpc> <core_threads> <datanode_brpc>` | 非零终止 |
| 6 | warmup | `run_ycsb … warmup`，`MONITOR_MODE=cpu-only` | 非零终止 |
| 7 | warmup 后预检 | `preflight "<workload>/post-warmup"` | 非零终止 |
| 8 | formal | `run_ycsb … formal`，`MONITOR_MODE=none` | 非零终止 |
| 9 | formal 后预检 | `preflight "<workload>/post-perf"` | 非零终止 |
| 10 | cleanup | `cleanup_baseline` → 受控停止双角色服务，脚本打印 `baseline complete` | INT/TERM 走 trap，退出码 130/143，仍执行停止 |

要点：

- 预检出现三次（start / post-warmup / post-perf），不是一次性的形式检查：warmup 与 formal
  之间环境漂移会改变后续轮次的可比性。
- cleanup 在 `EXIT` trap 中注册，正常结束与异常中断都会执行 `stop_xbase`；不按进程名批量杀进程。
- 单轮失败就终止；修复后新开 run_id 重跑，旧目录与 `invalid_reasons` 原样保留。

## 2. 数据快照固定、load 一次

- 数据集在准备阶段一次性 load，正式轮次不再 load。设计文档的阶段 1 流程是“用独立的小规模
  测试数据运行 YCSB load，再分别 smoke-run workloada 与 workloadc”，load 属于环境准备动作。
- `bin/baseline` 每轮开头调用 `restore_snapshot` 回到固定快照，**不复用上一轮写脏的数据**，
  也不通过重新 load 来“重置”。
- 每轮操作数固定（本案例 formal 每轮 500 万操作），轮次间才可比。
- 素材未提供 `data.sh`，快照路径、校验方式、恢复后的数据规模无法从素材确认。可确认的契约是：
  恢复失败必须显式终止，不得带着可疑数据继续 warmup/formal。

## 3. workload 与 profile 串

profile 串 7 个字段，空格分隔：

```text
SPLIT JVMs THREADS PROXY_W PROXY_BRPC CORE DN_BRPC
```

默认 profile（`baseline` 与 `profile` 共用同一格式）：

| workload | profile |
| --- | --- |
| `workloada` | `6-10 2 64 32 16 8 4` |
| `workloadc` | `8-8 2 256 64 32 8 8` |
| `workloadg` | `10-6 2 256 64 32 6 6` |

- 支持 split：`2-14`、`3-13`、`4-12`、`5-11`、`6-10`、`8-8`、`10-6`，表示 proxy 与 datanode
  在 CPU `32-47` 上的核数分配。实测记录覆盖两种：`6-10` → proxy `32-37`、datanode `38-47`；
  `4-12` → proxy `32-35`、datanode `36-47`。
- `BASELINE_PROFILE="4-12 2 64 4 4 8 4"` 覆盖完整 7 元组，`bin/baseline` 与 `bin/profile` 通用。
- `run_ycsb` 自身还会校验：workload 白名单、`jvms`/`threads` 为正整数、`kind ∈ {warmup, formal}`；
  不合规直接失败，不进入压测。

## 4. JVM、线程与操作数分配

- 调用形态：`run_ycsb <workload> <split> <jvms> <threads> <kind> <index>`。
- run_id 形态：`<workload>-<split>-j<jvms>-t<threads>-<kind>-<index>-<timestamp>`，
  一轮一个目录，时间戳防止覆盖。
- 操作数按 JVM 均分：`floor(expected_operations / jvms)`，余数依次分给前 `remainder` 个 JVM。
  因此多 JVM 的操作数可能相差 1，**汇总分位不能假设各 JVM 权重相同**。
- 每个 JVM 独立输出 `ycsb-<i>.log`，退出码写入 `jvm-<i>.exit`；启动前校验
  `runtime/active-split.txt` 与 `runtime/active-data-dir.txt` 是否等于本轮值，不等即失败
  （防止把上一轮的服务/数据目录串到本轮）。
- YCSB 启动固定为：`setsid numactl --physcpubind="${YCSB_CPUS}" --membind=1` 后运行 Redis binding，
  连接 `127.0.0.1:7666`，参数含 `recordcount`、`operationcount`、`threadcount`、`target=0`，
  采集 `measurementtype=hdrhistogram`、`measurement.histogram.verbose=true`、
  `hdrhistogram.percentiles=50,95,99,99.9,99.99`。
- 等待 JVM 进程组：任一 JVM 失败，其余 JVM 被 TERM 并返回非零，本轮判失败。

## 5. 监控采集边界

| 轮次 | MONITOR_MODE | 采集动作 | 产物 |
| --- | --- | --- | --- |
| warmup | `cpu-only` | `taskset -c "${MONITOR_CPU}" mpstat -P "${XBASE_CPUS}" 1` | `mpstat.log` |
| formal | `none` | 不启动监控进程 | `xbase_cpu_average=null` 属正常 |

- CPU 数字只来自 warmup；formal 的摘要里 CPU 为空不代表采集失败。
- `bin/profile` 是另一条路径：每个 workload 依次跑 warmup、stat、topdown、topdown-user、
  topdown-kernel、oncpu、offcpu，采样窗口统一 20 秒，结果写入
  `results/profile/<时间>-<XBase 短 commit>/`（`manifest.json` + `summary.md`）。
  **剖面轮的 20 秒窗口不是 formal 口径**，不能当正式性能数字引用。

## 6. 预检清单（开跑前逐项过）

| 检查项 | 判据 | 失败后果 |
| --- | --- | --- |
| 数据盘 | `findmnt -no FSTYPE /nosql-data` 为 `xfs` | 终止 |
| RPS | 写入 `/sys/class/net/lo/queues/rx-0/rps_cpus` 后回读等于 `${RPS_MASK}` | 终止 |
| CPU governor | 相关 CPU 的 `scaling_governor` 为 `performance`。素材实现硬编码检查 CPU `32-63`、`96-191` 与 `MONITOR_CPU`，换拓扑要同步改清单 | 终止 |
| 外部负载 | `ps -eLo pid,lwp,psr,pcpu,comm` 中 CPU `32-47` 上除 `ps`、`kvrocks-proxy`、`kvrocks-datanode` 外无 `pcpu>10%` 的线程 | 终止 |
| CPU 亲和 | `/proc/<pid>/status` 的 `Cpus_allowed_list` 等于规划的 proxy/datanode CPU 集 | 终止 |
| NUMA 内存 | `/proc/<pid>/numa_maps` 全部为 `bind:0` | 终止 |
| 端点占用 | 启动前 TCP 端口未监听 / UDS socket 路径不存在；启动后监听者 pid 与 PID 文件一致 | 终止 |
| 传输一致性 | datanode `bind` 与 proxy `storage-backend-addrs` 指向同一 endpoint | 终止 |
| 仓库状态 | benchmark/XBase/brpc/YCSB 的 HEAD 与改动状态；素材实现只 WARN 不 FAIL（git 不可读也放行） | 记录后继续 |

## 7. 复用与降级：明确失败，不静默重跑

- **先预检再开跑**：预检不过不恢复快照、不启动服务。任何“先跑一轮看看”都属于污染数据盘与
  run 目录。
- **缺 JVM**：启动前解析 `ycsb_java_home`；解析失败时本轮必须显式失败并在报告记录缺失项。
  不允许换 JVM、切 Java 版本后静默重跑（该函数实现未随素材提供，此处只作契约要求）。
- **缺快照**：`restore_snapshot` 非零 → `set -euo pipefail` 终止，不进入 warmup/formal。
  不允许“跳过恢复直接跑”。
- **缺服务/PID/端点**：亲和、NUMA、端点核验失败即停；PID 文件残留用 `quarantine_stale_pidfile`
  隔离并记录，不直接复用旧 PID。
- **不覆盖、不重试**：同一 run_id 目录不覆盖；失败轮保留 `invalid_reasons` 与日志，修复后
  新开 run_id。重复跑出的结果单独成轮，不与旧轮混算。
- **中断**：SIGINT/SIGTERM 退出码 130/143，仍执行 cleanup 停止服务，避免残留进程占 CPU。

## 8. 开跑前最后一页检查

1. profile 串与上一轮是否只差一个变量；版本三元组是否记全。
2. 数据快照名与 `data_dir` 是否匹配本轮 workload。
3. `XBASE_CPUS` 上是否还有非服务负载；governor 是否 performance。
4. 预期操作数与轮次计划是否写进配置记录草稿。
5. run 目录是否可写、是否与本轮 run_id 冲突。

以上任一不满足就不开跑；已开跑后才发现口径问题的轮次判 invalid，不进入对比。
