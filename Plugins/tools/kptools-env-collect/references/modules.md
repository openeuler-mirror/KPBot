# 模块数据清单与依赖

> 来源：`env-check-tool` 的 `modules/*.sh`（https://gitee.com/cirtus260/env-check-tool）。
> 本文件只描述“采什么、依赖什么、缺什么会降级”，不重复脚本实现。

## cpu

| 项 | 数据源 / 命令 |
|---|---|
| CPU 概览/缓存 | `lscpu`、`/proc/cpuinfo`、`/sys/devices/system/cpu/cpu0/cache` |
| 在线/离线/present/possible | `/sys/devices/system/cpu/{online,offline,present,possible}` |
| 频率/governor/boost | `/sys/devices/system/cpu/cpu0/cpufreq/*` |
| ACPI CPPC | `/sys/devices/system/cpu/cpu0/acpi_cppc/*` |
| Uncore | `intel_uncore_frequency`、`lsmod | grep uncore`、debugfs 探测 |
| NUMA 拓扑 | `numactl --hardware`、`/sys/devices/system/node/node*/distance` |
| 负载/上下文切换 | `/proc/loadavg`、`/proc/stat` |
| 指令集/隔离 | `/proc/cpuinfo` flags/Features、`/sys/devices/system/cpu/isolated` |

依赖：`lscpu`（缺失回退 `/proc/cpuinfo`）、`numactl`、`dmidecode`（可选，需 root）。全部缺失仍可输出 `/proc` 基础信息。

## mem

| 项 | 数据源 / 命令 |
|---|---|
| 使用/swap | `free -h`、`swapon --show`、`/proc/swaps` |
| 详细内存 | `/proc/meminfo` |
| 硬件信息 | `dmidecode -t memory`（需 root） |
| NUMA | `numactl --hardware`、`numastat`、`numastat -m` |
| 大页/THP | `/proc/meminfo`、`/sys/kernel/mm/hugepages/*`、`transparent_hugepage/*` |
| 水位/碎片/Slab | `/proc/zoneinfo`、`/proc/buddyinfo`、`/proc/slabinfo` 或 `slabtop` |
| vm 参数 | `sysctl -a | grep vm.*` |

依赖：`dmidecode`、`numactl`、`numastat`、`slabtop` 均为可选；缺失时跳过对应小节。

## disk

| 项 | 数据源 / 命令 |
|---|---|
| 块设备/分区/挂载 | `lsblk`、`lsblk -t`、`/proc/partitions`、`fdisk -l`、`df -hT` |
| LVM/多路径 | `pvs`、`vgs`、`lvs`、`multipath -ll` |
| 调度器/队列 | `/sys/block/<dev>/queue/{scheduler,nr_requests,...}` |
| IO 统计 | `/proc/diskstats`、`iostat -dx 1 2` |
| NVMe/SMART | `nvme list`、`nvme smart-log`、`smartctl` |

依赖：`smartctl`、`nvme`、`iostat`、`multipath` 可选；`fdisk`/`smartctl` 部分操作需 root。

## net

| 项 | 数据源 / 命令 |
|---|---|
| 接口/路由/邻居/DNS | `ip addr`、`ip -s link`、`ip route`、`ip -6 route`、`ip neigh`、`/etc/resolv.conf`、`/etc/hosts` |
| Socket/TCP | `ss -s`、`netstat -s`、`/proc/net/snmp`、`/proc/net/tcp` |
| 网卡细节 | `ethtool`、`ethtool -i/-S/-c/-g/-l/-k/-a` |
| NUMA | `/sys/class/net/<iface>/device/numa_node` |
| 中断/Bond/VLAN | `/proc/interrupts`、`/sys/class/net/bonding_masters`、`/proc/net/vlan` |
| 内核/日志/PCIe | `sysctl net.*`、`dmesg`、`lspci -vvv` |

依赖：`ethtool`、`ss`/`netstat`、`lspci` 可选；`lspci -vvv` 与部分 ethtool 操作需 root。

## os

| 项 | 数据源 / 命令 |
|---|---|
| 发行版/内核/运行时间 | `/etc/os-release`、`uname -a`、`/proc/version`、`uptime`、`who -b` |
| governor/THP/NUMA balancing | `/sys/devices/system/cpu/cpu0/cpufreq/`、`transparent_hugepage/*`、`numa_balancing` |
| 内核参数/模块/编译配置 | `sysctl`、`lsmod`、`/boot/config-*` |
| I/O 调度器 | `/sys/block/*/queue/scheduler` |
| 进程/线程限制 | `ps` top30、`/proc/sys/kernel/threads-max`、`pid_max`、`ulimit` |
| tuned/A-Tune | `tuned-adm active/list`、`atune-adm` |
| 服务/定时任务/日志 | `systemctl`、`/etc/crontab`、`/etc/cron.d`、`dmesg` |

依赖：`systemctl`、`tuned-adm`、`atune-adm` 可选；`dmesg` 可能受 `kernel.dmesg_restrict` 限制。

## gpu

| 项 | 数据源 / 命令 |
|---|---|
| 设备类型检测 | `npu-smi` → `nvidia-smi` → `rocm-smi` → `lspci` vendor ID（19e5/10de/1002） |
| 通用 PCI/内核/设备节点 | `lspci`、`lsmod`、`/dev/davinci_manager`、`/dev/devmm_svm`、`/dev/dri` |
| 昇腾 | `npu-smi info -l`、按 type 的设备/驱动/版本/拓扑信息（排除 `usages` 利用率轮询）、CANN/Driver 版本、`ascend-dmi`、NUMA 亲和 |
| NVIDIA | `nvidia-smi`、`-q`、`topo -m`、`nvcc`、进程占用、NUMA 亲和 |
| AMD | `rocm-smi` 概览/产品/显存/温度/功耗/拓扑、NUMA 亲和 |

依赖：对应厂商工具；全部缺失时仍采集 PCI、内核模块与设备文件并标注“未检测到设备”。

## bios

| 项 | 数据源 / 命令 |
|---|---|
| BIOS/系统/主板/机箱/电源 | `dmidecode -t bios/system/baseboard/chassis/39` |
| PCIe 插槽/连接器 | `dmidecode -t slot/connector` |
| SMT/ACPI/UEFI | `/sys/devices/system/cpu/smt/control` 与 `smt/active`、`/sys/firmware/acpi/tables`、`efibootmgr -v`、`/sys/firmware/efi` |
| BMC/IPMI | `ipmitool mc info`、`lan print`、`sensor list`、`fru`、`sel list/info`、`chassis status`、`power status` |

依赖：`dmidecode`、`ipmitool`、`efibootmgr`；dmidecode 与 IPMI 通常需 root。

## pkg

| 项 | 数据源 / 命令 |
|---|---|
| 系统包 | `rpm -qa` 或 `dpkg -l` |
| 关键库 | `ldconfig -p`/包查询（glibc、libstdc++、openssl、zlib、libaio、numactl、rdma 等） |
| 编译器/工具链 | `gcc`、`g++`、`clang`、`make`、`cmake`、`ld`、`go`、`rustc` |
| Python | `python3`/`pip3 freeze`、`conda`、`pipenv` |
| AI 框架/CANN | torch、torch_npu、transformers、vllm、`ascend_toolkit_install.info`、`opp/version.info`、Ascend 环境变量 |
| 容器 | `docker version/images/ps/info`、`podman` |

依赖：`rpm`/`dpkg` 二选一；其余工具缺失时跳过该小节。

## irq

| 项 | 数据源 / 命令 |
|---|---|
| 中断总览/负载 | `/proc/interrupts` |
| 物理网卡/ NUMA | `/sys/class/net/*/device`、`numa_node` |
| MSI-X | `/sys/class/net/<iface>/device/msi_irqs` |
| smp_affinity | `/proc/irq/<irq>/smp_affinity`、`smp_affinity_list` |
| 每 CPU 中断负载 | `/proc/interrupts` 按 CPU 列汇总 |

依赖：`ethtool`（读取网卡驱动/bus-info 以匹配中断，缺失时退化为按网卡名匹配）；部分 `/proc/irq/*` 文件需 root 可读。

## 降级判定

- 模块内工具缺失 → 跳过小节，txt 中保留 `[WARN]`，模块 `status` 仍为 `ok`。
- 模块脚本缺失/函数未定义/未知模块 → `manifest.json` 中该模块 `status=failed`，
  其他模块继续执行，进程退出码 1。
- `missing_tools` 只汇总**本次 `-m` 请求模块**会用到的可选工具（见 `collect.sh` 的
  `MODULE_TOOLS`），用于解释本次结果哪些小节可能不完整，不是全机依赖快照。
