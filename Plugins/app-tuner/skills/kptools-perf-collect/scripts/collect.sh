#!/bin/bash
# ============================================================================
# File:    scripts/collect.sh
# Desc:    Runtime performance-collection workflow entry point.
#          Runs a selected set of profiling collectors into one run directory
#          and writes a manifest describing every item, command, artifact and
#          degradation.  NPU profiling / topdown / CPU utilization are delegated
#          to the sibling KPBot skills when they are installed.
#
# Source:  profiling scripts adapted from env-check-tool
#          (https://gitee.com/cirtus260/env-check-tool), profiling/*.sh.
# ============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROFILING_DIR="${SCRIPT_DIR}/profiling"
SKILLS_ROOT="${PERF_COLLECT_SKILLS_ROOT:-$(cd "${SCRIPT_DIR}/../.." && pwd)}"

OUTPUT_ROOT="${PWD}/perf-collect-results"
RUN_DIR=""
DURATION=30
PID=""
NAME=""
ITEM_INPUT="all"
PHASE="during"
URL=""
PROFILE_DATA_DIR=""
DRY_RUN=0
DEBUG="${DEBUG:-0}"
PERF_BIN="${PERF_BIN:-perf}"
PARANOID_FILE="${PERF_COLLECT_PARANOID_FILE:-/proc/sys/kernel/perf_event_paranoid}"
RUN_STARTED_AT=""
PT_ACTIVE_URL=""
PT_ACTIVE_DIR=""

source "${SCRIPT_DIR}/lib/common.sh"

ITEMS_ALL=(ps_threads thread_affinity perf_hotspot pyspy austin disk_io net_dev
           mem_affinity npu_util ub_bandwidth npu_profiling topdown cpu_util)

usage() {
    cat <<EOF
运行期性能特征采集工作流 (kptools-perf-collect)

用法:
    $(basename "$0") [-p <PID> | -n <进程名>] [选项]

选项:
    -p <PID>          目标进程 PID（运行期 item 需要）
    -n <进程名>       目标进程名（pgrep 解析，可补全 PID / 进程名）
    -d <秒>           采集时长 (默认: 30)
    -o <目录>         输出根目录 (默认: ./perf-collect-results)
    --run-dir <目录>  复用固定运行目录（before/during/compare 三阶段必须用同一个）
    --items <列表>    采集项，逗号分隔或 all (默认: all)
    --phase <阶段>    before | during | compare，作用于 disk_io/net_dev/mem_affinity
                      (默认: during)
    --url <URL>       npu_profiling: 已启用 profiler 的 vLLM 服务地址
    --profile-data-dir <目录>
                      npu_profiling: 停止后离线 analyse 的 ascend_pt 产物目录
    --fake-perf <路径>
                      perf_hotspot 使用的 perf 可执行文件（测试注入 mock，默认 perf）
    --dry-run         只生成计划与 manifest，不执行采集
    --list-items      列出采集项
    --debug           调试模式
    -h, --help        显示帮助

说明:
    每次执行在输出根目录下创建 <YYYYmmdd_HHMMSS>/，每个采集项一个子目录；
    顶层 manifest.json 记录 item 状态、命令、产物文件与降级原因。
EOF
}

list_items() {
    cat <<'EOF'
ps_threads       线程资源快照 (ps -T)
thread_affinity  线程 CPU 亲和性（优先 kptools-thread-affinity-collector，回退 affinity.sh）
perf_hotspot     perf record 热点函数 + 可选火焰图
pyspy            Python 火焰图（优先 kptools-py-spy，回退 pyspy_record.sh）
austin           austin 调用栈采样 + speedscope
disk_io          磁盘吞吐（before/during/compare）
net_dev          网络吞吐（before/during/compare）
mem_affinity     进程 NUMA 内存亲和（before/during/compare）
npu_util         NPU 利用率（npu-smi info watch）
ub_bandwidth     UB 带宽（ubctl）
npu_profiling    NPU profiling 控制（委托 kptools-ascend-profiling，需要 --url）
topdown          CPU topdown（委托 kptools-devkit）
cpu_util         系统 CPU/内存/磁盘/网络趋势（委托 kptools-nmon）
EOF
}

trim() {
    local value="$1"
    value="${value#"${value%%[![:space:]]*}"}"
    value="${value%"${value##*[![:space:]]}"}"
    printf '%s' "${value}"
}

# --- 参数解析 ---
need_value() {
    if [[ -z "${2:-}" ]]; then
        log_error "$1 需要一个参数值"
        usage
        exit 1
    fi
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        -p) need_value "$1" "${2:-}"; PID="$2"; shift 2 ;;
        -n) need_value "$1" "${2:-}"; NAME="$2"; shift 2 ;;
        -d) need_value "$1" "${2:-}"; DURATION="$2"; shift 2 ;;
        -o) need_value "$1" "${2:-}"; OUTPUT_ROOT="$2"; shift 2 ;;
        --run-dir) need_value "$1" "${2:-}"; RUN_DIR="$2"; shift 2 ;;
        --items) need_value "$1" "${2:-}"; ITEM_INPUT="$2"; shift 2 ;;
        --items=*) ITEM_INPUT="${1#*=}"; shift ;;
        --phase) need_value "$1" "${2:-}"; PHASE="$2"; shift 2 ;;
        --phase=*) PHASE="${1#*=}"; shift ;;
        --url) need_value "$1" "${2:-}"; URL="$2"; shift 2 ;;
        --url=*) URL="${1#*=}"; shift ;;
        --profile-data-dir) need_value "$1" "${2:-}"; PROFILE_DATA_DIR="$2"; shift 2 ;;
        --profile-data-dir=*) PROFILE_DATA_DIR="${1#*=}"; shift ;;
        --fake-perf) need_value "$1" "${2:-}"; PERF_BIN="$2"; shift 2 ;;
        --fake-perf=*) PERF_BIN="${1#*=}"; shift ;;
        --dry-run) DRY_RUN=1; shift ;;
        --debug) DEBUG=1; shift ;;
        --list-items) list_items; exit 0 ;;
        -h|--help) usage; exit 0 ;;
        *) log_error "未知参数: $1"; usage; exit 1 ;;
    esac
done

if ! [[ "${DURATION}" =~ ^[0-9]+$ ]] || [[ "${DURATION}" -eq 0 ]]; then
    log_error "-d 必须为正整数秒"
    exit 1
fi
if [[ -n "${PID}" ]] && ! [[ "${PID}" =~ ^[0-9]+$ ]]; then
    log_error "-p 必须为数字 PID"
    exit 1
fi
case "${PHASE}" in
    before|during|compare) ;;
    *) log_error "--phase 仅支持 before|during|compare"; exit 1 ;;
esac

export PERF_BIN
RUN_STARTED_AT="$(date '+%Y-%m-%dT%H:%M:%S%z')"

perf_available() {
    if [[ "${PERF_BIN}" == */* ]]; then
        [[ -x "${PERF_BIN}" ]]
    else
        command -v "${PERF_BIN}" >/dev/null 2>&1
    fi
}

# /proc/<pid>/stat 的 comm 在括号内且可含空格，先剥掉到最后一个 ')' 再取列。
stat_field() {
    local pid="$1" idx="$2"
    sed 's/^.*) //' "/proc/${pid}/stat" 2>/dev/null | awk -v i="${idx}" '{print $i}'
}

# --- 目标解析 ---
# -n 用 pgrep 解析时，采集器自身及其父/子 shell 的命令行也可能包含该名称；
# 必须排除与当前采集进程同族的 PID，否则会把 PID 解析成 collect.sh 本身。
is_self_related() {
    # 复用 lib/common.sh 的 filter_self_pids，避免两套 /proc PPID 链实现漂移。
    local candidate="$1" kept
    kept="$(printf '%s\n' "${candidate}" | filter_self_pids)"
    [[ -z "${kept}" ]]
}

resolve_pid_by_name() {
    local name="$1" candidate
    local candidates
    candidates="$(pgrep -x "${name}" 2>/dev/null || true)"
    if [[ -z "${candidates}" ]]; then
        candidates="$(pgrep -f -- "${name}" 2>/dev/null || true)"
    fi
    for candidate in ${candidates}; do
        [[ -r "/proc/${candidate}/stat" ]] || continue
        # 跳过已退出/僵尸进程（命令替换或后台 subshell 可能留下同名命令行）
        [[ "$(stat_field "${candidate}" 1)" == "Z" ]] && continue
        is_self_related "${candidate}" && continue
        printf '%s\n' "${candidate}"
        return 0
    done
    return 1
}

if [[ -z "${PID}" && -n "${NAME}" ]]; then
    PID="$(resolve_pid_by_name "${NAME}" || true)"
    if [[ -z "${PID}" ]]; then
        log_warn "未找到进程: ${NAME}（依赖目标的采集项将跳过）"
    fi
fi
if [[ -z "${NAME}" && -n "${PID}" ]]; then
    NAME="$(cat "/proc/${PID}/comm" 2>/dev/null || true)"
fi

# --- 运行目录 ---
if [[ -z "${RUN_DIR}" ]]; then
    RUN_DIR="${OUTPUT_ROOT}/$(date '+%Y%m%d_%H%M%S')"
fi
mkdir -p "${RUN_DIR}"
RUN_DIR="$(cd "${RUN_DIR}" && pwd)"

# --- 采集项选择 ---
# compare 只读取 before/during 快照，默认只跑三项对比逻辑，不重新采样。
COMPARE_ITEMS=(disk_io net_dev mem_affinity)
if [[ "${PHASE}" == "compare" && "${ITEM_INPUT}" == "all" ]]; then
    ITEM_INPUT="$(IFS=,; echo "${COMPARE_ITEMS[*]}")"
fi
SELECTED=()
if [[ "${ITEM_INPUT}" == "all" ]]; then
    SELECTED=("${ITEMS_ALL[@]}")
else
    IFS=',' read -ra RAW_ITEMS <<< "${ITEM_INPUT}"
    for item in "${RAW_ITEMS[@]}"; do
        item="$(trim "${item}")"
        [[ -z "${item}" ]] && continue
        SELECTED+=("${item}")
    done
fi

if [[ ${#SELECTED[@]} -eq 0 ]]; then
    log_error "未选择任何采集项（可用 --list-items 查看）"
    exit 1
fi

if [[ "${PHASE}" == "compare" ]]; then
    local_bad=()
    for item in "${SELECTED[@]}"; do
        case "${item}" in
            disk_io|net_dev|mem_affinity) ;;
            *) local_bad+=("${item}") ;;
        esac
    done
    if [[ ${#local_bad[@]} -gt 0 ]]; then
        log_error "compare 阶段不支持这些采集项: ${local_bad[*]}（仅支持 ${COMPARE_ITEMS[*]}）"
        exit 1
    fi
fi

declare -A ITEM_STATUS=()
declare -A ITEM_NOTE=()
declare -A ITEM_CMD=()
declare -A ITEM_FILES=()

is_valid_item() {
    local candidate="$1" known
    for known in "${ITEMS_ALL[@]}"; do
        [[ "${candidate}" == "${known}" ]] && return 0
    done
    return 1
}

# 先把所有选中项标为未执行：中断时 manifest 仍能给出与事实一致的状态。
for item in "${SELECTED[@]}"; do
    ITEM_STATUS["${item}"]="skipped"
    ITEM_NOTE["${item}"]="未执行（运行中断或提前退出）"
    ITEM_CMD["${item}"]=""
    ITEM_FILES["${item}"]=""
done

json_escape() {
    local value="$1"
    value="${value//\\/\\\\}"
    value="${value//\"/\\\"}"
    value="${value//$'\n'/\\n}"
    value="${value//$'\r'/\\r}"
    value="${value//$'\t'/\\t}"
    printf '%s' "${value}" | tr -d '\000-\010\013\014\016-\037'
}

set_item() {
    local item="$1" status="$2" note="${3:-}"
    ITEM_STATUS["${item}"]="${status}"
    ITEM_NOTE["${item}"]="${note}"
    if [[ $# -ge 4 ]]; then
        ITEM_CMD["${item}"]="$4"
    elif [[ -z "${ITEM_CMD["${item}"]:-}" ]]; then
        ITEM_CMD["${item}"]=""
    fi
}

skip_item() {
    local item="$1" reason="$2" cmd="${3:-}"
    set_item "${item}" "skipped" "${reason}" "${cmd}"
    ITEM_FILES["${item}"]=""
    log_warn "[${item}] skipped: ${reason}"
}

collect_files() {
    local dir="$1" path
    while IFS= read -r path; do
        printf '%s\n' "${path#"${RUN_DIR}/"}"
    done < <(find "${dir}" -type f 2>/dev/null | sort)
}

finish_item() {
    local item="$1" dir="$2"
    ITEM_FILES["${item}"]="$(collect_files "${dir}")"
    case "${ITEM_STATUS["${item}"]}" in
        ok) log_info "[${item}] ok" ;;
        failed) log_error "[${item}] failed: ${ITEM_NOTE["${item}"]}" ;;
    esac
}

execute_item() {
    local item="$1" dir="$2"
    shift 2
    ITEM_CMD["${item}"]="$*"
    if [[ "${DRY_RUN}" == "1" ]]; then
        set_item "${item}" "skipped" "dry-run（未执行）" "${ITEM_CMD["${item}"]}"
        ITEM_FILES["${item}"]=""
        return 0
    fi
    local rc=0
    "$@" > "${dir}/collect.log" 2>&1 || rc=$?
    if [[ ${rc} -eq 0 ]]; then
        set_item "${item}" "ok"
    else
        set_item "${item}" "failed" "exit=${rc}（见 collect.log）"
    fi
    finish_item "${item}" "${dir}"
}

execute_in_dir() {
    local item="$1" dir="$2"
    shift 2
    ITEM_CMD["${item}"]="(cd ${dir} && $*)"
    if [[ "${DRY_RUN}" == "1" ]]; then
        set_item "${item}" "skipped" "dry-run（未执行）" "${ITEM_CMD["${item}"]}"
        ITEM_FILES["${item}"]=""
        return 0
    fi
    local rc=0
    ( cd "${dir}" && "$@" ) > "${dir}/collect.log" 2>&1 || rc=$?
    if [[ ${rc} -eq 0 ]]; then
        set_item "${item}" "ok"
    else
        set_item "${item}" "failed" "exit=${rc}（见 collect.log）"
    fi
    finish_item "${item}" "${dir}"
}

execute_to_file() {
    local item="$1" dir="$2" outfile="$3"
    shift 3
    ITEM_CMD["${item}"]="$* > ${outfile}"
    if [[ "${DRY_RUN}" == "1" ]]; then
        set_item "${item}" "skipped" "dry-run（未执行）" "${ITEM_CMD["${item}"]}"
        ITEM_FILES["${item}"]=""
        return 0
    fi
    local rc=0
    "$@" > "${outfile}" 2> "${dir}/collect.log" || rc=$?
    if [[ ${rc} -eq 0 ]]; then
        set_item "${item}" "ok"
    else
        set_item "${item}" "failed" "exit=${rc}（见 collect.log）"
    fi
    finish_item "${item}" "${dir}"
}

require_pid() {
    local item="$1" dir="$2"
    local script="$3"
    if [[ -z "${PID}" ]]; then
        skip_item "${item}" "需要 -p <PID> 或可解析的 -n <进程名>" "bash ${script} ..."
        return 1
    fi
    if [[ ! -d "/proc/${PID}" ]]; then
        skip_item "${item}" "目标进程 ${PID} 不存在"
        return 1
    fi
    return 0
}

run_ps_threads() {
    local item="ps_threads" dir="$RUN_DIR/ps_threads"
    local script="${PROFILING_DIR}/ps_threads.sh"
    require_pid "${item}" "${dir}" "${script}" || return 0
    execute_item "${item}" "${dir}" bash "${script}" -p "${PID}" -o "${dir}"
}

run_thread_affinity() {
    local item="thread_affinity" dir="$RUN_DIR/thread_affinity"
    local existing="${SKILLS_ROOT}/kptools-thread-affinity-collector/scripts/collect.sh"
    local fallback="${PROFILING_DIR}/affinity.sh"
    if [[ -n "${PID}" && -f "${existing}" ]]; then
        local out="${dir}/trace" tmp="${dir}/.trace.tmp.$$"
        rm -rf "${tmp}"
        execute_item "${item}" "${dir}" bash "${existing}" -p "${PID}" -T "${DURATION}" --out "${tmp}" --quiet
        if [[ "${DRY_RUN}" != "1" && -d "${tmp}" ]]; then
            if [[ "${ITEM_STATUS["${item}"]}" == "ok" ]]; then
                if [[ -L "${out}" ]]; then
                    set_item "${item}" "failed" "trace 目录是符号链接，拒绝覆盖"
                else
                    rm -rf "${out}"
                    mv "${tmp}" "${out}"
                fi
            else
                mv "${tmp}" "${dir}/trace.failed.$(date +%s)"
            fi
            finish_item "${item}" "${dir}"
        fi
        return 0
    fi
    if [[ -z "${NAME}" ]]; then
        skip_item "${item}" "需要 -n <进程名>（或 -p 且可读取 /proc/PID/comm）"
        return 0
    fi
    local target_args=()
    if [[ -n "${PID}" ]]; then
        target_args=(-p "${PID}")
    else
        target_args=(-n "${NAME}")
    fi
    execute_item "${item}" "${dir}" bash "${fallback}" "${target_args[@]}" -o "${dir}" -d "${DURATION}" -i 1
}

run_perf_hotspot() {
    local item="perf_hotspot" dir="$RUN_DIR/perf_hotspot"
    local script="${PROFILING_DIR}/perf_hotspot.sh"
    if ! perf_available; then
        skip_item "${item}" "perf 未安装"
        return 0
    fi
    if [[ "$(id -u)" != "0" ]]; then
        local paranoid
        paranoid="$(cat "${PARANOID_FILE}" 2>/dev/null || echo 2)"
        if [[ "${paranoid}" -gt 1 ]]; then
            skip_item "${item}" "perf_event_paranoid=${paranoid} 且非 root，无法 perf record"
            return 0
        fi
    fi
    require_pid "${item}" "${dir}" "${script}" || return 0
    local args=(-p "${PID}" -d "${DURATION}" -o "${dir}")
    if [[ -n "${FLAMEGRAPH_DIR:-}" && -f "${FLAMEGRAPH_DIR}/flamegraph.pl" ]]; then
        args+=(-F "${FLAMEGRAPH_DIR}")
    fi
    execute_item "${item}" "${dir}" bash "${script}" "${args[@]}"
}

run_pyspy() {
    local item="pyspy" dir="$RUN_DIR/pyspy"
    if ! command -v py-spy &>/dev/null; then
        skip_item "${item}" "py-spy 未安装（pip install py-spy）"
        return 0
    fi
    require_pid "${item}" "${dir}" "pyspy_record.sh" || return 0
    local existing="${SKILLS_ROOT}/kptools-py-spy/scripts/collect.sh"
    if [[ -f "${existing}" ]]; then
        execute_item "${item}" "${dir}" bash "${existing}" -p "${PID}" -d "${DURATION}" --format flamegraph -o "${dir}/pyspy.svg"
    else
        execute_item "${item}" "${dir}" bash "${PROFILING_DIR}/pyspy_record.sh" -p "${PID}" -d "${DURATION}" -o "${dir}/pyspy.svg"
    fi
}

run_austin() {
    local item="austin" dir="$RUN_DIR/austin"
    if ! command -v austin &>/dev/null; then
        skip_item "${item}" "austin 未安装"
        return 0
    fi
    require_pid "${item}" "${dir}" "austin_prof.sh" || return 0
    execute_item "${item}" "${dir}" bash "${PROFILING_DIR}/austin_prof.sh" -p "${PID}" -t "${DURATION}" -o "${dir}"
}

run_disk_io() {
    local item="disk_io" dir="$RUN_DIR/disk_io"
    if [[ "${PHASE}" != "compare" ]] && ! command -v iostat &>/dev/null; then
        skip_item "${item}" "iostat 未安装（sysstat）"
        return 0
    fi
    execute_item "${item}" "${dir}" bash "${PROFILING_DIR}/disk_io.sh" -o "${dir}" --phase "${PHASE}" -d "${DURATION}" -i 1
}

run_net_dev() {
    local item="net_dev" dir="$RUN_DIR/net_dev"
    if [[ "${PHASE}" != "compare" ]] && ! command -v sar &>/dev/null; then
        skip_item "${item}" "sar 未安装（sysstat）"
        return 0
    fi
    execute_item "${item}" "${dir}" bash "${PROFILING_DIR}/net_dev.sh" -o "${dir}" --phase "${PHASE}" -d "${DURATION}" -i 1
}

run_mem_affinity() {
    local item="mem_affinity" dir="$RUN_DIR/mem_affinity"
    if [[ "${PHASE}" != "compare" ]] && ! command -v numastat &>/dev/null; then
        skip_item "${item}" "numastat 未安装（numactl）"
        return 0
    fi
    if [[ "${PHASE}" != "compare" && -z "${PID}" ]]; then
        skip_item "${item}" "需要 -p <PID> 或可解析到唯一进程的 -n <进程名>"
        return 0
    fi
    local target_args=()
    if [[ -n "${PID}" ]]; then
        target_args=(-p "${PID}")
    else
        target_args=(-n "${NAME}")
    fi
    execute_item "${item}" "${dir}" bash "${PROFILING_DIR}/mem_affinity.sh" "${target_args[@]}" -o "${dir}" --phase "${PHASE}"
}

run_npu_util() {
    local item="npu_util" dir="$RUN_DIR/npu_util"
    if ! command -v npu-smi &>/dev/null; then
        skip_item "${item}" "npu-smi 未安装"
        return 0
    fi
    execute_item "${item}" "${dir}" bash "${PROFILING_DIR}/npu_util.sh" -t "${DURATION}" -o "${dir}"
}

run_ub_bandwidth() {
    local item="ub_bandwidth" dir="$RUN_DIR/ub_bandwidth"
    if ! command -v ubctl &>/dev/null; then
        skip_item "${item}" "ubctl 未安装"
        return 0
    fi
    execute_item "${item}" "${dir}" bash "${PROFILING_DIR}/ub_bandwidth_monitor.sh" -t "${DURATION}" -o "${dir}"
}

run_npu_profiling() {
    local item="npu_profiling" dir="$RUN_DIR/npu_profiling"
    local script="${SKILLS_ROOT}/kptools-ascend-profiling/scripts/collect.sh"
    if [[ -z "${URL}" ]]; then
        skip_item "${item}" "需要 --url <已启用 profiler 的 vLLM 服务地址>"
        return 0
    fi
    if [[ ! -f "${script}" ]]; then
        skip_item "${item}" "kptools-ascend-profiling 未安装（缺少 ${script}）"
        return 0
    fi
    ITEM_CMD["${item}"]="pt-start -u ${URL}; sleep ${DURATION}; pt-stop; [pt-analyse -d ${PROFILE_DATA_DIR}]"
    if [[ "${DRY_RUN}" == "1" ]]; then
        set_item "${item}" "skipped" "dry-run（未执行）"
        return 0
    fi
    mkdir -p "${dir}"
    local rc=0
    bash "${script}" pt-start -u "${URL}" -o "${dir}/control" > "${dir}/start.log" 2>&1 || rc=$?
    if [[ ${rc} -ne 0 ]]; then
        set_item "${item}" "failed" "pt-start exit=${rc}（见 start.log）"
        finish_item "${item}" "${dir}"
        return 0
    fi
    PT_ACTIVE_URL="${URL}"
    PT_ACTIVE_DIR="${dir}"
    sleep "${DURATION}"
    bash "${script}" pt-stop -u "${URL}" > "${dir}/stop.log" 2>&1 || rc=$?
    PT_ACTIVE_URL=""
    PT_ACTIVE_DIR=""
    if [[ ${rc} -ne 0 ]]; then
        set_item "${item}" "failed" "pt-stop exit=${rc}（见 stop.log）"
        finish_item "${item}" "${dir}"
        return 0
    fi
    if [[ -n "${PROFILE_DATA_DIR}" ]]; then
        local analyse_dir="${PROFILE_DATA_DIR}"
        case "$(cd "$(dirname "${PROFILE_DATA_DIR}")" 2>/dev/null && pwd)/$(basename "${PROFILE_DATA_DIR}")" in
            "${RUN_DIR}"/*) ;;
            *)
                rm -rf "${dir}/profile_data"
                if cp -a "${PROFILE_DATA_DIR}" "${dir}/profile_data" 2>/dev/null; then
                    analyse_dir="${dir}/profile_data"
                else
                    rc=1
                fi
                ;;
        esac
        if [[ ${rc} -eq 0 ]]; then
            bash "${script}" pt-analyse -d "${analyse_dir}" -o "${dir}/analysis" > "${dir}/analyse.log" 2>&1 || rc=$?
        fi
    fi
    if [[ ${rc} -eq 0 ]]; then
        set_item "${item}" "ok" "产物目录以服务端 torch_profiler_dir 为准"
    else
        set_item "${item}" "failed" "pt-analyse exit=${rc}（见 analyse.log）"
    fi
    finish_item "${item}" "${dir}"
}

run_topdown() {
    local item="topdown" dir="$RUN_DIR/topdown"
    local runner="${SKILLS_ROOT}/kptools-devkit/scripts/run_devkit.sh"
    local discover="${SKILLS_ROOT}/kptools-devkit/scripts/discover_devkit.sh"
    if [[ ! -f "${runner}" ]]; then
        skip_item "${item}" "kptools-devkit 未安装"
        return 0
    fi
    if [[ -f "${discover}" ]] && ! bash "${discover}" --path >/dev/null 2>&1; then
        skip_item "${item}" "devkit 不可用（先运行 kptools-devkit 的 deploy_devkit.sh）"
        return 0
    fi
    execute_in_dir "${item}" "${dir}" bash "${runner}" tuner top-down -d "${DURATION}"
}

run_cpu_util() {
    local item="cpu_util" dir="$RUN_DIR/cpu_util"
    local script="${SKILLS_ROOT}/kptools-nmon/scripts/collect.sh"
    if ! command -v nmon &>/dev/null; then
        skip_item "${item}" "nmon 未安装"
        return 0
    fi
    if [[ ! -f "${script}" ]]; then
        skip_item "${item}" "kptools-nmon 未安装（缺少 ${script}）"
        return 0
    fi
    execute_to_file "${item}" "${dir}" "${dir}/nmon.json" bash "${script}" -d "${DURATION}" -i 1 --json -m "${dir}"
}

run_item() {
    local item="$1"
    if ! is_valid_item "${item}"; then
        set_item "${item}" "failed" "未知采集项"
        ITEM_FILES["${item}"]=""
        return 0
    fi
    local dir="$RUN_DIR/${item}"
    if [[ -L "${dir}" ]] || { [[ -e "${dir}" ]] && [[ ! -d "${dir}" ]]; }; then
        set_item "${item}" "failed" "采集项目录是符号链接或非目录，拒绝写入"
        ITEM_FILES["${item}"]=""
        return 0
    fi
    mkdir -p "${dir}"
    if find "${dir}" -maxdepth 1 -type l -print -quit 2>/dev/null | grep -q .; then
        set_item "${item}" "failed" "采集项目录内存在符号链接，拒绝复用"
        ITEM_FILES["${item}"]=""
        return 0
    fi
    case "${item}" in
        ps_threads)       run_ps_threads ;;
        thread_affinity)  run_thread_affinity ;;
        perf_hotspot)     run_perf_hotspot ;;
        pyspy)            run_pyspy ;;
        austin)           run_austin ;;
        disk_io)          run_disk_io ;;
        net_dev)          run_net_dev ;;
        mem_affinity)     run_mem_affinity ;;
        npu_util)         run_npu_util ;;
        ub_bandwidth)     run_ub_bandwidth ;;
        npu_profiling)    run_npu_profiling ;;
        topdown)          run_topdown ;;
        cpu_util)         run_cpu_util ;;
        *)                set_item "${item}" "failed" "未知采集项"; ITEM_FILES["${item}"]="" ;;
    esac
}

env_bool() {
    if command -v "$1" >/dev/null 2>&1; then echo true; else echo false; fi
}

env_bool_perf() {
    if perf_available; then echo true; else echo false; fi
}

env_bool_devkit() {
    local discover="${SKILLS_ROOT}/kptools-devkit/scripts/discover_devkit.sh"
    if [[ -f "${discover}" ]] && bash "${discover}" --path >/dev/null 2>&1; then
        echo true
    elif command -v devkit >/dev/null 2>&1; then
        echo true
    else
        echo false
    fi
}

manifest_item_name() {
    case "$1" in
        perf_hotspot) echo "hotspot" ;;
        ps_threads)   echo "threads" ;;
        npu_util)     echo "npu_smi" ;;
        cpu_util)     echo "nmon" ;;
        *)            echo "$1" ;;
    esac
}

target_start_time() {
    if [[ -n "${PID}" && -r "/proc/${PID}/stat" ]]; then
        local ticks btime hz epoch
        ticks="$(stat_field "${PID}" 20)"
        btime="$(awk '/^btime/{print $2}' /proc/stat 2>/dev/null || true)"
        hz="$(getconf CLK_TCK 2>/dev/null || echo 100)"
        if [[ "${ticks}" =~ ^[0-9]+$ && "${btime}" =~ ^[0-9]+$ && "${hz}" =~ ^[0-9]+$ ]]; then
            epoch=$(( btime + ticks / hz ))
            date -d "@${epoch}" '+%Y-%m-%dT%H:%M:%S%z' 2>/dev/null && return 0
        fi
    fi
    printf '%s' "${RUN_STARTED_AT}"
}

target_cmdline() {
    if [[ -n "${PID}" && -r "/proc/${PID}/cmdline" ]]; then
        tr '\0' ' ' < "/proc/${PID}/cmdline" 2>/dev/null | sed 's/[[:space:]]*$//'
    elif [[ -n "${NAME}" ]]; then
        printf '%s' "${NAME}"
    fi
}

write_manifest() {
    local manifest="${RUN_DIR}/manifest.json"
    local collected_at hostname kernel arch paranoid
    collected_at="$(date '+%Y-%m-%dT%H:%M:%S%z')"
    hostname="$(cat /proc/sys/kernel/hostname 2>/dev/null || echo unknown)"
    kernel="$(uname -r 2>/dev/null || echo unknown)"
    arch="$(uname -m 2>/dev/null || echo unknown)"
    paranoid="$(cat "${PARANOID_FILE}" 2>/dev/null || true)"

    {
        printf '{\n'
        printf '  "schema_version": 1,\n'
        printf '  "tool": "kptools-perf-collect",\n'
        printf '  "collected_at": "%s",\n' "$(json_escape "${collected_at}")"
        printf '  "hostname": "%s",\n' "$(json_escape "${hostname}")"
        printf '  "run_dir": "%s",\n' "$(json_escape "${RUN_DIR}")"
        printf '  "dry_run": %s,\n' "$([[ "${DRY_RUN}" == "1" ]] && echo true || echo false)"
        printf '  "phase": "%s",\n' "${PHASE}"
        printf '  "target": {'
        if [[ -n "${PID}" ]]; then
            printf '"pid": %s, ' "${PID}"
        else
            printf '"pid": null, '
        fi
        if [[ -n "${NAME}" ]]; then
            printf '"name": "%s", ' "$(json_escape "${NAME}")"
        else
            printf '"name": null, '
        fi
        printf '"cmdline": "%s", ' "$(json_escape "$(target_cmdline)")"
        printf '"start_time": "%s", ' "$(json_escape "$(target_start_time)")"
        printf '"duration_s": %s' "${DURATION}"
        printf '},\n'
        printf '  "environment": {\n'
        printf '    "kernel": "%s",\n' "$(json_escape "${kernel}")"
        printf '    "arch": "%s",\n' "$(json_escape "${arch}")"
        if [[ "${paranoid}" =~ ^-?[0-9]+$ ]]; then
            printf '    "perf_event_paranoid": %s,\n' "${paranoid}"
        else
            printf '    "perf_event_paranoid": null,\n'
        fi
        printf '    "devkit": %s,\n' "$(env_bool_devkit)"
        printf '    "perf": %s,\n' "$(env_bool_perf)"
        printf '    "pyspy": %s,\n' "$(env_bool py-spy)"
        printf '    "npu_smi": %s,\n' "$(env_bool npu-smi)"
        printf '    "ubctl": %s,\n' "$(env_bool ubctl)"
        printf '    "austin": %s,\n' "$(env_bool austin)"
        printf '    "iostat": %s,\n' "$(env_bool iostat)"
        printf '    "sar": %s,\n' "$(env_bool sar)"
        printf '    "numastat": %s,\n' "$(env_bool numastat)"
        printf '    "nmon": %s\n' "$(env_bool nmon)"
        printf '  },\n'
        printf '  "requested_items": ['
        local i
        for i in "${!SELECTED[@]}"; do
            [[ ${i} -gt 0 ]] && printf ', '
            printf '"%s"' "$(json_escape "${SELECTED[$i]}")"
        done
        printf '],\n'
        printf '  "items": {\n'
        local first_item=1
        for i in "${!SELECTED[@]}"; do
            local item="${SELECTED[$i]}"
            local mname
            mname="$(manifest_item_name "${item}")"
            local status="${ITEM_STATUS["${item}"]:-failed}"
            local note="${ITEM_NOTE["${item}"]:-}"
            local cmd="${ITEM_CMD["${item}"]:-}"
            local files="${ITEM_FILES["${item}"]:-}"
            [[ ${first_item} -eq 0 ]] && printf ',\n'
            first_item=0
            printf '    "%s": {"status": "%s", "cmd": "%s", "files": [' \
                "$(json_escape "${mname}")" "${status}" "$(json_escape "${cmd}")"
            local first=1 f
            while IFS= read -r f; do
                [[ -z "${f}" ]] && continue
                [[ ${first} -eq 0 ]] && printf ', '
                first=0
                printf '"%s"' "$(json_escape "${f}")"
            done <<< "${files}"
            printf '], "note": "%s"}' "$(json_escape "${note}")"
        done
        printf '\n  },\n'
        printf '  "degradations": ['
        local first_deg=1 item
        for item in "${SELECTED[@]}"; do
            if [[ "${ITEM_STATUS["${item}"]}" == "skipped" ]]; then
                [[ ${first_deg} -eq 0 ]] && printf ', '
                first_deg=0
                printf '"%s: %s"' "$(json_escape "$(manifest_item_name "${item}")")" "$(json_escape "${ITEM_NOTE["${item}"]}")"
            fi
        done
        printf ']\n'
        printf '}\n'
    } > "${manifest}.tmp.$$"
    if [[ -L "${manifest}" ]]; then
        log_error "manifest.json 是符号链接，拒绝写入"
        rm -f "${manifest}.tmp.$$"
        return 1
    fi
    if [[ -f "${manifest}" ]]; then
        if command -v python3 >/dev/null 2>&1; then
            if python3 "${SCRIPT_DIR}/lib/merge_manifest.py" "${manifest}" "${manifest}.tmp.$$" "${PHASE}"; then
                mv -f "${manifest}.tmp.$$" "${manifest}"
            else
                # 合并失败时保留旧 manifest 不动，当前阶段另存，避免历史被静默覆盖。
                cp -f "${manifest}.tmp.$$" "${RUN_DIR}/manifest.${PHASE}.json"
                rm -f "${manifest}.tmp.$$"
                log_warn "manifest 合并失败，保留旧 manifest；本阶段清单见 manifest.${PHASE}.json"
            fi
        else
            cp -f "${manifest}.tmp.$$" "${RUN_DIR}/manifest.${PHASE}.json"
            rm -f "${manifest}.tmp.$$"
            log_warn "python3 不可用，未合并历史 manifest；本阶段清单见 manifest.${PHASE}.json"
        fi
    else
        mv -f "${manifest}.tmp.$$" "${manifest}"
    fi

    log_info "manifest: ${manifest}"
}

# --- 执行 ---
log_info "运行目录: ${RUN_DIR}"
log_info "目标: PID=${PID:-N/A} NAME=${NAME:-N/A} 时长=${DURATION}s 阶段=${PHASE}"

CURRENT_ITEM=""
on_signal() {
    log_warn "收到中断信号，写入部分 manifest"
    if [[ -n "${PT_ACTIVE_URL}" ]]; then
        local stop_log="${PT_ACTIVE_DIR:-${RUN_DIR}}/stop.interrupt.log"
        local stop_rc=0
        bash "${SKILLS_ROOT}/kptools-ascend-profiling/scripts/collect.sh" pt-stop -u "${PT_ACTIVE_URL}" \
            > "${stop_log}" 2>&1 || stop_rc=$?
        if [[ -n "${CURRENT_ITEM}" ]]; then
            set_item "${CURRENT_ITEM}" "failed" "interrupted; pt-stop exit=${stop_rc}（见 $(basename "${stop_log}")）"
        fi
        PT_ACTIVE_URL=""
    elif [[ -n "${CURRENT_ITEM}" ]]; then
        set_item "${CURRENT_ITEM}" "failed" "interrupted"
    fi
    write_manifest || true
    exit 130
}
trap on_signal INT TERM

FAILURES=0
for item in "${SELECTED[@]}"; do
    section "采集项: ${item}"
    CURRENT_ITEM="${item}"
    run_item "${item}"
    CURRENT_ITEM=""
    if [[ "${ITEM_STATUS["${item}"]}" == "failed" ]]; then
        FAILURES=$((FAILURES + 1))
    fi
done
trap - INT TERM

write_manifest

echo ""
log_info "采集结束: ${RUN_DIR}"
if [[ ${FAILURES} -gt 0 ]]; then
    log_error "${FAILURES} 个采集项失败，详见 manifest.json"
    exit 1
fi
exit 0
