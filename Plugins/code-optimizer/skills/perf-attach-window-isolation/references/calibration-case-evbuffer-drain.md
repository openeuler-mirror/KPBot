# 标定案例：evbuffer_drain 微基准的 perf 采样窗口

案例素材：标定项目的接口基准源码（bench_kvrocks_evbuffer_drain.c）（下称 bench.c）、
标定项目记录《2026-07-14-evbuffer-drain-aarch64-compact-reference-chain-design.md》（下称 design）、
标定项目实验计划《2026-07-14-evbuffer-drain-aarch64-compact-reference-chain.md》（下称 plan）。
日期 2026-07-14（design 第 3 行），基线 commit `394379d82906bb0e0ec331b38859410ae371e438`
（design 第 4 行；plan 第 13 行）。

## 1. 案例用途与边界声明

案例的**优化主题**是 AArch64 紧凑 reference-chain 分配（design 第 48–76 行），与本 skill
的窗口隔离无关；本 skill 只抽取它的**测量协议与窗口实现**，不引用其优化收益结论。
其性能目标（默认环境 7 次以上运行的中位数低于 AMD 9755 已知最好值）是案例的目标，
不是本 skill 的能力承诺（design 第 8–14、134 行；plan 第 20 行）。

案例对"计时边界"的纪律值得直接借用：不修改 benchmark 的计时边界、batch 大小或 workload
（design 第 20–24 行），即采样窗口只能在计时口径之外搭，不能为了采样改计时。

## 2. 窗口相关代码结构（bench.c）

| 部位 | 行 | 作用 |
|---|---|---|
| 头注释 | 第 1–20 行 | 用法与协议：`-p` 预分配全部工作集、等待 `profile_ready pid=<pid>`、另一终端 `perf record -g -p <pid>`、attach 后 `kill -CONT <pid>`、perf 随进程退出、`perf report`/`perf annotate` 查看 |
| 常量 | 第 42–44 行 | `DEFAULT_DURATION 1`、`BATCH_DRAINS 4096`、`CHUNK_SIZE 4096` |
| 选项解析 | 第 154–169 行 | `-n`（drain 次数）、`-d`（秒）、`-p`（profile 模式）、`-h` |
| 模式校验 | 第 171–183 行 | profile 模式要求 `ops > 0`，否则 usage；非 Linux 打印 `-p is supported only on Linux` 并返回 1；普通模式不允许 `-n 0 -d 0` |
| profile 模式时长 | 第 184 行 | `target_usec = profile ? 0 : duration * 1000000L`，即 profile 模式关闭时长限制 |
| profile 分支 | 第 193–215 行 | `evbuffer_new` → `prepare_buffer(buf, chunk, 0, ops)` 全量预分配 → `run_profile` |
| 冻结与计时 | 第 114–140 行 | `profile_ready` 标记 + flush → `raise(SIGSTOP)` → 恢复后读起始时间 → drain 主循环 → 结束时间 |
| 普通分支 | 第 216–260 行 | 每批最多 `BATCH_DRAINS` 次 drain，新建 evbuffer、准备、计时 drain 循环、累计耗时 |
| 输出 | 第 263–264 行 | `bench=evbuffer_drain ns_per_op=%.2f` |

## 3. 窗口时序逐行对应

| 步 | bench.c 行 | 说明 |
|---|---|---|
| 准备 | 202–208 | `prepare_buffer` 在 `run_profile` 之前调用，准备阶段完整结束 |
| 标记 | 121–122 | `fprintf(stderr, "profile_ready pid=%ld\n", getpid())` + `fflush(stderr)` |
| 冻结 | 123–126 | `raise(SIGSTOP)`，失败 `perror` 并返回 -1 |
| 计时起点 | 128 | `evutil_gettimeofday(&start, NULL)` 位于 `raise` 返回之后 |
| 主循环 | 129–135 | 按 `-n` 次 drain，长度分布见第 70–93 行 |
| 计时终点 | 136–137 | 结束时间戳与 `elapsed_usec` |
| 退出 | 142–268 | 输出结果后释放并返回；perf 随之结束 |

工作集形状（用于判断准备阶段大小）：每 12 次 drain 按长度分布生成 15 个 reference chain，
每 4096 次 batch 生成 5119 个 chain（design 第 28–29 行；长度分布 bench.c 第 70–93 行，
chain 生成 bench.c 第 95–112 行）。

## 4. 数字链（带条件与性质）

| 量 | 值 | 条件 | 性质 | 出处 |
|---|---|---|---|---|
| 默认运行 | 约 77.1 ns/op | Kunpeng 950 默认环境，baseline commit | 实测 | design 第 40 行 |
| no-trim 运行 | 约 27.3 ns/op | `MALLOC_TRIM_THRESHOLD_=-1` | 实测（诊断用途，不作验收） | design 第 41 行；plan 第 308–310 行 |
| 对手机器已知最好 | 32.17 ns/op | AMD 9755 | 验收阈值（案例目标） | design 第 14、134 行；plan 第 20、306 行 |
| 单 batch 末尾 `brk` 收缩 | 约 `0x505000`，即约 5.02 MiB | 默认 Kunpeng 950、单 batch | 实测 | design 第 42 行 |
| 该收缩耗时 | 约 231 us，折算约 56.4 ns/op | 同上 | 实测并折算 | design 第 43 行 |
| perf 调用链 | `evbuffer_drain → free → systrim → brk → unmap/zap/page/memcg/free` | 基线 | 实测观察 | design 第 44 行 |
| chain 数量 | 15 个 / 12 次 drain；5119 个 / 4096 次 batch | 由 drain 长度分布计算 | 设计文档给定 | design 第 28–29 行 |
| 单 chain 元数据 | 48 B + 16 B = 64 B | 结构体大小 | 设计文档给定 | design 第 31–33 行 |
| 通用分配下限 | `MIN_BUFFER_SIZE` 1024 B | 64 位平台 `evbuffer_chain_new` | 设计文档给定 | design 第 36 行 |
| 预测堆占用 | 约 5.08 MiB → 约 0.39 MiB，约 13 倍 | AArch64 紧凑分配后 | **预测，未验证** | design 第 80–81 行 |
| 标定 workload | `-n 4096000`；`-n 1000000` 是 bench.c 用法示例 | design/plan 的验收跑法 vs bench.c 注释示例 | 参数 | design 第 11 行；plan 第 304 行；bench.c 第 9 行 |
| 验收轮次 | 至少 7 次，中位数为主判据 | 默认 Kunpeng 950 | 协议 | design 第 14、126、134 行；plan 第 20、306 行 |
| 单 batch `brk` 追踪 | `-n 4096` | 因果验证步骤 | 协议 | plan 第 314 行 |

## 5. 案例的验收口径

- **窗口成立**：准备（bench.c 第 202–208 行）早于 attach，attach 早于恢复（第 15–16 行
  注释的协议），因此准备阶段不可能产生样本；这是时序结论，不需要样本计数来"证明"。
- **采样与计时分离**：案例用 `-p` 跑采样轮，性能数字用不带 `-p` 的跑法取 7 次中位数
  （design 第 14、134 行；plan 第 304–306 行）。no-trim 只作诊断（plan 第 308–310 行）。
- **报告读法**：重采 perf.data 时核对二进制与匹配库的 build id，绝对采样时间/cycles 与
  百分比并列报告；某个函数占比在别的开销消失后上升，本身不是回归（plan 第 316–318 行）。
- **阶段推进纪律**：只有功能与因果验证通过、但中位数仍不达标，才重采 perf 并据此设计
  下一阶段优化；不得用旧的热点比例直接推导（design 第 136–138 行）。

## 6. 可复用与不可外推

可复用：把"准备完成"做成进程冻结点的做法；标记格式与 flush 纪律；"准备 → attach →
恢复 → 计时"的顺序；`-p` 只服务采样轮、不产出基线数字的分工。

不可外推：

- 案例是 aarch64 Kunpeng 950 的单线程微基准；机器、构建、allocator 条件都绑定在数字上。
- 案例没有量化"准备阶段污染了多少占比"，只提供了机制与代码；本 skill 不给也不许反推
  污染幅度（design/plan 无对应数据）。
- profile 模式的 `ns_per_op` 与普通模式不能直接互比：前者一次预分配全部工作集后连续
  drain（bench.c 第 193–215 行），后者每批重建 evbuffer（第 216–260 行），工作集与
  allocator 状态不同；案例没有提供两模式的对照数字，差异幅度未记录。
- 素材实现没有超时/自动清理，也没有记录 attach 确认文本、样本总数、冻结时长；这些是
  案例缺口，复用时必须自己补并在报告里写明。
