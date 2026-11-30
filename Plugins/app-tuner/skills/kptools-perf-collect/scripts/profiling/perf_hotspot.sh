#!/bin/bash
# ============================================================================
# File:    profiling/perf_hotspot.sh
# Desc:    进程热点函数采集
#          perf record 采样热点函数 + 调用栈，生成多种报告和可选火焰图
# ============================================================================

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/../lib/common.sh"

# --- 默认参数 ---
DURATION=30
FREQ=99
TARGET_PID=""
PROC_NAME=""
OUTPUT_NAME=""
FLAMEGRAPH_DIR=""
SINGLE=0
PERF_BIN="${PERF_BIN:-perf}"
PARANOID_FILE="${PERF_COLLECT_PARANOID_FILE:-/proc/sys/kernel/perf_event_paranoid}"

# --- 使用说明 ---
usage() {
    cat <<EOF
进程热点函数采集工具

用法:
    $(basename "$0") -o <输出名> [选项]

选项:
    -p <PID>     目标进程 PID (与 -n 二选一，都不指定则系统级采集 -a)
    -n <名称>    目标进程名称 (pgrep 解析 PID，支持同名多进程)
    -d <秒>      采样时长 (默认: 30)
    -f <Hz>      采样频率 (默认: 99)
    -o <名称>    输出名称 (必选)
    -F <目录>    FlameGraph 工具目录 (含 flamegraph.pl，未指定则不生成火焰图)
    -1           仅采集同名进程中的第一个 (与 -n 配合使用)
    -h           显示帮助

示例:
    $(basename "$0") -n nginx -o nginx_hotspot
    $(basename "$0") -p 12345 -d 60 -f 199 -o myapp_hot
    $(basename "$0") -d 30 -o sys_hotspot                    # 系统级
    $(basename "$0") -n vllm -o vllm_hot -F /opt/FlameGraph  # 带火焰图
    $(basename "$0") -n vllm -o vllm_hot -1                  # 同名进程只抓第一个
EOF
}

# --- 解析参数 ---
while getopts "p:n:d:f:o:F:1h" opt; do
    case ${opt} in
        p) TARGET_PID="${OPTARG}" ;;
        n) PROC_NAME="${OPTARG}" ;;
        d) DURATION="${OPTARG}" ;;
        f) FREQ="${OPTARG}" ;;
        o) OUTPUT_NAME="${OPTARG}" ;;
        F) FLAMEGRAPH_DIR="${OPTARG}" ;;
        1) SINGLE=1 ;;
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

# --- 检查依赖 ---
if [[ "${PERF_BIN}" == */* ]]; then
    [[ -x "${PERF_BIN}" ]] || { log_error "perf 不存在或不可执行: ${PERF_BIN}"; exit 1; }
else
    check_cmd "${PERF_BIN}" || { log_error "perf 未安装，请安装: yum install perf"; exit 1; }
fi

if [[ "$(id -u)" != "0" ]]; then
    PARANOID="$(cat "${PARANOID_FILE}" 2>/dev/null || echo 2)"
    if [[ "${PARANOID}" -gt 1 ]]; then
        log_error "perf record 需要 root 或 perf_event_paranoid<=1（当前 ${PARANOID}）"
        exit 1
    fi
fi

# --- 解析目标进程 ---
RECORD_TARGET=""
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
    if [[ "${SINGLE}" == "1" ]] && [[ ${PID_COUNT} -gt 1 ]]; then
        TARGET_PID=$(echo "${TARGET_PID}" | head -1)
        log_info "单进程模式 (-1)，只采集第一个进程: ${TARGET_PID}"
    fi
    RECORD_TARGET="-p $(echo "${TARGET_PID}" | tr '\n' ',' | sed 's/,$//')"
elif [[ -n "${TARGET_PID}" ]]; then
    if [[ ! -d "/proc/${TARGET_PID}" ]]; then
        log_error "进程 ${TARGET_PID} 不存在"
        exit 1
    fi
    log_info "目标进程 PID: ${TARGET_PID}"
    RECORD_TARGET="-p ${TARGET_PID}"
else
    log_info "未指定目标进程，系统级采集 (-a)"
    RECORD_TARGET="-a"
fi

# --- 设置输出目录 ---
if [[ "${OUTPUT_NAME}" = /* ]]; then OUTPUT_BASE="${OUTPUT_NAME}"; else OUTPUT_BASE="${SCRIPT_DIR}/${OUTPUT_NAME}"; fi
mkdir -p "${OUTPUT_BASE}"

log_info "采样时长: ${DURATION}s, 采样频率: ${FREQ}Hz"
log_info "输出目录: ${OUTPUT_BASE}"

# --- perf record 采样 ---
PERF_DATA="${OUTPUT_BASE}/perf.data"
section "开始 perf record 采样"
rm -f "${PERF_DATA}"
REC_RC=0
"${PERF_BIN}" record -g -F "${FREQ}" ${RECORD_TARGET} -o "${PERF_DATA}" -- sleep "${DURATION}" \
    > "${OUTPUT_BASE}/record.log" 2>&1 || REC_RC=$?
if [[ ${REC_RC} -ne 0 ]]; then
    log_error "perf record 失败 (exit=${REC_RC})，见 record.log"
    exit 1
fi
if [[ ! -s "${PERF_DATA}" ]]; then
    log_error "perf record 未生成有效的 perf.data"
    exit 1
fi

log_info "采样完成: ${PERF_DATA}"

# --- 生成报告 ---
section "生成分析报告"

log_info "生成热点报告 (带调用栈)..."
R1=0
"${PERF_BIN}" report -i "${PERF_DATA}" > "${OUTPUT_BASE}/hotspot_report.txt" 2>&1 || R1=$?
if [[ ${R1} -ne 0 ]] || [[ ! -s "${OUTPUT_BASE}/hotspot_report.txt" ]]; then
    log_error "perf report 失败 (exit=${R1})，热点报告不可用"
    exit 1
fi

log_info "生成热点报告 (无调用栈)..."
"${PERF_BIN}" report -i "${PERF_DATA}" -g none --no-children > "${OUTPUT_BASE}/hotspot_nostack.txt" 2>&1 || R2=$?
if [[ ${R2:-0} -ne 0 ]]; then
    log_warn "perf report -g none 失败 (exit=${R2})，保留带调用栈报告"
fi

log_info "生成 DSO 报告 (带调用栈, 按动态库排序)..."
"${PERF_BIN}" report -i "${PERF_DATA}" --sort=dso > "${OUTPUT_BASE}/dso_report.txt" 2>&1 || true

log_info "生成平铺 DSO 报告 (无子调用栈, 按动态库排序)..."
"${PERF_BIN}" report -i "${PERF_DATA}" -g none --no-children --sort=dso > "${OUTPUT_BASE}/flat_report.txt" 2>&1 || true

# --- 生成火焰图 (可选) ---
if [[ -z "${FLAMEGRAPH_DIR}" ]]; then
    log_warn "未指定 FlameGraph 目录 (-F)，跳过火焰图生成"
else
    FLAMEGRAPH_PL="${FLAMEGRAPH_DIR}/flamegraph.pl"
    STACKCOLLAPSE_PERF="${FLAMEGRAPH_DIR}/stackcollapse-perf.pl"

    if [[ ! -f "${FLAMEGRAPH_PL}" ]]; then
        log_error "未找到 flamegraph.pl: ${FLAMEGRAPH_PL}"
    elif [[ ! -f "${STACKCOLLAPSE_PERF}" ]]; then
        log_error "未找到 stackcollapse-perf.pl: ${STACKCOLLAPSE_PERF}"
    else
        log_info "生成火焰图..."
        svg_tmp="${OUTPUT_BASE}/.flamegraph.svg.$$"
        fg_err="${OUTPUT_BASE}/flamegraph.err.log"
        set +o pipefail
        "${PERF_BIN}" script -i "${PERF_DATA}" 2> "${fg_err}" \
            | "${STACKCOLLAPSE_PERF}" 2>> "${fg_err}" \
            | "${FLAMEGRAPH_PL}" > "${svg_tmp}" 2>> "${fg_err}"
        fg_status=("${PIPESTATUS[@]}")
        fg_rc="${fg_status[${#fg_status[@]}-1]}"
        set -o pipefail
        bad=0
        for s in "${fg_status[@]}"; do
            [[ ${s} -ne 0 ]] && bad=1
        done
        if [[ ${bad} -eq 0 && ${fg_rc} -eq 0 && -s "${svg_tmp}" ]] && grep -qE '<svg|\?xml' "${svg_tmp}"; then
            mv -f "${svg_tmp}" "${OUTPUT_BASE}/flamegraph.svg"
            log_info "火焰图已生成: ${OUTPUT_BASE}/flamegraph.svg"
        else
            rm -f "${svg_tmp}"
            log_error "火焰图生成失败（详见 ${fg_err}）"
        fi
    fi
fi

# --- 汇总 ---
section "采集完成"
log_info "输出目录: ${OUTPUT_BASE}"
log_info "输出文件:"
log_info "  perf.data           - 原始采样数据"
log_info "  hotspot_report.txt  - 热点报告 (带调用栈)"
log_info "  hotspot_nostack.txt - 热点报告 (无调用栈)"
log_info "  dso_report.txt      - DSO 报告 (按动态库排序)"
log_info "  flat_report.txt     - 平铺 DSO 报告 (无子调用栈)"
if [[ -f "${OUTPUT_BASE}/flamegraph.svg" ]]; then
    log_info "  flamegraph.svg      - 火焰图"
fi
log_info "  record.log          - 采样日志"
