# 异步派发改造要点：约束、状态机与测试

本文件是 `levers-and-order.md` §3.1 的展开：改异步派发时不可协商的语义边界、每连接
在途模型、完成队列契约、连接状态机，以及提交前的测试矩阵与 ASAN 门禁。完成队列的通用
交接技术属相邻 skill `cross-thread-completion-handoff`（C5，本批其他 PR，待合入），本文件只写本域落地所需的
接口契约与状态机。

## 1. 硬约束（改代码前先逐条确认）

1. Redis 命令的外部功能、返回值、错误、超时和顺序语义不变。
2. 同一客户端连接上的命令仍按请求顺序执行和回复。
3. 不以忙等、空转或无关进程制造 CPU 利用率；利用率必须来自有效处理与其必要系统开销。
4. XBase 只运行在约定逻辑核（标定案例为连续 CPU 32-47）；这些核上出现超过 10% 的
   非 XBase 程序则暂停测试并汇报。
5. perf/采样器固定到约定采样核（标定案例为 NUMA node 3 的 CPU 289），不与服务抢核。
6. RPS 若启用只能绑定事先确认空闲的核，不得与应用争抢。
7. YCSB 可运行在服务核之外任意位置，以压力充足为准。
8. 正式对比的 `recordcount` 与 `operationcount` 均为 5,000,000，workloada 与 workloadc
   分别验收。

## 2. 每连接 1 个在途请求（不要顺手做同连接并发）

模型：event worker 完成鉴权、命令查找、参数检查和请求构造 → 异步提交 → 标记等待并暂停
该连接读事件 → RPC 完成后由原 worker 生成与同步路径完全相同的 RESP 回复 → 清等待状态、
续跑队列、队列耗尽后恢复读事件。

- 只阻塞“正在等后端结果”的那条连接，不阻塞该 worker 管理的其他连接；后端并发由 YCSB
  的多连接提供。
- 同连接多 RPC 并发 + 响应重排被否决：可能改变有依赖命令的执行顺序，且需要额外重排层；
  YCSB 并发足够，第一版不承担该语义风险。
- 实现落地优先 `bufferevent_disable(bev, EV_READ)`；若保留读事件 + 入口早退（标定案例为消 epoll_ctl），
  必须规定背压：输入缓冲高水位（如 1 MiB）与恢复条件——在途期间缓冲超过水位即停读，
  完成且队列处理完再恢复读；否则慢后端 + 持续发送的客户端仍会把数据读进输入缓冲。
  任何形态都不能为等待中的连接无限缓存请求。

## 3. 完成队列契约（eventfd + event loop）

- fd：`eventfd(0, EFD_NONBLOCK | EFD_CLOEXEC)`；事件：`EV_READ | EV_PERSIST` 注册到
  连接所属 worker 的 `event_base`。
- 完成记录只用值类型：`fd`、`connection_id`、`Status`、`reply` 字符串。**任何
  `Connection *`、`Worker *`、`Server *`、`bufferevent *` 都不得被 BRPC 回调捕获**。
- `Post()`：`stopped_` 后拒绝返回 false；加锁入队；用 `notification_outstanding_`
  合并唤醒（已有一个待处理唤醒时不再写 eventfd）；`write` 遇 `EINTR` 重试，`EAGAIN`
  视为成功（唤醒已挂起）。
- `Drain()`：先循环 `read` 直到 `EAGAIN` 清空 eventfd；加锁 swap 出 pending，解锁后逐个
  调 handler（handler 不持锁）；处理完若 pending 又非空，重新置位并通知。这个“处理期间
  新到记录再通知一次”的收尾是防丢唤醒的必要条件。
- `Stop()` 幂等：置 `stopped_`、清 pending、`event_del`；析构调用 Stop 后 `event_free`
  并 close fd；构造中途失败抛 `std::runtime_error`，不留半初始化对象。
- 生命周期用“单一所有权 + 句柄”而不是回调捕获 `shared_ptr`：worker 侧持
  `WorkerCompletionQueue`，连接侧只持一个 `WorkerCompletionQueueHandle`（互斥保护裸指针，
  `Stop()` 置空），这样 worker 销毁后迟到的 `Post` 只返回 false，不会解引用悬空对象。
- 回调线程只写邮箱与唤醒，不读写 `bufferevent`/`Connection`/连接请求队列；所有连接状态
  变化都在连接所属 event worker 上完成。

## 4. 连接状态机（四段，可机械对照）

| 阶段 | 动作 | 代码锚点 |
| --- | --- | --- |
| 入口早退 | 有在途请求时 `OnRead` / `ExecuteCommands` 直接返回，不关闭、不恢复读 | `redis_connection.cc` `IsProxyCommandPending()` 早退；`ExecuteCommands` 首行 `if (proxy_command_pending_) return;` |
| 提交 | 只捕获 completion handle、fd、connection_id；提交成功置 `proxy_command_pending_=true` 并返回（已 tokenize 的命令仍留在请求队列）；提交失败回 ERR 并继续 | 异步分支构造 `completion_handle->Post({fd, connection_id, status, reply})` |
| 回调清标志 | 收到完成先 `if (!proxy_command_pending_) return;` 再清标志；错误回 `ERR <msg>`，正常回 reply | `OnProxyCommandCompletion(Status, std::string)` |
| 续跑/触发 | 先处理 `kCloseAsync`；`kCloseAfterReply` 交由 OnWrite 关闭；否则续跑 `ExecuteCommands`，若又进入等待则返回；最后恢复读（若采用 disable 形态）并在输入缓冲非空时 `bufferevent_trigger` 再跑一次 | 续跑分支 + `bufferevent_trigger` |

Worker 侧分发完成记录的顺序必须是：锁 `conns_mu_` → 用 fd + `GetID()` 双校验 → 复制
`Connection *` → 解锁 → 调用 Connection 的完成处理。**不得持锁调用 Connection**；连接已关闭
或 fd 已被新连接复用时丢弃记录，绝不访问旧的 `Connection *`。

## 5. 生命周期边界（四个必须能说清的场景）

1. 客户端在 RPC 在途期间断开：连接正常释放，迟到结果因 id 不匹配或连接不存在被丢弃。
2. RPC 超时或失败：原 worker 回与同步路径一致的错误，然后继续连接状态机。
3. proxy 停止：先关闭完成邮箱的接收能力，再退出 event loop；回调只能安全释放自身上下文，
   不得访问 worker。
4. 已进入邮箱但未处理的记录随邮箱销毁：不持有连接裸指针；记录本身可安全丢弃。

## 6. BRPC 客户端改造边界

- 每次异步调用持有独立堆上下文（请求、响应、controller、回调），回调闭包第一件事把裸
  上下文包进 `unique_ptr`，调用回调**恰好一次**后销毁；controller 失败映射为
  `RedisExecErr`，不在成功路径逐请求打日志。
- 同步接口保留（回归对比与兼容路径），请求构造与响应解析由同步/异步共用，不能为 YCSB
  单独加分支造成路径分叉。
- 提交契约：请求构造失败立即返回且**永不调用回调**；提交成功则**恰好回调一次**（BRPC
  失败或解析结果）。服务端 `DispatchProxyCommandAsync` 同契约：非 OK 返回不回调，OK 返回
  恰好一次。
- 15 条 proxy 命令要全部覆盖：`get set mget mset del hget hmget hset hmset hgetall
  lindex lset zadd zrangebyscore zrem`；回复类型映射与原同步分支一致（bulk/nil、status、
  integer、multi-bulk，ZADD 保留 INCR 的 bulk-string 行为）；未知命令仍返回原
  `RedisUnknownCmd` 结果且不发 RPC。

## 7. 提交前测试矩阵

| # | 用例 | 通过判据 |
| --- | --- | --- |
| 1 | 现有 cppunit 与 proxy/YCSB 集成测试 | 全通过 |
| 2 | 正常读、写及各响应解析 | 与同步路径结果一致 |
| 3 | 同连接流水线请求 | 执行与响应顺序不变 |
| 4 | RPC 在途期间客户端断开 | 不崩溃、无 UAF、结果不写入复用 fd |
| 5 | 后端超时、连接失败、Redis 错误回复 | 错误语义与同步路径一致 |
| 6 | proxy 停止时存在在途 RPC | 安全退出、不挂起 |
| 7 | ASAN/TSAN 或等价检查 | 生命周期与并发问题清零 |

可直接套用的门禁命令（标定案例的 build 目录名，按目标工程替换）：

```bash
./build.sh
timeout 600 ./build/unittest
cmake -S . -B build-asan -DENABLE_ASAN=ON -DDISABLE_JEMALLOC=ON \
  -DENABLE_STATIC_LIBSTDCXX=OFF -DENABLE_BRPC=ON
cmake --build build-asan -j32 --target unittest
ASAN_OPTIONS=detect_leaks=1:halt_on_error=1 timeout 120 ./build-asan/unittest \
  --gtest_filter=WorkerCompletionQueueTest.*:YcsbProxyIntegrationTest.*:ProxyAsyncIntegrationTest.*
```

集成用例至少要包含：本进程内起 datanode 与 proxy（空闲 loopback 端口），发一条
`HMSET/HMSET/HMGET` 流水线并断言 `+OK\r\n+OK\r\n*1\r\n$6\r\nsecond\r\n`（顺序与最终值）；
再发 128 条 HMGET 后立即断开、等 200 ms、重连发 PING 期望 `+PONG\r\n`，最后 stop/join
两个服务且不超时。超时、崩溃、响应不匹配、关停挂起都算失败。

## 8. 观测与验收的衔接

实现阶段采集：在途 RPC 数；成功/失败/超时/因连接关闭丢弃的完成数；event worker 与
brpc worker 的进程 CPU、运行队列等待与 off-CPU 栈；服务核逐核 user/system/softirq/idle；
proxy 进程 CPU 与所在核利用率之间的 gap；YCSB 吞吐与延迟。高频统计不得在正式压测热路径
逐请求打日志。

短压验收：先确认服务核无外部竞争者 → 验证同步 `bthread_id_join` 栈从 event worker 热点
中消失 → 吞吐不倒退、错误数为 0 → 再调 YCSB 并发/worker/brpc 线程/连接池。完整门禁与
回退见 `acceptance-and-rollback.md`。
