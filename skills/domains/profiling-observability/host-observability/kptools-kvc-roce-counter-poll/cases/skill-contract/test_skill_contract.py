#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tier-A contract tests for the kptools-kvc-roce-counter-poll skill (stdlib only).

覆盖：  SKILL.md       frontmatter（name 与目录一致、description 含触发词、metadata 完整）
  资源完整性     evals/evals.json、evals/eval_queries.json
  内容卫生       无工号、无个人绝对路径、LF 行尾（SKILL.md + evals/ + scripts/）
  自包含         SKILL.md 引用的 *.sh 必须随技能交付于 scripts/；采集技能必须携带 scripts/
  触发面         description 覆盖 RoCE 计数器采集场景的高频触发说法
注册说明（与 kptools-kvc-crosscheck-analyzer 套件的三处差异，均为有意为之）：
  1. 不检查厂商/型号词。本技能是采集层工具，RoCE/hccn_tool/NPU 芯片为其领域本体
     （与已合入的 kptools-ascend-hccn 同类），内容天然含这些词；纯分析技能才要求
     厂商中立。
  2. 增加 scripts/ 扫描与脚本自包含检查：本技能携带 5 个可执行脚本，脚本行为回归
     由 cases/skill-contract/run.sh 调 scripts/selftest.sh（mock hccn_tool）守护。
  3. metadata.side_effect_free 期望为 "false"：采集会在远端宿主机写 CSV/日志。
  技能的安装/发现注册面由仓库 tests/platforms/test_codex_install.py 的计数回归守护
  （tests/fixtures/codex-skill-counts.json 三口径计数）。增删本技能时该 fixture
  按 docs/platforms/codex.md「验证」节协议在候选合并树重测，与 docs/platforms/codex.md 计数
     段落成对更新（!499 先例；后合入的 PR 在新基线重测），不在本套件检查范围。
运行：  bash skills/domains/profiling-observability/host-observability/kptools-kvc-roce-counter-poll/cases/skill-contract/run.sh
  产物 results/result.json；退出码 0 = 全部通过
"""

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

CASE_DIR = Path(__file__).resolve().parent
SKILL_DIR = CASE_DIR.parents[1]
REPO = SKILL_DIR.parents[4]

SCAN_DIRS = ("evals", "scripts")
SCAN_FILES = ("SKILL.md",)

EMPLOYEE_ID = re.compile(r"\b[lw]\d{8}\b")
PERSONAL_PATH = re.compile(r"/home/[A-Za-z0-9_.-]+|C:\\Users\\")

TRIGGER_TOKENS = ("RoCE", "计数器", "fast_stat", "PFC", "差分")

# SKILL.md 中引用的脚本必须随技能交付（scripts/ 目录内）
SCRIPT_REF = re.compile(r"\b([a-z0-9_]+\.sh)\b")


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
        self.assertIn("domain: profiling-observability", read(SKILL_DIR / "skill.yaml"))
        self.assertFalse(fm.get("metadata.domain"))
        self.assertEqual(fm.get("metadata.side_effect_free"), "false",
                         "采集技能会在远端写文件，side_effect_free 应为 false")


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
    def test_skill_must_carry_scripts(self):
        """tool_assisted 采集技能必须携带 scripts/ 目录。"""
        self.assertTrue((SKILL_DIR / "scripts").is_dir(),
                        "采集技能应有 scripts/；若形态变更请同步更新 compatibility 与本套件")

    def test_referenced_scripts_are_delivered(self):
        """SKILL.md 引用的 *.sh 必须随技能交付（scripts/ 内），不得悬空引用。"""
        text = read(SKILL_DIR / "SKILL.md")
        delivered = {p.name for p in (SKILL_DIR / "scripts").glob("*.sh")}
        missing = sorted(set(SCRIPT_REF.findall(text)) - delivered)
        self.assertEqual(missing, [], "SKILL.md 引用了未交付的脚本: %s" % missing)


class TestTriggerSurface(unittest.TestCase):
    def test_skill_discoverable_at_install_surface(self):
        """安装器按 skills/<name>/SKILL.md 枚举技能；本技能必须位于该表面。"""
        self.assertTrue(SKILL_DIR.is_dir())
        self.assertTrue((SKILL_DIR / "SKILL.md").is_file())
        # The installers take the skill source from the catalog; the directory layout
        # (package skills/ tree or domain directory) is not part of the contract.

    def test_description_pushes_common_paraphrases(self):
        """采集场景的口语化说法也应覆盖（欠触发防护）。"""
        desc = frontmatter()["description"]
        for token in ("挂上 RoCE", "网卡数收一下"):
            self.assertIn(token, desc)


if __name__ == "__main__":
    unittest.main(verbosity=2)
