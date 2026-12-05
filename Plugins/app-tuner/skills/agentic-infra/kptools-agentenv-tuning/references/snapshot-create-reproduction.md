# snapshot_creation 优化复现协议（agentenv-snapshot-create-optimize）

环境采集使用共享采集器 `collect_environment.sh`（位于同级 skill，从本专项目录执行时为
`../kptools-agentenv-tuning/scripts/collect_environment.sh`），结果契约见共享
`references/validation.md`。
本文件只约定本专项的实验与采样口径。

## 1. 冻结实验身份

每次实验独立 `run_dir`，记录：

- AgentENV 源码 commit、dirty diff、工具链（rust-toolchain）、构建参数；
- CPU 型号/核数/NUMA 拓扑、内存、内核、`work_dir` 所在文件系统与挂载参数、
  存储介质、同机后台负载；
- bench 命令、变体、样本数、warmup、计时字段（pause 墙钟）；
- bench 进程实际 CPU affinity（`taskset -pc <pid>`）——历史采集中 numactl
  绑定未生效导致 plain 变体火焰图缺失，先核对再采样。

宿主机重启、内核/文件系统/非候选配置变化后重建基线。实验臂的代码切换是受控
自变量，允许不同哈希；不能因此禁止 A/B。

## 2. 基准口径

`snapshot_creation` 测对一个运行中沙箱执行 `sandbox.pause()` 的耗时；三变体
串行、各 50 样本，每样本 = 建沙箱 → 置脏 → pause 计时 → 销毁：

| 变体 | 沙箱 | 置脏 | 内存层数据量 |
|---|---|---|---|
| plain | 128 MiB 内存 | 无 | ~49 MiB |
| 1gdisk | 128 MiB 内存 | dd 写盘 1 GiB | ~49 MiB（磁盘脏走 ublk 封存+改名，不在 pause 内批量拷贝） |
| 1gmem | 1.5 GiB 内存 | dd 写内存 1 GiB | ~1 GiB |

指标只取 pause 段。以目标仓库实际 bench 入口与参数为准（`--help` 核对），
不凭本包历史命令臆造参数。跨组对照吞吐可用 `concurrent_pause` /
`capture_throughput`，恢复路径用 `snapshot_resume`（应持平）。

## 3. 构建与切换

```bash
# 目标源码根目录
git status --short
git apply --check /absolute/path/to/optim-snapcrea-01.patch
git apply /absolute/path/to/optim-snapcrea-01.patch
make            # 或按目标 Makefile 的构建目标
```

不执行 git clean/reset；不修改依赖迁就补丁。版本切换用 `git apply -R`
回退或 checkout 到对应 commit，二进制产物记录 SHA256，确保运行进程与实验臂
一致（`/proc/<pid>/exe`）。

## 4. A/B 交错采样

正式对比采用交错配对（多轮 base/candidate 交错，工具支持
`ab_diff.sh -b b1 b2 -a a1 a2` 式 A/BBA block），不要把一批早期 base 重用于
不同日期的 candidate：

- 每臂每变体 ≥50 样本，臂间交错；有条件时 A/BBA 式 block。
- 取中位数与分布，不用单轮均值；保留全部原始样本。
- 记录每轮的后台负载（`top`/`uptime`），异常轮剔除需说明理由并保留数据。

火焰图采集（可选，机理归因用）：`perf` CPU 周期采样（400 Hz）覆盖 bench
全部相关核与 firecracker/ublk 子进程，采样后按调用栈含
`FirecrackerSandbox::pause` 帧重定根提取"严格调用树"，两态同参数采集后做
差分（蓝=变窄）。注意 CPU 口径与墙钟口径分开报告。

lmbench 底价（可选）：`lat_syscall write`、`bw_mem cp` 层级曲线、
`lat_pagefault`，用于核对单次成本与拷贝带宽量级。

## 5. strace 调用计数（批量化直接证据）

```bash
# 汇总脚本在同级 skill kptools-agentenv-tuning 下（源码树与安装树布局相同）。
# -s 0 禁止把快照缓冲区字符串内容写入日志，仅保留调用计数所需信息。
strace --seccomp-bpf -f -s 0 -e trace=pwrite64,process_vm_readv \
  -o /absolute/run/before.strace.log <优化前 bench 命令>
python3 ../kptools-agentenv-tuning/scripts/count_syscalls.py --strace /absolute/run/before.strace.log \
  --output /absolute/run/counts.before.json
strace --seccomp-bpf -f -s 0 -e trace=pwrite64,process_vm_readv \
  -o /absolute/run/after.strace.log <优化后 bench 命令>
python3 ../kptools-agentenv-tuning/scripts/count_syscalls.py --strace /absolute/run/after.strace.log \
  --output /absolute/run/counts.after.json
python3 ../kptools-agentenv-tuning/scripts/count_syscalls.py --compare \
  /absolute/run/counts.before.json /absolute/run/counts.after.json
```

归档前检查日志不包含快照数据；若所用 strace 版本不支持 `-s 0`，停止采集并更换
支持该参数的版本，不得退回到可能记录缓冲区内容的命令。两态各跑一次。预期：
pwrite64 调用次数比（before/after）约 32，且优化后 99% 以上为 1 MiB；
process_vm_readv 调用次数比在连续置脏负载下约 28。计数特征不成立时先核对置脏方式与
补丁是否真正生效，再谈性能数字。

## 6. 报告要求

`run_dir/REPORT.md` 按共享结果契约组织，另需包含：补丁与 SHA256、环境快照、
每臂每变体原始分布、中位数对比与降幅、strace 计数对比、（可选）火焰图差分
结论、`snapshot_resume` 回归结果、局限声明（离散脏区间、平台未证）与回退命令。
