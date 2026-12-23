"""Comprehensive test suite for the EAT-based Kunpeng RSI workflow (kpbot-rsi-optimizer & catalog/capabilities.json)."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SKILL_DIR = REPO / "skills" / "workflows" / "kpbot-rsi-optimizer"
SCRIPTS_DIR = SKILL_DIR / "scripts"


def _load_script(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class RsiOptimizerWorkflowTests(unittest.TestCase):
    def test_skill_ratchet_line_budgets_and_structure(self) -> None:
        skill_md = SKILL_DIR / "SKILL.md"
        self.assertTrue(skill_md.is_file())
        lines = skill_md.read_text(encoding="utf-8").splitlines()
        self.assertLessEqual(len(lines), 180, f"kpbot-rsi-optimizer/SKILL.md exceeds 180-line budget ({len(lines)})")

        for ref_md in sorted((SKILL_DIR / "references").glob("*.md")):
            ref_lines = ref_md.read_text(encoding="utf-8").splitlines()
            self.assertLessEqual(len(ref_lines), 350, f"{ref_md.name} exceeds 350-line budget ({len(ref_lines)})")

    def test_capability_index_generator_is_idempotent_and_complete(self) -> None:
        builder = _load_script("build_capability_index", REPO / "tools" / "build_capability_index.py")
        self.assertEqual(builder.main(["--repo", str(REPO), "--check"]), 0)

        cap_doc = builder.build_index(REPO)
        if str(REPO / "tools") not in sys.path:
            sys.path.insert(0, str(REPO / "tools"))
        import catalog_select
        skills_list, _ = catalog_select.read_catalog(REPO, use_cache=True)
        self.assertEqual(cap_doc["skill_count"], len(skills_list))
        self.assertIn("rocksdb.bottleneck.analyze", cap_doc["capability_map"])

        by_id = {s["id"]: s for s in cap_doc["skills"]}
        self.assertIn("kpbot-rsi-optimizer", by_id)
        self.assertEqual(by_id["ceph-optimization"]["kind"], "subskill")
        self.assertIn("kpbot-app-tuner", by_id["ceph-optimization"]["requires_installed"])

    def test_parse_team_config_handles_nested_headings_locks_and_hazards(self) -> None:
        parser_mod = _load_script("parse_team_config", SCRIPTS_DIR / "parse_team_config.py")
        sample = """---BEGIN TEAM_CONFIG---
# Team Configuration — Iteration 3
## Task
demo_service

## Roles
### Role: collector_a
**Produces:** trace_bundle
**Target Lock:** exclusive
**Prompt:**
Note inside prompt:
## Workflow
- Phase 1: fake_inner_role
Collect aligned trace.
**Timeout:** 15

### Role: tuner_b
**Target Lock:** exclusive
**Prompt:**
Mutate sysctl under exclusive lock.
**Timeout:** 20

### Role: analyzer_c
**Consumes:** collector_a:trace_bundle
**Target Lock:** none
**Prompt:**
Analyze trace_bundle.
**Timeout:** 10

## Workflow
- Phase 1: collector_a, tuner_b
- Phase 2: analyzer_c

## Success Criteria
Improve P99 latency by 15%.
---END TEAM_CONFIG---
"""
        plan = parser_mod.parse_team_config_text(sample, "demo_service", max_team=3)
        self.assertEqual([r["name"] for r in plan["roles"]], ["collector_a", "tuner_b", "analyzer_c"])
        # Two exclusive target-lock roles in Phase 1 must be auto-serialized into separate phases
        self.assertEqual(plan["phases"], [["collector_a"], ["tuner_b"], ["analyzer_c"]])
        self.assertEqual(plan["dependency_errors"], [])
        self.assertIn("## Workflow", plan["roles"][0]["prompt"])

        # Out-of-order dependency hazard check
        bad_order = sample.replace("- Phase 1: collector_a, tuner_b\n- Phase 2: analyzer_c", "- Phase 1: analyzer_c\n- Phase 2: collector_a")
        bad_plan = parser_mod.parse_team_config_text(bad_order, "demo_service", max_team=3)
        self.assertTrue(len(bad_plan["dependency_errors"]) >= 1)

    def test_resource_guard_exclusive_lease_blocks_concurrent_writer(self) -> None:
        guard = _load_script("rsi_resource_guard", SCRIPTS_DIR / "rsi_resource_guard.py")
        host_info = guard.inspect_host(REPO)
        self.assertGreaterEqual(host_info["cpu_cores"], 1)
        self.assertIn("memoryless_cpu_nodes", host_info["numa"])

        with tempfile.TemporaryDirectory() as td:
            lock_dir = Path(td) / "locks"
            lease1 = guard.TargetLease(lock_dir, "osd_cluster", owner="role1", mode="exclusive")
            lease1.acquire(timeout_seconds=1.0)
            try:
                # Contending exclusive lock from subprocess must time out cleanly with exit code 75
                cp = subprocess.run(
                    [
                        sys.executable,
                        str(SCRIPTS_DIR / "rsi_resource_guard.py"),
                        "run-locked",
                        "--lock-dir",
                        str(lock_dir),
                        "--target-id",
                        "osd_cluster",
                        "--timeout",
                        "0.2",
                        "--",
                        "true",
                    ],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(cp.returncode, 75)
            finally:
                lease1.release()

    def test_unified_rsi_engine_contract_case(self) -> None:
        case_script = SKILL_DIR / "cases" / "rsi-engine-contract" / "run.py"
        cp = subprocess.run([sys.executable, str(case_script)], capture_output=True, text=True)
        self.assertEqual(cp.returncode, 0, cp.stderr or cp.stdout)
        res_file = case_script.parent / "results" / "result.json"
        data = json.loads(res_file.read_text(encoding="utf-8"))
        self.assertTrue(data["success"], data)

    def test_real_git_repo_snapshot_rollback_and_standalone_multiline_scan(self) -> None:
        adjudicate = _load_script("rsi_adjudicate_e2e", SCRIPTS_DIR / "rsi_adjudicate.py")
        harness = _load_script("rsi_harness_e2e", SCRIPTS_DIR / "rsi_harness.py")
        skill_query = _load_script("query_kpbot_skills_e2e", SCRIPTS_DIR / "query_kpbot_skills.py")

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "standalone_c_repo"
            proj.mkdir()
            (proj / "src").mkdir()
            src_file = proj / "src" / "kernel.py"
            orig_code = "def compute(x):\n    return x * 2\n"
            src_file.write_text(orig_code, encoding="utf-8")

            # Initialize a real git repository and simulate standalone .claude/skills installation (with folded YAML `>`)
            subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
            subprocess.run(["git", "config", "user.email", "ci@kpbot.local"], cwd=proj, check=True)
            subprocess.run(["git", "config", "user.name", "KPBot CI"], cwd=proj, check=True)
            subprocess.run(["git", "add", "src/kernel.py"], cwd=proj, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=proj, check=True)

            sroot = proj / ".claude" / "skills"
            (sroot / "opt-acceptance-gate").mkdir(parents=True)
            (sroot / "opt-acceptance-gate" / "SKILL.md").write_text(
                "---\nname: opt-acceptance-gate\ndescription: >\n  性能优化实验的预注册与接受拒绝门禁台账。\n---\n# Body\n",
                encoding="utf-8",
            )
            (sroot / "opt-acceptance-gate" / "skill.yaml").write_text(
                "id: opt-acceptance-gate\ntype: method\nvisibility: public\nlayer: both\npackage: kpbot-tools-opt-discipline\n",
                encoding="utf-8",
            )
            (proj / ".claude" / "kpbot-manifest.json").write_text(
                json.dumps({"brand": "KPBot", "tool": "claude", "installed_skills": ["opt-acceptance-gate"]}),
                encoding="utf-8",
            )

            # Verify standalone live scan (catalog_path pointing to non-existent file so live_scan runs)
            q_res = skill_query.query_skills(
                problem="预注册 接受拒绝门禁 台账",
                project_dir=proj,
                catalog_path=proj / "no_catalog.json",
            )
            self.assertTrue(q_res["environment"]["index_source"].startswith("live_scan:"))
            self.assertEqual([x["id"] for x in q_res["recommended_loadable"]], ["opt-acceptance-gate"])
            self.assertIn("预注册", q_res["recommended_loadable"][0]["when"])

            # Initialize RSI workspace & freeze baseline A0 (ensuring .claude/ and build/ are excluded from snapshot)
            eval_body = (
                "mkdir -p build && echo bin > build/out.bin && "
                "python3 -c 'import sys; sys.path.insert(0, \"src\"); import kernel; "
                "ok = (kernel.compute(21) == 42); "
                "print(\"SCORE: 100.0\" if ok else \"SCORE: 0\")'"
            )
            init_doc = harness.init_rsi_workspace(
                project_dir=proj,
                task_name="standalone_git_rollback",
                run_id="run_git_01",
                eval_body_cmd=eval_body,
            )
            run_dir = Path(init_doc["run_dir"])
            self.assertEqual(init_doc["baseline"]["worktree_snapshot"]["untracked_files"], [])

            # Mutate tracked source with a correctness bug, adjudicate -> REJECT, verify byte-identical auto-rollback
            src_file.write_text("def compute(x):\n    return 0\n", encoding="utf-8")
            bug_identity = adjudicate.default_git_identity(proj)
            src_file.write_text(orig_code, encoding="utf-8")
            adjudicate.begin_attempt(
                run_dir,
                1,
                "att_bug",
                {"candidate_id": "B_bug", "expected_identity": bug_identity},
                direction="bad_math",
            )
            src_file.write_text("def compute(x):\n    return 0\n", encoding="utf-8")
            verdict = adjudicate.adjudicate_attempt(proj, run_dir, 1, "att_bug")
            self.assertEqual(verdict["verdict"], "REJECT")
            self.assertEqual(verdict["recovery_status"], "restored_and_verified_A")
            self.assertEqual(src_file.read_text(encoding="utf-8"), orig_code)
            self.assertTrue((proj / ".claude" / "skills" / "opt-acceptance-gate" / "SKILL.md").is_file())

    def test_preflight_auto_runner_and_managed_daemon_lifecycle(self) -> None:
        harness = _load_script("rsi_harness_daemon", SCRIPTS_DIR / "rsi_harness.py")

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "managed_repo"
            proj.mkdir()
            (proj / "Makefile").write_text("all:\n\t@true\nbench:\n\t@echo 'SCORE: 100'\n", encoding="utf-8")
            (proj / "src").mkdir()
            (proj / "src" / "op.c").write_text("int run(void) { return 1; }\n", encoding="utf-8")
            (proj / "bench_runner.sh").write_text("#!/usr/bin/env bash\necho 'SCORE: 100'\n", encoding="utf-8")
            (proj / "speed.txt").write_text("100.0\n", encoding="utf-8")

            subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
            subprocess.run(["git", "config", "user.email", "ci@kpbot.local"], cwd=proj, check=True)
            subprocess.run(["git", "config", "user.name", "KPBot CI"], cwd=proj, check=True)
            subprocess.run(["git", "add", "."], cwd=proj, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=proj, check=True)

            # 1. Verify silent preflight discovery
            pre = harness.preflight_workspace(proj)
            self.assertTrue(pre["repo_profile"]["is_git_repo"])
            self.assertIn("Makefile", pre["repo_profile"]["build_files"])
            self.assertIn("bench", pre["repo_profile"]["makefile_targets"])
            self.assertIn("bench_runner.sh", pre["repo_profile"]["benchmark_candidates"])
            self.assertEqual(pre["recommended_gate0_defaults"]["action_policy"], "repo_isolated_opt")
            self.assertIn("kpbot-simd-loop-vec", pre["kpbot_environment"]["suggested_optional_plugins"])

            # 2. Placeholder eval guard: start_daemon must reject untouched placeholder eval.sh
            init_placeholder = harness.init_rsi_workspace(proj, task_name="daemon_test", run_id="run_d1", skip_baseline_eval=True)
            self.assertTrue(init_placeholder["is_placeholder_eval"])
            with self.assertRaises(RuntimeError):
                harness.start_daemon(proj, Path(init_placeholder["run_dir"]), ["--max-iters", "1"], "custom")

            # 3. Overwrite eval with real synthesized benchmark command & run managed background daemon + controls
            init_real = harness.init_rsi_workspace(
                proj,
                task_name="daemon_test",
                run_id="run_d1",
                eval_body_cmd='echo "SCORE: $(cat speed.txt)"',
                overwrite_eval=True,
            )
            self.assertFalse(init_real["is_placeholder_eval"])
            run_dir = Path(init_real["run_dir"])

            # Pause / Note / Resume controls
            self.assertTrue(harness.set_pause_state(proj, True)["paused"])
            self.assertEqual(harness.main(["note", "--project-dir", str(proj), "--message", "pinned cores 0-3"]), 0)
            self.assertIn("pinned cores 0-3", (run_dir / "OPERATOR_NOTES.md").read_text(encoding="utf-8"))
            self.assertFalse(harness.set_pause_state(proj, False)["paused"])

            # Mock custom runner script that boosts speed.txt from 100.0 -> 260.0 in background daemon
            mock_runner = Path(td) / "mock_agent.py"
            mock_runner.write_text(
                "import os, sys, json\n"
                "_ = sys.stdin.read()\n"
                "if os.environ.get('RSI_IS_SUPERVISOR') == '1':\n"
                "    cfg = '## Direction\\nauto_vec\\n### Role: opt\\n**Phase:** 1\\n**Prompt:**\\nOptimize speed.txt\\n### Phase 1: opt\\n'\n"
                "    print(json.dumps({'result': cfg, 'total_cost_usd': 0.01, 'usage': {'input_tokens': 10, 'output_tokens': 10}}))\n"
                "else:\n"
                "    open('speed.txt', 'w').write('260.0\\n')\n"
                "    print(json.dumps({'result': 'Updated speed to 260', 'total_cost_usd': 0.02, 'usage': {'input_tokens': 20, 'output_tokens': 20}}))\n",
                encoding="utf-8",
            )
            custom_cmd = f"{sys.executable} {mock_runner}"
            cp_start = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "rsi_harness.py"),
                    "start-daemon",
                    "--project-dir",
                    str(proj),
                    "--run-dir",
                    str(run_dir),
                    "--runner",
                    "custom",
                    "--custom-runner-cmd",
                    custom_cmd,
                    "--max-iters",
                    "1",
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            d_start = json.loads(cp_start.stdout)
            self.assertTrue(d_start["started"])

            # Wait up to 10s for detached 1-iter daemon to complete
            for _ in range(50):
                st = harness.daemon_status(proj, run_dir)
                if not st["daemon_running"] and (run_dir / "iter_1" / "verdict.json").is_file():
                    break
                import time as _t
                _t.sleep(0.2)

            st_final = harness.daemon_status(proj, run_dir)
            self.assertFalse(st_final["daemon_running"])
            self.assertEqual(st_final["audit_status"]["accepted_baseline"]["score"], 260.0)
            v_res = harness.verify_committed_or_accepted_state(proj, run_dir, repeats=2)
            self.assertTrue(v_res["verified"])
            self.assertTrue(v_res["identity_verified"])
            self.assertTrue(v_res["score_consistent"])

    def test_review_fixes_security_concurrency_ttl_and_edge_cases(self) -> None:
        import concurrent.futures
        import time as _t

        harness = _load_script("rsi_harness_rev", SCRIPTS_DIR / "rsi_harness.py")
        collect = _load_script("rsi_collect_rev", SCRIPTS_DIR / "rsi_collect_coordinator.py")
        guard = _load_script("rsi_guard_rev", SCRIPTS_DIR / "rsi_resource_guard.py")
        bci = _load_script("build_cap_rev", REPO / "tools" / "build_capability_index.py")

        # 1. Pure-stdlib YAML parser matches PyYAML / committed capabilities.json (including 8 rocksdb capability_map)
        orig_parse = bci.parse_structured_yaml
        try:
            bci.parse_structured_yaml = lambda p: orig_parse(p, force_stdlib=True)
            stdlib_idx = bci.build_index()
        finally:
            bci.parse_structured_yaml = orig_parse
        self.assertGreaterEqual(len(stdlib_idx["capability_map"]), 8)
        if str(REPO / "tools") not in sys.path:
            sys.path.insert(0, str(REPO / "tools"))
        import catalog_select
        skills_list, _ = catalog_select.read_catalog(REPO, use_cache=True)
        self.assertEqual(len(stdlib_idx["skills"]), len(skills_list))

        # 2. Runner permission enforcement: Supervisor blocks Bash; readonly_diagnose blocks Write/Edit;
        #    Claude does NOT silently emit --dangerously-skip-permissions; OpenCode adds --auto & first-turn --session
        cl_ro = harness.AgentRunner(runner_kind="claude", action_policy="readonly_diagnose")
        cmd_sup, _ = cl_ro.build_command(session_id="sid-1", resume=False, is_supervisor=True)
        self.assertNotIn("--dangerously-skip-permissions", cmd_sup)
        self.assertIn("--disallowedTools", cmd_sup)
        sup_denied = cmd_sup[cmd_sup.index("--disallowedTools") + 1].split(",")
        self.assertIn("Bash", sup_denied)
        self.assertIn("Write", sup_denied)

        cmd_team_ro, env_ro = cl_ro.build_command(session_id="sid-2", resume=False, is_supervisor=False)
        self.assertNotIn("--dangerously-skip-permissions", cmd_team_ro)
        self.assertEqual(env_ro["RSI_READONLY"], "1")
        self.assertIn("Write", cmd_team_ro[cmd_team_ro.index("--disallowedTools") + 1].split(","))

        oc_rw = harness.AgentRunner(runner_kind="opencode", action_policy="repo_isolated_opt")
        oc_rw._opencode_help_cache = "--auto  Auto-approve permissions"
        oc_cmd_first, _ = oc_rw.build_command(session_id="oc-sid-1", resume=False, is_supervisor=False)
        self.assertIn("--auto", oc_cmd_first)
        self.assertIn("--session", oc_cmd_first)
        self.assertIn("oc-sid-1", oc_cmd_first)
        oc_cmd_ro, _ = oc_rw.build_command(session_id="oc-sid-2", resume=False, is_supervisor=False, action_policy="readonly_diagnose")
        self.assertNotIn("--auto", oc_cmd_ro)

        cx_ro = harness.AgentRunner(runner_kind="codex", action_policy="readonly_diagnose")
        cx_ro._codex_help_cache = "--sandbox --skip-git-repo-check --output-last-message"
        cx_cmd, _ = cx_ro.build_command(is_supervisor=False)
        self.assertIn("read-only", cx_cmd)

        with tempfile.TemporaryDirectory() as td:
            # 3. Preflight docs-only & config-only dirs must recommend readonly_diagnose (not repo_isolated_opt)
            docs_only = Path(td) / "docs_only"
            docs_only.mkdir()
            (docs_only / "README.md").write_text("# Docs\n", encoding="utf-8")
            self.assertEqual(harness.preflight_workspace(docs_only)["recommended_gate0_defaults"]["action_policy"], "readonly_diagnose")

            cfg_only = Path(td) / "cfg_only"
            cfg_only.mkdir()
            (cfg_only / "service.json").write_text("{}\n", encoding="utf-8")
            (cfg_only / "notes.txt").write_text("cfg\n", encoding="utf-8")
            self.assertEqual(harness.preflight_workspace(cfg_only)["recommended_gate0_defaults"]["action_policy"], "readonly_diagnose")

            # 4. init --overwrite-eval without eval_body_cmd MUST preserve existing real eval.sh
            proj = Path(td) / "eval_preserve_repo"
            proj.mkdir()
            rsi_dir = proj / ".kpbot" / "rsi"
            rsi_dir.mkdir(parents=True)
            real_eval = "#!/usr/bin/env bash\necho 'SCORE: 42.0'\n"
            (rsi_dir / "eval.sh").write_text(real_eval, encoding="utf-8")
            init_res = harness.init_rsi_workspace(proj, task_name="keep_eval", run_id="r1", overwrite_eval=True)
            self.assertFalse(init_res["is_placeholder_eval"])
            self.assertEqual((rsi_dir / "eval.sh").read_text(encoding="utf-8"), real_eval)
            self.assertEqual(init_res["baseline"]["score"], 42.0)

            # 5. Concurrent record_artifact (20 threads) must keep all 20 entries with flock
            hdir = Path(td) / "handoff_conc"
            collect.init_collection_plan(hdir, "exp_c", "att_1", "A", "conc test", [])
            hfile = hdir / "handoff_index.json"
            sample_f = hdir / "raw.txt"
            sample_f.write_text("payload\n", encoding="utf-8")

            def _rec(idx: int) -> None:
                collect.record_artifact(
                    handoff_path=hfile,
                    artifact_id=f"art_{idx}",
                    target_id="node1",
                    signal=f"sig_{idx}",
                    file_path=sample_f,
                    experiment_id="exp_c",
                    attempt_id="att_1",
                    state_label="A",
                    start_epoch=100.0,
                    end_epoch=110.0,
                )

            with concurrent.futures.ThreadPoolExecutor(max_workers=20) as pool:
                list(pool.map(_rec, range(20)))
            hdoc = json.loads(hfile.read_text(encoding="utf-8"))
            self.assertEqual(len(hdoc["artifacts"]), 20)

            # 6. TargetLease TTL expiry detection & shared lock directory resolution
            shared_locks = guard.resolve_shared_lock_dir(project_dir=proj)
            self.assertEqual(shared_locks, (proj / ".kpbot" / "rsi" / "locks").resolve())
            lease = guard.TargetLease(shared_locks, target_id="svc0", owner="test", ttl_seconds=-10)
            with lease:
                insp = lease.inspect_lease()
                self.assertEqual(insp["status"], "active_ttl_expired")
                self.assertTrue(insp["ttl_expired"])
            self.assertEqual(lease.inspect_lease()["status"], "unlocked")

            # 7. stop-daemon --force must NOT kill unrelated PID and must return paused=False
            unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(15)"], start_new_session=True)
            try:
                rdir = Path(init_res["run_dir"])
                (rdir / "daemon.json").write_text(
                    json.dumps({"pid": unrelated.pid, "run_dir": str(rdir), "process_lstart": "fake"}),
                    encoding="utf-8",
                )
                stop_res = harness.stop_daemon(proj, rdir, force=True)
                self.assertIn("skipped_identity_mismatch", stop_res["stopped_mode"])
                self.assertFalse(stop_res["pause"]["paused"])
                self.assertIsNone(unrelated.poll())  # Unrelated process MUST still be alive!
            finally:
                unrelated.terminate()
                unrelated.wait(timeout=5)

            # 8. dependency_errors in TEAM_CONFIG blocks TeamAgent dispatch in Mode A
            team_called_marker = Path(td) / "team_called.txt"
            bad_dep_runner = Path(td) / "bad_dep_agent.py"
            bad_dep_runner.write_text(
                "import os, sys, json\n"
                "_ = sys.stdin.read()\n"
                "if os.environ.get('RSI_IS_SUPERVISOR') == '1':\n"
                "    cfg = '## Direction\\nbad_dag\\n### Role: prod\\n**Produces:** sigA\\n**Prompt:**\\np\\n"
                "### Role: cons\\n**Consumes:** prod:sigA\\n**Prompt:**\\nc\\n### Phase 1: prod, cons\\n'\n"
                "    print(json.dumps({'result': cfg, 'total_cost_usd': 0.01}))\n"
                "else:\n"
                f"    open({str(team_called_marker)!r}, 'w').write('RAN')\n"
                "    print(json.dumps({'result': 'should not run'}))\n",
                encoding="utf-8",
            )
            runner_bad = harness.AgentRunner(runner_kind="custom", custom_cmd_template=f"{sys.executable} {bad_dep_runner}")
            dep_loop = harness.run_rsi_loop(proj, Path(init_res["run_dir"]), runner_bad, max_iters=1)
            self.assertFalse(team_called_marker.exists())
            self.assertIn("DISPATCH_BLOCKED", (Path(init_res["run_dir"]) / "EVOLUTION_HISTORY.md").read_text(encoding="utf-8"))

            # 9. verify_committed_or_accepted_state detects frozen contract tampering AND score regression
            (rsi_dir / "eval.sh").write_text("#!/usr/bin/env bash\necho 'SCORE: 10.0'\n", encoding="utf-8")
            ver_tamp = harness.verify_committed_or_accepted_state(proj, Path(init_res["run_dir"]), repeats=2)
            self.assertFalse(ver_tamp["verified"])
            self.assertTrue(any("frozen_contract_tampered" in i for i in ver_tamp["issues"]))
            # After re-freezing contract digest, verify detects score regression cleanly
            acc_p = Path(init_res["run_dir"]) / "accepted_baseline.json"
            acc_d = json.loads(acc_p.read_text(encoding="utf-8"))
            spec_p = Path(acc_d["eval_spec_path"])
            acc_d["frozen_contract_digests"] = harness.rsi_adjudicate.compute_frozen_contract_digests(proj, spec_p, harness.rsi_adjudicate.load_eval_spec(spec_p))
            acc_p.write_text(json.dumps(acc_d, indent=2), encoding="utf-8")
            ver_fail = harness.verify_committed_or_accepted_state(proj, Path(init_res["run_dir"]), repeats=2)
            self.assertFalse(ver_fail["verified"])
            self.assertFalse(ver_fail["score_consistent"])

    def test_isal_trace_driven_improvements(self) -> None:
        adjudicate = _load_script("rsi_adj_trace", SCRIPTS_DIR / "rsi_adjudicate.py")
        harness = _load_script("rsi_harness_trace", SCRIPTS_DIR / "rsi_harness.py")
        collect = _load_script("rsi_collect_trace", SCRIPTS_DIR / "rsi_collect_coordinator.py")
        skill_query = _load_script("rsi_query_trace", SCRIPTS_DIR / "query_kpbot_skills.py")

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "isal_like_repo"
            proj.mkdir()
            (proj / "Makefile.unx").write_text("all:\n\t@true\nperf:\n\t@true\n", encoding="utf-8")
            (proj / ".gitignore").write_text("*.o\n", encoding="utf-8")
            nested = proj / "erasure_code" / "aarch64"
            nested.mkdir(parents=True)
            kernel_c = nested / "gf_sve.c"
            kernel_c.write_text("/* v1 */\nint encode(void) { return 100; }\n", encoding="utf-8")
            (nested / "gf_asm.S").write_text(".text\n", encoding="utf-8")
            (nested / "ec_perf.c").write_text("/* perf bench */\n", encoding="utf-8")
            (proj / "metrics_state.json").write_text(
                json.dumps({"score": 10000.0, "correctness_passed": True, "decode_mbps": 9000.0, "rss_mb": 100.0}),
                encoding="utf-8",
            )

            subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
            subprocess.run(["git", "config", "user.email", "ci@kpbot.local"], cwd=proj, check=True)
            subprocess.run(["git", "config", "user.name", "KPBot CI"], cwd=proj, check=True)
            subprocess.run(["git", "add", "."], cwd=proj, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=proj, check=True)

            # 1. Preflight recursively discovers nested C/asm + Makefile.unx + perf/pin_core metadata
            pre = harness.preflight_workspace(proj)
            self.assertIn("Makefile.unx", pre["repo_profile"]["build_files"])
            self.assertIn("perf", pre["repo_profile"]["makefile_targets"])
            self.assertIn(".c", pre["repo_profile"]["source_extension_counts"])
            self.assertIn(".s", pre["repo_profile"]["source_extension_counts"])
            self.assertIn("c", pre["repo_profile"]["detected_languages"])
            self.assertIn("asm", pre["repo_profile"]["detected_languages"])
            self.assertIn("kpbot-simd-loop-vec", pre["kpbot_environment"]["suggested_optional_plugins"])
            self.assertIn("perf", pre["hardware"])
            self.assertIn("pin_core_recommendation", pre["hardware"])

            # 2. init writes ignores to .git/info/exclude so tracked .gitignore & baseline A0 stay 100% clean
            eval_body = (
                "python3 -c 'import json, os; "
                "d = json.load(open(\"metrics_state.json\")); "
                "open(os.environ[\"RSI_METRICS_OUT\"], \"w\").write(json.dumps(d)); "
                "print(\"SCORE:\", d[\"score\"])'"
            )
            guardrails = [
                {"metric": "decode_mbps", "op": "max_regression_pct", "value": 2.0, "required": True},
                {"metric": "rss_mb", "op": "<=", "value": 200.0, "required": True},
            ]
            init_doc = harness.init_rsi_workspace(
                project_dir=proj,
                task_name="isal_sve2",
                run_id="run_isal_01",
                repeats=2,
                min_gain_pct=2.0,
                guardrails=guardrails,
                eval_body_cmd=eval_body,
            )
            self.assertTrue(init_doc["ignore_file"].endswith("info/exclude"))
            self.assertEqual((proj / ".gitignore").read_text(encoding="utf-8"), "*.o\n")
            self.assertEqual(init_doc["baseline"]["target_identity"]["worktree_dirty_digest"], "clean")
            self.assertFalse(init_doc["baseline"]["worktree_snapshot"]["has_patch"])
            run_dir = Path(init_doc["run_dir"])

            # 3. Mode B auto-merge of <iter_dir>/candidate_manifest.json + custom guardrail REJECT on decode regression
            adjudicate.begin_attempt(
                run_dir,
                1,
                "att_1",
                {"candidate_id": "placeholder_1"},
                direction="general",
            )
            kernel_c.write_text("/* v2 regress decode */\nint encode(void) { return 125; }\n", encoding="utf-8")
            (proj / "metrics_state.json").write_text(
                json.dumps({"score": 12500.0, "correctness_passed": True, "decode_mbps": 8500.0, "rss_mb": 100.0}),
                encoding="utf-8",
            )
            cand_id_reg = adjudicate.default_git_identity(proj)
            iter1_dir = run_dir / "iter_1"
            (iter1_dir / "candidate_manifest.json").write_text(
                json.dumps(
                    {
                        "candidate_id": "cand_decode_reg",
                        "direction": "sve2_unroll",
                        "expected_identity": cand_id_reg,
                    }
                ),
                encoding="utf-8",
            )
            v_reg = adjudicate.adjudicate_attempt(proj, run_dir, 1, "att_1")
            self.assertEqual(v_reg["verdict"], "REJECT")
            self.assertIn("custom_guardrail_violated", v_reg["reason"])
            self.assertIn("decode_mbps", v_reg["reason"])
            self.assertEqual(v_reg["candidate_id"], "cand_decode_reg")
            self.assertEqual(v_reg["recovery_status"], "restored_and_verified_A")

            # 4. Mode B auto-merge ACCEPT when custom guardrails pass
            adjudicate.begin_attempt(run_dir, 2, "att_2", {"candidate_id": "placeholder_2"}, direction="general")
            kernel_c.write_text("/* v3 good */\nint encode(void) { return 125; }\n", encoding="utf-8")
            (proj / "metrics_state.json").write_text(
                json.dumps({"score": 12500.0, "correctness_passed": True, "decode_mbps": 12000.0, "rss_mb": 110.0}),
                encoding="utf-8",
            )
            cand_id_ok = adjudicate.default_git_identity(proj)
            iter2_dir = run_dir / "iter_2"
            (iter2_dir / "candidate_manifest.json").write_text(
                json.dumps(
                    {
                        "candidate_id": "cand_c1p_c5",
                        "direction": "sve2_eor3",
                        "expected_identity": cand_id_ok,
                    }
                ),
                encoding="utf-8",
            )
            v_ok = adjudicate.adjudicate_attempt(proj, run_dir, 2, "att_2")
            self.assertEqual(v_ok["verdict"], "ACCEPT")
            self.assertEqual(v_ok["candidate_id"], "cand_c1p_c5")
            self.assertIn("guardrail_summary", v_ok["stats"]["metrics"])

            # 5. record-artifact auto-fills live git identity & verify-handoff supports --phase / --signals
            head_sha = adjudicate.default_git_identity(proj)["git_head"]
            hdir = run_dir / "iter_3"
            collect.init_collection_plan(
                hdir,
                "exp_isal",
                "att_3",
                "baseline_B",
                "Check phase 1 perf before phase 2 ceiling",
                [
                    {
                        "target_id": "local_host",
                        "required_signals": ["perf_stat", "ceiling_bound"],
                        "phase_signals": {"1": ["perf_stat"], "2": ["ceiling_bound"]},
                        "expected_identity": {"git_head": head_sha},
                    }
                ],
            )
            hfile = hdir / "handoff_index.json"
            collect.record_driver_window(hfile, start_epoch=100.0, end_epoch=120.0)
            raw_perf = hdir / "perf.txt"
            raw_perf.write_text("cycles: 1000\n", encoding="utf-8")
            art = collect.record_artifact(
                handoff_path=hfile,
                artifact_id="perf_1",
                target_id="local_host",
                signal="perf_stat",
                file_path=raw_perf,
                experiment_id="exp_isal",
                attempt_id="att_3",
                state_label="baseline_B",
                start_epoch=101.0,
                end_epoch=119.0,
            )
            self.assertEqual(art["target_identity"]["git_head"], head_sha)
            # Full check without phase is partial (missing ceiling_bound)
            v_full = collect.verify_handoff(hfile)
            self.assertEqual(v_full["handoff_status"], "partial")
            # Phase 1 scoped check is ready!
            v_p1 = collect.verify_handoff(hfile, phase=1)
            self.assertEqual(v_p1["handoff_status"], "ready")
            v_sig = collect.verify_handoff(hfile, expected_signals=["perf_stat"])
            self.assertEqual(v_sig["handoff_status"], "ready")

            # 6. query_kpbot_skills filters stopwords & penalizes unrelated Go/LLM skills on C/SVE2 cache query
            sroot = proj / ".claude" / "skills"
            for sid, desc in (
                ("go-cacheline-optimization", "Go struct cache line false sharing optimization."),
                ("llm-cache-canonicalization", "LLM prompt KV cache canonicalization."),
                ("arm-spe-analysis", "ARM SPE hardware profiling for cache miss and SVE2 vector pipelines on Kunpeng."),
            ):
                (sroot / sid).mkdir(parents=True)
                (sroot / sid / "SKILL.md").write_text(f"---\nname: {sid}\ndescription: {desc}\n---\n# {sid}\n", encoding="utf-8")
            (proj / ".claude" / "kpbot-manifest.json").write_text(
                json.dumps(
                    {
                        "tool": "claude",
                        "installed_skills": ["go-cacheline-optimization", "llm-cache-canonicalization", "arm-spe-analysis"],
                    }
                ),
                encoding="utf-8",
            )
            q_res = skill_query.query_skills(
                problem="SVE2 encode cache miss profiling and optimization",
                project_dir=proj,
                catalog_path=proj / "no_catalog.json",
            )
            loadable_ids = [x["id"] for x in q_res["recommended_loadable"]]
            self.assertIn("arm-spe-analysis", loadable_ids)
            self.assertEqual(loadable_ids[0], "arm-spe-analysis")
            self.assertNotIn("go-cacheline-optimization", loadable_ids)
            self.assertNotIn("llm-cache-canonicalization", loadable_ids)

            # 7. Missing configured SLA metrics (max_p99_ms / max_error_rate) and zero-baseline max_regression_pct -> INCONCLUSIVE
            base_mock = {
                "baseline_id": "A0",
                "score": 100.0,
                "stat_mode": "median",
                "metrics": {"decode_mbps": 0.0},
            }
            att_mock = {
                "parent_baseline_id": "A0",
                "parent_score": 100.0,
                "candidate_id": "B_check",
                "candidate_manifest": {"expected_identity": {"git_head": "abc"}},
                "is_readonly_round": False,
            }
            eval_ok_id = {
                "pre_identity": {"ok": True, "identity": {"git_head": "abc"}},
                "post_identity": {"ok": True, "identity": {"git_head": "abc"}},
                "runs": [{"exit_code": 0, "score": 200.0, "metrics": {"correctness_passed": True, "decode_mbps": 8500.0}}],
            }
            v_p99, r_p99, _ = adjudicate._decide_from_eval_record(
                att_mock, eval_ok_id, base_mock, {"max_p99_ms": 40.0, "min_gain_pct": 2.0}
            )
            self.assertEqual(v_p99, "INCONCLUSIVE")
            self.assertIn("missing_sla_metric", r_p99)

            v_err, r_err, _ = adjudicate._decide_from_eval_record(
                att_mock, eval_ok_id, base_mock, {"max_error_rate": 0.0, "min_gain_pct": 2.0}
            )
            self.assertEqual(v_err, "INCONCLUSIVE")
            self.assertIn("missing_sla_metric", r_err)

            # Even when max_error_rate is null (default), explicitly reported error_rate > 0 MUST be REJECTED
            eval_bad_err = {
                "pre_identity": {"ok": True, "identity": {"git_head": "abc"}},
                "post_identity": {"ok": True, "identity": {"git_head": "abc"}},
                "runs": [{"exit_code": 0, "score": 200.0, "metrics": {"correctness_passed": True, "error_rate": 0.5}}],
            }
            v_nz_err, r_nz_err, _ = adjudicate._decide_from_eval_record(
                att_mock, eval_bad_err, base_mock, {"max_error_rate": None, "min_gain_pct": 2.0}
            )
            self.assertEqual(v_nz_err, "REJECT")
            self.assertIn("sla_guardrail_violated", r_nz_err)

            v_zero, r_zero, _ = adjudicate._decide_from_eval_record(
                att_mock,
                eval_ok_id,
                base_mock,
                {
                    "min_gain_pct": 2.0,
                    "guardrails": [{"metric": "decode_mbps", "op": "max_regression_pct", "value": 2.0, "required": True}],
                },
            )
            self.assertEqual(v_zero, "INCONCLUSIVE")
            self.assertIn("invalid_baseline_guardrail_value", r_zero)

    def test_per_accept_atomic_git_commit_patch_only_and_non_code_tuning_records(self) -> None:
        adjudicate = _load_script("rsi_adj_ckpt", SCRIPTS_DIR / "rsi_adjudicate.py")
        harness = _load_script("rsi_harness_ckpt", SCRIPTS_DIR / "rsi_harness.py")

        # 1. Multi-round git repo: Iter 1 ACCEPT (commit #1) -> Iter 2 REJECT (clean rollback on branch) -> Iter 3 ACCEPT (commit #2)
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "git_opt_repo"
            proj.mkdir()
            src = proj / "kernel.py"
            src.write_text("SCORE = 100.0\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
            subprocess.run(["git", "config", "user.email", "dev@kpbot.local"], cwd=proj, check=True)
            subprocess.run(["git", "config", "user.name", "KPBot Dev"], cwd=proj, check=True)
            subprocess.run(["git", "add", "kernel.py"], cwd=proj, check=True)
            subprocess.run(["git", "commit", "-qm", "init baseline"], cwd=proj, check=True)
            head_0 = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=proj, text=True).strip()
            branch_0 = subprocess.check_output(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=proj, text=True).strip()

            init_doc = harness.init_rsi_workspace(
                project_dir=proj,
                task_name="multi_round_commit_demo",
                run_id="run_ckpt_01",
                repeats=2,
                min_gain_pct=5.0,
                eval_body_cmd='python3 -B -c "import kernel; print(f\'SCORE: {kernel.SCORE}\')"',
            )
            run_dir = Path(init_doc["run_dir"])

            # Iter 1 ACCEPT -> auto-branches onto kpbot/rsi/run_ckpt_01 (master untouched!) + commit #1 + .patch + record
            adjudicate.begin_attempt(run_dir, 1, "att_1", {"candidate_id": "stub_1"})
            src.write_text("SCORE = 125.0\n", encoding="utf-8")
            id_1 = adjudicate.default_git_identity(proj)
            (run_dir / "iter_1" / "candidate_manifest.json").write_text(
                json.dumps({"candidate_id": "cand_vec_unroll", "direction": "simd", "hypothesis": "Unroll loop 4x", "expected_identity": id_1}),
                encoding="utf-8",
            )
            v1 = adjudicate.adjudicate_attempt(proj, run_dir, 1, "att_1")
            self.assertEqual(v1["verdict"], "ACCEPT")
            self.assertEqual(v1["checkpoint"]["mode"], "git_commit")
            self.assertEqual(v1["checkpoint"]["git_branch"], "kpbot/rsi/run_ckpt_01")
            self.assertEqual(v1["checkpoint"]["origin_branch"], branch_0)
            head_1 = v1["checkpoint"]["git_commit"]
            self.assertTrue(head_1 and head_1 != head_0)
            # Original base branch (master/main) MUST remain untouched at head_0!
            self.assertEqual(subprocess.check_output(["git", "rev-parse", branch_0], cwd=proj, text=True).strip(), head_0)
            self.assertEqual(
                subprocess.check_output(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=proj, text=True).strip(),
                "kpbot/rsi/run_ckpt_01",
            )
            self.assertTrue(Path(v1["checkpoint"]["patch_path"]).is_file())
            self.assertTrue(Path(v1["checkpoint"]["record_path"]).is_file())
            self.assertIn(f"git log --oneline {branch_0}..kpbot/rsi/run_ckpt_01", Path(v1["checkpoint"]["record_path"]).read_text(encoding="utf-8"))
            self.assertEqual(adjudicate.default_git_identity(proj)["worktree_dirty_digest"], "clean")
            commit_msg_1 = subprocess.check_output(["git", "log", "-1", "--format=%B", head_1], cwd=proj, text=True)
            self.assertIn("perf(rsi): iter 1 cand_vec_unroll (+25.00%)", commit_msg_1)
            self.assertIn("Unroll loop 4x", commit_msg_1)

            # Iter 2 REJECT -> NO commit, stays on kpbot/rsi/run_ckpt_01 (not detached), rolled back to head_1
            adjudicate.begin_attempt(run_dir, 2, "att_2", {"candidate_id": "stub_2"})
            src.write_text("SCORE = 90.0\n", encoding="utf-8")
            id_2 = adjudicate.default_git_identity(proj)
            (run_dir / "iter_2" / "candidate_manifest.json").write_text(
                json.dumps({"candidate_id": "cand_bad", "direction": "prefetch", "expected_identity": id_2}),
                encoding="utf-8",
            )
            v2 = adjudicate.adjudicate_attempt(proj, run_dir, 2, "att_2")
            self.assertEqual(v2["verdict"], "REJECT")
            self.assertIsNone(v2.get("checkpoint"))
            self.assertEqual(subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=proj, text=True).strip(), head_1)
            self.assertEqual(
                subprocess.check_output(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=proj, text=True).strip(),
                "kpbot/rsi/run_ckpt_01",
            )
            self.assertEqual(src.read_text(encoding="utf-8"), "SCORE = 125.0\n")

            # Iter 3 ACCEPT -> auto git commit #2 cleanly on kpbot/rsi/run_ckpt_01; original base branch still at head_0
            adjudicate.begin_attempt(run_dir, 3, "att_3", {"candidate_id": "stub_3"})
            src.write_text("SCORE = 160.0\n", encoding="utf-8")
            id_3 = adjudicate.default_git_identity(proj)
            (run_dir / "iter_3" / "candidate_manifest.json").write_text(
                json.dumps({"candidate_id": "cand_peel_zero", "direction": "simd", "hypothesis": "Peel v=0", "expected_identity": id_3}),
                encoding="utf-8",
            )
            v3 = adjudicate.adjudicate_attempt(proj, run_dir, 3, "att_3")
            self.assertEqual(v3["verdict"], "ACCEPT")
            self.assertEqual(v3["checkpoint"]["mode"], "git_commit")
            self.assertEqual(v3["checkpoint"]["git_branch"], "kpbot/rsi/run_ckpt_01")
            head_3 = v3["checkpoint"]["git_commit"]
            self.assertNotEqual(head_3, head_1)
            self.assertEqual(subprocess.check_output(["git", "rev-parse", f"{head_3}^"], cwd=proj, text=True).strip(), head_1)
            self.assertEqual(subprocess.check_output(["git", "rev-parse", branch_0], cwd=proj, text=True).strip(), head_0)
            idx_text = (run_dir / "OPTIMIZATION_INDEX.md").read_text(encoding="utf-8")
            self.assertIn("cand_vec_unroll", idx_text)
            self.assertIn("cand_peel_zero", idx_text)
            self.assertNotIn("cand_bad", idx_text)

        # 2. Patch-only mode (commit_on_accept="patch_only"): saves standalone patch & record without committing
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "patch_only_repo"
            proj.mkdir()
            src = proj / "app.py"
            src.write_text("VAL = 10.0\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
            subprocess.run(["git", "config", "user.email", "dev@kpbot.local"], cwd=proj, check=True)
            subprocess.run(["git", "config", "user.name", "KPBot Dev"], cwd=proj, check=True)
            subprocess.run(["git", "add", "app.py"], cwd=proj, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=proj, check=True)
            head_before = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=proj, text=True).strip()

            init_p = harness.init_rsi_workspace(
                project_dir=proj,
                task_name="patch_only_demo",
                run_id="run_patch_01",
                repeats=1,
                min_gain_pct=5.0,
                commit_on_accept="patch_only",
                eval_body_cmd='python3 -B -c "import app; print(f\'SCORE: {app.VAL}\')"',
            )
            rdir = Path(init_p["run_dir"])
            adjudicate.begin_attempt(rdir, 1, "att_1", {"candidate_id": "stub"})
            src.write_text("VAL = 20.0\n", encoding="utf-8")
            id_p = adjudicate.default_git_identity(proj)
            (rdir / "iter_1" / "candidate_manifest.json").write_text(
                json.dumps({"candidate_id": "cand_patch_only", "expected_identity": id_p}),
                encoding="utf-8",
            )
            vp = adjudicate.adjudicate_attempt(proj, rdir, 1, "att_1")
            self.assertEqual(vp["verdict"], "ACCEPT")
            self.assertEqual(vp["checkpoint"]["mode"], "patch_only")
            self.assertIsNone(vp["checkpoint"]["git_commit"])
            self.assertEqual(subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=proj, text=True).strip(), head_before)
            patch_content = Path(vp["checkpoint"]["patch_path"]).read_text(encoding="utf-8")
            self.assertIn("VAL = 20.0", patch_content)
            self.assertTrue(Path(vp["checkpoint"]["record_path"]).is_file())

        # 3. Non-code system/config tuning (non-git workspace): writes OPTIMIZATION_RECORD.md with tuning commands/params
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "sys_tune_target"
            proj.mkdir()
            cfg = proj / "sysctl_state.json"
            cfg.write_text(json.dumps({"read_ahead_kb": 128, "score": 500.0}), encoding="utf-8")

            init_t = harness.init_rsi_workspace(
                project_dir=proj,
                task_name="sysctl_tune_demo",
                run_id="run_tune_01",
                repeats=1,
                min_gain_pct=5.0,
                eval_body_cmd='python3 -B -c "import json; d=json.load(open(\'sysctl_state.json\')); print(\'SCORE:\', d[\'score\'])"',
                skip_baseline_eval=True,
            )
            rdir = Path(init_t["run_dir"])
            spec_p = Path(init_t["eval_spec"])
            spec_obj = json.loads(spec_p.read_text(encoding="utf-8"))
            spec_obj["identity_cmd"] = "cat sysctl_state.json"
            spec_p.write_text(json.dumps(spec_obj, indent=2), encoding="utf-8")
            adjudicate.init_baseline(proj, rdir, spec_p, identity_cmd="cat sysctl_state.json")

            adjudicate.begin_attempt(rdir, 1, "att_1", {"candidate_id": "stub_tune"})
            cfg.write_text(json.dumps({"read_ahead_kb": 1024, "score": 720.0}), encoding="utf-8")
            (rdir / "iter_1" / "candidate_manifest.json").write_text(
                json.dumps(
                    {
                        "candidate_id": "cand_ra_1024",
                        "direction": "disk_readahead",
                        "hypothesis": "Raise blockdev read_ahead_kb from 128 to 1024 for sequential scan throughput",
                        "tuning_summary": "Increased blockdev read-ahead window to 1024 KB",
                        "tuning_params": {"read_ahead_kb": 1024},
                        "forward_cmds": ["blockdev --setra 2048 /dev/nvme0n1"],
                        "reverse_cmds": ["blockdev --setra 256 /dev/nvme0n1"],
                        "expected_identity": {"read_ahead_kb": 1024},
                    }
                ),
                encoding="utf-8",
            )
            vt = adjudicate.adjudicate_attempt(proj, rdir, 1, "att_1")
            self.assertEqual(vt["verdict"], "ACCEPT")
            self.assertEqual(vt["checkpoint"]["mode"], "tuning_record_only")
            self.assertEqual(vt["checkpoint"]["optimization_category"], "config_or_system_tuning")
            rec_md = Path(vt["checkpoint"]["record_path"]).read_text(encoding="utf-8")
            self.assertIn("blockdev --setra 2048 /dev/nvme0n1", rec_md)
            self.assertIn("blockdev --setra 256 /dev/nvme0n1", rec_md)
            self.assertIn("read_ahead_kb", rec_md)
            self.assertIn("cand_ra_1024", (rdir / "OPTIMIZATION_INDEX.md").read_text(encoding="utf-8"))

        # 4. Protected branch guard: explicitly configuring rsi_branch="master" refuses direct commit and falls back to patch_only
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "protected_branch_repo"
            proj.mkdir()
            src = proj / "mod.py"
            src.write_text("X = 10.0\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
            subprocess.run(["git", "config", "user.email", "dev@kpbot.local"], cwd=proj, check=True)
            subprocess.run(["git", "config", "user.name", "KPBot Dev"], cwd=proj, check=True)
            subprocess.run(["git", "add", "mod.py"], cwd=proj, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=proj, check=True)
            head_init = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=proj, text=True).strip()

            init_prot = harness.init_rsi_workspace(
                project_dir=proj,
                task_name="prot_guard",
                run_id="run_prot_01",
                repeats=1,
                min_gain_pct=5.0,
                rsi_branch="master",
                eval_body_cmd='python3 -B -c "import mod; print(f\'SCORE: {mod.X}\')"',
            )
            rdir = Path(init_prot["run_dir"])
            adjudicate.begin_attempt(rdir, 1, "att_1", {"candidate_id": "stub"})
            src.write_text("X = 30.0\n", encoding="utf-8")
            id_prot = adjudicate.default_git_identity(proj)
            (rdir / "iter_1" / "candidate_manifest.json").write_text(
                json.dumps({"candidate_id": "cand_prot", "expected_identity": id_prot}),
                encoding="utf-8",
            )
            v_prot = adjudicate.adjudicate_attempt(proj, rdir, 1, "att_1")
            self.assertEqual(v_prot["verdict"], "ACCEPT")
            self.assertEqual(v_prot["checkpoint"]["mode"], "patch_only")
            self.assertIn("refused_protected_rsi_branch", v_prot["checkpoint"]["skip_reason"])
            self.assertEqual(subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=proj, text=True).strip(), head_init)
            self.assertTrue(Path(v_prot["checkpoint"]["patch_path"]).is_file())

    def test_multi_case_continue_or_new_workload_isolation(self) -> None:
        adjudicate = _load_script("rsi_adj_mc", SCRIPTS_DIR / "rsi_adjudicate.py")
        harness = _load_script("rsi_harness_mc", SCRIPTS_DIR / "rsi_harness.py")

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "multi_case_repo"
            proj.mkdir()
            ec_src = proj / "ec_mod.py"
            gz_src = proj / "gz_mod.py"
            ec_src.write_text("SCORE = 100.0\n", encoding="utf-8")
            gz_src.write_text("SCORE = 500.0\n", encoding="utf-8")

            subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
            subprocess.run(["git", "config", "user.email", "dev@kpbot.local"], cwd=proj, check=True)
            subprocess.run(["git", "config", "user.name", "KPBot Dev"], cwd=proj, check=True)
            subprocess.run(["git", "add", "."], cwd=proj, check=True)
            subprocess.run(["git", "commit", "-qm", "init multi-case repo"], cwd=proj, check=True)
            base_branch = subprocess.check_output(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=proj, text=True).strip()

            # Before any run: preflight does not ask continue-vs-new and defaults max_team_size=3
            pre0 = harness.preflight_workspace(proj)
            self.assertFalse(pre0["repo_profile"]["has_existing_runs"])
            self.assertFalse(pre0["repo_profile"]["requires_continue_or_new_choice"])
            self.assertEqual(pre0["recommended_gate0_defaults"]["max_team_size"], 3)

            # Case 1: erasure_code_encode
            init_a = harness.init_rsi_workspace(
                project_dir=proj,
                task_name="erasure_code_encode",
                run_id="run_case_a",
                repeats=1,
                min_gain_pct=5.0,
                eval_body_cmd='python3 -B -c "import ec_mod; print(f\'SCORE: {ec_mod.SCORE}\')"',
            )
            rdir_a = Path(init_a["run_dir"])
            adjudicate.begin_attempt(rdir_a, 1, "att_1", {"candidate_id": "stub_a"})
            ec_src.write_text("SCORE = 130.0\n", encoding="utf-8")
            id_a = adjudicate.default_git_identity(proj)
            (rdir_a / "iter_1" / "candidate_manifest.json").write_text(
                json.dumps({"candidate_id": "cand_ec_sve", "expected_identity": id_a}),
                encoding="utf-8",
            )
            va = adjudicate.adjudicate_attempt(proj, rdir_a, 1, "att_1")
            self.assertEqual(va["verdict"], "ACCEPT")
            self.assertEqual(va["checkpoint"]["git_branch"], "kpbot/rsi/run_case_a")

            # Re-entering repo: preflight surfaces existing_runs and requires explicit continue-vs-new choice
            pre1 = harness.preflight_workspace(proj)
            self.assertTrue(pre1["repo_profile"]["has_existing_runs"])
            self.assertTrue(pre1["repo_profile"]["requires_continue_or_new_choice"])
            self.assertEqual(pre1["repo_profile"]["current_git_branch"], "kpbot/rsi/run_case_a")
            self.assertEqual(len(pre1["repo_profile"]["existing_runs"]), 1)
            self.assertEqual(pre1["repo_profile"]["existing_runs"][0]["task"], "erasure_code_encode")
            self.assertEqual(pre1["repo_profile"]["existing_runs"][0]["score"], 130.0)

            # Switch back to base branch and start a brand-new isolated Case 2: igzip_deflate
            subprocess.run(["git", "checkout", "-q", base_branch], cwd=proj, check=True)
            init_b = harness.init_rsi_workspace(
                project_dir=proj,
                task_name="igzip_deflate",
                repeats=1,
                min_gain_pct=5.0,
                max_team_size=5,
                eval_body_cmd='python3 -B -c "import gz_mod; print(f\'SCORE: {gz_mod.SCORE}\')"',
                new_case=True,
            )
            rid_b = init_b["run_id"]
            rdir_b = Path(init_b["run_dir"])
            self.assertTrue(rid_b.startswith("run_igzip_deflate_"))
            self.assertEqual(init_b["baseline"]["score"], 500.0)
            self.assertEqual(json.loads((rdir_b / "eval_spec.yaml").read_text(encoding="utf-8"))["max_team_size"], 5)
            # Case A's own eval.sh and eval_spec.yaml MUST remain completely untouched!
            self.assertIn("ec_mod", (rdir_a / "eval.sh").read_text(encoding="utf-8"))
            self.assertIn("gz_mod", (rdir_b / "eval.sh").read_text(encoding="utf-8"))
            self.assertEqual(json.loads((rdir_a / "eval_spec.yaml").read_text(encoding="utf-8"))["task"], "erasure_code_encode")
            self.assertEqual(json.loads((rdir_b / "eval_spec.yaml").read_text(encoding="utf-8"))["task"], "igzip_deflate")

            # list-runs shows both cases; select-run cleanly switches back to Case A without clobbering Case B
            runs = harness.list_rsi_runs(proj)
            self.assertEqual({r["task"] for r in runs}, {"erasure_code_encode", "igzip_deflate"})
            sel = harness.select_rsi_run(proj, "run_case_a")
            self.assertEqual(sel["selected"]["run_id"], "run_case_a")
            self.assertEqual((proj / ".kpbot" / "rsi" / "current_run.txt").read_text(encoding="utf-8").strip(), "run_case_a")
            self.assertIn("ec_mod", (proj / ".kpbot" / "rsi" / "eval.sh").read_text(encoding="utf-8"))
            self.assertIn("gz_mod", (rdir_b / "eval.sh").read_text(encoding="utf-8"))

            # Multi-module preflight round-robin discovery: later modules (igzip/, raid/) must NOT be crowded out by crc/
            for idx in range(20):
                (proj / "crc").mkdir(exist_ok=True)
                (proj / "crc" / f"crc_{idx:02d}_perf.c").write_text("int main(){return 0;}\n", encoding="utf-8")
            (proj / "igzip").mkdir(exist_ok=True)
            (proj / "igzip" / "igzip_perf.c").write_text("int main(){return 0;}\n", encoding="utf-8")
            (proj / "raid").mkdir(exist_ok=True)
            (proj / "raid" / "raid_perf.c").write_text("int main(){return 0;}\n", encoding="utf-8")
            pre_multi = harness.preflight_workspace(proj)
            mod_names = {m["module"] for m in pre_multi["repo_profile"]["repo_modules"]}
            self.assertTrue({"crc", "igzip", "raid"}.issubset(mod_names))
            b_cands = pre_multi["repo_profile"]["benchmark_candidates"]
            self.assertIn("igzip/igzip_perf.c", b_cands)
            self.assertIn("raid/raid_perf.c", b_cands)

    def test_branch_isolation_select_run_dirty_parent_and_patch_only_new_files(self) -> None:
        adjudicate = _load_script("rsi_adj_rev2", SCRIPTS_DIR / "rsi_adjudicate.py")
        harness = _load_script("rsi_harness_rev2", SCRIPTS_DIR / "rsi_harness.py")

        # 1. P1: select-run restores dedicated branch (refuses when dirty), audit_status blocks branch mismatch,
        #    and restore_worktree_snapshot NEVER moves master/main!
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "branch_guard_repo"
            proj.mkdir()
            src = proj / "k.py"
            src.write_text("S = 100.0\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
            subprocess.run(["git", "config", "user.email", "dev@kpbot.local"], cwd=proj, check=True)
            subprocess.run(["git", "config", "user.name", "KPBot Dev"], cwd=proj, check=True)
            subprocess.run(["git", "add", "k.py"], cwd=proj, check=True)
            subprocess.run(["git", "commit", "-qm", "base"], cwd=proj, check=True)
            base_branch = subprocess.check_output(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=proj, text=True).strip()
            base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=proj, text=True).strip()

            init_a = harness.init_rsi_workspace(
                project_dir=proj,
                task_name="case_a",
                run_id="run_a",
                repeats=1,
                min_gain_pct=5.0,
                eval_body_cmd='python3 -B -c "import k; print(f\'SCORE: {k.S}\')"',
            )
            rdir_a = Path(init_a["run_dir"])
            adjudicate.begin_attempt(rdir_a, 1, "att_1", {"candidate_id": "stub"})
            src.write_text("S = 140.0\n", encoding="utf-8")
            id_1 = adjudicate.default_git_identity(proj)
            (rdir_a / "iter_1" / "candidate_manifest.json").write_text(
                json.dumps({"candidate_id": "cand_a1", "expected_identity": id_1}),
                encoding="utf-8",
            )
            v1 = adjudicate.adjudicate_attempt(proj, rdir_a, 1, "att_1")
            self.assertEqual(v1["verdict"], "ACCEPT")
            self.assertEqual(v1["checkpoint"]["git_branch"], "kpbot/rsi/run_a")
            rsi_sha = v1["checkpoint"]["git_commit"]
            self.assertEqual(subprocess.check_output(["git", "rev-parse", base_branch], cwd=proj, text=True).strip(), base_sha)

            # Switch back to base_branch (master/main)
            subprocess.run(["git", "checkout", "-q", base_branch], cwd=proj, check=True)
            st_mismatch = adjudicate.audit_status(proj, rdir_a)
            self.assertFalse(st_mismatch["can_start_next_iter"])
            self.assertIn("branch_mismatch", st_mismatch["blocker_reason"])

            # Direct restore_worktree_snapshot while sitting on base_branch MUST NOT move base_branch!
            acc_a = json.loads((rdir_a / "accepted_baseline.json").read_text(encoding="utf-8"))
            ok_r, _ = adjudicate.restore_worktree_snapshot(proj, acc_a["worktree_snapshot"])
            self.assertTrue(ok_r)
            self.assertEqual(subprocess.check_output(["git", "rev-parse", base_branch], cwd=proj, text=True).strip(), base_sha)
            self.assertEqual(subprocess.check_output(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=proj, text=True).strip(), "kpbot/rsi/run_a")

            # Switch back to base_branch, dirty working tree -> select-run refuses; clean -> select-run checks out kpbot/rsi/run_a
            subprocess.run(["git", "checkout", "-q", base_branch], cwd=proj, check=True)
            src.write_text("S = 999.0\n", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                harness.select_rsi_run(proj, "run_a")
            subprocess.run(["git", "checkout", "--", "k.py"], cwd=proj, check=True)
            sel_a = harness.select_rsi_run(proj, "run_a")
            self.assertEqual(sel_a["switched_branch"], "kpbot/rsi/run_a")
            self.assertEqual(sel_a["current_git_branch"], "kpbot/rsi/run_a")
            self.assertTrue(sel_a["audit_status"]["can_start_next_iter"])

            # Iter 2 REJECT on kpbot/rsi/run_a rolls back to rsi_sha while base_branch remains untouched at base_sha
            adjudicate.begin_attempt(rdir_a, 2, "att_2", {"candidate_id": "stub2"})
            src.write_text("S = 80.0\n", encoding="utf-8")
            id_2 = adjudicate.default_git_identity(proj)
            (rdir_a / "iter_2" / "candidate_manifest.json").write_text(
                json.dumps({"candidate_id": "cand_bad", "expected_identity": id_2}),
                encoding="utf-8",
            )
            v2 = adjudicate.adjudicate_attempt(proj, rdir_a, 2, "att_2")
            self.assertEqual(v2["verdict"], "REJECT")
            self.assertEqual(subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=proj, text=True).strip(), rsi_sha)
            self.assertEqual(subprocess.check_output(["git", "rev-parse", base_branch], cwd=proj, text=True).strip(), base_sha)

        # 2. P2: init --new-case without eval_body_cmd preserves pre-written real .kpbot/rsi/eval.sh
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "new_case_preserve_eval"
            proj.mkdir()
            rsi_dir = proj / ".kpbot" / "rsi"
            rsi_dir.mkdir(parents=True)
            real_eval = "#!/usr/bin/env bash\nset -euo pipefail\necho 'SCORE: 42.0'\n"
            (rsi_dir / "eval.sh").write_text(real_eval, encoding="utf-8")
            init_nc = harness.init_rsi_workspace(proj, task_name="custom_case", new_case=True, overwrite_eval=True, repeats=1)
            self.assertFalse(init_nc["is_placeholder_eval"])
            self.assertEqual(init_nc["baseline"]["score"], 42.0)
            self.assertEqual(Path(init_nc["eval_sh"]).read_text(encoding="utf-8"), real_eval)

        # 3. P2: Pre-existing untracked USER_NOTES.txt forces dirty-parent downgrade for BOTH auto and always;
        #    and USER_NOTES.txt is never committed or mixed into changed_files!
        for policy in ("auto", "always"):
            with tempfile.TemporaryDirectory() as td:
                proj = Path(td) / f"dirty_untracked_{policy}"
                proj.mkdir()
                src = proj / "kernel.py"
                src.write_text("V = 10.0\n", encoding="utf-8")
                subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
                subprocess.run(["git", "config", "user.email", "dev@kpbot.local"], cwd=proj, check=True)
                subprocess.run(["git", "config", "user.name", "KPBot Dev"], cwd=proj, check=True)
                subprocess.run(["git", "add", "kernel.py"], cwd=proj, check=True)
                subprocess.run(["git", "commit", "-qm", "init"], cwd=proj, check=True)
                head_0 = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=proj, text=True).strip()
                # Pre-existing user untracked file before baseline A0
                (proj / "USER_NOTES.txt").write_text("private notes\n", encoding="utf-8")

                init_d = harness.init_rsi_workspace(
                    project_dir=proj,
                    task_name="dirty_guard",
                    run_id="run_dirty",
                    repeats=1,
                    min_gain_pct=5.0,
                    commit_on_accept=policy,
                    eval_body_cmd='python3 -B -c "import kernel; print(f\'SCORE: {kernel.V}\')"',
                )
                rdir = Path(init_d["run_dir"])
                adjudicate.begin_attempt(rdir, 1, "att_1", {"candidate_id": "stub"})
                src.write_text("V = 25.0\n", encoding="utf-8")
                id_c = adjudicate.default_git_identity(proj)
                (rdir / "iter_1" / "candidate_manifest.json").write_text(
                    json.dumps({"candidate_id": "cand_ok", "expected_identity": id_c}),
                    encoding="utf-8",
                )
                vd = adjudicate.adjudicate_attempt(proj, rdir, 1, "att_1")
                self.assertEqual(vd["verdict"], "ACCEPT")
                self.assertEqual(vd["checkpoint"]["mode"], "patch_only")
                self.assertEqual(vd["checkpoint"]["skip_reason"], "parent_baseline_had_uncommitted_changes")
                self.assertNotIn("USER_NOTES.txt", vd["checkpoint"]["changed_files"])
                self.assertEqual(subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=proj, text=True).strip(), head_0)

        # 4. P2: patch_only multi-iteration untracked file tracking:
        #    iter1 creates fast.py; iter2 modifies ONLY fast.py (must stay patch_only with updated patch!);
        #    iter3 modifies both tracked base.py and untracked fast.py while untouched notes.txt stays excluded.
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "patch_only_new_file"
            proj.mkdir()
            (proj / "base.py").write_text("BASE = 10.0\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
            subprocess.run(["git", "config", "user.email", "dev@kpbot.local"], cwd=proj, check=True)
            subprocess.run(["git", "config", "user.name", "KPBot Dev"], cwd=proj, check=True)
            subprocess.run(["git", "add", "base.py"], cwd=proj, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=proj, check=True)
            (proj / "notes.txt").write_text("untouched baseline note\n", encoding="utf-8")

            eval_multi = (
                'python3 -B -c "import base, os; '
                'f = __import__(\'fast\').boost() if os.path.isfile(\'fast.py\') else 0.0; '
                'print(f\'SCORE: {base.BASE + f}\')"'
            )
            init_nf = harness.init_rsi_workspace(
                project_dir=proj,
                task_name="new_file_patch",
                run_id="run_nf",
                repeats=1,
                min_gain_pct=5.0,
                commit_on_accept="patch_only",
                eval_body_cmd=eval_multi,
            )
            rdir = Path(init_nf["run_dir"])

            # Iter 1: create untracked fast.py (10 -> 25)
            adjudicate.begin_attempt(rdir, 1, "att_1", {"candidate_id": "stub"})
            (proj / "fast.py").write_text("def boost():\n    return 15.0\n", encoding="utf-8")
            id_nf = adjudicate.default_git_identity(proj)
            (rdir / "iter_1" / "candidate_manifest.json").write_text(
                json.dumps({"candidate_id": "cand_new_file", "expected_identity": id_nf}),
                encoding="utf-8",
            )
            vnf = adjudicate.adjudicate_attempt(proj, rdir, 1, "att_1")
            self.assertEqual(vnf["verdict"], "ACCEPT")
            self.assertEqual(vnf["checkpoint"]["mode"], "patch_only")
            self.assertEqual(vnf["checkpoint"]["changed_files"], ["fast.py"])
            self.assertIsNotNone(vnf["checkpoint"]["patch_path"])
            p_txt = Path(vnf["checkpoint"]["patch_path"]).read_text(encoding="utf-8")
            self.assertIn("fast.py", p_txt)
            self.assertIn("15.0", p_txt)
            self.assertNotIn("notes.txt", p_txt)

            # Iter 2: modify ONLY previously created untracked fast.py (25 -> 35)
            adjudicate.begin_attempt(rdir, 2, "att_2", {"candidate_id": "stub2"})
            (proj / "fast.py").write_text("def boost():\n    return 25.0\n", encoding="utf-8")
            id_nf2 = adjudicate.default_git_identity(proj)
            (rdir / "iter_2" / "candidate_manifest.json").write_text(
                json.dumps({"candidate_id": "cand_edit_untracked", "expected_identity": id_nf2}),
                encoding="utf-8",
            )
            vnf2 = adjudicate.adjudicate_attempt(proj, rdir, 2, "att_2")
            self.assertEqual(vnf2["verdict"], "ACCEPT")
            self.assertEqual(vnf2["checkpoint"]["mode"], "patch_only")
            self.assertEqual(vnf2["checkpoint"]["changed_files"], ["fast.py"])
            self.assertIsNotNone(vnf2["checkpoint"]["patch_path"])
            p_txt2 = Path(vnf2["checkpoint"]["patch_path"]).read_text(encoding="utf-8")
            self.assertIn("fast.py", p_txt2)
            self.assertIn("25.0", p_txt2)
            self.assertNotIn("notes.txt", p_txt2)

            # Iter 3: modify BOTH tracked base.py and untracked fast.py (35 -> 60)
            adjudicate.begin_attempt(rdir, 3, "att_3", {"candidate_id": "stub3"})
            (proj / "base.py").write_text("BASE = 20.0\n", encoding="utf-8")
            (proj / "fast.py").write_text("def boost():\n    return 40.0\n", encoding="utf-8")
            id_nf3 = adjudicate.default_git_identity(proj)
            (rdir / "iter_3" / "candidate_manifest.json").write_text(
                json.dumps({"candidate_id": "cand_mixed", "expected_identity": id_nf3}),
                encoding="utf-8",
            )
            vnf3 = adjudicate.adjudicate_attempt(proj, rdir, 3, "att_3")
            self.assertEqual(vnf3["verdict"], "ACCEPT")
            self.assertEqual(vnf3["checkpoint"]["mode"], "patch_only")
            self.assertEqual(vnf3["checkpoint"]["changed_files"], ["base.py", "fast.py"])
            p_txt3 = Path(vnf3["checkpoint"]["patch_path"]).read_text(encoding="utf-8")
            self.assertIn("BASE = 20.0", p_txt3)
            self.assertIn("40.0", p_txt3)
            self.assertNotIn("notes.txt", p_txt3)
            staged = subprocess.check_output(["git", "diff", "--cached", "--name-only"], cwd=proj, text=True).strip()
            self.assertEqual(staged, "")

        # 5. P3: preflight per-module fair scan budget — 1300 files in crc/ must NOT hide igzip/igzip_perf.c
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "large_early_module_repo"
            (proj / "crc").mkdir(parents=True)
            for idx in range(1300):
                (proj / "crc" / f"f_{idx:04d}.c").write_text("int f(){return 0;}\n", encoding="utf-8")
            (proj / "igzip").mkdir(parents=True)
            (proj / "igzip" / "igzip_perf.c").write_text("int main(){return 0;}\n", encoding="utf-8")
            pre_large = harness.preflight_workspace(proj)
            mods = {m["module"] for m in pre_large["repo_profile"]["repo_modules"]}
            self.assertIn("crc", mods)
            self.assertIn("igzip", mods)
            self.assertIn("igzip/igzip_perf.c", pre_large["repo_profile"]["benchmark_candidates"])

        # 6. P2: Mode B cheatsheet parse_team_config.py CLI invocation works cleanly with rc=0
        with tempfile.TemporaryDirectory() as td:
            it_dir = Path(td) / "iter_1"
            it_dir.mkdir()
            tc = it_dir / "team_config.md"
            tc.write_text(
                "# Team Configuration\n## Task\ndemo\n## Direction\nopt\n\n## Roles\n"
                "### Role: profiler\n**Produces:** prof\n**Target Lock:** shared_read\n**Prompt:** Profile it.\n\n"
                "## Workflow\n- Phase 1: profiler\n",
                encoding="utf-8",
            )
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "parse_team_config.py"), str(tc), str(it_dir), "demo", "3", "--json", "--strict-deps"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue((it_dir / "team_plan.json").is_file())
            self.assertTrue((it_dir / "profiler_prompt.txt").is_file())


if __name__ == "__main__":
    unittest.main()
