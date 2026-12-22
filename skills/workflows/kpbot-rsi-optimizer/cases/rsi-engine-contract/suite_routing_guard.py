"""Routing, team-config parsing, and resource-guard full branch & CLI suite."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

import parse_team_config
import query_kpbot_skills
import rsi_resource_guard
import suite_core


def _call_cli(fn, argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = fn(argv)
    return rc, out.getvalue(), err.getvalue()


def verify_parse_team_config() -> dict[str, bool]:
    # 1) Empty / no Role headings -> fallback optimizer role + default single phase
    p_empty = parse_team_config.parse_team_config_text("just prose no roles", "demo_task")
    assert p_empty["roles"][0]["name"] == "optimizer" and p_empty["phases"] == [["optimizer"]]

    # 2) Rich TEAM_CONFIG: duplicate names, all fields, skill:// harvesting, max_team truncation,
    #    unknown phase role, unscheduled role appended, exclusive lock auto-serialization, dependency hazards
    cfg = """Preamble
---BEGIN TEAM_CONFIG---
# Team Configuration
## Task
demo_task
## Direction
simd_opt

## Roles
### Role: coder (alpha)
**Working Directory:** `/tmp/work`
**Timeout:** 15 min
**Model:** `claude-sonnet`
**Produces:** patch_a, none
**Consumes:** coder_2:art_b, missing_dep
**Target Lock:** exclusive
**Prompt:**
Use skill://use-analysis and skill://use-analysis to inspect.
---
**Isolation:** worktree

### Role: coder
**Produces:** art_b
**Consumes:** patch_a, coder
**Target Lock:** exclusive
**Recommended Skills:** ceph-optimization, -
**Prompt:**
Implement B.

### Role: observer
**Consumes:** bad_role:art_b
**Target Lock:** shared_read

### Role: extra_role
**Prompt:**
Should be truncated by max_team=3.

## Workflow
- Phase 1: coder, coder_2, ghost_role

## Success Criteria
Gain >= 5%.
---END TEAM_CONFIG---
"""
    plan = parse_team_config.parse_team_config_text(cfg, "demo_task", max_team=3)
    assert len(plan["roles"]) == 3
    assert plan["roles"][0]["model"] == "claude-sonnet" and plan["roles"][0]["timeout_minutes"] == 15
    assert plan["roles"][0]["recommended_skills"] == ["use-analysis"]
    assert plan["roles"][2]["prompt"].startswith("You are working on")
    # Exclusive roles auto-serialized + unscheduled observer appended
    assert any("auto-serializing" in w for w in plan["warnings"])
    assert any("unknown role" in w for w in plan["warnings"])
    assert any("not listed in any phase" in w for w in plan["warnings"])
    assert len(plan["dependency_errors"]) >= 1

    # 3) Success Criteria without Workflow header
    cfg_sc = "### Role: r1\n**Prompt:** Go.\n## Success Criteria\nFast.\n"
    p_sc = parse_team_config.parse_team_config_text(cfg_sc, "t")
    assert p_sc["success_criteria"] == "Fast."

    # 4) CLI: --strict-deps exit 2 on hazard; normal CSV & --json exit 0
    with tempfile.TemporaryDirectory() as td:
        it_dir = Path(td) / "iter_1"
        tc_bad = Path(td) / "bad.md"
        tc_bad.write_text(cfg, encoding="utf-8")
        rc2, _, _ = _call_cli(parse_team_config.main, [str(tc_bad), str(it_dir), "demo_task", "3", "--strict-deps"])
        assert rc2 == 2
        assert (it_dir / "coder_model").is_file() and (it_dir / "coder_timeout").is_file()

        tc_ok = Path(td) / "ok.md"
        tc_ok.write_text(
            "### Role: p1\n**Produces:** sig\n**Target Lock:** shared_read\n**Prompt:** Collect.\n"
            "### Role: p2\n**Consumes:** p1:sig\n**Target Lock:** exclusive\n**Prompt:** Opt.\n"
            "## Workflow\n- Phase 1: p1\n- Phase 2: p2\n",
            encoding="utf-8",
        )
        rc_csv, out_csv, _ = _call_cli(parse_team_config.main, [str(tc_ok), str(it_dir), "demo_task", "3"])
        assert rc_csv == 0 and "p1\np2\n" in out_csv
        rc_js, out_js, _ = _call_cli(parse_team_config.main, [str(tc_ok), str(it_dir), "demo_task", "3", "--json", "--strict-deps"])
        assert rc_js == 0 and json.loads(out_js)["phases"] == [["p1"], ["p2"]]

    return {"parse_team_config_full": True}


def verify_query_kpbot_skills() -> dict[str, bool]:
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        fixtures_root, catalog_path = suite_core.build_fixture_skills_and_catalog(base / "fixtures")

        # 1) Language inference from markers & source files
        proj = base / "polyglot_repo"
        proj.mkdir()
        (proj / "go.mod").write_text("module x\n", encoding="utf-8")
        (proj / "Cargo.toml").write_text("[package]\n", encoding="utf-8")
        (proj / "pom.xml").write_text("<project/>\n", encoding="utf-8")
        (proj / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
        (proj / "src").mkdir()
        (proj / "src" / "vec.c").write_text("int f(){return 0;}\n", encoding="utf-8")
        (proj / "src" / "kern.S").write_text("nop\n", encoding="utf-8")
        (proj / "build").mkdir()
        (proj / "build" / "skip.js").write_text("1\n", encoding="utf-8")
        langs = query_kpbot_skills.infer_project_languages(proj)
        for expected_l in ("c", "asm", "go", "rust", "java", "python"):
            assert expected_l in langs, langs
        assert query_kpbot_skills.infer_project_languages(None) == []

        # 2) Live-scan fallback (no catalog): multi-line YAML description, list YAML, all execution modes
        live_root = base / "live_proj" / ".claude" / "skills"
        live_root.mkdir(parents=True)
        (live_root / "not_a_dir.txt").write_text("ignore", encoding="utf-8")
        (live_root / "empty_dir").mkdir()

        def make_skill(name: str, md: str, yml: str | None = None) -> None:
            sd = live_root / name
            sd.mkdir(parents=True, exist_ok=True)
            (sd / "SKILL.md").write_text(md, encoding="utf-8")
            if yml is not None:
                (sd / "skill.yaml").write_text(yml, encoding="utf-8")

        make_skill(
            "k-knowledge",
            "---\nname: k-knowledge\n# comment\ndescription: >\n  Kunpeng SVE2 microarch\n  cache latency knowledge\n---\n# body\n",
            "type: knowledge\ndomain: kunpeng\nplatforms: [claude, opencode]\nrequires:\n  - comp-a\nparent: null\n",
        )
        make_skill(
            "w-flow",
            "---\nname: w-flow\ndescription: Orchestrate spawn_subagent workflow\n---\nspawn_subagent\n",
            "type: workflow\nlayer: tune\n",
        )
        make_skill(
            "c-collector",
            "---\nname: c-collector\ndescription: Collect perf and ebpf CPU samples\n---\nperf\n",
            "type: tool\n",
        )
        make_skill(
            "v-vectorize",
            "---\nname: v-vectorize\ndescription: SIMD vectorization codegen for SVE2\n---\nvector\n",
            "type: method\nvisibility: internal\nparent: w-flow\n",
        )
        make_skill(
            "t-deploy-tune",
            "---\nname: t-deploy-tune\ndescription: Deploy and tuning sysctl parameters\n---\n",
            "type: method\nlayer: tune\n",
        )
        make_skill(
            "plain-helper",
            "No frontmatter at all\n",
            None,
        )
        scanned = query_kpbot_skills.scan_live_skills_root(live_root)
        modes = {r["id"]: r["execution"]["mode"] for r in scanned}
        assert modes["k-knowledge"] == "readonly" and modes["w-flow"] == "orchestrate"
        assert modes["c-collector"] == "collect" and modes["v-vectorize"] == "mutate_code"
        assert modes["t-deploy-tune"] == "mutate_config" and modes["plain-helper"] == "readonly"
        assert query_kpbot_skills.scan_live_skills_root(base / "missing_dir") == []

        # 3) JSONL catalog loading + ecosystem mismatch penalty + native C/asm boost + self-exclusion + platform filter
        jsonl_cat = base / "caps.jsonl"
        extra_recs = [
            {
                "id": "kpbot-rsi-optimizer",
                "tags": ["cache", "simd"],
                "when": "self should never be recommended",
                "execution": {"mode": "orchestrate"},
            },
            {
                "id": "go-cacheline-opt",
                "package": "kpbot-go",
                "kind": "skill",
                "domain": "go",
                "platforms": ["claude"],
                "tags": ["cache", "simd"],
                "when": "Go cache optimization",
                "execution": {"mode": "mutate_code", "supports_readonly": False},
            },
            {
                "id": "simd-sve2-vec",
                "package": "kpbot-simd",
                "kind": "skill",
                "domain": "kunpeng",
                "platforms": ["claude"],
                "tags": ["cache", "simd", "sve2"],
                "when": "Kunpeng SVE2 vectorization cache optimization",
                "returns": {"summary": "patch and assembly diff"},
                "needs": {"requires_skills": ["use-analysis"]},
                "execution": {"mode": "mutate_code", "supports_readonly": False, "mutates_source": True},
            },
            {
                "id": "missing-entry-skill",
                "package": "kpbot-simd",
                "kind": "skill",
                "tags": ["cache", "simd"],
                "when": "Listed in manifest but file missing",
                "execution": {"mode": "readonly", "supports_readonly": True},
            },
        ]
        cat_skills = json.loads(catalog_path.read_text(encoding="utf-8"))["skills"] + extra_recs
        jsonl_cat.write_text("\n".join(json.dumps(r) for r in cat_skills) + "\n", encoding="utf-8")

        # Discover environment via project .claude directory without manifest (skills_root only)
        m0, s0, d0 = query_kpbot_skills.discover_environment(base / "live_proj", "claude", None, None)
        assert m0 is None and s0 == live_root and d0 is None
        # Discover environment when nothing exists (isolated HOME)
        with mock.patch.dict(os.environ, {"HOME": str(base / "empty_home"), "XDG_CONFIG_HOME": str(base / "empty_xdg")}):
            m1, s1, d1 = query_kpbot_skills.discover_environment(base / "empty_proj", None, None, None)
            assert (m1, s1, d1) == (None, None, None)

        # Installed env with manifest + broken/missing entry + action_blocked + companion skill missing + plugin warning
        cfg = base / "env_claude" / ".claude"
        sroot = cfg / "skills"
        sroot.mkdir(parents=True)
        for sid in ("kpbot-app-tuner", "ceph-optimization", "use-analysis"):
            (sroot / sid).mkdir()
            shutil.copy2(fixtures_root / sid / "SKILL.md", sroot / sid / "SKILL.md")
            shutil.copy2(fixtures_root / sid / "skill.yaml", sroot / sid / "skill.yaml")
        (sroot / "simd-sve2-vec").mkdir()
        (sroot / "simd-sve2-vec" / "SKILL.md").write_text("---\nname: simd-sve2-vec\ndescription: simd\n---\n", encoding="utf-8")

        mpath = cfg / "kpbot-manifest.json"
        mpath.write_text(
            json.dumps(
                {
                    "brand": "KPBot",
                    "tool": "claude",
                    "installed_plugins": ["app-tuner", "kpbot-tools-sysperf"],
                    "installed_skills": ["kpbot-app-tuner", "ceph-optimization", "use-analysis", "simd-sve2-vec", "missing-entry-skill"],
                }
            ),
            encoding="utf-8",
        )

        # Query native C/asm with readonly_diagnose -> simd-sve2-vec becomes action_blocked, missing-entry-skill is entry_missing,
        # go-cacheline-opt penalized & not_installed
        r_ro = query_kpbot_skills.query_skills(
            problem="simd sve2 cache optimization",
            evidence="perf cache miss",
            target_output="assembly diff",
            allowed_actions_spec="readonly,collect",
            platform="claude",
            manifest_path=mpath,
            catalog_path=jsonl_cat,
            languages=["c", "asm"],
        )
        unavail = {x["id"]: x["status"] for x in r_ro["unavailable_candidates"]}
        assert unavail.get("simd-sve2-vec") == "action_blocked", unavail
        assert unavail.get("missing-entry-skill") == "entry_missing", unavail

        # Query with mutate_code allowed -> simd-sve2-vec is loadable (with owning package warning)
        r_mut = query_kpbot_skills.query_skills(
            problem="simd sve2 cache optimization",
            target_output="assembly diff",
            allowed_actions_spec="repo_isolated_opt",
            platform="claude",
            manifest_path=mpath,
            catalog_path=jsonl_cat,
            languages=["c", "asm"],
        )
        load_map = {x["id"]: x for x in r_mut["recommended_loadable"]}
        assert "simd-sve2-vec" in load_map and load_map["simd-sve2-vec"]["warnings"]

        # Parent uninstall -> ceph-optimization becomes entry_missing; SKILL.md upgrade -> live source_ref changes
        r_ceph1 = query_kpbot_skills.query_skills(
            problem="Ceph RBD 慢写 副本等待 USE 资源信号",
            evidence="vmstat iostat OSD",
            allowed_actions_spec="readonly_diagnose",
            manifest_path=mpath,
            catalog_path=catalog_path,
        )
        assert "ceph-optimization" in [x["id"] for x in r_ceph1["recommended_loadable"]]
        orig_use_ref = next(x["source_ref"] for x in r_ceph1["recommended_loadable"] if x["id"] == "use-analysis")

        shutil.rmtree(sroot / "kpbot-app-tuner")
        mpath.write_text(
            json.dumps({"brand": "KPBot", "tool": "claude", "installed_plugins": ["kpbot-tools-sysperf"], "installed_skills": ["ceph-optimization", "use-analysis", "simd-sve2-vec"]}),
            encoding="utf-8",
        )
        r_ceph2 = query_kpbot_skills.query_skills(
            problem="Ceph RBD 慢写 副本等待",
            allowed_actions_spec="readonly_diagnose",
            manifest_path=mpath,
            catalog_path=catalog_path,
        )
        assert {x["id"]: x["status"] for x in r_ceph2["unavailable_candidates"]}.get("ceph-optimization") == "entry_missing"

        (sroot / "use-analysis" / "SKILL.md").write_text(
            (sroot / "use-analysis" / "SKILL.md").read_text(encoding="utf-8") + "\n<!-- v2 -->\n",
            encoding="utf-8",
        )
        r_use2 = query_kpbot_skills.query_skills(
            problem="USE 资源信号 vmstat iostat",
            allowed_actions_spec="readonly_diagnose",
            manifest_path=mpath,
            catalog_path=catalog_path,
        )
        assert next(x["source_ref"] for x in r_use2["recommended_loadable"] if x["id"] == "use-analysis") != orig_use_ref

        # Missing companion skill -> entry_missing
        mpath.write_text(
            json.dumps({"brand": "KPBot", "tool": "claude", "installed_skills": ["simd-sve2-vec"]}),
            encoding="utf-8",
        )
        r_comp = query_kpbot_skills.query_skills(
            problem="simd sve2 cache",
            allowed_actions_spec="repo_isolated_opt",
            manifest_path=mpath,
            catalog_path=jsonl_cat,
            languages=["c"],
        )
        assert {x["id"]: x["status"] for x in r_comp["unavailable_candidates"]}.get("simd-sve2-vec") == "entry_missing"

        # No suitable skill + CLI formats (json, jsonl, prompt) + dry catalog-only lookup
        r_none = query_kpbot_skills.query_skills(
            problem="zzzz_nonexistent_topic_xyz",
            manifest_path=mpath,
            catalog_path=catalog_path,
        )
        assert r_none["status"] == "no_suitable_skill"
        assert "No loadable" in query_kpbot_skills.format_for_role_prompt(r_none)

        for fmt in ("json", "jsonl", "prompt"):
            rc_c, out_c, _ = _call_cli(
                query_kpbot_skills.main,
                ["--problem", "USE vmstat iostat", "--manifest", str(mpath), "--catalog", str(catalog_path), "--lang", "c,asm", "--format", fmt],
            )
            assert rc_c == 0 and out_c.strip()

        # Live scan via load_capability_records when catalog missing
        recs_live, src_live = query_kpbot_skills.load_capability_records(base / "no_cat.json", live_root)
        assert len(recs_live) >= 5 and src_live.startswith("live_scan:")
        recs_empty, src_empty = query_kpbot_skills.load_capability_records(base / "no_cat.json", None)
        assert recs_empty == [] and src_empty == "none"

    return {"p1_1_query_kpbot_skills_full": True}


def verify_resource_guard() -> dict[str, bool]:
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        # 1) _expand_cpulist
        assert rsi_resource_guard._expand_cpulist("0-2,4, 6-7,") == {0, 1, 2, 4, 6, 7}

        # 2) Mock Linux sysfs NUMA (including memoryless CPU node 1!), perf_event_paranoid, arm_spe, /proc/stat, /proc/cpuinfo
        fake_sys_node = base / "sys_node"
        (fake_sys_node / "node0").mkdir(parents=True)
        (fake_sys_node / "node0" / "cpulist").write_text("0-3\n", encoding="utf-8")
        (fake_sys_node / "node0" / "meminfo").write_text("Node 0 MemTotal:       16384000 kB\n", encoding="utf-8")
        (fake_sys_node / "node1").mkdir(parents=True)
        (fake_sys_node / "node1" / "cpulist").write_text("4-7\n", encoding="utf-8")
        (fake_sys_node / "node1" / "meminfo").write_text("Node 1 MemTotal:       0 kB\n", encoding="utf-8")

        fake_spe = base / "spe_dev"
        (fake_spe / "arm_spe_0").mkdir(parents=True)
        fake_paranoid = base / "perf_event_paranoid"
        fake_paranoid.write_text("2\n", encoding="utf-8")
        fake_cpuinfo = base / "cpuinfo"
        fake_cpuinfo.write_text("processor : 0\nCPU part : 0xd06\n", encoding="utf-8")
        fake_proc_stat = base / "proc_stat"
        fake_proc_stat.write_text(
            "cpu  10 0 10 100 0 0 0 0\n"
            "cpu0 10 0 10 100 0 0 0 0\n"
            "cpu1 10 0 10 100 0 0 0 0\n"
            "cpu4 10 0 10 100 0 0 0 0\n",
            encoding="utf-8",
        )

        orig_path = rsi_resource_guard.Path

        def fake_path_factory(p):
            s = str(p)
            mapping = {
                "/sys/devices/system/node": fake_sys_node,
                "/sys/bus/event_source/devices": fake_spe,
                "/proc/sys/kernel/perf_event_paranoid": fake_paranoid,
                "/proc/cpuinfo": fake_cpuinfo,
                "/proc/stat": fake_proc_stat,
            }
            return mapping.get(s, orig_path(p))

        stat_calls = {"n": 0}

        def fake_sleep(_sec):
            stat_calls["n"] += 1
            fake_proc_stat.write_text(
                "cpu  100 0 10 120 0 0 0 0\n"
                "cpu0 90 0 10 100 0 0 0 0\n"
                "cpu1 10 0 10 200 0 0 0 0\n"
                "cpu4 10 0 10 200 0 0 0 0\n",
                encoding="utf-8",
            )

        with mock.patch.object(rsi_resource_guard, "Path", side_effect=fake_path_factory), \
             mock.patch.object(rsi_resource_guard.time, "sleep", side_effect=fake_sleep), \
             mock.patch.object(rsi_resource_guard.shutil, "which", side_effect=lambda b: f"/usr/bin/{b}"), \
             mock.patch.object(
                 rsi_resource_guard,
                 "_run_probe",
                 side_effect=lambda cmd, **kw: (
                     (0, "NPU ID : 0\nNPU ID : 1")
                     if cmd[0] == "npu-smi"
                     else (0, "0, A100, 1024, 15")
                     if cmd[0] == "nvidia-smi"
                     else (0, '{"card0": {"GPU use (%)": 10}}')
                     if cmd[0] == "rocm-smi"
                     else (127, "")
                 ),
             ):
            host = rsi_resource_guard.inspect_host(base)
            assert host["arm_cpu_part"] == "0xd06"
            assert host["numa"]["memoryless_cpu_nodes"] == [1]
            assert host["perf"]["perf_event_paranoid"] == 2 and host["perf"]["arm_spe_devices"] == ["arm_spe_0"]
            assert host["pin_core_recommendation"]["recommended_pin_core"] == 1
            assert 0 in host["pin_core_recommendation"]["busy_cores_over_50pct"]
            assert len(host["accelerators"]["ascend_npu"]) == 2
            assert len(host["accelerators"]["nvidia_gpu"]) == 1
            assert len(host["accelerators"]["amd_gpu"]) == 1

        # 3) Fallback numactl -H path + paranoid=0 + unavailable /proc/stat + bad rocm json
        fake_paranoid.write_text("0\n", encoding="utf-8")
        with mock.patch.object(
            rsi_resource_guard,
            "Path",
            side_effect=lambda p: fake_paranoid if str(p) == "/proc/sys/kernel/perf_event_paranoid" else (base / "nope" if str(p).startswith(("/sys/", "/proc/")) else orig_path(p)),
        ), mock.patch.object(rsi_resource_guard.shutil, "which", side_effect=lambda b: "/usr/bin/numactl" if b in ("numactl", "rocm-smi") else None), mock.patch.object(
            rsi_resource_guard,
            "_run_probe",
            side_effect=lambda cmd, **kw: (
                (0, "node 0 cpus: 0 1\nnode 0 size: 16384 MB\nnode 1 cpus: 2 3\nnode 1 size: 0 MB\n")
                if cmd[0] == "numactl"
                else (0, "{bad-json")
            ),
        ):
            numa_fb = rsi_resource_guard.inspect_numa_topology()
            assert numa_fb["memoryless_cpu_nodes"] == [1]
            assert rsi_resource_guard.inspect_perf_capabilities()["perf_event_paranoid"] == 0
            assert rsi_resource_guard.recommend_idle_pin_core(numa_fb)["sample_method"] == "unavailable"
            assert rsi_resource_guard.inspect_accelerators()["amd_gpu"] == []

        # 4) resolve_shared_lock_dir variants
        assert rsi_resource_guard.resolve_shared_lock_dir(explicit_lock_dir=base / "l1") == (base / "l1").resolve()
        with mock.patch.dict(os.environ, {"KPBOT_RSI_LOCK_DIR": str(base / "env_l")}):
            assert rsi_resource_guard.resolve_shared_lock_dir() == (base / "env_l").resolve()
        with mock.patch.dict(os.environ, {"KPBOT_RSI_LOCK_DIR": ""}):
            assert rsi_resource_guard.resolve_shared_lock_dir(project_dir=base).name == "locks"
            assert rsi_resource_guard.resolve_shared_lock_dir(run_dir=base / "r1").name == "locks"
            assert rsi_resource_guard.resolve_shared_lock_dir().name == "locks"

        # 5) TargetLease: exclusive, shared_read, active_ttl_expired, timeout with TTL_EXPIRED note, stale_unlocked cleanup
        lock_dir = base / "locks"
        lease1 = rsi_resource_guard.TargetLease(lock_dir, "node-1", owner="w1", mode="exclusive", ttl_seconds=-5)
        with lease1:
            st_exp = rsi_resource_guard.TargetLease(lock_dir, "node-1").inspect_lease()
            assert st_exp["status"] == "active_ttl_expired" and st_exp["ttl_expired"] is True
            try:
                rsi_resource_guard.TargetLease(lock_dir, "node-1", owner="w2").acquire(timeout_seconds=0.05)
                raise AssertionError("expected TimeoutError")
            except TimeoutError as exc:
                assert "TTL_EXPIRED" in str(exc)

            # CLI run-locked timeout -> rc=75
            rc_to, _, _ = _call_cli(
                rsi_resource_guard.main,
                ["run-locked", "--lock-dir", str(lock_dir), "--target-id", "node-1", "--timeout", "0.05", "--", sys.executable, "-c", "print(1)"],
            )
            assert rc_to == 75

        # Stale lease file without flock -> stale_unlocked -> cleaned to unlocked
        (lock_dir / "node-1.lease.json").write_text(json.dumps({"expires_epoch": 1.0}), encoding="utf-8")
        st_stale = rsi_resource_guard.TargetLease(lock_dir, "node-1").inspect_lease(cleanup_stale=False)
        assert st_stale["status"] == "stale_unlocked"
        st_clean = rsi_resource_guard.TargetLease(lock_dir, "node-1").inspect_lease(cleanup_stale=True)
        assert st_clean["status"] == "unlocked"

        # CLI inspect, lease-status, run-locked success & missing command rc=64
        rc_i, _, _ = _call_cli(rsi_resource_guard.main, ["inspect", "--workdir", str(base)])
        rc_ls, _, _ = _call_cli(rsi_resource_guard.main, ["lease-status", "--lock-dir", str(lock_dir), "--target-id", "node-1"])
        rc_rl, _, _ = _call_cli(
            rsi_resource_guard.main,
            ["run-locked", "--lock-dir", str(lock_dir), "--target-id", "node-1", "--mode", "shared_read", "--", sys.executable, "-c", "pass"],
        )
        rc_empty, _, _ = _call_cli(
            rsi_resource_guard.main,
            ["run-locked", "--lock-dir", str(lock_dir), "--target-id", "node-1", "--"],
        )
        assert rc_i == 0 and rc_ls == 0 and rc_rl == 0 and rc_empty == 64

    return {"rsi_resource_guard_full": True}


def run_all() -> dict[str, bool]:
    out: dict[str, bool] = {}
    out.update(verify_parse_team_config())
    out.update(verify_query_kpbot_skills())
    out.update(verify_resource_guard())
    return out
