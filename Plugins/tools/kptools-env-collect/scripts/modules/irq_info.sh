#!/bin/bash
# ============================================================================
# File:    modules/irq_info.sh
# Desc:    网卡中断亲和性信息采集模块
# ============================================================================

collect_irq() {
    section "网卡中断亲和性"

    # --- 全部中断概览 ---
    run_cmd "中断统计 (/proc/interrupts)" cat /proc/interrupts

    # /proc/interrupts 的 CPU 列数取表头字段数；容器内 nproc 会被 cgroup 压缩，
    # 不能用 nproc 代替。
    local irq_cpu_n
    irq_cpu_n=$(head -1 /proc/interrupts 2>/dev/null | wc -w)
    [[ -z "${irq_cpu_n}" || "${irq_cpu_n}" -eq 0 ]] && irq_cpu_n=0

    # --- 物理网卡列表 ---
    local ifaces
    ifaces=$(ls /sys/class/net/ 2>/dev/null | grep -v lo || true)
    local phys_ifaces=""
    for iface in ${ifaces}; do
        if [[ -e "/sys/class/net/${iface}/device" ]]; then
            phys_ifaces="${phys_ifaces} ${iface}"
        fi
    done
    log_info "物理网卡: ${phys_ifaces}"

    # --- 网卡中断详情 ---
    for iface in ${phys_ifaces}; do
        section "网卡 ${iface} 中断亲和性"

        # 网卡 NUMA 节点
        local numa_node
        numa_node=$(cat "/sys/class/net/${iface}/device/numa_node" 2>/dev/null)
        run_pipe "NUMA 节点 (${iface})" "echo '${numa_node:-N/A}'"

        # MSI-X 中断号列表
        local msi_dir="/sys/class/net/${iface}/device/msi_irqs"
        if [[ -d "${msi_dir}" ]]; then
            run_pipe "MSI-X 中断号列表 (${iface})" "ls ${msi_dir} 2>/dev/null | sort -n | tr '\n' ' '"
        fi

        # 从 /proc/interrupts 中匹配该网卡的中断
        local driver
        driver=$(ethtool -i ${iface} 2>/dev/null | grep "^driver:" | awk '{print $2}' || true)
        local pci_addr
        pci_addr=$(ethtool -i ${iface} 2>/dev/null | grep "^bus-info:" | awk '{print $2}' || true)

        local match_pattern="${iface}"
        if [[ -n "${driver}" ]]; then
            match_pattern="${match_pattern}|${driver}"
        fi
        if [[ -n "${pci_addr}" ]]; then
            match_pattern="${match_pattern}|${pci_addr}"
        fi

        local iface_irqs
        iface_irqs=$(grep -iE "${match_pattern}" /proc/interrupts 2>/dev/null \
            | awk -F: '{print $1}' | tr -d ' ' || true)

        if [[ -z "${iface_irqs}" ]]; then
            log_warn "未找到网卡 ${iface} 的中断"
            continue
        fi

        # 每个中断的亲和性
        for irq in ${iface_irqs}; do
            local affinity_list="N/A"
            local affinity_mask="N/A"
            local action="N/A"

            if [[ -f "/proc/irq/${irq}/smp_affinity_list" ]]; then
                affinity_list=$(cat "/proc/irq/${irq}/smp_affinity_list" 2>/dev/null)
            fi
            if [[ -f "/proc/irq/${irq}/smp_affinity" ]]; then
                affinity_mask=$(cat "/proc/irq/${irq}/smp_affinity" 2>/dev/null)
            fi
            if [[ -f "/proc/irq/${irq}/action" ]]; then
                action=$(cat "/proc/irq/${irq}/action" 2>/dev/null)
            else
                action=$(ls "/proc/irq/${irq}/" 2>/dev/null | grep -vE "^(affinity|effective|node|smp|spurious)" || true)
            fi

            # 中断在各 CPU 上的计数
            local irq_counts
            irq_counts=$(grep "^ *${irq}:" /proc/interrupts 2>/dev/null \
                | head -1 | sed 's/^ *[0-9]*://' \
                | awk -v n="${irq_cpu_n}" '{for(i=1;i<=n && i<=NF;i++) if($i+0>0) printf "CPU%d:%d ", i-1, $i}' || true)

            run_pipe "中断 ${irq} (${action:-unknown})" \
                "echo 'smp_affinity_list: ${affinity_list}'; echo 'smp_affinity_mask: ${affinity_mask}'; echo 'action: ${action}'; echo '分布: ${irq_counts:-全零}'"
        done
    done

    # --- IRQ 分布汇总 (网卡相关) ---
    section "网卡中断分布汇总"
    run_pipe "网卡相关中断列表" \
        "grep -iE 'mlx|hns|i40e|virtio|enp|eth|bond|nic|igb|ixgbe|bnxt|hinic' /proc/interrupts 2>/dev/null || echo '无网卡相关中断'"

    # --- 各 CPU 中断负载统计 ---
    section "CPU 中断负载统计"
    run_pipe "各 CPU 网卡中断负载" \
        "grep -iE 'mlx|hns|i40e|virtio|enp|eth|bond|nic|igb|ixgbe|bnxt|hinic' /proc/interrupts 2>/dev/null \
        | awk -F: '{print \$2}' \
        | awk -v n=\"${irq_cpu_n}\" '{for(i=1;i<=n && i<=NF;i++) cpu[i-1]+=\$i} END {for(c=0;c<n;c++) if(cpu[c]>0) printf \"CPU%d: %d\n\", c, cpu[c]}' \
        | sort -t: -k2 -rn | head -30 || echo '无数据'"
}
