"""Tests for kpbot-adaptive-optimizer capability index, S0-S5 DAG composition,
dual interaction modes, S4 dual-track split, S5 manual relay handoff/resume,
and runtime replanning.

Run:
    python3 -m unittest discover -s tests/workflows -p test_adaptive_optimizer.py -v
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CTL = REPO / "skills" / "workflows" / "kpbot-adaptive-optimizer" / "scripts" / "adaptive_ctl.py"
CAP_PATH = REPO / "catalog" / "capabilities.json"


def run_ctl(*args: str) -> dict:
    proc = subprocess.run(
        [sys.executable, str(CTL), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


class AdaptiveOptimizerTests(unittest.TestCase):
    def test_capability_index_has_valid_adaptive_contracts(self) -> None:
        if CAP_PATH.is_file():
            doc = json.loads(CAP_PATH.read_text(encoding="utf-8"))
        else:
            if str(REPO / "tools") not in sys.path:
                sys.path.insert(0, str(REPO / "tools"))
            import build_capability_index
            doc = build_capability_index.build_index(REPO)
        self.assertEqual(doc["schema_version"], 2)
        self.assertGreater(doc["skill_count"], 500)

        valid_assets = {"source", "build", "binary", "runtime", "telemetry", "benchmark"}
        valid_roles = {"probe", "diagnose", "plan", "act", "verify"}
        by_id = {s["id"]: s for s in doc["skills"]}

        self.assertIn("kpbot-adaptive-optimizer", by_id)
        for sid, rec in by_id.items():
            ad = rec.get("adaptive")
            self.assertIsInstance(ad, dict, sid)
            self.assertTrue(set(ad["phase_roles"]) <= valid_roles, sid)
            self.assertTrue(ad["phase_roles"], sid)
            self.assertTrue(set(ad["requires_assets"]) <= valid_assets, sid)
            self.assertTrue(set(ad["optional_assets"]) <= valid_assets, sid)
            self.assertIsInstance(ad["offline_capable"], bool, sid)
            self.assertIsInstance(ad["relay_scriptable"], bool, sid)

        # Spot-check curated core skills
        self.assertTrue(by_id["flamegraph-parsing"]["adaptive"]["offline_capable"])
        self.assertEqual(by_id["flamegraph-parsing"]["adaptive"]["requires_assets"], ["telemetry"])
        self.assertFalse(by_id["kptools-perf-collect"]["adaptive"]["offline_capable"])
        self.assertTrue(by_id["kptools-perf-collect"]["adaptive"]["relay_scriptable"])

    def test_s1_offline_flamegraph_topdown_interactive_and_mode_switch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            fg = work / "flamegraph.svg"
            td = work / "topdown_report.csv"
            fg.write_text("<svg>mock flamegraph</svg>\n", encoding="utf-8")
            td.write_text("metric,value\nBackend_Bound,64.2\n", encoding="utf-8")

            init_out = run_ctl(
                "init",
                "--workdir", str(work),
                "--mode", "interactive",
                "--problem", "离线火焰图与 Top-Down 定位 CPU Backend Bound 热点",
                "--source", "absent",
                "--build", "absent",
                "--binary", "absent",
                "--runtime", "absent",
                "--telemetry", "direct:offline_files",
                "--benchmark", "absent",
                "--offline-files", f"{fg},{td}",
            )
            self.assertEqual(init_out["scenario_archetype"], "S1_OFFLINE_TELEMETRY")
            self.assertEqual(init_out["deliverable_tier"], "Tier-D")
            run_dir = init_out["run_dir"]

            plan_out = run_ctl("plan", "--run-dir", run_dir)
            self.assertEqual(plan_out["state"], "USER_CONFIRM")
            self.assertEqual(plan_out["relay_checkpoints"], [])
            self.assertTrue(plan_out["degradations"])

            wf = json.loads((Path(run_dir) / "dynamic_workflow.json").read_text(encoding="utf-8"))
            skills = [n["skill_id"] for n in wf["nodes"]]
            self.assertIn("flamegraph-parsing", skills)
            self.assertIn("topdown-analysis-advisor", skills)
            self.assertIn("adversarial-review", skills)

            # Confirm and execute first phase -> interactive mode must enter PHASE_PAUSE
            run_ctl("confirm", "--run-dir", run_dir)
            nxt = run_ctl("next", "--run-dir", run_dir)
            self.assertEqual(nxt["state"], "EXEC_SEGMENT")
            first_node = nxt["dispatch_nodes"][0]["id"]

            rec = run_ctl(
                "record",
                "--run-dir", run_dir,
                "--node-id", first_node,
                "--confidence", "L3_INFERRED",
                "--summary", "Top-Down 指标完整，Backend Bound 64.2%",
            )
            self.assertEqual(rec["state"], "PHASE_PAUSE")

            # Without --resume-phase, next remains paused
            paused = run_ctl("next", "--run-dir", run_dir)
            self.assertEqual(paused["state"], "PHASE_PAUSE")

            # Switching to guided-pipeline mid-run unblocks pause cleanly
            sw = run_ctl("switch-mode", "--run-dir", run_dir, "--mode", "guided-pipeline")
            self.assertEqual(sw["interaction_mode"], "guided-pipeline")
            self.assertEqual(sw["state"], "EXEC_SEGMENT")

            # Complete remaining nodes without phase pauses
            while True:
                step = run_ctl("next", "--run-dir", run_dir)
                if step["state"] == "DELIVER":
                    break
                for n in step["dispatch_nodes"]:
                    run_ctl(
                        "record",
                        "--run-dir", run_dir,
                        "--node-id", n["id"],
                        "--confidence", "L3_INFERRED",
                        "--summary", f"Completed {n['id']}",
                    )

            final_status = run_ctl("status", "--run-dir", run_dir)
            self.assertEqual(final_status["state"], "DELIVER")
            self.assertEqual(final_status["progress"]["pending_count"], 0)

    def test_s2_source_only_with_domain_injection_and_replan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "parser.cpp").write_text("// protobuf TcParser hotspot\n", encoding="utf-8")

            init_out = run_ctl(
                "init",
                "--workdir", str(work),
                "--mode", "guided-pipeline",
                "--problem", "只有源码，优化 protobuf 反序列化 MapMergeFrom 性能",
                "--source", "direct:writable",
                "--build", "absent",
                "--binary", "absent",
                "--runtime", "absent",
                "--telemetry", "absent",
                "--benchmark", "absent",
            )
            self.assertEqual(init_out["scenario_archetype"], "S2_SOURCE_ONLY")
            self.assertEqual(init_out["deliverable_tier"], "Tier-C")
            self.assertIn("protobuf", init_out["domain_hints"])
            run_dir = init_out["run_dir"]

            run_ctl("plan", "--run-dir", run_dir)
            wf = json.loads((Path(run_dir) / "dynamic_workflow.json").read_text(encoding="utf-8"))
            skills = [n["skill_id"] for n in wf["nodes"]]
            self.assertIn("gather-context", skills)
            self.assertIn("analyze-hotspot", skills)
            self.assertIn("protobuf-optimization", skills)
            self.assertIn("adversarial-review", skills)

            # Simulate user later gaining isolated build + runtime -> replan upgrades to S5 / Tier-A-Relay
            run_ctl("confirm", "--run-dir", run_dir)
            run_ctl(
                "record",
                "--run-dir", run_dir,
                "--node-id", "n1_probe_source",
                "--confidence", "L3_INFERRED",
                "--summary", "Confirmed C++ protobuf parser module",
                "--replan-triggers", "simd",
            )
            st = run_ctl("status", "--run-dir", run_dir)
            self.assertEqual(st["state"], "REPLAN_GATE")

            replan_out = run_ctl(
                "replan",
                "--run-dir", run_dir,
                "--set-asset", "build=manual_relay:build-zone",
                "--set-asset", "runtime=manual_relay:prod-testbed",
                "--set-asset", "benchmark=manual_relay:prod-testbed",
                "--reason", "User unlocked isolated build and testbed zones",
            )
            self.assertEqual(replan_out["scenario_archetype"], "S5_ISOLATED_RELAY")
            self.assertEqual(replan_out["deliverable_tier"], "Tier-A-Relay")
            self.assertIn("simd", replan_out["domain_hints"])

    def test_s3_runtime_blackbox_writable_and_readonly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            # Writable runtime + benchmark, no source
            init_out = run_ctl(
                "init",
                "--workdir", str(work),
                "--mode", "guided-pipeline",
                "--problem", "线上服务 CPU 飙高，只有运行环境和压测，没有源码",
                "--source", "absent",
                "--build", "absent",
                "--binary", "direct",
                "--runtime", "direct:config_writable",
                "--telemetry", "direct:live_collect",
                "--benchmark", "direct",
            )
            self.assertEqual(init_out["scenario_archetype"], "S3_RUNTIME_BLACKBOX")
            self.assertEqual(init_out["deliverable_tier"], "Tier-B")
            run_dir = init_out["run_dir"]
            run_ctl("plan", "--run-dir", run_dir)
            wf = json.loads((Path(run_dir) / "dynamic_workflow.json").read_text(encoding="utf-8"))
            skills = [n["skill_id"] for n in wf["nodes"]]
            self.assertIn("opt-onboarding-and-baseline", skills)
            self.assertIn("use-analysis", skills)
            self.assertIn("kptools-perf-collect", skills)
            self.assertIn("binary-compile-forensics", skills)
            self.assertIn("alternating-ab-protocol", skills)
            self.assertNotIn("apply-optimization", skills)

            # Readonly runtime -> Tier-D and no config mutation act node
            ro_init = run_ctl(
                "init",
                "--workdir", str(work),
                "--run-id", "s3-readonly",
                "--mode", "interactive",
                "--problem", "只读排查线上瓶颈",
                "--source", "absent",
                "--build", "absent",
                "--binary", "absent",
                "--runtime", "direct:readonly",
                "--telemetry", "direct:live_collect",
                "--benchmark", "absent",
            )
            self.assertEqual(ro_init["deliverable_tier"], "Tier-D")
            run_ctl("plan", "--run-dir", ro_init["run_dir"])
            ro_wf = json.loads((Path(ro_init["run_dir"]) / "dynamic_workflow.json").read_text(encoding="utf-8"))
            self.assertFalse(any(n["phase"] == "act" for n in ro_wf["nodes"]))
            self.assertIn("adversarial-review", [n["skill_id"] for n in ro_wf["nodes"]])

    def test_s4_source_runtime_no_build_dual_track_and_html(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "engine.cpp").write_text("int hot_loop() { return 0; }\n", encoding="utf-8")

            init_out = run_ctl(
                "init",
                "--workdir", str(work),
                "--mode", "guided-pipeline",
                "--problem", "有源码和运行环境，但缺少编译环境",
                "--source", "direct:writable",
                "--build", "absent",
                "--binary", "absent",
                "--runtime", "direct:config_writable",
                "--telemetry", "direct:live_collect",
                "--benchmark", "direct",
            )
            self.assertEqual(init_out["scenario_archetype"], "S4_SOURCE_RUNTIME_NO_BUILD")
            self.assertEqual(init_out["deliverable_tier"], "Tier-B-DualTrack")
            run_dir = init_out["run_dir"]

            run_ctl("plan", "--run-dir", run_dir)
            wf = json.loads((Path(run_dir) / "dynamic_workflow.json").read_text(encoding="utf-8"))
            tracks = {n["track"] for n in wf["nodes"]}
            self.assertIn("A_runtime_tune", tracks)
            self.assertIn("B_source_patch", tracks)

            track_a_verify = next(n for n in wf["nodes"] if n["track"] == "A_runtime_tune" and n["phase"] == "verify")
            track_b_verify = next(n for n in wf["nodes"] if n["track"] == "B_source_patch" and n["phase"] == "verify")
            self.assertEqual(track_a_verify["target_confidence"], "L1_MEASURED")
            self.assertEqual(track_b_verify["skill_id"], "adversarial-review")
            self.assertEqual(track_b_verify["target_confidence"], "L3_INFERRED")

            html_out = run_ctl("render-html", "--run-dir", run_dir)
            html_text = Path(html_out["html_path"]).read_text(encoding="utf-8")
            self.assertIn("<svg", html_text)
            self.assertIn("S4_SOURCE_RUNTIME_NO_BUILD", html_text)

    def test_s5_isolated_relay_full_handoff_verify_and_resume(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "main.cpp").write_text("int main() { return 0; }\n", encoding="utf-8")
            dummy_patch = work / "opt.patch"
            dummy_patch.write_text("--- a/main.cpp\n+++ b/main.cpp\n", encoding="utf-8")

            init_out = run_ctl(
                "init",
                "--workdir", str(work),
                "--mode", "guided-pipeline",
                "--problem", "本地有代码，编译机和鲲鹏运行压测环境物理隔离，需要人工摆渡打通全流程",
                "--source", "direct:writable",
                "--build", "manual_relay:build-zone",
                "--binary", "manual_relay:build-zone",
                "--runtime", "manual_relay:prod-testbed",
                "--telemetry", "manual_relay:prod-testbed",
                "--benchmark", "manual_relay:prod-testbed",
            )
            self.assertEqual(init_out["scenario_archetype"], "S5_ISOLATED_RELAY")
            self.assertEqual(init_out["deliverable_tier"], "Tier-A-Relay")
            run_dir = init_out["run_dir"]

            plan_out = run_ctl("plan", "--run-dir", run_dir)
            self.assertEqual(plan_out["relay_checkpoints"], ["relay_01_collect", "relay_02_build", "relay_03_verify"])

            run_ctl("confirm", "--run-dir", run_dir)

            # Segment 0: local source probe -> transitions to RELAY_WAIT (relay_01_collect)
            step = run_ctl("next", "--run-dir", run_dir)
            self.assertEqual(step["dispatch_nodes"][0]["id"], "n1_probe_local_source")
            rec0 = run_ctl(
                "record",
                "--run-dir", run_dir,
                "--node-id", "n1_probe_local_source",
                "--confidence", "L3_INFERRED",
                "--summary", "Local C++ project fingerprinted",
            )
            self.assertEqual(rec0["state"], "RELAY_WAIT")
            self.assertEqual(rec0["active_relay_checkpoint"], "relay_01_collect")

            # Pack relay_01_collect
            packed1 = run_ctl("relay-pack", "--run-dir", run_dir, "--checkpoint-id", "relay_01_collect")
            self.assertTrue(Path(packed1["script_path"]).is_file())
            self.assertTrue(os.access(packed1["script_path"], os.X_OK))

            # Empty inbox must be rejected cleanly
            bad_ingest = run_ctl("relay-ingest", "--run-dir", run_dir, "--checkpoint-id", "relay_01_collect")
            self.assertEqual(bad_ingest["status"], "incomplete")
            self.assertFalse(bad_ingest["resumed"])

            # Populate required file and ingest -> resumes EXEC_SEGMENT
            (Path(packed1["inbox_dir"]) / "profile_summary.txt").write_text(
                "Overhead  Symbol\n  42.1%   hot_parse\n", encoding="utf-8"
            )
            ok1 = run_ctl("relay-ingest", "--run-dir", run_dir, "--checkpoint-id", "relay_01_collect")
            self.assertEqual(ok1["status"], "verified")
            self.assertTrue(ok1["resumed"])
            self.assertEqual(ok1["state"], "EXEC_SEGMENT")

            # Execute Segment 1 local nodes (whitebox -> plan -> patch) until relay_02_build
            for _ in range(5):
                step = run_ctl("next", "--run-dir", run_dir)
                if step["state"] == "RELAY_WAIT":
                    break
                for n in step["dispatch_nodes"]:
                    run_ctl(
                        "record",
                        "--run-dir", run_dir,
                        "--node-id", n["id"],
                        "--confidence", "L3_INFERRED",
                        "--summary", f"Local {n['id']} done",
                    )

            st2 = run_ctl("status", "--run-dir", run_dir)
            self.assertEqual(st2["state"], "RELAY_WAIT")
            self.assertEqual(st2["active_relay_checkpoint"], "relay_02_build")

            # Pack relay_02_build with patch attached
            packed2 = run_ctl(
                "relay-pack",
                "--run-dir", run_dir,
                "--checkpoint-id", "relay_02_build",
                "--patches", str(dummy_patch),
            )
            self.assertEqual(packed2["patches"], ["opt.patch"])
            self.assertTrue((Path(packed2["handoff_dir"]) / "patches" / "opt.patch").is_file())

            (Path(packed2["inbox_dir"]) / "build.log").write_text("Build succeeded: exit 0\n", encoding="utf-8")
            (Path(packed2["inbox_dir"]) / "disasm_hotspots.txt").write_text("0000: ld1 {v0.4s}, [x0]\n", encoding="utf-8")
            ok2 = run_ctl("relay-ingest", "--run-dir", run_dir, "--checkpoint-id", "relay_02_build")
            self.assertEqual(ok2["status"], "verified")
            self.assertEqual(ok2["state"], "EXEC_SEGMENT")

            # Local static audit -> relay_03_verify
            step = run_ctl("next", "--run-dir", run_dir)
            self.assertEqual(step["dispatch_nodes"][0]["id"], "n6_audit_static_local")
            rec6 = run_ctl(
                "record",
                "--run-dir", run_dir,
                "--node-id", "n6_audit_static_local",
                "--confidence", "L2_STATIC_PROVEN",
                "--summary", "Confirmed NEON vectorization in returned disasm",
            )
            self.assertEqual(rec6["state"], "RELAY_WAIT")
            self.assertEqual(rec6["active_relay_checkpoint"], "relay_03_verify")

            # Pack & ingest relay_03_verify -> local adjudication -> DELIVER
            packed3 = run_ctl("relay-pack", "--run-dir", run_dir, "--checkpoint-id", "relay_03_verify")
            (Path(packed3["inbox_dir"]) / "benchmark_ab.txt").write_text(
                "A=100.0ms B=78.4ms gain=+21.6% tests=PASS\n", encoding="utf-8"
            )
            ok3 = run_ctl("relay-ingest", "--run-dir", run_dir, "--checkpoint-id", "relay_03_verify")
            self.assertEqual(ok3["status"], "verified")
            self.assertEqual(ok3["state"], "EXEC_SEGMENT")

            rec7 = run_ctl(
                "record",
                "--run-dir", run_dir,
                "--node-id", "n7_adjudicate_local",
                "--confidence", "L1_MEASURED",
                "--summary", "Accepted +21.6% net gain with correctness pass",
            )
            self.assertEqual(rec7["state"], "DELIVER")

            ledger = json.loads((Path(run_dir) / "evidence_ledger.json").read_text(encoding="utf-8"))
            self.assertGreaterEqual(len(ledger["entries"]), 8)

    def test_s0_full_direct_recommends_delegation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "CMakeLists.txt").write_text("project(demo)\n", encoding="utf-8")
            (work / "demo.cpp").write_text("int main(){}\n", encoding="utf-8")
            init_out = run_ctl(
                "init",
                "--workdir", str(work),
                "--mode", "guided-pipeline",
                "--problem", "全栈优化",
                "--source", "direct:writable",
                "--build", "direct",
                "--binary", "direct",
                "--runtime", "direct:config_writable",
                "--telemetry", "direct:live_collect",
                "--benchmark", "direct",
            )
            self.assertEqual(init_out["scenario_archetype"], "S0_FULL_DIRECT")
            self.assertEqual(init_out["deliverable_tier"], "Tier-A")
            self.assertEqual(init_out["delegation_candidate"]["recommended_skill"], "kpbot-code-optimizer-workflow")

    def test_query_skills_analyze_offline_deliver_and_export_template(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            folded = work / "cpu.folded"
            td = work / "topdown.csv"
            folded.write_text(
                "main;google::protobuf::internal::TcParser::ParseLoop 450\n"
                "main;je_malloc_default 200\n"
                "main;memcpy 150\n",
                encoding="utf-8",
            )
            td.write_text("Metric,Value\nBackend_Bound,68.5\nMemory_Bound,52.0\nCore_Bound,16.5\n", encoding="utf-8")

            init_out = run_ctl(
                "init", "--workdir", str(work), "--mode", "guided-pipeline",
                "--problem", "离线火焰图与 Top-Down 分析",
                "--source", "absent", "--build", "absent", "--binary", "absent",
                "--runtime", "absent", "--telemetry", "direct:offline_files", "--benchmark", "absent",
                "--offline-files", f"{folded},{td}",
            )
            run_dir = init_out["run_dir"]

            ao = run_ctl("analyze-offline", "--run-dir", run_dir, "--update-manifest")
            self.assertEqual(ao["topdown_diagnosis"]["primary_bottleneck"], "MEMORY_BOUND")
            self.assertIn("protobuf", ao["detected_domain_triggers"])
            self.assertIn("memory", ao["detected_domain_triggers"])
            self.assertTrue(ao["minimal_recollect_cmds"])

            qs = run_ctl("query-skills", "--run-dir", run_dir, "--phase", "diagnose", "--limit", "10")
            self.assertGreater(qs["summary"]["runnable_direct"], 0)
            self.assertGreater(qs["summary"]["blocked_missing_asset"], 0)

            run_ctl("plan", "--run-dir", run_dir)
            run_ctl("confirm", "--run-dir", run_dir)
            while True:
                step = run_ctl("next", "--run-dir", run_dir)
                if step["state"] == "DELIVER":
                    break
                for n in step["dispatch_nodes"]:
                    run_ctl(
                        "record", "--run-dir", run_dir, "--node-id", n["id"],
                        "--confidence", "L3_INFERRED", "--summary", f"Done {n['id']}",
                    )

            rep = run_ctl("deliver", "--run-dir", run_dir)
            rep_text = Path(rep["report_path"]).read_text(encoding="utf-8")
            self.assertIn("MEMORY_BOUND", rep_text)
            self.assertIn("TcParser::ParseLoop", rep_text)
            self.assertIn("L3_INFERRED", rep_text)

            tmpl = run_ctl("export-template", "--run-dir", run_dir, "--name", "offline-pb")
            tmpl_data = json.loads(Path(tmpl["template_path"]).read_text(encoding="utf-8"))
            self.assertEqual(tmpl_data["scenario_archetype"], "S1_OFFLINE_TELEMETRY")
            self.assertGreaterEqual(len(tmpl_data["nodes"]), 4)

    def test_shipped_templates_and_tier_a_canary_cases(self) -> None:
        tmpl_dir = REPO / "skills" / "workflows" / "kpbot-adaptive-optimizer" / "templates"
        for name in (
            "s1-offline-telemetry.json",
            "s2-source-only.json",
            "s3-runtime-blackbox.json",
            "s4-dualtrack-no-build.json",
            "s5-isolated-relay.json",
        ):
            data = json.loads((tmpl_dir / name).read_text(encoding="utf-8"))
            self.assertTrue(data["nodes"], name)

        cases_dir = REPO / "skills" / "workflows" / "kpbot-adaptive-optimizer" / "cases"
        for case_name in ("s1-offline-and-s4-dualtrack", "s5-isolated-relay-handoff"):
            case_path = cases_dir / case_name
            proc = subprocess.run(
                [sys.executable, str(case_path / "run.py")],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(proc.returncode, 0)
            res = json.loads((case_path / "results" / "result.json").read_text(encoding="utf-8"))
            self.assertTrue(res["success"], f"{case_name}: {res}")
            # Clean transient canary result directory
            (case_path / "results" / "result.json").unlink()
            (case_path / "results").rmdir()

    def test_word_boundary_perf_stat_parsing_and_standalone_live_scan(self) -> None:
        import shutil

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. Verify perf_report.txt does NOT falsely trigger onnxruntime ("ort" in "report")
            #    and perf stat -d + Go runtime symbols are parsed cleanly.
            work = root / "nomad_work"
            work.mkdir()
            folded = work / "nomad_pid990931.folded"
            folded.write_text(
                "nomad;runtime.schedule;finish_task_switch.isra.0 658\n"
                "nomad;runtime.gcBgMarkWorker;runtime.gcDrain 27\n"
                "nomad;runtime.findRunnable;runtime.stealWork 12\n",
                encoding="utf-8",
            )
            pstat = work / "nomad_pid990931_perf_stat.txt"
            pstat.write_text(
                " Performance counter stats for process id '990931':\n"
                "   2501 context-switches # 17.742 K/sec\n"
                "   448059563 instructions # 1.37 insn per cycle\n"
                "   1460286 LLC-load-misses # 83.42% of all LL-cache accesses\n",
                encoding="utf-8",
            )
            prep = work / "nomad_pid990931_perf_report.txt"
            prep.write_text("  80.34%  nomad  [kernel.kallsyms]  [k] finish_task_switch.isra.0\n", encoding="utf-8")

            # 2. Simulate standalone project install (.claude/skills/...) with NO catalog/capabilities.json
            skills_root = work / ".claude" / "skills"
            installed_skill = skills_root / "kpbot-adaptive-optimizer"
            shutil.copytree(REPO / "skills" / "workflows" / "kpbot-adaptive-optimizer" / "scripts", installed_skill / "scripts")
            # Add minimal sibling installed skills for live-scan, including:
            # - multiline `description: >` and `description: |` frontmatter (must NOT degrade to '>'/'|')
            # - a real optimize-layer skill (`3fs-hotspot-code-optimization`) with `skill.yaml` requiring source/mutate_code
            #   (must be BLOCKED in S1 offline mode, NOT treated as zero-asset readonly!)
            # - an unknown skill without skill.yaml (must fail-closed in S1 offline mode!)
            for sid, md_text, yaml_text in (
                (
                    "flamegraph-parsing",
                    "---\nname: flamegraph-parsing\ndescription: >\n  Parse offline flamegraph SVG and folded stacks\n  for hotspot breakdown.\n---\n",
                    "id: flamegraph-parsing\ntype: tool\nlayer: both\n",
                ),
                (
                    "topdown-analysis-advisor",
                    "---\nname: topdown-analysis-advisor\ndescription: |\n  Analyze offline Top-Down microarchitecture metrics\n  without live runtime.\n---\n",
                    "id: topdown-analysis-advisor\ntype: tool\nlayer: both\n",
                ),
                (
                    "adversarial-review",
                    "---\nname: adversarial-review\ndescription: Adversarial review gate\n---\n",
                    "id: adversarial-review\ntype: tool\nlayer: both\n",
                ),
                (
                    "opt-quantify-and-decide",
                    "---\nname: opt-quantify-and-decide\ndescription: Quantify and prioritize optimization plan\n---\n",
                    "id: opt-quantify-and-decide\ntype: tool\nlayer: both\n",
                ),
                (
                    "3fs-hotspot-code-optimization",
                    "---\nname: 3fs-hotspot-code-optimization\ndescription: >\n  3FS C++ hotspot code optimization and vectorization\n  requiring source tree.\n---\n",
                    "id: 3fs-hotspot-code-optimization\ntype: tool\nlayer: optimize\ndomain: database-storage\nsubdomain: parallel-fs\n",
                ),
                (
                    "unknown-custom-mutator",
                    "---\nname: unknown-custom-mutator\ndescription: |\n  Custom internal helper with no asset contract.\n---\n",
                    None,
                ),
            ):
                sdir = skills_root / sid
                sdir.mkdir(parents=True, exist_ok=True)
                (sdir / "SKILL.md").write_text(md_text, encoding="utf-8")
                if yaml_text is not None:
                    (sdir / "skill.yaml").write_text(yaml_text, encoding="utf-8")

            installed_ctl = installed_skill / "scripts" / "adaptive_ctl.py"

            def run_installed(*args: str) -> dict:
                proc = subprocess.run([sys.executable, str(installed_ctl), *args], capture_output=True, text=True, check=True)
                return json.loads(proc.stdout)

            init_out = run_installed(
                "init", "--workdir", str(work), "--mode", "guided-pipeline",
                "--problem", "分析 nomad 火焰图与 perf stat 热点 3fs hotspot code optimization",
                "--source", "absent", "--build", "absent", "--binary", "absent",
                "--runtime", "absent", "--telemetry", "direct:offline_files", "--benchmark", "absent",
                "--offline-files", f"{folded},{pstat},{prep}",
            )
            self.assertNotIn("onnxruntime", init_out["domain_hints"])

            run_dir = init_out["run_dir"]
            ao = run_installed("analyze-offline", "--run-dir", run_dir, "--update-manifest")
            self.assertAlmostEqual(ao["perf_stat_metrics"]["ipc"], 1.37)
            self.assertAlmostEqual(ao["perf_stat_metrics"]["llc_load_miss_pct"], 83.42)
            self.assertAlmostEqual(ao["perf_stat_metrics"]["context_switches_per_sec"], 17742.0)
            self.assertIn("golang", ao["detected_domain_triggers"])
            self.assertIn("concurrency", ao["detected_domain_triggers"])
            self.assertIn("memory", ao["detected_domain_triggers"])
            self.assertTrue(any("pidstat -wt" in cmd for cmd in ao["minimal_recollect_cmds"]))

            # Verify live-scan respects multiline descriptions, reads skill.yaml, and fails closed
            qs = run_installed("query-skills", "--run-dir", run_dir, "--limit", "20")
            direct_ids = {x["id"] for x in qs["buckets"]["runnable_direct"]}
            blocked_ids = {x["id"] for x in qs["buckets"]["blocked_missing_asset"]}
            self.assertIn("flamegraph-parsing", direct_ids)
            self.assertIn("topdown-analysis-advisor", direct_ids)
            self.assertNotIn("3fs-hotspot-code-optimization", direct_ids)
            self.assertIn("3fs-hotspot-code-optimization", blocked_ids)
            self.assertNotIn("unknown-custom-mutator", direct_ids)
            self.assertIn("unknown-custom-mutator", blocked_ids)

            # Verify multiline `description: >` and `|` parsed cleanly (never '>' or '|')
            sys.path.insert(0, str(installed_skill / "scripts"))
            import importlib
            wc = importlib.import_module("workflow_composer")
            scanned = wc._live_scan_installed_skills(skills_root)
            scanned_by_id = {s["id"]: s for s in scanned["skills"]}
            self.assertNotIn(scanned_by_id["flamegraph-parsing"]["when"], (">", "|", ""))
            self.assertIn("hotspot", scanned_by_id["flamegraph-parsing"]["tags"])
            self.assertNotIn(scanned_by_id["topdown-analysis-advisor"]["when"], (">", "|", ""))
            self.assertIn("microarchitecture", scanned_by_id["topdown-analysis-advisor"]["tags"])

            # Plan must succeed via standalone live-scan, disclose capability_source=live_scan,
            # and NEVER inject 3fs-hotspot-code-optimization in S1 offline mode
            plan_out = run_installed("plan", "--run-dir", run_dir)
            self.assertEqual(plan_out["scenario_archetype"], "S1_OFFLINE_TELEMETRY")
            self.assertEqual(plan_out["capability_source"], "live_scan")
            self.assertGreaterEqual(plan_out["node_count"], 5)
            wf_md = Path(plan_out["workflow_md"]).read_text(encoding="utf-8")
            self.assertIn("live_scan", wf_md)
            wf_json = json.loads((Path(run_dir) / "dynamic_workflow.json").read_text(encoding="utf-8"))
            self.assertNotIn("3fs-hotspot-code-optimization", [n["skill_id"] for n in wf_json["nodes"]])

            rep = run_installed("deliver", "--run-dir", run_dir)
            rep_text = Path(rep["report_path"]).read_text(encoding="utf-8")
            self.assertIn("llc_load_miss_pct=83.42", rep_text)
            self.assertIn("pidstat -wt", rep_text)

    def test_pr_review_hardening_guards(self) -> None:
        # 1. No-PyYAML pure-stdlib byte-idempotence of build_capability_index.py --check
        no_yaml_cmd = (
            "import sys; sys.modules['yaml'] = None; "
            "import runpy; sys.argv = ['build_capability_index.py', '--check']; "
            "runpy.run_path('tools/build_capability_index.py', run_name='__main__')"
        )
        proc = subprocess.run([sys.executable, "-c", no_yaml_cmd], cwd=str(REPO), capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, f"no-PyYAML --check failed: {proc.stderr}")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # 2. Missing --workdir must fail fast (non-zero exit)
            bad_init = subprocess.run(
                [sys.executable, str(CTL), "init", "--workdir", str(root / "does_not_exist"), "--mode", "interactive"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(bad_init.returncode, 0)

            # 3. Common filenames must NOT trigger false domain hints (report/sort/decode/vectorize/channel/announce)
            fp_dir = root / "common_files"
            fp_dir.mkdir()
            for fname in ("report.c", "sort.cpp", "decode.c", "vectorize.c", "channel.h", "announce.txt"):
                (fp_dir / fname).write_text("// benign file\n", encoding="utf-8")
            fp_init = run_ctl(
                "init", "--workdir", str(fp_dir), "--mode", "guided-pipeline",
                "--problem", "排查通用 C++ 热点",
                "--source", "direct:writable", "--build", "absent", "--binary", "absent",
                "--runtime", "absent", "--telemetry", "absent", "--benchmark", "absent",
            )
            for false_domain in ("onnxruntime", "vllm", "faiss"):
                self.assertNotIn(false_domain, fp_init["domain_hints"])

            run_dir = fp_init["run_dir"]
            run_ctl("plan", "--run-dir", run_dir)

            # 4. record must reject before confirm (USER_CONFIRM) and out-of-order depends_on
            bad_state_rec = subprocess.run(
                [sys.executable, str(CTL), "record", "--run-dir", run_dir, "--node-id", "n1_probe_source",
                 "--confidence", "L3_INFERRED", "--summary", "premature"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(bad_state_rec.returncode, 0)

            run_ctl("confirm", "--run-dir", run_dir)
            bad_order_rec = subprocess.run(
                [sys.executable, str(CTL), "record", "--run-dir", run_dir, "--node-id", "n5_act_patch",
                 "--confidence", "L3_INFERRED", "--summary", "skip deps"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(bad_order_rec.returncode, 0)

            # 5. render-html must not use unsafe innerHTML interpolation
            xss_work = root / "xss_proj"
            xss_work.mkdir()
            (xss_work / "a.cpp").write_text("int f(){return 0;}\n", encoding="utf-8")
            xss_init = run_ctl(
                "init", "--workdir", str(xss_work), "--mode", "guided-pipeline",
                "--problem", "</pre><img src=x onerror=alert(1)>",
                "--source", "direct:writable",
                "--build", "manual_relay:<script>evil()</script>",
                "--runtime", "manual_relay:prod-zone",
                "--benchmark", "manual_relay:prod-zone",
            )
            run_ctl("plan", "--run-dir", xss_init["run_dir"])
            html_out = run_ctl("render-html", "--run-dir", xss_init["run_dir"])
            html_text = Path(html_out["html_path"]).read_text(encoding="utf-8")
            self.assertNotIn(".innerHTML =", html_text)
            self.assertIn(".textContent =", html_text)

            # 6. relay-ingest must validate optional contains/json_fields, keep extra_files separate,
            #    and record L3_INFERRED + pending_adjudication=True (never L1_MEASURED on raw upload)
            run_ctl("confirm", "--run-dir", xss_init["run_dir"])
            run_ctl(
                "record", "--run-dir", xss_init["run_dir"], "--node-id", "n1_probe_local_source",
                "--confidence", "L3_INFERRED", "--summary", "probed",
            )
            packed = run_ctl("relay-pack", "--run-dir", xss_init["run_dir"], "--checkpoint-id", "relay_01_collect")
            exp_path = Path(packed["handoff_dir"]) / "expected_outputs.json"
            exp_rules = json.loads(exp_path.read_text(encoding="utf-8"))
            exp_rules[0]["contains"] = ["Overhead"]
            exp_rules.append({"filename": "meta.json", "required": True, "min_bytes": 2, "json_fields": ["host", "pid"]})
            exp_path.write_text(json.dumps(exp_rules, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            inbox = Path(packed["inbox_dir"])
            (inbox / "profile_summary.txt").write_text("invalid content without expected header\n", encoding="utf-8")
            (inbox / "meta.json").write_text('{"host": "kp1"}\n', encoding="utf-8")
            bad_fmt = run_ctl("relay-ingest", "--run-dir", xss_init["run_dir"], "--checkpoint-id", "relay_01_collect")
            self.assertEqual(bad_fmt["status"], "incomplete")
            self.assertEqual(len(bad_fmt["invalid_format"]), 2)

            (inbox / "profile_summary.txt").write_text("Overhead  Symbol\n 42.0%  hot_fn\n", encoding="utf-8")
            (inbox / "meta.json").write_text('{"host": "kp1", "pid": 123}\n', encoding="utf-8")
            (inbox / "random_note.txt").write_text("untracked extra note\n", encoding="utf-8")
            ok_fmt = run_ctl("relay-ingest", "--run-dir", xss_init["run_dir"], "--checkpoint-id", "relay_01_collect")
            self.assertEqual(ok_fmt["status"], "verified")
            self.assertEqual([f["filename"] for f in ok_fmt["extra_files"]], ["random_note.txt"])
            self.assertNotIn("random_note.txt", [f["filename"] for f in ok_fmt["verified_files"]])

            ledger = json.loads((Path(xss_init["run_dir"]) / "evidence_ledger.json").read_text(encoding="utf-8"))
            relay_entry = next(e for e in ledger["entries"] if e["node_id"] == "relay_01_collect")
            self.assertEqual(relay_entry["confidence"], "L3_INFERRED")
            self.assertTrue(relay_entry["pending_adjudication"])

    def test_live_scan_zero_drift_against_catalog_across_all_skills(self) -> None:
        """Verify standalone live-scan matches catalog/capabilities.json across all 603 skills
        with zero execution.mode / requires_assets drift and zero S2 runtime/orchestrate leaks.
        """
        import importlib
        import shutil

        sys.path.insert(0, str(REPO / "skills" / "workflows" / "kpbot-adaptive-optimizer" / "scripts"))
        sys.path.insert(0, str(REPO / "tools"))
        wc = importlib.reload(importlib.import_module("workflow_composer"))
        bci = importlib.import_module("build_capability_index")

        # 1. Override tables must remain 100% identical (single source of truth check)
        self.assertEqual(wc.LIVE_SCAN_ADAPTIVE_OVERRIDES, bci.ADAPTIVE_OVERRIDES)

        # 2. Scan a real full skill layout with SKILL.md + skill.yaml and compare every skill against catalog
        catalog = json.loads(CAP_PATH.read_text(encoding="utf-8")) if CAP_PATH.is_file() else bci.build_index(REPO)
        catalog_by_id = {s["id"]: s for s in catalog["skills"]}
        import catalog_select
        skills_list, _ = catalog_select.read_catalog(REPO, use_cache=True)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for s in skills_list:
                src = REPO / s["source"]
                dst = root / s["id"]
                dst.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src / "SKILL.md", dst / "SKILL.md")
                if (src / "skill.yaml").is_file():
                    shutil.copy2(src / "skill.yaml", dst / "skill.yaml")

            scanned = wc._live_scan_installed_skills(root)
            scanned_by_id = {s["id"]: s for s in scanned["skills"]}
            self.assertEqual(set(scanned_by_id), set(catalog_by_id))

            for sid, cat_rec in catalog_by_id.items():
                ls_rec = scanned_by_id[sid]
                self.assertNotIn(ls_rec["when"].strip(), (">", "|", ">-", "|-"), sid)
                self.assertEqual(ls_rec["execution"]["mode"], cat_rec["execution"]["mode"], f"mode drift: {sid}")
                self.assertEqual(
                    ls_rec["execution"]["mutates_environment"],
                    cat_rec["execution"]["mutates_environment"],
                    f"mutates_environment drift: {sid}",
                )
                self.assertEqual(
                    ls_rec["execution"]["spawns_subtasks"],
                    cat_rec["execution"]["spawns_subtasks"],
                    f"spawns_subtasks drift: {sid}",
                )
                self.assertEqual(
                    ls_rec["adaptive"]["requires_assets"],
                    cat_rec["adaptive"]["requires_assets"],
                    f"requires_assets drift: {sid}",
                )

            # 3. Verify S2 (source present, runtime absent) blocks rocksdb-tcmalloc-optimization
            #    and never injects orchestrate workflow `performance-library-selection` as a leaf act node
            for problem, forbidden_skill in (
                ("只有源码，优化 rocksdb tcmalloc 内存分配性能", "rocksdb-tcmalloc-optimization"),
                ("只有源码，做 performance-library-selection 性能库选型", "performance-library-selection"),
            ):
                s2_manifest = {
                    "run_id": "s2-drift-check",
                    "interaction_mode": "guided-pipeline",
                    "problem_statement": problem,
                    "domain_hints": ["rocksdb", "memory"] if "rocksdb" in problem else [],
                    "languages": ["c_cpp"],
                    "assets": {
                        "source": {"state": "direct", "access": "writable"},
                        "build": {"state": "absent"},
                        "binary": {"state": "absent"},
                        "runtime": {"state": "absent"},
                        "telemetry": {"state": "absent"},
                        "benchmark": {"state": "absent"},
                    },
                    "scenario_archetype": "S2_SOURCE_ONLY",
                    "deliverable_tier": "Tier-C",
                }
                ls_wf = wc.compose_workflow(s2_manifest, scanned)
                cat_wf = wc.compose_workflow(s2_manifest, catalog)
                self.assertEqual(ls_wf["capability_filter_summary"], cat_wf["capability_filter_summary"])
                self.assertNotIn(forbidden_skill, [n["skill_id"] for n in ls_wf["nodes"]])


if __name__ == "__main__":
    unittest.main()
