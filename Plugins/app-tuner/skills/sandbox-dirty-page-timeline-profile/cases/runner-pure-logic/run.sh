#!/usr/bin/env bash
# runner-pure-logic 用例：对 dirty_page_lib.sh 的纯逻辑函数做单元断言
# （stats 百分位、bench 10 列数据行解析、档位参数校验），不访问网络/文件系统。
# 用法: bash run.sh
set -uo pipefail

case_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
lib_script="$case_dir/../../scripts/tools/dirty_page_lib.sh"
results_dir="$case_dir/results"
mkdir -p "$results_dir"

# shellcheck source=../../scripts/tools/dirty_page_lib.sh
source "$lib_script"

checks=0
failed=0

ok() { checks=$((checks + 1)); }
bad() { checks=$((checks + 1)); failed=$((failed + 1)); echo "FAIL: $1" >&2; }
check_eq() { # name expected actual
  if [[ "$2" == "$3" ]]; then ok; else bad "$1 (expected [$2], got [$3])"; fi
}

# ── stats：min/avg/p50/p95/max ──
out=$(printf "40\n42\n38\n" | stats)
check_eq "stats 3 values" \
  '{"min":38,"avg":40.000,"p50":40,"p95":42,"max":42}' "$out"

out=$(printf "1\n2\n3\n4\n5\n" | stats)
check_eq "stats 5 values (avg 3, p95 5)" \
  '{"min":1,"avg":3.000,"p50":3,"p95":5,"max":5}' "$out"

out=$(printf "7\n" | stats)
check_eq "stats single value (p95 fallback max)" \
  '{"min":7,"avg":7.000,"p50":7,"p95":7,"max":7}' "$out"

out=$(printf "" | stats)
check_eq "stats empty input -> all null" \
  '{"min":null,"avg":null,"p50":null,"p95":null,"max":null}' "$out"

out=$(printf "not-a-number\n\n42\n" | stats)
check_eq "stats skips non-numeric lines" \
  '{"min":42,"avg":42.000,"p50":42,"p95":42,"max":42}' "$out"

# ── parse_bench_row：10 列数据行解析 ──
if out=$(printf "write_MB  dirty_MB_avg  snap_avg  snap_min  snap_p95  snap_max  create_avg  create_min  create_p95  create_max\n10  10.5  40  38  42  42  55  50  60  60\n" | parse_bench_row); then
  check_eq "parse valid row" "10.5 40 55" "$out"
else
  bad "parse valid row exited non-zero"
fi

# dirty_MB_avg == -1（vmm.log 证据缺失）的行必须可解析（评审修复回归锁：
# 该轮仍按成功计，只降级脏页证据）
if out=$(printf "100  -1  380  380  380  380  500  500  500  500\n" | parse_bench_row); then
  check_eq "parse dirty=-1 row (evidence missing, round still valid)" "-1 380 500" "$out"
else
  bad "parse dirty=-1 row exited non-zero"
fi

# 多条数据行取最后一条；前导噪声行（表头/进度/告警）跳过
if out=$(printf "Some warning line about vmm.log\n10  10.5  40  38  42  42  55  50  60  60\n100  105.0  380  380  420  420  500  500  540  540\n" | parse_bench_row); then
  check_eq "parse picks last valid row, skips noise" "105.0 380 500" "$out"
else
  bad "parse multi-row exited non-zero"
fi

# snap 为负的行不是合法数据行（耗时不可能为负）
if printf "10  10.5  -40  0  0  0  55  0  0  0\n" | parse_bench_row >/dev/null; then
  bad "negative snap row must be rejected"
else
  ok
fi

# 只有表头/噪声 → 无可解析行
if printf "write_MB dirty_MB_avg snap_avg snap_min snap_p95 snap_max create_avg create_min create_p95 create_max\n" | parse_bench_row >/dev/null; then
  bad "header-only input must be rejected"
else
  ok
fi

# ── is_valid_case_name ──
if is_valid_case_name "profile-dp-d10-n3"; then ok; else bad "valid case name rejected"; fi
if is_valid_case_name "../evil"; then bad "path traversal name accepted"; else ok; fi
if is_valid_case_name ""; then bad "empty name accepted"; else ok; fi
if is_valid_case_name "a/b"; then bad "name with slash accepted"; else ok; fi

# ── is_valid_case_args：rounds=0 必须拒绝（评审修复回归锁）──
if is_valid_case_args 10 3; then ok; else bad "rounds=3 rejected"; fi
if is_valid_case_args 0 1; then ok; else bad "dirty_mb=0 rejected (valid tier)"; fi
if is_valid_case_args 10 0; then bad "rounds=0 accepted (silent no-op tier)"; else ok; fi
if is_valid_case_args 10 -1; then bad "negative rounds accepted"; else ok; fi
if is_valid_case_args abc 3; then bad "non-numeric dirty_mb accepted"; else ok; fi
if is_valid_case_args 10 ""; then bad "empty rounds accepted"; else ok; fi

# ── find_duplicate_case_names：重名档位必须被检出（评审修复回归锁）──
out=$(printf 'a 10 3\nb 100 2\na 10 3\n' | find_duplicate_case_names)
check_eq "duplicate case names detected" "a" "$out"

out=$(printf 'a 10 3\nb 100 2\nc 1024 1\n' | find_duplicate_case_names)
if [[ -z "$out" ]]; then ok; else bad "no-dup matrix reported duplicates: [$out]"; fi

out=$(printf 'a 10 3\n\nb 100 2\na 10 1\na 10 2\n' | find_duplicate_case_names)
check_eq "duplicates reported once (uniq -d) and empty lines skipped" "a" "$out"

# ── 结果落盘 ──
RESULTS_DIR="$results_dir" CHECKS="$checks" FAILED="$failed" python3 - <<'EOF'
import json, os
result = {
    "success": int(os.environ["FAILED"]) == 0,
    "checks_total": int(os.environ["CHECKS"]),
    "checks_failed": int(os.environ["FAILED"]),
}
with open(os.path.join(os.environ["RESULTS_DIR"], "result.json"), "w") as f:
    json.dump(result, f, indent=2)
EOF

echo "checks: $((checks - failed))/$checks passed"
[[ $failed -eq 0 ]]
