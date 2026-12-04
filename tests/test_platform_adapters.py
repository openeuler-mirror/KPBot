"""Plugins/platform/*.yaml must describe the installers as they behave today.

The adapter files are data for the future renderer, but their install paths
must already agree with install.sh, install.ps1, adapters/codex and adapters/dsh
so the renderer does not encode a different layout than the installers use.
"""

import importlib.util
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PLATFORM_DIR = REPO / "Plugins" / "platform"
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
        self.assertIn('CONFIG_ROOT="$HOME/.config/opencode"', text)
        self.assertIn('CONFIG_ROOT="$HOME/.claude"', text)
        self.assertIn('CONFIG_ROOT="$CONFIG_ROOT_BASE/.opencode"', text)
        self.assertIn('CONFIG_ROOT="$CONFIG_ROOT_BASE/.claude"', text)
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
        """tests/test_agent_frontmatter_compat.py exists because a scalar tools
        whitelist breaks OpenCode at load time; the adapter must strip it."""
        self.assertIn("tools", adapter("opencode")["agents"]["strip_frontmatter"])

    def test_internal_visibility_injection_matches_platform_support(self):
        """Platforms without a hide-from-model field must declare an empty
        injection rather than invent one."""
        inject = {pid: adapter(pid)["frontmatter"]["inject"]["internal_visibility"] for pid in
                  ("claude", "opencode", "codex", "dsh", "trae", "workbuddy")}
        self.assertEqual(inject["opencode"], {"metadata.opencode/autoinvoke": False})
        self.assertEqual(inject["dsh"], {"disable-model-invocation": True, "user-invocable": False})
        self.assertEqual(inject["workbuddy"], {"disable-model-invocation": True, "user-invocable": False})
        for pid in ("claude", "codex", "trae"):
            self.assertEqual(inject[pid], {}, pid)


if __name__ == "__main__":
    unittest.main()
