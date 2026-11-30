#!/usr/bin/env bash
# /proc/diskstats 原始计数器轮询（SSD 回读判定输入；r/s w/s 由下游按相邻行差分，不在采集端算）
# 用法: nohup bash poll_diskstats.sh <设备名如nvme0n1> [间隔秒=1] [输出log=diskstats_<DEV>.log] &
# 输出格式: 头部一行 # poll_diskstats start ...；数据行 "时间 + /proc/diskstats 该盘原始字段"
set -u
DEV=${1:?usage: poll_diskstats.sh <dev> [interval_s] [out_log]}
INTERVAL=${2:-1}
OUT=${3:-diskstats_${DEV}.log}
awk -v d="$DEV" '$3==d' /proc/diskstats | grep -q . || { echo "ERROR: device not in /proc/diskstats: $DEV" >&2; exit 2; }
echo "# poll_diskstats start $(date '+%F %T') dev=$DEV interval=${INTERVAL}s" >> "$OUT"
# 自身 PID 写到 <输出log>.pid：停轮询按 PID 精确停、杀前核对进程身份，
# 避免同账号并行采集两组测试时 pkill 按模式误杀另一组（SKILL.md §3）
echo $$ > "$OUT.pid"
while true; do
  echo "$(date '+%F %T') $(awk -v d="$DEV" '$3==d' /proc/diskstats)" >> "$OUT"
  sleep "$INTERVAL"
done
