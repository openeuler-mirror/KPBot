#!/usr/bin/env bash
# Tier-A case runner: skill-contract checks + script selftest regression
# for kptools-kvc-roce-counter-poll. Writes results/result.json.
# Exit 0 only if every check is failure-free.
#
# Usage: bash cases/skill-contract/run.sh   (from anywhere)
#
# 本技能携带 5 个可执行脚本，因此除契约单测外还跑 scripts/selftest.sh
# （mock hccn_tool 全链路，无需真实 NPU 机器）作为脚本回归组。
set -u
CASE_DIR="$(cd "$(dirname "$0")" && pwd)"
SKILL_DIR="$(cd "$CASE_DIR/../.." && pwd)"
RESULTS_DIR="$CASE_DIR/results"
mkdir -p "$RESULTS_DIR"

log() { echo "[case] $*"; }

# 探测可用解释器：须能真正执行（Windows 应用商店 python 别名占位会被拒绝）
PY=""
for cand in python3 python; do
  if command -v "$cand" >/dev/null 2>&1 && "$cand" -c "import sys" >/dev/null 2>&1; then
    PY="$cand"
    break
  fi
done
[ -z "$PY" ] && { log "no usable python interpreter found"; exit 1; }

# ---------------- contract tests (python unittest) ----------------
OUT="$("$PY" "$CASE_DIR/test_skill_contract.py" 2>&1)"
RC=$?
echo "$OUT"
UNIT_RAN="$(echo "$OUT" | sed -n 's/^Ran \([0-9][0-9]*\) tests.*/\1/p' | tail -1)"
[ -z "$UNIT_RAN" ] && UNIT_RAN=0
UNIT_FAIL=0
[ "$RC" -ne 0 ] && UNIT_FAIL=1
log "contract: ran=$UNIT_RAN rc=$RC"

# ---------------- script selftest regression (mock hccn_tool) ----------------
SH_SELFTEST=0
SH_RAN=0
if command -v bash >/dev/null 2>&1; then
  SELFTEST_OUT="$(bash "$SKILL_DIR/scripts/selftest.sh" 2>&1)"
  SELFTEST_RC=$?
  echo "$SELFTEST_OUT" | tail -3
  SUMMARY="$(echo "$SELFTEST_OUT" | grep -o 'PASS=[0-9]* FAIL=[0-9]*' | tail -1)"
  SH_RAN="$(echo "$SUMMARY" | sed -n 's/PASS=\([0-9]*\).*/\1/p')"
  SH_FAIL_N="$(echo "$SUMMARY" | sed -n 's/.*FAIL=\([0-9]*\)/\1/p')"
  [ -z "$SH_RAN" ] && SH_RAN=0
  [ -z "$SH_FAIL_N" ] && SH_FAIL_N=1
  if [ "$SELFTEST_RC" -eq 0 ] && [ "$SH_FAIL_N" -eq 0 ]; then
    SH_SELFTEST=0
  else
    SH_SELFTEST=1
  fi
else
  log "no bash found; script selftest group cannot run"
  SH_SELFTEST=1
fi
log "selftest: checks=$SH_RAN rc=${SELFTEST_RC:-na}"

# ---------------- result.json ----------------
# 路径作为参数传入而非内嵌 python -c 代码：Windows 下 Git Bash 会把 MSYS 路径参数
# 自动转换为本机路径，原生 python.exe 才能打开；Linux 下行为不变。
"$PY" - "$RESULTS_DIR/result.json" "$UNIT_RAN" "$UNIT_FAIL" "$SH_RAN" "$SH_SELFTEST" <<'PYEOF'
import json
import sys

out, unit_ran, unit_fail, sh_ran, sh_fail = sys.argv[1:6]
unit_ran, unit_fail, sh_ran, sh_fail = int(unit_ran), int(unit_fail), int(sh_ran), int(sh_fail)
result = {
    "success": unit_fail == 0 and sh_fail == 0 and unit_ran > 0,
    "checks_ran": unit_ran + sh_ran,
    "failures": unit_fail + sh_fail,
    "requires_live_service": False,
    "groups": {
        "contract": {"ran": unit_ran, "failures": unit_fail},
        "selftest": {"ran": sh_ran, "failures": sh_fail},
    },
}
json.dump(result, open(out, "w"), ensure_ascii=False, indent=2)
print("[case] wrote %s: %s" % (out, result))
PYEOF
SUCCESS="$("$PY" -c 'import json,sys;print(json.load(open(sys.argv[1]))["success"])' "$RESULTS_DIR/result.json")"
[ "$SUCCESS" = "True" ] && exit 0 || exit 1
