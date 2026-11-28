# 杠杆清单与顺序：先改哪个

本文件回答“下一步动哪个杠杆、依据什么判据、什么情况下不要动”。末尾附各杠杆的开关与
回退入口；验收协议与回退步骤见 `acceptance-and-rollback.md`，数字出处见 `evidence-and-vetoes.md`。

## 0. 数字默认条件

除表注另有说明，本文件数字来自同一标定环境：单机 aarch64（素材未记录具体机型）、
proxy 与 datanode 双进程 + YCSB Redis binding；4-12 配置 = Proxy CPU 32-35（4 核）、
Datanode CPU 36-47（12 核），`workers=4`、`proxy-brpc-num-threads=4`、`core-threads=8`、
`datanode-brpc-num-threads=4`，YCSB 2 JVM × 64 线程固定 CPU 96-191；workloada、每轮
500 万操作、formal 轮；版本三元组（服务 / brpc / benchmark）按各表注。单轮数字只代表
该配置形态，不是对目标环境的收益承诺。

## 1. 前置判断：proxy 是否真是瓶颈

先归因、再动手；未确认瓶颈层时不要改 proxy。标定案例的判据（workloada、500 万操作、
4-12 配置、40s 运行、125,116 ops/s）：

| 证据 | 观测 | 含义 |
| --- | --- | --- |
| 逐核 idle | proxy 4 核 idle 约 5%；datanode 12 核 idle 20–24% | proxy 接近打满，datanode 有余量 |
| 进程利用率 | proxy `%CPU=350.11`/400（87.5%），`%system=185.74` 占 53% | 瓶颈在 proxy 内部，且内核态开销为主 |
| 逐核 usr/sys | sys 约 46% > usr 约 41% | 内核网络栈与系统调用是主要去向 |
| 线程 %wait | brpc_wkr 59–68%，worker 约 28% | 4 核跑 8 个活跃线程，调度竞争 |
| 网络 | lo 双向约 195 MB/s、485K pps，平均每 op 约 4 包 | loopback 带宽不是瓶颈 |

若 datanode 先到约 100%、或客户端压力不足（加 JVM 明显提升），先解决那一侧；设计文档
的诊断顺序同样要求先区分“客户端压力不足 / proxy 空闲 / datanode 饱和”，不要用改配比
掩盖根因。

## 2. 默认顺序与依据

```
异步派发 → 完成队列交接 → worker-local 批处理 → accept 轮转 → 消 epoll_ctl → brpc 热路径
```

顺序由“证据强度 × 依赖关系”决定，不是历史实施顺序：标定案例先做的是消 epoll_ctl
（+1.07%），再做 UDS 与 brpc 热路径；异步派发/交接的独立 A/B 只有 +0.35%（见 §3.1）。
每一项单独提交或单独配置项，便于单变量 A/B 与回退。

正交的传输层杠杆：proxy 与 datanode 同机时可用 UDS 替代 loopback TCP（validation
129,202→141,603，+9.6%；formal 复测 141,924.496 vs 两轮 TCP 平均 129,459.143，+9.63%，
而两轮 TCP 本身相差 1.55%）。跨机不可用、默认仍 TCP；UDS 不是单侧开关，切换/回退须
datanode `bind`/`port` 与 proxy `storage-backend-addrs` 两端同时改（见 §5 速查），判据见
`evidence-and-vetoes.md` §1/§3。

## 3. 各杠杆

### 3.1 异步派发（P0，改动面最大）

- **适用判据**：event worker 在同步 `brpc::Channel::CallMethod` 后停在 `bthread_id_join`；
  off-CPU 采样显示 event worker 与 brpc worker 大部分离核时间在睡眠；增加 worker/brpc
  线程或 proxy 实例只改变调度特征、不消除同步等待；把 loopback RPS 移到空闲 CPU 只能
  缩小“进程 CPU 与核心 CPU”的差值，不能解决同步等待。
- **已否决替代**：独立同步 RPC 线程池（`bthread_id_join` 仍在，还多一层线程池、任务队列
  和上下文切换）；同连接多 RPC 并发 + 响应重排（可能改变有依赖命令的执行顺序，YCSB
  可用多连接提供并发，第一版不承担该语义风险）。
- **不适用反例**：proxy 未饱和或瓶颈在 datanode；只有单连接且无并发来源；命令语义对
  跨连接合并敏感（如依赖 key 归属/事务）时不要顺手批量化。
- **观测**：在途 RPC 数；event worker 的 `bthread_id_join` / `CallMethod` 栈从 on-CPU
  与 switch-out 采样中消失；吞吐不倒退、错误数为 0。
- **实测边界**：异步链路上完成队列/handle 结构改造的五轮 formal 为 145,830.072 →
  146,339.222 ops/s（+0.349%，CV 0.208%/0.278%，两组分布仍重叠，判“基本持平”）；
  c2c 中原版 Top100 内 4 条 completion queue 控制块热点（56,730 个 peer 样本）全部消失，
  引用计数类 peer/百万请求下降 45.8%，据此采纳。**素材没有把“异步派发”本身的吞吐增益
  单独隔离出来**，不要写成确定的大幅提升；90% CPU 目标也未在素材中闭环。

### 3.2 完成队列交接（C5）

- **适用判据**：每响应跨线程必经 brpc 回调 → `Post()` → `write(eventfd)` → worker
  `epoll_wait` → `read(eventfd)` → 连接查找 → 写客户端 socket，涉及 2 syscall + 2 mutex；
  140K ops/s 即约 280K 次 eventfd 读写/秒；c2c 中能看到 completion queue 控制块热点。
- **不适用反例**：把 `mutex + deque` 直接换成 MPSC queue 不划算（C5 实测吞吐基本持平、
  queue peer 指标恶化，已否决）；在回调里直接捕获 queue 的 `shared_ptr` 也被否决
  （peer 指标恶化）；交接不是当前热点时（未先做异步派发）改了也测不出效果。
- **分工**：eventfd 唤醒契约、单一所有权、fd + connection_id 双校验等实现细节属相邻
  skill `cross-thread-completion-handoff`（C5，本批其他 PR，待合入），本 skill 不重复；否决数字见
  `evidence-and-vetoes.md` §3。

### 3.3 worker-local 批处理（C6）

- **适用判据**：同一 worker 本地存在可合并的 storage RPC；proxy→datanode 走单连接；
  已异步化（批量在 brpc 客户端侧合并请求、按 `reply_size` 拆分响应）；配置项
  `storage-rpc-batch-size`（1–64，默认 1，proxy 模式生效）。
- **实测**：batch=8 → 153,012.822 ops/s（500 万操作、`valid=true`、UDS、XBase `592df06` /
  brpc `0d0863d`）；batch=16 降至 147,331.821，因此保留 8。
- **不适用反例**：YCSB 同步客户端同一连接只有 1 个 in-flight 命令，单连接没有可批处理的
  原料；跨连接合并成 MGET/MSET 需要 key 语义关联与跨 worker 协调层（A3 评审结论）；
  批大小不是越大越好（16 已退化）。
- **分工**：批大小调参与交接实现见 `rpc-request-batching`（C6，本批其他 PR，待合入）；本 skill 只负责
  “先测 8、16 退化就回 8”的验收口径。

### 3.4 accept 轮转

- **适用判据**：启用 SO_REUSEPORT 时新连接可能由任意 Worker accept，需要按轮转把连接
  分配到各 Worker 的 `event_base`，使连接数与 CPU 负载均匀；若观测到各 worker 连接数或
  逐核 CPU 偏斜，优先检查这条路径。连接建立后由归属线程独占管理，不能迁移。
- **改动**：Worker 静态池 `pool_` + 原子 `next_`，`newTCPConnection` 里
  `target = pool_[next_++ % pool_.size()]`，连接创建到 target 的 `event_base`；
  worker.h +2 行、worker.cc +4 行（另改 3 行）。连接建立后仍由归属线程独占管理。
- **不适用反例**：未启用 SO_REUSEPORT 或只有一个 worker；希望连接建立后跨线程迁移
  （只能选归属，不能迁移）。**素材没有该修复的吞吐数字**，只能作为结构性修复，收益必须
  在目标环境用连接数/逐核 CPU 偏斜实测（见 `evidence-and-vetoes.md` §4）。

### 3.5 消 epoll_ctl（B1，改动最小）

- **适用判据**：syscall 构成中 `epoll_ctl` 占 19%（`writev` 53%、`readv` 17%、
  `epoll_pwait` 7%、`futex` 2%）；`bufferevent_disable/enable` 每个请求两次 epoll_ctl，
  125K ops/s 即约 250K 次/秒；代码中已有 `proxy_command_pending_`，OnRead 入口检查即可
  跳过处理，无需 epoll 操作。
- **实测**：125,116 → 126,457 ops/s（+1.07%）；Worker sys% 35.5→32.5（-3pp）、worker CPU
  57→53、brpc_wkr wait 60→55、proxy idle 5→6.5；perf 中 `epoll_ctl` 0.57→0.28%
  （-51%，仅剩 brpc 侧），`__ep_remove` 0.56% 与 `ep_insert` 0.49% 消失；改动约 2 行。
- **不适用反例**：已异步化且不再依赖 disable/enable 时，代码里已无可消的这对 epoll_ctl；
  level-triggered 下不 disable 会让 OnRead 多进一次入口检查，需要短压确认没有空转放大。

### 3.6 brpc 热路径（单机单连接才成立）

- **适用判据**：单机单连接、brpc 可从本地源码构建；usr 侧有可消除的原子操作/锁
  （IOBuf 引用计数、`StartWrite` CAS、Pipeline mutex）。
- **实测（三个 P0，单变量累计）**：C1 IOBuf movable（1 行）141,555 ops/s，usr 47.8→47.1
  （-0.7pp）；C2 `StartWrite` 单写者快速路径（约 20 行）141,599，usr 47.1→47.7；
  C3 pipeline 64-slot ring（约 40 行）141,639，usr 47.7→47.0（-0.7pp）；累计 142,090 ops/s、
  usr 累计 -0.8pp，结论“生效，体量太小”。后续 brpc 链为 153,240.276 → 184,284.661
  （+20.2586%）→ 196,560.420（+28.2694%），末次相对前次再 +6.6613%。
- **不适用反例**：不能改 brpc 版本（上游/发行版锁定）时只能做应用侧；单写者假设在共享
  socket 场景不成立，C2 快速路径要先确认唯一 writer；改 brpc 后未清理
  `build/_deps/brpc-subbuild` 与 `third_party/toolchain/brpc-build` 会链接旧库。

## 4. 坐标与依赖

- 异步派发是前提：完成队列只有成为热路径后，交接优化才可测；batch 排在异步之后
  （批量合并发生在异步提交路径上）。
- accept 轮转、消 epoll_ctl、brpc 热路径与主链正交，可各自独立 A/B，但仍须一次只变一个。
- 版本边界：brpc 链在一个 brpc 提交上改一处，XBase 侧保持 `592df063`；跨 brpc 上游版本
  不可直接搬运收益数字（见 `evidence-and-vetoes.md` §2 表注）。

## 5. 开关与回退入口（速查）

| 杠杆 | 开关/落地形态 | 回退方式 |
| --- | --- | --- |
| 异步派发 | 源码改造，保留同步 `RequestSync` / `DispatchProxyCommand` 路径 | revert 该提交；用同步路径复测 |
| 交接 | 源码（WorkerCompletionQueue + handle） | revert 提交；queue 恢复单一所有权 |
| batch | `storage-rpc-batch-size`（代码默认 1；已验收配置 8） | 恢复试验前旧值（本案 8），无需重编译；默认 1 仅记录 |
| UDS | datanode `bind`/`port` 与 proxy `storage-backend-addrs=unix:/tmp/xbase-datanode.sock` 两端同时切换 | 两端一起改回 TCP：datanode `bind 127.0.0.1`+`port 7667`、proxy `storage-backend-addrs 127.0.0.1:7667`；重启后 `grep`+`ss -lx` 核对 |
| accept 轮转 | worker 源码 | revert 提交 |
| 消 epoll_ctl | worker/connection 源码 | revert 提交 |
| brpc 热路径 | 本地 brpc 源码 + 重编译 | revert brpc 提交并清理 build 目录重编译 |

具体判定阈值、证据保留与 brpc 重编译校验见 `acceptance-and-rollback.md`。
