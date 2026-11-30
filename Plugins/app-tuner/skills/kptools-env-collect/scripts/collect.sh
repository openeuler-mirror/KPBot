#!/bin/bash
# ============================================================================
# File:    scripts/collect.sh
# Desc:    Environment information collection entry point.
#          Collects CPU / memory / disk / network / OS / GPU-NPU / BIOS /
#          packages / IRQ affinity into one timestamped directory plus a
#          manifest.json describing every module and missing dependency.
#
# Source:  Adapted from env-check-tool (https://gitee.com/cirtus260/env-check-tool),
#          main.sh + modules/ + lib/common.sh. Keep the upstream module logic;
#          add a deterministic manifest and KPBot skill entry wiring.
# ============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

OUTPUT_DIR="${OUTPUT_DIR:-${PWD}/env-collect-results}"
DEBUG="${DEBUG:-0}"

source "${SCRIPT_DIR}/lib/common.sh"

# --- 模块定义：模块名:描述:采集内容 ---
MODULES=(
    "cpu:CPU 信息:lscpu/cpuinfo/频率/缓存/拓扑"
    "mem:内存信息:容量/频率/NUMA/大页"
    "disk:磁盘存储:块设备/分区/调度器/挂载"
    "net:网络信息:接口/带宽/中断/路由"
    "os:OS 与内核:系统版本/内核参数/governor/THP"
    "gpu:GPU/NPU:设备/驱动/显存/拓扑"
    "bios:BIOS 固件:BIOS 版本/Power Profile/SMT"
    "pkg:软件包:系统包/Python 依赖/关键库版本"
    "irq:中断亲和性:网卡中断分布/smp_affinity/NUMA"
)

usage() {
    cat <<EOF
环境信息采集工具 (kptools-env-collect)

用法:
    $(basename "$0") -m <模块> [选项]

选项:
    -m <模块>    指定采集模块，支持:
$(for m in "${MODULES[@]}"; do
    IFS=':' read -r name desc detail <<< "$m"
    printf "                  %-8s %s (%s)\n" "${name}" "${desc}" "${detail}"
done)
                  all      采集所有模块
    -o <目录>    输出根目录 (默认: ./env-collect-results)
    -d           调试模式
    --list       列出可用模块
    -h           显示帮助

说明:
    每次执行在输出根目录下创建 <YYYYmmdd_HHMMSS>/ 子目录，内含各模块 txt
    文件与 manifest.json（模块状态、缺失工具、降级信息）。

示例:
    $(basename "$0") -m cpu
    $(basename "$0") -m cpu,mem,net -o /tmp/env-data
    $(basename "$0") -m all
EOF
}

list_modules() {
    for m in "${MODULES[@]}"; do
        IFS=':' read -r name desc detail <<< "$m"
        printf '%-8s %s (%s)\n' "${name}" "${desc}" "${detail}"
    done
}

# --- 参数解析 ---
if [[ "${1:-}" == "--list" ]]; then
    list_modules
    exit 0
fi

MODULE_INPUT=""
while getopts "m:o:dh" opt; do
    case "${opt}" in
        m) MODULE_INPUT="${OPTARG}" ;;
        o) OUTPUT_DIR="${OPTARG}" ;;
        d) DEBUG=1 ;;
        h) usage; exit 0 ;;
        *) usage; exit 1 ;;
    esac
done

if [[ -z "${MODULE_INPUT}" ]]; then
    log_error "必须使用 -m 参数指定采集模块（可用 --list 查看）"
    usage
    exit 1
fi

# --- 去空白并去重 ---
trim() {
    local value="$1"
    value="${value#"${value%%[![:space:]]*}"}"
    value="${value%"${value##*[![:space:]]}"}"
    printf '%s' "${value}"
}

REQUESTED=()
add_requested() {
    local name="$1"
    local existing
    for existing in "${REQUESTED[@]}"; do
        [[ "${existing}" == "${name}" ]] && return 0
    done
    REQUESTED+=("${name}")
}

if [[ "${MODULE_INPUT}" == "all" ]]; then
    for m in "${MODULES[@]}"; do
        IFS=':' read -r name _ _ <<< "$m"
        add_requested "${name}"
    done
else
    IFS=',' read -ra MOD_LIST <<< "${MODULE_INPUT}"
    for mod in "${MOD_LIST[@]}"; do
        mod="$(trim "${mod}")"
        [[ -z "${mod}" ]] && continue
        add_requested "${mod}"
    done
fi

if [[ ${#REQUESTED[@]} -eq 0 ]]; then
    log_error "未解析到有效模块"
    exit 1
fi

# manifest/output_dir 统一使用绝对路径，避免调用方按相对路径二次解析。
mkdir -p "${OUTPUT_DIR}"
OUTPUT_DIR="$(cd "${OUTPUT_DIR}" && pwd)"

# --- 采集状态 ---
declare -A STATUS=()
declare -A FILES=()
FAILURES=0

run_module() {
    local mod_name="$1"
    local found=0

    for m in "${MODULES[@]}"; do
        IFS=':' read -r name desc detail <<< "$m"
        if [[ "${name}" == "${mod_name}" ]]; then
            found=1
            local script_file="${SCRIPT_DIR}/modules/${name}_info.sh"
            if [[ ! -f "${script_file}" ]]; then
                log_error "模块脚本不存在: ${script_file}"
                STATUS["${mod_name}"]="failed"
                return 1
            fi
            section "开始采集: ${desc}"
            log_info "模块: ${name} | 详情: ${detail}"
            init_output "${name}"

            # shellcheck disable=SC1090
            source "${script_file}"
            local func_name="collect_${name}"
            if ! declare -f "${func_name}" &>/dev/null; then
                log_error "模块 ${name} 未定义函数 ${func_name}"
                STATUS["${mod_name}"]="failed"
                FILES["${mod_name}"]="${name}.txt"
                return 1
            fi

            if "${func_name}"; then
                STATUS["${mod_name}"]="ok"
            else
                STATUS["${mod_name}"]="failed"
            fi
            FILES["${mod_name}"]="${name}.txt"
            summary "${desc}"
            [[ "${STATUS["${mod_name}"]}" == "ok" ]]
            return $?
        fi
    done

    if [[ ${found} -eq 0 ]]; then
        log_error "未知模块: ${mod_name}（可用 --list 查看）"
        STATUS["${mod_name}"]="failed"
        return 1
    fi
}

json_escape() {
    printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'
}

# 模块 -> 该模块实际会调用的可选工具；missing_tools 只汇总本次请求模块的依赖。
declare -A MODULE_TOOLS=(
    [cpu]="numactl dmidecode"
    [mem]="dmidecode numactl numastat"
    [disk]="smartctl"
    [net]="ethtool lspci"
    [os]=""
    [gpu]="npu-smi nvidia-smi rocm-smi lspci"
    [bios]="dmidecode ipmitool"
    [pkg]="rpm dpkg"
    [irq]="ethtool"
)

write_manifest() {
    local manifest="${OUTPUT_DIR}/manifest.json"
    local collected_at hostname missing
    collected_at="$(date '+%Y-%m-%dT%H:%M:%S%z')"
    hostname="$(cat /proc/sys/kernel/hostname 2>/dev/null || echo unknown)"

    missing=()
    local -A seen_tool=()
    local mod tool
    for mod in "${REQUESTED[@]}"; do
        for tool in ${MODULE_TOOLS["${mod}"]:-}; do
            [[ -n "${seen_tool["${tool}"]:-}" ]] && continue
            seen_tool["${tool}"]=1
            if ! check_cmd "${tool}"; then
                missing+=("${tool}")
            fi
        done
    done

    {
        printf '{\n'
        printf '  "schema_version": 1,\n'
        printf '  "tool": "kptools-env-collect",\n'
        printf '  "collected_at": "%s",\n' "$(json_escape "${collected_at}")"
        printf '  "hostname": "%s",\n' "$(json_escape "${hostname}")"
        printf '  "output_dir": "%s",\n' "$(json_escape "${OUTPUT_DIR}")"
        printf '  "requested_modules": ['
        local i mod
        for i in "${!REQUESTED[@]}"; do
            [[ ${i} -gt 0 ]] && printf ', '
            printf '"%s"' "$(json_escape "${REQUESTED[$i]}")"
        done
        printf '],\n'
        printf '  "modules": {\n'
        for i in "${!REQUESTED[@]}"; do
            mod="${REQUESTED[$i]}"
            [[ ${i} -gt 0 ]] && printf ',\n'
            local status="${STATUS["${mod}"]:-failed}"
            local file="${FILES["${mod}"]:-}"
            if [[ -n "${file}" ]]; then
                printf '    "%s": {"status": "%s", "file": "%s"}' \
                    "$(json_escape "${mod}")" "${status}" "$(json_escape "${file}")"
            else
                printf '    "%s": {"status": "%s", "file": null}' \
                    "$(json_escape "${mod}")" "${status}"
            fi
        done
        printf '\n  },\n'
        printf '  "missing_tools": ['
        for i in "${!missing[@]}"; do
            [[ ${i} -gt 0 ]] && printf ', '
            printf '"%s"' "${missing[$i]}"
        done
        printf ']\n'
        printf '}\n'
    } > "${manifest}"

    log_info "manifest: ${manifest}"
}

# --- 执行 ---
init_output_dir

for mod in "${REQUESTED[@]}"; do
    run_module "${mod}" || FAILURES=$((FAILURES + 1))
done

write_manifest

echo ""
log_info "全部采集任务结束"
log_info "输出目录: ${OUTPUT_DIR}"
if [[ ${FAILURES} -gt 0 ]]; then
    log_error "${FAILURES} 个模块采集失败，详见 manifest.json"
    exit 1
fi
exit 0
