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
# 过滤模式默认 'TTFT_KVXFER|TTFT_DEBUG|TTFT.*BREAKDOWN|Delaying free|\[KVC\]'——
# 单 grep 'TTFT_' 会丢 Delaying free 这类 vLLM 原生行；\[KVC\] 保留下游
# kptools-kvc-structure-analyzer v0 契约的五类 [KVC][...] 结构打点行（检视意见：
# 此前与 [KVC] 标记零交集，过滤件会饿死下游结构分析）。可用环境变量 KVC_FILTER_PAT 覆盖
set -uo pipefail

SCENE=${1:?usage: collect_pack.sh <scene> <host_tag> <P|D> <stage_dir> [round] [out_dir]}
HOST=${2:?host_tag missing}
SIDE=${3:?side missing: P or D}
STAGE=${4:?stage_dir missing}
ROUND=${5:-r1}
OUTDIR=${6:-$(dirname "$STAGE")}
FILTER_PAT=${KVC_FILTER_PAT:-'TTFT_KVXFER|TTFT_DEBUG|TTFT.*BREAKDOWN|Delaying free|\[KVC\]'}

die() { echo "ERROR: $1" >&2; exit "${2:-3}"; }

# JSON 字符串转义（P3 检视意见）：KVC_FILTER_PAT 可为含反斜杠/双引号的合法
# grep 表达式，直接拼入 manifest 会破坏 JSON——动态字段一律先转义再写入
json_escape() { local s=$1; s=${s//\\/\\\\}; s=${s//\"/\\\"}; printf '%s' "$s"; }

# 复制并核验（P3 检视意见）：前置大小检查通过但复制失败（不可读/目标失败）时
# 不得继续——否则 tar 归档剩余文件仍报 OK，交付包缺必收件
cpv() {
  local src=$1 dst=$2
  cp "$src" "$dst" || die "copy failed: $src -> $dst（源不可读/磁盘满？）"
  if [ -d "$dst" ]; then dst="$dst/$(basename "$src")"; fi
  [ -s "$dst" ] || die "copied file empty: $dst"
}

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
# 必需轮询须含有效采样行（P3 检视意见）：只写表头就退出的文件过得了非空检查，
# 但没有采样行——覆盖检查无意义，按缺类硬失败
NO_SAMPLE=()
for f in "$STAGE/offload_watch.log" "${DISKSTATS[@]}"; do
  n=$(grep -vc '^#' "$f" 2>/dev/null || true)
  [ "${n:-0}" -gt 0 ] || NO_SAMPLE+=("$(basename "$f")")
done
[ ${#NO_SAMPLE[@]} -eq 0 ] || die "poll logs without sample lines:${NO_SAMPLE[*]}（只写表头，无任何采样行）"

# ---- 2. 组装 log/<轮次>/<类别>/（目录按侧别建，不建空目录）----
LOGROOT="$STAGE/log/$ROUND"
mkdir -p "$LOGROOT/offload" "$LOGROOT/diskstats"
if [ "$SIDE" = "P" ]; then
  mkdir -p "$LOGROOT/prefill" "$LOGROOT/master"
else
  mkdir -p "$LOGROOT/decode"
fi
# roce/ 仅在有 CSV 时建（P3 检视意见：不向包里塞固定的空目录）
shopt -s nullglob
ROCES=("$STAGE"/roce_*.csv)
shopt -u nullglob
[ ${#ROCES[@]} -gt 0 ] && mkdir -p "$LOGROOT/roce"

ORIG_JSON=null
if [ "$SIDE" = "P" ]; then
  if ! grep -E "$FILTER_PAT" "$STAGE/prefill.log" > "$LOGROOT/prefill/prefill.filtered.log"; then
    die "filter matched nothing in prefill.log (pattern: $FILTER_PAT) — 打点可能未生效"
  fi
  [ -s "$LOGROOT/prefill/prefill.filtered.log" ] || die "prefill.filtered.log empty after filter"
  # 工具失败判空（检视意见：md5sum/stat 失败→manifest 出现空值→非法 JSON 但 rc=0）
  OMD5=$(md5sum "$STAGE/prefill.log" | cut -d' ' -f1)
  OBYTES=$(stat -c %s "$STAGE/prefill.log")
  [ -n "$OMD5" ] || die "md5sum failed on prefill.log（prefill_orig 哈希缺失）"
  [ -n "$OBYTES" ] || die "stat failed on prefill.log（prefill_orig 字节数缺失）"
  ORIG_JSON='{"path": "prefill.log", "bytes": '"$OBYTES"', "md5": "'"$OMD5"'"}'
  cpv "$STAGE/mooncake_master.log" "$LOGROOT/master/mooncake_master.log"
else
  cpv "$STAGE/decode.log" "$LOGROOT/decode/decode.log"
fi
cpv "$STAGE/offload_watch.log" "$LOGROOT/offload/offload_watch.log"
for f in "${DISKSTATS[@]}"; do cpv "$f" "$LOGROOT/diskstats/"; done
for f in "${ROCES[@]}"; do cpv "$f" "$LOGROOT/roce/"; done

# 打包前核对：期望文件必须真实落位（复制核验的兜底，缺任一即硬失败）
EXPECT_FILES=("$LOGROOT/offload/offload_watch.log")
[ "$SIDE" = "P" ] && EXPECT_FILES+=("$LOGROOT/prefill/prefill.filtered.log" "$LOGROOT/master/mooncake_master.log")
[ "$SIDE" = "D" ] && EXPECT_FILES+=("$LOGROOT/decode/decode.log")
for f in "${DISKSTATS[@]}"; do EXPECT_FILES+=("$LOGROOT/diskstats/$(basename "$f")"); done
for f in "${EXPECT_FILES[@]}"; do
  [ -s "$f" ] || die "archive incomplete before tar: $f missing/empty"
done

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
    for w in "${WARNINGS[@]}"; do WJ+='    "'"$(json_escape "$w")"'",'$'\n'; done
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
  rel_json=$(json_escape "$rel")
  bytes=$(stat -c %s "$f" 2>/dev/null) || true
  md5=$(md5sum "$f" 2>/dev/null | cut -d' ' -f1)
  # 工具失败判空（检视意见：任一条目缺值都会让 manifest 非法，必须 fail-closed）
  [ -n "$bytes" ] || die "stat failed: $f（manifest 条目缺 bytes，不产包）"
  [ -n "$md5" ] || die "md5sum failed: $f（manifest 条目缺 md5，不产包）"
  ENTRIES+=('    {"path": "'"$rel_json"'", "bytes": '"$bytes"', "md5": "'"$md5"'"}')
done < <(find "$STAGE/log" -type f | sort)
FILES_JSON=""
for i in "${!ENTRIES[@]}"; do
  FILES_JSON+="${ENTRIES[$i]}"
  if [ $((i+1)) -lt ${#ENTRIES[@]} ]; then FILES_JSON+=","; fi
  FILES_JSON+=$'\n'
done

# ---- 6. manifest + tar ----
# 动态字段全部经 json_escape 后写入（含反斜杠/双引号的合法 grep 表达式不得破坏 JSON）
SCENE_JSON=$(json_escape "$SCENE")
HOST_JSON=$(json_escape "$HOST")
ROUND_JSON=$(json_escape "$ROUND")
FILTER_PAT_JSON=$(json_escape "$FILTER_PAT")
FILTER_CMD_JSON=$(json_escape "grep -E '$FILTER_PAT' prefill.log > prefill.filtered.log")
PKG="kvc_${SCENE}_${HOST}.tar.gz"
MANIFEST="$STAGE/manifest_${ROUND}.json"
cat > "$MANIFEST" <<EOF
{
  "package": "$PKG",
  "scene": "$SCENE_JSON",
  "host": "$HOST_JSON",
  "side": "$SIDE",
  "round": "$ROUND_JSON",
  "collected_at": "$(date '+%F %T')",
  "filter_pattern": "$FILTER_PAT_JSON",
  "filter_cmd": "$FILTER_CMD_JSON",
  "prefill_orig": $ORIG_JSON,
  "polling": {"offload_watch_interval_s": $OFF_JSON, "diskstats_interval_s": $DS_JSON},
  "coverage": $COV_JSON,
  "files": [
$FILES_JSON  ]
}
EOF

# 生成归档前验证 manifest 可解析（P3 检视意见：转义或拼接失败必须挡在打包前）；
# python 探活后再用——Windows 商店 stub 会通过 command -v 却无法执行
if command -v python >/dev/null 2>&1 && python -c "pass" >/dev/null 2>&1; then VALIDATE_PY=python
elif command -v python3 >/dev/null 2>&1 && python3 -c "pass" >/dev/null 2>&1; then VALIDATE_PY=python3
else VALIDATE_PY=""
fi
if [ -n "$VALIDATE_PY" ]; then
  "$VALIDATE_PY" -m json.tool "$MANIFEST" >/dev/null 2>&1 \
    || die "manifest JSON invalid: $MANIFEST（动态字段转义失败，已阻止打包）"
else
  echo "WARN: python 不可用，跳过 manifest JSON 验证" >&2
fi

( cd "$STAGE" && tar -czf "$OUTDIR/$PKG" log manifest_*.json ) || die "tar failed"
NFILES=$(find "$STAGE/log" -type f | wc -l)
NBYTES=$(du -sb "$STAGE/log" | cut -f1)
echo "OK: $OUTDIR/$PKG round=$ROUND side=$SIDE files=$NFILES bytes=$NBYTES"
[ ${#WARNINGS[@]} -gt 0 ] && echo "NOTE: coverage warnings recorded in manifest_${ROUND}.json"
exit 0
