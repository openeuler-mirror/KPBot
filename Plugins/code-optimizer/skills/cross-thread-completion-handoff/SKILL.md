---
name: cross-thread-completion-handoff
description: >
  回调线程到事件循环的跨线程完成投递：用 eventfd 唤醒 + 值语义完成记录 + "空→非空才通知" +
  "Drain 批后补通知"把每响应一次的交接收敛成一个可归因的交接点，并用"吞吐持平 + 目标 peer
  指标改善"的双重判据验收。适用：异步 RPC/IO 回调在非 event loop 线程完成、需要交回 event
  loop 处理；perf c2c 显示 eventpoll/eventfd/队列控制块成为 peer 热点；completion 路径上有
  weak_ptr::lock 或 shared_ptr 引用计数原子操作。触发词：跨线程交接、completion queue、
  eventfd 通知合并、cross-thread handoff、peer 热点、引用计数 peer、丢唤醒、停机排空。
  不适用：“RPC 批处理”专题（同批另一 PR，当前未合入）、单线程无交接路径、以内核 syscall 为主的瓶颈、伪共享主导的
  cacheline 问题、需要统计显著性检验的验收。
---

# 跨线程完成投递：eventfd 队列与通知合并

## 定位

**一句话定位**：回调线程到事件循环的完成投递——eventfd 队列与通知合并。

异步后端（brpc/Redis/任何网络库）的回调在框架线程上完成，业务状态却属于某个 event loop 线程。
每个响应都要"投递一次 + 唤醒一次"，这条交接链在高 RPS 下自己会变成 peer 热点。本 skill 给出这条
交接的最小实现契约与验收判据：

```text
brpc_wkr → Post(值语义记录) → 队列 → [空→非空] eventfd write → ep_poll_callback
         → worker epoll_wait → Drain(取当前批次) → 锁外执行 handler → [仍有积压] 再通知一次
```

它只负责"异步完成之后怎么把结果交回 event loop"，不决定要不要异步、不动 RPC 框架的线程模型。
落地骨架是 `WorkerCompletionQueue`（队列 + 通知状态机）与 `WorkerCompletionQueueHandle`（每连接
所有权的非拥有句柄），两者职责分开，分别承载"通知合并"和"生命周期分散"。

## 何时使用

- perf c2c 里 `eventpoll`、`eventfd`、completion 队列控制块三组 cacheline 构成可归因集群，且能
  对应到"每响应一次"的 Post/Drain 调用点。标定环境中该链合计至少占 peer 样本 11.553%。
- 异步 RPC 回调（brpc `done`、Redis client 回调）在框架 worker 线程返回，而连接/请求状态归
  event loop 线程所有，中间靠队列交接。
- 现有 completion 路径上出现 `weak_ptr::lock()`、`shared_ptr` 拷贝或 `weak→shared` 提升，且这些
  原子操作在 c2c 中可归因到队列控制块。
- 需要在不改变回调线程模型的前提下，降低每响应一次的跨线程唤醒与共享状态访问。
- 触发词：跨线程交接、completion queue、eventfd 通知合并、cross-thread handoff、peer 热点、
  引用计数 peer、丢唤醒、停机排空。

## 不适用

- **不要替代“阻塞改异步”的上位方法（同批另一 PR，当前未合入）。** 何时把阻塞调用改成异步、回调契约怎么定，由那个
  上位方法决定；本 skill 是它在"完成回调需要跨线程交回 event loop"这一环的可选子实现，也可独立
  用于任意双线程交接（不依赖 brpc）。
- **不涉及“RPC 批处理”专题（同批另一 PR，当前未合入）。** proxy worker 把多条 storage RPC 合并发送属于批处理专题，改的是
  请求合并与 flush 时机；本 skill 只处理"合并之后/之外仍要逐条交回"的完成投递。
- **不适用于单线程或无交接的路径**：回调就在 event loop 线程上执行时，加队列只增加一次中转。
- **不适用于内核 syscall 主导的瓶颈**：若热点是 `tcp_poll`、`__arch_copy_to_user`、`do_epoll_ctl`
  这类每请求 syscall 频次，先做 syscall 减法，本 skill 不减少内核侧调用次数。
- **不适用于伪共享主导的问题**：不同对象挤在同一 cacheline 属于伪共享，对齐/padding 即可；这里是
  生产者与消费者访问同一队列状态的真共享，padding 不解决。
- **不适用于只要一次吞吐比较的场合**：验收需要"吞吐 + peer"双判据与可重复轮次，单纯测一次快慢
  属于 A/B 测量协议的范围，不是本 skill。
- **不适用于需要统计显著性检验的结论**：本项目用多轮均值、CV 与分布重叠判持平，不做显著性检验。

## 输入

- profiling 证据：perf c2c peer 样本（能区分 producer/consumer 线程），Topdown/SPE 作为背景。
- 代码位置：回调注册点（`NewCallback`/`done` 一类）、event loop 初始化点、现有 Post/Drain。
- 线程模型：生产者线程数与消费者 event loop 数、两者是否有固定对应关系（标定配置为 4 个
  `brpc_wkr` 对 4 个 worker）。
- 验收条件：拓扑与绑核、后端传输、每轮操作数、轮数、CV、干扰进程是否固定。
- 平台前提：Linux + libevent（或等价事件循环）。

## 机制要点

1. **值语义完成记录**：记录只含 `fd`、`connection_id`、`status`、`reply`，按值 move 入队、按值交给
   handler；整条路径不出现队列指针或共享所有权。`reply` 是 `std::string`，值语义不等于零拷贝。
2. **eventfd 契约**：`eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC)` 创建，`EFD_NONBLOCK` 让 Drain 能靠
   `EAGAIN` 读空，`EFD_CLOEXEC` 防子进程继承；用 `EV_READ | EV_PERSIST` 注册，8 字节计数只当
   信号不当数据通道；写满 8 字节或返回 `EAGAIN`（计数饱和，本就"可读"）都算通知成功。
3. **空→非空才通知**：`notification_outstanding_` 单一状态位在锁内翻转，只有 `false→true` 的那次
   Post 才写 eventfd，其余积压合并到同一次唤醒。**这条限制只约束 `Post`**：`Drain` 在批后复查发现
   队列非空时必须保持 true 并补写一次（见下条），不能被本规则判成重复写。
4. **Drain 批处理 + 批后补通知**：先读空 eventfd，再锁内 `swap` 出当前批次，锁外逐条执行 handler，
   最后锁内复查：队列空则清标志，非空则补一次通知。每轮只处理当轮批次，避免 event loop 被
   无限续批饿死。
5. **单一所有权**：队列由 worker 唯一拥有；每连接一个 handle 持非拥有裸指针 + 自有 mutex，把原版
   集中在队列控制块上的引用计数共享分散到连接级。

机制推导、状态机表与代码走读见 `references/mechanism-notify-drain.md`。

## 流程

1. **先归因再动手**：在 c2c 中把 `eventpoll`、`eventfd`、队列控制块三组热点聚出来，对应到具体
   Post/Drain；同时确认瓶颈归属（Proxy 侧 CPU 是否打满）。若三组无法归因成"每响应一次"的链，
   本 skill 不适用。
2. **定义完成记录**：按第 1 条取值语义字段；handler 签名按值取记录，避免在回调链上引入共享所有权。
   handler 必须在记录所属的 event loop 上执行，并用 `connection_id`（不能只用 fd）核对当前连接：
   旧连接关闭后 fd 可能被新连接复用，迟到的旧完成仍可能已入队；`connection_id` 在迟到窗口内不得
   复用，缺失或不匹配一律按过期完成丢弃，不得把旧回复写给新连接。
3. **建 eventfd 与事件**：按第 2 条创建与注册；创建或注册失败必须显式抛错/返回失败，不允许静默
   降级成"无通知"。
4. **改 Post 侧**：锁内做 stopped 检查、入队、状态位翻转；锁外只做一次写。`Post` 的失败有两种语义，
   调用方必须能区分并分别处理：
   - **未入队**（stopped 或队列拒绝）：completion 未投递，调用方按请求悬挂处理（重试/返回错误/放弃须显式选择）；
   - **已入队但通知失败**（`write` 返回非 `EAGAIN` 错误，如停机并发下 `EBADF`）：记录仍在队列里、之后仍可能被
     Drain，false 不等于“未投递”；调用方不得重试（会重复执行 handler），也不得按“未投递”报错丢弃（队列中的
     记录仍会回复），应依赖 `notify_failed` 计数并由后续 Drain/停机路径处理。
   实现侧二选一：通知失败时回滚入队，或让 `Post` 返回值可区分三态（未入队／已入队已通知／已入队未通知）；
   门禁按后者或等价机制检查。
5. **改 Drain 侧**：按第 4 条实现顺序；补通知必须发生在 handler 之后，并与"清标志"在同一临界区
   内判断，否则会留下"批次已取走、标志仍为 true、生产者不再写"的丢唤醒窗口。
6. **接线所有权**：队列单一所有权，`WorkerCompletionQueueHandle` 每连接一个；停机顺序固定为
   `handle->Stop()` → `queue->Stop()`/析构，先断新投递再销毁队列。
7. **做双判据 A/B**：吞吐 ≥+0% 且落在噪声区内，同时目标 peer/百万请求下降；两条都满足才采纳。

每一步的判据与反例见 `references/ownership-and-rejected-designs.md` 与
`references/correctness-and-pitfalls.md`。

## 门禁 checklist

- [ ] 完成记录结构体内不含 `shared_ptr`/`weak_ptr`/队列指针，可按值 move 入队与交给 handler
- [ ] eventfd 以 `EFD_NONBLOCK | EFD_CLOEXEC` 创建，失败路径显式报错而非静默返回
- [ ] 写 eventfd 只在 `notification_outstanding_` 由 false 变 true 时发生（同一积压只一次写；`Drain`
      批后复查非空时的补通知是唯一例外）
- [ ] handler 在所属 event loop 上用 `connection_id` 校验连接；ID 在迟到窗口内不复用，缺失/不匹配按过期完成丢弃
- [ ] 写满 8 字节或 `EAGAIN` 都判为通知成功（把 `EAGAIN` 当失败会误报）
- [ ] Drain 先读空 eventfd，再 `swap` 批次，handler 在锁外执行，批后复查并补通知
- [ ] 每轮只处理当轮批次，不在 handler 里无限续批（防饿死 event loop）
- [ ] `Post` 的两类失败语义可区分（未入队 / 已入队但通知失败），调用方分别处理；`notify_failed` 单独计数；停机顺序为 handle Stop 先于队列销毁
- [ ] 整条 completion 路径上没有 `shared_ptr`/`weak_ptr` 引用计数原子操作
- [ ] A/B 记录同时包含吞吐变化与目标 peer/百万请求变化、轮数、CV、valid 标志与 commit 对
- [ ] 采纳结论满足"吞吐 ≥+0% 且在噪声区"与"目标 peer 下降"两条，缺一条不采纳

## 产物与输出契约

- **代码交付**：值语义记录、Post/Notify/Drain 三处、handle 接线；不改回调线程模型、不改 RPC
  框架配置。附带队列的停机语义说明。
- **证据交付**：一次可复核的 A/B 记录，字段为 commit 对、负载配置、轮数与每轮原始值、均值、
  CV、目标 peer/百万请求变化、eventfd/epoll peer 变化、`valid` 标志。
- **决策交付**：采纳或否决的结论、对应数字与口径；被否决方案要留下数字与否决理由。
- 本 skill 为知识型，实现来自外部归档工程（未随本 skill 交付），不附脚本；references 中的 file:line
  引用指向该归档，不能在本仓库直接核对，仅作定位说明；复核需提供归档 commit。

标定案例的完整数字链与验收口径见 `references/evidence-and-acceptance.md`。

## 标定案例（KPBot XBase 4-12 / Workload A，条件见下）

同一组"perf c2c A/B"与"五轮 formal"是两个口径，下行数字不可混用。

| 方案 | 吞吐变化 | 目标 peer 指标 | 结论 |
|---|---|---|---|
| MPSC 队列替换 `mutex+deque` | 基本持平 | queue peer 按请求归一化 +41.1%；eventfd +0.2%；全部 peer +2.2% | 否决 |
| 回调直接捕获队列 `shared_ptr` | +1.57% | queue peer/百万请求 +19.8% | 否决 |
| 队列单一所有权 + 每连接 completion handle | +0.09%（C2C A/B 口径） | 4 条队列控制块热点（共 56,730 peer 样本）消失；引用计数类 peer/百万请求下降 45.8%；eventfd +1.9%、epoll +0.6% | 采纳 |
| 已在"空→非空合并通知"的实现上增加批后补通知 | A-B-B-A 均值 143088 → 144509 ops/s（+0.99%） | eventfd peer/百万请求 +4.15% | 采纳，但不计为 cache miss 改善 |

条件：单机 1 Proxy + 1 Datanode，`4-12 2 64 4 4 8 4`（2 JVM × 64 线程、Proxy 4 核、worker 4、
proxy-brpc 线程 4、datanode core 8、datanode-brpc 4），proxy→datanode 走 UDS，每轮 500 万操作且
`valid=true`，五轮 formal 的 CV 为 0.208% / 0.278%，干扰进程固定 NUMA node 2。同一采纳方案在五轮
formal 口径下的均值差为 +0.349%。数字与出处逐条见 `references/evidence-and-acceptance.md`。

## 证据边界与限制

- **数字适用范围**：只覆盖单机 1 Proxy + 1 Datanode、4-12 拓扑、UDS 后端、YCSB Workload A、4 个
  worker 对 4 个 brpc 线程。多 datanode、TCP 后端、其他 worker 数未验证，不可外推。
- **不改善 eventfd 本身**：批后补通知使 eventfd peer/百万请求 +4.15%（采纳方案的 C2C A/B 口径为
  +1.9%），所以只能宣称队列控制块与引用计数类 peer 下降，不能宣称整体 cache miss 改善；换实现后
  必须重新 profile。
- **未闭环的停机排空**：现有源码 `Stop()` 会 `pending_.clear()` 并置 stopped，未执行已入队的
  completion；"停机时未完成请求"需要上游保证或另做排空，本 skill 不承诺排空正确。
- **未实测的正确性工具**：丢唤醒与内存序的结论来自状态机与互斥区分析，TSAN/ASAN 未在本项目跑过；
  它们能否覆盖唤醒语义见 `references/correctness-and-pitfalls.md`，属待验证。
- **被否决方案只做了性能否决**：MPSC 替换未证明其自身正确性，也未证明其他无锁队列不会更好。
- **平台限定**：eventfd 是 Linux 接口；换 pipe/event port 后语义不同（尤其"计数合并"与"水平
  触发"两处），未评估。

## 参考

- `references/mechanism-notify-drain.md`：交接链证据、记录类型、eventfd 契约、通知合并状态机、
  Drain 顺序与代码走读。
- `references/ownership-and-rejected-designs.md`：引用计数成本的归因、三组 A/B、被否决实现、
  选型判据表。
- `references/evidence-and-acceptance.md`：数字链、口径差异、验收判据、误判模式。
- `references/correctness-and-pitfalls.md`：丢唤醒交错、内存序、停机与排空、ASAN/TSAN 边界、
  计数对账建议。
- 相邻方向：阻塞改异步上位方法（是否异步、回调契约）、RPC 批处理专题（请求合并与 flush 时机）；两者均属同批
  并行 PR，当前 master 尚未合入，合入后按技能名 `blocking-to-async-dispatch` / `rpc-request-batching` 路由。
