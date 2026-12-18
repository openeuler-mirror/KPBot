#!/bin/bash
# ZipNN 多轮复测与波动汇总（可选：两版本交错 ABBA A/B）。
#
# 单配置模式（N 轮重复，输出 min/median/max 与离散度）：
#   bash loop_bench.sh -r 5 -- --data kv_e4m3.pt --cpu 0 --threads 1
#
# A/B 模式（两个源码树交错运行，ABBA 平衡顺序，输出配对比值中位数）：
#   bash loop_bench.sh -r 4 -o ab_results \
#       --variant base:/path/to/zipnn-baseline \
#       --variant opt:/path/to/zipnn-optimized \
#       -- --data kv_e4m3.pt --cpu 0 --threads 1
#   每个 variant 的 PATH 值会被前置到 PYTHONPATH，使 import zipnn 解析到该树；
#   两树必须各自已构建 zipnn_core。脚本从**计时进程自己写出的 JSON** 里读取
#   env.zipnn 与 env.zipnn_core 两个模块路径并校验都落在该树下——只检查 zipnn
#   包装层不够，两棵树共用同一个已安装 zipnn_core 时 A/B 比的是同一份 C 扩展。
#
# 硬门禁：任一轮无损校验失败（lossless=False）→ 退出码 1，且该轮不参与
# 配对比值与 min/median/max 汇总。lossless 缺失/为 null（--no-verify 或
# --scenario compress）单独报"未校验"，不等同于通过。
#
# 选项：
#   -r N          轮数（默认 3）
#   -o DIR        输出目录（默认 ./loop_results）
#   -s DIR        被测 skill 目录（默认：本脚本所在 skill 根）
#   --variant L:P 变体标签与源码树（只接受 0 个或 2 个）
#   --            其后原样传给 bench_zipnn.py
#
# 退出码：0 = 全部轮次成功且无损；1 = 有轮次失败/无损失败/变体加载不符；2 = 参数错误。

set -u

ROUNDS=3
OUT="./loop_results"
CASE_DIR="$(cd "$(dirname "$0")" && pwd)"
SKILL_DIR="$(cd "$CASE_DIR/.." && pwd)"
BENCH="$SKILL_DIR/scripts/bench_zipnn.py"
declare -a VAR_LABELS=() VAR_PATHS=()

while [ $# -gt 0 ]; do
    case "$1" in
        -r) ROUNDS="${2:?-r 需要轮数}"; shift 2 ;;
        -o) OUT="${2:?-o 需要目录}"; shift 2 ;;
        -s) SKILL_DIR="${2:?-s 需要目录}"; BENCH="$SKILL_DIR/scripts/bench_zipnn.py"; shift 2 ;;
        --variant)
            spec="${2:?--variant 需要 LABEL:PATH}"
            VAR_LABELS+=("${spec%%:*}")
            VAR_PATHS+=("${spec#*:}")
            shift 2 ;;
        --) shift; break ;;
        -h|--help) sed -n '2,30p' "$0"; exit 0 ;;
        *) echo "[loop_bench] ERROR: 未知选项 $1（ bench_zipnn.py 参数请放在 -- 之后）" >&2; exit 2 ;;
    esac
done
BENCH_ARGS=("$@")

[ -f "$BENCH" ] || { echo "[loop_bench] ERROR: 找不到 $BENCH" >&2; exit 2; }
case "$ROUNDS" in (*[!0-9]*|'') echo "[loop_bench] ERROR: -r 需为正整数" >&2; exit 2 ;; esac
[ "$ROUNDS" -ge 1 ] || { echo "[loop_bench] ERROR: -r 需 >= 1" >&2; exit 2; }

# 变体个数只接受 0（单配置）或 2（A/B）。此前 >=3 个会静默降级为单配置、
# 变体树从未被测量而退出码仍为 0，是 A/B 假阴性的漏口。
NVAR="${#VAR_LABELS[@]}"
if [ "$NVAR" -ne 0 ] && [ "$NVAR" -ne 2 ]; then
    echo "[loop_bench] ERROR: --variant 只接受 0 个（单配置）或 2 个（A/B），收到 $NVAR 个。" >&2
    echo "[loop_bench]        多变体请两两分别运行，不要指望脚本静默丢弃多余的变体。" >&2
    exit 2
fi
if [ "$NVAR" -gt 0 ]; then
    for p in "${VAR_PATHS[@]}"; do
        [ -n "$p" ] && [ -d "$p" ] || { echo "[loop_bench] ERROR: variant 源码树不存在：$p" >&2; exit 2; }
    done
fi

mkdir -p "$OUT"
AB=0; [ "$NVAR" -eq 2 ] && AB=1
# 本次运行实际写出的 tag 清单：汇总只读这些文件，避免复用 -o 目录时
# 通配符读入上一次运行遗留的轮次（会改变中位数并把旧文件当成本轮成功）
MANIFEST="$OUT/.this_run_tags"
: > "$MANIFEST"

echo "=== loop_bench: rounds=$ROUNDS out=$OUT ab=$AB ==="
echo "    bench args: ${BENCH_ARGS[*]:-<none>}"

rc_total=0

# 从计时进程写出的 JSON 里校验 zipnn 与 zipnn_core 的实际来源
check_provenance() {  # <tag> <label> <tree>
    local tag="$1" label="$2" tree="$3"
    python3 - "$OUT/${tag}.json" "$label" "$tree" <<'PYEOF'
import json, os, sys
path, label, tree = sys.argv[1], sys.argv[2], os.path.abspath(sys.argv[3])
try:
    env = json.load(open(path)).get("env", {})
except (OSError, ValueError) as exc:
    print(f"[loop_bench] WARN: variant={label} 无法读取模块来源（{exc}）", file=sys.stderr)
    sys.exit(1)
bad = []
for mod in ("zipnn", "zipnn_core"):
    p = env.get(mod)
    if not p:
        bad.append(f"{mod}={env.get(mod + '_import_error', '<未记录>')}")
    elif not os.path.abspath(p).startswith(tree + os.sep) and os.path.abspath(p) != tree:
        bad.append(f"{mod}={p}")
if bad:
    print(f"[loop_bench] WARN: variant={label} 计时进程实际加载 " + "; ".join(bad)
          + f"，不在 {tree} 下 → A/B 无效（两棵树可能共用同一份 C 扩展）", file=sys.stderr)
    sys.exit(1)
print(f"    loaded: zipnn={env.get('zipnn')}")
print(f"            zipnn_core={env.get('zipnn_core')}")
sys.exit(0)
PYEOF
}

for i in $(seq 1 "$ROUNDS"); do
    if [ "$AB" -eq 0 ]; then
        order=("0")
    else
        # ABBA：奇数轮 A B，偶数轮 B A，平衡顺序效应
        if [ $((i % 2)) -eq 1 ]; then order=("0" "1"); else order=("1" "0"); fi
    fi
    for v in "${order[@]}"; do
        if [ "$AB" -eq 1 ]; then
            label="${VAR_LABELS[$v]}"; tree="${VAR_PATHS[$v]}"
            tag="round${i}_${label}"
            echo "--- round $i/$ROUNDS variant=$label tree=$tree $(date +%T) ---"
            PYTHONPATH="$tree${PYTHONPATH:+:$PYTHONPATH}" \
                python3 "$BENCH" "${BENCH_ARGS[@]}" --tag "$tag" \
                --json "$OUT/${tag}.json" 2>&1 | tee "$OUT/${tag}.log" \
                | grep -E "ratio|compress |decompress avg|spread|lossless|WARN|ERROR"
            bench_rc=${PIPESTATUS[0]}
            check_provenance "$tag" "$label" "$tree" | tee -a "$OUT/${tag}.log"
            [ "${PIPESTATUS[0]}" -eq 0 ] || rc_total=1
        else
            tag="round${i}"
            echo "--- round $i/$ROUNDS $(date +%T) ---"
            python3 "$BENCH" "${BENCH_ARGS[@]}" --tag "$tag" \
                --json "$OUT/${tag}.json" 2>&1 | tee "$OUT/${tag}.log" \
                | grep -E "ratio|compress |decompress avg|spread|lossless|WARN|ERROR"
            bench_rc=${PIPESTATUS[0]}
        fi
        # bench_zipnn.py 的退出码必须透出：无损失败时它会先写 JSON 再 die(1)，
        # 只看"JSON 是否存在"会把失败轮次当成功
        if [ "$bench_rc" -ne 0 ]; then
            echo "[loop_bench] FAIL: round $i ($tag) bench_zipnn 退出码 $bench_rc" >&2
            rc_total=1
        fi
        if [ -s "$OUT/${tag}.json" ]; then
            echo "$tag" >> "$MANIFEST"
        else
            echo "[loop_bench] FAIL: round $i ($tag) 无结果 JSON" >&2
            rc_total=1
        fi
    done
done

echo
echo "=== 汇总（$ROUNDS 轮，仅本次运行写出的结果）==="
python3 - "$MANIFEST" "$OUT" "$ROUNDS" "$AB" "${VAR_LABELS[@]:-}" <<'PYEOF'
import json
import os
import statistics
import sys

manifest, out, rounds, ab = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4] == "1"
labels = [x for x in sys.argv[5:] if x]

tags = []
try:
    with open(manifest) as fh:
        tags = [line.strip() for line in fh if line.strip()]
except OSError:
    pass
if not tags:
    print("  本次运行没有任何成功写出的结果")
    sys.exit(1)

loaded = {}
for tag in tags:
    path = os.path.join(out, f"{tag}.json")
    try:
        with open(path) as fh:
            loaded[tag] = json.load(fh)
    except (OSError, ValueError) as exc:
        print(f"  WARN: 无法解析 {path}: {exc}")


def lossless_state(rows):
    """返回 (hard_fail_tags, unverified_tags)：区分 False（校验失败）与
    None/缺失（未校验，例如 --no-verify 或 --scenario compress）。"""
    failed, unverified = [], []
    for tag, r in rows:
        val = r.get("lossless", None)
        if val is False:
            failed.append(tag)
        elif val is not True:
            unverified.append(tag)
    return failed, unverified


def summarize(rows, name):
    if not rows:
        print(f"  {name}: 无数据")
        return None
    failed, unverified = lossless_state(rows)
    if failed:
        print(f"  [{name}] 无损校验失败轮次：{failed} —— 吞吐数字无意义，已排除出汇总")
    if unverified:
        print(f"  [{name}] 未做无损校验的轮次：{unverified}（--no-verify 或仅压缩场景）")
    good = [(t, r) for t, r in rows if t not in failed]
    if not good:
        print(f"  [{name}] 无可用轮次")
        return {"failed": failed}
    c = [r["compress_mb_s"] for _, r in good if r.get("compress_mb_s")]
    d = [r["decompress_mb_s_median"] for _, r in good if r.get("decompress_mb_s_median")]
    ratios = {r.get("ratio") for _, r in good if r.get("ratio")}
    print(f"  [{name}] n={len(good)}/{len(rows)} ratio={sorted(ratios)}")
    stats = {}
    for metric, vals in (("compress", c), ("decompress", d)):
        if vals:
            med = statistics.median(vals)
            spread = (max(vals) - min(vals)) / med * 100
            stats[metric] = med
            print(f"    {metric:<11} min={min(vals):8.2f}  median={med:8.2f}  "
                  f"max={max(vals):8.2f}  MB/s  spread={spread:5.2f}%")
    if len(ratios) > 1:
        print("    WARN: 压缩率在轮次间不一致 —— 无损库的压缩率应完全确定，"
              "先查实现是否有非确定路径或数据是否被改动")
    stats["failed"] = failed
    return stats


if not ab:
    rows = [(t, loaded[t]) for t in tags if t in loaded]
    res = summarize(rows, "all rounds")
    sys.exit(1 if (res is None or res.get("failed")) else 0)

per = {}
for label in labels:
    rows = [(t, loaded[t]) for t in tags if t in loaded and t.endswith(f"_{label}")]
    per[label] = summarize(rows, label)

exit_code = 0
if len(per) == 2 and all(per.values()):
    a, b = labels
    if per[a].get("failed") or per[b].get("failed"):
        exit_code = 1
    skip = set(per[a].get("failed", [])) | set(per[b].get("failed", []))
    paired = []
    for i in range(1, rounds + 1):
        ta, tb = f"round{i}_{a}", f"round{i}_{b}"
        if ta in skip or tb in skip or ta not in loaded or tb not in loaded:
            continue
        ra, rb = loaded[ta], loaded[tb]
        if ra.get("decompress_mb_s_median") and rb.get("decompress_mb_s_median"):
            paired.append(rb["decompress_mb_s_median"] / ra["decompress_mb_s_median"])
    if paired:
        print(f"\n  配对比值（{b} / {a}，解压 median，n={len(paired)}，已排除无损失败轮次）: "
              f"median={statistics.median(paired):.4f}  min={min(paired):.4f}  max={max(paired):.4f}")
        print("  判读：配对比值中位数才是收益口径；两侧 median 直接相除会混入轮次间漂移。")
    else:
        print("\n  WARN: 无可配对轮次，无法给出配比收益")
        exit_code = 1
else:
    exit_code = 1
sys.exit(exit_code)
PYEOF
py_rc=$?

[ "$rc_total" -eq 0 ] && [ "$py_rc" -eq 0 ] || rc_total=1
echo "[loop_bench] result dir: $OUT (本次运行 tag 清单: $MANIFEST)"
exit "$rc_total"
