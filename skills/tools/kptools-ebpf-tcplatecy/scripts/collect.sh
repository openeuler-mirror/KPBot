#!/usr/bin/env bash
# kptools-ebpf-tcplatecy collect.sh — TCP 建连延迟与重传（bcc tcpconnlat）
# 退出码: 0 成功; 2 先决缺失; 3 参数错误; 1 采集失败
# timeout 语义（实测固化）：有界工具自然退出；流式工具被 timeout 杀掉（124）为正常
# PYTHONUNBUFFERED=1：python 块缓冲会在 timeout 杀进程时丢输出尾
set -uo pipefail
umask 077  # 产物仅采集账号可读写（exec 参数等可能含敏感信息）

TOOL="/usr/share/bcc/tools/tcpconnlat"
DURATION=10
MINLAT=0
OUT=""; EXTRA=""

USAGE='用法: collect.sh [-d 秒] [--min-latency-ms N] [-o 目录]'

while [ $# -gt 0 ]; do
    case "$1" in
        -d) DURATION="$2"; shift 2 ;;
        --min-latency-ms) MINLAT="$2"; shift 2 ;;
        -o) OUT="$2"; shift 2 ;;
        # tcpretrans 不支持 PID 过滤（bcc 0.31 仅 -s/-l/-c/-4/-6）：-p 会让重传侧仍为全机
        # 数据、与建连数据共用 PID 标签造成归因失真，fail-closed 拒绝
        -p) echo "FAIL: tcplatecy 不支持 -p（tcpretrans 无 PID 过滤，全机重传会被误标为该 PID）" >&2; exit 3 ;;

        -h|--help) echo "$USAGE"; exit 0 ;;
        *) echo "未知参数: $1" >&2; exit 3 ;;
    esac
done
# fail-closed 数值校验
[[ "$DURATION" =~ ^[1-9][0-9]*$ ]] || { echo "FAIL: -d 须为正整数（秒）: $DURATION" >&2; exit 3; }
[[ "$MINLAT" =~ ^[0-9]+$ ]] || { echo "FAIL: --min-latency-ms 须为非负整数: $MINLAT" >&2; exit 3; }


[ -x "$TOOL" ] || { echo "FAIL: $TOOL 不可用（openEuler: yum install bcc-tools）" >&2; exit 2; }
[ -x /usr/share/bcc/tools/tcpretrans ] || { echo "FAIL: /usr/share/bcc/tools/tcpretrans 不可用" >&2; exit 2; }
[ "$(id -u)" -eq 0 ] || echo "WARN: 非 root，探针 attach 可能失败" >&2

TS=$(date +%Y%m%d_%H%M%S)_$$
OUT="${OUT:-./ebpf-tcplatecy-evidence/$TS}"
# 独占创建：目录已存在（同秒碰撞或复用 -o 重试）即报错，避免截断既有证据
[ ! -e "$OUT" ] || { echo "FAIL: 输出目录已存在（复用会截断既有证据）: $OUT" >&2; exit 3; }
mkdir -m 700 "$OUT"

# bcc 0.31 陷阱（实测）：tcpconnlat 位置参数是「最小建连延迟阈值（ms）」而非运行时长——
# 误传时长会把低于阈值的建连全部滤掉。阈值经 --min-latency-ms 显式传递（0 = 不过滤），
# 两个工具均为无界流式，同一时间窗口并行采集、靠 timeout 收束（124 = 正常）
CONNLAT_ARGS=""
[ "$MINLAT" -gt 0 ] && CONNLAT_ARGS="$MINLAT"

echo "== ebpf-tcplatecy: 时长=${DURATION}s ${MINLAT:+阈值=${MINLAT}ms }（建连与重传同窗口并行）=="
PYTHONUNBUFFERED=1 timeout $(( DURATION + 10 )) "$TOOL" $CONNLAT_ARGS > "$OUT/connlat.txt" 2>&1 &
P1=$!
PYTHONUNBUFFERED=1 timeout $(( DURATION + 10 )) /usr/share/bcc/tools/tcpretrans > "$OUT/retrans.txt" 2>&1 &
P2=$!
wait "$P1"; RC1=$?
wait "$P2"; RC2=$?
cat "$OUT/connlat.txt" "$OUT/retrans.txt" > "$OUT/raw.txt"
# 双工具退出码分别检查（流式语义：124 = timeout 正常收束，数据已落盘）
for r in "$RC1" "$RC2"; do
    if [ "$r" -ne 0 ] && [ "$r" -ne 124 ]; then
        echo "FAIL: 采集工具异常退出（connlat_rc=$RC1, retrans_rc=$RC2），检查参数与权限" >&2
        tail -5 "$OUT/raw.txt" >&2; exit 1
    fi
done
{ [ "$RC1" -eq 124 ] || [ "$RC2" -eq 124 ]; } && echo "NOTICE: timeout 收束（流式语义，数据已落盘：connlat_rc=$RC1, retrans_rc=$RC2）" >&2
# 空输出 = 窗口内无连接/无重传（合法）


# manifest fail-closed（产物缺失禁止报成功）
python3 - "$OUT" "$DURATION" "$MINLAT" "$RC1" "$RC2" <<'PY' || { echo "FAIL: manifest.json 生成失败" >&2; exit 1; }
import json, sys, os, glob
out, dur, minlat, rc1, rc2 = sys.argv[1:6]
manifest = {
    "skill": "kptools-ebpf-tcplatecy", "tools": ["tcpconnlat", "tcpretrans"],
    "duration_s": int(dur), "min_latency_ms": int(minlat),
    "connlat_rc": int(rc1), "retrans_rc": int(rc2),
    "timeout_bounded": int(rc1) == 124 or int(rc2) == 124,
    "raw_lines": sum(1 for _ in open(os.path.join(out, "raw.txt"), errors="ignore")),
    "artifacts": sorted(os.path.basename(p) for p in glob.glob(os.path.join(out, "*")) if os.path.isfile(p)),
}
json.dump(manifest, open(os.path.join(out, "manifest.json"), "w"), indent=2, ensure_ascii=False)
PY
[ -s "$OUT/manifest.json" ] || { echo "FAIL: manifest.json 缺失或为空" >&2; exit 1; }

echo "== 完成: $OUT =="
echo "原始输出: $OUT/raw.txt（建连+重传行）"
exit 0
