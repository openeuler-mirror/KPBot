#!/usr/bin/env bash
# KVC 日志收集打包：prefill 过滤（多模式并集）+ 完整性检查 + manifest + tar.gz
# 用法: bash collect_pack.sh <场景> <机器标识> <侧别P|D> <stage目录> [轮次=r1] [输出目录=stage父目录]
#
# stage 目录约定（调用前先把原始件按以下名字放入 stage 根目录）:
#   prefill.log          P 侧，原始未过滤（包内只放过滤后副本；原始件只记哈希）
#   decode.log           D 侧
#   mooncake_master.log  P 侧
#   offload_watch.log    P+D（poll_offload.sh 产物）
#   diskstats_*.log      P+D（poll_diskstats.sh 产物）
#   roce_*.csv           可选（kvc-roce-counter-poll 产物，并入 log/<轮次>/roce/）
#   test_window          可选，一行 "<start> <end>"，格式 'YYYY-MM-DD HH:MM:SS'（压测起止，用于覆盖检查）
#
# 退出码: 0 成功; 2 参数/stage 错; 3 完整性硬失败（缺类/空文件/过滤零命中，不产包）
# 时间窗不覆盖只记 manifest warn、照常打包（部分数据仍有价值，缺类才是致命的）
#
# 过滤模式默认 'TTFT_KVXFER|TTFT_DEBUG|TTFT.*BREAKDOWN|Delaying free'——
# 单 grep 'TTFT_' 会丢 Delaying free 这类 vLLM 原生行；可用环境变量 KVC_FILTER_PAT 覆盖
set -uo pipefail

SCENE=${1:?usage: collect_pack.sh <scene> <host_tag> <P|D> <stage_dir> [round] [out_dir]}
HOST=${2:?host_tag missing}
SIDE=${3:?side missing: P or D}
STAGE=${4:?stage_dir missing}
ROUND=${5:-r1}
OUTDIR=${6:-$(dirname "$STAGE")}
FILTER_PAT=${KVC_FILTER_PAT:-'TTFT_KVXFER|TTFT_DEBUG|TTFT.*BREAKDOWN|Delaying free'}

die() { echo "ERROR: $1" >&2; exit "${2:-3}"; }

case "$SIDE" in
  P|D) ;;
  *) die "side must be P or D, got: $SIDE" 2 ;;
esac
[ -d "$STAGE" ] || die "stage dir not found: $STAGE" 2
OUTDIR=$(cd "$OUTDIR" 2>/dev/null && pwd) || die "out_dir not found" 2

# ---- 1. 完整性：按侧别核对期望文件存在且非空 ----
MISSING=()
need() { [ -s "$1" ] || MISSING+=("$1"); }
if [ "$SIDE" = "P" ]; then
  need "$STAGE/prefill.log"
  need "$STAGE/mooncake_master.log"
else
  need "$STAGE/decode.log"
fi
need "$STAGE/offload_watch.log"
shopt -s nullglob
DISKSTATS=("$STAGE"/diskstats_*.log)
shopt -u nullglob
[ ${#DISKSTATS[@]} -gt 0 ] || MISSING+=("diskstats_*.log")
for f in "${DISKSTATS[@]}"; do need "$f"; done
[ ${#MISSING[@]} -eq 0 ] || die "missing/empty files:${MISSING[*]}"

# ---- 2. 组装 log/<轮次>/<类别>/ ----
LOGROOT="$STAGE/log/$ROUND"
mkdir -p "$LOGROOT/prefill" "$LOGROOT/decode" "$LOGROOT/master" "$LOGROOT/offload" "$LOGROOT/diskstats" "$LOGROOT/roce"

ORIG_JSON=null
if [ "$SIDE" = "P" ]; then
  if ! grep -E "$FILTER_PAT" "$STAGE/prefill.log" > "$LOGROOT/prefill/prefill.filtered.log"; then
    die "filter matched nothing in prefill.log (pattern: $FILTER_PAT) — 打点可能未生效"
  fi
  OMD5=$(md5sum "$STAGE/prefill.log" | cut -d' ' -f1)
  OBYTES=$(stat -c %s "$STAGE/prefill.log")
  ORIG_JSON='{"path": "prefill.log", "bytes": '"$OBYTES"', "md5": "'"$OMD5"'"}'
  cp "$STAGE/mooncake_master.log" "$LOGROOT/master/mooncake_master.log"
else
  cp "$STAGE/decode.log" "$LOGROOT/decode/decode.log"
fi
cp "$STAGE/offload_watch.log" "$LOGROOT/offload/offload_watch.log"
for f in "${DISKSTATS[@]}"; do cp "$f" "$LOGROOT/diskstats/"; done
for f in "$STAGE"/roce_*.csv; do [ -e "$f" ] && cp "$f" "$LOGROOT/roce/"; done

# ---- 3. 轮询参数（从日志头部自动提取）----
OFF_INT=$(sed -n 's/^# poll_offload start .*interval=\([0-9]*\)s.*/\1/p' "$STAGE/offload_watch.log" | head -1)
OFF_JSON=null
[ -n "$OFF_INT" ] && OFF_JSON="$OFF_INT"
DS_PAIRS=$(for f in "${DISKSTATS[@]}"; do
  sed -n 's/^# poll_diskstats start .*dev=\([^ ]*\) .*interval=\([0-9]*\)s.*/"\1": \2/p' "$f"
done)
DS_JSON=null
[ -n "$DS_PAIRS" ] && DS_JSON="{"$(echo "$DS_PAIRS" | paste -sd, )"}"

# ---- 4. 时间窗覆盖检查（只 warn，不挡打包）----
WARNINGS=()
COV_JSON=null
W_START=""
W_END=""
if [ -f "$STAGE/test_window" ]; then
  # 格式 'YYYY-MM-DD HH:MM:SS YYYY-MM-DD HH:MM:SS'（19+1+19 字符）。时间戳内含空格，不能用 read 分词
  LINE=$(head -1 "$STAGE/test_window" | tr -d '\r\n' | tr -s ' ')
  W_START=${LINE:0:19}
  W_END=${LINE:20}
  if [ ${#W_START} -ne 19 ] || [ ${#W_END} -ne 19 ]; then
    echo "WARN: test_window 格式不符（应为 'YYYY-MM-DD HH:MM:SS YYYY-MM-DD HH:MM:SS'），跳过覆盖检查" >&2
    W_START=""
    W_END=""
  fi
fi
if [ -n "$W_END" ]; then
  for f in "$STAGE/offload_watch.log" "${DISKSTATS[@]}"; do
    FIRST=$(grep -v '^#' "$f" | head -1 | cut -d' ' -f1-2)
    LAST=$(grep -v '^#' "$f" | tail -1 | cut -d' ' -f1-2)
    { [ -n "$FIRST" ] && [ -n "$LAST" ]; } || continue
    if [[ "$FIRST" > "$W_START" || "$LAST" < "$W_END" ]]; then
      WARNINGS+=("$(basename "$f") 覆盖 [$FIRST .. $LAST] 未含压测窗 [$W_START .. $W_END]")
    fi
  done
  if [ ${#WARNINGS[@]} -gt 0 ]; then
    WJ=""
    for w in "${WARNINGS[@]}"; do WJ+='    "'"${w}"'",'$'\n'; done
    WJ=$(printf '%s' "$WJ" | sed '$ s/,$//')
    COV_JSON='{"window": ["'"$W_START"'", "'"$W_END"'"], "warnings": [
'"$WJ"'
  ]}'
    printf 'WARN: %s\n' "${WARNINGS[@]}" >&2
  else
    COV_JSON='{"window": ["'"$W_START"'", "'"$W_END"'"], "warnings": []}'
  fi
fi

# ---- 5. 文件清单（路径/字节/MD5）----
ENTRIES=()
while IFS= read -r f; do
  rel=${f#"$STAGE"/}
  ENTRIES+=('    {"path": "'"${rel}"'", "bytes": '"$(stat -c %s "$f")"', "md5": "'"$(md5sum "$f" | cut -d' ' -f1)"'"}')
done < <(find "$STAGE/log" -type f | sort)
FILES_JSON=""
for i in "${!ENTRIES[@]}"; do
  FILES_JSON+="${ENTRIES[$i]}"
  if [ $((i+1)) -lt ${#ENTRIES[@]} ]; then FILES_JSON+=","; fi
  FILES_JSON+=$'\n'
done

# ---- 6. manifest + tar ----
PKG="kvc_${SCENE}_${HOST}.tar.gz"
MANIFEST="$STAGE/manifest_${ROUND}.json"
cat > "$MANIFEST" <<EOF
{
  "package": "$PKG",
  "scene": "$SCENE",
  "host": "$HOST",
  "side": "$SIDE",
  "round": "$ROUND",
  "collected_at": "$(date '+%F %T')",
  "filter_pattern": "$FILTER_PAT",
  "filter_cmd": "grep -E '$FILTER_PAT' prefill.log > prefill.filtered.log",
  "prefill_orig": $ORIG_JSON,
  "polling": {"offload_watch_interval_s": $OFF_JSON, "diskstats_interval_s": $DS_JSON},
  "coverage": $COV_JSON,
  "files": [
$FILES_JSON  ]
}
EOF

( cd "$STAGE" && tar -czf "$OUTDIR/$PKG" log manifest_*.json ) || die "tar failed"
NFILES=$(find "$STAGE/log" -type f | wc -l)
NBYTES=$(du -sb "$STAGE/log" | cut -f1)
echo "OK: $OUTDIR/$PKG round=$ROUND side=$SIDE files=$NFILES bytes=$NBYTES"
[ ${#WARNINGS[@]} -gt 0 ] && echo "NOTE: coverage warnings recorded in manifest_${ROUND}.json"
exit 0
