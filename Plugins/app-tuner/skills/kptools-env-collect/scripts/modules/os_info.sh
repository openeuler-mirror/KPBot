#!/bin/bash
# ============================================================================
# File:    modules/os_info.sh
# Desc:    OS/内核信息采集模块
# ============================================================================

collect_os() {
    section "OS/内核信息"

    # --- 系统版本 ---
    run_cmd "系统发行版 (/etc/os-release)" cat /etc/os-release
    run_cmd "内核版本 (uname)" uname -a
    run_cmd "内核编译信息 (/proc/version)" cat /proc/version

    # --- 系统运行时间 ---
    run_cmd "系统运行时间 (uptime)" uptime
    run_cmd "启动时间 (who -b)" who -b 2>/dev/null || true

    # --- CPU Governor ---
    if [[ -d /sys/devices/system/cpu/cpu0/cpufreq ]]; then
        run_cmd "CPU Governor 状态" cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor
        run_cmd "可用 Governor" cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_available_governors
    else
        log_warn "cpufreq 子系统不存在，跳过 Governor 信息"
    fi

    # --- 透明大页 (THP) ---
    run_cmd "透明大页 (THP)" cat /sys/kernel/mm/transparent_hugepage/enabled 2>/dev/null || true
    run_cmd "THP defrag" cat /sys/kernel/mm/transparent_hugepage/defrag 2>/dev/null || true
    run_cmd "THP khugepaged" cat /sys/kernel/mm/transparent_hugepage/khugepaged/defrag 2>/dev/null || true

    # --- NUMA Balancing ---
    run_cmd "NUMA Balancing" cat /proc/sys/kernel/numa_balancing 2>/dev/null || true

    # --- 内核参数 ---
    run_pipe "关键内核参数 (kernel/vm/fs)" \
        "sysctl -a 2>/dev/null | grep -E 'kernel\.(sched|numa|threads|pid|watchdog|panic|random|hostname|domainname)|vm\.(swappiness|dirty|overcommit|min_free|watermark|min_unmapped|watermark_scale|oom|vfs_cache|laptop_mode|drop_caches|zone_reclaim|stat_interval|wmark_min_adj|pagecluster|compact|migration|hugetlb)|fs\.(file-max|nr_open|aio|pipe|inode)' || echo '无匹配参数'"

    # --- I/O 调度器 (遍历所有块设备) ---
    local blk_devs
    blk_devs=$(ls /sys/block/ 2>/dev/null | grep -vE 'loop|ram|sr|nbd|zram|md|dm-' || true)
    for dev in ${blk_devs}; do
        if [[ -f "/sys/block/${dev}/queue/scheduler" ]]; then
            run_cmd "I/O 调度器 (${dev})" cat "/sys/block/${dev}/queue/scheduler"
        fi
    done

    # --- 进程与线程 ---
    run_pipe "进程统计 top30 (内存)" \
        "ps aux --sort=-%mem | head -30"
    run_cmd "线程数限制" cat /proc/sys/kernel/threads-max
    run_cmd "PID 最大值" cat /proc/sys/kernel/pid_max

    # --- 限制 (ulimit) ---
    run_cmd "用户资源限制 (ulimit)" bash -c 'ulimit -a'

    # --- 已加载内核模块 ---
    run_pipe "已加载内核模块" \
        "lsmod | head -50"

    # --- 内核编译配置 ---
    local config_file="/boot/config-$(uname -r)"
    if [[ -f "${config_file}" ]]; then
        run_pipe "内核关键编译配置" \
            "grep -E 'CONFIG_HZ|CONFIG_NR_CPUS|CONFIG_NUMA|CONFIG_HUGETLB|CONFIG_TRANSPARENT_HUGEPAGE|CONFIG_COMPACTION|CONFIG_MEMCG|CONFIG_SWAP|CONFIG_XFRM|CONFIG_NET|CONFIG_SCHED|CONFIG_FAIR_GROUP|CONFIG_RT_GROUP|CONFIG_CPU_ISOLATION|CONFIG_PREEMPT|CONFIG_CFS|CONFIG_OVERCOMMIT|CONFIG_KALLSYMS|CONFIG_KPROBES|CONFIG_UPROBES|CONFIG_PERF_EVENTS|CONFIG_ARM64|CONFIG_ACPI|CONFIG_PCI' ${config_file} || echo '无匹配配置项'"
    else
        log_warn "内核配置文件不存在: ${config_file}"
    fi

    # --- 定时器频率 ---
    run_pipe "内核定时器频率" \
        "grep -i 'CONFIG_HZ' /boot/config-\$(uname -r) 2>/dev/null || echo '无 CONFIG_HZ 配置'"

    # --- 调优框架 ---
    if check_cmd tuned-adm; then
        run_cmd "tuned 当前模式" tuned-adm active 2>/dev/null || true
        run_cmd "tuned 可用模式" tuned-adm list 2>/dev/null || true
    else
        log_debug "tuned 未安装，跳过调优框架信息"
    fi
    if check_cmd atune; then
        run_cmd "A-Tune 当前模式" atune-adm list 2>/dev/null || true
    else
        log_debug "A-Tune 未安装，跳过"
    fi

    # --- 定时任务 ---
    run_cmd "系统定时任务 (/etc/crontab)" cat /etc/crontab
    run_pipe "cron.d 定时任务" \
        "for f in /etc/cron.d/*; do [ -f \"\$f\" ] && echo \"=== \$f ===\" && cat \"\$f\"; done 2>/dev/null || echo '无 cron.d 任务'"

    # --- 系统服务状态 (关键服务) ---
    if check_cmd systemctl; then
        run_pipe "关键服务状态" \
            "systemctl list-unit-files --type=service --state=enabled 2>/dev/null | head -50 || echo '无法获取服务列表'"
        run_cmd "failed 服务" systemctl --failed 2>/dev/null || true
    else
        log_debug "systemctl 不可用，跳过服务状态"
    fi

    # --- dmesg 完整日志 ---
    if check_root; then
        run_cmd "dmesg 完整日志" dmesg
    else
        if ! dmesg >/dev/null 2>&1; then
            log_warn "需要 root 权限运行 dmesg"
        fi
        run_cmd "dmesg 完整日志 (权限受限)" dmesg
    fi
}
