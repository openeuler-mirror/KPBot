"""The opencode overlays are gone: every skill that had one is now platform-neutral.

Each overlay under code-optimizer/opencode/<skill>/ rewrote Claude tool calls for
OpenCode (TaskCreate / TaskUpdate -> todowrite lists, Read / Edit -> read / edit,
AskUserQuestion -> question) and, for some skills, dropped rules the main source
carries. The main sources now use neutral names that the renderer maps 1:1, and
task tracking is prose, since OpenCode's todowrite takes one todos list while
task_list and task_update both map to it.
"""

import json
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
# every skill whose task tracking was rewritten from TaskCreate / TaskUpdate calls to prose
TASK_REWRITTEN = [
    "analyze-caller-context", "analyze-testcase", "decompose-tasks", "parse-intent",
    "analyze-hotspot", "scalar-vector-hybrid", "gather-context", "fix-code",
    "prepare-project", "decide-optimization", "verify-optimization",
    "kpbot-code-optimizer", "kpbot-code-optimizer-workflow",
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

    def test_prompts_carry_no_claude_tool_name(self):
        # prompts/ is installed as is (the renderer only rewrites SKILL.md and agents/*.md), so a
        # Claude tool name left in a prompt reaches OpenCode unchanged
        prompts = 0
        for skill_id in CONVERGED:
            for path in sorted((skill_dir(skill_id) / "prompts").glob("**/*.md")):
                prompts += 1
                body = prose(path)
                where = f"{skill_id}/{path.relative_to(skill_dir(skill_id))}"
                for literal in ("Skill({", "Agent({", "Skill tool", "Agent tool"):
                    self.assertNotIn(literal, body, f"{where}: {literal}")
                for word in ("TaskCreate", "TaskUpdate", "AskUserQuestion", "Read", "Edit", "Write", "Bash",
                             "WebSearch", "WebFetch"):
                    self.assertNotRegex(body, r"(?<![A-Za-z0-9_])" + word + r"(?![A-Za-z0-9_])",
                                        f"{where}: {word}")
        self.assertGreater(prompts, 14)  # the glob must actually reach the prompt files

    def test_converged_sources_pass_the_six_platform_audit(self):
        # render_skills.audit reports platform tool names still written in a source. On every
        # platform except opencode the 20 sources are clean. On opencode it also matches common
        # English words (a `*read*` glob, `shell CFLAGS`, ask_user's `question=` argument key);
        # those are listed here by source so a new one cannot slip in unnoticed.
        findings = rs.audit({p: {s: skill_dir(s) for s in CONVERGED} for p in PLATFORMS}, PLATFORMS)
        unexpected = [f for f in findings if f[1] != "opencode"]
        self.assertEqual(unexpected, [], unexpected[:5])
        # f is (skill_id, platform_id, platform_name, neutral_name, hits)
        opencode_noise = sorted((f[0], f[2]) for f in findings if f[1] == "opencode")
        # `shell` here is the word in the safety section's "禁止执行 shell 命令" and in
        # `shell CFLAGS`; `read` / `write` are the `*read*` / `*write*` globs; `question` is
        # ask_user's argument key
        self.assertEqual(opencode_noise, [("decompose-tasks", "read"), ("decompose-tasks", "write"),
                                          ("interactive-optimizer", "question"),
                                          ("kpbot-code-optimizer-workflow", "question"),
                                          ("operation-fusion", "shell"), ("precision-transform", "shell"),
                                          ("special-case-optimization", "read"),
                                          ("special-case-optimization", "shell"),
                                          ("verify-optimization", "shell")])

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
                for structured in ("TaskCreate(", "TaskUpdate(", "todowrite(", "task_list(", "task_update(",
                                  "subject:", "taskId"):
                    self.assertNotIn(structured, rendered, f"{skill_id} on {platform_id}: {structured}")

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

    def test_npm_package_carries_the_renderer(self):
        # install.sh and install.ps1 run the renderer for the opencode target; the npm package must ship it.
        files = json.loads((REPO / "package.json").read_text(encoding="utf-8"))["files"]
        for needed in ("tools/render_skills.py", "tools/platform_yaml.py", "tools/catalog_select.py"):
            self.assertIn(needed, files)

    def test_multimedia_agents_do_not_pin_the_model(self):
        # OpenCode reads model as provider/model; omitting it inherits the parent's model,
        # which is also what Claude Code does for a subagent without a model field.
        agents = skill_dir("multimedia-code-optimizer") / "agents"
        for agent in agents.glob("*.md"):
            self.assertNotIn("model: inherit", agent.read_text(encoding="utf-8"), agent.name)

    def test_code_optimizer_dropped_its_claude_only_sections(self):
        # !599 removed the sandbox preflight, the session-layer recovery notes and the
        # "TF workflows are OpenCode-only" check; the architecture diagram must not advertise them
        t = (skill_dir("kpbot-code-optimizer") / "SKILL.md").read_text(encoding="utf-8")
        for gone in ("settings.local.json", "Churned for", "recap_continue", "sandbox_preflight",
                     "autoAllowBashIfSandboxed", "仅 OpenCode 可用", "Pre-flight: Sandbox"):
            self.assertNotIn(gone, t, gone)
        # and it kept the route table rows the overlay had dropped
        self.assertIn("`multimedia-code-optimizer`", t)
        self.assertIn("rg -i -l", t)
        # the overlay pinned subagent_type to oracle / fixer; nothing in the repo defines those
        self.assertNotRegex(t, r"subagent_type")
        # the one multi-select step names the neutral field
        self.assertIn("`multi_select` 设为 `true`", t)

    def test_neutral_call_forms_survive_rendering(self):
        # load_skill is not mapped anywhere, so it stays literal on every platform; spawn_subagent
        # becomes Task on Claude Code only
        for skill_id, spawns in (("kpbot-code-optimizer", 5), ("kpbot-code-optimizer-workflow", None)):
            t = (skill_dir(skill_id) / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn('load_skill("<skill-name>")', t, skill_id)
            self.assertIn("spawn_subagent({", t, skill_id)
            if spawns:
                self.assertEqual(t.count("spawn_subagent({"), spawns, skill_id)
            for platform_id, platform in PLATFORMS.items():
                rendered = rs.render_skill_md(t, platform, False)
                self.assertEqual(rendered.count('load_skill("<skill-name>")'),
                                 t.count('load_skill("<skill-name>")'), f"{skill_id} on {platform_id}")
                if platform_id == "claude":
                    self.assertNotIn("spawn_subagent(", rendered, skill_id)
                    if spawns:
                        self.assertEqual(rendered.count("Task({"), spawns, skill_id)
                else:
                    self.assertEqual(rendered.count("spawn_subagent({"), t.count("spawn_subagent({"), f"{skill_id} on {platform_id}")

    def test_multi_select_uses_the_neutral_field(self):
        # the field appears as JSON ("multiSelect": true), as a bare keyword (multiSelect=true)
        # and in prose (ask_user multiSelect); none of the three may survive
        for skill_id in CONVERGED:
            text = (skill_dir(skill_id) / "SKILL.md").read_text(encoding="utf-8")
            for m in re.finditer(r"(?<![A-Za-z0-9_])multiSelect(?![A-Za-z0-9_])", text):
                # the one allowed form: naming Claude Code's field as the mapping target
                line = text[:m.start()].count("\n") + 1
                context = text[max(0, m.start() - 40):m.end() + 20]
                self.assertIn("Claude Code", context, f"{skill_id}:{line}: {context}")
        # at least gather-context keeps a multi-select question, under the neutral field name
        self.assertIn('"multi_select": true', (skill_dir("gather-context") / "SKILL.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
