# 分层归因与六轮采集协议

本文件承载"怎么采、采到什么程度算够、哪些数字不能当证据"。数值来自 4-12 配置标定案例
（Proxy 4 核 CPU 32-35、Datanode 12 核 CPU 36-47、Workload A 50% READ / 50% UPDATE、
YCSB 2 JVM × 64 threads、Proxy→Datanode 走 UDS）。通用下钻方法论以 `opt-bottleneck-mining`
为正本，这里只写代理服务级的落地口径。

## 1. 分层下钻：先定"谁在等、谁在算"

四层递进：进程 → 线程 → 函数 → 机制。上一层没闭合，不要跳到下一层。

| 层 | 要回答 | 标定案例读数 |
| --- | --- | --- |
| 进程 | 是否饱和、瓶颈在哪个进程 | Proxy `%CPU=350.11`（上限 400%，约 87.5%）；Datanode 12 核 idle 20%–24% |
| 线程 | 哪类线程在算、哪类在等 | worker 每线程 `%CPU` 56.79%–57.99%，`%wait` 27.09%–28.36%；brpc_wkr `%CPU` 23.77%–33.77%，`%wait` 58.72%–68.08% |
| 函数 | 时间烧在哪个函数簇 | `pthread_mutex_unlock` 3.60%、`pthread_mutex_lock` 2.76%、`el0_svc` 2.72%、网络栈函数 1.47%–1.71% |
| 机制 | 为什么会产生这些 stall | 共享控制结构 cacheline ownership 迁移（见 memory-bound 篇） |

self/cum 判据：`perf report --no-children --percent-limit 0.1` 出 self，回答"CPU 烧在哪"；
children%（cum）回答"调用链总经过哪"。素材报告的“Worker 总 CPU 68.07%”是**worker 线程占进程 CPU 的份额**（PROXY_PIPELINE 口径；与 §2 on-CPU 表 60.78% 来自不同聚合/轮次），不是 cum 分解的分母；worker 自身 CPU 的 cum 分支近似穷尽（合计约 100%）：
recv+parse 34.31%、dispatch+send 23.25%（其中 `Channel→IssueRPC→Write→writev` 15.70%）、
reply 16.61%、其他约 25.83%。cum 高而 self 低 = 贯穿全程的框架/等待者，不能当热点。

停止条件：能一句话说清"哪类线程 + 哪个函数簇 + 哪个共享对象"，否则继续下钻。

## 2. 六路观测面

| 观测面 | 回答什么 | 标定案例读数 | 不能回答什么 |
| --- | --- | --- | --- |
| mpstat | 哪些核饱和、usr/sys/idle | Proxy 4 核 `%usr` 40.42–43.10、`%sys` 45.11–47.57、`%idle` 4.65–5.14 | 是哪个线程 |
| pidstat | 线程 CPU、`%wait`、context switch | 进程 `%usr=164.37`、`%system=185.74`、`%CPU=350.11` | 是哪个函数 |
| perf stat | IPC、cache-miss、调度事件、PMU 运行率 | `task-clock 167.7s`（4.0 CPUs utilized）、IPC 1.13、context-switches 925,689（5.5K/sec）、cache-misses 6.73%、branch-misses 1.60% | 调用链归属 |
| on-CPU | 函数/DSO 热点、self 与 children | worker 占 cycle sample 60.78%、brpc_wkr 38.41%、timer 等 0.81%；worker 自身 kernel sample 约 57.8%、brpc_wkr 约 40.4% | 阻塞时间、缓存层级 |
| off-CPU | 主动阻塞原语与栈 | 聚合阻塞约 145.7 s；futex 46.46%、nanosleep 26.77%、epoll wait 22.66%、其他 4.11% | runnable 等 CPU 的时间 |
| sar | loopback/网卡吞吐与 pps | lo `rxpck/s=485,441`、`rxkB/s=195,036`，双向对称 | 线程与函数归属 |

门禁：每条结论至少由 3 个不同观测面的证据支撑，且不能是同一工具的重复读数。

## 3. 采集与计时分离

- 每一轮独立跑一次 YCSB 正式负载，**warmup 单独一轮且不采集**；正式轮内先固定 delay 再采
  固定 duration。标定默认 delay 10 s、duration 20 s，并要求 `delay+duration ≤ 45 s`。
- 每轮写 `command.txt`：workload、round、split、PID、采集器 CPU、delay、duration、topdown 范围。
- 采样轮吞吐只用于核验"负载没有失效"：标定诊断轮 140,465 / 136,964 / 141,575 ops/s，
  与 UDS 正常轮 141,603 ops/s（以及 loopback 基线 125,116 ops/s）处于同一量级。**不得把采样轮吞吐当收益或性能结论。**
- 采集器绑独立 CPU（`MONITOR_CPU`，manifest 记录 `collector_cpu=289`），避免与被测核抢资源；
  stat 轮在采集前后各做一次系统快照（中断、软中断、网络、pressure、每任务 schedstat）。
- on-CPU perf 自带 profiler 开销，只用于"线程占比与候选函数"；最终 Memory Bound 数值必须
  来自最小事件组（见第 5 节）。

反例：用带 topdown 采集的那一轮吞吐去证明优化有效——采集开销与 perf 外推都会污染结论。

## 4. 六轮采集协议与产物

| 轮次 | 目的 | 关键产物 | 门禁 |
| --- | --- | --- | --- |
| `stat` | 六路系统/线程计量 | `perf-stat-{proxy,datanode}.csv`、`mpstat.log`、`pidstat-threads.log`、`iostat.log`、`sar-network.log`、system before/after | CSV 可解析、PMU 运行率达标 |
| `topdown` | 全量 Topdown（方向性） | `proxy/topdown.log`、`proxy/summary.log` | summary 标记齐全、raw 无错误标记 |
| `topdown-user` | 用户态 Topdown | `proxy/topdown-user.log`、`proxy/topdown-user.raw` | 同 topdown：summary 标记齐全、raw 无错误标记 |
| `topdown-kernel` | 内核态 Topdown | `proxy/topdown-kernel.log`、`proxy/topdown-kernel.raw` | 同 topdown：summary 标记齐全、raw 无错误标记 |
| `oncpu` | on-CPU 火焰图与 self | `perf-{role}.data`、`-report.txt`、`oncpu-{role}.folded/.svg` | 折叠栈权重合法、SVG 可解析 |
| `offcpu` | 主动阻塞 | `offcpu-{role}.raw/.folded/.svg`、`-collapse-quality.json`、`.log` | 丢弃行/权重可审计 |

采集入口按平台选择：目标平台 aarch64 用 DevKit `tuner top-down -r user` / `tuner top-down -r kernel`
（标定案例 `topdown.log` 的 `r0011`/`r0008` 即此链路产物；缺 TMA metric group 的 aarch64 上
`perf stat --topdown` 会直接报 “topdown metric groups aren't present”，可用 `perf list metricgroup` 确认）；
x86 且存在 `TopdownL1` 类 metric group 时才可用 `perf stat --topdown --all-user` /
`perf stat --topdown --all-kernel`（或事件修饰符 `:u` / `:k`）。`perf stat -u` 是 `--uid`、
`perf record -k` 是 `--clockid`，均不能用于此。

素材中的 `profile_report.py` 未随仓，本 skill 不交付该脚本；改用等价人工检查：对每个 workload 目录逐项 `test -s` 上表「关键产物」，
`jq . collapse-quality.json` 可解析、`topdown.log` 含 summary、raw 无错误标记；任缺即判本轮采集失败、不得出结论，
无 workload 目录或参数错误则停止并修正输入。manifest 记录 `schema_version=7`、六个仓库提交 SHA、
perf/bpftrace 版本与每个 workload 的轮次吞吐、PMU 质量错误、on/off-CPU 折叠质量。

off-CPU 用 bpftrace 挂 `sched:sched_switch`：对目标进程每个 TID 记录切出时刻、`prev_state` 与
user 64 帧 / kernel 32 帧栈，切回时按 TID 累计时长（最小阻塞 1 μs）。判读必须按 `prev_state` 拆：
`prev_state == R` 是“被抢占但可运行”，归 runnable/调度竞争；睡眠态切出才是主动阻塞。
即使只取睡眠切出，累计时长仍包含“唤醒后排队等 CPU”的时间；只有切换时间戳时只能报告总 off-CPU
时长，不能直接归为阻塞——runnable 竞争另看 pidstat `%wait` / schedstat `wait_sum`。

## 5. 质量门禁与 multiplex 陷阱

> 本节判据为本 skill 私有 perf 侧口径，不是 `topdown-quality-diagnosis` 的契约（后者用 `minimum_ratio`、
> invalid/unknown/limited/pass 状态与退出码 0/2）；交叉核对时以正本产物字段为准并注明来源。

全量 Topdown 一次打开大量事件，`topdown.log` 显示每个事件只运行约 6% 墙钟，其余由 perf
按比例外推。标定轮 1 全量值给出 Memory Bound 76.55%（全部）/69.47%（user）/84.59%
（kernel）、Store Bound 0.059%/0.061%/0.056%，但这只能定方向。

按线程角色缩小事件组重采（cycles、instructions、execution stall、load stall、store stall），
每个事件 PMU 运行率 100%，才得到可用于结论的 worker 72.005%、brpc_wkr 70.941%。

机械门禁：

| 检查项 | 判据 |
| --- | --- |
| PMU 运行率 | 每个事件 `running_percent ≥ 85`，否则该事件读数不可用 |
| topdown 完整性 | summary 含 `Top-down Microarchitecture Analysis Summary` |
| topdown 错误 | raw 不得含 `<not supported>`、`<not counted>`、`permission denied`、`no permission`、`failed to`、`error:` |
| 计数器存在 | raw 含 `r0011`（cycles）与 `r0008`（instructions）且值 > 0 |
| 折叠栈 | 每行 `<stack> <正整数权重>`，无非法控制字节；SVG 可被 XML 解析 |
| off-CPU 折叠 | `collapse-quality.json` 的 complete/dropped 行数与丢弃权重可解释 |
| 栈解析 | bpftrace 日志中 `failed to look up stack id` 计数需记录 |

## 6. 判读坑与反例

- 把 `%wait` 当 iowait：它是 runnable 未获 CPU，指向调度竞争而非磁盘。
- 把 off-CPU 当 CPU 竞争：off-CPU 只覆盖主动阻塞；`Worker::Run` 栈占聚合阻塞 24.74%，
  且与 epoll wait 重叠，**不可与阻塞原语占比相加**。
- 用单轮采样下结论：先看该轮 YCSB 是否正常结束（采集脚本在采样窗口内检查负载进程存活，
  提前结束即报错）。
- 只看进程均值：标定案例 Worker0-3 CPU 分别为 47%/48%/82%/60%，Worker2 先满
  （SO_REUSEPORT 分配不均），按线程均值会掩盖单线程饱和。
- 事件开太多：PMU 复用导致外推，最终线程级归因失真。
