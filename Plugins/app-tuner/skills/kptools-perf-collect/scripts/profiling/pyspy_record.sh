#!/bin/bash
# ============================================================================
# File:    profiling/pyspy_record.sh
# Desc:    使用 py-spy record 采集 Python 进程火焰图 (SVG)
#          py-spy record -o profile_<名称>.svg --pid <pid> --duration <秒> --rate <Hz>
#          duration / rate 默认均为 30
# ============================================================================

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/../lib/common.sh"

# --- 默认参数 ---
TARGET_PID=""
DURATION=30
RATE=30
OUTPUT_NAME=""

# --- 使用说明 ---
usage() {
    cat <<EOF
py-spy 火焰图采集工具

用法:
    $(basename "$0") -p <PID> [-d <秒>] [-r <Hz>] [-o <名称>]

选项:
    -p <PID>     目标进程 PID (必选)
    -d <秒>      采样时长 (默认: 30)
    -r <Hz>      采样频率 (默认: 30)
    -o <名称>    输出名称, 生成 profile_<名称>.svg (默认: pid_<PID>)
    -h           显示帮助

示例:
    $(basename "$0") -p 12345                       # -> profile_pid_12345.svg
    $(basename "$0") -p 12345 -o vllm              # -> profile_vllm.svg
    $(basename "$0") -p 12345 -d 60 -r 50 -o vllm
EOF
}

# --- 解析参数 ---
while getopts "p:d:r:o:h" opt; do
    case ${opt} in
        p) TARGET_PID="${OPTARG}" ;;
        d) DURATION="${OPTARG}" ;;
        r) RATE="${OPTARG}" ;;
        o) OUTPUT_NAME="${OPTARG}" ;;
        h) usage; exit 0 ;;
        *) usage; exit 1 ;;
    esac
done

# --- 校验参数 ---
if [[ -z "${TARGET_PID}" ]]; then
    log_error "必须使用 -p 指定目标进程 PID"
    usage
    exit 1
fi
if ! [[ "${DURATION}" =~ ^[0-9]+$ ]] || [[ "${DURATION}" -eq 0 ]]; then
    log_error "采样时长必须为正整数"
    exit 1
fi
if ! [[ "${RATE}" =~ ^[0-9]+$ ]] || [[ "${RATE}" -eq 0 ]]; then
    log_error "采样频率必须为正整数"
    exit 1
fi

[[ -z "${OUTPUT_NAME}" ]] && OUTPUT_NAME="pid_${TARGET_PID}"

# --- 检查依赖 ---
if ! check_cmd py-spy; then
    log_error "py-spy 未安装, 无法执行"
    exit 1
fi

# --- 校验目标进程存在 ---
if [[ ! -d "/proc/${TARGET_PID}" ]]; then
    log_error "进程 ${TARGET_PID} 不存在"
    exit 1
fi

# --- 输出路径 ---
if [[ "${OUTPUT_NAME}" = /* ]]; then
    SVG_FILE="${OUTPUT_NAME}"
    LOG_FILE="${OUTPUT_NAME}.log"
else
    SVG_FILE="${SCRIPT_DIR}/profile_${OUTPUT_NAME}.svg"
    LOG_FILE="${SCRIPT_DIR}/profile_${OUTPUT_NAME}.log"
fi

section "py-spy 采样"
log_info "目标 PID:  ${TARGET_PID}"
log_info "采样时长:  ${DURATION}s"
log_info "采样频率:  ${RATE}Hz"
log_info "输出文件:  ${SVG_FILE}"

# 清掉旧产物, 避免失败时残留旧 svg 误判为成功
rm -f "${SVG_FILE}" "${LOG_FILE}"

# py-spy record 自带 --duration 控制采样时长, 采样结束后写出 svg 并退出
# 进度信息 (stderr) 实时显示并记录到日志
py-spy record -o "${SVG_FILE}" --pid "${TARGET_PID}" \
    --duration "${DURATION}" --rate "${RATE}" 2>&1 | tee "${LOG_FILE}"
RC=${PIPESTATUS[0]}

if [[ ${RC} -ne 0 ]]; then
    log_error "py-spy 执行失败 (rc=${RC}), 见日志: ${LOG_FILE}"
    exit 1
fi

if [[ ! -s "${SVG_FILE}" ]]; then
    log_error "未生成 SVG 文件: ${SVG_FILE}"
    exit 1
fi

log_info "完成: ${SVG_FILE}"
log_info "日志: ${LOG_FILE}"
