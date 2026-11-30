#!/bin/bash
# ============================================================================
# File:    profiling/ps_threads.sh
# Desc:    指定进程的线程资源快照
#          运行 ps -T -p <pid> -o pid,tid,pcpu,pmem,time,stat,comm 抓取一次
#          线程级 CPU%/内存%/累计CPU时间/状态/命令，输出到 txt 文件
# ============================================================================

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/../lib/common.sh"

# --- 默认参数 ---
TARGET_PID=""
PROC_NAME=""
OUTPUT_NAME=""
FIELDS="pid,tid,pcpu,pmem,time,stat,comm"

# --- 使用说明 ---
usage() {
    cat <<EOF
指定进程线程资源快照工具

用法:
    $(basename "$0") -p <PID> -o <输出名>
    $(basename "$0") -n <进程名> -o <输出名>

选项:
    -p <PID>     目标进程 PID (与 -n 二选一，支持逗号分隔多 PID)
    -n <名称>    目标进程名称 (pgrep 解析 PID，支持同名多进程)
    -o <名称>    输出名称 (必选)
    -h           显示帮助

示例:
    $(basename "$0") -p 12345 -o nginx_threads
    $(basename "$0") -p 123,456 -o multi_threads
    $(basename "$0") -n nginx -o nginx_threads
EOF
}

# --- 解析参数 ---
while getopts "p:n:o:h" opt; do
    case ${opt} in
        p) TARGET_PID="${OPTARG}" ;;
        n) PROC_NAME="${OPTARG}" ;;
        o) OUTPUT_NAME="${OPTARG}" ;;
        h) usage; exit 0 ;;
        *) usage; exit 1 ;;
    esac
done

# --- 校验参数 ---
if [[ -z "${OUTPUT_NAME}" ]]; then
    log_error "必须使用 -o 指定输出名称"
    usage
    exit 1
fi
if [[ -n "${TARGET_PID}" ]] && [[ -n "${PROC_NAME}" ]]; then
    log_error "-p 和 -n 不可同时指定"
    usage
    exit 1
fi
if [[ -z "${TARGET_PID}" ]] && [[ -z "${PROC_NAME}" ]]; then
    log_error "必须使用 -p 或 -n 指定目标进程"
    usage
    exit 1
fi

# --- 解析目标 PID ---
if [[ -n "${PROC_NAME}" ]]; then
    TARGET_PID=$(pgrep -x "${PROC_NAME}" 2>/dev/null || true)
    if [[ -z "${TARGET_PID}" ]]; then
        TARGET_PID=$(pgrep -f "${PROC_NAME}" 2>/dev/null || true)
    fi
    if [[ -z "${TARGET_PID}" ]]; then
        log_error "未找到进程: ${PROC_NAME}"
        exit 1
    fi
    PID_COUNT=$(echo "${TARGET_PID}" | wc -w)
    log_info "找到 ${PID_COUNT} 个 \"${PROC_NAME}\" 进程: $(echo "${TARGET_PID}" | tr '\n' ' ')"
fi

# --- 归一化并校验 PID (兼容逗号/换行/空格分隔) ---
PID_NORMALIZED=$(echo "${TARGET_PID}" | tr ',\n' '  ')
VALID_PIDS=""
for pid in ${PID_NORMALIZED}; do
    if [[ -d "/proc/${pid}" ]]; then
        VALID_PIDS="${VALID_PIDS:+${VALID_PIDS},}${pid}"
    else
        log_warn "进程 ${pid} 不存在，跳过"
    fi
done

if [[ -z "${VALID_PIDS}" ]]; then
    log_error "没有有效的目标进程"
    exit 1
fi

# --- 设置输出目录 ---
if [[ "${OUTPUT_NAME}" = /* ]]; then OUTPUT_BASE="${OUTPUT_NAME}"; else OUTPUT_BASE="${SCRIPT_DIR}/${OUTPUT_NAME}"; fi
mkdir -p "${OUTPUT_BASE}"
OUT_FILE="${OUTPUT_BASE}/threads.txt"

section "线程资源快照"

{
    echo "============================================"
    echo "  线程资源快照"
    echo "============================================"
    echo "采集时间: $(date '+%Y-%m-%d %H:%M:%S')"
    echo "目标 PID: ${VALID_PIDS}"
    [[ -n "${PROC_NAME}" ]] && echo "进程名称: ${PROC_NAME}"
    echo "命令:     ps -T -p ${VALID_PIDS} -o ${FIELDS}"
    echo "============================================"
    echo ""
    ps -T -p "${VALID_PIDS}" -o "${FIELDS}" 2>&1
} > "${OUT_FILE}"

# --- 校验是否有线程数据行 ---
if ! grep -q "^[[:space:]]*[0-9]" "${OUT_FILE}" 2>/dev/null; then
    log_error "采集失败或无线程数据: ${OUT_FILE}"
    exit 1
fi

log_info "快照已保存: ${OUT_FILE}"
log_info "线程数: $(grep -c "^[[:space:]]*[0-9]" "${OUT_FILE}")"
