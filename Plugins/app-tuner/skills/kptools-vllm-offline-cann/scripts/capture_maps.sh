#!/usr/bin/env bash
# capture_maps.sh <benchmark.log> —— 实际基准运行期间持续采集负载进程 maps 并集（含懒加载 dlopen）
# 用法：PAT='<实际负载进程匹配模式>' bash capture_maps.sh /path/to/benchmark.log
# 输出：/tmp/loaded_libs.txt（可用 OUT=... 覆盖）
set -uo pipefail

BENCH=${1:?用法: capture_maps.sh <benchmark.log>}
OUT=${OUT:-/tmp/loaded_libs.txt}
PAT=${PAT:?请用 PAT 指定用户实际负载的进程匹配模式（如 '"'"'python.*your_bench'"'"'）}
MAX_WAIT=${MAX_WAIT:-3600}          # 尚未发现负载的最长等待
TOTAL_WAIT=${TOTAL_WAIT:-7200}      # 整个采集的总上限（含负载出现后），防止永久挂起
RESULT_MARKER=${RESULT_MARKER:-RESULT:}   # 本轮日志结束标记，可用 ENV 覆盖

[ -f "$BENCH" ] || { echo "FATAL: benchmark.log 不存在: $BENCH"; exit 1; }
: > "$OUT"

# 只认本轮日志：记录启动时的文件偏移，避免复用追加日志时把上一轮 RESULT 当成本轮结束。
start=$(stat -c%s "$BENCH" 2>/dev/null || echo 0)
saw_process=0
saw_marker=0
waited=0
while :; do
  now=$(stat -c%s "$BENCH" 2>/dev/null || echo 0)
  if [ "$now" -lt "$start" ]; then start=0; fi   # 日志被轮转/重建
  # pgrep 会命中包装调用它的父 shell（如 bash -c 'PAT=... bash capture_maps.sh'），
  # 导致 pids 永不为空、负载退出分支永不触发；这里显式排除自身与父进程。
  pids=""
  for p in $(pgrep -f -- "$PAT" 2>/dev/null || true); do
    [ "$p" = "$$" ] && continue
    [ "$p" = "$PPID" ] && continue
    pids="$pids $p"
  done
  if [ -n "$pids" ]; then
    saw_process=1
    for p in $pids; do
      awk '$6 ~ /\.so/ {print $6}' "/proc/$p/maps" 2>/dev/null >> "$OUT"
    done
  fi
  if [ "$now" -gt "$start" ] && \
      tail -c +$((start + 1)) "$BENCH" 2>/dev/null | grep -aqF -- "$RESULT_MARKER"; then
    saw_marker=1
    break
  fi
  if [ "$saw_process" -eq 1 ] && [ -z "$pids" ]; then
    # 负载已退出：再确认一次本轮日志是否已写 RESULT。
    sleep 2
    now=$(stat -c%s "$BENCH" 2>/dev/null || echo 0)
    if [ "$now" -gt "$start" ] && \
        tail -c +$((start + 1)) "$BENCH" 2>/dev/null | grep -aqF -- "$RESULT_MARKER"; then
      saw_marker=1
    fi
    break
  fi
  if [ "$saw_process" -eq 0 ] && [ "$waited" -ge "$MAX_WAIT" ]; then
    echo "FATAL: ${MAX_WAIT}s 内未发现负载进程（PAT=$PAT），未开始采集" >&2
    exit 1
  fi
  if [ "$waited" -ge "$TOTAL_WAIT" ]; then
    echo "FATAL: 采集总时长达到 ${TOTAL_WAIT}s 上限（PAT=$PAT，marker=$RESULT_MARKER），已采集 $(wc -l < "$OUT") 条 so，非零退出" >&2
    exit 2
  fi
  sleep 10
  waited=$((waited + 10))
done

sort -u "$OUT" -o "$OUT"
n=$(wc -l < "$OUT")
if [ "$n" -eq 0 ]; then
  echo "FATAL: 未采到任何 .so（PAT=$PAT；确认负载已启动、日志为本轮）" >&2
  exit 1
fi
if [ "$saw_marker" -eq 0 ]; then
  echo "WARN: 负载已退出但本轮日志未见结束标记 '$RESULT_MARKER'，清单可能残缺（已采 $n 条）；下游请按 exit 3 显式处理" >&2
  exit 3
fi
echo "共收敛 $n 个 so"
