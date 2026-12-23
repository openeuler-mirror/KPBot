"""The Codex installer's catalog-driven selection must satisfy structural count invariants.

tests/platforms/test_codex_install.py's two repository-wide cases need a full install into
a temp tree and fail on Windows long paths (WinError 3) independent of this
change; this module pins the same three count invariants from discover_skills alone so
they stay guarded on every platform without hardcoding a global skill count that
conflicts across every new-skill PR.
"""

import importlib.util
import json
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def build_catalog():
    spec = importlib.util.spec_from_file_location("build_catalog", REPO / "tools" / "build_catalog.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def catalog_select():
    sys.path.insert(0, str(REPO / "tools"))
    spec = importlib.util.spec_from_file_location("catalog_select", REPO / "tools" / "catalog_select.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def codex():
    spec = importlib.util.spec_from_file_location("codex_install", REPO / "adapters" / "codex" / "install.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CodexCatalogCountsTests(unittest.TestCase):
    def test_discovery_satisfies_dynamic_count_invariants(self):
        module = codex()
        selector = catalog_select()
        generator = build_catalog()

        selected = module.discover_skills(REPO)
        skills, packages = selector.read_catalog(REPO)
        self.assertGreater(len(selected), 0)

        # prepare_skill copies each source directory recursively; flattened layout
        # guarantees exactly one SKILL.md per selected skill directory.
        installed = sum(
            1
            for source, _, _ in selected.values()
            for doc in source.rglob("SKILL.md")
            if "node_modules" not in doc.parts
        )
        self.assertEqual(installed, len(selected))

        # Source tree documents before codex-specific exclusions: plugin trees
        # declaring codex plus the three top-level layout roots.
        roots = [
            plugin / "skills"
            for plugin in generator.plugin_manifests()
            if "codex" in generator.read_plugin_json(plugin)[1]
        ]
        roots += [REPO / "skills" / name for name in generator.LAYOUT_ROOTS]
        source = sum(1 for root in roots for path in module.skill_resources(root) if path.name == "SKILL.md")

        # Every excluded skill in those roots must be explicitly accounted for by
        # package/skill codex platform rules or package codex.exclude lists.
        selected_ids = {row[0] for row in selector.load("codex", REPO)}
        accounted_excluded = 0
        for s in skills:
            pkg = packages.get(s.get("package")) or {}
            in_source_roots = any(
                s["source"].startswith(f"skills/{root_name}/") for root_name in generator.LAYOUT_ROOTS
            ) or "codex" in pkg.get("platforms", [])
            if not in_source_roots:
                continue
            if s["id"] not in selected_ids:
                excluded_by_pkg = "codex" not in pkg.get("platforms", [])
                excluded_by_list = s["id"] in (pkg.get("skills", {}).get("exclude", {}) or {}).get("codex", [])
                excluded_by_skill = "codex" not in s.get("platforms", [])
                self.assertTrue(
                    excluded_by_pkg or excluded_by_list or excluded_by_skill,
                    f"unaccounted codex exclusion: {s['id']}",
                )
                accounted_excluded += 1

        self.assertEqual(source - accounted_excluded, len(selected))

    def test_discovery_comes_from_catalog_selector(self):
        """The selected set must equal tools/catalog_select.py's output for 'codex'."""
        selector = catalog_select()
        expected = {row[0] for row in selector.load("codex", REPO)}
        self.assertEqual(set(codex().discover_skills(REPO)), expected)

    def test_unusable_catalog_aborts_discovery(self):
        """A corrupted catalog aborts discovery: there is no directory walk to
        fall back to, and guessing would install an unverified set."""
        import shutil
        import tempfile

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
        import shutil
        import tempfile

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
