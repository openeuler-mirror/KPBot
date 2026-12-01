# Tier-A contract tests for isa-l-gzip-inflate-optimization.
#
# Behavioural checks run summarize_inflate.py and verify_dist_formula.py for
# real (python3 stdlib only). The two shell drivers cannot be executed in a
# python-only case, so for those files only STRUCTURAL checks are made
# (shebang on line 1, files they reference exist). Structural checks do not
# prove the scripts run.
#
# Prints "PYTEST_SUMMARY: {json}" on the last line.

import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(os.path.dirname(HERE))  # cases/script-contract -> skill root
SCRIPTS = os.path.join(SKILL_DIR, "scripts")

results = []
skipped = []


def record(name, ok, detail=""):
    results.append({"name": name, "ok": bool(ok), "detail": detail})
    print(("ok   " if ok else "FAIL ") + name + (f" :: {detail}" if detail and not ok else ""))


def skip(name, why):
    skipped.append({"name": name, "why": why})
    print(f"skip {name} :: {why}")


def run_py(script, args):
    return subprocess.run([sys.executable, os.path.join(SCRIPTS, script)] + args,
                          capture_output=True, text=True)


def write(tmp, name, text):
    path = os.path.join(tmp, name)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def test_summarize_inflate(tmp):
    # Two corpora x 2 files x 3 reps; candidate exactly 1.5x baseline.
    rows = ["corpus\tfile\tversion\trep\tMBps\terr"]
    for corpus in ("text", "binary"):
        for f in ("a", "b"):
            for rep in (1, 2, 3):
                rows.append(f"{corpus}\t{f}.gz\tbaseline\trep{rep}\t400\terr0")
                rows.append(f"{corpus}\t{f}.gz\tcandidate\trep{rep}\t600\terr0")
    raw = write(tmp, "raw.log", "\n".join(rows) + "\n")
    out = os.path.join(tmp, "summary.tsv")

    p = run_py("summarize_inflate.py", [raw, "--baseline", "baseline", "--out", out])
    record("summarize_inflate: exit 0 on a valid raw log", p.returncode == 0, f"rc={p.returncode} {p.stderr[:120]}")
    data_rows = [l for l in p.stdout.splitlines() if not l.startswith(("GEOMEAN", "corpus\t"))]
    record("summarize_inflate: one row per (corpus,file)", len(data_rows) == 4, p.stdout)

    geomean_rows = [l for l in p.stdout.splitlines() if l.startswith("GEOMEAN")]
    record("summarize_inflate: one GEOMEAN per corpus plus an overall row",
           len(geomean_rows) == 3 and geomean_rows[-1].startswith("GEOMEAN\tALL\t"), "\n".join(geomean_rows))
    # Every data row and every GEOMEAN row carries one ratio column (4 + 2 + 1).
    record("summarize_inflate: every data and GEOMEAN row carries the 1.500x paired ratio",
           len(data_rows) == 4 and all(l.endswith("\t1.500x") for l in data_rows + geomean_rows), p.stdout)
    record("summarize_inflate: --out file matches stdout",
           os.path.isfile(out) and open(out, encoding="utf-8").read() == p.stdout, "")

    # Median over reps, not the mean: 100/300/900 -> 300.
    rows = ["corpus\tfile\tversion\trep\tMBps\terr"]
    for rep, mbps in ((1, 100), (2, 300), (3, 900)):
        rows.append(f"text\ta.gz\tbaseline\trep{rep}\t{mbps}\terr0")
        rows.append(f"text\ta.gz\tcandidate\trep{rep}\t600\terr0")
    raw = write(tmp, "odd.log", "\n".join(rows) + "\n")
    p = run_py("summarize_inflate.py", [raw])
    record("summarize_inflate: odd reps -> median, not mean (300.00 and 2.000x)",
           "\t300.00\t" in p.stdout and "2.000x" in p.stdout and "433" not in p.stdout, p.stdout)

    # Rows with a failed run (err != 0) are still summarised, but a warning is
    # emitted on stderr and the exit code stays 0.
    raw = write(tmp, "errs.log", "\n".join([
        "text\ta.gz\tbaseline\trep1\t400\terr0",
        "text\ta.gz\tcandidate\trep1\t600\terr0",
        "text\tb.gz\tbaseline\trep1\t400\terr0",
        "text\tb.gz\tcandidate\trep1\tNA\terr1",
    ]) + "\n")
    p = run_py("summarize_inflate.py", [raw])
    record("summarize_inflate: err!=0 rows warn on stderr, exit stays 0",
           p.returncode == 0 and "1 rows with err != 0" in p.stderr, f"rc={p.returncode} stderr={p.stderr[:120]}")

    # Unlike summarize_crc.py this parser is tab-separated only.
    raw = write(tmp, "commas.log", "text,a.gz,baseline,rep1,400,err0\n")
    p = run_py("summarize_inflate.py", [raw])
    record("summarize_inflate: comma-separated input yields no rows -> exit 1", p.returncode == 1, f"rc={p.returncode}")

    # Failure paths.
    raw = write(tmp, "nobase.log", "text\ta.gz\tcandidate\trep1\t400\terr0\n")
    p = run_py("summarize_inflate.py", [raw])
    record("summarize_inflate: baseline version absent -> exit 1", p.returncode == 1, f"rc={p.returncode}")

    raw = write(tmp, "empty.log", "\n")
    p = run_py("summarize_inflate.py", [raw])
    record("summarize_inflate: empty log -> exit 1", p.returncode == 1, f"rc={p.returncode}")


# RFC 1951 (code, extra_bits, base_distance), the same truth table the script embeds.
RFC = [
    (0, 1), (0, 2), (0, 3), (0, 4), (1, 5), (1, 7), (2, 9), (2, 13), (3, 17), (3, 25),
    (4, 33), (4, 49), (5, 65), (5, 97), (6, 129), (6, 193), (7, 257), (7, 385), (8, 513), (8, 769),
    (9, 1025), (9, 1537), (10, 2049), (10, 3073), (11, 4097), (11, 6145), (12, 8193), (12, 12289),
    (13, 16385), (13, 24577),
]


def asm_table(tmp, name, table):
    """Build a minimal .S file holding `dist_scalar_lookup` as .byte rows.
    Row layout per the script: start_lo, start_hi, ebc, 0."""
    lines = [".text", ".globl dist_scalar_lookup", "dist_scalar_lookup:"]
    for ebc, base in table:
        lines.append("\t.byte\t0x%02x, 0x%02x, 0x%02x, 0x00" % (base & 0xFF, (base >> 8) & 0xFF, ebc))
    lines.append("\t.size dist_scalar_lookup, .-dist_scalar_lookup")
    return write(tmp, name, "\n".join(lines) + "\n")


def test_verify_dist_formula(tmp):
    p = run_py("verify_dist_formula.py", [])
    record("verify_dist_formula: no args -> RESULT: PASS, exit 0",
           p.returncode == 0 and "RESULT: PASS" in p.stdout, f"rc={p.returncode} {p.stdout[-160:]}")
    record("verify_dist_formula: checks 30 codes and coverage 1..32768",
           "all 30 distance codes" in p.stdout and "coverage 1..32768: True" in p.stdout, p.stdout)

    p = run_py("verify_dist_formula.py", ["--quiet"])
    record("verify_dist_formula: --quiet still prints RESULT line",
           p.returncode == 0 and "RESULT: PASS" in p.stdout and "[1] formula" not in p.stdout, p.stdout)

    good = asm_table(tmp, "good.S", RFC)
    p = run_py("verify_dist_formula.py", [str(good)])
    record("verify_dist_formula: correct asm table -> PASS, 30 entries parsed",
           p.returncode == 0 and "RESULT: PASS" in p.stdout and "parsed 30 entries" in p.stdout,
           f"rc={p.returncode} {p.stdout[-200:]}")

    # Corrupt one entry: code 5 must be base 7; give it base 8.
    bad_table = list(RFC)
    bad_table[5] = (1, 8)
    bad = asm_table(tmp, "bad.S", bad_table)
    p = run_py("verify_dist_formula.py", [str(bad)])
    record("verify_dist_formula: one wrong base -> RESULT: FAIL, exit 1",
           p.returncode == 1 and "RESULT: FAIL" in p.stdout and "s= 5" in p.stdout and "MISMATCH" in p.stdout,
           f"rc={p.returncode} {p.stdout[-260:]}")

    # Corrupt the extra-bit count instead: code 12 must be ebc 5; give it 4.
    bad_table = list(RFC)
    bad_table[12] = (4, 65)
    bad = asm_table(tmp, "bad_ebc.S", bad_table)
    p = run_py("verify_dist_formula.py", [str(bad)])
    record("verify_dist_formula: one wrong extra-bit count -> exit 1",
           p.returncode == 1 and "RESULT: FAIL" in p.stdout and "s=12" in p.stdout,
           f"rc={p.returncode} {p.stdout[-260:]}")

    short = asm_table(tmp, "short.S", RFC[:29])
    p = run_py("verify_dist_formula.py", [str(short)])
    record("verify_dist_formula: 29-entry table -> exit 1",
           p.returncode == 1 and "expected 30 entries, got 29" in p.stderr, f"rc={p.returncode} stderr={p.stderr[:120]}")

    no_table = write(tmp, "none.S", ".text\nfoo:\n\tret\n")
    p = run_py("verify_dist_formula.py", [str(no_table)])
    record("verify_dist_formula: no dist_scalar_lookup -> skipped, PASS",
           p.returncode == 0 and "RESULT: PASS" in p.stdout and "not found" in p.stdout, f"rc={p.returncode}")


def test_structure(tmp):
    # Shell drivers: structure only. These do NOT prove the scripts run.
    with open(os.path.join(SCRIPTS, "bench_inflate_ab.sh"), encoding="utf-8") as handle:
        ab = handle.read()
    record("bench_inflate_ab.sh: shebang on line 1 (structural)", ab.splitlines()[0] == "#!/usr/bin/env bash", ab.splitlines()[0])
    record("bench_inflate_ab.sh: uses set -euo pipefail (structural)", "set -euo pipefail" in ab, "")
    record("bench_inflate_ab.sh: invokes summarize_inflate.py which exists (structural)",
           "summarize_inflate.py" in ab and os.path.isfile(os.path.join(SCRIPTS, "summarize_inflate.py")), "")
    record("bench_inflate_ab.sh: requires --baseline and --candidate (structural)",
           "--baseline" in ab and "--candidate" in ab, "")

    with open(os.path.join(SCRIPTS, "bench_inflate_multistream.sh"), encoding="utf-8") as handle:
        ms = handle.read()
    record("bench_inflate_multistream.sh: shebang on line 1 (structural)", ms.splitlines()[0] == "#!/usr/bin/env bash", ms.splitlines()[0])
    record("bench_inflate_multistream.sh: uses set -euo pipefail (structural)", "set -euo pipefail" in ms, "")

    # Every scripts/<sibling> the drivers name must exist.
    for name, text in (("bench_inflate_ab.sh", ab), ("bench_inflate_multistream.sh", ms)):
        missing = sorted({m for m in re.findall(r"(?:\$\{?SCRIPTS?\}?/|\./)([A-Za-z0-9_]+\.(?:py|c|sh))", text)
                          if not os.path.isfile(os.path.join(SCRIPTS, m))})
        record(f"{name}: referenced sibling scripts exist (structural)", not missing, ",".join(missing))


def test_skill(tmp):
    with open(os.path.join(SKILL_DIR, "SKILL.md"), encoding="utf-8") as handle:
        skill = handle.read()
    record("SKILL.md: frontmatter name matches directory",
           skill.startswith("---\n") and "name: isa-l-gzip-inflate-optimization" in skill, "")
    record("SKILL.md: description states scope and exclusions",
           "description:" in skill and "不负责" in skill, "")

    for rel in [
        "agents/openai.yaml",
        "references/inflate-architecture-and-source.md",
        "references/inflate-benchmark-and-validation.md",
        "references/inflate-optimization-candidates.md",
        "references/inflate-case-evidence.md",
        "scripts/bench_inflate_ab.sh",
        "scripts/bench_inflate_multistream.sh",
        "scripts/summarize_inflate.py",
        "scripts/verify_dist_formula.py",
    ]:
        record(f"asset exists: {rel}", os.path.isfile(os.path.join(SKILL_DIR, rel)), "")

    missing = []
    for m in re.finditer(r"`((?:references|scripts)/[^`\s]+)`", skill):
        if not os.path.isfile(os.path.join(SKILL_DIR, m.group(1))):
            missing.append(m.group(1))
    record("SKILL.md: every routed references/scripts path resolves", not missing, ",".join(missing))

    record("SKILL.md: no pointer to skills absent from this repo",
           "vector-experiment-methodology" not in skill and "vector-ut-st-validation" not in skill, "")
    record("SKILL.md: routes CRC kernel work to the sibling skill",
           "`isa-l-crc32-optimization`" in skill, "")

    with open(os.path.join(SKILL_DIR, "agents", "openai.yaml"), encoding="utf-8") as handle:
        agent = handle.read()
    record("agents/openai.yaml: default_prompt invokes this skill", "$isa-l-gzip-inflate-optimization" in agent, "")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        test_summarize_inflate(tmp)
    with tempfile.TemporaryDirectory() as tmp:
        test_verify_dist_formula(tmp)
    test_structure(None)
    test_skill(None)

    failed = [r for r in results if not r["ok"]]
    summary = {
        "ran": len(results),
        "failures": len(failed),
        "skipped": len(skipped),
        "failed_names": [r["name"] for r in failed],
    }
    print("PYTEST_SUMMARY: " + json.dumps(summary, ensure_ascii=False))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
