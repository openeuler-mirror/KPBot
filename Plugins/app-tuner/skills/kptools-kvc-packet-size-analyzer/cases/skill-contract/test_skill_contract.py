# -*- coding: utf-8 -*-
"""kptools-kvc-packet-size-analyzer skill 契约测试（tier A）。

覆盖：
  触发契约          frontmatter name == 目录名 == kptools-kvc-packet-size-analyzer；
                    description 非空且含核心触发词（KVC/RoCE/平均报文/MTU）与
                    姊妹 skill 委托引用（kvc-roce-counter-poll 上游、
                    kptools-kvc-structure-analyzer / kptools-kvc-crosscheck-analyzer）
  资源完整性        SKILL.md 引用的三个脚本 + references/evals/cases 资产齐全；
                    脚本 LF 行尾；python 源可内存编译（不落 __pycache__）
  改名对齐          全部文本无未带 kptools- 前缀的旧姊妹名（kvc-crosscheck-analyzer /
                    kvc-kv-structure-analyzer），防引用漂移回旧名
  脚本契约          scripts/test_regression.py 退出码 0 且输出含
                    ALL REGRESSION CHECKS PASSED（干净样本全断言 + 脏样本全检出）
  工作区卫生        合成→分析全流程产物只写系统临时目录，git status 前后一致，
                    不落字节码

运行：
  python cases/skill-contract/test_skill_contract.py   （或经 run.sh 包装）
  run.sh 另写 results/result.json；退出码 0 仅当全部检查通过。
"""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CASE_DIR = Path(__file__).resolve().parent
SKILL_DIR = CASE_DIR.parent.parent
SCRIPTS = SKILL_DIR / "scripts"
SCRIPT_NAMES = ("analyze_packet_size.py", "gen_synth_chips.py", "test_regression.py")

FM_RE = re.compile(r"^---\r?\n(.*?)\r?\n---\r?\n", re.DOTALL)
NAME_RE = re.compile(r"^name:\s*(\S+)", re.M)
DESC_RE = re.compile(r"^description:\s*(.+)", re.M | re.S)


def frontmatter(text):
    m = FM_RE.match(text)
    return m.group(1) if m else ""


def run_without_pycache(args, cwd=None):
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(args, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=env, cwd=cwd)


class SkillContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.skill_md = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        cls.fm = frontmatter(cls.skill_md)

    # ---------------- 触发契约 ----------------

    def test_frontmatter_parses(self):
        self.assertTrue(self.fm, "SKILL.md frontmatter 不可解析")

    def test_name_is_skill_convention(self):
        m = NAME_RE.search(self.fm)
        self.assertEqual(m.group(1) if m else "", "kptools-kvc-packet-size-analyzer")

    def test_name_matches_directory(self):
        m = NAME_RE.search(self.fm)
        self.assertEqual(m.group(1) if m else "", SKILL_DIR.name)

    def test_description_present(self):
        m = DESC_RE.search(self.fm)
        self.assertTrue(m and len(m.group(1).strip()) >= 80,
                        "description 缺失或过短（<80 字符）")

    def test_description_contains_core_trigger_words(self):
        m = DESC_RE.search(self.fm)
        desc = m.group(1) if m else ""
        for kw in ("KVC", "RoCE", "平均报文", "MTU"):
            self.assertIn(kw, desc, f"description 缺核心触发词: {kw}")

    def test_description_delegates_to_upstream_poller(self):
        m = DESC_RE.search(self.fm)
        self.assertIn("kvc-roce-counter-poll", m.group(1) if m else "")

    def test_description_delegates_to_structure_analyzer(self):
        m = DESC_RE.search(self.fm)
        self.assertIn("kptools-kvc-structure-analyzer", m.group(1) if m else "")

    def test_description_delegates_to_crosscheck_analyzer(self):
        m = DESC_RE.search(self.fm)
        self.assertIn("kptools-kvc-crosscheck-analyzer", m.group(1) if m else "")

    def test_skillmd_within_500_lines(self):
        self.assertLessEqual(len(self.skill_md.splitlines()), 500)

    def test_skillmd_requires_both_luoka_notes(self):
        # 落卡两注是交付纪律：方向口径注 + 总量放大豁免注必须写进 SKILL.md
        self.assertIn("方向口径注", self.skill_md)
        self.assertIn("总量放大豁免", self.skill_md)

    def test_eval_queries_balanced_and_annotated(self):
        import json
        queries = json.loads(
            (SKILL_DIR / "evals" / "eval_queries.json").read_text(encoding="utf-8"))["queries"]
        pos = [q for q in queries if q["should_trigger"]]
        neg = [q for q in queries if not q["should_trigger"]]
        self.assertEqual(len(pos), 10, "应触发查询应为 10 条")
        self.assertEqual(len(neg), 10, "负触发查询应为 10 条")
        ids = [q["id"] for q in queries]
        self.assertEqual(len(ids), len(set(ids)), "查询 id 重复")
        for q in queries:
            self.assertTrue(q.get("note"), f"{q['id']} 缺路由 note")

    def test_skillmd_references_scripts_dir(self):
        self.assertIn("scripts/", self.skill_md)

    # ---------------- 资源完整性 ----------------

    def test_scripts_exist(self):
        for name in SCRIPT_NAMES:
            self.assertTrue((SCRIPTS / name).is_file(), f"缺少脚本 {name}")

    def test_references_input_format_exists(self):
        self.assertTrue((SKILL_DIR / "references" / "input-format.md").is_file())

    def test_evals_assets_exist(self):
        for name in ("evals.json", "eval_queries.json"):
            path = SKILL_DIR / "evals" / name
            self.assertTrue(path.is_file(), f"缺少 evals/{name}")
            body = path.read_text(encoding="utf-8")
            self.assertIn("kptools-kvc-packet-size-analyzer", body,
                          f"evals/{name} 的 skill_name 应为目录名")

    def test_case_assets_exist(self):
        for name in ("case.yaml", "run.sh"):
            self.assertTrue((CASE_DIR / name).is_file(), f"缺少 cases/skill-contract/{name}")

    def test_scripts_lf_line_endings(self):
        for name in SCRIPT_NAMES:
            raw = (SCRIPTS / name).read_bytes()
            self.assertNotIn(b"\r", raw, f"{name} 含 CRLF 行尾（应为 LF）")

    def test_scripts_compile_in_memory(self):
        for name in SCRIPT_NAMES:
            src = (SCRIPTS / name).read_text(encoding="utf-8")
            compile(src, name, "exec")  # 不落 __pycache__

    # ---------------- 改名对齐（防引用漂移回旧名） ----------------

    def test_no_unprefixed_legacy_sibling_names(self):
        # kptools-kvc-crosscheck-analyzer 内含子串 kvc-crosscheck-analyzer，
        # 必须用负向后顾排除带前缀的正确写法
        legacy = re.compile(r"(?<!kptools-)kvc-(?:crosscheck|kv-structure)-analyzer")
        for path in (SKILL_DIR / "SKILL.md",
                     SKILL_DIR / "references" / "input-format.md",
                     SKILL_DIR / "evals" / "evals.json",
                     SKILL_DIR / "evals" / "eval_queries.json",
                     *[(SCRIPTS / n) for n in SCRIPT_NAMES]):
            text = path.read_text(encoding="utf-8")
            m = legacy.search(text)
            self.assertIsNone(m, f"{path.name} 残留旧姊妹名: {m and m.group(0)}")

    def test_analyzer_keeps_rate_profile_route(self):
        # kvc-rate-profile-analyzer / kvc-roce-counter-poll 为规划中上游，
        # 家族惯例保持不带 kptools- 前缀
        src = (SCRIPTS / "analyze_packet_size.py").read_text(encoding="utf-8")
        self.assertIn("kvc-rate-profile-analyzer", src)

    # ---------------- 脚本契约：回归套件全绿 ----------------

    def test_regression_suite_green(self):
        proc = run_without_pycache([sys.executable, str(SCRIPTS / "test_regression.py")])
        self.assertEqual(proc.returncode, 0,
                         f"回归失败:\n{proc.stdout[-1500:]}\n{proc.stderr[-500:]}")
        self.assertIn("ALL REGRESSION CHECKS PASSED", proc.stdout)

    # ---------------- 工作区卫生 ----------------

    def _git_status(self):
        try:
            proc = run_without_pycache(
                ["git", "-C", str(SKILL_DIR), "status", "--porcelain"])
            if proc.returncode != 0:
                return None
            return proc.stdout
        except OSError:
            return None

    def test_pipeline_writes_only_temp_and_keeps_workspace_clean(self):
        # 检视意见：SKILL.md 要求开发者直接跑 test_regression.py，会落 scripts/__pycache__；
        # 卫生断言若绝对禁止 __pycache__，遵循文档的开发者必然假红。先清掉跑回归留下的
        # 历史字节码（瞬时构建产物，非管线产出），本测试只断言契约管线自身不弄脏工作区。
        import shutil
        shutil.rmtree(SCRIPTS / "__pycache__", ignore_errors=True)
        before = self._git_status()
        if before is None:
            self.skipTest("git 不可用，跳过工作区卫生检查")
        with tempfile.TemporaryDirectory(prefix="kvc-pkt-contract-") as tmp:
            gen = run_without_pycache(
                [sys.executable, str(SCRIPTS / "gen_synth_chips.py"), "--out", tmp])
            self.assertEqual(gen.returncode, 0, f"合成失败: {gen.stderr[-400:]}")
            report = str(Path(tmp) / "report.md")
            ana = run_without_pycache(
                [sys.executable, str(SCRIPTS / "analyze_packet_size.py"), tmp,
                 "-o", report])
            self.assertEqual(ana.returncode, 0, f"分析失败: {ana.stderr[-400:]}")
            body = Path(report).read_text(encoding="utf-8")
            for section in ("每方向平均报文", "MTU 净荷拟合", "混合比", "错包校验",
                            "PFC 帧增量", "窗口总量与对账", "结论"):
                self.assertIn(section, body, f"报告缺章节: {section}")
        after = self._git_status()
        self.assertEqual(before, after, "工作区被弄脏（产物必须只写临时目录）")
        self.assertFalse((SCRIPTS / "__pycache__").exists(),
                         "scripts/ 不应残留 __pycache__（子进程须 PYTHONDONTWRITEBYTECODE=1；"
                         "开发者先跑回归留下的历史字节码已在测试开始时清理）")


if __name__ == "__main__":
    unittest.main(verbosity=2)
