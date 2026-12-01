# 验收门禁、判定与回退

本文件把“改完算不算成功、什么时候回退”固化成可机械检查的门禁。数字默认条件同
`levers-and-order.md` §0（单机 aarch64、4-12 配置、workloada、每轮 500 万操作、formal
轮）；标定值只是该条件下的形态，不是通用阈值。

## 1. 判定层级

```
机制是否生效（微指标） → 短压（吞吐不倒退、错误为 0、旧栈消失） → 正式同口径 A/B → 采纳或回退
```

任一层不通过就停，不进入下一层；正确性问题（错误数、valid、ASAN）优先于任何性能结论。

## 2. 同口径 A/B 协议

- **配置元组必须完整记录并通过比较**：profile 串（如 `SPLIT JVMs THREADS PROXY_W
  PROXY_BRPC CORE DN_BRPC`，标定案例为 `4-12 2 64 4 4 8 4`）、逐进程绑核、backend 传输
  与地址（TCP `127.0.0.1:7667` / UDS `unix:/tmp/xbase-datanode.sock`）、YCSB 负载与
  线程数、数据快照、版本三元组（服务 / brpc / benchmark commit）。除**本轮唯一实验因子**外，
  其余项必须一致；因子本身记录两腿实际值（如 TCP vs UDS、brpc 单提交对照），不因该因子不同判作废。
- **单变量**：一次只差一个提交或一个配置项；brpc 链在一个 brpc 提交上只改一处、服务侧
  固定 `592df063`。每项优化保持“一项一个提交”，便于回退与逐项归因。
- **正式轮有效**：每轮 500 万操作、所有操作返回成功、`valid=true`、无新增
  ERROR/FATAL；否则该轮不计入。
- **轮次与噪声**：标定案例中同一配置五轮 formal 的 CV 为 0.208% 与 0.278%；TCP/UDS
  复测三轮中两轮 TCP 相差 1.55%，UDS 相对两轮 TCP 平均值 +9.63%；也有只跑两轮的对比
  （brpc 稳定提交）。把某环境的重复轮波动当噪声尺，**候选与基线的差值必须大于该波动**
  才判“有效”，否则只能判“持平/未测出”。CV 数值不可跨环境当门槛。
- 不合并成单一“提升 X%”：吞吐、p50/p99、逐核 CPU、错误数分列。

## 3. 门禁 checklist（逐条检查，缺一不可）

| # | 门禁 | 检查方法 | 判据 | 失败动作 |
| --- | --- | --- | --- | --- |
| 1 | 正确性 | 单测 + 集成 + 错误/超时/断开用例 | 全通过；formal 轮 `valid=true`、错误为 0 | 停性能测试，修正确性 |
| 2 | ASAN/生命周期 | `build-asan` + 指定 gtest filter | 无 ASAN/LSan/UAF/double-free 报告 | 修生命周期后重跑 |
| 3 | 吞吐不倒退 | 与改动前同配置短压 + 正式 A/B | 不低于基线（差值在噪声内按持平处理） | 回退或缩范围重测 |
| 4 | 目标机制指标下降 | perf/pidstat/SPE/c2c 对比 | 对应杠杆的预期指标改善（§4 样例） | 机制未生效：查实现或换杠杆 |
| 5 | 旧阻塞栈消失（仅异步派发） | 同 worker、同窗口抓 on-CPU perf 与 sched_switch switch-out 栈 | `bthread_id_join` / 同步 `CallMethod` 链不再出现在 event worker 热点 | 异步未真正生效，回查状态机 |
| 6 | 无外部干扰 | 服务核 `mpstat` + 逐线程 `ps -eLo ... pcpu` | 服务核上无非 XBase 进程 >10%，无 busy-wait | 清场后重测；禁止制造利用率 |
| 7 | 单变量与口径 | 比对配置元组与提交差异 | 两腿只差一个变量；配置元组逐项一致 | 重新组两腿 |

第 5 条的门禁样例（采样器固定在约定采样核）：

```bash
taskset -c 289 perf record -F 99 -g -p "$proxy_pid" -o "$dir/perf.data" -- sleep 20
perf report --stdio -i "$dir/perf.data" >"$dir/perf-report.txt"
grep -E 'bthread_id_join|brpc::Channel::CallMethod' "$dir/perf-report.txt" || true
# 同 worker、同窗口的 switch-out 栈（on-CPU 采不到睡眠中的阻塞）
taskset -c 289 timeout 20 bpftrace -e 'tracepoint:sched:sched_switch /comm=="event_worker"/ { @[ustack] = count(); } interval:s:20 { exit(); }' >"$dir/switch-out.txt" 2>"$dir/switch-out.err"
```

on-CPU 只覆盖运行中的栈；worker 睡在 `bthread_id_join` 时不消耗 CPU，必须同时采 switch-out 栈。
缺 switch-out 有效样本（bpftrace 报错、栈解析失败、目标线程无样本）时，本条标“待补证”，不得判通过。

## 4. 目标机制指标的标定样例（仅作对照，不是通用阈值）

| 杠杆 | 观测指标 | 标定变化 | 条件 |
| --- | --- | --- | --- |
| 消 epoll_ctl | `epoll_ctl` perf 占比 | 0.57%→0.28%（-51%，仅剩 brpc 侧） | 125K ops/s 档、4-12、单轮 profile |
| 消 epoll_ctl | Worker `%sys` / proxy idle | 35.5→32.5（-3pp）/ 5→6.5 | 同上 |
| 消 epoll_ctl | `__ep_remove`、`ep_insert` | 0.56%、0.49% → 消失 | 同上 |
| UDS | validation 吞吐 | 129,202 → 141,603（+9.6%） | validation 轮、B1 基准 |
| UDS | 正式复测 | 141,924.496 vs TCP 平均 129,459.143（+9.63%） | 三轮 formal、500 万操作、`valid=true` |
| C1/C2/C3 | usr% | 47.8→47.0（累计 -0.8pp） | 单轮累计，141,555/141,599/141,639 |
| 交接 | c2c 控制块热点 | Top100 内 4 条、56,730 peer 样本全部消失 | 五轮 formal |
| 交接 | 引用计数类 peer/百万请求 | -45.8% | 五轮 formal |
| batch=8 | 正式吞吐 | 153,012.822 ops/s | 500 万操作、`valid=true`、UDS |
| batch=16 | 正式吞吐 | 147,331.821 ops/s（退化） | 同上 |
| brpc 链 | 正式吞吐 | 153,240.276 → 196,560.420（+28.2694%） | 两轮/档、500 万操作、`valid=true` |

## 5. 采纳判据

- **默认**：机制指标改善 + 吞吐不倒退 + 全部门禁通过 → 采纳并保留该提交。
- **持平特例**：异步交接的吞吐为 +0.349%，两组分布仍重叠，判“性能基本持平”；因 c2c 中
  completion queue 控制块热点全部消失、peer/百万请求下降 45.8% 而采纳。这类采纳必须在
  记录里写明“持平 + 机制性证据”，不能对外宣称吞吐提升。
- **体量太小**：C1/C2/C3 单轮 141,555 / 141,599 / 141,639、累计 142,090 ops/s，usr 合计
  -0.8pp，记录结论“生效，体量太小”；
  是否保留按“改动风险 vs 机制收益”判断，并保留下一步优化空间。
- **机制无效**：`busy_read=50,busy_poll=50` 实测 124,819 vs 125,116，差异在噪声内，
  硬排除（loopback 无物理中断，机制上无作用路径）。
- **目标未闭环**：正式验收要求 workloada 与 workloadc 的 CPU 32-47 平均利用率稳定
  ≥90%、零错误、无吞吐倒退、无 busy-wait；素材中 142,090 记录的 CPU 为 87.7%，两项
  workload 的 90% 门禁没有闭环证据，不能写成已达成。

## 6. 回退与开关

- 配置型开关（回退不需要重编译）：`storage-rpc-batch-size`（默认 1，范围 1-64）、
  `storage-backend-addrs`（默认仍为 TCP，UDS 需显式配置；UDS 不是单侧开关，datanode 的
  `bind`/`port` 必须与 proxy 的 `storage-backend-addrs` 成对切换与回退）、`storage-rpc-connection-type`
  （默认 `single`）、`workers`、`proxy-brpc-num-threads`（0 或 ≥4）、`core-threads`。
  回退顺序：先恢复上一轮完整配置元组，再复跑同口径基线与第 3 节门禁。
- 源码型改动：一项一个提交，revert 对应提交后必须重编译、重跑正确性与短压；不要叠加
  revert 多个提交后再定位问题。
- brpc 侧改动额外纪律：重编译前清理 `XBase/build/_deps/brpc-subbuild` 与
  `XBase/third_party/toolchain/brpc-build`，否则链接旧库；用 `strings libbrpc.a | grep
  <关键词>` 或 `objdump -d` 核对关键指令确实进入产物。回退 brpc 提交后同样清理并重编译。
- 开关默认值必须在记录里写明：改了默认值等于把优化强加给所有部署；标定案例保留 batch
  默认 1、backend 默认 TCP。回退要恢复**试验前记录的旧值**（本案已验收 batch=8，回退目标应是 8，
  不是代码默认值 1）；台账同时记录当前值、旧值、默认值。

## 7. 失败/回退时保留的证据

结果目录（每轮一个）、profile 目录（perf data / report、SPE、c2c）、switch-out 栈、
`summary.json`、完整配置元组与命令、版本三元组、ERROR/FATAL 日志检查结果。没有这些，
“回退”无法证明是优化导致退化还是环境漂移。

## 8. 报告必须包含

每组对比给出：确切命令、profile 与绑核、backend 与批大小、每轮吞吐、p50/p95/p99/p99.9、
proxy CPU 与逐核利用率、datanode CPU、客户端 CPU/GC、错误数、结果目录；并明确写
“通过 / 未通过 / 持平”与是否回退。
