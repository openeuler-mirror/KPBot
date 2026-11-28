---
name: kptools-kvc-roce-counter-poll
description: 在 P/D 机器上按芯片轮询 RoCE 驱动级计数器（tx/rx octets、packets、PFC、错包），产出差分就绪的 chip CSV。两档精度：常规 stat（秒级、覆盖全窗口）与 fast_stat_poll（每 chip 独立进程并行、亚秒级、突发解析用）。当用户需要 KVC 传输测试的 RoCE 计数器采集、挂 stat 监控、chip 级流量统计、PFC 帧计数、为报文大小/速率分析准备数据时触发——即使只说"挂上 RoCE 计数监控"或"把这轮压测的网卡数收一下"。链路健康检查与主动带宽测试走 kptools-ascend-hccn（本 skill 的前置）。
license: MulanPSL-2.0
compatibility: >
  本地 Windows/Linux 发起（PowerShell 或任意 shell），SSH 访问 P/D 宿主机；脚本先 scp
  到宿主机 /tmp/ 再执行，依赖 bash/awk/sed/grep/date/seq/sleep/timeout（GNU）与
  hccn_tool（随 NPU 驱动交付，软链 /usr/bin/hccn_tool；驱动字段名差异可经 KVC_*_PAT
  环境变量适配）。脚本按 LF 交付（.gitattributes 强制），本地编辑后须保持 LF。
  前置链路检查 kptools-ascend-hccn 已合入；窗口联动的压测执行 kptools-kvc-bench-matrix
  与打包回传 kptools-kvc-engine-log-collect 为配套 MR（交付中，若本 MR 先合入则
  master 上暂缺，合入后本 skill 产物并入其 log/<轮次>/roce/）；下游对账
  kptools-kvc-crosscheck-analyzer 已合入（!499）。
metadata:
  skill_type: tool_assisted
  category: profiling
  domain: kvc_roce_counter_collection
  activation_mode: active
  side_effect_free: "false"
  version: "0.1.0"
---

# kptools-kvc-roce-counter-poll：RoCE chip 级计数器轮询采集

只做"周期轮询 + 差分就绪格式"，不做链路诊断、不做主动打流、不下速率/对账结论。驱动级计数器只能回答"芯片口收发了多少"，请求级/传输段级归属由 kptools-kvc-bench-matrix 的逐请求 epoch 差分配合完成；总量对账（RoCE 实收 vs 双写 vs 记账）由 kptools-kvc-crosscheck-analyzer 消费本 skill 的 CSV 差分。

执行模式：本机（Windows/PowerShell）通过 ssh 驱动远端 P/D 宿主机；脚本先 scp 上去再执行（PowerShell 引号陷阱见文末）。

## 职责边界

- 只管"周期轮询 + 差分就绪格式"；一次性链路状态查询/主动打流走 kptools-ascend-hccn（前置：先确认链路 UP、MTU 一致、错包基线）
- 环境快照走 kptools-ascend-pd-env / kptools-ascend-smi（配套 MR 交付中则暂缺）
- 压测执行与窗口联动见 kptools-kvc-bench-matrix；本 skill 只负责窗口标记的落点
- 日志/计数器统一打包回传见 kptools-kvc-engine-log-collect（roce/ 目录并入）
- 总量对账（RoCE 实收 vs P/D offload 双写 vs mooncake 记账）见 kptools-kvc-crosscheck-analyzer

## 输入

- SSH 目标：P 机与 D 机都要采（P tx 与 D rx 用于对账；单侧 = 放弃对账）
- 芯片列表：默认 chip0–15 全采（chip 间不均衡本身是发现：同场景 1s 峰值样本 chip13=2,634 MB/s）
- 窗口时长、精度档、场景标签（s1b / s2fast / r2b 等）——标签即输出目录名

## 输出

- 每芯片一个 CSV：`log/roce_<标签>/chip<N>.csv`
  - 首行 `# poll_roce_stat mode=<stat|fast_stat> start=... interval=<秒> chips=... script=... ver=1`（采集参数随数据走）
  - 第二行列头：`epoch_s,tx_oct,rx_oct,tx_pkt,rx_pkt,tx_pfc,rx_pfc,tx_err,rx_err`；数据行 epoch 为毫秒精度（`%s.%3N`）
  - `-1` = 该列未匹配到驱动字段（哨兵：区分"未取到"与"真 0"）；真实计数器恒 ≥ 0
  - 同列多行匹配按求和聚合（PFC 按 CoS 拆多行时 = 总帧数）
- 窗口标记：`# WINDOW,<标签>,<start|end>,<epoch>` 由 mark_window.sh 追加到目录下全部 chip CSV——起止 epoch 各一行，是后续差分对账的唯一依据；窗口内数据行 = 两个 marker 之间（文件顺序或 epoch 区间皆可）
- 首采原始回显：`chip<N>.stat.sample`（hccn_tool 原始输出，字段名/口径诊断用）
- 进程记录：`poll.pids`（全部轮询进程 PID）与 `fast_stat.pids`（fast 档子进程 PID），停止用

字段名映射默认按常见命名（roce_tx_oct / roce_tx_pkt / tx_pfc / tx_err …）；驱动版本字段名有出入时，对照 stat.sample 后用环境变量收窄：KVC_TX_OCT_PAT / KVC_RX_OCT_PAT / KVC_TX_PKT_PAT / KVC_RX_PKT_PAT / KVC_TX_PFC_PAT / KVC_RX_PFC_PAT / KVC_TX_ERR_PAT / KVC_RX_ERR_PAT（值为作用于键名的正则，多行匹配求和）。

## 精度档

| 档 | 方式 | 用途 |
| --- | --- | --- |
| stat | 单循环顺序轮询全部 chip，1–3s 间隔 | 全窗口总量、平均报文大小、PFC 累计 |
| fast_stat | 每 chip 独立进程并行（fast_stat_poll.sh），亚秒间隔（默认 0.2s） | 突发窗解析、0.2s 桶速率剖面、请求级归属 |

注：hccn_tool 官方声明不支持多线程并发调用；fast 档的按 chip 并行为实测可用形态。新环境首次使用先跑 selftest，再用已知流量的短窗对照验证，异常即退回 stat 档。

## 流程

scripts/ 下五个脚本：poll_roce_stat.sh（轮询 worker，stat 档直接全量调用）、fast_stat_poll.sh（fast 档编排，每 chip 起一个 worker）、mark_window.sh（窗口标记）、check_roce.sh（完整性校验）、selftest.sh（自检，本地 Git Bash 或目标机均可跑）。各脚本用法、参数、输出格式见其头部注释。先 scp 到目标机 /tmp/ 再用；上真机前建议本地 `bash scripts/selftest.sh` 跑一遍。

1. 前置：kptools-ascend-hccn 检查链路 UP / MTU / 错包基线
2. 上传脚本，P/D 两侧各起一份采集（目录按标签命名，两侧标签一致）：

```bash
scp scripts/*.sh <user>@<host>:/tmp/
# stat 档（1s，全窗口总量用）：
ssh <user>@<host> "nohup bash /tmp/poll_roce_stat.sh 0-15 1 /data/log/roce_s1b >/dev/null 2>&1 & echo started"
# fast_stat 档（0.2s，突发解析用）：
ssh <user>@<host> "nohup bash /tmp/fast_stat_poll.sh 0-15 0.2 /data/log/roce_s2fast >/dev/null 2>&1 & echo started"
```

3. 30 秒后回读确认在写（nohup 静默失败是常见坑）：`ssh <user>@<host> "tail -3 /data/log/roce_s2fast/chip0.csv"`；同时抽查 chip0.stat.sample 的字段是否都被解析（数据行不应整行 -1）
4. 窗口标记（压测通知前后各打一次）：

```bash
ssh <user>@<host> "bash /tmp/mark_window.sh /data/log/roce_s2fast s2fast start"
# → 通知压测执行（kptools-kvc-bench-matrix）→ 压测结束 →
ssh <user>@<host> "bash /tmp/mark_window.sh /data/log/roce_s2fast s2fast end"
```

5. 停止（Linux 目标机）：`ssh <user>@<host> "pkill -f 'poll_roce_stat.sh|fast_stat_poll.sh'; echo stopped"`；兜底按 PID 文件 kill（见陷阱）
6. 校验（完整性三查）：`ssh <user>@<host> "bash /tmp/check_roce.sh /data/log/roce_s2fast"`——行数 ≈ 窗口÷间隔（marker 间数据行 vs header 里的 interval）、epoch 单调、err 恒 0；缺 start/end marker、非单调、err 非 0 均 FAIL，行数偏差与 -1 哨兵给 WARN
7. 产物并入 kptools-kvc-engine-log-collect 打包：CSV 改名 `roce_*.csv`（如 `roce_s2fast_chip0.csv`）放 stage 根目录，collect_pack 会并入 `log/<轮次>/roce/`

## 陷阱

- 1s 采样撞突发/撞空闲读数可差 75 倍（实测 35–2,634 MB/s）——间隔必须写进采集参数（脚本已写入 CSV 头），分析侧据此声明"峰值仅为下界"
- 不记窗口起止 epoch = 差分对账作废；mark_window 的 start/end 各一行是唯一依据
- 只采 chip0 会漏掉 chip 间倾斜与峰值定位——默认 0–15 全采
- P/D 只采一侧 = 放弃对账（P tx 与 D rx 互为印证）
- `-1` 不是 0：该列没匹配到驱动字段。对照 chip<N>.stat.sample 的实际字段名，用 KVC_*_PAT 收窄后重启采集；不要把 -1 当真实计数参与差分
- stat 与 fast 不要写进同一输出目录（行间交错、间隔语义互相破坏）；不同标签不同目录。多轮（r1/r2/r2b）也用独立标签目录——同目录多组 WINDOW marker 时 check_roce 只核第一组
- hccn_tool 调用偶发挂死：脚本内 timeout 10 保护，该次写全 -1 行（gap 本身也是信息）；首采失败则直接 rc=2 fail-fast
- 本机 PowerShell 的 ssh 内联命令会吃 `$()`/引号——含 `$(cat poll.pids)` 这类命令用单引号外层或转义；推荐直接 pkill -f

## 姊妹 skill 分工

| 需求 | Skill |
| --- | --- |
| 链路 UP/MTU/错包基线、主动带宽时延测试 | kptools-ascend-hccn（前置，已合入） |
| 压测执行、逐请求 epoch、组窗口 | kptools-kvc-bench-matrix（配套 MR 交付中） |
| 打包回传（roce/ 并入 log/\<轮次\>/roce/） | kptools-kvc-engine-log-collect（配套 MR !495 交付中） |
| 总量对账（RoCE 实收 vs 双写 vs 记账） | kptools-kvc-crosscheck-analyzer（已合入 !499） |
| 环境快照 | kptools-ascend-pd-env / kptools-ascend-smi（配套 MR 交付中 / 已合入） |
