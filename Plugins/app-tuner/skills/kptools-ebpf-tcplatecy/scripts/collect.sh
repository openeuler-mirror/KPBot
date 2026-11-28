#!/usr/bin/env bash
# kptools-ebpf-tcplatecy collect.sh — %%title%%（bcc tcpconnlat）
# 退出码: 0 成功; 2 先决缺失; 3 参数错误; 1 采集失败
# timeout 语义（实测固化）：有界工具自然退出；流式工具被 timeout 杀掉（124）为正常
# PYTHONUNBUFFERED=1：python 块缓冲会在 timeout 杀进程时丢输出尾
set -uo pipefail

TOOL="/usr/share/bcc/tools/tcpconnlat"
DURATION=10
PID=""; OUT=""; EXTRA=""

USAGE='用法: collect.sh [-d 秒] [-p PID] [-o 目录]'

while [ $# -gt 0 ]; do
    case "$1" in
        -d) DURATION="$2"; shift 2 ;;
        -p) PID="$2"; shift 2 ;;
        -o) OUT="$2"; shift 2 ;;

        -h|--help) echo "$USAGE"; exit 0 ;;
        *) echo "未知参数: $1" >&2; exit 3 ;;
    esac
done
# fail-closed 数值校验
[[ "$DURATION" =~ ^[1-9][0-9]*$ ]] || { echo "FAIL: -d 须为正整数（秒）: $DURATION" >&2; exit 3; }
[ -z "$PID" ] || [[ "$PID" =~ ^[0-9]+$ ]] || { echo "FAIL: -p 须为数字" >&2; exit 3; }



[ -x "$TOOL" ] || { echo "FAIL: $TOOL 不可用（openEuler: yum install bcc-tools）" >&2; exit 2; }
[ "$(id -u)" -eq 0 ] || echo "WARN: 非 root，探针 attach 可能失败" >&2

TS=$(date +%Y%m%d_%H%M%S)
OUT="${OUT:-./ebpf-tcplatecy-evidence/$TS}"
mkdir -p "$OUT"

PID_ARG=""; [ -n "$PID" ] && PID_ARG="-p $PID"

echo "== ebpf-tcplatecy: 时长=${DURATION}s ${PID:+PID=$PID }=="
# 有界工具 margin=60s 仅作编译慢的保险，正常应自然退出
PYTHONUNBUFFERED=1 timeout $(( DURATION + 60 )) "$TOOL" $EXTRA $PID_ARG "$(( DURATION * 1000 ))" > "$OUT/connlat.txt" 2>&1
RC1=$?
PYTHONUNBUFFERED=1 timeout $(( DURATION + 5 )) /usr/share/bcc/tools/tcpretrans $EXTRA > "$OUT/retrans.txt" 2>&1
RC2=$?
cat "$OUT/connlat.txt" "$OUT/retrans.txt" > "$OUT/raw.txt"
RC=$RC1
{ [ "$RC" -eq 0 ] || [ "$RC" -eq 124 ]; } || RC=$RC2
RC=$?
if [ "$RC" -ne 0 ] && [ "$RC" -ne 124 ]; then
    echo "FAIL: tcpconnlat 异常退出（rc=$RC），检查参数与权限" >&2; tail -5 "$OUT/raw.txt" >&2; exit 1
fi
[ "$RC" -eq 124 ] && echo "NOTICE: timeout 兜底结束（流式工具正常语义，事件已落盘）" >&2
# 空输出 = 窗口内无连接/无重传（合法）


# manifest fail-closed（产物缺失禁止报成功）
python3 - "$OUT" "$DURATION" "$PID" "$RC" <<'PY' || { echo "FAIL: manifest.json 生成失败" >&2; exit 1; }
import json, sys, os, glob
out, dur, pid, rc = sys.argv[1:5]
manifest = {
    "skill": "kptools-ebpf-tcplatecy", "tool": "tcpconnlat", "duration_s": int(dur),
    "pid": int(pid) if pid else None, "tool_rc": int(rc),
    "timeout_bounded": int(rc) == 124,
    "raw_lines": sum(1 for _ in open(os.path.join(out, "raw.txt"), errors="ignore")),
    "artifacts": sorted(os.path.basename(p) for p in glob.glob(os.path.join(out, "*")) if os.path.isfile(p)),
}
json.dump(manifest, open(os.path.join(out, "manifest.json"), "w"), indent=2, ensure_ascii=False)
PY
[ -s "$OUT/manifest.json" ] || { echo "FAIL: manifest.json 缺失或为空" >&2; exit 1; }

echo "== 完成: $OUT =="
echo "原始输出: $OUT/raw.txt（建连+重传行）"
exit 0
