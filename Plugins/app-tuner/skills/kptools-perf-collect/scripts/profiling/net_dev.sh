#!/bin/bash
# ============================================================================
# File:    profiling/net_dev.sh
# Desc:    网络设备吞吐量采集
#          推理前/推理时分别调用 sar -n DEV 采样，把每次的若干组数据汇总到一个
#          txt，最后可生成对比表格
#          --phase before:  推理前采集一次 baseline
#          --phase during:  推理时采集一次
#          --phase compare: 读取前两次结果，生成对比表格
# ============================================================================

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/../lib/common.sh"

# --- 默认参数 ---
INTERVAL=1
DURATION=10
OUTPUT_NAME=""
PHASE=""

# --- 使用说明 ---
usage() {
    cat <<EOF
网络设备吞吐量采集工具

用法:
    # 推理前采集 (抓一次 baseline)
    $(basename "$0") -o <输出名> --phase before

    # 推理时采集 (抓一次)
    $(basename "$0") -o <输出名> --phase during

    # 汇总对比表格
    $(basename "$0") -o <输出名> --phase compare

选项:
    -i <秒>      采样间隔 (默认: 1)
    -d <秒>      采样时长 (默认: 10)
    -o <名称>    输出名称 (必选，三次命令用同一个名称)
    --phase      before | during | compare (必选)
    -h           显示帮助

示例:
    $(basename "$0") -o vllm_net --phase before
    # ... 启动推理 ...
    $(basename "$0") -o vllm_net --phase during
    $(basename "$0") -o vllm_net --phase compare
    $(basename "$0") -o my_net --phase before -d 20 -i 2
EOF
}

# --- 解析参数 ---
while getopts "i:d:o:h-:" opt; do
    case ${opt} in
        i) INTERVAL="${OPTARG}" ;;
        d) DURATION="${OPTARG}" ;;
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
if ! [[ "${INTERVAL}" =~ ^[0-9]+$ ]] || [[ "${INTERVAL}" -eq 0 ]]; then
    log_error "采样间隔必须为正整数"
    exit 1
fi
if ! [[ "${DURATION}" =~ ^[0-9]+$ ]] || [[ "${DURATION}" -eq 0 ]]; then
    log_error "采样时长必须为正整数"
    exit 1
fi

# --- 计算采样次数 (sar count = 时长 / 间隔) ---
COUNT=$((DURATION / INTERVAL))
if [[ ${COUNT} -eq 0 ]]; then
    COUNT=1
fi

if [[ "${OUTPUT_NAME}" = /* ]]; then OUTPUT_BASE="${OUTPUT_NAME}"; else OUTPUT_BASE="${SCRIPT_DIR}/${OUTPUT_NAME}"; fi

# --- 检查依赖（compare 只读已有文件，不要求采样器） ---
if [[ "${PHASE}" != "compare" ]] && ! check_cmd sar; then
    log_error "sar 未安装，请安装: yum install sysstat"
    exit 1
fi

# ============================================================================
# before / during 阶段
# ============================================================================
if [[ "${PHASE}" == "before" ]] || [[ "${PHASE}" == "during" ]]; then
    mkdir -p "${OUTPUT_BASE}"

    PHASE_CN="推理前"
    [[ "${PHASE}" == "during" ]] && PHASE_CN="推理时"
    OUT_FILE="${OUTPUT_BASE}/${PHASE}.txt"

    log_info "${PHASE_CN}采集开始: 间隔 ${INTERVAL}s, 采样 ${COUNT} 次 (约 ${DURATION}s)"

    section "网络设备吞吐量采集 (${PHASE_CN})"

    # 清掉该 phase 自身的旧数据再重写（不影响其他 phase 文件，如 during 不会被删）
    rm -f "${OUT_FILE}"

    # 一次 sar 调用产出全部采样数据 + Average 汇总行，整体写入一个 txt
    {
        echo "============================================"
        echo "  网络设备吞吐量采集 (${PHASE_CN})"
        echo "============================================"
        echo "采集时间:   $(date '+%Y-%m-%d %H:%M:%S')"
        echo "采样间隔:   ${INTERVAL}s"
        echo "采样次数:   ${COUNT}"
        echo "采样时长:   约 ${DURATION}s"
        echo "============================================"
        echo ""
        sar -n DEV "${INTERVAL}" "${COUNT}" 2>&1
    } > "${OUT_FILE}"

    # 校验是否成功生成统计汇总
    if ! grep -q "^Average:" "${OUT_FILE}" 2>/dev/null; then
        log_error "采集失败，未生成统计数据: ${OUT_FILE}"
        log_error "请确认当前用户有权限运行 sar -n DEV"
        exit 1
    fi

    log_info "${PHASE_CN}采集完成: ${OUT_FILE}"

# ============================================================================
# compare 阶段
# ============================================================================
elif [[ "${PHASE}" == "compare" ]]; then
    BEFORE_FILE="${OUTPUT_BASE}/before.txt"
    DURING_FILE="${OUTPUT_BASE}/during.txt"

    if [[ ! -f "${BEFORE_FILE}" ]] || [[ ! -f "${DURING_FILE}" ]]; then
        log_error "缺少 before/during 数据，请先执行 --phase before 和 --phase during"
        exit 1
    fi

    TABLE_FILE="${OUTPUT_BASE}/compare_table.txt"

    # 清掉旧对比表再重写
    rm -f "${TABLE_FILE}"

    # 从 before/during 各自的 Average 行按接口名对齐，取 rxpck/txpck/rxkB/txkB 四列
    {
        echo "============================================"
        echo "  网络设备吞吐量对比表"
        echo "============================================"
        echo "生成时间: $(date '+%Y-%m-%d %H:%M:%S')"
        echo "============================================"
        echo ""
        printf "接口名\t推理前rxpck/s\t推理前txpck/s\t推理前rxkB/s\t推理前txkB/s\t推理时rxpck/s\t推理时txpck/s\t推理时rxkB/s\t推理时txkB/s\n"
        awk '
        FNR==1 { file_idx++ }
        file_idx==1 && /^Average:/ && $2 != "IFACE" {
            before[$2] = $3 "\t" $4 "\t" $5 "\t" $6
            ifaces[$2] = 1
        }
        file_idx==2 && /^Average:/ && $2 != "IFACE" {
            during[$2] = $3 "\t" $4 "\t" $5 "\t" $6
            ifaces[$2] = 1
        }
        END {
            for (iface in ifaces) {
                b = (iface in before) ? before[iface] : "N/A\tN/A\tN/A\tN/A"
                d = (iface in during) ? during[iface] : "N/A\tN/A\tN/A\tN/A"
                printf "%s\t%s\t%s\n", iface, b, d
            }
        }
        ' "${BEFORE_FILE}" "${DURING_FILE}" | sort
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
