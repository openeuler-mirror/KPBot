#!/usr/bin/env bash
# kptools-ebpf-execsnoop collect.sh — 短命进程追踪（bcc execsnoop）
# 退出码: 0 成功; 2 先决缺失; 3 参数错误; 1 采集失败
# timeout 语义（实测固化）：有界工具自然退出；流式工具被 timeout 杀掉（124）为正常
# PYTHONUNBUFFERED=1：python 块缓冲会在 timeout 杀进程时丢输出尾
set -uo pipefail
umask 077  # 产物仅采集账号可读写（exec 参数等可能含敏感信息）

TOOL="/usr/share/bcc/tools/execsnoop"
DURATION=10
OUT=""; EXTRA=""; PARENT_PID=""; FAILS=""

USAGE='用法: collect.sh [-d 秒] [--ppid PARENT_PID] [--name NAME] [--fails] [-o 目录]'

while [ $# -gt 0 ]; do
    case "$1" in
        -d) DURATION="$2"; shift 2 ;;
        # 追加式组参（单槽覆盖会让组合选项静默丢失，评审确认的失真回执根因）
        --ppid) PARENT_PID="$2"; EXTRA="${EXTRA:+$EXTRA }-P $2"; shift 2 ;;  # bcc execsnoop：-P 为父进程过滤（无 -p 选项）
        --fails) FAILS="1"; EXTRA="${EXTRA:+$EXTRA }-x"; shift ;;
        -o) OUT="$2"; shift 2 ;;
        --name) NAME_FILTER="$2"; EXTRA="${EXTRA:+$EXTRA }-n $2"; shift 2 ;;
        -h|--help) echo "$USAGE"; exit 0 ;;
        *) echo "未知参数: $1" >&2; exit 3 ;;
    esac
done
# fail-closed 数值校验
[[ "$DURATION" =~ ^[1-9][0-9]*$ ]] || { echo "FAIL: -d 须为正整数（秒）: $DURATION" >&2; exit 3; }
[ -z "$PARENT_PID" ] || [[ "$PARENT_PID" =~ ^[0-9]+$ ]] || { echo "FAIL: --ppid 须为数字" >&2; exit 3; }



[ -x "$TOOL" ] || { echo "FAIL: $TOOL 不可用（openEuler: yum install bcc-tools）" >&2; exit 2; }
[ "$(id -u)" -eq 0 ] || echo "WARN: 非 root，探针 attach 可能失败" >&2

TS=$(date +%Y%m%d_%H%M%S)_$$
OUT="${OUT:-./ebpf-execsnoop-evidence/$TS}"
# 独占创建：目录已存在（同秒碰撞或复用 -o 重试）即报错，避免截断既有证据
[ ! -e "$OUT" ] || { echo "FAIL: 输出目录已存在（复用会截断既有证据）: $OUT" >&2; exit 3; }
mkdir -m 700 "$OUT"


echo "== ebpf-execsnoop: 时长=${DURATION}s ${PARENT_PID:+PARENT_PID=$PARENT_PID }${FAILS:+含失败事件 }"
# 流式工具 margin=5s：靠 timeout 有意收束（124 为正常）
PYTHONUNBUFFERED=1 timeout $(( DURATION + 5 )) "$TOOL" $EXTRA > "$OUT/raw.txt" 2>&1  # 无界流式：靠 timeout 收束（父进程过滤经 --ppid → EXTRA=-P）
RC=$?
if [ "$RC" -ne 0 ] && [ "$RC" -ne 124 ]; then
    echo "FAIL: execsnoop 异常退出（rc=$RC），检查参数与权限" >&2; tail -5 "$OUT/raw.txt" >&2; exit 1
fi
[ "$RC" -eq 124 ] && echo "NOTICE: timeout 兜底结束（流式工具正常语义，事件已落盘）" >&2
# 流式工具空输出 = 窗口内无事件（合法）


# manifest fail-closed（产物缺失禁止报成功）
python3 - "$OUT" "$DURATION" "$PARENT_PID" "$FAILS" "$RC" "$EXTRA" <<'PY' || { echo "FAIL: manifest.json 生成失败" >&2; exit 1; }
import json, sys, os, glob
out, dur, ppid, fails, rc, tool_args = sys.argv[1:7]
manifest = {
    "skill": "kptools-ebpf-execsnoop", "tool": "execsnoop", "duration_s": int(dur),
    "ppid": int(ppid) if ppid else None, "fails_included": bool(fails), "tool_rc": int(rc),
    "tool_args": tool_args,
    "timeout_bounded": int(rc) == 124,
    "raw_lines": sum(1 for _ in open(os.path.join(out, "raw.txt"), errors="ignore")),
    "artifacts": sorted(os.path.basename(p) for p in glob.glob(os.path.join(out, "*")) if os.path.isfile(p)),
}
json.dump(manifest, open(os.path.join(out, "manifest.json"), "w"), indent=2, ensure_ascii=False)
PY
[ -s "$OUT/manifest.json" ] || { echo "FAIL: manifest.json 缺失或为空" >&2; exit 1; }

echo "== 完成: $OUT =="
echo "原始输出: $OUT/raw.txt（计数榜/事件行）"
exit 0
