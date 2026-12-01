---
name: kv-service-hotspot-analysis
description: >
  KV 代理服务（kvrocks-proxy + kvrocks-datanode）的分层瓶颈归因与缓存一致性证据链：
  进程→线程→函数→机制逐层下钻，用 self/cum 判断谁在等谁在算，六路观测
  （mpstat/pidstat/perf stat/on-CPU/off-CPU/sar）交叉验证，按 IPC/Memory Bound/
  Store Bound/load share 与 L1/L2/LLC/DRAM 分层公式拆分 load stall，用 SPE memory
  level 与 c2c 共享 cacheline 证据确认 cacheline ownership 迁移，最后给出
  算力/带宽/分配/IO 分型与可复验的证据边界。用于代理层 CPU 打满但根因不明、
  Memory Bound 偏高、怀疑真共享/伪共享，以及优化后判断热点是否迁移。
  触发词：代理热点、proxy 瓶颈、Memory Bound、HITM、c2c、SPE memory level、
  worker/brpc_wkr、%wait、cacheline ownership、topdown multiplex、热点迁移。
  不适用：通用瓶颈挖掘方法论（→ opt-bottleneck-mining）、SPE 采集与解析
  （→ arm-spe-analysis）、c2c 采集与解析（→ go-cacheline-optimization）、采集质量门禁专项
  （→ topdown-quality-diagnosis）、
  优化实施与收益验收（→ 同域优化与验证阶段）。
license: MulanPSL-2.0
compatibility: >
  XBase 4-12 配置：Proxy 4 核（CPU 32-35，4 worker + 4 brpc_wkr）、Datanode 12 核
  （CPU 36-47，8 core thread + 4 brpc_wkr）、Workload A（50% READ / 50% UPDATE）、
  YCSB 2 JVM × 64 threads；aarch64 Linux，perf/bpftrace/mpstat/pidstat/sar、
  Arm SPE 与 perf c2c 可用。
metadata:
  skill_type: analysis
  category: analysis
  domain: kv_service
  version: "1.0.0"
---
# KV 代理服务热点归因

> 定位：把"代理 CPU 打满"拆到线程角色、函数簇与共享对象，判断瓶颈是算力、带宽、分配还是 IO 一致性延迟，并写成优化可执行、复验可对照的形式。文中数值全部来自 4-12 配置标定案例，是方法示例与量级参考，不是目标环境的预期值。

## 何时使用

- Proxy 核已打满（标定案例 4 核 idle 4.65%–5.14%）而 Datanode 仍有余量，需要回答"谁在等、谁在算"。
- 全量 Topdown 给出高 Memory Bound（标定轮 1 为 76.55%，与轮 2 的 76.986% 是两次采集，不可混用），需要排除 multiplex 假象、DRAM 带宽与睡眠误计。
- worker/brpc_wkr 分布异常，例如 brpc_wkr `%wait` 达 58.72%–68.08%（就绪但拿不到 CPU）。
- 怀疑共享控制结构（epoll 状态、SocketPool、bthread ID、completion queue）发生 cacheline ownership 迁移。
- 优化合入后要做同口径复验，确认热点迁到了哪里；触发词见 frontmatter。

## 不适用

- 还没有任何采集产物：先做基线采集与六轮 profile；本 skill 只消费已落盘采集，缺数据只能标"待采集"。
- 通用方法论（组件→进程→函数下钻、self/cum 通用判据、四类瓶颈通用表、物理量换算）：`opt-bottleneck-mining` 是正本；本 skill 只做服务级落地（代理线程模型 + 缓存一致性）与标定案例。
- SPE 的环境检查、采集、解析：`arm-spe-analysis` 是正本；本 skill 只消费其 `spe-load.data` 做归因。
- c2c 的采集与解析：`app-tuner` 的 `go-cacheline-optimization` 是正本（其
  `references/cacheline-contention-playbook.md` §2 给出 `perf c2c record/report`、权限要求与
  Arm64 依赖 SPE / `blocked_evidence` / `degraded` 降级口径）；本 skill 只消费 c2c 报告做
  cacheline 归因，不重复其采集步骤。
- Topdown/PMU 采集质量门禁的专项诊断：`topdown-quality-diagnosis` 使用 `minimum_ratio` 策略值与 invalid/unknown/limited/pass 状态、脚本退出码 0/2；本 skill §4 的 perf 侧门禁是**私有口径**（固定 85% 阈值、缺产物即判失败），两者不共享判据；需要交叉核对时以正本产物字段为准并注明来源。
- 代码改动、配置调参、A/B 收益验收与回滚：属于同域优化/验证阶段；本 skill 只输出机制结论与候选方向。
- 反例：单条请求延迟高或错误率上升，但 CPU 未打满且无采集数据 → 先走排障；只有 x86 或无 SPE/c2c 的机器却要下 HITM/DRAM 级结论 → 只能降级为"待验证假设"。

## 输入

开始前填满下表；缺项在报告中标"缺失/降级"。

| 输入项 | 要求 |
| --- | --- |
| 采集套件目录 | 六轮 `stat/topdown/topdown-user/topdown-kernel/oncpu/offcpu` + `warmup`，每轮含 `command.txt` 与 `ycsb-run/summary.json` |
| 进程/线程映射 | `proxy_pid`、`datanode_pid`；worker 与 brpc_wkr 的 TID 集合（按 `comm` 聚合） |
| 负载身份 | workload、READ/UPDATE 比例、JVM×threads、操作数、数据快照、XBase/brpc 提交 SHA、Proxy/Datanode 绑核范围、采集器所在 CPU、采集窗口 delay/duration |
| 深层证据 | topdown summary 与 raw、perf stat CSV、on-CPU data、off-CPU folded、SPE load 数据、c2c 报告（`perf c2c report --stdio` 输出，产物名以采集侧为准） |

c2c 报告由 `go-cacheline-optimization`（cacheline-contention-playbook §2）的采集流程生成；缺 c2c 产物时
只能按 §7 降级为“待验证假设”，不得用 SPE 单面证据宣称 cacheline 闭环。

## 流程

### 1. 固化身份与口径

先写清 workload、绑核、PID、构建 SHA、采样窗口与采集器绑核，再解读数字。采集器必须绑在独立 CPU（标定案例 `MONITOR_CPU`，manifest 记录 collector_cpu=289），避免与被测核抢资源。

门禁：每轮 `command.txt` 记录 workload/round/split/PID/绑核/窗口；采样窗口满足 `delay + duration ≤ 最小采集时长`（标定默认 10 s + 20 s ≤ 45 s）。

### 2. 分层下钻：进程 → 线程 → 函数

- 进程：mpstat/pidstat 判饱和。标定案例 Proxy 进程 `%CPU=350.11`（4 核上限 400%，约 87.5%），4 核 idle 4.65%–5.14%；Datanode 12 核 idle 20%–24%，不饱和。
- 线程：按 `comm` 拆 worker 与 brpc_wkr，看 `%usr/%system/%wait`。pidstat 的 `%wait` 是 runnable 但未被调度的时间（`/proc/<pid>/schedstat` 的 `wait_sum`），不是 IO wait。
- 函数：on-CPU 用 self（`perf report --no-children`，`--percent-limit 0.1`），链路成本用 children%；SPE 的 weight 是延迟加权，不等于函数 CPU 占比。

门禁：结论必须落到"哪类线程 + 哪个函数簇 + 哪个共享对象"；self 与 cum 分开陈述，不得用同一数字同时充当两者。

### 3. 六路观测面交叉

六路各回答不同问题，不能用同一偏置的工具自我背书：

| 观测面 | 回答什么 | 不能回答什么 |
| --- | --- | --- |
| mpstat | 哪些核饱和、usr/sys/idle 比例 | 是哪个线程 |
| pidstat | 线程 CPU、`%wait`、context switch | 是哪个函数 |
| perf stat | IPC、cache-miss、context-switch、PMU 运行率 | 调用链归属 |
| on-CPU（perf record） | 函数/DSO 热点、self 与 children | 阻塞时间与缓存层级 |
| off-CPU（bpftrace） | 主动阻塞原语与栈 | runnable 等 CPU 的时间 |
| sar | loopback/网卡吞吐与 pps | 线程与函数归属 |

门禁：每条结论至少 3 个不同观测面证据；采样轮（stat/topdown/oncpu/offcpu）吞吐只用于核验负载有效性（标定诊断轮 140,465/136,964/141,575 ops/s 与正常同量级），不得当性能结论或收益。

### 4. Topdown 质量判定与按线程角色重采

全量 Topdown 一次开大量事件，`topdown.log` 显示每个事件只运行约 6% 墙钟、其余由 perf 按比例外推，只能定方向。最终数值按线程角色缩小事件组重采：`cycles/instructions/execution stall/memory stall from load/memory stall from store`，每个事件 PMU 运行率 100%。

质量门禁（人工逐项机械核对，等价检查见 `references/layered-attribution-and-collection.md` §4）：每个事件 `running_percent ≥ 85`；summary 含 `Top-down Microarchitecture Analysis Summary`；raw 无 `<not supported>/<not counted>/permission denied/failed to/error:`；含 `r0011`（cycles）与 `r0008`（instructions）且值 > 0；缺失必备产物即判本轮采集失败，不得据此出结论（本 skill 不交付 `profile_report.py`）。

门禁：最终 Memory Bound 必须来自运行率 100% 的最小事件组；全量值只能标"方向性观察"。

### 5. 内存分层与 stall 定性

按硬件计数器算指标：

```text
IPC = instructions / cycles
Memory Bound = (load stall + store stall) / cycles
Store Bound = store stall / cycles
load share = load stall / (load stall + store stall)
L1 Bound = (all load stall - L1-miss stall) / cycles
L2 Bound = (L1-miss stall - L2-miss stall) / cycles
LLC-hit Bound = (L2-miss stall - L3-miss stall) / cycles
DRAM/off-chip Bound = L3-miss stall / cycles
```

`snoop pending` 是 L2 stall 子项，不可与 L1/L2/LLC Bound 相加；原 Topdown 的"L3 Bound"是到 LLC 后命中的延迟，不是访问 DRAM 的延迟。高 Memory Bound ≠ 带宽受限：判带宽受限必须补 SPE 的 Local/Remote DRAM 占比与"实测 DRAM 带宽 vs 平台可持续带宽"对照，缺对照只能写"待验证"。off-CPU 用于排除"睡眠被误计成 on-CPU stall"：标定案例聚合阻塞约 145.7 s，futex 46.46%、nanosleep 26.77%、epoll wait 22.66%、其他 4.11%，均属正常阻塞或空闲。

门禁：Memory Bound 必须同时给出 load/store 拆分与内存层级拆分；Store Bound 很低（标定案例 0.067829%/0.063630%）但 HITM 高时，按"读侧等待一致性数据"写，不能写成写入瓶颈。

### 6. 机制闭环：SPE + c2c

用 `perf record -e arm_spe_0/ts_enable=1,pa_enable=1,load_filter=1,store_filter=0,min_latency=30/` 看慢 load 的 memory level 与 HITM；c2c 侧用 `perf c2c record -p <pid> -- sleep 5` + `perf c2c report --stdio`（命令、权限与 Arm64 依赖 SPE 的 `blocked_evidence`/`degraded` 降级口径见 `go-cacheline-optimization` 的 cacheline-contention-playbook §2），用报告里的 top cacheline 及其访问线程做归因；缺 c2c 报告则按 §7 降级为“待验证假设”。必须把证据串成"共享对象 → 哪些线程访问 → ownership 迁移 → 记在谁的 stall 上"。

门禁：机制结论至少含一条 cacheline 级证据（地址或符号）；SPE weight 只当"延迟加权"引用；
`min_latency=30` 的结论只覆盖慢 load，不能外推全部 load。

### 7. 分型、边界与复验

结论按算力/带宽/分配/IO 四类分型，把"已闭环机制"与"合理放大器（未量化）"分开写。标定案例的形式：共享控制结构 cacheline ownership 迁移（Local HITM 占高延迟 load 9.70%、本地 DRAM 仅 0.37%）是主机制；8 个执行线程抢 4 个 CPU 是放大器，缺控制变量实验，未量化。优化后必须同口径重采确认热点迁移（并排火焰图仅复验时要求）。

门禁：未闭环结论只进"边界/待验证"；报告不得出现"预期提升 X%"式收益承诺；复验报告必须给出与基线的同口径对照项。

### 交付前门禁 checklist

- [ ] 分层结论落到线程角色 + 函数簇 + 共享对象，self/cum 已分开
- [ ] 采样轮吞吐只用于判负载有效性，正式吞吐另有来源
- [ ] 关键 PMU 事件 `running_percent ≥ 85`，最终数字来自最小事件组
- [ ] Memory Bound 有 load/store 拆分与 L1/L2/LLC/DRAM 拆分
- [ ] 带宽类结论有实测带宽对照，否则标"待验证"
- [ ] 机制结论有 SPE memory level + c2c cacheline 证据链
- [ ] 7 条证据边界已写入产物
- [ ] 结论分三档：已闭环机制 / 合理放大器（未量化） / 待验证假设

## 判据速查（标定案例，条件见各来源）

| 判据 | 标定值 | 条件 |
| --- | --- | --- |
| 进程饱和 | `%CPU=350.11` / 400%，核 idle 4.65%–5.14% | Proxy 4 核，Workload A |
| 线程饥饿 | brpc_wkr `%wait` 58.72%–68.08% | 4 worker + 4 brpc_wkr 抢 4 核 |
| IPC | worker 1.118、brpc_wkr 1.370；内核 0.813 vs 用户 1.572 | 最小事件组；内核/用户拆分属标定轮 2 全量 Topdown |
| Memory Bound | worker 72.01%、brpc_wkr 70.94%；Store Bound 0.068%/0.064% | 运行率 100% 的最小事件组 |
| 内存层级 | worker L1 22.03%、L2 19.37%、LLC-hit 30.85%、DRAM 0% | 第二轮分层采样 |
| 一致性 | Local HITM 9.70%、LLC miss→peer 74.2%；交接链 ≥11.553% peer 样本 | SPE 24,367,999 条记录 / c2c |

## 输出契约

报告固定六段：

1. **身份与口径**：硬件/绑核、构建 SHA、workload、线程模型、采样窗口、工具版本。
2. **分层结论**：进程→线程→函数的 self/cum 证据，每项标注观测面。
3. **指标与分层**：IPC、Memory Bound、Store Bound、load share、L1/L2/LLC/DRAM 表。
4. **机制与分型**：SPE/c2c 证据链；算力/带宽/分配/IO 分型与理由。
5. **边界/待验证**：7 条证据边界、放大器与未量化项、缺失数据清单。
6. **复验入口**：同口径复采要求、对照项、热点迁移判据。

每个数字必须带条件（机器/配置/构建/轮次/窗口）并能回指产物路径；没有出处的数字不写。

## 证据边界与限制

以下 7 条来自标定案例，做同类分析时必须一并写入产物：

1. SPE 用 `min_latency=30`，只代表慢 load 的分布，不代表全部 load 指令。
2. SPE 的 weight 是延迟加权值，不等于函数 CPU 占比。
3. c2c 有 11,244,390 条样本无法完成 page-map 映射，不是每条 heap cacheline 都能还原到对象。
4. SPE 丢失 753 个样本，相对 2,400 多万条比例很小，不影响整体判断。
5. `L3-miss=0` 不能单独作为"DRAM 不重要"的唯一证据，必须用 SPE memory level 交叉验证。
6. 8 线程抢 4 核是合理放大器，但缺控制变量实验，因果与收益未量化。
7. 只定位到机制与主要函数簇，未精确量化每种对象对总 cycles 的独立贡献。

补充采样边界：on-CPU perf 自带 profiler 开销，只用于线程占比与候选函数；off-CPU 记录主动阻塞，不等同于 runnable 等 CPU；c2c 物理地址只在进程生命周期内有效；UDS 消除了 TCP/IP 协议处理，但 socket/epoll/SKB 与唤醒路径仍在。

## 参考

- [`references/layered-attribution-and-collection.md`](references/layered-attribution-and-collection.md)：分层下钻、六路观测、六轮采集协议、质量门禁、multiplex 陷阱。
- [`references/memory-bound-and-coherence.md`](references/memory-bound-and-coherence.md)：指标公式、分层采样数字链、SPE/c2c 证据、off-CPU 排除法、边界与复验。
- [`references/proxy-callpath-and-evidence-chain.md`](references/proxy-callpath-and-evidence-chain.md)：代理调用链、syscall 构成、completion 交接归因、分型判据与历史标定。
- 相邻 skill：通用方法论 `opt-bottleneck-mining`；SPE 采集 `arm-spe-analysis`；c2c 采集与降级口径
  `go-cacheline-optimization`（cacheline-contention-playbook §2）；采集质量专项 `topdown-quality-diagnosis`。
