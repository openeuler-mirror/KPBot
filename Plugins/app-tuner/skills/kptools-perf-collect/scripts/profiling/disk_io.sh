#!/bin/bash
# ============================================================================
# File:    profiling/disk_io.sh
# Desc:    磁盘设备吞吐量采集
#          推理前/推理时分别调用 iostat -y -d 采样，把每次的若干组原始数据 + 计算
#          均值汇总到一个 txt，最后可生成对比表格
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
磁盘设备吞吐量采集工具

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
    $(basename "$0") -o vllm_disk --phase before
    # ... 启动推理 ...
    $(basename "$0") -o vllm_disk --phase during
    $(basename "$0") -o vllm_disk --phase compare
    $(basename "$0") -o my_disk --phase before -d 20 -i 2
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

# --- 计算采样次数 (iostat count = 时长 / 间隔) ---
COUNT=$((DURATION / INTERVAL))
if [[ ${COUNT} -eq 0 ]]; then
    COUNT=1
fi

if [[ "${OUTPUT_NAME}" = /* ]]; then OUTPUT_BASE="${OUTPUT_NAME}"; else OUTPUT_BASE="${SCRIPT_DIR}/${OUTPUT_NAME}"; fi

# --- 检查依赖（compare 只读已有文件，不要求采样器） ---
if [[ "${PHASE}" != "compare" ]] && ! check_cmd iostat; then
    log_error "iostat 未安装，请安装: yum install sysstat"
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

    section "磁盘设备吞吐量采集 (${PHASE_CN})"

    # -y 跳过开机累计首报，-d 仅输出设备统计；一次调用产出全部区间样本
    RAW="$(iostat -y -d "${INTERVAL}" "${COUNT}" 2>&1)"
    RC=$?

    if [[ ${RC} -ne 0 ]] || ! grep -q "^Device" <<< "${RAW}"; then
        log_error "iostat 采集失败 (rc=${RC})"
        log_error "请确认 sysstat 已安装且当前用户有权限运行 iostat"
        exit 1
    fi

    # 清掉该 phase 自身的旧数据再重写（不影响其他 phase 文件，如 during 不会被删）
    rm -f "${OUT_FILE}"

    # 计算各设备跨样本均值 (tps / kB_read/s / kB_wrtn/s)，附加在原始数据之后
    # 便于 compare 阶段直接解析，也使单个 txt 自包含汇总
    {
        echo "============================================"
        echo "  磁盘设备吞吐量采集 (${PHASE_CN})"
        echo "============================================"
        echo "采集时间:   $(date '+%Y-%m-%d %H:%M:%S')"
        echo "采样间隔:   ${INTERVAL}s"
        echo "采样次数:   ${COUNT}"
        echo "采样时长:   约 ${DURATION}s"
        echo "============================================"
        echo ""
        printf '%s\n' "${RAW}"
        echo ""
        echo "Average (computed):"
        printf '%s\n' "${RAW}" | awk '
            /^Device/ { n++; in_data=1; next }
            # 只在 Device 表头之后累计，避免把 iostat 系统头行（内核版本等）当设备行。
            in_data && NF>=4 && $2 ~ /^[0-9.]+$/ {
                dev=$1
                tps[dev]+=$2; rds[dev]+=$3; wrs[dev]+=$4
                cnt[dev]++
                seen[dev]=1
            }
            END {
                for (d in seen) {
                    c = cnt[d]+0; if (c==0) c=1
                    printf "Average: %s %.2f %.2f %.2f\n", d, tps[d]/c, rds[d]/c, wrs[d]/c
                }
            }
        ' | sort
    } > "${OUT_FILE}"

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

    # 从 before/during 各自的 "Average:" 计算均值行按设备名对齐，取 tps/kB_read/s/kB_wrtn/s 三列
    {
        echo "============================================"
        echo "  磁盘设备吞吐量对比表"
        echo "============================================"
        echo "生成时间: $(date '+%Y-%m-%d %H:%M:%S')"
        echo "============================================"
        echo ""
        printf "设备名\t推理前tps\t推理前kB读/s\t推理前kB写/s\t推理时tps\t推理时kB读/s\t推理时kB写/s\n"
        awk '
        FNR==1 { file_idx++ }
        file_idx==1 && /^Average:/ && $2 != "Device" {
            before[$2] = $3 "\t" $4 "\t" $5
            devs[$2] = 1
        }
        file_idx==2 && /^Average:/ && $2 != "Device" {
            during[$2] = $3 "\t" $4 "\t" $5
            devs[$2] = 1
        }
        END {
            for (d in devs) {
                b = (d in before) ? before[d] : "N/A\tN/A\tN/A"
                v = (d in during) ? during[d] : "N/A\tN/A\tN/A"
                printf "%s\t%s\t%s\n", d, b, v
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
