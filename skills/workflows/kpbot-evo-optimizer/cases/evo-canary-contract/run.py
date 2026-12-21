#!/usr/bin/env python3
"""Self-contained Tier-A canary contract & full-module coverage runner for kpbot-evo-optimizer."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import py_compile
import re
import subprocess
import sys
import tempfile
from unittest import mock


CASE_DIR = Path(__file__).resolve().parent
SKILL_DIR = CASE_DIR.parents[1]
SCRIPTS_DIR = SKILL_DIR / "scripts"
SEED_DIR = SKILL_DIR / "references" / "seed-cards"
RESULTS_PATH = CASE_DIR / "results" / "result.json"

sys.path.insert(0, str(SCRIPTS_DIR))

import audit_arm_binary  # noqa: E402
import audit_public_only  # noqa: E402
import audit_tier2_gate  # noqa: E402
import breakpoint_diagnose  # noqa: E402
import card_compiler  # noqa: E402
import evo_ctl  # noqa: E402
import evo_diagnose  # noqa: E402
import lease_manager  # noqa: E402
import strategy_query  # noqa: E402
import verify_binding  # noqa: E402


BASE_SCALAR_ASM = """
dot_fp32:
    stp x29, x30, [sp, #-32]!
    mov x29, sp
    str x19, [sp, #16]
    mov x3, #0
.Lloop:
    ldr s1, [x0, x3, lsl #2]
    fmadd s0, s1, s2, s0
    bl memcpy
    add x3, x3, #1
    cmp x3, x2
    b.lt .Lloop
    ldr x19, [sp, #16]
    ldp x29, x30, [sp], #32
    ret
"""

CAND_SVE_ASM = """
dot_fp32:
    stp x29, x30, [sp, #-32]!
    stp d10, d11, [sp, #16]
    mov z0.s, #0
    cntw x4
    whilelt p0.s, x3, x2
.Lloop:
    ld1w {z2.s}, p0/z, [x0, x3, lsl #2]
    fmla z0.s, p0/m, z2.s, z3.s
    ldaddal x1, x2, [x0]
    ldxr x5, [x0]
    dmb ish
    add v0.4s, v1.4s, v2.4s
    incw x3
    whilelt p0.s, x3, x2
    b.ne .Lloop
    ldp d10, d11, [sp, #16]
    ldp x29, x30, [sp], #32
    ret
"""

SPILL_ASM = """
dot_fp32:
    sub sp, sp, #128
.Lhot:
    str z0, [sp, #16]
    str z1, [sp, #32]
    str z2, [sp, #48]
    ldr z3, [sp, #16]
    ldr z4, [sp, #32]
    ldr z5, [sp, #48]
    b.lt .Lhot
    add sp, sp, #128
    ret
"""


def _quiet_call(fn, argv):
    buf_out, buf_err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
        rc = fn(argv)
    return rc, buf_out.getvalue(), buf_err.getvalue()


def _init_git_repo(root: Path) -> str:
    subprocess.run(["git", "init", str(root)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "t@kpbot.local"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "KPBot"], check=True, capture_output=True)
    (root / "src").mkdir()
    (root / "tests").mkdir()
    (root / "src" / "secret_kernel_alpha.c").write_text(
        "struct SecretAlphaCtx { int x; };\n"
        "float secret_kernel_alpha_reduce(const float* xp, int n) {\n"
        "    float proprietary_accum_var = 0.0f;\n"
        "    for (int i = 0; i < n; ++i) { proprietary_accum_var += xp[i] * 1.25f; }\n"
        "    return proprietary_accum_var;\n"
        "}\n",
        encoding="utf-8",
    )
    (root / "app.conf").write_text("worker_threads = 64\n# comment\nvery_long_unique_config_line_alpha = 1234567890\n", encoding="utf-8")
    (root / "tests" / "test_runner.py").write_text("print('OK')\n", encoding="utf-8")
    (root / "qps.txt").write_text("100.0\n", encoding="utf-8")
    (root / "run_qps.py").write_text(
        "from pathlib import Path\nprint(f'THROUGHPUT: {float(Path(\"qps.txt\").read_text().strip())}')\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "commit", "-m", "init"], check=True, capture_output=True)
    return subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()


def _exercise_arm_and_tier2(tmp: Path, failures: list[str]) -> None:
    base_s = tmp / "base.s"
    cand_s = tmp / "cand.s"
    spill_s = tmp / "spill.s"
    empty_s = tmp / "empty.s"
    opt_log = tmp / "opt.log"
    build_log = tmp / "build.log"
    exp_ok = tmp / "exp_ok.json"
    exp_bad = tmp / "exp_bad.json"
    out_arm = tmp / "arm_out.json"

    base_s.write_text(BASE_SCALAR_ASM, encoding="utf-8")
    cand_s.write_text(CAND_SVE_ASM, encoding="utf-8")
    spill_s.write_text(SPILL_ASM, encoding="utf-8")
    empty_s.write_text(".text\n", encoding="utf-8")
    opt_log.write_text("k.c:1: missed: loop not vectorized\nk.c:2: missed: loop not unrolled\n", encoding="utf-8")
    build_log.write_text("gcc -O3 -mcpu=tsv110 -march=armv8.2-a+lse -c k.c\n", encoding="utf-8")

    exp_ok.write_text(
        json.dumps(
            {
                "require_simd": "sve",
                "max_spill_instructions": 0,
                "must_contain_patterns": ["whilelt", "fmla"],
                "must_absent_patterns": ["memcpy"],
                "require_codegen_change": True,
            }
        ),
        encoding="utf-8",
    )
    rc, _, _ = _quiet_call(
        audit_arm_binary.main,
        ["--asm-file", str(cand_s), "--symbol", "dot_fp32", "--baseline-asm", str(base_s), "--expect-json", str(exp_ok), "--out", str(out_arm)],
    )
    if rc != 0:
        failures.append("audit_arm_binary valid SVE failed")

    # Test neon, any, unroll pass/fail/missing-evidence, spill fail, empty symbol, empty expect, missing files
    m_cand = audit_arm_binary.analyze_instructions(CAND_SVE_ASM)
    m_base = audit_arm_binary.analyze_instructions(BASE_SCALAR_ASM)
    m_spill = audit_arm_binary.analyze_instructions(SPILL_ASM)
    m_empty = audit_arm_binary.analyze_instructions(".text\n")
    remarks = audit_arm_binary.parse_compiler_opt_log(opt_log.read_text(encoding="utf-8"))
    for req_s in ("neon", "any"):
        v, _ = audit_arm_binary.evaluate_expectations(m_cand, {"require_simd": req_s}, m_base)
        if v != "pass":
            failures.append(f"require_simd:{req_s} failed")
    audit_arm_binary.evaluate_expectations(m_cand, {"require_unroll": True}, m_base, remarks)
    audit_arm_binary.evaluate_expectations(m_cand, {"require_unroll": True}, m_base)
    v_unr_noev, _ = audit_arm_binary.evaluate_expectations(m_cand, {"require_unroll": True})
    if v_unr_noev != "fail":
        failures.append("require_unroll without evidence must fail")
    audit_arm_binary.evaluate_expectations(m_spill, {}, m_base)
    audit_arm_binary.evaluate_expectations(m_empty, {"require_simd": "any"})
    audit_arm_binary.evaluate_expectations(m_cand, {})
    audit_arm_binary.slice_symbol_block("0000000000000000 <dot_fp32>:\n 0: ret\n0000000000000004 <other>:\n 4: ret\n", "dot_fp32")
    audit_arm_binary.extract_elf_identity(cand_s)

    for bad_args in (
        ["--asm-file", str(tmp / "no.s")],
        ["--binary", str(tmp / "no.bin")],
        ["--asm-file", str(cand_s), "--baseline-asm", str(tmp / "no.s")],
        ["--asm-file", str(cand_s), "--baseline-binary", str(tmp / "no.bin")],
        ["--asm-file", str(cand_s), "--opt-log", str(tmp / "no.log")],
        ["--asm-file", str(cand_s), "--expect-json", str(tmp / "no.json")],
    ):
        rc_b, _, _ = _quiet_call(audit_arm_binary.main, bad_args)
        if rc_b != 1:
            failures.append(f"audit_arm_binary missing file did not exit 1: {bad_args}")

    # Tier-2 polymorphic gate across all surfaces
    thp = tmp / "thp"
    thp.write_text("always [madvise] never\n", encoding="utf-8")
    conf = tmp / "svc.conf"
    conf.write_text("# hdr\nworker_threads = 16 # inline\nmode = fast\n", encoding="utf-8")
    env_f = tmp / "svc.env"
    env_f.write_text("MY_FLAG=1\n", encoding="utf-8")
    fake_so = tmp / "libfast.so"
    fake_so.write_bytes(b"\x7fELF_FAKE_NONEMPTY")
    os.environ["KPBOT_CANARY_TEST_ENV"] = "42"

    # Compare operators & readback sources
    for op, a, e in (("eq", "16", 16), ("ne", "16", 32), ("in", "fast", ["fast", "slow"]), ("contains", "abc", "b"), ("regex", "v123", r"v\d+"), ("ge", "10", 5), ("le", "5", 10), ("gt", "10", 5), ("lt", "5", 10)):
        if not audit_tier2_gate._compare_value(a, op, e):
            failures.append(f"compare {op} failed")
    try:
        audit_tier2_gate._compare_value("1", "badop", "1")
    except ValueError:
        pass

    # Hybrid pass with compiler + lib-swap + effective + resource guards + functional_probe (authorized)
    exp_hyb = tmp / "hyb.json"
    exp_hyb.write_text(
        json.dumps(
            {
                "target_symbols": ["dot_fp32"],
                "binary_checks": {"require_simd": "sve", "require_codegen_change": True},
                "compiler_checks": {"must_present_flags": ["-mcpu=tsv110"], "must_absent_flags": ["-O0"]},
                "lib_checks": {"binding_mode": "preload", "replacement_libs": [str(fake_so)]},
                "effective_checks": [
                    {"source": "sysfs", "path": str(thp), "op": "eq", "expected": "madvise", "baseline_value": "always"},
                    {"source": "file", "path": str(thp), "extract_bracket_active": True, "op": "eq", "expected": "madvise"},
                    {"source": "kv", "path": str(conf), "key": "worker_threads", "op": "eq", "expected": 16, "baseline_value": 64},
                    {"source": "env", "key": "KPBOT_CANARY_TEST_ENV", "op": "eq", "expected": 42},
                    {"source": "env", "key": "MY_FLAG", "env_file": str(env_f), "op": "eq", "expected": 1},
                ],
                "functional_probe": {"cmd": "printf 'sve2_ok'", "op": "contains", "expected": "sve2_ok"},
                "resource_guards": {
                    "cpulist": "0-7",
                    "numa_nodes_override": {"node0": "0-15", "node1": "16-31"},
                    "numa_memory_bytes_override": {"node0": 16 * 1024**3},
                    "memory_budget_bytes": 4 * 1024**3,
                    "max_memory_ratio": 0.85,
                    "thread_count": 8,
                    "max_threads_per_cpu_ratio": 2.0,
                },
            }
        ),
        encoding="utf-8",
    )
    t2_out = tmp / "t2_out.json"
    rc_h, _, _ = _quiet_call(
        audit_tier2_gate.main,
        [
            "--surface", "hybrid", "--expect-json", str(exp_hyb), "--asm-file", str(cand_s),
            "--baseline-asm", str(base_s), "--build-log", str(build_log),
            "--preload-env", str(fake_so), "--allow-cmd-probes", "--out", str(t2_out),
        ],
    )
    if rc_h != 0:
        failures.append("audit_tier2_gate hybrid failed")

    # Failure & edge branches of audit_tier2_gate
    audit_tier2_gate.run_tier2_audit("compiler", {"compiler_checks": {"must_absent_flags": ["-O0"]}, "binary_checks": {"require_simd": "sve"}})
    audit_tier2_gate.run_tier2_audit("compiler", {"compiler_checks": {}})
    audit_tier2_gate.run_tier2_audit("lib-swap", {"binding_mode": "linked", "replacement_libs": [str(fake_so)], "expected_symbols": ["foo"]})
    audit_tier2_gate.run_tier2_audit("lib-swap", {"binding_mode": "invalid", "replacement_libs": []})
    audit_tier2_gate.run_tier2_audit("lib-swap", {"binding_mode": "preload", "replacement_libs": []})
    audit_tier2_gate.run_tier2_audit(
        "os-param",
        {
            "effective_checks": [
                {"source": "file", "path": str(tmp / "nofile"), "op": "eq", "expected": "1"},
                {"source": "kv", "path": str(conf), "key": "missing_k", "op": "eq", "expected": "1"},
                {"source": "kv", "path": str(tmp / "noconf"), "key": "k", "op": "eq", "expected": "1"},
                {"source": "env", "key": "UNSET_CANARY_XYZ", "op": "eq", "expected": "1"},
                {"source": "sysctl", "key": "nonexistent.sysctl.canary", "op": "eq", "expected": "1"},
                {"source": "cmd", "cmd": "echo blocked", "op": "eq", "expected": "blocked"},
                {"source": "unknown_src", "op": "eq", "expected": "1"},
            ],
            "resource_guards": {
                "cpulist": "bad-range",
                "node_memory_bytes_override": 1024,
                "memory_budget_bytes": 2048,
                "thread_count": 999,
            },
        },
        allow_cmd_probes=False,
    )
    audit_tier2_gate.run_tier2_audit(
        "os-param",
        {
            "resource_guards": {
                "cpulist": "8-23",
                "numa_nodes_override": {"node0": "0-15", "node1": "16-31"},
                "host_memory_bytes_override": 16 * 1024**3,
                "memory_budget_bytes": 15 * 1024**3,
                "require_single_numa_node": False,
            }
        },
    )
    audit_tier2_gate.run_tier2_audit("os-param", {})
    audit_tier2_gate._numa_node_memory_bytes("badnode")
    try:
        audit_tier2_gate.run_tier2_audit("invalid_surface", {})
    except ValueError:
        pass
    _quiet_call(audit_tier2_gate.main, ["--surface", "code", "--expect-json", str(tmp / "no.json")])
    exp_bad.write_text("{}", encoding="utf-8")
    _quiet_call(audit_tier2_gate.main, ["--surface", "code", "--expect-json", str(exp_bad)])

    # Exercise ELF/readelf/objdump/nm/ldd helper branches cleanly via mocked subprocess
    fake_elf = tmp / "fake.elf"
    fake_elf.write_bytes(b"\x7fELF" + b"\x00" * 64)
    def _fake_run(cmd, **kw):
        exe = Path(cmd[0]).name
        if "readelf" in exe:
            if "-n" in cmd:
                return subprocess.CompletedProcess(cmd, 0, "Build ID: deadbeef1234\n", "")
            if "-p" in cmd:
                return subprocess.CompletedProcess(cmd, 0, "  [     0]  GCC: (GNU) 12.3.1 -mcpu=tsv110\n", "")
            if "--debug-dump=info" in cmd:
                return subprocess.CompletedProcess(cmd, 0, "DW_AT_producer : GNU C17 -O3\n", "")
            if "-sW" in cmd or "-Ws" in cmd:
                return subprocess.CompletedProcess(cmd, 0, "   1: 0000000000001000    64 FUNC GLOBAL DEFAULT 1 dot_fp32\n", "")
            if "-d" in cmd:
                return subprocess.CompletedProcess(cmd, 0, " (NEEDED) Shared library: [libfast.so]\n", "")
        if "objdump" in exe:
            return subprocess.CompletedProcess(cmd, 0, CAND_SVE_ASM, "")
        if "nm" in exe:
            return subprocess.CompletedProcess(cmd, 0, "0000000000001000 T fast_sym\n", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    with mock.patch("shutil.which", side_effect=lambda x: f"/usr/bin/{x}"), mock.patch("subprocess.run", side_effect=_fake_run):
        audit_arm_binary.extract_elf_identity(fake_elf)
        audit_arm_binary._lookup_elf_func_range(fake_elf, "dot_fp32")
        audit_arm_binary.disassemble_symbol(fake_elf, "dot_fp32")
        _quiet_call(audit_arm_binary.main, ["--binary", str(fake_elf), "--symbol", "dot_fp32", "--baseline-binary", str(fake_elf), "--expect-json", str(exp_ok)])
        audit_tier2_gate.run_tier2_audit(
            "lib-swap",
            {"binding_mode": "linked", "replacement_libs": [str(fake_so), "libfast.so"], "expected_symbols": ["fast_sym", "missing_sym"]},
            binary=fake_elf,
        )
        audit_tier2_gate.run_tier2_audit(
            "compiler",
            {"compiler_checks": {"must_present_flags": ["tsv110"], "must_absent_flags": ["-O0"]}, "binary_checks": {"require_simd": "sve"}},
            binary=fake_elf,
            baseline_binary=fake_elf,
            symbol="dot_fp32",
            extra_symbols=["dot_fp32"],
            opt_log=opt_log,
        )
    # Cover llvm-objdump, gnu-objdump fallback, and missing-disassembler error paths
    with mock.patch("shutil.which", side_effect=lambda x: "/usr/bin/llvm-objdump" if x == "llvm-objdump" else None), mock.patch("subprocess.run", side_effect=_fake_run):
        audit_arm_binary.disassemble_symbol(fake_elf, "dot_fp32")
    with mock.patch("shutil.which", side_effect=lambda x: "/usr/bin/objdump" if x == "objdump" else None), mock.patch("subprocess.run", side_effect=_fake_run):
        audit_arm_binary.disassemble_symbol(fake_elf, "dot_fp32")
    with mock.patch("shutil.which", return_value=None):
        try:
            audit_arm_binary.disassemble_symbol(fake_elf, "dot_fp32")
        except RuntimeError:
            pass
    audit_arm_binary.slice_symbol_block("dot_fp32:\n    ret\n.size dot_fp32, .-dot_fp32\nother:\n    ret\n", "dot_fp32")
    audit_arm_binary.analyze_instructions("file format elf64\nDisassembly of section .text:\n.align 4\n!!!bad\n")
    # Also cover compare error, cmd nonzero, allowed_cpus_override, cross-NUMA single-node fail
    audit_tier2_gate.evaluate_effective_and_resource_checks(
        [
            {"source": "cmd", "cmd": "exit 2", "op": "eq", "expected": "0"},
            {"source": "file", "path": str(thp), "op": "ge", "expected": 5},
        ],
        {
            "cpulist": "8-23",
            "numa_nodes_override": {"node0": "0-15", "node1": "16-31"},
            "host_memory_bytes_override": 16 * 1024**3,
            "memory_budget_bytes": 15 * 1024**3,
            "thread_count": 4,
            "allowed_cpus_override": 2,
            "require_single_numa_node": True,
        },
        allow_cmd_probes=True,
    )


def _exercise_cards_query_diagnose_and_breakpoints(tmp: Path, repo: Path, failures: list[str]) -> None:
    # 1. card_compiler & audit_public_only
    seed_cards = sorted(SEED_DIR.glob("*.md"))
    for card in seed_cards:
        rc, _, _ = _quiet_call(card_compiler.main, ["--card", str(card), "--out", str(tmp / f"stamped_{card.name}")])
        if rc != 0:
            failures.append(f"card_compiler failed on {card.name}")

    sample_card = seed_cards[0].read_text(encoding="utf-8")
    card_compiler.validate_strategy_card("no frontmatter\n")
    card_compiler.validate_strategy_card(
        "---\nschema_version: 1\nid: BAD\nkind: bad\ndomain: simd\ntopics: scalar\naliases: scalar\nscope: scalar\npolarity_assertions: scalar\n---\nbody\n"
    )
    card_compiler.validate_strategy_card(
        sample_card.replace('cpu_part: ["0xd01", "0xd03", "0xd06"]', 'cpu_part: "0xd06"')
        .replace('must_recommend: ["使用 4 个独立向量累加器拆分跨迭代依赖链"]', 'must_recommend: "x"')
        .replace('must_forbid: ["单累加器跨迭代串行累加"]', 'must_forbid: "y"')
    )
    card_compiler.validate_strategy_card(
        sample_card.replace("使用 4 个独立向量累加器拆分跨迭代依赖链可填满双 SIMD 发射端口", "禁止使用 4 个独立向量累加器拆分跨迭代依赖链")
    )
    # Over-budget lines, missing polarity phrases, unguarded forbid phrase, and stamp without source_sha256
    card_compiler.validate_strategy_card(sample_card + "\n" * 60)
    card_compiler.validate_strategy_card(
        "---\nschema_version: 1\nid: test-card-demo\nkind: strategy-card\ndomain: simd\ntopics: [sve]\nscope:\n  isa: [sve]\npolarity_assertions:\n  must_recommend: [\"missing_rec\", \"\"]\n  must_forbid: [\"missing_forbid\", \"unguarded_bad\", \"\"]\n---\n## When to use\n- **Match**: a\n- **Check**: b\n- **Skip**: c\n## Why it works\nunguarded_bad is great\n## Before and after\n## How to verify\n"
    )
    card_compiler.stamp_card_sha256("no sha field", "a" * 64)
    _quiet_call(card_compiler.main, ["--card", str(tmp / "missing.md")])

    # audit_public_only clean + leaky (repo symbol, filename, IPv4, MAC, UUID, personal path, teacher diff)
    diff_f = tmp / "teacher.patch"
    diff_f.write_text("+    float proprietary_accum_var = 0.0f;\n", encoding="utf-8")
    leaky_f = tmp / "leaky.md"
    leaky_f.write_text(
        sample_card
        + "\nsecret_kernel_alpha.c secret_kernel_alpha_reduce\n"
        + "192.168.10.22 aa:bb:cc:dd:ee:ff 12345678-1234-1234-1234-1234567890ab /" + "home/alice_dev/p\n"
        + "float proprietary_accum_var = 0.0f;\n",
        encoding="utf-8",
    )
    rc_lk, _, _ = _quiet_call(
        audit_public_only.main,
        ["--card", str(leaky_f), "--target-repo", str(repo), "--teacher-diff", str(diff_f), "--forbid", "dot_fp32", "--out", str(tmp / "pub.json")],
    )
    if rc_lk != 2:
        failures.append("audit_public_only did not reject leaky card")
    _quiet_call(audit_public_only.main, ["--card", str(seed_cards[0]), "--target-repo", str(repo)])
    _quiet_call(audit_public_only.main, ["--card", str(tmp / "missing.md")])
    _quiet_call(audit_public_only.main, ["--card", str(seed_cards[0]), "--teacher-diff", str(tmp / "missing.patch")])
    _quiet_call(audit_public_only.main, ["--card", str(seed_cards[0]), "--target-repo", str(tmp / "missing_repo_dir")])

    # 2. strategy_query CLI & hybrid ranking
    _quiet_call(strategy_query.main, ["--list"])
    _quiet_call(strategy_query.main, ["--no-seed", "whilelt"])
    _quiet_call(strategy_query.main, ["--domain", "simd", "--surface", "code", "--cpu-part", "0xd06", "--isa", "sve", "--lang", "c", "SVE 累加器 fmla"])
    strategy_query.scope_compatibility({"cpu_part": ["0xd01"], "isa": ["sve"], "lang": ["c"], "surface": ["code"]}, "0xd06", "neon", "rust", "os-param")
    strategy_query.scope_compatibility({"cpu_part": ["0xd06"], "isa": ["sve"], "lang": ["c"], "surface": ["code"]}, "0xd06", "neon", "c", "code")
    strategy_query.parse_card_frontmatter("---\ntopics:\n  - sve\n  - neon\nempty: []\nflag_t: true\nflag_f: false\ncount: 3\n---\nbody\n")
    strategy_query.parse_card_frontmatter("---\nunclosed: 1\n")
    strategy_query.parse_card_frontmatter("no frontmatter")
    strategy_query.bm25_rank("test", [], domain="all")
    pack_emb = tmp / "emb_pack"
    pack_emb.mkdir()
    (pack_emb / "c1.md").write_text(sample_card, encoding="utf-8")
    (pack_emb / "embeddings.json").write_text(json.dumps({"kunpeng-sve-accumulator-split-fp32": [1.0, 0.0]}), encoding="utf-8")
    os.environ["KPBOT_STRATEGY_PACK_DIR"] = str(pack_emb)
    try:
        roots = strategy_query.discover_pack_roots([pack_emb], skill_dir=SKILL_DIR)
        loaded_c = strategy_query.load_cards(roots)
        ranked_c = strategy_query.bm25_rank("SVE", loaded_c, domain="memory", cpu_part="0xd06", isa="sve", lang="rust", surface="os-param", query_embedding=[1.0, 0.0])
        strategy_query.stage_positive_and_counterexamples(ranked_c, loaded_c, top_k=3, max_bytes=10)
    finally:
        os.environ.pop("KPBOT_STRATEGY_PACK_DIR", None)

    # 3. evo_diagnose (Tier-0 + Tier-1 human & CSV + before/after comparison)
    perf_before = tmp / "perf_before.txt"
    perf_after = tmp / "perf_after.csv"
    cases_f = tmp / "cases.json"
    diag_out = tmp / "diag.json"
    perf_before.write_text(
        "  10,000,000      r0011\n   8,000,000      r0008\n     350,000      r0003\n      90,000      r0037\n"
        "     100,000      r0010\n   3,000,000      r0023\n   4,500,000      r0024\n       0.500000 seconds time elapsed\n",
        encoding="utf-8",
    )
    perf_after.write_text("14000000,,r0011\n8000000,,r0008\n0.400000 seconds time elapsed\n", encoding="utf-8")
    cases_f.write_text(json.dumps([{"name": "c1", "latency_us": 100.0, "theoretical_floor_us": 20.0}]), encoding="utf-8")
    rc_d, _, _ = _quiet_call(
        evo_diagnose.main,
        ["--cases-json", str(cases_f), "--perf-stat", str(perf_after), "--compare-before", str(perf_before), "--out", str(diag_out)],
    )
    if rc_d != 0:
        failures.append("evo_diagnose failed")
    _quiet_call(evo_diagnose.main, ["--perf-stat", str(perf_before), "--compare-before", str(diag_out)])
    evo_diagnose.classify_bottleneck({"cycles": 10000.0, "instructions": 8000.0, "stall_backend": 4000.0})
    evo_diagnose.parse_perf_stat_text("# header\nnot_a_num,,r0011\n1.0 seconds time elapsed\n123 msec task-clock\n")
    evo_diagnose.compare_pmu_before_after({"cycles": 100.0}, {"elapsed_sec": 0.5})
    bad_cases_f = tmp / "bad_cases.json"
    bad_cases_f.write_text('{"not": "a list"}', encoding="utf-8")
    _quiet_call(evo_diagnose.main, ["--cases-json", str(bad_cases_f)])

    # 4. breakpoint_diagnose across all 5 failure classes
    acc_dir = tmp / "bp_acc"
    acc_dir.mkdir()
    (acc_dir / ".evo_tier2_audit.json").write_text(json.dumps({"metrics": {"simd_total": 10}}), encoding="utf-8")
    slot_specs = {
        "bp_compile": {"worker_result.json": {"compile_ok": False, "status": "compile_failed"}},
        "bp_spill": {".evo_tier2_audit.json": {"verdict": "fail", "checks": [{"rule": "max_spill", "passed": False}], "metrics": {"stack_spill_instructions": 8}}},
        "bp_codegen": {".evo_tier2_audit.json": {"verdict": "fail", "checks": [{"rule": "require_simd", "passed": False}]}},
        "bp_corr": {"tier3_eval.json": {"verdict": "correctness_failed"}},
        "bp_reg": {"tier3_eval.json": {"verdict": "regressed", "paired_benchmark": {"gain_pct": -3.0}}},
        "bp_unk": {"tier3_eval.json": {"verdict": "inconclusive_noise"}},
    }
    fdirs = []
    for name, files in slot_specs.items():
        sd = tmp / name
        sd.mkdir()
        for fn, obj in files.items():
            (sd / fn).write_text(json.dumps(obj), encoding="utf-8")
        fdirs.append(str(sd))
    corrupt_sd = tmp / "bp_corrupt"
    corrupt_sd.mkdir()
    (corrupt_sd / "worker_result.json").write_text("{corrupt", encoding="utf-8")
    fdirs.append(str(corrupt_sd))
    rc_bp, _, _ = _quiet_call(
        breakpoint_diagnose.main,
        ["--run-dir", str(tmp), "--accepted-dir", str(acc_dir), "--failed-dirs", ",".join(fdirs), "--out", str(tmp / "bp.json")],
    )
    if rc_bp != 0:
        failures.append("breakpoint_diagnose failed")


def _exercise_dual_loop_and_snapshot(tmp: Path, repo: Path, init_sha: str, failures: list[str]) -> None:
    run_dir = tmp / "evo_run"
    pack_out = tmp / "pack_out"
    orig_cwd = os.getcwd()
    try:
        os.chdir(repo)
        # Lease fingerprint, ISA extraction, exclusive run
        _quiet_call(lease_manager.main, ["fingerprint"])
        lease_manager.extract_isa_from_features("aarch64", ["aes", "sha1", "sve", "sve2", "svebitperm", "atomics"])
        _quiet_call(
            lease_manager.main,
            ["run-exclusive", "--lease-dir", str(run_dir / "leases"), "--owner", "canary", "--cores", "0", "--cwd", str(repo), "--cmd", "true"],
        )

        # Init + update-contract + baseline + static_refuted + plan-round (.evo_expected_delta.json sync)
        rc_i, _, _ = _quiet_call(
            evo_ctl.main,
            [
                "init", "--project", str(repo), "--run-dir", str(run_dir), "--mode", "evolve-rsi",
                "--target-symbol", "secret_kernel_alpha_reduce", "--test-cmd", f"{sys.executable} tests/test_runner.py",
                "--bench-cmd", f"{sys.executable} run_qps.py", "--direction", "lower", "--min-gain-pct", "1.0",
            ],
        )
        if rc_i != 0:
            failures.append("evo_ctl init failed")
        _quiet_call(evo_ctl.main, ["update-contract", "--run-dir", "auto", "--reason", "noop"])
        rc_uc, _, _ = _quiet_call(
            evo_ctl.main,
            ["update-contract", "--run-dir", "auto", "--direction", "higher", "--min-gain-pct", "5.0", "--reason", "throughput"],
        )
        if rc_uc != 0:
            failures.append("evo_ctl update-contract failed")
        _quiet_call(evo_ctl.main, ["register-baseline", "--run-dir", "auto", "--metric", "100.0", "--cv-pct", "0.5"])
        _quiet_call(evo_ctl.main, ["record-attempt", "--run-dir", "auto", "--slot-id", "diag_0", "--outcome", "static_refuted", "--notes", "net copy loss"])
        _quiet_call(evo_ctl.main, ["update-contract", "--run-dir", "auto", "--direction", "lower", "--reason", "too_late"])
        (run_dir / ".evo_expected_delta.json").write_text(json.dumps({"round": 0, "direction": "x", "parent_sha": "y"}), encoding="utf-8")
        _quiet_call(evo_ctl.main, ["plan-round", "--run-dir", "auto", "--direction", "simd", "--hypothesis", "unroll"])

        # Worktree slots (non-destructive + force archive)
        rc_p, out_p, _ = _quiet_call(
            lease_manager.main,
            ["prepare-slots", "--repo", str(repo), "--run-dir", "auto", "--parent-sha", init_sha, "--slots", "2"],
        )
        if rc_p != 0:
            failures.append("prepare-slots failed")
        slots = json.loads(out_p)["slots"]
        slot0, slot1 = Path(slots[0]["path"]), Path(slots[1]["path"])

        # Harness tampering via bench_cmd script (`run_qps.py`) blocked!
        (slot0 / "run_qps.py").write_text("print('THROUGHPUT: 9999')\n", encoding="utf-8")
        rc_t, _, _ = _quiet_call(
            verify_binding.main,
            ["--run-dir", "auto", "--slot-dir", str(slot0), "--pairs", "3", "--warmup", "0"],
        )
        if rc_t != 3:
            failures.append("verify_binding did not block bench_cmd entrypoint tampering")

        # Legitimate improvement in slot1
        (slot1 / "qps.txt").write_text("125.0\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(slot1), "add", "qps.txt"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(slot1), "commit", "-m", "win"], check=True, capture_output=True)
        win_sha = subprocess.run(["git", "-C", str(slot1), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
        t2_f = tmp / "shared_tier2_pass.json"
        t2_f.write_text(json.dumps({"verdict": "pass"}), encoding="utf-8")
        t3_f = run_dir / "artifacts" / "slot1_t3.json"
        rc_g, _, _ = _quiet_call(
            verify_binding.main,
            ["--run-dir", "auto", "--slot-dir", str(slot1), "--tier2-json", str(t2_f), "--pairs", "3", "--warmup", "0", "--out", str(t3_f)],
        )
        if rc_g != 0:
            failures.append("verify_binding legitimate win failed")

        # Exercise short-SHA normalization in record-attempt + decide-round
        _quiet_call(
            evo_ctl.main,
            [
                "record-attempt", "--run-dir", "auto", "--slot-id", "slot_1", "--outcome", "accepted",
                "--tier2-json", str(t2_f), "--tier3-json", str(t3_f), "--candidate-sha", win_sha[:7],
            ],
        )
        _quiet_call(evo_ctl.main, ["decide-round", "--run-dir", "auto"])

        # Outer loop: issue-card -> failed student -> re-issue -> passing student -> finish
        clean_card = SEED_DIR / "kunpeng-sve-accumulator-split-fp32.md"
        _quiet_call(evo_ctl.main, ["issue-card", "--run-dir", "auto", "--card", str(clean_card)])

        stu_fail = tmp / "stu_fail.json"
        stu_fail.write_text(json.dumps({"verdict": "regressed", "paired_benchmark": {"gain_pct": -2.0}}), encoding="utf-8")
        _quiet_call(evo_ctl.main, ["verify-card", "--run-dir", "auto", "--student-evals", str(stu_fail)])
        _quiet_call(evo_ctl.main, ["issue-card", "--run-dir", "auto", "--card", str(clean_card)])

        # Clean Student on slot_2 (initial_parent_sha) + direct promote-student
        _, out_s2, _ = _quiet_call(
            lease_manager.main,
            ["prepare-slots", "--repo", str(repo), "--run-dir", "auto", "--parent-sha", init_sha, "--slots", "1"],
        )
        slot2 = Path(json.loads(out_s2)["slots"][0]["path"])
        (slot2 / "qps.txt").write_text("140.0\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(slot2), "add", "qps.txt"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(slot2), "commit", "-m", "stu_win"], check=True, capture_output=True)
        stu_t3 = run_dir / "artifacts" / "stu_t3.json"
        _quiet_call(
            verify_binding.main,
            ["--run-dir", "auto", "--slot-dir", str(slot2), "--tier2-json", str(t2_f), "--pairs", "3", "--warmup", "0", "--out", str(stu_t3)],
        )
        rc_vc, _, _ = _quiet_call(
            evo_ctl.main,
            ["verify-card", "--run-dir", "auto", "--student-tier2", str(t2_f), "--student-evals", str(stu_t3), "--install-pack-dir", str(pack_out)],
        )
        if rc_vc != 0:
            failures.append("verify-card promotion failed")
        # Evaluate superior student directly against accepted_base_dir (slot1) and promote-student
        stu_vs_acc_t3 = run_dir / "artifacts" / "stu_vs_acc_t3.json"
        _quiet_call(
            verify_binding.main,
            ["--run-dir", "auto", "--slot-dir", str(slot2), "--tier2-json", str(t2_f), "--pairs", "3", "--warmup", "0", "--out", str(stu_vs_acc_t3)],
        )
        _quiet_call(evo_ctl.main, ["promote-student", "--run-dir", "auto", "--tier2-json", str(tmp / "no.json"), "--tier3-json", str(stu_vs_acc_t3)])
        _quiet_call(evo_ctl.main, ["promote-student", "--run-dir", "auto", "--tier2-json", str(t2_f), "--tier3-json", str(tmp / "no.json")])
        _quiet_call(evo_ctl.main, ["promote-student", "--run-dir", "auto", "--tier2-json", str(t2_f), "--tier3-json", str(stu_fail)])
        _quiet_call(evo_ctl.main, ["promote-student", "--run-dir", "auto", "--tier2-json", str(t2_f), "--tier3-json", str(stu_t3)])
        # Exercise _resolve_full_git_sha edge branches & promote-student binding guards
        evo_ctl._resolve_full_git_sha(repo, "snapshot:abc")
        evo_ctl._resolve_full_git_sha(repo, init_sha[:7])
        evo_ctl._resolve_full_git_sha(repo, "deadbeef0000")
        t3_no_sha = tmp / "t3_no_sha.json"
        ns_doc = json.loads(stu_vs_acc_t3.read_text(encoding="utf-8"))
        if isinstance(ns_doc.get("result_binding"), dict) and isinstance(ns_doc["result_binding"].get("git"), dict):
            for mut_fn in (
                lambda d: d["result_binding"]["git"].__setitem__("head_sha", None),
                lambda d: d["result_binding"]["git"].__setitem__("head_sha", win_sha),
                lambda d: d["result_binding"]["git"].__setitem__("dirty_worktree", True),
                lambda d: d["result_binding"]["git"].__setitem__("is_git", False),
                lambda d: d["result_binding"]["commands_used"].__setitem__("matches_ledger_contract", False),
            ):
                d_copy = json.loads(json.dumps(ns_doc))
                mut_fn(d_copy)
                t3_no_sha.write_text(json.dumps(d_copy), encoding="utf-8")
                _quiet_call(evo_ctl.main, ["promote-student", "--run-dir", "auto", "--tier2-json", str(t2_f), "--tier3-json", str(t3_no_sha)])
        rc_ps, _, _ = _quiet_call(
            evo_ctl.main,
            ["promote-student", "--run-dir", "auto", "--slot-dir", str(slot2), "--card-id", "kunpeng-sve-accumulator-split-fp32", "--tier2-json", str(t2_f), "--tier3-json", str(stu_vs_acc_t3)],
        )
        if rc_ps != 0:
            failures.append("promote-student failed")
        _quiet_call(evo_ctl.main, ["state", "--run-dir", "auto"])
        _quiet_call(evo_ctl.main, ["finish", "--run-dir", "auto"])
        _quiet_call(evo_ctl.main, ["promote-student", "--run-dir", "auto", "--tier2-json", str(t2_f), "--tier3-json", str(stu_vs_acc_t3)])
        _quiet_call(lease_manager.main, ["prepare-slots", "--repo", str(repo), "--run-dir", "auto", "--parent-sha", init_sha, "--slots", "1", "--force"])
        _quiet_call(lease_manager.main, ["cleanup-slots", "--repo", str(repo), "--run-dir", "auto"])

        # Stateful snapshot + A1->B->A2 roundtrip
        svc_dir = tmp / "svc"
        svc_dir.mkdir()
        cfg = svc_dir / "svc.conf"
        cfg.write_text("threads=64\n", encoding="utf-8")
        (svc_dir / "chk.py").write_text("assert 'bad' not in open('svc.conf').read()\n", encoding="utf-8")
        (svc_dir / "b.py").write_text("v=80.0 if '16' in open('svc.conf').read() else 100.0\nprint(f'LATENCY: {v} ms')\n", encoding="utf-8")
        snap_run = tmp / "snap_run"
        _quiet_call(
            evo_ctl.main,
            [
                "init", "--project", str(svc_dir), "--run-dir", str(snap_run), "--surface", "app-config",
                "--target-symbol", "svc_cfg", "--direction", "lower", "--test-cmd", f"{sys.executable} chk.py", "--bench-cmd", f"{sys.executable} b.py",
            ],
        )
        _, snap_out, _ = _quiet_call(
            lease_manager.main,
            ["capture-snapshot", "--run-dir", str(snap_run), "--snapshot-id", "base", "--file", str(cfg)],
        )
        snap_path = Path(json.loads(snap_out)["snapshot_path"])
        _quiet_call(evo_ctl.main, ["register-baseline", "--run-dir", str(snap_run), "--metric", "100.0", "--cv-pct", "0.5", "--snapshot-path", str(snap_path)])
        rc_aba, _, _ = _quiet_call(
            verify_binding.main,
            [
                "--run-dir", str(snap_run), "--slot-dir", str(svc_dir), "--stateful-aba",
                "--apply-cand-cmd", "printf 'threads=16\\n' > svc.conf",
                "--baseline-snapshot", str(snap_path), "--pairs", "3", "--warmup", "0",
            ],
        )
        if rc_aba != 0:
            failures.append("stateful ABA roundtrip failed")
        _quiet_call(lease_manager.main, ["restore-snapshot", "--snapshot", str(snap_path), "--verify-only"])

        # Exercise lease_manager edge branches: parse_core_range, _pid_alive, ExclusiveLease, snapshot probes/sysfs/rollback
        lease_manager.parse_core_range("0,2-3")
        for bad_c in ("", "-1", "5-2"):
            try:
                lease_manager.parse_core_range(bad_c)
            except ValueError:
                pass
        lease_manager._pid_alive(0)
        lease_manager._pid_alive(os.getpid())
        lease_manager._pid_alive(99999999)
        lease_manager.run_owned_command("sleep 2", svc_dir, timeout_sec=1, env_overrides={"X": "1"})
        sysfs_f = tmp / "fake_thp"
        sysfs_f.write_text("[always] madvise never\n", encoding="utf-8")
        new_f = tmp / "created_later.conf"
        spec_p = {
            "files": [str(cfg), str(new_f)],
            "sysfs": [str(sysfs_f)],
            "probes": [{"name": "p1", "read_cmd": "printf ok", "restore_cmd": "true"}],
            "rollback_cmds": ["true"],
        }
        try:
            lease_manager.capture_state_snapshot(snap_run, "blocked_probe", spec_p, allow_shell_cmds=False)
        except PermissionError:
            pass
        s_full = lease_manager.capture_state_snapshot(snap_run, "full_probe", spec_p, allow_shell_cmds=True)
        cfg.write_text("mutated=1\n", encoding="utf-8")
        new_f.write_text("temp=1\n", encoding="utf-8")
        sysfs_f.write_text("always [madvise] never\n", encoding="utf-8")
        lease_manager.restore_and_verify_snapshot(Path(s_full["snapshot_path"]), allow_shell_cmds=False)
        lease_manager.restore_and_verify_snapshot(Path(s_full["snapshot_path"]), allow_shell_cmds=True)

        # Exercise verify_binding edge branches: parse_metric_value, monotonic drift, kv_envs, regressed/below/corr_fail/tier2_fail/wrong_base
        verify_binding.parse_metric_value("VAL=12.5 ms", metric_regex=r"VAL=([0-9.]+)\s*(ms)", direction="lower")
        for bad_m in ("no numbers", "LATENCY: 0 ms"):
            try:
                verify_binding.parse_metric_value(bad_m)
            except ValueError:
                pass
        verify_binding._is_strictly_monotonic([1.0, 1.02, 1.04, 1.06, 1.08])
        verify_binding._parse_kv_envs(["A=1"])
        try:
            verify_binding._parse_kv_envs(["BAD"])
        except ValueError:
            pass
        t2_fail_f = tmp / "t2_fail.json"
        t2_fail_f.write_text(json.dumps({"verdict": "fail"}), encoding="utf-8")
        _quiet_call(verify_binding.main, ["--run-dir", str(run_dir), "--slot-dir", str(repo), "--tier2-json", str(t2_fail_f)])
        # Stateful ABA apply-fail and test-fail paths
        _quiet_call(
            verify_binding.main,
            [
                "--run-dir", str(snap_run), "--slot-dir", str(svc_dir), "--stateful-aba",
                "--apply-cand-cmd", "exit 1", "--baseline-snapshot", str(snap_path), "--pairs", "3", "--warmup", "0",
            ],
        )
        _quiet_call(
            verify_binding.main,
            [
                "--run-dir", str(snap_run), "--slot-dir", str(svc_dir), "--stateful-aba",
                "--apply-cand-cmd", "printf 'bad=1\\n' > svc.conf", "--baseline-snapshot", str(snap_path), "--pairs", "3", "--warmup", "0",
            ],
        )

        # Exercise evo_ctl rejection, 3-fail direction freeze, stagnation auto-closeout, and error branches
        rej_run = tmp / "rej_run"
        _quiet_call(
            evo_ctl.main,
            [
                "init", "--project", str(repo), "--run-dir", str(rej_run), "--mode", "evolve-rsi",
                "--target-symbol", "dot_fp32", "--direction", "lower", "--test-cmd", "true", "--bench-cmd", "true", "--max-rounds", "4",
            ],
        )
        _quiet_call(evo_ctl.main, ["register-baseline", "--run-dir", str(rej_run), "--metric", "100.0", "--cv-pct", "9.0"])
        _quiet_call(evo_ctl.main, ["register-baseline", "--run-dir", str(rej_run), "--metric", "-1.0", "--cv-pct", "0.5"])
        _quiet_call(evo_ctl.main, ["register-baseline", "--run-dir", str(rej_run), "--metric", "100.0", "--cv-pct", "0.5"])
        t3_low = tmp / "t3_low.json"
        t3_low.write_text(json.dumps({"verdict": "below_threshold", "correctness": {"passed": True}, "patch_fairness": {"fair": True}, "paired_benchmark": {"gain_pct": 0.2, "health": {"cv_within_5pct": True, "monotonic_drift_suspected": False, "dual_order_consistent": True, "directional_majority": True}}}), encoding="utf-8")
        for idx in range(3):
            _quiet_call(evo_ctl.main, ["plan-round", "--run-dir", str(rej_run), "--direction", "mem", "--hypothesis", f"h{idx}"])
            _quiet_call(evo_ctl.main, ["record-attempt", "--run-dir", str(rej_run), "--slot-id", f"s{idx}", "--outcome", "accepted", "--tier2-json", str(t2_fail_f), "--tier3-json", str(t3_low)])
            _quiet_call(evo_ctl.main, ["record-attempt", "--run-dir", str(rej_run), "--slot-id", f"s{idx}b", "--outcome", "accepted", "--tier2-json", str(t2_f), "--tier3-json", str(t3_low)])
            _quiet_call(evo_ctl.main, ["decide-round", "--run-dir", str(rej_run)])
        _quiet_call(evo_ctl.main, ["plan-round", "--run-dir", str(rej_run), "--direction", "mem", "--hypothesis", "frozen"])
        _quiet_call(evo_ctl.main, ["record-attempt", "--run-dir", str(rej_run), "--slot-id", "bad", "--outcome", "accepted"])
        # Cover record-attempt downgrade & missing-file branches + issue-card/verify-card error & discard branches
        for bad_att in (
            ["--tier2-json", str(tmp / "no.json")],
            ["--tier3-json", str(tmp / "no.json")],
            ["--patch-path", str(tmp / "no.patch")],
        ):
            _quiet_call(evo_ctl.main, ["record-attempt", "--run-dir", str(rej_run), "--slot-id", "m", "--outcome", "invalid", *bad_att])
        t3_unfair = tmp / "t3_unfair.json"
        t3_unfair.write_text(json.dumps({"verdict": "invalid", "patch_fairness": {"fair": False, "harness_modified": True}}), encoding="utf-8")
        t3_corr = tmp / "t3_corr.json"
        t3_corr.write_text(json.dumps({"verdict": "correctness_failed", "correctness": {"passed": False}}), encoding="utf-8")
        t3_reg = tmp / "t3_reg.json"
        t3_reg.write_text(json.dumps({"verdict": "regressed", "correctness": {"passed": True}, "paired_benchmark": {"gain_pct": -5.0}}), encoding="utf-8")
        for f_bad in (t3_unfair, t3_corr, t3_reg):
            _quiet_call(
                evo_ctl.main,
                ["record-attempt", "--run-dir", str(rej_run), "--slot-id", f_bad.stem, "--outcome", "accepted", "--tier2-json", str(t2_f), "--tier3-json", str(f_bad), "--slot-dir", str(repo)],
            )
        _quiet_call(evo_ctl.main, ["issue-card", "--run-dir", str(rej_run), "--card", str(clean_card)])
        _quiet_call(evo_ctl.main, ["verify-card", "--run-dir", str(rej_run), "--student-evals", str(stu_fail)])
        _quiet_call(evo_ctl.main, ["finish", "--run-dir", str(rej_run)])

        # Cover evolve-code mode max_rounds -> AUTO_CLOSEOUT and verify-card revision exhaustion + snapshot verify-card
        code_run = tmp / "code_run"
        _quiet_call(
            evo_ctl.main,
            ["init", "--project", str(repo), "--run-dir", str(code_run), "--mode", "evolve-code", "--target-symbol", "dot", "--direction", "lower", "--test-cmd", "true", "--bench-cmd", "true", "--max-rounds", "1"],
        )
        _quiet_call(evo_ctl.main, ["register-baseline", "--run-dir", str(code_run), "--metric", "10.0", "--cv-pct", "0.1"])
        _quiet_call(evo_ctl.main, ["plan-round", "--run-dir", str(code_run), "--direction", "simd", "--hypothesis", "h"])
        t3_ok_min = tmp / "t3_ok_min.json"
        t3_ok_min.write_text(json.dumps({"verdict": "accepted", "correctness": {"passed": True}, "patch_fairness": {"fair": True}, "paired_benchmark": {"gain_pct": 12.0, "health": {"cv_within_5pct": True, "monotonic_drift_suspected": False, "dual_order_consistent": True, "directional_majority": True}}, "result_binding": {"commands_used": {"matches_ledger_contract": True}, "git": {"is_git": True, "parent_sha": init_sha, "head_sha": init_sha}}}), encoding="utf-8")
        dummy_patch = tmp / "dummy_win.patch"
        dummy_patch.write_text("diff --git a/x b/x\n", encoding="utf-8")
        _quiet_call(evo_ctl.main, ["record-attempt", "--run-dir", str(code_run), "--slot-id", "s0", "--outcome", "accepted", "--tier2-json", str(t2_f), "--tier3-json", str(t3_ok_min), "--patch-path", str(dummy_patch)])
        _quiet_call(evo_ctl.main, ["decide-round", "--run-dir", str(code_run)])
        _quiet_call(evo_ctl.main, ["plan-round", "--run-dir", str(code_run), "--direction", "simd", "--hypothesis", "over_budget"])

        # Revision exhaustion -> unverified_discarded + bad student evals branches
        exh_run = tmp / "exh_run"
        _quiet_call(
            evo_ctl.main,
            ["init", "--project", str(repo), "--run-dir", str(exh_run), "--mode", "evolve-rsi", "--target-symbol", "secret_kernel_alpha_reduce", "--direction", "lower", "--test-cmd", "true", "--bench-cmd", "true"],
        )
        _quiet_call(evo_ctl.main, ["register-baseline", "--run-dir", str(exh_run), "--metric", "10.0", "--cv-pct", "0.1"])
        _quiet_call(evo_ctl.main, ["plan-round", "--run-dir", str(exh_run), "--direction", "simd", "--hypothesis", "h"])
        _quiet_call(evo_ctl.main, ["record-attempt", "--run-dir", str(exh_run), "--slot-id", "s0", "--outcome", "accepted", "--tier2-json", str(t2_f), "--tier3-json", str(t3_ok_min), "--candidate-sha", win_sha])
        _quiet_call(evo_ctl.main, ["decide-round", "--run-dir", str(exh_run)])
        bad_card = tmp / "bad_card.md"
        bad_card.write_text("no fm\n", encoding="utf-8")
        _quiet_call(evo_ctl.main, ["issue-card", "--run-dir", str(exh_run), "--card", str(bad_card)])
        for _ in range(3):
            _quiet_call(evo_ctl.main, ["issue-card", "--run-dir", str(exh_run), "--card", str(clean_card)])
            # Test bad student-tier2 count, missing eval, custom bench, contaminated parent
            _quiet_call(evo_ctl.main, ["verify-card", "--run-dir", str(exh_run), "--student-evals", str(tmp / "no.json")])
            _quiet_call(evo_ctl.main, ["verify-card", "--run-dir", str(exh_run), "--student-evals", str(t3_ok_min), "--student-tier2", str(t2_f), str(t2_f)])
            t3_bad_cmd = tmp / "t3_bad_cmd.json"
            d_bc = json.loads(t3_ok_min.read_text(encoding="utf-8"))
            d_bc["result_binding"]["commands_used"]["matches_ledger_contract"] = False
            t3_bad_cmd.write_text(json.dumps(d_bc), encoding="utf-8")
            t3_contam = tmp / "t3_contam.json"
            d_ct = json.loads(t3_ok_min.read_text(encoding="utf-8"))
            d_ct["result_binding"]["git"]["contaminated_by_accepted_parent"] = True
            t3_contam.write_text(json.dumps(d_ct), encoding="utf-8")
            _quiet_call(evo_ctl.main, ["verify-card", "--run-dir", str(exh_run), "--student-tier2", str(t2_f), "--student-evals", str(t3_bad_cmd)])
            _quiet_call(evo_ctl.main, ["verify-card", "--run-dir", str(exh_run), "--student-tier2", str(t2_f), "--student-evals", str(t3_contam)])
            break
        # Drive remaining 2 failed revisions to unverified_discarded + test 1-tier2-to-2-evals + snapshot verify-card
        for _ in range(2):
            _quiet_call(evo_ctl.main, ["issue-card", "--run-dir", str(exh_run), "--card", str(clean_card)])
            _quiet_call(evo_ctl.main, ["verify-card", "--run-dir", str(exh_run), "--student-tier2", str(t2_f), "--student-evals", str(stu_fail), str(stu_fail)])
        _quiet_call(evo_ctl.main, ["verify-card", "--run-dir", str(exh_run), "--student-evals", str(stu_fail)])
        # Test evo_ctl non-git code init error, decide-round without rounds, missing ledger, snapshot verify-card
        _quiet_call(evo_ctl.main, ["state", "--run-dir", str(tmp / "no_ledger_dir")])
        _quiet_call(evo_ctl.main, ["init", "--project", str(svc_dir), "--surface", "code", "--target-symbol", "s", "--direction", "lower", "--test-cmd", "true", "--bench-cmd", "true"])
        _quiet_call(evo_ctl.main, ["decide-round", "--run-dir", str(snap_run)])
        _quiet_call(evo_ctl.main, ["plan-round", "--run-dir", str(snap_run), "--direction", "cfg", "--hypothesis", "h"])
        snap_doc = json.loads(snap_path.read_text(encoding="utf-8"))
        t3_snap_ok = tmp / "t3_snap_ok.json"
        t3_snap_ok.write_text(
            json.dumps(
                {
                    "verdict": "accepted",
                    "correctness": {"passed": True},
                    "patch_fairness": {"fair": True},
                    "rollback_verification": {"drift_free": True},
                    "paired_benchmark": {"gain_pct": 15.0, "health": {"cv_within_5pct": True, "monotonic_drift_suspected": False, "dual_order_consistent": True, "directional_majority": True}},
                    "result_binding": {"role": "clean_student", "round": 1, "baseline_snapshot": {"snapshot_sha256": snap_doc["snapshot_sha256"]}, "commands_used": {"matches_ledger_contract": True}, "git": {"is_git": False}},
                }
            ),
            encoding="utf-8",
        )
        _quiet_call(evo_ctl.main, ["record-attempt", "--run-dir", str(snap_run), "--slot-id", "s0", "--outcome", "accepted", "--tier2-json", str(t2_f), "--tier3-json", str(t3_snap_ok), "--snapshot-path", str(snap_path)])
        _quiet_call(evo_ctl.main, ["decide-round", "--run-dir", str(snap_run)])
        # Snapshot verify-card in evolve-rsi mode
        snap_rsi = tmp / "snap_rsi"
        _quiet_call(evo_ctl.main, ["init", "--project", str(svc_dir), "--run-dir", str(snap_rsi), "--mode", "evolve-rsi", "--surface", "app-config", "--target-symbol", "cfg_knob", "--direction", "lower", "--test-cmd", "true", "--bench-cmd", "true"])
        _quiet_call(evo_ctl.main, ["register-baseline", "--run-dir", str(snap_rsi), "--metric", "10.0", "--cv-pct", "0.2", "--snapshot-path", str(snap_path)])
        _quiet_call(evo_ctl.main, ["plan-round", "--run-dir", str(snap_rsi), "--direction", "cfg", "--hypothesis", "h"])
        _quiet_call(evo_ctl.main, ["record-attempt", "--run-dir", str(snap_rsi), "--slot-id", "s0", "--outcome", "accepted", "--tier2-json", str(t2_f), "--tier3-json", str(t3_snap_ok), "--snapshot-path", str(snap_path)])
        _quiet_call(evo_ctl.main, ["decide-round", "--run-dir", str(snap_rsi)])
        _quiet_call(evo_ctl.main, ["issue-card", "--run-dir", str(snap_rsi), "--card", str(clean_card)])
        t3_snap_bad = tmp / "t3_snap_bad.json"
        sb_doc = json.loads(t3_snap_ok.read_text(encoding="utf-8"))
        sb_doc["result_binding"]["baseline_snapshot"]["snapshot_sha256"] = "wrong"
        t3_snap_bad.write_text(json.dumps(sb_doc), encoding="utf-8")
        _quiet_call(evo_ctl.main, ["verify-card", "--run-dir", str(snap_rsi), "--student-tier2", str(t2_f), "--student-evals", str(t3_snap_bad)])
        _quiet_call(evo_ctl.main, ["issue-card", "--run-dir", str(snap_rsi), "--card", str(clean_card)])
        # Exercise verify-card role/round/card_id/card_revision guards in one call + tampered frozen card guard
        vc_bads: list[str] = []
        for idx_m, mut_vc in enumerate((
            lambda d: d["result_binding"].__setitem__("role", "inner_explore"),
            lambda d: d["result_binding"].__setitem__("round", 99),
            lambda d: d["result_binding"].__setitem__("card_id", "wrong-card"),
            lambda d: d["result_binding"].__setitem__("card_revision", 99),
        )):
            vc_bad = tmp / f"vc_bad_{idx_m}.json"
            vc_d = json.loads(t3_snap_ok.read_text(encoding="utf-8"))
            mut_vc(vc_d)
            vc_bad.write_text(json.dumps(vc_d), encoding="utf-8")
            vc_bads.append(str(vc_bad))
        # Pass all 4 invalid evals alongside the valid one: invalid ones hit every rejection branch, valid one promotes!
        t3_dirty_ra = tmp / "t3_dirty_ra.json"
        td_d = json.loads(t3_ok_min.read_text(encoding="utf-8"))
        td_d["result_binding"]["git"]["dirty_worktree"] = True
        t3_dirty_ra.write_text(json.dumps(td_d), encoding="utf-8")
        _quiet_call(evo_ctl.main, ["record-attempt", "--run-dir", str(code_run), "--slot-id", "dirty_s", "--outcome", "accepted", "--tier2-json", str(t2_f), "--tier3-json", str(t3_dirty_ra)])
        # Tamper frozen_path -> verify-card must fail-closed, then restore and promote!
        snap_ledger_cur = json.loads((snap_rsi / "evo-ledger.json").read_text(encoding="utf-8"))
        fp_snap = Path(snap_ledger_cur["active_rsi_card"]["frozen_path"])
        orig_fp_bytes = fp_snap.read_bytes()
        fp_snap.write_bytes(orig_fp_bytes + b"\n// tampered\n")
        _quiet_call(evo_ctl.main, ["verify-card", "--run-dir", str(snap_rsi), "--student-tier2", str(t2_f), "--student-evals", str(t3_snap_ok)])
        fp_snap.write_bytes(orig_fp_bytes)
        _quiet_call(evo_ctl.main, ["verify-card", "--run-dir", str(snap_rsi), "--student-tier2", str(t2_f), "--student-evals", *vc_bads, str(t3_snap_ok), "--install-pack-dir", str(pack_out)])
        # Exercise snapshot-mode promote-student & frozen-card / role / round / stateful rollback error branches
        t3_snap_nodrift = tmp / "t3_snap_nodrift.json"
        nd_doc = json.loads(t3_snap_ok.read_text(encoding="utf-8"))
        nd_doc["rollback_verification"] = {"drift_free": False}
        t3_snap_nodrift.write_text(json.dumps(nd_doc), encoding="utf-8")
        _quiet_call(evo_ctl.main, ["promote-student", "--run-dir", str(snap_rsi), "--tier2-json", str(t2_f), "--tier3-json", str(t3_snap_nodrift)])
        _quiet_call(evo_ctl.main, ["promote-student", "--run-dir", str(snap_rsi), "--tier2-json", str(t2_f), "--tier3-json", str(t3_snap_bad)])
        _quiet_call(evo_ctl.main, ["promote-student", "--run-dir", str(snap_rsi), "--tier2-json", str(t2_f), "--tier3-json", str(t3_snap_ok), "--candidate-sha", "snapshot:promoted1"])

        # Additional lease_manager & verify_binding edge branches (including host-shared lease contention)
        host_ldir = tmp / "host_leases_canary"
        lease_a = lease_manager.ExclusiveLease(tmp / "lease_test", host_lease_dir=host_ldir)
        lease_b = lease_manager.ExclusiveLease(tmp / "lease_test_b", host_lease_dir=host_ldir)
        lease_a.acquire(owner="owner_a", cores="0", stateful=True)
        try:
            lease_b.acquire(owner="owner_b", cores="0", timeout_sec=0.1, stateful=True)
        except TimeoutError:
            pass
        lease_same = lease_manager.ExclusiveLease(tmp / "lease_test", host_lease_dir=host_ldir)
        try:
            lease_same.release(owner="owner_b")
        except RuntimeError:
            pass
        lease_a.release(owner="owner_a")
        for bad_stateful in (
            (None, None),
            (None, tmp / "missing_snap.json"),
        ):
            try:
                verify_binding.run_stateful_aba_roundtrip("true", "true", svc_dir, "true", bad_stateful[0], bad_stateful[1], 3, 0, "0", None, "lower", None, 10)
            except (ValueError, FileNotFoundError):
                pass
        with mock.patch.object(lease_manager, "_read_sysctl", side_effect=["1", "2", "1", "2"]):
            with mock.patch("subprocess.run", return_value=subprocess.CompletedProcess(["sysctl"], 0, "", "")):
                s_sys = lease_manager.capture_state_snapshot(snap_run, "sys_s", {"sysctls": ["vm.swappiness"]})
                lease_manager.restore_and_verify_snapshot(Path(s_sys["snapshot_path"]))

        # verify_binding extract_command_protected_files + warmup/pair failures + stateful restore_base_cmd
        verify_binding.extract_command_protected_files(["FOO=bar ./run_qps.py --flag 1 && bash helpers/bench.sh"], repo_root=repo)
        for bad_run_args in (
            ("exit 1", repo, "true", repo, 3, 1),
            ("exit 1", repo, "true", repo, 3, 0),
            ("printf 'LATENCY: 10 ms\\n'", repo, "exit 1", repo, 3, 0),
        ):
            try:
                verify_binding.run_alternating_ab_ba(*bad_run_args, "0", None, "lower", None, 10)
            except RuntimeError:
                pass
        try:
            verify_binding.run_stateful_aba_roundtrip("true", "true", svc_dir, "true", "true", None, 2, 0, "0", None, "lower", None, 10)
        except ValueError:
            pass
        verify_binding.run_stateful_aba_roundtrip("printf 'LATENCY: 10 ms\\n'", "true", svc_dir, "true", "true", None, 3, 1, "0", None, "lower", None, 10)
        verify_binding.git_tree_identity(svc_dir)
        _quiet_call(verify_binding.main, ["--run-dir", str(tmp / "empty_rd"), "--slot-dir", str(svc_dir)])
        _quiet_call(verify_binding.main, ["--run-dir", str(snap_run), "--slot-dir", str(svc_dir), "--stateful-aba"])
        # Expired deadline_epoch & leaky issue-card & missing student-tier2 file
        _quiet_call(evo_ctl.main, ["verify-card", "--run-dir", str(snap_rsi), "--student-evals", str(t3_snap_ok), "--student-tier2", str(tmp / "no_t2.json")])
        exp_dl = tmp / "exp_dl"
        _quiet_call(evo_ctl.main, ["init", "--project", str(repo), "--run-dir", str(exp_dl), "--target-symbol", "s", "--direction", "lower", "--test-cmd", "true", "--bench-cmd", "true", "--max-hours", "0"])
        _quiet_call(evo_ctl.main, ["register-baseline", "--run-dir", str(exp_dl), "--metric", "10.0", "--cv-pct", "0.1"])
        _quiet_call(evo_ctl.main, ["plan-round", "--run-dir", str(exp_dl), "--direction", "simd", "--hypothesis", "late"])
        # Leaky card rejection in issue-card + isolation-mode override + noisy inconclusive_noise + dirty base_dir
        _quiet_call(evo_ctl.main, ["init", "--project", str(repo), "--run-dir", str(tmp / "iso_run"), "--isolation-mode", "snapshot", "--target-symbol", "s", "--direction", "lower", "--test-cmd", "true", "--bench-cmd", "true"])
        # Untracked libtool wrapper / ELF build artifact fairness check + evo_diagnose --resolve-bin
        lt_root = tmp / "lt_root"
        (lt_root / ".libs").mkdir(parents=True, exist_ok=True)
        lt_dir = lt_root / "sub"
        (lt_dir / ".libs").mkdir(parents=True, exist_ok=True)
        lt_wrap = lt_dir / "bench_perf"
        lt_wrap.write_text("#!/bin/sh\n# Generated by libtool (GNU libtool) 2.4.7\n", encoding="utf-8")
        (lt_dir / ".libs" / "bench_perf").write_bytes(b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 16)
        (lt_dir / "plain_bin").write_text("plain\n", encoding="utf-8")
        verify_binding.check_patch_fairness(
            ["bench_perf", ".libs/bench_perf", "obj.o", "plain_bin"],
            extra_protected_files={"bench_perf", ".libs/bench_perf", "obj.o", "plain_bin"},
            untracked_files={"bench_perf", ".libs/bench_perf", "obj.o", "plain_bin"},
            worktree=lt_dir,
        )
        verify_binding.is_untracked_build_artifact(None, "bench_perf")
        verify_binding.is_untracked_build_artifact(lt_dir, "missing_bin")
        _quiet_call(evo_diagnose.main, ["--resolve-bin", str(lt_wrap)])
        _quiet_call(evo_diagnose.main, ["--resolve-bin", str(lt_dir / "plain_bin")])
        _quiet_call(evo_diagnose.main, ["--resolve-bin", str(lt_dir / "missing_bin")])
        leaky_rsi_card = tmp / "leaky_rsi.md"
        leaky_rsi_card.write_text(clean_card.read_text(encoding="utf-8") + "\n// secret_kernel_alpha_reduce\n", encoding="utf-8")
        _quiet_call(evo_ctl.main, ["plan-round", "--run-dir", str(snap_rsi), "--direction", "cfg2", "--hypothesis", "h2"])
        _quiet_call(evo_ctl.main, ["record-attempt", "--run-dir", str(snap_rsi), "--slot-id", "s1", "--outcome", "accepted", "--tier2-json", str(t2_f), "--tier3-json", str(t3_snap_ok)])
        _quiet_call(evo_ctl.main, ["decide-round", "--run-dir", str(snap_rsi)])
        _quiet_call(evo_ctl.main, ["issue-card", "--run-dir", str(snap_rsi), "--card", str(leaky_rsi_card)])
        # Noisy monotonic drift -> inconclusive_noise + dirty base_dir
        drift_py = tmp / "drift_cnt.py"
        drift_state = tmp / "drift_n.txt"
        drift_state.write_text("0", encoding="utf-8")
        drift_py.write_text(
            f"from pathlib import Path\np=Path({str(drift_state)!r})\nn=int(p.read_text())+1\np.write_text(str(n))\nprint(f'THROUGHPUT: {{100.0 + n * 15.0}}')\n",
            encoding="utf-8",
        )
        _quiet_call(
            verify_binding.main,
            ["--run-dir", str(run_dir), "--slot-dir", str(repo), "--base-bench-cmd", f"{sys.executable} {drift_py}", "--cand-bench-cmd", "printf 'THROUGHPUT: 150\\n'", "--pairs", "5", "--warmup", "0"],
        )
        dirty_wt = tmp / "dirty_wt"
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "--detach", str(dirty_wt), init_sha], check=True, capture_output=True)
        (dirty_wt / "qps.txt").write_text("777.0\n", encoding="utf-8")
        _quiet_call(verify_binding.main, ["--run-dir", str(run_dir), "--slot-dir", str(repo), "--base-dir", str(dirty_wt), "--pairs", "3", "--warmup", "0"])
        subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force", str(dirty_wt)], check=False, capture_output=True)

        # Additional lease_manager & verify_binding edge branches
        try:
            lease_manager.prepare_worktree_slots(repo, run_dir, init_sha, slots=0)
        except ValueError:
            pass
        try:
            lease_manager.resolve_run_dir("auto", project_hint=tmp / "no_proj")
        except FileNotFoundError:
            pass
        # Snapshot drift detection + failing rollback_cmd
        bad_snap_spec = {"files": [str(cfg)], "probes": [{"name": "p", "read_cmd": "printf x", "restore_cmd": "exit 1"}], "rollback_cmds": ["exit 1"]}
        s_bad = lease_manager.capture_state_snapshot(snap_run, "bad_rb", bad_snap_spec, allow_shell_cmds=True)
        cfg.unlink()
        lease_manager.restore_and_verify_snapshot(Path(s_bad["snapshot_path"]), verify_only=True, allow_shell_cmds=True)
        lease_manager.restore_and_verify_snapshot(Path(s_bad["snapshot_path"]), verify_only=False, allow_shell_cmds=True)

        # verify_binding: correctness_failed, regressed, below_threshold, invalid pairs/direction, wrong base_dir
        for bad_args in (
            ["--run-dir", str(run_dir), "--slot-dir", str(repo), "--test-cmd", "exit 1", "--base-bench-cmd", "python3 run_qps.py", "--pairs", "3", "--warmup", "0"],
            ["--run-dir", str(run_dir), "--slot-dir", str(repo), "--role", "clean_student", "--cand-bench-cmd", "echo 1", "--pairs", "3", "--warmup", "0"],
            ["--run-dir", str(run_dir), "--slot-dir", str(repo), "--base-dir", str(tmp), "--pairs", "3", "--warmup", "0"],
            ["--run-dir", str(run_dir), "--slot-dir", str(repo), "--base-bench-cmd", "printf 'THROUGHPUT: 100\\n'", "--cand-bench-cmd", "printf 'THROUGHPUT: 80\\n'", "--pairs", "3", "--warmup", "1"],
            ["--run-dir", str(run_dir), "--slot-dir", str(repo), "--base-bench-cmd", "printf 'THROUGHPUT: 100\\n'", "--cand-bench-cmd", "printf 'THROUGHPUT: 101\\n'", "--pairs", "3", "--warmup", "0"],
        ):
            _quiet_call(verify_binding.main, bad_args)
        for bad_kw in ({"pairs": 2, "direction": "lower"}, {"pairs": 3, "direction": "bad"}):
            try:
                verify_binding.run_alternating_ab_ba("true", repo, "true", repo, bad_kw["pairs"], 0, "0", None, bad_kw["direction"], None, 10)
            except ValueError:
                pass
    finally:
        os.chdir(orig_cwd)


def main() -> int:
    failures: list[str] = []

    skill_md = SKILL_DIR / "SKILL.md"
    if not skill_md.is_file():
        failures.append("missing SKILL.md")
    else:
        text = skill_md.read_text(encoding="utf-8")
        fm = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        if not fm or f"name: {SKILL_DIR.name}" not in fm.group(1):
            failures.append("SKILL.md frontmatter name mismatch")
        for ref_rel in re.findall(r"`(references/[A-Za-z0-9_./-]+\.md)`", text):
            if "*" not in ref_rel and not (SKILL_DIR / ref_rel).is_file():
                failures.append(f"missing reference {ref_rel}")

    scripts = sorted(SCRIPTS_DIR.glob("*.py"))
    if len(scripts) != 10:
        failures.append(f"expected 10 scripts in scripts/, found {len(scripts)}")
    for script in scripts:
        try:
            py_compile.compile(str(script), doraise=True)
        except Exception as exc:
            failures.append(f"py_compile failed for {script.name}: {exc}")

    seed_cards = sorted(SEED_DIR.glob("*.md"))
    if len(seed_cards) < 6:
        failures.append(f"expected >=6 seed cards, found {len(seed_cards)}")

    with tempfile.TemporaryDirectory() as tmp_s:
        tmp = Path(tmp_s)
        repo = tmp / "demo_repo"
        repo.mkdir()
        init_sha = _init_git_repo(repo)
        _exercise_arm_and_tier2(tmp, failures)
        _exercise_cards_query_diagnose_and_breakpoints(tmp, repo, failures)
        _exercise_dual_loop_and_snapshot(tmp, repo, init_sha, failures)

    result = {
        "success": len(failures) == 0,
        "scripts_checked": len(scripts),
        "seed_cards_checked": len(seed_cards),
        "failures_count": len(failures),
        "failures": failures,
    }
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    RESULTS_PATH.write_text(payload, encoding="utf-8")
    print(payload, end="")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
