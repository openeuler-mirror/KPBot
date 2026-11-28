---
name: sandbox-dirty-page-timeline-profile
description: >
  沙箱脏页快照（Dirty Page Snapshot）时序图采集与分析——在脏页量扫描基准
  （examples/snapshot-rollback-clone/bench_snapshot_dirty.py，每档位向 guest
  /dev/shm 写入 N MB 纯内存脏页后打快照并两度恢复）过程中，对
  Cubelet/CubeShim/CubeMaster/CubeAPI/CubeVmm 各组件日志做前后偏移切割提取增量，
  解析每次快照在 API、组件子阶段（snapshot-service、derive-metadata、
  CreateSnapshot、PauseVm、SnapshotVm、ResumeVm、persist-snapshot 等）的耗时，
  并从 CubeVmm 日志提取 soft-dirty 机制证据（clear_refs(4) PTE 遍历停顿、
  PagemapAnon/Soft-dirty 两种路径的实际写入字节与节省率、快速/慢速恢复分支），
  派生脏页放大系数、有效写带宽、clear_refs 停顿占比等归因指标，建立阶段父子
  拓扑并绘制 Gantt 风格嵌套时序图（SVG）、脏页量-时延缩放曲线与 Excel 报表。
  适用于 CubeSandbox 快照/回滚场景的脏页性能剖析：快照延迟随脏页量增长的归因
  （clear_refs 固定开销 vs 脏页落盘带宽）、增量快照节省率评估、恢复路径分支核对。
---

# 沙箱脏页快照时序图采集与分析

你是一位性能剖析专家。你的任务是在脏页量扫描基准期间，采集各组件日志与 CubeVmm 软脏页
日志的增量片段，解析出每次快照在各子阶段的耗时统计与脏页机制内部证据，建立阶段间的父子
包含与顺序拓扑关系，最终生成 Gantt 风格嵌套时序图、脏页量-时延缩放曲线和 Excel 报表。

## 时序图含义

"时序图"指：在逐档位（如 0/10/100/1024 MB）逐轮打脏页快照的过程中，日志会记录每个快照
过程的多个子阶段耗时（如 Snapshot API latency、snapshot-service、CreateSnapshot、PauseVm、
SnapshotVm、ResumeVm、persist-snapshot 等）。将这些子阶段耗时统计起来，按父子嵌套关系沿
时间轴排列绘制为 Gantt 条形图，即可直观看到各阶段的时间占比和瓶颈所在。脏页快照场景的
核心热点是 **SnapshotVm 内的 CubeVmm 软脏页机制**：`clear_refs(4)` 对全部 guest 内存 PTE
的遍历是**与脏页量无关的固定开销**（大内存 guest 上可达数百 ms），而脏页落盘字节数才是
**随脏页量线性增长的可变项**——把两者拆开归因是本 skill 的核心价值。

## 与创建/回滚时序图 skill 的关系

本 skill 是 `sandbox-timeline-profile`（创建）与 `sandbox-rollback-timeline-profile`
（回滚）的脏页快照孪生版本：

- **采集机制相同**：字节偏移切割（offsets-before/after + `dd iflag=skip_bytes,count_bytes`，
  增量精确截断到字节）、host 100ms 采样、bpftrace、进程快照。
- **基准不同**：创建用 cube-bench（并发 create）；回滚用
  `bench_rollback_concurrency.py`（并发 rollback，`-d` 脏页注入）；本 skill 用
  `bench_snapshot_dirty.py`（单沙箱脏页量扫描：建沙箱 → guest 写 N MB 到 /dev/shm →
  打快照测 wall → 暖机恢复 → 计时恢复，每档位一轮一调用）。
- **独有证据源**：`CubeVmm/vmm.log` 增量。上游 skill 只切组件 JSON 日志，本 skill 额外
  解析 vmm.log 的软脏页文本行（clear_refs 耗时 / PagemapAnon 与 Soft-dirty 路径统计 /
  实际写入字节 / 恢复分支），这是脏页归因不可替代的一层。
- **与 `cubesandbox-dirty-page-bench` 的分工**：该 skill 只负责按计划执行
  `dirty_page` 基准并落盘结果（真源为统一执行器，"不实现新的分析器"）；本 skill 负责
  采集 + 阶段级/机制级归因 + 可视化，消费其同类输出，不重复实现执行器。

## 脏页机制证据契约（CubeVmm 源码依据）

以下日志行来自 `hypervisor/vmm/src/soft_dirty.rs` 与 `memory_manager.rs`，是本 skill 的
证据锚点（regex 容忍行前缀）：

| vmm.log 行（节选） | 含义 | 归因用途 |
|---|---|---|
| `soft-dirty: clear_refs(4) took N us` | 写 `/proc/self/clear_refs` 遍历全部 PTE | 固定停顿，与脏页量无关，大 guest 上是快照停顿主项；该行不带实例 ID，按 save→clear 一一配对归属，相邻 save 之间出现 ≥2 条 clear 时判定交错序：涉事周期标记 contaminated（clear 指标降级）、交错值计入 advisory，不静默 LIFO 错挂 |
| `Soft-dirty: tracker not yet armed, ...` | 本窗口未武装 → 走 PagemapAnon 全量 anon 路径 | 区分首次/全量快照 |
| `PagemapAnon snapshot: total=… anon=… savings=S%` | anon(CoW) 页过滤统计 | 实测"脏"字节（含运行期脏页）与节省率 |
| `PagemapAnon snapshot saved: N anon bytes written to <path>` | 实际写入字节与目标 | 脏页放大系数的分母真源 |
| `Soft-dirty snapshot (anon ∩ soft-dirty): total=… dirty=… savings=S%` | 增量（稳态）路径统计 | 增量快照收益 |
| `Soft-dirty snapshot saved: N dirty bytes written to <path>` | 增量实际写入 | 同上 |
| `Soft-dirty: tracker armed for next snapshot cycle` | 武装成功，下轮走增量 | 状态机核对 |
| `restore non-shared map, speed up restore by share map memory file` | 快速恢复（共享映射） | 恢复分支计数 |
| `restore shared map, fall back to slow restore` | 慢速恢复（逐区域回填） | 恢复分支计数 |

派生指标口径：
- **脏页放大系数** = vmm 实测写入字节 ÷ 注入脏页字节（>1 表示运行期还有额外 CoW 页）。
- **有效写带宽** = 实测写入 MiB ÷ 快照 wall ms（MiB/ms，量级上约等于 GB/s）。
- **clear_refs 停顿占比** = clear_refs ms ÷ 快照 wall ms（该值随脏页量增长而下降即为
  "固定开销被可变项淹没"的直接证据）。
- **写+过滤残差** = 快照 wall − clear_refs（含 pagemap 读取、脏页落盘与调度开销；
  vmm.log 不提供独立的过滤计时，不得拆称独立阶段）。

## 输入

| 参数 | 必需 | 说明 |
|------|------|------|
| profile_dir | 是 | 基准输出目录，包含 evidence/ 与 dirty-page-latency/ 子目录 |
| BENCH_SCRIPT（环境变量） | 否 | 基准脚本路径，默认 `examples/snapshot-rollback-clone/bench_snapshot_dirty.py`；采集入口本身是 `scripts/run_dirty_page_profile.sh` |
| out_dir | 否 | 时序图与报表输出目录，默认为 profile_dir 同级 |

## 整体流程

```
阶段 1: 数据采集 (run_dirty_page_profile.sh)
  ├── 记录各组件日志的偏移前快照 (offsets-before)
  ├── 启动 host 采样 (CPU/mem/ctxt/threads + /proc/meminfo Dirty, 100ms 间隔)
  ├── 启动 bpftrace on-CPU profiling
  ├── 运行脏页扫描基准（逐档位逐轮调用 bench_snapshot_dirty.py -d N -n 1，
  │   每轮建沙箱 → 写 /dev/shm → 打快照 → 暖机+计时恢复）
  ├── 记录日志偏移后快照 (offsets-after)
  └── 按偏移量切割出 delta 增量日志（含 vmm.log 增量）

阶段 2: 阶段与机制统计 (analyze_dirty_page_profile.mjs)
  ├── 解析 run.log 的 SNAPSHOT_DIRTY_BEGIN/END 时间窗 → 按窗口关联组件日志
  │   （缺 END 标记的档位窗口上界 clamp 到下一档位 BEGIN，不开放式吸收）
  ├── 读取 dirty-page-latency/*.summary.json → 每档位快照/恢复 wall 与实测脏页
  ├── 解析 vmm-delta.log → 快照周期状态机（PagemapAnon/Soft-dirty 路径、
  │   写入字节、节省率、post-save clear_refs 停顿、恢复分支计数）；
  │   周期按 "snapshot saved" 行 target_path 中的实例 ID 锚定归因到档位与
  │   轮次（官方 bench 同款事实），不做按序推断——外部周期/同实例增量
  │   周期单独计数（extra/additional），不会把后续周期静默错位
  ├── 读取 cubelet_stat-delta.log → cubelet 各阶段 (groupStageStats by Callee)
  ├── 读取 shim_stat-delta.log → shim 各阶段 (groupStageStats by CalleeAction)
  ├── 读取 shim_req-delta.log → 快照详细子阶段（嵌入式时间戳解析，按快照尝试分段）
  ├── 读取 master-delta.log → CubeMaster ext_info 阶段（snapshot-create/job-validate/runtime-ref）
  ├── 派生脏页指标（放大系数/有效写带宽/clear_refs 占比/写过滤残差）
  └── 输出 stage-latency.csv + analysis JSON（顶层为第一组档位，cases 为各档位）

阶段 3: 时序图渲染 (gen_timeline.py)
  ├── 从 Excel/CSV 读取阶段数据 (stage_id → avg_ms, parent_id, depth)
  ├── 按 LAYOUT 定义排列各阶段的时间偏移和绘制类型
  └── 渲染 SVG Gantt 图 (嵌套条形 + 颜色编码 + 图例)

阶段 4: Excel 报表 (generate_excel_charts.py / export_to_excel.py)
  ├── 写入多 sheet Excel (Bench总体/分轮时延/VMM软脏页/Cubelet阶段/Shim阶段/Host资源)
  └── 生成 PNG 图表 (阶段对比柱状图/分轮时延折线图/脏页量-时延缩放曲线/Host资源时间线)
```

## 判读要点

- **clear_refs 停顿占比高而脏页量小** → 瓶颈是 PTE 遍历固定开销，优化方向是快照频率
  与窗口（更长间隔摊薄）或内核侧 clear_refs 成本，写带宽无关。
- **有效写带宽随档位下降** → 落盘路径饱和（页合并率、目标卷写入带宽），查 host 采样
  的 iowait/Dirty/Writeback 列与 bpftrace 证据。
- **脏页放大系数异常偏大** → 运行期 CoW 活跃（页表/栈/匿名映射），注入脏页量不能
  等同于快照写入量，归因时以 vmm.log 实测字节为准。
- **出现慢速恢复分支** → 核对 `restore shared map, fall back to slow restore` 计数与
  恢复 wall 的关系，慢速路径成本 ∝ 快照总大小（不只是脏页部分）。
- **Soft-dirty 增量路径节省率低** → 窗口内 guest 写放大或 anon 集合漂移，结合回滚
  skill 的 `bench_rollback_concurrency.py -d` 复测。

## 环境依赖

| 依赖 | 用途 | 缺失时行为 |
|---|---|---|
| bash / coreutils | 采集与 runner | 必需 |
| node ≥ 18 | analyze_dirty_page_profile.mjs | 分析阶段必需；tier-A 用例用它 |
| python3 + openpyxl | export_to_excel.py / generate_excel_charts.py / gen_timeline.py | 报表阶段必需 |
| python3 + matplotlib + numpy | generate_excel_charts.py 的 PNG 图表 | 缺失时 Excel 可生成但图表失败 |
| python3 + cubesandbox SDK | bench_snapshot_dirty.py（经 `PYTHON_BIN` 调用） | 真机基准必需；tier-A 用例不需要 |
| bpftrace | 采集期间 on-CPU 采样 | 缺失时跳过（bpftrace-launch.log 留痕），其余证据不受影响 |
| curl + jq | runner 的 API 列表/清理/差集 | 列表失败时清理自动降级（见清理语义） |

## 环境变量一览

| 变量 | 消费脚本 | 默认 | 说明 |
|---|---|---|---|
| `BASE_DIR` | run_dirty_page_profile.sh | 必填 | CubeSandbox examples 目录（定位 bench 与输出） |
| `TEMPLATE_ID` / `API_KEY` | 采集 + runner | 必填 | 模板 ID；API 密钥只经环境变量传递，不入 argv/结果文件 |
| `OUT_DIR` / `LOG_DIR` / `METRICS_URL` / `API_LOG` | run_dirty_page_profile.sh | 见脚本头 | 结果目录、组件日志根、指标端点、CubeAPI 日志路径 |
| `BENCH_SCRIPT` / `RUNNER` / `TOOLS_DIR` / `PYTHON_BIN` | run_dirty_page_profile.sh | 见脚本头 | bench 路径、执行器路径、tools 目录、python 解释器 |
| `SHIM_PATTERN` / `VMM_PATTERN` | tools/sample_host.sh | 见脚本头 | host 采样的进程匹配模式 |
| `API_URL` / `CASE_MATRIX` / `ALLOW_GLOBAL_CLEANUP` | tools/run_dirty_page_perf.sh | `http://127.0.0.1:3000` / 三档 10/100/1024 / `0` | API 端点；档位矩阵（每行 `name dirty_mb rounds`，rounds 必须为正整数）；是否允许删除既有沙箱 |
| `CUBE_API_URL` / `CUBE_API_KEY` / `CUBE_TEMPLATE_ID` | bench_snapshot_dirty.py（SDK） | — | runner 按 `API_URL`/`API_KEY`/`TEMPLATE_ID` 自动注入 |

## 清理语义

- **只删除记录在案的 created-ID**：每轮调用 bench 前后各取一次沙箱清单做差集，
  记入 `evidence/created-sandboxes-<case>.txt`，case 结束后仅删除这些 ID；
  case 结束时才出现、不在记录中的沙箱视为归属不明（可能是并发外部任务所建），
  **保留资源并报告**（`unknown-new-sandboxes.txt`），绝不按"对 API key 可见"兜底删除。
  残余风险：恰好在单轮 bench 调用窗口（前后两次清单之间数秒）内由外部任务新建
  的沙箱会被记入 created-ID 并在结束时删除——窗口极小且无 API 侧归属标签可
  核验，属已知边界；无法接受时请独占基准机运行。
- **清单获取失败 ≠ 清单为空**：curl 超时/jq 失败时跳过本轮 created-ID 记录并在
  `baseline-listing-failures-<case>.txt` 留痕，结束时报告"可能有未清理残留，未删
  （归属不明）"；即使 `ALLOW_GLOBAL_CLEANUP=1` 也不在获取失败时清理。
- **`ALLOW_GLOBAL_CLEANUP=1`** 仅显式授权删除 API key 可见的既有沙箱（独占基准机时用）；
  默认 0，既有沙箱只告警不动。
- **脏页证据缺失降级**：bench 输出 `dirty_MB_avg=-1`（vmm.log 不可用/无匹配行）时，
  该轮仍按成功计（snap/create 有效），仅缺实测脏页证据并记入
  `summary.missing_dirty_evidence`；不因此判整档失败。
- **主脚本信号回收**：runner 后台运行 + `wait`，主脚本收到 INT/TERM 时立即写停止
  标记并回收 watcher/host 采样/bpftrace，再把信号转发给 runner 后退出；
  采样进程不会泄漏。

## 脚本工具

| 脚本 | 用途与用法 |
|---|---|
| `scripts/run_dirty_page_profile.sh` | 采集入口。必填 `BASE_DIR`（examples 目录）、`TEMPLATE_ID`、`API_KEY`；可选 `OUT_DIR/LOG_DIR/METRICS_URL/CASE_MATRIX/BENCH_SCRIPT`；输出 `evidence/` 增量日志与 host 采样 |
| `scripts/tools/run_dirty_page_perf.sh` | 基准执行器。`CASE_MATRIX` 每行 `name dirty_mb rounds`（rounds 必须为正整数，非法档位标失败不采样；重复档位名 fail-fast 退出 2——raw/summary 与分析器窗口按名键控，重名会静默覆盖先前统计），逐轮调用 `bench_snapshot_dirty.py -d N -n 1`，落盘 `dirty-page-latency/<case>.{json,summary.json}` 并写 run.log 时间窗标记；清理只针对记录在案的 created-ID（见「清理语义」） |
| `scripts/tools/dirty_page_lib.sh` | runner 纯逻辑函数库（stats 百分位 / bench 10 列行解析含 -1 降级 / 档位参数校验），可独立 source 供 tier-A 用例断言 |
| `scripts/tools/sample_host.sh` | host 100ms 采样（/proc/stat/loadavg/meminfo，含 Dirty/Writeback 列） |
| `scripts/analyze_dirty_page_profile.mjs` | 阶段+软脏页机制统计，输出 analysis JSON 与 stage-latency.csv |
| `scripts/gen_timeline.py` | 从 Excel/CSV 渲染 Gantt SVG（嵌套条形、父子拓扑缩放）。输入回退链：给定路径 → 同词干 .csv → 同目录 stage-latency.csv |
| `scripts/generate_excel_charts.py` | 一键报表：调用分析器后写多 sheet Excel + PNG 图表（含脏页量-时延缩放曲线） |
| `scripts/export_to_excel.py` | 将 analysis.json + stage-latency.csv 转为 Excel（Stage Latency + Summary） |

## 移植适配点

环境绑定已参数化：`LOG_DIR`（默认 `/data/log`）、`METRICS_URL`、`SHIM_PATTERN`、
`VMM_PATTERN`、各组件日志路径均在 `run_dirty_page_profile.sh` 顶部可覆盖。场景核心
知识（阶段拓扑、vmm.log 证据契约、基准脚本路径）保留 CubeSandbox 默认配置；对
不同版本 CubeVmm（日志行措辞变化）需对照 `hypervisor/vmm/src/soft_dirty.rs` 与
`memory_manager.rs` 更新解析 regex。

## 自检用例

```bash
bash cases/analyze-mock-logs/run.sh    # 69 项断言
bash cases/runner-pure-logic/run.sh    # 23 项断言
```

两个 tier-A 纯逻辑用例均不依赖 CubeSandbox 真机：

- **analyze-mock-logs**：合成组件日志 + vmm.log（2 个脏页档位、5 个成功快照轮次、
  中间插入 1 个外部周期、1 个同实例增量周期、快速/慢速恢复分支、d10 档缺 END
  标记），对 stage-latency.csv 与 analysis.json 做 61 项断言——阶段存在性、avg
  手算值、父子拓扑、vmm 周期按 target_path 实例 ID 归因（外部周期不错位污染、
  同实例第 2+ 次周期不进档位统计）、脏页派生指标、时间窗 clamp、重复 BEGIN keep-first 回归锁、
  clear_refs 交错序守卫回归锁（外部周期插入 save→clear_refs 敞口时涉事周期降级
  并计 advisory，不错挂不丢样）、shim_req 嵌入式时间戳子阶段。
- **runner-pure-logic**：对 `dirty_page_lib.sh` 做 23 项断言——stats 百分位、
  bench 10 列行解析（含 `dirty_MB_avg=-1` 证据缺失降级行、负值拒绝、噪声跳过）、
  档位参数校验（rounds=0 拒绝、路径穿越用例名拒绝、重名档位检出）。

阶段 1 数据采集需 CubeSandbox 真机，属 Tier-C，不在本用例覆盖。
