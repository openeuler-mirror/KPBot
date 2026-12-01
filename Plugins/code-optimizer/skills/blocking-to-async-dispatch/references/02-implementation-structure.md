# 落地结构（S4）

本文件是 S4 四层落地的契约级细节。代码片段按职责裁剪，签名以目标仓真实调用链为准；数字与命令的条件见正文标注；标定素材未随仓分发。

## 1. 分层与依赖顺序

```text
L1 完成队列（worker 级）        value-only 记录 + eventfd 唤醒
        ↑ Post
L2 owned client + typed async dispatcher   独占 channel、每次调用堆上上下文、同步/异步共用解析
        ↑ 提交
L3 server 命令桥接              命令 → 异步 dispatch → RESP 编码；!OK 不回调 / OK 恰好一次
        ↑ 调用
L4 worker/connection 状态机     每连接 1 在途、暂停读、完成回原 worker、fd+id 双校验
```

必须自底向上落地：每层先写失败测试再实现，下层未通过不得接上层。原因是一旦上层先接上，失败会被归因成状态机问题，实际常是队列语义（Stop/Post/Drain）没定死。

## 2. 完成队列契约

| 项 | 契约 |
|---|---|
| 记录字段 | `fd`（int）、`connection_id`（uint64）、`status`、`reply`；**不含任何指针** |
| 创建 | `eventfd(0, EFD_NONBLOCK \| EFD_CLOEXEC)`；注册 `EV_READ \| EV_PERSIST` 到所属 event_base |
| Post | `Stop` 之后返回 false；入队后写 `uint64_t{1}` 唤醒；写返回 `EAGAIN` 视为成功（已有唤醒在途） |
| Drain | 读到 `EAGAIN` 为止；把 pending 换出到局部 deque；**不持锁**调用 handler |
| Stop | 幂等；标记 stopped 并清空 pending；删除已注册 event |
| 析构 | 调 Stop，释放 event，关闭 fd |
| 构造 | 部分初始化失败抛 `std::runtime_error`，不允许半可用队列 |
| 生命周期包装 | 回调侧持有带锁的 handle（案例为 `WorkerCompletionQueueHandle`），由连接持有并在连接析构时 `Stop`；队列本身由 worker 持有 |

实现注意：唤醒计数是"有记录待处理"的标志而不是计数账本，Drain 必须循环读到 `EAGAIN`，否则残留计数会让下一次 event 触发空转。

## 3. 生命周期安全（最高风险）

三条硬规则：

1. **完成记录 value-only**：回调线程只产出记录，不接触 `Connection` 及其请求队列、`bufferevent`。
2. **fd + connection id 双校验**：取出记录后先锁连接表，按 fd 与连接 id 双重确认，再拷贝指针并解锁；`Connection` 的调用必须在解锁后。
3. **绝不访问旧 `Connection*`**：连接已关闭、或 fd 已被新连接复用时，记录直接丢弃。

竞态窗口与防护：

| 窗口 | 防护 |
|---|---|
| RPC 在途时客户端断开 | 连接正常释放；迟到结果因 id 不匹配或连接不存在而丢弃 |
| fd 被新连接复用 | fd + connection id 双校验，单靠 fd 会写错连接 |
| proxy 停止时仍有在途 RPC | 先关闭完成队列接收能力，再退出 event loop；回调只能释放自身上下文 |
| 队列销毁时仍有 Post | handle 持锁 + Post 返回失败；记录随队列销毁，不持有连接裸指针 |
| 连接析构晚于队列 | handle 的 `Stop` 在连接析构中先执行，队列与连接生命周期解耦 |

## 4. 回调捕获清单（G4 机械检查对象）

允许捕获：生命周期安全句柄（weak 队列或带锁 handle）、`fd`、`connection_id`、值语义的 status/reply/reply 生成所需的只读数据。

禁止捕获：`Connection*`、`Worker*`、`Server*`、`bufferevent*`、连接请求队列指针、任何指向栈对象的引用。

检查方式：对改造后的每个异步提交闭包做 `grep`，捕获列表里出现上述类型即判失败。

## 5. owned client + async call context

- 客户端独占 `brpc::Channel`（案例：`class BrpcClient` 内成员；删除全局 channel 与全局调用上下文）。
- 每次异步调用在堆上持有调用的全部上下文（案例 `AsyncRedisCall`）：request、response、controller、callback。回调闭包进入时立即用 `unique_ptr` 接管裸指针，执行完即释放；不得复用栈对象或裸上下文指针。
- 回调只执行一次：`controller.Failed()` 映射为客户端错误（案例 `Status::RedisExecErr` + `ErrorText`），否则交给解析层；无论哪条路径都只调一次。
- 成功响应不得逐请求打日志（热路径可观测性靠计数而非日志）。
- 所有权转移：`NewCallback(&OnRedisResponse, call.get())` 后立即 `release()`，由回调接管内存。
- 若同仓另有批处理（`batch_size`、`MergeFrom`、（批量）响应下标映射），它属于 `rpc-request-batching`（请求批处理，本批其他 PR 待合入）范畴：本层只保证"单次调用回调恰好一次"，批量的合并/重试/下标映射必须单独测试，不能靠本层门禁覆盖。

## 6. typed async dispatcher

- 同步接口全部保留（现有测试与兼容路径、回归对照）。
- 异步接口是同步接口的逐方法对应（案例：Get/Set/MultiGet/MultiSet/Integer/Single/Status/Array 八个入口），签名带完成回调。
- 请求构造与响应解析**共用同一套函数**：同样的编码、后端 flags、解析函数；不得为压测命令加特殊分支。
- Parser 映射必须逐类型固定，案例映射如下：

| 路径 | 解析函数 |
|---|---|
| String GET、HGET、LINDEX | `ParseGetResponse` |
| String SET、LSET | `ParseSetResponse` |
| HSET 及整数命令 | `ParseIntegerResponse` |
| ZADD/single 命令 | `ParseSingleResponse` |
| HMSET/status 命令 | `ParseSetResponse` |
| MGET | `ParseMGetResponse` |
| MSET | `ParseMSetResponse` |
| HMGET、HGETALL、ZRANGEBYSCORE | `ParseArrayResponse` |

- 回调次数契约：请求构造失败立即返回、**永不回调**；提交成功则**恰好一次**回调（BRPC 失败或解析结果二选一）。

## 7. server 命令桥接

- 入口契约：返回非 OK 表示**永不回调**；返回 OK 表示**恰好一次**回调（status + reply 字符串）。
- 案例覆盖 15 个 proxy 命令，按回复类型分组：

| 回复类型 | 命令 |
|---|---|
| bulk 或 nil | get、hget、lindex |
| status | set、hmset、lset、mset |
| integer | hset、del、zrem |
| multi-bulk | mget、hmget、hgetall、zrangebyscore |
| 特殊：保留 INCR 的 bulk-string 行为 | zadd |

- 未支持命令：沿用既有 unknown-command 结果，**不发 RPC**。
- 同步入口保留（`DispatchProxyCommand` 与异步版并存），用于回归对照与回退。

## 8. connection 状态机

| 状态 | 允许动作 | 禁止动作 |
|---|---|---|
| idle | 执行命令、下发异步提交 | — |
| pending（有 1 个在途） | 完成处理、队列保留 | 再次提交、关闭/恢复读、写连接状态 |
| 完成处理 | 清 pending、回包、继续队列、必要时恢复读 | 在 pending 未清时重入 |

提交路径（案例顺序）：鉴权/命令查找/参数检查/请求构造 → 异步提交 → 成功则置 pending、暂停该连接读事件、已解析未执行命令留在连接队列；失败则回当前 ERR 回复并继续。执行循环入口在 pending 时直接返回，防止重入。

完成路径（案例顺序）：清 pending → 失败则回 `ERR` + 错误文本，成功则回 reply → `kCloseAsync` 则关闭 → `kCloseAfterReply` 则等待写空后关闭 → 继续执行连接队列 → 若又进入 pending 则返回 → 再次检查关闭标志 → 恢复读事件。

恢复 `EV_READ` 的条件（缺一不可）：连接仍存活、连接命令队列已处理完、没有新 RPC 在途；恢复后若输入缓冲非空，再单独触发一次读回调。客户端“等第一条回复才发第二条”时，完成时输入缓冲可能为空，也必须恢复读事件，否则连接读不到后续请求。

背压：读事件暂停后由 socket 与既有输入缓冲形成背压；**不为等待 RPC 的连接无界缓存请求**。

## 9. 停机顺序

1. 停止完成队列接收（后续 `Post` 返回失败）。
2. 退出 event loop，回收连接。
3. 回调只释放自身上下文，不访问 worker/连接。
4. 队列销毁时尚未处理的记录随队列丢弃。

顺序颠倒会出现"队列已毁、回调仍 Post"或"loop 已停、event 仍注册"两类问题，必须用停机测试固定。

## 10. 回退方案

- 保留同步入口与异步入口并存，回退时切调用点，不改语义、不改测试断言。
- 需要快速止血：回退到"独立同步 RPC 线程池"或原同步路径。回退验收单列：保留 G5 语义/正确性断言；G6 改用“等待栈回到改造前预期形态”（预期 `bthread_id_join` 重新出现且归属目标 worker），不得沿用“同步等待消失”判据；再按原路径的健康、吞吐、错误数基线确认恢复。
- 回退不得把"语义不变清单"降级；否则问题会从性能变成正确性。
