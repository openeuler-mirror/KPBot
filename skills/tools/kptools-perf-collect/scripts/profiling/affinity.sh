#!/bin/bash
# ============================================================================
# File:    profiling/affinity.sh
# Desc:    进程线程亲和性采集
#          采集指定进程及其所有线程的 CPU 亲和性、最后运行核等信息
#          支持同名多进程，多次采样后整合为汇总表格
# ============================================================================

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/../lib/common.sh"

# --- 默认参数 ---
DURATION=60
INTERVAL=5
PROC_NAME=""
PROC_PID=""
OUTPUT_NAME=""
NO_CMDLINE=0

# --- 使用说明 ---
usage() {
    cat <<EOF
进程线程亲和性采集工具

用法:
    $(basename "$0") (-n <进程名> | -p <PID>) -o <输出名> [选项]

选项:
    -n <名称>    主进程名称（支持同名多进程）
    -p <PID>     精确采集指定 PID（不与 -n 混用）
    -d <秒>      采样时长 (默认: 60)
    -i <秒>      采样间隔 (默认: 5)
    -o <名称>    输出名称 (必选)
    -P           不显示父进程启动命令 (避免过长命令影响表格)
    -h           显示帮助

示例:
    $(basename "$0") -n nginx -o nginx_affinity -d 120 -i 10
    $(basename "$0") -n vllm -o vllm_affinity -d 60 -i 5
    $(basename "$0") -n vllm -o vllm_affinity -P
EOF
}

# --- 解析参数 ---
while getopts "n:p:d:i:o:Ph" opt; do
    case ${opt} in
        n) PROC_NAME="${OPTARG}" ;;
        p) PROC_PID="${OPTARG}" ;;
        d) DURATION="${OPTARG}" ;;
        i) INTERVAL="${OPTARG}" ;;
        o) OUTPUT_NAME="${OPTARG}" ;;
        P) NO_CMDLINE=1 ;;
        h) usage; exit 0 ;;
        *) usage; exit 1 ;;
    esac
done

# --- 校验参数 ---
if [[ -n "${PROC_NAME}" && -n "${PROC_PID}" ]]; then
    log_error "-n 与 -p 不可同时指定"
    exit 1
fi
if [[ -z "${PROC_NAME}" && -z "${PROC_PID}" ]]; then
    log_error "必须使用 -n 指定进程名称或 -p 指定 PID"
    usage
    exit 1
fi
if [[ -z "${OUTPUT_NAME}" ]]; then
    log_error "必须使用 -o 指定输出名称"
    usage
    exit 1
fi

# --- 查找目标 PID：-p 精确使用，-n 才按名称查找并排除采集器自身 ---
if [[ -n "${PROC_PID}" ]]; then
    [[ -d "/proc/${PROC_PID}" ]] || { log_error "进程 ${PROC_PID} 不存在"; exit 1; }
    ALL_PIDS="${PROC_PID}"
    PROC_NAME="$(cat "/proc/${PROC_PID}/comm" 2>/dev/null || echo "${PROC_PID}")"
else
    ALL_PIDS=$(pgrep -x "${PROC_NAME}" 2>/dev/null || true)
    if [[ -z "${ALL_PIDS}" ]]; then
        ALL_PIDS=$(pgrep -f "${PROC_NAME}" 2>/dev/null | filter_self_pids || true)
    fi
fi
if [[ -z "${ALL_PIDS}" ]]; then
    log_error "未找到进程: ${PROC_NAME}"
    exit 1
fi

PID_COUNT=$(echo "${ALL_PIDS}" | wc -w)
log_info "找到 ${PID_COUNT} 个 \"${PROC_NAME}\" 进程: $(echo ${ALL_PIDS} | tr '\n' ' ')"

# --- 设置输出目录 ---
if [[ "${OUTPUT_NAME}" = /* ]]; then OUTPUT_BASE="${OUTPUT_NAME}"; else OUTPUT_BASE="${SCRIPT_DIR}/${OUTPUT_NAME}"; fi
mkdir -p "${OUTPUT_BASE}"

log_info "采样时长: ${DURATION}s, 采样间隔: ${INTERVAL}s"
log_info "输出目录: ${OUTPUT_BASE}"

# --- 为每个 PID 创建子目录，采集父进程信息 (只采集一次) ---
declare -a VALID_PIDS=()
for PID in ${ALL_PIDS}; do
    if [[ ! -d "/proc/${PID}/task" ]]; then
        log_warn "进程 ${PID} 已不存在，跳过"
        continue
    fi
    VALID_PIDS+=("${PID}")

    PID_DIR="${OUTPUT_BASE}/pid_${PID}"
    mkdir -p "${PID_DIR}"

    PARENT_NAME=$(cat /proc/${PID}/comm 2>/dev/null || echo "N/A")
    PARENT_CMDLINE=$(cat /proc/${PID}/cmdline 2>/dev/null | tr '\0' ' ' || echo "N/A")

    {
        echo "父进程名称: ${PARENT_NAME}"
        echo "父进程PID:  ${PID}"
        echo "父进程启动命令: ${PARENT_CMDLINE}"
    } > "${PID_DIR}/parent_info.txt"

    log_info "  PID ${PID}: ${PARENT_NAME} | ${PARENT_CMDLINE}"
done

if [[ ${#VALID_PIDS[@]} -eq 0 ]]; then
    log_error "没有有效的进程可采集"
    exit 1
fi

# --- 采样循环 ---
START_TIME=$(date +%s)
SAMPLE_SEQ=0

while true; do
    CURRENT_TIME=$(date +%s)
    ELAPSED=$((CURRENT_TIME - START_TIME))

    if [[ ${ELAPSED} -ge ${DURATION} ]]; then
        break
    fi

    SAMPLE_SEQ=$((SAMPLE_SEQ + 1))
    REMAINING_PIDS=()

    for PID in "${VALID_PIDS[@]}"; do
        if [[ ! -d "/proc/${PID}/task" ]]; then
            log_warn "进程 ${PID} 已退出，停止采集该进程"
            continue
        fi
        REMAINING_PIDS+=("${PID}")

        PID_DIR="${OUTPUT_BASE}/pid_${PID}"
        SNAP_FILE="${PID_DIR}/snapshot_$(printf '%03d' ${SAMPLE_SEQ})_$(date '+%H%M%S').txt"

        TIDS=$(ls /proc/${PID}/task/ 2>/dev/null || true)

        {
            echo "=== 快照 #${SAMPLE_SEQ} (PID ${PID}) ==="
            echo "时间: $(date '+%Y-%m-%d %H:%M:%S')"
            echo "已采样: ${ELAPSED}s / ${DURATION}s"
            echo "进程: ${PROC_NAME} (PID: ${PID})"
            echo "线程数: $(echo ${TIDS} | wc -w)"
            echo ""
            echo "--- 线程亲和性 (/proc 直接读取) ---"
            for tid in ${TIDS}; do
                affinity=$(grep "Cpus_allowed_list:" /proc/${PID}/task/${tid}/status 2>/dev/null \
                    | awk '{print $2}' || echo "N/A")
                [[ -z "${affinity}" ]] && affinity="N/A"
                last_cpu=$(sed 's/.*) //' /proc/${PID}/task/${tid}/stat 2>/dev/null | awk '{print $37}')
                [[ -z "${last_cpu}" ]] && last_cpu="N/A"
                echo "[TID:${tid}] ${affinity} ${last_cpu}"
            done
            echo ""
            echo "--- ps 线程信息 ---"
            ps -Lo pid,tid,psr,time,comm -p ${PID} 2>/dev/null || echo "失败"
        } > "${SNAP_FILE}"
    done

    VALID_PIDS=("${REMAINING_PIDS[@]}")
    if [[ ${#VALID_PIDS[@]} -eq 0 ]]; then
        log_warn "所有进程已退出，停止采样"
        break
    fi

    log_info "快照 #${SAMPLE_SEQ} 已保存 (${ELAPSED}s/${DURATION}s) - ${#VALID_PIDS[@]} 个进程"

    sleep ${INTERVAL}
done

log_info "采样完成，共 ${SAMPLE_SEQ} 个快照"

# --- 生成汇总表格 ---
log_info "正在生成汇总表格..."

TABLE_FILE="${OUTPUT_BASE}/summary_table.txt"
CSV_FILE="${OUTPUT_BASE}/summary_table.csv"
TABLE_RAW="${OUTPUT_BASE}/_table_raw.tsv"

# 先生成 tab 分隔的原始表格数据 (表头 + 数据行)
{
    if [[ "${NO_CMDLINE}" == "1" ]]; then
        printf "子线程名称\t子线程TID\t可用CPU核\t最后运行CPU\tCPU时间\t父进程\t父进程PID\n"
    else
        printf "子线程名称\t子线程TID\t可用CPU核\t最后运行CPU\tCPU时间\t父进程\t父进程PID\t父进程启动命令\n"
    fi

    for PID in "${VALID_PIDS[@]}"; do
        PID_DIR="${OUTPUT_BASE}/pid_${PID}"
        LAST_SNAP=$(ls -1 "${PID_DIR}"/snapshot_*.txt 2>/dev/null | sort | tail -1)

        if [[ -z "${LAST_SNAP}" ]] || [[ ! -f "${LAST_SNAP}" ]]; then
            continue
        fi

        PARENT_NAME=$(head -1 "${PID_DIR}/parent_info.txt" 2>/dev/null | sed 's/父进程名称: //')
        PARENT_CMDLINE=$(grep "启动命令" "${PID_DIR}/parent_info.txt" 2>/dev/null | sed 's/父进程启动命令: //')

        awk '/^--- ps/,0' "${LAST_SNAP}" | grep -v "^--- ps" | grep -v "^$" | tail -n +2 | while read -r pid tid psr cputime comm; do
            [[ -z "${tid}" ]] && continue
            tid_line=$(grep -F "[TID:${tid}]" "${LAST_SNAP}" 2>/dev/null || true)
            affinity=$(echo "${tid_line}" | awk '{print $2}')
            [[ -z "${affinity}" ]] && affinity="N/A"
            last_cpu=$(echo "${tid_line}" | awk '{print $3}')
            [[ -z "${last_cpu}" ]] && last_cpu="${psr}"
            if [[ "${NO_CMDLINE}" == "1" ]]; then
                printf "%s\t%s\t%s\t%s\t%s\t%s\t%s\n" \
                    "${comm}" "${tid}" "${affinity}" "${last_cpu}" "${cputime}" "${PARENT_NAME}" "${PID}"
            else
                printf "%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n" \
                    "${comm}" "${tid}" "${affinity}" "${last_cpu}" "${cputime}" "${PARENT_NAME}" "${PID}" "${PARENT_CMDLINE}"
            fi
        done
    done
} > "${TABLE_RAW}"

# 生成 txt (带装饰头 + column -t 对齐，UTF-8 BOM 防止 Windows 编辑器中文乱码)
{
    printf '\xEF\xBB\xBF'
    echo "============================================"
    echo "  进程线程亲和性汇总表"
    echo "============================================"
    echo "采集时间:   $(date '+%Y%m%d %H%M%S')"
    echo "进程名称:   ${PROC_NAME}"
    echo "进程数量:   ${#VALID_PIDS[@]}"
    echo "采样次数:   ${SAMPLE_SEQ}"
    echo "采样间隔:   ${INTERVAL}s"
    echo "采样时长:   ${DURATION}s"
    echo "============================================"
    echo ""
    if command -v column >/dev/null 2>&1; then
        column -t -s $'\t' "${TABLE_RAW}" || { log_warn "column 执行失败，保留 TSV 格式汇总表"; cat "${TABLE_RAW}"; }
    else
        log_warn "column 未安装，保留 TSV 格式汇总表"
        cat "${TABLE_RAW}"
    fi
} > "${TABLE_FILE}"

# 生成 csv (逗号分隔，字段加引号，UTF-8 BOM 使 Excel 可直接打开不乱码)
{ printf '\xEF\xBB\xBF'; awk -F'\t' 'BEGIN{OFS=","} {for(i=1;i<=NF;i++){gsub(/"/,"\"\"",$i); $i="\""$i"\""}; print}' "${TABLE_RAW}"; } > "${CSV_FILE}"

rm -f "${TABLE_RAW}"

log_info "汇总表格已生成:"
log_info "  ${TABLE_FILE}  (文本格式)"
log_info "  ${CSV_FILE}  (CSV 格式，UTF-8 带 BOM，Excel 打开不乱码)"
log_info "全部完成，输出目录: ${OUTPUT_BASE}"
