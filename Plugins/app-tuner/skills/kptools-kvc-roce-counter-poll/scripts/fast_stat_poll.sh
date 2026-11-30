#!/usr/bin/env bash
# fast_stat 档编排：每 chip 一个独立 poll_roce_stat.sh 进程并行轮询（亚秒间隔，突发窗/0.2s 桶速率剖面用）
# 用法: nohup bash fast_stat_poll.sh <chip列表: 0-15 或 0,1,2> [间隔秒=0.2] [输出目录=.] [hccn_tool路径] &
# 依赖: poll_roce_stat.sh 必须与本脚本同目录（scp 时两个一起传）
# 输出: 同 poll_roce_stat.sh（每 chip 一个 CSV，首行 mode=fast_stat）；子进程 PID 记入 <目录>/fast_stat.pids，
#       子进程 stderr 汇入 <目录>/fast_stat.err
# 停止: pkill -f 'fast_stat_poll.sh|poll_roce_stat.sh'
#       或 kill $(cat <目录>/fast_stat.pids) 2>/dev/null; kill $(cat <目录>/fast_stat.pid) 2>/dev/null
# 注意: hccn_tool 官方声明不支持多线程并发调用；本档为实测可行的按 chip 并行（不同 -i）。
#       新环境首次使用先跑 selftest，并用已知流量的短窗对照验证，异常即退回 stat 档。
set -u
CHIPS=${1:?usage: fast_stat_poll.sh <chips 0-15|0,1,2> [interval_s=0.2] [outdir=.] [hccn_tool]}
INTERVAL=${2:-0.2}
OUTDIR=${3:-.}
TOOL=${4:-hccn_tool}
DIR=$(cd "$(dirname "$0")" && pwd)

if [[ "$CHIPS" == *-* ]]; then
  # 检视意见：反向区间（15-0）在 GNU seq 下静默展开为空且 exit 0 → 零采集空转
  lo=${CHIPS%%-*}; hi=${CHIPS##*-}
  [ "$lo" -le "$hi" ] || { echo "ERROR: 反向芯片区间 $CHIPS（GNU seq 静默展开为空——请用 升序 或逗号列表）" >&2; exit 3; }
  CHIP_LIST=$(seq "$lo" "$hi")
else
  CHIP_LIST=${CHIPS//,/ }
fi
[ -n "$CHIP_LIST" ] || { echo "ERROR: chip 列表展开为空: $CHIPS" >&2; exit 3; }

command -v "$TOOL" >/dev/null 2>&1 || { echo "ERROR: hccn_tool not found: $TOOL" >&2; exit 2; }
[ -f "$DIR/poll_roce_stat.sh" ] || { echo "ERROR: poll_roce_stat.sh not found next to $0" >&2; exit 2; }

mkdir -p "$OUTDIR"
# 检视意见：目标 CSV 已存在时拒绝（worker 只在文件不存在时写首行——重启会把
# 新数据接进上一轮文件，首行参数与实际数据脱节）；要求换新标签目录
for c in $CHIP_LIST; do
  if [ -f "$OUTDIR/chip$c.csv" ]; then
    echo "ERROR: $OUTDIR/chip$c.csv 已存在——跨轮次数据混存会让校验失真，请换新的标签目录重启采集" >&2
    exit 2
  fi
done
: > "$OUTDIR/fast_stat.pids"
echo $$ > "$OUTDIR/fast_stat.pid"
echo "fast_stat_poll started $(date '+%F %T') interval=${INTERVAL}s chips=$CHIPS parallel=$(echo $CHIP_LIST | wc -w) script=fast_stat_poll.sh ver=1" >&2

for c in $CHIP_LIST; do
  KVC_MODE=fast_stat nohup bash "$DIR/poll_roce_stat.sh" "$c" "$INTERVAL" "$OUTDIR" "$TOOL" \
    >> "$OUTDIR/fast_stat.err" 2>&1 &
  echo $! >> "$OUTDIR/fast_stat.pids"
done
wait
