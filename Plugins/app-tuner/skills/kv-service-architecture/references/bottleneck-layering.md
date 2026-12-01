# 瓶颈分层判据

本文件回答“怎么一步步判定瓶颈在 proxy 还是 datanode、在 proxy 内部属于哪条线程路径、
再往下是内核还是用户态”。所有阈值都来自标定环境的实测基线，换环境必须重测后再套用；
数字条件见正文表格；标定素材未随仓分发，不补未记录幅度。

## 1. 分层顺序（自顶向下排除）

```
L0 外部干扰         → YCSB 不占 XBase CPU、CPU 32-47 无 >10% 外部占用、采集器固定
L1 角色归属         → proxy 是否先饱和？datanode 是否还有余量？
L2 proxy 内部       → event worker 还是 brpc_wkr？谁在吃 CPU？
L3 内核/用户态      → sys% 由哪些 syscall 构成？哪些可消除？
L4 总口径与细粒度   → Topdown / SPE / C2C 与具体的共享 cacheline 集群
```

顺序不能跳：先证明 proxy 饱和，再谈 proxy 内部；先确认 datanode 有余量，再排除引擎侧。

## 2. L0 外部干扰（不满足则数据作废）

- YCSB 必须运行在非 XBase 的 CPU 上（标定用 CPU 96-191）。YCSB 抢核会造成“proxy 饱和”
  的假象。
- XBase 固定 CPU 集合（标定 32-47）上出现 CPU 利用率超过 10% 的其他程序时暂停测试。
- perf 等采样器固定在空闲 NUMA 节点（标定 node 3 的 CPU 289）；RPS 若启用只能绑到事先
  确认空闲的核心。
- 正式测试前确认两进程的 CPU affinity 与 NUMA 落点，避免“看起来绑了、实际跑偏”。

## 3. L1 角色归属判据

### 3.1 proxy 饱和

| 指标 | 标定值 | 判据 |
| --- | --- | --- |
| proxy 4 核逐核 idle（mpstat，饱和主判据） | 4.65–5.14%（即利用率约 94.9–95.4%） | ≤ 约 5% 视为接近打满；利用率约 95%，已接近上限 |
| proxy 逐核 `%sys` vs `%usr` | 45.11–47.57% vs 40.42–43.10% | `%sys` ≥ `%usr` 为异常信号 |
| proxy 进程 `%CPU`（4 核上限 400；进程口径，不含核上 softirq/其他） | 350.11 | ≈350，即进程自身消耗占 4 核上限的 87.5%；只作进程自耗参考，不与 mpstat idle 换算 |
| 进程 sys 占 CPU 比例 | 185.74 / 350.11 = 53% | 超过 usr 份额 |

`sys > usr` 在典型 DB workload 中不常见，出现即提示压力在系统调用与内核网络栈，而不是
纯 CPU 计算。

### 3.2 datanode 余量

| 指标 | 标定值 | 判据 |
| --- | --- | --- |
| datanode 12 核逐核 idle | 20.19–23.95% | ≥ 20% 视为有余量 |
| datanode 逐核 `%usr` / `%sys` | 54.09–63.33% / 13.13–17.89% | usr 主导，内核份额低 |
| 4-12 配比下的利用率 | 77–80%（优化前），81–89%（优化后） | 优化前 proxy 同轮 97–98% 已饱和，datanode 未打满 |

datanode 未饱和时，任何“先调引擎/compaction”的动作都缺乏依据。

## 4. L2 proxy 内部线程归属

- 4 核上同时存在 8 个活跃线程：4 个 event worker + 4 个 brpc_wkr。
- worker：`%usr` 21.58–22.14、`%sys` 35.21–35.87、`%wait` 27.09–28.36、`%CPU` 56.79–57.99。
- brpc_wkr：`%usr` 15.02–21.29、`%sys` 8.75–12.48、`%wait` 58.72–68.08、`%CPU` 23.77–33.77。
- 容量分配：worker 合计约 230%，brpc_wkr 合计约 120%，合计约 350%（4 核 = 400%）。

判读规则：

1. worker 的 `%sys` 约为 `%usr` 的 1.6 倍 → 压力在 YCSB 侧 TCP 收发与事件注册。
2. brpc_wkr 的 `%wait` 极高但 `%CPU` 低 → **被 worker 挤占**，不是 brpc 自身瓶颈。
3. `%wait` 是“runnable 但未被调度”，对应 `/proc/<pid>/schedstat` 的 `wait_sum`，不是 iowait。
4. 只有 brpc_wkr 的 `%CPU` 接近 worker 时，才需要单独分析 brpc 侧。

## 5. L3 sys 内部：哪些 syscall 可消除

标定 syscall 采样构成（占比）：

| syscall | 占比 | 来源 | 可消除性 |
| --- | ---: | --- | --- |
| `writev` | 53% | worker 写 YCSB 响应 + brpc 写 proxy→dn | 透传必然成本，只能减次数 |
| `epoll_ctl` | 19% | `bufferevent_disable/enable` 触发的 `epoll_ctl_mod` | 用户态可消除 |
| `readv` | 17% | worker 读 YCSB + brpc 读 dn→proxy | 透传必然成本 |
| `epoll_pwait` | 7% | worker 与 brpc_wkr 各自的 epoll_wait | 只能合并唤醒 |
| `futex` | 2% | 线程同步 | 需定位具体锁 |
| `read` / `ioctl` | 各 1% | 杂项 | 低优先级 |

由 125K ops/s 推算约 250K 次 `epoll_ctl`/s（每请求 disable + enable 各一次）——这是
用户态可去掉的项，具体实施归 `kv-service-performance-optimization`。

## 6. L4 总口径与细粒度证据

以下为两个不同轮次的证据，不可混用。**分母说明**：Back-End Bound 与 Memory Bound 均按素材原报告转写，但 Topdown 层级中 Memory Bound 本应是 Back-End Bound 的子类；素材报告出现 76.986% > 72.641%，说明两者不是同一分母（可能来自不同 Topdown 层级或不同事件组聚合，原报告未注明分母）。因此本表只做逐项转写：**Memory Bound 不得与 Back-End Bound 相减、合并或互相校验**；需要严格关系时回查原始 topdown 输出并注明分母。

| 口径 | 07-29 报告 | 07-30 记录 |
| --- | --- | --- |
| 全态 IPC | — | 1.263 |
| Back-End Bound（Topdown L1 汇总） | 72.641% | 71.228% |
| Memory Bound（独立归因口径，不可与上一行并列） | 76.986% | 72.497% |
| 内核态 Memory Bound（独立归因口径） | 84.693% | 78.749% |
| 用户态 Memory Bound（独立归因口径） | 70.126% | 65.824% |
| 内核态 IPC vs 用户态 IPC | 0.813 vs 1.572 | — |
| 内核态 L3 Bound vs 用户态 | 42.501% vs 28.510% | — |

补充证据（07-29）：Memory Bound 约 99.92% 来自 load-side；SPE 的 L1D refill 样本中内核占
48.703%；C2C peer 样本中内核地址占 67.438%。热点函数为 `tcp_poll`、`__arch_copy_to_user`、
`__fget_files`、`vfs_writev`、`do_epoll_ctl`、`unix_stream_read_generic`。

07-30 补充：SPE 中 worker 与 brpc worker 分别占 LLC-miss 样本 62.36% 与 31.63%，热点在
前端 TCP/epoll 与 `copy_to_user`；C2C 的 343,311 个 LLC-miss 样本中 87.8% 为远端 cache hit，
未发现占主导的单一共享 cacheline。

响应交接链（07-29，占 peer 样本）：最热 `eventpoll+0x60` cacheline 4.654%（其中 99.32%
是 `ep_poll_callback` 原子操作）；5 条 eventpoll 热 cacheline 合计 7.611%；4 条 eventfd
1.297%；4 个 completion queue 2.645%；整条链至少 11.553%。该链是每个后端响应的必经路径，
该链上被采纳的是两项：**队列单一所有权 + 每连接 completion handle**（吞吐 +0.09% 持平、4 条热点
消失、引用计数类 peer/百万请求 −45.8%）与**通知合并**（A-B-B-A 143,088→144,509 ops/s，+0.99%；
但 eventfd peer/百万请求 +4.15%，不视为 cache 改善）；MPSC 队列与直接捕获 `shared_ptr` 两项被
否决。详见 `tradeoffs-and-pitfalls.md` §2.6。

用户态（07-29）没有单一主导热点：Memory Bound 70.126%；SPE 热点为 `operator new` 2.000%、
libc `pthread_mutex_lock` 1.954%、`__memcpy_kunpeng950` 1.852%、`bthread::id_create_impl`
1.286%、`Server::LookupAndCreateCommand` 1.259%、`Redis::Connection::ExecuteCommands`
0.918%；on-CPU 中 libc mutex lock/unlock 合计约 5.67%；Top1 仅 2.638%、Top20 29.030%。
因此用户态优化应走“复用对象、减少分配与复制、减少引用计数”，而不是找单点。

## 7. 误判清单

| 现象 | 误判 | 正确判读 |
| --- | --- | --- |
| 4 核 idle 约 5% | “还没满，不是瓶颈” | mpstat 逐核利用率约 95%，已接近上限，结合 sys>usr 判饱和；进程 `%CPU` 350.11/400=87.5% 是进程口径（不含核上 softirq），不能与 idle 直接换算 |
| brpc_wkr `%wait` 60% | “brpc 线程不足” | 被 worker 挤占；加线程不解决 |
| 单 worker 82% 其余 47–60% | “worker 数不够” | SO_REUSEPORT 连接分配倾斜，先看分布 |
| loopback 带宽高 | “网络带宽瓶颈” | 标定双向各约 195 MB/s、约 485K pps，远未达上限；每 op 约 4 包符合预期 |
| `busy_read`/`busy_poll` 能降延迟 | “调大就有收益” | loopback 无物理中断，实测 124,819 vs 125,116 ops/s，噪音内，硬排除 |
| datanode 先饱和 | “改成 9/7 绑核即可” | 应按 proxy/datanode 每请求成本分析再定线程与实例 |
| YCSB 同机抢核 | “proxy 饱和” | 先满足 L0（CPU 32-47 无占用 >10% 的其他程序），否则整轮作废 |
| 跨轮引用吞吐 | “优化后一定更好” | 每轮 commit/配置/轮次不同，禁止拼接 |

## 8. 标定条件

上表数字来自：AArch64 鲲鹏 920G、192 物理核/384 逻辑 CPU/4 NUMA 节点；workloada
5M records + 5M operations（50% READ / 50% UPDATE）；单机 1 proxy + 1 datanode；
probe 采样窗口 20s；perf 固定 node 3 CPU 289。换机型、换配比、换 workload 后，
先按第 1–3 节重建基线，再引用本表作对照。
