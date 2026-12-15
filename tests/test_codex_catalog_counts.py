"""The Codex installer's catalog-driven selection must match the snapshot.

tests/test_codex_install.py's two repository-wide cases need a full install into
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

REPO = Path(__file__).resolve().parents[1]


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
        # live outside any package directory (docs/repo-structure.md §1).
        roots = [meta.parent.parent / "skills" for meta in module.plugin_manifests(REPO / "Plugins")
                 if module.plugin_config(meta) is not None]
        roots += [REPO / "Plugins" / name for name in build_catalog().LAYOUT_ROOTS]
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

    def test_falls_back_when_catalog_is_unusable(self):
        """A corrupted catalog must not abort discovery; the legacy walk runs."""
        import tempfile
        import shutil
        module = codex()
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "Plugins/demo").mkdir(parents=True)
            (repo / "Plugins/demo/.claude-plugin").mkdir()
            (repo / "Plugins/demo/.claude-plugin/plugin.json").write_text('{"platforms": ["codex"]}', encoding="utf-8")
            (repo / "Plugins/demo/skills/one").mkdir(parents=True)
            (repo / "Plugins/demo/skills/one/SKILL.md").write_text("---\nname: one\ndescription: d\n---\n", encoding="utf-8")
            (repo / "catalog").mkdir()
            (repo / "catalog/skills.json").write_text("{broken", encoding="utf-8")
            (repo / "catalog/packages.json").write_text("{}", encoding="utf-8")
            found = module.discover_skills(repo)
            self.assertEqual(set(found), {"one"})

    def test_falls_back_when_catalog_selects_nothing(self):
        """A readable catalog whose codex selection is empty must not be treated
        as a valid empty install set (that would uninstall everything)."""
        import tempfile, json
        module = codex()
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "Plugins/demo/.claude-plugin").mkdir(parents=True)
            (repo / "Plugins/demo/.claude-plugin/plugin.json").write_text('{"platforms": ["codex"]}', encoding="utf-8")
            (repo / "Plugins/demo/skills/one").mkdir(parents=True)
            (repo / "Plugins/demo/skills/one/SKILL.md").write_text("---\nname: one\ndescription: d\n---\n", encoding="utf-8")
            (repo / "catalog").mkdir()
            (repo / "catalog/skills.json").write_text(json.dumps({"schema_version": 1, "skills": []}), encoding="utf-8")
            (repo / "catalog/packages.json").write_text(json.dumps({"schema_version": 1, "packages": {}}), encoding="utf-8")
            self.assertEqual(set(module.discover_skills(repo)), {"one"})


if __name__ == "__main__":
    unittest.main()
