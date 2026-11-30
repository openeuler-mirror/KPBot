---
name: kptools-kvc-engine-log-collect
description: KVC 测试的引擎与存储层日志定向收集与打包（SSH 远程驱动：本机起命令，收远端 P/D 宿主机，tar.gz 回传本地）。P 侧收 prefill.log（TTFT_KVXFER put 七段、TTFT_DEBUG m_store_get/nkeys、BREAKDOWN、Delaying free）与 mooncake_master.log（池水位/LRU 驱逐/SSD 记账）；D 侧收 decode.log（传输段/NPU load/ttft）；P+D 两侧用自带脚本起 offload_watch（offload 文件数/字节轮询）与 diskstats（/proc/diskstats 盘计数轮询），静默判定收尾后按 kvc_<场景>_<机器标识>.tar.gz 约定打包。当用户提到收集 KVC 引擎日志、收 mooncake 日志、KVC/mooncake 打点日志回传、起 offload/磁盘监控轮询、压测后收数、打包 tar.gz 回传时必须使用本技能——即使只说"把这轮 KVC 压测日志收一下"。双侧必须同收（单侧=放弃对账）。消歧边界：TTFT 四件套采集（load_balance/proxy/压测端 dumpjsonl）与 TTFT 打点部署走 kptools-tpsplit-log-collector / kptools-tpsplit-log-trace；KVC/mooncake 引擎与存储层日志（mooncake master、offload_watch、diskstats 轮询及 prefill/decode 引擎件）的打包回传走本 skill——重叠的 prefill/decode 原始件只收一次、两边各取过滤口径。环境快照走 kptools-ascend-pd-env；RoCE 计数器走 kvc-roce-counter-poll；TTFT 打点部署与生效排查走 kptools-tpsplit-log-trace；日志解析出表走 kptools-tpsplit-log-analysis。
---

# kptools-kvc-engine-log-collect：引擎与存储层日志收集打包

只做"收集 + 过滤 + 完整性检查 + 打包回传"，不做解析、对账、结论。收集清单按下游跨源对账 skill 的输入需求反向定义——"下游"列就是每类日志的存在理由。

执行模式：本机（Windows/PowerShell）通过 ssh 驱动远端 P/D 宿主机；脚本先 scp 上去再执行，避免 PowerShell 引号吞吃问题。

## 收集清单（P/D 两侧都要收——对账前提）

五类日志分两种时间模型，起止时机不同，直接决定流程顺序：

| 日志 | 侧 | 时间模型 | 内容 | 下游 |
| --- | --- | --- | --- | --- |
| prefill.log（过滤后） | P | 引擎自写，压测后收 | TTFT_KVXFER put 七段、TTFT_DEBUG m_store_get/nkeys、BREAKDOWN、Delaying free、[KVC] 结构打点行（下游 kptools-kvc-structure-analyzer 的五类输入） | 结构/耗时分析 |
| decode.log | D | 引擎自写，压测后收 | 传输段打点、NPU load、ttft | 耗时分析 |
| mooncake_master.log | P | 引擎自写，压测后收 | 池水位、LRU 驱逐、SSD Storage 记账 | 跨源对账 |
| offload_watch.log | P+D | **压测前起，静默后停** | offload 文件数/字节轮询（双写对账） | 跨源对账 |
| diskstats_<盘>.log | P+D | **压测前起，静默后停** | /proc/diskstats 原始计数器（r/s w/s 由下游差分） | SSD 回读判定 |

轮询日志起晚了数据缺失、停早了截尾——这是收集失败最常见的原因；引擎打点的冒烟确认同样必须在压测前段完成。

## 目录与命名约定

包名 `kvc_<场景>_<机器标识>.tar.gz`（如 kvc_s1_p102 / kvc_s2_p13 / kvc_s2_d102）。机器标识用 `<side><编号>`（p102/d102），场景标识由用户给定（s1/s2…）。解包布局：

```
log/
└── <轮次>/                 # r1 / r2 / r2b —— 复用轮次必须分层，混目录会导致传输段数对账错误
    ├── prefill/            # 过滤后 prefill.filtered.log（仅 P 侧有此目录）
    ├── decode/             # decode.log（仅 D 侧有此目录）
    ├── master/             # mooncake_master.log（仅 P 侧有此目录）
    ├── offload/            # offload_watch.log（两侧）
    ├── diskstats/          # diskstats_<盘>.log（两侧）
    └── roce/               # RoCE CSV（仅有 CSV 时才建此目录）

manifest_<轮次>.json         # 与 log/ 平级、位于归档根（tar 从 stage 根打包 log 与 manifest_*.json）：文件清单/MD5/原始件哈希/过滤命令/轮询间隔/覆盖告警
```

**目录按侧别存在**（P 侧含 prefill/master，D 侧含 decode，两侧都有 offload/diskstats，roce/ 有 CSV 才建）——空目录不进包，下游按文件名定位；"按目录存在性判类"的核对不得把缺目录读成"类存在但文件缺失"。

## 流程总览

scripts/ 下五个脚本：poll_offload.sh / poll_diskstats.sh（轮询）、wait_settle.sh（静默判定）、collect_pack.sh（收集打包）、selftest.sh（自检）。先 scp 到目标机 /tmp/ 再用，各脚本用法、参数、输出格式见其头部注释。上真机前建议在目标机先跑一次 `bash /tmp/selftest.sh /tmp /tmp/kvc_selftest` 验证脚本行为与环境（本地 Git Bash 也能跑）。

### 1. 压测前：起轮询

```bash
scp scripts/*.sh <user>@<host>:/tmp/
# 盘名：lsblk 找 /data 所在物理盘；OFFLOAD_DIR：从 mooncake 部署配置/用户处确认
ssh <user>@<host> "nohup bash /tmp/poll_offload.sh <OFFLOAD_DIR> 10 /data/offload_watch.log >/dev/null 2>&1 & echo started"
ssh <user>@<host> "nohup bash /tmp/poll_diskstats.sh <盘名> 1 /data/diskstats_<盘名>.log >/dev/null 2>&1 & echo started"
```

轮询脚本启动时把自身 PID 写到 `<输出log>.pid`（如 `/data/offload_watch.log.pid`）——停轮询按 PID 精确停、杀前核对进程身份，同账号在同一主机**并行采集两组测试**时互不干扰。

起完 30 秒后回读一次输出文件确认在写（nohup 静默失败是常见坑）：

```bash
ssh <user>@<host> "tail -3 /data/offload_watch.log"
```

offload 目录文件数极大（>10 万）时 du 会变慢，适当放宽 offload 轮询间隔。

### 2. 压测前段：打点冒烟

打点确认用**日志格式冒烟**——不依赖环境变量名，直接验证打点行真的写出来了。压测开始 1~2 分钟（有真实流量后）在 P 侧执行：

```bash
ssh <user>@<host> "grep -m1 -E 'TTFT_KVXFER|TTFT_DEBUG|TTFT.*BREAKDOWN' <prefill.log路径>"
```

D 侧同理 grep decode.log 中传输段/NPU load 对应的打点前缀（按该部署实际打点名，先抽样看一眼）。冒烟不命中 → 停下来让用户检查打点部署（kptools-tpsplit-log-trace），不要带着缺口压完整轮。

### 3. 压测后：等静默、停轮询

第二轮 LRU 驱逐发生在压测后段——压测结束不立即收，用静默窗口判定收尾：

```bash
# 先抽样确认驱逐条目实际关键字（默认模式 evict/Evict/EVICT/驱逐/SSD，不符则作第 4 参传入）
ssh <user>@<host> "grep -iE 'evict|ssd' <mooncake_master.log路径> | tail -5"
ssh <user>@<host> "bash /tmp/wait_settle.sh <mooncake_master.log路径> 60"
```

静默通过后**先停轮询再收集**（否则收集时文件还在写）。按 PID 精确停——只结束**本次启动**的轮询进程（启动时写入 `<输出log>.pid`），杀前用 ps 核对进程身份（args 含 poll_ 才杀），同账号并行采集的另一组轮询不受影响：

```bash
ssh <user>@<host> 'for p in /data/offload_watch.log.pid /data/diskstats_*.log.pid; do [ -f "$p" ] || continue; pid=$(cat "$p"); ps -o args= -p "$pid" 2>/dev/null | grep -q poll_ && kill "$pid" && rm -f "$p" || echo "skip stale pidfile $p"; done'
```

（外层用单引号：PowerShell 双引号串会吞 `$`，与"scp 脚本上去再执行"是同一类引号陷阱；远程侧 `$` 需原样传给 bash。）无 pidfile 的历史进程兜底可用 `pkill -f 'poll_offload[.]sh|poll_diskstats[.]sh'`——模式里的 `[.]` 防自匹配（`-f` 按完整命令行匹配，不转义会连带 SIGTERM 承载命令的远端 shell），但按模式杀会波及并行采集的其它组，仅限确认无并行时使用。

### 4. 收集打包

先把原始件按约定名放入 stage 目录（collect_pack.sh 消费），再打包：

```bash
ssh <user>@<host> "mkdir -p /data/kvc_stage && cp <prefill.log> /data/kvc_stage/prefill.log && cp <mooncake_master.log> /data/kvc_stage/ && cp /data/offload_watch.log /data/diskstats_*.log /data/kvc_stage/"
# 可选：写入压测起止时间窗（格式 'YYYY-MM-DD HH:MM:SS'，用于覆盖检查）
ssh <user>@<host> "echo '2026-11-27 14:00:00 2026-11-27 14:30:00' > /data/kvc_stage/test_window"
ssh <user>@<host> "bash /tmp/collect_pack.sh s1 p102 P /data/kvc_stage r1"
scp <user>@<host>:/data/kvc_s1_p102.tar.gz <本地目录>/
```

RoCE CSV（kvc-roce-counter-poll 产物）若有，改名 `roce_*.csv` 放进 stage 根目录，collect_pack 会并入 log/<轮次>/roce/。

**多轮压测（r1/r2/r2b）**：每轮重复"静默判定 → 停轮询 → 收集"，引擎日志按轮放入对应 log/<轮次>/；轮询日志每轮打包时各放一份快照副本（数据自带时间戳，冗余无害、缺失才致命）。若轮询全程未停，至少保证最后一轮包内有全程整份。同一 stage 多次调用 collect_pack 可把多轮累积进同一个包（manifest 按轮各一份）。

### 5. 回传验收

回传后本地核验再交付：包名符合命名约定、tar 可解、manifest_*.json 可解析，并按**逐轮口径**对账文件数：`log/` 树内文件数（manifest_*.json 自身与空目录不计入）== 轮次名最大的 manifest_<轮次>.json 的 `files` 数组长度——多轮包每轮打包登记的是当时已累积的全部 log 文件，故以最大轮次的 manifest 为准（该等式对单轮包同样成立）。

## 完整性口径（collect_pack.sh 内置）

- **硬失败（不产包，退出码 3）**：按侧别缺类（P 缺 prefill/master/offload/diskstats，D 缺 decode/offload/diskstats）、文件为空、必需轮询无采样行（只写表头就退出）、prefill 过滤零命中（打点未生效）、复制失败/打包前核对缺件（源不可读等）、manifest JSON 不可解析
- **记 warn 照常打包**：轮询日志时间窗未覆盖压测起止（起晚了/停早了，部分数据仍有价值）
- manifest_\<轮次\>.json 记录：文件清单（路径/字节数/MD5）、prefill 原始件哈希（原始件不进包）、过滤命令原样、轮询间隔（从日志头部自动提取）、覆盖告警

## 陷阱

- 只收单侧 = 放弃对账（线上放大、P/D 对称性全靠双侧）
- master 记账 655.86GiB 与 offload_watch **P+D 双写总量 704GB 换算后相等**（655.86GiB × 1.0737 ≈ 704GB，对账 skill 锚例即此）；与 **P 单侧** 351.3GB 相差约 2× 属单侧/双侧口径差，不是"换算差之外的口径差"——两侧与 master 都收、本 skill 不换算、不下结论，交对账 skill 判定
- 复用轮次的日志要分目录（r2 / r2b），混目录会导致传输段数对账错误
- prefill 过滤必须**多模式并集**（默认模式含 Delaying free 与 `\[KVC\]`）——单 grep 'TTFT_' 会丢 Delaying free 这类 vLLM 原生行；不含 `[KVC]` 会丢下游 kptools-kvc-structure-analyzer v0 契约的五类结构打点行（过滤件饿死下游结构分析）；过滤模式可用环境变量 KVC_FILTER_PAT 覆盖
- nohup 起轮询后必须回读确认在写；静默通过后先 pkill 轮询再收集
- offload_watch 数据行 bytes=-1 表示 du 失败（目录消失/权限），是对账时要单独标注的异常
- 本机 PowerShell 的 ssh 内联复杂命令会被吃引号/`$`——统一走"scp 脚本上去再执行"

## 姊妹 skill 分工

| 需求 | Skill |
| --- | --- |
| 环境快照（内核/CANN/cgroup/包版本） | kptools-ascend-pd-env |
| RoCE 计数器轮询 CSV | kvc-roce-counter-poll（规划中；roce/ 仅有 CSV 时才创建，落地前包内无该目录） |
| TTFT 打点部署与生效排查 | kptools-tpsplit-log-trace |
| TTFT 解析出表 | kptools-tpsplit-log-analysis |
| TTFT 四件套采集（含 load_balance、压测端 dumpjsonl） | kptools-tpsplit-log-collector；与本 skill 的 prefill/decode 有重叠——两个都要时原始件只收一次、两边各取过滤口径 |
