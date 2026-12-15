#!/usr/bin/env bash
# smoke — runqlat 5s 真实采集冒烟：断言直方图产出与 manifest 完整
# 环境不满足（非 root / 无 bcc）按 SKIP 语义 exit 0；证据失败 exit 1。
set -uo pipefail
CASE_DIR="$(cd "$(dirname "$0")" && pwd)"
S="$(cd "$CASE_DIR/../.." && pwd)"
cd "$CASE_DIR"
mkdir -p results

skip() { echo "SKIP(环境不满足): $1" >&2
    python3 - "$2" <<'PY'
import json, sys
json.dump({"success": True, "skipped": True, "skipped_or_success": True, "reason": sys.argv[1]},
          open("results/result.json", "w"), indent=2)
PY
    exit 0; }

write_result() { # <passed 0|1> <reason>
    python3 - "$1" "$2" <<'PY'
import json, sys
passed = sys.argv[1] == "1"
json.dump({"success": passed, "evidence_passed": passed, "skipped": False,
           "skipped_or_success": passed, "reason": sys.argv[2]},
          open("results/result.json", "w"), indent=2)
PY
}

[ "$(id -u)" -eq 0 ] || skip "需要 root" "no-root"
[ -x /usr/share/bcc/tools/runqlat ] || skip "需要 bcc-tools" "no-bcc"

mkdir -p work
if bash "$S/scripts/collect.sh" -d 5 -o work/evidence > work/collect.log 2>&1 \
   && [ -s "work/evidence/manifest.json" ] \
   && grep -q "usecs" "work/evidence/raw.txt" 2>/dev/null; then
    write_result 1 "调度延迟直方图采集通过：manifest 完整、直方图产出"
    echo "evidence: $CASE_DIR/work/evidence/"
    exit 0
else
    tail -5 work/collect.log >&2
    write_result 0 "collect-failed"
    exit 1
fi
