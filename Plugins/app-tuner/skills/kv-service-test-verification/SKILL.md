---
name: kv-service-test-verification
description: >
  KV 服务（XBase proxy + datanode 双角色）YCSB 基线的执行、验收与归档：固定数据快照、
  warmup（只采 CPU）与 formal（不采监控）相位、多 JVM HDR 直方图合并分位、运行有效性门禁
  （操作总数 / Return=OK / runtime / 日志错误签名 / 退出码 → valid + invalid_reasons）、
  配置记录（配置元组 × 版本三元组 × N 轮结果 × CV × 证据目录）与 A/B 同口径噪声判定。
  用于判断一轮 KV 压测结果能否采信、能否进入对比、两腿差异是否超过噪声。
  不适用：构建/部署/启停（→ kv-service-build-deployment，同系列待合入）、热点归因
  （→ kv-service-hotspot-analysis，同系列待合入）、优化实施（→ kv-service-performance-optimization，同系列待合入）、
  RocksDB 单实例基线（→ rocksdb-test-baseline）。
  触发词：KV 服务测试、YCSB 基线、XBase baseline、有效性校验、invalid_reasons、
  HDR 分位合并、p50/p95/p99/p99.9、配置记录、CV、A/B 同口径、结果可采信。
license: MulanPSL-2.0
compatibility: >
  XBase 双角色（kvrocks-proxy + kvrocks-datanode）与 YCSB Redis binding；
  aarch64 Linux（Kunpeng 920G：192 物理核 / 384 逻辑 CPU / 4 NUMA 节点实测）；
  依赖 bash、python3、numactl、taskset、mpstat、ss、findmnt、git；
  需基准仓库提供 bin/baseline、lib/{env,validate,data,xbase,ycsb}.sh、python/parse_run.py。
metadata:
  skill_type: benchmark
  category: testing
  domain: kv_service
  version: "1.0.0"
---

# KV 服务 YCSB 基线验收

> 定位：把一次 KV 压测从“跑完”推进到“可采信、可对比、可归档”。
> 两条硬线：**没有通过有效性门禁的数字不进入对比；口径不同（快照/配置/版本/轮次）的数字不合并。**

## 何时使用

- 跑或复跑 `workloada` 基线，要判定这一轮的 `summary.json` 是否 `valid`。
- 多个 JVM 的 YCSB 日志要汇总成 p50/p95/p99/p99.9，并生成可对比的 `summary.json`。
- 新配置或新提交与旧基线做 A/B，需要先对齐口径再判“提升”是否真实。
- 整理配置记录与证据目录，回答“这组数字能不能入库、能不能被引用”。
- 结果反常（吞吐跳变、分位长尾、错误计数）时，先判数字是否可采信，再决定是否转交热点分析。

## 不适用

| 请求 | 去向 |
| --- | --- |
| RocksDB 单实例 JNI YCSB 的 load/warmup/workload a-f | `rocksdb-test-baseline`：那边只做单实例执行与报告，**不含有效性门禁与配置记录**；本 skill 面向 proxy+datanode 双角色服务，强制数据有效性 |
| 单变量交替 A/B 的执行协议（交替调度、健康度判定、脚本退出码契约） | `alternating-ab-protocol`：本 skill 只沿用“同机同时窗交替”原则与噪声边界，不复述其执行细节 |
| 构建、部署、启停双角色服务、数据盘初始化 | `kv-service-build-deployment`（同系列待合入） |
| 瓶颈归因（perf/SPE/c2c/火焰图） | `kv-service-hotspot-analysis`（同系列待合入） |
| 优化实施与回滚 | `kv-service-performance-optimization`（同系列待合入） |

> 与 `rocksdb-test-baseline` 的关键差异：本 skill 把“这轮数据是否有效”做成门禁（操作数、
> 每类操作 Return=OK、runtime、日志错误签名、退出码），并把结果固定为配置记录的一行；
> 缺任一项只能报 `invalid`，不得当作基线数字引用。

## 输入

| 输入 | 要求 | 缺失后果 |
| --- | --- | --- |
| 基准仓库 | `bin/baseline`、`lib/{env,validate,data,xbase,ycsb}.sh`、`python/parse_run.py`、`workloads/` | 无法执行或无法解析，停止 |
| 双角色服务 | 1 × `kvrocks-proxy` + 1 × `kvrocks-datanode`，各带 conf/PID/日志；两端 endpoint 一致 | 预检失败，停止 |
| 固定数据快照 | 与 workload 对应；每轮恢复到同一快照 | 缺快照明确失败，禁止静默重跑 |
| profile 串 | `SPLIT JVMs THREADS PROXY_W PROXY_BRPC CORE DN_BRPC` | 无默认 profile 即停止 |
| 版本三元组 | 服务（XBase）/ 代理（brpc）/ benchmark 提交；YCSB 版本另记 | 结果不可对比，只能作无效记录 |
| 运行环境 | XFS 数据盘、CPU governor=performance、RPS 固定、XBase CPU 无外部负载 | `preflight` 失败，停止 |
| 产物目录 | `results/runs/` 可写；profile/诊断目录按需 | 不能归档，停止 |

变量（`XBASE_CPUS`、`YCSB_CPUS`、`MONITOR_CPU`、`NOFILE_LIMIT` 等）由基准仓库
`lib/env.sh` 提供，素材未含该文件，**以实际仓库值为准，不要在 skill 内写死**。

## 流程与门禁

### 执行步骤

| # | 步骤 | 动作 | 通过条件 |
| --- | --- | --- | --- |
| 1 | 定口径 | 记录版本三元组、profile 串、workload、快照标识、机器/NUMA、轮次计划 | 六项齐全才开跑 |
| 2 | 预检 | `preflight <workload>/start`：XFS、RPS、governor、外部负载、CPU/NUMA 亲和 | 全过；任一失败即停 |
| 3 | 单轮执行 | `bin/baseline <workload>`：restore → start → warmup(`cpu-only`) → formal(`none`) → cleanup | 脚本退出 0 且打印 `baseline complete` |
| 4 | 判有效 | `python3 python/parse_run.py <run_dir>` 生成 `summary.json` | `valid=true` 且 `invalid_reasons=[]`；否则判 invalid |
| 5 | 汇总 | N 轮吞吐/CPU/分位/错误 + CV，写入配置记录 | 轮次与 CV 满足 `references/ab-and-noise.md` 的判定条件 |
| 6 | A/B 与归档 | 同口径两腿对比，证据目录入记录 | 差异超噪声且方向一致才写结论 |

### 有效性门禁 checklist（逐条机械检查）

- [ ] `operations == metadata.expected_operations`（多 JVM 求和）
- [ ] 每个操作类型 `Return=OK` 数 == 该操作 `Operations` 数；任何非 OK 返回计数为 0
- [ ] `round_wall_ms > 0` 且 `throughput_ops_sec == operations / (round_wall_ms / 1000)`；缺起止时间时才用 `runtime_ms` 近似并在 metadata 标注
- [ ] 每个 `jvm-<i>.exit` 存在且内容为 `0`
- [ ] `xbase-new.log` 存在，且不命中 `ERROR|FATAL|AddressSanitizer|Segmentation fault|Check failed`
- [ ] `monitor_mode ∈ {none, cpu-only}`；warmup=cpu-only、formal=none
- [ ] `baseline_eligible == true`（`expected_operations`/`recordcount` 未被覆盖）
- [ ] 分位来自合并直方图重算，不是 YCSB 汇总行，也不是多 JVM 分位取平均
- [ ] 任一条不满足 → `valid=false`，把 `invalid_reasons` 原样记录，**不重跑掩盖**

### 判定要点：分位、吞吐与 CPU

- **分位**：每个 JVM 的 HDR 直方图按桶计数相加，在合并直方图上取
  `rank = max(1, ceil(total × p / 100))` 对应的桶值；**禁止对各 JVM 的 p99 取算术平均**。
- **吞吐**：`Σoperations / (round_wall_ms / 1000)`；`round_wall_ms` 取各 JVM 最早开始→最晚结束的跨 JVM 墙钟。只有缺起止时间时才用 `max(runtime_ms)` 近似并标注；启动偏差 ≥1% 时 max 会高估吞吐。
- **CPU**：`mpstat -P <XBASE_CPUS>` 逐核 `100 - idle` 的采样均值；持续低载核定义为
  `<70%` 连续 3 个采样。CPU 只在 warmup 采集，formal 的 CPU 为空是设计使然，不判 invalid。
- **时长**：formal 以操作数计（本案例每轮 500 万操作），时长由吞吐决定；`bin/profile` 的
  20 秒采样窗口属于剖面路径，**不是 formal 口径**。

## 标定案例（条件绑定，不可外推）

以下数字来自同一台 Kunpeng 920G 的单机 1 Proxy + 1 Datanode、`workloada`、formal 轮，
仅用于说明噪声量级与方法，不作为其它机器/配置的期望值。完整链条见
`references/ab-and-noise.md`。

| 条件（配置 / 版本 / 轮次） | 实测 | 结论用途 |
| --- | --- | --- |
| `4-12 2 64 4 4 8 4` + UDS + XBase `adfafa1`/brpc `0d0863d6`，五轮 formal，每轮 500 万操作 | 145,830.072 ops/s，CV 0.208% | 安静环境 CV 参考（干扰进程固定 NUMA node 2） |
| 同上，XBase `a05b791`/brpc `0d0863d6`，五轮 formal | 146,339.222 ops/s，CV 0.278% | 均值 +0.349% 且分布重叠；benchmark 提交未记录 → 只记逐轮值与均值，结论标“待补证” |
| `4-12 …` 同日 TCP–UDS–TCP 三轮 formal，各 500 万操作 | TCP 130,452.933 / UDS 141,924.496 / TCP 128,465.353；两轮 TCP 相差 1.55%，UDS 相对两轮 TCP 均值 +9.63% | 交替顺序与轮间波动量级 |
| `4-12 …` brpc 对比，benchmark `ed455843`，每提交两轮 | 153,240.276 → 184,284.661（+20.2586%）→ 196,560.420（+28.2694%） | 大幅差异两轮即可复现，不适用于 1% 级判定 |

## 产物与输出契约

| 产物 | 位置/内容 | 用途 |
| --- | --- | --- |
| `summary.json` | `results/runs/<run_id>/`；含 `valid`、`invalid_reasons`、`operations`、`runtime_ms`、`throughput_ops_sec`、`latency.<op>.{p50,p95,p99,p99.9,p99.99}`、`xbase_cpu_average`、`gc_time_percent` | 单轮判定与对比入参 |
| `metadata.json` | 同目录；`run_id`、`workload`、`split`、`jvms`、`threads_per_jvm`、`expected_operations`、`recordcount`、`baseline_eligible`、`monitor_mode`、`kind`、`xbase_cpus`、`ycsb_cpus`、PID、`data_dir` 等 | 复现实验条件 |
| run 目录证据 | `ycsb-<i>.log`、`jvm-<i>.exit`、`mpstat.log`（仅 warmup）、`xbase-new.log`、`proxy.conf`、`datanode.conf`、`log-offsets.tsv`、`start-epoch-ns`/`end-epoch-ns` | 争议复核 |
| 配置记录行 | profile 串 + 版本三元组 + N 轮吞吐/CPU/分位/错误 + CV + 证据目录 | 跨轮/跨版本对比 |

字段全表与目录树见 `references/artifact-contract.md`。

## 证据边界与限制

- **标定范围**：aarch64 Kunpeng 920G（192 物理核 / 384 逻辑 CPU / 4 NUMA）、XBase 逻辑 CPU
  固定在 `32-47`、单机 1 Proxy + 1 Datanode、`workloada`、指定提交与传输方式；其它组合须重新标定。
- **素材缺口**：`lib/env.sh`、`lib/data.sh`、`lib/xbase.sh` 未随素材提供；快照恢复方式、
  JVM 选择（`ycsb_java_home`）、启停与端点核验的调用点未验证。本 skill 只约束调用点、
  失败可见性与产物契约，不对内部实现作承诺。
- **warmup 口径未记录**：脚本与 formal 共用 `baseline_operations`，但素材只记录 formal
  每轮 500 万操作，warmup 的实际操作数与时长未记录，不得引用为实测值。
- **数据正确性边界**：YCSB 只校验操作返回状态，**不校验读取值的新鲜度**；HGETALL 缓存收益
  只在单 Datanode 的 HGETALL/HMSET 路径验证，不具备分布式一致性（多 Datanode、迁移、
  故障切换、副本读未覆盖）。
- **采集参数不可改**：`target=0`（不节流）、`measurementtype=hdrhistogram`、
  `measurement.histogram.verbose=true` 由 `ycsb.sh` 固定；改动会破坏轮次与版本间可比性。
- **结论边界**：未闭环的判断只出现在 `references/ab-and-noise.md` 的“禁止下结论”清单，
  不写成能力承诺；单轮 `invalid` 不等于服务不可用，只表示该轮数字不可用于对比。

## 参考

| 文件 | 何时读 |
| --- | --- |
| [references/baseline-protocol.md](references/baseline-protocol.md) | 相位顺序、快照与 load、profile 串、预检清单、复用与降级 |
| [references/validity-and-metrics.md](references/validity-and-metrics.md) | 门禁判据、日志错误签名、HDR 合并算法、指标口径、坑与反例 |
| [references/artifact-contract.md](references/artifact-contract.md) | run 目录树、metadata/summary 字段表、配置记录模板、证据目录 |
| [references/ab-and-noise.md](references/ab-and-noise.md) | 同口径要素、轮次与 CV、实测数字链、禁止下结论条件、失效模式 |

相邻 skill：`rocksdb-test-baseline`（单实例执行，分工见“不适用”）、
`alternating-ab-protocol`（A/B 执行协议）；以下 kv-service 姊妹 skill 均属同系列待合入，未合入前不做移交，按本 skill 内降级步骤自行取证：
`kv-service-architecture`（机制与架构）、`kv-service-build-deployment`（环境与启停）、
`kv-service-hotspot-analysis`（归因）、`kv-service-performance-optimization`（优化实施）。
