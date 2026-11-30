#!/bin/bash
# ============================================================================
# File:    modules/net_info.sh
# Desc:    网络信息采集模块
# ============================================================================

collect_net() {
    section "网络信息"

    # --- 网络接口列表 ---
    local ifaces
    ifaces=$(ls /sys/class/net/ 2>/dev/null | grep -v lo || true)
    local phys_ifaces=""
    for iface in ${ifaces}; do
        if [[ -e "/sys/class/net/${iface}/device" ]]; then
            phys_ifaces="${phys_ifaces} ${iface}"
        fi
    done

    run_cmd "网络接口列表 (ip addr)" ip addr show
    run_cmd "网络接口状态 (ip -s link)" ip -s link show

    # --- 网卡 NUMA 亲和性 ---
    for iface in ${ifaces}; do
        if [[ -f "/sys/class/net/${iface}/device/numa_node" ]]; then
            local node
            node=$(cat "/sys/class/net/${iface}/device/numa_node" 2>/dev/null)
            run_pipe "NUMA 节点 (${iface})" \
                "echo 'numa_node: ${node}'"
        fi
    done

    # --- 路由信息 ---
    run_cmd "路由表 (ip route)" ip route show
    run_cmd "IPv6 路由表" ip -6 route show 2>/dev/null || true

    # --- ARP/邻居表 ---
    run_cmd "ARP/邻居表 (ip neigh)" ip neigh show

    # --- DNS 配置 ---
    run_cmd "DNS 配置 (/etc/resolv.conf)" cat /etc/resolv.conf
    run_cmd "hosts 文件 (/etc/hosts)" cat /etc/hosts

    # --- 网络连接统计 ---
    if check_cmd ss; then
        run_cmd "Socket 统计 (ss -s)" ss -s
        run_pipe "TCP 连接状态统计" \
            "ss -tan | awk '{print \$1}' | sort | uniq -c | sort -rn"
    elif check_cmd netstat; then
        run_cmd "网络统计 (netstat -s)" netstat -s
        run_pipe "TCP 连接状态统计" \
            "netstat -tan | awk '{print \$6}' | sort | uniq -c | sort -rn"
    else
        log_warn "ss 和 netstat 均未安装"
    fi

    # --- 网卡详细信息 (ethtool) ---
    if check_cmd ethtool; then
        for iface in ${phys_ifaces}; do
            run_cmd "ethtool ${iface} (速率/双工/协商)" ethtool "${iface}" 2>/dev/null || true
            run_cmd "ethtool -i ${iface} (驱动/固件版本)" ethtool -i "${iface}" 2>/dev/null || true
            run_cmd "ethtool -S ${iface} (统计计数)" ethtool -S "${iface}" 2>/dev/null || true
            run_cmd "ethtool -c ${iface} (中断合并)" ethtool -c "${iface}" 2>/dev/null || true
            run_cmd "ethtool -g ${iface} (ring buffer)" ethtool -g "${iface}" 2>/dev/null || true
            run_cmd "ethtool -l ${iface} (通道数)" ethtool -l "${iface}" 2>/dev/null || true
            run_cmd "ethtool -k ${iface} (offload 特性)" ethtool -k "${iface}" 2>/dev/null || true
            run_cmd "ethtool -a ${iface} (暂停流控)" ethtool -a "${iface}" 2>/dev/null || true
        done
    else
        log_warn "ethtool 未安装，跳过网卡详细信息"
    fi

    # --- 网络中断 ---
    run_pipe "网络相关中断 (/proc/interrupts)" \
        "grep -iE 'eth|enp|ens|enx|bond|virtio|i40e|mlx|hns|hisi|nic' /proc/interrupts 2>/dev/null || echo '无匹配网络中断'"

    # --- Bond/VLAN 信息 ---
    if [[ -d /proc/net/bonding ]]; then
        for bond in /proc/net/bonding/*; do
            [[ -f "${bond}" ]] && run_cmd "Bond 信息 (${bond##*/})" cat "${bond}"
        done
    fi
    run_cmd "VLAN 配置" cat /proc/net/vlan/config 2>/dev/null || true

    # --- 网络内核参数 ---
    run_pipe "网络内核参数 (sysctl net)" \
        "sysctl -a 2>/dev/null | grep -E '^net\.' || echo '无 net 参数'"

    # --- 网络协议统计 ---
    run_cmd "网络协议统计 (/proc/net/snmp)" cat /proc/net/snmp
    run_pipe "TCP 连接数 (/proc/net/tcp, 不含表头)" \
        "tail -n +2 /proc/net/tcp 2>/dev/null | wc -l || echo 'N/A'"

    # --- dmesg 完整日志 ---
    if check_root; then
        run_cmd "dmesg 完整日志" dmesg
    else
        if ! dmesg >/dev/null 2>&1; then
            log_warn "需要 root 权限运行 dmesg"
        fi
        run_cmd "dmesg 完整日志 (权限受限)" dmesg
    fi

    # --- lspci 扩展信息 ---
    if check_cmd lspci; then
        run_cmd "lspci 详细信息 (lspci -vvv)" lspci -vvv
    fi
}
