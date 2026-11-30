#!/usr/bin/env bash
# 等 mooncake_master.log 中驱逐/SSD 记账类条目静默（压测后收尾判定）
# 第二轮 LRU 驱逐发生在压测后段——立即收集会截尾，必须等静默窗口
# 用法: bash wait_settle.sh <mooncake_master.log> [静默秒=60] [检查间隔秒=10] [匹配模式] [最长等待秒=1800]
# 匹配模式默认 'evict|Evict|EVICT|驱逐|SSD'——先抽样真实驱逐日志确认关键字，不符则作第 4 参传入
# 退出码: 0 已静默; 2 参数错或日志中途不可读（fail-closed：读取失败不得当作"0 条匹配"静默放行
#         ——日志轮转/消失时提前 SETTLED 会导致轮询被杀、收集截尾）; 3 超时未静默（数据仍可收，但要提示用户 manifest 会缺收尾段）
set -u
LOG=${1:?usage: wait_settle.sh <log> [quiet_s] [check_s] [pattern] [max_s]}
QUIET_SEC=${2:-60}
CHECK=${3:-10}
PAT=${4:-evict|Evict|EVICT|驱逐|SSD}
MAX_SEC=${5:-1800}
[ -f "$LOG" ] || { echo "ERROR: log not found: $LOG" >&2; exit 2; }
# 参数须为正整数（P3 检视意见）：间隔 0 使 sleep 立即返回、ELAPSED/QUIET 永不
# 增加，脚本不停重扫日志且最长等待时间失效；静默/超时时长同理校验
is_pos_int() { case "$1" in ''|*[!0-9]*) return 1;; esac; [ "$1" -gt 0 ]; }
for arg_name in QUIET_SEC CHECK MAX_SEC; do
  val=${!arg_name}
  is_pos_int "$val" || { echo "ERROR: $arg_name must be a positive integer, got: '$val'" >&2; exit 2; }
done
QUIET=0
LAST=-1
ELAPSED=0
while [ "$QUIET" -lt "$QUIET_SEC" ] && [ "$ELAPSED" -lt "$MAX_SEC" ]; do
  sleep "$CHECK"
  ELAPSED=$((ELAPSED+CHECK))
  # 区分"零匹配"与"读取失败"：grep 退出码 2 = 文件消失/不可读（轮转改名/删除），
  # 此时静默放行正是最需要报警的场景（会把"日志已不可读"伪装成"没有新条目"）
  [ -f "$LOG" ] || { echo "ERROR: log vanished mid-poll: $LOG" >&2; exit 2; }
  CUR=$(grep -cE "$PAT" "$LOG" 2>/dev/null)
  rc=$?
  if [ "$rc" -eq 2 ]; then
    echo "ERROR: log unreadable (grep rc=2), refusing to treat as 0 matches: $LOG" >&2
    exit 2
  fi
  CUR=${CUR:-0}
  if [ "$CUR" -eq "$LAST" ]; then QUIET=$((QUIET+CHECK)); else QUIET=0; fi
  LAST=$CUR
  echo "  [${ELAPSED}s] matching=$CUR quiet=${QUIET}s/${QUIET_SEC}s" >&2
done
if [ "$QUIET" -ge "$QUIET_SEC" ]; then
  echo "SETTLED after ${ELAPSED}s: $LAST matching lines, quiet ${QUIET_SEC}s"
  exit 0
else
  echo "NOT SETTLED after ${ELAPSED}s (max ${MAX_SEC}s): $LAST matching lines" >&2
  exit 3
fi
