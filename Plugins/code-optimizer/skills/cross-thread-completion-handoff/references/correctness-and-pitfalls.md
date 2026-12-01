# 正确性与坑

本文件处理"这套交接在并发与停机下凭什么是对的、哪些地方还没闭环"。代码引用来自
标定项目源码（worker_completion_queue.{h,cc}），简称 h/cc。

## 1. 丢唤醒：三种交错与防线

前提：队列与 `notification_outstanding_` 在同一把 `mu_` 下更新，生产者只在 false→true 时写
eventfd（cc L56-70），消费者在 Drain 末尾复查并在非空时补通知（cc L115-125）。

| 交错 | 时序 | 结果 |
|---|---|---|
| A | Post 发生在 Drain 的 `swap` 之前 | 记录进入本批次，handler 会处理；已有通知被消费 |
| B | Post 发生在 `swap` 之后、复查之前 | 状态位仍为 true，生产者不写；复查发现非空，补一次通知 |
| C | Post 发生在复查清标志之后 | 生产者看到 false，自己写通知 |

三种情况覆盖了所有可能窗口，因为"入队 + 状态位翻转"与"换出批次 + 复查 + 清标志"都在同一临界区
内，交错只能落在它们之间的边界上。

还有一个容易漏的窗口：**Drain 读空 eventfd 之后、`swap` 之前**。此时状态位仍为 true，生产者不会
写；但它的记录会被紧随其后的 `swap` 取走，所以不会丢。真正需要补通知的是 `swap` 之后的到达，也就是
场景 B。

另一个方向的偏差是**多余的唤醒**：生产者写完 eventfd 时批次可能已被 Drain 取走，eventfd 留一次
计数，下一次 OnNotify 读到空队列、复查清标志后返回。这只是一次空转，不破坏正确性；实现上也确实
允许它（Drain 对空批次不做特殊处理）。

## 2. 内存序

- 本实现的共享状态（`pending_`、`notification_outstanding_`、`stopped_`）全部由 `mu_` 保护，没有
  显式 `std::atomic`。正确性来自 mutex 的 unlock→lock 建立 happens-before，而不是来自 eventfd。
- `notify_fd_`/`notify_event_` 不参与并发协议：构造期创建、析构前 `Stop()` 解注册。
- eventfd 的读写在系统调用层面有序，但它**不能替代**用户态队列的内存序；即使 eventfd 先到，也不能
  推出队列内容一定可见。
- 若改无锁队列，需要同时重做三件事：生产者 release 语义的入队、消费者 acquire 语义的取批、状态位
  用 atomic CAS 完成 false→true 翻转，并重新证明上面三种交错。本项目没有做无锁化，不能把
  `mutex + deque` 直接换成无锁容器却沿用当前状态机。

## 3. 停机与排空

现状（cc L81-90）：`Stop()` 锁内置 `stopped_ = true`、`pending_.clear()`、置
`notification_outstanding_ = false`，锁外 `event_del`。

由此得到两条必须写进交付说明的语义：

1. **已入队但未 Drain 的 completion 会被丢弃，handler 不会执行**。对上层而言，这些请求没有完成
   回调。这不是"排空"，是"放弃"。
2. **Drain 已经换出的批次仍会执行 handler**：`Stop()` 与正在执行的 Drain 之间没有握手，`Drain` 在
   handler 循环前不再检查 `stopped_`（cc L111-113）。

`WorkerCompletionQueueHandle::Stop()`（cc L134-137）只把 `queue_` 置空，之后 `Post` 返回 false。
它断的是"新投递"，不是"队列内部状态"。

顺序契约：`handle->Stop()` → `queue->Stop()` → 析构队列。反序时 `Post` 可能落在已析构对象上。

未闭环项：

- 真正的"停机排空"需要等所有 in-flight RPC 完成、最后一次 Drain 结束再 Stop；resources 没有这个
  机制，本 skill 不承诺排空正确。
- `Stop()` 在非 event loop 线程调用 `event_del`，要求 libevent 已做线程安全初始化（例如
  `evthread_use_pthreads`）。resources 的代码片段里没有初始化点，需在真实工程入口核对。
- `Post` 先入队、后写通知；若 `write` 失败且不是 `EAGAIN`，`Notify()` 返回 false，但记录已经留在
  队列里。调用方看到 false 会认为投递失败，而记录之后可能被 Drain 处理——返回值语义与实际结果
  不一致，现有实现没有回滚入队。这条属于待验证/需修的口径，不应写成已知正确；交付必须按 SKILL
  流程第 4 步区分“未入队”与“已入队但通知失败”，并用 §7 的 `notify_failed` 单独计数。

## 4. handler 约束

- 在 event loop 线程、`mu_` 之外执行（cc L111-113）。锁外是硬要求：handler 里可能再次 `Post`，持锁
  即死锁。
- 不得阻塞：同步 RPC、磁盘 IO、sleep 都会推迟同一 loop 上的其他 fd 事件，等于把交接成本转成尾延迟。
- 需要区分处理 `Post` 返回 false 的两种来源：停机导致的“未入队”，与写事件失败导致的“已入队但通知失败”；
  前者不得静默丢弃，后者不得重试（记录仍在队列），见 §3 与 §7 的 `notify_failed` 计数。
- 不要抛出异常：Drain 没有 try/catch，异常会穿过 libevent 的 C 回调边界，C++ 标准不保证这种穿越的
  行为。
- 可重入投递是允许的：handler 里新的 completion 进入下一批，由下一次通知处理，不会递归进
  `Drain()`（OnNotify 由同一 loop 串行触发）。

## 5. eventfd/epoll 细节

- `EFD_NONBLOCK` 必需：Drain 的读空循环以 `EAGAIN` 为正常终止条件（cc L98-103），阻塞 eventfd 会把
  event loop 挂住。
- `EFD_CLOEXEC`：防止 fd 被子进程继承；本项目是否有 exec 子进程未验证，按预防项保留。
- 必须读空：`EV_READ | EV_PERSIST` 是水平触发（cc L40），计数没清干净会立刻再次进入 OnNotify，
  表现为空转。
- 读要按 8 字节：eventfd 计数是 uint64，循环读满 8 字节并把计数清掉。
- 写返回 `EAGAIN` 表示计数饱和、eventfd 已可读，判为成功（cc L78）；其他错误按失败处理（见 §3 的
  返回值语义问题）。
- 创建/注册失败要回收已获资源再抛错，cc L41-47 的顺序（`event_free` → `close` → 抛错）可作模板。

## 6. ASAN/TSAN 的适用边界（通用说明，本项目未实测）

- ASAN 能抓生命周期错配：队列先析构后 `Post`、记录 move 后继续使用、事件对象释放后回调。前提是对应
  路径被跑到。
- TSAN 能抓漏加锁的共享访问：例如 handler 里直接读 `pending_`、绕过 `mu_` 改状态位。它不会把"通知
  与入队的顺序错误"报成 race，也不建模 eventfd/epoll 的唤醒语义，**无法证明不丢唤醒**。
- 两者都不能证明"不饿死 event loop"，也不能证明停机排空完成。
- 因此正确性论证的主线是 §1 的状态机分析加 §7 的计数对账；工具只用于排除内存与数据竞争类缺陷。
- resources 中没有 ASAN/TSAN 的运行记录，这一节是排查手段建议，不是本项目已验证的结论。

## 7. 计数对账（建议的机械验证，未实施）

- 生产者侧统计 `enqueued`（成功入队且非 stopped）、`notify_failed`（入队成功但写 eventfd 失败）；消费者侧
  统计 `drained`；停机时统计 `dropped_at_stop`、`still_pending_at_stop`。
- 对账式：`enqueued == drained + dropped_at_stop + still_pending_at_stop`；`notify_failed` 单列（写失败不改变
  已入队事实，不能混入返回值语义）。
- 若沿用 `post_ok` 命名，必须定义为“已入队且非 stopped”，与 `Post` 的返回布尔值区分。
- 通知侧：`notify_count` 应小于等于 `post_ok`（空→非空合并），且不小于非空批次数。
- 计数器要用线程本地累加 + 定期合并，避免对账本身成为新的共享热点。
- resources 没有这些计数，属于建议补测项。

## 8. 反例清单

- 只读一次 eventfd 不清空 → 水平触发立刻再次回调，空转。
- 复查与补通知拆成两个临界区 → 出现场景 B 的丢唤醒窗口。
- 用 eventfd 传指针或数据 → 语义错误，它只有计数。
- handler 里做同步调用或 sleep → 同一 loop 其他事件饥饿。
- 只 `handle->Stop()` 不 `queue->Stop()` → 事件仍注册，停机不干净。
- 只 `queue->Stop()` 不 `handle->Stop()` 且随后析构队列 → 后续 `Post` 可能 UAF。
- 把无锁队列塞进当前状态机 → 状态位仍需原子化，交错证明失效。
- 把异常的抛出点留在 handler 里 → 穿过 C 回调边界。
