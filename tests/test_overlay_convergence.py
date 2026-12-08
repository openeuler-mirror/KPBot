"""Overlay convergence pilot: five opencode overlays replaced by one neutral source each.

Removed in this PR: app-tuner/opencode/kpbot-app-tuner (identical to the main
source), and code-optimizer/opencode/{apply-optimization, arm-instructions-query,
compiler-flag-tuning, multimedia-code-optimizer}. Their main sources are now
platform-neutral, so the same text is installed everywhere and the install-time
renderer only has to apply frontmatter and agents rules.
"""

import json
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))

import render_skills as rs  # noqa: E402

CONVERGED = {
    "app-tuner": ["kpbot-app-tuner"],
    "code-optimizer": ["apply-optimization", "arm-instructions-query", "compiler-flag-tuning",
                       "multimedia-code-optimizer"],
}
PLATFORMS = rs.load_platforms()

# One token shape for both sides: a dotted reference such as "步骤 5.0" is its own token,
# so it no longer passes as "步骤 5" when no "### 步骤 5.0" heading exists.
STEP_TOKEN = r"[0-9]+[a-z]?(?:\.[0-9]+)?"
STEP_HEADING = re.compile(r"^### 步骤 (" + STEP_TOKEN + r")：", re.M)
STEP_REFERENCE = re.compile(r"步骤 (" + STEP_TOKEN + r")")


def source(skill_id):
    return rs.all_skill_dirs()[skill_id] / "SKILL.md"


class OverlayConvergencePilot(unittest.TestCase):
    def test_converged_overlays_are_gone(self):
        left = [f"{plugin}/opencode/{skill_id}" for plugin, ids in CONVERGED.items()
                for skill_id in ids if (REPO / "Plugins" / plugin / "opencode" / skill_id).exists()]
        self.assertEqual(left, [])

    def test_main_sources_carry_no_platform_wording(self):
        # kpbot-app-tuner is not rewritten here (its overlay was merely redundant), and the
        # audit treats common lowercase words such as "question" as OpenCode tool names.
        skills = {sid: rs.all_skill_dirs()[sid] for sid in CONVERGED["code-optimizer"]}
        for platform_id, platform in PLATFORMS.items():
            findings = rs.audit({platform_id: skills}, {platform_id: platform})
            self.assertEqual(findings, [], f"{platform_id}: {findings}")

    def test_the_same_text_is_installed_on_every_platform(self):
        for skill_id in ("apply-optimization", "arm-instructions-query", "compiler-flag-tuning"):
            text = source(skill_id).read_text(encoding="utf-8")
            for platform_id, platform in PLATFORMS.items():
                rendered = rs.render_skill_md(text, platform, rs.is_internal(source(skill_id).parent))
                self.assertEqual(rs.split_frontmatter(rendered)[1], rs.split_frontmatter(text)[1],
                                 f"{skill_id} on {platform_id}")

    def test_apply_optimization_keeps_its_task_sequence(self):
        text = source("apply-optimization").read_text(encoding="utf-8")
        updates = ["将“策略路由”标记为进行中", "将“执行优化”标记为进行中", "将“编译验证”标记为进行中", "将“输出结果”标记为进行中"]
        positions = [text.index(u) for u in updates]
        self.assertEqual(positions, sorted(positions))
        # 策略路由 and 输出结果 are completed once. 执行优化 appears twice: step 5 on the success
        # path, and step 6's conditional completion for the failure path that skips step 5.
        # 编译验证 is completed only in step 6, and only when step 5 ran.
        for task, times in (("策略路由", 1), ("执行优化", 2), ("编译验证", 1), ("输出结果", 1)):
            self.assertEqual(text.count(f"将“{task}”标记为完成"), times, task)
        self.assertIn("步骤 5 未执行时（从失败分支直接到达这里），先将“执行优化”标记为完成", text)
        self.assertIn("步骤 5 已执行时它已经标记过，不要重复", text)
        self.assertIn("步骤 5 已执行时，将“编译验证”标记为完成", text)
        # a failure path jumps to step 6 without running step 5: compile verification stays not started there
        self.assertIn("从失败分支直接到达这里时，它尚未开始，不要标记为完成", text)
        # the task tracking itself is prose that names no tool, so it is identical on every platform
        self.assertIn("使用宿主提供的任务工具", rs.render_skill_md(text, PLATFORMS["opencode"], False))

    def test_apply_optimization_routes_each_strategy_to_its_own_step(self):
        # the routing table names a step per strategy; each must be the step whose heading names that strategy
        text = source("apply-optimization").read_text(encoding="utf-8")
        headings = {m.group(2): m.group(1) for m in re.finditer(r"^### (步骤 1[a-z])：.*?（([a-z-]+) 策略）", text, re.M)}
        routes = re.findall(r"^- `\"([a-z-]+)\"` → 进入(步骤 1[a-z])（", text, re.M)
        self.assertGreater(len(routes), 10)
        for strategy, step in routes:
            if strategy in headings:  # throughput-enhancement and bulk-memory-opt are titled by their own words
                self.assertEqual(step, headings[strategy], strategy)

    def test_apply_optimization_only_references_existing_steps(self):
        text = source("apply-optimization").read_text(encoding="utf-8")
        headings = set(STEP_HEADING.findall(text))
        referenced = set(STEP_REFERENCE.findall(text))
        self.assertTrue(referenced <= headings, sorted(referenced - headings))

    def test_step_reference_guard_rejects_dotted_references(self):
        # the guard above must fail on the wording it was added for: a dotted step reference
        text = "### 步骤 5：轻量快速验证\n- 编译成功 → **必须继续做汇编验证**（见步骤 5.0）"
        headings = set(STEP_HEADING.findall(text))
        referenced = set(STEP_REFERENCE.findall(text))
        # the heading's own token is in both sets; the dotted reference is the one that has no heading
        self.assertEqual(referenced - headings, {"5.0"})
        self.assertFalse(referenced <= headings)
        # whole tokens otherwise: 步骤 10 and 步骤 1b are not truncated or split
        self.assertEqual(set(STEP_REFERENCE.findall("见步骤 10 与步骤 1b")), {"10", "1b"})
        # a real dotted heading is still a valid target
        self.assertEqual(set(STEP_HEADING.findall("### 步骤 5.0：汇编验证")), {"5.0"})

    def test_npm_package_carries_the_renderer(self):
        # install.sh and install.ps1 run the renderer for the opencode target; the npm package must ship it.
        files = json.loads((REPO / "package.json").read_text(encoding="utf-8"))["files"]
        for needed in ("tools/render_skills.py", "tools/platform_yaml.py", "tools/catalog_select.py"):
            self.assertIn(needed, files)


    def test_multimedia_agents_do_not_pin_the_model(self):
        # OpenCode reads model as provider/model; omitting it inherits the parent's model,
        # which is also what Claude Code does for a subagent without a model field.
        agents = source("multimedia-code-optimizer").parent / "agents"
        for agent in agents.glob("*.md"):
            self.assertNotIn("model: inherit", agent.read_text(encoding="utf-8"), agent.name)
            self.assertNotIn("model:", rs.render_agent_md(agent.read_text(encoding="utf-8"), PLATFORMS["opencode"]))


if __name__ == "__main__":
    unittest.main()
