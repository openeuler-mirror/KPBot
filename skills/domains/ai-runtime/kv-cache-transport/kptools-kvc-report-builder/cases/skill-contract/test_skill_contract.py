#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tier-A contract tests for the kptools-kvc-report-builder skill (stdlib only).

覆盖：
  SKILL.md       frontmatter（name 与目录一致、description 含触发词、metadata 完整）
  资源完整性      evals/evals.json、evals/eval_queries.json、fixture 随包交付
  内容卫生        无设备厂商/型号词、无工号、无个人绝对路径、LF 行尾
  自包含          SKILL.md 引用的 scripts/、assets/ 随技能交付且真实可用
  脚本契约        check_report.py 对自带模板全绿、对 CRLF 破坏样本能抓出
  触发面          description 覆盖落卡/体检/修订记录的高频触发说法

注册说明（与其他技能不同的两处，均为有意为之）：
  1. 仓库 CHANGELOG.md 按 ITS 文首声明只记录 npm 包（`kpbot`）发布相关的变更，
     技能注册不走 CHANGELOG，因此本套件不含 CHANGELOG 条目检查。
  2. 技能的安装/发现注册面由 tests/platforms/test_codex_install.py 的计数回归守护
     （tests/fixtures/codex-skill-counts.json 三口径计数）。增删本技能时按
     docs/platforms/codex.md「验证」节协议在候选合并树重测，fixture 与 docs/platforms/codex.md
     计数段落成对更新（!499 先例）；同批多 PR 时后合入者在新基线重测。

运行：
  bash skills/domains/ai-runtime/kv-cache-transport/kptools-kvc-report-builder/cases/skill-contract/run.sh
  产物 results/result.json；退出码 0 = 全部通过
"""

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CASE_DIR = Path(__file__).resolve().parent
SKILL_DIR = CASE_DIR.parents[1]
REPO = SKILL_DIR.parents[4]

SCAN_DIRS = ("evals", "assets", "scripts")
SCAN_FILES = ("SKILL.md",)

VENDOR_WORDS = ["".join(p) for p in (
    ("鲲", "鹏"), ("昇", "腾"), ("kun", "peng"), ("Kun", "peng"),
    ("As", "cend"), ("as", "cend"), ("N", "PU"), ("910", "B"),
    ("At", "las"), ("H", "BM"),
)]
EMPLOYEE_ID = re.compile(r"\b[lw]\d{8}\b")
PERSONAL_PATH = re.compile(r"/home/[A-Za-z0-9_.-]+|C:\\Users\\")

TRIGGER_TOKENS = ("KVC 报告", "落卡", "体检", "修订记录")

# 采集/解析/部署属于上游或相邻技能的职责，本技能不得引用这些未随包交付的脚本与工具
DANGLING_REFS = (
    "deploy_mooncake_so.sh", "analyze_ttft.py", "collect_env.sh",
    "deploy_ttft_full.sh", "probe_mooncake.sh", "hccn_tool",
    "kptools-ascend-", "kptools-mooncake-", "kptools-tpsplit-",
    "kptools-dplb-", "kptools-nmon", "kptools-network-collector",
)

# 本技能声明为 tool_assisted，随包交付的交付物必须存在
DELIVERED_RESOURCES = ("scripts/check_report.py", "assets/report_template.html")

# 家族姊妹技能 canonical 名单（上游输入表引用）；旧名 kptools-kvc-kv-structure-analyzer
# 是 !493 改名前的历史名，防漂移：任何文件里再出现旧名即失败
CANONICAL_SIBLING = "kptools-kvc-structure-analyzer"
LEGACY_SIBLING = "kptools-kvc-kv-structure-analyzer"


def read(path):
    return Path(path).read_text(encoding="utf-8")


def frontmatter():
    text = read(SKILL_DIR / "SKILL.md")
    assert text.startswith("---\n"), "missing YAML frontmatter"
    end = text.find("\n---\n", 4)
    assert end != -1, "unterminated YAML frontmatter"
    flat = {}
    root = None
    for line in text[4:end].splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.startswith("  "):
            key, _, value = line.strip().partition(":")
            flat["%s.%s" % (root, key.strip())] = value.strip().strip('"')
        else:
            key, _, value = line.partition(":")
            root = key.strip()
            flat[root] = value.strip().strip('"')
    return flat


def scanned_files():
    files = [SKILL_DIR / name for name in SCAN_FILES]
    for d in SCAN_DIRS:
        files.extend(sorted((SKILL_DIR / d).rglob("*")))
    return [f for f in files
            if f.is_file() and "__pycache__" not in f.parts and f.suffix != ".pyc"]


def index_eol(path):
    """已入库文件以 git 索引的 eol 为准（i/lf、i/crlf），未入库返回 None。

    这样 Windows 上 autocrlf 检出产生的工作区 CRLF 不会误报；真正以 CRLF
    形态提交进仓库的文件（i/crlf）才会判失败。无 git 或独立拷贝时返回 None，
    由调用方回退到原始字节检查。
    """
    try:
        r = subprocess.run(
            ["git", "-C", str(REPO), "ls-files", "--eol", "--", str(path)],
            capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    m = re.search(r"i/(lf|crlf|mixed|none)", r.stdout)
    return m.group(1) if m else None


def run_checker(args):
    """以当前解释器运行 check_report.py，返回 (returncode, stdout json or None)。"""
    cmd = [sys.executable, str(SKILL_DIR / "scripts" / "check_report.py")] + args
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    try:
        doc = json.loads(r.stdout) if r.stdout.strip() else None
    except json.JSONDecodeError:
        doc = None
    return r.returncode, doc


class TestFrontmatter(unittest.TestCase):
    def test_name_matches_directory(self):
        self.assertEqual(frontmatter()["name"], SKILL_DIR.name)

    def test_description_covers_triggers(self):
        desc = frontmatter()["description"]
        for token in TRIGGER_TOKENS:
            self.assertIn(token, desc, "description 缺少触发词 %s" % token)

    def test_metadata_complete(self):
        fm = frontmatter()
        self.assertTrue(fm.get("license"))
        self.assertEqual(fm.get("metadata.skill_type"), "tool_assisted")
        for key in ("category", "activation_mode", "version"):
            self.assertTrue(fm.get("metadata.%s" % key), "metadata.%s 缺失" % key)
        # the domain lives in skill.yaml, not in frontmatter (hard rule 5)
        self.assertIn("domain: ai-runtime", read(SKILL_DIR / "skill.yaml"))
        self.assertFalse(fm.get("metadata.domain"))


class TestResources(unittest.TestCase):
    def test_evals_json(self):
        data = json.loads(read(SKILL_DIR / "evals" / "evals.json"))
        self.assertEqual(data["skill_name"], SKILL_DIR.name)
        ids = [e["id"] for e in data["evals"]]
        self.assertEqual(len(ids), len(set(ids)))
        for e in data["evals"]:
            self.assertTrue(e["prompt"])
            self.assertTrue(e["expected_output"])
            self.assertTrue(e["assertions"], "eval %s 缺 assertions" % e.get("id"))
            self.assertTrue(e.get("eval_name"), "eval %s 缺 eval_name" % e.get("id"))
            for rel in e.get("files", []):
                self.assertTrue(
                    (SKILL_DIR / rel).is_file(),
                    "eval %s 引用的 fixture 未随包交付: %s" % (e.get("id"), rel))

    def test_eval_queries_json(self):
        data = json.loads(read(SKILL_DIR / "evals" / "eval_queries.json"))
        self.assertEqual(data["skill_name"], SKILL_DIR.name)
        pos = [q for q in data["queries"] if q["should_trigger"]]
        neg = [q for q in data["queries"] if not q["should_trigger"]]
        self.assertGreaterEqual(len(pos), 8)
        self.assertGreaterEqual(len(neg), 8)
        for q in data["queries"]:
            self.assertTrue(q["prompt"])
            self.assertTrue(q.get("note"))


class TestHygiene(unittest.TestCase):
    def test_no_vendor_or_chip_words(self):
        hits = []
        for path in scanned_files():
            text = read(path)
            for word in VENDOR_WORDS:
                if word in text:
                    hits.append("%s: %s" % (path.relative_to(SKILL_DIR), word))
        self.assertEqual(hits, [], "发现厂商/型号词: %s" % hits)

    def test_no_employee_ids_or_personal_paths(self):
        hits = []
        for path in scanned_files():
            text = read(path)
            if EMPLOYEE_ID.search(text):
                hits.append("%s: employee-id" % path.relative_to(SKILL_DIR))
            if PERSONAL_PATH.search(text):
                hits.append("%s: personal-path" % path.relative_to(SKILL_DIR))
        self.assertEqual(hits, [], "发现工号/个人路径: %s" % hits)

    def test_lf_only(self):
        bad = []
        for path in scanned_files():
            eol = index_eol(path)
            if eol is None:
                eol = "crlf" if b"\r" in path.read_bytes() else "lf"
            if eol in ("crlf", "mixed"):
                bad.append("%s (%s)" % (path.relative_to(SKILL_DIR), eol))
        self.assertEqual(bad, [], "存在 CRLF 行尾: %s" % bad)


class TestSelfContained(unittest.TestCase):
    def test_no_dangling_external_refs(self):
        """技能不得指向未随包交付的采集/解析/部署脚本或相邻技能内部资源。"""
        hits = []
        for path in scanned_files():
            text = read(path)
            for token in DANGLING_REFS:
                if token in text:
                    hits.append("%s: %s" % (path.relative_to(SKILL_DIR), token))
        self.assertEqual(hits, [], "引用了未随技能交付的资源: %s" % hits)

    def test_delivered_resources_exist(self):
        """tool_assisted 技能：SKILL.md 引用的脚本与模板必须随包交付。"""
        for rel in DELIVERED_RESOURCES:
            self.assertTrue((SKILL_DIR / rel).is_file(), "缺少交付物 %s" % rel)
        skill_text = read(SKILL_DIR / "SKILL.md")
        for rel in DELIVERED_RESOURCES:
            self.assertIn(rel.split("/", 1)[1].rsplit("/", 1)[-1] or rel, skill_text,
                          "SKILL.md 未引用交付物 %s" % rel)

    def test_checker_stdlib_only(self):
        """check_report.py 必须纯标准库（compatibility 声明的可移植前提）。"""
        source = read(SKILL_DIR / "scripts" / "check_report.py")
        imports = set(re.findall(r"^\s*(?:import|from)\s+([A-Za-z_][\w.]*)", source, re.M))
        allowed = {"argparse", "datetime", "hashlib", "json", "re", "sys"}
        self.assertEqual(imports - allowed, set(),
                        "check_report.py 引入了非标准库依赖: %s" % (imports - allowed))


class TestFamilyNames(unittest.TestCase):
    """家族姊妹名防漂移（检视意见：上游输入表曾写 kptools-kvc-kv-structure-analyzer
    ——!493 改名后的旧名，两 MR 任一先后合入都会让路由指向不存在的名字）。"""

    def test_canonical_sibling_referenced(self):
        text = read(SKILL_DIR / "SKILL.md")
        self.assertIn(CANONICAL_SIBLING, text,
                      "SKILL.md 上游输入表应引用 canonical 名 %s" % CANONICAL_SIBLING)

    def test_no_legacy_sibling_name_anywhere(self):
        hits = []
        for path in scanned_files():
            if LEGACY_SIBLING in read(path):
                hits.append(str(path.relative_to(SKILL_DIR)))
        self.assertEqual(hits, [], "发现旧名 %s: %s" % (LEGACY_SIBLING, hits))


class TestScriptContract(unittest.TestCase):
    """脚本真实可用：全绿模板必须过，破坏样本必须被抓出。"""

    def test_template_passes_checker(self):
        rc, doc = run_checker([str(SKILL_DIR / "assets" / "report_template.html")])
        self.assertEqual(rc, 0, "自带模板未过 check_report.py")
        self.assertTrue(doc and doc.get("all_ok"))

    def test_checker_catches_crlf(self):
        with tempfile.TemporaryDirectory() as tmp:
            broken = Path(tmp) / "broken.html"
            raw = (SKILL_DIR / "assets" / "report_template.html").read_bytes()
            broken.write_bytes(raw.replace(b"\n", b"\r\n"))
            rc, doc = run_checker([str(broken)])
            self.assertEqual(rc, 1, "CRLF 破坏样本未被 check_report.py 抓出")
            self.assertTrue(doc and not doc["checks"]["crlf"]["ok"])

    def test_checker_rejects_empty_report(self):
        """空报告：所有开闭计数为 0、默认检查全绿——必须被必需区块硬门拦下，
        不得建基线（检视意见）。"""
        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp) / "empty.html"
            empty.write_bytes(b"")
            rc, doc = run_checker([str(empty), "--write-baseline",
                                   str(Path(tmp) / "b.json")])
            self.assertEqual(rc, 1, "空报告应硬失败")
            self.assertTrue(doc and not doc["checks"]["required_sections"]["ok"])
            self.assertTrue(doc["checks"]["required_sections"]["empty"])
            self.assertFalse(Path(tmp, "b.json").exists(), "空报告不得建基线")

    def test_checker_rejects_report_missing_sections(self):
        """有内容但缺证据区/修订记录：仍应硬失败（非空 ≠ 结构完整）。"""
        with tempfile.TemporaryDirectory() as tmp:
            partial = Path(tmp) / "partial.html"
            partial.write_text("<html><body><p>只有结论没有证据区</p></body></html>",
                               encoding="utf-8")
            rc, doc = run_checker([str(partial)])
            self.assertEqual(rc, 1)
            self.assertTrue(doc and not doc["checks"]["required_sections"]["ok"])

    def test_checker_anchor_prefix_collision(self):
        """锚存在性 token 匹配：报告里只有 C-21 时，--anchors C-2 必须判缺失
        （旧子串匹配会绿放被删锚点的悬空引用）。"""
        with tempfile.TemporaryDirectory() as tmp:
            rep = Path(tmp) / "a.html"
            rep.write_text(
                '<section id="evid"><h3 id="C-21">C-21｜条目</h3></section>'
                "<footer><h2>修订记录</h2></footer>", encoding="utf-8")
            rc, doc = run_checker([str(rep), "--anchors", "C-2"])
            self.assertFalse(doc["checks"]["anchors"]["ok"], "C-2 不得被 C-21 前缀绿放")
            self.assertIn("C-2", doc["checks"]["anchors"]["missing"])
            rc2, doc2 = run_checker([str(rep), "--anchors", "C-21"])
            self.assertTrue(doc2["checks"]["anchors"]["ok"], "C-21 本身应判存在")

    def test_checker_data_id_not_an_anchor_id(self):
        """data-id 属性不得进 id 集（旧正则 \bid 会把 PHANTOM-9 判存在、
        虚增 id_unique 口径并掩盖真死链）。"""
        with tempfile.TemporaryDirectory() as tmp:
            rep = Path(tmp) / "a.html"
            rep.write_text(
                '<section id="evid"><div data-id="PHANTOM-9">x</div></section>'
                "<footer><h2>修订记录</h2></footer>", encoding="utf-8")
            rc, doc = run_checker([str(rep), "--anchors", "PHANTOM-9"])
            self.assertFalse(doc["checks"]["anchors"]["ok"],
                             "data-id 值不得当锚点 id")

    def test_checker_refs_comment_only_not_found(self):
        """引用串只出现在 HTML 注释里：不算存在（防打错预检被注释幽灵绕过）。"""
        with tempfile.TemporaryDirectory() as tmp:
            rep = Path(tmp) / "a.html"
            rep.write_text(
                '<section id="evid"><p>证据区没有该数字</p></section>'
                "<!-- 141.2ms --><footer><h2>修订记录</h2></footer>", encoding="utf-8")
            rc, doc = run_checker([str(rep), "--ref", "141.2ms"])
            self.assertFalse(doc["checks"]["refs"]["ok"], "注释命中不得放行")
            self.assertIn("141.2ms", doc["checks"]["refs"]["outside_evidence"])

    def test_checker_refs_conclusion_only_not_found(self):
        """引用串只出现在结论区正文、证据区没有：不算存在（结论里的数字必须有
        证据区摘录或 --refs-in 原始文件支撑）。"""
        with tempfile.TemporaryDirectory() as tmp:
            rep = Path(tmp) / "a.html"
            rep.write_text(
                '<section id="sec-summary"><p>结论 2.61GB</p></section>'
                '<section id="evid"><p>证据区原文摘录</p></section>'
                "<footer><h2>修订记录</h2></footer>", encoding="utf-8")
            rc, doc = run_checker([str(rep), "--ref", "2.61GB"])
            self.assertFalse(doc["checks"]["refs"]["ok"], "仅结论区出现不得放行")
            self.assertIn("2.61GB", doc["checks"]["refs"]["outside_evidence"])
            raw = Path(tmp) / "raw.txt"
            raw.write_text("total 2.61GB", encoding="utf-8")
            rc2, doc2 = run_checker([str(rep), "--ref", "2.61GB", "--refs-in", str(raw)])
            self.assertTrue(doc2["checks"]["refs"]["ok"],
                            "--refs-in 原始文件命中应放行")

    def test_checker_bad_baseline_degrades(self):
        """坏基线 JSON：注明损坏跳过对比，不裸崩（检视意见：独立体检工具对自身
        配置文件零容错）。"""
        with tempfile.TemporaryDirectory() as tmp:
            rep = SKILL_DIR / "assets" / "report_template.html"
            bad = Path(tmp) / "b.json"
            bad.write_text('{"bytes": 12', encoding="utf-8")
            rc, doc = run_checker([str(rep), "--baseline", str(bad)])
            self.assertEqual(rc, 0, "坏基线是信息性跳过，不应影响硬检查退出码")
            self.assertIn("损坏", doc["baseline"]["error"])

    def test_checker_missing_path_args_exit_2(self):
        """--refs/--refs-in/--baseline 指向不存在文件：单行错误 + exit 2
        （检视意见：路径打错字母即未捕获 FileNotFoundError，工作流中断且不可读）。"""
        with tempfile.TemporaryDirectory() as tmp:
            missing = str(Path(tmp) / "nope.txt")
            rep = str(SKILL_DIR / "assets" / "report_template.html")
            for extra in (["--refs", missing], ["--refs-in", missing],
                          ["--baseline", missing]):
                cmd = [sys.executable, str(SKILL_DIR / "scripts" / "check_report.py"),
                       rep] + extra
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
                self.assertEqual(r.returncode, 2, "%s 应 exit 2: %s" % (extra, r.stderr))
                self.assertTrue(r.stderr.strip(), "应给单行错误信息")
                self.assertNotIn("Traceback", r.stderr, "不得裸 traceback")


class TestTriggerSurface(unittest.TestCase):
    def test_skill_discoverable_at_install_surface(self):
        """安装器按 catalog 枚举技能并把它们平铺安装到 <tool>/skills/<name>/；本技能必须可被枚举。"""
        self.assertTrue(SKILL_DIR.is_dir())
        self.assertTrue((SKILL_DIR / "SKILL.md").is_file())
        # The installers take the skill source from the catalog; the directory layout
        # (package skills/ tree or domain directory) is not part of the contract.

    def test_description_pushes_common_paraphrases(self):
        """落卡/体检场景的口语化说法也应覆盖（欠触发防护）。"""
        desc = frontmatter()["description"]
        for token in ("把这条结论加进报告", "手改"):
            self.assertIn(token, desc)


if __name__ == "__main__":
    unittest.main(verbosity=2)
