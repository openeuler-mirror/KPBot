"""kpbot-code-optimizer: one neutral source instead of an opencode overlay.

The overlay (code-optimizer/opencode/kpbot-code-optimizer, SKILL.md + 3 prompt copies)
rewrote every tool call for OpenCode and dropped the Claude-only sections. The main
source now carries neutral tool names (task_list / task_update / ask_user, rendered
1:1) and neutral call forms (load_skill("<skill>"), spawn_subagent({...})), which the
renderer leaves as literals on every platform.
"""

import re
import unittest
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
import render_skills as rs  # noqa: E402

PLATFORMS = rs.load_platforms()
SKILL = "kpbot-code-optimizer"


def skill_dir():
    return rs.all_skill_dirs()[SKILL]


def prose(skill_id=SKILL, path=None):
    path = path or skill_dir() / "SKILL.md"
    text = path.read_bytes().decode("utf-8")
    return "\n".join(text.splitlines()[n - 1] for n in rs.prose_lines(text))


class CodeOptimizerNeutralSource(unittest.TestCase):
    def test_overlay_is_gone(self):
        self.assertFalse((REPO / "Plugins" / "code-optimizer" / "opencode" / SKILL).exists())

    def test_main_source_has_no_platform_tool_name(self):
        findings = rs.audit({p: {SKILL: skill_dir()} for p in PLATFORMS}, PLATFORMS)
        self.assertEqual(findings, [])

    def test_neutral_call_forms_reach_every_platform_verbatim(self):
        text = (skill_dir() / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn('load_skill("<skill-name>")', text)
        self.assertEqual(text.count("spawn_subagent({"), 5)
        for platform_id, platform in PLATFORMS.items():
            rendered = rs.render_skill_md(text, platform, False)
            # load_skill is not mapped anywhere, so it stays literal on every platform
            self.assertEqual(rendered.count('load_skill("<skill-name>")'), text.count('load_skill("<skill-name>")'), platform_id)
            if platform_id == "claude":
                self.assertEqual(rendered.count("Task({"), 5, platform_id)  # claude maps spawn_subagent -> Task
            else:
                self.assertEqual(rendered.count("spawn_subagent({"), 5, platform_id)

    def test_task_tracking_is_prose_on_every_platform(self):
        # OpenCode's todowrite takes one todos list, so a 1:1 rename of TaskCreate / TaskUpdate
        # (both map to todowrite) would produce calls with the wrong shape. The source therefore
        # describes the task list and the state changes in prose, as apply-optimization does since !588.
        text = (skill_dir() / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("用宿主提供的任务工具创建并维护一个任务列表", text)
        self.assertGreaterEqual(text.count("标记为进行中"), 6)
        self.assertGreaterEqual(text.count("标记为完成"), 6)
        for platform_id, platform in PLATFORMS.items():
            rendered = rs.render_skill_md(text, platform, False)
            for structured in ("TaskCreate(", "TaskUpdate(", "todowrite(", "task_list(", "task_update(",
                               "subject:", "taskId"):
                self.assertNotIn(structured, rendered, f"{platform_id}: {structured}")

    def test_claude_only_sections_are_gone(self):
        text = (skill_dir() / "SKILL.md").read_text(encoding="utf-8")
        for gone in ("settings.local.json", "Churned for", "recap_continue", "sandbox_preflight",
                     "autoAllowBashIfSandboxed", "仅 OpenCode 可用", "Pre-flight: Sandbox"):
            self.assertNotIn(gone, text, gone)

    def test_multi_select_question_keeps_a_selection_contract(self):
        # the step needs a checkbox multi-select; the field name differs per host, so the source
        # names a neutral field and lets the model map it (Claude Code multiSelect, OpenCode multiple)
        text = (skill_dir() / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("`multi_select` 设为 `true`", text)
        self.assertNotRegex(text, r'"multiSelect": (true|false)')

    def test_route_table_keeps_the_main_source_rows(self):
        text = (skill_dir() / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("`multimedia-code-optimizer`", text)
        self.assertIn("rg -i -l", text)

    def test_prompts_carry_no_platform_tool_name(self):
        words = ("Skill tool", "Agent tool", "AskUserQuestion", "TaskCreate", "TaskUpdate")
        for path in sorted((skill_dir() / "prompts").glob("stage.*.md")):
            text = path.read_text(encoding="utf-8")
            for word in words:
                self.assertNotIn(word, text, f"{path.name}: {word}")
            self.assertNotRegex(text, r"(?<![A-Za-z0-9_])Read(?![A-Za-z0-9_])")

    def test_step_reference_guard_still_holds(self):
        # the source no longer carries subagent_type, so the old guard has nothing to pin
        text = (skill_dir() / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotRegex(text, r"subagent_type")


if __name__ == "__main__":
    unittest.main()
