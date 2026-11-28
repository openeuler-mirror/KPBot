#!/usr/bin/env python3
"""Tier-A integrity checks for the zipnn-compression-optimization knowledge skill.

Validates that the skill stays well-formed and self-consistent as it evolves:
  1. SKILL.md frontmatter: name matches the skill directory, description present
  2. SKILL.md structure: the section skeleton shared with the compression family
  3. every references/*.md link in SKILL.md resolves, and no orphan reference doc
  4. key methodology invariants stay documented (enable gates, ownership flag,
     lossless gate, pinning discipline, excluded-direction evidence)
  5. measured-gain claims are recomputed from the raw baseline/optimized numbers
  6. no sensitive content (private IPs, credentials, personal paths, source-repo
     specific literals)

Writes results/result.json; exits non-zero on any failure.
"""

import json
import re
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[2]
SKILL_MD = SKILL_DIR / "SKILL.md"
REFS_DIR = SKILL_DIR / "references"
RESULTS = Path(__file__).resolve().parent / "results" / "result.json"

failures = []
links_checked = 0
anchors_found = 0
gains_checked = 0
sensitive_findings = []


def fail(msg):
    failures.append(msg)


text = SKILL_MD.read_text(encoding="utf-8")
ref_texts = {p.name: p.read_text(encoding="utf-8") for p in sorted(REFS_DIR.glob("*.md"))}
corpus = text + "\n" + "\n".join(ref_texts.values())

# ---- 1. frontmatter ----
fm_match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
if not fm_match:
    fail("SKILL.md has no frontmatter block")
else:
    fm = fm_match.group(1)
    name_match = re.search(r"^name:\s*(\S+)", fm, re.MULTILINE)
    if not name_match:
        fail("frontmatter: missing name")
    elif name_match.group(1) != SKILL_DIR.name:
        fail(f"frontmatter: name {name_match.group(1)!r} != dir {SKILL_DIR.name!r}")
    if not re.search(r"^description:\s*\S", fm, re.MULTILINE | re.DOTALL):
        fail("frontmatter: missing/empty description")
    if "不适用" not in fm:
        fail("frontmatter: description should state 不适用 boundary")

# ---- 2. section skeleton ----
SECTIONS = ["## When to use", "## Core findings", "## Methodology",
            "## Anti-patterns", "## References"]
for sec in SECTIONS:
    if sec not in text:
        fail(f"SKILL.md missing section: {sec}")

# ---- 3. reference links resolve, no orphans ----
linked = re.findall(r"\]\((references/[^)]+)\)", text)
for target in linked:
    links_checked += 1
    if not (SKILL_DIR / target).is_file():
        fail(f"broken reference link: {target}")
if links_checked < 4:
    fail(f"expected at least 4 reference links, found {links_checked}")
for name in ref_texts:
    if f"references/{name}" not in text:
        fail(f"orphan reference doc (not linked from SKILL.md): {name}")

# ---- 4. methodology invariants stay documented ----
# Corpus-level: cross-cutting invariants that must survive somewhere in the skill.
ANCHORS = [
    r"bytes_mode == 10",          # FP8 identity-path enable gate
    r"numBuf == 1",               # single-stream enable gate
    r"freeDeCompressedDataPtr",   # buffer-ownership flag invariant
    r"逐字节",                    # lossless gate: byte-identical round-trip
    r"DRAM Bound",                # excluded-direction evidence (= 0)
    r"128KB",                     # FP8 chunk cap (Huffman buffer limit)
    r"threads=1",                 # pinning discipline: taskset AND threads=1
    r"pthread create\+join",      # small-payload fixed-cost dominance
    r"double free",               # NULL-after-free invariant (review M2)
    r"回退率为",                   # type=0 fallback rate gates the verification set (M3)
    r"不可相加|不能.*相加",        # latency components must not be summed blindly (G3)
]
for pattern in ANCHORS:
    if re.search(pattern, corpus):
        anchors_found += 1
    else:
        fail(f"methodology anchor missing from skill docs: {pattern}")
if anchors_found < len(ANCHORS):
    fail(f"only {anchors_found}/{len(ANCHORS)} methodology anchors found")

# File-level: invariants that must stay in the doc that carries them, so a
# rename/rewrite in one place cannot be masked by another mention elsewhere.
FILE_ANCHORS = {
    "SKILL.md": [r"逐字节", r"threads=1", r"numBuf == 1"],
    "verified-levers.md": [r"bytes_mode == 10", r"numBuf == 1",
                           r"freeDeCompressedDataPtr", r"memcpy",
                           r"buffers\[current_chunk\]\[b\] = NULL",
                           r"memcpy\(combinePtr",
                           r"compChunksSize\[b\]\[current_chunk\] ="],
    "hotspot-attribution.md": [r"DRAM Bound", r"L1 Bound", r"60\.4%"],
    "architecture-map.md": [r"128KB", r"num_buf"],
    "capi-portability-pitfalls.md": [r"PyMethodDef", r"pthread create\+join"],
}
for fname, patterns in FILE_ANCHORS.items():
    path = SKILL_MD if fname == "SKILL.md" else REFS_DIR / fname
    if not path.is_file():
        fail(f"expected doc missing: {fname}")
        continue
    body = path.read_text(encoding="utf-8")
    for pattern in patterns:
        if not re.search(pattern, body):
            fail(f"{fname}: anchor missing: {pattern}")

# ---- 5. measured-gain claims recomputed from raw numbers ----
# 断言按**承载文件**逐一做，不用全语料子串存在性。后者是假绿：把 SKILL.md 里的
# 增益声明或原始数字单点改掉，verified-levers.md 中的正确副本仍能让检查通过，
# 于是 SKILL.md 与数据表自相矛盾而用例恒绿。
CARRYING = {
    "SKILL.md": SKILL_MD,
    "verified-levers.md": REFS_DIR / "verified-levers.md",
    "history-lessons.md": REFS_DIR / "history-lessons.md",
}
bodies = {}
for name, path in CARRYING.items():
    bodies[name] = path.read_text(encoding="utf-8") if path.is_file() else ""
    if not bodies[name]:
        fail(f"expected gain-carrying doc missing or empty: {name}")
levers_body = bodies["verified-levers.md"]

# (label, baseline, [optimized runs], claimed range in docs)
# Claim semantics: integer percent, rounded to nearest, of min/max run vs the
# stated baseline. Decompress is checked against BOTH the average and the peak
# baseline because the source measurements recorded both.
GAINS = [
    ("E4M3 compress", 407.2, [492.2, 498.5, 501.7], "+21~23%"),
    ("E5M2 compress", 453.8, [508.8, 505.9, 511.0], "+11~13%"),
    ("E4M3 decompress vs avg baseline", 590.9, [710.4, 716.4], "+20~21%"),
    ("E4M3 decompress vs peak baseline", 595.2, [710.4, 716.4], "+19~20%"),
    ("E5M2 decompress vs avg baseline", 804.5, [858.2, 864.0], "+7%"),
    ("E5M2 decompress vs peak baseline", 810.4, [858.2, 864.0], "+6~7%"),
]
def line_has(body, needles):
    """要求所有 needle 出现在**同一行**。

    仅做文件级子串存在性检查是不够的：同一个原始值可能在文件里出现多次
    （例如 407.2 既在 Core finding 7 的增益句里、也在 finding 11 的复算说明里），
    篡改其中一处后另一处仍让检查通过。要求「基线 + 声明 + 首末轮次值」共现于
    一行，才能把声明钉死在它自己的数据行上。
    """
    return any(all(n in line for n in needles) for line in body.splitlines())


for label, baseline, runs, claimed in GAINS:
    lo = round((min(runs) / baseline - 1) * 100)
    hi = round((max(runs) / baseline - 1) * 100)
    gains_checked += 1
    m = re.match(r"\+(\d+)(?:~(\d+))?%$", claimed)
    if not m:
        fail(f"{label}: unparseable claim {claimed!r}")
        continue
    c_lo = int(m.group(1))
    c_hi = int(m.group(2)) if m.group(2) else c_lo
    if (c_lo, c_hi) != (lo, hi):
        fail(f"{label}: recomputed +{lo}~{hi}% != claim {claimed}")

    # 声明必须与它自己的原始数据共现于同一行，且在每个承载文件中都成立
    needles = [f"{baseline}", claimed, f"{min(runs)}", f"{max(runs)}"]
    for fname, body in bodies.items():
        if not line_has(body, needles):
            fail(f"{label}: no single line in {fname} carries {needles} together "
                 f"(claim/baseline/run values drifted apart)")

# SKILL.md 开头的汇总区间是由 GAINS 派生的（压缩取两项 compress 的并集、
# 解压取两项 avg-baseline 的并集）。派生值同样会被单点篡改，因此一并复算。
GAIN_BY_LABEL = {label: (baseline, runs) for label, baseline, runs, _ in GAINS}
SUMMARY_RANGES = [
    ("压缩", ["E4M3 compress", "E5M2 compress"], "+11~23%"),
    ("解压", ["E4M3 decompress vs avg baseline",
              "E5M2 decompress vs avg baseline"], "+7~21%"),
]
for kind, labels, claimed in SUMMARY_RANGES:
    gains_checked += 1
    los, his = [], []
    for lb in labels:
        baseline, runs = GAIN_BY_LABEL[lb]
        los.append(round((min(runs) / baseline - 1) * 100))
        his.append(round((max(runs) / baseline - 1) * 100))
    want = f"+{min(los)}~{max(his)}%"
    if want != claimed:
        fail(f"SKILL.md 汇总区间（{kind}）: recomputed {want} != documented {claimed}")
    if claimed not in bodies["SKILL.md"]:
        fail(f"SKILL.md 汇总区间（{kind}）{claimed} missing from SKILL.md")

# Stale claims: strings that were wrong once during authoring and must not come
# back. Each mixes a different baseline caliber or rounds the wrong way, so the
# recomputation above cannot catch them while the correct claim still exists
# elsewhere in the corpus.
STALE_CLAIMS = {
    "+19~21%": "mixes the average baseline (20.2%) with the peak baseline (19.4%)",
    "+12~23%": "E5M2 compress lower bound is 11.5%, rounds to 11 not 12",
    "+6~21%": "E5M2 decompress vs the average baseline is +7%, not +6%",
    "+12%/持平": "E5M2 vs E4M3 compress is +11%/+4%/+3% (453.8/407.2, 446.4/429.6, "
                 "697.2/676.4); rounding 11.5% up to 12 while rounding 3.9% down to "
                 "持平 mixes two directions in one row",
    "+36%/档": "no workload has a +36% per-step delta on both steps; actual steps are "
               "BF16 +33%/+36%, FP32 +31%/+55%, E4M3 +27%/+35%, E5M2 +14%/+34%",
}
for claim, why in STALE_CLAIMS.items():
    if claim in corpus:
        fail(f"stale gain claim {claim} reappeared: {why}")

# 跨机档差的逐档复算：headline 里的每个档差都必须能由三机原始吞吐复算出来。
# 承载文件只有 SKILL.md 与 history-lessons.md（hotspot-attribution.md 只引 BF16
# 一组原始吞吐、verified-levers.md 不含跨机数据），因此断言范围限定在这两处。
CROSS_ARCH_CARRYING = ("SKILL.md", "history-lessons.md")
CROSS_ARCH_STEPS = [
    ("BF16 decompress", (1355.0, 1807.8, 2464.9), ("+33%", "+36%")),
    ("FP32 decompress", (1734.0, 2264.8, 3515.6), ("+31%", "+55%")),
    ("E4M3 decompress", (590.9, 749.6, 1010.9), ("+27%", "+35%")),
    ("E5M2 decompress", (804.5, 918.2, 1231.0), ("+14%", "+34%")),
]
for label, (a, b, c), claims in CROSS_ARCH_STEPS:
    gains_checked += 1
    got = (f"+{round((b / a - 1) * 100)}%", f"+{round((c / b - 1) * 100)}%")
    if got != claims:
        fail(f"{label}: recomputed steps {got} != documented {claims}")
    for fname in CROSS_ARCH_CARRYING:
        for want in claims:
            if want not in bodies[fname]:
                fail(f"{label}: step {want} missing from {fname}")

# ---- 6. sensitive content scan ----
SENSITIVE = [
    (r"\b(192\.168|10\.\d{1,3}|172\.(1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b",
     "private IP address"),
    (r"(?i)password\s*[:=]\s*['\"]?\S+", "credential-like literal"),
    (r"/home/(?!<user>|\$|\{)[A-Za-z0-9_.-]+/", "personal home path"),
    (r"(?i)yangxinyi|wuqicong|SplitZip", "source-repo specific identifier"),
]
scan_files = [SKILL_MD] + sorted(REFS_DIR.glob("*.md"))
for path in scan_files:
    body = path.read_text(encoding="utf-8")
    for pattern, why in SENSITIVE:
        for hit in re.finditer(pattern, body):
            line_no = body[:hit.start()].count("\n") + 1
            sensitive_findings.append(f"{path.name}:{line_no}: {why}: {hit.group(0)!r}")
if sensitive_findings:
    fail(f"sensitive content found: {len(sensitive_findings)} hit(s)")

# ---- result.json ----
RESULTS.parent.mkdir(parents=True, exist_ok=True)
result = {
    "success": not failures,
    "failures": len(failures),
    "failure_details": failures,
    "links_checked": links_checked,
    "reference_docs": len(ref_texts),
    "sections_found": sum(1 for s in SECTIONS if s in text),
    "anchors_found": anchors_found,
    "anchors_expected": len(ANCHORS),
    "gains_checked": gains_checked,
    "sensitive_findings": len(sensitive_findings),
    "sensitive_details": sensitive_findings,
}
RESULTS.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
print(json.dumps(result, indent=2, ensure_ascii=False))
sys.exit(0 if not failures else 1)
