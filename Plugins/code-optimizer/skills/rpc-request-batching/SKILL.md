---
name: rpc-request-batching
description: >
  工作场景：worker 本地 RPC 请求批处理——当 worker 每处理一个请求就打一次异步 storage RPC、
  后端支持 pipeline、单条命令可以原样直发时，在 worker 内积攒请求，满批立即发、未满批在本轮
  事件循环末尾 flush，批响应按 index 分发给各请求。
  适用于：proxy/网关每请求一次 RPC 往返、想压低每请求固定开销、需要为 batch 大小（1/8/16）做
  选型、需要判断批处理是否破坏顺序语义或错误传播。
  触发词：RPC 批处理、batch size、worker-local batch、storage-rpc-batch-size、brpc pipeline、
  proxy 饱和、批内超时、批响应分发。
  不适用反例：DPDK/转发面的收发包批处理（不同层，见 dpdk-optimization）；后端不支持 pipeline；
  只有同步 RPC 通路、没有异步回调；纯本地计算热点；需要改协议或服务端批接口才能批。
---

# worker 本地 RPC 请求批处理与批大小选型

## 定位

本 skill 是知识型方法，回答五个问题：**该不该批、在哪一层批、怎么批、batch 多大、怎么上线与回退**。
标定案例是 XBase/kvrocks proxy→datanode 的 worker-local batch：proxy 的每个 worker 在本地把 storage RPC
攒起来，满批立即发，未满批在事件循环本轮末尾 flush，一次 RPC 携带多条命令。

它只覆盖**客户端 worker 内的请求合并**这一层，不覆盖服务端批接口、协议改造，也不覆盖转发面（收发包）批处理。

## 何时使用

四个条件同时满足才进入本方法（缺一条就停在"不适用"）：

1. **每请求一次异步 RPC**：worker 处理一个 client 命令就打一次 storage RPC，且是异步回调形态。
   同步 RPC 会阻塞 worker，批处理无从谈起。
2. **后端支持 pipeline**：一条 RPC 可以携带多条命令，响应按命令顺序返回（brpc Redis protocol 满足）。
3. **单条命令能原样直发**：进入批处理的每条命令不依赖同一 client 请求内的其他命令，合并不会改变语义。
4. **worker 有独立事件循环**：worker 线程拥有自己的 event_base，能把"本轮末尾"作为 flush 触发点。

一个实录信号：4-12 基线（Proxy 4 核、Datanode 12 核）Proxy CPU 97-98% 饱和、Datanode 77-80%，说明瓶颈在
proxy 侧而不是后端算力，这种形态值得先试 worker-local batch 来摊薄每请求的 RPC 次数。

命中以下说法时优先读本 skill：RPC 批量发送、batch 大小怎么定、worker 内攒批、`storage-rpc-batch-size`、
proxy 每次请求打一条 RPC、批内超时。

## 不适用

- **转发面/收发包批处理**：DPDK 类 burst/poll 在数据面，与本 skill 的"worker 内 RPC 合并"不同层；
  该方向看 `dpdk-optimization`。
- **后端不支持 pipeline**：一条 RPC 只能带一条命令时批处理无处落地，应转向连接复用、减少往返次数。
- **只有同步 RPC**：先改异步，否则批处理只是把多个请求的等待串成一个阻塞。
- **纯本地计算热点**：没有 RPC 往返可摊薄，批处理不产生收益。
- **需要协议/服务端改造才能批**：本 skill 只做客户端 worker 内合并，服务端批接口另立任务。
- **与 `kv-service-performance-optimization`（同批另一 PR，当前 master 未合入）的分工**：该服务域 playbook 规划引用本方法；本 skill 维护批处理机制与判据，不承载其
  服务域端到端编排，也不在其内重复实现细节。

## 输入

| 输入 | 要拿到什么 |
|---|---|
| 代码入口 | worker 把 client 命令转成 storage RPC 的函数；BrpcClient 的 `Init` / `RequestAsync` 调用链 |
| 事件循环归属 | worker 与 event_base 的绑定；RequestAsync 的调用线程 |
| 配置定义 | batch size 字段名、默认值、范围、是否可运行时修改，以及示例 conf 中的实配值 |
| 负载与拓扑 | profile（如 `4-12 2 64 4 4 8 4`）、各组件 commit、backend（TCP/UDS）、formal 轮操作数 |
| 语义约束 | 命令是否幂等、同一 key 的跨请求顺序要求、多命令请求占比 |

## 流程

### 1. 适用性预检

逐条核对"何时使用"的四个条件，任一不满足就输出"不适用"并给替代方向，不进入实现。再确认语义面：
拿不到"哪些命令顺序敏感"的答案时，默认按顺序敏感处理（见门禁中"顺序敏感路径"一条）。

### 2. 定入批边界

实现里同时保留两条"不进批"路径，它们是语义保护而不是性能优化：

- **多命令请求直发**：`command_size() != 1` 的请求不进 pending，立即单发（`brpc_client.cpp:122`）。
  这类请求整体是一条 RPC，不能被拆开合并。
- **单条退化**：flush 时只剩 1 条调用，不构造批请求，退化为单发（`brpc_client.cpp:150-153`）。

只有 `command_size() == 1` 的请求进入 pending；batch size 为 1 时不创建 flush event、所有请求直发
（`brpc_client.cpp:96-103`），这同时就是关闭开关。

### 3. 实现 flush 三件套

1. **满批立即发**：入队后 `pending_.size() == batch_size_` 立即 `FlushPending()`，不等事件循环
   （`brpc_client.cpp:128`）。
2. **未满批用非触发 event**：`event_new(event_base, -1, 0, FlushBatch, this)`——无 fd、无超时、无
   EV_PERSIST，只能由 `event_active` 驱动（`brpc_client.cpp:97`）。积压从 0 变 1 时
   `event_active(flush_event_, EV_TIMEOUT, 0)`，只激活一次（`brpc_client.cpp:126`），避免每请求重复激活。
3. **取空再发**：`swap` 出 pending 后立刻 `reserve(batch_size_)`，空 pending 直接返回，不发空批
   （`brpc_client.cpp:134-140`）。

设计意图：批最多等到当前事件循环回调处理完、进入等待之前发出，延迟上界是一个事件循环轮次，而不是固定定时器。

### 4. 批响应按 index 分发

`SendBatch` 用 `MergeFrom` 把各请求按入队顺序拼成一条 RPC，并保留同序 callbacks
（`brpc_client.cpp:155-160`）。回调按 index 分发：

- 成功且 `reply_size() == callbacks.size()`：`callbacks[i](OK, response, i)`（`brpc_client.cpp:66-74`）。
- `controller.Failed()`：批内全部回调收到同一个 error（`brpc_client.cpp:60-65`）。
- reply 数不匹配：全部回调收到 `unexpected batched response size`（`brpc_client.cpp:66-71`）。
- 单发路径返回 index 0（`brpc_client.cpp:48`），两条路径的调用方可以共用代码。

### 5. 守住线程归属

`pending_` 与 `flush_event_` 没有加锁（`brpc_client.cpp` 全文无 mutex），因此 `RequestAsync` 必须由
event_base 所属 worker 线程调用；跨线程调用会让"本轮末尾 flush"失效并引入竞态。确需跨线程投递时，
要么把请求投递回 worker，要么加锁并重新论证 flush 时机。

### 6. 批大小选型

候选取 1/8/16（1 即关闭批处理）。标定案例记录 batch=8 为 153,012.822 ops/s，batch=16 为 147,331.821 ops/s
（低 3.71%，按两条记录相除计算），因此保留 8。batch=1 点没有同条件记录，不能据此宣称批处理收益。

选型判据、条件台账与复测协议见 [references/batch-size-selection.md](references/batch-size-selection.md)；
"尾延迟/批内头部阻塞"只是未验证假设，不能写成结论。

### 7. 配置、上线与回退

- 字段：`storage-rpc-batch-size`，范围 1-64、默认 1（`config.cc:140`）；关闭 = 设为 1。
- 实配：示例 proxy.conf 为 8（`proxy.conf:126`）。
- 生效方式：该字段 readonly（`config.cc:140` 第二个参数为 true，`config.cc:788` 对 readonly 字段拒绝
  CONFIG SET），改值需改配置文件并重启；回退同样走"设 1 + 重启"。
- 超时与重试：`storage-rpc-timeout-ms` 默认 1000（`config.cc:138`）、`storage-rpc-max-retry` 默认 3
  （`config.cc:139`）对整批生效，上线前按批评估（见坑清单）。

## 门禁 checklist（逐条可机械核对）

- [ ] batch size 为 1 时 `flush_event_ == nullptr`，所有请求走单发路径（关闭可用）
- [ ] `command_size() != 1` 的请求不进入 pending，直接单发
- [ ] flush 时 `calls.size() == 1` 退化为单发，不构造单条批
- [ ] 满批判定是 `pending_.size() == batch_size_`，命中即 flush，不等事件
- [ ] flush event 无 fd、无 EV_PERSIST、无超时，只由 `event_active` 驱动
- [ ] `event_active` 只在 pending 由空变非空时调用一次
- [ ] 空 pending 的 flush 直接返回，不发空 RPC
- [ ] 满载（几乎每轮满批）与空载（单请求也要 flush）两种负载都验证过：满载不重复激活、空载不产生额外空批
- [ ] 批内单条命令失败用例：能定位到对应 index，其余请求的结果不被误报
- [ ] `reply_size() != callbacks.size()` 时全部回调收到错误，不越界、不静默丢弃
- [ ] `controller.Failed()` 时批内全部回调收到错误
- [ ] 成功回调携带 index，调用方能按 index 取到自己的 reply
- [ ] RequestAsync 只在 event_base 所属 worker 线程调用（或已有锁/投递方案）
- [ ] 顺序敏感路径已识别：多命令请求直发会越过尚未 flush 的积压；门禁必须覆盖“旁路”和“跨批”场景，
      顺序敏感路径走统一有序路径或等待前序 RPC 完成，并有业务结论
- [ ] 配置范围 1-64、默认 1 与代码一致；回退路径（设 1 + 重启）已演练
- [ ] 上线观测用 formal 轮（500 万操作、valid=true、≥3 轮且方向一致），吞吐与基线同条件对比

## 产物

1. **实现变更清单**：入批判据、flush 触发、批响应分发、错误传播四处改动及对应文件行。
2. **配置变更**：`storage-rpc-batch-size=<选中值>` 与依据、回退值 1、生效方式（重启）。
3. **选型记录**：候选点（1/8/16）、实测值、保留值、条件台账（拓扑/profile/commit/backend/轮数/操作数）。
4. **门禁结果**：上面 checklist 的勾选结果 + 未验证项清单（机制假设、跨批顺序、重试语义）。
5. **观测证据**：formal 轮吞吐、valid/错误率、Profile/SPE 路径；条件与基线逐项对齐。

## 证据边界与限制

- 本 skill 引用的 batch 吞吐数字来自同一条标定记录：profile `4-12 2 64 4 4 8 4`、XBase `592df06`、brpc `0d0863d`、
  benchmark `ed45584`、UDS backend、单机 1 Proxy + 1 Datanode、formal 轮 500 万操作且 `valid=true`。
  换 commit、换拓扑、换 TCP/UDS 都要重测，数字不是收益承诺。
- batch=1 没有同条件实测记录：不能给出"批处理相对不批"的收益百分比，只能比较 8 与 16 两点。
- batch=16 低于 8 的机制解释（尾延迟、批内头部阻塞、队列等待）是未验证假设；素材没有尾延迟分解。
- 未覆盖：多 datanode/分布式路由、按权重/按 key 的批、批内部分成功与逐条重试、跨批顺序保证。
- 素材未提供 `brpc_client.h`：`pending_`/`flush_event_` 的声明与是否存在其他同步手段无法直接核对；
  "无锁、单线程归属"是从 `.cpp` 无 mutex 的代码形态推断，落地前要打开头文件复核。
- "本轮末尾 flush"是设计意图：libevent 对同一轮内激活事件的实际调度未在素材中实测，建议在目标版本上
  打点统计 pending 停留时间后再承诺延迟上界。
- 超时/重试对整批生效的语义（尤其 brpc 对多命令 Redis 请求的重试粒度）未在素材中验证，上线前单独确认。

## 参考

- [references/design-and-implementation.md](references/design-and-implementation.md)：入批、flush、分发、
  错误传播的代码走读与可复用要点。
- [references/batch-size-selection.md](references/batch-size-selection.md)：1/8/16 扫描、条件台账、数字链、
  选型判据与复测协议。
- [references/pitfalls-and-gates.md](references/pitfalls-and-gates.md)：批内超时、事件循环交互、批过大反噬、
  顺序插队、错误传播、配置生效等坑与门禁判定。
- 相邻：`dpdk-optimization`（转发面批处理，不同层）；`kv-service-performance-optimization`（同批另一 PR，
  当前未合入；规划引用本方法，不重复实现）。
