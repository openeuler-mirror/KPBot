#!/bin/bash
# ============================================================================
# File:    modules/disk_info.sh
# Desc:    磁盘/存储信息采集模块
# ============================================================================

collect_disk() {
    section "磁盘/存储信息"

    # --- 块设备列表 ---
    local blk_devs
    blk_devs=$(ls /sys/block/ 2>/dev/null | grep -vE 'loop|ram|sr|nbd|zram|md|dm-' || true)

    run_cmd "块设备列表 (lsblk)" lsblk -o NAME,SIZE,TYPE,MOUNTPOINT,MODEL,ROTA,TRAN,REV
    run_cmd "块设备详细信息 (lsblk -t)" lsblk -t 2>/dev/null || true

    # --- 磁盘分区 ---
    run_cmd "分区信息 (/proc/partitions)" cat /proc/partitions
    if check_cmd fdisk; then
        if check_root; then
            run_cmd "分区表 (fdisk -l)" fdisk -l
        else
            log_warn "需要 root 权限运行 fdisk -l"
        fi
    else
        log_warn "fdisk 未安装，跳过分区表"
    fi

    # --- 文件系统与挂载 ---
    run_pipe "挂载信息" "mount | column -t 2>/dev/null || mount"
    run_cmd "文件系统使用率 (df -hT)" df -hT
    run_cmd "/etc/fstab 配置" cat /etc/fstab

    # --- LVM 信息 ---
    if check_cmd pvs; then
        run_cmd "LVM PV 信息 (pvs)" pvs 2>/dev/null || true
        run_cmd "LVM VG 信息 (vgs)" vgs 2>/dev/null || true
        run_cmd "LVM LV 信息 (lvs)" lvs 2>/dev/null || true
    else
        log_debug "LVM 工具未安装，跳过 LVM 信息"
    fi

    # --- 多路径 ---
    if check_cmd multipath; then
        run_cmd "多路径信息 (multipath -ll)" multipath -ll 2>/dev/null || true
    else
        log_debug "multipath 未安装，跳过多路径信息"
    fi

    # --- I/O 调度器 ---
    for dev in ${blk_devs}; do
        if [[ -f "/sys/block/${dev}/queue/scheduler" ]]; then
            run_cmd "I/O 调度器 (${dev})" cat "/sys/block/${dev}/queue/scheduler"
        fi
    done

    # --- 磁盘队列参数 ---
    for dev in ${blk_devs}; do
        if [[ -d "/sys/block/${dev}/queue" ]]; then
            run_pipe "磁盘队列参数 (${dev})" \
                "for f in queue_depth nr_requests rotational read_ahead_kb wbt_lat_usec; do [ -f /sys/block/${dev}/queue/\$f ] && echo \"\$f: \$(cat /sys/block/${dev}/queue/\$f 2>/dev/null)\"; done"
        fi
    done

    # --- I/O 统计 ---
    local stats_pattern=""
    for dev in ${blk_devs}; do
        stats_pattern="${stats_pattern}|^ *[0-9]+ +[0-9]+ ${dev} "
    done
    stats_pattern="${stats_pattern#|}"
    run_pipe "磁盘 I/O 统计 (/proc/diskstats, 仅块设备)" \
        "grep -E \"${stats_pattern}\" /proc/diskstats 2>/dev/null || cat /proc/diskstats"
    if check_cmd iostat; then
        run_cmd "I/O 统计 (iostat -dx 1 2)" iostat -dx 1 2
    else
        log_warn "iostat 未安装 (sysstat 包)，跳过 I/O 统计"
    fi

    # --- NVMe 专用信息 ---
    if check_cmd nvme; then
        run_cmd "NVMe 设备列表 (nvme list)" nvme list 2>/dev/null || true
        for dev in $(ls /sys/block/ 2>/dev/null | grep '^nvme' || true); do
            local nvme_dev="/dev/${dev}"
            [[ -b "${nvme_dev}n1" ]] && nvme_dev="${nvme_dev}n1"
            run_cmd "NVMe SMART (${dev})" nvme smart-log "${nvme_dev}" 2>/dev/null || true
        done
    else
        log_debug "nvme-cli 未安装，跳过 NVMe 专用信息"
    fi

    # --- 硬盘 SMART 信息 (SATA/SAS/NVMe 通用) ---
    if check_cmd smartctl; then
        for dev in ${blk_devs}; do
            run_cmd "SMART 信息 (${dev})" smartctl -a "/dev/${dev}" 2>/dev/null || true
        done
    else
        log_warn "smartctl 未安装 (smartmontools 包)，跳过 SMART 信息"
    fi
}
