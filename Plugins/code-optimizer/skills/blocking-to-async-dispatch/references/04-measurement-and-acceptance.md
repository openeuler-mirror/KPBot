# 测量与验收（S6）

本文件把"改造是否真的生效"拆成三层证据：栈、吞吐与错误、利用率。§2–§4 是通用方法（换栈替换符号与命令）；§5–§6、§9 是 XBase proxy 案例参数与口径，不能直接当其它环境的承诺。

## 1. 三层证据（缺一层都不算完成）

| 层 | 问题 | 证据 |
|---|---|---|
| 栈 | 同步等待是否真的消失 | on-CPU 栈 + switch-out（off-CPU）栈 |
| 吞吐/错误 | 是否用正确性换性能 | 同配置对比基线吞吐；错误数；新 ERROR/FATAL |
| 利用率 | 收益是否真实、是否来自有效工作 | 目标核逐核 user/system/softirq/idle + 均值；干扰项 |

只用利用率判定最容易被"其它核在忙/忙等/外部程序"带偏；只用栈判定无法排除"栈没了但吞吐更差"。三层同时成立才通过 G6。

## 2. 旧阻塞栈消失取证

案例命令（采样器固定在专用核 CPU 289；profile 窗口 20 秒；workload 用正式轮）：

```bash
proxy_pid=$(cat runtime/proxy/kvrocks-proxy.pid)
profile_dir=results/stage2/profiles/proxy-async-$(date +%Y%m%d-%H%M%S)
mkdir -p "$profile_dir"
taskset -c 289 perf record -F 99 -g -p "$proxy_pid" \
  -o "$profile_dir/perf.data" -- sleep 20
perf report --stdio -i "$profile_dir/perf.data" >"$profile_dir/perf-report.txt"
grep -E 'bthread_id_join|brpc::Channel::CallMethod' \
  "$profile_dir/perf-report.txt" || true
# 改造后应出现的异步入口，单独做正向检查：有输出才符合预期
grep -c 'DispatchProxyCommandAsync' "$profile_dir/perf-report.txt" || true

# 取 event worker TID：ps -L -p <pid> 返回进程全部 LWP（案例 STAGE2_PROXY_WORKERS=256），
# 不能直接当 worker 列表；必须再按线程名/线程组筛出 event worker。
mapfile -t worker_tids < <(ps -L -o tid=,comm= -p "$proxy_pid" | awk '$2 ~ /^event_worker/ {print $1}')
if [ "${#worker_tids[@]}" -eq 0 ]; then
  echo "未找到 event worker 线程，G6 判待补证/不通过" >&2
  exit 1
fi
pred=""
for t in "${worker_tids[@]}"; do pred+="tid == $t || "; done
pred=${pred% || }
printf 'worker_tids=%s\n' "${worker_tids[*]}" >"$profile_dir/event-worker-switchout.tids"
taskset -c 289 bpftrace -e \
  "tracepoint:sched:sched_switch /$pred/ { @stacks[ustack] = count(); @per_tid[tid] = count(); } interval:s:20 { exit(); }" \
  >"$profile_dir/event-worker-switchout.txt" 2>"$profile_dir/event-worker-switchout.err"
# 样本非空断言：每个目标 TID 至少 1 个 switch-out 样本，否则 0 样本不得放行
for t in "${worker_tids[@]}"; do
  n=$(awk -v t="$t" 'index($0, "@per_tid[" t "]") > 0 { v = $NF } END { print v + 0 }' \
       "$profile_dir/event-worker-switchout.txt")
  printf 'tid=%s samples=%s\n' "$t" "$n" | tee -a "$profile_dir/event-worker-switchout.tids"
  if [ "$n" -le 0 ]; then
    echo "tid=$t 无有效 switch-out 样本，G6 判待补证/不通过" >&2
    exit 1
  fi
done
grep -E 'bthread_id_join|brpc::Channel::CallMethod' \
  "$profile_dir/event-worker-switchout.txt" || true
```

判据：

- 样本有效性前置：采集成功、目标 worker TID 有可解析栈；不满足则 G6 判“待补证/不通过”，不得用“未观察到等待链”放行；
- on-CPU 报告里不再出现同步等待链；
- switch-out 栈里不再出现 `CallMethod → bthread_id_join` 链条；
- 两路任一仍有等待链 = G6 第 1 项不通过，回 S1 复采。

注意事项：进程名（`event_worker`）、tracepoint、符号名都随栈变化；bpftrace 需要对应内核 tracepoint 权限，权限不足时改用 perf 的 switch-out 采集，不要跳过该层证据。`|| true` 只是为了把 grep 结果落盘并人工判读，不代表空结果自动通过。

采样约束：`ps -L -p <pid>` 返回进程全部 LWP（案例 256 个 worker），必须先按线程名/线程组筛出 event worker
再生成 bpftrace 谓词；**不能**把 brpc worker 混入——异步改造后 brpc worker 上的 `bthread_id_join` 属正常
存在，混入会让 grep 反向误判为不通过。脚本对每个目标 TID 断言 switch-out 样本数 >0，任一为 0 即以非零码
失败；采集失败、栈解析失败、目标线程无有效样本时，G6 判“待补证/不通过”，不得以“未观察到等待链”放行。

## 3. 吞吐与错误非回归

- **短压**（案例）：500,000 次操作、`recordcount=5000000`、8/8 拓扑、1 proxy、客户端 t256（案例参数名）、workloada 与 workloadc 各一轮；要求 zero errors、无新 fatal 日志、与改造前同配置（8/8、p1、j1、t256）相比吞吐不倒退。
- **正式轮**（案例）：workloada 与 workloadc 各 5,000,000 次操作，产出完整 `summary.json`。
- 判据：`短压：`operations == 500000`；正式轮：`operations == 5000000`（`recordcount=5000000` 是数据集规模，不是短压操作数）；所有返回码 OK；无新增 XBase ERROR/FATAL；目标核无 >10% 的非目标进程；无忙等。
- 吞吐对比必须"同拓扑、同配置、同 workload"，否则数值不可比；改动前后各留一份原始结果目录。

## 4. 利用率与干扰

```bash
mpstat -P 32-47 1 5
# 与正式轮同一窗口：pidstat 逐线程增量（%CPU 为窗口内均值），不是 ps 生存期平均
pidstat -t -p "$proxy_pid" 1 5
# 干扰排查：同窗口内非目标进程 CPU 增量（按 pid 汇总线程），不是 ps 快照的 PSR
```

- 案例门禁：CPU 32-47 平均利用率 ≥90.0%；同时保留"逐核低于 80% 连续 3 个样本"的诊断（诊断不等于门禁，门禁不因诊断放宽）。
- 干扰规则：用同一测量窗内的 CPU 增量与任务运行时间判定——目标核上非目标程序 >10% 即暂停并汇报；不能使用
  `ps` 的 `%CPU`（任务生存期平均）或 `PSR`（某时刻所在核）单快照。同一进程先按 pid 汇总其线程再判定。
  RPS 若启用，只能绑到事先确认空闲的核（案例为 48-63 段核查），不得与应用争抢。
- gap 口径：比较"proxy 进程 CPU"与"proxy 所在核心利用率"的差值，并拆 user/system/softirq/idle 与外部干扰；差值不能直接当"代码开销"。
- 采样器不得落在目标核上（案例固定在 CPU 289）。

## 5. 案例拓扑与配置参数

```bash
STAGE2_PROXY_COUNT=1 \
STAGE2_PROXY_WORKERS=256 \
STAGE2_PROXY_BRPC_THREADS=32 \
STAGE2_CORE_THREADS=8 \
STAGE2_DATANODE_BRPC_THREADS=8 \
  ./scripts/stage2-start-split.sh 8-8
```

预期：proxy 占 CPU 32-39、datanode 占 CPU 40-47、NUMA node 0、端口 7666/7667。这些是案例参数：换机器必须重新标定线程数与绑核，不能照抄。

## 6. 门禁值修订纪律

案例的门禁值本身改过一次：早期口径为 95%，本次修订为 90.0%，同步更新解析脚本（`XBASE_CPU_TARGET = 90.0`），并保留原有 80% 连续三样本诊断。修订时用可控 fixture 校准：`%usr=82.00`、`%sys=8.00`、`%idle=10.00` 时均值应为 90.0，且旧门禁会报 "below 95%: 90.0"。

纪律：门禁值只能作为"验收口径变更"单独说明并留下对照记录；不得在结果不达标时下调门禁。换环境时先复核门禁口径与采样脚本，再采数据。

## 7. 未达标时的诊断顺序

1. 重新比较 event worker 的 on-CPU/off-CPU，确认同步等待是否真的消失。
2. 对比 proxy 进程 CPU 与核心利用率，量化剩余 gap，区分 idle/system/softirq/外部干扰。
3. 确认压测客户端连接数与请求速率足以维持在途 RPC（案例：可加一路 j2 对照）。
4. 检查新引入的锁竞争、完成队列争用、BRPC 连接池、单连接串行化。
5. 若 datanode 先饱和，分别量化 proxy/datanode 每请求成本与服务能力，再决定实例与线程配置；不把简单改绑核当根因修复。
6. 每次只改变一个关键变量，保留可对比结果。

对照决策（案例）：j2 明显提升吞吐与利用率 → 压测压力不足，补压力后复测；proxy 核空闲且出现新的 sleep/lock 栈 → 采该 off-CPU 栈并按 S2 选型；proxy 进程 CPU 高但核 CPU gap 大 → 拆 user/system/softirq，保持 RPS 不占目标核；datanode 先到 100% → 转向 datanode 成本分析；吞吐下降或出现错误 → 先拒绝改动并排查正确性/队列开销。

## 8. 最终测量报告字段

每个 workload 都要给：完整命令、拓扑与配置、RPS 设置、吞吐、p50/p95/p99/p99.9、proxy CPU、datanode CPU、目标核均值与逐核值、客户端 CPU/GC、错误数、结果目录，并明确两个 workload 是否都达到门禁。

## 9. 案例数字链（条件化）

| 数字 | 含义与条件 |
|---|---|
| 90.0% | CPU 32-47 平均利用率门禁；workloada/workloadc 各 5,000,000 操作、8/8 拓扑下验收 |
| 80% | 逐核诊断线：连续 3 个样本低于 80% 要解释；不改门禁 |
| 10% | 目标核上非目标程序 CPU 上限；超过即暂停并汇报 |
| 5,000,000 | 正式轮 recordcount 与 operationcount |
| 500,000 | 短压轮操作数（recordcount 仍 5,000,000） |
| 256 / 32 / 8 / 8 | 案例线程配置：proxy workers / proxy brpc threads / core threads / datanode brpc threads |
| 32-47、40-47、32-39 | 目标核区间与 8/8 拆分：proxy 32-39、datanode 40-47 |
| 289 | 采样器固定核（NUMA node 3） |
| -F 99 / 20 s | perf 采样频率与 profile 窗口 |
| 1 5 | mpstat 1 秒间隔采 5 个样本 |
| 7666/7667 | 案例端口 |

表中每一行的条件见正文标注；这些数字只在对应条件下成立（标定素材未随仓分发）。

## 10. 边界与待验证

- resources 中没有改造后的正式压测吞吐/延迟数值，也没有"利用率达标"的完成记录；90.0% 是设计验收口径，**不是已验证结果**，本 skill 不据此承诺收益。
- 案例的 off-CPU 证据按目标实例 worker TID（`ps -L`/`pidstat -t` 取）过滤 `sched_switch` 栈；不同内核/权限下采集方式需重新确认。
- 8/8 拓扑、端口、线程数是案例配置；换环境需重新标定，不能当默认值。
- 短压"吞吐不倒退"的对照基线来自改造前同配置轮；若基线缺失，只能先补基线，不得用"看起来更快"代替。
