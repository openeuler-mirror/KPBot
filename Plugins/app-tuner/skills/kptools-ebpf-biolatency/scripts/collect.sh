#!/usr/bin/env bash
# kptools-ebpf-biolatency collect.sh — 块层 IO 延迟直方图（bcc biolatency）
# 退出码: 0 成功; 2 先决缺失; 3 参数错误; 1 采集失败
# timeout 语义（实测固化）：有界工具自然退出；流式工具被 timeout 杀掉（124）为正常
# PYTHONUNBUFFERED=1：python 块缓冲会在 timeout 杀进程时丢输出尾
set -uo pipefail
umask 077  # 产物仅采集账号可读写（exec 参数等可能含敏感信息）

TOOL="/usr/share/bcc/tools/biolatency"
DURATION=5
PID=""; OUT=""; EXTRA=""; QUEUE=""; DISK=""

USAGE='用法: collect.sh [-d 秒] [-o 目录] [--queue] [--disk sda]'

while [ $# -gt 0 ]; do
    case "$1" in
        -d) DURATION="$2"; shift 2 ;;
        -p) PID="$2"; shift 2 ;;
        -o) OUT="$2"; shift 2 ;;
        # 追加式组参（单槽覆盖会让 --queue/--disk 组合静默丢失其中一个）
        --queue) QUEUE="1"; EXTRA="${EXTRA:+$EXTRA }-Q"; shift ;;
        --disk) DISK="$2"; EXTRA="${EXTRA:+$EXTRA }-d $2"; shift 2 ;;
        -h|--help) echo "$USAGE"; exit 0 ;;
        *) echo "未知参数: $1" >&2; exit 3 ;;
    esac
done
# fail-closed 数值校验
[[ "$DURATION" =~ ^[1-9][0-9]*$ ]] || { echo "FAIL: -d 须为正整数（秒）: $DURATION" >&2; exit 3; }
# 块层 IO 延迟无进程作用域（bcc biolatency 无 PID 过滤选项）：
# 传入 -p 会把全机数据打上目标 PID 标签（provenance 失真），fail-closed 拒绝
[ -z "$PID" ] || { echo "FAIL: biolatency 不支持 -p（块层无进程作用域，全机数据会被误标为该 PID）——按设备过滤请用 --disk <dev>" >&2; exit 3; }



[ -x "$TOOL" ] || { echo "FAIL: $TOOL 不可用（openEuler: yum install bcc-tools）" >&2; exit 2; }
[ "$(id -u)" -eq 0 ] || echo "WARN: 非 root，探针 attach 可能失败" >&2

TS=$(date +%Y%m%d_%H%M%S)_$$
OUT="${OUT:-./ebpf-biolatency-evidence/$TS}"
# 独占创建：目录已存在（同秒碰撞或复用 -o 重试）即报错，避免截断既有证据
[ ! -e "$OUT" ] || { echo "FAIL: 输出目录已存在（复用会截断既有证据）: $OUT" >&2; exit 3; }
mkdir -m 700 "$OUT"

PID_ARG=""

echo "== ebpf-biolatency: 时长=${DURATION}s ${PID:+PID=$PID }=="
# 有界工具 margin=60s 仅作编译慢的保险，正常应自然退出
PYTHONUNBUFFERED=1 timeout $(( DURATION + 60 )) "$TOOL" $EXTRA $PID_ARG "$DURATION" 1 > "$OUT/raw.txt" 2>&1  # interval+count 型（count=1 有界）
RC=$?
# 有界工具（biolatency 为 duration/interval 型）应自然退出：124 = 未完成（编译慢或异常），不得计为成功
if [ "$RC" -eq 124 ]; then
    echo "FAIL: biolatency 未在窗口内自然退出（timeout 兜底，可能未完成采集）——重试或加大超时" >&2; exit 1
fi
if [ "$RC" -ne 0 ]; then
    echo "FAIL: biolatency 异常退出（rc=$RC），检查参数与权限" >&2; tail -5 "$OUT/raw.txt" >&2; exit 1
fi
LINES=$(wc -l < "$OUT/raw.txt" 2>/dev/null || echo 0)
[ "$LINES" -gt 0 ] || { echo "FAIL: 输出为空（观测窗口无数据或探针未命中）" >&2; exit 1; }
# 磁盘类型基线（延迟判读对照组：HDD/SSD/NVMe 量级不同）
{
  echo "# device type rotational hw_sector_size"
  for d in /sys/block/nvme* /sys/block/sd* /sys/block/vd* /sys/block/xvd*; do
    [ -d "$d/queue" ] || continue
    printf '%s %s %s\n' "$(basename "$d")" \
      "$(cat "$d/queue/rotational" 2>/dev/null || echo '?')" \
      "$(cat "$d/queue/hw_sector_size" 2>/dev/null || echo '?')"
  done
} > "$OUT/disktype.txt"

# manifest fail-closed（产物缺失禁止报成功）
python3 - "$OUT" "$DURATION" "$PID" "$RC" "$EXTRA" "$DISK" "$QUEUE" <<'PY' || { echo "FAIL: manifest.json 生成失败" >&2; exit 1; }
import json, sys, os, glob
out, dur, pid, rc, tool_args, disk, queue = sys.argv[1:8]
manifest = {
    "skill": "kptools-ebpf-biolatency", "tool": "biolatency", "duration_s": int(dur),
    "pid": int(pid) if pid else None, "tool_rc": int(rc),
    "queued": queue == "1", "disk": disk if disk else None, "tool_args": tool_args,
    "timeout_bounded": int(rc) == 124,
    "raw_lines": sum(1 for _ in open(os.path.join(out, "raw.txt"), errors="ignore")),
    "artifacts": sorted(os.path.basename(p) for p in glob.glob(os.path.join(out, "*")) if os.path.isfile(p)),
}
json.dump(manifest, open(os.path.join(out, "manifest.json"), "w"), indent=2, ensure_ascii=False)
PY
[ -s "$OUT/manifest.json" ] || { echo "FAIL: manifest.json 缺失或为空" >&2; exit 1; }

echo "== 完成: $OUT =="
echo "原始输出: $OUT/raw.txt（直方图）"
exit 0
