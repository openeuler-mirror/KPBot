# attach 窗口协议：机制、契约与操作判据

本文是 `perf-attach-window-isolation` 的实现细节层：解释窗口为什么能成立、被测程序侧
必须满足什么契约、操作侧按什么判据执行。标定案例的代码在
标定项目的接口基准源码（bench_kvrocks_evbuffer_drain.c）（下称 bench.c），设计与计划分别在
标定项目记录《2026-07-14-evbuffer-drain-aarch64-compact-reference-chain-design.md》、
标定项目实验计划《2026-07-14-evbuffer-drain-aarch64-compact-reference-chain.md》（下称 design、plan）。

## 1. 要解决的问题

perf 只能从 attach 那一刻开始采，已经跑完的准备阶段无法事后剔除。标定案例的 bench.c
头注释把目标写得很直接：profile 模式 "prepares all chains before perf starts sampling"
（bench.c 第 4 行），并明确 "The duration limit is disabled in this mode."（第 5–6 行）。
也就是说：**准备阶段必须发生在 perf 开始采样之前，窗口边界必须比准备阶段更晚。**

没有阶段标记消费方时，常见两条错路：

1. 直接对已经在跑的进程 `perf record -p`：准备阶段已经过去，窗口起点只能靠延时或人眼，
   采到什么算什么；
2. 先 attach 再让程序开始：准备阶段（分配、预热、建工作集）的样本全部进入 perf.data，
   与主循环样本混在一起。

本协议用第三种：程序在"准备完成、计时未开始"处自冻结，perf 在冻结期间 attach。
窗口边界由信号（SIGSTOP/SIGCONT）保证，不依赖时间戳猜测。

## 2. 时序与每一步的理由

| 步 | 动作 | 为什么必须这样 | 素材依据 |
|---|---|---|---|
| 1 | 预分配完整工作集 | 让准备阶段在冻结前全部结束；恢复后工作集不再增长 | bench.c 第 202–208 行（`prepare_buffer` 在 `run_profile` 之前）、第 129–135 行（主循环） |
| 2 | 打印标记并 flush | 操作侧需要拿到真实 pid，且不能因缓冲看不到标记 | bench.c 第 121–122 行 |
| 3 | `raise(SIGSTOP)` 自冻结 | 进程不运行即不产生样本；准备阶段到此为止 | bench.c 第 123–126 行 |
| 4 | 外部 `perf record -p` | 在冻结期间 attach，准备阶段样本为零 | bench.c 第 13 行（用法注释） |
| 5 | 确认 attached 后才恢复 | 未 attach 就恢复，窗口前段采样缺失 | bench.c 第 15–16 行 |
| 6 | `kill -CONT` 恢复 | 计时从恢复后第一行开始 | bench.c 第 128 行（`raise` 返回后才读起始时间戳） |
| 7 | 主循环执行到进程退出 | perf 随被测进程退出而结束并落盘 | bench.c 第 18 行 |
| 8 | 读报告 | `perf report` / `perf annotate` | bench.c 第 18–19 行 |

顺序不可交换：先 attach 再准备 = 污染；未 attach 就恢复 = 窗口漏采。

## 3. 被测程序侧契约

### 3.1 预分配与时长限制

- profile 模式把目标时长置 0（bench.c 第 184 行 `target_usec = profile ? 0 : duration * 1000000L`），
  所以"按时间自动停"不再生效，工作量必须用 `-n` 显式给足；`-p` 且 `ops <= 0` 直接
  usage 退出（bench.c 第 173–180 行）。
- 预分配必须发生在 perf attach 之前（bench.c 第 193–208 行：`prepare_buffer(buf, chunk, 0, ops)`
  之后才进入 `run_profile`）。
- `-n` 不能随意放大：头注释要求按可用内存选择（bench.c 第 5–6 行 "It preallocates the
  complete -n workload, so choose -n with available memory in mind."）。

### 3.2 标记

- 格式：`profile_ready pid=<pid>`（bench.c 第 121 行），输出到 **stderr** 并紧跟
  `fflush(stderr)`（第 122 行）。
- 渠道以程序实现为准：标定案例走 stderr，不要默认按 stdout 去读；操作说明里写清渠道，
  消费方（人或脚本）按同一渠道解析。
- pid 必须是真正被采样的进程。案例用 `getpid()`；如果外面套了 wrapper、shell 函数或
  `sudo`，标记里的 pid 才是目标，不要用 `$!` 或进程名反查猜。
- 行尾必须有换行：操作侧按行识别，缺换行会被当成后续输出的前缀。
- 多进程/多线程负载：案例是单线程微基准，未标定；线程语义与 pid 选择需要在目标环境
  重新确认（见"边界"）。

### 3.3 自冻结

- 用 `raise(SIGSTOP)`（bench.c 第 123 行），失败时 `perror` 并返回错误（第 124–126 行）。
- 选 `SIGSTOP` 而不是 `SIGTSTP`：`SIGSTOP` 不可捕获、不可忽略，停止整个进程，
  不会被程序自己的信号处理打扰。
- 冻结期间内存保持映射（工作集没有被释放），这是"恢复后不必重新建工作集"的前提；
  页驻留与 cache/TLB 状态受系统压力影响，见"边界"。

### 3.4 计时起点

- 起始时间戳必须在 `raise(SIGSTOP)` 返回之后读（bench.c 第 128 行），结束时间戳在主循环
  之后（第 136 行），`elapsed_usec` 折算后输出（第 263–264 行）。
- 这保证冻结时长与 attach 时长都不进入 `ns_per_op`。

### 3.5 超时与清理（素材实现的缺口，必须由操作侧补）

- 素材实现**没有** `alarm()`/超时/自动清理：一旦 perf 起不来或操作者离开，进程会一直停在
  STOP 状态。这是缺口，不是可选项。
- 操作侧必须：记录 pid → 等待 attach 设超时 → 超时/失败时先 `kill -CONT <pid>` 再按需
  `kill -TERM`/`-KILL` → 确认没有残留 STOP 进程。
- 程序侧可选增强：超时后放弃等待、继续执行或退出；但这会改变窗口语义，采用时必须在
  操作说明里写明"超时后主循环是否被计时"，本 skill 不把它当默认契约。

### 3.6 perf 退出等待与采样边界

- perf 随被测进程退出而结束（bench.c 第 18 行），操作侧要等 perf 退出后再读报告。
- 本协议只把 attach 前的准备阶段排除在采样窗口外；计时结束后的结果输出与工作集释放仍会被采样。
  短循环时这会稀释/扭曲主循环热点，报告必须标注；需要严格窗口时，在计时结束后立即向 perf 发
  `SIGINT`（`kill -INT <perf_pid>`）停止采样，或按计时长度限制 record 时长，并在报告里写明剔除口径。
- 不要在被测进程退出前随意 Ctrl-C 截断 perf（除非明确只要一段），否则尾部落盘与完整性都要
  额外核对；至少确认 perf.data 存在且非空。

## 4. 操作侧流程与判据

### 4.1 终端 1：启动被测程序

```sh
./build/bin/bench_kvrocks_evbuffer_drain -p -n 1000000   # 示例见 bench.c 第 9 行
# 等待标记行：profile_ready pid=<pid>
```

### 4.2 终端 2：attach（后台起 perf，避免前台阻塞）

```sh
# 前置：标记行先于 raise(SIGSTOP) 打印，必须等目标真正进入 T 再起 perf（加超时）。
for i in $(seq 1 50); do
  [ "$(ps -o stat= -p "$pid")" = T ] && break
  sleep 0.1
done
[ "$(ps -o stat= -p "$pid")" = T ] || { echo "target $pid not stopped"; kill -CONT "$pid" 2>/dev/null; exit 1; }

# 后台起 perf 并记录 PID；前台运行会让 shell 等 perf，而 perf 在等 SIGSTOP 的目标，形成互等。
perf record -g -p "$pid" -o perf.data & perf_pid=$!

# 等待 perf.data 创建且非空、perf 仍存活；目标冻结期间 perf.data 不会持续增长。
for i in $(seq 1 100); do
  [ -s perf.data ] && kill -0 "$perf_pid" 2>/dev/null && break
  sleep 0.1
done

kill -CONT "$pid"          # 确认后从当前 shell 或第三个 shell 恢复
wait "$perf_pid"           # 等 perf 随被测进程退出后读报告
```

attach 确认判据（按可靠性排序，文本不写死，随 perf 版本变化）：

1. perf 自己的 attach/采样启动提示（具体措辞不固定，不要按固定字符串 grep）；
2. perf 进程在运行，且 perf.data 已创建且非空（含启动元数据）；冻结期间不会持续增长，
   “观察增长”只能作为 CONT 之后的健康检查；
3. 目标处于 `T` 且 perf 存活只是环境检查，不足以证明 attach 完成；应结合 1/2 判断，
   拿不准时不要恢复，先查 perf 输出与 perf.data 状态。

`perf record -p` 对处于 STOP 状态的进程 attach 是案例协议本身的要求（bench.c 第 8–16 行
的用法注释），不需要先让进程跑起来。

### 4.3 恢复

```sh
kill -CONT <pid>
```

- 只发给目标 pid。不要用 `kill -CONT 0`（当前进程组）或 `kill -CONT -<pgid>`
  （整个进程组）：会连带恢复/影响同组的 shell 或其他进程。
- 恢复后终端 1 继续运行，最终输出 `bench=… ns_per_op=…`；perf 随进程退出结束。

### 4.4 进程组、作业控制与信号注意

- 推荐两个独立终端/会话：一个跑被测程序，一个起 perf 并执行 CONT。
- 标记先于 `raise(SIGSTOP)` 打印：两者之间存在竞态，若操作侧看到标记立刻起 perf 并很快发 CONT，
  可能出现 CONT 先于 STOP、目标随后冻结却没人恢复的情况。必须先确认目标进入 `T`（带超时）
  再起 perf；若等不到 `T`，先发 `CONT` 再清理，不能盲目等待。
- 标记在 stderr；若把被测程序放后台且仍写 tty，可能触发作业控制的 `SIGTTOU`/`SIGTTIN`。
  规避：把输出重定向到文件，或用 `setsid` 让它脱离终端作业控制。
- 同一 shell 前台运行也可以：SIGSTOP 后 shell 收回提示符，进程成为 stopped 作业，
  CONT 从另一终端发。但在窗口期间保持终端不关闭，避免 SIGHUP 清理掉被测进程。
- 容器/pid namespace：perf 与目标必须处于同一 pid 视角；案例未涉及，标为待验证。

## 5. 错误路径

| 现象 | 根因 | 处理 |
|---|---|---|
| 看不到 `profile_ready` 行 | 标记渠道不对（stdout 被缓冲）、没 flush、没传 `-p` | 对照契约检查渠道/flush；确认 `-p` 已传 |
| `-p is supported only on Linux` | 在非 Linux 构建上用了 `-p` | 该路径仅 Linux 可用（bench.c 第 174–180 行） |
| `-p` 后直接 usage 退出 | 缺工作量（`ops <= 0`） | profile 模式必须显式给 `-n`（bench.c 第 173–180 行） |
| perf 报权限/attach 失败 | perf 权限策略或 uid 不匹配 | 先解决权限；失败后必须 CONT 或终止冻结进程，不能留在 T |
| `kill -CONT` 后无样本 | 未 attach 就恢复、窗口太短、perf 提前退出 | 重跑并闭合 attach 判据；检查 perf.data 与样本数 |
| 报告符号错位/无符号 | build id 与被采样二进制/库不匹配 | 用运行时的二进制与共享库，核对 build id（plan Task 3 Step 4） |
| 目标进程长期处于 T | 没等到 attach、没人发 CONT、没有超时 | 按 3.5 清理；补超时 |
