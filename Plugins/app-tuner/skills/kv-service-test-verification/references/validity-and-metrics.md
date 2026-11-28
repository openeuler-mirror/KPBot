# 有效性与指标口径：门禁、日志签名、HDR 合并

本文件把 `python/parse_run.py` 的门禁逐条展开，并固定吞吐、分位、CPU 的计算口径。
门禁的输入是 `ycsb-<i>.log`、`jvm-<i>.exit`、`xbase-new.log`、`metadata.json` 和
（warmup 的）`mpstat.log`，全部在 `run_dir` 内。

## 1. 门禁总表

`summary.json` 的 `invalid_reasons` 是字符串列表，按下列顺序追加；只要列表非空，
`valid=false`，解析器退出码 1。

| # | 检查项 | 判据 | `invalid_reasons` 文案 |
| --- | --- | --- | --- |
| 1 | 采集模式 | `monitor_mode ∈ {none, cpu-only}`，且与相位配对：warmup=`cpu-only`、formal=`none` | `unsupported monitor mode: <值>` / `monitor mode <值> not allowed for <kind>` |
| 2 | 文件完整 | 每个 `ycsb-<i>.log`、`jvm-<i>.exit` 存在（i = 1..jvms） | `missing <文件名>` |
| 3 | 进程退出码 | `jvm-<i>.exit` 内容为 `0` | `<文件名> is not zero` |
| 4 | 操作总数 | 解析出的 `operations` 等于 `metadata.expected_operations` | `operation count mismatch: expected=<n> actual=<m>` |
| 5 | 每类操作成功数 | 每类操作 `Return=OK` 数等于该操作 `Operations` 数 | `<OP> Return=OK count=<n> expected=<m>` |
| 6 | 非 OK 返回 | 任何 `Return=<code>`（code ≠ OK）计数非零 | `<OP> Return=<code> count=<n>` |
| 7 | runtime | `runtime_ms > 0` | `missing positive YCSB runtime` |
| 8 | 参数资格 | `metadata.baseline_eligible == true` | `run parameters are not baseline eligible` |
| 9 | XBase 日志存在 | `xbase-new.log` 是文件 | `missing xbase-new.log` |
| 10 | 日志错误签名 | 日志不命中错误正则（见 §4） | `XBase log contains an error signature` |

另有两项不进 `invalid_reasons`、但影响解读：

- `mpstat.log` 缺失或为空时 `xbase_cpu_average` 为 `null`，**不判 invalid**（formal 本就不采集）。
- 直方图计数 `latency.<op>.count` 与 `operation_counts[<op>]` 不做强制相等校验；对不上时
  要人工核对，说明存在未计入直方图的操作。

## 2. invalid_reasons 的处理纪律

- 原样记录，不改写、不删减；报告里引用原文，便于跨轮比较同一失败模式。
- `invalid` 只是“这一轮数字不能用于对比”，不等于服务不可用，也不等于优化无效。
- 不允许通过重跑让 `invalid` 消失；先定位原因（环境、JVM、端点、日志），修复后另开 run_id。
- 多轮里混入 invalid 轮时，配置记录只统计 valid 轮，并在备注写清剔除原因与数量。

## 3. 退出码语义

| 退出码 | 来源 | 含义 |
| --- | --- | --- |
| 0 | `parse_run.py` | `valid=true`，`invalid_reasons=[]` |
| 1 | `parse_run.py` | `valid=false`，原因见 `invalid_reasons` |
| 非零 | `run_ycsb` 包装 | JVM 进程组失败（任一 JVM 非零，其余被 TERM）或解析失败；`run_ycsb` 只在“JVM 全部成功且解析退出 0”时返回 0 |
| 130/143 | `bin/baseline` trap | Ctrl-C / SIGTERM 中断，仍执行服务停止 |
| 1 | `bin/baseline` 参数分支 | workload 不在 `workloada|workloadc|workloadg` 白名单 |

退出码 0 不是“服务健康”的充分证明：它只说明本轮操作全部成功且日志窗口未见错误签名。

## 4. 日志错误签名

`xbase-new.log` 是 YCSB 运行区间内 XBase 日志的增量（run 前记录文件大小，run 后按偏移量追加），
检查用大小写不敏感匹配：

```text
\b(ERROR|FATAL)\b | AddressSanitizer | Segmentation fault | Check failed
```

边界：

- 只覆盖 JVM 启动到结束的窗口；run 前的启动错误、run 后的停止异常不在该文件里，需要另行查看
  proxy/datanode 的 console 与 INFO 日志。
- 只做文本签名匹配，不校验 dmesg/OOM killer/崩溃转储；`valid=true` 不代表没有系统级问题。
- `ERROR` 使用词边界，命中 `XERROR` 之类的字符串不算；但日志格式变化可能改变命中率，
  升级 XBase 后应抽查一次 `xbase-new.log`。
- 日志里出现 `AddressSanitizer`/`Segmentation fault`/`Check failed` 时，即使操作全部成功，
  也判 invalid 并停止后续轮次，先定位崩溃。

## 5. HDR 直方图合并与分位口径

YCSB 以 `measurementtype=hdrhistogram` + `measurement.histogram.verbose=true` 输出逐桶计数行：
`[<OP>], <value>, <count>`。解析器只把 metric 为纯数字的行当桶，YCSB 自带的
`99thPercentile` 等汇总行被忽略，**分位最终由合并后的桶重新计算**。

合并算法（多 JVM）：

```text
merged = {}
for each JVM log:
    for each (value, count) in histogram[OP]:
        merged[value] += count
total = sum(merged.values())
rank = max(1, ceil(total × p / 100))
cum = 0
for value in sorted(merged):
    cum += merged[value]
    if cum >= rank:
        return value          # 该 OP 的 p 分位
```

口径要点：

- 输出 `count` 与 `p50`、`p95`、`p99`、`p99.9`、`p99.99`；`count` 是合并后桶计数之和。
- **禁止对各 JVM 的分位取算术平均**：混合分布的分位不等于分位均值；各 JVM 操作数还可能
  因余数分配相差 1，权重本来就不同。同理，不能拿两个 JVM 的 p99 平均当作本轮 p99。
- 分位是桶值（整数），不是插值；报告引用时保留原始整数与单位，不额外做单位换算。
  CONFIG_RECORD 里的 p99 记录单位为 µs（如 READ p99 4,559 µs）；跨 benchmark 版本对比前
  先确认输出单位未变。
- `p50` 以下的小样本桶可能有抖动；单轮正式结果的 p99.9/p99.99 只用于观察长尾，不单独作为
  A/B 判定指标。

## 6. 吞吐、runtime、GC 与 CPU

| 指标 | 口径 |
| --- | --- |
| `operations` | 各 JVM、各操作 `Operations` 之和；必须等于 `expected_operations` |
| `operation_counts` | 按操作类型分组的计数 |
| `returns` | 按操作类型 × 返回码的计数 |
| `round_wall_ms` | 整轮墙钟跨度：各 JVM 最早开始 → 最晚结束（跨 JVM 汇总；有启动偏差时必须用它） |
| `runtime_ms` | 各 JVM 日志中 `[OVERALL], RunTime(ms)` 的**最大值**；仅当 JVM 启动偏差相对 runtime <1% 时作为墙钟近似 |
| `throughput_ops_sec` | `operations / (round_wall_ms / 1000)`；缺起止时间时才用 `runtime_ms` 近似并标注 |
| `gc_time_percent` | 各 JVM `[TOTAL_GC_TIME_%], Time(%)` 的最大值 |
| `xbase_cpu_average` | warmup 的 `mpstat` 采样中，`XBASE_CPUS` 逐核 `100 - idle` 的均值 |
| `xbase_per_cpu_average` | 逐核均值；缺失 CPU 列入 `missing_cpus` |
| 持续低载核 | 某核利用率连续 3 个采样 `<70%` |

- `runtime_ms` 取 max 而不是平均：两个 JVM 并行执行；但若 JVM 有启动偏差（如各跑 10s、第二个晚启动 2s，整轮实际 12s），max=10s 会把吞吐高估 20%——必须记录各 JVM 起止时间并算 `round_wall_ms`。
- `gc_time_percent` 取 max 是保守观察，不能当平均 GC 开销。
- `mpstat` 解析硬编码 CPU `32-47`（与 XBase 绑核范围一致）；换拓扑要同步改解析器。
- CPU 只在 warmup 有值；formal 的 `xbase_cpu_average=null` 是设计使然，不要写 0。
- `bin/profile` 的 20 秒采样窗口属于剖面路径，与 formal 的吞吐/分位不同口径，不能混算。

## 7. 坑与反例

| 反例 | 为什么错 | 正确做法 |
| --- | --- | --- |
| 直接平均两个 JVM 的 p99 | 混合分布分位不可平均；权重也不同 | 合并桶后重算 |
| 读 YCSB 汇总行里的 `99thPercentile` 当最终值 | 单 JVM 值未合并，且解析器本就忽略该行 | 用合并直方图结果 |
| 用 `runtime` 平均值算吞吐 | 并行 JVM 的墙钟是 max | 用 `round_wall_ms`；无起止时间时用 max(runtime_ms) 近似并标注 |
| 看到 formal 没有 CPU 数字就判采集失败 | formal 设计为不采监控 | 用 warmup 的 CPU 数据 |
| 缺 `mpstat.log` 就判 invalid | 非门禁项 | 记为 CPU 缺失，继续判定 |
| 覆盖 `EXPECTED_OPERATIONS`/`RECORDCOUNT` 跑“基线” | `baseline_eligible=false`，轮次不可比 | 恢复基线参数后再跑 |
| 把 `xbase-new.log` 当全量日志 | 只是运行窗口增量 | 另查启动/停止日志 |
| 用 `ps`/`grep` 看进程存活代替退出码 | 进程在但 JVM 已失败 | 以 `jvm-<i>.exit` 与解析器为准 |
| 重跑到 `valid=true` 为止 | 掩盖环境或数据问题 | 保留 invalid 证据，修复后新 run_id |
| 多轮里剔除“不好看”的轮次 | 选择偏差 | 只按有效性剔除，并记录剔除原因 |

## 8. 复算自检（可机械执行）

对每个 `summary.json`：

```bash
python3 -m json.tool summary.json >/dev/null           # JSON 可解析
jq -e '.valid == true and (.invalid_reasons | length) == 0' summary.json
jq -e '.operations == .expected_operations' summary.json
jq -e '(.round_wall_ms // null) as $w | if $w and $w > 0 then ((.throughput_ops_sec - (.operations / ($w / 1000))) | fabs < 1e-6) else ((.throughput_ops_sec - (.operations / (.runtime_ms / 1000))) | fabs < 1e-6) end' summary.json
jq -e '(.operation_counts) as $oc | (.returns) as $rt | [$oc | to_entries[] | select((($rt[.key].OK) // -1) != .value)] | length == 0' summary.json
jq -e '.baseline_eligible == true' summary.json
```

`latency` 的键应覆盖本轮出现的所有操作类型；缺键说明该操作无可解析桶，报告须说明而非补 0。
