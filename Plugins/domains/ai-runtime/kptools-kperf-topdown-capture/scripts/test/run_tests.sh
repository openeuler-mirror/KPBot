#!/usr/bin/env bash
# run_tests.sh —— parse_vllm_topdown / gap_analyze 的纯离线回归用例
# 不依赖 kperf / PMU / 硬件，只校验可离线判定的逻辑：
#   pct nearest-rank 分位、TopDown L1 公式与缺事件/零分母分支、
#   session 跨批次过滤、num_tokens 分组、CSV 行数与字段。
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
SCRIPTS=$(dirname "$HERE")
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

# ---- 1. 纯函数单测 ----------------------------------------------------
python3 - "$SCRIPTS" <<'PY'
import importlib.util
import os
import sys

scripts = sys.argv[1]


def load_mod(name):
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(scripts, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


parse = load_mod("parse_vllm_topdown")
gap = load_mod("gap_analyze")

# nearest-rank：ceil(p/100*n)-1
vals = list(range(1, 11))            # 1..10
assert parse.pct(vals, 50) == 5, parse.pct(vals, 50)   # ceil(5)-1=4 -> 5
assert parse.pct(vals, 90) == 9, parse.pct(vals, 90)   # ceil(9)-1=8 -> 9
assert parse.pct([], 50) == 0.0
assert gap.pct(vals, 50) == 5
assert gap.pct(vals, 90) == 9

# TopDown L1：denom = 8*cycles
c = {"r0011": 100, "r0008": 800, "r1f21": 100, "r001b": 850}
l1 = parse.compute_l1(c)
assert l1 is not None
# fe=100/800=12.5  ret=800/800=100  bad=(850-800)/800=6.25  back=100-12.5-6.25-100=-18.75
assert abs(l1["Frontend_Bound"] - 12.5) < 1e-9, l1
assert abs(l1["Retiring"] - 100.0) < 1e-9, l1
assert abs(l1["Bad_Speculation"] - 6.25) < 1e-9, l1
assert abs(l1["BackEnd_Bound"] - (-18.75)) < 1e-9, l1

# 缺事件 -> None；零分母 -> None（不得当 0 输出百分比）
assert parse.compute_l1({"r0011": 100}) is None
assert parse.compute_l1({"r0011": 0, "r0008": 0, "r1f21": 0, "r001b": 0}) is None
print("unit OK")
PY

# ---- 2. CLI / session 过滤 / 分组 / CSV -------------------------------
FULL='{"idx":0,"session":"%s","phase":"forward+logits+sync","num_tokens":8192,"elapsed_ms":10.0,"counts":{"r0011":100,"r0008":800,"r1f21":100,"r001b":850}}'
PART='{"idx":1,"session":"%s","phase":"forward+logits+sync","num_tokens":16,"elapsed_ms":5.0,"counts":{"r0011":50}}'

# 旧批次 s1（应被丢弃）
printf '%s\n' "$(printf "$FULL" s1)" > "$TMP/topdown_pid1.jsonl"
# 新批次 s2：1 个完整 prefill + 1 个缺事件 decode
{
  printf '%s\n' "$(printf "$FULL" s2)"
  printf '%s\n' "$(printf "$PART" s2)"
} > "$TMP/topdown_pid2.jsonl"

OUT=$(python3 "$SCRIPTS/parse_vllm_topdown.py" --all --dir "$TMP" --csv "$TMP/out.csv" 2>&1)
printf '%s\n' "$OUT"

grep -q "仅聚合最新 s2" <<<"$OUT" || { echo "FAIL: 未按最新 session 过滤"; exit 1; }
grep -q "windows=2" <<<"$OUT"    || { echo "FAIL: session 过滤后窗口数应为 2"; exit 1; }
grep -q "1 窗缺 PMU 事件" <<<"$OUT" || { echo "FAIL: 缺事件窗口未按不完整处理"; exit 1; }
grep -q "DECODE (num_tokens==16)" <<<"$OUT" || { echo "FAIL: decode 分组缺失"; exit 1; }
grep -q "PREFILL (num_tokens==8192)" <<<"$OUT" || { echo "FAIL: prefill 分组缺失"; exit 1; }

# CSV：1 行表头 + 2 行数据
rows=$(($(wc -l < "$TMP/out.csv")))
[ "$rows" -eq 3 ] || { echo "FAIL: CSV 行数应为 3，实际 $rows"; exit 1; }
head -1 "$TMP/out.csv" | grep -q "Frontend_Bound" || { echo "FAIL: CSV 表头缺 L1 字段"; exit 1; }

# gap_analyze 可离线运行
python3 "$SCRIPTS/gap_analyze.py" --dir "$TMP" >/dev/null

echo "ALL TESTS PASSED"
