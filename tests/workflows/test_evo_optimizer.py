"""End-to-end contract and state-machine tests for `kpbot-evo-optimizer`."""

from __future__ import annotations

import json
from pathlib import Path
import py_compile
import subprocess
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[2]
SKILL_DIR = REPO / "skills" / "workflows" / "kpbot-evo-optimizer"
SCRIPTS_DIR = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import audit_arm_binary  # noqa: E402
import audit_public_only  # noqa: E402
import audit_tier2_gate  # noqa: E402
import breakpoint_diagnose  # noqa: E402
import card_compiler  # noqa: E402
import evo_diagnose  # noqa: E402
import lease_manager  # noqa: E402
import strategy_query  # noqa: E402
import verify_binding  # noqa: E402


BASELINE_SCALAR_ASM = """
dot_fp32:
    stp x29, x30, [sp, #-16]!
    mov x29, sp
    fmov s0, wzr
    mov x3, #0
.Lloop:
    ldr s1, [x0, x3, lsl #2]
    ldr s2, [x1, x3, lsl #2]
    fmadd s0, s1, s2, s0
    add x3, x3, #1
    cmp x3, x2
    b.lt .Lloop
    ldp x29, x30, [sp], #16
    ret
"""

SVE_CLEAN_ASM = """
dot_fp32:
    stp x29, x30, [sp, #-16]!
    mov x29, sp
    mov z0.s, #0
    mov z1.s, #0
    mov x3, #0
    cntw x4
    whilelt p0.s, x3, x2
.Lloop_sve:
    ld1w {z2.s}, p0/z, [x0, x3, lsl #2]
    ld1w {z3.s}, p0/z, [x1, x3, lsl #2]
    fmla z0.s, p0/m, z2.s, z3.s
    incw x3
    whilelt p0.s, x3, x2
    b.first .Lloop_sve
    faddv s0, p0, z0.s
    ldp x29, x30, [sp], #16
    ret
"""

SVE_SPILL_ASM = """
dot_fp32:
    sub sp, sp, #128
    mov z0.s, #0
    str z0, [sp, #16]
    str z1, [sp, #32]
    str z2, [sp, #48]
    ldr z3, [sp, #16]
    ldr z4, [sp, #32]
    ldr z5, [sp, #48]
    fmla z0.s, p0/m, z3.s, z4.s
    add sp, sp, #128
    ret
"""


def _init_temp_git_repo(root: Path) -> str:
    subprocess.run(["git", "init", str(root)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "test@kpbot.local"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "KPBot Test"], check=True, capture_output=True)
    (root / "src").mkdir()
    (root / "tests").mkdir()
    (root / "src" / "secret_kernel_alpha.c").write_text(
        "float secret_kernel_alpha_reduce(const float* xp_arr, int n_elems) {\n"
        "    float proprietary_accum_var = 0.0f;\n"
        "    for (int i = 0; i < n_elems; ++i) { proprietary_accum_var += xp_arr[i] * 1.25f; }\n"
        "    return proprietary_accum_var;\n"
        "}\n",
        encoding="utf-8",
    )
    (root / "tests" / "test_runner.py").write_text("print('ALL_TESTS_OK')\n", encoding="utf-8")
    (root / "latency_ms.txt").write_text("100.0\n", encoding="utf-8")
    (root / "run_bench.py").write_text(
        "from pathlib import Path\n"
        "v = float(Path('latency_ms.txt').read_text().strip())\n"
        "print(f'LATENCY: {v} us')\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "commit", "-m", "initial baseline"], check=True, capture_output=True)
    return subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()


class KpbotEvoOptimizerTests(unittest.TestCase):
    def test_all_scripts_compile_and_seed_cards_pass_polarity(self) -> None:
        scripts = sorted(SCRIPTS_DIR.glob("*.py"))
        self.assertEqual(len(scripts), 10)
        for script in scripts:
            py_compile.compile(str(script), doraise=True)

        seed_cards = sorted((SKILL_DIR / "references" / "seed-cards").glob("*.md"))
        self.assertGreaterEqual(len(seed_cards), 6)
        for card in seed_cards:
            res = card_compiler.validate_strategy_card(card.read_text(encoding="utf-8"))
            self.assertTrue(res["valid"], f"{card.name}: {res['errors']}")
            self.assertLessEqual(res["line_count"], 100)

    def test_polarity_inversion_is_rejected(self) -> None:
        card_path = SKILL_DIR / "references" / "seed-cards" / "kunpeng-sve-accumulator-split-fp32.md"
        good_text = card_path.read_text(encoding="utf-8")
        # Invert recommended action into a prohibition
        inverted = good_text.replace(
            "使用 4 个独立向量累加器拆分跨迭代依赖链可填满双 SIMD 发射端口",
            "禁止使用 4 个独立向量累加器拆分跨迭代依赖链",
        ).replace(
            "// After: 使用 4 个独立向量累加器拆分跨迭代依赖链，循环外两两归约合并",
            "// After: 严禁使用 4 个独立向量累加器拆分跨迭代依赖链",
        )
        res = card_compiler.validate_strategy_card(inverted)
        self.assertFalse(res["valid"])
        self.assertTrue(any("polarity inversion" in e for e in res["errors"]), res["errors"])

    def test_tier2_static_binary_auditor_catches_missed_unroll_noop_and_spills(self) -> None:
        base_m = audit_arm_binary.analyze_instructions(BASELINE_SCALAR_ASM)
        sve_m = audit_arm_binary.analyze_instructions(SVE_CLEAN_ASM)
        spill_m = audit_arm_binary.analyze_instructions(SVE_SPILL_ASM)

        # 1. Valid SVE transformation passes
        verdict, checks = audit_arm_binary.evaluate_expectations(
            sve_m,
            {
                "require_simd": "sve",
                "max_spill_instructions": 0,
                "must_contain_patterns": [r"whilelt\s+p0\.s", r"fmla\s+z0\.s"],
            },
            baseline_metrics=base_m,
        )
        self.assertEqual(verdict, "pass", checks)

        # 2. No-op codegen (source tweaked but identical instructions) is blocked
        verdict_noop, checks_noop = audit_arm_binary.evaluate_expectations(
            base_m, {"require_codegen_change": True}, baseline_metrics=base_m
        )
        self.assertEqual(verdict_noop, "fail")
        self.assertTrue(any(c["rule"] == "codegen_actually_changed" and not c["passed"] for c in checks_noop))

        # 3. Compiler silent `#pragma unroll` miss is blocked
        remarks = audit_arm_binary.parse_compiler_opt_log("kernel.c:42:9: missed: loop not unrolled: disabled")
        verdict_unroll, _ = audit_arm_binary.evaluate_expectations(
            sve_m, {"require_unroll": True}, baseline_metrics=base_m, opt_remarks=remarks
        )
        self.assertEqual(verdict_unroll, "fail")

        # 4. Inner-loop stack spill explosion is blocked
        verdict_spill, checks_spill = audit_arm_binary.evaluate_expectations(
            spill_m, {"require_simd": "sve", "max_spill_instructions": 2}, baseline_metrics=base_m
        )
        self.assertEqual(verdict_spill, "fail")
        self.assertTrue(any("max_spill_instructions" in c["rule"] and not c["passed"] for c in checks_spill))

    def test_tier1_pmu_diagnoser_detects_bottleneck_and_hidden_cost_shift(self) -> None:
        before_perf = """
          10,000,000      r0011
           8,000,000      r0008
             350,000      r0003
              90,000      r0037
           4,500,000      r0024
               0.500000 seconds time elapsed
        """
        b_cnt = evo_diagnose.parse_perf_stat_text(before_perf)
        diag = evo_diagnose.classify_bottleneck(b_cnt)
        self.assertEqual(diag["primary_domain"], "memory")

        # Fake speedup: wall time dropped 20%, but total CPU cycles jumped +40% (spawned extra helper threads)
        after_fake = dict(b_cnt, cycles=14_000_000.0, elapsed_sec=0.40)
        cmp_fake = evo_diagnose.compare_pmu_before_after(b_cnt, after_fake)
        self.assertTrue(cmp_fake["hidden_cost_shift_detected"])
        self.assertFalse(cmp_fake["genuine_work_reduction"])

    def test_strategy_query_empty_fallback_scope_filter_and_counterexample_pairing(self) -> None:
        # Graceful empty fallback when --no-seed and no external pack
        res_empty = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "strategy_query.py"), "--no-seed", "whilelt"],
            cwd= tempfile.gettempdir(),
            capture_output=True,
            text=True,
            check=True,
        )
        doc_empty = json.loads(res_empty.stdout)
        self.assertEqual(doc_empty["pack_status"], "empty_or_missing")
        self.assertEqual(doc_empty["results"], [])

        # Seed pack retrieval pairs positive card with counterexample card and enforces ISA filter
        cards = strategy_query.load_cards([SKILL_DIR / "references" / "seed-cards"])
        ranked = strategy_query.bm25_rank("SVE 累加器 fmla 延迟", cards, domain="simd", cpu_part="0xd01", isa="sve")
        staged = strategy_query.stage_positive_and_counterexamples(ranked, cards, top_k=2)
        self.assertTrue(staged)
        self.assertEqual(staged[0]["id"], "kunpeng-sve-accumulator-split-fp32")
        self.assertTrue(staged[0]["paired_counterexample_cards"])
        self.assertEqual(
            staged[0]["paired_counterexample_cards"][0]["id"],
            "kunpeng-sve-excessive-unroll-spill-counterexample",
        )

        # Target without SVE (only NEON) filters out SVE-only whilelt card
        ranked_neon = strategy_query.bm25_rank("whilelt 短循环", cards, domain="simd", cpu_part="0xd01", isa="neon")
        neon_ids = [r["card"]["id"] for r in ranked_neon]
        self.assertNotIn("kunpeng-sve-whilelt-short-trip-guard", neon_ids)

    def test_dual_loop_state_machine_public_only_lease_and_fairness_gates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "demo_repo"
            repo.mkdir()
            init_sha = _init_temp_git_repo(repo)
            run_dir = Path(tmp) / "evo_run"
            pack_out = Path(tmp) / "verified_pack"

            # 1. Init in evolve-rsi mode + register baseline
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "init",
                    "--project",
                    str(repo),
                    "--run-dir",
                    str(run_dir),
                    "--mode",
                    "evolve-rsi",
                    "--target-symbol",
                    "secret_kernel_alpha_reduce",
                    "--build-cmd",
                    "true",
                    "--test-cmd",
                    "python3 tests/test_runner.py",
                    "--bench-cmd",
                    "python3 run_bench.py",
                    "--direction",
                    "lower",
                    "--max-rounds",
                    "5",
                ],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "register-baseline",
                    "--run-dir",
                    str(run_dir),
                    "--metric",
                    "100.0",
                    "--cv-pct",
                    "1.2",
                ],
                check=True,
                capture_output=True,
            )

            # 2. Prepare 2 isolated Git worktree slots
            slots = lease_manager.prepare_worktree_slots(repo, run_dir, init_sha, slots=2)
            self.assertEqual(len(slots), 2)
            slot0 = Path(slots[0]["path"])
            slot1 = Path(slots[1]["path"])

            # Slot 0 tampers with tests/test_runner.py -> verify_binding MUST reject as `invalid`!
            (slot0 / "tests" / "test_runner.py").write_text("print('TAMPERED')\n", encoding="utf-8")
            r_tamper = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "verify_binding.py"),
                    "--run-dir",
                    str(run_dir),
                    "--slot-dir",
                    str(slot0),
                    "--pairs",
                    "3",
                    "--warmup",
                    "0",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(r_tamper.returncode, 3)
            self.assertEqual(json.loads(r_tamper.stdout)["verdict"], "invalid")

            # Slot 1 makes a legitimate 25% latency improvement (100 us -> 80 us) and commits it cleanly
            (slot1 / "latency_ms.txt").write_text("80.0\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(slot1), "add", "latency_ms.txt"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(slot1), "commit", "-m", "slot1 20% latency win"], check=True, capture_output=True)
            t2_file = Path(tmp) / "slot1_tier2.json"
            t2_file.write_text(json.dumps({"verdict": "pass"}), encoding="utf-8")
            t3_file = Path(tmp) / "slot1_tier3.json"
            r_good = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "verify_binding.py"),
                    "--run-dir",
                    str(run_dir),
                    "--slot-dir",
                    str(slot1),
                    "--pairs",
                    "4",
                    "--warmup",
                    "0",
                    "--out",
                    str(t3_file),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(r_good.returncode, 0, r_good.stderr or r_good.stdout)
            t3_doc = json.loads(t3_file.read_text(encoding="utf-8"))
            self.assertEqual(t3_doc["verdict"], "accepted")
            self.assertGreater(t3_doc["paired_benchmark"]["gain_pct"], 20.0)

            # 3. Plan round -> record attempts -> decide round transitions to RSI_CARD_SYNTHESIS
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "plan-round",
                    "--run-dir",
                    str(run_dir),
                    "--direction",
                    "simd",
                    "--hypothesis",
                    "4-way accumulator split",
                ],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "record-attempt",
                    "--run-dir",
                    str(run_dir),
                    "--slot-id",
                    "slot_1",
                    "--outcome",
                    "accepted",
                    "--tier2-json",
                    str(t2_file),
                    "--tier3-json",
                    str(t3_file),
                ],
                check=True,
                capture_output=True,
            )
            dec = json.loads(
                subprocess.run(
                    [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "decide-round", "--run-dir", str(run_dir)],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout
            )
            self.assertEqual(dec["next_state"], "RSI_CARD_SYNTHESIS")
            self.assertTrue((run_dir / "best_accepted.patch").is_file())
            self.assertTrue((slot1 / ".evo_teacher.patch").is_file())

            # 4. Leaking target symbol `secret_kernel_alpha_reduce` in draft card MUST fail issue-card!
            seed_text = (SKILL_DIR / "references" / "seed-cards" / "kunpeng-sve-accumulator-split-fp32.md").read_text(
                encoding="utf-8"
            )
            leaky_card = Path(tmp) / "leaky_card.md"
            leaky_card.write_text(seed_text + "\n// leaked symbol: secret_kernel_alpha_reduce\n", encoding="utf-8")
            leak_res = audit_public_only.audit_card_public_only(leaky_card.read_text(encoding="utf-8"), target_repo=repo)
            self.assertFalse(leak_res["public_only_verified"])

            r_issue_bad = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "issue-card",
                    "--run-dir",
                    str(run_dir),
                    "--card",
                    str(leaky_card),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(r_issue_bad.returncode, 0)

            # 5. Clean sanitized Strategy Card passes issue-card -> failed student triggers CARD_REPAIR_OR_SPLIT -> passing student promotes card!
            clean_card = SKILL_DIR / "references" / "seed-cards" / "kunpeng-sve-accumulator-split-fp32.md"
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "issue-card",
                    "--run-dir",
                    str(run_dir),
                    "--card",
                    str(clean_card),
                ],
                check=True,
                capture_output=True,
            )

            failed_stu = Path(tmp) / "stu_fail.json"
            failed_stu.write_text(
                json.dumps({"verdict": "regressed", "paired_benchmark": {"gain_pct": -2.5}}), encoding="utf-8"
            )
            ver_fail = json.loads(
                subprocess.run(
                    [
                        sys.executable,
                        str(SCRIPTS_DIR / "evo_ctl.py"),
                        "verify-card",
                        "--run-dir",
                        str(run_dir),
                        "--student-evals",
                        str(failed_stu),
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout
            )
            self.assertEqual(ver_fail["card_verdict"], "needs_repair_or_split")
            self.assertEqual(ver_fail["next_state"], "CARD_REPAIR_OR_SPLIT")

            # Check breakpoint diagnoser classifies guard_too_loose -> tighten_guard
            fail_slot_dir = Path(tmp) / "failed_student_slot"
            fail_slot_dir.mkdir()
            (fail_slot_dir / "tier3_eval.json").write_text(failed_stu.read_text(encoding="utf-8"), encoding="utf-8")
            bp = breakpoint_diagnose.diagnose_single_slot(fail_slot_dir, {})
            self.assertEqual(bp["failure_class"], "guard_too_loose")
            self.assertEqual(bp["recommended_rsi_action"], "tighten_guard")

            # Re-issue repaired card and pass student verification
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "issue-card",
                    "--run-dir",
                    str(run_dir),
                    "--card",
                    str(clean_card),
                ],
                check=True,
                capture_output=True,
            )
            # Without Tier-2 proof, verify-card must NOT promote even if Tier-3 passed
            ver_missing_t2 = json.loads(
                subprocess.run(
                    [
                        sys.executable,
                        str(SCRIPTS_DIR / "evo_ctl.py"),
                        "verify-card",
                        "--run-dir",
                        str(run_dir),
                        "--student-evals",
                        str(t3_file),
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout
            )
            self.assertEqual(ver_missing_t2["card_verdict"], "needs_repair_or_split")
            self.assertEqual(ver_missing_t2["next_state"], "CARD_REPAIR_OR_SPLIT")

            # Re-issue card (revision 3) and pass BOTH Clean Student Tier-2 and Tier-3
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "issue-card",
                    "--run-dir",
                    str(run_dir),
                    "--card",
                    str(clean_card),
                ],
                check=True,
                capture_output=True,
            )
            # Prepare an independent Clean Student slot (branched from initial parent_sha) for verify-card
            stu_slots = lease_manager.prepare_worktree_slots(repo, run_dir, init_sha, slots=1, prefix="r1_stu")
            stu_dir = Path(stu_slots[0]["path"])
            (stu_dir / "latency_ms.txt").write_text("80.0\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(stu_dir), "add", "latency_ms.txt"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(stu_dir), "commit", "-m", "clean student win"], check=True, capture_output=True)
            stu_t3_file = Path(tmp) / "stu_tier3.json"
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "verify_binding.py"),
                    "--run-dir",
                    str(run_dir),
                    "--slot-dir",
                    str(stu_dir),
                    "--pairs",
                    "4",
                    "--warmup",
                    "0",
                    "--out",
                    str(stu_t3_file),
                ],
                check=True,
                capture_output=True,
            )
            ver_pass = json.loads(
                subprocess.run(
                    [
                        sys.executable,
                        str(SCRIPTS_DIR / "evo_ctl.py"),
                        "verify-card",
                        "--run-dir",
                        str(run_dir),
                        "--student-tier2",
                        str(t2_file),
                        "--student-evals",
                        str(stu_t3_file),
                        "--install-pack-dir",
                        str(pack_out),
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout
            )
            self.assertEqual(ver_pass["card_verdict"], "promoted")
            self.assertTrue((pack_out / "kunpeng-sve-accumulator-split-fp32.md").is_file())

            # 6. Finish exports EVO_REPORT.md and memoryhub_candidates.json
            fin = json.loads(
                subprocess.run(
                    [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "finish", "--run-dir", str(run_dir)],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout
            )
            self.assertEqual(fin["state"], "COMPLETED")
            self.assertEqual(fin["verified_cards_count"], 1)
            self.assertTrue(Path(fin["report_path"]).is_file())
            self.assertTrue(Path(fin["memoryhub_candidates_path"]).is_file())

            lease_manager.cleanup_worktree_slots(repo, run_dir)

    def test_polymorphic_tier2_gates_for_compiler_libswap_os_hw_and_app_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)

            # 1. Compiler surface: verifies compiler flags in build log + assembly LSE upgrade
            build_log = tdir / "build.log"
            build_log.write_text("gcc -O3 -march=armv8.2-a+lse -mcpu=tsv110 -c atomic_counter.c\n", encoding="utf-8")
            base_asm = tdir / "base_llsc.s"
            base_asm.write_text("inc_cnt:\n    ldxr x1, [x0]\n    add x1, x1, #1\n    stxr w2, x1, [x0]\n    cbnz w2, inc_cnt\n    ret\n", encoding="utf-8")
            cand_asm = tdir / "cand_lse.s"
            cand_asm.write_text("inc_cnt:\n    mov x1, #1\n    ldaddal x1, x2, [x0]\n    ret\n", encoding="utf-8")

            comp_ok = audit_tier2_gate.run_tier2_audit(
                surface="compiler",
                expect={
                    "compiler_checks": {"must_present_flags": ["-mcpu=tsv110", "+lse"], "must_absent_flags": ["-O0"]},
                    "binary_checks": {"must_contain_patterns": ["ldaddal"], "must_absent_patterns": ["ldxr"]},
                },
                asm_file=cand_asm,
                baseline_asm=base_asm,
                symbol="inc_cnt",
                build_log=build_log,
            )
            self.assertEqual(comp_ok["verdict"], "pass", comp_ok["checks"])

            comp_dropped = audit_tier2_gate.run_tier2_audit(
                surface="compiler",
                expect={"compiler_checks": {"must_present_flags": ["-flto"]}},
                asm_file=cand_asm,
                baseline_asm=base_asm,
                symbol="inc_cnt",
                build_log=build_log,
            )
            self.assertEqual(comp_dropped["verdict"], "fail")

            # 2. Lib-swap surface: catches missing preload / missing library file
            fake_lib = tdir / "libfast_alloc.so"
            fake_lib.write_bytes(b"\x7fELF_FAKE_NONEMPTY")
            lib_pass = audit_tier2_gate.run_tier2_audit(
                surface="lib-swap",
                expect={"binding_mode": "preload", "replacement_libs": [str(fake_lib)]},
                preload_env=str(fake_lib),
            )
            self.assertEqual(lib_pass["verdict"], "pass", lib_pass["checks"])
            lib_fail = audit_tier2_gate.run_tier2_audit(
                surface="lib-swap",
                expect={"binding_mode": "preload", "replacement_libs": [str(fake_lib)]},
                preload_env="",
            )
            self.assertEqual(lib_fail["verdict"], "fail")

            # 3. OS / HW / App-Config surfaces: sysfs bracket extraction, config KV readback, no-op detection & NUMA/OOM guards
            thp_file = tdir / "thp_enabled"
            thp_file.write_text("always [madvise] never\n", encoding="utf-8")
            app_conf = tdir / "app.conf"
            app_conf.write_text("# service tuning\nworker_threads = 16\nbuffer_pool_mb = 4096\n", encoding="utf-8")

            os_pass = audit_tier2_gate.run_tier2_audit(
                surface="os-param",
                expect={
                    "effective_checks": [
                        {"source": "sysfs", "path": str(thp_file), "op": "eq", "expected": "madvise", "baseline_value": "always"},
                        {"source": "kv", "path": str(app_conf), "key": "worker_threads", "op": "eq", "expected": 16, "baseline_value": 64},
                    ],
                    "resource_guards": {
                        "memory_budget_bytes": 4 * 1024**3,
                        "host_memory_bytes_override": 16 * 1024**3,
                        "max_memory_ratio": 0.85,
                        "thread_count": 16,
                        "allowed_cpus_override": 16,
                        "max_threads_per_cpu_ratio": 1.0,
                        "cpulist": "0-15",
                        "numa_nodes_override": {"node0": "0-15", "node1": "16-31"},
                        "require_single_numa_node": True,
                    },
                },
            )
            self.assertEqual(os_pass["verdict"], "pass", os_pass["checks"])

            # Cross-NUMA spanning & OOM over-allocation must be blocked at Tier-2 (0 benchmark cost!)
            os_hazard = audit_tier2_gate.run_tier2_audit(
                surface="os-param",
                expect={
                    "effective_checks": [{"source": "sysfs", "path": str(thp_file), "op": "eq", "expected": "madvise"}],
                    "resource_guards": {
                        "memory_budget_bytes": 15 * 1024**3,
                        "host_memory_bytes_override": 16 * 1024**3,
                        "max_memory_ratio": 0.85,
                        "cpulist": "8-23",
                        "numa_nodes_override": {"node0": "0-15", "node1": "16-31"},
                        "require_single_numa_node": True,
                    },
                },
            )
            self.assertEqual(os_hazard["verdict"], "fail")
            failed_rules = {c["rule"] for c in os_hazard["checks"] if not c["passed"]}
            self.assertIn("memory_budget_within_85pct_ram", failed_rules)
            self.assertIn("cpulist_single_numa_locality", failed_rules)

    def test_non_git_stateful_config_e2e_snapshot_rollback_and_host_public_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            svc_dir = Path(tmp) / "standalone_service"
            svc_dir.mkdir()
            run_dir = Path(tmp) / "evo_cfg_run"
            conf_file = svc_dir / "service.conf"
            conf_file.write_text("worker_threads = 64\nbatch_size = 8\n", encoding="utf-8")

            # Simulated service health & benchmark driven purely by service.conf (zero code changes, no git repo!)
            (svc_dir / "health_check.py").write_text(
                "from pathlib import Path\n"
                "txt = Path('service.conf').read_text()\n"
                "assert 'worker_threads' in txt and 'invalid_knob' not in txt\n"
                "print('HEALTH_OK')\n",
                encoding="utf-8",
            )
            (svc_dir / "bench_service.py").write_text(
                "from pathlib import Path\n"
                "kv = dict([x.strip() for x in l.split('=', 1)] for l in Path('service.conf').read_text().splitlines() if '=' in l)\n"
                "th = int(kv['worker_threads'])\n"
                "bs = int(kv['batch_size'])\n"
                "lat = 120.0 if (th == 64 and bs == 8) else (85.0 if (th == 16 and bs == 32) else 150.0)\n"
                "print(f'LATENCY: {lat} ms')\n",
                encoding="utf-8",
            )

            # 1. Initialize non-git app-config evolution ledger
            init_doc = json.loads(
                subprocess.run(
                    [
                        sys.executable,
                        str(SCRIPTS_DIR / "evo_ctl.py"),
                        "init",
                        "--project",
                        str(svc_dir),
                        "--run-dir",
                        str(run_dir),
                        "--mode",
                        "evolve-rsi",
                        "--surface",
                        "app-config",
                        "--target-symbol",
                        "rpc_worker_pool_config",
                        "--test-cmd",
                        f"{sys.executable} health_check.py",
                        "--bench-cmd",
                        f"{sys.executable} bench_service.py",
                        "--direction",
                        "lower",
                        "--min-gain-pct",
                        "5.0",
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout
            )
            self.assertEqual(init_doc["contract"]["surface"], "app-config")
            self.assertEqual(init_doc["contract"]["isolation_mode"], "snapshot")
            self.assertTrue(init_doc["initial_parent_sha"].startswith("snapshot:"))

            # 2. Capture baseline snapshot & register baseline
            base_snap = lease_manager.capture_state_snapshot(run_dir, "baseline", {"files": [str(conf_file)]})
            snap_file = Path(base_snap["snapshot_path"])
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "register-baseline",
                    "--run-dir",
                    str(run_dir),
                    "--metric",
                    "120.0",
                    "--cv-pct",
                    "0.5",
                    "--snapshot-path",
                    str(snap_file),
                ],
                check=True,
                capture_output=True,
            )

            # 3. Plan config tuning round & run stateful A1 -> Apply(B) -> B -> Restore(A2) round-trip
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "plan-round",
                    "--run-dir",
                    str(run_dir),
                    "--direction",
                    "thread-batch-rightsizing",
                    "--hypothesis",
                    "align worker_threads=16 to single NUMA node and increase batch_size=32",
                ],
                check=True,
                capture_output=True,
            )

            # Verify broken config automatically rolls back cleanly to baseline with 0 residual drift
            bad_t3 = Path(tmp) / "bad_cfg_t3.json"
            bad_res = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "verify_binding.py"),
                    "--run-dir",
                    str(run_dir),
                    "--slot-dir",
                    str(svc_dir),
                    "--stateful-aba",
                    "--apply-cand-cmd",
                    "printf 'worker_threads = 16\\ninvalid_knob = 1\\n' > service.conf",
                    "--baseline-snapshot",
                    str(snap_file),
                    "--pairs",
                    "3",
                    "--warmup",
                    "0",
                    "--out",
                    str(bad_t3),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(bad_res.returncode, 2, bad_res.stdout + bad_res.stderr)
            self.assertIn("batch_size = 8", conf_file.read_text(encoding="utf-8"))

            # Apply winning config during Tier-2 effective check, then restore & run full A->B->A paired check
            apply_cmd = "printf 'worker_threads = 16\\nbatch_size = 32\\n' > service.conf"
            subprocess.run(["/bin/sh", "-c", apply_cmd], cwd=str(svc_dir), check=True)
            exp_f = Path(tmp) / "cfg_expect.json"
            exp_f.write_text(
                json.dumps(
                    {
                        "effective_checks": [
                            {"source": "kv", "path": str(conf_file), "key": "worker_threads", "op": "eq", "expected": 16, "baseline_value": 64},
                            {"source": "kv", "path": str(conf_file), "key": "batch_size", "op": "eq", "expected": 32, "baseline_value": 8},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            t2_f = Path(tmp) / "cfg_t2.json"
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "audit_tier2_gate.py"),
                    "--surface",
                    "app-config",
                    "--expect-json",
                    str(exp_f),
                    "--out",
                    str(t2_f),
                ],
                check=True,
                capture_output=True,
            )
            cand_snap = lease_manager.capture_state_snapshot(run_dir, "cand_r1", {"files": [str(conf_file)]})
            # Restore to A1 before stateful A1 -> B -> A2 evaluation
            rest_rep = lease_manager.restore_and_verify_snapshot(snap_file)
            self.assertTrue(rest_rep["drift_free"])

            t3_f = Path(tmp) / "cfg_t3.json"
            good_res = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "verify_binding.py"),
                    "--run-dir",
                    str(run_dir),
                    "--slot-dir",
                    str(svc_dir),
                    "--stateful-aba",
                    "--apply-cand-cmd",
                    apply_cmd,
                    "--baseline-snapshot",
                    str(snap_file),
                    "--pairs",
                    "3",
                    "--warmup",
                    "0",
                    "--min-gain-pct",
                    "5.0",
                    "--out",
                    str(t3_f),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(good_res.returncode, 0, good_res.stdout + good_res.stderr)
            t3_doc = json.loads(t3_f.read_text(encoding="utf-8"))
            self.assertEqual(t3_doc["verdict"], "accepted")
            self.assertEqual(t3_doc["paired_benchmark"]["protocol"], "stateful_ABA_roundtrip")
            self.assertGreater(t3_doc["paired_benchmark"]["gain_pct"], 35.0)

            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "record-attempt",
                    "--run-dir",
                    str(run_dir),
                    "--slot-id",
                    "snap_0",
                    "--outcome",
                    "accepted",
                    "--tier2-json",
                    str(t2_f),
                    "--tier3-json",
                    str(t3_f),
                    "--snapshot-path",
                    str(cand_snap["snapshot_path"]),
                    "--candidate-sha",
                    f"snapshot:{cand_snap['snapshot_sha256'][:28]}",
                ],
                check=True,
                capture_output=True,
            )
            dec = json.loads(
                subprocess.run(
                    [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "decide-round", "--run-dir", str(run_dir)],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout
            )
            self.assertEqual(dec["next_state"], "RSI_CARD_SYNTHESIS")

            # 4. Verify host-privacy public_only gate blocks RFC1918 IP, MAC, and personal home paths in config cards
            seed_cfg_card = (SKILL_DIR / "references" / "seed-cards" / "kunpeng-numa-os-app-affinity-thp-guard.md").read_text(encoding="utf-8")
            leaked_host_card = seed_cfg_card + "\n# Bind on private host 192.168.12.45 and /" + "home/alice_prod/app.conf\n"
            leak_rep = audit_public_only.audit_card_public_only(leaked_host_card, target_repo=svc_dir)
            self.assertFalse(leak_rep["public_only_verified"])
            leak_kinds = {item["kind"] for item in leak_rep["leaks"]}
            self.assertIn("private_host_ipv4", leak_kinds)
            self.assertIn("personal_host_path", leak_kinds)

    def test_review_regressions_hidden_dirs_higher_direction_untracked_and_fail_closed_gates(self) -> None:
        import evo_ctl

        with tempfile.TemporaryDirectory() as tmp:
            # 1. Hidden ancestor directory (e.g. ~/.cache/work/repo) must NOT blind public_only or config digest
            hidden_parent = Path(tmp) / ".hidden_cache_dir" / "target_proj"
            hidden_parent.mkdir(parents=True)
            init_sha = _init_temp_git_repo(hidden_parent)

            files_h, syms_h, _ = audit_public_only.harvest_target_private_identifiers(hidden_parent)
            self.assertIn("secret_kernel_alpha.c", files_h)
            self.assertIn("secret_kernel_alpha_reduce", syms_h)

            empty_dir = Path(tmp) / ".hidden_cache_dir" / "empty_svc"
            empty_dir.mkdir(parents=True)
            non_empty_dir = Path(tmp) / ".hidden_cache_dir" / "cfg_svc"
            non_empty_dir.mkdir(parents=True)
            (non_empty_dir / "app.conf").write_text("workers = 32\n", encoding="utf-8")
            self.assertNotEqual(
                evo_ctl._compute_dir_config_digest(empty_dir),
                evo_ctl._compute_dir_config_digest(non_empty_dir),
            )

            # 2. Missing --teacher-diff fails closed instead of silently returning 0 patch lines
            seed_card = SKILL_DIR / "references" / "seed-cards" / "kunpeng-sve-accumulator-split-fp32.md"
            with self.assertRaises(FileNotFoundError):
                audit_public_only.audit_card_public_only(
                    seed_card.read_text(encoding="utf-8"),
                    target_repo=hidden_parent,
                    teacher_diff=Path(tmp) / "nonexistent_teacher.patch",
                )
            rc_missing_diff = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "audit_public_only.py"),
                    "--card",
                    str(seed_card),
                    "--teacher-diff",
                    str(Path(tmp) / "nonexistent_teacher.patch"),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(rc_missing_diff.returncode, 1)

            # 3. audit_arm_binary fails closed on empty expect without baseline AND on missing --expect-json
            sve_m = audit_arm_binary.analyze_instructions(SVE_CLEAN_ASM)
            v_empty, c_empty = audit_arm_binary.evaluate_expectations(sve_m, {}, baseline_metrics=None)
            self.assertEqual(v_empty, "fail")
            self.assertEqual(c_empty[0]["rule"], "non_empty_expectation_or_baseline")

            asm_f = Path(tmp) / "sample.s"
            asm_f.write_text(SVE_CLEAN_ASM, encoding="utf-8")
            rc_missing_exp = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "audit_arm_binary.py"),
                    "--asm-file",
                    str(asm_f),
                    "--expect-json",
                    str(Path(tmp) / "missing_expect.json"),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(rc_missing_exp.returncode, 1)

            # 4. Scalar frontmatter fields rejected by card_compiler & normalized without char-splitting by strategy_query
            raw_card = seed_card.read_text(encoding="utf-8")
            scalar_card = (
                raw_card.replace("topics: [sve, accumulator-split, fmla, latency-hiding, reduction]", "topics: sve")
                .replace('cpu_part: ["0xd01", "0xd03", "0xd06"]', 'cpu_part: "0xd06"')
                .replace(
                    'must_recommend: ["使用 4 个独立向量累加器拆分跨迭代依赖链"]',
                    'must_recommend: "使用 4 个独立向量累加器拆分跨迭代依赖链"',
                )
            )
            val_scalar = card_compiler.validate_strategy_card(scalar_card)
            self.assertFalse(val_scalar["valid"])
            self.assertTrue(any("'topics' must be a non-empty YAML list" in e for e in val_scalar["errors"]))
            self.assertTrue(any("'scope.cpu_part' must be a YAML list" in e for e in val_scalar["errors"]))
            self.assertTrue(any("polarity_assertions.must_recommend must be a YAML list" in e for e in val_scalar["errors"]))

            ok_sc, _, _ = strategy_query.scope_compatibility({"cpu_part": "0xd06"}, cpu_part="0xd06", isa=None, lang=None)
            self.assertTrue(ok_sc)
            ok_sc_sub, _, _ = strategy_query.scope_compatibility({"cpu_part": "0xd06"}, cpu_part="0", isa=None, lang=None)
            self.assertFalse(ok_sc_sub)

            # 5. verify_binding honors ledger contract direction="higher" & min_gain_pct AND blocks untracked tests/conftest.py
            qps_repo = Path(tmp) / "qps_repo"
            qps_repo.mkdir()
            _init_temp_git_repo(qps_repo)
            (qps_repo / "qps.txt").write_text("100.0\n", encoding="utf-8")
            (qps_repo / "run_qps.py").write_text(
                "from pathlib import Path\n"
                "print(f'THROUGHPUT: {float(Path(\"qps.txt\").read_text().strip())}')\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "-C", str(qps_repo), "add", "-A"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(qps_repo), "commit", "-m", "qps baseline"], check=True, capture_output=True)
            qps_sha = subprocess.run(
                ["git", "-C", str(qps_repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
            ).stdout.strip()

            qps_run = Path(tmp) / "qps_run"
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "init",
                    "--project",
                    str(qps_repo),
                    "--run-dir",
                    str(qps_run),
                    "--mode",
                    "evolve-rsi",
                    "--target-symbol",
                    "secret_kernel_alpha_reduce",
                    "--test-cmd",
                    "python3 tests/test_runner.py",
                    "--bench-cmd",
                    "python3 run_qps.py",
                    "--direction",
                    "higher",
                    "--min-gain-pct",
                    "15.0",
                ],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "register-baseline",
                    "--run-dir",
                    str(qps_run),
                    "--metric",
                    "100.0",
                    "--cv-pct",
                    "0.4",
                ],
                check=True,
                capture_output=True,
            )
            q_slots = lease_manager.prepare_worktree_slots(qps_repo, qps_run, qps_sha, slots=2)
            q_slot0 = Path(q_slots[0]["path"])
            q_slot1 = Path(q_slots[1]["path"])

            # Untracked file injected into tests/conftest.py MUST be rejected as fairness invalid (rc=3)
            (q_slot0 / "tests" / "conftest.py").write_text("# injected untracked harness override\n", encoding="utf-8")
            rc_untracked = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "verify_binding.py"),
                    "--run-dir",
                    str(qps_run),
                    "--slot-dir",
                    str(q_slot0),
                    "--pairs",
                    "3",
                    "--warmup",
                    "0",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(rc_untracked.returncode, 3)
            self.assertEqual(json.loads(rc_untracked.stdout)["verdict"], "invalid")

            # Throughput drop 100 -> 80 under ledger direction="higher" (without passing --direction CLI flag!) MUST be regressed!
            (q_slot1 / "qps.txt").write_text("80.0\n", encoding="utf-8")
            r_qps_drop = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "verify_binding.py"),
                    "--run-dir",
                    str(qps_run),
                    "--slot-dir",
                    str(q_slot1),
                    "--pairs",
                    "3",
                    "--warmup",
                    "0",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(r_qps_drop.returncode, 2)
            drop_doc = json.loads(r_qps_drop.stdout)
            self.assertEqual(drop_doc["verdict"], "regressed")
            self.assertLess(drop_doc["paired_benchmark"]["gain_pct"], -15.0)

            # Throughput +10% (100 -> 110) is below ledger min_gain_pct=15.0 -> below_threshold
            (q_slot1 / "qps.txt").write_text("110.0\n", encoding="utf-8")
            r_qps_low = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "verify_binding.py"),
                    "--run-dir",
                    str(qps_run),
                    "--slot-dir",
                    str(q_slot1),
                    "--pairs",
                    "3",
                    "--warmup",
                    "0",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(r_qps_low.returncode, 2)
            self.assertEqual(json.loads(r_qps_low.stdout)["verdict"], "below_threshold")

            # 6. decide-round rejects `--outcome accepted` if tier3_verdict is inconclusive_noise
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "plan-round",
                    "--run-dir",
                    str(qps_run),
                    "--direction",
                    "simd",
                    "--hypothesis",
                    "noisy run check",
                ],
                check=True,
                capture_output=True,
            )
            t2_ok_f = Path(tmp) / "t2_ok.json"
            t2_ok_f.write_text(json.dumps({"verdict": "pass"}), encoding="utf-8")
            t3_noisy_f = Path(tmp) / "t3_noisy.json"
            t3_noisy_f.write_text(
                json.dumps(
                    {
                        "verdict": "inconclusive_noise",
                        "correctness": {"passed": True},
                        "patch_fairness": {"fair": True},
                        "paired_benchmark": {
                            "gain_pct": 30.0,
                            "health": {
                                "cv_within_5pct": False,
                                "monotonic_drift_suspected": True,
                                "dual_order_consistent": True,
                                "directional_majority": True,
                            },
                        },
                    }
                ),
                encoding="utf-8",
            )
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "record-attempt",
                    "--run-dir",
                    str(qps_run),
                    "--slot-id",
                    "slot_noisy",
                    "--outcome",
                    "accepted",
                    "--tier2-json",
                    str(t2_ok_f),
                    "--tier3-json",
                    str(t3_noisy_f),
                ],
                check=True,
                capture_output=True,
            )
            dec_noisy = json.loads(
                subprocess.run(
                    [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "decide-round", "--run-dir", str(qps_run)],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout
            )
            self.assertEqual(dec_noisy["round_decision"]["verdict"], "rejected")
            self.assertEqual(dec_noisy["next_state"], "DIAGNOSE_AND_RETRIEVE")

            # Also check verify-card blocks Clean Student evaluated on post-teacher accepted_parent_sha instead of initial_parent_sha
            (q_slot1 / "qps.txt").write_text("130.0\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(q_slot1), "add", "qps.txt"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(q_slot1), "commit", "-m", "teacher win"], check=True, capture_output=True)
            teacher_sha = subprocess.run(
                ["git", "-C", str(q_slot1), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
            ).stdout.strip()
            t3_win_f = Path(tmp) / "t3_win.json"
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "verify_binding.py"),
                    "--run-dir",
                    str(qps_run),
                    "--slot-dir",
                    str(q_slot1),
                    "--pairs",
                    "3",
                    "--warmup",
                    "0",
                    "--out",
                    str(t3_win_f),
                ],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "plan-round",
                    "--run-dir",
                    str(qps_run),
                    "--direction",
                    "memory",
                    "--hypothesis",
                    "real teacher win",
                ],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "record-attempt",
                    "--run-dir",
                    str(qps_run),
                    "--slot-id",
                    "slot_1",
                    "--outcome",
                    "accepted",
                    "--tier2-json",
                    str(t2_ok_f),
                    "--tier3-json",
                    str(t3_win_f),
                    "--candidate-sha",
                    teacher_sha,
                ],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "decide-round", "--run-dir", str(qps_run)],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "issue-card",
                    "--run-dir",
                    str(qps_run),
                    "--card",
                    str(seed_card),
                ],
                check=True,
                capture_output=True,
            )
            contaminated_stu_f = Path(tmp) / "stu_contaminated.json"
            contam_doc = json.loads(t3_win_f.read_text(encoding="utf-8"))
            contam_doc["result_binding"]["git"]["parent_sha"] = teacher_sha
            contaminated_stu_f.write_text(json.dumps(contam_doc), encoding="utf-8")
            ver_contam = json.loads(
                subprocess.run(
                    [
                        sys.executable,
                        str(SCRIPTS_DIR / "evo_ctl.py"),
                        "verify-card",
                        "--run-dir",
                        str(qps_run),
                        "--student-tier2",
                        str(t2_ok_f),
                        "--student-evals",
                        str(contaminated_stu_f),
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout
            )
            self.assertEqual(ver_contam["card_verdict"], "needs_repair_or_split")
            lease_manager.cleanup_worktree_slots(qps_repo, qps_run)

            # 7. Polymorphic Tier-2 fail-closed regressions:
            #    (a) lib-swap linked without --binary
            fake_so = Path(tmp) / "libkml_blas.so"
            fake_so.write_bytes(b"\x7fELF_NONEMPTY")
            lib_linked_no_bin = audit_tier2_gate.run_tier2_audit(
                surface="lib-swap",
                expect={"binding_mode": "linked", "replacement_libs": [str(fake_so)]},
                binary=None,
            )
            self.assertEqual(lib_linked_no_bin["verdict"], "fail")
            self.assertTrue(
                any(c["rule"] == "lib_linked_binary_provided" and not c["passed"] for c in lib_linked_no_bin["checks"])
            )

            #    (b) compiler must_absent_flags with zero build_log/.comment evidence AND missing binary_checks asm
            comp_no_ev = audit_tier2_gate.run_tier2_audit(
                surface="compiler",
                expect={
                    "compiler_checks": {"must_absent_flags": ["-O0"]},
                    "binary_checks": {"must_contain_patterns": ["ldaddal"]},
                },
            )
            self.assertEqual(comp_no_ev["verdict"], "fail")
            comp_failed_rules = {c["rule"] for c in comp_no_ev["checks"] if not c["passed"]}
            self.assertIn("compiler_evidence_present", comp_failed_rules)
            self.assertIn("binary_or_asm_evidence_present", comp_failed_rules)

            #    (c) 4-NUMA x 32GiB = 128GiB host pinned to 8 cores in node0: 64GiB RAM & 64 threads MUST fail!
            thp_f = Path(tmp) / "thp_check"
            thp_f.write_text("[madvise]\n", encoding="utf-8")
            numa4_hazard = audit_tier2_gate.run_tier2_audit(
                surface="os-param",
                expect={
                    "effective_checks": [{"source": "sysfs", "path": str(thp_f), "op": "eq", "expected": "madvise"}],
                    "resource_guards": {
                        "cpulist": "0-7",
                        "numa_nodes_override": {
                            "node0": "0-31",
                            "node1": "32-63",
                            "node2": "64-95",
                            "node3": "96-127",
                        },
                        "host_memory_bytes_override": 128 * 1024**3,
                        "memory_budget_bytes": 64 * 1024**3,
                        "max_memory_ratio": 0.85,
                        "thread_count": 64,
                        "max_threads_per_cpu_ratio": 2.0,
                        "require_single_numa_node": True,
                    },
                },
            )
            self.assertEqual(numa4_hazard["verdict"], "fail")
            numa4_failed = {c["rule"] for c in numa4_hazard["checks"] if not c["passed"]}
            self.assertIn("memory_budget_within_85pct_ram", numa4_failed)
            self.assertIn("thread_pool_oversubscription_guard", numa4_failed)

    def test_trace_discovered_bugs_and_multi_round_workflow_upgrades(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # 1. Kunpeng 0xd06 Crypto & SVE2 sub-extension ISA tags (`ce`, `sha1`, `sve2-bitperm`)
            isa_tags = lease_manager.extract_isa_from_features(
                "aarch64",
                ["fp", "asimd", "aes", "pmull", "sha1", "sha2", "sha3", "sm3", "sm4", "atomics", "sve", "sve2", "svebitperm"],
            )
            for expected_tag in ("neon", "ce", "aes", "sha1", "sve", "sve2", "sve2-bitperm", "lse"):
                self.assertIn(expected_tag, isa_tags)
            ok_ce, _, _ = strategy_query.scope_compatibility(
                {"isa": ["ce"]}, cpu_part=None, isa=",".join(isa_tags), lang=None
            )
            self.assertTrue(ok_ce)

            # 2. AAPCS64 prologue/epilogue callee-saved frame saves (x19..x28, d8..d15) are NOT misflagged as hot spills
            dispatcher_asm = """
            _mh_sha1_update_dispatcher:
                stp x29, x30, [sp, #-32]!
                mov x29, sp
                str x19, [sp, #16]
                mov x0, #16
                bl getauxval
                mov x19, x0
                tbz x19, #5, .Lfallback
                ldr x19, [sp, #16]
                ldp x29, x30, [sp], #32
                ret
            .Lfallback:
                ldr x19, [sp, #16]
                ldp x29, x30, [sp], #32
                ret
            """
            disp_m = audit_arm_binary.analyze_instructions(dispatcher_asm)
            self.assertEqual(disp_m["stack_spill_instructions"], 0)
            self.assertEqual(disp_m["callee_saved_frame_instructions"], 3)

            sve_kernel_d_save_asm = """
            mh_sha1_block_sve2:
                stp x29, x30, [sp, #-64]!
                stp d10, d11, [sp, #16]
                stp d12, d13, [sp, #32]
                mov x3, #0
            .Lloop:
                fmla z0.s, p0/m, z1.s, z2.s
                add x3, x3, #1
                cmp x3, x2
                b.lt .Lloop
                ldp d10, d11, [sp, #16]
                ldp d12, d13, [sp, #32]
                ldp x29, x30, [sp], #64
                ret
            """
            kern_m = audit_arm_binary.analyze_instructions(sve_kernel_d_save_asm)
            self.assertEqual(kern_m["stack_spill_instructions"], 0)
            self.assertEqual(kern_m["callee_saved_frame_instructions"], 4)

            # Genuine mid-loop x19 spill (after internal label, far from ret/before backward branch) MUST still count as spill
            mid_loop_spill_asm = """
            hot_kernel:
                stp x29, x30, [sp, #-32]!
                mov x3, #0
            .Lhot:
                str x19, [sp, #16]
                ldr x19, [sp, #16]
                add x3, x3, #1
                cmp x3, x2
                b.lt .Lhot
                ldp x29, x30, [sp], #32
                ret
            """
            mid_m = audit_arm_binary.analyze_instructions(mid_loop_spill_asm)
            self.assertEqual(mid_m["stack_spill_instructions"], 2)

            # 3. Multi-symbol (`target_symbols`) + executable `functional_probe` on surface="code"
            base_pair_asm = Path(tmp) / "pair_base.s"
            cand_pair_asm = Path(tmp) / "pair_cand.s"
            base_pair_asm.write_text(
                "_upd_disp:\n    mov x0, #1\n    ret\n_fin_disp:\n    mov x0, #1\n    ret\n",
                encoding="utf-8",
            )
            cand_pair_asm.write_text(
                "_upd_disp:\n    mov x0, #2\n    ret\n_fin_disp:\n    mov x0, #2\n    ret\n",
                encoding="utf-8",
            )
            multi_rep = audit_tier2_gate.run_tier2_audit(
                surface="code",
                expect={
                    "target_symbols": ["_upd_disp", "_fin_disp"],
                    "binary_checks": {"require_codegen_change": True},
                    "functional_probe": {
                        "name": "dispatch_provider",
                        "cmd": "printf 'update=mh_sha1_update_sve2 finalize=mh_sha1_finalize_sve2\\n'",
                        "op": "contains",
                        "expected": "mh_sha1_update_sve2",
                    },
                },
                asm_file=cand_pair_asm,
                baseline_asm=base_pair_asm,
                allow_cmd_probes=True,
            )
            self.assertEqual(multi_rep["verdict"], "pass", multi_rep["checks"])
            self.assertIn("_upd_disp", multi_rep["per_symbol_metrics"])
            self.assertIn("_fin_disp", multi_rep["per_symbol_metrics"])

            # Without allow_cmd_probes=True, functional_probe.cmd MUST fail closed (S05)
            blocked_probe = audit_tier2_gate.run_tier2_audit(
                surface="code",
                expect={
                    "target_symbols": ["_upd_disp"],
                    "binary_checks": {"require_codegen_change": True},
                    "functional_probe": {"cmd": "printf 'ok'", "op": "contains", "expected": "ok"},
                },
                asm_file=cand_pair_asm,
                baseline_asm=base_pair_asm,
                allow_cmd_probes=False,
            )
            self.assertEqual(blocked_probe["verdict"], "fail")

            # Command-parsed benchmark entrypoint protection (`run_qps.py`, `bench.sh`, `helpers/bench_driver.py`)
            cmd_prot = verify_binding.extract_command_protected_files(
                ["python3 run_qps.py --iters 10", "bash helpers/bench_driver.py"]
            )
            self.assertIn("run_qps.py", cmd_prot)
            self.assertIn("helpers/bench_driver.py", cmd_prot)
            self.assertFalse(verify_binding.check_patch_fairness(["run_qps.py"], extra_protected_files=cmd_prot)["fair"])
            self.assertFalse(verify_binding.check_patch_fairness(["bench.sh"])["fair"])
            self.assertFalse(verify_binding.check_patch_fairness(["helpers/bench_driver.py"])["fair"])

            # require_unroll without baseline or opt_log MUST fail closed (M07)
            v_unroll_noev, c_unroll_noev = audit_arm_binary.evaluate_expectations(
                audit_arm_binary.analyze_instructions(SVE_CLEAN_ASM),
                {"require_unroll": True},
            )
            self.assertEqual(v_unroll_noev, "fail")
            self.assertEqual(c_unroll_noev[0]["rule"], "unroll_evidence_present")

            # 4. Polarity phrase CJK<->ASCII spacing & inline backtick normalization in card_compiler
            seed_card = (SKILL_DIR / "references" / "seed-cards" / "kunpeng-sve-accumulator-split-fp32.md").read_text(
                encoding="utf-8"
            )
            spaced_card = seed_card.replace(
                "使用 4 个独立向量累加器拆分跨迭代依赖链可填满双 SIMD 发射端口",
                "使用 `4` 个独立向量累加器拆分跨迭代依赖链可填满双 SIMD 发射端口",
            ).replace(
                'must_recommend: ["使用 4 个独立向量累加器拆分跨迭代依赖链"]',
                'must_recommend: ["使用4个独立向量累加器拆分跨迭代依赖链"]',
            )
            spaced_check = card_compiler.validate_strategy_card(spaced_card)
            self.assertTrue(spaced_check["valid"], spaced_check["errors"])

            # 5. Multi-round E2E: `--run-dir auto`, non-destructive prepare-slots, accepted_base_dir promotion,
            #    base_dir SHA mismatch block, Clean Student round.parent_sha + custom-bench block,
            #    cumulative best_accepted.patch preservation, and static_refuted MemoryHub accounting!
            m_repo = Path(tmp) / "multi_repo"
            m_repo.mkdir()
            _init_temp_git_repo(m_repo)
            (m_repo / "stage1.txt").write_text("100.0\n", encoding="utf-8")
            (m_repo / "stage2.txt").write_text("0.0\n", encoding="utf-8")
            (m_repo / "run_qps.py").write_text(
                "from pathlib import Path\n"
                "s1 = float(Path('stage1.txt').read_text().strip())\n"
                "s2 = float(Path('stage2.txt').read_text().strip())\n"
                "print(f'THROUGHPUT: {s1 + s2}')\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "-C", str(m_repo), "add", "-A"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(m_repo), "commit", "-m", "r0 base"], check=True, capture_output=True)
            r0_sha = subprocess.run(
                ["git", "-C", str(m_repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
            ).stdout.strip()

            # Init without --run-dir -> creates <m_repo>/.kpbot/evo-runs/evo_* and latest.json
            init_out = json.loads(
                subprocess.run(
                    [
                        sys.executable,
                        str(SCRIPTS_DIR / "evo_ctl.py"),
                        "init",
                        "--project",
                        str(m_repo),
                        "--mode",
                        "evolve-rsi",
                        "--target-symbol",
                        "secret_kernel_alpha_reduce",
                        "--test-cmd",
                        "python3 tests/test_runner.py",
                        "--bench-cmd",
                        "python3 run_qps.py",
                        "--direction",
                        "higher",
                        "--min-gain-pct",
                        "5.0",
                    ],
                    cwd=str(m_repo),
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout
            )
            auto_run_dir = Path(init_out["run_dir"])
            self.assertTrue((m_repo / ".kpbot" / "evo-runs" / "latest.json").is_file())

            # Use `--run-dir auto` from inside m_repo
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "register-baseline",
                    "--run-dir",
                    "auto",
                    "--metric",
                    "100.0",
                    "--cv-pct",
                    "0.2",
                ],
                cwd=str(m_repo),
                check=True,
                capture_output=True,
            )

            # Record a static_refuted direction during diagnosis -> preserved in negative_counterexamples
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "record-attempt",
                    "--run-dir",
                    "auto",
                    "--slot-id",
                    "diag_revb_preswap",
                    "--outcome",
                    "static_refuted",
                    "--notes",
                    "zero-copy wrapper makes pre-swap an extra 256-word/block copy loss",
                ],
                cwd=str(m_repo),
                check=True,
                capture_output=True,
            )

            # Round 1: 100 -> 120 QPS (+20%)
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "plan-round",
                    "--run-dir",
                    "auto",
                    "--direction",
                    "dispatch-priority",
                    "--hypothesis",
                    "prefer SVE2 over CE",
                ],
                cwd=str(m_repo),
                check=True,
                capture_output=True,
            )
            r1_slots = lease_manager.prepare_worktree_slots(m_repo, auto_run_dir, r0_sha, slots=1)
            slot_0 = Path(r1_slots[0]["path"])
            self.assertEqual(r1_slots[0]["slot_id"], "slot_0")
            (slot_0 / "stage1.txt").write_text("120.0\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(slot_0), "add", "stage1.txt"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(slot_0), "commit", "-m", "r1 win"], check=True, capture_output=True)
            r1_sha = subprocess.run(
                ["git", "-C", str(slot_0), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
            ).stdout.strip()

            t2_pass = slot_0 / ".evo_tier2_audit.json"
            t2_pass.write_text(json.dumps({"verdict": "pass"}), encoding="utf-8")
            t3_r1 = auto_run_dir / "artifacts" / "r1_t3.json"
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "verify_binding.py"),
                    "--run-dir",
                    "auto",
                    "--slot-dir",
                    str(slot_0),
                    "--tier2-json",
                    str(t2_pass),
                    "--pairs",
                    "3",
                    "--warmup",
                    "0",
                    "--out",
                    str(t3_r1),
                ],
                cwd=str(m_repo),
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "record-attempt",
                    "--run-dir",
                    "auto",
                    "--slot-id",
                    "slot_0",
                    "--outcome",
                    "accepted",
                    "--tier2-json",
                    str(t2_pass),
                    "--tier3-json",
                    str(t3_r1),
                    "--candidate-sha",
                    r1_sha,
                ],
                cwd=str(m_repo),
                check=True,
                capture_output=True,
            )
            dec1 = json.loads(
                subprocess.run(
                    [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "decide-round", "--run-dir", "auto"],
                    cwd=str(m_repo),
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout
            )
            self.assertEqual(dec1["state"], "RSI_CARD_SYNTHESIS")
            self.assertEqual(Path(dec1["accepted_base_dir"]).resolve(), slot_0.resolve())

            # Calling prepare_worktree_slots again WITHOUT force allocates slot_1 and NEVER wipes slot_0!
            stu1_slots = lease_manager.prepare_worktree_slots(m_repo, auto_run_dir, r0_sha, slots=1)
            self.assertEqual(stu1_slots[0]["slot_id"], "slot_1")
            self.assertTrue(t2_pass.is_file(), "prepare_worktree_slots must not wipe slot_0 evidence!")
            slot_1 = Path(stu1_slots[0]["path"])

            card1_path = SKILL_DIR / "references" / "seed-cards" / "kunpeng-sve-accumulator-split-fp32.md"
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "issue-card", "--run-dir", "auto", "--card", str(card1_path)],
                cwd=str(m_repo),
                check=True,
                capture_output=True,
            )

            # Clean Student attempting to override --cand-bench-cmd MUST be blocked (rc=3, verdict=invalid)!
            (slot_1 / "stage1.txt").write_text("120.0\n", encoding="utf-8")
            rc_custom_bench = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "verify_binding.py"),
                    "--run-dir",
                    "auto",
                    "--slot-dir",
                    str(slot_1),
                    "--cand-bench-cmd",
                    "python3 -c 'print(\"THROUGHPUT: 9999.0\")'",
                    "--pairs",
                    "3",
                    "--warmup",
                    "0",
                ],
                cwd=str(m_repo),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(rc_custom_bench.returncode, 3)
            self.assertEqual(json.loads(rc_custom_bench.stdout)["verdict"], "invalid")

            # Clean Student using frozen contract bench_cmd passes & promotes Card 1
            stu1_t3 = auto_run_dir / "artifacts" / "stu1_t3.json"
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "verify_binding.py"),
                    "--run-dir",
                    "auto",
                    "--slot-dir",
                    str(slot_1),
                    "--tier2-json",
                    str(t2_pass),
                    "--pairs",
                    "3",
                    "--warmup",
                    "0",
                    "--out",
                    str(stu1_t3),
                ],
                cwd=str(m_repo),
                check=True,
                capture_output=True,
            )
            ver1 = json.loads(
                subprocess.run(
                    [
                        sys.executable,
                        str(SCRIPTS_DIR / "evo_ctl.py"),
                        "verify-card",
                        "--run-dir",
                        "auto",
                        "--student-evals",
                        str(stu1_t3),
                    ],
                    cwd=str(m_repo),
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout
            )
            self.assertEqual(ver1["card_verdict"], "promoted")

            # Round 2: starts from r1_sha (120.0) -> 135.0 (+12.5%)
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "plan-round",
                    "--run-dir",
                    "auto",
                    "--direction",
                    "sve2-bsl-round-shrink",
                    "--hypothesis",
                    "replace eor/and/eor with movprfx+bsl",
                ],
                cwd=str(m_repo),
                check=True,
                capture_output=True,
            )
            r2_slots = lease_manager.prepare_worktree_slots(m_repo, auto_run_dir, r1_sha, slots=1)
            self.assertEqual(r2_slots[0]["slot_id"], "slot_2")
            slot_2 = Path(r2_slots[0]["path"])
            (slot_2 / "stage2.txt").write_text("15.0\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(slot_2), "add", "stage2.txt"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(slot_2), "commit", "-m", "r2 win"], check=True, capture_output=True)
            r2_sha = subprocess.run(
                ["git", "-C", str(slot_2), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
            ).stdout.strip()

            # Pointing --base-dir at Round 0 m_repo (r0_sha != r1_sha) MUST fail closed (rc=3)!
            rc_wrong_base = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "verify_binding.py"),
                    "--run-dir",
                    "auto",
                    "--slot-dir",
                    str(slot_2),
                    "--base-dir",
                    str(m_repo),
                    "--pairs",
                    "3",
                    "--warmup",
                    "0",
                ],
                cwd=str(m_repo),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(rc_wrong_base.returncode, 3)
            self.assertEqual(json.loads(rc_wrong_base.stdout)["verdict"], "invalid")

            # Omitting --base-dir automatically reuses accepted_base_dir (slot_0 at r1_sha = 120.0)!
            t3_r2 = auto_run_dir / "artifacts" / "r2_t3.json"
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "verify_binding.py"),
                    "--run-dir",
                    "auto",
                    "--slot-dir",
                    str(slot_2),
                    "--tier2-json",
                    str(t2_pass),
                    "--pairs",
                    "3",
                    "--warmup",
                    "0",
                    "--out",
                    str(t3_r2),
                ],
                cwd=str(m_repo),
                check=True,
                capture_output=True,
            )
            t3_r2_doc = json.loads(t3_r2.read_text(encoding="utf-8"))
            self.assertAlmostEqual(t3_r2_doc["paired_benchmark"]["baseline_mean"], 120.0, places=3)
            self.assertAlmostEqual(t3_r2_doc["paired_benchmark"]["candidate_mean"], 135.0, places=3)

            # Pass a single-round --patch-path (stage2.txt only) and confirm best_accepted.patch STILL has BOTH stage1.txt and stage2.txt!
            r2_only_patch = auto_run_dir / "artifacts" / "r2_only.patch"
            r2_only_patch.write_text(
                subprocess.run(["git", "-C", str(slot_2), "diff", r1_sha, r2_sha], check=True, capture_output=True, text=True).stdout,
                encoding="utf-8",
            )
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "evo_ctl.py"),
                    "record-attempt",
                    "--run-dir",
                    "auto",
                    "--slot-id",
                    "slot_2",
                    "--outcome",
                    "accepted",
                    "--tier2-json",
                    str(t2_pass),
                    "--tier3-json",
                    str(t3_r2),
                    "--patch-path",
                    str(r2_only_patch),
                    "--candidate-sha",
                    r2_sha,
                ],
                cwd=str(m_repo),
                check=True,
                capture_output=True,
            )
            dec2 = json.loads(
                subprocess.run(
                    [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "decide-round", "--run-dir", "auto"],
                    cwd=str(m_repo),
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout
            )
            cum_patch_text = Path(dec2["best_patch_path"]).read_text(encoding="utf-8")
            self.assertIn("stage1.txt", cum_patch_text)
            self.assertIn("stage2.txt", cum_patch_text)

            # Round 2 Clean Student starts from round2.parent_sha (r1_sha, NOT r0_sha!) and runs unmodified contract bench_cmd!
            card2_path = SKILL_DIR / "references" / "seed-cards" / "kunpeng-sve-whilelt-short-trip-guard.md"
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "issue-card", "--run-dir", "auto", "--card", str(card2_path)],
                cwd=str(m_repo),
                check=True,
                capture_output=True,
            )
            stu2_slots = lease_manager.prepare_worktree_slots(m_repo, auto_run_dir, r1_sha, slots=1, prefix="r2_student")
            self.assertEqual(stu2_slots[0]["slot_id"], "r2_student_0")
            stu2_dir = Path(stu2_slots[0]["path"])
            (stu2_dir / "stage2.txt").write_text("15.0\n", encoding="utf-8")
            stu2_t3 = auto_run_dir / "artifacts" / "stu2_t3.json"
            subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "verify_binding.py"),
                    "--run-dir",
                    "auto",
                    "--slot-dir",
                    str(stu2_dir),
                    "--tier2-json",
                    str(t2_pass),
                    "--pairs",
                    "3",
                    "--warmup",
                    "0",
                    "--out",
                    str(stu2_t3),
                ],
                cwd=str(m_repo),
                check=True,
                capture_output=True,
            )
            ver2 = json.loads(
                subprocess.run(
                    [
                        sys.executable,
                        str(SCRIPTS_DIR / "evo_ctl.py"),
                        "verify-card",
                        "--run-dir",
                        "auto",
                        "--student-evals",
                        str(stu2_t3),
                    ],
                    cwd=str(m_repo),
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout
            )
            self.assertEqual(ver2["card_verdict"], "promoted")

            # Also verify `prepare_worktree_slots(..., force=True)` archives slot_0's `.evo_tier2_audit.json` before reset
            forced = lease_manager.prepare_worktree_slots(m_repo, auto_run_dir, r0_sha, slots=1, force=True)
            self.assertTrue(forced[0].get("archived_evidence"))
            self.assertTrue(Path(forced[0]["archived_evidence"][0]).is_file())

            fin_doc = json.loads(
                subprocess.run(
                    [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "finish", "--run-dir", "auto"],
                    cwd=str(m_repo),
                    check=True,
                    capture_output=True,
                    text=True,
                ).stdout
            )
            self.assertEqual(fin_doc["positive_experiences_count"], 2)
            self.assertEqual(fin_doc["negative_counterexamples_count"], 1)
            self.assertEqual(fin_doc["verified_cards_count"], 2)
            self.assertEqual(fin_doc["memoryhub_total_candidates"], 5)
            lease_manager.cleanup_worktree_slots(m_repo, auto_run_dir)

    def test_trace_driven_fixes_build_artifacts_contract_update_short_sha_and_promote_student(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            repo = tdir / "repo"
            init_sha = _init_temp_git_repo(repo)
            (repo / "metric.txt").write_text("100.0\n", encoding="utf-8")
            (repo / "run_qps.py").write_text("print(f'THROUGHPUT: {open(\"metric.txt\").read().strip()}')\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "add qps bench"], check=True, capture_output=True)
            init_sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()

            # 1. verify_binding ignores untracked GNU libtool wrapper / ELF binary while blocking tracked/script harnesses
            lt_wrapper = repo / "mh_sha256" / "mh_sha256_perf"
            lt_wrapper.parent.mkdir(parents=True, exist_ok=True)
            lt_wrapper.write_text("#! /bin/sh\n# Generated by libtool (GNU libtool) 2.4.7\n", encoding="utf-8")
            elf_bin = repo / "mh_sha256" / ".libs" / "mh_sha256_perf"
            elf_bin.parent.mkdir(parents=True, exist_ok=True)
            elf_bin.write_bytes(b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 32)
            fair_build = verify_binding.check_patch_fairness(
                ["src/secret_kernel_alpha.c", "mh_sha256/mh_sha256_perf", "mh_sha256/.libs/mh_sha256_perf"],
                extra_protected_files={"mh_sha256/mh_sha256_perf", "mh_sha256/.libs/mh_sha256_perf"},
                untracked_files={"mh_sha256/mh_sha256_perf", "mh_sha256/.libs/mh_sha256_perf"},
                worktree=repo,
            )
            self.assertTrue(fair_build["fair"], fair_build)
            self.assertEqual(len(fair_build["ignored_build_artifacts"]), 2)

            # Untracked script (.py) or tracked file MUST still be blocked
            fair_untracked_script = verify_binding.check_patch_fairness(
                ["run_qps.py"],
                extra_protected_files={"run_qps.py"},
                untracked_files={"run_qps.py"},
                worktree=repo,
            )
            self.assertFalse(fair_untracked_script["fair"])

            # evo_diagnose.resolve_libtool_target resolves .libs binary + LD_LIBRARY_PATH
            lt_info = evo_diagnose.resolve_libtool_target(lt_wrapper)
            self.assertTrue(lt_info["is_libtool_wrapper"])
            self.assertTrue(lt_info["real_binary"].endswith("/.libs/mh_sha256_perf"))
            self.assertIn(".libs", lt_info["ld_library_path"] or "")

            # 2. init requires --direction; update-contract works before rounds and fails after
            run_dir = tdir / "evo_run"
            subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "init",
                    "--project", str(repo), "--run-dir", str(run_dir), "--mode", "evolve-rsi",
                    "--target-symbol", "secret_kernel_alpha_reduce",
                    "--test-cmd", "python3 tests/test_runner.py",
                    "--bench-cmd", "python3 run_qps.py",
                    "--direction", "lower", "--min-gain-pct", "1.0",
                ],
                check=True, capture_output=True,
            )
            upd = json.loads(
                subprocess.run(
                    [
                        sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "update-contract",
                        "--run-dir", str(run_dir), "--direction", "higher", "--min-gain-pct", "2.0",
                        "--reason", "bench metric is MB/s throughput",
                    ],
                    check=True, capture_output=True, text=True,
                ).stdout
            )
            self.assertEqual(upd["contract"]["direction"], "higher")
            self.assertEqual(upd["contract"]["min_gain_pct"], 2.0)

            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "register-baseline", "--run-dir", str(run_dir), "--metric", "100.0", "--cv-pct", "0.2"],
                check=True, capture_output=True,
            )
            # Pre-existing .evo_expected_delta.json gets auto-synced on plan-round
            delta_f = run_dir / ".evo_expected_delta.json"
            delta_f.write_text(json.dumps({"round": 0, "direction": "old", "parent_sha": "old"}), encoding="utf-8")
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "plan-round", "--run-dir", str(run_dir), "--direction", "simd", "--hypothesis", "h1"],
                check=True, capture_output=True,
            )
            synced_delta = json.loads(delta_f.read_text(encoding="utf-8"))
            self.assertEqual(synced_delta["round"], 1)
            self.assertEqual(synced_delta["direction"], "simd")
            self.assertEqual(synced_delta["parent_sha"], init_sha)

            # update-contract MUST fail after plan-round
            bad_upd = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "update-contract", "--run-dir", str(run_dir), "--direction", "lower", "--reason", "too late"],
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(bad_upd.returncode, 0)

            # 3. Short SHA passed to record-attempt is normalized to 40-char SHA & promotes accepted_base_dir
            slots = lease_manager.prepare_worktree_slots(repo, run_dir, init_sha, slots=2)
            s0, s1 = Path(slots[0]["path"]), Path(slots[1]["path"])
            (s0 / "metric.txt").write_text("110.0\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(s0), "add", "metric.txt"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(s0), "commit", "-m", "teacher +10%"], check=True, capture_output=True)
            s0_full = subprocess.run(["git", "-C", str(s0), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
            t2_ok = s0 / ".evo_tier2_audit.json"
            t2_ok.write_text(json.dumps({"verdict": "pass"}), encoding="utf-8")
            t3_s0 = run_dir / "artifacts" / "r1_s0_t3.json"
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "verify_binding.py"), "--run-dir", str(run_dir), "--slot-dir", str(s0), "--tier2-json", str(t2_ok), "--pairs", "3", "--warmup", "0", "--out", str(t3_s0)],
                check=True, capture_output=True,
            )
            subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "record-attempt",
                    "--run-dir", str(run_dir), "--slot-id", "slot_0", "--outcome", "accepted",
                    "--tier2-json", str(t2_ok), "--tier3-json", str(t3_s0), "--candidate-sha", s0_full[:7],
                ],
                check=True, capture_output=True,
            )
            dec = json.loads(
                subprocess.run(
                    [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "decide-round", "--run-dir", str(run_dir)],
                    check=True, capture_output=True, text=True,
                ).stdout
            )
            self.assertEqual(dec["accepted_parent_sha"], s0_full)
            self.assertEqual(dec["accepted_base_dir"], str(s0.resolve()))

            # 4. Outer loop: verify-card then promote-student directly (s1 beats s0 with +10% -> 121.0)
            clean_card = SKILL_DIR / "references" / "seed-cards" / "kunpeng-sve-accumulator-split-fp32.md"
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "issue-card", "--run-dir", str(run_dir), "--card", str(clean_card)],
                check=True, capture_output=True,
            )
            (s1 / "metric.txt").write_text("121.0\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(s1), "add", "metric.txt"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(s1), "commit", "-m", "student +21% over init, +10% over teacher"], check=True, capture_output=True)
            s1_full = subprocess.run(["git", "-C", str(s1), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
            t2_stu = s1 / ".evo_tier2_audit.json"
            t2_stu.write_text(json.dumps({"verdict": "pass"}), encoding="utf-8")
            t3_stu_vs_init = run_dir / "artifacts" / "r1_stu_init_t3.json"
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "verify_binding.py"), "--run-dir", str(run_dir), "--slot-dir", str(s1), "--tier2-json", str(t2_stu), "--pairs", "3", "--warmup", "0", "--out", str(t3_stu_vs_init)],
                check=True, capture_output=True,
            )
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "verify-card", "--run-dir", str(run_dir), "--student-tier2", str(t2_stu), "--student-evals", str(t3_stu_vs_init)],
                check=True, capture_output=True,
            )
            # Now run Tier-3 comparing superior student s1 directly against accepted_base_dir (s0)
            t3_stu_vs_acc = run_dir / "artifacts" / "r1_stu_vs_acc_t3.json"
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "verify_binding.py"), "--run-dir", str(run_dir), "--slot-dir", str(s1), "--tier2-json", str(t2_stu), "--pairs", "3", "--warmup", "0", "--out", str(t3_stu_vs_acc)],
                check=True, capture_output=True,
            )
            prom = json.loads(
                subprocess.run(
                    [
                        sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "promote-student",
                        "--run-dir", str(run_dir), "--slot-dir", str(s1), "--card-id", "kunpeng-sve-accumulator-split-fp32",
                        "--tier2-json", str(t2_stu), "--tier3-json", str(t3_stu_vs_acc),
                    ],
                    check=True, capture_output=True, text=True,
                ).stdout
            )
            self.assertTrue(prom["promoted"])
            self.assertEqual(prom["accepted_parent_sha"], s1_full)
            self.assertEqual(prom["accepted_base_dir"], str(s1.resolve()))
            self.assertGreater(prom["cumulative_gain_pct"], 20.0)

            # 5. Finish after a rejected Round 2 must NOT create a bogus round2_slot_0.patch
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "plan-round", "--run-dir", str(run_dir), "--direction", "other", "--hypothesis", "h2"],
                check=True, capture_output=True,
            )
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "record-attempt", "--run-dir", str(run_dir), "--slot-id", "r2_0", "--outcome", "static_refuted"],
                check=True, capture_output=True,
            )
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "decide-round", "--run-dir", str(run_dir)],
                check=True, capture_output=True,
            )
            fin = json.loads(
                subprocess.run(
                    [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "finish", "--run-dir", str(run_dir)],
                    check=True, capture_output=True, text=True,
                ).stdout
            )
            self.assertEqual(fin["accepted_parent_sha"], s1_full)
            self.assertFalse((run_dir / "artifacts" / "round2_r1_student_promoted.patch").exists())
            lease_manager.cleanup_worktree_slots(repo, run_dir)

    def test_pr721_review_security_and_binding_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            repo = tdir / "repo"
            _init_temp_git_repo(repo)
            (repo / "bench").write_text("#!/bin/sh\necho 'THROUGHPUT: 100'\n", encoding="utf-8")
            (repo / "metric.txt").write_text("100.0\n", encoding="utf-8")
            (repo / "run_qps.py").write_text(
                "print(f'THROUGHPUT: {open(\"metric.txt\").read().strip()}')\n", encoding="utf-8"
            )
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "add bench and qps"], check=True, capture_output=True)
            init_sha = subprocess.run(
                ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
            ).stdout.strip()

            # 1. (#69) Deleting a tracked protected script and replacing it with an untracked ELF MUST NOT be exempted!
            subprocess.run(["git", "-C", str(repo), "rm", "--cached", "bench"], check=True, capture_output=True)
            (repo / "bench").write_bytes(b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 32)
            gid = verify_binding.git_tree_identity(repo, init_sha)
            self.assertIn("bench", gid["tracked_changed"])
            self.assertIn("bench", gid["untracked_files"])
            fair_replaced = verify_binding.check_patch_fairness(
                gid["modified_files"],
                extra_protected_files={"bench"},
                untracked_files=gid["untracked_files"],
                worktree=repo,
                tracked_changed=gid["tracked_changed"],
            )
            self.assertFalse(fair_replaced["fair"], fair_replaced)
            self.assertIn("bench", fair_replaced["violated_files"])
            # Restore repo clean state
            subprocess.run(["git", "-C", str(repo), "reset", "--hard", init_sha], check=True, capture_output=True)

            # 2. (#73) Host-shared lease serializes two different runs targeting overlapping cores
            host_ldir = tdir / "host_leases"
            l1 = lease_manager.ExclusiveLease(tdir / "run_a" / "leases", host_lease_dir=host_ldir)
            l2 = lease_manager.ExclusiveLease(tdir / "run_b" / "leases", host_lease_dir=host_ldir)
            l1.acquire(owner="run_a", cores="0-1", stateful=True)
            try:
                with self.assertRaises(TimeoutError):
                    l2.acquire(owner="run_b", cores="1-2", timeout_sec=0.15)
                with self.assertRaises(TimeoutError):
                    l2.acquire(owner="run_b", cores="4", timeout_sec=0.15, stateful=True)
            finally:
                l1.release(owner="run_a")

            # 3. (#72 & #75) Stateful A->B->A rejects missing --baseline-snapshot AND restores A before sampling A1
            svc = tdir / "svc"
            svc.mkdir()
            cfg = svc / "svc.conf"
            cfg.write_text("mode=A\n", encoding="utf-8")
            (svc / "b.py").write_text(
                "v=50.0 if 'mode=B' in open('svc.conf').read() else 100.0\nprint(f'LATENCY: {v} ms')\n",
                encoding="utf-8",
            )
            snap_run = tdir / "snap_run"
            snap_rec = lease_manager.capture_state_snapshot(snap_run, "base", {"files": [str(cfg)]})
            snap_path = Path(snap_rec["snapshot_path"])
            with self.assertRaises(FileNotFoundError):
                verify_binding.run_stateful_aba_roundtrip(
                    f"{sys.executable} b.py", "true", svc, "printf 'mode=B\\n' > svc.conf", None,
                    tdir / "nonexistent_snap.json", 3, 0, "0", None, "lower", None, 10,
                )
            # Simulate Phase 2 Tier-2 leaving candidate B applied on disk BEFORE stateful A->B->A starts
            cfg.write_text("mode=B\n", encoding="utf-8")
            corr_s, ab_s, rb_s = verify_binding.run_stateful_aba_roundtrip(
                f"{sys.executable} b.py", "true", svc, "printf 'mode=B\\n' > svc.conf", None,
                snap_path, 3, 0, "0", None, "lower", None, 10,
            )
            self.assertTrue(corr_s["passed"])
            self.assertTrue(rb_s["drift_free"])
            self.assertAlmostEqual(ab_s["a1_baseline_mean"], 100_000_000.0, delta=1.0)
            self.assertAlmostEqual(ab_s["candidate_mean"], 50_000_000.0, delta=1.0)

            # 4. (#76, #77, #74, #68, #70) max_rounds=1 evolve-rsi: dirty worktree blocked, inner_explore rejected in verify-card,
            #    tampered frozen card blocked, promote-student rejects old-parent & contract-override t3, and succeeds in AUTO_CLOSEOUT!
            run_dir = tdir / "rsi_run"
            subprocess.run(
                [
                    sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "init",
                    "--project", str(repo), "--run-dir", str(run_dir), "--mode", "evolve-rsi",
                    "--target-symbol", "secret_kernel_alpha_reduce",
                    "--test-cmd", f"{sys.executable} tests/test_runner.py",
                    "--bench-cmd", f"{sys.executable} run_qps.py",
                    "--direction", "higher", "--min-gain-pct", "5.0", "--max-rounds", "1",
                ],
                check=True, capture_output=True,
            )
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "register-baseline", "--run-dir", str(run_dir), "--metric", "100.0", "--cv-pct", "0.2"],
                check=True, capture_output=True,
            )
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "plan-round", "--run-dir", str(run_dir), "--direction", "simd", "--hypothesis", "h1"],
                check=True, capture_output=True,
            )
            slots = lease_manager.prepare_worktree_slots(repo, run_dir, init_sha, slots=3)
            s_dirty, s_teacher, s_student = Path(slots[0]["path"]), Path(slots[1]["path"]), Path(slots[2]["path"])
            t2_ok = tdir / "t2_ok.json"
            t2_ok.write_text(json.dumps({"verdict": "pass"}), encoding="utf-8")

            # (#76) Uncommitted edits in s_dirty MUST be downgraded to invalid in record-attempt
            (s_dirty / "metric.txt").write_text("120.0\n", encoding="utf-8")
            t3_dirty = run_dir / "artifacts" / "t3_dirty.json"
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "verify_binding.py"), "--run-dir", str(run_dir), "--slot-dir", str(s_dirty), "--tier2-json", str(t2_ok), "--pairs", "3", "--warmup", "0", "--out", str(t3_dirty)],
                check=True, capture_output=True,
            )
            rec_dirty = json.loads(
                subprocess.run(
                    [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "record-attempt", "--run-dir", str(run_dir), "--slot-id", "s_dirty", "--outcome", "accepted", "--tier2-json", str(t2_ok), "--tier3-json", str(t3_dirty)],
                    check=True, capture_output=True, text=True,
                ).stdout
            )
            self.assertEqual(rec_dirty["stage_outcome"], "invalid")

            # Committed teacher win (+15%)
            (s_teacher / "metric.txt").write_text("115.0\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(s_teacher), "add", "metric.txt"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(s_teacher), "commit", "-m", "teacher +15%"], check=True, capture_output=True)
            t3_teacher = run_dir / "artifacts" / "t3_teacher.json"
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "verify_binding.py"), "--run-dir", str(run_dir), "--slot-dir", str(s_teacher), "--tier2-json", str(t2_ok), "--pairs", "3", "--warmup", "0", "--out", str(t3_teacher)],
                check=True, capture_output=True,
            )
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "record-attempt", "--run-dir", str(run_dir), "--slot-id", "s_teacher", "--outcome", "accepted", "--tier2-json", str(t2_ok), "--tier3-json", str(t3_teacher)],
                check=True, capture_output=True,
            )
            subprocess.run([sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "decide-round", "--run-dir", str(run_dir)], check=True, capture_output=True)

            clean_card = SKILL_DIR / "references" / "seed-cards" / "kunpeng-sve-accumulator-split-fp32.md"
            iss = json.loads(
                subprocess.run(
                    [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "issue-card", "--run-dir", str(run_dir), "--card", str(clean_card)],
                    check=True, capture_output=True, text=True,
                ).stdout
            )
            # (#77) verify-card MUST reject inner_explore t3 report!
            ver_wrong_role = json.loads(
                subprocess.run(
                    [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "verify-card", "--run-dir", str(run_dir), "--student-tier2", str(t2_ok), "--student-evals", str(t3_teacher)],
                    check=True, capture_output=True, text=True,
                ).stdout
            )
            self.assertEqual(ver_wrong_role["card_verdict"], "needs_repair_or_split")

            # Re-issue card, tamper frozen_path -> (#74) verify-card MUST fail-closed on modified frozen card!
            iss2 = json.loads(
                subprocess.run(
                    [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "issue-card", "--run-dir", str(run_dir), "--card", str(clean_card)],
                    check=True, capture_output=True, text=True,
                ).stdout
            )
            (s_student / "metric.txt").write_text("140.0\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(s_student), "add", "metric.txt"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(s_student), "commit", "-m", "student +40%"], check=True, capture_output=True)
            t3_stu_init = run_dir / "artifacts" / "t3_stu_init.json"
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "verify_binding.py"), "--run-dir", str(run_dir), "--slot-dir", str(s_student), "--tier2-json", str(t2_ok), "--pairs", "3", "--warmup", "0", "--out", str(t3_stu_init)],
                check=True, capture_output=True,
            )
            orig_frozen = Path(iss2["frozen_path"]).read_bytes()
            Path(iss2["frozen_path"]).write_bytes(orig_frozen + b"\n// tampered secret\n")
            ver_tampered = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "verify-card", "--run-dir", str(run_dir), "--student-tier2", str(t2_ok), "--student-evals", str(t3_stu_init)],
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(ver_tampered.returncode, 0)
            self.assertIn("modified after issuance", ver_tampered.stderr)

            # Restore authentic frozen bytes -> verify-card promotes and enters AUTO_CLOSEOUT (max_rounds=1)
            Path(iss2["frozen_path"]).write_bytes(orig_frozen)
            ver_ok = json.loads(
                subprocess.run(
                    [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "verify-card", "--run-dir", str(run_dir), "--student-tier2", str(t2_ok), "--student-evals", str(t3_stu_init)],
                    check=True, capture_output=True, text=True,
                ).stdout
            )
            self.assertEqual(ver_ok["card_verdict"], "promoted")
            self.assertEqual(ver_ok["next_state"], "AUTO_CLOSEOUT")

            # (#68A) promote-student MUST reject old-parent t3_stu_init (parent_sha != accepted_parent_sha)!
            prom_old = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "promote-student", "--run-dir", str(run_dir), "--slot-dir", str(s_student), "--tier2-json", str(t2_ok), "--tier3-json", str(t3_stu_init)],
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(prom_old.returncode, 0)

            # (#68B) promote-student MUST reject contract-override t3 (matches_ledger_contract=False)!
            t3_override = run_dir / "artifacts" / "t3_override.json"
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "verify_binding.py"), "--run-dir", str(run_dir), "--slot-dir", str(s_student), "--role", "inner_explore", "--test-cmd", "true", "--tier2-json", str(t2_ok), "--pairs", "3", "--warmup", "0", "--out", str(t3_override)],
                check=True, capture_output=True,
            )
            prom_ov = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "promote-student", "--run-dir", str(run_dir), "--slot-dir", str(s_student), "--tier2-json", str(t2_ok), "--tier3-json", str(t3_override)],
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(prom_ov.returncode, 0)

            # (#70) Valid Tier-3 against accepted_base_dir (s_teacher) succeeds even in AUTO_CLOSEOUT!
            t3_vs_acc = run_dir / "artifacts" / "t3_vs_acc.json"
            subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "verify_binding.py"), "--run-dir", str(run_dir), "--slot-dir", str(s_student), "--tier2-json", str(t2_ok), "--pairs", "3", "--warmup", "0", "--out", str(t3_vs_acc)],
                check=True, capture_output=True,
            )
            prom_ok = json.loads(
                subprocess.run(
                    [sys.executable, str(SCRIPTS_DIR / "evo_ctl.py"), "promote-student", "--run-dir", str(run_dir), "--slot-dir", str(s_student), "--tier2-json", str(t2_ok), "--tier3-json", str(t3_vs_acc)],
                    check=True, capture_output=True, text=True,
                ).stdout
            )
            self.assertTrue(prom_ok["promoted"])
            self.assertEqual(prom_ok["state"], "AUTO_CLOSEOUT")
            lease_manager.cleanup_worktree_slots(repo, run_dir)


if __name__ == "__main__":
    unittest.main()
