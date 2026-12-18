#!/bin/bash
# ============================================================================
# File:    scripts/collect.sh
# Desc:    Record a perf.data with call stacks, then extract vLLM focus-thread
#          hotspot reports (functions + libraries) from it.
# ============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DURATION=30
FREQ=99
PID=""
NAME=""
ALL_CPUS=0
OUT=""
THREADS=""
FLAMEGRAPH_DIR=""
PGREP_FULL=0

usage() {
    cat <<EOF
vLLM 线程热点采集 (kptools-vllm-thread-hotspots)

用法:
    $(basename "$0") -p <PID> [选项]
    $(basename "$0") -n <进程名> [选项]
    $(basename "$0") -a [选项]              # 系统级采集（通常需 root）

选项:
    -p <PID>          目标进程 PID
    -n <进程名>       目标进程 comm（pgrep -x 精确匹配，可多个）
    --pgrep-full      -n 改为匹配完整命令行（pgrep -f），可能命中无关进程
    -a                采集所有 CPU（会抓到同核其他线程，后续按线程过滤）
    -d <秒>           采集时长 (默认: 30)
    -f <Hz>           采样频率 (默认: 99)
    -o <目录>         输出目录 (默认: ./thread-hotspots-<时间戳>)
    --threads <列表>  目标线程名，逗号分隔，* 为前缀通配
                      (默认: vllm,vllm_enginecor,vllm_dpcoordin,vllm_worker*,
                       acl_thread,release_thread,rt_recycle*)
    --flamegraph-dir <目录>
                      FlameGraph 目录（含 stackcollapse-perf.pl、flamegraph.pl）
    -h                显示帮助

说明:
    perf record 固定带 -g 采集调用栈；生成报告时用 -g none --no-children 解析，
    并按目标线程过滤、重新计算占比。火焰图不过滤线程。
EOF
}

need_value() {
    if [[ -z "${2:-}" ]]; then
        echo "ERROR: $1 需要一个参数值" >&2
        exit 2
    fi
}

# 取 /proc/<pid>/stat 的 PPID：comm 用括号包裹且可含空格，必须从最后一个 ')' 之后取字段。
stat_ppid() {
    sed 's/^.*) //' "/proc/$1/stat" 2>/dev/null | awk '{print $2}'
}

# 排除采集器自身及祖先/子进程，避免 pgrep 命中含目标名的 collect.sh 命令行。
filter_self_pids() {
    local candidate cur skip
    while read -r candidate; do
        [[ -z "${candidate}" ]] && continue
        skip=0
        cur=$$
        while [[ -n "${cur}" && "${cur}" != "0" ]]; do
            if [[ "${candidate}" == "${cur}" ]]; then skip=1; break; fi
            cur="$(stat_ppid "${cur}")"
        done
        [[ "${skip}" -eq 1 ]] && continue
        cur="${candidate}"
        while [[ -n "${cur}" && "${cur}" != "0" ]]; do
            if [[ "${cur}" == "$$" ]]; then skip=1; break; fi
            cur="$(stat_ppid "${cur}")"
        done
        [[ "${skip}" -eq 1 ]] && continue
        printf '%s\n' "${candidate}"
    done
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        -p) need_value "$1" "${2:-}"; PID="$2"; shift 2 ;;
        -n) need_value "$1" "${2:-}"; NAME="$2"; shift 2 ;;
        -a) ALL_CPUS=1; shift ;;
        -d) need_value "$1" "${2:-}"; DURATION="$2"; shift 2 ;;
        -f) need_value "$1" "${2:-}"; FREQ="$2"; shift 2 ;;
        -o) need_value "$1" "${2:-}"; OUT="$2"; shift 2 ;;
        --threads) need_value "$1" "${2:-}"; THREADS="$2"; shift 2 ;;
        --threads=*) THREADS="${1#*=}"; shift ;;
        --flamegraph-dir) need_value "$1" "${2:-}"; FLAMEGRAPH_DIR="$2"; shift 2 ;;
        --flamegraph-dir=*) FLAMEGRAPH_DIR="${1#*=}"; shift ;;
        --pgrep-full) PGREP_FULL=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "ERROR: 未知参数: $1" >&2; usage; exit 2 ;;
    esac
done

if ! [[ "${DURATION}" =~ ^[0-9]+$ ]] || [[ "${DURATION}" -eq 0 ]]; then
    echo "ERROR: -d 必须为正整数秒" >&2
    exit 2
fi
if ! [[ "${FREQ}" =~ ^[0-9]+$ ]] || [[ "${FREQ}" -eq 0 ]]; then
    echo "ERROR: -f 必须为正整数 Hz" >&2
    exit 2
fi
if ! command -v perf &>/dev/null; then
    echo "ERROR: perf 未安装" >&2
    exit 2
fi
if ! command -v python3 &>/dev/null; then
    echo "ERROR: python3 未安装" >&2
    exit 2
fi

if [[ -n "${PID}" ]] && ! [[ "${PID}" =~ ^[0-9]+(,[0-9]+)*$ ]]; then
    echo "ERROR: -p 必须是数字 PID（可用逗号分隔）" >&2
    exit 2
fi
selector_count=0
[[ -n "${PID}" ]] && selector_count=$((selector_count + 1))
[[ -n "${NAME}" ]] && selector_count=$((selector_count + 1))
[[ "${ALL_CPUS}" -eq 1 ]] && selector_count=$((selector_count + 1))
if [[ "${selector_count}" -gt 1 ]]; then
    echo "ERROR: -p、-n、-a 只能选择一个" >&2
    exit 2
fi
if [[ -z "${PID}" && -n "${NAME}" ]]; then
    if [[ "${PGREP_FULL}" -eq 1 ]]; then
        PID="$(pgrep -f "${NAME}" 2>/dev/null | filter_self_pids | paste -sd, - || true)"
    else
        PID="$(pgrep -x "${NAME}" 2>/dev/null | filter_self_pids | paste -sd, - || true)"
    fi
    if [[ -z "${PID}" ]]; then
        echo "ERROR: 未找到进程: ${NAME}" >&2
        exit 2
    fi
fi
if [[ -z "${PID}" && "${ALL_CPUS}" -eq 0 ]]; then
    echo "ERROR: 需要 -p <PID>、-n <进程名> 或 -a" >&2
    exit 2
fi

if [[ -z "${OUT}" ]]; then
    OUT="./thread-hotspots-$(date '+%Y%m%d_%H%M%S')"
fi
if [[ -L "${OUT}" ]]; then
    echo "ERROR: 输出目录是符号链接，拒绝写入: ${OUT}" >&2
    exit 2
fi
if [[ -e "${OUT}" && ! -d "${OUT}" ]]; then
    echo "ERROR: 输出路径已存在且不是目录: ${OUT}" >&2
    exit 2
fi
mkdir -p "${OUT}"

RECORD_ARGS=(-g -F "${FREQ}" -o "${OUT}/perf.data")
if [[ "${ALL_CPUS}" -eq 1 ]]; then
    RECORD_ARGS=(-a "${RECORD_ARGS[@]}")
elif [[ -n "${PID}" ]]; then
    RECORD_ARGS=(-p "${PID}" "${RECORD_ARGS[@]}")
fi

echo "[INFO] perf record ${RECORD_ARGS[*]} -- sleep ${DURATION}"
if ! perf record "${RECORD_ARGS[@]}" -- sleep "${DURATION}" > "${OUT}/record.log" 2>&1; then
    echo "ERROR: perf record 失败，见 ${OUT}/record.log" >&2
    exit 1
fi
if [[ ! -s "${OUT}/perf.data" ]]; then
    echo "ERROR: perf.data 未生成或为空" >&2
    exit 1
fi

ANALYZE_ARGS=("${OUT}/perf.data" -o "${OUT}")
[[ -n "${THREADS}" ]] && ANALYZE_ARGS+=(--threads "${THREADS}")
[[ -n "${FLAMEGRAPH_DIR}" ]] && ANALYZE_ARGS+=(--flamegraph-dir "${FLAMEGRAPH_DIR}")

python3 "${SCRIPT_DIR}/thread_hotspots.py" "${ANALYZE_ARGS[@]}"
