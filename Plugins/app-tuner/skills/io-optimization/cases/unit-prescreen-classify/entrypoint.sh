#!/usr/bin/env bash
# tier A 执行器：跑 unittest，写 results/result.json，退出码即用例结论。
# 依赖：python3 标准库（unittest/subprocess/json）+ bash + gawk。
# 无 docker daemon、无网络、无真机。
set -uo pipefail

cd "$(dirname "$0")"
mkdir -p results

# 被测代码统一从 staging 取（容器内）；宿主机直跑时退回被测 skill 根
if [ -d /staging/io-optimization ]; then
    # Container layout mirrors the flattened source tree: the skill under test and
    # its parent kpbot-app-tuner are siblings under /staging (see Dockerfile).
    SKILL_DIR=/staging/io-optimization
else
    # Host fallback: cases/unit-prescreen-classify/ -> ../.. = skills/io-optimization.
    SKILL_DIR="$(cd ../.. && pwd)"
fi
export SKILL_DIR

python3 -m unittest discover -s tests -v > results/unittest.log 2>&1
rc=$?

python3 - "$rc" <<'PY'
import json, re, sys
rc = int(sys.argv[1])
log = open("results/unittest.log", encoding="utf-8", errors="replace").read()
m = re.search(r"Ran (\d+) tests?", log)
total = int(m.group(1)) if m else 0
fail_n = sum(1 for l in log.splitlines() if l.strip().startswith("FAIL:"))
err_n = sum(1 for l in log.splitlines() if l.strip().startswith("ERROR:"))
json.dump({
    "success": rc == 0,
    "tier": "A",
    "skill": "io-optimization",
    "tests_total": total,
    "tests_failed": fail_n + err_n,
    "tests_errored": err_n,
    "log_tail": "\n".join(log.splitlines()[-12:]),
}, open("results/result.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
sys.exit(0 if rc == 0 else 1)
PY
exit $?
