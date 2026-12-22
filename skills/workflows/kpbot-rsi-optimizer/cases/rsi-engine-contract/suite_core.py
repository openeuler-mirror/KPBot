"""Core contract suite: P0-1 collect coordinator, P0-2 ceiling calc, P1-3 experience bridge + CLI."""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest import mock

import query_kpbot_skills
import rsi_adjudicate
import rsi_ceiling_calc
import rsi_collect_coordinator
import rsi_experience_bridge
import rsi_harness


def build_fixture_skills_and_catalog(base: Path) -> tuple[Path, Path]:
    """Build self-contained SKILL.md / skill.yaml fixtures and capabilities.json."""
    fixtures_root = base / "fixture_skills"
    fixture_defs = {
        "kpbot-app-tuner": {
            "skill_md": "---\nname: kpbot-app-tuner\ndescription: Server application optimization workflow\n---\n# kpbot-app-tuner\n",
            "skill_yaml": "name: kpbot-app-tuner\ntype: workflow\n",
            "entry": {
                "id": "kpbot-app-tuner",
                "package": "app-tuner",
                "requires_installed": ["kpbot-app-tuner"],
                "kind": "workflow",
                "skill_type": "workflow",
                "visibility": "public",
                "entry": "kpbot-app-tuner/SKILL.md",
                "skill_uri": "skill://kpbot-app-tuner",
                "domain": "workflows",
                "layer": "tune",
                "platforms": ["claude", "opencode", "codex", "trae", "workbuddy"],
                "tags": ["app", "tuner", "workflows", "tune", "kunpeng", "arm", "aarch64"],
                "when": "服务器应用优化 Agent 的自顶向下优化流程",
                "needs": {"requires_skills": [], "suggests_skills": []},
                "returns": {"summary": "服务器应用优化工作流"},
                "execution": {
                    "mode": "orchestrate",
                    "readonly": False,
                    "supports_readonly": True,
                    "collects_live": True,
                    "mutates_environment": True,
                    "mutates_source": False,
                    "spawns_subtasks": True,
                },
            },
        },
        "ceph-optimization": {
            "skill_md": "---\nname: ceph-optimization\ndescription: Ceph RBD/RGW/CephFS storage tuning\n---\n# ceph-optimization\n",
            "skill_yaml": "name: ceph-optimization\ntype: method\n",
            "entry": {
                "id": "ceph-optimization",
                "package": "app-tuner",
                "requires_installed": ["ceph-optimization", "kpbot-app-tuner"],
                "kind": "subskill",
                "skill_type": "method",
                "visibility": "internal",
                "entry": "ceph-optimization/SKILL.md",
                "skill_uri": "skill://ceph-optimization",
                "domain": "database-storage",
                "subdomain": "ceph",
                "parent": "kpbot-app-tuner",
                "layer": "tune",
                "platforms": ["claude", "opencode", "codex", "trae", "workbuddy"],
                "tags": ["ceph", "rbd", "osd", "storage", "database-storage", "tune", "kunpeng", "aarch64"],
                "when": "针对 Ceph 存储集群（RBD 块存储 / OSD 慢写 / 副本等待）的系统级与集群级调优体检",
                "needs": {"requires_skills": [], "suggests_skills": []},
                "returns": {"summary": "Ceph 存储集群调优体检"},
                "execution": {
                    "mode": "mutate_config",
                    "readonly": False,
                    "supports_readonly": True,
                    "collects_live": False,
                    "mutates_environment": True,
                    "mutates_source": False,
                    "spawns_subtasks": False,
                },
            },
        },
        "use-analysis": {
            "skill_md": "---\nname: use-analysis\ndescription: Linux USE method bottleneck analyzer\n---\n# use-analysis\n",
            "skill_yaml": "name: use-analysis\ntype: tool\n",
            "entry": {
                "id": "use-analysis",
                "package": "kpbot-tools-sysperf",
                "requires_installed": ["use-analysis"],
                "kind": "skill",
                "skill_type": "tool",
                "visibility": "public",
                "entry": "use-analysis/SKILL.md",
                "skill_uri": "skill://use-analysis",
                "domain": "tools",
                "layer": "both",
                "platforms": ["claude", "opencode", "codex", "dsh", "trae", "workbuddy"],
                "tags": ["use", "analysis", "vmstat", "iostat", "sysperf", "linux", "kunpeng", "aarch64"],
                "when": "基于 USE 分析法的 Linux 性能瓶颈排查器，采集 vmstat/mpstat/iostat/ss 资源信号区分设备和链路",
                "needs": {"requires_skills": [], "suggests_skills": []},
                "returns": {"summary": "Linux USE 性能瓶颈排查器"},
                "execution": {
                    "mode": "collect",
                    "readonly": False,
                    "supports_readonly": True,
                    "collects_live": True,
                    "mutates_environment": False,
                    "mutates_source": False,
                    "spawns_subtasks": False,
                },
            },
        },
        "tf-graph-optimize": {
            "skill_md": "---\nname: tf-graph-optimize\ndescription: TensorFlow Grappler graph fusion rules\n---\n# tf-graph-optimize\n",
            "skill_yaml": "name: tf-graph-optimize\ntype: method\n",
            "entry": {
                "id": "tf-graph-optimize",
                "package": "kpbot-ai-tensorflow",
                "requires_installed": ["tf-graph-optimize"],
                "kind": "skill",
                "skill_type": "method",
                "visibility": "public",
                "entry": "tf-graph-optimize/SKILL.md",
                "skill_uri": "skill://tf-graph-optimize",
                "domain": "ai-runtime",
                "subdomain": "tensorflow",
                "layer": "optimize",
                "platforms": ["claude", "opencode", "trae", "workbuddy"],
                "tags": ["tf", "tensorflow", "graph", "optimize", "grappler", "kunpeng", "aarch64"],
                "when": "编写 TF 图优化规则（Grappler remapper / graph_optimizer），实现算子融合与布局消除",
                "needs": {"requires_skills": [], "suggests_skills": []},
                "returns": {"summary": "TF 图优化规则与算子融合"},
                "execution": {
                    "mode": "mutate_code",
                    "readonly": False,
                    "supports_readonly": False,
                    "collects_live": False,
                    "mutates_environment": False,
                    "mutates_source": True,
                    "spawns_subtasks": False,
                },
            },
        },
    }

    catalog_skills: list[dict] = []
    for sid, spec in fixture_defs.items():
        sdir = fixtures_root / sid
        sdir.mkdir(parents=True, exist_ok=True)
        md_p = sdir / "SKILL.md"
        yml_p = sdir / "skill.yaml"
        md_p.write_text(spec["skill_md"], encoding="utf-8")
        yml_p.write_text(spec["skill_yaml"], encoding="utf-8")
        entry = dict(spec["entry"])
        entry["source_ref"] = query_kpbot_skills.compute_skill_md_ref(md_p, yml_p)
        catalog_skills.append(entry)

    catalog_path = base / "capabilities.json"
    catalog_path.write_text(json.dumps({"skills": catalog_skills}, ensure_ascii=False, indent=2), encoding="utf-8")
    return fixtures_root, catalog_path


def _call_cli(fn, argv: list[str], stdin_text: str | None = None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        if stdin_text is not None:
            with mock.patch("sys.stdin", io.StringIO(stdin_text)):
                rc = fn(argv)
        else:
            rc = fn(argv)
    return rc, out.getvalue(), err.getvalue()


def verify_ceiling_calc() -> dict[str, bool]:
    # 1) Nominal datasheet & mismatched conditions & missing raw counts & unit mismatch
    incomp = rsi_ceiling_calc.estimate_resource_ceiling(
        {
            "business_unit": "rbd_write",
            "observed_throughput": 1200.0,
            "workload_conditions": {
                "block_size": "4k",
                "durability_semantics": "fdatasync_2replica",
                "concurrency_regime": "qd32",
                "topology": "3osd_nvme",
            },
            "resources": [
                {
                    "name": "nvme_nominal",
                    "supply_source": "nominal_datasheet",
                    "supply_raw_total": 800000.0,
                    "supply_window_seconds": 1.0,
                    "supply_unit": "io/s",
                    "demand_raw_total": 2400.0,
                    "completed_business_units": 1200,
                    "demand_unit": "io",
                    "reference_conditions": {"block_size": "4k"},
                },
                {
                    "name": "mismatched_micro",
                    "supply_source": "mismatched_microbench",
                    "sustainable_supply_rate": 5000.0,
                    "unit_business_demand": 2.0,
                    "supply_unit": "MB/s",
                    "demand_unit": "io",
                    "reference_conditions": {
                        "block_size": "4k",
                        "durability_semantics": "fdatasync_2replica",
                        "concurrency_regime": "qd32",
                        "topology": "3osd_nvme",
                    },
                },
                {
                    "name": "missing_raw",
                    "supply_source": "measured_at_app_condition",
                    "reference_conditions": {
                        "block_size": "4k",
                        "durability_semantics": "fdatasync_2replica",
                        "concurrency_regime": "qd32",
                        "topology": "3osd_nvme",
                    },
                },
            ],
        }
    )
    assert incomp["binding_summary"]["distance_status"] == "unknown"
    assert len(incomp["minimal_retest_items"]) >= 3

    # 2) Comparable raw quantities -> recomputable ceiling
    comp_spec = {
        "business_unit": "rbd_write",
        "observed_throughput_samples": [1200.0, 1190.0, 1210.0],
        "workload_conditions": {
            "block_size": "4k",
            "durability_semantics": "fdatasync_2replica",
            "concurrency_regime": "qd32",
            "topology": "3osd_nvme",
        },
        "resources": [
            {
                "name": "osd_nvme_measured",
                "supply_source": "measured_at_app_condition",
                "supply_raw_total": 90000.0,
                "supply_window_seconds": 10.0,
                "supply_unit": "io/s",
                "demand_raw_total": 36000.0,
                "completed_business_units": 12000,
                "demand_unit": "io",
                "reference_conditions": {
                    "block_size": "4k",
                    "durability_semantics": "fdatasync_2replica",
                    "concurrency_regime": "qd32",
                    "topology": "3osd_nvme",
                },
            }
        ],
    }
    comp = rsi_ceiling_calc.estimate_resource_ceiling(comp_spec)
    assert comp["binding_summary"]["distance_status"] == "known"
    assert abs(comp["binding_summary"]["tightest_throughput_ceiling"] - 3000.0) < 1e-6

    # 3) Wait-dominated mode
    wait_res = rsi_ceiling_calc.estimate_resource_ceiling(
        {"business_unit": "tx", "bottleneck_mode": "serial_wait_or_lock", "resources": []}
    )
    assert wait_res["binding_summary"]["distance_status"] == "wait_dominated"

    # 4) compare-ab across all 6 classifications
    assert rsi_ceiling_calc.compare_mechanism_and_business_ab({"correctness_passed": False})["classification"] == "rejected_correctness"
    assert (
        rsi_ceiling_calc.compare_mechanism_and_business_ab(
            {
                "correctness_passed": True,
                "p99_limit_ms": 40.0,
                "mechanism": {"direction": "lower_is_better", "baseline": 5.0, "candidate": 1.0},
                "business": {"baseline_primary": 200.0, "candidate_primary": 260.0, "candidate_p99_ms": 55.0},
            }
        )["classification"]
        == "rejected_guardrail"
    )
    assert (
        rsi_ceiling_calc.compare_mechanism_and_business_ab(
            {
                "correctness_passed": True,
                "max_p99_regression_pct": 5.0,
                "mechanism": {"direction": "higher_is_better", "baseline": 100.0, "candidate": 150.0},
                "business": {"direction": "lower_is_better", "baseline_primary": 20.0, "candidate_primary": 15.0, "baseline_p99_ms": 20.0, "candidate_p99_ms": 30.0},
            }
        )["classification"]
        == "rejected_guardrail"
    )
    assert (
        rsi_ceiling_calc.compare_mechanism_and_business_ab(
            {
                "correctness_passed": True,
                "max_error_rate": 0.0,
                "mechanism": {"baseline": 0.0, "candidate": 0.0},
                "business": {"baseline_primary": 0.0, "candidate_primary": 0.0, "candidate_error_rate": 0.05},
            }
        )["classification"]
        == "rejected_guardrail"
    )
    ab_e2e = {
        "correctness_passed": True,
        "min_business_gain_pct": 3.0,
        "p99_limit_ms": 40.0,
        "max_p99_regression_pct": 5.0,
        "mechanism": {"direction": "lower_is_better", "baseline": 5.0, "candidate": 1.5, "min_expected_change_pct": 10.0},
        "business": {"baseline_primary": 200.0, "candidate_primary": 240.0, "baseline_p99_ms": 35.0, "candidate_p99_ms": 34.0},
    }
    assert rsi_ceiling_calc.compare_mechanism_and_business_ab(ab_e2e)["classification"] == "end_to_end_gain"
    assert (
        rsi_ceiling_calc.compare_mechanism_and_business_ab(
            {
                "correctness_passed": True,
                "min_business_gain_pct": 3.0,
                "mechanism": {"direction": "lower_is_better", "baseline": 5.0, "candidate": 1.5, "min_expected_change_pct": 10.0},
                "business": {"baseline_primary": 200.0, "candidate_primary": 201.0},
            }
        )["classification"]
        == "local_mechanism_only"
    )
    assert (
        rsi_ceiling_calc.compare_mechanism_and_business_ab(
            {
                "correctness_passed": True,
                "min_business_gain_pct": 3.0,
                "mechanism": {"direction": "lower_is_better", "baseline": 5.0, "candidate": 5.0, "min_expected_change_pct": 10.0},
                "business": {"baseline_primary": 200.0, "candidate_primary": 250.0},
            }
        )["classification"]
        == "unattributed_business_shift"
    )
    assert (
        rsi_ceiling_calc.compare_mechanism_and_business_ab(
            {
                "correctness_passed": True,
                "min_business_gain_pct": 3.0,
                "mechanism": {"direction": "lower_is_better", "baseline": 5.0, "candidate": 5.0},
                "business": {"baseline_primary": 200.0, "candidate_primary": 200.5},
            }
        )["classification"]
        == "no_improvement"
    )

    # 5) CLI estimate & compare-ab (file & stdin)
    with tempfile.TemporaryDirectory() as td:
        p_in = Path(td) / "est.json"
        p_in.write_text(json.dumps(comp_spec), encoding="utf-8")
        rc1, out1, _ = _call_cli(rsi_ceiling_calc.main, ["estimate", "--input", str(p_in)])
        assert rc1 == 0 and json.loads(out1)["binding_summary"]["distance_status"] == "known"
        rc2, out2, _ = _call_cli(rsi_ceiling_calc.main, ["compare-ab", "--input", "-"], stdin_text=json.dumps(ab_e2e))
        assert rc2 == 0 and json.loads(out2)["classification"] == "end_to_end_gain"

    return {"p0_2_ceiling_and_ab_full": True}


def verify_collect_coordinator() -> dict[str, bool]:
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        # Missing handoff file -> failed
        v_miss = rsi_collect_coordinator.verify_handoff(base / "nonexistent.json")
        assert v_miss["handoff_status"] == "failed"

        targets = [
            {
                "target_id": "osd-primary",
                "required_signals": ["osd_op_log", "perf_stat"],
                "phase_signals": {"1": ["osd_op_log"], "2": ["osd_op_log", "perf_stat"]},
                "expected_identity": {"osd_id": 0},
            },
            {
                "target_id": "osd-slow-rep",
                "required_signals": ["disk_use"],
                "phase_signals": {"1": ["disk_use"]},
                "expected_identity": {"osd_id": 2},
            },
        ]

        # Pass 1: CLI init-plan, record-driver, record-artifact, verify-handoff (--phase 1 & --signals), finalize
        d1 = base / "att1"
        rc_ip, _, _ = _call_cli(
            rsi_collect_coordinator.main,
            [
                "init-plan",
                "--out-dir", str(d1),
                "--experiment-id", "exp_rbd",
                "--attempt-id", "att_1",
                "--state-label", "baseline_A0",
                "--hypothesis", "distinguish replica disk queue",
                "--targets-json", json.dumps(targets),
                "--phase-duration-ms", "50",
            ],
        )
        assert rc_ip == 0
        rc_dr, _, _ = _call_cli(
            rsi_collect_coordinator.main,
            [
                "record-driver",
                "--handoff", str(d1 / "handoff_index.json"),
                "--start-epoch", "1000",
                "--end-epoch", "1060",
                "--warmup-end-epoch", "1010",
                "--requests", "1000",
                "--throughput", "950",
                "--p99-ms", "28",
                "--request-ids", "req-1,req-2",
            ],
        )
        assert rc_dr == 0
        f_p = d1 / "osd0.log"
        f_s = d1 / "osd2_use.json"
        f_p.write_text("req-1 wait_subop osd.2 24ms\n", encoding="utf-8")
        f_s.write_text('{"await_ms": 22.5, "util": 98.1}\n', encoding="utf-8")

        rc_r1, _, _ = _call_cli(
            rsi_collect_coordinator.main,
            [
                "record-artifact",
                "--handoff", str(d1 / "handoff_index.json"),
                "--artifact-id", "a_osd0",
                "--target-id", "osd-primary",
                "--signal", "osd_op_log",
                "--file", str(f_p),
                "--experiment-id", "exp_rbd",
                "--attempt-id", "att_1",
                "--state-label", "baseline_A0",
                "--start-epoch", "1009",
                "--end-epoch", "1061",
                "--tool-or-skill", "ceph-optimization",
                "--target-identity-json", '{"osd_id": 0}',
                "--request-ids", "req-1",
            ],
        )
        rc_r2, _, _ = _call_cli(
            rsi_collect_coordinator.main,
            [
                "record-artifact",
                "--handoff", str(d1 / "handoff_index.json"),
                "--artifact-id", "a_osd2",
                "--target-id", "osd-slow-rep",
                "--signal", "disk_use",
                "--file", str(f_s),
                "--experiment-id", "exp_rbd",
                "--attempt-id", "att_1",
                "--state-label", "baseline_A0",
                "--start-epoch", "1009",
                "--end-epoch", "1061",
                "--clock-offset-ms", "8",
                "--target-identity-json", '{"osd_id": 2}',
            ],
        )
        assert rc_r1 == 0 and rc_r2 == 0

        # Phase 1 ready via --phase 1; full plan partial (missing perf_stat) with --require-ready -> rc=2
        rc_v1, out_v1, _ = _call_cli(
            rsi_collect_coordinator.main,
            ["verify-handoff", "--handoff", str(d1 / "handoff_index.json"), "--phase", "1", "--require-ready"],
        )
        assert rc_v1 == 0 and json.loads(out_v1)["handoff_status"] == "ready"
        rc_v_part, _, _ = _call_cli(
            rsi_collect_coordinator.main,
            ["verify-handoff", "--handoff", str(d1 / "handoff_index.json"), "--signals", "osd_op_log,perf_stat", "--require-ready"],
        )
        assert rc_v_part == 2

        fin = rsi_collect_coordinator.finalize_handoff(d1 / "handoff_index.json", plan_path=d1 / "collection_plan.json")
        assert fin["handoff_status"] == "partial"

        # Pass 2: Fault injection — wrong target, wrong identity, stale exp/att, state mismatch, window mismatch,
        # digest mismatch, missing file, incomplete flag, clock skew > phase_duration_ms
        d2 = base / "att2"
        rsi_collect_coordinator.init_collection_plan(
            d2, "exp_rbd", "att_2", "baseline_A0", "fault injection", targets[:2], phase_duration_ms=20.0
        )
        rsi_collect_coordinator.record_driver_window(d2 / "handoff_index.json", 2000.0, 2060.0, warmup_end_epoch=2010.0)
        f_ok = d2 / "osd0.log"
        f_ok.write_text("ok\n", encoding="utf-8")
        rsi_collect_coordinator.record_artifact(
            d2 / "handoff_index.json", "a_skew", "osd-primary", "osd_op_log", f_ok, "exp_rbd", "att_2", "baseline_A0",
            2008.0, 2062.0, target_identity={"osd_id": 0}, clock_offset_ms=80.0,
        )
        f_tamper = d2 / "tamper.log"
        f_tamper.write_text("before\n", encoding="utf-8")
        rsi_collect_coordinator.record_artifact(
            d2 / "handoff_index.json", "a_bad_all", "unknown_node", "disk_use", f_tamper, "exp_old", "att_1", "candidate_B",
            100.0, 110.0, exit_code=124, target_identity={"osd_id": 9},
        )
        f_tamper.write_text("after_tamper\n", encoding="utf-8")
        # Also missing file + wrong_target_identity on planned target
        rsi_collect_coordinator.record_artifact(
            d2 / "handoff_index.json", "a_miss", "osd-slow-rep", "disk_use", d2 / "missing.dat", "exp_rbd", "att_2", "baseline_A0",
            2015.0, 2050.0, target_identity={"osd_id": 1},
        )
        v_fault = rsi_collect_coordinator.verify_handoff(d2 / "handoff_index.json")
        assert v_fault["handoff_status"] == "partial"
        assert v_fault["recollect_plan"]["new_attempt_id"] == "att_3"
        issue_types = {i["type"] for i in v_fault["issues"]}
        for expected_t in ("stale_artifact", "state_mismatch", "wrong_target", "wrong_target_identity", "upstream_failed", "digest_mismatch", "window_mismatch", "missing_or_empty_file", "clock_skew_exceeded"):
            assert expected_t in issue_types, issue_types

        # Pass 3: Failed handoff CLI rc=1 + auto-detect live target identity inside git repo + observed_target_state.json
        repo = base / "repo_auto"
        repo.mkdir()
        (repo / "a.txt").write_text("v1\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.email", "t@local"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True)
        subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)
        rdir = repo / ".kpbot" / "rsi" / "runs" / "r1" / "iter_1"
        rdir.mkdir(parents=True)
        (rdir.parent / "observed_target_state.json").write_text(json.dumps({"identity": {"custom_node": "n1"}}), encoding="utf-8")
        rsi_collect_coordinator.init_collection_plan(rdir, "e1", "att_x", "A0", "h", [])
        f_a = rdir / "s.log"
        f_a.write_text("sample\n", encoding="utf-8")
        ent = rsi_collect_coordinator.record_artifact(
            rdir / "handoff_index.json", "a_auto", "local", "perf", f_a, "e1", "att_x", "A0", 1.0, 2.0, target_identity={}
        )
        assert ent["target_identity"].get("custom_node") == "n1" and ent["target_identity"].get("git_head")
        # Alias normalization: "signals" instead of "required_signals" must NOT silently skip missing-signal verification
        d_alias = base / "att_alias"
        rsi_collect_coordinator.init_collection_plan(
            d_alias, "e_al", "att_a1", "A", "h", [{"target_id": "local", "signals": ["phase1_done"]}]
        )
        v_al = rsi_collect_coordinator.verify_handoff(d_alias / "handoff_index.json")
        assert v_al["handoff_status"] == "failed" and v_al["missing_targets_or_signals"] == [{"target_id": "local", "missing_signals": ["phase1_done"]}]

        rc_fail, _, _ = _call_cli(
            rsi_collect_coordinator.main,
            ["verify-handoff", "--handoff", str(base / "nonexistent2.json")],
        )
        assert rc_fail == 1

    return {"p0_1_collect_coordinator_full": True}


def verify_experience_bridge_and_p1_end_to_end() -> dict[str, bool]:
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        fixtures_root, catalog_path = build_fixture_skills_and_catalog(base / "fixtures")
        proj = base / "tf_cpu_service"
        proj.mkdir()
        (proj / "model_cfg.json").write_text(json.dumps({"eliminate_transpose": False}), encoding="utf-8")
        eval_body = """python3 - <<'PY'
import json, os
cfg = json.load(open("model_cfg.json"))
qps = 255.0 if cfg.get("eliminate_transpose") else 200.0
p99 = 34.0 if cfg.get("eliminate_transpose") else 44.0
if os.environ.get("RSI_METRICS_OUT"):
    json.dump({"score": qps, "correctness_passed": True, "p99_ms": p99, "error_rate": 0.0}, open(os.environ["RSI_METRICS_OUT"], "w"))
print(f"SCORE: {qps}")
PY"""
        init_info = rsi_harness.init_rsi_workspace(
            project_dir=proj,
            task_name="tf-kunpeng-cpu-inference",
            run_id="run_tf_01",
            primary_metric="throughput_qps",
            min_gain_pct=5.0,
            max_p99_ms=48.0,
            repeats=1,
            eval_body_cmd=eval_body,
            skip_baseline_eval=True,
        )
        run_dir = Path(init_info["run_dir"])
        spec_file = Path(init_info["eval_spec"])
        spec_obj = json.loads(spec_file.read_text(encoding="utf-8"))
        spec_obj["identity_cmd"] = "cat model_cfg.json"
        spec_file.write_text(json.dumps(spec_obj, indent=2) + "\n", encoding="utf-8")
        rsi_adjudicate.init_baseline(
            project_dir=proj,
            run_dir=run_dir,
            eval_spec_path=spec_file,
            identity_cmd="cat model_cfg.json",
            expected_identity={"eliminate_transpose": False},
        )

        # Missing ledger error branch
        try:
            rsi_experience_bridge.distill_run_experiences(run_dir, "sA", ["kunpeng"], "w")
            raise AssertionError("expected FileNotFoundError")
        except FileNotFoundError:
            pass

        # Run 1-iter mock harness loop to produce accepted ledger + attempt
        mock_runner_py = base / "mock_agent.py"
        mock_runner_py.write_text(
            f"""import json, os, sys
from pathlib import Path
sys.path.insert(0, {str(Path(rsi_collect_coordinator.__file__).resolve().parent)!r})
import rsi_collect_coordinator as cc
prompt = sys.stdin.read()
if os.environ.get("RSI_IS_SUPERVISOR") == "1":
    cfg = '''## Reflection
Eliminate redundant NHWC->NCHW transpose.
---BEGIN TEAM_CONFIG---
# Team Configuration — Iteration 1
## Task
tf-kunpeng-cpu-inference
## Direction
eliminate_layout_transpose

## Roles
### Role: tf_profiler
**Produces:** profile_summary
**Target Lock:** shared_read
**Recommended Skills:** tf-profile-collector
**Prompt:**
Collect critical path layout transpose timing.
**Timeout:** 5

### Role: tf_graph_implementer
**Consumes:** tf_profiler:profile_summary
**Target Lock:** exclusive
**Recommended Skills:** tf-graph-optimize
**Prompt:**
Eliminate redundant layout transpose and write candidate_manifest.json.
**Timeout:** 5

## Workflow
- Phase 1: tf_profiler
- Phase 2: tf_graph_implementer

## Success Criteria
Lift QPS >= 240 while keeping P99 <= 48ms.
---END TEAM_CONFIG---'''
    print(json.dumps({{"result": cfg, "total_cost_usd": 0.12, "usage": {{"input_tokens": 500, "output_tokens": 300}}}}))
else:
    it_dir = Path(".kpbot/rsi/runs/run_tf_01/iter_1")
    it_dir.mkdir(parents=True, exist_ok=True)
    if "Collect critical path" in prompt:
        cc.init_collection_plan(it_dir, "e1", "att_1_1", "A0", "transpose", [{{"target_id": "local", "required_signals": ["profile_summary"]}}])
        prof = it_dir / "profile_summary.txt"
        prof.write_text("transpose_ms=3.8\\n", encoding="utf-8")
        cc.record_artifact(it_dir / "handoff_index.json", "a_prof", "local", "profile_summary", prof, "e1", "att_1_1", "A0", 1.0, 2.0)
        print(json.dumps({{"result": "Measured transpose_ms=3.8ms.", "total_cost_usd": 0.08}}))
    else:
        json.dump({{"eliminate_transpose": True}}, open("model_cfg.json", "w"))
        cman = {{
            "candidate_id": "B1_no_transpose",
            "expected_identity": {{"eliminate_transpose": True}},
            "hypothesis": "Eliminate redundant NHWC->NCHW transpose",
            "summary": "Fuse layout-preserving conv path",
            "skills_used": [{{"id": "tf-graph-optimize", "source_ref": "sha256:old"}}, "use-analysis@sha256:x"],
            "applicability_boundaries": ["Requires NHWC conv kernel"],
        }}
        json.dump(cman, open(it_dir / "candidate_manifest.json", "w"))
        print(json.dumps({{"result": "Applied layout elimination.", "total_cost_usd": 0.15}}))
""",
            encoding="utf-8",
        )
        runner = rsi_harness.AgentRunner(runner_kind="custom", custom_cmd_template=f"python3 '{mock_runner_py}'")
        loop_res = rsi_harness.run_rsi_loop(
            project_dir=proj, run_dir=run_dir, runner=runner, mode="persistent", max_iters=1, max_team_size=3, budget_usd=10.0
        )
        assert loop_res["ok"] is True and loop_res["status"]["accepted_baseline"]["score"] == 255.0

        # Distill via CLI
        rc_dis, out_dis, _ = _call_cli(
            rsi_experience_bridge.main,
            ["distill", "--run-dir", str(run_dir), "--service-id", "service_A", "--topology-tags", "kunpeng,tf-cpu", "--workload", "TF batch4"],
        )
        assert rc_dis == 0
        distilled = json.loads(out_dis)
        assert distilled["candidate_count"] == 1 and "memoryhub_cli_available" in distilled
        exp_id = distilled["candidates"][0]["experience_id"]
        cand_file = run_dir / "candidate_experiences.json"

        # Error branches in remember & recall: missing exp_id, missing evidence, missing cli, backend init/remember/recall failures
        assert rsi_experience_bridge.remember_confirmed_experience(distilled, "no_such_id", True, "p", "t", base / "c.json")["status"] == "not_found"
        bad_doc = {"candidates": [{"experience_id": "e_empty", "measured_outcome": {}}]}
        assert rsi_experience_bridge.remember_confirmed_experience(bad_doc, "e_empty", True, "p", "t", base / "c.json")["status"] == "rejected_missing_measured_evidence"
        assert rsi_experience_bridge.remember_confirmed_experience(distilled, exp_id, True, "p", "t", base / "c.json", memoryhub_bin="/no/such/bin")["status"] == "skipped_no_memoryhub_cli"
        assert rsi_experience_bridge.recall_for_new_service("q", [], ["p"], base / "c.json", memoryhub_bin="/no/such/bin")["status"] == "skipped_no_memoryhub_cli"

        # Mock MemoryHub CLI supporting pending / ready / fail_init / fail_remember / fail_recall / bad_json
        mock_mem_db = base / "memhub_db.json"
        mock_mem_cfg = base / "mem_cfg.json"
        mock_mem_cfg.write_text("{}", encoding="utf-8")
        mock_mem_cli = base / "mock_memoryhub"
        mock_mem_cli.write_text(
            f"""#!/usr/bin/env python3
import json, sys
db_path = {str(mock_mem_db)!r}
sub = sys.argv[2]
db = json.load(open(db_path))
mode = db.get("mode", "ok")
if mode == "bad_json":
    print("not-json-output")
    sys.exit(1)
if sub == "initialize":
    print(json.dumps({{"ok": mode != "fail_init"}}))
elif sub in ("status", "close"):
    print(json.dumps({{"ok": True}}))
elif sub == "remember":
    if mode == "fail_remember":
        print(json.dumps({{"ok": False}}))
    else:
        payload = json.loads(sys.stdin.read())
        sid = f"src_{{len(db['items']) + 1}}"
        db["items"].append({{"source_id": sid, "content": json.dumps(payload["content"])}})
        json.dump(db, open(db_path, "w"))
        print(json.dumps({{"ok": True, "source_id": sid, "processing": db["processing"]}}))
elif sub == "recall":
    if mode == "fail_recall":
        print(json.dumps({{"ok": False}}))
    elif db["processing"] == "pending":
        print(json.dumps({{"ok": True, "items": []}}))
    else:
        print(json.dumps({{"ok": True, "items": db["items"] + [{{"source_id": "raw_s", "content": "plain text"}}]}}))
""",
            encoding="utf-8",
        )
        mock_mem_cli.chmod(0o755)

        for fail_mode, exp_rem, exp_rec in (
            ("bad_json", "backend_init_failed", "backend_init_failed"),
            ("fail_init", "backend_init_failed", "backend_init_failed"),
            ("fail_remember", "remember_failed", "ok"),
            ("fail_recall", "saved_but_index_not_ready", "recall_failed"),
        ):
            mock_mem_db.write_text(json.dumps({"mode": fail_mode, "processing": "ready", "items": []}), encoding="utf-8")
            r_m = rsi_experience_bridge.remember_confirmed_experience(
                distilled, exp_id, True, "proj_tf", "t1", mock_mem_cfg, memoryhub_bin=str(mock_mem_cli)
            )
            assert r_m["status"] == exp_rem, (fail_mode, r_m)
            r_c = rsi_experience_bridge.recall_for_new_service(
                "tf", ["kunpeng"], ["proj_tf"], mock_mem_cfg, memoryhub_bin=str(mock_mem_cli)
            )
            assert r_c["status"] == exp_rec, (fail_mode, r_c)

        # Unconfirmed CLI remember -> rc=2; pending -> rc=2; ready + receipt_out -> rc=0
        mock_mem_db.write_text(json.dumps({"mode": "ok", "processing": "pending", "items": []}), encoding="utf-8")
        rc_un, out_un, _ = _call_cli(
            rsi_experience_bridge.main,
            ["remember", "--candidates-file", str(cand_file), "--experience-id", exp_id, "--project-id", "proj_tf", "--task-id", "t1", "--config", str(mock_mem_cfg), "--memoryhub-bin", str(mock_mem_cli)],
        )
        assert rc_un == 2 and json.loads(out_un)["status"] == "blocked_unconfirmed"

        rc_pe, out_pe, _ = _call_cli(
            rsi_experience_bridge.main,
            ["remember", "--candidates-file", str(cand_file), "--experience-id", exp_id, "--user-confirmed", "--project-id", "proj_tf", "--task-id", "t1", "--config", str(mock_mem_cfg), "--memoryhub-bin", str(mock_mem_cli)],
        )
        assert rc_pe == 2 and json.loads(out_pe)["status"] == "saved_but_index_not_ready"

        mock_mem_db.write_text(json.dumps({"mode": "ok", "processing": "ready", "items": []}), encoding="utf-8")
        receipt = base / "rec" / "receipt.json"
        rc_ok, out_ok, _ = _call_cli(
            rsi_experience_bridge.main,
            ["remember", "--candidates-file", str(cand_file), "--experience-id", exp_id, "--user-confirmed", "--project-id", "proj_tf", "--task-id", "t1", "--config", str(mock_mem_cfg), "--memoryhub-bin", str(mock_mem_cli), "--receipt-out", str(receipt)],
        )
        assert rc_ok == 0 and json.loads(out_ok)["ingest_complete"] is True and receipt.is_file()

        # Service B recall via CLI
        srv_b_cfg = base / "srv_b" / ".claude"
        (srv_b_cfg / "skills" / "tf-graph-optimize").mkdir(parents=True)
        shutil.copy2(fixtures_root / "tf-graph-optimize" / "SKILL.md", srv_b_cfg / "skills/tf-graph-optimize/SKILL.md")
        shutil.copy2(fixtures_root / "tf-graph-optimize" / "skill.yaml", srv_b_cfg / "skills/tf-graph-optimize/skill.yaml")
        srv_b_manifest = srv_b_cfg / "kpbot-manifest.json"
        srv_b_manifest.write_text(json.dumps({"brand": "KPBot", "tool": "claude", "installed_skills": ["tf-graph-optimize"]}), encoding="utf-8")

        rc_rec, out_rec, _ = _call_cli(
            rsi_experience_bridge.main,
            ["recall", "--query", "TF transpose", "--features", "kunpeng,tf-cpu", "--project-ids", "proj_tf", "--config", str(mock_mem_cfg), "--memoryhub-bin", str(mock_mem_cli), "--manifest", str(srv_b_manifest), "--catalog", str(catalog_path)],
        )
        assert rc_rec == 0 and json.loads(out_rec)["hypothesis_count"] >= 1

        # Reverification error branches + CLI record-reverification + CLI evaluate-promotion
        try:
            rsi_experience_bridge.record_reverification(cand_file, exp_id, "sB", "e", "bad_outcome", "m")
            raise AssertionError("expected ValueError")
        except ValueError:
            pass
        try:
            rsi_experience_bridge.record_reverification(cand_file, "missing", "sB", "e", "reproduced", "m")
            raise AssertionError("expected KeyError")
        except KeyError:
            pass

        assert _call_cli(
            rsi_experience_bridge.main,
            ["record-reverification", "--store", str(cand_file), "--experience-id", exp_id, "--service-id", "service_B", "--experiment-id", "b1", "--outcome", "counter_example", "--summary", "int8 broke", "--narrowed-boundary", "Exclude int8"],
        )[0] == 0
        assert _call_cli(
            rsi_experience_bridge.main,
            ["record-reverification", "--store", str(cand_file), "--experience-id", exp_id, "--service-id", "service_C", "--experiment-id", "c1", "--outcome", "reproduced", "--summary", "+24% QPS"],
        )[0] == 0

        # Regression & no-improvement heldout checks
        bad_heldout = {
            "old_version": {"business_score": 200.0, "diagnostic_minutes": 40.0, "wasted_rounds": 3, "regressions": 0},
            "new_version": {"business_score": 190.0, "diagnostic_minutes": 45.0, "wasted_rounds": 4, "regressions": 1},
        }
        rc_pfail, out_pfail, _ = _call_cli(
            rsi_experience_bridge.main,
            ["evaluate-promotion", "--store", str(cand_file), "--experience-id", exp_id, "--target-skill-id", "tf-graph-optimize", "--expected-source-ref", "sha256:stale", "--heldout-json", json.dumps(bad_heldout), "--manifest", str(srv_b_manifest), "--catalog", str(catalog_path)],
        )
        assert rc_pfail == 2 and len(json.loads(out_pfail)["issues"]) >= 3

        assert _call_cli(
            rsi_experience_bridge.main,
            ["record-reverification", "--store", str(cand_file), "--experience-id", exp_id, "--service-id", "service_D", "--experiment-id", "d1", "--outcome", "reproduced", "--summary", "+21% QPS"],
        )[0] == 0

        # Publish updated SKILL.md + refreshed catalog -> promotion passes via @heldout_file
        (srv_b_cfg / "skills/tf-graph-optimize/SKILL.md").write_text(
            (srv_b_cfg / "skills/tf-graph-optimize/SKILL.md").read_text(encoding="utf-8") + "\n<!-- promoted -->\n",
            encoding="utf-8",
        )
        new_ref = query_kpbot_skills.compute_skill_md_ref(
            srv_b_cfg / "skills/tf-graph-optimize/SKILL.md", srv_b_cfg / "skills/tf-graph-optimize/skill.yaml"
        )
        cat_doc = json.loads(catalog_path.read_text(encoding="utf-8"))
        for s in cat_doc["skills"]:
            if s["id"] == "tf-graph-optimize":
                s["source_ref"] = new_ref
        refreshed_cat = base / "refreshed_cat.json"
        refreshed_cat.write_text(json.dumps(cat_doc), encoding="utf-8")
        good_heldout_file = base / "heldout.json"
        good_heldout_file.write_text(
            json.dumps(
                {
                    "old_version": {"business_score": 200.0, "diagnostic_minutes": 40.0, "wasted_rounds": 3, "regressions": 0},
                    "new_version": {"business_score": 252.0, "diagnostic_minutes": 22.0, "wasted_rounds": 1, "regressions": 0},
                }
            ),
            encoding="utf-8",
        )
        rc_ppass, out_ppass, _ = _call_cli(
            rsi_experience_bridge.main,
            ["evaluate-promotion", "--store", str(cand_file), "--experience-id", exp_id, "--target-skill-id", "tf-graph-optimize", "--expected-source-ref", new_ref, "--heldout-json", f"@{good_heldout_file}", "--manifest", str(srv_b_manifest), "--catalog", str(refreshed_cat)],
        )
        assert rc_ppass == 0 and json.loads(out_ppass)["promotion_passed"] is True

        # Missing held-out fields (regressions / diagnostic_minutes / business_score) MUST NOT default to 0!
        updated_exp_doc = next(c for c in json.loads(cand_file.read_text(encoding="utf-8"))["candidates"] if c["experience_id"] == exp_id)
        miss_fields_res = rsi_experience_bridge.evaluate_skill_promotion(
            updated_exp_doc,
            "tf-graph-optimize",
            new_ref,
            {"old_version": {"business_score": 200.0, "diagnostic_minutes": 10.0, "wasted_rounds": 2}, "new_version": {"business_score": 200.0}},
            manifest_path=srv_b_manifest,
            catalog_path=refreshed_cat,
        )
        assert miss_fields_res["promotion_passed"] is False
        assert any("missing_zero_regression_evidence" in i for i in miss_fields_res["issues"])
        assert len(miss_fields_res["retest_items"]) >= 2

        miss_score_res = rsi_experience_bridge.evaluate_skill_promotion(
            updated_exp_doc,
            "tf-graph-optimize",
            new_ref,
            {"old_version": {}, "new_version": {"regressions": 0}},
            manifest_path=srv_b_manifest,
            catalog_path=refreshed_cat,
        )
        assert miss_score_res["promotion_passed"] is False and any("missing_heldout_business_score" in i for i in miss_score_res["issues"])

    return {"p1_2_and_p1_3_experience_bridge_full": True}


def run_all() -> dict[str, bool]:
    out: dict[str, bool] = {}
    out.update(verify_ceiling_calc())
    out.update(verify_collect_coordinator())
    out.update(verify_experience_bridge_and_p1_end_to_end())
    return out
