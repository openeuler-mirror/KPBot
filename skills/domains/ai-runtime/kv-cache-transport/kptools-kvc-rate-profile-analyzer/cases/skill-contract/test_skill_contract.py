#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tier-A contract tests for the kptools-kvc-rate-profile-analyzer skill (stdlib only).

覆盖：
  SKILL.md       frontmatter（name 与目录一致、description 含触发词、metadata 完整）
  资源完整性      evals/evals.json、evals/eval_queries.json
  内容卫生        无设备厂商/型号词、无工号、无个人绝对路径、LF 行尾
                 （扫描面 = SKILL.md + evals/ + references/ + scripts/ 全部交付文件）
  自包含         不得引用未随技能交付的采集/解析/部署脚本；
                 脚本型技能：SKILL.md 引用的 scripts/*.py 必须实际交付
  触发面         description 覆盖速率剖面场景的高频触发说法
  脚本冒烟        合成最小数据 → analyze_rate_profile.py 端到端 → JSON 双口径关键指标

注册说明（与其他技能不同的两处，均为有意为之）：
  1. 仓库 CHANGELOG.md 按 ITS 文首声明只记录 npm 包（`kpbot`）发布相关的变更，
     技能注册不走 CHANGELOG，因此本套件不含 CHANGELOG 条目检查。
  2. 技能的安装/发现注册面由 tests/platforms/test_codex_install.py 的计数回归守护
     （tests/fixtures/codex-skill-counts.json 三口径计数）。增删本技能时，
     按 docs/platforms/codex.md「验证」节协议在候选合并树重测，fixture 与 docs/platforms/codex.md
     计数段落成对更新（!499 先例）；同批多 PR 时后合入者在新基线重测。

全量回归：scripts/test_regression.py（41 断言，含多源合成数据与五类负样本）
不在本套件内默认运行——设 KVCRP_FULL_REGRESSION=1 手动触发（见
TestScriptSmoke.test_full_regression_opt_in）。

运行：
  bash skills/domains/ai-runtime/kv-cache-transport/kptools-kvc-rate-profile-analyzer/cases/skill-contract/run.sh
  产物 results/result.json；退出码 0 = 全部通过
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CASE_DIR = Path(__file__).resolve().parent
SKILL_DIR = CASE_DIR.parents[1]
REPO = SKILL_DIR.parents[4]

SCAN_DIRS = ("evals", "references", "scripts")
SCAN_FILES = ("SKILL.md",)

VENDOR_WORDS = ["".join(p) for p in (
    ("鲲", "鹏"), ("昇", "腾"), ("kun", "peng"), ("Kun", "peng"),
    ("As", "cend"), ("as", "cend"), ("N", "PU"), ("910", "B"),
    ("At", "las"), ("H", "BM"),
)]
EMPLOYEE_ID = re.compile(r"\b[lw]\d{8}\b")
PERSONAL_PATH = re.compile(r"/home/[A-Za-z0-9_.-]+|C:\\Users\\")

TRIGGER_TOKENS = ("带宽利用率", "跑满", "突发", "峰值")

# 采集/解析/部署属于上游或相邻技能的职责，本技能不得引用这些未随包交付的脚本与工具
DANGLING_REFS = (
    "hccn_tool", "deploy_mooncake_so.sh", "analyze_ttft.py",
    "collect_pack.sh", "fetch_logs.sh", "deploy_ttft_full.sh",
)

# SKILL.md 中声明的随包脚本（§2 脚本清单）——必须实际存在于 scripts/
SHIPPED_SCRIPTS = (
    "scripts/analyze_rate_profile.py",
    "scripts/gen_synth_timeline.py",
    "scripts/test_regression.py",
)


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
        for key in ("skill_type", "category", "activation_mode", "version"):
            self.assertTrue(fm.get("metadata.%s" % key), "metadata.%s 缺失" % key)
        # the domain lives in skill.yaml, not in frontmatter (hard rule 5)
        self.assertIn("domain: ai-runtime", read(SKILL_DIR / "skill.yaml"))
        self.assertFalse(fm.get("metadata.domain"))
        # 脚本型技能：声明携带 scripts/ 与运行副作用
        self.assertEqual(fm.get("metadata.side_effect_free"), "false")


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
        """技能不得指向未随包交付的采集/解析/部署脚本或工具。"""
        hits = []
        for path in scanned_files():
            text = read(path)
            for token in DANGLING_REFS:
                if token in text:
                    hits.append("%s: %s" % (path.relative_to(SKILL_DIR), token))
        self.assertEqual(hits, [], "引用了未随技能交付的资源: %s" % hits)

    def test_scripts_dir_shipped_and_referenced_scripts_exist(self):
        """脚本型技能：SKILL.md 声明的脚本必须实际随技能交付且可执行语法自检。"""
        self.assertTrue((SKILL_DIR / "scripts").is_dir(),
                        "脚本型技能应携带 scripts/（SKILL.md §2 已声明）")
        for rel in SHIPPED_SCRIPTS:
            path = SKILL_DIR / rel
            self.assertTrue(path.is_file(), "SKILL.md 声明的 %s 未随包交付" % rel)
            r = subprocess.run(
                [sys.executable, "-c",
                 "import ast,sys;ast.parse(open(sys.argv[1],encoding='utf-8').read())",
                 str(path)],
                capture_output=True, timeout=60)
            self.assertEqual(r.returncode, 0, "%s 语法不可解析: %s" % (rel, r.stderr))


class TestTriggerSurface(unittest.TestCase):
    def test_skill_discoverable_at_install_surface(self):
        """安装器按 catalog 枚举技能并把它们平铺安装到 <tool>/skills/<name>/；本技能必须可被枚举。"""
        self.assertTrue(SKILL_DIR.is_dir())
        self.assertTrue((SKILL_DIR / "SKILL.md").is_file())
        # The installers take the skill source from the catalog; the directory layout
        # (package skills/ tree or domain directory) is not part of the contract.

    def test_description_pushes_common_paraphrases(self):
        """速率剖面场景的口语化说法也应覆盖（欠触发防护）。"""
        desc = frontmatter()["description"]
        for token in ("帮我看看", "这个速率正常吗"):
            self.assertIn(token, desc)


class TestScriptSmoke(unittest.TestCase):
    def test_end_to_end_bw_timeline_pipeline(self):
        """gen_synth_timeline.py --bw-demo → analyze_rate_profile.py 端到端冒烟。

        校验分析器对备选输入（bw_timeline）跑通且 JSON 结果包含双口径关键指标
        （峰值样本、非零样本统计、降级声明）。生成物写入临时目录，不污染仓库。
        """
        with tempfile.TemporaryDirectory(prefix="kvcrp-contract-") as tmp:
            gen = subprocess.run(
                [sys.executable, str(SKILL_DIR / "scripts" / "gen_synth_timeline.py"),
                 os.path.join(tmp, "src"), "--bw-demo", os.path.join(tmp, "bwdemo")],
                capture_output=True, text=True, timeout=300,
                encoding="utf-8", errors="replace")
            self.assertEqual(gen.returncode, 0, "gen_synth_timeline.py 失败: %s" % gen.stderr[-400:])
            self.assertTrue((Path(tmp) / "bwdemo" / "bw_timeline.csv").is_file())

            out_json = os.path.join(tmp, "out.json")
            ana = subprocess.run(
                [sys.executable, str(SKILL_DIR / "scripts" / "analyze_rate_profile.py"),
                 os.path.join(tmp, "bwdemo"), "--json", out_json,
                 "-o", os.path.join(tmp, "report.md")],
                capture_output=True, text=True, timeout=300,
                encoding="utf-8", errors="replace")
            self.assertEqual(ana.returncode, 0,
                             "analyze_rate_profile.py 失败: %s" % ana.stderr[-400:])
            data = json.loads(Path(out_json).read_text(encoding="utf-8"))
            self.assertIn("peak", data)
            self.assertIn("peak_window_s", data["peak"])
            self.assertIn("granularity", data)
            self.assertIsNotNone(data["granularity"]["sample_count"])
            # 聚合-only 输入必须显式降级（每芯片列禁用，见 references/input-format.md）
            self.assertTrue(any("聚合-only" in d for d in data["degradations"]),
                            "聚合-only 输入未声明降级: %s" % data["degradations"])

    def test_full_regression_opt_in(self):
        """全量回归（41 断言）按需手动运行：KVCRP_FULL_REGRESSION=1 时才执行。

        默认跳过以控制契约套件时长；改动 scripts/ 后应手动跑
        bash scripts 目录下 test_regression.py 或设置该环境变量再运行本套件。
        """
        if os.environ.get("KVCRP_FULL_REGRESSION") != "1":
            self.skipTest("set KVCRP_FULL_REGRESSION=1 to run the full 41-check regression")
        r = subprocess.run(
            [sys.executable, str(SKILL_DIR / "scripts" / "test_regression.py")],
            capture_output=True, text=True, timeout=1800,
            encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stdout[-2000:])


if __name__ == "__main__":
    unittest.main(verbosity=2)
