# 代理调用链、syscall 与 completion 交接归因

本文件把"代理层瓶颈"落到具体线程、系统调用、共享对象与实验判据上。数据条件：4-12 配置
（Proxy 4 核 CPU 32-35、Datanode 12 核 CPU 36-47）、Workload A（50% READ / 50% UPDATE）、
YCSB 2 JVM × 64，部分轮次走 loopback TCP、部分走 UDS，引用时需按来源区分。

## 1. 两条路径与线程分工

发请求在 worker 线程 inline 完成：`OnRead → parse → DispatchProxyCommandAsync →
BrpcClient::RequestAsync → Channel::CallMethod → IssueRPC → Socket::Write → writev`。

收响应跨线程：`brpc_wkr` 收到 Datanode 响应 → 解析 IOBuf → `WorkerCompletionQueue::Post`
（eventfd）→ worker 的 `epoll_wait` 被唤醒 → `OnProxyCommandCompletion → Reply → writev`。
完整链路跨越 14 个函数边界、9 个阶段；每响应必经一次 eventfd 与队列交接。

| 线程 | 职责 | 每线程 CPU | `%wait` |
| --- | --- | --- | --- |
| worker ×4 | YCSB 侧 TCP 收发、RESP 解析、dispatch、回写响应 | 56.79%–57.99% | 27.09%–28.36% |
| brpc_wkr ×4 | Proxy↔Datanode brpc 协议 I/O、响应解析、回调 | 23.77%–33.77% | 58.72%–68.08% |

`%wait` 是 runnable 但未被调度的时间（schedstat `wait_sum`），不是 IO 等待。4 个 worker
合计约 230% + 4 个 brpc_wkr 约 120% ≈ 350%，8 个活跃线程抢 4 核，brpc_wkr 被排挤。

## 2. 进程与核级分布

mpstat 单核（标定轮，loopback TCP 版本）：Proxy 32-35 `%usr` 40.42–43.10、`%sys`
45.11–47.57、`%idle` 4.65–5.14（已接近打满，且 sys > usr）；Datanode 36-47 `%usr`
54.09–63.33、`%sys` 13.13–17.89、`%idle` 20.19–23.95（不饱和）。pidstat 进程均值：
`%usr=164.37`、`%system=185.74`、`%CPU=350.11`，即 4 核上限 400% 的约 87.5%，sys 占 53%。

不均衡注意：另一轮分解给出 Worker0-3 为 47%/48%/82%/60%，Worker2 先满（SO_REUSEPORT
分配不均）。按线程均值分析时必须说明这一点，否则会把"单线程先饱和"误判成"整体线程都忙"。

## 3. syscall 构成

| 系统调用 | 采样占比 | 来源 |
| --- | ---: | --- |
| `writev` | 53% | worker 内联发起（请求写 Datanode、响应回写 YCSB）；brpc_wkr 的异步补写份额未拆分，53% 只能作进程级汇总 |
> `writev` 的归属要按 TID 与调用栈拆分 worker 直接发送与可能的异步补写；未拆分前禁止把 53% 整体归给单一角色。

| `epoll_ctl` | 19% | `bufferevent_disable/enable` 触发的 `epoll_ctl_mod` |
| `readv` | 17% | worker 读 YCSB 请求 + brpc_wkr 读 Datanode 响应 |
| `epoll_pwait` | 7% | worker 与 brpc_wkr 各自的 `epoll_wait` |
| `futex` | 2% | 线程同步 |
| `read`/`ioctl` | 各 1% | 杂项 |

每请求一次读 + 一次写决定 `readv/writev` 是本质开销，无法靠调参消除；`epoll_ctl` 是每请求
暂停/恢复读取的副作用（125K ops/s × 2 = 250K epoll_ctl/sec）。标定轮里 `epoll_ctl`
相关函数 `__ep_remove` 0.56%、`ep_insert` 0.49%、`epoll_ctl` 0.57% 均可见，属于可消除项。

反例：loopback 上的 `busy_read/busy_poll` 调参无效——lo 没有物理网卡中断，设置后
124,819 ops/s vs 基线 125,116 ops/s，差异在噪音内。

## 4. on-CPU 热点与 Worker CPU 分解

| 排名 | 开销 | 函数 | 层级 |
| ---: | ---: | --- | --- |
| 1 | 3.60% | `pthread_mutex_unlock` | 用户态 libc |
| 2 | 2.76% | `pthread_mutex_lock` | 用户态 libc |
| 3 | 2.72% | `el0_svc` | 内核系统调用入口 |
| 4 | 1.71% | `enqueue_to_backlog` | 内核网络栈 |
| 5 | 1.66% | `kfree_skbmem` | 内核 SKB 释放 |
| 6 | 1.47% | `ip_finish_output2` | 内核 IP 输出 |

其余可见项：`__memcpy_kunpeng950` 0.66%、`epoll_ctl` 0.57%、`je_sdallocx_noflags` 0.55%。
素材的“Worker 总 CPU 68.07%”指 worker 线程占进程 CPU 的份额（PROXY_PIPELINE 口径，与 §4 on-CPU 表
60.78% 来自不同聚合/轮次）；worker 自身 CPU 按 children% 的分解近似穷尽（合计约 100%）：
①recv+②parse 34.31%、③dispatch+④send 23.25%（其中 Channel→IssueRPC→Write→writev 15.70%）、
⑥reply 16.61%、其他约 25.83%。

判读：mutex 热点来自 libevent buffer、`Connection::OnRead`、brpc Socket 写入等多个调用点，
**不能当成一把锁**去优化；必须先按调用点拆分。

## 5. 网络面

sar（loopback）：`rxpck/s=485,441`、`txpck/s=485,441`、`rxkB/s=195,036`、`txkB/s=195,036`，
双向各约 195 MB/s。结合 125K ops/s，平均每 op 约 4 个包（请求/转发/响应/回写各一），
loopback 远未达带宽上限，网络带宽不是该案例的瓶颈。

## 6. completion 交接证据链

```text
brpc_wkr → WorkerCompletionQueue::Post → eventfd → ep_poll_callback
  → worker epoll_wait → WorkerCompletionQueue::Drain
```

c2c 归因（peer 样本）：最热 `eventpoll+0x60` cacheline 占 4.654%，其中 99.32% 落在
`ep_poll_callback` 的原子操作；5 条 eventpoll 热 cacheline 合计 7.611%；4 条 eventfd
cacheline 占 1.297%；4 个 `WorkerCompletionQueue` 热 cacheline 占 2.645%；交接链合计
至少 11.553%。生产者是 4 个 brpc_wkr，消费者是对应 4 个 worker。

判读：这是边界最清晰、可完整对应"线程—函数—共享对象"的可归因集群，但它只解释整体
Memory Bound 的一部分，整体规模仍排在内核 socket/epoll 路径之后。

## 7. 实验判据（2026-07-30 批注）

后续 C2C A/B 修正了归因：原 4 条 `WorkerCompletionQueue` 热 cacheline 主要由每响应一次的
`weak_ptr::lock()` 与 `shared_ptr/weak_ptr` 引用计数原子操作构成，`mutex + deque` 不是主要成本。

| 实验 | 吞吐 | 目标 cacheline 指标 | 结论 |
| --- | --- | --- | --- |
| queue 换 MPSC ring | 基本持平 | queue peer/百万请求 +41.1%，eventfd +0.2%，全部 peer +2.2% | 否决 |
| 直接捕获 `shared_ptr<WorkerCompletionQueue>` | +1.57% | queue peer/百万请求 +19.8% | 否决 |
| 队列单一所有权 + 每连接一个 completion handle | +0.09%（持平） | 4 条队列控制块热点（56,730 peer 样本）消失，引用计数类 peer/百万请求 −45.8%，eventfd +1.9%、epoll +0.6% | 采纳 |
| 通知合并（批次结束后统一重通知） | A-B-B-A 均值 143,088→144,509（+0.99%） | eventfd peer/百万请求 +4.15% | 历史决策按吞吐采纳、不视为 cache 改善；按本 skill 的 cache 判据仅记录为待验证（目标指标变差，不满足 cacheline 改善条件） |

判据模板：**吞吐持平时目标 cacheline 指标必须改善**才算成功；单项吞吐提升不足以采纳。若采纳依据
是吞吐提升而非 cache 改善（如 A-B-B-A 显著性），必须显式标注依据类型，不得与本 cache 判据混用。
cacheline padding 只能处理伪共享，当前是生产/消费者访问同一队列状态的真共享，对齐解决不了。

## 8. 分型判据（本服务落地）

- 算力受限：核打满 + IPC 偏低 + 内核/用户态各自 Memory Bound 与 L3 Bound 差异，且热点分散、
  无单一集中对象。标定轮 2（与 memory-bound 文档轮 1 为两次采集）kernel IPC 0.813 vs user 1.572，kernel Memory Bound 84.693%、
  L3 Bound 42.501% vs user 70.126%、28.510%。
- 带宽受限：必须在 SPE 中看到 Local/Remote DRAM 明显占比，并补"实测 DRAM 带宽 vs 平台可持续
  带宽"对照；本案例标定轮 2 全量 Memory Bound 76.986% 但本地 DRAM 仅 0.37%、真正 DRAM Bound 0%，因此
  不是带宽受限。
- 分配受限：看 `operator new`、jemalloc、IOBuf 清理是否进入最强热点。标定案例 SPE 中
  `operator new` 2.000%、`je_sdallocx_noflags` 0.55%，未进最强 HITM 批次，属次要因素。
- IO 等待：off-CPU epoll wait 22.66% + 内核 socket 函数 + syscall 构成共同指向 socket/epoll
  路径；这是"内核共享状态访问"，不是磁盘 IO。

四类可以叠加，但必须排出主次，不能并列罗列。

## 9. 历史标定与失败案例

同一 4-12 配置、Workload A 下的累计结果（仅作方向标定，不是目标环境承诺）：

| 里程碑 | ops/s | 累计 |
| --- | ---: | ---: |
| 原始 | 125,116 | — |
| 消除 `bufferevent_disable/enable` 的 epoll_ctl | 126,457 | +1.1% |
| UDS 替代 loopback TCP | 141,603（相对 129,202 验证基线 +9.6%） | +13.2% |
| brpc 侧 C1/C2/C3 小改动合计 | 142,090 | +13.6% |

失败或无效的方向同样要记录：`busy_read/busy_poll` 无效（124,819 vs 125,116）；
brpc Channel 选项调研后无可调项；Redis pipelining 受同步客户端限制（同连接仅 1 个 in-flight）；
通知合并在吞吐上有效但 eventfd peer 指标变差，不能宣称 cache 改善。

## 10. 判读反例

- 把 `pthread_mutex_lock` 热当"一把大锁"：它来自多个调用点，先拆锁对象再谈优化。
- 把 UDS 当"消除内核瓶颈"：UDS 去掉了 TCP/IP 协议处理，socket/epoll/SKB/唤醒仍在。
- 用每请求绝对 peer 样本数比较不同吞吐的两轮：先按请求归一化，再看占比。
- 把 SO_REUSEPORT 分配不均当成机制结论：它解释单 worker 先饱和，不解释 71% Memory Bound。
