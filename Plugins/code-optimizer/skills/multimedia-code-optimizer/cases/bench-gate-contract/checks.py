#!/usr/bin/env python3
"""Tier-A checks for run_ab_bench's gate and the bench asset docs.

Covers:
  - a run that prints TIME but no CORRECT line is a harness error, never a pass
    (nothing was compared, so correctness must not be reported as ok);
  - CORRECT ok=1 + TIME still passes, CORRECT ok=0 fails with exit 2;
  - too few usable rounds is insufficient_measurements, exit 3;
  - the bench Makefile's pit count matches README's heading, and every
    references/... path named by bench/README.md exists.

Stdlib only. Writes results/result.json; exits non-zero on any failure.
"""

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[2]
SCRIPT = SKILL_DIR / "scripts" / "run_ab_bench.py"
RESULTS = Path(__file__).resolve().parent / "results" / "result.json"
PY = sys.executable

failures = []
checks = 0


def check(condition, message):
    global checks
    checks += 1
    if not condition:
        failures.append(message)


def run_bench(case_dir, cmd, extra=()):
    proc = subprocess.run([PY, str(SCRIPT), "--cmd", cmd, *extra],
                          cwd=case_dir, capture_output=True, text=True)
    try:
        return proc.returncode, json.loads(proc.stdout)
    except ValueError:
        failures.append("run_ab_bench did not print JSON: %r" % proc.stdout[:200])
        return proc.returncode, {}


def write_fixture(root, name, body):
    (root / name).write_text(body, encoding="utf-8")
    return "sh %s" % name


CN_NUM = {"三": 3, "五": 5}


def main():
    with tempfile.TemporaryDirectory(prefix="bench-gate-") as tmp:
        root = Path(tmp)
        time_only = write_fixture(root, "time_only.sh",
                                  'echo "TIME ref_ns=1000 simd_ns=900"\n')
        good = write_fixture(root, "good.sh",
                             'echo "CORRECT n=1024 ok=1 mismatches=0 first_bad=-1"\n'
                             'echo "TIME ref_ns=1000 simd_ns=900"\n')
        bad = write_fixture(root, "bad.sh",
                            'echo "CORRECT n=1024 ok=0 mismatches=3 first_bad=7"\n'
                            'echo "TIME ref_ns=1000 simd_ns=900"\n')

        rc, data = run_bench(root, time_only, ("--reps", "5"))
        check(rc == 3, "TIME-only output must exit 3, got %s" % rc)
        check(data.get("verdict") == "harness_error",
              "TIME-only output must be harness_error, got %r" % data.get("verdict"))
        check(data.get("success") is False,
              "TIME-only output must not report success")
        check(data.get("correctness_verdict") == "not_run",
              "TIME-only output must report correctness_verdict=not_run, got %r"
              % data.get("correctness_verdict"))

        rc, data = run_bench(root, good, ("--reps", "5"))
        check(rc == 0, "CORRECT ok=1 output must exit 0, got %s" % rc)
        check(data.get("verdict") == "faster" and data.get("success") is True,
              "CORRECT ok=1 output should pass: %r" % data.get("verdict"))
        check(data.get("correctness_verdict") == "pass",
              "CORRECT ok=1 must report correctness_verdict=pass")

        rc, data = run_bench(root, bad, ("--reps", "5"))
        check(rc == 2, "CORRECT ok=0 must exit 2, got %s" % rc)
        check(data.get("verdict") == "correctness_failed"
              and data.get("success") is False,
              "CORRECT ok=0 must be correctness_failed")
        check(data.get("correctness_verdict") == "fail",
              "CORRECT ok=0 must report correctness_verdict=fail")

        rc, data = run_bench(root, good, ("--reps", "1", "--min-rounds", "5"))
        check(rc == 3, "too few usable rounds must exit 3, got %s" % rc)
        check(data.get("verdict") == "insufficient_measurements",
              "too few usable rounds must be insufficient_measurements, got %r"
              % data.get("verdict"))

    # ------------------------------------------------------- bench asset docs
    makefile = (SKILL_DIR / "assets" / "bench" / "Makefile").read_text(encoding="utf-8")
    readme = (SKILL_DIR / "assets" / "bench" / "README.md").read_text(encoding="utf-8")

    mk = re.search(r"「([三五])个坑」", makefile)
    rd = re.search(r"^## ([三五])个坑$", readme, re.M)
    check(mk is not None and rd is not None,
          "bench docs lost the pit-count wording (Makefile %r, README %r)"
          % (mk and mk.group(1), rd and rd.group(1)))
    if mk and rd:
        check(CN_NUM[mk.group(1)] == CN_NUM[rd.group(1)],
              "Makefile says %s 个坑 but README says %s 个坑"
              % (mk.group(1), rd.group(1)))
        sections = len(re.findall(r"^### \d+\. ", readme, re.M))
        check(sections == CN_NUM[rd.group(1)],
              "README heading says %s 个坑 but lists %d sections"
              % (rd.group(1), sections))

    refs = re.findall(r"`(references/[^`]+?\.md)`", readme)
    check(bool(refs), "bench/README.md no longer references any references/*.md")
    for ref in refs:
        check((SKILL_DIR / ref).is_file(),
              "bench/README.md points at a missing path: %s" % ref)

    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    result = {"success": not failures, "checks_ran": checks,
              "checks_failures": len(failures), "failure_details": failures}
    RESULTS.write_text(json.dumps(result, indent=2, ensure_ascii=False),
                       encoding="utf-8")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
