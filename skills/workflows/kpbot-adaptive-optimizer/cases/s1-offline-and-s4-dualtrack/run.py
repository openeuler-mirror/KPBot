#!/usr/bin/env python3
"""Tier-A canary case verifying S1 offline flamegraph+Top-Down parsing,
dual interaction mode switching, S4 dual-track delivery, HTML export, and template export.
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

        # --- S1: Offline Flamegraph SVG + Top-Down CSV ---
        fg = work / "prod_flamegraph.svg"
        td = work / "topdown_level2.csv"
        fg.write_text(
            "<svg><g><title>google::protobuf::internal::TcParser::ParseLoop (4,200 samples, 36.50%)</title></g>"
            "<g><title>je_malloc_default (1,800 samples, 15.65%)</title></g></svg>\n",
            encoding="utf-8",
        )
        td.write_text(
            "Metric,Value\nBackend_Bound,64.2%\nMemory_Bound,49.8%\nCore_Bound,14.4%\nFrontend_Bound,12.1%\nRetiring,19.5%\n",
            encoding="utf-8",
        )

        s1 = run_ctl(
            "init", "--workdir", str(work), "--run-id", "canary-s1", "--mode", "interactive",
            "--problem", "离线火焰图与 Top-Down 分析 CPU 热点",
            "--source", "absent", "--build", "absent", "--binary", "absent",
            "--runtime", "absent", "--telemetry", "direct:offline_files", "--benchmark", "absent",
            "--offline-files", f"{fg},{td}",
        )
        ao = run_ctl("analyze-offline", "--run-dir", s1["run_dir"], "--update-manifest")
        checks["s1_offline_parsed_protobuf"] = "protobuf" in ao["detected_domain_triggers"]
        checks["s1_offline_memory_bound"] = ao["topdown_diagnosis"]["primary_bottleneck"] == "MEMORY_BOUND"
        checks["s1_offline_recollect_cmds"] = len(ao["minimal_recollect_cmds"]) >= 1

        run_ctl("plan", "--run-dir", s1["run_dir"])
        run_ctl("confirm", "--run-dir", s1["run_dir"])
        run_ctl("switch-mode", "--run-dir", s1["run_dir"], "--mode", "guided-pipeline")
        while True:
            step = run_ctl("next", "--run-dir", s1["run_dir"])
            if step["state"] == "DELIVER":
                break
            for n in step["dispatch_nodes"]:
                run_ctl(
                    "record", "--run-dir", s1["run_dir"], "--node-id", n["id"],
                    "--confidence", "L3_INFERRED", "--summary", f"S1 verified {n['id']}",
                )
        rep1 = run_ctl("deliver", "--run-dir", s1["run_dir"])
        rep1_text = Path(rep1["report_path"]).read_text(encoding="utf-8")
        checks["s1_report_has_topdown"] = "MEMORY_BOUND" in rep1_text and "TcParser::ParseLoop" in rep1_text

        # --- S4: Source + Runtime, NO Build -> Dual-Track ---
        s4_dir = work / "s4_proj"
        s4_dir.mkdir()
        (s4_dir / "service.cpp").write_text("void handle_request() {}\n", encoding="utf-8")
        s4 = run_ctl(
            "init", "--workdir", str(s4_dir), "--run-id", "canary-s4", "--mode", "guided-pipeline",
            "--problem", "有代码和运行环境但没有编译环境",
            "--source", "direct:writable", "--build", "absent", "--binary", "absent",
            "--runtime", "direct:config_writable", "--telemetry", "direct:live_collect", "--benchmark", "direct",
        )
        run_ctl("plan", "--run-dir", s4["run_dir"])
        run_ctl("confirm", "--run-dir", s4["run_dir"])
        while True:
            step = run_ctl("next", "--run-dir", s4["run_dir"])
            if step["state"] == "DELIVER":
                break
            for n in step["dispatch_nodes"]:
                conf = "L1_MEASURED" if n["track"] == "A_runtime_tune" else "L3_INFERRED"
                run_ctl(
                    "record", "--run-dir", s4["run_dir"], "--node-id", n["id"],
                    "--confidence", conf, "--summary", f"S4 {n['track']} {n['id']} ok",
                )
        rep4 = run_ctl("deliver", "--run-dir", s4["run_dir"])
        rep4_text = Path(rep4["report_path"]).read_text(encoding="utf-8")
        html4 = run_ctl("render-html", "--run-dir", s4["run_dir"])
        tmpl4 = run_ctl("export-template", "--run-dir", s4["run_dir"], "--name", "s4-canary")

        checks["s4_dualtrack_report"] = ("A 轨" in rep4_text) and ("B 轨" in rep4_text) and ("L1_MEASURED" in rep4_text)
        checks["s4_html_exists"] = Path(html4["html_path"]).is_file()
        checks["s4_template_exported"] = Path(tmpl4["template_path"]).is_file()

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
