#!/bin/bash
# ============================================================================
# File:    modules/cpu_info.sh
# Desc:    CPU 信息采集模块
# ============================================================================

collect_cpu() {
    section "CPU 信息"

    # --- 基本信息 ---
    if check_cmd lscpu; then
        run_cmd "lscpu CPU 概览" lscpu
    else
        run_cmd "CPU 信息 (/proc/cpuinfo)" cat /proc/cpuinfo
    fi

    # --- CPU 型号 (兼容 aarch64，x86 用 model name，ARM 用 BIOS Model name) ---
    run_pipe "CPU 型号" \
        "grep -m1 'model name' /proc/cpuinfo 2>/dev/null || grep -m1 'BIOS Model name' /proc/cpuinfo 2>/dev/null || echo '未找到型号字段'"

    # --- 物理核与逻辑核数 ---
    # 优先用 sysfs topology（aarch64/x86 都有）；x86 的 /proc/cpuinfo 每个逻辑 CPU 都
    # 有一行 physical id，不能直接 grep -c。
    run_pipe_silent "物理 CPU 数 (socket)" \
        "if [ -r /sys/devices/system/cpu/cpu0/topology/physical_package_id ]; then for f in /sys/devices/system/cpu/cpu[0-9]*/topology/physical_package_id; do cat \"\$f\" 2>/dev/null; done | sort -u | grep -c .; else ids=\$(awk -F: '/^physical id/{gsub(/ /,\"\",\$2); print \$2}' /proc/cpuinfo 2>/dev/null | sort -u); if [ -n \"\${ids}\" ]; then printf '%s\\n' \"\${ids}\" | grep -c .; else echo 'N/A'; fi; fi"
    # 每核线程数 = 逻辑 CPU 数 / 唯一 (socket, core) 组合数，不直接取 siblings。
    run_pipe_silent "每核线程数 (逻辑CPU/物理核)" \
        "if [ -r /sys/devices/system/cpu/cpu0/topology/core_id ]; then n=\$(ls -d /sys/devices/system/cpu/cpu[0-9]*/topology 2>/dev/null | wc -l); c=\$(for d in /sys/devices/system/cpu/cpu[0-9]*/topology; do printf '%s:%s\\n' \"\$(cat \"\$d/physical_package_id\" 2>/dev/null)\" \"\$(cat \"\$d/core_id\" 2>/dev/null)\"; done | sort -u | wc -l); awk -v n=\"\$n\" -v c=\"\$c\" 'BEGIN{if(c>0) printf \"%.1f\\n\", n/c; else print \"N/A\"}'; else awk -F: 'BEGIN{n=0} /^processor/{n++} /^physical id/{gsub(/ /,\"\",\$2); pid=\$2; next} /^core id/{gsub(/ /,\"\",\$2); key=(pid!=\"\"?pid:\"0\")\":\"\$2; cores[key]=1} END{c=0; for(k in cores)c++; if(c>0) printf \"%.1f\\n\", n/c; else print \"N/A\"}' /proc/cpuinfo 2>/dev/null || echo 'N/A'; fi"
    run_pipe_silent "逻辑 CPU 数 (processor)" \
        "grep -c 'processor' /proc/cpuinfo"

    # --- CPU 在线/离线状态 ---
    run_cmd "CPU present" cat /sys/devices/system/cpu/present
    run_cmd "CPU online" cat /sys/devices/system/cpu/online
    run_pipe_silent "CPU offline" \
        "cat /sys/devices/system/cpu/offline 2>/dev/null || echo '无离线 CPU'"
    run_cmd "CPU possible" cat /sys/devices/system/cpu/possible

    # --- CPU 频率 (Core) ---
    run_pipe "当前 CPU 频率" \
        "grep 'cpu MHz' /proc/cpuinfo 2>/dev/null || echo '无 cpu MHz 字段 (aarch64 可能不提供)'"
    # --- CPU 调频驱动 ---
    if [[ -d /sys/devices/system/cpu/cpu0/cpufreq ]]; then
        run_cmd "调频驱动 (scaling_driver)" cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_driver
        run_cmd "频率域 (freqdomain_cpus)" cat /sys/devices/system/cpu/cpu0/cpufreq/freqdomain_cpus
        run_cmd "CPU 调频策略 (governor)" cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor
        run_cmd "可用调频策略" cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_available_governors
        run_cmd "最大频率 (kHz)" cat /sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq
        run_cmd "最小频率 (kHz)" cat /sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_min_freq
        run_cmd "当前频率 (kHz)" cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq
        run_cmd "boost 状态" cat /sys/devices/system/cpu/cpu0/cpufreq/boost 2>/dev/null || true
    else
        log_warn "cpufreq 子系统不存在，跳过调频策略信息"
    fi

    # --- ACPI CPPC 接口 (Core 频率范围，鲲鹏/ARM 常用) ---
    if [[ -d /sys/devices/system/cpu/cpu0/acpi_cppc ]]; then
        run_pipe "ACPI CPPC 频率接口 (cpu0)" \
            "for f in /sys/devices/system/cpu/cpu0/acpi_cppc/*; do [ -f \"\$f\" ] && val=\$(cat \"\$f\" 2>/dev/null) && [ -n \"\$val\" ] && echo \"\$(basename \$f): \$val\"; done"
        run_pipe "各 NUMA 节点代表 CPU CPPC 频率" \
            "for cpu in 0 96 192 288; do d=/sys/devices/system/cpu/cpu\${cpu}/acpi_cppc; [ -d \"\$d\" ] && echo \"cpu\${cpu}: highest=\$(cat \$d/highest_perf 2>/dev/null) nominal=\$(cat \$d/nominal_perf 2>/dev/null) nominal_freq=\$(cat \$d/nominal_freq 2>/dev/null)MHz lowest_freq=\$(cat \$d/lowest_freq 2>/dev/null)MHz\"; done"
    else
        log_debug "ACPI CPPC 接口不存在"
    fi

    # --- Uncore 频率 ---
    section "Uncore 频率"

    # Intel 平台: 标准 uncore frequency sysfs 接口
    if [[ -d /sys/devices/system/cpu/intel_uncore_frequency ]]; then
        run_pipe "Intel Uncore 频率" \
            "for d in /sys/devices/system/cpu/intel_uncore_frequency/*/; do echo \"\$(basename \$d): initial_max=\$(cat \$d/initial_max_freq_khz 2>/dev/null) kHz, initial_min=\$(cat \$d/initial_min_freq_khz 2>/dev/null) kHz, current=\$(cat \$d/current_freq_khz 2>/dev/null) kHz\"; done"
    else
        log_info "Intel uncore frequency sysfs 接口不存在 (当前可能非 Intel 平台)"
    fi

    # ARM/鲲鹏平台: uncore 频率由固件管理，OS 无标准 sysfs 频率接口
    # 但存在 hisi_uncore_*_pmu 模块 (L3C/HHA/SLLC/MN/CPA PMU)，这些是性能计数器，非频率接口
    run_pipe "Uncore PMU 模块 (hisi_uncore)" \
        "lsmod | grep -i uncore || echo '无 uncore PMU 模块'"
    run_pipe_silent "Uncore PMU 模块 sysfs 路径" \
        "find /sys/module/ -maxdepth 1 -name '*uncore*' 2>/dev/null || echo '无 uncore 模块'"

    # 通用探测: 搜索所有 uncore 相关的频率 sysfs 节点 (find -o 需加括号，否则 -print 只作用于最后一个条件)
    run_pipe_silent "Uncore 频率相关 sysfs 节点" \
        "find /sys/devices/ \( -path '*uncore*freq*' -o -name '*uncore_freq*' \) -type f 2>/dev/null | head -20"

    # 检查是否有 SoC/SCP 频率接口
    run_pipe_silent "SoC/SCP 频率节点" \
        "find /sys/devices/ \( -name '*soc_freq*' -o -name '*scp_freq*' -o -name '*sccl_freq*' \) 2>/dev/null | head -20"

    # debugfs 中的频率信息
    if [[ -d /sys/kernel/debug ]]; then
        run_pipe_silent "debugfs uncore 频率节点" \
            "find /sys/kernel/debug/ -name '*freq*' 2>/dev/null | grep -i uncore | head -10 || echo 'debugfs 无 uncore 频率节点'"
    fi

    # 检查 dmidecode 中的 uncore/SoC 频率信息 (需要 root)
    if check_cmd dmidecode; then
        run_pipe_silent "dmidecode 中的频率相关信息" \
            "dmidecode -t processor 2>/dev/null | grep -iE 'speed|freq|clock|uncore' || echo 'dmidecode 无 uncore 频率字段'"
    fi

    # --- 缓存信息 ---
    if check_cmd lscpu; then
        run_pipe "CPU 缓存信息" \
            "lscpu --caches 2>/dev/null || lscpu | grep -i cache"
    else
        run_pipe "CPU 缓存信息 (/sys)" \
            "find /sys/devices/system/cpu/cpu0/cache -name 'size' -exec sh -c 'echo {}: \$(cat {})' \; 2>/dev/null"
    fi

    # --- NUMA 拓扑与距离 ---
    if check_cmd numactl; then
        run_cmd "NUMA 拓扑 (numactl -H)" numactl --hardware
    else
        log_warn "numactl 未安装，跳过 NUMA 拓扑"
    fi
    run_pipe_silent "NUMA 距离" \
        "for n in /sys/devices/system/node/node*/distance; do echo \"\$(dirname \$n | xargs basename): \$(cat \$n)\"; done 2>/dev/null || echo '无 NUMA distance 节点'"

    # --- 系统负载 ---
    run_cmd "系统负载 (/proc/loadavg)" cat /proc/loadavg

    # --- 上下文切换统计 ---
    run_pipe "上下文切换统计 (/proc/stat)" \
        "grep -E 'ctxt|btime|processes' /proc/stat"

    # --- CPU 架构特性 ---
    run_pipe "CPU flags (指令集特性)" \
        "grep -m1 'flags' /proc/cpuinfo 2>/dev/null || echo '无 flags 字段 (aarch64 使用 Features)'"
    run_pipe "CPU Features (aarch64)" \
        "grep -m1 'Features' /proc/cpuinfo 2>/dev/null || echo '无 Features 字段'"

    # --- CPU 隔离 (isolcpus) ---
    run_pipe_silent "CPU 隔离参数 (isolcpus)" \
        "cat /sys/devices/system/cpu/isolated 2>/dev/null || echo '无隔离 CPU'"
}
