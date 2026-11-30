#!/bin/bash
# ============================================================================
# File:    profiling/ub_bandwidth_monitor.sh
# Desc:    使用 ubctl 持续采集 UB 带宽数据，输出到 txt
#          默认无限循环采集，Ctrl+C 停止；可用 -t 指定时长自动停止
# ============================================================================

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/../lib/common.sh"

# --- 默认参数 ---
DURATION=0
OUTPUT_NAME=""

UBCTL_CMD="ubctl -c 0 -d 1 -m d1 -p 0 -t 100 -f performance"

# --- 使用说明 ---
usage() {
    cat <<EOF
UB 带宽监控采集工具 (ubctl)

用法:
    $(basename "$0") [-t <秒>] [-o <名称>]

选项:
    -t <秒>      采集时长 (默认: 0 表示不限时长, Ctrl+C 停止)
    -o <名称>    输出目录名 (默认: ub_bandwidth_monitor)
    -h           显示帮助

示例:
    $(basename "$0")                      # 不限时长, Ctrl+C 停止
    $(basename "$0") -t 60                # 采集 60s 后自动停止
    $(basename "$0") -t 120 -o run1       # 采集 120s, 输出到 profiling/run1/
EOF
}

# --- 解析参数 ---
while getopts "t:o:h" opt; do
    case ${opt} in
        t) DURATION="${OPTARG}" ;;
        o) OUTPUT_NAME="${OPTARG}" ;;
        h) usage; exit 0 ;;
        *) usage; exit 1 ;;
    esac
done

# --- 校验参数 ---
if ! [[ "${DURATION}" =~ ^[0-9]+$ ]]; then
    log_error "采集时长必须为非负整数 (0 表示不限时长)"
    exit 1
fi

[[ -z "${OUTPUT_NAME}" ]] && OUTPUT_NAME="ub_bandwidth_monitor"

# --- 检查依赖 ---
if ! check_cmd ubctl; then
    log_error "ubctl 未安装, 无法执行"
    exit 1
fi

# --- 设置输出目录 ---
if [[ "${OUTPUT_NAME}" = /* ]]; then OUT_DIR="${OUTPUT_NAME}"; else OUT_DIR="${SCRIPT_DIR}/${OUTPUT_NAME}"; fi
mkdir -p "${OUT_DIR}"
OUT_FILE="${OUT_DIR}/ub_bandwidth.txt"

# --- 写入文件头 ---
{
    echo "============================================"
    echo "  UB 带宽监控 (ubctl)"
    echo "============================================"
    echo "采集时间:   $(date '+%Y-%m-%d %H:%M:%S')"
    if [[ ${DURATION} -gt 0 ]]; then
        echo "采集时长:   ${DURATION}s"
    else
        echo "采集时长:   不限 (Ctrl+C 停止)"
    fi
    echo "命令:       ${UBCTL_CMD}"
    echo "============================================"
    echo ""
} > "${OUT_FILE}"

if [[ ${DURATION} -gt 0 ]]; then
    log_info "采集时长: ${DURATION}s"
else
    log_info "不限时长采集, 按 Ctrl+C 停止"
fi
log_info "输出文件: ${OUT_FILE}"

VALID_SAMPLES=0
# --- Ctrl+C/终止信号优雅退出, 保证文件完整可读 ---
on_ub_stop() {
    echo ""
    if [[ ${VALID_SAMPLES} -eq 0 ]]; then
        log_error "收到停止信号，但没有任何有效 ubctl 采样"
        exit 1
    fi
    log_info "收到停止信号, 采集结束 (有效样本 ${VALID_SAMPLES})"
    exit 0
}
trap on_ub_stop INT TERM

# --- 采集循环: 每轮记录时间戳 + ubctl 输出, 结果追加到文件 ---
END_TS=""
if [[ ${DURATION} -gt 0 ]]; then
    END_TS=$(( $(date +%s) + DURATION ))
fi

ITER=0
while true; do
    if [[ -n "${END_TS}" ]] && [[ $(date +%s) -ge ${END_TS} ]]; then
        break
    fi
    ITER=$((ITER + 1))
    UB_RC=0
    UB_OUT="$(${UBCTL_CMD} 2>&1)" || UB_RC=$?
    {
        echo "==== $(date '+%F %T') ===="
        printf '%s\n' "${UB_OUT}"
    } >> "${OUT_FILE}"
    if [[ ${UB_RC} -eq 0 && -n "${UB_OUT}" ]]; then
        VALID_SAMPLES=$((VALID_SAMPLES + 1))
    fi
    sleep 1
done

if [[ ${VALID_SAMPLES} -eq 0 ]]; then
    log_error "ubctl 无有效采样（${ITER} 轮全部失败），见 ${OUT_FILE}"
    exit 1
fi
log_info "采集完成, 共 ${ITER} 轮、有效样本 ${VALID_SAMPLES}: ${OUT_FILE}"
