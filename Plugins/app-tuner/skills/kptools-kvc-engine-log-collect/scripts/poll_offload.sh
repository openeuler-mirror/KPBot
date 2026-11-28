#!/usr/bin/env bash
# offload 目录文件数/字节数轮询（KVC 双写对账输入）
# 用法: nohup bash poll_offload.sh <OFFLOAD_DIR> [间隔秒=10] [输出log=offload_watch.log] &
# 输出格式: 头部一行 # poll_offload start ...；数据行 "YYYY-MM-DD HH:MM:SS files=N bytes=N"
# bytes=-1 表示 du 失败（目录消失/权限），对账时需单独标注
set -u
OFFLOAD_DIR=${1:?usage: poll_offload.sh <OFFLOAD_DIR> [interval_s] [out_log]}
INTERVAL=${2:-10}
OUT=${3:-offload_watch.log}
[ -d "$OFFLOAD_DIR" ] || { echo "ERROR: offload dir not found: $OFFLOAD_DIR" >&2; exit 2; }
echo "# poll_offload start $(date '+%F %T') dir=$OFFLOAD_DIR interval=${INTERVAL}s" >> "$OUT"
# 自身 PID 写到 <输出log>.pid：停轮询按 PID 精确停、杀前核对进程身份，
# 避免同账号并行采集两组测试时 pkill 按模式误杀另一组（SKILL.md §3）
echo $$ > "$OUT.pid"
while true; do
  CNT=$(find "$OFFLOAD_DIR" -type f 2>/dev/null | wc -l)
  BYTES=$(du -sb "$OFFLOAD_DIR" 2>/dev/null | cut -f1)
  echo "$(date '+%F %T') files=${CNT:-0} bytes=${BYTES:--1}" >> "$OUT"
  sleep "$INTERVAL"
done
