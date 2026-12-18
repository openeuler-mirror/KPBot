# 安装、实时预检与现场验收

## 依赖与授权

运行脚本需要 Linux、Python 3.8+、`numactl` 和可执行的 `bw_mem`。脚本不会调用包管理器。若目标机缺依赖，先取得**独立安装授权**，再按实际发行版和已配置软件源选择命令，例如：

```bash
# openEuler／部分 RPM 系统，按系统实际可用命令二选一
sudo dnf install lmbench numactl
sudo yum install lmbench numactl

# Debian／Ubuntu
sudo apt-get install lmbench numactl
```

包名和仓库可用性以目标 OS 为准；不要把示例命令当成所有系统的安装保证。安装后仍须运行预检，不以包管理器退出 0 代替二进制和拓扑验收。

## bw_mem 发现顺序

1. `--bw-mem` 显式路径；必须是可执行普通文件。
2. PATH 中的 `bw_mem`。
3. `rpm -ql lmbench` 或 `dpkg -L lmbench` 文件清单中 basename 为 `bw_mem` 的可执行文件。
4. `/opt/lmbench`、`/usr/lib/lmbench`、`/usr/lib64/lmbench`、`/usr/local` 的少量受控路径及一层架构目录。

不同构建可能位于 `/opt/lmbench/bin/bw_mem`、`/usr/bin/bw_mem` 或 `/usr/lib/lmbench/bin/<架构>/bw_mem`。Debian 包文件清单可在 [packages.debian.org](https://packages.debian.org/sid/amd64/lmbench/filelist) 查看，但目标机仍以现场发现为准。

所有候选先 `resolve()` 去重。多个不同实体、找不到或不可执行都会停止；报告列出候选或搜索范围，调用方用 `--bw-mem` 消除二义性。不要按目录名字典序随意选一个版本。

## 拓扑算法

- 节点来源：`/sys/devices/system/node/node<N>/cpulist`。
- 执行来源：上述节点 CPU ∩ `/sys/devices/system/cpu/online` ∩ 当前进程 affinity。
- 用户 `--cpus`：只能选交集子集；包含节点外、offline 或当前不允许的 CPU 会失败。
- 交叉核对：`numactl -H` 的 `node N cpus:` 是空格分隔 ID，而 sysfs 是逗号／连字符 cpulist，二者分别解析。允许 numactl 报告与节点 cpulist或其 online 交集一致；其他差异停止，不继续猜绑定范围。
- 最终 argv：`numactl -C <usable-cpulist> -m <node-id> <bw_mem> -P <P> -N <N> <size> <rd|wr>`。

`-C` 是 CPU 集合，`-m` 是 NUMA 节点 ID。脚本只记录 numactl 已按该命令执行，不声称独立验证了每个页面的 NUMA 本地性；如需页面级证据，应另做 `numastat`／页面映射等授权采集。

## 有界参数与内存门限

| 参数 | 默认 | 有界规则 |
| --- | --- | --- |
| P | 最终 usable CPU 数 | 1–1024，且不能超过 usable CPU 数 |
| size | 64m | 每进程 1m–16g，k/m/g 为二进制后缀 |
| N | 5 | 1–100，是 bw_mem 内部测量重复次数 |
| rounds | 1 | 1–10，每操作独立进程轮次 |
| operations | wr,rd | 仅 wr、rd，去重且按请求顺序执行 |
| timeout | 300 秒 | 每个 bw_mem 进程 1–3600 秒 |
| memory-reserve | 1g | 目标节点 MemFree 的额外保留量，最大 64g |

正式执行前必须满足：

```text
P × size_bytes + reserve_bytes <= node MemFree
```

例如 P=80、size=64m 时，仅 rd/wr 主 buffer 估计为 5 GiB；这不是完整 RSS 承诺，运行时仍有额外开销。脚本采用目标节点 `MemFree` 而非把 cache 全加回，属于保守预检。门限不足时减少 P／size 或由系统负责人释放内存，不绕过检查。

每个负载使用独立进程组；超时、中断或异常只 SIGKILL 本脚本新建的进程组并有限等待回收。不会执行 `pkill bw_mem` 等可能影响其他任务的命令。输出目录必须全新，已有文件或符号链接路径均拒绝覆盖。

## 现场 tier-B/C 验收清单

离线 fake 测试不能替代真实工具链和 NUMA 硬件验收。在获授权窗口内：

1. 记录 OS、lmbench 包／构建来源和实际二进制路径，运行一次默认预检。
2. 对比报告中的节点 cpulist、online／affinity 交集与人工 `numactl -H`、`lscpu` 证据。
3. 先用较小 P／size 做正式执行，确认原生 stdout/stderr、返回码和 size 列；再恢复到计划参数。
4. 检查报告中的完整 argv 确实是目标节点和实时 CPU 集合，主 buffer 估计与 P 一致。
5. 用 `64m` 等无歧义工作集核对单位：decimal 构建通常显示 `67.11`，binary 构建通常显示 `64.00`；保留原始行，不手工改结果。
6. 分别对 rd、wr 至少完成一轮；需要“本次测试矩阵观测上限”时增加独立 rounds，并确认报告取各轮最大值。
7. 如有同机对照节点，保持 P、size、N、rounds 和系统状态一致后再比较；不同 CPU 数或工作集的结果不能直接归因于内存硬件。
8. 若要证明页面本地性或硬件故障，补充相应专门证据；本工具的带宽报告本身不足以完成这两项证明。

真实验收数据应记录机器、时间、负载和原始日志，不得把本仓库 tier-A 的 1234.56／2345.67 等合成值复制为现场结果。

- `--size/--memory-reserve` 仅接受明确小写 `k/m/g`，大写直接拒绝，避免与 bw_mem 的十进制大写语义错配。
- 每轮启动前重新读取真实 `/sys` 目标节点 MemFree；`--execute` 不接受合成 sysfs。
