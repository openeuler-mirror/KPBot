# 双角色部署与运行：配置、绑核、就绪、启停、连接方式

本文件回答“proxy/datanode 怎么配、端口目录怎么排、怎么绑核、怎么判断真的起来了、
启停脚本的判据、TCP 与 UDS 怎么切”。实测条件：aarch64 单机、CPU 32-47、NUMA node 0、
一 proxy 一 datanode，端口 7666/7667。

## 1. 拓扑与启动顺序

- 一个 `kvrocks-proxy` + 一个 `kvrocks-datanode`，各自独立配置、PID、日志、CPU affinity。
- proxy 监听客户端端口 `${PROXY_PORT}`，通过 `storage-backend-addrs` 连接本机 datanode；
  datanode 监听 `${DATANODE_PORT}`（或其 UDS 路径）。客户端只连 proxy。
- **启动顺序固定为 datanode → proxy，停止顺序相反**；不运行 `kvrocks-all`。
- 启动前判定：两个端点空闲、数据目录存在且路径合法、无存活 PID 或占用中的旧进程。

## 2. 目录规划

| 用途 | 路径（实测） | 约束 |
| --- | --- | --- |
| 工作根 | `${BENCH_ROOT}` | 配置/运行/日志/脚本都放这里 |
| 运行目录 | `${BENCH_ROOT}/runtime/<split>/` | 按 split 隔离；每次启动复制本轮实际配置与此轮 console 日志 |
| PID 文件 | `runtime/proxy/kvrocks-proxy.pid`、`runtime/datanode/kvrocks-datanode.pid` | 两角色独立 |
| proxy 日志 | `logs/proxy/` | `log-dir` 与 console 重定向都落这里 |
| datanode 日志 | `logs/datanode/` | 同上 |
| proxy `dir` | `runtime/proxy` | 即便无数据落盘也需可写目录 |
| datanode `dir` | `${DATA_MOUNT}/xbase-data-<workload>` | 只放数据；启动前要求路径形如 `xbase-data-workloada/workloadg` |

运行时还会写 `runtime/active-split.txt`、`runtime/active-data-dir.txt`，`status` 依赖它们；不要手工伪造，改状态走启停脚本。

## 3. 配置键与硬约束

两份配置由同一份 `kvrocks.conf` 复制后精确覆盖，同名活动键只允许出现一次。

| 键 | 角色 | 实测值/要求 | 备注 |
| --- | --- | --- | --- |
| `bind` | 两份 | `127.0.0.1`（或 `unix:<path>`） | 决定监听 endpoint；未给且无 `unixsocket` 时默认 127.0.0.1 |
| `port` | 两份 | proxy 7666 / datanode 7667 | 取值 1 到 `PORT_LIMIT`（端口上限常量） |
| `workers` | 两份 | 模板初值 proxy 6 / datanode 16 | 取值 1–256，默认 8 |
| `daemonize` | 两份 | `no` | 由 nohup 托管，不自己 daemon |
| `dir` | 两份 | proxy `runtime/proxy`；datanode 数据目录 | 目录不存在会被创建 |
| `log-dir` | 两份 | 角色各自的 `logs/` | 为空时回退到 `dir` |
| `pidfile` | 两份 | 角色各自 `.pid` | 为空时回退到 `dir/kvrocks.pid` |
| `storage-backend-addrs` | proxy | `127.0.0.1:7667` 或 `unix:<path>` | **proxy 模式必填**，缺失直接启动失败 |
| `proxy-brpc-num-threads` | proxy | 初值 6 | 只能 0 或 ≥4 |
| `datanode-brpc-num-threads` | datanode | stage1 生成值 10、模板现为 4 | 只能 0 或 ≥4 |
| `core-threads` | datanode | stage1 生成值 10、模板现为 8 | 0 = 按核数自动；取值 0–256 |

模板文件末尾是 `XBASE STAGE 1 OVERRIDES` 段：stage1 生成值为 proxy workers 6 / proxy-brpc 6 /
datanode-brpc 10 / core 10，当前模板里 datanode 两项已被后续轮次改成 4 / 8。**模板值不是运行值**：
起服务时由 profile 元组经 `set_config_key` 重写 `workers`、`proxy-brpc-num-threads`、
`datanode-brpc-num-threads`、`core-threads`，并把改写后的副本放到 `runtime/<split>/`。判断本轮实际值只看副本，不看模板。
profile 元组字段与 `start` 形参位的对应关系素材未给调用方，执行前按实际调用脚本核对（待验证）。

## 4. 配置改写纪律

- `set_config_key` 的做法：删掉同名行 → 追加新行 → 校验该键计数恰为 1 且值等于目标；不满足即失败。
- 由此推论：手工编辑配置后必须重新 `grep -c '^<key> '` 校验唯一性，重复键会随解析顺序产生“看起来生效、实际不是”的假象。
- 模板里会残留角色专属键（例如 proxy 文件里仍有 `datanode-brpc-num-threads`、datanode 文件里仍有
  `storage-backend-addrs`）。这是同一模板拷贝的产物，不生效但会误导；不要据此判断角色配置，
  只看启动命令实际引用的副本与对应角色的键。
- 改完配置必须重新走一次启动就绪校验，不允许“只改文件 + 重启进程”就算完成。

## 5. CPU split 与 NUMA 绑核

CPU 总范围 `${XBASE_CPUS}=32-47`，按 split 切给两角色（实测映射表）：

| split | proxy CPU | datanode CPU |
| --- | --- | --- |
| `6-10` | 32-37 | 38-47 |
| `8-8` | 32-39 | 40-47 |
| `10-6` | 32-41 | 42-47 |
| `5-11` | 32-36 | 37-47 |
| `4-12` | 32-35 | 36-47 |
| `3-13` | 32-34 | 35-47 |
| `2-14` | 32-33 | 34-47 |

- 绑定命令：`numactl --physcpubind=<角色CPU> --membind=0 <二进制> -c <配置>`。
- 要求：两角色 CPU 不重叠；`Cpus_allowed_list` 必须**精确**等于规划范围（不能是超集）；
  `/proc/<pid>/numa_maps` 每一条映射的 NUMA policy 都必须是 `bind:0`（比只看 `Mems_allowed_list` 更严）。
- 绑核失败常见原因：CPU 号超出机器实际范围、`numactl` 未安装、同范围内已有其他进程、
  以及启动命令漏了 `numactl` 直接跑二进制。

## 6. 就绪判据（必须同时满足）

等待窗口 30 次 × 1 秒；任一条件不满足就失败停手，不进入下一步。

1. pidfile 非空。
2. PID 存活（`kill -0`）。
3. `/proc/<pid>/exe` 解析后等于预期二进制（`readlink -f`）；若带 ` (deleted)` 后缀，说明磁盘文件已被替换/删除，
   直接判为未就绪（不能剥掉后缀放行）；必要时比对运行映像与预期文件的 `stat -c '%d:%i'` 设备号/inode。
4. `Cpus_allowed_list` 精确等于该角色规划范围。
5. `/proc/<pid>/numa_maps` 每一条映射的 NUMA policy 都是 `bind:0`。
6. 端点由该 PID 监听：TCP 用 `ss -H -ltnp "sport = :<port>"` 匹配 `pid=<pid>,`；
   UDS 用 `ss -H -xlpn` 同时匹配 socket 路径与 `pid=<pid>,`。

端点是否空闲的判据：TCP 端 `ss -H -ltn "sport = :<port>"` 无输出；UDS 端 `ss -H -xln` 中
无该路径的记录。启动前顺带把 nofile 软限抬到 `${NOFILE_LIMIT}=65536`（当前值更低时才抬）。

## 7. 启停与状态契约

| 入口 | 行为 |
| --- | --- |
| `start` | 校验数据目录（形如 `/nosql-data/xbase-data-<workloada\|workloadg>`、存在、canonical）→ 先 stop 清理 → 检查两端点空闲 → 复制并改写配置 → 启动 datanode → 就绪 → 启动 proxy → 就绪 → 写 active-split/active-data-dir |
| `stop` | 按 proxy → datanode 顺序；pidfile 缺失视为未运行；PID 不存在则把 pidfile 隔离为 `.stale.<pid>.<纳秒>`；PID 存在但 exe 不符则拒绝操作；发 SIGTERM 后最多等 30 秒，超时结束并报错，**不自动 SIGKILL** |
| `status` | 读 active-split → 逐角色输出 pid、endpoint、CPU 范围、`membind=0`；任一判据失败即非零退出 |
| `smoke-ycsb` | 依次执行 RESP smoke 与三个 YCSB 命令 |
| `collect-env` | 记录 `uname`、`lscpu`、`numactl`、`lsblk`、`findmnt`、`df`、工具链版本与三仓 SHA |

- `start` 必须先 `stop` 再检查端口，避免“旧进程还在、端口没释放”的假失败。
- 停止后如果 PID 仍在，先看日志再决定下一步；不要用 `pkill`/`killall` 一把梭，会误杀同机其他实例。
- `status` 不是“看一眼进程在不在”，它必须同时验 exe、affinity、membind、端点；只看 `ps` 会漏掉绑核错误。
- 预期输出：就绪每角色一行 `role ready: pid=<pid> endpoint=<endpoint> cpus=<CPU> membind=0`，status 每角色一行 `role pid=<pid> endpoint=<endpoint> cpus=<CPU> membind=0`、末行 `active split=<split>`；失败走 stderr 且非零退出。

## 8. TCP 与 UDS 切换

传输方式由**两份配置共同决定**，代码层不区分 TCP/UDS；两者必须一致：

| 方式 | datanode `bind` | proxy `storage-backend-addrs` |
| --- | --- | --- |
| TCP（默认） | `bind 127.0.0.1` + `port 7667` | `storage-backend-addrs 127.0.0.1:7667` |
| UDS | `bind unix:/tmp/xbase-datanode.sock` | `storage-backend-addrs unix:/tmp/xbase-datanode.sock` |

- 切换只改这两行，改完 `grep '^bind ' configs/datanode.conf` 与
  `grep '^storage-backend-addrs ' configs/proxy.conf` 核对两端一致。
- **当前实现每轮只监听 `bind` 指定的一个 endpoint**。已知教训（本项目记录）：试图同时保留两种连接方式，
  结果一端监听、一端连不上，配置来回回退。纪律：一轮只用一种方式；切换后重跑启动就绪与 smoke；
  把本轮实际配置复制进结果目录，避免下轮误用。
- UDS 在正常停止时会清理 socket 文件；异常退出残留的 socket 会让“端口空闲”判断与启动失败，
  先按路径查 `ss -H -xln` 再决定是否清理。
- `bind unix:` 的解析实现不在本 skill 的素材范围内；配置层另有独立 `unixsocket` 键，
  所以切换后必须以实际监听端点验证（见就绪判据第 6 条），不能只看配置行。

## 9. smoke 判据

- RESP smoke（连 `${PROXY_PORT}`）：`PING→PONG`、`SET→OK`、`GET→value`、`DEL→1`，
  再写一个持久键供重启验证；超时、错误响应、意外类型都判失败。
- YCSB redis binding 三连：load、workloada、workloadc，`recordcount=1000`、`operationcount=1000`、
  `threadcount=16`；要求 exit 0、`[OVERALL]` 指标存在、return=ERROR 为 0。
- YCSB 结果**只作 smoke**，不进入性能基线；采集、口径与有效性判定属压测协议类 skill。
- 受控重启：按 PID 停止 → 重新按 datanode→proxy 启动 → 读持久键应返回写入值。

## 10. 常见失败与排查顺序

| 症状 | 首查 | 处置 |
| --- | --- | --- |
| 启动报端口占用 | `ss -H -ltn "sport = :<port>"`、旧 PID | 先停旧实例并等端点释放；不要换端口绕开 |
| 起得来但绑核不对 | `Cpus_allowed_list`、`numa_maps` | 检查 `numactl --physcpubind/--membind` 参数与 CPU 范围 |
| proxy 起来但连不上 datanode | 两份配置的 `bind` 与 `storage-backend-addrs` | 两端必须一致；UDS 还要查 socket 路径与残留 |
| 启动顺序反了 | 日志里的后端连接错误 | 先 datanode 就绪再起 proxy |
| PID 文件在但进程不在 | PID 是否被别的进程复用、exe 是否匹配 | 隔离 stale pidfile；exe 不符拒绝操作 |
| 进程起来后短暂退出 | console 日志、`log-dir` 下日志 | 看配置解析行号报错（配置错误会带行号与键名） |
