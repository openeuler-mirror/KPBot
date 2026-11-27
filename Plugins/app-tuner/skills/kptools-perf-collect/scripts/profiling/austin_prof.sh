#!/bin/bash
# ============================================================================
# File:    profiling/austin_prof.sh
# Desc:    使用 austin 抓取进程调用栈样本，并转换为 speedscope json
#          -m vllm_dp: 自动发现 vllm / VLLM::EngineCor / VLLM::DPCoordin / VLLM::Worker_DP
#          -m vllm_tp: 同上，但 worker 换成 VLLM::Worker_TP
#          两者均发现 4 个进程，并行采样后转换
#          -p <PID>: 直接对指定进程采样后转换
#          要求 austin 版本 >= 3.6.0
# ============================================================================

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/../lib/common.sh"

# --- 参数 ---
MODULE=""
TARGET_PID=""
TIMEOUT_SEC=""
OUTPUT_NAME=""

AUSTIN_REQUIRED="3.6.0"  # 最低版本，允许 3.6+ / 4.x

# --- 使用说明 ---
usage() {
    cat <<EOF
austin 调用栈采样工具

用法:
    # vllm_dp / vllm_tp 自动发现 4 个进程并行采样
    $(basename "$0") -m vllm_dp -t <秒> [-o <名称>]
    $(basename "$0") -m vllm_tp -t <秒> [-o <名称>]
    # 直接指定单个 PID
    $(basename "$0") -p <PID> -t <秒> [-o <名称>]

选项:
    -m <模块>    模块名 (vllm_dp 或 vllm_tp, 二者仅 worker 进程名不同)
    -p <PID>     目标进程 PID (与 -m 二选一)
    -t <秒>      austin 采样时长 / timeout (必选)
    -o <名称>    输出目录名 (默认: -m 模块=<模块>_austin, -p 模式=austin_<PID>)
    -h           显示帮助

要求:
    austin 版本必须为 ${AUSTIN_REQUIRED}, 版本不符不执行
    需安装 austin2speedscope 用于转换 (未安装则跳过转换)

示例:
    $(basename "$0") -m vllm_dp -t 30
    $(basename "$0") -m vllm_tp -t 60 -o vllm_tp_run1
    $(basename "$0") -p 12345 -t 30
EOF
}

# --- 解析参数 ---
while getopts "m:p:t:o:h" opt; do
    case ${opt} in
        m) MODULE="${OPTARG}" ;;
        p) TARGET_PID="${OPTARG}" ;;
        t) TIMEOUT_SEC="${OPTARG}" ;;
        o) OUTPUT_NAME="${OPTARG}" ;;
        h) usage; exit 0 ;;
        *) usage; exit 1 ;;
    esac
done

# --- 校验参数 ---
if [[ -z "${TIMEOUT_SEC}" ]] || ! [[ "${TIMEOUT_SEC}" =~ ^[0-9]+$ ]] || [[ "${TIMEOUT_SEC}" -eq 0 ]]; then
    log_error "必须使用 -t 指定正整数采样时长 (秒)"
    usage
    exit 1
fi
if [[ -z "${MODULE}" ]] && [[ -z "${TARGET_PID}" ]]; then
    log_error "必须使用 -m 或 -p 指定目标"
    usage
    exit 1
fi
if [[ -n "${MODULE}" ]] && [[ -n "${TARGET_PID}" ]]; then
    log_error "-m 和 -p 不可同时指定"
    usage
    exit 1
fi
if [[ -n "${MODULE}" ]] && [[ "${MODULE}" != "vllm_dp" ]] && [[ "${MODULE}" != "vllm_tp" ]]; then
    log_error "目前 -m 仅支持 vllm_dp / vllm_tp, 收到: ${MODULE}"
    exit 1
fi

# --- 依赖检查: austin 版本需 >= 3.6.0 ---
if ! check_cmd austin; then
    log_error "austin 未安装, 无法执行"
    exit 1
fi
AUSTIN_VER="$(austin --version 2>&1 | tr -d '\r' | head -1)"
VER_NUM="$(printf '%s' "${AUSTIN_VER}" | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)"
VER_MAJOR="${VER_NUM%%.*}"
VER_REST="${VER_NUM#*.}"
VER_MINOR="${VER_REST%%.*}"
if [[ -z "${VER_NUM}" ]] || [[ -z "${VER_MAJOR}" ]] || [[ -z "${VER_MINOR}" ]] \
        || [[ "${VER_MAJOR}" -lt 3 ]] \
        || [[ "${VER_MAJOR}" -eq 3 && "${VER_MINOR}" -lt 6 ]]; then
    log_error "austin 版本过低，要求 >= ${AUSTIN_REQUIRED} (当前: ${AUSTIN_VER})"
    exit 1
fi
log_info "austin 版本检查通过: ${AUSTIN_VER}"

# --- austin2speedscope (可选, 缺失则跳过转换) ---
CONVERT=1
if ! check_cmd austin2speedscope; then
    log_warn "austin2speedscope 未安装, 将跳过 json 转换"
    CONVERT=0
fi

# ============================================================================
# 查找进程 PID: 优先精确匹配 comm, 回退 cmdline 包含匹配 (排除自身/父 shell)
# ============================================================================
find_pid() {
    local name="$1"
    local pids
    pids=$(pgrep -x "${name}" 2>/dev/null || true)
    if [[ -z "${pids}" ]]; then
        pids=$(pgrep -f "${name}" 2>/dev/null \
            | grep -v -e "^${$}$" -e "^${PPID}$" || true)
    fi
    [[ -z "${pids}" ]] && return 1
    echo "${pids}" | head -1
    return 0
}

# --- 采样 + 转换单个进程 (前台) ---
# 用法: capture_one <pid> <stem>
capture_one() {
    local pid="$1"
    local stem="$2"
    local austin_file="${OUT_DIR}/${stem}.austin"
    local log_file="${OUT_DIR}/${stem}.log"
    local json_file="${OUT_DIR}/${stem}.json"

    rm -f "${austin_file}" "${log_file}"

    local rc=0
    timeout "${TIMEOUT_SEC}" austin -p "${pid}" -o "${austin_file}" >"${log_file}" 2>&1 || rc=$?
    # -t 的语义就是采样时长，正常路径靠 timeout 到期停止：timeout 到期恒返回 124，
    # 即使 austin 已优雅落盘也不能判失败（与 npu_util.sh 同款放行）。
    if [[ ${rc} -ne 0 && ${rc} -ne 124 ]]; then
        log_error "austin 采样失败 PID ${pid} (exit=${rc})"
        return ${rc}
    fi
    if [[ ${rc} -eq 124 ]]; then
        log_info "austin 采样到期停止 PID ${pid} (timeout)"
    fi
    if [[ ! -s "${austin_file}" ]]; then
        log_error "austin 未生成有效采样文件 PID ${pid}"
        return 1
    fi
    return 0
}

# --- 转换单个 austin 文件 ---
# 用法: convert_one <stem>
convert_one() {
    local stem="$1"
    local austin_file="${OUT_DIR}/${stem}.austin"
    local json_file="${OUT_DIR}/${stem}.json"

    if [[ ! -s "${austin_file}" ]]; then
        log_error "austin 文件为空或不存在: ${austin_file}"
        return 1
    fi
    if [[ "${CONVERT}" != "1" ]]; then
        return 0
    fi
    austin2speedscope "${austin_file}" "${json_file}" >/dev/null 2>&1
    if [[ -s "${json_file}" ]]; then
        log_info "  ${stem}.json 已生成"
    else
        log_error "  ${stem}.json 转换失败"
        return 1
    fi
}

# ============================================================================
# -m vllm_dp / vllm_tp 模式: 发现 4 个进程, 并行采样
# ============================================================================
if [[ -n "${MODULE}" ]]; then
    # worker 进程名随 dp/tp 模式变化, 其余 3 个进程名相同
    if [[ "${MODULE}" == "vllm_dp" ]]; then
        WORKER_NAME="VLLM::Worker_DP"
    else
        WORKER_NAME="VLLM::Worker_TP"
    fi
    NAMES=("vllm" "VLLM::EngineCor" "VLLM::DPCoordin" "${WORKER_NAME}")
    declare -A STEM_MAP=(
        ["vllm"]="vllm"
        ["VLLM::EngineCor"]="vllm_enginecor"
        ["VLLM::DPCoordin"]="vllm_dpcoordin"
        ["${WORKER_NAME}"]="vllm_worker"
    )

    [[ -z "${OUTPUT_NAME}" ]] && OUTPUT_NAME="${MODULE}_austin"
    if [[ "${OUTPUT_NAME}" = /* ]]; then OUT_DIR="${OUTPUT_NAME}"; else OUT_DIR="${SCRIPT_DIR}/${OUTPUT_NAME}"; fi
    mkdir -p "${OUT_DIR}"

    log_info "${MODULE} 模式: 自动发现 ${#NAMES[@]} 个进程 (worker=${WORKER_NAME})"
    declare -a FOUND_PIDS=()
    for name in "${NAMES[@]}"; do
        pid="$(find_pid "${name}")"
        if [[ -z "${pid}" ]]; then
            log_error "未找到进程: ${name}"
            exit 1
        fi
        FOUND_PIDS+=("${pid}")
        log_info "  ${name} -> PID ${pid}"
    done

    section "austin 并行采样 (${TIMEOUT_SEC}s)"
    for i in "${!NAMES[@]}"; do
        name="${NAMES[$i]}"
        pid="${FOUND_PIDS[$i]}"
        stem="${STEM_MAP[${name}]}"
        log_info "  启动: PID ${pid} -> ${stem}.austin"
        capture_one "${pid}" "${stem}" &
    done

    log_info "等待采样完成..."
    CAPTURE_FAIL=0
    for job in $(jobs -p); do
        wait "${job}" || CAPTURE_FAIL=1
    done
    [[ ${CAPTURE_FAIL} -ne 0 ]] && log_error "至少一个进程采样失败"

    # sleep 10 保证文件落盘
    log_info "采样结束, 筭待 10s 确保文件落盘..."
    sleep 10

    section "转换 austin -> speedscope json"
    CONVERT_FAIL=0
    for i in "${!NAMES[@]}"; do
        name="${NAMES[$i]}"
        stem="${STEM_MAP[${name}]}"
        convert_one "${stem}" || CONVERT_FAIL=1
    done
    [[ ${CAPTURE_FAIL} -ne 0 || ${CONVERT_FAIL} -ne 0 ]] && exit 1

# ============================================================================
# -p 模式: 单进程
# ============================================================================
else
    if [[ ! -d "/proc/${TARGET_PID}" ]]; then
        log_error "进程 ${TARGET_PID} 不存在"
        exit 1
    fi
    [[ -z "${OUTPUT_NAME}" ]] && OUTPUT_NAME="austin_${TARGET_PID}"
    if [[ "${OUTPUT_NAME}" = /* ]]; then OUT_DIR="${OUTPUT_NAME}"; else OUT_DIR="${SCRIPT_DIR}/${OUTPUT_NAME}"; fi
    mkdir -p "${OUT_DIR}"

    stem="${TARGET_PID}"
    section "austin 采样 (${TIMEOUT_SEC}s)"
    log_info "目标 PID: ${TARGET_PID}"
    cap_rc=0
    capture_one "${TARGET_PID}" "${stem}" || cap_rc=$?
    log_info "等待 10s 确保文件落盘..."
    sleep 10

    section "转换 austin -> speedscope json"
    conv_rc=0
    convert_one "${stem}" || conv_rc=$?
    if [[ ${cap_rc} -ne 0 || ${conv_rc} -ne 0 ]]; then
        log_error "austin 采样或转换失败 (capture=${cap_rc} convert=${conv_rc})"
        exit 1
    fi
fi

section "完成"
log_info "输出目录: ${OUT_DIR}"
