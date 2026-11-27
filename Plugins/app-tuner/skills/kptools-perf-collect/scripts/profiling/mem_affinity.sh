#!/bin/bash
# ============================================================================
# File:    profiling/mem_affinity.sh
# Desc:    进程内存亲和性采集
#          推理前/推理时分两次采集，最后汇总对比
#          --phase before:  推理前采集一次 baseline
#          --phase during:  推理时采集一次
#          --compare:       读取前两次结果，生成对比表格
# ============================================================================

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/../lib/common.sh"

# --- 默认参数 ---
PROC_NAME=""
PROC_PID=""
OUTPUT_NAME=""
PHASE=""

# --- 使用说明 ---
usage() {
    cat <<EOF
进程内存亲和性采集工具

用法:
    # 推理前采集 (抓一次 baseline)
    $(basename "$0") (-n <进程名> | -p <PID>) -o <输出名> --phase before

    # 推理时采集 (抓一次)
    $(basename "$0") -n <进程名> -o <输出名> --phase during

    # 汇总对比表格
    $(basename "$0") -o <输出名> --phase compare

选项:
    -n <名称>    主进程名称 (before/during 使用)
    -p <PID>     精确采集指定 PID (before/during 使用，优先于 -n)
    -o <名称>    输出名称 (必选，三次命令用同一个名称)
    --phase      before | during | compare (必选)
    -h           显示帮助

示例:
    $(basename "$0") -n vllm -o vllm_mem --phase before
    # ... 启动推理 ...
    $(basename "$0") -n vllm -o vllm_mem --phase during
    $(basename "$0") -o vllm_mem --phase compare
EOF
}

# --- 解析参数 ---
while getopts "n:p:o:h-:" opt; do
    case ${opt} in
        n) PROC_NAME="${OPTARG}" ;;
        p) PROC_PID="${OPTARG}" ;;
        o) OUTPUT_NAME="${OPTARG}" ;;
        h) usage; exit 0 ;;
        -)
            case "${OPTARG}" in
                phase) PHASE="${!OPTIND}"; OPTIND=$((OPTIND + 1)) ;;
                phase=*) PHASE="${OPTARG#phase=}" ;;
                *) log_error "未知选项: --${OPTARG}"; usage; exit 1 ;;
            esac
            ;;
        *) usage; exit 1 ;;
    esac
done

# --- 校验参数 ---
if [[ -z "${OUTPUT_NAME}" ]]; then
    log_error "必须使用 -o 指定输出名称"
    usage
    exit 1
fi
if [[ -z "${PHASE}" ]]; then
    log_error "必须使用 --phase 指定阶段 (before/during/compare)"
    usage
    exit 1
fi

if [[ "${OUTPUT_NAME}" = /* ]]; then OUTPUT_BASE="${OUTPUT_NAME}"; else OUTPUT_BASE="${SCRIPT_DIR}/${OUTPUT_NAME}"; fi

# ============================================================================
# 采集函数: 对每个 PID 采集 taskset + numastat
# ============================================================================
collect_one_snapshot() {
    local pid=$1
    local outfile=$2

    local parent_name
    parent_name=$(cat /proc/${pid}/comm 2>/dev/null || echo "N/A")

    {
        echo "PID: ${pid}"
        echo "进程名称: ${parent_name}"
        echo ""
        echo "--- taskset -pc ---"
        taskset -pc ${pid} 2>/dev/null || echo "失败"
        echo ""
        echo "--- numastat -p ---"
        numastat -p ${pid} 2>/dev/null || echo "失败 (numastat 未安装或进程不存在)"
    } > "${outfile}"
}

# ============================================================================
# before / during 阶段
# ============================================================================
if [[ "${PHASE}" == "before" ]] || [[ "${PHASE}" == "during" ]]; then
    if [[ -z "${PROC_NAME}" && -z "${PROC_PID}" ]]; then
        log_error "before/during 阶段必须使用 -n 指定进程名称或 -p 指定 PID"
        usage
        exit 1
    fi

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

    mkdir -p "${OUTPUT_BASE}"

    valid_snapshots=0
    for PID in ${ALL_PIDS}; do
        if [[ ! -d "/proc/${PID}/task" ]]; then
            log_warn "进程 ${PID} 已不存在，跳过"
            continue
        fi
        snap_file="${OUTPUT_BASE}/${PHASE}_pid_${PID}.txt"
        collect_one_snapshot "${PID}" "${snap_file}"
        valid_snapshots=$((valid_snapshots + 1))
        log_info "  ${PHASE} PID ${PID} 已采集: ${snap_file}"
    done

    if [[ ${valid_snapshots} -eq 0 ]]; then
        log_error "${PHASE} 阶段没有任何有效快照（候选进程均已退出）"
        exit 1
    fi
    log_info "${PHASE} 阶段采集完成（${valid_snapshots} 个快照）"

# ============================================================================
# compare 阶段
# ============================================================================
elif [[ "${PHASE}" == "compare" ]]; then
    if [[ ! -d "${OUTPUT_BASE}" ]]; then
        log_error "输出目录不存在: ${OUTPUT_BASE}"
        log_error "请先执行 --phase before 和 --phase during"
        exit 1
    fi

    shopt -s nullglob
    before_files=("${OUTPUT_BASE}"/before_pid_*.txt)
    during_files=("${OUTPUT_BASE}"/during_pid_*.txt)
    if [[ ${#before_files[@]} -eq 0 ]] || [[ ${#during_files[@]} -eq 0 ]]; then
        log_error "compare 需要 before 与 during 两阶段有效快照（当前 before=${#before_files[@]} during=${#during_files[@]}）"
        exit 1
    fi

    TABLE_FILE="${OUTPUT_BASE}/compare_table.txt"

    {
        echo "============================================"
        echo "  进程内存亲和性对比表"
        echo "============================================"
        echo "采集时间: $(date '+%Y-%m-%d %H:%M:%S')"
        echo "============================================"
        echo ""

        printf "进程名称\tPID\t可用CPU核\t推理前NUMA内存\t推理时NUMA内存\n"

        has_data=false

        for before_file in "${OUTPUT_BASE}"/before_pid_*.txt; do
            [[ -f "${before_file}" ]] || continue
            has_data=true

            pid=$(grep "^PID:" "${before_file}" 2>/dev/null | awk '{print $2}')
            [[ -z "${pid}" ]] && continue

            proc_name=$(grep "^进程名称:" "${before_file}" 2>/dev/null | sed 's/进程名称: //')

            before_affinity=$(grep "current affinity list:" "${before_file}" 2>/dev/null \
                | sed 's/.*current affinity list: //' || echo "N/A")
            [[ -z "${before_affinity}" ]] && before_affinity="N/A"

            before_numa=$(awk '/^--- numastat/,0' "${before_file}" 2>/dev/null \
                | grep "^Total" | head -1 | awk '{
                    nf=NF-1
                    out=""
                    for(i=2;i<=nf;i++) out=out sprintf("Node%d:%.2f ", i-2, $i)
                    out=out sprintf("Total:%.2f", $NF)
                    print out
                }' || echo "N/A")
            [[ -z "${before_numa}" ]] && before_numa="N/A"

            during_file="${OUTPUT_BASE}/during_pid_${pid}.txt"
            during_numa="N/A"
            during_affinity="N/A"

            if [[ -f "${during_file}" ]]; then
                during_affinity=$(grep "current affinity list:" "${during_file}" 2>/dev/null \
                    | sed 's/.*current affinity list: //' || echo "N/A")
                [[ -z "${during_affinity}" ]] && during_affinity="N/A"

                during_numa=$(awk '/^--- numastat/,0' "${during_file}" 2>/dev/null \
                    | grep "^Total" | head -1 | awk '{
                        nf=NF-1
                        out=""
                        for(i=2;i<=nf;i++) out=out sprintf("Node%d:%.2f ", i-2, $i)
                        out=out sprintf("Total:%.2f", $NF)
                        print out
                    }' || echo "N/A")
                [[ -z "${during_numa}" ]] && during_numa="N/A"
            fi

            printf "%s\t%s\t%s\t%s\t%s\n" \
                "${proc_name}" "${pid}" "${before_affinity}" "${before_numa}" "${during_numa}"
        done

        if [[ "${has_data}" == "false" ]]; then
            echo ""
            echo "未找到 before 阶段数据，请先执行 --phase before"
        fi
    } > "${TABLE_FILE}.tsv.tmp"
    if command -v column >/dev/null 2>&1; then
        column -t -s $'\t' "${TABLE_FILE}.tsv.tmp" > "${TABLE_FILE}" || cp "${TABLE_FILE}.tsv.tmp" "${TABLE_FILE}"
    else
        log_warn "column 未安装，保留 TSV 格式对比表"
        cp "${TABLE_FILE}.tsv.tmp" "${TABLE_FILE}"
    fi
    rm -f "${TABLE_FILE}.tsv.tmp"

    log_info "对比表格已生成: ${TABLE_FILE}"

else
    log_error "未知 phase: ${PHASE}，支持 before/during/compare"
    usage
    exit 1
fi
