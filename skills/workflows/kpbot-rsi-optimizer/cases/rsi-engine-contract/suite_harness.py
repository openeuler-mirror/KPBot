"""Comprehensive rsi_harness suite: preflight BFS, multi-case select-run, AgentRunner, loop, verify, daemon & CLI."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

import rsi_adjudicate
import rsi_harness


def _call_cli(fn, argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = fn(argv)
    return rc, out.getvalue(), err.getvalue()


def verify_runner_detection_and_commands() -> dict[str, bool]:
    with tempfile.TemporaryDirectory() as td:
        proj = Path(td) / "runner_proj"
        proj.mkdir()

        # 1) Auto-detection across env hints & project manifest dirs
        for env_key, expected in (("CLAUDECODE", "claude"), ("OPENCODE", "opencode"), ("CODEX_CI", "codex")):
            with mock.patch.dict(os.environ, {env_key: "1"}, clear=False), \
                 mock.patch.object(rsi_harness, "_safe_which", side_effect=lambda b: f"/usr/bin/{b}"):
                det = rsi_harness.detect_runner_environment(proj)
                assert det["host_hint"] == expected and det["recommended_runner"] == expected

        clean_env = {k: "" for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "OPENCODE", "OPENCODE_BIN", "CODEX_CI", "CODEX_THREAD_ID", "CODEX_SANDBOX")}
        for cfg_dir, expected in ((".claude", "claude"), (".opencode", "opencode"), (".agents", "codex")):
            subp = Path(td) / f"proj_{expected}"
            (subp / cfg_dir).mkdir(parents=True)
            (subp / cfg_dir / "kpbot-manifest.json").write_text("{}", encoding="utf-8")
            with mock.patch.dict(os.environ, clean_env, clear=False), \
                 mock.patch.object(rsi_harness, "_safe_which", side_effect=lambda b: f"/usr/bin/{b}"):
                assert rsi_harness.resolve_runner_kind("auto", subp) == expected

        # No CLI found -> RuntimeError
        with mock.patch.object(rsi_harness, "_safe_which", return_value=None):
            try:
                rsi_harness.resolve_runner_kind("auto", proj)
                raise AssertionError("expected RuntimeError")
            except RuntimeError:
                pass

        # 2) build_command across claude / opencode / codex / custom (supervisor, readonly, writable, allow_skip, oauth)
        r_claude = rsi_harness.AgentRunner("claude", auth_mode="oauth", disallowed_tools="WebFetch", allow_dangerously_skip_permissions=True)
        env_oauth = r_claude._build_env("t")
        assert "ANTHROPIC_API_KEY" not in env_oauth
        cmd_sup, env_sup = r_claude.build_command(session_id="s1", resume=False, model="m1", is_supervisor=True, max_turns=5)
        assert "--permission-mode" in cmd_sup and "plan" in cmd_sup and "--session-id" in cmd_sup and env_sup["RSI_READONLY"] == "1"
        cmd_wr, _ = r_claude.build_command(session_id="s1", resume=True, is_supervisor=False, action_policy="full_service_opt")
        assert "--dangerously-skip-permissions" in cmd_wr and "--resume" in cmd_wr
        r_claude_safe = rsi_harness.AgentRunner("claude", allow_dangerously_skip_permissions=False)
        cmd_safe, _ = r_claude_safe.build_command(is_supervisor=False, action_policy="repo_isolated_opt")
        assert "acceptEdits" in cmd_safe
        cmd_ro, _ = r_claude_safe.build_command(is_supervisor=False, action_policy="readonly_diagnose")
        assert "plan" in cmd_ro

        r_oc = rsi_harness.AgentRunner("opencode", allow_dangerously_skip_permissions=True)
        r_oc._opencode_help_cache = "--auto --session"
        cmd_oc1, _ = r_oc.build_command(session_id="oc1", model="gpt", is_supervisor=False)
        assert "--auto" in cmd_oc1 and "--session" in cmd_oc1
        r_oc._opencode_help_cache = "--dangerously-skip-permissions"
        cmd_oc2, _ = r_oc.build_command(is_supervisor=False)
        assert "--dangerously-skip-permissions" in cmd_oc2

        r_cx = rsi_harness.AgentRunner("codex")
        r_cx._codex_help_cache = "--skip-git-repo-check --approve-for-me --output-last-message"
        cmd_cx_ro, _ = r_cx.build_command(is_supervisor=True, codex_out_file=proj / "o.txt", model="o3")
        assert "read-only" in cmd_cx_ro and "-o" in cmd_cx_ro and "-m" in cmd_cx_ro
        cmd_cx_w1, _ = r_cx.build_command(is_supervisor=False)
        assert "--approve-for-me" in cmd_cx_w1
        r_cx._codex_help_cache = "--full-auto"
        cmd_cx_w2, _ = r_cx.build_command(is_supervisor=False)
        assert "--full-auto" in cmd_cx_w2
        r_cx._codex_help_cache = "minimal"
        cmd_cx_w3, _ = r_cx.build_command(is_supervisor=False)
        assert "workspace-write" in cmd_cx_w3

        # Custom without template & unsupported runner_kind
        try:
            rsi_harness.AgentRunner("custom").build_command()
            raise AssertionError("expected ValueError")
        except ValueError:
            pass
        try:
            rsi_harness.AgentRunner("invalid_runner").build_command()
            raise AssertionError("expected ValueError")
        except ValueError:
            pass

        # 3) _parse_output across JSON lines (result, text, item.text, invalid json, plain fallback)
        r_cust = rsi_harness.AgentRunner("custom", custom_cmd_template="cat")
        parsed = r_cust._parse_output(
            'not json\n{"bad\n{"total_cost_usd": 0.2, "usage": {"input_tokens": 10, "output_tokens": 5}, "result": "L1"}\n'
            '{"text": "L2"}\n{"item": {"text": "L3"}}\n'
        )
        assert parsed["text"] == "L1\nL2\nL3" and parsed["cost_usd"] == 0.2 and parsed["tokens"] == 15

        # 4) invoke timeout path (fast 0.2s timeout)
        r_to = rsi_harness.AgentRunner("custom", custom_cmd_template=f"{sys.executable} -c 'import time; time.sleep(5)'")
        with mock.patch.object(rsi_harness.time, "sleep"):
            res_to = r_to.invoke("hi", proj, timeout_seconds=0.1)
        assert res_to["timed_out"] is True and res_to["exit_code"] == 124

    return {"harness_runner_and_timeout_full": True}


def verify_preflight_multicase_and_cli() -> dict[str, bool]:
    with tempfile.TemporaryDirectory() as td:
        proj = Path(td) / "multi_mod_repo"
        proj.mkdir()
        (proj / "Makefile").write_text("all:\n\techo ok\nbench:\n\techo bench\n", encoding="utf-8")
        (proj / "main.py").write_text("V = 10.0\n", encoding="utf-8")
        (proj / "crc").mkdir()
        for i in range(350):
            (proj / "crc" / f"f_{i:03d}.c").write_text("int f(){return 0;}\n", encoding="utf-8")
        (proj / "igzip").mkdir()
        (proj / "igzip" / "igzip_perf.c").write_text("int main(){return 0;}\n", encoding="utf-8")
        (proj / "raid").mkdir()
        (proj / "raid" / "raid_bench.cc").write_text("int main(){return 0;}\n", encoding="utf-8")
        (proj / "go_svc").mkdir()
        (proj / "go_svc" / "app.go").write_text("package main\n", encoding="utf-8")
        (proj / "java_svc").mkdir()
        (proj / "java_svc" / "App.java").write_text("class App {}\n", encoding="utf-8")
        # Git init
        subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
        subprocess.run(["git", "config", "user.email", "t@local"], cwd=proj, check=True)
        subprocess.run(["git", "config", "user.name", "T"], cwd=proj, check=True)
        subprocess.run(["git", "add", "Makefile", "main.py"], cwd=proj, check=True)
        subprocess.run(["git", "commit", "-qm", "init"], cwd=proj, check=True)

        # CLI preflight
        rc_p, out_p, _ = _call_cli(rsi_harness.main, ["preflight", "--project-dir", str(proj)])
        assert rc_p == 0
        pre = json.loads(out_p)
        mods = {m["module"] for m in pre["repo_profile"]["repo_modules"]}
        assert {"crc", "igzip", "raid"}.issubset(mods)
        assert "igzip/igzip_perf.c" in pre["repo_profile"]["benchmark_candidates"]
        assert "bench" in pre["repo_profile"]["makefile_targets"]
        assert pre["repo_profile"]["requires_continue_or_new_choice"] is False
        assert "memoryhub_cli_available" in pre["kpbot_environment"]

        # CLI init (Case 1) + init --new-case (Case 2) + list-runs + select-run + pause + resume + note + verify
        rc_i1, out_i1, _ = _call_cli(
            rsi_harness.main,
            [
                "init",
                "--project-dir", str(proj),
                "--task", "case_one",
                "--run-id", "run_c1",
                "--repeats", "1",
                "--p99-stat-mode", "median",
                "--opt-scope", "core_code_and_build",
                "--max-team-size", "4",
                "--guardrails-json", '[{"metric":"aux","op":">=","value":1}]',
                "--eval-cmd-body", 'python3 -B -c "import json,main,os; open(os.environ[\'RSI_METRICS_OUT\'],\'w\').write(json.dumps({\'score\':main.V,\'aux\':2})) if os.environ.get(\'RSI_METRICS_OUT\') else None; print(f\'SCORE: {main.V}\')"',
                "--overwrite-eval",
            ],
        )
        assert rc_i1 == 0 and json.loads(out_i1)["baseline"]["score"] == 10.0
        assert "core_code_and_build" in (proj / ".kpbot" / "rsi" / "task.md").read_text(encoding="utf-8")

        # Pre-write real eval.sh then init --new-case without --eval-cmd-body preserves it
        real_eval = "#!/usr/bin/env bash\nset -euo pipefail\necho 'SCORE: 42.0'\n"
        (proj / ".kpbot" / "rsi" / "eval.sh").write_text(real_eval, encoding="utf-8")
        rc_i2, out_i2, _ = _call_cli(
            rsi_harness.main,
            ["init", "--project-dir", str(proj), "--task", "case_two", "--new-case", "--overwrite-eval", "--repeats", "1"],
        )
        assert rc_i2 == 0 and json.loads(out_i2)["baseline"]["score"] == 42.0

        rc_lr, out_lr, _ = _call_cli(rsi_harness.main, ["list-runs", "--project-dir", str(proj)])
        assert rc_lr == 0 and len(json.loads(out_lr)["runs"]) == 2
        rc_sr, out_sr, _ = _call_cli(rsi_harness.main, ["select-run", "--project-dir", str(proj), "--run-id", "run_c1"])
        assert rc_sr == 0 and json.loads(out_sr)["selected"]["run_id"] == "run_c1"

        # Missing run -> FileNotFoundError
        try:
            rsi_harness.select_rsi_run(proj, "no_such_run")
            raise AssertionError("expected FileNotFoundError")
        except FileNotFoundError:
            pass

        # Pause, resume, note, verify (pass & fail branches)
        assert _call_cli(rsi_harness.main, ["pause", "--project-dir", str(proj)])[0] == 0
        assert (proj / ".kpbot" / "rsi" / "PAUSE").is_file()
        assert _call_cli(rsi_harness.main, ["resume", "--project-dir", str(proj)])[0] == 0
        assert not (proj / ".kpbot" / "rsi" / "PAUSE").is_file()
        assert _call_cli(rsi_harness.main, ["note", "--project-dir", str(proj), "--message", "node2 settled"])[0] == 0
        rc_v, out_v, _ = _call_cli(rsi_harness.main, ["verify", "--project-dir", str(proj), "--repeats", "2"])
        assert rc_v == 0 and json.loads(out_v)["verified"] is True

        # Verify failure branches: frozen contract tamper check FIRST, then guardrail violation + SLA p99/error_rate + score regression
        rdir1 = proj / ".kpbot" / "rsi" / "runs" / "run_c1"
        acc1_path = rdir1 / "accepted_baseline.json"
        acc1 = json.loads(acc1_path.read_text(encoding="utf-8"))
        spec_p = Path(acc1["eval_spec_path"])
        spec = json.loads(spec_p.read_text(encoding="utf-8"))

        # 1) Tampering eval_spec.yaml without updating frozen baseline triggers frozen_contract_tampered
        spec["max_p99_ms"] = 20.0
        spec["max_error_rate"] = 0.0
        spec_p.write_text(json.dumps(spec), encoding="utf-8")
        v_tamp = rsi_harness.verify_committed_or_accepted_state(proj, rdir1, repeats=1)
        assert v_tamp["verified"] is False and any("frozen_contract_tampered" in i for i in v_tamp["issues"])

        # Refresh frozen contract digest for controlled negative-verify tests below
        acc1["frozen_contract_digests"] = rsi_adjudicate.compute_frozen_contract_digests(proj, spec_p, spec)
        acc1_path.write_text(json.dumps(acc1, indent=2), encoding="utf-8")
        v_miss_sla = rsi_harness.verify_committed_or_accepted_state(proj, rdir1, repeats=1)
        assert v_miss_sla["verified"] is False and any("missing required SLA metric" in i for i in v_miss_sla["issues"])

        # 2) Write eval emitting bad p99 + bad error_rate + bad guardrail (aux=0 < 1) + low score
        eval_p = proj / ".kpbot" / "rsi" / "eval.sh"
        eval_p.write_text(
            '#!/usr/bin/env bash\npython3 -c \'import json,os; json.dump({"score":1.0,"p99_ms":99.0,"error_rate":0.5,"aux":0.0,"correctness_passed":True}, open(os.environ["RSI_METRICS_OUT"],"w")); print("SCORE: 1.0")\'\n',
            encoding="utf-8",
        )
        acc1["frozen_contract_digests"] = rsi_adjudicate.compute_frozen_contract_digests(proj, spec_p, spec)
        acc1_path.write_text(json.dumps(acc1, indent=2), encoding="utf-8")
        v_bad_sla = rsi_harness.verify_committed_or_accepted_state(proj, rdir1, repeats=1)
        assert v_bad_sla["verified"] is False
        assert any("p99_stat_mode=median" in i for i in v_bad_sla["issues"])
        assert any("custom_guardrail_violated" in i for i in v_bad_sla["issues"])
        assert any("verified_score_regression" in i for i in v_bad_sla["issues"])

        # 3) Also check per_repeat p99 + median guardrail violation branch
        spec["p99_stat_mode"] = "per_repeat"
        spec["guardrails"] = [{"metric": "aux", "op": ">=", "value": 1, "stat_mode": "median"}]
        spec_p.write_text(json.dumps(spec), encoding="utf-8")
        acc1["frozen_contract_digests"] = rsi_adjudicate.compute_frozen_contract_digests(proj, spec_p, spec)
        acc1_path.write_text(json.dumps(acc1, indent=2), encoding="utf-8")
        v_bad_pr = rsi_harness.verify_committed_or_accepted_state(proj, rdir1, repeats=1)
        assert v_bad_pr["verified"] is False and any("repeat 1: p99_ms" in i for i in v_bad_pr["issues"]) and any("(median)" in i for i in v_bad_pr["issues"])

    return {"harness_preflight_multicase_verify_full": True}


def verify_loop_edge_cases_and_daemon() -> dict[str, bool]:
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        proj = base / "loop_repo"
        proj.mkdir()
        (proj / "app.py").write_text("S = 100.0\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
        subprocess.run(["git", "config", "user.email", "t@local"], cwd=proj, check=True)
        subprocess.run(["git", "config", "user.name", "T"], cwd=proj, check=True)
        subprocess.run(["git", "add", "app.py"], cwd=proj, check=True)
        subprocess.run(["git", "commit", "-qm", "init"], cwd=proj, check=True)

        # 1) Placeholder eval.sh guard blocks both run_rsi_loop and start_daemon
        init_ph = rsi_harness.init_rsi_workspace(proj, task_name="ph", run_id="run_ph", skip_baseline_eval=True)
        rdir_ph = Path(init_ph["run_dir"])
        dummy_runner = rsi_harness.AgentRunner("custom", custom_cmd_template="true")
        res_ph = rsi_harness.run_rsi_loop(proj, rdir_ph, dummy_runner, max_iters=1)
        assert res_ph["ok"] is False and "placeholder_eval_sh_detected" in str(res_ph["stopped_reason"])
        try:
            rsi_harness.start_daemon(proj, rdir_ph, [], "custom")
            raise AssertionError("expected RuntimeError on placeholder eval.sh")
        except RuntimeError:
            pass

        # 2) Real eval.sh: test supervisor retry (missing ### Role:), dependency_errors dispatch block,
        #    readonly_diagnose blocking exclusive role, failed handoff skipping consumer, timeout harvest, budget stop, stateless mode
        init_ok = rsi_harness.init_rsi_workspace(
            proj,
            task_name="loop_edges",
            run_id="run_edges",
            repeats=1,
            min_gain_pct=5.0,
            eval_body_cmd='python3 -B -c "import app; print(f\'SCORE: {app.S}\')"',
            overwrite_eval=True,
            new_case=True,
        )
        rdir = Path(init_ok["run_dir"])
        # Pre-seed 3 consecutive failures for direction "dead_dir" so exhausted_dirs triggers in supervisor prompt
        (rdir / "ledger.jsonl").write_text(
            "\n".join(json.dumps({"direction": "dead_dir", "verdict": "REJECT"}) for _ in range(3)) + "\n",
            encoding="utf-8",
        )
        (rdir / "OPERATOR_NOTES.md").write_text("- [2026-12-22] host quiet\n", encoding="utf-8")

        # 2a) Dependency hazard persists through retries -> DISPATCH_BLOCKED + budget_usd exhaustion
        bad_dep_cfg = (
            "---BEGIN TEAM_CONFIG---\n## Direction\ndep_bad\n## Roles\n"
            "### Role: a\n**Produces:** x\n**Prompt:** A\n"
            "### Role: b\n**Consumes:** a:x\n**Prompt:** B\n"
            "## Workflow\n- Phase 1: a, b\n---END TEAM_CONFIG---"
        )
        calls = {"n": 0}

        def fake_invoke_dep(self, prompt, **kw):
            calls["n"] += 1
            if calls["n"] == 1:
                return {"exit_code": 0, "timed_out": False, "duration_seconds": 0.1, "text": "missing role header", "cost_usd": 0.5, "tokens": 100, "raw_stdout": "", "raw_stderr": ""}
            return {"exit_code": 0, "timed_out": False, "duration_seconds": 0.1, "text": bad_dep_cfg, "cost_usd": 0.5, "tokens": 100, "raw_stdout": "", "raw_stderr": ""}

        with mock.patch.object(rsi_harness.AgentRunner, "invoke", fake_invoke_dep):
            res_dep = rsi_harness.run_rsi_loop(proj, rdir, dummy_runner, mode="stateless", max_iters=2, budget_usd=0.4)
        assert "budget_usd_exhausted" in str(res_dep["stopped_reason"])
        assert "DISPATCH_BLOCKED" in (rdir / "EVOLUTION_HISTORY.md").read_text(encoding="utf-8")

        # 2b) Readonly round: blocks exclusive role, skips consumer when handoff failed, reverts accidental dirty write, triggers timeout harvest & session refresh
        ro_cfg = (
            "---BEGIN TEAM_CONFIG---\n## Direction\ndiag_ro\n## Roles\n"
            "### Role: probe\n**Produces:** s\n**Target Lock:** shared_read\n**Model:** unallowed_m\n**Timeout:** 1\n**Prompt:** Probe.\n"
            "### Role: mutator\n**Target Lock:** exclusive\n**Prompt:** Mutate.\n"
            "### Role: consumer\n**Consumes:** probe:s\n**Target Lock:** shared_read\n**Prompt:** Consume.\n"
            "## Workflow\n- Phase 1: probe, mutator\n- Phase 2: consumer\n---END TEAM_CONFIG---"
        )
        (rdir / "iter_1").mkdir(parents=True, exist_ok=True)
        # Pre-seed a broken handoff_index.json so Phase 2 consumer is skipped
        (rdir / "iter_1" / "handoff_index.json").write_text(json.dumps({"artifacts": []}), encoding="utf-8")

        def fake_invoke_ro(self, prompt, is_supervisor=False, tag="", **kw):
            if is_supervisor:
                return {"exit_code": 0, "timed_out": False, "duration_seconds": 0.1, "text": ro_cfg, "cost_usd": 1.0, "tokens": 500, "raw_stdout": "", "raw_stderr": ""}
            if tag.endswith(".final_report"):
                return {"exit_code": 0, "timed_out": False, "duration_seconds": 0.1, "text": "Harvested report", "cost_usd": 0.2, "tokens": 50, "raw_stdout": "", "raw_stderr": ""}
            # Simulate accidental write during readonly round + timeout
            (proj / "app.py").write_text("S = 999.0\n", encoding="utf-8")
            return {"exit_code": 124, "timed_out": True, "duration_seconds": 0.2, "text": "", "cost_usd": 0.1, "tokens": 50, "raw_stdout": "", "raw_stderr": ""}

        with mock.patch.object(rsi_harness.AgentRunner, "invoke", fake_invoke_ro):
            res_ro = rsi_harness.run_rsi_loop(
                proj,
                rdir,
                dummy_runner,
                mode="persistent",
                max_iters=1,
                budget_tokens=100,
                agent_models={"allowed_m"},
                supervisor_refresh_cost=0.5,
                action_policy="readonly_diagnose",
            )
        assert "budget_tokens_exhausted" in str(res_ro["stopped_reason"])
        assert "S = 100.0" in (proj / "app.py").read_text(encoding="utf-8")

        # 2c) Supervisor worktree drift guard: modifying a tracked file during Supervisor turn halts loop WITHOUT discarding user edit!
        def fake_invoke_drift(self, prompt, **kw):
            (proj / "app.py").write_text("S = 123.0  # user concurrent edit\n", encoding="utf-8")
            return {"exit_code": 0, "timed_out": False, "duration_seconds": 0.1, "text": ro_cfg, "cost_usd": 0.1, "tokens": 10, "raw_stdout": "", "raw_stderr": ""}

        with mock.patch.object(rsi_harness.AgentRunner, "invoke", fake_invoke_drift):
            res_drift = rsi_harness.run_rsi_loop(proj, rdir, dummy_runner, max_iters=1)
        assert res_drift["ok"] is False and "supervisor_worktree_drift_detected" in str(res_drift["stopped_reason"])
        assert "user concurrent edit" in (proj / "app.py").read_text(encoding="utf-8")
        subprocess.run(["git", "checkout", "--", "app.py"], cwd=proj, check=True)

        # 2d) Consumes gate: missing handoff_index.json blocks consumer; partial handoff blocks exclusive role
        miss_cfg = (
            "---BEGIN TEAM_CONFIG---\n## Direction\ncons_gate\n## Roles\n"
            "### Role: p_only\n**Produces:** s1\n**Target Lock:** shared_read\n**Prompt:** P\n"
            "### Role: c_mut\n**Consumes:** p_only:s1\n**Target Lock:** exclusive\n**Prompt:** C\n"
            "## Workflow\n- Phase 1: p_only\n- Phase 2: c_mut\n---END TEAM_CONFIG---"
        )
        c_mut_ran = {"ran": False}

        def fake_invoke_cons(self, prompt, is_supervisor=False, tag="", **kw):
            if is_supervisor:
                return {"exit_code": 0, "timed_out": False, "duration_seconds": 0.1, "text": miss_cfg, "cost_usd": 0.1, "tokens": 10, "raw_stdout": "", "raw_stderr": ""}
            if "c_mut" in tag:
                c_mut_ran["ran"] = True
            return {"exit_code": 0, "timed_out": False, "duration_seconds": 0.1, "text": "ok", "cost_usd": 0.1, "tokens": 10, "raw_stdout": "", "raw_stderr": ""}

        with mock.patch.object(rsi_harness.AgentRunner, "invoke", fake_invoke_cons):
            rsi_harness.run_rsi_loop(proj, rdir, dummy_runner, max_iters=2, start_iter=2)
        assert c_mut_ran["ran"] is False

        # 3) Daemon lifecycle: start-daemon (mocked Popen), already_running, daemon-status, stop-daemon (graceful & force with mismatch & match)
        fake_proc = mock.MagicMock(pid=999991)
        fake_id = {"pid": 999991, "pgid": 999991, "lstart": "Mon Jan 1 00:00:00 2026", "cmdline": f"python3 rsi_harness.py run --run-dir {rdir}"}
        with mock.patch.object(rsi_harness, "_read_process_identity", return_value=fake_id):
            with mock.patch.object(rsi_harness.subprocess, "Popen", return_value=fake_proc):
                rc_sd, out_sd, _ = _call_cli(
                    rsi_harness.main,
                    [
                        "start-daemon",
                        "--project-dir", str(proj),
                        "--run-dir", str(rdir),
                        "--runner", "custom",
                        "--custom-runner-cmd", "true",
                        "--max-team-size", "3",
                        "--allow-dangerously-skip-permissions",
                        "--disallowed-tools", "WebFetch",
                        "--resume-session-id", "sid1",
                        "--supervisor-model", "m1",
                        "--agent-models", "m1,m2",
                    ],
                )
                assert rc_sd == 0 and json.loads(out_sd)["started"] is True

                # Calling start_daemon again reports already_running=True
                again = rsi_harness.start_daemon(proj, rdir, [], "custom")
                assert again["already_running"] is True

            # daemon-status CLI
            rc_ds, out_ds, _ = _call_cli(rsi_harness.main, ["daemon-status", "--project-dir", str(proj), "--run-dir", str(rdir)])
            assert rc_ds == 0 and json.loads(out_ds)["daemon_running"] is True

            # stop-daemon graceful
            rc_sg, out_sg, _ = _call_cli(rsi_harness.main, ["stop-daemon", "--project-dir", str(proj), "--run-dir", str(rdir)])
            assert rc_sg == 0 and json.loads(out_sg)["stopped_mode"] == "graceful_pause_after_current_iter"

            # stop-daemon --force with matched daemon (mock killpg & sleep)
            with mock.patch.object(rsi_harness.os, "killpg"), mock.patch.object(rsi_harness.time, "sleep"):
                rc_sf, out_sf, _ = _call_cli(rsi_harness.main, ["stop-daemon", "--project-dir", str(proj), "--run-dir", str(rdir), "--force"])
                assert rc_sf == 0 and json.loads(out_sf)["stopped_mode"] == "force_killed_and_recovered"

        # stop-daemon --force when PID reused / identity mismatched -> skips kill safely
        (rdir / "daemon.json").write_text(json.dumps({"pid": 999992, "process_lstart": "OLD", "run_dir": str(rdir)}), encoding="utf-8")
        with mock.patch.object(rsi_harness, "_read_process_identity", return_value={"pid": 999992, "pgid": 1, "lstart": "NEW", "cmdline": "vim"}):
            st_mis = rsi_harness.stop_daemon(proj, rdir, force=True)
            assert "skipped_identity_mismatch" in st_mis["stopped_mode"]

        # _matches_daemon_identity extra mismatch branches
        with mock.patch.object(rsi_harness, "_read_process_identity", return_value={"pid": 10, "pgid": 10, "lstart": "A", "cmdline": "other_prog"}):
            assert not rsi_harness._matches_daemon_identity(10, {"process_lstart": "A"})[0]
        with mock.patch.object(rsi_harness, "_read_process_identity", return_value={"pid": 10, "pgid": 10, "lstart": "B", "cmdline": "rsi_harness.py"}):
            assert not rsi_harness._matches_daemon_identity(10, {"process_lstart": "A"})[0]
        with mock.patch.object(rsi_harness, "_read_process_identity", return_value={"pid": 10, "pgid": 10, "lstart": "A", "cmdline": "rsi_harness.py"}):
            assert not rsi_harness._matches_daemon_identity(10, {"process_lstart": "A", "run_dir": "/other/run"})[0]

        # _cleanup_daemon_meta_if_self
        (rdir / "daemon.json").write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
        rsi_harness._cleanup_daemon_meta_if_self(rdir)
        assert not (rdir / "daemon.json").is_file()

        # CLI run subcommand with mocked run_rsi_loop
        with mock.patch.object(rsi_harness, "run_rsi_loop", return_value={"ok": True}):
            rc_r, _, _ = _call_cli(rsi_harness.main, ["run", "--project-dir", str(proj), "--run-dir", str(rdir), "--runner", "custom", "--custom-runner-cmd", "true"])
            assert rc_r == 0

    return {"harness_loop_edges_and_daemon_full": True}


def run_all() -> dict[str, bool]:
    out: dict[str, bool] = {}
    out.update(verify_runner_detection_and_commands())
    out.update(verify_preflight_multicase_and_cli())
    out.update(verify_loop_edge_cases_and_daemon())
    return out
