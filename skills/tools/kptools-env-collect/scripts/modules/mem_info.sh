#!/bin/bash
# ============================================================================
# File:    modules/mem_info.sh
# Desc:    内存信息采集模块
# ============================================================================

collect_mem() {
    section "内存信息"

    # --- 内存使用概览 ---
    run_cmd "内存使用概览 (free -h)" free -h
    run_cmd "Swap 使用概览 (swapon)" swapon --show 2>/dev/null || true
    run_cmd "Swap 信息 (/proc/swaps)" cat /proc/swaps

    # --- 详细内存信息 ---
    run_cmd "详细内存信息 (/proc/meminfo)" cat /proc/meminfo

    # --- 内存硬件信息 ---
    if check_cmd dmidecode; then
        if check_root; then
            run_cmd "内存硬件信息 (dmidecode)" dmidecode -t memory
        else
            log_warn "需要 root 权限采集 dmidecode 内存硬件信息"
            run_cmd "内存硬件信息 (dmidecode, 权限受限)" dmidecode -t memory 2>/dev/null || true
        fi
    else
        log_warn "dmidecode 未安装，跳过内存硬件信息"
    fi

    # --- NUMA 信息 ---
    if check_cmd numactl; then
        run_cmd "NUMA 硬件拓扑 (numactl -H)" numactl --hardware
    else
        log_warn "numactl 未安装，跳过 NUMA 拓扑"
    fi

    if check_cmd numastat; then
        run_cmd "NUMA 命中统计 (numastat)" numastat
        run_cmd "NUMA 内存分布 (numastat -m)" numastat -m 2>/dev/null || true
    else
        log_warn "numastat 未安装，跳过 NUMA 统计"
    fi

    # --- 大页 (HugePages) 信息 ---
    run_pipe "大页信息 (/proc/meminfo)" \
        "grep -i huge /proc/meminfo"
    if [[ -d /sys/kernel/mm/hugepages ]]; then
        run_pipe "大页详情 (各规格 nr_hugepages)" \
            "for d in /sys/kernel/mm/hugepages/*/; do size=\$(basename \$d | sed 's/hugepages-//'); echo \"\${size}: nr_hugepages=\$(cat \$d/nr_hugepages 2>/dev/null) surplus=\$(cat \$d/surplus_hugepages 2>/dev/null) resv=\$(cat \$d/resv_hugepages 2>/dev/null) overcommit=\$(cat \$d/nr_overcommit_hugepages 2>/dev/null)\"; done"
    fi
    run_cmd "透明大页 THP 状态" cat /sys/kernel/mm/transparent_hugepage/enabled 2>/dev/null || true
    run_cmd "THP defrag" cat /sys/kernel/mm/transparent_hugepage/defrag 2>/dev/null || true
    run_cmd "THP khugepaged" cat /sys/kernel/mm/transparent_hugepage/khugepaged/defrag 2>/dev/null || true

    # --- 内存水位 ---
    run_pipe "内存水位 (/proc/zoneinfo)" \
        "grep -E '^Node|low|high|min|managed|present' /proc/zoneinfo 2>/dev/null || echo '无 zoneinfo'"

    # --- 内存碎片化 (/proc/buddyinfo) ---
    run_cmd "内存碎片化 (/proc/buddyinfo)" cat /proc/buddyinfo

    # --- Slab 信息 (按内存占用排序 top20) ---
    if [[ -r /proc/slabinfo ]]; then
        run_pipe "Slab 信息 top20 (/proc/slabinfo)" \
            "head -2 /proc/slabinfo; tail -n +3 /proc/slabinfo | awk '{print \$3*\$4, \$0}' | sort -rn | head -20 | cut -d' ' -f2-"
    else
        log_warn "/proc/slabinfo 不可读，尝试 slabtop"
        if check_cmd slabtop; then
            run_pipe "Slab top20 (slabtop)" "slabtop -s -o | head -20"
        else
            log_warn "slabtop 未安装，跳过 Slab 信息"
        fi
    fi

    # --- vmstat 内存相关参数 ---
    run_pipe "vmstat 内存参数" \
        "sysctl -a 2>/dev/null | grep -E 'vm\.(swappiness|dirty|overcommit|min_free|watermark|nr_hugepages|hugetlb|transparent|oom|memory_failure|vfs_cache|laptop_mode|drop_caches|zone_reclaim)' || echo '无匹配参数'"
}
