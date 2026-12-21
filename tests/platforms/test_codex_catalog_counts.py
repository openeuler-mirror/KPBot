"""The Codex installer's catalog-driven selection must match the snapshot.

tests/platforms/test_codex_install.py's two repository-wide cases need a full install into
a temp tree and fail on Windows long paths (WinError 3) independent of this
change; this module pins the same three counts from discover_skills alone so
the snapshot stays guarded on every platform. installed_skill_documents is
computed the way prepare_skill copies (every SKILL.md under each selected
source directory), not assumed to equal the selection size.
"""

import importlib.util
import json
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def build_catalog():
    spec = importlib.util.spec_from_file_location("build_catalog", REPO / "tools" / "build_catalog.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def codex():
    spec = importlib.util.spec_from_file_location("codex_install", REPO / "adapters" / "codex" / "install.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CodexCatalogCountsTests(unittest.TestCase):
    def test_fixture_provenance_uses_real_git_hashes(self):
        import re
        expected = json.loads((REPO / "tests/fixtures/codex-skill-counts.json").read_text(encoding="utf-8"))
        upstream = expected.get("upstream_commit", "")
        measured = expected.get("measured_source_commit", "")
        self.assertRegex(upstream, r"^[0-9a-f]{40}$")
        self.assertFalse(upstream.endswith("0" * 16), f"placeholder upstream_commit: {upstream}")
        self.assertRegex(measured, r"^skills tree [0-9a-f]{40}$")

    def test_discovery_matches_fixture(self):
        module = codex()
        expected = json.loads((REPO / "tests/fixtures/codex-skill-counts.json").read_text(encoding="utf-8"))
        selected = module.discover_skills(REPO)
        self.assertEqual(len(selected), expected["manifest_skills"])
        # prepare_skill copies each source directory recursively, so the install
        # tree holds every nested SKILL.md as well. Mirror that instead of
        # assuming one document per skill.
        installed = sum(1 for source, _, _ in selected.values()
                        for doc in source.rglob("SKILL.md") if "node_modules" not in doc.parts)
        self.assertEqual(installed, expected["installed_skill_documents"])
        # The source tree also includes the roots of the new layout, where skills
        # live outside any package directory (docs/governance/repo-structure.md §1).
        generator = build_catalog()
        roots = [plugin / "skills" for plugin in generator.plugin_manifests()
                 if "codex" in generator.read_plugin_json(plugin)[1]]
        roots += [REPO / "skills" / name for name in generator.LAYOUT_ROOTS]
        source = sum(1 for root in roots
                     for path in module.skill_resources(root) if path.name == "SKILL.md")
        self.assertEqual(source, expected["source_skill_documents_before_exclusions"])

    def test_discovery_comes_from_catalog_when_present(self):
        """With catalog/ in place the installer must not fall back: the selected
        set equals tools/catalog_select.py's output for 'codex'."""
        import sys
        sys.path.insert(0, str(REPO / "tools"))
        spec = importlib.util.spec_from_file_location("catalog_select", REPO / "tools" / "catalog_select.py")
        selector = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(selector)
        expected = {row[0] for row in selector.load("codex", REPO)}
        self.assertEqual(set(codex().discover_skills(REPO)), expected)

    def test_unusable_catalog_aborts_discovery(self):
        """A corrupted catalog aborts discovery: there is no directory walk to
        fall back to, and guessing would install an unverified set."""
        import tempfile
        import shutil
        module = codex()
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "tools").mkdir()
            shutil.copy2(REPO / "tools" / "catalog_select.py", repo / "tools" / "catalog_select.py")
            (repo / "skills/demo").mkdir(parents=True)
            (repo / "skills/demo/.claude-plugin").mkdir()
            (repo / "skills/demo/.claude-plugin/plugin.json").write_text('{"platforms": ["codex"]}', encoding="utf-8")
            (repo / "skills/demo/skills/one").mkdir(parents=True)
            (repo / "skills/demo/skills/one/SKILL.md").write_text("---\nname: one\ndescription: d\n---\n", encoding="utf-8")
            (repo / "catalog").mkdir()
            (repo / "catalog/skills.json").write_text("{broken", encoding="utf-8")
            (repo / "catalog/packages.json").write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "catalog unusable"):
                module.discover_skills(repo)

    def test_empty_selection_aborts_discovery(self):
        """A readable catalog whose codex selection is empty must not be treated
        as a valid empty install set (that would uninstall everything)."""
        import tempfile, json, shutil
        module = codex()
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "tools").mkdir()
            shutil.copy2(REPO / "tools" / "catalog_select.py", repo / "tools" / "catalog_select.py")
            (repo / "skills/demo/.claude-plugin").mkdir(parents=True)
            (repo / "skills/demo/.claude-plugin/plugin.json").write_text('{"platforms": ["codex"]}', encoding="utf-8")
            (repo / "skills/demo/skills/one").mkdir(parents=True)
            (repo / "skills/demo/skills/one/SKILL.md").write_text("---\nname: one\ndescription: d\n---\n", encoding="utf-8")
            (repo / "catalog").mkdir()
            (repo / "catalog/skills.json").write_text(json.dumps({"schema_version": 1, "skills": []}), encoding="utf-8")
            (repo / "catalog/packages.json").write_text(json.dumps({"schema_version": 1, "packages": {}}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "selects no skill"):
                module.discover_skills(repo)


if __name__ == "__main__":
    unittest.main()
