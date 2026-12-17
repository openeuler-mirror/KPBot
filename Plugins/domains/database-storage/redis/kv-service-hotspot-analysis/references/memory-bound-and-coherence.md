# Memory Bound 分层与缓存一致性证据链

本文件是标定案例最完整的数字链：从原始硬件计数器到 cacheline ownership 迁移结论。
数据条件：Workload A、Proxy 4 核（CPU 32-35）、Datanode 12 核（CPU 36-47）、UDS、
XBase commit `5fc162c873f3`、采样 20 s、YCSB 2 JVM × 64 threads。

## 1. 线程角色

Proxy 内两组执行线程，分析前必须先按 `comm` 聚合，不能混成一个"proxy 线程"：

- `worker`：处理 YCSB 连接、解析 Redis 请求、发起异步 brpc 请求、完成后回写客户端。
- `brpc_wkr`：bthread/brpc 网络与调度，处理 Proxy→Datanode 的 UDS I/O、响应解析与 RPC 回调。

on-CPU 重聚合后 cycle sample 分布：worker 60.78%、brpc_wkr 38.41%、timer 等其他 0.81%；worker 的 kernel sample 占自身约 57.8%，brpc_wkr 约 40.4%。

## 2. 指标公式与原始计数

```text
IPC = instructions / cycles
Memory Bound = (load stall + store stall) / cycles
Store Bound = store stall / cycles
load share = load stall / (load stall + store stall)
```

| 线程组 | cycles | instructions | load stall | store stall |
| --- | ---: | ---: | ---: | ---: |
| worker | 118,550,707,242 | 132,534,571,347 | 85,282,547,248 | 80,411,466 |
| brpc_wkr | 73,453,354,487 | 100,660,611,563 | 52,061,827,955 | 46,738,067 |

计算结果（PMU 运行率 100%）：worker IPC 1.117957、Memory Bound 72.005%、Store Bound 0.067829%、load share 99.905801%；brpc_wkr IPC 1.370402、Memory Bound 70.941%、Store Bound 0.063630%、load share 99.910306%。

判读：Store Bound 极低不代表不存在写共享。线程 A 写 cacheline 后，线程 B 在另一核读取需等待 HITM/snoop 返回，这段时间记在 B 的 load stall 上，不记在 A 的 Store Bound 上。

## 3. 全量 Topdown（标定轮 1）：只作方向性观察

> 注：Memory Bound 与 Back-End Bound 来自不同事件组，数值不可按父子关系解读（本表内存侧数值
> 反而大于 Back-End）；两行只作方向性观察，引用时不得相减、下钻或互相校验。

本表是标定轮 1 的全量 Topdown；`proxy-callpath-and-evidence-chain.md` §8 的 76.986%/84.693% 是标定轮 2
的另一轮采集，两组数值不可互相替代，引用时必须带轮次。

| 指标 | 全部 | user-only | kernel-only |
| --- | ---: | ---: | ---: |
| IPC | 1.201 | 1.573 | 0.809 |
| Back-End Bound | 72.75% | 64.82% | 81.07% |
| Memory Bound | 76.55% | 69.47% | 84.59% |
| Store Bound | 0.059% | 0.061% | 0.056% |
| Snoop pending | 6.79% | 7.17% | 6.29% |
| 报告中的 L3 Bound | 34.07% | 27.92% | 42.06% |
| 真正 Mem/DRAM Bound | 0% | 0% | 0% |

可疑点：Memory Bound 极高而 Store Bound 接近零；kernel-only 反而高于 user-only；Memory Bound
（76.55%/69.47%/84.59%）大于父项 Back-End Bound（72.75%/64.82%/81.07%）——两者口径不同，不能
按父子关系解读（需回查原始 topdown 输出才能对齐分母）。根因是事件过多、每事件只跑约 6% 墙钟后外推，因此不作为最终数值，改用最小事件组重采。

## 4. 内存层级公式与第二轮采样

```text
L1 Bound = (all load stall - L1-miss stall) / cycles
L2 Bound = (L1-miss stall - L2-miss stall) / cycles
LLC-hit Bound = (L2-miss stall - L3-miss stall) / cycles
DRAM/off-chip Bound = L3-miss stall / cycles
```

| 线程组 | all load | L1 Bound | L2 Bound | LLC-hit Bound | snoop pending | L3 miss/DRAM |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| worker | 72.25% | 22.03% | 19.37% | 30.85% | 6.55% | 0% |
| brpc_wkr | 71.36% | 24.12% | 21.20% | 26.03% | 8.07% | 0% |

- `snoop pending` 是 L2 stall 的子项，用于说明一致性等待强度，不能与 L1/L2/LLC 再加总。
- 原 Topdown 把 `(L2 miss - L3 miss)` 标为 `L3 Bound`，它表达"到 LLC 命中并返回"的延迟，不是访问 DRAM 的延迟；不能据此说"大量请求访问主存"。
- 真正的 `Mem_Bound`、`Local_Dram`、`Remote_Dram`、`Remote_Cache` 均为零，但单靠某个 PMU 事件为零仍要警惕计数器语义，因此必须用 SPE 交叉。

## 5. SPE memory level

采集（Proxy CPU 32-35，20 s）：

```text
perf record -e arm_spe_0/ts_enable=1,pa_enable=1,load_filter=1,store_filter=0,min_latency=30/
```

共 24,367,999 条记录。**memory level 维度**（各行互斥；占比分母均为 24,367,999）：

| memory level | 样本数 | 占比 |
| --- | ---: | ---: |
| L1D hit | 15,763,513 | 64.69% |
| L2D hit | 5,336,188 | 21.90% |
| LLC hit | 2,803,532 | 11.51% |
| Local DRAM | 89,475 | 0.37% |
| Remote DRAM | 1,591 | 0.0065% |
| 未分类/丢样 | 373,700 | 1.53% |
| **合计** | **24,367,999** | **100%** |

**snoop/一致性维度**（与上表不互斥，不得相加）：Local HITM 2,362,681，占同一总数 24,367,999 的 9.70%；
同一样本可同时属于某个 memory level 与 HITM 状态。

L1/L2/LLC 合计 23,903,233 条、占 98.09%：即使只看 ≥30 cycles 的慢 load，绝大多数仍由 cache 层级服务。SPE 的 weight 是延迟加权：worker 前列为 `bthread::id_create_impl` 11.50%、`tcp_poll` 6.00%、`__check_object_size` 5.15%；brpc_wkr 前列为 `__arch_copy_to_user` 14.92%、`unix_poll` 8.18%、`__skb_datagram_iter` 7.22%。weight 不等于函数 CPU 占比。

## 6. c2c 证据

| 指标 | 值 |
| --- | ---: |
| Shared cachelines | 178,275 |
| Shared-line load hits | 21,628,865 |
| Peer cache/node hits | 2,289,142 |
| LLC misses | 353,135 |
| LLC miss → Local DRAM | 25.3% |
| LLC miss → Remote DRAM | 0.5% |
| LLC miss → Remote/peer cache HIT | 74.2% |

Top 3 cacheline（物理地址只在进程生命周期内有效）：

| 排名 | cacheline | peer snoop/load | 主要访问者 |
| --- | --- | ---: | --- |
| 1 | `0xffff040c66875cc0` | 107,997 | 4 worker + 4 brpc_wkr，`ep_poll_callback` |
| 2 | `0xffffae132580` | 34,456 | 全部 8 线程，`__aarch64_ldadd8_relax` |
| 3 | `0xffffaebef940` | 23,654 | 4 brpc_wkr，`bthread_jump_fcontext`/ObjectPool |

这三条把"共享"从模糊的锁函数推进到具体对象：内核 epoll 状态、全线程共享原子状态、bthread 上下文/对象池。

## 7. off-CPU：排除睡眠误计

Proxy off-CPU folded 聚合阻塞约 145.7 s：

| 阻塞原语 | 占比 | 典型路径 |
| --- | ---: | --- |
| futex | 46.46% | bthread worker idle、TimerThread |
| nanosleep | 26.77% | `Server::cron()`、bvar sampler |
| epoll wait | 22.66% | worker/libevent、brpc EventDispatcher |
| 其他 | 4.11% | 短时调度与零散业务路径 |

带 `Worker::Run` 的栈占 24.74%，主要与 epoll wait 重叠，不可与上表相加。结论：高
Memory Bound 不是"线程长时间睡眠"被误计；短时 mutex 竞争可能存在，但没有业务锁长期
阻塞全部请求。注意 off-CPU 的统计口径：睡眠态切出才计入阻塞；`prev_state == R` 的抢占与“唤醒后
排队等 CPU”属于 runnable 竞争，不能当阻塞（只有时间戳时只能报总 off-CPU 时长）。

## 8. 机制结论示例

闭环链条：

```text
请求跨越 worker → brpc_wkr → bthread/brpc → 内核 socket/epoll
  → 反复访问少数共享控制结构（epoll 状态、bthread ID/调度状态、SocketPool、回调完成状态）
  → cacheline ownership 在核间迁移
  → 其他线程读取被修改的 cacheline，等待 HITM/snoop/peer cache
  → 记为读取者的 load-side memory stall
```

所以 0.06% 的 Store Bound 与 9.70% 的 Local HITM（snoop 维度，分母为 24,367,999）可以同时成立。主机制是共享控制结构的
cacheline 读取等待；8 个执行线程抢 4 个 CPU 是放大器（cache eviction、调度迁移、交接成本），
但缺控制变量实验，贡献未量化。一次 RPC 还额外穿过 UDS socket、SKB、唤醒与 completion
状态——UDS 消除的是 TCP/IP 协议处理，不是共享内核状态。

## 9. 边界与复验

7 类证据边界（按本轮产物逐项填写数量/过滤器/拓扑，缺项写“未知”，不得沿用标定案例数值）：
1. SPE 只覆盖 `min_latency=30` 的慢 load：记录本轮 filter 与丢样率；
2. weight 不等于 CPU 占比：记录权重口径；
3. c2c 无法 page-map 映射的样本数：记录本轮 unmapped 条数与总样本数；
4. SPE 丢样本数：记录 dropped 数量；
5. `L3-miss=0` 是否成立：需 SPE 交叉验证并记录结论；
6. 线程竞争放大器是否量化：记录拓扑与线程/核比；
7. 机制与函数簇的 cycles 贡献是否逐对象量化：记录未量化项。
标定案例中的 11,244,390 条未映射样本、753 个丢样、8 线程抢 4 核仅作示例，不能当作其他现场的产物。

复验要求同口径：相同 workload、绑核、线程数、UDS、数据快照，只改被测变量。先做低成本
控制变量实验——`proxy-brpc-num-threads=1/2/4` 的 A/B（记录吞吐、p99、独立 core counters、
snoop pending、context switch 与 runnable wait）、临时给 8 个 CPU 或把 worker/brpc_wkr
分组绑核做诊断——再决定代码改动。优化后复采确认热点迁移，并排火焰图只在复验阶段要求。
