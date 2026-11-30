#!/usr/bin/env bash
# RoCE CSV 完整性校验：行数≈窗口÷实际周期、epoch 单调、err 恒 0，另核窗口 marker 与 -1 哨兵
# 用法: bash check_roce.sh <roce目录>
# FAIL（rc=1）: 缺 start/end marker、epoch 非单调、err 列非 0（已解析值）、无数据行、
#               窗口内 0 行、窗口内数据行全为 -1（驱动字段完全未匹配，空数据不得当有效差分输入）
# WARN（不挡 rc）: 行数偏离期望 >±50%（按相邻样本 epoch 中位周期估计）、含 -1 哨兵行、
#               实际周期显著大于名义 interval（hccn_tool 慢）、数据行 epoch 越过 marker 边界、
#               同目录多组 WINDOW marker（多轮混存风险，只核最后一组）
# 口径: 窗口行数期望 = 窗口时长 ÷ 相邻样本 epoch 中位差（首行 interval 只是 sleep 名义
#       间隔——stat 档实际每 chip 周期 = interval + Σ(各 chip 单次 hccn_tool 耗时)，用名义
#       间隔算期望会把"hccn_tool 慢"误读成丢采）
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
  # 检视意见：整行 8 列全 -1 = 驱动字段完全没匹配上、没有任何可用计数——
  # 单列偶发 -1 保留 WARN，整窗全 -1 判 FAIL（假绿会让下游拿空数据当有效差分输入）
  allneg=$(awk -F, '/^[0-9]/{if($2=="-1"&&$3=="-1"&&$4=="-1"&&$5=="-1"&&$6=="-1"&&$7=="-1"&&$8=="-1"&&$9=="-1")n++}END{print n+0}' "$f")
  [ "$allneg" -eq "$rows" ] && [ "$rows" -gt 0 ] \
    && { echo "[FAIL] $c 全部 $rows 行为全 -1（驱动字段完全未匹配——对照 stat.sample 收窄 KVC_*_PAT 后重采，不得当有效数据）"; FAIL=$((FAIL+1)); }
  msg="$c rows=$rows interval=${iv:-?}s markers=$ms/$me"
  if [ "$ms" -ge 1 ] && [ "$me" -ge 1 ] && [ -n "$iv" ]; then
    # 检视意见：多组 WINDOW marker（旧数据跨轮混存）只核最后一组——首轮 start 配本轮
    # end 会拼出跨轮窗口，本轮真实窗口完全未被校验却整体 OK
    if [ "$ms" -gt 1 ] || [ "$me" -gt 1 ]; then
      echo "[WARN] $c 有多组 WINDOW 标记（start=$ms/end=$me，多轮数据混存风险）——本工具只校验最后一组" >&2
      WARN=$((WARN+1))
    fi
    ws=$(sed -n 's/^# WINDOW,.*,start,\([0-9.]*\)$/\1/p' "$f" | tail -n1)
    we=$(sed -n 's/^# WINDOW,.*,end,\([0-9.]*\)$/\1/p' "$f" | tail -n1)
    # 期望周期 = 相邻数据行 epoch 差的中位数（数据自身即可观测，不依赖名义 interval）
    med=$(awk -F, '/^[0-9]/{if(g)print $1-p;p=$1;g=1}' "$f" | sort -n | awk '{a[NR]=$1}END{if(NR)print a[int((NR+1)/2)]}')
    [ -n "$med" ] || med=$iv
    inwin=$(awk -v a="$ws" -v b="$we" -F, '/^[0-9]/{if($1+0>=a+0&&$1+0<=b+0)n++}END{print n+0}' "$f")
    exp=$(awk -v a="$ws" -v b="$we" -v i="$med" 'BEGIN{d=(b-a)/i; printf "%.1f", (d<0?0:d)}')
    msg="$msg window_rows=$inwin exp=$exp period_med=${med}s"
    if [ "$inwin" -eq 0 ]; then
      echo "[FAIL] $c 窗口内 0 行"; FAIL=$((FAIL+1))
    else
      # 检视意见：整窗数据行全 -1 判 FAIL（在窗口口径下重查，全文件口径查不到时兜底）
      wn_allneg=$(awk -v a="$ws" -v e="$we" -F, '/^[0-9]/{if($1+0>=a+0&&$1+0<=e+0){n++;if($2=="-1"&&$3=="-1"&&$4=="-1"&&$5=="-1"&&$6=="-1"&&$7=="-1"&&$8=="-1"&&$9=="-1")q++}}END{print n+0, q+0}' "$f")
      wn=${wn_allneg%% *}; wneg=${wn_allneg##* }
      [ "$wn" -gt 0 ] && [ "$wneg" -eq "$wn" ] \
        && { echo "[FAIL] $c 窗口内 $wn 行全为 -1（无任何可用计数——对照 stat.sample 收窄 KVC_*_PAT 后重采）"; FAIL=$((FAIL+1)); }
      if awk -v r="$inwin" -v e="$exp" 'BEGIN{exit (e<=0||r/e<0.5||r/e>1.5)?1:0}'; then :
      else
        echo "[WARN] $c 窗口行数/期望=$inwin/$exp（按相邻样本 epoch 中位周期估计——偏离提示丢采或长间隙）"; WARN=$((WARN+1))
      fi
    fi
    # 名义 interval vs 实际周期：差异大 = hccn_tool 慢（正常现象，但不该被读成丢采）
    if [ -n "$iv" ] && [ -n "$med" ] && awk -v m="$med" -v i="$iv" 'BEGIN{exit (m>i*1.5)?0:1}'; then
      echo "[WARN] $c 实际采样周期 ${med}s 显著大于名义 interval ${iv}s（stat 档周期=interval+Σ各 chip 单次查询耗时——下游引用周期用 epoch 中位，勿用名义 interval）"; WARN=$((WARN+1))
    fi
    # 检视意见：慢调用期间打 marker 时，数据行文件序在 marker 后但 epoch 早于 marker——
    # 文件序与 epoch 两口径不等价（diff 永远以 epoch 区间为准）；跨界不设防会让
    # 用户误以为两种口径等价。对"epoch 越过 marker 边界"的行给 WARN
    xbd=$(awk -v a="$ws" -v b="$we" -F, '/^[0-9]/{if($1+0<a+0||$1+0>b+0)x++}END{print x+0}' "$f")
    if [ "$rows" -gt 0 ] && [ "$inwin" -lt "$rows" ] && [ "$xbd" -gt 0 ]; then
      echo "[WARN] $c 有 $xbd 行 epoch 落在窗口边界外（窗口外流量，差分按 epoch 区间口径剔除——marker 间行数与窗口内行数不等时以 epoch 为准，勿按文件序差分）"; WARN=$((WARN+1))
    fi
  fi
  echo "[OK] $msg"
done
echo "==== check_roce $DIR: FAIL=$FAIL WARN=$WARN ===="
[ $FAIL -eq 0 ]
