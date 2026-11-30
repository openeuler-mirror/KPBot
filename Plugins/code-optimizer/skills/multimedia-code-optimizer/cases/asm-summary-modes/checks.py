#!/usr/bin/env python3
"""Tier-A checks for the C_ASM(NEON) / C_ASM(SVE) summary modes.

Covers:
  - merge_summary.MODES includes the two asm modes and their README labels.
  - init_summary creates the five auto directories, including the parenthesised
    C_ASM(...) names.
  - merge_summary accepts a C_ASM(NEON) bundle, writes the pattern/summary,
    rebuilds README with angle-bracket links, and is idempotent.
  - scan_simd classifies C->asm NEON/SVE and inline asm as the asm modes.
  - the shipped library has the two asm indexes/patterns and validates.
  - summary docs mention both new directions.

Stdlib only. Writes results/result.json; exits non-zero on any failure.
"""

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[2]
RESULTS = Path(__file__).resolve().parent / "results" / "result.json"
PY = sys.executable

sys.path.insert(0, str(SKILL_DIR / "scripts"))

import merge_summary  # noqa: E402
import scan_simd  # noqa: E402

failures = []
checks = 0


def check(condition, message):
    global checks
    checks += 1
    if not condition:
        failures.append(message)


def run(args, cwd=None):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True)


def read_json(text, label):
    try:
        return json.loads(text)
    except ValueError:
        failures.append("%s: output is not JSON" % label)
        return {}


def main():
    # ---------------------------------------------------------------- modes
    for mode in ("C_ASM(NEON)", "C_ASM(SVE)"):
        check(mode in merge_summary.MODES, "merge_summary.MODES missing %s" % mode)
        check(mode in merge_summary.MODE_LABEL,
              "merge_summary.MODE_LABEL missing %s" % mode)

    c = scan_simd.Function("op", "ref.c", 1, 10, "for (...) {}", lang="c", isa="c")
    neon_asm = scan_simd.Function("op_neon", "impl.S", 1, 10,
                                  "ld1 {v0.16b}, [x0]",
                                  lang="asm", has_asm=True, isa="neon",
                                  neon_score=4)
    sve_asm = scan_simd.Function("op_sve", "impl.S", 20, 30,
                                 "ptrue p0.b, vl16",
                                 lang="asm", has_asm=True, isa="sve",
                                 sve_score=4)
    inline = scan_simd.Function("op_inline", "impl.c", 1, 10,
                                'asm("ld1 {v0.16b}, [x0]")',
                                lang="c", has_asm=True, isa="neon",
                                neon_score=4)
    intrinsic = scan_simd.Function("op_intrin", "impl.c", 1, 10,
                                   "vld1q_u8(p);",
                                   lang="c", has_asm=False, isa="neon",
                                   neon_score=4)
    check(scan_simd.pair_category(c, neon_asm) == "C_ASM(NEON)",
          "standalone NEON asm not classified as C_ASM(NEON)")
    check(scan_simd.pair_category(c, sve_asm) == "C_ASM(SVE)",
          "standalone SVE asm not classified as C_ASM(SVE)")
    check(scan_simd.pair_category(c, inline) == "C_ASM(NEON)",
          "inline asm not classified as C_ASM(NEON)")
    check(scan_simd.pair_category(c, intrinsic) == "C_NEON",
          "intrinsic incorrectly classified as C_ASM")

    # ------------------------------------------------------ synthetic project
    with tempfile.TemporaryDirectory(prefix="asm-scan-") as tmp:
        root = Path(tmp)
        (root / "refs.c").write_text(
            "void foo(const unsigned char *a, unsigned char *b, int n)\n"
            "{\n    for (int i = 0; i < n; i++) b[i] = a[i];\n}\n"
            "void bar(const unsigned char *a, unsigned char *b, int n)\n"
            "{\n    for (int i = 0; i < n; i++) b[i] = a[i];\n}\n",
            encoding="utf-8")
        (root / "impl.S").write_text(
            "function PFX(foo_neon)\n"
            "    ld1 {v0.16b}, [x0], #16\n"
            "    st1 {v0.16b}, [x1], #16\n"
            "    ret\n"
            "endfunc\n\n"
            "function PFX(bar_sve)\n"
            "    ptrue p0.b, vl16\n"
            "    ld1b {z0.b}, p0/z, [x0]\n"
            "    st1b {z0.b}, p0, [x1]\n"
            "    ret\n"
            "endfunc\n",
            encoding="utf-8")
        out = root / "scan.json"
        proc = run([PY, str(SKILL_DIR / "scripts/scan_simd.py"), "project",
                    "--root", str(root), "--out", str(out)])
        check(proc.returncode == 0, "scan_simd synthetic project failed: %s" % proc.stderr)
        data = read_json(out.read_text(encoding="utf-8"), "scan_simd synthetic")
        by_pair = (data.get("stats") or {}).get("by_pair") or {}
        check(by_pair.get("C_ASM(NEON)") == 1,
              "synthetic scan missing C_ASM(NEON): %r" % by_pair)
        check(by_pair.get("C_ASM(SVE)") == 1,
              "synthetic scan missing C_ASM(SVE): %r" % by_pair)
        for cand in data.get("candidates", []):
            check(cand["after"].get("has_asm") is True,
                  "asm candidate missing has_asm=true")

    # ------------------------------------------------------ synthetic different
    with tempfile.TemporaryDirectory(prefix="asm-diff-") as tmp:
        old = Path(tmp) / "old"
        new = Path(tmp) / "new"
        old.mkdir()
        new.mkdir()
        refs = ("void foo(const unsigned char *a, unsigned char *b, int n)\n"
                "{\n    for (int i = 0; i < n; i++) b[i] = a[i];\n}\n"
                "void bar(const unsigned char *a, unsigned char *b, int n)\n"
                "{\n    for (int i = 0; i < n; i++) b[i] = a[i];\n}\n")
        (old / "refs.c").write_text(refs, encoding="utf-8")
        (new / "refs.c").write_text(refs, encoding="utf-8")
        (new / "impl.S").write_text(
            "function PFX(foo_neon)\n"
            "    ld1 {v0.16b}, [x0], #16\n"
            "    st1 {v0.16b}, [x1], #16\n"
            "    ret\n"
            "endfunc\n\n"
            "function PFX(bar_sve)\n"
            "    ptrue p0.b, vl16\n"
            "    ld1b {z0.b}, p0/z, [x0]\n"
            "    st1b {z0.b}, p0, [x1]\n"
            "    ret\n"
            "endfunc\n",
            encoding="utf-8")
        out = Path(tmp) / "diff.json"
        proc = run([PY, str(SKILL_DIR / "scripts/scan_simd.py"), "different",
                    "--old", str(old), "--new", str(new), "--out", str(out)])
        check(proc.returncode == 0, "scan_simd synthetic different failed: %s"
              % proc.stderr)
        data = read_json(out.read_text(encoding="utf-8"), "scan_simd different")
        by_pair = (data.get("stats") or {}).get("by_pair") or {}
        check(by_pair.get("C_ASM(NEON)") == 1 and by_pair.get("C_ASM(SVE)") == 1,
              "different mode did not pair added asm implementations: %r" % by_pair)

    # ------------------------------------------------ temp skill init/merge
    with tempfile.TemporaryDirectory(prefix="asm-skill-") as tmp:
        root = Path(tmp) / "skill"
        root.mkdir()
        (root / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")
        proc = run([PY, str(SKILL_DIR / "scripts/init_summary.py"),
                    "--skill-root", str(root)])
        check(proc.returncode == 0, "init_summary failed: %s" % proc.stderr)
        for mode in ("C_NEON", "C_SVE", "C_ASM(NEON)", "C_ASM(SVE)", "NEON_SVE"):
            check((root / "summary" / "auto" / mode / "summary.md").is_file(),
                  "init_summary missing %s/summary.md" % mode)
            check((root / "summary" / "auto" / mode / "patterns").is_dir(),
                  "init_summary missing %s/patterns" % mode)

        bundle = {
            "mode": "C_ASM(NEON)",
            "methods": [{
                "slug": "case-asm-mode",
                "title": "用窄加载和扩宽减法写出半字结果",
                "scenario": ["8 位像素块逐元素相减后写入 16 位输出"],
                "points": ["用 ld1 {v.8b} 读窄数据", "用 usubl 扩宽相减"],
                "examples": [{
                    "note": "8x8 像素差",
                    "before_lang": "c",
                    "after_lang": "asm",
                    "before": "for (int i = 0; i < 8; i++)\n"
                              "    dst[i] = (int16_t)(a[i] - b[i]);",
                    "after": "ld1 {v0.8b}, [x0]\n"
                             "ld1 {v1.8b}, [x1]\n"
                             "usubl v2.8h, v0.8b, v1.8b\n"
                             "st1 {v2.8h}, [x2]",
                }],
            }],
        }
        bundle_path = root / "bundle.json"
        bundle_path.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
        proc = run([PY, str(SKILL_DIR / "scripts/merge_summary.py"),
                    "--bundle", str(bundle_path), "--skill-root", str(root)])
        check(proc.returncode == 0, "merge_summary asm mode failed: %s" % proc.stderr)
        merged = read_json(proc.stdout, "merge_summary asm mode")
        check(merged.get("methods_added") == 1,
              "merge_summary did not add the asm method")

        pattern = (root / "summary" / "auto" / "C_ASM(NEON)" / "patterns"
                   / "case-asm-mode.md")
        check(pattern.is_file(), "asm pattern not created")
        if pattern.is_file():
            ptext = pattern.read_text(encoding="utf-8")
            check("# 修改要点" in ptext and "# 修改代码示例" in ptext,
                  "asm pattern missing required headings")
            check("```asm" in ptext, "asm example is not fenced as asm")

        index = (root / "summary" / "auto" / "C_ASM(NEON)" / "summary.md").read_text(
            encoding="utf-8")
        check("(patterns/case-asm-mode.md)" in index,
              "asm summary.md missing pattern link")
        readme = (root / "summary" / "README.md").read_text(encoding="utf-8")
        check("C → ASM(NEON)" in readme, "README missing C → ASM(NEON)")
        check("<auto/C_ASM(NEON)/summary.md>" in readme,
              "README link with parentheses is not angle-bracketed")

        valid = run([PY, str(SKILL_DIR / "scripts/validate_summary.py"),
                     "--skill-root", str(root)])
        check(valid.returncode == 0, "validate_summary rejected asm mode: %s"
              % valid.stdout)
        valid_json = read_json(valid.stdout, "validate_summary")
        check(valid_json.get("success") is True, "validate_summary success is false")

        proc = run([PY, str(SKILL_DIR / "scripts/merge_summary.py"),
                    "--bundle", str(bundle_path), "--skill-root", str(root)])
        again = read_json(proc.stdout, "merge_summary asm idempotent")
        check(again.get("methods_added") == 0 and again.get("methods_merged") == 1,
              "asm mode merge is not idempotent")

    # ------------------------------------------------------- shipped skeleton
    # The skill ships the five-direction skeleton only: method data lives in the
    # user environment (see PR #185 design). Empty patterns/ dirs need a
    # .gitkeep, otherwise the directory disappears and validate_summary fails.
    auto_root = SKILL_DIR / "summary" / "auto"
    for mode in ("C_NEON", "C_SVE", "C_ASM(NEON)", "C_ASM(SVE)", "NEON_SVE"):
        mode_dir = auto_root / mode
        check((mode_dir / "summary.md").is_file(),
              "shipped %s/summary.md missing" % mode)
        check((mode_dir / "patterns").is_dir(),
              "shipped %s/patterns missing (empty dir needs .gitkeep)" % mode)
        check(not list((mode_dir / "patterns").glob("*.md")),
              "shipped %s/patterns must not carry method data" % mode)

    readme = (SKILL_DIR / "summary" / "README.md").read_text(encoding="utf-8")
    check("C → ASM(NEON)" in readme and "C → ASM(SVE)" in readme,
          "shipped README missing asm modes")
    check("<auto/C_ASM(NEON)/summary.md>" in readme
          and "<auto/C_ASM(SVE)/summary.md>" in readme,
          "shipped README asm links are not angle-bracketed")
    check("manual/NEON_NEON/summary.md" in readme,
          "README manual list is not recursive (nested manual/ files invisible)")
    check("manual/summary.md" not in readme.replace("manual/NEON_NEON/summary.md", ""),
          "README should not advertise empty manual placeholder files")

    # ------------------------------------------------ has_asm and pair keys
    with tempfile.TemporaryDirectory(prefix="asm-intrin-") as tmp:
        root = Path(tmp)
        (root / "refs.c").write_text(
            "void foo(const unsigned char *a, unsigned char *b, int n)\n"
            "{\n    for (int i = 0; i < n; i++) b[i] = a[i];\n}\n",
            encoding="utf-8")
        (root / "impl.c").write_text(
            "#include <arm_neon.h>\n"
            "void foo_neon(const unsigned char *a, unsigned char *b, int n)\n"
            "{\n"
            "    uint8x16_t v = vld1q_u8(a);\n"
            '    asm volatile("" ::: "memory");\n'
            "    vst1q_u8(b, v);\n"
            "}\n",
            encoding="utf-8")
        out = root / "scan.json"
        proc = run([PY, str(SKILL_DIR / "scripts/scan_simd.py"), "project",
                    "--root", str(root), "--out", str(out)])
        check(proc.returncode == 0, "scan_simd barrier project failed: %s" % proc.stderr)
        data = read_json(out.read_text(encoding="utf-8"), "scan_simd barrier")
        by_pair = (data.get("stats") or {}).get("by_pair") or {}
        check(by_pair.get("C_NEON") == 1,
              "intrinsics with an empty asm barrier must stay C_NEON: %r" % by_pair)
        check("C_ASM(NEON)" not in by_pair,
              "empty asm barrier must not create a C_ASM(NEON) candidate: %r" % by_pair)

    with tempfile.TemporaryDirectory(prefix="asm-siblings-") as tmp:
        root = Path(tmp)
        (root / "refs.c").write_text(
            "void foo(const unsigned char *a, unsigned char *b, int n)\n"
            "{\n    for (int i = 0; i < n; i++) b[i] = a[i];\n}\n",
            encoding="utf-8")
        (root / "impl.c").write_text(
            "#include <arm_neon.h>\n"
            "void foo_neon(const unsigned char *a, unsigned char *b, int n)\n"
            "{\n"
            "    uint8x16_t v = vld1q_u8(a);\n"
            "    vst1q_u8(b, v);\n"
            "}\n",
            encoding="utf-8")
        (root / "impl.S").write_text(
            "function PFX(foo_neon)\n"
            "    ld1 {v0.16b}, [x0]\n"
            "    st1 {v0.16b}, [x1]\n"
            "    ret\n"
            "endfunc\n",
            encoding="utf-8")
        out = root / "scan.json"
        proc = run([PY, str(SKILL_DIR / "scripts/scan_simd.py"), "project",
                    "--root", str(root), "--out", str(out)])
        check(proc.returncode == 0, "scan_simd sibling project failed: %s" % proc.stderr)
        data = read_json(out.read_text(encoding="utf-8"), "scan_simd siblings")
        by_pair = (data.get("stats") or {}).get("by_pair") or {}
        check(by_pair.get("C_NEON") == 1 and by_pair.get("C_ASM(NEON)") == 1,
              "intrinsic and asm siblings must both be proposed: %r" % by_pair)

    summary_doc = (SKILL_DIR / "references/modes/summary.md").read_text(encoding="utf-8")
    output_doc = (SKILL_DIR / "references/modes/summary/output-contract.md").read_text(
        encoding="utf-8")
    taxonomy = (SKILL_DIR / "references/modes/summary/method-taxonomy.md").read_text(
        encoding="utf-8")
    playbook = (SKILL_DIR / "references/modes/summary/scan-playbook.md").read_text(
        encoding="utf-8")
    library_doc = (SKILL_DIR / "references/modes/optimize/method-library.md").read_text(
        encoding="utf-8")
    for doc, label in ((summary_doc, "summary.md"), (output_doc, "output-contract.md"),
                       (taxonomy, "method-taxonomy.md"), (playbook, "scan-playbook.md"),
                       (library_doc, "method-library.md")):
        check("C_ASM(NEON)" in doc and "C_ASM(SVE)" in doc,
              "%s does not mention both asm modes" % label)
        # 方向从三个扩到五个后，计数词不跟着改会留下 fail-closed 假门。
        check(not re.search(r"三个[^。\n]{0,24}(索引|方向)", doc),
              "%s still says 三个…索引/方向; the library has five directions" % label)

    # output-contract 的归约范例必须与加载宽度自洽：i += 16 需要两条 vld1q_s16
    # （每条 8 个 int16），声明 4 份累加器就必须真的出现 a0..a3。
    contract = (SKILL_DIR / "references/modes/summary/output-contract.md").read_text(
        encoding="utf-8")
    check(contract.count("i += 16") * 2 == contract.count("vld1q_s16"),
          "output-contract 归约示例：i += 16 必须配两条 vld1q_s16（每条 8 个 int16）")
    check(contract.count("a3") >= contract.count("i += 16"),
          "output-contract 声明 4 份累加器，示例必须出现 a3")

    real = run([PY, str(SKILL_DIR / "scripts/validate_summary.py"),
                "--skill-root", str(SKILL_DIR)])
    check(real.returncode == 0, "shipped summary validation failed: %s" % real.stdout)
    real_json = read_json(real.stdout, "validate_summary shipped")
    check(real_json.get("success") is True and not real_json.get("errors"),
          "shipped summary has validation errors")
    check(real_json.get("methods") == 0,
          "shipped skeleton must carry no auto methods, got %r"
          % real_json.get("methods"))

    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    result = {"success": not failures, "checks_ran": checks,
              "checks_failures": len(failures), "failure_details": failures}
    RESULTS.write_text(json.dumps(result, indent=2, ensure_ascii=False),
                       encoding="utf-8")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
