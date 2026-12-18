# 采集项参数、产物与降级

> 来源：`env-check-tool/profiling/*.sh`（https://gitee.com/cirtus260/env-check-tool）。
> 统一入口：`scripts/collect.sh`。所有输出路径由编排器指向 `<run-dir>/<item>/`。

## ps_threads

| 项 | 内容 |
|---|---|
| 目标 | PID（必填，否则 skipped） |
| 脚本 | `scripts/profiling/ps_threads.sh -p <PID> -o <run-dir>/ps_threads` |
| 产物 | `threads.txt`：pid/tid/pcpu/pmem/time/stat/comm |
| 依赖 | `ps` |
| 降级 | PID 缺失或不存在 → skipped |

## thread_affinity

| 项 | 内容 |
|---|---|
| 目标 | PID |
| 首选 | `kptools-thread-affinity-collector/scripts/collect.sh -p <PID> -T <sec> --out <run-dir>/thread_affinity/trace --quiet` |
| 回退 | 有 PID 时 `scripts/profiling/affinity.sh -p <PID> ...`，否则 `-n <进程名>`；`-o <run-dir>/thread_affinity -d <sec> -i 1` |
| 产物 | 首选：`trace/samples.jsonl`、`trace/topology_raw.txt`、`trace/trace.log`；回退：`summary_table.txt`、`parent_info.txt`、`snapshot_*.txt` |
| 依赖 | 首选无额外依赖；回退需要 `taskset`、`ps` |
| 降级 | PID 与进程名都缺失 → skipped；首选输出目录会先清理 `trace/` |

首选模式提供时间序列，供 `kptools-thread-affinity-analyzer` 消费；回退模式是一次性亲和性汇总。

## perf_hotspot

| 项 | 内容 |
|---|---|
| 目标 | PID |
| 脚本 | `scripts/profiling/perf_hotspot.sh -p <PID> -d <sec> -o <run-dir>/perf_hotspot [-F <FlameGraph>]` |
| 产物 | `perf.data`、`hotspot_report.txt`、`hotspot_nostack.txt`、`dso_report.txt`、`flat_report.txt`；有 FlameGraph 时 `flamegraph.svg` |
| 依赖 | `perf`；非 root 时 `perf_event_paranoid<=1` |
| 降级 | perf 缺失、非 root 且 paranoid>1 → skipped |

火焰图目录通过环境变量 `FLAMEGRAPH_DIR` 提供，需包含 `flamegraph.pl` 与 `stackcollapse-perf.pl`。

## pyspy

| 项 | 内容 |
|---|---|
| 目标 | PID（必须是 Python 进程） |
| 首选 | `kptools-py-spy/scripts/collect.sh -p <PID> -d <sec> --format flamegraph -o <run-dir>/pyspy/pyspy.svg` |
| 回退 | `scripts/profiling/pyspy_record.sh -p <PID> -d <sec> -o <run-dir>/pyspy/pyspy.svg` |
| 产物 | 首选：`pyspy.svg`；回退：`pyspy.svg` + `pyspy.svg.log` |
| 依赖 | `py-spy`、ptrace 权限 |
| 降级 | py-spy 缺失 → skipped；非 Python 进程 → failed（日志保留） |

## austin

| 项 | 内容 |
|---|---|
| 目标 | PID |
| 脚本 | `scripts/profiling/austin_prof.sh -p <PID> -t <sec> -o <run-dir>/austin` |
| 产物 | `<pid>.austin`；安装 `austin2speedscope` 时 `<pid>.json`（speedscope） |
| 依赖 | austin >= 3.6.0（低于 3.6.0 脚本失败；3.6+ / 4.x 可用）；austin2speedscope 可选 |
| 降级 | austin 缺失 → skipped；低于 3.6.0 → failed |

## disk_io

| 项 | 内容 |
|---|---|
| 目标 | 无 |
| 脚本 | `scripts/profiling/disk_io.sh -o <run-dir>/disk_io --phase <before|during|compare> -d <sec> -i 1` |
| 产物 | `before.txt`、`during.txt`、`compare_table.txt` |
| 依赖 | `iostat`（sysstat） |
| 三阶段 | `compare` 只读取同一目录下 before/during，不重新采样 |
| 降级 | iostat 缺失 → skipped；缺少 before/during → compare 失败并保留日志 |

> 已修复上游 `printf | grep -q` 在 `set -o pipefail` 下因 SIGPIPE 误判的问题，改为 here-string。

## net_dev

| 项 | 内容 |
|---|---|
| 目标 | 无 |
| 脚本 | `scripts/profiling/net_dev.sh -o <run-dir>/net_dev --phase <phase> -d <sec> -i 1` |
| 产物 | `before.txt`、`during.txt`、`compare_table.txt` |
| 依赖 | `sar`（sysstat） |
| 降级 | sar 缺失 → skipped；权不足导致无 Average 行 → failed |

## mem_affinity

| 项 | 内容 |
|---|---|
| 目标 | 进程名（compare 阶段不需要） |
| 脚本 | `scripts/profiling/mem_affinity.sh -n <进程名> -o <run-dir>/mem_affinity --phase <phase>` |
| 产物 | `before_pid_*.txt`、`during_pid_*.txt`、`compare_table.txt` |
| 依赖 | `numastat`（numactl）、`taskset` |
| 降级 | numastat 缺失 → skipped；before/during 缺进程名 → skipped |

## npu_util

| 项 | 内容 |
|---|---|
| 目标 | 无 |
| 脚本 | `scripts/profiling/npu_util.sh -t <sec> -o <run-dir>/npu_util` |
| 产物 | `npu_smi.txt`（`npu-smi info watch` 原始输出 + 汇总） |
| 依赖 | `npu-smi` |
| 降级 | npu-smi 缺失 → skipped |

更细的 NPU 指标（功耗/温度/HBM/拓扑/HCCS）可用 `kptools-ascend-smi`；本项只做利用率时间序列。

## ub_bandwidth

| 项 | 内容 |
|---|---|
| 目标 | 无 |
| 脚本 | `scripts/profiling/ub_bandwidth_monitor.sh -t <sec> -o <run-dir>/ub_bandwidth` |
| 产物 | `ub_bandwidth.txt`（每轮时间戳 + `ubctl` 输出） |
| 依赖 | `ubctl` |
| 降级 | ubctl 缺失 → skipped |

采样命令固定为 `ubctl -c 0 -d 1 -m d1 -p 0 -t 100 -f performance`（见脚本）。`-t 0` 表示不限时长，生产环境建议显式给时长。

## npu_profiling

| 项 | 内容 |
|---|---|
| 目标 | vLLM 服务地址 |
| 委托 | `kptools-ascend-profiling/scripts/collect.sh` |
| 流程 | `pt-start -u <url> -o <run-dir>/npu_profiling/control` → 等待 `duration` → `pt-stop -u <url>` → 可选 `pt-analyse -d <profile-data-dir>` |
| 产物 | `start.log`、`stop.log`、可选 `analyse.log`、`control/` |
| 依赖 | 服务以 `--profiler-config` 启动；analyse 需 torch_npu |
| 降级 | 无 `--url` → skipped；协同 skill 未安装 → skipped |

> `pt-start` 的 `-o` 只是本地控制记录目录；真正的 trace 产物在服务端 `torch_profiler_dir`，
> 需要用户通过 `--profile-data-dir` 指向它才会执行 analyse。

## topdown

| 项 | 内容 |
|---|---|
| 目标 | 无（系统级 topdown） |
| 委托 | `kptools-devkit/scripts/run_devkit.sh tuner top-down -d <sec>` |
| 产物 | devkit 在 `<run-dir>/topdown/` 下生成的报告/结果包 |
| 依赖 | devkit 已部署（`discover_devkit.sh --path` 成功） |
| 降级 | skill 未安装、devkit 未部署 → skipped |

## cpu_util

| 项 | 内容 |
|---|---|
| 目标 | 无 |
| 委托 | `kptools-nmon/scripts/collect.sh -d <sec> -i 1 --json -m <run-dir>/cpu_util` |
| 产物 | `nmon.json`（nmon collect JSON envelope）、`collect.log`、nmon 数据文件 |
| 依赖 | `nmon` |
| 降级 | nmon 缺失或 kptools-nmon 未安装 → skipped |

## manifest A.2 契约

`manifest.json` 顶层字段：

| 字段 | 说明 |
|---|---|
| `schema_version` | 契约版本，当前为 1 |
| `tool` | 固定 `kptools-perf-collect` |
| `run_dir` / `dry_run` / `phase` | 运行目录、是否 dry-run、本阶段（before/during/compare） |
| `target` | `pid`/`name`/`cmdline`/`start_time`/`duration_s` |
| `environment` | 内核、架构、perf_event_paranoid 与工具可用性 |
| `requested_items` / `items` | 本阶段请求项与逐项 `status/cmd/files/note`（顶层 `items` 为跨阶段合并视图） |
| `degradations` | 跳过/降级原因 |
| `phases` | 各阶段独立的 `target`/`requested_items`/`items`，复用 `--run-dir` 时保留历史 |
