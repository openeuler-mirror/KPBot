# 批大小选型：1/8/16 扫描、条件台账与复测协议

本文件回答"batch 多大"：记录标定案例的 1/8/16 三点扫描、把每个数字钉在条件上、给出选型判据与
复测方法，并列出不能从这批数据里得出的结论。

行号/节号说明：`CONFIG_RECORD.md:N`、`proxy.conf:N` 指标定案例的素材摘录，完整登记见标定项目记录（素材未随仓分发）；
引用数字时必须连同 §3 的条件台账一起抄走。

## 1. 结论

| 候选 | 状态 | 吞吐 | 处置 |
|---|---|---|---|
| 1 | **无同条件记录** | — | 默认值（关闭批处理）；要量化 on/off 收益必须补测 |
| 8 | 记录在案 | 153,012.822 ops/s | 保留 |
| 16 | 记录在案 | 147,331.821 ops/s | 比 8 低 3.71%，淘汰 |

结论：标定环境下保留 batch=8。不是"越大越好"——本案例中 16 已经比 8 低。
（3.71% 由两条记录值相除计算，不是独立测量值。）

## 2. 数字链

| 量 | 值 | 出处 |
|---|---|---|
| batch=8 formal 吞吐 | 153,012.822 ops/s | `CONFIG_RECORD.md:133`（§2026-07-30 Proxy worker-local batch） |
| batch=16 formal 吞吐 | 147,331.821 ops/s | `CONFIG_RECORD.md:135`（同节） |
| 每轮操作数 | 500 万操作 | `CONFIG_RECORD.md:133` |
| 正确性 | 全部操作成功且 `valid=true` | `CONFIG_RECORD.md:133` |
| batch=16 相对 8 | −3.71%（计算值） | 147,331.821 / 153,012.822 = 0.96287 |

同轮的 Proxy 瓶颈画像（只描述当时状态，不能当作批处理收益归因）：

- 全态 IPC `1.263`，Backend Bound `71.228%`，Memory Bound `72.497%`；内核态 Memory Bound `78.749%`
  高于用户态 `65.824%`（`CONFIG_RECORD.md:143`）。
- SPE 中 worker 与 brpc worker 分别占 LLC-miss 样本 `62.36%` 与 `31.63%`，热点集中在前端 TCP/epoll
  与 `copy_to_user`（`CONFIG_RECORD.md:145`）。
- c2c 的 `343,311` 个 LLC-miss 样本中 `87.8%` 为远端 cache hit，未发现占主导的单一共享 cacheline
  （`CONFIG_RECORD.md:145`）。

这些画像说明当时 proxy 侧的成本集中在内核/内存路径，方向与"减少每请求 RPC 次数"一致；但素材没有
batch=1 对照，因此**不能**据此给出批处理的收益百分比。

## 3. 条件台账

引用这些数字时必须同时抄走以下条件，缺一项就不可比：

| 条件 | 值 | 出处 |
|---|---|---|
| 拓扑 profile | `4-12 2 64 4 4 8 4`（SPLIT JVMs THREADS PROXY_W PROXY_BRPC CORE DN_BRPC） | `CONFIG_RECORD.md:120-124` |
| Proxy | 4 核（32-35），`workers 4`，`proxy-brpc-num-threads 4` | `CONFIG_RECORD.md:43-55` |
| Datanode | 12 核（36-47），`core-threads 8`，`datanode-brpc-num-threads 4` | `CONFIG_RECORD.md:43-57` |
| YCSB | JVM × threads = 2 × 64 | `CONFIG_RECORD.md:57` |
| XBase commit | `592df06` | `CONFIG_RECORD.md:128` |
| benchmark commit | `ed45584` | `CONFIG_RECORD.md:129` |
| brpc commit | `0d0863d` | `CONFIG_RECORD.md:130` |
| backend | UDS `unix:/tmp/xbase-datanode.sock` | `CONFIG_RECORD.md:131` |
| batch size | 8（对照点改 16） | `CONFIG_RECORD.md:132` |
| 负载 | formal 轮，500 万操作 | `CONFIG_RECORD.md:133` |

上面线程/并发与 CPU 分配取自同 profile（`4-12`）的组件表（`CONFIG_RECORD.md:31-36,43-57`）；
那两张表所在的实验 commit 与本台账不同，只借配置值，不借吞吐数字。

注意：示例 `configs/proxy.conf` 里 batch size 也是 8（`proxy.conf:126`），但它的 override 段给出的是
`workers 6`、`proxy-brpc-num-threads 6`、`datanode-brpc-num-threads 10`、`core-threads 16`
（`proxy.conf:139,149,831,836-837`），与上面 4-12 台账不是同一份配置快照。**不要把 proxy.conf 的形态
和 4-12 的吞吐数字混着引用。**

## 4. 为什么 16 反噬：三个未验证假设

素材只给出"16 比 8 低"，没有给出原因。以下都是**待验证假设**，写报告时必须标注：

| 假设 | 机制 | 要成立需要什么证据 |
|---|---|---|
| H1 尾延迟拖累 | 批越大，批内最慢命令决定整批返回；在固定并发下表现为吞吐下降 | 同一配置下 READ/UPDATE p99 随 batch 变化的数据（素材未提供） |
| H2 队列等待 | 未满批要等事件循环轮次；批越大，凑满概率越低，等待机会成本越高 | pending 驻留时间/批填充分布打点 |
| H3 放大单次失败 | 一个慢或失败的批会一次性连累批内所有请求，重试/超时代价被放大 | 错误率与超时计数按 batch 分层（素材未提供） |

没有上述证据时，只能写"16 在本条件下低于 8，原因待查"。

## 5. 选型判据

| 判据 | 往小走 | 往大走 |
|---|---|---|
| 尾延迟目标 | p99 敏感（读延迟外露）| 只关心吞吐 |
| 超时预算 | 单命令超时预算紧，整批共用一个 timeout | 后端单命令快且稳定 |
| 批请求体积 | 单请求字节数接近 RPC 上限或网络 MTU 敏感 | 命令小、均匀 |
| 并发/队列深度 | worker 少、队列浅，凑满慢 | 高并发稳态，几乎每轮都满批 |
| 后端能力 | datanode 侧单连接处理能力弱 | backend 能消化大 pipeline |
| 观测差异 | 候选差异小于轮间波动 | 差异明显大于轮间波动 |

判据的用法：先在 4-8 附近取一点，再向 16 验证是否反噬；一旦更大值低于前一点，就停在前一点，
不要继续加。每次只改 batch 一个变量。

## 6. 复测协议

1. **固定条件**：profile、各组件 commit、backend、连接类型、超时/重试全部固定并记录在案。
2. **单变量**：只改 `storage-rpc-batch-size`；改完必须重启（readonly 字段，见 `config.cc:788`）。
3. **正式轮**：每点跑 formal 轮（500 万操作），要求全部操作成功且 `valid=true`；不采监控数据的轮次
   与采 Profile 的轮次分开，避免采样开销污染吞吐。
4. **轮数与噪声**：同机同拓扑的 formal 轮历史离散度可作标尺——5 轮 CV 为 `0.208%` / `0.278%`
   （`CONFIG_RECORD.md:108-111`）；2026-07-28 两轮同配置 TCP 相差 `1.55%`（`CONFIG_RECORD.md:90`）。
   因此单轮不足以判定 batch 差异，至少 3 轮且方向一致；候选间差异小于轮间波动时视为无差异，取更保守
   （更小）的 batch。
5. **同时段**：不同点尽量在同一时间窗内交错跑，避免温漂/邻居负载被误读成 batch 效应。
6. **记录**：每个点记下吞吐、轮数、valid、错误率、所用 profile 与 commit；没有记录的点不许进入结论表。

## 7. 决策记录模板

```
候选:           1 / 8 / 16
选定:           8
吞吐:           8 -> 153,012.822 ops/s; 16 -> 147,331.821 ops/s (差 -3.71%)
条件:           profile 4-12 2 64 4 4 8 4; XBase 592df06; brpc 0d0863d;
                benchmark ed45584; UDS; formal 500 万操作; valid=true
未覆盖:         batch=1 无同条件实测；16 反噬机制未验证
回退:           storage-rpc-batch-size 1 + 重启
```

## 8. 不要做的事

- 不要用 8 与 16 的差推"批处理相对不批"的收益：缺少 batch=1 对照。
- 不要把 4-12 的吞吐与别的 profile/commit 的吞吐相减当收益。
- 不要把"16 更低"解释成确定机制；H1/H2/H3 都还没有证据。
- 不要只跑一轮就下结论：同配置轮间差可达 1.55%。
- 不要用 profiler 在线的轮次产出的吞吐当正式数字。
