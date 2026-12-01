# 交接机制：eventfd 队列与通知合并

本文件回答"为什么这条链贵、这套实现怎么把成本收敛"，是 SKILL.md 机制要点的展开。代码引用来自
标定项目源码（worker_completion_queue.{h,cc}），性能引用来自
标定项目记录《proxy-bottleneck-analysis-20260729.md》（下简称分析文档）。

## 1. 交接链与可归因成本

链路（分析文档 L34-41）：

```text
brpc_wkr → WorkerCompletionQueue::Post → eventfd → ep_poll_callback
         → worker epoll_wait → WorkerCompletionQueue::Drain
```

这条链的 c2c 成本（peer 样本口径）：

| 组成 | 占 peer 样本 | 说明 |
|---|---:|---|
| 最热 `eventpoll+0x60` cacheline | 4.654% | 其中 99.32% 落在 `ep_poll_callback` 的原子操作 |
| 5 条 eventpoll 热 cacheline | 7.611% | 唤醒路径 |
| 4 条 eventfd cacheline | 1.297% | 计数器 |
| 4 个 `WorkerCompletionQueue` 热 cacheline | 2.645% | 队列状态 |
| 合计 | 至少 11.553% | 生产者是 4 个 `brpc_wkr`，消费者是对应 4 个 worker |

三点判读：

1. 该路径是每个后端响应的必经路，线程、函数、共享对象能完整对应，是当前最大的可归因 cacheline
   集群（分析文档 L51）。
2. 它只解释整体 Memory Bound 的一部分（Back-End Bound 72.641%、Memory Bound 76.986%，其中约
   99.92% 来自 load-side，分析文档 L13），所以不算全局第一瓶颈，但边界最清晰、适合优先小实验
   （分析文档 L111）。
3. 内核 socket/epoll 路径规模更大（内核态 IPC 0.813 对用户态 1.572，分析文档 L22），但那属于
   syscall 频次问题，不是本 skill 的范围。

## 2. 完成记录：值语义

```cpp
struct ProxyCommandCompletion {
  int fd;
  uint64_t connection_id;
  Status status;
  std::string reply;
};
using Handler = std::function<void(ProxyCommandCompletion)>;  // 按值取，不取引用
```

（`worker_completion_queue.h` L34-39 定义结构体，L43 定义 Handler）

设计约束：

- 记录里不放队列指针、不放 `shared_ptr`/`weak_ptr`。回调线程只把结果数据交出去，不参与 owner
  关系，于是 completion 路径没有引用计数原子操作。
- 入队用 `emplace_back(std::move(completion))`（`worker_completion_queue.cc` L61），出队后
  `handler_(std::move(completion))`（L112），全程一次所有权转移。
- `reply` 是 `std::string`，所以"值语义"不等于零拷贝：大 payload 的移动/释放成本要单独评估，本项目
  未测。

为什么先改这里而不是先换数据结构：批注明确指出原版 4 条队列热 cacheline 主要由**每响应一次的
`weak_ptr::lock()` 及 `shared_ptr/weak_ptr` 引用计数原子操作**构成，`mutex + deque` 并非主要成本
（分析文档 L53-56）。归因方向决定了先做所有权改造。

## 3. eventfd 契约

| 项 | 实现 | 理由 |
|---|---|---|
| 创建 | `eventfd(0, EFD_NONBLOCK \| EFD_CLOEXEC)`（cc L35） | NONBLOCK 让 Drain 靠 `EAGAIN` 读空；CLOEXEC 防 fd 继承给子进程 |
| 注册 | `event_new(base, fd, EV_READ \| EV_PERSIST, OnNotify, this)`（cc L40） | 水平触发：只要计数非 0 就会再次回调，配合"读空"使用 |
| 通知 | `write(fd, &value, 8)`，`value = 1`（cc L73-77） | 8 字节计数只当信号，不承载数据 |
| 成功判定 | 写满 8 字节 **或** `errno == EAGAIN`（cc L78） | EAGAIN 表示计数已饱和，eventfd 本就处于可读状态，不算失败 |
| 读空 | 循环 `read` 直到非 8 字节返回；EINTR 重试（cc L98-103） | 一次事件清掉全部累计计数，避免多轮空转 |
| 失败处理 | 创建/注册失败抛 `runtime_error`，参数缺失抛 `invalid_argument`（cc L31-47） | 不允许静默降级成"没有通知" |

## 4. 通知合并状态机

唯一状态位 `notification_outstanding_`（h L63），全部读写都在 `mu_` 临界区内。

| 事件 | 锁内动作 | 是否写 eventfd |
|---|---|---|
| Post，且 `outstanding == false` | 入队；置 true | 是 |
| Post，且 `outstanding == true` | 入队 | 否（合并到已有通知） |
| Drain 结束，队列空 | 置 false | 否 |
| Drain 结束，队列非空 | 保持 true | 是（补通知） |

不变量（前提：写 eventfd 成功）：`outstanding == true` 等价于"要么已写过一次通知且尚未被消费，要么消费者正在
批处理并会在批后补通知"。因此**写通知成功时**不存在"已入队但永远没有通知"的状态；若 `write` 返回非 `EAGAIN`
错误，记录已入队但通知失败（`Notify()` 返回 false），该前提不成立，此分支由
`correctness-and-pitfalls.md` §7 的 `notify_failed` 计数单独记录，并依赖后续 Drain/停机路径处理。三种交错下的
论证见 `correctness-and-pitfalls.md` §1。

注意 `Post` 的结构（cc L56-70）：锁内只做状态判断，锁外才 `Notify()`。这样写 eventfd 的系统调用
永远不在临界区里，避免生产者互相阻塞。

## 5. Drain 的执行顺序

`Drain()`（cc L96-126）分五段：

1. **读空计数**（L98-103）：循环 read，直到 `EAGAIN`/非 8 字节。eventfd 必须先清零，否则水平触发
   会立刻再次回调。
2. **锁内换出批次**（L105-110）：`pending.swap(pending_)`，锁随即释放。
3. **锁外逐条执行 handler**（L111-113）：回调是任意用户代码，持锁执行会阻塞生产者和重入。
4. **锁内复查**（L115-124）：队列空则清 `notification_outstanding_`，非空则标记需要补通知。
5. **补通知**（L125）：在锁外写一次 eventfd。

四个"为什么"：

- **为什么 swap 而不是逐条弹出**：handler 执行期间新到的 completion 落到新的 `pending_`，生产者
  只在这段窗口里短暂等锁，不会因为 handler 慢而整段阻塞。
- **为什么 handler 必须在锁外**：handler 里可能再次 `Post`（例如触发后续 RPC），持锁会直接死锁；
  同时锁内执行任意用户代码会把锁持有时间变成不可控量。
- **为什么每轮只处理当轮批次**：如果"处理到队列空才算完"，持续高 RPS 下 event loop 会一直留在
  Drain 里，同一 loop 上的其他 fd 事件被饿死。每轮只取快照，把剩余积压交给下一次事件。
- **为什么批后要补通知**：Drain 执行期间到达的 completion 观察到 `outstanding == true`，不会写
  eventfd；如果 Drain 结束时只是清标志而不补通知，这批记录就会静默滞留到下一次事件。

## 6. 与 brpc 回调侧的所有权配合

`brpc_client.cpp` 展示的是交接的另一半——回调对象的生命周期：

- `SendOne` 用 `std::make_unique<AsyncRedisCall>` 创建回调上下文，`brpc::NewCallback` 拿裸指针，
  发出后 `call.release()` 把所有权交给 brpc（L142-147）。
- 回调 `OnRedisResponse` 用 `std::unique_ptr` 立刻接回所有权并在返回时析构（L42-49）。
- 批路径 `OnRedisBatchResponse` 额外校验 `reply_size()` 与 callback 数一致，不一致时逐条回错误
  （L58-75），避免部分成功被当成整体成功。

两侧合起来，completion 路径上唯一的共享点就是队列本身：回调侧不持有队列的 `shared_ptr`，队列侧
不持有回调对象的 `shared_ptr`。需要说明的是，该文件本身不含 `WorkerCompletionQueue::Post` 的调用
点，交接链以分析文档 L34-41 为准；接线处应确认回调确实在 `Post` 后立即放弃对记录的所有权。

该文件里的 `flush_event_` 批量发送（L117-140）属于 RPC 批处理专题（同批另一 PR，当前未合入），不在本 skill 讨论范围。

## 7. 反例与坑

- **每次 Post 都写 eventfd**：退化成每响应一次系统调用加一次 epoll 回调，正是要消除的形态。判据：
  同一轮积压只允许一次 write。
- **只批处理不合并通知**：Drain 里批量取，但 Post 仍逐条写 → 唤醒次数没降，eventpoll 热点不动。
- **Drain 只取一条**：等价于没做批处理，唤醒次数与处理次数仍一一对应。
- **把 `EAGAIN` 当失败并重试/报错**：eventfd 计数饱和时本来就该视为"已通知"。
- **在 handler 内持锁**：回调里再 Post 即死锁；锁内执行长逻辑会放大生产者等待。
- **靠 cacheline padding 解决**：这里是生产者与消费者访问同一队列状态的真共享，不是伪共享，对齐
  不能让状态位分裂（分析文档 L109）。
- **停机时直接析构队列**：`Post` 可能落在已销毁对象上；必须先 `handle->Stop()` 断投递，再销毁队列。
