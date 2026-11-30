#!/usr/bin/env bash
# RoCE chip 级计数器轮询 worker（stat 档：单进程顺序轮询全部 chip；fast 档：由 fast_stat_poll.sh
# 以 KVC_MODE=fast_stat 每 chip 起一个本脚本实例并行）
# 用法: nohup bash poll_roce_stat.sh <chip列表: 0-15 或 0,1,2> [间隔秒=1] [输出目录=.] [hccn_tool路径=hccn_tool] &
# 输出: <目录>/chip<N>.csv
#   首行   # poll_roce_stat mode=<stat|fast_stat> start=... interval=<秒> chips=... script=... ver=1
#   第二行 列头 epoch_s,tx_oct,rx_oct,tx_pkt,rx_pkt,tx_pfc,rx_pfc,tx_err,rx_err
#   数据行 epoch 为毫秒精度（date +%s.%3N）；-1 = 该列未匹配到驱动字段（哨兵，非真实计数）
# 另存: 首采原始回显 <目录>/chip<N>.stat.sample（字段名/口径诊断用）；进程 PID 追加到 <目录>/poll.pids
# 语义: 同列多行匹配按求和聚合（PFC 按 CoS 拆多行时 = 总帧数）；真实计数器恒 >= 0
# 映射: 驱动字段名差异用 KVC_TX_OCT_PAT / KVC_RX_OCT_PAT / KVC_TX_PKT_PAT / KVC_RX_PKT_PAT /
#       KVC_TX_PFC_PAT / KVC_RX_PFC_PAT / KVC_TX_ERR_PAT / KVC_RX_ERR_PAT 覆盖（值为键名正则）
# 停止: pkill -f poll_roce_stat.sh 或 kill $(cat <目录>/poll.pids)
# 失败: 首采失败 rc=2（fail-fast，起采 30s 内回读可发现）；后续单次失败写全 -1 行并 WARN，不中断窗口
set -u
CHIPS=${1:?usage: poll_roce_stat.sh <chips 0-15|0,1,2> [interval_s=1] [outdir=.] [hccn_tool]}
INTERVAL=${2:-1}
OUTDIR=${3:-.}
TOOL=${4:-hccn_tool}
MODE=${KVC_MODE:-stat}
TXO=${KVC_TX_OCT_PAT:-'roce_tx_oct|roce_tx_byte'}
RXO=${KVC_RX_OCT_PAT:-'roce_rx_oct|roce_rx_byte'}
TXP=${KVC_TX_PKT_PAT:-'roce_tx_pkt|roce_tx_pkg|roce_tx_packet'}
RXP=${KVC_RX_PKT_PAT:-'roce_rx_pkt|roce_rx_pkg|roce_rx_packet'}
TXF=${KVC_TX_PFC_PAT:-'tx_pfc'}
RXF=${KVC_RX_PFC_PAT:-'rx_pfc'}
TXE=${KVC_TX_ERR_PAT:-'tx_err'}
RXE=${KVC_RX_ERR_PAT:-'rx_err'}

[[ "$CHIPS" =~ ^[0-9]+(-[0-9]+)?(,[0-9]+)*$ ]] || { echo "ERROR: bad chips spec: $CHIPS" >&2; exit 3; }
# 检视意见：interval 非数值（如 abc）时 awk 字符串比较恒真放行、sleep 失败不查
# → 2 秒内 24 次 hccn_tool 热循环。先做字符类校验（仅数字/小数点），再保数值检查
case "$INTERVAL" in ''|*[!0-9.]*) echo "ERROR: interval must be a number: $INTERVAL" >&2; exit 3 ;; esac
awk -v i="$INTERVAL" 'BEGIN{exit (i>0)?0:1}' || { echo "ERROR: interval must be > 0: $INTERVAL" >&2; exit 3; }

if [[ "$CHIPS" == *-* ]]; then
  # 检视意见：反向区间（15-0）在 GNU seq 下静默展开为空且 exit 0 → 零采集空转
  lo=${CHIPS%%-*}; hi=${CHIPS##*-}
  [ "$lo" -le "$hi" ] || { echo "ERROR: 反向芯片区间 $CHIPS（GNU seq 静默展开为空——请用 升序 或逗号列表）" >&2; exit 3; }
  CHIP_LIST=$(seq "$lo" "$hi")
else
  CHIP_LIST=${CHIPS//,/ }
fi
# 展开为空必须有明确的错误退出（fail-open → fail-closed）
[ -n "$CHIP_LIST" ] || { echo "ERROR: chip 列表展开为空: $CHIPS" >&2; exit 3; }

command -v "$TOOL" >/dev/null 2>&1 || { echo "ERROR: hccn_tool not found: $TOOL" >&2; exit 2; }

HDR="epoch_s,tx_oct,rx_oct,tx_pkt,rx_pkt,tx_pfc,rx_pfc,tx_err,rx_err"
mkdir -p "$OUTDIR"
# 检视意见：目标 CSV 已存在时直接追加会让新数据接在旧行后（首行参数是上一轮的、
# 失败轮的全 -1 行与本轮混存、marker 跨轮拼窗口）——拒绝写入，要求换新标签目录
for c in $CHIP_LIST; do
  if [ -f "$OUTDIR/chip$c.csv" ]; then
    echo "ERROR: $OUTDIR/chip$c.csv 已存在——跨轮次数据混存会让校验失真，请换新的标签目录重启采集（复用前先手动轮转旧目录）" >&2
    exit 2
  fi
done
echo $$ >> "$OUTDIR/poll.pids"
for c in $CHIP_LIST; do
  f="$OUTDIR/chip$c.csv"
  echo "# poll_roce_stat mode=$MODE start=$(date '+%F %T') interval=${INTERVAL}s chips=$CHIPS script=poll_roce_stat.sh ver=1" > "$f"
  echo "$HDR" >> "$f"
done
echo "poll_roce_stat started mode=$MODE chips=[$CHIP_LIST] interval=${INTERVAL}s out=$OUTDIR pid=$$" >&2

SEEN=""
while true; do
  for c in $CHIP_LIST; do
    f="$OUTDIR/chip$c.csv"
    ts=$(date +%s.%3N)
    out=$(timeout 10 "$TOOL" -i "$c" -stat -g 2>&1)
    rc=$?
    seen=0
    case ",$SEEN," in *",$c,"*) seen=1 ;; esac
    if [ $rc -ne 0 ]; then
      if [ $seen -eq 0 ]; then
        echo "ERROR: first sample failed chip=$c rc=$rc (tool 路径/权限/芯片号? 原始输出如下)" >&2
        printf '%s\n' "$out" >&2
        exit 2
      fi
      echo "WARN chip=$c stat rc=$rc -> -1 row (gap 本身也是信息)" >&2
      echo "$ts,-1,-1,-1,-1,-1,-1,-1,-1" >> "$f"
      continue
    fi
    [ $seen -eq 0 ] && SEEN="$SEEN$c,"
    [ -f "$OUTDIR/chip$c.stat.sample" ] || printf '%s\n' "$out" > "$OUTDIR/chip$c.stat.sample"
    row=$(printf '%s\n' "$out" | awk \
      -v txo="$TXO" -v rxo="$RXO" -v txp="$TXP" -v rxp="$RXP" \
      -v txf="$TXF" -v rxf="$RXF" -v txe="$TXE" -v rxe="$RXE" '
      {
        p = index($0, ":")
        if (p == 0) next
        key = tolower(substr($0, 1, p - 1))
        gsub(/[^a-z0-9_]/, "", key)
        val = substr($0, p + 1)
        gsub(/[^0-9]/, "", val)
        if (val == "" || key == "") next
        v = val + 0
        if (key ~ txo) { txo_s += v; txo_n++ }
        if (key ~ rxo) { rxo_s += v; rxo_n++ }
        if (key ~ txp) { txp_s += v; txp_n++ }
        if (key ~ rxp) { rxp_s += v; rxp_n++ }
        if (key ~ txf) { txf_s += v; txf_n++ }
        if (key ~ rxf) { rxf_s += v; rxf_n++ }
        if (key ~ txe) { txe_s += v; txe_n++ }
        if (key ~ rxe) { rxe_s += v; rxe_n++ }
      }
      END {
        printf "%.0f,%.0f,%.0f,%.0f,%.0f,%.0f,%.0f,%.0f", \
          (txo_n ? txo_s : -1), (rxo_n ? rxo_s : -1), (txp_n ? txp_s : -1), (rxp_n ? rxp_s : -1), \
          (txf_n ? txf_s : -1), (rxf_n ? rxf_s : -1), (txe_n ? txe_s : -1), (rxe_n ? rxe_s : -1)
      }')
    echo "$ts,$row" >> "$f"
  done
  # 检视意见：sleep 失败不查会让非法 interval 热循环——失败即明确退出
  sleep "$INTERVAL" || { echo "ERROR: sleep $INTERVAL failed rc=$?" >&2; exit 3; }
done
