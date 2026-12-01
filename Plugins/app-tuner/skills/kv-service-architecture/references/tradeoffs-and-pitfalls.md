# 架构级取舍、坑与反例

本文件记录“为什么这样设计/这样改”，以及从标定过程中提炼的可复用坑位。所有收益数字
绑定具体 commit 与轮次；预期值、未验证项单独标注，不得当结论引用。

## 1. 架构级取舍

### 1.1 协议透传，而不是重写协议

XBase proxy 的硬约束是 Redis 命令的外部功能、返回值、错误、超时与顺序语义不变，且
不改变命令协议。因此 proxy 只做三件事：解析 RESP、编码为 brpc RedisRequest 转发、
把回复再编码成 RESP 返回；数据结构与命令语义完全由 datanode 解释。

代价与收益：

- 代价：一次 GET 在 proxy 侧发生 4 次转换：解码客户端 RESP、编码 brpc RedisRequest、解码 brpc
  响应、编码 RESP 回复（共 2 次 RESP + 2 次 brpc）；datanode 侧对应 1 次 brpc 解码 + 1 次 brpc 编码。
  `Channel→IssueRPC→Write→writev` 路径在 Worker CPU 中占 15.70%。
- 收益：语义与兼容性不变量成立，datanode 对客户端接入方式无感知，proxy 可以多实例部署。
- 替代方案只作为候选：自定义二进制协议（D6，proxy/datanode 两侧各约 200 行，P2）与共享内存 ring buffer
  （D7，架构级）都停留在分析阶段；D7 的“3-5× 吞吐、5-10× 延迟”是预期值，**未验证**。

判断边界：只要“命令语义与 RESP 不变”仍是硬约束，协议层重写就不属于常规优化路径。

### 1.2 每连接一个在途 RPC，而不是深度流水线

- YCSB 是同步客户端：每连接发一条、等响应、再发下一条，同连接没有可批处理的原料。
- 跨连接批处理需要把不同线程的独立命令合并为 MGET/MSET，但 key 之间无语义关联，且要
  额外跨 worker 协调——在当前约束下不可实施（A3 结论）。
- 实际采纳的是 worker 内 storage RPC 合并（`storage-rpc-batch-size`）：batch=8 时
  153,012.822 ops/s，batch=16 降至 147,331.821 ops/s，因此保留 8。
- 单连接内的顺序语义由“最多一个在途 RPC + 连接请求队列”保证；这既是正确性约束，也是
  后续做并发化的边界条件。

### 1.3 单机 UDS 替代 loopback TCP

- 机制：AF_UNIX 绕过 TCP/IP 协议层（分片重组、拥塞控制、checksum 等）；标定中 TCP/IP
  栈相关函数合计约占 6% on-CPU。
- 收益：同一 commit（`5fc162c`）下 UDS 相对两轮 TCP 平均 +9.63%；`dd98bea` 轮次累计
  +13.2% 中包含 A4 的贡献。
- 边界：只适用于 proxy 与 datanode 同机；跨机部署无效。测试配置默认仍是 TCP，需要显式
  按 `config-and-capacity.md` 第 3 节成对修改两份配置。

### 1.4 改动分层

| 层 | 典型动作 | 标定案例 |
| --- | --- | --- |
| 用户态代码（XBase） | 消除 `epoll_ctl`、改 UDS、worker 内 batch | B1、A4、batch=8 |
| brpc 源码 | IOBuf move、写路径快路径、pipeline ring buffer、completion handle | C1/C2/C3、`88f83e99`、`da5844b5` |
| 配置层 | 线程数、CPU split、传输 endpoint、batch size | 4-12 配比、batch 8 |
| 架构级 | 共享内存、自定义二进制协议、跨线程直接回调 | D1/D6/D7，均未实施或仅分析 |

归属判断决定交付对象：用户态与 brpc 改动归 `kv-service-performance-optimization`，
配置与部署归 `kv-service-build-deployment`，引擎内部归 `storage/rocksdb-*`。

## 2. 坑位清单

### 2.1 TCP/UDS 双 listener 与端点成对

- 传输由 datanode 的 `bind` 与 proxy 的 `storage-backend-addrs` 共同决定，只改一端会连不上。
- 07-28 记录称 XBase `5fc162c` 恢复了 TCP/UDS 双 listener，并在启停时清理
  `/tmp/xbase-datanode.sock`；随后 runbook 记录“当前实现每次只监听 `bind` 指定的一个
  endpoint”。两份素材时序不一致，不能据任一单方下定论（**待验证**）。
- 落地动作：两端成对修改、grep 核对、结果目录保存当轮配置快照；默认保持 TCP。

### 2.2 SO_REUSEPORT 分配不均

某轮 Worker0–3 的 CPU 分别为 47/48/82/60%，Worker2 先满且 `sys=49%`，原因是
SO_REUSEPORT 连接分配倾斜。看到“单 worker 先满”应先看连接分布，而不是直接加 worker。

### 2.3 `%wait` 语义误读

`%wait` 是 runnable 但未被调度的累计时间（对应 `/proc/<pid>/schedstat` 的 `wait_sum`），
不是 iowait。brpc_wkr 的 `%wait` 达 58.72–68.08% 恰恰说明它被 worker 挤占。缓存行填充
只能处理伪共享；标定中的 completion queue 问题是生产者和消费者访问同一队列状态的真共享，
不能靠对齐解决。

### 2.4 loopback 参数硬排除

`busy_read`/`busy_poll` 靠绕过网卡中断合并降延迟，而 loopback 没有物理中断与 DMA ring
buffer。实测设置 `busy_read=50, busy_poll=50` 后为 124,819 ops/s，对比 125,116 ops/s，
差异在噪音范围内——机制层面不成立，不要再试。

### 2.5 brpc 重编译陷阱

XBase 通过 `cmake/brpc.cmake` 的 FetchContent 从本地路径构建 brpc 并安装到
`third_party/toolchain/brpc-build/`。改 brpc 源码后必须清掉
`XBase/build/_deps/brpc-subbuild` 与 `XBase/third_party/toolchain/brpc-build` 再重建，
否则链接的是旧库。验证方式：`strings libbrpc.a | grep <关键词>` 或 `objdump -d` 看关键
指令（例如 C1 的 NEON load/store 是否替代了 LDADDAL）。

### 2.6 completion queue 优化教训

- 原版 4 条 `WorkerCompletionQueue` 热 cacheline 主要由每响应 `weak_ptr::lock()` 与
  `shared_ptr/weak_ptr` 引用计数原子操作构成，`mutex + deque` 并非主要成本。
- 换成 MPSC 队列：吞吐基本持平，但队列 peer/百万请求 +41.1%、全部 peer +2.2% → 否决。
- 直接捕获 `shared_ptr<WorkerCompletionQueue>`：吞吐 +1.57%，但 queue peer/百万请求
  +19.8% → 否决。
- 队列单一所有权 + 每连接 completion handle：吞吐 +0.09%（持平），4 条热点消失，
  引用计数类 peer/百万请求 −45.8% → 采纳。
- 通知合并（A-B-B-A）：143,088 → 144,509 ops/s（+0.99%）→ 采纳，但 eventfd
  peer/百万请求 +4.15%，不能当作 cache miss 改善。

### 2.7 HGETALL 缓存的一致性边界

- 收益来自跳过 datanode 命令执行、对象重建与 RESP 重编码，而不是规避磁盘（配置本就有
  4 GiB block cache 与约 2 GiB XBase cache，profiling 中磁盘读取很低）。
- 只验证单 datanode 的 HGETALL/HMSET 路径，不具分布式一致性；多 datanode 必须保证
  key 单主，并在迁移、故障切换时清理缓存；副本读与其他写路径未覆盖。
- 当前 YCSB 只检查操作返回状态，不校验读取值新鲜度——结论不能外推到一致性场景。

### 2.8 口径与轮次

- 同一 profile 目录在素材 `CONFIG_RECORD.md` 记为 123,466 ops/s、在素材
  `proxy-bottleneck-analysis.md` 记为 125,116 ops/s，引用时必须带来源。
- 优化收益必须带起点/终点版本与轮次（例如 +28.2694% 指 `592df063`/`0d0863d6` →
  `592df063`/`da5844b5`），不能只说“提升 28%”。
- 单次最高值不是结论：07-30 用五轮平均 + CV 判定持平，07-29 用 A-B-B-A 判定收益。

## 3. 反例：这些说法不成立

1. “proxy 必须是 4 核”——4-12 是标定选择，不是规格；datanode 先饱和时配比要重算。
2. “brpc worker 越多越好”——4 核上 8 个活跃线程已经互相挤压，加线程只会加重 `%wait`。
3. “UDS 一定比 TCP 快”——只在同机成立；跨机必须走网络。
4. “批越大越好”——batch=16 比 batch=8 低（147,331.821 vs 153,012.822）。
5. “响应交接换无锁队列就能提速”——实测吞吐持平且部分 peer 指标恶化，真正问题是引用计数。
6. “共享内存方案已被证明 3-5×”——那是预期值，没有实验。

## 4. 待验证项

- `default.env` 的键值与作用（素材未记录）。
- TCP/UDS 双 listener 在目标版本的真实行为（两份素材时序冲突）。
- 多 datanode 场景的分片、迁移与缓存失效策略（未做过实验）。
- 跨机拓扑下本文件所有线程/字节级结论是否仍成立（标定全部是单机）。
