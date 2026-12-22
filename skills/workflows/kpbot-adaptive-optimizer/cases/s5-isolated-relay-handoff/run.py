#!/usr/bin/env python3
"""Tier-A canary case verifying S5 isolated-zone manual relay segmentation,
handoff packing, inbox SHA-256 verification, cross-checkpoint resume, and final report.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

CASE_DIR = Path(__file__).resolve().parent
SKILL_DIR = CASE_DIR.parents[1]
CTL = SKILL_DIR / "scripts" / "adaptive_ctl.py"


def run_ctl(*args: str) -> dict:
    proc = subprocess.run([sys.executable, str(CTL), *args], capture_output=True, text=True, check=True)
    return json.loads(proc.stdout)


def main() -> int:
    checks: dict[str, bool] = {}
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "kernel.cpp").write_text("void compute() {}\n", encoding="utf-8")
        patch = work / "simd.patch"
        patch.write_text("--- a/kernel.cpp\n+++ b/kernel.cpp\n", encoding="utf-8")

        s5 = run_ctl(
            "init", "--workdir", str(work), "--run-id", "canary-s5", "--mode", "guided-pipeline",
            "--problem", "本地源码 + 隔离编译机 + 隔离鲲鹏压测区人工摆渡全闭环",
            "--source", "direct:writable",
            "--build", "manual_relay:build-zone",
            "--binary", "manual_relay:build-zone",
            "--runtime", "manual_relay:prod-testbed",
            "--telemetry", "manual_relay:prod-testbed",
            "--benchmark", "manual_relay:prod-testbed",
        )
        plan = run_ctl("plan", "--run-dir", s5["run_dir"])
        checks["three_relay_checkpoints"] = plan["relay_checkpoints"] == [
            "relay_01_collect", "relay_02_build", "relay_03_verify"
        ]
        run_ctl("confirm", "--run-dir", s5["run_dir"])

        payloads = {
            "relay_01_collect": {"profile_summary.txt": "48.2% compute_hot\n"},
            "relay_02_build": {"build.log": "build exit 0\n", "disasm_hotspots.txt": "fmla v0.4s, v1.4s, v2.4s\n"},
            "relay_03_verify": {"benchmark_ab.txt": "A=50.0ms B=38.5ms gain=+23.0% PASS\n"},
        }

        rejected_empty = False
        for _ in range(20):
            step = run_ctl("next", "--run-dir", s5["run_dir"])
            if step["state"] == "DELIVER":
                break
            if step["state"] == "RELAY_WAIT":
                cp_id = step.get("active_relay_checkpoint") or step["checkpoint"]["id"]
                extra = ["--patches", str(patch)] if cp_id == "relay_02_build" else []
                packed = run_ctl("relay-pack", "--run-dir", s5["run_dir"], "--checkpoint-id", cp_id, *extra)
                if cp_id == "relay_01_collect":
                    bad = run_ctl("relay-ingest", "--run-dir", s5["run_dir"], "--checkpoint-id", cp_id)
                    rejected_empty = bad["status"] == "incomplete" and not bad["resumed"]
                for fname, content in payloads[cp_id].items():
                    (Path(packed["inbox_dir"]) / fname).write_text(content, encoding="utf-8")
                ok = run_ctl("relay-ingest", "--run-dir", s5["run_dir"], "--checkpoint-id", cp_id)
                checks[f"ingest_{cp_id}"] = ok["status"] == "verified" and ok["resumed"]
            else:
                for n in step["dispatch_nodes"]:
                    run_ctl(
                        "record", "--run-dir", s5["run_dir"], "--node-id", n["id"],
                        "--confidence", n["target_confidence"], "--summary", f"Completed {n['id']}",
                    )

        checks["rejected_empty_inbox"] = rejected_empty
        st = run_ctl("status", "--run-dir", s5["run_dir"])
        checks["reached_deliver"] = st["state"] == "DELIVER"
        rep = run_ctl("deliver", "--run-dir", s5["run_dir"])
        rep_text = Path(rep["report_path"]).read_text(encoding="utf-8")
        checks["report_has_relay_audit"] = ("人工摆渡接力审计台账" in rep_text) and ("relay_03_verify" in rep_text)

    success = all(checks.values())
    res_dir = CASE_DIR / "results"
    res_dir.mkdir(parents=True, exist_ok=True)
    (res_dir / "result.json").write_text(
        json.dumps({"success": success, "checks": checks}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())
