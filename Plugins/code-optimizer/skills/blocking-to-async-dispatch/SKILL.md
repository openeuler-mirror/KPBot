---
name: blocking-to-async-dispatch
description: >
  工作场景：把"事件循环线程同步等待后端 RPC"（brpc `Channel::CallMethod` 后停在 `bthread_id_join`）
  改造为生命周期安全的原生异步派发，且不改协议与同连接顺序语义。
  适用于：event worker 被同步 RPC 占满、off-CPU 采样以睡眠为主、加 worker/线程/实例都不能消除同步等待、
  把旁路流量挪到空闲核只缩小 CPU gap；或评审已有异步派发改造的设计约束与测试覆盖。
  覆盖：问题取证、三方案选型判据（原生异步/独立同步线程池/同连接多 RPC）、四层落地结构
  （完成队列+eventfd、owned client+typed async dispatcher、server 命令桥接、worker/connection 状态机）、
  测试矩阵（同连接顺序/在途断开/超时错误/停机/ASAN-LSan）、测量门禁（旧阻塞栈消失、吞吐不倒退、错误为 0）、风险与回退。
  不适用：只做请求批处理合并（`rpc-request-batching`，本批其他 PR 待合入）、只复用完成队列交接子技术
  （`cross-thread-completion-handoff`，本批其他 PR 待合入）、代码生成线程模型（codegen-interface-threading）、
  或没有同步等待证据的猜测式改造。
---

# blocking-to-async-dispatch

## 定位

本 skill 是**同步阻塞 RPC 调用改造为异步派发的设计约束与测试矩阵**：RPC 在途期间 worker 继续服务其他连接，完成消息回到连接所属的 event loop 再改连接状态。交付物是改造流程 + 判据表 + 测试矩阵 + 验收口径，不含可执行脚本；改造落地在目标仓库源码与测试中完成。方法论与具体仓库解耦，案例取自 C++ 微服务 proxy，换栈时替换取证符号与命令即可。

改造后的请求路径（案例）：

```text
client → proxy event worker 解析命令
       → 异步提交 BRPC（回调只写完成记录）
       → worker 立即返回事件循环，服务其他连接
       → BRPC 完成线程向 worker 完成队列投递（value-only + eventfd 唤醒）
       → 原 event worker 取出完成记录，校验 fd + connection id
       → 生成与同步路径相同的 RESP 回复，继续该连接队列
```

四条边界由此确定：**谁提交谁收尾**（连接状态只由原 worker 改）、**完成记录不带指针**（只带 fd/id/status/reply）、**每连接一个在途**（顺序语义与背压的支点）、**同步接口保留**（回归对照与回退面）。

## 何时使用

命中任意两条以上再进入本流程：

- 事件线程在同步 RPC 入口 `Channel::CallMethod` 之后停在 `bthread_id_join`（或等价的 join 等待）；
- off-CPU / switch-out 采样显示 worker 与 RPC 线程大部分离核时间在睡眠，进程不忙但利用率上不去；
- 增加 worker、RPC 线程或实例数只改变调度特征，不消除同步等待；
- 把旁路流量（RPS/压测客户端）挪到空闲核只缩小"进程 CPU vs 核心 CPU"的 gap，proxy 自身等待不变；
- 需要在不改命令语义、同连接顺序与关闭/超时行为的前提下，让 worker 在 RPC 在途期间继续服务其他连接。

## 不适用

- **只做请求合并/批处理**：目标是多 RPC 合成一次往返，不改变"谁来等" → 属 `rpc-request-batching`（请求批处理，本批其他 PR 待合入；未合入时按"worker 本地积攒请求、满批立即发、未满批在事件循环末尾 flush"要点自行实施），本流程不设计批处理。
- **只复用完成队列交接子技术**：已有异步调用，只缺"回调线程安全地把控制权交回 event loop" → 属 `cross-thread-completion-handoff`（完成队列交接，本批其他 PR 待合入；未合入时按"eventfd 唤醒 + 值语义完成记录 + 空→非空才通知"要点自行实施）；它是本流程 S4 的第 1 层，单用即可，不必启动整体改造。
- **代码生成器的线程模型**（sync/async stub 生成、接口描述层的线程语义）→ 属 codegen-interface-threading，与本流程无关。
- **没有同步等待证据**、仅凭"异步通常更快"就开工：S1 未过不得进入 S2。
- **无法把连接状态收敛到单一事件线程**的栈：改造会退化成锁重构，风险与收益不匹配。

## 输入

- 同步阻塞调用栈证据：on-CPU 栈 + off-CPU/switch-out 栈（带采样核与时窗）。
- 事件循环与连接归属边界：谁拥有 `Connection`、`bufferevent`、连接请求队列。
- 后端 RPC 客户端现状：是否已有独占 channel、同步接口、响应解析函数、错误文本来源。
- 项目既有验收口径：利用率/吞吐/错误数、压测拓扑与绑核配置、正式轮次。
- 可构建环境：C++17 + brpc + libevent + eventfd，能跑单元/集成测试与 sanitizer 构建。

## 流程

### S1 取证：确认同步等待在关键路径（门禁 G1）

1. perf 采 on-CPU 栈；perf/bpftrace 采 switch-out（off-CPU）栈，采样器固定到专用核。
2. 反证：加 worker/RPC 线程/实例、挪走旁路流量，观察同步等待是否随之消失。
3. 记录命令、时窗、栈证据文件路径与反证结论。

**G1 通过条件**：on-CPU 或 switch-out 栈中可 grep 到同步等待链（案例符号：`brpc::Channel::CallMethod`、`bthread_id_join`），且反证显示增加并行度不能消除等待。栈里找不到等待链、或等待链不在 worker 线程上时，退回取证。

### S2 选型：三方案按判据取舍（门禁 G2）

| 方案 | 成立条件 | 代价 | 结论 |
|---|---|---|---|
| 原生异步 BRPC | 能拿到异步完成回调；连接状态可收敛到单事件线程；不需响应重排 | 回调生命周期、完成队列、连接状态机 | 采用 |
| 独立同步 RPC 线程池 | 只需快速止血或低风险兼容 | `bthread_id_join` 仍在；多一层线程池、队列与上下文切换 | 回退/兼容方案，不作根因修复 |
| 同连接多 RPC + 响应重排 | 单连接并发是瓶颈且连接数不可增 | 需重排响应，可能改变有依赖命令顺序 | 第一版不采用；并发度先用多客户端连接补 |

**G2 通过条件**：产出带"成立条件 + 代价 + 结论"的选型表；选原生异步时须同时满足"回调不碰连接状态"与"同连接顺序可保"，任一不满足则改选线程池或先做状态机重构。

### S3 冻结语义契约（门禁 G3）

列出"不变清单"：命令返回、错误文本、RESP 包装、超时、同连接执行与响应顺序、连接关闭语义、背压方式（读事件暂停 + socket 缓冲，不做无界缓存）。同时列"不做"清单：不改命令协议、不加只服务压测的语义分支、不用忙等制造利用率。

**G3 通过条件**：不变清单每项至少绑定一条测试用例（映射见 R3）；无测试覆盖的项不得进入 S4。

### S4 分层落地：自底向上四层（门禁 G4）

1. **完成队列（worker 级）**：value-only 完成记录（fd、connection id、status、reply）；eventfd 唤醒（`EFD_NONBLOCK|EFD_CLOEXEC` + `EV_READ|EV_PERSIST`），不轮询；`Post` 在 `Stop` 后返回失败；`Drain` 读到 `EAGAIN` 后换出队列、在不持锁下回调；`Stop` 幂等，析构释放 event 并关闭 fd。
2. **owned client + typed async dispatcher**：客户端独占 channel；异步调用在堆上持有 request/controller/response/回调，回调只执行一次并随后释放；同步接口保留作回归对照；异步接口与同步共用请求构造、flags 与响应解析；请求构造失败不回调。
3. **server 命令桥接**：`!OK` 返回表示永不回调，`OK` 表示恰好回调一次；案例覆盖 15 个 proxy 命令（get/set/mget/mset/del/hget/hmget/hset/hmset/hgetall/lindex/lset/zadd/zrangebyscore/zrem）；未支持命令走既有 unknown 分支、不发 RPC。
4. **worker/connection 状态机**：每连接最多 1 个在途；成功提交后置 pending 并暂停该连接读事件，已解析未执行命令留在连接队列；完成回原 worker 处理并继续队列；fd + connection id 双重校验，失配直接丢弃；回调只捕获生命周期安全句柄 + fd + id，禁止捕获 `Connection*`/`Worker*`/`Server*`/`bufferevent*`；停机顺序为"先停完成队列接收，再退出 event loop"。

**G4 通过条件**：每层有独立测试；grep 回调闭包无裸指针捕获；`Post`-`Stop` 竞态有用例；停机路径覆盖"存在在途 RPC"。

### S5 测试矩阵闭环（门禁 G5）

按 R3 执行，六类至少各一条：同连接流水线顺序、在途断开、后端超时/错误语义、停机安全、ASAN/LSan、全量回归。

**G5 通过条件**：矩阵每行都有可复现命令与断言；全绿；失败项先定性再继续，不得跳过或用重试掩盖。

### S6 测量与验收（门禁 G6）

1. **旧阻塞栈消失**：on-CPU 与 switch-out 两路证据都不再出现同步等待链（只消一路不算）。
2. **吞吐不倒退**：同拓扑、同配置、同 workload 对比改造前基线；错误数为 0，无新 ERROR/FATAL。
3. **利用率口径**：沿用项目既有验收口径；案例为 CPU 32-47 平均利用率 ≥90.0%（拓扑/配置/轮次条件见 R4），并保留逐核低于 80% 连续 3 样本的诊断。目标核上非目标进程 >10% 即暂停并汇报；采样器固定到专用核。

**G6 通过条件**：三项同时成立；任一不成立按 R4 诊断顺序定位，禁止改门禁值迁就结果。

### S7 风险与回退（门禁 G7）

- 生命周期/竞态：完成记录可能迟到，靠 fd + id 双校验丢弃，绝不访问旧 `Connection*`；队列销毁时未处理记录一并丢弃。
- 回调线程边界：回调只允许写完成队列并唤醒；禁止读连接、写 bufferevent、在热路径输出逐请求日志。
- 超时与取消：超时/失败沿用同步路径错误文本与 RESP 包装，随后继续连接状态机。
- 回退：保留同步接口与对照路径；需要快速止血时回退到"独立同步线程池"或原同步路径，回退不得改语义。

**G7 通过条件**：四类风险各有对应测试或代码门禁；回退路径已在代码中保留且可构建。

## 门禁 checklist（交付前逐条勾）

- [ ] G1：栈证据中 grep 得到同步等待链，且"加并行度/挪旁路流量"的反证结论已落盘
- [ ] G2：选型表三项齐全；选原生异步时"回调不碰连接状态 + 同连接顺序可保"两条均成立
- [ ] G3：语义不变清单每项都有测试 ID；"不做"清单已写出（协议/压测专用分支/忙等）
- [ ] G4：四层各有独立测试；`grep` 回调闭包无 `Connection*`/`Worker*`/`Server*`/`bufferevent*` 捕获
- [ ] G4：`Post` 在 `Stop` 后返回失败、`Stop` 幂等、`Drain` 不持锁回调，三者均有测试
- [ ] G5：测试矩阵六类各至少一条，全部有命令 + 断言，全绿
- [ ] G6：on-CPU 与 switch-out 两路证据都不见同步等待链（switch-out 须先断言每个 event worker TID 的样本数 >0，0 样本不得放行）；吞吐与改造前基线对比不倒退；错误数为 0
- [ ] G6：利用率口径与项目既有口径一致，目标核无 >10% 的非目标进程，采样器不在目标核上
- [ ] G7：四类风险（生命周期/回调边界/超时取消/回退）各有测试或代码门禁
- [ ] 产物：取证记录、映射表、分层改动清单、测试结果、测量报告、未闭环清单齐全

## 产物

1. 取证记录：命令、时窗、栈证据文件、反证结论。
2. 语义不变清单 × 测试映射表。
3. 分层改动清单：每层文件/职责/G4 结果。
4. 测试矩阵结果：命令、退出码、失败项与定性。
5. 测量报告：拓扑与绑核、配置、轮次、吞吐、p50/p95/p99/p99.9、proxy/datanode CPU、目标核逐核与均值、错误数、栈证据路径。
6. 风险与回退说明、未闭环清单（只写"边界/待验证"，不写成能力承诺）。

## 证据边界与限制

- 数字与命令来自 XBase proxy 标定案例：brpc Redis protocol + libevent + eventfd、C++17、8/8 拓扑、目标核 CPU 32-47、采样核 CPU 289。换环境必须重新标定，案例数值不是收益承诺。
- resources 中没有改造后的正式压测吞吐/延迟数字，也没有"利用率达标"的完成证据；90.0% 是设计验收口径，不是已验证结果。
- 命令集 15 条、端口、线程数、超时值均属案例参数，不是通用常量。
- "同步等待表现为 `bthread_id_join`"是案例观测；其他框架用各自的 join 等待符号替换。
- 读事件恢复的实现细节（`bufferevent_enable` 与 `bufferevent_trigger` 的分工）在案例两份材料间表述不完全一致，落地以目标仓真实调用链为准。
- 案例中批处理（batch_size）与异步派发共存，两者语义门禁不同；批处理的合并/重试/响应下标映射不属本 skill，见 `rpc-request-batching`（本批其他 PR 待合入）。

## 参考

正文以 `R1–R4` 简称下列四篇：R1 问题机制与方案判据、R2 落地结构、R3 测试矩阵、R4 测量验收。

- [references/01-problem-and-solution.md](references/01-problem-and-solution.md)：问题机制、证据四件套、三方案判据与误判反例。
- [references/02-implementation-structure.md](references/02-implementation-structure.md)：四层结构、完成队列契约、生命周期安全、状态机与停机顺序。
- [references/03-test-matrix.md](references/03-test-matrix.md)：测试矩阵（顺序/在途断开/错误超时/停机/sanitizer）与可复现断言。
- [references/04-measurement-and-acceptance.md](references/04-measurement-and-acceptance.md)：栈消失取证、吞吐非回归、利用率与干扰门禁、诊断顺序、数字链。
- 相邻 skill 分工：`cross-thread-completion-handoff`（完成队列交接，本批其他 PR 待合入）覆盖 S4 第 1 层；`rpc-request-batching`（请求批处理，本批其他 PR 待合入）覆盖请求合并与批量回调；codegen-interface-threading（已存在）覆盖代码生成线程模型。
