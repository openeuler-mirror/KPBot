#!/bin/bash
# Tier-A case runner for kpbot-isa-l-gzip-inflate-optimization.
#
# Runs the script-contract checks against the skill's own scripts and
# documents. python3 (stdlib only) is required.
#
# What this case does and does not prove:
#   - summarize_inflate.py and verify_dist_formula.py are executed and their
#     output/exit codes are asserted (including failure paths).
#   - the shell helper check_duration (bench_common.sh) is executed by this
#     runner with accepted and rejected values.
#   - bench_inflate_ab.sh and bench_inflate_multistream.sh are checked for
#     STRUCTURE only (shebang, referenced files exist); they are not run here.
#
# Usage: bash cases/script-contract/run.sh
set -u

CASE_DIR="$(cd "$(dirname "$0")" && pwd)"
RESULTS="$CASE_DIR/results"
mkdir -p "$RESULTS"

log() { echo "[case] $*"; }

# --- shell helpers, executed here -------------------------------------------------
# The python contract test cannot run shell functions, so the helpers that
# gate the drivers are exercised by this runner: it sources bench_common.sh
# and calls check_duration with values on both sides of every rule. Each
# call runs in a subshell so that die's `exit` is captured as a status.
HELPER="$CASE_DIR/../../scripts/bench_common.sh"
helper_ran=0
helper_fail=0
helper_bad=""
for v in 1 3 2147483647; do
	helper_ran=$((helper_ran + 1))
	if ! ( usage() { :; }; . "$HELPER"; check_duration "$v" ) >/dev/null 2>&1; then
		helper_fail=$((helper_fail + 1))
		helper_bad="$helper_bad check_duration($v)=rejected"
	fi
done
for v in 0 -1 0.5 1.9 abc 2147483648 99999999999999999999; do
	helper_ran=$((helper_ran + 1))
	if ( usage() { :; }; . "$HELPER"; check_duration "$v" ) >/dev/null 2>&1; then
		helper_fail=$((helper_fail + 1))
		helper_bad="$helper_bad check_duration($v)=accepted"
	fi
done
if [ "$helper_fail" -ne 0 ]; then
	echo "FAIL shell helper contract:$helper_bad"
fi
echo "ok   shell helper contract: $((helper_ran - helper_fail))/$helper_ran check_duration calls behaved"

# -B keeps python from writing __pycache__ into the skill tree.
OUT="$(python3 -B "$CASE_DIR/test_contract.py" 2>&1)"
RC=$?
echo "$OUT" | grep -v '^PYTEST_SUMMARY:'
SUMMARY="$(echo "$OUT" | grep '^PYTEST_SUMMARY:' | head -1 | cut -d: -f2-)"
if [ -z "$SUMMARY" ]; then
    log "FAIL: test harness produced no summary"
    SUMMARY='{"ran": 0, "failures": 1, "skipped": 0, "failed_names": ["no summary"]}'
    RC=1
fi

python3 - "$RESULTS/result.json" "$SUMMARY" "$RC" "$helper_ran" "$helper_fail" "$helper_bad" <<'PY'
import json
import sys

out_path, summary_json, rc, helper_ran, helper_fail, helper_bad = sys.argv[1:7]
helper_ran, helper_fail = int(helper_ran), int(helper_fail)
summary = json.loads(summary_json)
failures = int(summary.get("failures", 1))
ran = int(summary.get("ran", 0))
failed_names = list(summary.get("failed_names", []))
if helper_fail:
    failed_names.append("shell helper contract:" + helper_bad.strip())
result = {
    "success": bool(failures == 0 and helper_fail == 0 and int(rc) == 0 and ran > 0 and helper_ran > 0),
    "checks_ran": ran + helper_ran,
    "checks_failures": failures + helper_fail,
    "checks_skipped": int(summary.get("skipped", 0)),
    "python_checks_ran": ran,
    "shell_helper_checks_ran": helper_ran,
    "failed_names": failed_names,
}
with open(out_path, "w", encoding="utf-8") as handle:
    json.dump(result, handle, indent=2, ensure_ascii=False)
print(json.dumps(result, indent=2, ensure_ascii=False))
PY

log "result: $RESULTS/result.json"
# The result path is passed as an argument, not interpolated into the code, so
# that it works whatever the path looks like on the host.
python3 -c "import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if d['success'] else 1)" \
  "$RESULTS/result.json"
