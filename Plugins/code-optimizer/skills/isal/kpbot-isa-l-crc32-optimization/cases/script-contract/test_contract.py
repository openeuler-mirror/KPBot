# Tier-A contract tests for kpbot-isa-l-crc32-optimization.
#
# Behavioural checks run summarize_crc.py for real (python3 stdlib only):
# medians, paired ratios, geometric means, size ordering, failure paths,
# pairing completeness. The shell driver and the C microbenchmark cannot be
# executed in a python-only case, so for those files only STRUCTURAL checks
# are made (shebang, quoted snippets, referenced files exist). Structural
# checks do not prove the scripts run.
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
    return subprocess.run([sys.executable, "-B", os.path.join(SCRIPTS, script)] + args,
                          capture_output=True, text=True, encoding="utf-8")


def write(tmp, name, text):
    path = os.path.join(tmp, name)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def data_rows(out):
    return [l for l in out.splitlines() if l.startswith(("warm\t", "cold\t"))]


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
    record("summarize_crc: exit 0 on a valid, fully paired raw log", p.returncode == 0, f"rc={p.returncode} {p.stderr[:160]}")
    rows_out = data_rows(p.stdout)
    record("summarize_crc: one row per (mode,size)", len(rows_out) == 6, p.stdout)

    geomean_lines = [l for l in p.stdout.splitlines() if l.startswith("GEOMEAN")]
    record("summarize_crc: per-(mode,func) and overall GEOMEAN rows",
           len(geomean_lines) == 3 and any("\tALL\tALL\t" in l for l in geomean_lines),
           "\n".join(geomean_lines))
    record("summarize_crc: paired ratio is 2.000x on every data and GEOMEAN row",
           all(l.endswith("2.000x") for l in rows_out + geomean_lines), p.stdout)
    record("summarize_crc: baseline median absolute MB/s reported", "\t1000.00\t" in p.stdout, p.stdout)
    record("summarize_crc: --out file matches stdout",
           os.path.isfile(out) and open(out, encoding="utf-8").read() == p.stdout, "")
    record("summarize_crc: no warnings on a clean log", p.stderr.strip() == "", p.stderr)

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

    # Sizes may be spelled "4K" or "4096" in one log: ordered by byte count,
    # original spelling kept, and no crash on the mixed int/str sort.
    rows = ["version,rep,func,size,mode,MBps"]
    for size in ("65536", "4K", "1024"):
        rows.append(f"baseline,rep1,crc32_ieee,{size},warm,1000")
        rows.append(f"candidate,rep1,crc32_ieee,{size},warm,2000")
    raw = write(tmp, "mixed.log", "\n".join(rows) + "\n")
    p = run_py("summarize_crc.py", [raw])
    record("summarize_crc: mixed '4K'/'4096' spellings sort by bytes and do not crash",
           p.returncode == 0 and [r.split("\t")[2] for r in data_rows(p.stdout)] == ["1024", "4K", "65536"],
           f"rc={p.returncode} {p.stderr[-160:]}")

    # Pairing: 3 baseline reps vs 2 candidate reps must not pass silently.
    rows = ["version,rep,func,size,mode,MBps"]
    for rep, mbps in ((1, 1000), (2, 1000), (3, 1000)):
        rows.append(f"baseline,rep{rep},crc32_ieee,1024,warm,{mbps}")
    for rep in (1, 2):
        rows.append(f"candidate,rep{rep},crc32_ieee,1024,warm,3000")
    raw = write(tmp, "unpaired.log", "\n".join(rows) + "\n")
    p = run_py("summarize_crc.py", [raw])
    record("summarize_crc: unbalanced reps -> exit 1, table still printed, cell named",
           p.returncode == 1 and "3.000x" in p.stdout
           and "not paired across versions" in p.stderr and "crc32_ieee/1024/warm" in p.stderr,
           f"rc={p.returncode} stderr={p.stderr[-200:]}")
    p = run_py("summarize_crc.py", [raw, "--allow-unpaired"])
    record("summarize_crc: --allow-unpaired -> exit 0 with a WARNING",
           p.returncode == 0 and "WARNING" in p.stderr, f"rc={p.returncode} {p.stderr[-160:]}")

    # A version whose every row is NA has no sample at all.
    raw = write(tmp, "noversion.log", "\n".join([
        "baseline,rep1,crc32_ieee,1024,warm,500",
        "candidate,rep1,crc32_ieee,1024,warm,NA",
    ]) + "\n")
    p = run_py("summarize_crc.py", [raw])
    record("summarize_crc: version with only NA rows -> exit 1 'no valid sample'",
           p.returncode == 1 and "no valid sample" in p.stderr, f"rc={p.returncode} {p.stderr[-160:]}")

    # Failure paths.
    raw = write(tmp, "empty.log", "# nothing here\n")
    p = run_py("summarize_crc.py", [raw])
    record("summarize_crc: no rows -> exit 1", p.returncode == 1, f"rc={p.returncode}")

    raw = write(tmp, "nobase.log", "candidate,rep1,crc32_ieee,1024,warm,500\n")
    p = run_py("summarize_crc.py", [raw])
    record("summarize_crc: baseline version absent -> exit 1", p.returncode == 1, f"rc={p.returncode}")

    p = run_py("summarize_crc.py", ["--help"])
    record("summarize_crc: --help exits 0 and documents --allow-unpaired",
           p.returncode == 0 and "--allow-unpaired" in p.stdout and "usage" in p.stdout.lower(), p.stdout[:120])


def skill_text():
    with open(os.path.join(SKILL_DIR, "SKILL.md"), encoding="utf-8") as handle:
        return handle.read()


def test_structure(tmp):
    # Shell/C files: structure only. These do NOT prove the code runs.
    with open(os.path.join(SCRIPTS, "bench_crc_ab.sh"), encoding="utf-8") as handle:
        text = handle.read()
    lines = text.splitlines()
    record("bench_crc_ab.sh: shebang on line 1 (structural)", lines[0] == "#!/usr/bin/env bash", lines[0] if lines else "")
    record("bench_crc_ab.sh: uses set -euo pipefail (structural)", "set -euo pipefail" in text, "")
    record("bench_crc_ab.sh: compiles crc_bench.c which exists (structural)",
           "crc_bench.c" in text and os.path.isfile(os.path.join(SCRIPTS, "crc_bench.c")), "")
    record("bench_crc_ab.sh: invokes summarize_crc.py which exists (structural)",
           "summarize_crc.py" in text and os.path.isfile(os.path.join(SCRIPTS, "summarize_crc.py")), "")
    record("bench_crc_ab.sh: keeps a failed run's stderr under $OUT (structural; $TMP is deleted on exit)",
           'cp "$TMP/$ver.$r.err" "$OUT/failed-$ver.rep$r.err"' in text
           and 'see $OUT/failed-$ver.rep$r.err' in text, "")
    call = text.find('python3 "$SCRIPT_DIR/summarize_crc.py"')
    record("bench_crc_ab.sh: errexit off around the summary call, verdict read from PIPESTATUS[0] (structural)",
           call > 0 and text.rfind("set +e", 0, call) > text.rfind("set -e", 0, call)
           and "SUM_RC=${PIPESTATUS[0]}" in text and 'if [ "$SUM_RC" -ne 0 ]' in text, "")
    record("bench_crc_ab.sh: --allow-unpaired is accepted and passed through (structural)",
           '--allow-unpaired) ALLOW_UNPAIRED="--allow-unpaired" ;;' in text
           and '$ALLOW_UNPAIRED | tee "$OUT/summary.txt"' in text, "")

    with open(os.path.join(SCRIPTS, "crc_bench.c"), encoding="utf-8") as handle:
        csrc = handle.read()
    # `int` and `main(...)` sit on separate lines in this source.
    record("crc_bench.c: declares main() (structural)", any(l.startswith("main(") for l in csrc.splitlines()), "")
    for func in ("crc32_ieee", "crc32_gzip_refl", "crc32_iscsi"):
        record(f"crc_bench.c: references {func} (structural)", func in csrc, "")
    record("crc_bench.c: prints the size column as a byte count, so the summarizer sees digits (structural)",
           '%s,%zu,warm,' in csrc and '%s,%zu,cold,' in csrc, "")
    record("crc_bench.c: crc32_iscsi keeps its 'int len' ABI and is capped at INT_MAX (structural)",
           "(int) len" in csrc and "INT_MAX" in csrc, "")
    record("crc_bench.c: the page rounding and the extra page are checked against size_t before the allocation (no wrap to 0)",
           "SIZE_MAX - 2 * 4096" in csrc and "too large to allocate" in csrc
           and csrc.find("too large to allocate") < csrc.find("aligned_alloc(4096"), "")
    record("crc_bench.c: a size is checked after its unit is applied and must be at least 1 byte (no divide by zero in cold mode)",
           "!(value >= 1.0)" in csrc and "must be at least 1 byte after its unit" in csrc
           and "too many or too large" not in csrc, "")
    record("bench_crc_ab.sh: checks which libisal each arm loads (same-library gate, review W1)",
           "libisal_loaded" in text and 'check_arm "baseline"' in text and "load the same libisal" in text
           and "BASE_LOADED=" in text, "")
    record("bench_crc_ab.sh: documents its exit codes in the header",
           "# Exit codes:" in text and "4 a run failed" in text, "")
    record("bench_crc_ab.sh: refuses --duration <= 0 before building",
           "--duration must be a number of seconds > 0" in text, "")
    record("bench_crc_ab.sh: the same-library exception is decided by the build roots, not by the lib directories",
           'readlink -f "$BASELINE")" != "$(readlink -f "$CANDIDATE")"' in text
           and 'readlink -f "$BASE_LIB")" != "$(readlink -f "$CAND_LIB")"' not in text, "")
    record("bench_crc_ab.sh: stays self-contained (does not source the inflate skill's helpers)",
           "bench_common.sh" not in text, "")
    record("skill id follows the kpbot- prefix rule for user-facing entries and matches its directory",
           "name: kpbot-isa-l-crc32-optimization" in skill_text()
           and os.path.basename(SKILL_DIR) == "kpbot-isa-l-crc32-optimization"
           and len("kpbot-isa-l-crc32-optimization") <= 64, os.path.basename(SKILL_DIR))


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
           skill.startswith("---\n") and "name: kpbot-isa-l-crc32-optimization" in skill, "")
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
    missing = [m.group(1) for m in re.finditer(r"`((?:references|scripts)/[^`\s]+)`", skill)
               if not os.path.isfile(os.path.join(SKILL_DIR, m.group(1)))]
    record("SKILL.md: every routed references/scripts path resolves", not missing, ",".join(missing))

    record("SKILL.md: no pointer to skills absent from this repo",
           "vector-experiment-methodology" not in skill and "vector-ut-st-validation" not in skill, "")
    record("SKILL.md: documents the pairing contract of summarize_crc.py",
           "--allow-unpaired" in skill and "完全配对" in skill, "")

    # openai.yaml follows the nested `interface:` schema used by the other skills.
    with open(os.path.join(SKILL_DIR, "agents", "openai.yaml"), encoding="utf-8") as handle:
        agent = handle.read()
    keys = [l.strip() for l in agent.splitlines() if l.strip() and not l.startswith("#")]
    record("agents/openai.yaml: `interface:` block with display_name / short_description / default_prompt",
           keys[0] == "interface:" and [k.split(":")[0] for k in keys[1:]] == ["display_name", "short_description", "default_prompt"],
           " | ".join(keys))
    record("agents/openai.yaml: default_prompt invokes this skill", "$kpbot-isa-l-crc32-optimization" in agent, "")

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

    # Nothing that names the source project may leak into the published skill.
    internal = re.compile(r"FuyaoV200|hucheng|docs/patches|feature/isa-l|v5r9c10|HI1650|Kp_Vector_Skills|\b[0-9a-f]{8}\b.*→|内部仓")
    leaks = []
    for path in shipped_files():
        with open(path, encoding="utf-8") as handle:
            t = handle.read()
        m = internal.search(t)
        if m:
            leaks.append("%s:%s" % (os.path.basename(path), m.group(0)))
    record("shipped files name no internal repo, branch, commit, person or machine model", not leaks, ",".join(leaks))

    with open(os.path.join(SKILL_DIR, "references", "crc32-case-evidence.md"), encoding="utf-8") as handle:
        ev = handle.read()
    record("crc32-case-evidence.md: historical numbers are tagged [unverified] and the source is described as not in this repo",
           ev.count("[unverified]") >= 2 and "本仓库不含" in ev, "")
    with open(os.path.join(SKILL_DIR, "references", "crc32-benchmark-and-validation.md"), encoding="utf-8") as handle:
        bv = handle.read()
    record("crc32-benchmark-and-validation.md: names the real 2.32.1 raid tests instead of raid/raid_test alone",
           "raid/xor_gen_test" in bv and "raid/pq_check_test" in bv, "")
    record("crc32-benchmark-and-validation.md: documents the build-root self-check rule and the size floor",
           "构建根目录" in bv and "不小于 1 字节" in bv, "")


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
