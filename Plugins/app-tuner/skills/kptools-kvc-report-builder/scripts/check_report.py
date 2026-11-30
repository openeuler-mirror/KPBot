#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""KVC 特征测试报告独立体检脚本（kvc-report-builder 捆绑）。

用法：
    python check_report.py <report.html> [选项]

硬检查（任一失败 → exit 1）：
    utf8            报告可按 UTF-8 严格解码
    crlf            报告含 \\r 计数 = 0（LF 行尾）
    tag_balance     div/section/h2/h3/a/p/table/thead/tbody/tr/th/td/ul/ol/li 开闭配平
    id_unique       所有 id 属性唯一
    nav_dead_links  所有内部锚链接（href="#x"）均有对应 id
    refs            --ref/--refs 给出的引用串在目标文件中原样存在（防打错）
    anchors         --anchors 给出的章节锚存在（h3 的 id 属性或标题文本形态）

信息性（不影响 exit code）：
    orphan_anchors  从未被 href 引用的 id（新增 section 忘加 nav 时会露出来）
    baseline        --baseline 对比基线的漂移（外部改动检测）

基线：
    --write-baseline <file>  当前全部硬检查通过后，写出/更新基线 JSON
                             （bytes/行数/各计数/sha256；继承旧基线的 preserved 清单）

引用串存在性：
    --ref "141.2ms"   单个引用串，可重复
    --refs <file>     清单文件（UTF-8，每行一个，行内容须逐字符照抄目标原文）
    --refs-in <file>  附加存在性检查目标文件，可重复（默认只查报告本身）
"""

import argparse
import datetime
import hashlib
import json
import re
import sys

TAGS = ["div", "section", "h2", "h3", "a", "p", "table",
        "thead", "tbody", "tr", "th", "td", "ul", "ol", "li"]
CLASSES = ["card", "kpi", "src", "note"]


def strip_noise(html):
    """去掉注释 / script / style，避免其中的伪标签干扰计数与链接收集。"""
    html = re.sub(r"<!--.*?-->", "", html, flags=re.S)
    html = re.sub(r"<script\b.*?</script>", "", html, flags=re.S | re.I)
    html = re.sub(r"<style\b.*?</style>", "", html, flags=re.S | re.I)
    return html


def count_tag(html, tag):
    opens = len(re.findall(r"<%s(?:\s[^>]*)?>" % tag, html, flags=re.I))
    closes = len(re.findall(r"</%s\s*>" % tag, html, flags=re.I))
    return opens, closes


def class_count(html, cls):
    n = 0
    for m in re.finditer(r"""class\s*=\s*["']([^"']*)["']""", html, flags=re.I):
        if cls in m.group(1).split():
            n += 1
    return n


def headings(html):
    """返回 [(级别, 纯文本)]，标题文本去掉内嵌标签。"""
    out = []
    for m in re.finditer(r"<h([1-6])[^>]*>(.*?)</h\1>", html, flags=re.S | re.I):
        text = re.sub(r"<[^>]+>", "", m.group(2))
        out.append((int(m.group(1)), text.strip()))
    return out


def read_text(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def run_checks(raw):
    """硬检查 + stats。返回 (checks, stats)；UTF-8 失败时 checks 里只有 utf8。"""
    checks = {}
    try:
        html = raw.decode("utf-8")
        checks["utf8"] = {"ok": True}
    except UnicodeDecodeError as e:
        checks["utf8"] = {"ok": False, "error": str(e)}
        return checks, None

    cr = raw.count(b"\r")
    checks["crlf"] = {"ok": cr == 0, "count": cr}

    clean = strip_noise(html)

    tags = {}
    ok = True
    for t in TAGS:
        o, c = count_tag(clean, t)
        tags[t] = [o, c]
        if o != c:
            ok = False
    checks["tag_balance"] = {"ok": ok, "tags": tags}

    ids = re.findall(r"""\bid\s*=\s*["']([^"']+)["']""", clean)
    dup = sorted({i for i in ids if ids.count(i) > 1})
    checks["id_unique"] = {"ok": not dup, "duplicates": dup}

    hrefs = re.findall(r"""href\s*=\s*["']#([^"']+)["']""", clean)
    idset = set(ids)
    dead = sorted({h for h in hrefs if h not in idset})
    checks["nav_dead_links"] = {"ok": not dead, "dead": dead}

    # 孤儿锚（信息性）：既没被 href 引用，可见文本里也只出现一次（自己那条标题）。
    # 证据锚（如 C-2）通常以"见 C-2"文本形态被引用，出现 >= 2 次即不算孤儿。
    visible = re.sub(r"<[^>]+>", "", clean)
    orphan = sorted(i for i in idset
                    if i != "nav" and i not in set(hrefs) and visible.count(i) < 2)
    checks["orphan_anchors"] = {"informational": True, "unreferenced": orphan}

    counts = {"id": len(ids), "href": len(hrefs)}
    for t in TAGS:
        counts[t] = tags[t][0]
    for c in CLASSES:
        counts[c] = class_count(clean, c)
    stats = {
        "bytes": len(raw),
        "lines": len(html.splitlines()),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "counts": counts,
    }
    return checks, stats


def check_refs(refs, html, extra_targets):
    if not refs:
        return None
    missing = [r for r in refs if (r not in html) and not any(r in t for t in extra_targets)]
    return {"ok": not missing, "checked": len(refs), "missing": missing}


def check_anchors(anchors, html):
    if not anchors:
        return None
    idset = set(re.findall(r"""\bid\s*=\s*["']([^"']+)["']""", html))
    heads = headings(html)
    missing = [a for a in anchors if (a not in idset) and not any(a in text for _, text in heads)]
    return {"ok": not missing, "checked": len(anchors), "missing": missing}


def compare_baseline(base, stats):
    drift = {}
    for key in ("bytes", "lines"):
        if key in base and base[key] != stats[key]:
            drift[key] = {"expected": base[key], "actual": stats[key]}
    for key, val in base.get("counts", {}).items():
        actual = stats["counts"].get(key)
        if actual is not None and val != actual:
            drift["counts." + key] = {"expected": val, "actual": actual}
    # 内容指纹比对（检视意见：bytes/lines/counts 只对结构敏感——等长数字手改
    # 141.2ms→141.9ms 五处后三项全不变、sha256 必变。证据数字被静默手改是
    # "识别并保留用户外部改动"承诺下最危险的漂移类别，必须可见）
    if "sha256" in base and base["sha256"] != stats["sha256"]:
        drift["sha256"] = {
            "expected": base["sha256"][:16] + "…",
            "actual": stats["sha256"][:16] + "…",
            "note": "内容指纹不一致——数字被等长修改时 bytes/lines/counts 全不变，"
                    "只有 sha256 能暴露（手动编辑/模板漂移/数字手改都算 content 漂移）"}
    return drift


def write_baseline(path, stats, preserved):
    doc = {
        "bytes": stats["bytes"],
        "lines": stats["lines"],
        "sha256": stats["sha256"],
        "counts": stats["counts"],
        "preserved": preserved,
        "updated_at": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
        f.write("\n")


def load_baseline(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def main():
    ap = argparse.ArgumentParser(description="KVC 报告独立体检（配平/死链/锚点/基线/引用存在性）")
    ap.add_argument("report", help="报告 HTML 路径")
    ap.add_argument("--baseline", help="与基线 JSON 对比（信息性漂移，不计入失败）")
    ap.add_argument("--write-baseline", dest="write_baseline",
                    help="硬检查全过后写出/更新基线（继承 preserved 清单）")
    ap.add_argument("--ref", action="append", default=[],
                    help="单个引用串，可重复（如 --ref \"141.2ms\"）")
    ap.add_argument("--refs", help="引用串清单文件（UTF-8，每行一个）")
    ap.add_argument("--refs-in", action="append", default=[],
                    help="引用串存在性的附加目标文件，可重复")
    ap.add_argument("--anchors", help="章节锚清单，逗号分隔（如 C-2,④-A）")
    args = ap.parse_args()

    with open(args.report, "rb") as f:
        raw = f.read()
    try:
        html = raw.decode("utf-8")
    except UnicodeDecodeError as e:
        print(json.dumps({"report": args.report, "checks": {"utf8": {"ok": False, "error": str(e)}},
                          "all_ok": False}, ensure_ascii=False, indent=2))
        sys.exit(1)

    extra_targets = []
    for p in args.refs_in:
        extra_targets.append(read_text(p))

    checks, stats = run_checks(raw)

    refs = list(args.ref)
    if args.refs:
        for line in read_text(args.refs).splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                refs.append(line)
    r = check_refs(refs, html, extra_targets)
    if r is not None:
        checks["refs"] = r

    anchors = []
    if args.anchors:
        anchors = [a.strip() for a in args.anchors.split(",") if a.strip()]
    a = check_anchors(anchors, html)
    if a is not None:
        checks["anchors"] = a

    result = {"report": args.report, "checks": checks, "stats": stats, "baseline": None}

    if args.baseline:
        base = load_baseline(args.baseline)
        if base is None:
            result["baseline"] = {"mode": "compare", "ok": False,
                                 "error": "baseline file not found: %s" % args.baseline}
        else:
            drift = compare_baseline(base, stats)
            result["baseline"] = {"mode": "compare", "drift": drift,
                                  "preserved": base.get("preserved", [])}

    all_ok = all(c.get("ok", True) for c in checks.values() if isinstance(c, dict))

    if args.write_baseline:
        old = load_baseline(args.write_baseline) or {}
        preserved = old.get("preserved", [])
        if not all_ok:
            result["write_baseline"] = {"ok": False,
                                        "error": "hard checks failed; baseline not written"}
        else:
            write_baseline(args.write_baseline, stats, preserved)
            result["write_baseline"] = {"ok": True, "path": args.write_baseline,
                                        "preserved_inherited": len(preserved)}

    result["all_ok"] = all_ok
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
