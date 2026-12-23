"""skills/tools/ ships as ten lightweight shared plugins + bundle kpbot-tools.

Pins the cross-domain tool split (docs/governance/repo-structure.md section 1.2):

- skills/tools/ stays physically flat (only tools.yaml, README.md and skill
  directories) while 84 of its 94 skills ship in
  ten cohesive kpbot-tools-* plugins and 10 explicitly exempted skills stay in
  common / app-tuner / code-optimizer;
- NO kpbot-tools-* plugin depends back on app-tuner or code-optimizer, so any
  domain plugin can require a tool plugin without pulling a core monolith;
- every kpbot-tools-* plugin stays comfortably under ~4k description tokens;
- the kpbot-tools bundle pulls all ten tool plugins, and validator R14/R12
  rejects unregistered tool packages, stray directories and undeclared
  cross-plugin references.
"""

import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import catalog_select  # noqa: E402
import platform_yaml  # noqa: E402
import validate_catalog  # noqa: E402

TOOLS_DIR = REPO / "skills" / "tools"
EXPECTED_PLUGINS = {
    "kpbot-tools-profiling": 4,
    "kpbot-tools-async": 2,
    "kpbot-tools-ebpf": 9,
    "kpbot-tools-runtime-profilers": 4,
    "kpbot-tools-sysperf": 12,
    "kpbot-tools-repo-view": 10,
    "kpbot-tools-opt-discipline": 14,
    "kpbot-tools-ab-bench": 14,
    "kpbot-tools-microarch": 8,
    "kpbot-tools-opt-patterns": 7,
}
BUNDLE = "kpbot-tools"


def catalog(name):
    if str(REPO / "tools") not in sys.path:
        sys.path.insert(0, str(REPO / "tools"))
    import catalog_select
    return catalog_select.read_catalog_doc(name, REPO)


def description_chars(skill):
    text = (REPO / skill["source"] / "SKILL.md").read_text(encoding="utf-8", errors="replace")
    m = re.search(r"^---\n(.*?)\n---", text, re.S)
    fm = m.group(1) if m else ""
    d = re.search(r"^description:\s*(.*?)(?=^\S[\w-]*:|\Z)", fm, re.S | re.M)
    return len(re.sub(r"\s+", " ", d.group(1)).strip()) if d else 0


class ToolsLayoutAndPackaging(unittest.TestCase):
    def setUp(self):
        self.skills = catalog("skills")["skills"]
        self.packages = catalog("packages")["packages"]
        self.registry = platform_yaml.parse((TOOLS_DIR / "tools.yaml").read_text(encoding="utf-8"))

    def test_tools_directory_stays_flat(self):
        for child in TOOLS_DIR.iterdir():
            if child.name.startswith("."):
                continue
            if child.is_file():
                self.assertIn(child.name, {"tools.yaml", "README.md"})
            else:
                self.assertTrue((child / "SKILL.md").is_file(), child)

    def test_registry_and_plugin_counts_match(self):
        self.assertEqual(set(self.registry["plugins"].keys()), set(EXPECTED_PLUGINS.keys()))
        self.assertEqual(self.registry["bundle"]["plugin"], BUNDLE)
        for plugin, expected_count in EXPECTED_PLUGINS.items():
            members = [s for s in self.skills if s.get("package") == plugin]
            self.assertEqual(len(members), expected_count, plugin)

    def test_no_tool_plugin_depends_on_core_monoliths(self):
        for plugin in EXPECTED_PLUGINS:
            closure = catalog_select.resolve_plugins(self.packages, [plugin])
            self.assertNotIn("app-tuner", closure, plugin)
            self.assertNotIn("code-optimizer", closure, plugin)

    def test_each_tool_plugin_stays_within_4k_token_budget(self):
        for plugin in EXPECTED_PLUGINS:
            chars = sum(description_chars(s) for s in self.skills if s.get("package") == plugin)
            # ~1.5 chars/token conservative estimate -> 4000 tokens ~= 6000 chars
            self.assertLess(chars, 6000, f"{plugin} description chars={chars} exceeds ~4k token budget")

    def test_bundle_expands_to_all_ten_tool_plugins(self):
        bundle = self.packages[BUNDLE]
        self.assertEqual(bundle["kind"], "bundle")
        self.assertEqual(sorted(bundle["dependencies"]), sorted(EXPECTED_PLUGINS.keys()))
        closure = {row[3] for row in catalog_select.load("claude", plugins=[BUNDLE])}
        self.assertEqual(closure, set(EXPECTED_PLUGINS.keys()))

    def test_marketplace_publishes_all_tool_plugins_and_bundle(self):
        mp = {p["name"]: p for p in json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))["plugins"]}
        for name in list(EXPECTED_PLUGINS.keys()) + [BUNDLE]:
            self.assertIn(name, mp)
            self.assertEqual(mp[name].get("dependencies", []), self.packages[name].get("dependencies", []), name)

    def test_generated_tools_readme_links_resolve(self):
        readme = TOOLS_DIR / "README.md"
        text = readme.read_text(encoding="utf-8")
        for target in re.findall(r"\]\(([^)\s]+)\)", text):
            if re.match(r"^[a-z]+:", target) or target.startswith("#"):
                continue
            bare = target.split("#")[0]
            if bare:
                self.assertTrue((readme.parent / bare).exists(), f"broken link in skills/tools/README.md: {target}")


class ValidatorR14Tests(unittest.TestCase):
    def errors(self, mutate):
        skills = copy.deepcopy(catalog("skills")["skills"])
        packages = catalog("packages")["packages"]
        by_id = {s["id"]: s for s in skills}
        mutate(by_id)
        rep = validate_catalog.Report()
        validate_catalog.check_tools_registry(rep, skills, packages)
        return rep.errors

    def test_real_tree_is_clean(self):
        self.assertEqual(self.errors(lambda by_id: None), [])

    def test_unexempted_core_package_under_tools_is_r14(self):
        errors = self.errors(lambda by_id: by_id["kptools-ebpf-offcpu"].update(package="app-tuner"))
        self.assertTrue(any(e.startswith("[R14] kptools-ebpf-offcpu") for e in errors), errors)

    def test_exempt_package_mismatch_is_r14(self):
        errors = self.errors(lambda by_id: by_id["evolve-skill"].update(package="app-tuner"))
        self.assertTrue(any(e.startswith("[R14] evolve-skill") for e in errors), errors)

    def test_undeclared_cross_plugin_reference_in_tool_skill_is_r12(self):
        errors = self.errors(lambda by_id: by_id["opt-acceptance-gate"].update(requires=[], suggests=[]))
        self.assertTrue(any(e.startswith("[R12] opt-acceptance-gate") and "alternating-ab-protocol" in e
                            for e in errors), errors)


@unittest.skipIf(shutil.which("bash") is None, "bash not available")
class InstallToolPlugin(unittest.TestCase):
    def test_install_sh_installs_ebpf_tool_plugin_standalone(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            env = dict(os.environ, HOME=str(tmp / "home"))
            proc = subprocess.run(
                ["bash", str(REPO / "install.sh"), "project", "claude", str(tmp / "proj"),
                 "--plugins", "kpbot-tools-ebpf"],
                capture_output=True, text=True, env=env, cwd=str(tmp),
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            installed = sorted(p.name for p in (tmp / "proj" / ".claude" / "skills").iterdir())
            expected = sorted(s["id"] for s in catalog("skills")["skills"] if s.get("package") == "kpbot-tools-ebpf")
            self.assertEqual(installed, expected)
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
