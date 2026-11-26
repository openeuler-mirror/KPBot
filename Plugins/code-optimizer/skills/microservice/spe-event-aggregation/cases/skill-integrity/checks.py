#!/usr/bin/env python3
"""Tier-A integrity checks for spe-event-aggregation skill.

Groups:
  static    frontmatter / assets / methodology anchors / sensitive scan
  contract  functional tests of spe_aggr.sh exit-code & parsing contract
            (exit 2 param/missing-file, exit 1 no-sample/no-event, exit 0 ok,
            exact comm matching, hyphenated comm not confused with events)
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[2]
SKILL_MD = SKILL_DIR / "SKILL.md"
REFS_DIR = SKILL_DIR / "references"
SCRIPT = SKILL_DIR / "scripts" / "spe_aggr.sh"
RESULTS = Path(__file__).resolve().parent / "results" / "result.json"

failures = []
checks = 0


def ok():
    global checks
    checks += 1


def fail(msg):
    failures.append(msg)


def bash_exe():
    exe = shutil.which("bash")
    if exe:
        return exe
    for c in (r"C:\Program Files\Git\bin\bash.exe",
              r"C:\Program Files\Git\usr\bin\bash.exe"):
        if Path(c).is_file():
            return c
    return None


def redact(s):
    return re.sub(r"(password|token|secret|api_key|client_secret)[^,\s]*",
                  r"\1=***", s, flags=re.I)


# ---------------- static ----------------
text = SKILL_MD.read_text(encoding="utf-8")
fm = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
if not fm:
    fail("no frontmatter")
else:
    name = re.search(r"^name:\s*(\S+)", fm.group(1), re.M)
    if not name or name.group(1) != SKILL_DIR.name:
        fail("name mismatch")
    else:
        ok()
    if re.search(r"^description:\s*\S", fm.group(1), re.M | re.DOTALL):
        ok()
    else:
        fail("missing description")

links = re.findall(r"\]\(((?:references|scripts)/[^)]+)\)", text)
if len(links) < 2:
    fail(f"links <2: {len(links)}")
else:
    ok()
for t in links:
    if (SKILL_DIR / t).is_file():
        ok()
    else:
        fail(f"broken: {t}")
for t in ("references/aggregation-guide.md", "scripts/spe_aggr.sh"):
    if (SKILL_DIR / t).is_file():
        ok()
    else:
        fail(f"missing: {t}")

corpus = text + "\n" + "\n".join(
    p.read_text(encoding="utf-8") for p in sorted(REFS_DIR.glob("*.md")))
for a in ["操作量加权", "arm-spe-analysis", "period", "l1d-miss", "交叉验证"]:
    if a in corpus:
        ok()
    else:
        fail(f"anchor: {a!r}")

# ---------------- sensitive scan (SKILL.md + references + scripts + evals) ----------------
SENSITIVE = [
    (re.compile(r"\b(10|172\.(?:1[6-9]|2\d|3[01]))\.\d+\.\d+\b"), "private IP"),
    (re.compile(r"\b192\.168\.\d+\.\d+\b"), "private IP"),
    (re.compile(r"\b169\.254\.\d+\.\d+\b"), "link-local IP"),
    (re.compile(r"\b100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d+\.\d+\b"), "CGNAT IP"),
    (re.compile(r"\b(?:f[cd][0-9a-f]{2}|fe[89ab])[0-9a-f:]+\b", re.I), "private IPv6"),
    (re.compile(r"(?i)password\s*[=:]\s*\S+"), "credential"),
    (re.compile(r"(?i)(api_?key|secret_?key|client_secret|access_token)\s*[=:]\s*\S+"), "credential"),
    (re.compile(r"(?i)authorization\s*[:=]\s*(bearer|basic)\s+\S+"), "auth header"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "private key"),
    (re.compile(r"/home/[a-z][a-z0-9_-]+/"), "home path"),
    (re.compile(r"/root/[a-z][a-z0-9_-]*/"), "root path"),
    (re.compile(r"[A-Z]:[/\\]Users[/\\]"), "Windows user path"),
    (re.compile(r"(?i)\bsshpass\b"), "sshpass"),
]
scan_targets = [SKILL_MD]
scan_targets += sorted(REFS_DIR.glob("*.md"))
scan_targets += sorted((SKILL_DIR / "scripts").glob("*")) if (SKILL_DIR / "scripts").is_dir() else []
scan_targets += sorted((SKILL_DIR / "evals").glob("*.json")) if (SKILL_DIR / "evals").is_dir() else []
sensitive_hits = 0
for path in scan_targets:
    if not path.is_file():
        continue
    try:
        body = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        fail(f"not utf-8: {path.name}")
        continue
    for pat, label in SENSITIVE:
        for m in pat.finditer(body):
            fail(f"{label}: {path.name}: {redact(m.group(0))!r}")
            sensitive_hits += 1
if sensitive_hits == 0:
    ok()
if len(scan_targets) >= 3:
    ok()
else:
    fail(f"sensitive scan scope too small: {len(scan_targets)} files")

# ---------------- functional contract tests ----------------
bash = bash_exe()
if not bash:
    fail("bash not found")
else:
    def run_aggr(*args):
        return subprocess.run([bash, str(SCRIPT)] + list(args),
                              capture_output=True, text=True, timeout=120,
                              encoding="utf-8", errors="replace")

    def expect(desc, want_rc, *args, contains=None, not_contains=None):
        r = run_aggr(*args)
        if r.returncode == want_rc:
            out = r.stdout + r.stderr
            if contains and contains not in out:
                fail(f"{desc}: rc ok but missing {contains!r}")
                return
            if not_contains and not_contains in out:
                fail(f"{desc}: rc ok but contains {not_contains!r}")
                return
            ok()
        else:
            fail(f"{desc}: expected exit {want_rc}, got {r.returncode}")

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        sample = tmp / "spe.txt"
        sample.write_text("\n".join([
            "mybench 1234 12345.678901:    l1d-miss:  7f00c0001234 main+0x34 (/app/bench)",
            "mybench 1234 12345.679001:    l1d-miss:  7f00c0001240 main+0x34 (/app/bench)",
            "mybench 1234 12345.680001:    llc-miss:  7f00c0001250 helper+0x10 (/app/bench)",
            "mybench-helper 9999 12345.681001: l1d-miss: 7f00c0001260 evil+0x0 (/app/bench)",
            "mybench 1234 12345.682001:    branch-miss: 7f00c0001270 main+0x50 (/app/bench)",
            "my-bench2 555 12345.683001:   memory:   7f00c0001280 foo+0x0 (/app/x)",
            "mybench 1234 12345.684001:    l1d-access: 7f00c0001290 bar+0x0 (/app/bench)",
        ]) + "\n", encoding="utf-8", newline="\n")
        empty = tmp / "empty.txt"
        empty.write_text("", encoding="utf-8")
        garbage = tmp / "garbage.txt"
        garbage.write_text("hello world\nhello world\n", encoding="utf-8")

        r = run_aggr()
        if r.returncode == 2:
            ok()
        else:
            fail(f"no-arg: expected exit 2, got {r.returncode}")

        expect("missing file -> 2", 2, str(tmp / "nonexist.txt"))
        expect("bad topN -> 2", 2, str(sample), "mybench", "abc")
        expect("topN=0 -> 2", 2, str(sample), "mybench", "0")
        expect("empty file -> 1", 1, str(empty))
        expect("garbage (no event token) -> 1", 1, str(garbage))
        expect("wrong proc -> 1", 1, str(sample), "nosuchproc", "10")

        r = run_aggr(str(sample), "mybench", "10")
        if r.returncode != 0:
            fail(f"happy path: expected 0, got {r.returncode}")
        else:
            out = r.stdout
            prob = []
            if "evil+0x0" in out:
                prob.append("prefix leak: mybench-helper counted")
            if "      2 l1d-miss" not in out:
                prob.append("event census wrong")
            if "      2 main+0x34" not in out:
                prob.append("function aggregation wrong")
            if prob:
                fail("happy path content: " + "; ".join(prob))
            else:
                ok()

        r = run_aggr(str(sample), "my-bench2", "10")
        if r.returncode != 0 or "      1 memory" not in (r.stdout + r.stderr):
            fail(f"hyphen comm: rc={r.returncode}, out={r.stdout.splitlines()[:4]}")
        else:
            ok()

# report
result = {"skill": SKILL_DIR.name, "case": "skill-integrity",
          "pass": not failures, "checks": checks, "failures": failures}
RESULTS.parent.mkdir(parents=True, exist_ok=True)
RESULTS.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
print(json.dumps(result, ensure_ascii=False, indent=2))
sys.exit(0 if not failures else 1)
