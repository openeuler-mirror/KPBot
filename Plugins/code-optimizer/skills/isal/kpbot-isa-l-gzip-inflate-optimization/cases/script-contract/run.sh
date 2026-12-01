#!/bin/bash
# Tier-A case runner for kpbot-isa-l-gzip-inflate-optimization.
#
# Runs the script-contract checks against the skill's own scripts and
# documents. python3 (stdlib only) is required.
#
# What this case does and does not prove:
#   - summarize_inflate.py and verify_dist_formula.py are executed and their
#     output/exit codes are asserted (including failure paths).
#   - bench_inflate_ab.sh and bench_inflate_multistream.sh are checked for
#     STRUCTURE only (shebang, referenced files exist); they are not run here.
#
# Usage: bash cases/script-contract/run.sh
set -u

CASE_DIR="$(cd "$(dirname "$0")" && pwd)"
RESULTS="$CASE_DIR/results"
mkdir -p "$RESULTS"

log() { echo "[case] $*"; }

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

python3 - "$RESULTS/result.json" "$SUMMARY" "$RC" <<'PY'
import json
import sys

out_path, summary_json, rc = sys.argv[1:4]
summary = json.loads(summary_json)
failures = int(summary.get("failures", 1))
ran = int(summary.get("ran", 0))
result = {
    "success": bool(failures == 0 and int(rc) == 0 and ran > 0),
    "checks_ran": ran,
    "checks_failures": failures,
    "checks_skipped": int(summary.get("skipped", 0)),
    "failed_names": summary.get("failed_names", []),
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
