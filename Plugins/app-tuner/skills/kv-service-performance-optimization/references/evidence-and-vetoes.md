# 数字链、否决记录与边界

本文件承载“标定案例的完整数字链（带条件）”“已否决/放弃的方向”和“未闭环、不可承诺的
边界”。数字出处逐条标注在对应条目的来源列；与相邻 skill 素材重叠的条目在条内标注
“跨 skill”。

## 1. 数字链（按发生顺序，条件随行）

| # | 事件 | 吞吐 | 条件 |
| --- | --- | --- | --- |
| 1 | 6-10 基线 | 119,271 ops/s，CPU 93.85% | XBase `5be3874a` / brpc `37efd2e2`；Proxy 6 核、Datanode 10 核、workers=32 |
| 2 | 4-12 基线 | 123,466 ops/s，Proxy 97–98% 饱和 | 同上提交；Proxy 4 核、Datanode 12 核、workers=4 |
| 3 | 07-25 profile 基线 | 125,116 ops/s | 4-12、workloada、40s、500 万操作（50% READ / 50% UPDATE） |
| 4 | +B1 消 epoll_ctl | 126,457（+1.07%） | XBase `b641956`；其余同 #3 |
| 5 | A4 UDS（validation） | 129,202 → 141,603（+9.6%） | XBase `dd98bea`；proxy CPU 96–97%、datanode 80–83%→83–87% |
| 6 | 07-28 TCP–UDS–TCP 复测 | TCP 130,452.933 / UDS 141,924.496 / TCP 128,465.353 | 三轮 formal、每轮 500 万操作、`valid=true`；XBase `5fc162c`、benchmark `8eb5564`、brpc `37efd2e2`；READ p99 4,559/4,563/4,647 µs，UPDATE p99 4,515/4,519/4,623 µs |
| 7 | 07-28 复测结论 | 两轮 TCP 平均 129,459.143；UDS 相对 +9.63%；两轮 TCP 相差 1.55% | 同上 |
| 8 | 07-27 优化后合计 | 142,090 ops/s，CPU 87.7%，Proxy usr 47%/sys 44%，Datanode 81–89% | 组合为 B1+A4+C1/C2/C3（XBase `dd98bea`、brpc `edd8f775`），**不是单变量异步派发** |
| 9 | 07-30 completion handle | 145,830.072 → 146,339.222（+0.349%） | 五轮独立 formal、各 500 万操作、`valid=true`、UDS；两组 CV 0.208%/0.278%，分布重叠判持平 |
| 10 | 07-30 batch=8 | 153,012.822 ops/s | XBase `592df06`、benchmark `ed45584`、brpc `0d0863d`、UDS、`storage-rpc-batch-size=8`、500 万操作、`valid=true` |
| 11 | 07-30 batch=16 | 147,331.821 ops/s（退化） | 同上，仅批大小不同 |
| 12 | 08-04 brpc `88f83e99` | 184,284.661（相对对照两轮均值 153,240.276，见 #13，+20.2586%） | XBase `592df063`、两轮 500 万操作、`valid=true`、UDS |
| 13 | 08-04 brpc `da5844b5` | 196,560.420（+28.2694%；相对 `88f83e99` +6.6613%） | 同上；`592df063`+`0d0863d6` 对照两轮均值 153,240.276 |
| 14 | 全量重编译冒烟 | 195,917.088 ops/s | XBase `592df063` / brpc `da5844b5`，冒烟轮非正式基线 |

`da5844b5` 的收益拆成一项一个提交：`f3bba7cd` HGETALL RESP 回复缓存、`fd7e6bee` 原地解析
Redis 数字头、`a0b7ed17` 按 IOBuf block 保留 payload、`88f83e99` `appendv` 编码小型
Redis 命令、`da5844b5` 在 Redis client socket 上内联处理 input event。

## 2. 支撑数字（同 #3 的 07-25 profile，除非另注）

- 瓶颈形态：proxy 4 核 idle 约 5%，datanode idle 20–24%；proxy `%CPU=350.11`/400，
  `%system=185.74`（53%）；逐核 sys 约 46% > usr 约 41%。
- 线程：4 个 worker 各约 57% CPU、约 35% sys；brpc_wkr 约 29% CPU、%wait 59–68%；
  `perf stat` IPC 1.13、context-switches 925,689（5.5K/s）、cache-misses 6.73%、
  branch-misses 1.60%。
- syscall 构成：`writev` 53%、`epoll_ctl` 19%、`readv` 17%、`epoll_pwait` 7%、
  `futex` 2%、`read`/`ioctl` 各 1%。
- 交接成本：每响应 2 syscall + 2 mutex；140K ops/s 约 280K 次 eventfd 读写（评估口径）。
- 07-30 UDS 稳定点仍是 proxy 瓶颈：IPC 1.263（全量 Topdown 方向性口径）。全量 Topdown 的
  Backend Bound 71.228% 与 Memory Bound 72.497% 是**多路复用外推值**（每事件仅约 6% 墙钟），
  且子项大于父项、口径不同，**不可按父子关系解读、不得相减或下钻**，因此不作为稳定点判据；
  需要可用数值时用最小事件组重采（同系列 kv-service-hotspot-analysis：worker IPC 1.118、
  Memory Bound 72.005%），与全量值不可混算。内核态/用户态 Memory Bound 78.749%/65.824%
  同样是全量口径、仅作方向。SPE 中 worker/brpc worker
  分占 LLC-miss 62.36%/31.63%；c2c 343,311 个 LLC-miss 样本中 87.8% 为远端 cache hit，
  无占主导的单一共享 cacheline。
- 网络：lo 双向约 195 MB/s、rxpck/s=485,441，平均每 op 约 4 个包，带宽不是瓶颈。

## 3. 否决与放弃记录

| 方向 | 结论 | 依据 |
| --- | --- | --- |
| `busy_read`/`busy_poll`（loopback） | 硬排除 | loopback 无物理中断/DMA ring，机制上无作用路径；实测 `busy_read=50,busy_poll=50` 后 124,819 vs 125,116，差异在噪声内 |
| brpc Redis pipelining（A3） | 不可实施 | YCSB 同步客户端每连接仅 1 in-flight，无批处理原料；跨连接合并成 MGET/MSET 缺 key 语义关联与协调层 |
| brpc Channel 选项（A2） | 废弃 | 性能相关选项已是默认最优（TCP_NODELAY、single 连接），无可调项；gflags socket buffer 对小消息无影响 |
| AsyncRedisCall 对象池（A1） | 未闭环 | 只有机制评估（125K 次 alloc/callback）；jemalloc 路径 0.55% 仅是该 profile 的上限参考、不是收益实测；无落地结果，不写成可用杠杆 |
| WorkerCompletionQueue lock-free（B2）/ 架构合并（B4） | 舍弃 | 转向 brpc 源码级优化后不再继续 |
| brpc C4–C6 | 停止 | 已实现 P0 后“剩余 C4–C6 体量更小，不再继续” |
| batch=16 | 回退到 8 | 147,331.821 < 153,012.822（条件同 §1 #10/#11） |
| MPSC 队列替换 | 否决（跨 skill，C5 素材） | 吞吐基本持平，但队列可归因 peer 样本按请求归一化 +41.1%、全部 peer 样本 +2.2%（eventfd +0.2%），不可接受 |
| 回调直接捕获 `shared_ptr<WorkerCompletionQueue>` | 否决（跨 skill，C5 素材） | brpc 回调对象复制放大强引用计数：吞吐 +1.57%，但 queue peer/百万请求 +19.8% |
| UDS 替代 loopback TCP | 有条件保留 | 仅适用单机（proxy 与 datanode 同机）；默认仍是 TCP，需显式配置 |
| HGETALL RESP 回复缓存 | 有条件保留 | 收益主要来自跳过 datanode 命令执行/对象重建/RESP 重编码（测试配置已有 4 GiB RocksDB block cache 与约 2 GiB XBase cache，磁盘读取很低）；只验证单 datanode 的 HGETALL/HMSET 路径，无分布式一致性；多 datanode 须保证 key 单主并在迁移/故障切换时清缓存；副本读与其他写路径未覆盖；YCSB 只检查返回状态、不校验读取值新鲜度 |

## 4. 边界与待验证（不可写成能力承诺）

1. 异步派发的吞吐增益没有被单独隔离：素材中异步相关独立 A/B 只有 +0.349%（持平），
   142,090 是 B1+A4+C1/C2/C3 的组合；`bthread_id_join` 消失与 90% CPU 目标也未闭环。
2. 90% 利用率门禁未闭环：设计要求 workloada 与 workloadc 的 CPU 32-47 平均稳定 ≥90%，
   但素材中 142,090 记录为 87.7%，没有两项负载均达标的正式证据。
3. accept 轮转修复没有吞吐或均衡度数字，只是结构性改动，需目标环境实测。
4. 素材未记录标定机器的完整机型/OS/编译器/编译参数，跨机器搬运数字前必须重新核对。
5. 计划与实现存在差异：计划写“提交成功后 `bufferevent_disable` 暂停读”，实际异步分支
   依赖 `proxy_command_pending_` 早退；计划触发标志用 `BEV_TRIG_IGNORE_WATERMARKS`，
   实现用 `BEV_TRIG_DEFER_CALLBACKS`。两种触发语义不同，复用时须在目标版本上验证既不
   漏读也不空转放大。
6. formal 轮数不统一（brpc 对比 2 轮、交接对比 5 轮、TCP/UDS 3 轮），跨轮数比较只能用
   同一协议下的重复轮波动做噪声尺。
7. 07-28 复测只记录 READ/UPDATE p99，未给出全分位；正式判定需要完整分位与错误数。
