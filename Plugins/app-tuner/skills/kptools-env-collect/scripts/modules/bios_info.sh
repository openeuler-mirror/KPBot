#!/bin/bash
# ============================================================================
# File:    modules/bios_info.sh
# Desc:    BIOS/固件信息采集模块
# ============================================================================

collect_bios() {
    section "BIOS/固件信息"

    local have_dmi=0
    if check_cmd dmidecode; then
        have_dmi=1
    else
        log_warn "dmidecode 未安装，跳过 DMI 小节（其余 SMT/ACPI/UEFI/BMC 继续采集）"
    fi

    if ! check_root; then
        log_warn "dmidecode 需要 root 权限，当前非 root 用户，尝试以现有权限运行"
    fi

    if [ "$have_dmi" -eq 1 ]; then
    # --- BIOS 基本信息 ---
    run_cmd "BIOS 基本信息 (dmidecode -t bios)" dmidecode -t bios 2>/dev/null || true
    run_cmd "BIOS 厂商" dmidecode -s bios-vendor 2>/dev/null || true
    run_cmd "BIOS 版本" dmidecode -s bios-version 2>/dev/null || true
    run_cmd "BIOS 发布日期" dmidecode -s bios-release-date 2>/dev/null || true

    # --- 系统信息 ---
    run_cmd "系统信息 (dmidecode -t system)" dmidecode -t system 2>/dev/null || true
    run_cmd "系统制造商" dmidecode -s system-manufacturer 2>/dev/null || true
    run_cmd "产品名称" dmidecode -s system-product-name 2>/dev/null || true
    run_cmd "序列号" dmidecode -s system-serial-number 2>/dev/null || true
    run_cmd "系统 UUID" dmidecode -s system-uuid 2>/dev/null || true

    # --- 主板信息 ---
    run_cmd "主板信息 (dmidecode -t baseboard)" dmidecode -t baseboard 2>/dev/null || true
    run_cmd "主板制造商" dmidecode -s baseboard-manufacturer 2>/dev/null || true
    run_cmd "主板产品" dmidecode -s baseboard-product-name 2>/dev/null || true
    run_cmd "主板序列号" dmidecode -s baseboard-serial-number 2>/dev/null || true

    # --- 机箱信息 ---
    run_cmd "机箱信息 (dmidecode -t chassis)" dmidecode -t chassis 2>/dev/null || true

    # --- 电源信息 (SMBIOS type 39) ---
    run_cmd "电源信息 (dmidecode -t 39)" dmidecode -t 39 2>/dev/null || true

    # --- PCIe 插槽信息 ---
    run_cmd "PCIe 插槽信息 (dmidecode -t slot)" dmidecode -t slot 2>/dev/null || true

    # --- 端口连接器信息 ---
    run_cmd "端口连接器 (dmidecode -t connector)" dmidecode -t connector 2>/dev/null || true
    fi

    # --- SMT / 超线程状态 ---
    if [[ -f /sys/devices/system/cpu/smt/control ]]; then
        run_cmd "SMT (超线程) 控制" cat /sys/devices/system/cpu/smt/control
    fi
    if [[ -f /sys/devices/system/cpu/smt/active ]]; then
        run_cmd "SMT (超线程) 生效状态" cat /sys/devices/system/cpu/smt/active
    fi

    # --- ACPI 信息 ---
    run_cmd "ACPI 表列表" ls /sys/firmware/acpi/tables/ 2>/dev/null || true
    run_pipe "ACPI 表详情" \
        "for t in /sys/firmware/acpi/tables/*; do [ -f \"\$t\" ] && echo \"\$(basename \$t): \$(stat -c%s \$t 2>/dev/null) bytes\"; done 2>/dev/null || echo '无 ACPI 表'"

    # --- EFI/UEFI 信息 ---
    if [[ -d /sys/firmware/efi ]]; then
        run_cmd "UEFI 固件目录" ls -la /sys/firmware/efi/
        if check_cmd efibootmgr; then
            run_cmd "UEFI 启动项 (efibootmgr -v)" efibootmgr -v 2>/dev/null || true
        else
            run_pipe "UEFI 变量列表 (efivars)" \
                "ls /sys/firmware/efi/efivars/ 2>/dev/null | head -30 || echo '无 efivars'"
        fi
    else
        run_pipe "固件模式" "echo 'Legacy BIOS (非 UEFI)'"
    fi

    # --- BMC / IPMI 信息 ---
    if check_cmd ipmitool; then
        run_cmd "BMC/IPMI 信息 (mc info)" ipmitool mc info 2>/dev/null || true
        run_cmd "BMC 网络配置 (lan print)" ipmitool lan print 2>/dev/null || true
        run_cmd "BMC 传感器列表 (sensor list)" ipmitool sensor list 2>/dev/null || true
        run_cmd "BMC FRU 信息 (fru)" ipmitool fru 2>/dev/null || true
        run_cmd "BMC SEL 事件日志 (sel list)" ipmitool sel list 2>/dev/null || true
        run_cmd "BMC SEL 信息 (sel info)" ipmitool sel info 2>/dev/null || true
        run_cmd "BMC chassis 状态" ipmitool chassis status 2>/dev/null || true
        run_cmd "BMC 电源状态" ipmitool chassis power status 2>/dev/null || true
    else
        log_warn "ipmitool 未安装，跳过 BMC/IPMI 信息"
    fi

    # --- Redfish / iBMC (华为 BMC Web 接口) ---
    if check_cmd curl; then
        log_debug "可使用 curl 访问 BMC Redfish API (需提供 BMC IP/凭证)"
    fi
}
