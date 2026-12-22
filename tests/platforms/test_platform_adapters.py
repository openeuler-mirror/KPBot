"""skills/platform/*.yaml must describe the installers as they behave today.

The adapter files are data for the future renderer, but their install paths
must already agree with install.sh, install.ps1, adapters/codex and adapters/dsh
so the renderer does not encode a different layout than the installers use.
"""

import importlib.util
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PLATFORM_DIR = REPO / "skills" / "platform"
sys.path.insert(0, str(REPO / "tools"))
from platform_yaml import load as load_yaml  # noqa: E402


def adapter(pid):
    return load_yaml(PLATFORM_DIR / (pid + ".yaml"))


class PlatformAdapterTests(unittest.TestCase):
    def test_validator_passes(self):
        import subprocess
        proc = subprocess.run([sys.executable, str(REPO / "tools" / "validate_platform_adapters.py")],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout)

    def test_six_platforms_present(self):
        self.assertEqual({p.stem for p in PLATFORM_DIR.glob("*.yaml")},
                         {"claude", "opencode", "codex", "dsh", "trae", "workbuddy"})

    def test_install_paths_match_install_sh(self):
        text = (REPO / "install.sh").read_text(encoding="utf-8")
        self.assertIn('CONFIG_ROOT="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"', text)
        self.assertIn('CONFIG_ROOT="$HOME/.claude"', text)
        self.assertIn('CONFIG_ROOT="$CONFIG_ROOT_BASE/.opencode"', text)
        self.assertIn('CONFIG_ROOT="$CONFIG_ROOT_BASE/.claude"', text)
        uninstall_text = (REPO / "bin" / "_uninstall.sh").read_text(encoding="utf-8")
        self.assertIn('CONFIG_ROOT="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"', uninstall_text)
        self.assertEqual(adapter("claude")["install"]["project"], ".claude/skills")
        self.assertEqual(adapter("claude")["install"]["global"], "~/.claude/skills")
        self.assertEqual(adapter("opencode")["install"]["project"], ".opencode/skills")
        self.assertEqual(adapter("opencode")["install"]["global"], "~/.config/opencode/skills")

    def test_install_paths_match_codex_and_dsh_adapters(self):
        codex = (REPO / "adapters" / "codex" / "install.py").read_text(encoding="utf-8")
        self.assertIn('/ ".agents"', codex)
        self.assertEqual(adapter("codex")["install"]["project"], ".agents/skills")
        self.assertEqual(adapter("codex")["install"]["global"], "~/.agents/skills")
        dsh = (REPO / "adapters" / "dsh" / "install.mjs").read_text(encoding="utf-8")
        self.assertIn("'.dsh'", dsh)
        self.assertIn("'.dsh'", dsh)
        self.assertIn("DSH_HOME", dsh)          # global root honours $DSH_HOME
        self.assertEqual(adapter("dsh")["install"]["project"], ".dsh/skills")
        self.assertEqual(adapter("dsh")["install"]["global"], "~/.dsh/skills")

    def test_codex_rewrite_table_matches_installer(self):
        """adapters/codex/install.py rewrites four literals in skill bodies on
        install; the adapter must carry the same table so the renderer and the
        installer cannot drift."""
        codex = (REPO / "adapters" / "codex" / "install.py").read_text(encoding="utf-8")
        for old, new in re.findall(r'\("([^"]+)", "([^"]+)"\)', codex):
            if "skills/" not in old:
                continue
            pairs = [(r.get("from"), r.get("to")) for r in adapter("codex")["paths"]["rewrite"]]
            self.assertIn((old, new), pairs, f"{old} -> {new} missing from codex.yaml")

    def test_opencode_agents_tools_constraint_is_declared(self):
        """tests/governance/test_agent_frontmatter_compat.py exists because a scalar tools
        whitelist breaks OpenCode at load time; the adapter must strip it."""
        self.assertIn("tools", adapter("opencode")["agents"]["strip_frontmatter"])

    def test_internal_visibility_injection_matches_platform_support(self):
        """Platforms without a hide-from-model field must declare an empty
        injection rather than invent one."""
        inject = {pid: adapter(pid)["frontmatter"]["inject"]["internal_visibility"] for pid in
                  ("claude", "opencode", "codex", "dsh", "trae", "workbuddy")}
        # nested form, as documented by OpenCode (metadata / opencode/autoinvoke)
        self.assertEqual(inject["opencode"], {"metadata": {"opencode/autoinvoke": False}})
        self.assertEqual(inject["dsh"], {"disable-model-invocation": True, "user-invocable": False})
        self.assertEqual(inject["workbuddy"], {"disable-model-invocation": True, "user-invocable": False})
        # Claude Code documents both fields (code.claude.com/docs/en/skills)
        self.assertEqual(inject["claude"], {"disable-model-invocation": True, "user-invocable": False})
        for pid in ("codex", "trae"):
            self.assertEqual(inject[pid], {}, pid)

    def test_validator_rejects_missing_nested_keys(self):
        """Removing frontmatter.strip, frontmatter.inject.internal_visibility or
        paths.SKILL_DIR, or giving install.config_file a wrong type, must fail
        the validator rather than render silently with empty values."""
        import subprocess
        target = PLATFORM_DIR / "claude.yaml"
        original = target.read_text(encoding="utf-8")
        mutations = {
            "no strip": original.replace("  strip: []\n", ""),
            "no inject": original.replace("    internal_visibility:\n      disable-model-invocation: true   # documented: prevents Claude from loading it automatically\n      user-invocable: false            # documented: hides it from the / menu\n", ""),
            "no SKILL_DIR": original.replace("  SKILL_DIR: ${CLAUDE_SKILL_DIR}\n", ""),
            "bad config_file type": original.replace("  config_file: CLAUDE.md", "  config_file: [CLAUDE.md]"),
        }
        for label, text in mutations.items():
            self.assertNotEqual(text, original, label)
            try:
                target.write_text(text, encoding="utf-8")
                proc = subprocess.run([sys.executable, str(REPO / "tools" / "validate_platform_adapters.py")],
                                      capture_output=True, text=True)
                self.assertEqual(proc.returncode, 1, label + "\n" + proc.stdout)
            finally:
                # Path.write_text(newline=) is Python 3.10+; the repo supports 3.8.
                with open(target, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(original)

    def test_opencode_web_search_maps_to_builtin(self):
        """websearch_web_search_exa only exists with the exa MCP server; the
        built-in tool is websearch (opencode.ai/docs/tools)."""
        self.assertEqual(adapter("opencode")["tools"]["web_search"], "websearch")

    def test_validator_rejects_bad_tool_value_int_subagents_and_avoids_duplicate_strip_error(self):
        import subprocess
        target = PLATFORM_DIR / "claude.yaml"
        original = target.read_text(encoding="utf-8")
        cases = {
            "int subagents": (
                original.replace("  subagents: true", "  subagents: 1", 1),
                "capabilities.subagents must be true/false/solo_only",
                1,
            ),
            "non-string tool mapping": (
                original.replace("  read_file: Read", "  read_file: 123", 1),
                "tools.read_file must be a string or null",
                1,
            ),
            "missing agents.strip_frontmatter reported once": (
                original.replace("  strip_frontmatter: []\n", "", 1),
                "agents.strip_frontmatter must be a list",
                1,
            ),
            "scalar tools section rejected cleanly without crash": (
                re.sub(r"(?m)^tools:\n(?:  [^\n]*\n)+", 'tools: "claude"\n', original, count=1),
                "tools must be a mapping",
                1,
            ),
            "list skill_id_source rejected cleanly without crash": (
                re.sub(r"(?m)^skill_id_source:[^\n]*\n", "skill_id_source: []\n", original, count=1),
                "skill_id_source must be one of",
                1,
            ),
            "dict skill_id_source rejected cleanly without crash": (
                re.sub(r"(?m)^skill_id_source:[^\n]*\n", "skill_id_source: {}\n", original, count=1),
                "skill_id_source must be one of",
                1,
            ),
            "mixed int/str flow keys in tools rejected cleanly without crash": (
                re.sub(r"(?m)^tools:\n(?:  [^\n]*\n)+", "tools: {1: Read, a: b}\n", original, count=1),
                "tools key 1 must be a string",
                3,
            ),
        }
        for label, (mutated, expected_msg, expected_error_count) in cases.items():
            self.assertNotEqual(mutated, original, label)
            try:
                target.write_text(mutated, encoding="utf-8")
                proc = subprocess.run(
                    [sys.executable, str(REPO / "tools" / "validate_platform_adapters.py")],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(proc.returncode, 1, label + "\n" + proc.stdout)
                self.assertIn(expected_msg, proc.stdout, label)
                self.assertIn(f"{expected_error_count} error(s)", proc.stdout, label + "\n" + proc.stdout)
            finally:
                with open(target, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(original)


if __name__ == "__main__":
    unittest.main()
