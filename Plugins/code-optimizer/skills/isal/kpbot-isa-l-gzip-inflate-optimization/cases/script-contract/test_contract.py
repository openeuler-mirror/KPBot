# Tier-A contract tests for kpbot-isa-l-gzip-inflate-optimization.
#
# Executed for real (python3 stdlib only):
#   - summarize_inflate.py and verify_dist_formula.py
#   - the two python programs embedded in bench_inflate_multistream.sh, which
#     are extracted from their heredocs and run with sample inputs
# The shell control flow of the three drivers cannot be executed in a
# python-only case, so for that part only STRUCTURAL checks are made (shebang,
# quoted snippets, referenced files exist). Structural checks do not prove the
# scripts run.
#
# Prints "PYTEST_SUMMARY: {json}" on the last line.

import io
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
    return subprocess.run([sys.executable, "-B", os.path.join(SCRIPTS, script)] + args,
                          capture_output=True, text=True, encoding="utf-8")


def run_src(src, args):
    """Run a python program extracted from a heredoc."""
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "embedded.py")
        io.open(path, "w", encoding="utf-8", newline="\n").write(src)
        return subprocess.run([sys.executable, "-B", path] + args, capture_output=True, text=True, encoding="utf-8")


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
    record("summarize_inflate: exit 0 on a valid, fully paired log (header line tolerated)",
           p.returncode == 0, f"rc={p.returncode} {p.stderr[:160]}")
    data_rows = [l for l in p.stdout.splitlines() if not l.startswith(("GEOMEAN", "corpus\t"))]
    record("summarize_inflate: one row per (corpus,file)", len(data_rows) == 4, p.stdout)

    geomean_rows = [l for l in p.stdout.splitlines() if l.startswith("GEOMEAN")]
    record("summarize_inflate: one GEOMEAN per corpus plus an overall row",
           len(geomean_rows) == 3 and geomean_rows[-1].startswith("GEOMEAN\tALL\t"), "\n".join(geomean_rows))
    record("summarize_inflate: every data and GEOMEAN row carries the 1.500x paired ratio",
           len(data_rows) == 4 and all(l.endswith("\t1.500x") for l in data_rows + geomean_rows), p.stdout)
    record("summarize_inflate: --out file matches stdout",
           os.path.isfile(out) and open(out, encoding="utf-8").read() == p.stdout, "")
    record("summarize_inflate: no warnings on a clean log", p.stderr.strip() == "", p.stderr)

    # Median over reps, not the mean: 100/300/900 -> 300.
    rows = ["corpus\tfile\tversion\trep\tMBps\terr"]
    for rep, mbps in ((1, 100), (2, 300), (3, 900)):
        rows.append(f"text\ta.gz\tbaseline\trep{rep}\t{mbps}\terr0")
        rows.append(f"text\ta.gz\tcandidate\trep{rep}\t600\terr0")
    raw = write(tmp, "odd.log", "\n".join(rows) + "\n")
    p = run_py("summarize_inflate.py", [raw])
    record("summarize_inflate: odd reps -> median, not mean (300.00 and 2.000x)",
           "\t300.00\t" in p.stdout and "2.000x" in p.stdout and "433" not in p.stdout, p.stdout)

    # A failed baseline run (err1) still carries a number: it must not be used,
    # and the cell it leaves behind must be reported as unpaired.
    raw = write(tmp, "errs.log", "\n".join([
        "text\ta.gz\tbaseline\trep1\t400\terr0",
        "text\ta.gz\tcandidate\trep1\t600\terr0",
        "text\tb.gz\tbaseline\trep1\t400\terr1",
        "text\tb.gz\tcandidate\trep1\t600\terr0",
    ]) + "\n")
    p = run_py("summarize_inflate.py", [raw])
    record("summarize_inflate: err!=0 row with a numeric rate is excluded, reported, and leaves an unpaired cell",
           p.returncode == 1 and "excluded from the statistics" in p.stderr
           and "text/b.gz: not paired across versions" in p.stderr and "baseline: absent" in p.stderr
           and not any(l.startswith("text\tb.gz") for l in p.stdout.splitlines()),
           f"rc={p.returncode} stderr={p.stderr[-260:]}")

    # Every candidate run failed but printed a rate: no ratio may appear.
    raw = write(tmp, "allerr.log", "\n".join([
        "text\ta.gz\tbaseline\trep1\t400\terr0",
        "text\ta.gz\tbaseline\trep2\t400\terr0",
        "text\ta.gz\tcandidate\trep1\t99999\terr1",
        "text\ta.gz\tcandidate\trep2\t99999\terr1",
    ]) + "\n")
    p = run_py("summarize_inflate.py", [raw])
    record("summarize_inflate: version whose runs all failed -> exit 1 'no valid sample', no ratio printed",
           p.returncode == 1 and "no valid sample" in p.stderr and "x" not in p.stdout.replace("MBps", ""),
           f"rc={p.returncode} stdout={p.stdout[:80]!r} stderr={p.stderr[-160:]}")

    # Unlike summarize_crc.py this parser is tab-separated only.
    raw = write(tmp, "commas.log", "text,a.gz,baseline,rep1,400,err0\n")
    p = run_py("summarize_inflate.py", [raw])
    record("summarize_inflate: comma-separated input yields no rows -> exit 1", p.returncode == 1, f"rc={p.returncode}")

    # Pairing completeness: valid numbers only, but 3 baseline reps vs 2 candidate reps.
    rows = ["corpus\tfile\tversion\trep\tMBps\terr"]
    for rep in (1, 2, 3):
        rows.append(f"text\ta.gz\tbaseline\trep{rep}\t400\terr0")
    for rep in (1, 2):
        rows.append(f"text\ta.gz\tcandidate\trep{rep}\t600\terr0")
    raw = write(tmp, "unpaired.log", "\n".join(rows) + "\n")
    p = run_py("summarize_inflate.py", [raw])
    record("summarize_inflate: unbalanced reps -> exit 1, table still printed, cell named",
           p.returncode == 1 and "1.500x" in p.stdout and "not paired across versions" in p.stderr
           and "baseline: +1 rep(s)" in p.stderr, f"rc={p.returncode} stderr={p.stderr[-220:]}")
    p = run_py("summarize_inflate.py", [raw, "--allow-unpaired"])
    record("summarize_inflate: --allow-unpaired -> exit 0 with a WARNING",
           p.returncode == 0 and "WARNING" in p.stderr, f"rc={p.returncode} {p.stderr[-160:]}")

    # Failure paths.
    raw = write(tmp, "nobase.log", "text\ta.gz\tcandidate\trep1\t400\terr0\n")
    p = run_py("summarize_inflate.py", [raw])
    record("summarize_inflate: baseline version absent -> exit 1", p.returncode == 1, f"rc={p.returncode}")

    raw = write(tmp, "empty.log", "\n")
    p = run_py("summarize_inflate.py", [raw])
    record("summarize_inflate: empty log -> exit 1", p.returncode == 1, f"rc={p.returncode}")

    p = run_py("summarize_inflate.py", ["--help"])
    record("summarize_inflate: --help exits 0 and documents --allow-unpaired",
           p.returncode == 0 and "--allow-unpaired" in p.stdout, p.stdout[:100])


# RFC 1951 distance codes: code -> (extra_bits, base_distance), same truth table as the script.
RFC = [
    (0, 1), (0, 2), (0, 3), (0, 4), (1, 5), (1, 7), (2, 9), (2, 13), (3, 17), (3, 25),
    (4, 33), (4, 49), (5, 65), (5, 97), (6, 129), (6, 193), (7, 257), (7, 385), (8, 513), (8, 769),
    (9, 1025), (9, 1537), (10, 2049), (10, 3073), (11, 4097), (11, 6145), (12, 8193), (12, 12289),
    (13, 16385), (13, 24577),
]


def asm_table(tmp, name, table):
    """Minimal .S file holding `dist_scalar_lookup` as .byte rows (start_lo, start_hi, ebc, 0)."""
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
    record("verify_dist_formula: --quiet still prints the RESULT line",
           p.returncode == 0 and "RESULT: PASS" in p.stdout and "[1] formula" not in p.stdout, p.stdout)

    good = asm_table(tmp, "good.S", RFC)
    p = run_py("verify_dist_formula.py", [str(good)])
    record("verify_dist_formula: correct asm table -> PASS, 30 entries parsed",
           p.returncode == 0 and "RESULT: PASS" in p.stdout and "parsed 30 entries" in p.stdout,
           f"rc={p.returncode} {p.stdout[-200:]}")

    # Corrupt one entry: code 5 must be base 7; give it base 8.
    bad_table = list(RFC)
    bad_table[5] = (1, 8)
    p = run_py("verify_dist_formula.py", [str(asm_table(tmp, "bad.S", bad_table))])
    record("verify_dist_formula: one wrong base -> RESULT: FAIL, exit 1",
           p.returncode == 1 and "RESULT: FAIL" in p.stdout and "s= 5" in p.stdout and "MISMATCH" in p.stdout,
           f"rc={p.returncode} {p.stdout[-260:]}")

    # Corrupt the extra-bit count instead: code 12 must be ebc 5; give it 4.
    bad_table = list(RFC)
    bad_table[12] = (4, 65)
    p = run_py("verify_dist_formula.py", [str(asm_table(tmp, "bad_ebc.S", bad_table))])
    record("verify_dist_formula: one wrong extra-bit count -> exit 1",
           p.returncode == 1 and "RESULT: FAIL" in p.stdout and "s=12" in p.stdout,
           f"rc={p.returncode} {p.stdout[-260:]}")

    p = run_py("verify_dist_formula.py", [str(asm_table(tmp, "short.S", RFC[:29]))])
    record("verify_dist_formula: 29-entry table -> exit 2 'NOT performed' (not a content FAIL)",
           p.returncode == 2 and "got 29" in p.stderr and "NOT performed" in p.stderr, f"rc={p.returncode} stderr={p.stderr[:160]}")

    # Layouts other than the documented one are "not performed" (2), never FAIL:
    # a correct table written another way must not send anyone to "fix" it.
    flat = [b for ebc, base in RFC for b in (base & 0xFF, (base >> 8) & 0xFF, ebc, 0)]
    hword = write(tmp, "hword.S", ".text\ndist_scalar_lookup:\n" + "".join("\t.hword\t0x%04x\n" % base for ebc, base in RFC))
    p = run_py("verify_dist_formula.py", [hword])
    record("verify_dist_formula: .hword layout -> exit 2, no MISMATCH reported",
           p.returncode == 2 and "only .byte is recognised" in p.stderr and "MISMATCH" not in p.stdout,
           f"rc={p.returncode} stderr={p.stderr[:160]}")
    eight = write(tmp, "eight.S", ".text\ndist_scalar_lookup:\n" + "".join(
        "\t.byte\t" + ", ".join("0x%02x" % v for v in flat[i:i + 8]) + "\n" for i in range(0, len(flat), 8))
        + "\t.size dist_scalar_lookup, .-dist_scalar_lookup\n")
    p = run_py("verify_dist_formula.py", [eight])
    record("verify_dist_formula: 8 .byte per line -> PASS, 30 entries",
           p.returncode == 0 and "RESULT: PASS" in p.stdout and "parsed 30 entries" in p.stdout, f"rc={p.returncode} {p.stdout[-120:]}")
    dec = write(tmp, "dec.S", ".text\ndist_scalar_lookup:\n" + "".join(
        "\t.byte\t" + ", ".join(str(v) for v in flat[i:i + 4]) + "\n" for i in range(0, len(flat), 4)))
    p = run_py("verify_dist_formula.py", [dec])
    record("verify_dist_formula: decimal .byte values -> PASS", p.returncode == 0 and "RESULT: PASS" in p.stdout, f"rc={p.returncode}")
    wrong = list(RFC)
    wrong[5] = (1, 8)
    wflat = [b for ebc, base in wrong for b in (base & 0xFF, (base >> 8) & 0xFF, ebc, 0)]
    p = run_py("verify_dist_formula.py", [write(tmp, "w8.S", ".text\ndist_scalar_lookup:\n" + "".join(
        "\t.byte\t" + ", ".join("0x%02x" % v for v in wflat[i:i + 8]) + "\n" for i in range(0, len(wflat), 8)))])
    record("verify_dist_formula: a real mismatch in a re-grouped table -> still exit 1",
           p.returncode == 1 and "MISMATCH" in p.stdout, f"rc={p.returncode}")

    def table_src(t=RFC):
        return "".join("\t.byte\t0x%02x, 0x%02x, 0x%02x, 0x00\n" % (b & 0xFF, (b >> 8) & 0xFF, e) for e, b in t)

    # Review counterexample: a correct table quoted in a block comment in front
    # of the real (wrong) one. The real one must be the one that is checked.
    text = ("/* example, do not use:\ndist_scalar_lookup:\n" + table_src() + "*/\n"
            "\t.text\ndist_scalar_lookup:\n" + table_src(wrong) + "\t.size dist_scalar_lookup, .-dist_scalar_lookup\n")
    p = run_py("verify_dist_formula.py", [write(tmp, "c1.S", text)])
    record("verify_dist_formula: a correct table inside a block comment before a wrong real table -> FAIL 1 (was PASS)",
           p.returncode == 1 and "RESULT: FAIL" in p.stdout and "s= 5" in p.stdout and "MISMATCH" in p.stdout,
           f"rc={p.returncode} {p.stdout[-160:]}")
    text = ("/*\ndist_scalar_lookup:\n" + table_src() + "\n")
    p = run_py("verify_dist_formula.py", [write(tmp, "c2.S", text)])
    record("verify_dist_formula: a label that exists only inside an unterminated block comment -> exit 2, not performed",
           p.returncode == 2 and "label not found" in p.stderr and "NOT performed" in p.stderr, f"rc={p.returncode}")
    text = ("dist_scalar_lookup:\n" + table_src(RFC[:10]) + "/*\n\t.byte\t0x99, 0x99, 0x99, 0x99\nother:\n*/\n"
            + table_src(RFC[10:]) + "\t.size dist_scalar_lookup, .-dist_scalar_lookup\n")
    p = run_py("verify_dist_formula.py", [write(tmp, "c3.S", text)])
    record("verify_dist_formula: a block comment inside the table is not read as data or as a label -> PASS",
           p.returncode == 0 and "RESULT: PASS" in p.stdout and "parsed 30 entries" in p.stdout, f"rc={p.returncode}")
    good = write(tmp, "good.S", "dist_scalar_lookup:\n" + table_src() + "\t.size dist_scalar_lookup, .-dist_scalar_lookup\n")
    p = run_py("verify_dist_formula.py", ["--asm", good])
    record("verify_dist_formula: --asm FILE is accepted, as the reference documents", p.returncode == 0 and "RESULT: PASS" in p.stdout,
           f"rc={p.returncode} {p.stderr[:120]}")
    p = run_py("verify_dist_formula.py", ["--asm", good, good])
    record("verify_dist_formula: --asm and a positional file together -> usage error 2", p.returncode == 2 and "not both" in p.stderr,
           f"rc={p.returncode}")
    # Review counterexample: a correct table inside `#if 0` ahead of the wrong
    # table that is really compiled. The compiled one must be the one checked.
    text = ("#if 0\ndist_scalar_lookup:\n" + table_src() + "#endif\n"
            "dist_scalar_lookup:\n" + table_src(wrong) + "\t.size dist_scalar_lookup, .-dist_scalar_lookup\n")
    p = run_py("verify_dist_formula.py", [write(tmp, "c4.S", text)])
    record("verify_dist_formula: a correct table in #if 0 before a wrong real table -> FAIL 1 (was PASS)",
           p.returncode == 1 and "RESULT: FAIL" in p.stdout and "s= 5" in p.stdout, f"rc={p.returncode} {p.stdout[-160:]}")
    text = ("#if 0\ndist_scalar_lookup:\n" + table_src(wrong) + "#endif\n"
            "dist_scalar_lookup:\n" + table_src() + "\t.size dist_scalar_lookup, .-dist_scalar_lookup\n")
    p = run_py("verify_dist_formula.py", [write(tmp, "c5.S", text)])
    record("verify_dist_formula: a wrong table in #if 0 before the correct real table -> PASS 0",
           p.returncode == 0 and "RESULT: PASS" in p.stdout, f"rc={p.returncode}")
    text = "#if defined(FAKE_FEATURE)\ndist_scalar_lookup:\n" + table_src() + "#endif\n"
    p = run_py("verify_dist_formula.py", [write(tmp, "c6.S", text)])
    record("verify_dist_formula: the label exists only inside a conditional -> exit 2, asks for preprocessed assembly (never PASS or FAIL)",
           p.returncode == 2 and "preprocessor conditional" in p.stderr and "preprocessed" in p.stderr
           and "RESULT: PASS" not in p.stdout and "MISMATCH" not in p.stdout, f"rc={p.returncode} stderr={p.stderr[:160]}")
    text = ("dist_scalar_lookup:\n" + table_src(RFC[:10]) + "#ifdef X\n" + table_src(RFC[10:]) + "#endif\n"
            "\t.size dist_scalar_lookup, .-dist_scalar_lookup\n")
    p = run_py("verify_dist_formula.py", [write(tmp, "c7.S", text)])
    record("verify_dist_formula: a conditional inside the table -> exit 2, not performed",
           p.returncode == 2 and "inside the table" in p.stderr and "RESULT: PASS" not in p.stdout, f"rc={p.returncode}")
    # a conditional section elsewhere in the file (the common .note.GNU-stack
    # case) must not block a table that sits at the top level
    text = ("dist_scalar_lookup:\n" + table_src() + "\t.size dist_scalar_lookup, .-dist_scalar_lookup\n"
            "#if defined(__linux__) && defined(__ELF__)\n.section .note.GNU-stack,\"\",%progbits\n#endif\n")
    p = run_py("verify_dist_formula.py", [write(tmp, "c8.S", text)])
    record("verify_dist_formula: a conditional section elsewhere does not block a top-level table -> PASS 0",
           p.returncode == 0 and "RESULT: PASS" in p.stdout, f"rc={p.returncode} {p.stderr[:120]}")

    # An explicitly requested cross-check that cannot be performed is not a pass.
    p = run_py("verify_dist_formula.py", [os.path.join(tmp, "no-such-file.S")])
    record("verify_dist_formula: --asm path that does not exist -> exit 2 (was PASS)",
           p.returncode == 2 and "RESULT: FAIL" in p.stdout and "cannot read assembly file" in p.stderr,
           f"rc={p.returncode} stderr={p.stderr[:120]}")
    no_table = write(tmp, "none.S", ".text\nfoo:\n\tret\n")
    p = run_py("verify_dist_formula.py", [str(no_table)])
    record("verify_dist_formula: --asm file without dist_scalar_lookup -> exit 2 (was PASS)",
           p.returncode == 2 and "RESULT: FAIL" in p.stdout and "NOT performed" in p.stderr,
           f"rc={p.returncode} stderr={p.stderr[:140]}")
    p = run_py("verify_dist_formula.py", [str(no_table), "--allow-missing-table"])
    record("verify_dist_formula: --allow-missing-table turns the missing table into a skip, exit 0",
           p.returncode == 0 and "RESULT: PASS" in p.stdout and "skip" in p.stdout,
           f"rc={p.returncode} {p.stdout[-120:]}")
    p = run_py("verify_dist_formula.py", [str(write(tmp, "empty.S", ""))])
    record("verify_dist_formula: empty .S file -> exit 2 (was PASS)",
           p.returncode == 2 and "RESULT: FAIL" in p.stdout, f"rc={p.returncode}")
    p = run_py("verify_dist_formula.py", ["--bogus"])
    record("verify_dist_formula: invalid argument -> exit 2", p.returncode == 2, f"rc={p.returncode}")


def heredoc_py(path):
    """Bodies of the quoted <<'PY' heredocs of a shell script, verbatim."""
    lines = io.open(path, encoding="utf-8", newline="").read().split("\n")
    out, i = [], 0
    while i < len(lines):
        m = re.search(r"<<-?\s*'([A-Za-z_][A-Za-z0-9_]*)'", lines[i])
        if m and not lines[i].lstrip().startswith("#"):
            tag, j, body = m.group(1), i + 1, []
            while j < len(lines) and lines[j].strip() != tag:
                body.append(lines[j])
                j += 1
            if j < len(lines) and tag == "PY":
                out.append("\n".join(body) + "\n")
                i = j + 1
                continue
        i += 1
    return out


MULTI = os.path.join(SCRIPTS, "bench_inflate_multistream.sh")


def rate_line(rate=200.0, secs=2.0):
    """The line igzip_perf's perf_print() writes after the `inflate->` prefix."""
    return ("    isal_stateless_inflate-> runtime = %d usecs, bandwidth %d MB in %.4f sec = %.2f MB/s\n"
            % (int(secs * 1e6), int(rate * secs), secs, rate))


DEFLATE_LINE = "    isal_stateless_deflate-> runtime = 1 usecs, bandwidth 12 MB in 0.0010 sec = 9999.00 MB/s\n"


def test_embedded_python(tmp):
    # bench_inflate_multistream.sh embeds its rate parser and its summarizer as
    # python heredocs. Run both for real; only the bash around them is untested.
    progs = heredoc_py(MULTI)
    record("multistream: exactly two python heredocs found", len(progs) == 2, str(len(progs)))
    rate = [s for s in progs if "directory, n = sys.argv" in s]
    summ = [s for s in progs if "raw, out = sys.argv" in s]
    record("multistream: rate parser and summarizer identified", len(rate) == 1 and len(summ) == 1, "")
    if not (len(rate) == 1 and len(summ) == 1):
        return
    rate_src, summ_src = rate[0], summ[0]

    def streams(outputs, ends=None, n=None, logged=0):
        """outputs: each worker's stdout; ends: the time at which the driver's
        wait() returned for each worker (None = the file is missing)."""
        d = tempfile.mkdtemp(dir=tmp)
        for i, text in enumerate(outputs):
            write(d, "%d.out" % i, text)
        if ends is None:
            ends = [2.0] * len(outputs)
        for i, t in enumerate(ends):
            if t is not None:
                write(d, "%d.end" % i, "%.6f\n" % t)
        # argv: directory, number of streams, problems the driver already counted
        return run_src(rate_src, [d, str(len(outputs) if n is None else n), str(logged)])

    def fields(p):
        return p.stdout.split()

    # Output: aggregate, per-worker min, per-worker max, error count,
    #         union-window seconds, overlap of the longest window with the union.
    p = streams([rate_line(), rate_line()], ends=[2.0, 2.0])
    record("multistream rate parser: two workers timed over the same window -> '400.00 200.00 200.00 0 2.000 1.0000'",
           fields(p) == ["400.00", "200.00", "200.00", "0", "2.000", "1.0000"], repr(p.stdout) + p.stderr[-120:])
    p = streams([rate_line(200.0, 1.0), rate_line(200.0, 1.0)], ends=[1.0, 3.0])
    record("multistream rate parser: windows that do not intersect give no aggregate (not the 400 MB/s a sum would claim) and the round is flagged",
           fields(p) == ["NA", "200.00", "200.00", "1", "0.000", "0.0000"], repr(p.stdout))
    p = streams([rate_line(), rate_line()], ends=[2.0, 2.6])
    record("multistream rate parser: a common window covering only 70% of the timed window is flagged",
           fields(p) == ["400.00", "200.00", "200.00", "1", "1.400", "0.7000"], repr(p.stdout))
    p = streams([rate_line(), rate_line()], ends=[2.0, 2.4])
    record("multistream rate parser: a small start skew (common window 80%) is accepted and the aggregate is the sum of the rates",
           fields(p) == ["400.00", "200.00", "200.00", "0", "1.600", "0.8000"], repr(p.stdout))
    p = streams([rate_line(200.0, 5.0), rate_line(200.0, 1.0)], ends=[105.0, 106.1])
    record("multistream rate parser: review counterexample [100,105] + [105.1,106.1] does not intersect -> no aggregate, flagged (was overlap 0.82)",
           fields(p) == ["NA", "200.00", "200.00", "1", "0.000", "0.0000"], repr(p.stdout))
    p = streams([rate_line(), rate_line()], ends=[2.0, 2.3])
    record("multistream rate parser: review counterexample: a 0.3 s start skew with equal rates does not create a throughput difference",
           fields(p) == ["400.00", "200.00", "200.00", "0", "1.700", "0.8500"], repr(p.stdout))
    p = streams([rate_line(200.0, 2.0), rate_line(200.0, 1.0)], ends=[2.0, 1.5])
    record("multistream rate parser: a short window nested in a long one is judged against the longest window (0.50, flagged)",
           fields(p) == ["400.00", "200.00", "200.00", "1", "1.000", "0.5000"], repr(p.stdout))
    p = streams([rate_line(), rate_line()], ends=[2.0, None])
    record("multistream rate parser: a worker without a recorded exit time gives no aggregate and an error",
           fields(p) == ["NA", "200.00", "200.00", "2", "0.000", "0.0000"], repr(p.stdout))
    p = streams([rate_line(), "    Error in isal stateless inflate\n"])
    record("multistream rate parser: a stream that printed Error and no rate -> errors != 0",
           fields(p)[0] == "200.00" and fields(p)[3] != "0", repr(p.stdout))
    p = streams([DEFLATE_LINE + rate_line(), DEFLATE_LINE + rate_line()])
    record("multistream rate parser: a deflate rate line is never taken as the inflate rate",
           fields(p)[:4] == ["400.00", "200.00", "200.00", "0"], repr(p.stdout))
    p = streams([rate_line() + rate_line(300.0), rate_line()])
    record("multistream rate parser: two inflate rate lines in one stream -> errors != 0",
           fields(p)[3] != "0", repr(p.stdout))
    p = streams([rate_line()], n=2)  # two streams were started, only one produced output
    record("multistream rate parser: fewer rates than streams -> two errors (no rate line, count mismatch)",
           fields(p) == ["200.00", "200.00", "200.00", "2", "2.000", "1.0000"], repr(p.stdout))
    p = streams([rate_line(), rate_line()], logged=2)  # two workers exited non-zero after printing a rate
    record("multistream rate parser: worker exit failures counted by the driver are added to the error count",
           fields(p)[:4] == ["400.00", "200.00", "200.00", "2"], repr(p.stdout))

    def raw(rows):
        return "\n".join(rows) + "\n"  # the driver writes data rows only

    def summarizer(rows, extra=()):
        with tempfile.TemporaryDirectory(dir=tmp) as d:
            rp, op = os.path.join(d, "raw.log"), os.path.join(d, "summary.tsv")
            write(d, "raw.log", raw(rows))
            p = run_src(summ_src, [rp, op] + list(extra))
            written = io.open(op, encoding="utf-8").read() if os.path.exists(op) else None
            return p.returncode, p.stdout, p.stderr, written

    paired = []
    for rep in (1, 2, 3):
        for streams_n in ("1", "2"):
            paired.append("/d/a\tbaseline\t%s\trep%s\t400\t400\t400\terr0" % (streams_n, rep))
            paired.append("/d/a\tcandidate\t%s\trep%s\t600\t600\t600\terr0" % (streams_n, rep))
    rc, so, se, wr = summarizer(paired)
    check_rows = [l for l in so.splitlines() if l.startswith("/d/")]
    record("multistream summarizer: paired log -> exit 0, 2 data rows, GEOMEAN, 1.500x, file written",
           rc == 0 and len(check_rows) == 2 and so.count("1.500x") == 3 and wr == so, f"rc={rc} {so!r} {se[-160:]!r}")

    header = so.splitlines()[0] if so else ""
    widths = {l.count("\t") + 1 for l in so.splitlines()}
    record("multistream summarizer: per-stream and scaling-efficiency columns; every row has the header's width",
           header.split("\t") == ["file", "streams", "baseline_agg_MBps", "baseline_per_stream", "baseline_eff",
                                  "candidate_agg_MBps", "candidate_ratio", "candidate_per_stream", "candidate_eff"]
           and widths == {9}, repr(so[:160]))
    row2 = [l for l in check_rows if l.split("\t")[1] == "2"]
    # the fixture keeps the aggregate at 400 for 1 and 2 streams, so the
    # per-stream figure halves and the efficiency is 50% -- by design of the data
    record("multistream summarizer: efficiency = per-stream at N / per-stream at 1 (fixture: 200/400 -> 50.0%)",
           bool(row2) and row2[0].split("\t")[4] == "50.0%" and row2[0].split("\t")[8] == "50.0%", repr(row2))
    slower = []
    for rep in (1, 2):
        slower.append("/d/a\tbaseline\t1\trep%s\t400\t400\t400\terr0" % rep)
        slower.append("/d/a\tbaseline\t2\trep%s\t800\t800\t800\terr0" % rep)
        slower.append("/d/a\tcandidate\t1\trep%s\t600\t600\t600\terr0" % rep)
        slower.append("/d/a\tcandidate\t2\trep%s\t1000\t500\t500\terr0" % rep)
    rc, so, se, wr = summarizer(slower)
    row2 = [l for l in so.splitlines() if l.startswith("/d/a\t2\t")]
    record("multistream summarizer: lower per-stream throughput at 2 streams -> efficiency 83.3%",
           rc == 0 and bool(row2) and row2[0].split("\t")[8] == "83.3%" and row2[0].split("\t")[4] == "100.0%", repr(row2))
    rc, so, se, wr = summarizer([r for r in paired if "\t1\t" not in r])
    row2 = [l for l in so.splitlines() if l.startswith("/d/a\t2\t")]
    record("multistream summarizer: no 1-stream measurement -> efficiency NA",
           rc == 0 and bool(row2) and row2[0].split("\t")[8] == "NA", repr(row2))

    unpaired = [r for r in paired if not r.startswith("/d/a\tcandidate\t2\trep3")]
    rc, so, se, wr = summarizer(unpaired)
    record("multistream summarizer: one candidate rep missing -> exit 1, table still printed, cell named",
           rc == 1 and "not paired across versions" in se and "/d/a/streams=2" in se and "1.500x" in so, f"rc={rc} {se[-200:]!r}")
    rc, so, se, wr = summarizer(unpaired, ["--allow-unpaired"])
    record("multistream summarizer: --allow-unpaired -> exit 0 with a WARNING",
           rc == 0 and "WARNING" in se, f"rc={rc} {se[-160:]!r}")

    # A partially failed run (one stream down) carries an understated aggregate.
    partial = [r for r in paired if not r.startswith("/d/a\tcandidate\t2\trep1")]
    partial.append("/d/a\tcandidate\t2\trep1\t100\t100\t100\terr2")
    rc, so, se, wr = summarizer(partial)
    record("multistream summarizer: err!=0 row with a numeric aggregate is excluded and reported",
           rc == 1 and "excluded from the statistics" in se and "\t100.00\t" not in so, f"rc={rc} {so!r} {se[-220:]!r}")

    allna = [r for r in paired if not r.startswith("/d/a\tcandidate")]
    allna += [r.replace("\t600\t600\t600\terr0", "\tNA\tNA\tNA\terr1") for r in paired if r.startswith("/d/a\tcandidate")]
    rc, so, se, wr = summarizer(allna)
    record("multistream summarizer: every candidate run failed -> exit 1 'no valid sample'",
           rc == 1 and "no valid sample" in se, f"rc={rc} {se[-200:]!r}")
    rc, so, se, wr = summarizer([r for r in paired if r.startswith("/d/a\tcandidate")])
    record("multistream summarizer: no baseline rows -> exit 1", rc == 1 and "baseline not found" in se, f"rc={rc} {se[-120:]!r}")
    with tempfile.TemporaryDirectory(dir=tmp) as d:
        rp, op = os.path.join(d, "raw.log"), os.path.join(d, "summary.tsv")
        write(d, "raw.log", "# comment\nfile\tversion\tstreams\trep\tagg\n" + raw(paired))
        p = run_src(summ_src, [rp, op])
        record("multistream summarizer: tolerates comment and header lines", p.returncode == 0 and "1.500x" in p.stdout,
               f"rc={p.returncode} {p.stderr[-160:]!r}")
    rc, so, se, wr = summarizer([r + "\t0f" * 32 for r in paired])
    record("multistream summarizer: the trailing compressed-stream hash column does not disturb the summary",
           rc == 0 and "1.500x" in so, f"rc={rc} {se[-160:]!r}")


def snippet_at(text, anchor, span):
    """The `span` lines that follow `anchor`."""
    idx = text.find(anchor)
    return "" if idx < 0 else text[idx: idx + span]


def test_structure(tmp):
    # Shell control flow: structure only. These do NOT prove the scripts run.
    with open(os.path.join(SCRIPTS, "bench_inflate_ab.sh"), encoding="utf-8") as handle:
        ab = handle.read()
    record("bench_inflate_ab.sh: shebang on line 1 (structural)", ab.splitlines()[0] == "#!/usr/bin/env bash", ab.splitlines()[0])
    record("bench_inflate_ab.sh: uses set -euo pipefail (structural)", "set -euo pipefail" in ab, "")
    record("bench_inflate_ab.sh: invokes summarize_inflate.py which exists (structural)",
           "summarize_inflate.py" in ab and os.path.isfile(os.path.join(SCRIPTS, "summarize_inflate.py")), "")
    record("bench_inflate_ab.sh: requires --baseline and --candidate (structural)",
           "--baseline" in ab and "--candidate" in ab, "")
    # igzip_perf exits 0 on inflate errors, so "Error" in the output must fail the sample.
    block = snippet_at(ab, 'elif [ "$err" -ne 0 ]; then', 260)
    record("bench_inflate_ab.sh: a run whose output has 'Error' is discarded (NA) and fails the script (structural)",
           'rate="NA"' in block and "FAIL=1" in block, repr(block[:120]))
    call = ab.find('python3 "$SCRIPT_DIR/summarize_inflate.py"')
    record("bench_inflate_ab.sh: errexit off around the summary call, verdict read from PIPESTATUS[0] (structural)",
           call > 0 and ab.rfind("set +e", 0, call) > ab.rfind("set -e", 0, call)
           and "SUM_RC=${PIPESTATUS[0]}" in ab and 'if [ "$SUM_RC" -ne 0 ]' in ab
           and ab.find('exit 4') < ab.find('if [ "$SUM_RC" -ne 0 ]'), "")
    record("bench_inflate_ab.sh: --allow-unpaired is accepted and passed through (structural)",
           '--allow-unpaired) ALLOW_UNPAIRED="--allow-unpaired" ;;' in ab and '$ALLOW_UNPAIRED | tee' in ab, "")

    with open(MULTI, encoding="utf-8") as handle:
        ms = handle.read()
    record("bench_inflate_multistream.sh: shebang on line 1 (structural)", ms.splitlines()[0] == "#!/usr/bin/env bash", ms.splitlines()[0])
    record("bench_inflate_multistream.sh: uses set -euo pipefail (structural)", "set -euo pipefail" in ms, "")
    record("bench_inflate_multistream.sh: any stream error fails the script with exit 4 (structural)",
           'if [ "$er" != "0" ]; then' in ms and "FAIL=1" in ms and "exit 4" in ms, "")
    record("bench_inflate_multistream.sh: summarizer verdict is kept (SUM_RC) and --allow-unpaired passed (structural)",
           '$ALLOW_UNPAIRED <<\'PY\'' in ms and "SUM_RC=$?" in ms and 'if [ "$SUM_RC" -ne 0 ]' in ms
           and ms.find("exit 4") < ms.find('if [ "$SUM_RC" -ne 0 ]'), "")

    # The helpers shared by the two drivers live in one file (review W4); the
    # drivers must source it and must not carry their own copies any more.
    common = os.path.join(SCRIPTS, "bench_common.sh")
    with open(common, encoding="utf-8") as handle:
        cm = handle.read()
    record("bench_common.sh: a sourced library (shebang, says it is not a program, not run by itself)",
           cm.startswith("#!/usr/bin/env bash") and "not a program" in cm and "source" in cm, cm[:80])
    for fn in ("die", "need_value", "find_igzip_perf", "find_lib", "libisal_loaded", "check_arm", "check_igzip_args",
               "check_duration", "hash_stream", "check_compressed_stream", "cpu_in_list", "check_cores", "is_self_check"):
        record(f"bench_common.sh: defines {fn}()", re.search(r"(?m)^" + fn + r"\(\)\s*\{", cm) is not None, "")
    for name, text in (("bench_inflate_ab.sh", ab), ("bench_inflate_multistream.sh", ms)):
        record(f"{name}: sources bench_common.sh and no longer redefines the shared helpers",
               '. "$SCRIPT_DIR/bench_common.sh"' in text
               and re.search(r"(?m)^(die|need_value|find_igzip_perf|find_lib)\(\)\s*\{", text) is None, "")
        record(f"{name}: validates --igzip-args and which libisal each arm loads (review W1/W2)",
               'check_igzip_args "${IGZIP_ARGS[@]}"' in text and 'libisal_loaded' in text
               and 'check_arm "baseline"' in text and 'check_arm "candidate"' in text
               and "load the same libisal" in text, "")
        record(f"{name}: documents its exit codes in the header",
               "# Exit codes:" in text and "4 a run failed" in text and "3 set-up failed" in text, "")
        record(f"{name}: keeps each run's compressed stream (-o) and compares the two arms' hashes before summarizing",
               ' -o "' in text and "check_compressed_stream" in text and "different compressed bytes" in cm
               and "hash_stream" in text, "")
        record(f"{name}: refuses a --duration that is not a whole number of seconds > 0 (atoi, -i 0 skips inflate)",
               'check_duration "$DURATION"' in text and "whole number of seconds" in cm and "atoi" in cm
               and "2147483647" in cm, "")
        record(f"{name}: a compressed stream that cannot be hashed fails the run instead of being skipped as NA",
               {"bench_inflate_ab.sh": "cannot hash", "bench_inflate_multistream.sh": "nohash=$((nohash + 1))"}[name] in text
               and '|| chash="NA"' not in text and '|| h="NA"' not in text, "")
        record(f"{name}: the same-library exception is decided by the build roots, not by the lib directories",
               'is_self_check "$BASELINE" "$CANDIDATE"' in text
               and 'readlink -f "$BASE_LIB")" != "$(readlink -f "$CAND_LIB")"' not in text, "")
    record("bench_common.sh: the duration range is compared with awk, not [ -gt ] (a 20-digit value made [ ] fail as false)",
           "awk -v v=\"$1\" 'BEGIN { exit !(v >= 1 && v <= 2147483647) }'" in cm, "")
    record("run.sh: the shell helpers are executed by the case runner, with accepted and rejected values (not only text-checked)",
           "check_duration" in (open(os.path.join(HERE, "run.sh"), encoding="utf-8").read())
           and "99999999999999999999" in open(os.path.join(HERE, "run.sh"), encoding="utf-8").read(), "")
    record("bench_common.sh: is_self_check compares the canonical build roots",
           'readlink -f "$1")" = "$(readlink -f "$2")"' in cm, "")
    record("bench_common.sh: check_compressed_stream also refuses a clean run whose hash is NA",
           'nohash[$fc] = 1' in cm and '"unhashed", f' in cm, "")
    record("bench_common.sh: -c (cycles/byte) and -o are refused in --igzip-args",
           "*c*)" in cm and "*o*)" in cm and "cycles/byte" in cm, "")
    record("bench_inflate_ab.sh: the hash check receives the err column and runs before the summary",
           'check_compressed_stream "$OUT/raw.log" 2 7 6' in ab
           and ab.find('check_compressed_stream "$OUT/raw.log"') < ab.find('python3 "$SCRIPT_DIR/summarize_inflate.py"'), "")
    record("bench_inflate_multistream.sh: the hash check receives the err column and runs before the summary",
           'check_compressed_stream "$OUT/raw.log" 1 9 8' in ms
           and 0 <= ms.find('check_compressed_stream "$OUT/raw.log"') < ms.find("import math"), "")
    record("bench_inflate_multistream.sh: waits for every worker by PID and counts the ones that failed",
           'for pid in "${pids[@]}"' in ms and 'wait "$pid"' in ms and "failed_workers" in ms
           and "wait || true" not in ms, "")
    # The exit stamp must be taken inside the worker's own subshell: wait is
    # serial, so stamping after wait() gives an early finisher the exit time
    # of an earlier-started worker (review P1).
    worker_block = re.search(
        r'\(\s*\n\s*rc=0\s*\n\s*LD_LIBRARY_PATH=.*?\|\| rc=\$\?\s*\n\s*'
        r'date \+%s\.%N > "\$tmpd/\$i\.end"\s*\n\s*exit "\$rc"\s*\n\s*\)\s*&',
        ms, re.S)
    record("bench_inflate_multistream.sh: the worker exit stamp is taken in the worker's own subshell, before its exit, never after wait()",
           worker_block is not None and 'date +%s.%N > "$tmpd/$k.end"' not in ms, "")
    record("bench_inflate_multistream.sh: the worker subshell hands igzip_perf's exit status back to wait()",
           "|| rc=$?" in ms and 'exit "$rc"' in ms, "")
    record("bench_inflate_multistream.sh: the overlap column keeps four decimals so that the logged value agrees with the gate",
           'ovl = "%.4f" % (common / longest)' in ms and 'ovl = "%.2f"' not in ms, "")
    record("bench_inflate_multistream.sh: records the union window and overlap in raw.log and pre-reads the input",
           '"$win" "$ovl"' in ms and "page cache" in ms, "")
    record("bench_inflate_multistream.sh: validates the CPU list with check_cores (existence, affinity, duplicates, SMT siblings)",
           'check_cores "${CORES[@]}"' in ms and "/sys/devices/system/cpu/cpu$c" not in ms
           and "affinity" in cm and "SMT siblings" in cm, "")
    record("bench_inflate_ab.sh: records exactly one rate line per run, not the last of several (review W2)",
           'n_rates="$(printf' in ab and '[ "$n_rates" -ne 1 ]' in ab and "grep -c" in ab, "")
    record("bench_inflate_multistream.sh: records each core's frequency in env.txt (review W3)",
           "scaling_cur_freq" in ms and "cpuinfo_max_freq" in ms, "")

    # Every scripts/<sibling> the drivers name must exist.
    for name, text in (("bench_inflate_ab.sh", ab), ("bench_inflate_multistream.sh", ms)):
        missing = sorted({m for m in re.findall(r"(?:\$\{?SCRIPTS?\}?/|\./)([A-Za-z0-9_]+\.(?:py|c|sh))", text)
                          if not os.path.isfile(os.path.join(SCRIPTS, m))})
        record(f"{name}: referenced sibling scripts exist (structural)", not missing, ",".join(missing))


def shipped_files():
    for dp, dns, fns in os.walk(SKILL_DIR):
        if "cases" in os.path.relpath(dp, SKILL_DIR).split(os.sep):
            dns[:] = []
            continue
        for f in fns:
            yield os.path.join(dp, f)


def test_skill(tmp):
    with open(os.path.join(SKILL_DIR, "SKILL.md"), encoding="utf-8") as handle:
        skill = handle.read()
    record("SKILL.md: frontmatter name matches directory",
           skill.startswith("---\n") and "name: kpbot-isa-l-gzip-inflate-optimization" in skill
           and os.path.basename(SKILL_DIR) == "kpbot-isa-l-gzip-inflate-optimization"
           and len("kpbot-isa-l-gzip-inflate-optimization") <= 64, os.path.basename(SKILL_DIR))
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
        "scripts/bench_common.sh",
        "scripts/summarize_inflate.py",
        "scripts/verify_dist_formula.py",
    ]:
        record(f"asset exists: {rel}", os.path.isfile(os.path.join(SKILL_DIR, rel)), "")

    missing = [m.group(1) for m in re.finditer(r"`((?:references|scripts)/[^`\s]+)`", skill)
               if not os.path.isfile(os.path.join(SKILL_DIR, m.group(1)))]
    record("SKILL.md: every routed references/scripts path resolves", not missing, ",".join(missing))

    record("SKILL.md: no pointer to skills absent from this repo",
           "vector-experiment-methodology" not in skill and "vector-ut-st-validation" not in skill, "")
    record("SKILL.md: routes CRC kernel work to the sibling skill", "`kpbot-isa-l-crc32-optimization`" in skill, "")
    record("SKILL.md: documents the changed script contracts (pairing, err rows, --asm layout and exit codes)",
           "--allow-unpaired" in skill and "err≠0" in skill and "退出 2" in skill and "§3.5" in skill
           and "scripts/bench_common.sh" in skill, "")
    record("SKILL.md: states the multistream summary carries scaling efficiency",
           "扩展效率" in skill, "")

    with open(os.path.join(SKILL_DIR, "agents", "openai.yaml"), encoding="utf-8") as handle:
        agent = handle.read()
    keys = [l.strip() for l in agent.splitlines() if l.strip() and not l.startswith("#")]
    record("agents/openai.yaml: `interface:` block with display_name / short_description / default_prompt",
           keys[0] == "interface:" and [k.split(":")[0] for k in keys[1:]] == ["display_name", "short_description", "default_prompt"],
           " | ".join(keys))
    record("agents/openai.yaml: default_prompt invokes this skill", "$kpbot-isa-l-gzip-inflate-optimization" in agent, "")

    # Whitespace hygiene: no chat-export artefacts, every file ends with a newline.
    offenders = []
    for path in shipped_files():
        with open(path, encoding="utf-8", newline="") as handle:
            t = handle.read()
        if not t.endswith("\n"):
            offenders.append(os.path.basename(path) + ":no-final-newline")
        if "\r" in t:
            offenders.append(os.path.basename(path) + ":CR")
        if any(l != l.rstrip() for l in t.split("\n")):
            offenders.append(os.path.basename(path) + ":trailing-whitespace")
    record("all shipped files: LF only, no trailing whitespace, final newline", not offenders, ",".join(offenders))

    internal = re.compile(r"FuyaoV200|hucheng|docs/patches|feature/isa-l|v5r9c10|HI1650|Kp_Vector_Skills|install_skill_group|内部仓")
    leaks = []
    for path in shipped_files():
        with open(path, encoding="utf-8") as handle:
            m = internal.search(handle.read())
        if m:
            leaks.append("%s:%s" % (os.path.basename(path), m.group(0)))
    record("shipped files name no internal repo, branch, commit, person or machine model", not leaks, ",".join(leaks))

    with open(os.path.join(SKILL_DIR, "references", "inflate-case-evidence.md"), encoding="utf-8") as handle:
        ev = handle.read()
    record("inflate-case-evidence.md: historical numbers are tagged [unverified] and the source is described as not in this repo",
           ev.count("[unverified]") >= 2 and "本仓库不含" in ev and "`ae0d69f4`" not in ev, "")
    with open(os.path.join(SKILL_DIR, "references", "inflate-benchmark-and-validation.md"), encoding="utf-8") as handle:
        bv = handle.read()
    record("inflate-benchmark-and-validation.md: states that igzip_perf exits 0 on inflate errors",
           "退出码 0 结束" in bv, "")

    # Content errors reported in review, kept as regression checks.
    with open(os.path.join(SKILL_DIR, "references", "inflate-architecture-and-source.md"), encoding="utf-8") as handle:
        arch = handle.read()
    with open(os.path.join(SKILL_DIR, "references", "inflate-optimization-candidates.md"), encoding="utf-8") as handle:
        cands = handle.read()
    record("references: name no identifier that is absent from ISA-L 2.32.1 (inflate_stream, crc_out)",
           "inflate_stream" not in arch + cands and "crc_out" not in arch + cands, "")
    record("inflate-architecture-and-source.md: the streaming row is isal_inflate",
           "| `isal_inflate` | 流式解压本体" in arch, "")
    record("inflate-benchmark-and-validation.md: -d 0 is not described as 'skip' (deflate still runs once)",
           "| `-d <time>` | deflate 基准秒数；0 表示只压缩一次、不做计时（仍会输出 deflate 行，压缩流照常生成） |" in bv
           and "deflate 基准秒数，0 表示跳过" not in bv, "")
    record("inflate-benchmark-and-validation.md: documents the --asm table layout and the script exit codes",
           "dist_scalar_lookup" in bv and "start_lo" in bv and "### 3.5" in bv and "退出码" in bv, "")
    # Content errors from the second review round, kept as regression checks.
    record("inflate-architecture-and-source.md: _NO_HDR_VER is described as verifying the trailer checksum",
           "`_NO_HDR_VER` 还会校验紧跟在 deflate 数据之后的 trailer" in arch and "不验证 header 版本/校验" not in arch, "")
    record("inflate-benchmark-and-validation.md: no longer points external pre-compressed streams at igzip_inflate_test",
           "compress2" in bv and "或 `igzip_inflate_test`，不要误用" not in bv, "")
    record("inflate-benchmark-and-validation.md: documents atoi, the common window (not the union span), the int bound and the build-root self-check rule",
           "atoi" in bv and "共同窗口" in bv and "`overlap` ≥ 0.8" in bv and "2147483647" in bv and "构建根目录" in bv
           and "并集" not in bv, "")
    record("inflate-benchmark-and-validation.md: states where the hash column sits in each raw.log and how conditional compilation is handled",
           "第 7 列" in bv and "第 9 列" in bv and "预处理" in bv and "`#if 0`" in bv, "")
    record("references: the three duplicated passages are replaced by pointers",
           "原因见 `inflate-benchmark-and-validation.md` §3.1" in ev and "单列在 §9" in cands and "不再重复" in cands
           and "会跳过 inflate，校验必须" not in ev, "")
    record("inflate-case-evidence.md: corpus size is stated consistently (57 files everywhere)",
           "57 文件" in ev and "58 文件" not in ev, "")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        test_summarize_inflate(tmp)
    with tempfile.TemporaryDirectory() as tmp:
        test_verify_dist_formula(tmp)
    with tempfile.TemporaryDirectory() as tmp:
        test_embedded_python(tmp)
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
