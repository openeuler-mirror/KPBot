#!/usr/bin/env bash
# RoCE CSV 完整性校验：行数≈窗口÷间隔、epoch 单调、err 恒 0，另核窗口 marker 与 -1 哨兵
# 用法: bash check_roce.sh <roce目录>
# FAIL（rc=1）: 缺 start/end marker、epoch 非单调、err 列非 0（已解析值）、无数据行、窗口内 0 行
# WARN（不挡 rc）: 行数偏离期望 >±50%（轮询漂移/hccn_tool 慢，epoch 列为准）、含 -1 哨兵行
# 注意: 同目录多组 WINDOW marker 时只核第一组（多轮请用独立标签目录）
# rc: 0=通过（可有 WARN）；1=FAIL>0；2=目录/文件缺失
set -u
DIR=${1:?usage: check_roce.sh <roce_dir>}
ls "$DIR"/chip*.csv >/dev/null 2>&1 || { echo "ERROR: no chip*.csv in $DIR" >&2; exit 2; }
FAIL=0
WARN=0
for f in "$DIR"/chip*.csv; do
  c=$(basename "$f" .csv)
  iv=$(sed -n 's/^# poll_roce_stat.*interval=\([0-9.]*\)s.*/\1/p' "$f" | head -n1)
  rows=$(grep -c '^[0-9]' "$f" || true)
  mono=$(awk -F, '/^[0-9]/{if(ng&&$1+0<=l+0)bad=1;l=$1;ng=1}END{print bad?1:0}' "$f")
  errbad=$(awk -F, '/^[0-9]/{if(($8!="-1"&&$8+0!=0)||($9!="-1"&&$9+0!=0))bad=1}END{print bad?1:0}' "$f")
  neg=$(grep -c ',-1' "$f" || true)
  ms=$(grep -c '^# WINDOW,.*,start,' "$f" || true)
  me=$(grep -c '^# WINDOW,.*,end,' "$f" || true)
  [ "$rows" -gt 0 ] || { echo "[FAIL] $c 无数据行"; FAIL=$((FAIL+1)); }
  [ "$mono" -eq 0 ] || { echo "[FAIL] $c epoch 非单调"; FAIL=$((FAIL+1)); }
  [ "$errbad" -eq 0 ] || { echo "[FAIL] $c err 列非 0（错包真实发生，结合 hccn 基线判断）"; FAIL=$((FAIL+1)); }
  [ "$ms" -ge 1 ] || { echo "[FAIL] $c 缺 start 窗口标记（差分对账作废）"; FAIL=$((FAIL+1)); }
  [ "$me" -ge 1 ] || { echo "[FAIL] $c 缺 end 窗口标记（差分对账作废）"; FAIL=$((FAIL+1)); }
  [ "$neg" -eq 0 ] || { echo "[WARN] $c 有 $neg 行含 -1（字段未匹配，对照 stat.sample 收窄 KVC_*_PAT）"; WARN=$((WARN+1)); }
  msg="$c rows=$rows interval=${iv:-?}s markers=$ms/$me"
  if [ "$ms" -ge 1 ] && [ "$me" -ge 1 ] && [ -n "$iv" ]; then
    ws=$(sed -n 's/^# WINDOW,.*,start,\([0-9.]*\)$/\1/p' "$f" | head -n1)
    we=$(sed -n 's/^# WINDOW,.*,end,\([0-9.]*\)$/\1/p' "$f" | head -n1)
    inwin=$(awk -v a="$ws" -v b="$we" -F, '/^[0-9]/{if($1+0>=a+0&&$1+0<=b+0)n++}END{print n+0}' "$f")
    exp=$(awk -v a="$ws" -v b="$we" -v i="$iv" 'BEGIN{d=(b-a)/i; printf "%.1f", (d<0?0:d)}')
    msg="$msg window_rows=$inwin exp=$exp"
    if [ "$inwin" -eq 0 ]; then
      echo "[FAIL] $c 窗口内 0 行"; FAIL=$((FAIL+1))
    elif awk -v r="$inwin" -v e="$exp" 'BEGIN{exit (e<=0||r/e<0.5||r/e>1.5)?1:0}'; then :
    else
      echo "[WARN] $c 窗口行数/期望=$inwin/$exp（轮询漂移或 hccn_tool 慢，epoch 列为准）"; WARN=$((WARN+1))
    fi
  fi
  echo "[OK] $msg"
done
echo "==== check_roce $DIR: FAIL=$FAIL WARN=$WARN ===="
[ $FAIL -eq 0 ]
