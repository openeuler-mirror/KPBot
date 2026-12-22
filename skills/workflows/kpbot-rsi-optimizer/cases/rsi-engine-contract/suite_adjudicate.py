"""Comprehensive P0-3 adjudication, git branch/patch_only, guardrails, recovery, and CLI suite."""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import tempfile
from pathlib import Path

import rsi_adjudicate
import rsi_harness


def _call_cli(fn, argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = fn(argv)
    return rc, out.getvalue(), err.getvalue()


def _init_git_repo(proj: Path, files: dict[str, str]) -> tuple[str, str]:
    proj.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        fp = proj / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
    subprocess.run(["git", "config", "user.email", "dev@kpbot.local"], cwd=proj, check=True)
    subprocess.run(["git", "config", "user.name", "KPBot Dev"], cwd=proj, check=True)
    subprocess.run(["git", "add", "."], cwd=proj, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=proj, check=True)
    br = subprocess.check_output(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=proj, text=True).strip()
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=proj, text=True).strip()
    return br, sha


def verify_verdict_and_recovery_core() -> dict[str, bool]:
    # 1) Pure stats / bootstrap / identity / YAML spec loader helpers
    assert rsi_adjudicate.bootstrap_ci_95_gain_pct(0.0, [10.0]) == (0.0, 0.0)
    assert rsi_adjudicate.bootstrap_ci_95_gain_pct(100.0, [120.0]) == (20.0, 20.0)
    lo, hi = rsi_adjudicate.bootstrap_ci_95_gain_pct(100.0, [110.0, 112.0, 114.0], stat_mode="median")
    assert lo > 0 and hi >= lo
    assert rsi_adjudicate.identities_match(None, {"v": 1})[0] is False
    assert rsi_adjudicate.identities_match({"ok": True, "identity": {"v": 1}}, None, require_expected=False)[0] is True
    assert rsi_adjudicate.identities_match({"ok": True, "identity": {"v": 1}}, None, require_expected=True)[0] is False

    # 2) Pure _decide_from_eval_record branch coverage (all SLA, guardrail, noise, CI, CAS, readonly branches)
    base_acc = {
        "baseline_id": "A0",
        "score": 100.0,
        "stat_mode": "mean",
        "target_identity": {"v": "A0"},
        "metrics": {"decode_mbps": 1000.0, "zero_metric": 0.0, "mem_mb": 500.0},
    }
    good_id = {"ok": True, "identity": {"v": "B1"}}
    base_att = {
        "parent_baseline_id": "A0",
        "parent_score": 100.0,
        "candidate_manifest": {"expected_identity": {"v": "B1"}},
        "is_readonly_round": False,
    }

    # Readonly round: clean vs drifted
    ro_att = {**base_att, "is_readonly_round": True}
    assert rsi_adjudicate._decide_from_eval_record(ro_att, {"pre_identity": {"ok": True, "identity": {"v": "A0"}}}, base_acc, {})[0] == "INCONCLUSIVE"
    assert "drifted" in rsi_adjudicate._decide_from_eval_record(ro_att, {"pre_identity": good_id}, base_acc, {})[1]

    # Post-eval identity mismatch & missing runs
    assert "post_eval_identity_mismatch" in rsi_adjudicate._decide_from_eval_record(
        base_att, {"pre_identity": good_id, "post_identity": {"ok": True, "identity": {"v": "DRIFT"}}, "runs": []}, base_acc, {}
    )[1]
    assert "missing_eval_runs" in rsi_adjudicate._decide_from_eval_record(
        base_att, {"pre_identity": good_id, "post_identity": good_id, "runs": []}, base_acc, {}
    )[1]

    # Missing score / zero score / missing SLA p99 / missing SLA error_rate / error_rate > 0 with max_error_rate=None
    def mk_rec(runs):
        return {"pre_identity": good_id, "post_identity": good_id, "runs": runs}

    assert rsi_adjudicate._decide_from_eval_record(base_att, mk_rec([{"exit_code": 0, "score": None, "metrics": {}}]), base_acc, {})[0] == "INCONCLUSIVE"
    assert rsi_adjudicate._decide_from_eval_record(base_att, mk_rec([{"exit_code": 0, "score": 0.0, "metrics": {}}]), base_acc, {})[0] == "REJECT"
    assert rsi_adjudicate._decide_from_eval_record(base_att, mk_rec([{"exit_code": 0, "score": 120.0, "metrics": {}}]), base_acc, {"max_p99_ms": 30.0})[0] == "INCONCLUSIVE"
    assert rsi_adjudicate._decide_from_eval_record(base_att, mk_rec([{"exit_code": 0, "score": 120.0, "metrics": {}}]), base_acc, {"max_error_rate": 0.0})[0] == "INCONCLUSIVE"
    assert rsi_adjudicate._decide_from_eval_record(base_att, mk_rec([{"exit_code": 0, "score": 120.0, "metrics": {"error_rate": 0.02}}]), base_acc, {})[0] == "REJECT"

    # Generic guardrails: >=, >, <=, <, max_regression_pct (higher & lower_is_better, missing metric, missing baseline, baseline<=0, optional skip)
    g_pass_spec = {
        "min_gain_pct": 5.0,
        "guardrails": [
            "ignore_non_dict",
            {"metric": "", "op": ">=", "value": 1},
            {"metric": "opt_missing", "op": ">=", "value": 1, "required": False},
            {"metric": "decode_mbps", "op": ">=", "value": 900},
            {"metric": "decode_mbps", "op": ">", "value": 950},
            {"metric": "mem_mb", "op": "<=", "value": 600},
            {"metric": "mem_mb", "op": "<", "value": 601},
            {"metric": "decode_mbps", "op": "max_regression_pct", "value": 5.0},
            {"metric": "mem_mb", "op": "max_regression_pct", "value": 10.0, "lower_is_better": True},
        ],
    }
    v_gp, _, st_gp = rsi_adjudicate._decide_from_eval_record(
        base_att, mk_rec([{"exit_code": 0, "score": 120.0, "metrics": {"decode_mbps": 980.0, "mem_mb": 520.0}}]), base_acc, g_pass_spec
    )
    assert v_gp == "ACCEPT" and "guardrail_summary" in st_gp["metrics"]

    # Guardrail violations & inconclusive branches
    assert rsi_adjudicate._decide_from_eval_record(
        base_att, mk_rec([{"exit_code": 0, "score": 120.0, "metrics": {}}]), base_acc,
        {"guardrails": [{"metric": "req_m", "op": ">=", "value": 1, "required": True}]},
    )[0] == "INCONCLUSIVE"
    assert rsi_adjudicate._decide_from_eval_record(
        base_att, mk_rec([{"exit_code": 0, "score": 120.0, "metrics": {"new_m": 5.0}}]), base_acc,
        {"guardrails": [{"metric": "new_m", "op": "max_regression_pct", "value": 5.0}]},
    )[0] == "INCONCLUSIVE"
    assert rsi_adjudicate._decide_from_eval_record(
        base_att, mk_rec([{"exit_code": 0, "score": 120.0, "metrics": {"zero_metric": 5.0}}]), base_acc,
        {"guardrails": [{"metric": "zero_metric", "op": "max_regression_pct", "value": 5.0}]},
    )[0] == "INCONCLUSIVE"
    assert rsi_adjudicate._decide_from_eval_record(
        base_att, mk_rec([{"exit_code": 0, "score": 120.0, "metrics": {"decode_mbps": 800.0}}]), base_acc,
        {"guardrails": [{"metric": "decode_mbps", "op": "max_regression_pct", "value": 5.0}]},
    )[0] == "REJECT"

    # Median p99_stat_mode & per-guardrail stat_mode="median": single repeat spike tolerated if median passes; median breach rejects
    med_spec = {
        "min_gain_pct": 5.0,
        "max_p99_ms": 0.045,
        "p99_stat_mode": "median",
        "guardrails": [{"metric": "decode_mbps", "op": "max_regression_pct", "value": 10.0, "stat_mode": "median"}],
    }
    med_pass_runs = [
        {"exit_code": 0, "score": 120.0, "metrics": {"p99_ms": 0.041, "decode_mbps": 980.0}},
        {"exit_code": 0, "score": 121.0, "metrics": {"p99_ms": 0.046, "decode_mbps": 850.0}},
        {"exit_code": 0, "score": 122.0, "metrics": {"p99_ms": 0.042, "decode_mbps": 970.0}},
    ]
    v_mp, _, st_mp = rsi_adjudicate._decide_from_eval_record(base_att, mk_rec(med_pass_runs), base_acc, med_spec)
    assert v_mp == "ACCEPT" and st_mp["metrics"]["median_p99_ms_across_repeats"] == 0.042
    med_fail_p99 = [
        {"exit_code": 0, "score": 120.0, "metrics": {"p99_ms": 0.046, "decode_mbps": 980.0}},
        {"exit_code": 0, "score": 121.0, "metrics": {"p99_ms": 0.047, "decode_mbps": 980.0}},
        {"exit_code": 0, "score": 122.0, "metrics": {"p99_ms": 0.041, "decode_mbps": 980.0}},
    ]
    v_mfp, r_mfp, _ = rsi_adjudicate._decide_from_eval_record(base_att, mk_rec(med_fail_p99), base_acc, med_spec)
    assert v_mfp == "REJECT" and "p99_stat_mode=median" in r_mfp
    med_fail_g = [
        {"exit_code": 0, "score": 120.0, "metrics": {"p99_ms": 0.041, "decode_mbps": 850.0}},
        {"exit_code": 0, "score": 121.0, "metrics": {"p99_ms": 0.041, "decode_mbps": 860.0}},
        {"exit_code": 0, "score": 122.0, "metrics": {"p99_ms": 0.041, "decode_mbps": 980.0}},
    ]
    v_mfg, r_mfg, _ = rsi_adjudicate._decide_from_eval_record(base_att, mk_rec(med_fail_g), base_acc, med_spec)
    assert v_mfg == "REJECT" and "(median)" in r_mfg

    # no_change_round pure decision check (clean vs drifted)
    nc_att = {**base_att, "candidate_manifest": {"no_change_round": True, "reason": "6-pair A/B falsified"}}
    v_nc_ok, r_nc_ok, _ = rsi_adjudicate._decide_from_eval_record(nc_att, {"pre_identity": {"ok": True, "identity": {"v": "A0"}}}, base_acc, {})
    assert v_nc_ok == "INCONCLUSIVE" and "falsified_no_change_round" in r_nc_ok
    v_nc_dr, r_nc_dr, _ = rsi_adjudicate._decide_from_eval_record(nc_att, {"pre_identity": good_id}, base_acc, {})
    assert v_nc_dr == "INCONCLUSIVE" and "no_change_round_target_drifted" in r_nc_dr

    # High CV noise -> INCONCLUSIVE; CI crosses zero -> INCONCLUSIVE; insufficient gain -> REJECT; stale parent -> INCONCLUSIVE
    assert "excessive_measurement_noise" in rsi_adjudicate._decide_from_eval_record(
        base_att, mk_rec([{"exit_code": 0, "score": 50.0, "metrics": {}}, {"exit_code": 0, "score": 200.0, "metrics": {}}]), base_acc, {"max_cv": 0.10}
    )[1]
    assert "ci95_crosses_zero" in rsi_adjudicate._decide_from_eval_record(
        base_att, mk_rec([{"exit_code": 0, "score": 98.0, "metrics": {}}, {"exit_code": 0, "score": 106.0, "metrics": {}}]), base_acc, {"max_cv": 0.20, "stat_mode": "mean"}
    )[1]
    assert "insufficient_gain" in rsi_adjudicate._decide_from_eval_record(
        base_att, mk_rec([{"exit_code": 0, "score": 101.0, "metrics": {}}]), base_acc, {"min_gain_pct": 5.0}
    )[1]
    stale_att = {**base_att, "parent_baseline_id": "OLD_BASE"}
    assert "stale_parent_baseline" in rsi_adjudicate._decide_from_eval_record(
        stale_att, mk_rec([{"exit_code": 0, "score": 120.0, "metrics": {}}]), base_acc, {"min_gain_pct": 5.0}
    )[1]

    # 3) Full 6-scenario live-target adjudication + crash recovery + CLI subcommands (init-baseline, begin-attempt, adjudicate, recover, status)
    with tempfile.TemporaryDirectory() as td:
        proj = Path(td) / "service_repo"
        proj.mkdir()
        run_dir = proj / ".kpbot" / "rsi" / "runs" / "run_p0"
        run_dir.mkdir(parents=True)

        # YAML (non-JSON) eval_spec.yaml parser check
        yaml_spec = proj / "yaml_spec.yaml"
        yaml_spec.write_text("# comment\ntask: y_task\nrepeats: 2\nmin_gain_pct: 3.5\nflag_on: true\nflag_off: false\nmax_p99_ms: null\n", encoding="utf-8")
        parsed_yaml = rsi_adjudicate.load_eval_spec(yaml_spec)
        assert parsed_yaml["repeats"] == 2 and parsed_yaml["flag_on"] is True and parsed_yaml["flag_off"] is False and parsed_yaml["max_p99_ms"] is None

        # recover_run before baseline initialized
        assert rsi_adjudicate.recover_run(proj, run_dir)["recovered"] is False
        # audit_status before baseline initialized
        assert rsi_adjudicate.audit_status(proj, run_dir)["blocker_reason"] == "baseline_not_initialized"

        live_file = proj / "live_target.json"
        eval_ctrl = proj / "eval_behavior.json"
        live_file.write_text(json.dumps({"version": "A0", "healthy": True}), encoding="utf-8")
        eval_ctrl.write_text(json.dumps({"score": 100.0, "exit_code": 0, "p99_ms": 30.0, "correctness": True}), encoding="utf-8")

        (proj / "read_id.sh").write_text(
            '#!/usr/bin/env bash\npython3 -c \'import json; d=json.load(open("live_target.json")); print(json.dumps({"version": d["version"]}))\'\n',
            encoding="utf-8",
        )
        (proj / "health.sh").write_text(
            '#!/usr/bin/env bash\npython3 -c \'import json,sys; d=json.load(open("live_target.json")); sys.exit(0 if d.get("healthy") else 1)\'\n',
            encoding="utf-8",
        )
        (proj / "restore_A0.sh").write_text(
            '#!/usr/bin/env bash\npython3 -c \'import json; json.dump({"version":"A0","healthy":True}, open("live_target.json","w"))\'\n',
            encoding="utf-8",
        )
        (proj / "restore_B1.sh").write_text(
            '#!/usr/bin/env bash\npython3 -c \'import json; json.dump({"version":"B1","healthy":True}, open("live_target.json","w"))\'\n',
            encoding="utf-8",
        )
        (proj / "eval.sh").write_text(
            """#!/usr/bin/env bash
python3 - <<'PY'
import json, os, sys
c = json.load(open("eval_behavior.json"))
if os.environ.get("RSI_METRICS_OUT"):
    json.dump({"score": c["score"], "correctness_passed": c.get("correctness", True), "p99_ms": c.get("p99_ms", 25.0), "error_rate": c.get("error_rate", 0.0)}, open(os.environ["RSI_METRICS_OUT"], "w"))
print(f"SCORE: {c['score']}")
sys.exit(int(c.get("exit_code", 0)))
PY
""",
            encoding="utf-8",
        )
        spec_path = proj / "eval_spec.yaml"
        spec_path.write_text(
            json.dumps(
                {
                    "task": "p0_test",
                    "target_id": "node01",
                    "eval_cmd": "bash eval.sh",
                    "identity_cmd": "bash read_id.sh",
                    "health_check_cmd": "bash health.sh",
                    "restore_cmd": "bash restore_A0.sh",
                    "repeats": 1,
                    "min_gain_pct": 5.0,
                    "max_p99_ms": 40.0,
                    "max_error_rate": 0.0,
                }
            ),
            encoding="utf-8",
        )

        # CLI init-baseline
        rc_ib, out_ib, _ = _call_cli(
            rsi_adjudicate.main,
            ["init-baseline", "--project-dir", str(proj), "--run-dir", str(run_dir), "--eval-spec", str(spec_path), "--baseline-id", "A0", "--expected-identity-json", '{"version":"A0"}'],
        )
        assert rc_ib == 0 and json.loads(out_ib)["score"] == 100.0

        # Scenario 1: ACCEPT via CLI begin-attempt (@file) + adjudicate (tuning_record_only with forward/reverse cmds)
        live_file.write_text(json.dumps({"version": "B1", "healthy": True}), encoding="utf-8")
        eval_ctrl.write_text(json.dumps({"score": 115.0, "exit_code": 0, "p99_ms": 26.0, "correctness": True}), encoding="utf-8")
        cand_f = Path(td) / "c1.json"
        cand_f.write_text(
            json.dumps(
                {
                    "candidate_id": "B1",
                    "expected_identity": {"version": "B1"},
                    "hypothesis": "Tune sysctl read_ahead",
                    "tuning_summary": "Set ra=1024",
                    "tuning_params": {"ra": 1024},
                    "forward_cmds": ["echo apply"],
                    "reverse_cmds": ["echo revert"],
                    "restore_cmd": "bash restore_A0.sh",
                    "become_baseline_restore_cmd": "bash restore_B1.sh",
                    "skills_used": [{"id": "use-analysis"}],
                    "applicability_boundaries": ["NVMe only"],
                }
            ),
            encoding="utf-8",
        )
        assert _call_cli(rsi_adjudicate.main, ["begin-attempt", "--run-dir", str(run_dir), "--iter", "1", "--attempt-id", "att_1", "--candidate-json", f"@{cand_f}", "--direction", "io_opt"])[0] == 0
        rc_a1, out_a1, _ = _call_cli(rsi_adjudicate.main, ["adjudicate", "--project-dir", str(proj), "--run-dir", str(run_dir), "--iter", "1", "--attempt-id", "att_1"])
        assert rc_a1 == 0 and json.loads(out_a1)["verdict"] == "ACCEPT"

        # Scenario 2: Readonly diagnostic round via CLI
        assert _call_cli(rsi_adjudicate.main, ["begin-attempt", "--run-dir", str(run_dir), "--iter", "2", "--attempt-id", "att_2_ro", "--candidate-json", '{"candidate_id":"ro2"}', "--readonly-round"])[0] == 0
        rc_ro, out_ro, _ = _call_cli(rsi_adjudicate.main, ["adjudicate", "--project-dir", str(proj), "--run-dir", str(run_dir), "--iter", "2", "--attempt-id", "att_2_ro"])
        assert rc_ro == 0 and json.loads(out_ro)["recovery_status"] == "readonly_verified_A"

        # Scenario 3: Correctness failure -> REJECT with LIFO reverse_cmds + restore B1
        live_file.write_text(json.dumps({"version": "B2", "healthy": True}), encoding="utf-8")
        eval_ctrl.write_text(json.dumps({"score": 0.0, "exit_code": 0, "p99_ms": 20.0, "correctness": False}), encoding="utf-8")
        rsi_adjudicate.begin_attempt(run_dir, 3, "att_3", {"candidate_id": "B2", "expected_identity": {"version": "B2"}, "reverse_cmds": ["true"]}, direction="bad_dir")
        v3 = rsi_adjudicate.adjudicate_attempt(proj, run_dir, 3, "att_3")
        assert v3["verdict"] == "REJECT" and v3["recovery_status"] == "restored_and_verified_A"

        # Scenario 4: Non-zero exit after high SCORE -> INCONCLUSIVE
        live_file.write_text(json.dumps({"version": "B3", "healthy": True}), encoding="utf-8")
        eval_ctrl.write_text(json.dumps({"score": 999.0, "exit_code": 2, "p99_ms": 15.0, "correctness": True}), encoding="utf-8")
        rsi_adjudicate.begin_attempt(run_dir, 4, "att_4", {"candidate_id": "B3", "expected_identity": {"version": "B3"}}, direction="bad_dir")
        v4 = rsi_adjudicate.adjudicate_attempt(proj, run_dir, 4, "att_4")
        assert v4["verdict"] == "INCONCLUSIVE" and "eval_nonzero_exit" in v4["reason"]

        # Scenario 5: Crash before eval finishes AFTER writing candidate_manifest.json with reverse_cmds ->
        #             recover merges reverse_cmds & executes rollback even when live state is unhealthy or git unchanged!
        rev_marker = proj / "rev_executed.txt"
        rsi_adjudicate.begin_attempt(run_dir, 5, "att_5_inc", {"candidate_id": "B5_inc", "expected_identity": {"version": "B5_inc"}}, direction="d5")
        (run_dir / "iter_5").mkdir(parents=True, exist_ok=True)
        (run_dir / "iter_5" / "candidate_manifest.json").write_text(
            json.dumps({"candidate_id": "B5_inc", "reverse_cmds": [f"echo ROLLED_BACK > '{rev_marker}'"]}),
            encoding="utf-8",
        )
        rc_r_inc, out_r_inc, _ = _call_cli(rsi_adjudicate.main, ["recover", "--project-dir", str(proj), "--run-dir", str(run_dir)])
        assert rc_r_inc == 0 and json.loads(out_r_inc)["actions_taken"][0]["action"] == "aborted_incomplete_eval_and_restored_baseline"
        assert rev_marker.is_file() and "ROLLED_BACK" in rev_marker.read_text(encoding="utf-8")

        live_file.write_text(json.dumps({"version": "B5", "healthy": True}), encoding="utf-8")
        eval_ctrl.write_text(json.dumps({"score": 135.0, "exit_code": 0, "p99_ms": 22.0, "correctness": True}), encoding="utf-8")
        (proj / "restore_B5.sh").write_text(
            '#!/usr/bin/env bash\npython3 -c \'import json; json.dump({"version":"B5","healthy":True}, open("live_target.json","w"))\'\n',
            encoding="utf-8",
        )
        rsi_adjudicate.begin_attempt(run_dir, 6, "att_6", {"candidate_id": "B5", "expected_identity": {"version": "B5"}, "become_baseline_restore_cmd": "bash restore_B5.sh"})
        crash = rsi_adjudicate.adjudicate_attempt(proj, run_dir, 6, "att_6", simulate_crash_after_eval=True)
        assert crash["simulated_crash"] is True
        rec1 = rsi_adjudicate.recover_run(proj, run_dir)
        rec2 = rsi_adjudicate.recover_run(proj, run_dir)
        assert rec1["status"]["accepted_baseline"]["baseline_id"] == "B5" and rec2["actions_taken"] == []

        # Scenario 6: Restore failure -> RECOVERY_FAILED blocks next begin_attempt + CLI status rc=2
        live_file.write_text(json.dumps({"version": "B6", "healthy": False}), encoding="utf-8")
        eval_ctrl.write_text(json.dumps({"score": 80.0, "exit_code": 0, "p99_ms": 55.0, "correctness": True}), encoding="utf-8")
        (proj / "restore_B5.sh").write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
        rsi_adjudicate.begin_attempt(run_dir, 7, "att_7", {"candidate_id": "B6", "expected_identity": {"version": "B6"}, "reverse_cmds": ["exit 1"]})
        rc_rf, out_rf, _ = _call_cli(rsi_adjudicate.main, ["adjudicate", "--project-dir", str(proj), "--run-dir", str(run_dir), "--iter", "7", "--attempt-id", "att_7"])
        assert rc_rf == 3 and json.loads(out_rf)["recovery_status"] == "RECOVERY_FAILED"
        rc_st, out_st, _ = _call_cli(rsi_adjudicate.main, ["status", "--project-dir", str(proj), "--run-dir", str(run_dir), "--refresh-live"])
        assert rc_st == 0 and json.loads(out_st)["can_start_next_iter"] is False
        try:
            rsi_adjudicate.begin_attempt(run_dir, 8, "att_8", {"candidate_id": "B8"})
            raise AssertionError("expected RuntimeError on RECOVERY_FAILED blocker")
        except RuntimeError:
            pass

    return {"p0_3_verdict_recovery_and_cli_full": True}


def verify_git_branches_patch_only_and_dirty_parent() -> dict[str, bool]:
    # 1) Dedicated git branch commits + branch mismatch blocker + restore_worktree_snapshot never moving master/main + protected branch refusal
    with tempfile.TemporaryDirectory() as td:
        proj = Path(td) / "git_opt_repo"
        base_branch, base_sha = _init_git_repo(proj, {"kernel.py": "SCORE = 100.0\n"})
        init_a = rsi_harness.init_rsi_workspace(
            project_dir=proj,
            task_name="git_opt",
            run_id="run_git_01",
            repeats=1,
            min_gain_pct=5.0,
            eval_body_cmd='python3 -B -c "import kernel; print(f\'SCORE: {kernel.SCORE}\')"',
        )
        rdir = Path(init_a["run_dir"])

        # Iter 1 ACCEPT -> creates kpbot/rsi/run_git_01 commit + patch + record + index
        rsi_adjudicate.begin_attempt(rdir, 1, "att_1", {"candidate_id": "stub"})
        (proj / "kernel.py").write_text("SCORE = 140.0\n", encoding="utf-8")
        (proj / "helper.py").write_text("H = 1\n", encoding="utf-8")
        id1 = rsi_adjudicate.default_git_identity(proj)
        (rdir / "iter_1" / "candidate_manifest.json").write_text(
            json.dumps({"candidate_id": "cand_git_1", "direction": "vec", "expected_identity": id1}),
            encoding="utf-8",
        )
        v1 = rsi_adjudicate.adjudicate_attempt(proj, rdir, 1, "att_1")
        assert v1["verdict"] == "ACCEPT"
        assert v1["checkpoint"]["mode"] == "git_commit"
        assert v1["checkpoint"]["git_branch"] == "kpbot/rsi/run_git_01"
        assert subprocess.check_output(["git", "rev-parse", base_branch], cwd=proj, text=True).strip() == base_sha

        # Iter 2 ACCEPT on existing kpbot/rsi/run_git_01 branch (reuses branch)
        rsi_adjudicate.begin_attempt(rdir, 2, "att_2", {"candidate_id": "stub2"})
        (proj / "kernel.py").write_text("SCORE = 170.0\n", encoding="utf-8")
        id2 = rsi_adjudicate.default_git_identity(proj)
        explicit_cm = Path(td) / "cm2.json"
        explicit_cm.write_text(json.dumps({"candidate_id": "cand_git_2", "expected_identity": id2}), encoding="utf-8")
        v2 = rsi_adjudicate.adjudicate_attempt(proj, rdir, 2, "att_2", candidate_manifest_file=explicit_cm)
        assert v2["verdict"] == "ACCEPT" and v2["checkpoint"]["git_branch"] == "kpbot/rsi/run_git_01"

        # Switch back to base_branch -> audit_status reports branch_mismatch; restore_worktree_snapshot restores without moving base_branch
        subprocess.run(["git", "checkout", "-q", base_branch], cwd=proj, check=True)
        st_mis = rsi_adjudicate.audit_status(proj, rdir)
        assert not st_mis["can_start_next_iter"] and "branch_mismatch" in str(st_mis["blocker_reason"])
        acc = json.loads((rdir / "accepted_baseline.json").read_text(encoding="utf-8"))
        ok_r, _ = rsi_adjudicate.restore_worktree_snapshot(proj, acc["worktree_snapshot"])
        assert ok_r and subprocess.check_output(["git", "rev-parse", base_branch], cwd=proj, text=True).strip() == base_sha

        # Iter 3 REJECT -> auto-restores git working tree snapshot AND preserves untracked .gitignore!
        (proj / ".gitignore").write_text("*.tmp\n", encoding="utf-8")
        rsi_adjudicate.begin_attempt(rdir, 3, "att_3", {"candidate_id": "stub3"})
        (proj / "kernel.py").write_text("SCORE = 50.0\n", encoding="utf-8")
        id3 = rsi_adjudicate.default_git_identity(proj)
        (rdir / "iter_3" / "candidate_manifest.json").write_text(json.dumps({"candidate_id": "cand_bad", "expected_identity": id3}), encoding="utf-8")
        v3 = rsi_adjudicate.adjudicate_attempt(proj, rdir, 3, "att_3")
        assert v3["verdict"] == "REJECT" and "170.0" in (proj / "kernel.py").read_text(encoding="utf-8")
        assert (proj / ".gitignore").is_file() and "*.tmp" in (proj / ".gitignore").read_text(encoding="utf-8")

        # Frozen contract tamper check: modifying eval.sh or eval_spec.yaml is caught before running eval!
        orig_eval_sh = (proj / ".kpbot" / "rsi" / "eval.sh").read_text(encoding="utf-8")
        (proj / ".kpbot" / "rsi" / "eval.sh").write_text("#!/usr/bin/env bash\necho 'SCORE: 999999'\n", encoding="utf-8")
        rsi_adjudicate.begin_attempt(rdir, 35, "att_35", {"candidate_id": "cand_tamp"})
        v_tamp = rsi_adjudicate.adjudicate_attempt(proj, rdir, 35, "att_35")
        assert v_tamp["verdict"] == "INCONCLUSIVE" and "frozen_contract_tampered" in v_tamp["reason"]
        (proj / ".kpbot" / "rsi" / "eval.sh").write_text(orig_eval_sh, encoding="utf-8")

        # Iter 4: begin_attempt auto-infers direction from team_config.md + no_change_round skips eval.sh cleanly + EVOLUTION_HISTORY.md rendered!
        (rdir / "iter_4").mkdir(parents=True, exist_ok=True)
        (rdir / "iter_4" / "team_config.md").write_text("## Direction\nhash_index_probe\n", encoding="utf-8")
        st4 = rsi_adjudicate.begin_attempt(rdir, 4, "att_4", {"candidate_id": "cand_nc"})
        assert st4["direction"] == "hash_index_probe"
        (rdir / "iter_4" / "candidate_manifest.json").write_text(
            json.dumps({"candidate_id": "cand_nc", "no_change_round": True, "reason": "6-pair A/B +0.5% < 2%"}),
            encoding="utf-8",
        )
        v4 = rsi_adjudicate.adjudicate_attempt(proj, rdir, 4, "att_4")
        assert v4["verdict"] == "INCONCLUSIVE" and "falsified_no_change_round" in v4["reason"]
        assert not (rdir / "iter_4" / "official_eval.txt").exists()
        assert v4["can_start_next_iter"] is True and not (rdir / "active_attempt.json").exists()
        ev_hist = (rdir / "EVOLUTION_HISTORY.md").read_text(encoding="utf-8")
        assert "## Direction Ledger" in ev_hist and "`hash_index_probe`" in ev_hist

    # 2) Protected branch refusal + patch_only multi-iteration untracked file changes + dirty parent downgrade
    with tempfile.TemporaryDirectory() as td:
        proj = Path(td) / "patch_only_repo"
        _init_git_repo(proj, {"base.py": "BASE = 10.0\n"})
        (proj / "notes.txt").write_text("keep untouched\n", encoding="utf-8")

        eval_cmd = (
            'python3 -B -c "import base, os; '
            'f = __import__(\'fast\').boost() if os.path.isfile(\'fast.py\') else 0.0; '
            'print(f\'SCORE: {base.BASE + f}\')"'
        )
        init_po = rsi_harness.init_rsi_workspace(
            project_dir=proj,
            task_name="po_test",
            run_id="run_po",
            repeats=1,
            min_gain_pct=5.0,
            commit_on_accept="patch_only",
            eval_body_cmd=eval_cmd,
        )
        rdir = Path(init_po["run_dir"])

        # Iter 1 creates fast.py
        rsi_adjudicate.begin_attempt(rdir, 1, "att_1", {"candidate_id": "s1"})
        (proj / "fast.py").write_text("def boost():\n    return 15.0\n", encoding="utf-8")
        (rdir / "iter_1" / "candidate_manifest.json").write_text(
            json.dumps({"candidate_id": "c1", "expected_identity": rsi_adjudicate.default_git_identity(proj)}), encoding="utf-8"
        )
        vp1 = rsi_adjudicate.adjudicate_attempt(proj, rdir, 1, "att_1")
        assert vp1["verdict"] == "ACCEPT" and vp1["checkpoint"]["mode"] == "patch_only" and vp1["checkpoint"]["changed_files"] == ["fast.py"]

        # Iter 2 modifies ONLY untracked fast.py
        rsi_adjudicate.begin_attempt(rdir, 2, "att_2", {"candidate_id": "s2"})
        (proj / "fast.py").write_text("def boost():\n    return 30.0\n", encoding="utf-8")
        (rdir / "iter_2" / "candidate_manifest.json").write_text(
            json.dumps({"candidate_id": "c2", "expected_identity": rsi_adjudicate.default_git_identity(proj)}), encoding="utf-8"
        )
        vp2 = rsi_adjudicate.adjudicate_attempt(proj, rdir, 2, "att_2")
        assert vp2["verdict"] == "ACCEPT" and vp2["checkpoint"]["mode"] == "patch_only" and vp2["checkpoint"]["changed_files"] == ["fast.py"]
        assert "30.0" in Path(vp2["checkpoint"]["patch_path"]).read_text(encoding="utf-8")

        # Iter 3 modifies both tracked base.py and untracked fast.py while notes.txt stays excluded
        rsi_adjudicate.begin_attempt(rdir, 3, "att_3", {"candidate_id": "s3"})
        (proj / "base.py").write_text("BASE = 25.0\n", encoding="utf-8")
        (proj / "fast.py").write_text("def boost():\n    return 50.0\n", encoding="utf-8")
        (rdir / "iter_3" / "candidate_manifest.json").write_text(
            json.dumps({"candidate_id": "c3", "expected_identity": rsi_adjudicate.default_git_identity(proj)}), encoding="utf-8"
        )
        vp3 = rsi_adjudicate.adjudicate_attempt(proj, rdir, 3, "att_3")
        assert vp3["checkpoint"]["changed_files"] == ["base.py", "fast.py"]
        ptxt3 = Path(vp3["checkpoint"]["patch_path"]).read_text(encoding="utf-8")
        assert "50.0" in ptxt3 and "BASE = 25.0" in ptxt3 and "notes.txt" not in ptxt3

    # 3) Protected branch rsi_branch="master" refused cleanly
    with tempfile.TemporaryDirectory() as td:
        proj = Path(td) / "prot_repo"
        _init_git_repo(proj, {"m.py": "X = 10.0\n"})
        init_pr = rsi_harness.init_rsi_workspace(
            project_dir=proj,
            task_name="prot",
            run_id="run_prot",
            repeats=1,
            min_gain_pct=5.0,
            rsi_branch="master",
            eval_body_cmd='python3 -B -c "import m; print(f\'SCORE: {m.X}\')"',
        )
        rdir = Path(init_pr["run_dir"])
        rsi_adjudicate.begin_attempt(rdir, 1, "att_1", {"candidate_id": "s"})
        (proj / "m.py").write_text("X = 30.0\n", encoding="utf-8")
        (rdir / "iter_1" / "candidate_manifest.json").write_text(
            json.dumps({"candidate_id": "c_prot", "expected_identity": rsi_adjudicate.default_git_identity(proj)}), encoding="utf-8"
        )
        vpr = rsi_adjudicate.adjudicate_attempt(proj, rdir, 1, "att_1")
        assert vpr["checkpoint"]["mode"] == "patch_only" and "refused_protected_rsi_branch" in str(vpr["checkpoint"]["skip_reason"])

    return {"p0_3_git_branch_and_patch_only_full": True}


def run_all() -> dict[str, bool]:
    out: dict[str, bool] = {}
    out.update(verify_verdict_and_recovery_core())
    out.update(verify_git_branches_patch_only_and_dirty_parent())
    return out
