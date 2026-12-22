"""Guard native Claude Code marketplace and --plugin-dir bundle packaging."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
import build_claude_plugins as bcp  # noqa: E402
import catalog_select  # noqa: E402


class ClaudeMarketplaceTests(unittest.TestCase):
    def test_marketplace_is_in_sync_with_catalog(self):
        self.assertEqual(bcp.main(["--check"]), 0)

    def test_marketplace_skill_and_agent_paths_exist_and_stay_within_root(self):
        data = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        by_pkg = bcp.claude_skills_by_package(REPO)
        seen_names = set()
        for plugin in data["plugins"]:
            name = plugin["name"]
            seen_names.add(name)
            source = plugin["source"]
            self.assertTrue(source.startswith("./"), f"{name}: source must start with ./")
            self.assertNotIn("..", Path(source).parts, f"{name}: source must not escape root")
            src_root = (REPO / source).resolve()
            self.assertTrue(src_root.is_dir(), f"{name}: source dir missing: {source}")

            if name in ("code-optimizer", "app-tuner") or plugin.get("strict") is False:
                # packages whose skills live outside their package root (the two core
                # packages and the split-domain plugins) list their skills explicitly
                self.assertEqual(source, "./")
                self.assertFalse(plugin.get("strict", True))
                expected_skills = [
                    "./" + s.relative_to(REPO).as_posix()
                    for _sid, s, _root in by_pkg.get(name, [])
                ]
                self.assertEqual(plugin.get("skills"), expected_skills)
                for rel in plugin["skills"]:
                    self.assertTrue(rel.startswith("./"))
                    self.assertNotIn("..", Path(rel).parts)
                    self.assertTrue((REPO / rel / "SKILL.md").is_file(), f"missing SKILL.md: {rel}")
                for rel in plugin.get("agents", []):
                    self.assertTrue(rel.startswith("./"))
                    self.assertNotIn("..", Path(rel).parts)
                    self.assertTrue((REPO / rel).is_file(), f"missing agent file: {rel}")
            elif "claude" in plugin.get("platforms", []):
                # Standalone public plugin keeps its skills inside its own source dir.
                self.assertTrue((src_root / "skills").is_dir(), f"{name}: missing local skills/ dir")
        self.assertIn("code-optimizer", seen_names)
        self.assertIn("app-tuner", seen_names)

    def test_plugin_json_does_not_reference_missing_skills_dirs(self):
        for pjson in (REPO / "skills").rglob(".claude-plugin/plugin.json"):
            data = json.loads(pjson.read_text(encoding="utf-8"))
            plugin_root = pjson.parent.parent
            for rel in data.get("skills") or []:
                self.assertTrue(rel.startswith("./"), f"{pjson}: invalid skills path {rel}")
                self.assertTrue((plugin_root / rel).is_dir(), f"{pjson}: skills path does not exist: {rel}")

    def test_bundle_builds_self_contained_claude_plugins(self):
        by_pkg = bcp.claude_skills_by_package(REPO)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "claude"
            built = bcp.build_bundles(out, REPO, packages=["code-optimizer", "app-tuner"])
            self.assertEqual(len(built), 2)
            for pkg_name in ("code-optimizer", "app-tuner"):
                pkg_dir = out / pkg_name
                manifest = json.loads((pkg_dir / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
                self.assertEqual(manifest["skills"], ["./skills"])
                installed_skills = sorted(p.name for p in (pkg_dir / "skills").iterdir() if p.is_dir())
                expected_skills = sorted(sid for sid, _src, _root in by_pkg[pkg_name])
                self.assertEqual(installed_skills, expected_skills)
                expected_agents = bcp.collect_agent_paths(by_pkg[pkg_name], REPO)
                if expected_agents:
                    expected_agent_names = sorted(Path(a).name for a in expected_agents)
                    expected_manifest_agents = ["./agents/" + name for name in expected_agent_names]
                    self.assertEqual(manifest.get("agents"), expected_manifest_agents)
                    installed_agents = sorted(p.name for p in (pkg_dir / "agents").glob("*.md"))
                    self.assertEqual(installed_agents, expected_agent_names)
                    for rel in manifest["agents"]:
                        self.assertTrue((pkg_dir / rel).is_file(), f"missing bundled agent: {rel}")
            # Shared script referenced by kpbot-code-optimizer is copied into its bundle copy.
            self.assertTrue((out / "code-optimizer/skills/kpbot-code-optimizer/scripts/print_logo.sh").is_file())

    def test_dependencies_reach_marketplace_and_plugin_dir_bundles(self):
        packages = catalog_select.read_catalog(REPO)[1]
        data = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        names = {p["name"] for p in data["plugins"]}
        for plugin in data["plugins"]:
            for dep in plugin.get("dependencies", []):
                # bare names resolve in this marketplace, so every dependency must be listed here
                self.assertIn(dep, names, plugin["name"])
            self.assertEqual(plugin.get("dependencies", []), bcp.claude_dependencies(packages, plugin["name"]),
                             plugin["name"])
        bundles = [n for n, p in packages.items() if p.get("kind") == "bundle"]
        with_deps = [n for n, p in packages.items() if p.get("dependencies") and p.get("kind") != "bundle"]
        targets = bundles[:1] + with_deps[:1]
        if not targets:
            self.skipTest("no plugin declares dependencies")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "claude"
            bcp.build_bundles(out, REPO, packages=targets)
            for name in targets:
                manifest = json.loads((out / name / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
                self.assertEqual(manifest["dependencies"], bcp.claude_dependencies(packages, name), name)
            for name in bundles[:1]:
                self.assertFalse((out / name / "skills").exists(), name)
                manifest = json.loads((out / name / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
                self.assertTrue(manifest.get("version"), name)
                self.assertTrue((manifest.get("author") or {}).get("name"), name)

    def test_bundle_reads_shared_scripts_from_passed_repo_not_global_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_repo = Path(tmp) / "repo"
            out = Path(tmp) / "out"
            (fake_repo / "catalog").mkdir(parents=True)
            (fake_repo / "skills" / "shared" / "core").mkdir(parents=True)
            (fake_repo / "skills" / "shared" / "core" / "custom_shared.sh").write_text(
                "#!/usr/bin/env bash\necho custom\n", encoding="utf-8"
            )
            pkg_root = fake_repo / "skills" / "packages" / "demo-pkg"
            (pkg_root / ".claude-plugin").mkdir(parents=True)
            (pkg_root / ".claude-plugin" / "plugin.json").write_text(
                json.dumps({"name": "demo-pkg", "version": "1.0.0", "platforms": ["claude"]}),
                encoding="utf-8",
            )
            skill_dir = fake_repo / "skills" / "tools" / "demo-skill"
            skill_dir.mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text(
                "---\nname: demo-skill\ndescription: demo\n---\nUses custom_shared.sh and print_logo.sh.\n",
                encoding="utf-8",
            )
            (fake_repo / "catalog" / "skills.json").write_text(
                json.dumps({
                    "schema_version": 1,
                    "skills": [{
                        "id": "demo-skill",
                        "source": "skills/tools/demo-skill/",
                        "package": "demo-pkg",
                        "platforms": ["claude"],
                    }],
                }),
                encoding="utf-8",
            )
            (fake_repo / "catalog" / "packages.json").write_text(
                json.dumps({
                    "schema_version": 1,
                    "packages": {
                        "demo-pkg": {
                            "source": "skills/packages/demo-pkg/",
                            "platforms": ["claude"],
                            "skills": {"include": ["package:demo-pkg"], "exclude": {}},
                        }
                    },
                }),
                encoding="utf-8",
            )
            built = bcp.build_bundles(out, fake_repo, packages=["demo-pkg"])
            self.assertEqual(len(built), 1)
            scripts_dir = out / "demo-pkg" / "skills" / "demo-skill" / "scripts"
            self.assertTrue((scripts_dir / "custom_shared.sh").is_file())
            self.assertFalse((scripts_dir / "print_logo.sh").exists())


if __name__ == "__main__":
    unittest.main()
