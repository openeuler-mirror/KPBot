"""Check separate wall/worker totals, input validation, and sample_cpu.sh guards."""
import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

case = Path(__file__).resolve().parent
results = case / "results"
results.mkdir(exist_ok=True)
receipt = results / "result.json"
receipt.unlink(missing_ok=True)
summarize_cmd = [sys.executable, str(case.parents[1] / "scripts/summarize_stages.py")]
sample_script = str(case.parents[1] / "scripts/sample_cpu.sh")
fixture = case / "stages.csv"

proc = subprocess.run(summarize_cmd + [str(fixture)], check=True, capture_output=True, text=True)
rows = list(csv.DictReader(proc.stdout.splitlines()))
totals = {row["kind"]: float(row["median_ms_per_call"]) for row in rows}

with TemporaryDirectory() as temp:
    tmp = Path(temp)
    # 1. Duplicate wall interval rejected
    dup = tmp / "duplicate.csv"
    dup.write_text(fixture.read_text().rstrip() + "\n1,gemm,wall,2000000\n")
    p_dup = subprocess.run(summarize_cmd + [str(dup)], capture_output=True, text=True)
    duplicate_rejected = p_dup.returncode == 2 and "duplicate wall interval" in p_dup.stderr and not p_dup.stdout

    # 2. Non-canonical integer duration ("1_000") rejected
    bad_int = tmp / "bad_int.csv"
    bad_int.write_text("call,stage,kind,duration_ns\n1,gemm,wall,1_000\n")
    p_int = subprocess.run(summarize_cmd + [str(bad_int)], capture_output=True, text=True)
    underscore_rejected = p_int.returncode == 2 and "integer duration_ns" in p_int.stderr and not p_int.stdout

    # 3. total.wall < substage.wall rejected
    bad_total = tmp / "bad_total.csv"
    bad_total.write_text("call,stage,kind,duration_ns\n1,total,wall,1000\n1,gemm,wall,2000\n")
    p_tot = subprocess.run(summarize_cmd + [str(bad_total)], capture_output=True, text=True)
    inconsistent_total_rejected = p_tot.returncode == 2 and "total wall" in p_tot.stderr and not p_tot.stdout

    # 4. sample_cpu.sh rejects malformed event flag
    p_ev = subprocess.run(["bash", sample_script, "1", str(tmp / "ev_out"), "1", "-bad", "99"],
                          capture_output=True, text=True)
    bad_event_rejected = p_ev.returncode == 2 and not (tmp / "ev_out").exists()

    # 5. sample_cpu.sh exits 1 cleanly when perf is absent without creating output dir
    no_perf_env = os.environ.copy()
    no_perf_env["PATH"] = "/nonexistent"
    bash_bin = shutil.which("bash") or "/bin/bash"
    p_noperf = subprocess.run([bash_bin, sample_script, "1", str(tmp / "noperf_out"), "1"],
                              capture_output=True, text=True, env=no_perf_env)
    missing_perf_handled = p_noperf.returncode == 1 and "perf not found" in p_noperf.stderr and not (tmp / "noperf_out").exists()

    # 6. sample_cpu.sh rejects existing output directory (with a stub perf in PATH)
    stub_bin = tmp / "bin"
    stub_bin.mkdir()
    stub_perf = stub_bin / "perf"
    stub_perf.write_text("#!/usr/bin/env bash\nexit 0\n")
    stub_perf.chmod(0o755)
    existing_dir = tmp / "already_here"
    existing_dir.mkdir()
    stub_env = os.environ.copy()
    stub_env["PATH"] = f"{stub_bin}:{os.environ.get('PATH', '')}"
    p_exist = subprocess.run(["bash", sample_script, "1", str(existing_dir), "1"],
                             capture_output=True, text=True, env=stub_env)
    existing_dir_rejected = p_exist.returncode != 0

    stub_perf.write_text('#!/bin/sh\n[ "$1" = record ] && exit 37\nexit 0\n')
    failed_dir = tmp / "failed_record"
    p_failed = subprocess.run([bash_bin, sample_script, "1", str(failed_dir), "1"],
                              capture_output=True, text=True, env=stub_env)
    record_failure_propagated = p_failed.returncode == 37 and not failed_dir.exists()

checks = dict(
    totals_ok=len(rows) == 2 and totals == {"wall": 2.0, "worker": 3.5},
    duplicate_rejected=duplicate_rejected,
    underscore_rejected=underscore_rejected,
    inconsistent_total_rejected=inconsistent_total_rejected,
    bad_event_rejected=bad_event_rejected,
    missing_perf_handled=missing_perf_handled,
    existing_dir_rejected=existing_dir_rejected,
    record_failure_propagated=record_failure_propagated,
)
checks["success"] = all(checks.values())
receipt.write_text(json.dumps(dict(**checks, median_ms=totals), indent=2) + "\n")
if not checks["success"]:
    sys.exit(f"Stage profiling checks failed: {checks}")
