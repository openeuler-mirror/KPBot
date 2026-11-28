# 双角色、线程模型与请求/响应路径

本文件回答“proxy 与 datanode 各管什么、有哪些线程、一条命令从进到出经过哪些函数”。
源码定位来自素材 `PROXY_PIPELINE.md` 与 `proxy-bottleneck-analysis.md`，二者对应的 run 与版本
不同，引用时保留各自出处；数字含义与条件见本文件表格及 `bottleneck-layering.md` 的口径说明。

## 1. 双角色拆分

XBase 派生自 Apache Kvrocks，构建产出三个二进制：`kvrocks-proxy`、`kvrocks-datanode`、
`kvrocks-all`。性能标定只用前两个（素材明确不使用 `kvrocks-all`）。

| 角色 | 职责 | 线程构成 | 状态 |
| --- | --- | --- | --- |
| `kvrocks-proxy` | 接受客户端连接、解析 RESP、查找/分发命令、通过 brpc 请求 datanode、编码回复 | event worker × `workers`；brpc bthread worker × `proxy-brpc-num-threads` | 无状态，连接状态在进程内存 |
| `kvrocks-datanode` | 执行 Redis 命令、读写 RocksDB、复制与持久化 | brpc server × `datanode-brpc-num-threads`；`core-threads` 命令执行线程；RocksDB 后台线程 | 有状态 |

关键边界：**proxy 不接触存储，datanode 不直接接受客户端连接**。proxy 对命令做的是
“解析 → 重新编码为 brpc RedisRequest → 转发 → 解析回包 → 编码 RESP 回复”，命令语义与
RESP 格式保持不变，因此 proxy 可以被多实例部署并由前端做负载均衡，而 datanode 是数据的
唯一持有者。

阶段 1 的跑通配比是 proxy CPU `32-37`（6 个逻辑 CPU = 3 个物理核）、datanode CPU `38-47`（10 个逻辑 CPU = 5 个物理核），素材明确该
6:10 只用于角色隔离与链路验证，不是最终性能配比；性能配比见 `config-and-capacity.md`。

## 2. 进程与绑定

- 单机部署时，两个进程各自绑定自己的 CPU 集合，均绑同一 NUMA node（标定环境为 node 0）。
- 同一 XBase 实例内，客户端入口端口 `7666`，datanode 端口 `7667`（阶段 1 记录）。
- YCSB 运行在独立 CPU 集合（标定 96-191），不与 XBase 抢核；否则 CPU 归属不可判。

## 3. 线程模型

### 3.1 event worker（pthread + libevent）

每个 proxy worker 是一个 pthread，运行 libevent 事件循环（`worker.cc` 的 `Worker::Run()`
→ `event_base_dispatch()` → `epoll_wait`），负责该 worker 上所有连接的读、解析、分发、
回复；**同一连接的所有状态变化都必须在该连接所属 worker 上完成**。
每个 worker 配一个 `WorkerCompletionQueue`：brpc 回调只把完成记录写入队列并唤醒 event
loop，不直接操作连接对象。

### 3.2 brpc bthread worker

`main.cc:40-49` 的 `ApplyBrpcThreadConfig()` 依据角色选择 `proxy_brpc_num_threads` 或
`datanode_brpc_num_threads`，调用 `bthread_setconcurrency(num_threads)` 设定。proxy 的
brpc worker 负责 proxy↔datanode 的 socket 读写与 bthread 调度（M:N：多个 bthread 映射到
少量 pthread）。

off-CPU 栈几乎全部收敛到 bthread 调度路径：

```
bthread_make_fcontext → TaskGroup::task_runner → ending_sched
  → sched_to → syscall（yield/futex）→ __schedule
```

这说明 off-CPU 时间是 bthread 主动让出与等 CPU，不代表后端慢。

### 3.3 datanode 侧

datanode 用 `datanode-brpc-num-threads` 接 RPC、`core-threads` 执行命令，存储侧交给
RocksDB 及其后台线程。标定中两者的取值是 4 与 8；引擎内部行为不在本 skill 范围。

### 3.4 线程数配比后果

4 个逻辑 CPU 的 proxy + `workers=4` + `proxy-brpc-num-threads=4` = 8 个活跃线程抢 4 个逻辑 CPU。实测
worker 线程合计约 230% 单核容量、brpc worker 合计约 120%，两者约 350%（4 核上限 400%），
brpc worker 因此长期处于“可运行但拿不到 CPU”的状态。详见第 6 节。

## 4. 请求路径（发请求，Worker 线程内联，不跨线程）

```
OnRead → parse → DispatchProxyCommandAsync → BrpcClient::RequestAsync
  → Channel::CallMethod → IssueRPC → Socket::Write → writev → datanode
```

| 步骤 | 文件:行号 | 函数 |
| --- | --- | --- |
| ① recv | libevent bufferevent 内部 | `readv()` |
| ② parse | `redis_request.h:47` | `Request::Tokenize()` |
|  | `redis_connection.cc:87` | `Connection::OnRead()` |
|  | `redis_connection.cc:94` | `GetCommands → ExecuteCommands` |
| ③ dispatch | `server.cc:417` | `DispatchProxyCommandAsync()` |
|  | `request_dispatcher.cc:217` | `ExecuteRedisCommandAsync()` |
|  | `brpc_client.cpp:76` | `BrpcClient::RequestAsync()` |
| ④ send | brpc `channel.cpp:433` | `Channel::CallMethod()` |
|  | brpc `controller.cpp:1048` | `Controller::IssueRPC()` |
|  | brpc `socket.cpp:1695` | `Socket::StartWrite()` → `writev()` |
| ⑤ wait | `worker.cc:277` | `event_base_dispatch()` → `epoll_wait` |
| ⑥ reply | `worker.cc:292` | `OnProxyCommandCompletion()` |
|  | `redis_connection.cc:137` | `Connection::Reply()` → `writev()` |

## 5. 响应路径（brpc_wkr → eventfd → 原 Worker）

```
brpc_wkr: epoll 收响应 → IOBuf 解析 → WorkerCompletionQueue::Post(eventfd)
Worker:   eventfd 唤醒 → OnProxyCommandCompletion → Reply → writev → YCSB
```

- 一次应答 = 2 个 syscall（eventfd 写 + 读）+ 2 次互斥（队列与连接查找）。140K ops/s 时
  对应约 280K 次 eventfd 读写与跨线程队列操作（该 140K 为报告中的量级举例，不是实测轮次）。
- 完整请求到响应跨越 **14 个函数边界、9 个阶段**，其中 proxy→datanode 的发送在 Worker
  线程内联完成，只有响应回投经过跨线程交接。
- brpc 侧 `QueueMessage()` 默认为每个响应 spawn 一个 bthread 执行
  `ProcessRedisResponse`，140K ops/s 即 140K 次 bthread 创建/销毁（优化候选 D4，未实施）。

设计约束（来自异步分发设计，必须满足才能保证语义不变）：

1. BRPC 回调线程不得直接读写 `bufferevent`、`Connection` 或连接请求队列。
2. 每连接最多保留一个在途 proxy RPC；已解析未执行的流水线命令留在连接队列。
3. 完成记录用 fd + connection id 双重校验；连接关闭或 fd 被复用则丢弃，绝不访问旧指针。
4. 唤醒用 eventfd 或等价 libevent 事件，不轮询；停止时先关闭完成邮箱再退出 event loop；
   不因等待 RPC 无限缓存请求——读事件暂停 + 既有输入缓冲形成背压。

## 6. Worker CPU 分解与线程级证据

某轮 perf 中 Worker 在整机采样中占 `68.07%`；下表阶段占比的分母是 **worker 自身样本**（合计约 100%），
与 68.07% 不是同一分母，不能直接相加或混算：

| 阶段 | 占比 | 主要内容 |
| --- | ---: | --- |
| ① recv + ② parse | 34.31% | `Tokenize`、`evbuffer_readln/drain`、`GetCommands→ExecuteCommands` |
| ③ dispatch + ④ send | 23.25% | 分发与 brpc 调用，其中 `Channel→IssueRPC→Write→writev` 占 15.70% |
| ⑥ reply | 16.61% | `bufferevent_writecb → writev` |
| 其他 | 约 26% | libevent 框架、锁、completion queue |

另一轮（07-25 报告，4-12 配置、125,116 ops/s）的 pidstat 线程明细：

| 线程 | `%usr` | `%sys` | `%wait` | `%CPU` |
| --- | ---: | ---: | ---: | ---: |
| worker ×4 | 21.58–22.14 | 35.21–35.87 | 27.09–28.36 | 56.79–57.99 |
| brpc_wkr ×4 | 15.02–21.29 | 8.75–12.48 | 58.72–68.08 | 23.77–33.77 |

两点语义必须说清：`%wait` 是“线程已 runnable 但 OS 调度器未分配 CPU”，对应
`/proc/<pid>/schedstat` 的 `wait_sum`，**不是 iowait**；worker 的 `%sys` 约为 `%usr` 的
1.6 倍，说明压力在 TCP 收发与事件注册等内核路径，后续优化应优先看 `epoll_ctl` 类系统调用。

## 7. 坑与反例

1. **不要把不同轮的线程占比混用**：`68.07%` 的分解与 07-25 报告的 `~57%`/worker 来自
   不同轮次，只能各自定性引用。
2. **brpc_wkr 高 `%wait` 不是 brpc 瓶颈**：它被 worker 挤占；仅其 `%CPU` 接近 worker 时另案。
3. **SO_REUSEPORT 分配不均**：某轮 Worker2 达 82% CPU 而其余 47–60%，是连接分配倾斜导致
   单 worker 先满，不能据此判定“worker 数量不够”。
4. **completion queue 的成本主要是引用计数**：07-30 批注明确原版 4 条队列控制块热点由每响应
   `weak_ptr::lock()` 与 `shared_ptr/weak_ptr` 原子操作构成，`mutex + deque` 并非主要成本；
   直接捕获 `shared_ptr<WorkerCompletionQueue>` 会放大强引用计数（吞吐 +1.57% 但 queue
   peer/百万请求 +19.8%，被否决）；改为队列单一所有权 + 每连接 completion handle 后吞吐
   +0.09%（持平），4 条热点消失、引用计数类 peer/百万请求 −45.8%。
5. **`kvrocks-all` 不能用于性能结论**：单进程混合角色会掩盖 proxy/datanode 的资源竞争。
