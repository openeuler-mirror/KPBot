#!/usr/bin/env python3
"""Tier-A integrity checks for the openviking-sve-optimization knowledge skill.

Validates that the skill stays well-formed and that the SVE/SVE2 split cannot
regress:
  1. SKILL.md frontmatter: name matches the skill directory, description
     present and carrying the trigger keywords
  2. every references/*.md link in SKILL.md resolves on disk
  3. ISA invariants: svdot_s32 is documented as SVE base (__ARM_FEATURE_SVE,
     HWCAP_SVE) with a scalar fallback, svaddv_s32 returns int64_t, and
     SVE2-only intrinsics (svqxtnb) keep their own __ARM_FEATURE_SVE2 /
     HWCAP2_SVE2 gate
  4. script references in the docs resolve in the installed layout; bare
     scripts/... references are rejected in favor of
     "cd <pipeline_root>/skills/<skill> && python3 scripts/..." commands
  5. scenario routing: the vectordb DOMAIN.md member table and
     vector-search-optimize reference this skill (only when they are
     installed alongside it)
  6. no sensitive content (private IPs, credentials, personal home paths)

Writes results/result.json; exits non-zero on any failure.
"""

import json
import re
import sys
from pathlib import Path

CASE_DIR = Path(__file__).resolve().parent
SKILL_DIR = CASE_DIR.parents[1]
SKILL_MD = SKILL_DIR / "SKILL.md"
REFS_DIR = SKILL_DIR / "references"
RESULTS = CASE_DIR / "results" / "result.json"


def find_plugin_root(start):
    for candidate in [start, *start.parents]:
        if (candidate / "skills").is_dir():
            return candidate
    return start


PLUGIN_ROOT = find_plugin_root(SKILL_DIR)
# The skill lives either under a package's skills/ tree (installed or legacy
# layout) or flat in skills/domains/vectordb-ann/ (the domain layout). In the
# latter case the domain directory is where the sibling skills are, and the
# repository root is found by the catalog.
SKILLS_ROOT = PLUGIN_ROOT / "skills" if (PLUGIN_ROOT / "skills").is_dir() else SKILL_DIR.parent
REPO_ROOT = next((c for c in [SKILL_DIR, *SKILL_DIR.parents] if (c / "catalog" / "skills.json").is_file()), None)

TRIGGER_WORDS = ["OpenViking", "SVE", "space_l2", "space_ip", "space_int8"]

ANCHORS = [
    "svdot_s32",
    "int64_t svaddv_s32",
    "__ARM_FEATURE_SVE",
    "HWCAP_SVE",
    "ov_sve_available",
    "OV_HAVE_SVE_RUNTIME",
    "ov_inner_product_int8_dot_sve",
    "inner_product_int8_scalar",
    "svwhilelt_b8_u64",
    "svqxtnb",
    "__ARM_FEATURE_SVE2",
    "HWCAP2_SVE2",
    "ov_sve2_available",
    "<pipeline_root>/skills/arm-instructions-query",
]

QUALIFIED_SCRIPT_RE = re.compile(
    r"(?<![\w./-])(?:<pipeline_root>/)?(skills/[A-Za-z0-9_.-]+/scripts/[A-Za-z0-9_.-]+\.(?:py|sh))")
CD_SCRIPT_RE = re.compile(
    r"cd\s+<pipeline_root>/([^\s&]+?)\s*&&\s*python3\s+(scripts/[A-Za-z0-9_.-]+\.(?:py|sh))")
BARE_SCRIPT_RE = re.compile(r"(?<![\w./-])scripts/[A-Za-z0-9_.-]+\.(?:py|sh)")

FORBIDDEN = [
    (re.compile(r"`svdot_s32`\s*(属于|是)\s*\*{0,2}\s*SVE2"), "svdot_s32 declared as SVE2"),
    (re.compile(r"使用\s*\*{0,2}SVE2\*{0,2}\s*的\s*`svdot_s32`"), "svdot_s32 described as an SVE2 intrinsic"),
    (re.compile(r"`svaddv_s32`[^\n]{0,20}返回\s*`?int32_t`?"), "svaddv_s32 return type wrong"),
    (re.compile(r"GCC\s*(也)?(可用|支持)[^\n]{0,40}__builtin_cpu_supports"), "GCC credited with AArch64 __builtin_cpu_supports"),
]

SENSITIVE = [
    (re.compile(r"\b192\.168\.\d+\.\d+\b"), "private IP"),
    (re.compile(r"\b10\.\d+\.\d+\.\d+\b"), "private IP"),
    (re.compile(r"(?i)password\s*[=:]\s*\S+"), "credential"),
    (re.compile(r"/home/[a-z][a-z0-9_-]+/"), "personal home path"),
    (re.compile(r"[Cc]:\\Users\\[a-z][a-z0-9_.-]+\\"), "personal home path"),
]

# (path under the package root, path under the repository root in the domain
# layout, label)
ROUTING_FILES = [
    ("skills/vectordb/DOMAIN.md", "skills/domains/vectordb-ann/DOMAIN.md", "vectordb-ann domain registry"),
    ("skills/vector-search-optimize/SKILL.md", "skills/domains/vectordb-ann/common/vector-search-optimize/SKILL.md", "vector-search engine routing"),
]

failures = []
links_checked = 0
anchors_found = 0
script_refs_checked = 0
script_refs_skipped = []
sensitive_findings = []
routing_checked = []
routing_missing = []


def fail(msg):
    failures.append(msg)


def read_text(path):
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


# ---- 1. frontmatter ----
text = read_text(SKILL_MD)
fm_match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
if not fm_match:
    fail("SKILL.md has no frontmatter block")
else:
    fm = fm_match.group(1)
    name_match = re.search(r"^name:\s*(\S+)", fm, re.MULTILINE)
    if not name_match:
        fail("frontmatter: missing name")
    elif name_match.group(1) != SKILL_DIR.name:
        fail("frontmatter: name %r != dir %r" % (name_match.group(1), SKILL_DIR.name))
    desc_match = re.search(r"^description:\s*(.*?)(?=\n[a-zA-Z_-]+:|\Z)", fm, re.DOTALL | re.MULTILINE)
    if not desc_match or not desc_match.group(1).strip():
        fail("frontmatter: missing/empty description")
    else:
        description = desc_match.group(1)
        for word in TRIGGER_WORDS:
            if word not in description:
                fail("description: missing trigger keyword %r" % word)

# ---- 2. reference links resolve ----
for target in re.findall(r"\]\((references/[^)]+)\)", text):
    links_checked += 1
    if not (SKILL_DIR / target).is_file():
        fail("broken reference link: %s" % target)
if links_checked < 4:
    fail("expected at least 4 reference links, found %d" % links_checked)

# ---- 3. ISA + methodology invariants ----
corpus = text + "\n" + "\n".join(
    read_text(p) for p in sorted(REFS_DIR.glob("*.md")))
for anchor in ANCHORS:
    if anchor in corpus:
        anchors_found += 1
    else:
        fail("ISA/methodology anchor missing from corpus: %r" % anchor)
for pattern, label in FORBIDDEN:
    if pattern.search(corpus):
        fail("forbidden stale claim: %s" % label)


# ---- 4. script references resolve in the installed layout ----
def resolve_script(rel):
    if (PLUGIN_ROOT / rel).is_file():
        return True
    parts = rel.split("/")
    if len(parts) > 2 and parts[0] == "skills":
        # skills/<skill>/... names a sibling skill; look for it where the
        # siblings are in this layout.
        if (SKILLS_ROOT / parts[1]).is_dir():
            return (SKILLS_ROOT / Path(*parts[1:])).is_file()
        # Standalone skill install: the referenced skill is not present alongside.
        script_refs_skipped.append(rel)
        return True
    return False


for line in corpus.splitlines():
    for m in QUALIFIED_SCRIPT_RE.finditer(line):
        script_refs_checked += 1
        if not resolve_script(m.group(1)):
            fail("script reference does not resolve: %s" % m.group(1))
    cd_match = CD_SCRIPT_RE.search(line)
    if cd_match:
        script_refs_checked += 1
        rel = cd_match.group(1).strip("/") + "/" + cd_match.group(2)
        if not resolve_script(rel):
            fail("script reference does not resolve: %s" % rel)
        line = line.replace(cd_match.group(0), "")
    for m in BARE_SCRIPT_RE.finditer(line):
        script_refs_checked += 1
        fail("unqualified script reference %r; use 'cd <pipeline_root>/skills/<skill> && "
             "python3 scripts/...' or a skills/<skill>/scripts/... path" % m.group(0))
if script_refs_checked == 0:
    fail("no script reference found in docs; expected the arm_query.py evidence command")

# ---- 5. scenario routing ----
for legacy_rel, domain_rel, label in ROUTING_FILES:
    entry = PLUGIN_ROOT / legacy_rel
    if not entry.is_file() and REPO_ROOT is not None:
        entry = REPO_ROOT / domain_rel
    if not entry.is_file():
        # In the source tree the routing files must exist; only a standalone
        # install may lack them.
        if REPO_ROOT is not None:
            fail("routing file missing: %s (%s)" % (domain_rel, label))
        continue
    routing_checked.append(entry.relative_to(REPO_ROOT).as_posix() if REPO_ROOT else str(entry))
    if SKILL_DIR.name not in read_text(entry):
        routing_missing.append("%s (%s)" % (rel, label))
if routing_missing:
    fail("scenario routing missing for: %s" % ", ".join(routing_missing))

# ---- 6. no sensitive content ----
scan_files = [SKILL_MD, *sorted(REFS_DIR.glob("*.md"))]
eval_file = SKILL_DIR / "evals" / "evals.json"
if eval_file.is_file():
    scan_files.append(eval_file)
for src in scan_files:
    body = read_text(src)
    for pattern, kind in SENSITIVE:
        for m in pattern.finditer(body):
            sensitive_findings.append("%s: %s: %r" % (src.name, kind, m.group(0)))
if sensitive_findings:
    fail("sensitive content found (%d hits)" % len(sensitive_findings))

# ---- report ----
RESULTS.parent.mkdir(parents=True, exist_ok=True)
report = {
    "skill": SKILL_DIR.name,
    "checks": {
        "frontmatter": "ok" if not any("frontmatter" in f for f in failures) else "fail",
        "description_triggers": "ok" if not any("description:" in f for f in failures) else "fail",
        "reference_links": {"checked": links_checked, "status": "ok" if links_checked >= 4 else "fail"},
        "isa_invariants": {"found": anchors_found, "total": len(ANCHORS)},
        "script_references": {
            "status": "ok" if not any("script reference" in f for f in failures) else "fail",
            "checked": script_refs_checked,
            "skipped": script_refs_skipped,
        },
        "scenario_routing": {
            "status": "ok" if not routing_missing else "fail",
            "checked": routing_checked,
            "missing": routing_missing,
        },
        "sensitive_content": {"hits": len(sensitive_findings)},
    },
    "failures": len(failures),
    "failure_messages": failures,
    "links_checked": links_checked,
    "anchors_found": anchors_found,
    "script_refs_checked": script_refs_checked,
    "script_refs_skipped": script_refs_skipped,
    "sensitive_findings": len(sensitive_findings),
    "sensitive_hits": sensitive_findings,
    "routing_checked": routing_checked,
    "success": not failures,
}
RESULTS.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

print(json.dumps(report["checks"], ensure_ascii=False, indent=2))
if failures:
    print("FAILED: %d issue(s)" % len(failures), file=sys.stderr)
    for f in failures:
        print("  - %s" % f, file=sys.stderr)
    sys.exit(1)
print("skill-integrity: all checks passed")
sys.exit(0)
