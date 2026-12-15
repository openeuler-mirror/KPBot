---
name: perf-attach-window-isolation
description: >
  工作场景：给单进程微基准做 perf 采样时，把准备阶段（分配工作集、预热、建链/建索引）
  挡在采样窗口之外，只让计时主循环进入 perf.data，避免准备阶段样本稀释或扭曲主循环占比。
  适用于：程序内没有现成的阶段标记消费方、也不想搭采集器；perf record -p 只能采到已经
  运行起来的进程，而准备阶段必须发生在 attach 之前；需要一个确定性的"一次窗口"
  （准备完 → 进程冻结 → perf attach → 恢复 → 计时）。
  做法：预分配完整工作集 → 打印并 flush `profile_ready pid=PID` → 进程 raise(SIGSTOP)
  自冻结 → 外部 perf record -p 起采样 → 确认 attached → kill -CONT 恢复 → 计时从恢复后
  开始 → perf 随被测进程退出落盘。
  触发词：perf attach、采样窗口隔离、profile_ready、SIGSTOP 采样、准备阶段污染、
  perf 只采主循环、perf -p 冻结窗口、微基准采样窗口。
  不适用：多阶段长跑/容器化/多语言采集走 opt-measurement-infra（程序内阶段标记 + 采集器
  tail 起停）；被测对象不能接受 SIGSTOP（在线服务、被编排强管的进程）；只想知道 perf
  命令怎么用；采样之后的归因与优化决策。
---

# perf attach 采样窗口隔离

一句话定位：**用"预分配 + SIGSTOP/等待 + perf attach"把准备阶段隔离出采样窗口**，
让 perf.data 里只有计时主循环。

本 skill 处理的是采样边界，不是 perf 用法，也不是归因：perf 只能从 attach 那一刻开始采，
已经跑完的准备阶段无法事后剔除；而"先 attach 再准备"又会把准备样本采进来。把进程在
"准备完成、计时未开始"处冻结，窗口边界就由信号保证，而不是靠时间戳或日志去猜。

## 何时使用

- 微基准有明确的准备阶段（建工作集/预热/预分配/预热缓存），要采的是主循环。
- 希望一次 perf 运行只对应一次计时窗口，不想维护采集器、日志 tail 与起停时刻判断。
- 被测程序已有或愿意加一行标记 + 一个自冻结点。
- 触发词：perf attach、采样窗口隔离、profile_ready、SIGSTOP、准备阶段污染、perf 只采主循环。

## 不适用（与相邻 skill 的分工）

| 场景 | 该用什么 |
|---|---|
| 多阶段长跑、按相位分别采、容器化、Go/Python/C++ 混合 | `opt-measurement-infra`：程序内结构化阶段标记 + 采集器 tail 日志起停采样器，强制采集/计时分离 |
| 被测进程不能停（在线服务、健康检查/超时敏感的常驻进程） | 不适用：SIGSTOP 会被判死或触发重试；改用非侵入式采集或阶段门控方案 |
| 只想知道 perf 命令怎么用、perf report 怎么读 | 不属于本 skill：本 skill 只给窗口契约与验收判据 |
| 采样之后的热点归因、候选证伪、优化决策 | 归因类 skill（如 `opt-bottleneck-mining`）；本 skill 只保证"采到的样本属于计时窗口" |

与 `opt-measurement-infra` 的差别在可达性：那边靠程序内标记 + 采集器 tail 日志来起停采样，
适合多阶段与多语言；本 skill 靠被测进程自己 SIGSTOP，由操作者在另一个终端手动 attach，
只切一次窗口、不需要日志消费方。两者共用"采集与计时分离"的纪律，实现路径不同，不要混用。

## 输入

| 字段 | 必填 | 说明 |
|---|---|---|
| `bench_binary` | 是 | 被测程序；需已实现下节的标记与自冻结契约 |
| `workload_args` | 是 | 工作量参数（标定案例用 `-n`；profile 模式必填且决定预分配总量） |
| `marker_channel` | 是 | 标记输出渠道；标定案例为 stderr，行格式 `profile_ready pid=PID` |
| `perf_record_args` | 建议 | 采样参数（标定案例 `-g`），目标命令形如 `perf record <args> -p <pid>` |
| `attach_timeout` 与清理命令 | 是 | 等待 attach 的超时与失败时的恢复/清理动作；素材实现没有超时，由操作侧补齐 |
| `acceptance` | 是 | 准备路径样本为 0、样本覆盖主循环、build id 可解析、采样轮不产出基线数字 |

## 机制与时序

```text
被测程序                                  操作侧（另一终端）
1. 预分配完整工作集（-n 全量）
2. 打印 profile_ready pid=PID 并 flush
3. raise(SIGSTOP)  ── 冻结，准备阶段结束 ──▶ 读标记，取 pid
                                             perf record <args> -p <pid>
                                             确认 perf 已 attached（判据见 references）
4. 被 SIGCONT 唤醒 ◀───────────────────────  kill -CONT <pid>
5. 计时起点（恢复后第一行）
6. 主循环
7. 进程退出  ───────────────────────────────▶ perf 随之退出，落盘 perf.data
```

三个顺序不能换：**准备 → attach → 恢复**。先 attach 再准备会把准备样本采进来；未确认
attach 就恢复则窗口前段没被采到。计时起点必须放在 `raise(SIGSTOP)` 返回之后，冻结时长与
perf attach 时长都不进入计时。机制、契约细则与操作判据见
[attach-window-protocol.md](references/attach-window-protocol.md)。

## 被测程序侧契约

1. **预分配**：准备阶段一次性建好完整工作集；profile 模式关闭按时间自动停止（否则恢复后
   会提前结束窗口）。工作量参数必须显式给出，并按可用内存选择预分配规模。
2. **标记**：输出一行 `profile_ready pid=PID`，pid 为实际被采样进程；行尾换行并立刻
   flush，渠道固定并在操作说明中写明（标定案例是 stderr）。
3. **自冻结**：`raise(SIGSTOP)` 放在准备完成之后、计时开始之前；失败要显式报错退出。
4. **计时**：读取起始时间戳必须在 SIGSTOP 返回之后，计时只包住主循环。
5. **超时与清理**：程序侧建议加超时兜底（超时后不再等待、直接继续或退出）；至少操作侧
   必须有超时与清理，任何失败路径都不允许把进程留在 STOP 状态。
6. **输出**：非采样模式的输出格式与计时口径保持不变；采样模式数字只用于采样轮。

## 流程

1. **确认契约**：程序侧六项逐个核对；缺任一项先补齐，不要用"事后按时间切"代替。
2. **选工作量**：按目标机内存估算全量预分配占用；标定案例的工作集数字见
   [calibration-case-evbuffer-drain.md](references/calibration-case-evbuffer-drain.md)。
3. **终端 1 启动**：`./bench <workload_args> -p`，等待 `profile_ready pid=PID`。
4. **终端 2 attach**：`perf record <perf_record_args> -p <pid>`，按 references 判据确认
   已 attached。
5. **恢复**：确认 attach 后才 `kill -CONT <pid>`，只发给该 pid。
6. **等退出**：perf 随被测进程退出而退出；等待其结束并确认 perf.data 已落盘。
7. **核对窗口**：按门禁清单核对准备路径样本、样本总数、build id、绝对时间/cycles。
8. **清理**：失败/超时路径恢复或终止冻结进程，记录 pid 与已执行的动作。

## 门禁 checklist

- [ ] 标记行精确匹配 `profile_ready pid=<十进制 pid>`，换行后立即 flush
- [ ] 准备（预分配完整工作集）在标记与 SIGSTOP 之前完成，冻结期间不计时
- [ ] 计时起点在 SIGSTOP 返回之后
- [ ] perf 在 SIGSTOP 之后启动，且在 `kill -CONT` 之前已确认 attached
- [ ] `kill -CONT` 只发目标 pid，不发进程组、不发 pid 0
- [ ] 失败或超时路径有显式清理，结束时不残留 STOP 进程
- [ ] 已等待 perf 退出并确认 perf.data 完整
- [ ] perf report 能解析符号（二进制/共享库 build id 与 perf.data 匹配）
- [ ] 准备路径符号样本为 0；样本覆盖主循环；记录样本总数与绝对时间/cycles
- [ ] 采样轮数字不当作基线；不带 `-p` 的计时口径与输出格式未变

## 验收

- **窗口成立**：perf report 中准备阶段路径（建工作集/分配/预热函数）样本为 0。这由时序
  保证而非调参结果；若出现样本，说明顺序被破坏（例如先恢复后 attach、或 attach 前已开始）。
- **窗口有效**：主循环函数有可观样本、样本总数足以支撑结论；样本为 0 的 perf.data 判无效，
  按顺序重跑。
- **计时未受影响**：不带 `-p` 的模式输出格式与计时口径不变；采样轮与计时轮分开跑，
  采样轮不产出基线数字。
- **读法正确**：准备阶段样本被移出后，主循环占比会上升；百分比变化本身不是回归，必须
  同时看绝对采样时间/cycles，并按 build id 确认符号与二进制一致。

## 产物/输出契约

- 被测程序：`-p` 开关、标记行、自冻结、恢复后计时、非采样模式行为不变。
- 操作侧记录：两条命令、pid、attach 确认依据、`kill -CONT` 时刻、perf 退出与 perf.data 路径。
- 核对记录：准备路径样本数（应为 0）、样本总数、build id、绝对采样时间/cycles。
- 结论：窗口隔离是否成立（成立/不成立/未完成）+ 不能从该 perf.data 得出的结论。
- 失败记录：错误类型（perf 权限/未 attach/无样本/符号不匹配）与清理动作。

## 证据边界与限制

- 标定只有 aarch64 Kunpeng 950 上的 libevent evbuffer_drain 单线程微基准；未在 x86_64、
  容器/pid namespace、多线程负载上标定，pid 映射与线程语义需在目标环境重新确认。
- 准备阶段的污染幅度没有被量化：素材提供的是"把准备阶段移出窗口"的机制与代码，没有
  "占比被抬高多少"的对照数字，不得编造或反推。
- SIGSTOP 冻结时长对 cache/TLB/页驻留的影响未量化；长冻结或内存压力下恢复后可能变冷，
  这属于测量偏差，要写进报告而不是当作结论。
- 素材实现没有超时与自动清理：本 skill 要求操作侧补齐，这是"必须做"而不是"已实现"。
- perf 的 attach 确认提示文本、权限策略取值随版本与目标机而异，本 skill 不写死具体字符串
  或阈值；以目标机实测为准。
- 非 Linux 不支持该路径（`-p` 直接报错退出）；Windows 构建没有对应分支。

## 参考

- [attach-window-protocol.md](references/attach-window-protocol.md)：机制时序、程序侧契约细则、
  操作侧判据、超时清理与进程组/信号注意。
- [calibration-case-evbuffer-drain.md](references/calibration-case-evbuffer-drain.md)：标定案例
  的代码结构、带条件的数字链、验收证据与 perf 读法。
- [pitfalls-and-antipatterns.md](references/pitfalls-and-antipatterns.md)：死等、窗口前移、
  无样本、符号错位、作业控制等坑与反例。
- 相邻 skill：`opt-measurement-infra`（阶段标记 + 采集器起停）、`opt-bottleneck-mining`
  （采样后归因）。
