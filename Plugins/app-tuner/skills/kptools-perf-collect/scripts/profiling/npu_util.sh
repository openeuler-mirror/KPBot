#!/bin/bash
# ============================================================================
# File:    profiling/npu_util.sh
# Desc:    使用 npu-smi info watch 采集 NPU 利用率，输出到 txt
#          默认采集 10s，可用 -t 指定时长
# ============================================================================

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/../lib/common.sh"

# --- 默认参数 ---
DURATION=10
OUTPUT_NAME=""

# --- 使用说明 ---
usage() {
    cat <<EOF
NPU 利用率采集工具 (npu-smi info watch)

用法:
    $(basename "$0") [-t <秒>] [-o <名称>]

选项:
    -t <秒>      采集时长 (默认: 10)
    -o <名称>    输出目录名 (默认: npu_util)
    -h           显示帮助

示例:
    $(basename "$0")                    # 默认采集 10s
    $(basename "$0") -t 30              # 采集 30s
    $(basename "$0") -t 60 -o run1      # 采集 60s, 输出到 profiling/run1/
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
if ! [[ "${DURATION}" =~ ^[0-9]+$ ]] || [[ "${DURATION}" -eq 0 ]]; then
    log_error "采集时长必须为正整数"
    exit 1
fi

[[ -z "${OUTPUT_NAME}" ]] && OUTPUT_NAME="npu_util"

# --- 检查依赖 ---
if ! check_cmd npu-smi; then
    log_error "npu-smi 未安装, 无法执行"
    exit 1
fi

# --- 设置输出目录 ---
if [[ "${OUTPUT_NAME}" = /* ]]; then OUT_DIR="${OUTPUT_NAME}"; else OUT_DIR="${SCRIPT_DIR}/${OUTPUT_NAME}"; fi
mkdir -p "${OUT_DIR}"
OUT_FILE="${OUT_DIR}/npu_smi.txt"

section "NPU 利用率采集"
log_info "采集时长: ${DURATION}s"
log_info "输出目录: ${OUT_DIR}"

# --- 采集: timeout 控制时长, npu-smi info watch 持续输出利用率 ---
# 中间结果先写临时文件, 便于校验后再写入最终 txt
RAW_FILE="${OUT_DIR}/.npu_raw"
rm -f "${RAW_FILE}"

timeout "${DURATION}" npu-smi info watch >"${RAW_FILE}" 2>&1
RC=$?

# 124 = timeout 正常终止 (npu-smi 被超时结束, 符合预期)
# 0   = npu-smi 自行退出 (部分版本在非 TTY 下可能只输出一次即退出)
if [[ ${RC} -ne 124 ]] && [[ ${RC} -ne 0 ]]; then
    log_error "npu-smi info watch 执行失败 (rc=${RC})"
    sed 's/^/    /' "${RAW_FILE}" >&2
    rm -f "${RAW_FILE}"
    exit 1
fi

if [[ ! -s "${RAW_FILE}" ]]; then
    log_error "npu-smi info watch 无输出"
    rm -f "${RAW_FILE}"
    exit 1
fi

# --- 写入最终 txt (横幅 + 原始输出) ---
{
    echo "============================================"
    echo "  NPU 利用率采集 (npu-smi info watch)"
    echo "============================================"
    echo "采集时间:   $(date '+%Y-%m-%d %H:%M:%S')"
    echo "采集时长:   ${DURATION}s"
    echo "命令:       timeout ${DURATION} npu-smi info watch"
    echo "============================================"
    echo ""
    cat "${RAW_FILE}"
} > "${OUT_FILE}"

rm -f "${RAW_FILE}"

log_info "采集完成: ${OUT_FILE}"
