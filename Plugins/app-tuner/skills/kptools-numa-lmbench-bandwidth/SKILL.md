---
name: kptools-numa-lmbench-bandwidth
description: 当怀疑服务器内存或 NUMA 本地访问异常，需要对指定 NUMA 节点执行有界 lmbench bw_mem rd/wr 带宽压测时使用。动态解析节点 CPU、发现实际二进制、预检内存余量，交付原始日志、JSON 和中文 GB/s 观测上限报告；不修改业务源码，不声称硬件理论峰值或单凭带宽判定硬件故障。
license: MulanPSL-2.0
metadata:
  compatibility: Linux；Python 3.8+；已有 numactl 与 lmbench bw_mem；正式压测需显式授权
  skill_type: tool_assisted
  category: benchmark
  domain: profiling-observability
  version: 1.0.0
---

# 指定 NUMA 节点的 lmbench 读写带宽压测

## 职责与安全边界

对**用户明确指定的 NUMA 节点**执行 `bw_mem rd`／`wr`，测量当前软件可见的数据移动带宽。适用于怀疑内存配置、NUMA 绑定或节点间带宽异常时获取可复现基线，也可用于同机节点或同配置机器间的同口径对照。

本 skill 不修改业务源码、不启停服务、不自动安装软件、不读取无关凭据，也不把带宽值当成内存硬件健康诊断。`rd/wr` 不是顺序逐 word 的 `frd/fwr`，更不是理论峰值测试；完整语义见 [semantics.md](references/semantics.md)。

**默认只预检。** 只有本轮用户明确授权对目标节点施加内存压力后，才在命令中加入 `--execute`。安装软件包需要另一项明确授权，不得由“同意压测”推导。高负载窗口、目标节点和参数均由调用方限定。

## 实时预检

每次运行都重新获取证据，不复用旧拓扑或旧报告：

1. 从 `/sys/devices/system/node/node<N>/cpulist` 读取目标节点 CPU，并与 online CPU、`os.sched_getaffinity(0)` 的当前允许集合求交集；`--cpus` 只能进一步选择该交集的子集。
2. 执行 `numactl -H`，保存原文并交叉核对目标节点 CPU 行。`-C` 使用最终 CPU 集合，`-m` 使用节点 ID；二者不得混用或写死。
3. 依次通过显式 `--bw-mem`、PATH、`rpm -ql lmbench`／`dpkg -L lmbench` 和受控安装路径寻找二进制。多个不同实体会停止并要求显式选择，不任意挑选版本。
4. 预检只解析并记录 `bw_mem` 路径，不执行该程序。只有显式 `--execute` 后才运行无参数接口探针，核对 `-P/-N/size/what` usage；无参数调用的非零退出本身不是失败。
5. 按 `P × 每进程 size + reserve <= 目标节点 MemFree` 做保守内存门限。默认保留 `1g`，估计不含运行时额外开销；不足时不得启动压测。
6. 限制 P、工作集、重复次数、独立轮次和单次超时。超时只清理本脚本创建的进程组，不执行全局 kill 或服务操作。

依赖安装、查找顺序和故障处理见 [preflight.md](references/preflight.md)。

## 用法

以下命令均在本 skill 根目录执行。输出目录必须不存在，脚本不会覆盖旧证据。

先预检 node 1；默认使用节点全部 online／allowed CPU，P 默认等于最终 CPU 数：

```bash
python3 scripts/run_numa_bandwidth.py \
  --node 1 --size 64m --repetitions 5 \
  --output results/node1-preflight
```

核对 `summary.md` 中的节点、CPU 集合、完整计划命令和内存门限后，在获得正式压测授权的同一参数下执行：

```bash
python3 scripts/run_numa_bandwidth.py \
  --node 1 --size 64m --repetitions 5 \
  --execute --output results/node1-run-001
```

需要复现“只使用特定 CPU 子集、P=80”的示例时，先从实时预检确认这些 CPU 确属目标节点，再显式传入；不要照抄其他机器的范围：

```bash
python3 scripts/run_numa_bandwidth.py \
  --node 1 --cpus '<该节点实际CPU集合>' --parallelism 80 \
  --size 64m --repetitions 5 --rounds 3 \
  --execute --output results/node1-p80-r3
```

自动发现存在多个版本时，使用 `--bw-mem /实际路径/bw_mem`；`--numactl` 也可显式指定。仅测读或写使用 `--operations rd` 或 `--operations wr`。

## 输出与结论口径

- `summary.md`：中文预检或实测结论。成功时形如“经本次配置实测，NUMA node 1（CPU 集合 ……）的写带宽观测上限为 xx GB/s，读带宽观测上限为 xx GB/s”。
- `result.json`：节点／online／allowed／usable CPU、完整 argv、P、size、N、独立轮次、二进制路径、内存门限、每次返回码、原始结果行、单位依据和各轮 GB/s。
- `logs/`：`numactl -H`、usage 探针以及每轮独立 stdout/stderr。lmbench 结果可能在 stderr，不能只读 stdout。
- `summary` 只在全部请求轮次成功且每轮都有唯一、正数、有限的两列原生结果时生成。非零退出、超时、格式变化、多结果行、单位不明或部分失败均无成功上限结论。

“观测上限”是当前 P、工作集、N 和独立轮次内的最大值，不是机器理论峰值。解析器不再乘 P，因为 `bw_mem` 已将并行度聚合进原生带宽。size 列用于识别当前二进制的十进制 MB 或二进制 MiB 口径，最终统一换算为十进制 GB/s；原始 token 和数值始终保留。详见 [semantics.md](references/semantics.md)。

退出码：`0=预检就绪或全部实测成功`，`1=预检／负载／解析失败`，`2=参数或输出错误／冲突`，`3=unknown（保留）`，`130=中断`。失败时保留已产生的证据，但不得把部分值包装成完整读写结论。

## 契约回归

```bash
python3 tests/test_contract.py
```

tier-A 使用合成 sysfs 和 fake binary，覆盖动态拓扑、非连续 CPU、路径发现、二义性、内存阻断、stderr、单位、无结果／多结果、部分失败、输出保护和超时进程组清理。fake 结果不是 NUMA 硬件实测。发布前仍需在获授权的真实多 NUMA＋lmbench 环境按 [preflight.md](references/preflight.md) 做 tier-B/C 对照验证。
