# 5 个接口微基准的负载语义与计分口径

本文件回答：每个基准的 op 是什么、负载怎么构造、计时窗口从哪到哪、ns/op 的分母是什么、
哪些开销被算进去了。源码位置按部署后的 libevent 源码树写（`test/bench_kvrocks_*.c`），
行号以标定项目的接口基准源码为准。

## 0. 共同契约

- 二进制名 `bench_kvrocks_<name>`，源码 `test/bench_kvrocks_<name>.c`，CMake target 与文件名同名。
- stdout 只打印一行：`bench=<name> ns_per_op=%.2f\n`（5 个基准一致：add L154-155、readln L149-150、
  drain L263-264、readcb L253-254、writecb L253-255）。错误与用法信息走 stderr，失败退出码 1。
- 计分：`ns_per_op = total_usec * 1000 / done`，`done` 是完成的 op 数；`evutil_gettimeofday`
  只包住计时批次，批次外的准备/释放（建 buffer、填 reference、free buffer）不计时。
- 时长模式：`-d` 秒（`target_usec = duration*1e6`），按批累计，累计到时长后跳出，所以实际 op 数
  会略超时长、且**不打印**；`-n` 是 op 数上限。**两个上限同时生效**：只给 `-n` 而不给 `-d 0` 时，
  仍会在默认时长到达时停止（add L150、readln L145、drain L258、readcb L238-243、writecb L238-243）。
  要跑满固定 op 数必须 `-n N -d 0`。
- 批量粒度：evbuffer_add / readln / drain 每批 4096 个 op（add L24、readln L23、drain L43）；
  bufferevent 两个基准由事件驱动，没有固定批量。计时粒度是 `gettimeofday`（µs 级），
  单批时长被 4096 op 摊薄，不是单 op 计时。
- 参数：add `-n -v -d -h`；readln `-n -d -h`；drain `-n -d -p -h`；readcb `-n -c -v -d -h`；
  writecb `-n -c -v -d -h`。默认值见 §6 速查表。

## 1. evbuffer_add —— RESP 回复片段

- **负载**：每 10 个 op 一轮固定序列（slot = (done+i)%10，add L116-136）：
  3 个 `+OK\r\n`（5 B）、2 个 `$-1\r\n`（5 B）、2 个 `:1\r\n`（4 B）、
  1 个 header `$<value_size>\r\n`、1 个 value（默认 128 B 的 `'x'`）、1 个 `\r\n`（2 B）。
- **口径**：op = 一次 `evbuffer_add(buf, data, len)`；平均 16.9 B/op（推导：
  (3×5 + 2×5 + 2×4 + 6 + 128 + 2) / 10 = 16.9，header 6 B 按 `$128\r\n` 计）。
- **计时**：每批 `evbuffer_new()` 与 value/header 构造在计时外（add L105-110、L86-92），
  只计 L113-144 的 add 循环，`evbuffer_free()` 在计时外（L148）。
- **注意**：每批都从空 buffer 开始（L105），因此结果包含"空缓冲逐次追加到 4096 op"的扩容路径，
  代表不了长期驻留大 buffer 的追加成本。
- **默认**：`-d 3`、`-v 128`、批 4096；`test.sh` 统一传 `-d 3`。

## 2. evbuffer_readln —— 整行与拆分行

- **负载**：8 行一轮。`idx%8 != 7` 时从整行数组取值（readln L51-54）：
  `*2\r\n`、`$3\r\n`、`GET\r\n`、`$16\r\n`、`kvrocks:key:0001\r\n`、`*3\r\n`、`SET\r\n`、`$128\r\n`；
  注意数组有 8 条，但 `idx%8==7` 的槽位被拆分行占用，因此**实际只用到前 7 条**，第 8 条 `$128\r\n`
  不参与轮转。`idx%8 == 7` 时改成**拆分行**：先 `evbuffer_add_reference("+OK\r" | "$-1\r" | ":1000\r" |
  "-ERR busy\r")`，再单独 `"\n"`，让 CRLF 跨链（L55-66）。即 7/8 整行、1/8 跨链拆分行。
- **口径**：op = 一次 `evbuffer_readln(buf, &n, EVBUFFER_EOL_CRLF_STRICT)`（L131-132）。
  返回行是 malloc 出来的，**调用方 `free(line)` 在计时区内**（L129-139），所以 ns/op 含
  readln 内部 malloc 与调用方 free。
- **准备/计时边界**：整批 reference 在计时前灌入（L120-126），计时只包 L128-139。
- **默认**：`-d 1`、批 4096；`test.sh` 传 `-d 3` 覆盖默认值。

## 3. evbuffer_drain —— 12 段长度序列

- **负载**：12 个 op 一轮，drain 长度按 `idx%12` 取（drain L70-93）：
  4 个 2 B、2 个 16 B、2 个 64 B、2 个 128 B、1 个 1024 B、1 个 16384 B。
- **准备**：`prepare_buffer` 用 4096 B 的共享 chunk 反复 `evbuffer_add_reference` 预填到目标长度
  （L95-112、CHUNK_SIZE L44），预填在计时外（L236 在 L243 之前）。
- **口径**：op = 一次 `evbuffer_drain(buf, n)`，n 为该槽位长度；计时区 L244-252。
- **profile 模式（`-p`，仅 Linux）**：要求 `-n > 0` 且关闭时长限制（L173-184）；先按 `-n`
  一次性预建全部链（L193-215），向 stderr 打印 `profile_ready pid=<pid>` 然后
  `raise(SIGSTOP)`（L121-127）；恢复后跑完并输出同一行 ns/op。内存随 `-n` 线性增长
  （源码注释 L3-6 明确提示按可用内存选 `-n`，示例值 `-n 1000000` 只是示例，不是标定值）。
- **默认**：`-d 1`、批 4096；`test.sh` 传 `-d 3`。

## 4. bufferevent_readcb —— 64 连接 × 256 B 读回调

- **负载**：建立 `-c` 个 socketpair 连接（默认 64），每连接 `pair[0]` 挂 bufferevent、`pair[1]`
  当对端；每块数据 `-v` 字节（默认 256），内容为 Kvrocks 风格 RESP 输入块：前缀
  `*3\r\n$3\r\nSET\r\n$16\r\nkvrocks:key:0001\r\n$` + 后缀 `\r\nxxxxxxxxxxxxxxxx\r\n`，不足补 `'x'`
  （readcb L158-178）。POSIX 用 `AF_UNIX` socketpair，Windows 用 `AF_INET`（L28-31）。
- **驱动**：readcb 读空 input、计一次事件、再向对端发下一块（L102-120）；首批在 `dispatch` 前
  逐连接投递（L244-248）。
- **口径**：op = **一次 read 回调事件**，分母是 `read_events`（L253-254），不是字节数。
  计时从首批投递前开始（L237）、到 `event_base_dispatch` 返回后结束（L250），
  **包含事件循环、socketpair、send/recv 路径开销**。`bytes_read` 只累计不打印（L59、L109）。
- **默认**：`-d 3`、`-c 64`、`-v 256`；`-n` 为回调事件数上限，`-d` 同时生效。

## 5. bufferevent_writecb —— 64 连接 × 256 B 写回调

- **负载**：每连接一对 bufferevent（writer/reader 各占 socketpair 一端，writecb L122-156）；
  写块 `-v` 字节（默认 256），内容 `$` + `\r\nxxxxxxxxxxxxxxxx\r\n` 补 `'y'`（L158-178）。
- **驱动**：writecb 每完成一次写回调就再 queue 一次写（L89-102），对端 readcb 持续排空（L104-112）。
- **口径**：op = **一次完成的 write 回调**，分母 `completed_writes`（L253-255）；计时同样含
  事件循环与 socketpair 开销。`bytes_written`/`bytes_read` 只累计不打印（L59-60）。
- **默认**：`-d 3`、`-c 64`、`-v 256`。

## 6. 口径速查表

| 基准 | op 单位 | 计时区含 | 明显不含 | 默认时长 | 默认负载参数 |
|---|---|---|---|---|---|
| evbuffer_add | 一次 `evbuffer_add` | 追加调用本身（含扩容） | new/free、读端、I/O | 3 s | `-v 128`，批 4096 |
| evbuffer_readln | 一次 `evbuffer_readln` | readln + 返回行的 malloc/free | 准备 reference | 1 s | 批 4096 |
| evbuffer_drain | 一次 `evbuffer_drain` | drain 指定长度 | 预填链 | 1 s | 批 4096，chunk 4096 |
| bufferevent_readcb | 一次 read 回调 | 事件循环 + socketpair + recv | 真实 TCP/TLS/线程 | 3 s | `-c 64`、`-v 256` |
| bufferevent_writecb | 一次 write 回调 | 事件循环 + socketpair + send | 真实 TCP/TLS/线程 | 3 s | `-c 64`、`-v 256` |

**不可横比**：

1. evbuffer_* 的 op 是单次函数调用；bufferevent_* 的 op 是一次回调事件（含循环与 socket 路径），
   两者 ns/op 不同量级、不同语义，禁止互相比较。
2. 同为 evbuffer_*，add / readln / drain 的负载长度与分支结构完全不同，ns/op 只能各自纵向对比。
3. 同一基准换了 `-v`、`-c`、`-n` 或 `-d` 就是不同负载，不能跨参数比。
