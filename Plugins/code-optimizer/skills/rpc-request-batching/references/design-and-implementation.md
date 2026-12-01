# 机制与实现走读：worker 本地批处理

本文件回答"怎么批"：入批判据、flush 触发、批构造与响应分发、错误传播、生命周期与线程约束。
行号引用标定案例源码树的 `brpc_client.cpp`（下称 `client.cpp`）、`config.cc` 与 `proxy.conf`；
素材出处与逐条登记见标定项目记录（素材未随仓分发）。

## 1. 结构

worker-local 批处理把异步 client 变成"单命令队列 + 事件驱动 flush"：

| 部件 | 作用 | 证据 |
|---|---|---|
| `brpc::Channel channel_` | 到 datanode 的 Redis protocol 连接，`Init` 中设 protocol/timeout/max_retry/connection_type | client.cpp:83-93 |
| `std::vector<PendingCall> pending_` | 本 worker 待合并的调用，`batch_size_ > 1` 时 `reserve` | client.cpp:95-103 |
| `event *flush_event_` | 无 fd、无超时、无 EV_PERSIST 的事件，只作"本轮末尾"驱动 | client.cpp:97 |
| `batch_size_` | 批上限；等于 1 时 `flush_event_` 为空，全部单发 | client.cpp:95-96 |

批处理单位是 **worker**：每个 worker 一份 client 实例、一份 pending、一个 event，因此不需要跨 worker 同步。

## 2. 入批判据

`RequestAsync` 有三条出口（client.cpp:117-130）：

```
callback 为空              -> 返回 RedisExecErr（不做任何入队）
flush_event_ == nullptr    -> SendOne（batch size 为 1 或未初始化）
command_size() != 1        -> SendOne（多命令请求整体直发）
否则                       -> pending_.emplace_back；满批则 FlushPending
```

- **多命令请求直发**是语义保护：一条 client 请求若本身由多条命令组成（如客户端 pipeline），它是一条 RPC 的
  整体，拆开再与别的请求合并会改变"请求内命令顺序/原子边界"的假设（client.cpp:122）。
- **单命令入批**才有摊薄固定开销的收益。
- **batch size 为 1 时不创建 event**（client.cpp:96-103）：所有请求走 `SendOne`，这就是代码级的关闭开关。

## 3. flush 触发

三条规则同时存在，缺一条都会破坏"满批低延迟 + 未满批不无限等"的平衡：

1. **满批立即发**：`pending_.size() == batch_size_` 时同步调用 `FlushPending()`（client.cpp:128）。
   这样批不会因为凑不满而等待事件循环。
2. **未满批由非持久事件驱动**：`event_new(event_base, -1, 0, FlushBatch, this)`（client.cpp:97）没有 fd、
   没有超时、没有 EV_PERSIST，libevent 不会自动触发它，只有 `event_active` 能让回调跑一次。
3. **只在排队从空变非空时激活一次**：`if (pending_.empty()) event_active(flush_event_, EV_TIMEOUT, 0);`
   （client.cpp:126）。后续请求继续入队但不再激活，避免每请求一次多余的激活操作。

`FlushPending` 的写法是 `swap` 出整批、`reserve(batch_size_)`、空批直接 return（client.cpp:134-140）。
`swap` 保证发送期间新到的请求进入新的 pending，不会被这一批发走；`reserve` 减少的是**下一批逐条入队时的
扩容次数**，不是跨批复用同一块缓冲区（swap 后旧容量随本批 batch 向量离开 `pending_`，发送结束才释放）。
需要跨批复用缓冲时必须另加机制（如固定容量环形缓冲），不能把 `reserve` 当复用。

设计意图：批最多等到当前事件循环回调处理完、进入等待之前发出。因此未满批的延迟上界约是一个事件循环轮次，
而不是一个固定定时器周期或客户端下一个请求。**前提**：flush 事件不被更高优先级事件长期压制；接入方
必须核对事件优先级（`event_priority_set`），并在持续负载下测 `pending_` 驻留时间与批填充分布，超过
上限则调整优先级或调高 flush 事件优先级，或判定该负载不适用并把 batch 降为 1；如另行引入独立兜底定时器，须同步修改
flush event 契约、门禁项与 §10 可复用要点。libevent 的实际调度未在素材中实测，见"边界"。

## 4. 批构造与响应分发

`SendBatch`（client.cpp:149-163）：

```
calls.size() == 1 -> SendOne（单条退化，不构造批）
否则：为每条 call 依次 MergeFrom 到同一 RedisRequest，
      并按同序收集 callbacks；NewCallback(OnRedisBatchResponse)
```

顺序是双重的：请求按入队顺序 `MergeFrom`（client.cpp:157-160），callbacks 按同一循环顺序入 vector，
所以 backend 按序返回的 reply i 就属于 callbacks[i]。

响应侧 `OnRedisBatchResponse`（client.cpp:58-75）分三步：

1. `controller.Failed()`：批内**全部** callbacks 收到同一个 `RedisExecErr`（client.cpp:60-65）。
2. `reply_size() != callbacks.size()`：全部 callbacks 收到 `unexpected batched response size`
   （client.cpp:66-71），宁可整批失败也不做错位分发。
3. 长度匹配：`callbacks[i](OK, response, i)`——同一个 response 对象 + index，调用方按 index 取自己的 reply
   （client.cpp:72-74）。

单发路径 `OnRedisResponse` 给 index 0（client.cpp:42-49），因此调用方可以只写一套回调代码，
用 index 区分"批里的第几条"和"单发"。

## 5. 错误传播

| 失败点 | 行为 | 调用方看到的 |
|---|---|---|
| callback 为空 | 直接返回错误，不入队 | 同步 error |
| `channel_.Init` 失败 | `Init` 返回 -1（client.cpp:90-93） | 启动失败，不进入运行期 |
| `event_new` 失败 | `Init` 返回 -1（client.cpp:97-102） | 启动失败，需显式报错而非静默单发 |
| 批 RPC 失败 | 整批 callbacks 都收到 error | 与本批规模无关的单条错误 |
| reply 数不匹配 | 整批 callbacks 都收到 error | 可定位为批协议异常 |
| 单条命令的业务错误 | 本实现不逐条判定；response 原样交给对应 index 的调用方 | 由调用方按 index 检查 |

注意最后一行：批处理把"通道级失败"放大成整批失败，但"命令级错误"仍留在 response 里由调用方判定。
接入方必须在回调里检查自己 index 对应的 reply，不能只看 `Status::OK()`。

## 6. 生命周期

- `flush_event_` 在 `Init` 中创建，在析构里 `event_free`（client.cpp:79-81）；批处理路径不会泄漏 event。
  析构前必须停止接收并排空 `pending_`（flush 或逐条返回明确失败并触发回调）；否则未满批已接收请求会因
  `event_free` 静默丢失、没有 completion 回调。用“未满批停机”用例覆盖这条路径。
- 每个批的上下文对象（`AsyncRedisBatch`）在回调开头由 `unique_ptr` 接管（client.cpp:58-59），
  无论成功失败都会释放；单发路径同理（client.cpp:42-43）。
- `Init` 的失败路径（channel 或 event 创建失败）必须让上层启动失败，不能降级成"静默单发"——
  否则配置了 batch 却没生效，观测上会被误读为"批处理无收益"。

## 7. 线程模型

`client.cpp` 全文没有 mutex / atomic / 线程投递；`RequestAsync` 直接读写 `pending_` 并调用
`event_active`。由此推断其线程约束：**RequestAsync 必须在 event_base 所属 worker 线程上调用**。
跨线程调用的后果不是"慢"，而是数据竞争和 flush 时机失效。

落地检查：把 `RequestAsync` 的全部调用点列出来，确认都在 worker 的事件回调上下文内；若存在跨线程
来源（如后台线程回调），必须投递回 worker 或补锁，并重新论证第 3 节的"本轮末尾"语义。

## 8. 顺序语义

| 场景 | 是否保序 | 依据 |
|---|---|---|
| 同一 worker、同一批内的单命令 | 保持入队顺序 | MergeFrom 追加 + reply index 对应（client.cpp:157-160, 72-74） |
| 同一 worker、跨批的单命令 | 依赖两次 RPC 的发送/完成顺序 | 两次独立 `CallMethod`；连接语义见下 |
| 多命令请求（直发）vs 未 flush 的积压 | **不保证** | 直发路径立刻 `SendOne`，越过 pending（client.cpp:122-124） |
| 跨 worker 的请求 | 不保证 | worker 之间本就没有共享队列 |

第二条与第四条在批处理前就存在（每个 worker 独立发 RPC），批处理没有恶化它们；只有第三条是批处理引入的
新次序变化，接入方必须对"同一连接内顺序敏感"的命令做结论。`proxy.conf:125` 的
`storage-rpc-connection-type pooled` 意味着跨 RPC 可能走不同连接，跨批顺序更没有保证；
`config.cc:144` 的默认值是 `single`。两种模式下的实际完成顺序均未在素材中验证。

## 9. 配置装配

| 项 | 值 | 证据 |
|---|---|---|
| 字段名 | `storage-rpc-batch-size` | config.cc:140 |
| 默认值 | 1（关闭） | config.cc:140 第二个参数 |
| 范围 | 1-64 | config.cc:140 第三/第四参数 |
| 可运行时修改 | 否，readonly=true | config.cc:140 第二个参数；config.cc:788 拒绝 |
| 示例实配 | 8 | proxy.conf:126 |
| 相关超时 | 默认 1000 ms | config.cc:138 |
| 相关重试 | 默认 3 次 | config.cc:139 |
| 连接类型 | 示例为 pooled，默认 single | proxy.conf:125；config.cc:144 |

素材没有给出 `config.cc` 字段到 `BrpcClient::Init(..., batch_size, event_base)` 的装配代码，
这一段映射需要在目标仓库中确认后再写进门禁。

## 10. 可复用要点

1. 批处理单位选 worker，不选全局队列：省锁，也天然对齐事件循环。
2. 入批判据要显式：单命令入批，多命令整体直发，单条退化。
3. flush 用"满批立即 + 非持久事件兜底"，不引入定时器，延迟上界是一个循环轮次。
4. 激活只在空->非空时做一次，别让每个请求都碰事件 API。
5. 响应必须按 index 分发，长度不匹配时整批失败。
6. 通道失败整批广播，命令级错误留给调用方按 index 判定。
7. 关闭开关做成配置值为 1 的天然路径，而不是另加分支。
8. 无锁实现必须把线程归属写成契约并在代码评审时核对。
