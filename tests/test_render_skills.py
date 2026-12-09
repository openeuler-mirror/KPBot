"""tools/render_skills.py: whitelisted rendering of skill sources per platform.

The pilot skills' own sources are not neutral yet (see tools/render_skills.py --audit),
so the substitution rules are exercised on a neutral fixture here, and the pilot
is smoke-tested on all six platforms.
"""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))

import catalog_select  # noqa: E402
import render_skills as rs  # noqa: E402

PLACEHOLDER = "$" + "{SKILL_DIR}"
CLAUDE_DIR = "$" + "{CLAUDE_SKILL_DIR}"
PLATFORMS = rs.load_platforms()
ALL = sorted(PLATFORMS)
TICK = chr(96) * 3
NL = chr(10)


def by_platform(skills, platform_ids=None):
    return {pid: skills for pid in (platform_ids or ALL)}


def fixture_skill(internal):
    """A neutral skill directory: SKILL.md, skill.yaml and one agent definition."""
    root = Path(tempfile.mkdtemp(prefix="render-fixture-"))
    (root / "agents").mkdir()
    (root / "skill.yaml").write_text(
        "id: fixture-skill" + NL + "type: tool" + NL
        + ("visibility: internal" + NL if internal else "") + "platforms: [claude, opencode]" + NL,
        encoding="utf-8")
    body = (
        "---" + NL + "name: fixture-skill" + NL + "description: fixture" + NL
        + "allowed-tools: Read, Bash" + NL + "license: MIT" + NL + "---" + NL + NL
        + "# Fixture" + NL + NL
        + "1. Run @P@/scripts/x.sh with run_shell." + NL
        + "2. Read the config with read_file, then call @P@ alone." + NL
        + "3. Ask the user with ask_user and delegate with spawn_subagent(reviewer)." + NL
        + "4. Track progress with task_list and task_update." + NL + NL
        + TICK + "python" + NL + "def read_file(path): return path" + NL + TICK + NL + NL
        + TICK + "bash" + NL + "@P@/scripts/x.sh --dry-run" + NL + TICK + NL + NL
        + "Installed under .claude/skills/fixture-skill." + NL
    ).replace("@P@", PLACEHOLDER)
    (root / "SKILL.md").write_text(body, encoding="utf-8")
    (root / "scripts").mkdir()
    (root / "scripts" / "x.sh").write_text("#!/bin/sh" + NL, encoding="utf-8")
    (root / "agents" / "reviewer.md").write_text(
        "---" + NL + "name: reviewer" + NL + "description: reviews" + NL
        + "tools: Read, Grep" + NL + "---" + NL + "Review the change." + NL, encoding="utf-8")
    return root


def render_fixture(platform, internal=True):
    return rs.render_skill_md((fixture_skill(internal) / "SKILL.md").read_text(encoding="utf-8"),
                              PLATFORMS[platform], internal)


class PlatformLoading(unittest.TestCase):
    def test_six_platforms_are_declared(self):
        self.assertEqual(ALL, ["claude", "codex", "dsh", "opencode", "trae", "workbuddy"])

    def test_unknown_platform_is_rejected(self):
        with self.assertRaises(rs.RenderError):
            rs.load_platforms(["vscode"])


class BodyRendering(unittest.TestCase):
    LINE = "Use read_file then run_shell; delegate with spawn_subagent(reviewer)"

    def test_claude_gets_its_tool_names(self):
        self.assertEqual(rs.render_body(self.LINE, PLATFORMS["claude"]),
                         "Use Read then Bash; delegate with Task(reviewer)")

    def test_opencode_maps_what_it_has_and_keeps_the_rest_neutral(self):
        self.assertEqual(rs.render_body(self.LINE, PLATFORMS["opencode"]),
                         "Use read then shell; delegate with spawn_subagent(reviewer)")

    def test_platforms_without_a_mapping_keep_neutral_names(self):
        for platform in ("codex", "dsh", "trae", "workbuddy"):
            self.assertEqual(rs.render_body(self.LINE, PLATFORMS[platform]), self.LINE)

    def test_skill_dir_placeholder(self):
        line = PLACEHOLDER + "/scripts/x.sh or " + PLACEHOLDER
        self.assertEqual(rs.render_body(line, PLATFORMS["claude"]), CLAUDE_DIR + "/scripts/x.sh or " + CLAUDE_DIR)
        # empty value: the placeholder and its slash are dropped; a bare placeholder means the skill directory
        self.assertEqual(rs.render_body(line, PLATFORMS["opencode"]), "scripts/x.sh or .")

    def test_placeholder_is_replaced_inside_language_fenced_code(self):
        block = TICK + "bash" + NL + PLACEHOLDER + "/scripts/x.sh" + NL + TICK
        self.assertEqual(rs.render_body(block, PLATFORMS["claude"]).splitlines()[1], CLAUDE_DIR + "/scripts/x.sh")
        self.assertEqual(rs.render_body(block, PLATFORMS["opencode"]).splitlines()[1], "scripts/x.sh")

    def test_tool_names_are_not_replaced_inside_language_fenced_code(self):
        block = TICK + "python" + NL + "read_file = run_shell" + NL + TICK
        self.assertEqual(rs.render_body(block, PLATFORMS["claude"]), block)
        plain = TICK + NL + "read_file" + NL + TICK
        self.assertEqual(rs.render_body(plain, PLATFORMS["claude"]), TICK + NL + "Read" + NL + TICK)

    def test_paths_rewrite_is_applied(self):
        line = "see ~/.claude/skills/fixture-skill/SKILL.md and .opencode/skills/other"
        self.assertEqual(rs.render_body(line, PLATFORMS["codex"]),
                         "see ~/.agents/skills/fixture-skill/SKILL.md and .agents/skills/other")
        self.assertEqual(rs.render_body(line, PLATFORMS["claude"]), line)

    def test_line_endings_are_preserved(self):
        text = "a" + chr(13) + NL + "read_file" + chr(13) + NL
        self.assertEqual(rs.render_body(text, PLATFORMS["claude"]), "a" + chr(13) + NL + "Read" + chr(13) + NL)


class FrontmatterRendering(unittest.TestCase):
    def lines(self, text):
        return text.split("---" + NL)[1].strip().splitlines()

    def test_opencode_strips_allowed_tools_and_injects_autoinvoke(self):
        text = render_fixture("opencode", internal=True)
        lines = self.lines(text)
        self.assertNotIn("allowed-tools: Read, Bash", lines)
        self.assertIn("license: MIT", lines)
        # OpenCode documents the nested form: metadata / opencode/autoinvoke
        self.assertIn("metadata:" + NL + "  opencode/autoinvoke: false" + NL + "---", text)
        self.assertNotIn("metadata.opencode/autoinvoke", text)
        self.assertEqual(rs.explain_diff((fixture_skill(True) / "SKILL.md").read_text(encoding="utf-8"), text,
                                         PLATFORMS["opencode"], internal=True)[1], [])

    def test_injection_only_for_internal_skills(self):
        self.assertNotIn("disable-model-invocation: true", self.lines(render_fixture("claude", internal=False)))
        lines = self.lines(render_fixture("claude", internal=True))
        self.assertIn("disable-model-invocation: true", lines)
        self.assertIn("user-invocable: false", lines)

    def test_only_listed_keys_are_stripped(self):
        # trae.yaml lists allowed-tools in frontmatter.strip but not license, so license stays;
        # widening the strip list is a platform-data change, not a renderer one.
        lines = self.lines(render_fixture("trae", internal=True))
        self.assertEqual(lines, ["name: fixture-skill", "description: fixture", "license: MIT"])

    def test_body_survives_the_frontmatter_round_trip(self):
        text = render_fixture("claude")
        self.assertIn("# Fixture" + NL, text)
        self.assertTrue(text.startswith("---" + NL + "name: fixture-skill" + NL))
        self.assertNotIn(PLACEHOLDER, text)


class RenderedDirectory(unittest.TestCase):
    def test_agents_frontmatter_is_stripped_where_required(self):
        skill = fixture_skill(internal=True)
        with tempfile.TemporaryDirectory() as tmp:
            rs.render_skill(skill, PLATFORMS["opencode"], Path(tmp) / "opencode")
            rs.render_skill(skill, PLATFORMS["claude"], Path(tmp) / "claude")
            self.assertIn("tools: Read, Grep", (Path(tmp) / "claude" / "agents" / "reviewer.md").read_text(encoding="utf-8"))
            self.assertNotIn("tools:", (Path(tmp) / "opencode" / "agents" / "reviewer.md").read_text(encoding="utf-8"))
            self.assertTrue((Path(tmp) / "opencode" / "scripts" / "x.sh").is_file())

    def test_rerender_replaces_the_output(self):
        skill = fixture_skill(internal=True)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "x"
            rs.render_skill(skill, PLATFORMS["claude"], out)
            (out / "stale.txt").write_text("stale", encoding="utf-8")
            rs.render_skill(skill, PLATFORMS["claude"], out)
            self.assertFalse((out / "stale.txt").exists())


class PerPlatformSelection(unittest.TestCase):
    def test_explicit_skills_are_rendered_on_every_platform(self):
        for pid in ALL:
            self.assertEqual(sorted(rs.skills_for_platform(pid, ["compiler-flag-tuning"])), ["compiler-flag-tuning"])

    def test_all_follows_each_platforms_catalog_selection(self):
        for pid in ALL:  # every declared platform is registered in the catalog
            self.assertEqual(sorted(rs.skills_for_platform(pid)), sorted(row[0] for row in catalog_select.load(pid, REPO)))
        # a skill dsh does not install is not rendered for dsh
        dsh = set(rs.skills_for_platform("dsh"))
        codex_only = [s for s in rs.skills_for_platform("codex") if s not in dsh]
        self.assertTrue(codex_only)
        self.assertTrue(all(s in rs.skills_for_platform("codex") for s in codex_only))

    def test_registered_platforms_mirror_claude_with_documented_excludes(self):
        claude = set(rs.skills_for_platform("claude"))
        # WorkBuddy has the same capabilities as Claude Code: no excludes
        self.assertEqual(set(rs.skills_for_platform("workbuddy")), claude)
        # Trae has OpenCode's capability gaps, so it inherits OpenCode's excludes
        opencode_excludes = set(rs.skills_for_platform("claude")) - set(rs.skills_for_platform("opencode"))
        trae_excludes = claude - set(rs.skills_for_platform("trae"))
        self.assertTrue(trae_excludes)
        self.assertEqual(trae_excludes & opencode_excludes, trae_excludes)


class CheckMode(unittest.TestCase):
    def test_whitelisted_edits_are_explained(self):
        platform = PLATFORMS["claude"]
        edits, unexplained = rs.explain_diff("a read_file" + NL + PLACEHOLDER + "/x" + NL,
                                             "a Read" + NL + CLAUDE_DIR + "/x" + NL, platform)
        self.assertEqual(unexplained, [])
        self.assertEqual(sorted(edits), sorted([("read_file", "Read"), (PLACEHOLDER, CLAUDE_DIR)]))

    def test_dropping_the_placeholder_and_its_slash_is_explained(self):
        for pid in ("opencode", "codex", "dsh", "trae"):
            edits, unexplained = rs.explain_diff("run " + PLACEHOLDER + "/scripts/x.sh" + NL,
                                                 "run scripts/x.sh" + NL, PLATFORMS[pid])
            self.assertEqual(unexplained, [], pid)
            self.assertEqual(edits, [(PLACEHOLDER + "/", "")], pid)

    def test_rewrite_is_explained(self):
        edits, unexplained = rs.explain_diff("see .claude/skills/a/SKILL.md" + NL, "see .agents/skills/a/SKILL.md" + NL,
                                             PLATFORMS["codex"])
        self.assertEqual(unexplained, [])
        self.assertEqual(len(edits), 1)
        # the same text change is not whitelisted on a platform without the rule
        self.assertEqual(rs.explain_diff("see .claude/skills/a/SKILL.md" + NL, "see .agents/skills/a/SKILL.md" + NL,
                                         PLATFORMS["claude"])[1], ["body line 1: 'see .claude/skills/a/SKILL.md' -> 'see .agents/skills/a/SKILL.md'"])

    def test_placeholder_acceptance_depends_on_the_platform_value(self):
        # On claude the placeholder must become the platform value; ".", "" or a lost slash
        # are what a broken renderer would produce and must be reported.
        platform = PLATFORMS["claude"]
        for rendered in ("path ." + NL, "path " + NL):
            self.assertEqual(len(rs.explain_diff("path " + PLACEHOLDER + NL, rendered, platform)[1]), 1, rendered)
        self.assertEqual(len(rs.explain_diff(PLACEHOLDER + "/x" + NL, CLAUDE_DIR + "x" + NL, platform)[1]), 1)
        self.assertEqual(rs.explain_diff("path " + PLACEHOLDER + NL, "path " + CLAUDE_DIR + NL, platform)[1], [])
        # Only an empty value may collapse to "" (with a slash) or "." (bare)
        opencode = PLATFORMS["opencode"]
        self.assertEqual(rs.explain_diff(PLACEHOLDER + "/x" + NL, "x" + NL, opencode)[1], [])
        self.assertEqual(rs.explain_diff("path " + PLACEHOLDER + NL, "path ." + NL, opencode)[1], [])

    def test_any_other_change_is_reported(self):
        platform = PLATFORMS["claude"]
        _, unexplained = rs.explain_diff("a read_file" + NL, "a Read and more" + NL, platform)
        self.assertEqual(len(unexplained), 1)
        _, unexplained = rs.explain_diff("a" + NL + "b" + NL, "a" + NL, platform)
        self.assertEqual(len(unexplained), 1)

    def test_frontmatter_must_match_strip_and_inject_exactly(self):
        platform = PLATFORMS["opencode"]
        source = "---" + NL + "name: x" + NL + "allowed-tools: Read" + NL + "license: MIT" + NL + "---" + NL + "body" + NL
        rendered = rs.render_skill_md(source, platform, internal=True)
        self.assertEqual(rs.explain_diff(source, rendered, platform, internal=True)[1], [])
        # a rendered file that also lost its name, or gained a wrong injection value, is reported
        broken = rendered.replace("name: x" + NL, "")
        self.assertTrue(rs.explain_diff(source, broken, platform, internal=True)[1])
        wrong = rendered.replace("autoinvoke: false", "autoinvoke: true")
        self.assertTrue(rs.explain_diff(source, wrong, platform, internal=True)[1])
        # injecting into a skill that is not internal is reported too
        self.assertTrue(rs.explain_diff(source, rendered, platform, internal=False)[1])

    def test_stale_dist_is_detected_in_any_file(self):
        skills = by_platform({"fixture-skill": fixture_skill(True)}, ["claude"])
        platform = {"claude": PLATFORMS["claude"]}
        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp) / "dist"
            rs.render(skills, platform, dist)
            self.assertEqual(rs.check(skills, platform, dist), ([], 9, 1))
            (dist / "claude" / "fixture-skill" / "STALE_COPY.txt").write_text("x", encoding="utf-8")
            problems, _, compared = rs.check(skills, platform, dist)
            self.assertEqual(compared, 1)
            self.assertTrue(any("extra file STALE_COPY.txt" in p for p in problems), problems)
            (dist / "claude" / "fixture-skill" / "STALE_COPY.txt").unlink()
            (dist / "claude" / "fixture-skill" / "SKILL.md").unlink()
            problems, compared, _ = rs.check(skills, platform, dist)[0], rs.check(skills, platform, dist)[2], None
            self.assertTrue(any("missing SKILL.md" in p for p in problems), problems)
            rs.render(skills, platform, dist)
            agent = dist / "claude" / "fixture-skill" / "agents" / "reviewer.md"
            agent.write_text(agent.read_text(encoding="utf-8").replace("tools: Read, Grep" + NL, ""), encoding="utf-8")
            problems, _, _ = rs.check(skills, platform, dist)
            self.assertTrue(any("agents/reviewer.md is stale" in p for p in problems), problems)


class InPlaceRendering(unittest.TestCase):
    def test_installed_tree_is_rendered_in_place(self):
        skill = fixture_skill(internal=True)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "skills"
            shutil.copytree(skill, root / "fixture-skill")
            (root / "not-a-skill").mkdir()
            targets = rs.render_in_place(root / "fixture-skill", PLATFORMS["opencode"])
            self.assertEqual(sorted(t.name for t in targets), ["SKILL.md", "reviewer.md"])
            self.assertNotIn("tools:", (root / "fixture-skill" / "agents" / "reviewer.md").read_text(encoding="utf-8"))
            self.assertTrue((root / "fixture-skill" / "scripts" / "x.sh").is_file())
            self.assertTrue((root / "not-a-skill").is_dir())

    def test_installed_root_renders_only_the_named_skills(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "skills"
            shutil.copytree(fixture_skill(True), root / "fixture-skill")
            shutil.copytree(fixture_skill(True), root / "user-skill")  # not the installer's
            before = (root / "user-skill" / "SKILL.md").read_bytes()
            # without names the tree is refused rather than rendered wholesale
            self.assertEqual(rs.main(["--installed-root", str(root), "--platform", "opencode"]), 2)
            self.assertEqual(rs.main(["--installed-root", str(root), "--platform", "opencode", "--skill", "fixture-skill"]), 0)
            self.assertNotIn("tools:", (root / "fixture-skill" / "agents" / "reviewer.md").read_text(encoding="utf-8"))
            self.assertEqual((root / "user-skill" / "SKILL.md").read_bytes(), before)
            self.assertIn("tools:", (root / "user-skill" / "agents" / "reviewer.md").read_text(encoding="utf-8"))

    def test_installed_root_skips_symlinks_and_isolates_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "skills"
            outside = Path(tmp) / "user-repo" / "linked-skill"
            shutil.copytree(fixture_skill(True), outside)
            before = (outside / "SKILL.md").read_bytes()
            root.mkdir()
            try:
                (root / "linked-skill").symlink_to(outside, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("symbolic links are not available on this machine")
            shutil.copytree(fixture_skill(True), root / "good-skill")
            shutil.copytree(fixture_skill(True), root / "broken-skill")
            (root / "broken-skill" / "SKILL.md").write_text("---" + NL + "name: x" + NL + "body without a closing fence" + NL, encoding="utf-8")
            code = rs.main(["--installed-root", str(root), "--platform", "opencode",
                            "--skill", "linked-skill", "--skill", "broken-skill", "--skill", "good-skill", "--skill", "absent"])
            self.assertEqual(code, 1)
            self.assertEqual((outside / "SKILL.md").read_bytes(), before)
            self.assertNotIn("tools:", (root / "good-skill" / "agents" / "reviewer.md").read_text(encoding="utf-8"))


class Pilot(unittest.TestCase):
    def test_pilot_skills_render_on_all_six_platforms(self):
        with tempfile.TemporaryDirectory() as tmp:
            written = rs.render(by_platform(rs.pilot_skills()), PLATFORMS, Path(tmp))
            self.assertEqual(len(written), len(rs.PILOT_SKILLS) * len(ALL))
            self._check(written)

    def _check(self, written):
        for path in written:
            text = path.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("---" + NL + "name: "), path)
            self.assertNotIn(PLACEHOLDER, text)

    def test_check_finds_nothing_unexplained(self):
        skills = by_platform(rs.pilot_skills())
        problems, edits, compared = rs.check(skills, PLATFORMS)
        self.assertEqual(problems, [])
        # The pilot sources are neutral (overlay convergence pilot): nothing in them
        # needs a tool-name or path substitution, so no edit is recorded.
        self.assertEqual(edits, 0)
        self.assertEqual(compared, 0)

    def test_audit_finds_no_platform_wording_in_the_pilot_sources(self):
        for pid in ALL:
            findings = rs.audit(by_platform(rs.pilot_skills(), [pid]), {pid: PLATFORMS[pid]})
            self.assertEqual(findings, [], pid)


if __name__ == "__main__":
    unittest.main()
