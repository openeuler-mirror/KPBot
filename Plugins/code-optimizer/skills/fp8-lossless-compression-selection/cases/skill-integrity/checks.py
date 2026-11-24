#!/usr/bin/env python3
"""Tier-A integrity checks for the fp8-lossless-compression-selection knowledge skill.

The skill's whole value is a quantitative selection criterion, so the checks
recompute every published number from the raw entropy / ratio / bandwidth
measurements instead of only looking for keywords:

  1. frontmatter: name matches dir, description present, declares the
     knowledge-base (read-only / passive) boundary and 不适用
  2. section skeleton
  3. references links resolve, no orphan doc
  4. mechanism anchors (Δ_A concavity, Δ_B chain rule, alphabet limit,
     byte-alignment constraint, chunk cap, order-0 caliber)
  5. numeric recomputation: Δ_A / Δ_B from per-stream entropies, ratio gains,
     estimator bias, bandwidth degradation, cross-dtype deltas
  6. known-wrong claim strings must not come back
  7. sensitive content scan

Writes results/result.json; exits non-zero on any failure.
"""

import json
import re
import sys
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[2]
SKILL_MD = SKILL_DIR / "SKILL.md"
REFS_DIR = SKILL_DIR / "references"
RESULTS = Path(__file__).resolve().parent / "results" / "result.json"

MINUS = "\u2212"          # 文档中的负号统一用 U+2212
failures = []
links_checked = 0
anchors_found = 0
numbers_checked = 0
sensitive_findings = []


def fail(msg):
    failures.append(msg)


text = SKILL_MD.read_text(encoding="utf-8")
refs = {p.name: p.read_text(encoding="utf-8") for p in sorted(REFS_DIR.glob("*.md"))}
corpus = text + "\n" + "\n".join(refs.values())

# ---- 1. frontmatter ----
fm_match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
if not fm_match:
    fail("SKILL.md has no frontmatter block")
else:
    fm = fm_match.group(1)
    m = re.search(r"^name:\s*(\S+)", fm, re.MULTILINE)
    if not m:
        fail("frontmatter: missing name")
    elif m.group(1) != SKILL_DIR.name:
        fail(f"frontmatter: name {m.group(1)!r} != dir {SKILL_DIR.name!r}")
    if not re.search(r"^description:\s*\S", fm, re.MULTILINE | re.DOTALL):
        fail("frontmatter: missing/empty description")
    for token in ("不适用", "只读", "被动调用"):
        if token not in fm:
            fail(f"frontmatter: knowledge-base skill must declare {token!r}")

# ---- 2. section skeleton ----
SECTIONS = ["## 核心判据", "## 选型决策树", "## Anti-patterns",
            "## 与其他技能配合", "## References"]
for sec in SECTIONS:
    if sec not in text:
        fail(f"SKILL.md missing section: {sec}")

# ---- 3. reference links ----
for target in re.findall(r"\]\((references/[^)]+)\)", text):
    links_checked += 1
    if not (SKILL_DIR / target).is_file():
        fail(f"broken reference link: {target}")
if links_checked < 3:
    fail(f"expected at least 3 reference links, found {links_checked}")
for name in refs:
    if f"references/{name}" not in text:
        fail(f"orphan reference doc (not linked from SKILL.md): {name}")
    for target in re.findall(r"\]\(([a-z0-9.\-]+\.md)\)", refs[name]):
        if target not in refs:
            fail(f"{name}: broken cross-reference link: {target}")

# ---- 4. mechanism anchors ----
ANCHORS = [
    r"Δ_A",                 # plane-grouping gain (mechanism A)
    r"Δ_B",                 # sub-byte splitting gain (mechanism B)
    r"凹性",                # concavity: Δ_A >= 0
    r"链式法则",            # chain rule: Δ_B <= 0
    r"256 符号",            # alphabet limit of the byte-granular coder
    r"字节对齐",            # hard constraint for bit-packed streams
    r"128KB",               # FP8 chunk cap (Huffman buffer limit)
    r"order-0",             # estimator caliber
    r"num_buf",             # dispatch parameter that encodes the stream count
]
for pattern in ANCHORS:
    if re.search(pattern, corpus):
        anchors_found += 1
    else:
        fail(f"mechanism anchor missing from skill docs: {pattern}")
if anchors_found < len(ANCHORS):
    fail(f"only {anchors_found}/{len(ANCHORS)} mechanism anchors found")

FILE_ANCHORS = {
    "SKILL.md": [r"Δ_A", r"Δ_B", r"决策树"],
    "entropy-and-stream-splitting.md": [r"凹性", r"链式法则", r"复现", r"H\(exp\)"],
    "dtype-format-tradeoffs.md": [r"位布局", r"num_buf", r"128KB"],
    "paper-repro-2508.19263.md": [r"pack_e4m3", r"pack_e5m2", r"结论强度分级"],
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

# ---- 5. numeric recomputation ----
# 用 Decimal 精确十进制运算 + ROUND_HALF_UP：文档里的输入本身就是十进制字面量，
# 二进制浮点会在 .xx5 边界上给出与人工复算相反的方向（例如 7.1202-7.1337）。
ENT = {
    "bf16_syn": {"p0": "7.9719", "p1": "2.5471", "mixed": "6.1853",
                 "unsplit": "1.2936", "split": "1.5173", "measured": "1.5105"},
    "bf16_kv": {"p0": "3.8948", "p1": "3.5434", "mixed": "4.5952",
                "unsplit": "1.8203", "split": "2.3050", "measured": "2.2812"},
    "e4m3": {"joint": "7.1202", "exp": "3.1561", "sm": "3.9776",
             "hi": "3.1886", "lo": "3.9769",
             "byte": "1.1780", "field": "1.1730", "nibble": "1.1624",
             "est_full": "1.179", "measured": "1.172"},
    "e5m2": {"entropy": "6.1803", "est_full": "1.361", "measured": "1.348"},
}
BW = {  # 论文分流方案 vs zipnn 整字节（单核 MB/s）
    "aarch64_e4m3_comp": ("164.5", "390.0"), "aarch64_e4m3_dec": ("284.9", "659.4"),
    "aarch64_e5m2_comp": ("38.8", "395.7"), "aarch64_e5m2_dec": ("41.3", "786.9"),
}
CROSS = {  # E5M2 相对 E4M3（aarch64 / Zen4 / Zen5）
    "dec": (("804.5", "590.9"), ("918.2", "749.6"), ("1231.0", "1010.9")),
    "comp": (("453.8", "407.2"), ("446.4", "429.6"), ("697.2", "676.4")),
}

CHECKS = []


def expect(label, value, dec):
    """value 为 Decimal；claim 由 ROUND_HALF_UP 量化后按文档口径格式化。"""
    q = value.quantize(Decimal(1).scaleb(-dec), rounding=ROUND_HALF_UP)
    claim = f"{MINUS if q < 0 else '+'}{abs(q):.{dec}f}"
    CHECKS.append((label, value, claim))


D = Decimal
for key, tag in (("bf16_syn", "合成正态"), ("bf16_kv", "真实 KV 分布")):
    d = ENT[key]
    delta_a = 2 * D(d["mixed"]) - (D(d["p0"]) + D(d["p1"]))
    expect(f"{tag} Δ_A(3位)", delta_a, 3)
    expect(f"{tag} Δ_A(2位)", delta_a, 2)
    expect(f"{tag} 分组增益%", (D(d["split"]) / D(d["unsplit"]) - 1) * 100, 1)
    expect(f"{tag} 估算偏差%", (D(d["split"]) / D(d["measured"]) - 1) * 100, 1)

e = ENT["e4m3"]
delta_field = D(e["joint"]) - (D(e["exp"]) + D(e["sm"]))
delta_nibble = D(e["joint"]) - (D(e["hi"]) + D(e["lo"]))
expect("E4M3 Δ_B(字段,3位)", delta_field, 3)
expect("E4M3 Δ_B(字段,2位)", delta_field, 2)
expect("E4M3 Δ_B(nibble,3位)", delta_nibble, 3)
expect("E4M3 Δ_B(nibble,2位)", delta_nibble, 2)
expect("E4M3 字段分流 ratio 变化%", (D(e["field"]) / D(e["byte"]) - 1) * 100, 1)
expect("E4M3 nibble 分流 ratio 变化%", (D(e["nibble"]) / D(e["byte"]) - 1) * 100, 1)
# 估算偏差用 256MB 全量估算 vs 256MB 实测（同口径）；8MB 样本估算只用于 Δ 与方案排序
expect("E4M3 估算偏差%", (D(e["est_full"]) / D(e["measured"]) - 1) * 100, 1)
expect("E5M2 估算偏差%", (D(ENT["e5m2"]["est_full"]) / D(ENT["e5m2"]["measured"]) - 1) * 100, 1)

for label, (paper, zipnn) in BW.items():
    expect(f"带宽劣化 {label}%", (D(paper) / D(zipnn) - 1) * 100, 0)

for metric, pairs in CROSS.items():
    for i, (e5, e4) in enumerate(pairs):
        expect(f"E5M2 vs E4M3 {metric}[{i}]%", (D(e5) / D(e4) - 1) * 100, 0)
expect("压缩率 E5M2 vs E4M3 %", (D("1.348") / D("1.172") - 1) * 100, 0)

# 行级断言：每行由「行定位子串」找到，该行必须同时包含全部 token。
#
# 为什么不能用全语料/文件级子串存在性：同一文件里常有多处副本（例如 SKILL.md
# 的表格与正文各写一次 +15%），单点篡改一处后另一处仍满足子串检查，文档自此
# 表内与正文自相矛盾而用例恒绿；同理，只复算 checks.py 内置 dict 而不反向核对
# 文档里的原始测量值，把 7.9719 改成 6.9719 也不会被发现（该行 Δ_A 已算不平）。
# 行级共现同时钉住「原始值 + 由它派生的声明」，两侧任一被改都会失败。
ROWS = [
    # --- entropy-and-stream-splitting.md §2 机制 A ---
    ("entropy-and-stream-splitting.md", "合成正态 16MB | 7.9719",
     ["7.9719", "2.5471", "6.1853", "+1.852", "1.2936x", "1.5173x", "+17.3%", "1.5105x"]),
    ("entropy-and-stream-splitting.md", "真实 KV 分布 8MB | 3.8948",
     ["3.8948", "3.5434", "4.5952", "+1.752", "1.8203x", "2.3050x", "+26.6%", "2.2812x"]),
    # --- entropy-and-stream-splitting.md §2 机制 B（含双口径分列）---
    ("entropy-and-stream-splitting.md", "整字节单流（zipnn 现状）",
     ["7.1202", "1.1780x", "1.1236x"]),
    ("entropy-and-stream-splitting.md", "指数 / 符号+尾数 字段分流",
     ["3.1561", "3.9776", "7.1337", "7.1202", f"{MINUS}0.014", "1.1730x", f"{MINUS}0.4%"]),
    ("entropy-and-stream-splitting.md", "高 nibble / 低 nibble 分流",
     ["3.1886", "3.9769", "7.1655", f"{MINUS}0.045", "1.1624x", f"{MINUS}1.3%"]),
    # --- entropy-and-stream-splitting.md §2 估算器精度 ---
    ("entropy-and-stream-splitting.md", "FP8 E4M3 KV 256MB",
     ["1.179x", "1.172x", "+0.6%", "1.129x"]),
    ("entropy-and-stream-splitting.md", "FP8 E5M2 KV 256MB",
     ["1.361x", "1.348x", "+1.0%", "1.294x"]),
    ("entropy-and-stream-splitting.md", "BF16 合成正态 16MB",
     ["1.5173x", "1.5105x", "+0.5%", "1.521x"]),
    ("entropy-and-stream-splitting.md", "BF16 真实 KV 分布 8MB",
     ["2.305x", "2.2812x", "+1.0%"]),
    # --- SKILL.md 机制 A 概览表与案例汇总表 ---
    ("SKILL.md", "合成正态 16MB | 7.972",
     ["7.972", "2.547", "6.185", "+1.85", "1.294x", "1.517x", "+17.3%"]),
    ("SKILL.md", "真实 KV Cache 分布 8MB | 3.895",
     ["3.895", "3.543", "4.595", "+1.75", "1.820x", "2.305x", "+26.6%"]),
    ("SKILL.md", "BF16 合成正态 16MB | 字节平面分流",
     ["7.972", "2.547", "10.52", "+1.85", "1.517x", "+17.3%", "1.5105x"]),
    ("SKILL.md", "BF16 真实 KV 分布 8MB | 字节平面分流",
     ["3.895", "3.543", "7.44", "+1.75", "2.305x", "+26.6%", "2.2812x"]),
    ("SKILL.md", "FP8 E4M3 KV 8MB | 整字节单流",
     ["7.120", "7.12", "1.178x", "1.172x"]),
    ("SKILL.md", "FP8 E4M3 KV 8MB | 指数/符号+尾数字段分流",
     ["3.156", "3.978", "7.13", f"{MINUS}0.01", "1.173x", f"{MINUS}0.4%", "1.162x"]),
    ("SKILL.md", "FP8 E4M3 KV 8MB | 高/低 nibble 分流",
     ["3.189", "3.977", "7.17", f"{MINUS}0.05", "1.162x", f"{MINUS}1.3%"]),
    # --- SKILL.md dtype 对照表 ---
    ("SKILL.md", "| 压缩率 | 1.172x", ["1.172x", "1.348x", "+15%"]),
    ("SKILL.md", "| 单流熵 |", ["7.09", "6.18", f"{MINUS}0.91"]),
    ("SKILL.md", "| 解压吞吐（aarch64 / Zen4 / Zen5） |",
     ["591 / 750 / 1011", "805 / 918 / 1231", "+36% / +22% / +22%"]),
    ("SKILL.md", "| 压缩吞吐（aarch64 / Zen4 / Zen5） |",
     ["407 / 430 / 676", "454 / 446 / 697", "+11% / +4% / +3%"]),
    # --- dtype-format-tradeoffs.md §2 每流熵表 ---
    ("dtype-format-tradeoffs.md", "FP8 E4M3（真实 KV）",
     ["7.0866", "21.9%", "244", "1.172x"]),
    ("dtype-format-tradeoffs.md", "FP8 E5M2（真实 KV）",
     ["6.1803", "38.8%", "186", "1.348x"]),
    ("dtype-format-tradeoffs.md", "BF16（真实 KV 分布）", ["3.8948", "3.5434", "2.2812x"]),
    ("dtype-format-tradeoffs.md", "BF16（合成正态）", ["7.9719", "2.5471", "1.5105x"]),
    # --- dtype-format-tradeoffs.md §3 三机带宽与相对增益 ---
    ("dtype-format-tradeoffs.md", "FP8 E4M3 256MB | 压缩 / 解压(均)",
     ["407.2", "590.9", "429.6", "749.6", "676.4", "1010.9"]),
    ("dtype-format-tradeoffs.md", "FP8 E5M2 256MB | 压缩 / 解压(均)",
     ["453.8", "804.5", "446.4", "918.2", "697.2", "1231.0"]),
    ("dtype-format-tradeoffs.md", "| 压缩 | +11%", ["+11%", "+4%", "+3%"]),
    ("dtype-format-tradeoffs.md", "| 解压 | **+36%**", ["+36%", "+22%"]),
    # --- paper-repro-2508.19263.md §3 压缩率与带宽表 ---
    ("paper-repro-2508.19263.md", "E4M3 256MB | **1.172x**",
     ["1.172x", "1.162x", "1.39x", "1.00x"]),
    ("paper-repro-2508.19263.md", "E5M2 256MB | **1.348x**",
     ["1.348x", "1.084x", "1.14x"]),
    ("paper-repro-2508.19263.md", "aarch64 | zipnn 整字节",
     ["390.0", "659.4", "395.7", "786.9"]),
    ("paper-repro-2508.19263.md", "aarch64 | 论文分流", ["164.5", "284.9", "38.8", "41.3"]),
    ("paper-repro-2508.19263.md", "Zen5 | zipnn 整字节", ["654.2", "1066.5"]),
    ("paper-repro-2508.19263.md", "Zen5 | 论文分流", ["135.6", "438.8"]),
    ("paper-repro-2508.19263.md", "相对劣化：压缩",
     [f"{MINUS}58%", f"{MINUS}90%", f"{MINUS}57%", f"{MINUS}95%"]),
]

DOC_BODIES = {
    "SKILL.md": SKILL_MD.read_text(encoding="utf-8") if SKILL_MD.is_file() else "",
    **{n: (REFS_DIR / n).read_text(encoding="utf-8")
       for n in ("entropy-and-stream-splitting.md", "dtype-format-tradeoffs.md",
                 "paper-repro-2508.19263.md") if (REFS_DIR / n).is_file()},
}


def find_row(body, locator):
    for line in body.splitlines():
        if locator in line:
            return line
    return None


for fname, locator, tokens in ROWS:
    numbers_checked += 1
    body = DOC_BODIES.get(fname)
    if body is None:
        fail(f"row check: 承载文档缺失 {fname}")
        continue
    line = find_row(body, locator)
    if line is None:
        fail(f"row check: {fname} 中找不到行定位子串 {locator!r}")
        continue
    missing = [tk for tk in tokens if tk not in line]
    if missing:
        fail(f"row check: {fname} 行 {locator!r} 缺少 {missing}（原始值与派生声明必须同行）")

# 复算出的每个声明都必须被某一行级断言钉住，否则它只是"语料里某处出现过"
pinned = {tk for _, _, toks in ROWS for tk in toks}
for label, value, claim in CHECKS:
    numbers_checked += 1
    if claim not in corpus:
        fail(f"{label}: claim {claim} (recomputed {value}) not found in skill docs")
    if not any(claim in tk for tk in pinned):
        fail(f"{label}: claim {claim} 未被任何行级断言钉住（可能靠别处副本蒙混）")

# ---- 6. known-wrong claims must not come back ----
STALE = {
    "+12%": "E5M2 vs E4M3 compress on aarch64 is +11% (453.8/407.2)",
    # 区间形式会绕过单点 stale 检查：0~12% 的下端 0 无任何机器对应（最小 +3%）、
    # 上端 12% 正是上面封禁的错误数字
    "0~12%": "E5M2 vs E4M3 compress range is 3~11% (+11%/+4%/+3%); "
             "the range form must not smuggle the banned +12% back in",
    "−46%": "no bandwidth pair in paper-repro yields -46%; E4M3 aarch64 is -58%/-57%",
    "-46%": "no bandwidth pair in paper-repro yields -46%; E4M3 aarch64 is -58%/-57%",
    "前提满足，值得做一个小规模 C 原型验证":
        "the H(exp)<=1 & H(byte)>=7.5 precondition is unsatisfiable for FP8 "
        "(H(byte) <= H(exp)+4 for E4M3, +3 for E5M2); the criterion is now an "
        "actual-bit-count comparison on the same chunks",
    "已应用两项调用侧优化":
        "dtype-format-tradeoffs §3 lists the pre-optimization baseline (407.2/590.9), "
        "not the post-optimization numbers",
    "256MB 全量统计":
        "the BF16 real-distribution row is an 8MB sample; sample size must be "
        "labelled per workload",
    # 注：合成 BF16 的旧口径值（1.5215x / +17.6% / +0.7%）在
    # entropy-and-stream-splitting.md 的「口径说明」里作为对照被有意保留，
    # 因此不列入 stale；防止回退由行级断言与数值复算看护——ENT 里的 split 值为
    # 1.5173，复算得到 +17.3% 与 +0.5%，文档若改回旧值就会因行级断言缺 token 而失败。
    "上界 ≈": "global order-0 entropy is not an upper bound (measured 1.172x > 1.129x)",
    "平面熵差": "Δ_A is driven by distribution difference, not by the entropy magnitude gap",
}
for claim, why in STALE.items():
    if claim in corpus:
        fail(f"stale claim {claim!r} reappeared: {why}")

# 正确判据必须留在文档里（与上面的 stale 项成对，防止只删不立）
REQUIRED = [
    ("SKILL.md", "分布差异", "Δ_A 的驱动量是分布差异而非熵差"),
    ("entropy-and-stream-splitting.md", "分布差异", "Δ_A 的驱动量是分布差异而非熵差"),
    ("SKILL.md", "H(byte) ≤ H(exp) + 4", "字段熵与字节熵的上界关系（否证旧判据的依据）"),
    ("paper-repro-2508.19263.md", "H(byte) ≤ H(exp) + H(sm) ≤ H(exp) + 4",
     "同上，档案侧的推导"),
    ("SKILL.md", "实际位数", "机制 B 的正确判据是实测实际位数，不是熵阈值"),
    ("paper-repro-2508.19263.md", "huffman_lengths", "可执行的精确码长验证脚本"),
    ("SKILL.md", "3~11%", "E5M2 vs E4M3 压缩增益的正确区间"),
    ("paper-repro-2508.19263.md", "0.25 to 0.45",
     "论文对 FP8 KV Cache 的原始主张必须被如实记录（含与本复现的冲突）"),
    ("dtype-format-tradeoffs.md", "优化前基线", "§3 带宽表的口径标注"),
    ("SKILL.md", "合并顺序", "跨 skill 依赖与合并顺序必须显式声明"),
]
for fname, needle, why in REQUIRED:
    path = SKILL_MD if fname == "SKILL.md" else REFS_DIR / fname
    if not path.is_file():
        fail(f"required doc missing: {fname}")
    elif needle not in path.read_text(encoding="utf-8"):
        fail(f"{fname}: must keep {needle!r} ({why})")

# ---- 7. sensitive content ----
SENSITIVE = [
    (r"\b(192\.168|10\.\d{1,3}|172\.(1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b",
     "private IP address"),
    (r"(?i)password\s*[:=]\s*['\"]?\S+", "credential-like literal"),
    (r"/home/(?!<user>|\$|\{)[A-Za-z0-9_.-]+/", "personal home path"),
    (r"(?i)yangxinyi|wuqicong|SplitZip|qwen_test_kv", "source-repo specific identifier"),
]
for path in [SKILL_MD] + sorted(REFS_DIR.glob("*.md")):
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
    "reference_docs": len(refs),
    "sections_found": sum(1 for s in SECTIONS if s in text),
    "anchors_found": anchors_found,
    "anchors_expected": len(ANCHORS),
    "numbers_checked": numbers_checked,
    "sensitive_findings": len(sensitive_findings),
    "sensitive_details": sensitive_findings,
}
RESULTS.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
print(json.dumps(result, indent=2, ensure_ascii=False))
sys.exit(0 if not failures else 1)
