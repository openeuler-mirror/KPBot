---
name: operator-stage-profiling
description: 对 CPU 推理算子进行热点采样与内部阶段归因，区分构造、分配清零、布局转换、权重打包、计算和线程调度成本。适用于 KDNN 等 C++ 后端的性能瓶颈定位，尤其是算子总耗时高但核心计算并非主因的场景。
license: MulanPSL-2.0
compatibility: Linux CPU / AArch64; requires perf for hardware sampling (CSV stage aggregation requires only Python 3 stdlib).
metadata:
  skill_type: diagnostics
  domain: pytorch-inference
---

# CPU 算子阶段性能归因

先观察实际热点，再为未能解释的成本增加最少阶段观测。将诊断构建与正式计时分开，定位结果用无插桩构建复验。

## 采样与汇总示例

在 Linux 上安装 `perf` 并确认有权采样目标进程。等被测进程完成预热后，从本技能目录运行[热点采样脚本](scripts/sample_cpu.sh)，将 `$pid` 设为实际 PID：

```bash
bash scripts/sample_cpu.sh "$pid" cpu-sample 10 cycles:u 99
```

在 10 秒窗口内保持负载运行。新建目录中的 `perf.data` 是原始样本，`hotspots.txt` 是按符号汇总的报告。若硬件不提供 cycles 事件，可显式选择 `cpu-clock:u`，此时统计的是运行时间采样。若缺少 `perf` 或无采样权限，记录该缺口并改用阶段计时或框架 profiler，不自行修改系统 `perf_event_paranoid` 等内核配置。报告可能含进程、库和私有符号名称，对外分享前选取必要条目。

阶段边界由被测算子标记。对同一形状与布局，把记录写成如下 CSV，时间单位为纳秒；`call` 在文件中唯一标识一次算子调用，`kind=wall` 是整个阶段经过时间，`kind=worker` 是单个工作线程在该阶段的耗时：

```csv
call,stage,kind,duration_ns
1,total,wall,3000000
1,gemm,wall,2000000
1,gemm,worker,1700000
1,gemm,worker,1800000
```

用[阶段汇总脚本](scripts/summarize_stages.py)生成各阶段的调用次数、每调用中位数和最大值：

```bash
python3 scripts/summarize_stages.py stages.csv > summary.csv
```

示例中 GEMM 墙钟为 2 ms，两线程累计为 3.5 ms。脚本先按调用汇总 worker 时间，再对不同调用求中位数；同一调用、同一阶段只接受一条 wall 记录。不同形状、线程配置或冷热状态分别汇总。

从热点选择要插桩的阶段，按[阶段计时口径](references/stage-timing.md)区分累计工作量与关键路径，最后用无插桩构建复验。运行 `python3 cases/parallel-timing/run.py` 可复验[并行计时用例](cases/parallel-timing/case.yaml)，无需 perf 权限。

