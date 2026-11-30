#!/bin/bash
# ============================================================================
# File:    modules/gpu_info.sh
# Desc:    GPU/NPU 信息采集模块
#          自动检测设备类型 (NVIDIA/昇腾NPU/AMD ROCm)，按环境执行对应命令
# ============================================================================

collect_gpu() {
    section "GPU/NPU 信息"

    local device_type="none"

    # ========== 第一阶段：检测设备类型 ==========
    log_info "正在检测 GPU/NPU 设备类型..."

    # 优先通过命令检测
    if check_cmd npu-smi; then
        if npu-smi info &>/dev/null; then
            device_type="npu"
            log_info "检测到: 华为昇腾 NPU 环境 (npu-smi 可用)"
        fi
    fi

    if [[ "${device_type}" == "none" ]] && check_cmd nvidia-smi; then
        if nvidia-smi &>/dev/null; then
            device_type="nvidia"
            log_info "检测到: NVIDIA GPU 环境 (nvidia-smi 可用)"
        fi
    fi

    if [[ "${device_type}" == "none" ]] && check_cmd rocm-smi; then
        if rocm-smi &>/dev/null; then
            device_type="amd"
            log_info "检测到: AMD ROCm GPU 环境 (rocm-smi 可用)"
        fi
    fi

    # 通过 PCI vendor ID 兜底检测
    if [[ "${device_type}" == "none" ]]; then
        if check_cmd lspci; then
            # 华为昇腾 vendor ID: 19e5, NVIDIA: 10de, AMD: 1002
            local pci_gpu
            pci_gpu=$(lspci -n 2>/dev/null | grep -E '^(.*) (19e5|10de|1002):' || true)
            if echo "${pci_gpu}" | grep -q '19e5'; then
                device_type="npu-pci"
                log_info "检测到: 华为昇腾 NPU PCI 设备 (vendor 19e5)"
            elif echo "${pci_gpu}" | grep -q '10de'; then
                device_type="nvidia-pci"
                log_info "检测到: NVIDIA GPU PCI 设备 (vendor 10de)"
            elif echo "${pci_gpu}" | grep -q '1002'; then
                device_type="amd-pci"
                log_info "检测到: AMD GPU PCI 设备 (vendor 1002)"
            fi
        fi
    fi

    # ========== 第二阶段：通用信息（所有环境都采集） ==========

    # --- PCI 设备列表 (按 vendor ID 精确过滤) ---
    if check_cmd lspci; then
        run_pipe "GPU/NPU PCI 设备列表" \
            "lspci | grep -iE 'vga|3d|display|gpu|npu|accel|nvidia|amd|huawei|ascend|davinci' || echo '未检测到 GPU/NPU PCI 设备'"
        run_pipe "GPU/NPU PCI 详细信息" \
            "lspci -v -d '19e5:' 2>/dev/null; lspci -v -d '10de:' 2>/dev/null; lspci -v -d '1002:' 2>/dev/null || echo '无 GPU/NPU PCI 详细信息'"
    fi

    # --- GPU/NPU 相关内核模块 ---
    run_pipe "GPU/NPU 相关内核模块" \
        "lsmod | grep -iE 'nvidia|nouveau|amdgpu|radeon|drm|accel|davinci|ascend|hisi|devmm|svm|hdc' || echo '无 GPU/NPU 相关内核模块'"

    # --- 昇腾设备文件 (通用检查) ---
    run_pipe "昇腾设备文件" \
        "ls -la /dev/davinci_manager /dev/devmm_svm /dev/hisi_hdc 2>/dev/null || echo '无昇腾设备文件'"

    # --- DRM 设备 ---
    if [[ -d /dev/dri ]]; then
        run_cmd "DRM 设备 (/dev/dri)" ls -la /dev/dri/
        for card in /dev/dri/card*; do
            [[ -e "${card}" ]] || continue
            local carddev="${card##*/}"
            run_pipe "DRM 显卡信息 (${carddev})" \
                "cat /sys/class/drm/${carddev}/device/uevent 2>/dev/null || echo '无法读取 ${carddev} uevent'"
        done
    fi

    # ========== 第三阶段：按设备类型采集 ==========

    case "${device_type}" in
        npu|npu-pci)
            _collect_ascend_npu
            ;;
        nvidia|nvidia-pci)
            _collect_nvidia_gpu
            ;;
        amd|amd-pci)
            _collect_amd_gpu
            ;;
        none)
            log_warn "未检测到 GPU/NPU 设备及相关工具"
            # 兜底: 尝试 CANN 环境变量
            if [[ -n "${ASCEND_HOME_PATH:-}" ]] || [[ -n "${ASCEND_TOOLKIT_HOME:-}" ]]; then
                log_info "检测到 ASCEND 环境变量，采集 CANN 环境信息"
                run_pipe "CANN 环境变量" \
                    "env | grep -E '^(ASCEND_HOME_PATH|ASCEND_OPP_PATH|ASCEND_TOOLKIT_HOME|ASCEND_AICPU_PATH|ASCEND_CUSTOM_OPP_PATH|ASCEND_RT_VISIBLE_DEVICES|ASCEND_VISIBLE_DEVICES|CANN_VERSION|NNRT_|KERNELS_)' | sed -E 's/^([^=]*(TOKEN|KEY|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH)[^=]*)=.*/\\1=***/I' | sort || echo '无 ASCEND 环境变量'"
            fi
            ;;
    esac
}

# ============================================================================
# 昇腾 NPU 采集
# ============================================================================
_collect_ascend_npu() {
    section "昇腾 NPU 信息"

    # --- NPU 设备列表 ---
    run_cmd "NPU 设备列表 (npu-smi info -l)" npu-smi info -l 2>/dev/null || true

    # --- 获取 NPU 卡 ID 列表 ---
    local card_ids=""
    card_ids=$(npu-smi info -l 2>/dev/null | grep -oE 'NPU ID +: +[0-9]+' | awk '{print $NF}' || true)
    if [[ -z "${card_ids}" ]]; then
        card_ids=$(npu-smi info 2>/dev/null | grep -oE '^[0-9]+' | sort -u || true)
    fi
    if [[ -z "${card_ids}" ]]; then
        card_ids="0"
        log_warn "无法解析 NPU 卡 ID，默认使用 0"
    fi
    log_info "检测到 NPU 卡 ID: $(echo ${card_ids} | tr '\n' ' ')"

    # --- 解析 npu-smi info -h 中 type: 后支持的合法字段 ---
    # 格式: "type: board, flash, memory, ..., topo."  可能跨多行，以 . 结尾
    local valid_types=""
    valid_types=$(npu-smi info -h 2>/dev/null \
        | awk '/type:/{in_type=1} in_type && /^[^ ]/ && !/type:/{in_type=0} in_type{print}' \
        | sed 's/.*type://' \
        | tr ',' '\n' \
        | sed 's/\.$//' \
        | tr -d ' ' \
        | grep -v '^$' \
        | grep -v '^usages$' \
        | sort -u || true)
    if [[ -z "${valid_types}" ]]; then
        log_warn "无法从 npu-smi info -h 解析合法 type 列表，使用默认列表"
        valid_types="board flash memory sensors temp power volt mac-addr \
common health product ecc ip sys-time i2c_check work-mode ecc-enable p2p-enable \
ssh-enable license customized-info device-share nve-level aicpu-config pcie-err \
mcu-monitor err-count boot-area vnpu-mode info-vnpu vnpu-svm cpu-num-cfg \
first-power-on-date proc-mem phyid-remap vnpu-cfg-recover key-manage \
template-info pkcs-enable p2p-mem-cfg pwm-mode pwm-duty-ratio topo"
    fi
    log_info "NPU 合法 type 字段: $(echo ${valid_types} | tr '\n' ' ')"

    # --- 逐卡逐 type 采集 ---
    # 特殊 type 处理:
    #   device-share-cfg-recover: 不需要 -i
    #   hccs: 需要 -i <card_id> -c 0 和 -i <card_id> -c 1
    local no_card_types="device-share-cfg-recover sys-log-info"
    local dual_chip_types="hccs sensors sys-time"

    for cid in ${card_ids}; do
        for t in ${valid_types}; do
            if echo "${no_card_types}" | grep -qw "${t}"; then
                run_cmd "NPU ${t}" npu-smi info -t ${t} 2>/dev/null || true
            elif echo "${dual_chip_types}" | grep -qw "${t}"; then
                run_cmd "NPU ${t} (card ${cid} chip 0)" npu-smi info -t ${t} -i ${cid} -c 0 2>/dev/null || true
                run_cmd "NPU ${t} (card ${cid} chip 1)" npu-smi info -t ${t} -i ${cid} -c 1 2>/dev/null || true
            else
                run_cmd "NPU ${t} (card ${cid})" npu-smi info -t ${t} -i ${cid} 2>/dev/null || true
            fi
        done
    done

    # --- NPU NUMA 亲和性 (只过滤 Processing accelerators / VGA / Display 类设备) ---
    local npu_ids
    npu_ids=$(lspci -d '19e5:' -D 2>/dev/null | grep -iE 'Processing accelerators|VGA|Display|3D|accel' | awk '{print $1}' || true)
    for pci_id in ${npu_ids}; do
        local numa_node
        numa_node=$(cat "/sys/bus/pci/devices/${pci_id}/numa_node" 2>/dev/null)
        run_pipe "NPU NUMA 亲和性 (${pci_id})" \
            "echo 'pci: ${pci_id}  numa_node: ${numa_node:-N/A}'"
    done

    # --- CANN 版本 ---
    for cfg in \
        /usr/local/Ascend/ascend-toolkit/latest/version.cfg \
        /usr/local/Ascend/nnrt/latest/version.cfg \
        /usr/local/Ascend/driver/version.info; do
        if [[ -f "${cfg}" ]]; then
            run_cmd "CANN/Driver 版本 (${cfg})" cat "${cfg}"
        fi
    done

    # --- CANN 环境变量 ---
    run_pipe "CANN 环境变量" \
        "env | grep -E '^(ASCEND_HOME_PATH|ASCEND_OPP_PATH|ASCEND_TOOLKIT_HOME|ASCEND_AICPU_PATH|ASCEND_CUSTOM_OPP_PATH|ASCEND_RT_VISIBLE_DEVICES|ASCEND_VISIBLE_DEVICES|CANN_VERSION|NNRT_|KERNELS_)' | sed -E 's/^([^=]*(TOKEN|KEY|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH)[^=]*)=.*/\\1=***/I' | sort || echo '无 ASCEND 环境变量'"

    # --- ascend-dmi ---
    if check_cmd ascend-dmi; then
        run_cmd "昇腾 DMI 信息 (ascend-dmi -i)" ascend-dmi -i 2>/dev/null || true
        run_cmd "昇腾 DMI 功耗 (ascend-dmi -p)" ascend-dmi -p 2>/dev/null || true
    fi
}

# ============================================================================
# NVIDIA GPU 采集
# ============================================================================
_collect_nvidia_gpu() {
    section "NVIDIA GPU 信息"

    run_cmd "NVIDIA GPU 概览 (nvidia-smi)" nvidia-smi
    run_cmd "NVIDIA GPU 详细信息 (nvidia-smi -q)" nvidia-smi -q
    run_cmd "NVIDIA GPU 拓扑 (nvidia-smi topo -m)" nvidia-smi topo -m 2>/dev/null || true
    run_cmd "NVIDIA 驱动/CUDA 版本" nvidia-smi --query-gpu=driver_version,name,clocks.max.sm,clocks.max.mem,memory.total --format=csv 2>/dev/null || true
    run_cmd "NVIDIA GPU 进程占用" nvidia-smi --query-compute-apps=pid,gpu_uuid,used_memory --format=csv 2>/dev/null || true

    # --- GPU NUMA 亲和性 ---
    local gpu_ids
    gpu_ids=$(lspci -d '10de:' -D 2>/dev/null | awk '{print $1}' || true)
    for pci_id in ${gpu_ids}; do
        local numa_node
        numa_node=$(cat "/sys/bus/pci/devices/${pci_id}/numa_node" 2>/dev/null)
        run_pipe "GPU NUMA 亲和性 (${pci_id})" \
            "echo 'pci: ${pci_id}  numa_node: ${numa_node:-N/A}'"
    done

    # --- NVML / CUDA 版本 ---
    if check_cmd nvcc; then
        run_cmd "CUDA 编译器版本 (nvcc)" nvcc --version 2>/dev/null || true
    fi
}

# ============================================================================
# AMD GPU 采集
# ============================================================================
_collect_amd_gpu() {
    section "AMD ROCm GPU 信息"

    run_cmd "AMD ROCm GPU 概览 (rocm-smi)" rocm-smi
    run_cmd "AMD ROCm 产品信息 (rocm-smi --showproductname)" rocm-smi --showproductname 2>/dev/null || true
    run_cmd "AMD ROCm 显存信息 (rocm-smi --showmeminfo vram)" rocm-smi --showmeminfo vram 2>/dev/null || true
    run_cmd "AMD ROCm 温度 (rocm-smi --showtemp)" rocm-smi --showtemp 2>/dev/null || true
    run_cmd "AMD ROCm 功耗 (rocm-smi --showpower)" rocm-smi --showpower 2>/dev/null || true
    run_cmd "AMD ROCm 拓扑 (rocm-smi --showtopology)" rocm-smi --showtopology 2>/dev/null || true

    # --- GPU NUMA 亲和性 ---
    local gpu_ids
    gpu_ids=$(lspci -d '1002:' -D 2>/dev/null | awk '{print $1}' || true)
    for pci_id in ${gpu_ids}; do
        local numa_node
        numa_node=$(cat "/sys/bus/pci/devices/${pci_id}/numa_node" 2>/dev/null)
        run_pipe "GPU NUMA 亲和性 (${pci_id})" \
            "echo 'pci: ${pci_id}  numa_node: ${numa_node:-N/A}'"
    done
}
