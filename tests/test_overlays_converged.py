"""The opencode overlays are gone: every skill that had one is now platform-neutral.

Each overlay under code-optimizer/opencode/<skill>/ rewrote Claude tool calls for
OpenCode (TaskCreate / TaskUpdate -> todowrite lists, Read / Edit -> read / edit,
AskUserQuestion -> question) and, for some skills, dropped rules the main source
carries. The main sources now use neutral names that the renderer maps 1:1, and
task tracking is prose, since OpenCode's todowrite takes one todos list while
task_list and task_update both map to it.
"""

import re
import unittest
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
import render_skills as rs  # noqa: E402

PLATFORMS = rs.load_platforms()
# every skill that carried an opencode overlay before this change
CONVERGED = [
    "adversarial-review", "analyze-caller-context", "analyze-hotspot", "analyze-testcase",
    "apply-vectorization", "decide-optimization", "decompose-tasks", "evolve-skill", "fix-code",
    "gather-context", "interactive-optimizer", "kpbot-code-optimizer", "kpbot-code-optimizer-workflow",
    "operation-fusion", "parse-intent", "precision-transform", "prepare-project",
    "scalar-vector-hybrid", "special-case-optimization", "verify-optimization",
]
TASK_REWRITTEN = [
    "analyze-caller-context", "analyze-testcase", "decompose-tasks", "parse-intent",
    "analyze-hotspot", "scalar-vector-hybrid", "gather-context", "fix-code",
    "prepare-project", "decide-optimization", "verify-optimization",
]
CLAUDE_ONLY = ("TaskCreate", "TaskUpdate", "AskUserQuestion", "Skill({", "Agent({",
               "Skill tool", "Agent tool")
NEUTRAL_TOOL = re.compile(r"(?<![A-Za-z0-9_])(read_file|edit_file|write_file|run_shell|ask_user|web_search|web_fetch)(?![A-Za-z0-9_])")


def skill_dir(skill_id):
    return rs.all_skill_dirs()[skill_id]


def prose(path):
    text = path.read_bytes().decode("utf-8")
    return "\n".join(text.splitlines()[n - 1] for n in rs.prose_lines(text))


class OverlaysConverged(unittest.TestCase):
    def test_no_opencode_overlay_is_left(self):
        left = sorted(p.parent.name for p in (REPO / "Plugins").glob("*/opencode/*/SKILL.md"))
        self.assertEqual(left, [])

    def test_converged_sources_carry_no_claude_tool_call(self):
        for skill_id in CONVERGED:
            body = prose(skill_dir(skill_id) / "SKILL.md")
            for word in CLAUDE_ONLY:
                self.assertNotIn(word, body, f"{skill_id}: {word}")
            self.assertNotRegex(body, r"(?<![A-Za-z0-9_])Read(?![A-Za-z0-9_])", skill_id)
            self.assertNotRegex(body, r"(?<![A-Za-z0-9_])Edit(?![A-Za-z0-9_])", skill_id)
            self.assertNotRegex(body, r"(?<![A-Za-z0-9_])Bash(?![A-Za-z0-9_])", skill_id)

    def test_neutral_tool_names_are_what_the_sources_use(self):
        # the renderer maps these 1:1 on every platform, so the edit is explainable
        hits = 0
        for skill_id in CONVERGED:
            body = prose(skill_dir(skill_id) / "SKILL.md")
            hits += len(NEUTRAL_TOOL.findall(body))
        self.assertGreater(hits, 20)

    def test_converged_sources_render_on_every_platform(self):
        for skill_id in CONVERGED:
            source = skill_dir(skill_id) / "SKILL.md"
            text = source.read_bytes().decode("utf-8")
            for platform_id, platform in PLATFORMS.items():
                rendered = rs.render_skill_md(text, platform, rs.is_internal(source.parent))
                edits, unexplained = rs.explain_diff(text, rendered, platform, rs.is_internal(source.parent))
                self.assertEqual(unexplained, [], f"{skill_id} on {platform_id}: {unexplained[:3]}")

    def test_task_tracking_is_prose(self):
        for skill_id in TASK_REWRITTEN:
            text = (skill_dir(skill_id) / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("标记为进行中", text, skill_id)
            self.assertNotRegex(text, r"(?<![A-Za-z0-9_])task_(list|update)(?![A-Za-z0-9_])", skill_id)
            self.assertNotIn("taskId", text, skill_id)
            for platform_id, platform in PLATFORMS.items():
                rendered = rs.render_skill_md(text, platform, False)
                self.assertNotIn("todowrite(", rendered, f"{skill_id} on {platform_id}")

    def test_overlay_only_rules_now_apply_everywhere(self):
        # the decide-optimization and apply-vectorization overlays had dropped these; the
        # maintainer chose the main source, so they apply on OpenCode too
        decide = (skill_dir("decide-optimization") / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("analyze-prefetch-policy", decide)
        vec = (skill_dir("apply-vectorization") / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("target_platform", vec)
        self.assertIn("isa_capabilities.json", vec)

    def test_safety_constraints_reached_the_three_main_sources(self):
        for skill_id in ("operation-fusion", "precision-transform", "special-case-optimization"):
            text = (skill_dir(skill_id) / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("## 安全约束", text, skill_id)
            self.assertIn("禁止任何网络访问", text, skill_id)

    def test_multi_select_uses_the_neutral_field(self):
        for skill_id in CONVERGED:
            text = (skill_dir(skill_id) / "SKILL.md").read_text(encoding="utf-8")
            self.assertNotRegex(text, r'"multiSelect": (true|false)', skill_id)
        # at least gather-context keeps a multi-select question, under the neutral field name
        self.assertIn('"multi_select": true', (skill_dir("gather-context") / "SKILL.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
