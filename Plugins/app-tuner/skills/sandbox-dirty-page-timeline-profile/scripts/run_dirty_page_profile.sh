#!/usr/bin/env bash
# run_dirty_page_profile.sh - 脏页快照时序图采集：日志偏移切割 + host 采样 + bpftrace + 触发脏页扫描基准
#
# 与 sandbox-timeline-profile / sandbox-rollback-timeline-profile 的采集机制一致，
# 仅基准换成 bench_snapshot_dirty.py（逐档位逐轮：建沙箱 → guest 写 /dev/shm 脏页 →
# 打快照 → 暖机+计时恢复），且额外切割 CubeVmm/vmm.log 增量（软脏页证据源）。
#
# host 采样 / bpftrace / 进程快照的生命周期跟随 runner：基准触发后启动，runner
# 退出后经停止标记结束，保证各档位采集全程都有资源证据。
#
# 用法: bash run_dirty_page_profile.sh
# 必填环境变量: BASE_DIR TEMPLATE_ID API_KEY
# 可选: OUT_DIR CASE_NAME LOG_DIR METRICS_URL BENCH_SCRIPT RUNNER PYTHON_BIN
#       SHIM_PATTERN VMM_PATTERN CASE_MATRIX

set -euo pipefail

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
base_dir=${BASE_DIR:?set BASE_DIR to the CubeSandbox examples directory}
tools_dir=${TOOLS_DIR:-$script_dir/tools}
out_dir=${OUT_DIR:-$base_dir/dirty-page-profile-results}
runner=${RUNNER:-$tools_dir/run_dirty_page_perf.sh}
case_name=${CASE_NAME:-profile-dp-d10-n3}
template_id=${TEMPLATE_ID:?set TEMPLATE_ID to the sandbox template ID}
: "${API_KEY:?set API_KEY to the CubeSandbox API key}"
export API_KEY
export BENCH_SCRIPT=${BENCH_SCRIPT:-$base_dir/snapshot-rollback-clone/bench_snapshot_dirty.py}
export PYTHON_BIN=${PYTHON_BIN:-python3}
log_dir=${LOG_DIR:-/data/log}
metrics_url=${METRICS_URL:-http://127.0.0.1:9998/v1/metrics}
api_log=${API_LOG:-$(find "$log_dir/CubeAPI" -maxdepth 1 -type f -name 'cube-api-*.log' -printf '%T@ %p\n' | sort -nr | head -1 | cut -d' ' -f2-)}
case_matrix=${CASE_MATRIX:-$case_name 10 3}

if [[ -z "$api_log" ]]; then
  printf 'no CubeAPI log found under %s/CubeAPI\n' "$log_dir" >&2
  exit 1
fi

mkdir -p "$out_dir/evidence"
rm -f "$out_dir/run.log"

for entry in \
  cubelet_req:"$log_dir/Cubelet/Cubelet-req.log" \
  cubelet_stat:"$log_dir/Cubelet/Cubelet-stat.log" \
  shim_req:"$log_dir/CubeShim/cube-shim-req.log" \
  shim_stat:"$log_dir/CubeShim/cube-shim-stat.log" \
  vmm:"$log_dir/CubeVmm/vmm.log" \
  master:"$log_dir/CubeMaster/cubemaster-req.log" \
  api:"$api_log"; do
  name=${entry%%:*}
  path=${entry#*:}
  stat -c "$name %n %s %i" "$path"
done >"$out_dir/evidence/log-offsets-before.txt"

curl -fsS "$metrics_url" >"$out_dir/evidence/metrics-before.prom" || true

# 触发检测匹配 CASE_MATRIX 中任意 case 名（与 CASE_NAME 解耦）：
# 只要矩阵中任一 case 开始，即视为基准已触发
mapfile -t trigger_names < <(printf '%s\n' "$case_matrix" | awk 'NF {print $1}')
if (( ${#trigger_names[@]} == 0 )); then
  trigger_names=("$case_name")
fi

stop_flag="$out_dir/.sampling-stop"
rm -f "$stop_flag"

# ── 采样进程管理 ─────────────────────────────────────────
# sampler/bpftrace 由主 shell 直接启动并持有 pid；watcher 子 shell 只负责
# 触发检测与进程快照。注册 EXIT/INT/TERM trap：主脚本在任意退出路径
# （包括基准期间收到 TERM/INT）都会写停止标记并回收 watcher/sampler/tracer，
# 避免后台采样泄漏（tracer 继续采样、进程快照继续写文件）。
sampler_pid=""
tracer_pid=""
watcher_pid=""
runner_pid=""
watcher_rc_save=0

sampling_stopped=0
stop_sampling() {
  (( sampling_stopped )) && return 0
  sampling_stopped=1
  : >"$stop_flag" 2>/dev/null || true
  if [[ -n "$watcher_pid" ]]; then
    # watcher 退出条件由停止标记驱动，最多等 10s，超时强杀兜底
    local _i
    for _i in $(seq 1 100); do
      kill -0 "$watcher_pid" 2>/dev/null || break
      sleep 0.1
    done
    kill "$watcher_pid" 2>/dev/null || true
    watcher_rc_save=0
    wait "$watcher_pid" 2>/dev/null || watcher_rc_save=$?
  fi
  if [[ -n "$sampler_pid" ]]; then
    kill "$sampler_pid" 2>/dev/null || true
    wait "$sampler_pid" 2>/dev/null || true
  fi
  if [[ -n "$tracer_pid" ]]; then
    # bpftrace 收到 TERM 后会落盘并退出；wait 回收避免留下孤儿进程
    kill "$tracer_pid" 2>/dev/null || true
    wait "$tracer_pid" 2>/dev/null || true
  fi
  watcher_pid=""; sampler_pid=""; tracer_pid=""
  return 0
}

# on_signal: 主脚本收到 INT/TERM 时立即回收采样进程（不等 runner 退出——
# bash 会把 trap 延迟到前台命令结束，runner 必须后台运行 + wait 才能让
# trap 及时生效），随后向 runner 转发信号并回收，最后经 EXIT trap 兜底。
on_signal() {
  local sig=$1 rc
  stop_sampling
  if [[ -n "${runner_pid}" ]]; then
    kill -"$sig" "$runner_pid" 2>/dev/null || true
    local _i runner_alive=1
    for _i in $(seq 1 150); do
      if ! kill -0 "$runner_pid" 2>/dev/null; then runner_alive=0; break; fi
      sleep 0.1
    done
    if [[ $runner_alive -eq 1 ]]; then
      kill -KILL "$runner_pid" 2>/dev/null || true
    fi
    wait "$runner_pid" 2>/dev/null || true
  fi
  rc=130; [[ "$sig" == "TERM" ]] && rc=143
  exit "$rc"
}
trap 'stop_sampling' EXIT
trap 'on_signal INT' INT
trap 'on_signal TERM' TERM

bash "$tools_dir/sample_host.sh" \
  "$out_dir/evidence/host-samples.csv" 86400 0.1 &
sampler_pid=$!

# 脏页快照的 CPU 热点在 VMM（clear_refs 的内核态 PTE 遍历 + 脏页落盘 memcpy），
# bpftrace 同时采 VMM 与组件进程
bpftrace -o "$out_dir/evidence/bpftrace-profile.txt" -e '
  profile:hz:19 /comm == "cubelet" || comm == "cubemaster" || comm == "network-agent"/ {
    @service_kernel[comm, kstack] = count();
    @service_user[comm, ustack] = count();
  }
  profile:hz:19 /comm == "vcpu0" || comm == "vcpu1" || comm == "cloud-hypervis" || comm == "cube-vmm"/ {
    @vm_kernel[comm, kstack] = count();
  }
' >"$out_dir/evidence/bpftrace-launch.log" 2>&1 &
tracer_pid=$!

(
  grep_args=()
  for watch_name in "${trigger_names[@]}"; do
    grep_args+=(-e "SNAPSHOT_DIRTY_BEGIN name=$watch_name ")
  done
  deadline=$((SECONDS + 60))
  while ! grep -qF "${grep_args[@]}" "$out_dir/run.log" 2>/dev/null; do
    if (( SECONDS >= deadline )); then
      printf 'profile trigger timed out for cases: %s\n' "${trigger_names[*]}" \
        >"$out_dir/evidence/profile-trigger-error.txt"
      exit 1
    fi
    # 触发等待期间也要响应停止标记（主脚本退出时 trap 已写入），避免泄漏
    if [[ -f "$stop_flag" ]]; then
      exit 0
    fi
    sleep 0.05
  done

  date -Is >"$out_dir/evidence/profile-triggered-at.txt"
  second=0
  while [[ ! -f "$stop_flag" ]]; do
    {
      printf 'snapshot_at=%s second=%s\n' "$(date -Is)" "$second"
      # 不采集 args 列，避免无关进程的完整命令行（可能含凭证）进入证据文件；
      # awk 读取全部输入后截取前 400 行，规避 head 提前关管道导致的 SIGPIPE
      ps -eLo pid,tid,ppid,psr,stat,pcpu,pmem,comm,wchan:32 \
        --sort=-pcpu | awk 'NR<=400'
    } >"$out_dir/evidence/process-snapshot-$second.txt"
    second=$((second + 1))
    sleep 1
  done
) &
watcher_pid=$!

# runner 后台运行 + wait：wait 可被 trap 及时打断，主脚本收到 INT/TERM 时
# 能立刻回收采样进程并把信号转发给 runner（前台运行会让 trap 延迟到
# runner 自然退出为止）
set +e
WORKDIR="$out_dir" \
TEMPLATE_ID="$template_id" \
CASE_MATRIX="$case_matrix" \
  bash "$runner" &
runner_pid=$!
wait "$runner_pid"
runner_rc=$?
runner_pid=""
set -e

# 回收采样进程（正常路径与 trap 共用同一清理函数）
stop_sampling
watcher_rc=$watcher_rc_save
rm -f "$stop_flag"

curl -fsS "$metrics_url" >"$out_dir/evidence/metrics-after.prom" || true

: >"$out_dir/evidence/log-offsets-after.txt"
while read -r name log_path before_size before_inode; do
  current_size=$(stat -c %s "$log_path")
  current_inode=$(stat -c %i "$log_path")
  printf '%s %s %s %s\n' "$name" "$log_path" "$current_size" "$current_inode" \
    >>"$out_dir/evidence/log-offsets-after.txt"

  delta_path="$out_dir/evidence/$name-delta.log"
  if [[ "$current_inode" == "$before_inode" && "$current_size" -ge "$before_size" ]]; then
    # 从 before_size 起精确读取 current_size - before_size 字节：组件持续写日志时，
    # 记录 after 快照之后新增的内容不会混进 delta（与 offsets-before/after 回放一致）
    expected=$((current_size - before_size))
    dd if="$log_path" of="$delta_path" bs=4096 skip="$before_size" count="$expected" \
      iflag=skip_bytes,count_bytes status=none 2>/dev/null || true
    written=$(stat -c %s "$delta_path" 2>/dev/null || printf '0')
    if (( written < expected )); then
      printf '%s short_read expected_bytes=%s got_bytes=%s\n' \
        "$name" "$expected" "$written" \
        >>"$out_dir/evidence/log-rotation-warnings.txt"
    fi
  else
    cp "$log_path" "$delta_path"
    printf '%s inode_or_size_changed before_size=%s before_inode=%s after_size=%s after_inode=%s\n' \
      "$name" "$before_size" "$before_inode" "$current_size" "$current_inode" \
      >>"$out_dir/evidence/log-rotation-warnings.txt"
  fi
done <"$out_dir/evidence/log-offsets-before.txt"

printf '%s\n' "$runner_rc" >"$out_dir/evidence/runner-exit-code.txt"
printf '%s\n' "$watcher_rc" >"$out_dir/evidence/watcher-exit-code.txt"

if (( runner_rc != 0 )); then
  exit "$runner_rc"
fi
exit "$watcher_rc"
