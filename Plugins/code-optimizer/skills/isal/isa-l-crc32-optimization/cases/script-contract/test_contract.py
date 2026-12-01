# Tier-A contract tests for isa-l-crc32-optimization.
#
# Behavioural checks run summarize_crc.py for real (python3 stdlib only).
# The shell driver and the C microbenchmark cannot be executed in a
# python-only case, so for those files only STRUCTURAL checks are made
# (shebang on line 1, paths they reference exist). Structural checks do
# not prove the scripts run.
#
# Prints "PYTEST_SUMMARY: {json}" on the last line.

import json
import os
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


def test_summarize_crc(tmp):
    # 2 reps x 3 sizes x 2 modes, candidate exactly 2x baseline -> 2.000x.
    rows = ["version,rep,func,size,mode,MBps"]
    for mode in ("warm", "cold"):
        for size in ("1024", "4096", "65536"):
            for rep in (1, 2):
                rows.append(f"baseline,rep{rep},crc32_gzip_refl,{size},{mode},1000")
                rows.append(f"candidate,rep{rep},crc32_gzip_refl,{size},{mode},2000")
    raw = write(tmp, "raw.log", "\n".join(rows) + "\n")
    out = os.path.join(tmp, "summary.tsv")

    p = run_py("summarize_crc.py", [raw, "--baseline", "baseline", "--out", out])
    record("summarize_crc: exit 0 on a valid raw log", p.returncode == 0, f"rc={p.returncode} {p.stderr[:120]}")
    data_rows = [l for l in p.stdout.splitlines() if l.startswith(("warm\t", "cold\t"))]
    record("summarize_crc: one row per (mode,size)", len(data_rows) == 6, p.stdout)

    geomean_lines = [l for l in p.stdout.splitlines() if l.startswith("GEOMEAN")]
    record("summarize_crc: per-(mode,func) and overall GEOMEAN rows",
           len(geomean_lines) == 3 and any("\tALL\tALL\t" in l for l in geomean_lines),
           "\n".join(geomean_lines))
    record("summarize_crc: paired ratio is 2.000x (median over reps)",
           p.stdout.count("2.000x") == 9, p.stdout)
    record("summarize_crc: baseline median absolute MB/s reported", "\t1000.00\t" in p.stdout, p.stdout)
    record("summarize_crc: --out file matches stdout",
           os.path.isfile(out) and open(out, encoding="utf-8").read() == p.stdout, "")

    # Median over an odd number of reps must pick the middle value, not the mean.
    rows = ["version\trep\tfunc\tsize\tmode\tMBps"]
    for rep, mbps in ((1, 1000), (2, 3000), (3, 9000)):
        rows.append(f"baseline\trep{rep}\tcrc32_iscsi\t4096\twarm\t{mbps}")
        rows.append(f"candidate\trep{rep}\tcrc32_iscsi\t4096\twarm\t6000")
    raw = write(tmp, "odd.log", "\n".join(rows) + "\n")
    p = run_py("summarize_crc.py", [raw])
    record("summarize_crc: odd reps -> median, not mean (3000.00 and 2.000x)",
           "\t3000.00\t" in p.stdout and "2.000x" in p.stdout and "4333" not in p.stdout, p.stdout)

    # Tab-separated input and the 'repN' prefix are both handled (used above);
    # comment lines, blank lines and NA rows are ignored.
    raw = write(tmp, "noise.log", "\n".join([
        "# comment",
        "",
        "baseline,rep1,crc32_ieee,1024,warm,500",
        "candidate,rep1,crc32_ieee,1024,warm,NA",
        "candidate,rep1,crc32_ieee,1024,warm,750",
    ]) + "\n")
    p = run_py("summarize_crc.py", [raw])
    record("summarize_crc: comments/blank/NA rows ignored, ratio 1.500x",
           p.returncode == 0 and "1.500x" in p.stdout, f"rc={p.returncode} {p.stdout}")

    # Failure paths.
    raw = write(tmp, "empty.log", "# nothing here\n")
    p = run_py("summarize_crc.py", [raw])
    record("summarize_crc: no rows -> exit 1", p.returncode == 1, f"rc={p.returncode}")

    raw = write(tmp, "nobase.log", "candidate,rep1,crc32_ieee,1024,warm,500\n")
    p = run_py("summarize_crc.py", [raw])
    record("summarize_crc: baseline version absent -> exit 1", p.returncode == 1, f"rc={p.returncode}")

    p = run_py("summarize_crc.py", [os.path.join(tmp, "does-not-exist.log")])
    record("summarize_crc: missing raw log -> non-zero exit", p.returncode != 0, f"rc={p.returncode}")


def test_structure(tmp):
    # Shell/C files: structure only. These do NOT prove the code runs.
    bench = os.path.join(SCRIPTS, "bench_crc_ab.sh")
    with open(bench, encoding="utf-8") as handle:
        text = handle.read()
    lines = text.splitlines()
    record("bench_crc_ab.sh: shebang on line 1 (structural)", lines[0] == "#!/usr/bin/env bash", lines[0] if lines else "")
    record("bench_crc_ab.sh: uses set -euo pipefail (structural)", "set -euo pipefail" in text, "")
    record("bench_crc_ab.sh: compiles crc_bench.c which exists (structural)",
           "crc_bench.c" in text and os.path.isfile(os.path.join(SCRIPTS, "crc_bench.c")), "")
    record("bench_crc_ab.sh: invokes summarize_crc.py which exists (structural)",
           "summarize_crc.py" in text and os.path.isfile(os.path.join(SCRIPTS, "summarize_crc.py")), "")

    with open(os.path.join(SCRIPTS, "crc_bench.c"), encoding="utf-8") as handle:
        csrc = handle.read()
    # `int` and `main(...)` sit on separate lines in this source, so match the
    # declaration on its own line rather than assuming `int main(` on one line.
    record("crc_bench.c: declares main() (structural)", any(l.startswith("main(") for l in csrc.splitlines()), "")
    for func in ("crc32_ieee", "crc32_gzip_refl", "crc32_iscsi"):
        record(f"crc_bench.c: references {func} (structural)", func in csrc, "")


def test_skill(tmp):
    with open(os.path.join(SKILL_DIR, "SKILL.md"), encoding="utf-8") as handle:
        skill = handle.read()
    record("SKILL.md: frontmatter name matches directory",
           skill.startswith("---\n") and "name: isa-l-crc32-optimization" in skill, "")
    record("SKILL.md: description states scope and exclusions",
           "description:" in skill and "不负责" in skill, "")

    for rel in [
        "agents/openai.yaml",
        "references/crc32-source-map.md",
        "references/crc32-benchmark-and-validation.md",
        "references/crc32-optimization-candidates.md",
        "references/crc32-case-evidence.md",
        "scripts/bench_crc_ab.sh",
        "scripts/crc_bench.c",
        "scripts/summarize_crc.py",
    ]:
        record(f"asset exists: {rel}", os.path.isfile(os.path.join(SKILL_DIR, rel)), "")

    # Every `references/...` and `scripts/...` path named in SKILL.md must resolve.
    import re
    missing = []
    for m in re.finditer(r"`((?:references|scripts)/[^`\s]+)`", skill):
        if not os.path.isfile(os.path.join(SKILL_DIR, m.group(1))):
            missing.append(m.group(1))
    record("SKILL.md: every routed references/scripts path resolves", not missing, ",".join(missing))

    record("SKILL.md: no pointer to skills absent from this repo",
           "vector-experiment-methodology" not in skill and "vector-ut-st-validation" not in skill, "")

    with open(os.path.join(SKILL_DIR, "agents", "openai.yaml"), encoding="utf-8") as handle:
        agent = handle.read()
    record("agents/openai.yaml: default_prompt invokes this skill", "$isa-l-crc32-optimization" in agent, "")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        test_summarize_crc(tmp)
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
