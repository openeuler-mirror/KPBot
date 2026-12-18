#!/bin/bash
# ============================================================================
# File:    lib/common.sh
# Desc:    公共工具函数库，供所有模块脚本引用
# ============================================================================

# --- 颜色定义 ---
if [[ -t 1 ]]; then
    COLOR_RED='\033[0;31m'
    COLOR_GREEN='\033[0;32m'
    COLOR_YELLOW='\033[0;33m'
    COLOR_BLUE='\033[0;34m'
    COLOR_CYAN='\033[0;36m'
    COLOR_BOLD='\033[1m'
    COLOR_RESET='\033[0m'
else
    COLOR_RED=''
    COLOR_GREEN=''
    COLOR_YELLOW=''
    COLOR_BLUE=''
    COLOR_CYAN=''
    COLOR_BOLD=''
    COLOR_RESET=''
fi

# --- 全局变量 ---
OUTPUT_DIR="${OUTPUT_DIR:-${PWD}/collect-results}"
RESULT_FILE=""

# --- 日志函数 ---
log_info() {
    echo -e "${COLOR_GREEN}[INFO]${COLOR_RESET} $*"
}

log_warn() {
    echo -e "${COLOR_YELLOW}[WARN]${COLOR_RESET} $*"
}

log_error() {
    echo -e "${COLOR_RED}[ERROR]${COLOR_RESET} $*" >&2
}

log_debug() {
    if [[ "${DEBUG:-0}" == "1" ]]; then
        echo -e "${COLOR_CYAN}[DEBUG]${COLOR_RESET} $*"
    fi
}

# --- 分节标题 ---
section() {
    local title="$1"
    echo ""
    echo -e "${COLOR_BLUE}${COLOR_BOLD}========================================${COLOR_RESET}"
    echo -e "${COLOR_BLUE}${COLOR_BOLD}  ${title}${COLOR_RESET}"
    echo -e "${COLOR_BLUE}${COLOR_BOLD}========================================${COLOR_RESET}"
}

# --- 初始化输出目录 ---
# 用法: init_output_dir
# 在 main.sh 启动时调用一次，创建带时间戳的输出目录
init_output_dir() {
    local timestamp
    timestamp=$(date '+%Y%m%d_%H%M%S')
    OUTPUT_DIR="${OUTPUT_DIR}/${timestamp}"
    mkdir -p "${OUTPUT_DIR}"
    log_info "输出目录: ${OUTPUT_DIR}"
}

# --- 设置模块结果文件 ---
# 用法: init_output <module_name>
# 在每个模块执行前调用，设置该模块的结果文件路径
init_output() {
    local module_name="$1"
    RESULT_FILE="${OUTPUT_DIR}/${module_name}.txt"
    : > "${RESULT_FILE}"
}

# --- 运行命令并记录结果 ---
# 用法: run_cmd "描述" command [args...]
# 只在终端输出进度，命令结果仅写入 RESULT_FILE
run_cmd() {
    local desc="$1"
    shift
    echo -e "${COLOR_CYAN}>> ${desc}${COLOR_RESET}"
    if [[ -n "${RESULT_FILE}" ]]; then
        echo "" >> "${RESULT_FILE}"
        echo ">> ${desc}" >> "${RESULT_FILE}"
        echo "Command: $*" >> "${RESULT_FILE}"
        echo "Timestamp: $(date '+%Y-%m-%d %H:%M:%S')" >> "${RESULT_FILE}"
        echo "---" >> "${RESULT_FILE}"
    fi
    "$@" >> "${RESULT_FILE}" 2>&1 || true
    if [[ -n "${RESULT_FILE}" ]]; then
        echo "---" >> "${RESULT_FILE}"
    fi
}

# --- 运行命令（静默模式，仅写入文件） ---
# 用法: run_cmd_silent "描述" command [args...]
run_cmd_silent() {
    local desc="$1"
    shift
    if [[ -n "${RESULT_FILE}" ]]; then
        echo "" >> "${RESULT_FILE}"
        echo ">> ${desc}" >> "${RESULT_FILE}"
        echo "Command: $*" >> "${RESULT_FILE}"
        echo "---" >> "${RESULT_FILE}"
    fi
    "$@" >> "${RESULT_FILE}" 2>&1 || true
    if [[ -n "${RESULT_FILE}" ]]; then
        echo "---" >> "${RESULT_FILE}"
    fi
    log_debug "已完成: ${desc}"
}

# --- 运行管道/复杂命令并记录结果 ---
# 用法: run_pipe "描述" "command1 | command2"
# 只在终端输出进度，命令结果仅写入 RESULT_FILE
run_pipe() {
    local desc="$1"
    shift
    local cmd_str="$*"
    echo -e "${COLOR_CYAN}>> ${desc}${COLOR_RESET}"
    if [[ -n "${RESULT_FILE}" ]]; then
        echo "" >> "${RESULT_FILE}"
        echo ">> ${desc}" >> "${RESULT_FILE}"
        echo "Command: ${cmd_str}" >> "${RESULT_FILE}"
        echo "Timestamp: $(date '+%Y-%m-%d %H:%M:%S')" >> "${RESULT_FILE}"
        echo "---" >> "${RESULT_FILE}"
    fi
    bash -c "${cmd_str}" >> "${RESULT_FILE}" 2>&1 || true
    if [[ -n "${RESULT_FILE}" ]]; then
        echo "---" >> "${RESULT_FILE}"
    fi
}

# --- 运行管道/复杂命令（静默模式，仅写入文件） ---
# 用法: run_pipe_silent "描述" "command1 | command2"
run_pipe_silent() {
    local desc="$1"
    shift
    local cmd_str="$*"
    if [[ -n "${RESULT_FILE}" ]]; then
        echo "" >> "${RESULT_FILE}"
        echo ">> ${desc}" >> "${RESULT_FILE}"
        echo "Command: ${cmd_str}" >> "${RESULT_FILE}"
        echo "---" >> "${RESULT_FILE}"
    fi
    bash -c "${cmd_str}" >> "${RESULT_FILE}" 2>&1 || true
    if [[ -n "${RESULT_FILE}" ]]; then
        echo "---" >> "${RESULT_FILE}"
    fi
    log_debug "已完成: ${desc}"
}


# --- 过滤采集器自身/祖先/子进程 ---
# pgrep -f 可能命中采集脚本自身的命令行；从 stdin 读取 PID 并剔除自身进程族。
filter_self_pids() {
    local candidate cur skip
    while read -r candidate; do
        [[ -z "${candidate}" ]] && continue
        skip=0
        cur=$$
        while [[ -n "${cur}" && "${cur}" != "0" ]]; do
            if [[ "${candidate}" == "${cur}" ]]; then skip=1; break; fi
            cur="$(sed 's/^.*) //' "/proc/${cur}/stat" 2>/dev/null | awk '{print $2}' || true)"
        done
        [[ "${skip}" -eq 1 ]] && continue
        # candidate 可能是自身派生的子进程（命令替换/后台 subshell），同样剔除。
        cur="${candidate}"
        while [[ -n "${cur}" && "${cur}" != "0" ]]; do
            if [[ "${cur}" == "$$" ]]; then skip=1; break; fi
            cur="$(sed 's/^.*) //' "/proc/${cur}/stat" 2>/dev/null | awk '{print $2}' || true)"
        done
        [[ "${skip}" -eq 1 ]] && continue
        printf '%s\n' "${candidate}"
    done
}

# --- 检查命令是否存在 ---
# 用法: check_cmd <command_name>
# 返回: 0=存在, 1=不存在
check_cmd() {
    command -v "$1" &>/dev/null
}

# --- 检查 root 权限 ---
check_root() {
    if [[ $EUID -ne 0 ]]; then
        return 1
    fi
    return 0
}

# --- 汇总输出 ---
# 用法: summary "模块名"
summary() {
    local module_name="$1"
    echo ""
    echo -e "${COLOR_GREEN}[完成]${COLOR_RESET} ${module_name} 信息采集完成"
    if [[ -n "${RESULT_FILE}" ]]; then
        log_info "结果文件: ${RESULT_FILE}"
    fi
}
