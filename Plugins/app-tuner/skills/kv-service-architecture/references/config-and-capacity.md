# 配置元组、参数归属与容量配比

本文件回答“测试配置怎么写、每个参数属于哪一层、标定用了什么配比、数字链如何演进”。
只描述结构与归属，不展开部署步骤（部署与配置生成归 `kv-service-build-deployment`）；
所有吞吐数字绑定具体 commit 与轮次，不可跨轮拼接。

## 1. 配置元组格式

benchmark 脚本用一行 7 个字段描述一轮测试：

```
SPLIT JVMS THREADS PROXY_W PROXY_BRPC CORE DN_BRPC
```

对应 `split jvms threads proxy_workers proxy_brpc_threads datanode_core_threads
datanode_brpc_threads`。`SPLIT` 是 `X-Y` 形式的核数切分：X 给 proxy、Y 给 datanode，
两者在固定的 CPU 32-47 上分配。脚本支持 `2-14`、`3-13`、`4-12`、`5-11`、`6-10`、
`8-8`、`10-6` 共 7 种切分。

`BASELINE_PROFILE` 环境变量可整行覆盖配置，例如 4-12 的写法是
`"4-12 2 64 4 4 8 4"`。`default.env` 属脚本的环境变量层，本轮素材未记录其键值，
落地前以目标仓库与构建部署 skill 为准（**待验证**）。

## 2. proxy.conf 与 datanode.conf 关键项

| 配置项 | 归属 | 作用 | 标定取值（4-12） |
| --- | --- | --- | --- |
| `bind` | datanode | 监听 endpoint，决定 datanode 对外是 TCP 还是 `unix:` | `127.0.0.1` 或 `unix:/tmp/xbase-datanode.sock` |
| `port` | 两个角色 | 监听/连接端口 | proxy 7666，datanode 7667（阶段 1） |
| `workers` | proxy | event worker 数 = 前端并行度 | 4 |
| `proxy-brpc-num-threads` | proxy | brpc bthread worker 数 = 后端传输并行度 | 4 |
| `storage-backend-addrs` | proxy | 指向 datanode 的 endpoint，TCP 或 `unix:` 前缀 | 与 datanode `bind` 成对 |
| `core-threads` | datanode | 命令执行线程数 | 8 |
| `datanode-brpc-num-threads` | datanode | datanode 侧 brpc 线程数 | 4 |
| `dir` | datanode | 数据目录（标定放在独立数据盘挂载点） | `/nosql-data/xbase-data` |
| `storage-rpc-batch-size` | proxy | worker 内 storage RPC 合并条数 | 8 |

线程数的归属要点：

- `workers` 与 `proxy-brpc-num-threads` 是**两个独立维度**：前者决定前端连接并行度，
  后者决定后端传输并行度；两者之和构成 proxy 的活跃线程数。
- `core-threads` 决定 datanode 执行命令的并行度，`datanode-brpc-num-threads` 决定其
  接收 RPC 的并行度；它们与 RocksDB 后台线程互不相同。
- `proxy-brpc-num-threads` 与 `datanode-brpc-num-threads` 通过 `bthread_setconcurrency()` 生效
  （`main.cc:40-49` 按角色选择配置项）；`core-threads` 控制命令执行线程，不走该调用。

## 3. 传输方式：TCP 与 UDS 必须成对

传输由**两份配置共同决定**，XBase 代码不区分 TCP 与 UDS：

- datanode 的 `bind` 决定监听 endpoint；
- proxy 的 `storage-backend-addrs` 决定连接 endpoint；
- 两者必须一致，只改一端会连不上（这是最常见的配置坑）。

默认使用 TCP：

```
bind 127.0.0.1
storage-backend-addrs 127.0.0.1:7667
```

需要 UDS 时两端同时改为：

```
bind unix:/tmp/xbase-datanode.sock
storage-backend-addrs unix:/tmp/xbase-datanode.sock
```

切换后应分别 grep 两处 endpoint 确认，并检查结果目录里的 `proxy.conf`/`datanode.conf`
记录的是当轮实际值。该实现每次只监听 `bind` 指定的一个 endpoint；UDS listener 在正常
停止时清理 socket 文件。历史版本曾恢复“TCP/UDS 双 listener”（记录于 07-28），与
“只监听一个 endpoint”的记录存在时序不一致，落地前以目标版本源码与实测确认
（**待验证**，详见 `tradeoffs-and-pitfalls.md`）。

## 4. 标定配比（条件绑定）

下表 CPU 数按**逻辑 CPU（SMT 线程）**计：XBase 固定 CPU 32-47 共 16 个逻辑 CPU = 8 个物理核；
6-10 与 4-12 合计都是 16 个逻辑 CPU，换算物理核需除以 SMT2。

| 项 | 6-10（16 个逻辑 CPU 基线） | 4-12（CPU split 目标配比） |
| --- | --- | --- |
| proxy CPU / 核数 | 32-37 / 6 | 32-35 / 4 |
| datanode CPU / 核数 | 38-47 / 10 | 36-47 / 12 |
| `workers` / `proxy-brpc-num-threads` | 32 / 16 | 4 / 4 |
| `core-threads` / `datanode-brpc-num-threads` | 8 / 4 | 8 / 4 |
| YCSB JVM × threads | 2 × 64 | 2 × 64 |
| 标定吞吐 | 119,271 ops/s，CPU 93.85% | 123,466 ops/s，Proxy 逐核利用率 97–98%（另一路/另一轮采集，不与标定轮 idle 5% 并列），Datanode 77–80% |

工作负载 profile（仅配置，非结果）：workloada `6-10 2 64 32 16 8 4`；workloadc
`8-8 2 256 64 32 8 8`；workloadg `10-6 2 256 64 32 6 6`。

6-10 是“16 个逻辑 CPU 基线”，4-12 是“CPU split 目标配比”（这里“优化目标”只指配比调整，不表示已含后续代码优化）：proxy 从 6 个逻辑 CPU 降到 4 个，datanode 从 10 个
升到 12 个，proxy 线程数同步从 32/16 收到 4/4。这个调整本身是一次架构取舍：在固定
16 个逻辑 CPU（8 个物理核）内重新分配两角色的 CPU 数，并让 proxy 线程数与 4 个逻辑 CPU 匹配——32 worker + 16 brpc 在
6 个逻辑 CPU 上等于人为制造大量线程抢 6 个逻辑 CPU。

## 5. 数字链（每行绑定 commit 与轮次）

| 时间/版本 | 配置 | 吞吐 (ops/s) | 关键条件 |
| --- | --- | ---: | --- |
| 07-25 基线段 | 6-10 / 4-12 | 119,271（6-10）/ 123,466（4-12） | 6-10 为 16 个逻辑 CPU 基线；4-12 为 CPU split 目标配比，相对 B1/A4/C1 代码优化为优化前基线（123,466 即该基线） |
| +B1（`b641956`） | 4-12 | 126,457 | 消除 epoll_ctl，+1.1%（分母 125,116；同目录 123,466 口径下 +2.42%） |
| +A4（`dd98bea`） | 4-12 | 141,603 | UDS 替代 loopback TCP，+13.2% 累计 |
| +C1/C2/C3（`edd8f775`） | 4-12 | 142,090 | 累计 +13.6%，CPU 87.7% |
| 07-28 TCP/UDS 复测 | 4-12 | TCP 130,452.933 / UDS 141,924.496 / TCP 128,465.353 | 两轮 TCP 平均 129,459.143，UDS +9.63%；两轮 TCP 相差 1.55% |
| 07-30 UDS 稳定基线 | 4-12 | 145,830.072（`adfafa1`）/ 146,339.222（`a05b791`） | 各 5 轮，CV 0.208% / 0.278%，差值 +0.349% 视为持平 |
| 07-30 worker-local batch | 4-12 | 153,012.822（batch=8） | batch=16 降至 147,331.821 |
| 08-04 brpc 稳定提交 | 4-12 | 153,240.276 / 184,284.661 / 196,560.420 | 对应 brpc `0d0863d6` / `88f83e99` / `da5844b5`；后者相对 `88f83e99` +6.6613% |
| 08-04 全量重编译冒烟 | 4-12 | 195,917.088 | XBase `592df063` + brpc `da5844b5` |

> 累计百分比（+1.1%/+13.2%/+13.6%）的分母是素材中 125,116 ops/s；同一 profile 目录另记为 123,466（见 §5 存疑项）。按 123,466 折算分别为 +2.42%/+14.69%/+15.08%，引用时必须带分母来源。

用法要点：

- 119K→197K 是**不同 commit、不同轮次**的累积结果，不是一次 A/B；引用提升幅度必须带
  起点与终点版本。
- 07-28 的 TCP/UDS 复测是同一 commit（`5fc162c`）下的三轮 formal，主要结论是 UDS 相对
  同轮 TCP 平均 +9.63%，以及 TCP 轮间波动 1.55%。
- 07-30 的 145,830 与 146,339 是五轮平均，用于判断“优化是否可采纳”，不是新基线。
- 同一 07-25 profile 目录在素材 `CONFIG_RECORD.md` 记为 123,466、在素材
  `proxy-bottleneck-analysis.md` 记为 125,116——两处口径冲突，按存疑项处理（素材未随仓分发）。
- 延迟只记录过 p99：07-28 READ 4,559/4,563/4,647 µs、UPDATE 4,515/4,519/4,623 µs。

## 6. 实例数、数据规模与缓存

- 拓扑：单机、1 proxy + 1 datanode（08-04 记录明确）；多实例/多 datanode 不是标定前提。
- 数据：`recordcount` 与 `operationcount` 均为 5,000,000；workloada 为 50% READ /
  50% UPDATE；每轮 formal 5M 操作。
- 缓存：测试配置含 4 GiB RocksDB block cache 与约 2 GiB XBase cache；HGETALL 缓存的收益
  主要来自跳过 datanode 命令执行与 RESP 重编码，而不是规避磁盘读（profiling 中磁盘读取
  很低）。该缓存只验证单 datanode 的 HGETALL/HMSET 路径。
- UDS 路径：`unix:/tmp/xbase-datanode.sock`；TCP 路径：`127.0.0.1:7667`。
- 连接数：素材只记录 YCSB 2 JVM × 64 线程与“每连接最多 1 个在途 RPC”，实际并发连接数
  未记录（**待验证**）；引用容量结论时不要自行推算连接数。

## 7. 通用配比方法（不是规格）

1. 先定 CPU split：proxy 少核、datanode 多核；标定从 6-10 走到 4-12。
2. 线程数匹配核数：`workers` 与 `proxy-brpc-num-threads` 之和不要显著超过 proxy 核数。
3. datanode 侧 `core-threads` 与 `datanode-brpc-num-threads` 保持“执行多、传输少”的关系。
4. 传输方式与实例数联动：UDS 只在同机成立；默认仍用 TCP，除非已确认两端配置成对。
5. 每轮只改一个变量，保留同口径基线；配置改动必须记录到结果目录的配置文件快照。
