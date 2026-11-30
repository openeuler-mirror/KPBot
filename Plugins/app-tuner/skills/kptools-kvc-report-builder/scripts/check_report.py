#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""KVC 特征测试报告独立体检脚本（kvc-report-builder 捆绑）。

用法：
    python check_report.py <report.html> [选项]

硬检查（任一失败 → exit 1）：
    utf8              报告可按 UTF-8 严格解码
    crlf              报告含 \\r 计数 = 0（LF 行尾）
    required_sections 报告非空且含结论区/证据区/修订记录三个必需区块
                      （空文件全计数为 0 仍会被其余检查放行——由本检查拦下）
    tag_balance       div/section/h2/h3/a/p/table/thead/tbody/tr/th/td/ul/ol/li 开闭配平
    id_unique         所有 id 属性唯一（data-* 等带连字符属性不误认）
    nav_dead_links    所有内部锚链接（href="#x"）均有对应 id
    refs              --ref/--refs 引用串在证据区可见摘录（或 --refs-in 原始文件）中
                      原样存在；只出现在结论区/注释里的数字单独归类不算存在
    anchors           --anchors 章节锚存在（id 属性或标题文本 token——C-2 不误配 C-21）

信息性（不影响 exit code）：
    orphan_anchors    从未被 href 引用的 id（新增 section 忘加 nav 时会露出来）
    baseline          --baseline 对比基线的漂移（外部改动检测；坏基线文件注明跳过）

基线：
    --write-baseline <file>  当前全部硬检查通过后，写出/更新基线 JSON
                             （bytes/行数/各计数/sha256；继承旧基线的 preserved 清单；
                             旧基线损坏时按新建处理并显式注明）

退出码：0 = 全部硬检查通过；1 = 存在硬失败；2 = 路径参数缺失/不可读
（报告 / --baseline / --refs / --refs-in；--write-baseline 不校验——首次建基线本就无文件）。

引用串存在性：
    --ref "141.2ms"   单个引用串，可重复
    --refs <file>     清单文件（UTF-8，每行一个，行内容须逐字符照抄目标原文）
    --refs-in <file>  附加存在性检查目标文件，可重复（默认基准 = 证据区可见摘录）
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

    # 必需区块（检视意见：报告被截断为空文件时所有开闭计数都是 0、其余默认
    # 检查全绿，首次建基线会把空报告登记为有效——空文件与缺必需区块必须硬失败）
    visible_all = re.sub(r"<[^>]+>", "", clean)
    required_missing = []
    for sec_id, label in (("sec-summary", "结论区（section id=\"sec-summary\"）"),
                          ("evid", "证据区（section id=\"evid\"）")):
        if not re.search(r"""(?<![\w-])id\s*=\s*["']%s["']""" % sec_id, clean):
            required_missing.append(label)
    if "修订记录" not in visible_all:
        required_missing.append("修订记录（footer 修订记录表）")
    nonempty = bool(html.strip())
    checks["required_sections"] = {
        "ok": nonempty and not required_missing,
        "empty": not nonempty,
        "missing": required_missing,
        "note": "报告须非空且含结论区/证据区/修订记录三个必需区块（建基线与终验共用此硬门）"}

    tags = {}
    ok = True
    for t in TAGS:
        o, c = count_tag(clean, t)
        tags[t] = [o, c]
        if o != c:
            ok = False
    checks["tag_balance"] = {"ok": ok, "tags": tags}

    # 检视意见：`data-id="X"` 类属性命中旧正则的 \bid——虚增 id 集、反向掩盖真
    # 死链；负向断言 (?<![\w-]) 只认真 id 属性
    ids = re.findall(r"""(?<![\w-])id\s*=\s*["']([^"']+)["']""", clean)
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
    """引用串存在性（检视意见两轮收紧）：

    - 默认比对基准 = 证据区可见摘录（+ --refs-in 原始文件）——只出现在结论区
      的数字不算存在（结论里手打/打错的数值恰是最需要拦住的类别）；
    - 注释/script/style 不参与比对：`<!-- 141.2ms -->` 注释幽灵不再放行，
      strip 后不可见的命中单独归入 outside_evidence。
    """
    if not refs:
        return None
    clean = strip_noise(html)
    m = re.search(r'<section\b[^>]*\bid\s*=\s*["\']evid["\'][^>]*>.*?</section>',
                  clean, flags=re.S | re.I)
    if m:
        basis = "evidence-section"
        target = re.sub(r"<[^>]+>", "", m.group(0))
    else:
        basis = "visible-text"
        target = re.sub(r"<[^>]+>", "", clean)
    outside_evidence, missing = [], []
    for r in refs:
        if r in target or any(r in t for t in extra_targets):
            continue
        if r in html:
            outside_evidence.append(r)
        else:
            missing.append(r)
    return {"ok": not (missing or outside_evidence), "checked": len(refs),
            "missing": missing, "outside_evidence": outside_evidence,
            "basis": basis}


def _anchor_token_in_text(anchor, text):
    """锚在标题文本里的整词匹配（检视意见：子串匹配 C-2 会命中 C-21，被删锚点
    被绿放——锚体系是 字母-数字，前缀碰撞系统性存在，必须按 token 边界比对）。"""
    pat = re.compile(r"(?<![A-Za-z0-9_-])" + re.escape(anchor) + r"(?![A-Za-z0-9_-])")
    return pat.search(text) is not None


def check_anchors(anchors, html):
    if not anchors:
        return None
    clean = strip_noise(html)
    # 检视意见：`data-id="X"` 等属性被旧正则 \bid 命中——负向断言限制为真 id 属性
    idset = set(re.findall(r"""(?<![\w-])id\s*=\s*["']([^"']+)["']""", clean))
    heads = headings(clean)
    missing = [a for a in anchors
               if (a not in idset) and not any(_anchor_token_in_text(a, t) for _, t in heads)]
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
    """读基线 JSON → (data, note)。检视意见：基线被截断/手改坏时只捕
    FileNotFoundError，JSONDecodeError 裸崩——独立体检工具对自身配置文件
    零容错；坏文件返回 None + 原因，对比按跳过处理（退出码策略同 not_found）。"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f), None
    except FileNotFoundError:
        return None, "not_found"
    except (OSError, ValueError) as e:
        return None, "corrupt: %s" % e


def _require_file(path, label):
    """入口路径校验（检视意见：--refs 打错字母 FileNotFoundError 裸 traceback）——
    缺失/不可读给单行错误 + exit 2（--write-baseline 不校验：首次建基线本就无文件）。"""
    if not path:
        return
    try:
        with open(path, "rb"):
            pass
    except OSError as e:
        print("错误：%s 文件不存在或不可读：%s（%s）" % (label, path, e), file=sys.stderr)
        sys.exit(2)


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

    _require_file(args.report, "报告")
    _require_file(args.baseline, "--baseline 基线")
    _require_file(args.refs, "--refs 清单")
    for p in args.refs_in:
        _require_file(p, "--refs-in 附加目标")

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
        base, base_note = load_baseline(args.baseline)
        if base_note == "not_found":
            result["baseline"] = {"mode": "compare", "ok": False,
                                  "error": "baseline file not found: %s" % args.baseline}
        elif base_note:
            result["baseline"] = {"mode": "compare", "ok": False,
                                  "error": "baseline 文件损坏（%s），跳过对比——"
                                           "请检查该文件是否被截断/手改坏" % base_note}
        else:
            drift = compare_baseline(base, stats)
            result["baseline"] = {"mode": "compare", "drift": drift,
                                  "preserved": base.get("preserved", [])}

    all_ok = all(c.get("ok", True) for c in checks.values() if isinstance(c, dict))

    if args.write_baseline:
        old, old_note = load_baseline(args.write_baseline)
        if old_note and old_note != "not_found":
            # 旧基线损坏：按新建处理并注明（继承链断裂要显式可见，不静默吞）
            result["write_baseline_warning"] = ("旧基线文件损坏（%s），preserved 清单"
                                                 "无法继承，按新建基线处理" % old_note)
            old = {}
        old = old or {}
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
