"""catalog/*.json must describe exactly the skills the installers enumerate.

tools/build_catalog.py is the only writer of catalog/skills.json and
catalog/packages.json. These tests pin three properties the rest of the
restructuring depends on:

1. idempotence: regenerating produces byte-identical files;
2. agreement: the catalog's skill set equals an independent enumeration of
   skills/ (a directory holding SKILL.md, or a DOMAIN.md group searched
   recursively); the installers read only catalog/*.json, so a skill missing
   from the catalog is never installed;
3. integrity: every entry points at a real directory whose frontmatter name
   matches the id, and every package/platform value is well-formed.

Run: python3 -m unittest discover -s tests -p test_catalog.py
"""

import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PLUGINS = REPO / "skills"
CATALOG = REPO / "catalog"


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build_catalog = load_module("build_catalog", REPO / "tools" / "build_catalog.py")


def installer_enumeration():
    """Enumerate skills/ independently of tools/build_catalog.py: the package
    skills/ trees (SKILL.md, or a DOMAIN.md group searched recursively) plus the
    roots of the new layout (skills/domains, workflows, tools). The installers
    no longer walk the tree themselves; this cross-checks that the catalog still
    lists every skill the tree holds."""
    names = set()
    stack = [(p / "skills", 1) for p in sorted(PLUGINS.iterdir()) if p.is_dir()]
    stack += [(PLUGINS / name, 1) for name in build_catalog.LAYOUT_ROOTS]
    stack += [(q / "skills", 1) for p in sorted(PLUGINS.iterdir()) if p.is_dir()
              for q in sorted(p.iterdir()) if q.is_dir()]
    while stack:
        root, depth = stack.pop()
        if not root.is_dir():
            continue
        for child in sorted(root.iterdir()):
            if not child.is_dir():
                continue
            if (child / "SKILL.md").is_file():
                names.add(child.name)
            elif (child / "DOMAIN.md").is_file() and depth < 4:
                stack.append((child, depth + 1))
    return names


def codex_enumeration():
    """Mirror adapters/codex/install.py discover_skills (keyed by frontmatter name)."""
    module = load_module("codex_install", REPO / "adapters" / "codex" / "install.py")
    return set(module.discover_skills(REPO))


def read(name):
    if str(REPO / "tools") not in sys.path:
        sys.path.insert(0, str(REPO / "tools"))
    import catalog_select
    return catalog_select.read_catalog_doc(name, REPO)


class CatalogTests(unittest.TestCase):
    def test_generator_is_idempotent(self):
        first = build_catalog.build()
        second = build_catalog.build()
        for name in ("skills", "packages"):
            self.assertEqual(build_catalog.dump(first[name]), build_catalog.dump(second[name]))
            target = CATALOG / (name + ".json")
            if target.is_file():
                self.assertEqual(
                    build_catalog.dump(first[name]),
                    target.read_text(encoding="utf-8"),
                    f"catalog/{name}.json is stale; rerun tools/build_catalog.py",
                )

    def test_catalog_matches_installer_enumeration(self):
        catalog_ids = {s["id"] for s in read("skills")["skills"]}
        self.assertEqual(catalog_ids, installer_enumeration())

    def test_catalog_covers_codex_enumeration(self):
        """Codex installs a subset: it skips packages that do not declare codex,
        honours codex.exclude, and only looks one level into grouped packages.
        The catalog must therefore be a superset of the Codex install set."""
        catalog_names = {s.get("frontmatter_name", s["id"]) for s in read("skills")["skills"]}
        self.assertTrue(codex_enumeration() <= catalog_names,
                        sorted(codex_enumeration() - catalog_names))

    def test_every_source_is_a_skill_directory_with_matching_name(self):
        for skill in read("skills")["skills"]:
            src = REPO / skill["source"]
            self.assertTrue((src / "SKILL.md").is_file(), skill["source"])
            self.assertEqual(skill.get("frontmatter_name"), skill["id"], skill["source"])
            self.assertEqual(src.name, skill["id"], skill["source"])

    def test_platforms_and_packages_are_well_formed(self):
        packages = read("packages")["packages"]
        valid = {"claude", "opencode", "codex", "dsh", "trae", "workbuddy"}
        for skill in read("skills")["skills"]:
            self.assertIn(skill["package"], packages, skill["id"])
            self.assertTrue(skill["platforms"], skill["id"])
            self.assertTrue(set(skill["platforms"]) <= valid, skill["id"])

    def test_packages_json_agrees_with_plugin_json(self):
        """platforms and per-platform excludes in packages.json come from each
        package's plugin.json; they must not drift from it. A domain bundle
        (kind: bundle) has no plugin.json: it is generated from domain.yaml and
        its platforms are the union of its member plugins'."""
        packages = read("packages")["packages"]
        for name, pkg in packages.items():
            if pkg.get("kind") == "bundle":
                union = {p for dep in pkg["dependencies"] for p in packages[dep]["platforms"]}
                self.assertEqual(set(pkg["platforms"]), union, name)
                continue
            plugin_json = json.loads((REPO / pkg["source"] / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
            self.assertEqual(pkg["platforms"], plugin_json.get("platforms"), name)
            for pid in ("codex", "dsh", "opencode"):
                expected = (plugin_json.get(pid) or {}).get("exclude", [])
                self.assertEqual(pkg["skills"]["exclude"].get(pid, []), expected, f"{name}.{pid}")

    def test_check_mode_reports_stale(self):
        proc = subprocess.run([sys.executable, str(REPO / "tools" / "build_catalog.py"), "--check"],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_check_mode_fails_when_stale(self):
        target = CATALOG / "skills.json"
        existed = target.is_file()
        original = target.read_text(encoding="utf-8") if existed else build_catalog.dump(build_catalog.build()["skills"])
        try:
            target.write_text(original.replace('"schema_version": 1', '"schema_version": 999', 1), encoding="utf-8")
            proc = subprocess.run([sys.executable, str(REPO / "tools" / "build_catalog.py"), "--check"],
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 1, proc.stderr)
            self.assertIn("stale", proc.stderr)
        finally:
            if existed:
                with open(target, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(original)
            else:
                target.unlink(missing_ok=True)

    def test_manifest_parser_handles_block_lists(self):
        """The schema example writes requires: as a block list; the parser must
        not silently drop it, otherwise dependency validation never sees it."""
        sample = REPO / ".test-tmp" / "skill.yaml"
        sample.parent.mkdir(exist_ok=True)
        sample.write_text(
            "id: x\ntype: tool\nrequires:\n  - kptools-env-collect\n  - kptools-env-analyze\n"
            "supervisor:\n  action: deploy\n  inputs:\n    - name: a\nplatforms: [claude, opencode]\n",
            encoding="utf-8")
        data = build_catalog.top_level_yaml(sample)
        self.assertEqual(data["requires"], ["kptools-env-collect", "kptools-env-analyze"])
        self.assertEqual(data["platforms"], ["claude", "opencode"])
        self.assertNotIn("supervisor", data)
        sample.unlink()

    def test_manifest_parser_maps_yaml_null_to_none(self):
        """The schema example writes `parent: null`; it must not become the
        string "null", which the validator would then treat as a skill id."""
        sample = REPO / ".test-tmp" / "skill.yaml"
        sample.parent.mkdir(exist_ok=True)
        sample.write_text("id: x\nparent: null\nvisibility: ~\npackage: \"pkg\"\n", encoding="utf-8")
        data = build_catalog.top_level_yaml(sample)
        self.assertIsNone(data["parent"])
        self.assertIsNone(data["visibility"])
        self.assertEqual(data["package"], "pkg")
        sample.unlink()

    def test_new_layout_skills_are_catalogued_from_their_own_manifest(self):
        """skills/domains, workflows and tools have no plugin.json to fall back
        on. The three skills moved to skills/tools/ carry package and platforms
        from their skill.yaml and keep shipping in the common package."""
        entries = {s["id"]: s for s in read("skills")["skills"]}
        for sid in ("kpbot-4plus1-architecture", "kpbot-excalidraw-diagrams", "kpbot-milestone-gantt"):
            self.assertEqual(entries[sid]["source"], f"skills/tools/{sid}/", sid)
            self.assertEqual(entries[sid]["package"], "common", sid)
            self.assertEqual(entries[sid]["platforms"], ["codex"], sid)

    def test_new_layout_skill_must_declare_package_and_platforms(self):
        """Nothing in the directory tree says which package or platforms a skill
        outside a package directory belongs to, so the generator stops instead
        of guessing."""
        import tempfile
        for manifest, message in (("id: demo-skill\nplatforms: [codex]\n", "must declare package"),
                                  ("id: demo-skill\npackage: common\n", "must declare platforms")):
            with tempfile.TemporaryDirectory(dir=REPO / ".test-tmp") as tmp:
                skill = Path(tmp) / "tools" / "demo-skill"
                skill.mkdir(parents=True)
                (skill / "SKILL.md").write_text("---\nname: demo-skill\ndescription: d\n---\n", encoding="utf-8")
                (skill / "skill.yaml").write_text(manifest, encoding="utf-8")
                previous = build_catalog.PLUGINS
                build_catalog.PLUGINS = Path(tmp)
                try:
                    with self.assertRaises(SystemExit) as caught:
                        build_catalog.build()
                    self.assertIn(message, str(caught.exception))
                finally:
                    build_catalog.PLUGINS = previous

    def test_generator_does_not_invent_visibility(self):
        """A skill without skill.yaml must not get a synthesized visibility;
        otherwise the validator cannot report the field as missing."""
        for skill in build_catalog.build()["skills"]["skills"]:
            src = REPO / skill["source"]
            if not (src / "skill.yaml").is_file():
                self.assertNotIn("visibility", skill, skill["id"])

    def test_validator_strict_passes(self):
        proc = subprocess.run([sys.executable, str(REPO / "tools" / "validate_catalog.py"), "--strict"],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("0 error(s), 0 warning(s)", proc.stdout)

    def test_validator_detects_hand_edited_catalog(self):
        """Editing catalog/skills.json by hand to add a governance field that
        skill.yaml does not declare must be reported (R6)."""
        import tools.validate_catalog as validator  # noqa: F401  (import check only)
        target = CATALOG / "skills.json"
        pkg_target = CATALOG / "packages.json"
        built = build_catalog.build()
        existed = target.is_file()
        pkg_existed = pkg_target.is_file()
        original = target.read_text(encoding="utf-8") if existed else build_catalog.dump(built["skills"])
        try:
            if not pkg_existed:
                with open(pkg_target, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(build_catalog.dump(built["packages"]))
            # pick a public skill whose skill.yaml does not declare parent,
            # so adding it to the catalog is hand-edit drift
            undeclared = next(s["id"] for s in json.loads(original)["skills"]
                             if "parent" not in build_catalog.top_level_yaml(REPO / s["source"] / "skill.yaml"))
            edited = original.replace(
                '"id": "' + undeclared + '",',
                '"id": "' + undeclared + '",\n      "parent": "kpbot-app-tuner",', 1)
            self.assertNotEqual(edited, original)
            with open(target, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(edited)
            proc = subprocess.run([sys.executable, str(REPO / "tools" / "validate_catalog.py"), "--strict"],
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 1)
            self.assertIn("[R6] " + undeclared + ": parent is set in catalog but not declared in skill.yaml", proc.stdout)
        finally:
            if existed:
                with open(target, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(original)
            else:
                target.unlink(missing_ok=True)
            if not pkg_existed:
                pkg_target.unlink(missing_ok=True)

    def test_r6_ignores_fallback_fields_but_compares_declared_ones(self):
        """package/platforms are derived from plugin.json when skill.yaml does
        not declare them, so that direction is not drift (R5 owns their
        validity). When skill.yaml declares them, a mismatch is drift."""
        proc = subprocess.run([sys.executable, str(REPO / "tools" / "validate_catalog.py")],
                              capture_output=True, text=True)
        # manifests that do not declare package fall back to plugin.json; that must not be R6
        self.assertNotIn("[R6]", proc.stdout)
        target = CATALOG / "skills.json"
        pkg_target = CATALOG / "packages.json"
        built = build_catalog.build()
        existed = target.is_file()
        pkg_existed = pkg_target.is_file()
        original = target.read_text(encoding="utf-8") if existed else build_catalog.dump(built["skills"])
        # pick a skill whose skill.yaml does declare package, so the edit below is real drift
        declarer = next(s for s in json.loads(original)["skills"]
                        if "package" in build_catalog.top_level_yaml(REPO / s["source"] / "skill.yaml"))
        other = "code-optimizer" if declarer["package"] != "code-optimizer" else "app-tuner"
        # replace this skill's own package value (a second key would be shadowed by json.loads)
        start = original.index('"id": "' + declarer["id"] + '",')
        stop = original.index('"platforms"', start)
        block = original[start:stop]
        self.assertIn('"package": "' + declarer["package"] + '"', block)
        try:
            if not pkg_existed:
                with open(pkg_target, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(build_catalog.dump(built["packages"]))
            edited = original[:start] + block.replace(
                '"package": "' + declarer["package"] + '"', '"package": "' + other + '"', 1) + original[stop:]
            self.assertNotEqual(edited, original, "fixture replacement did not match")
            with open(target, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(edited)
            proc = subprocess.run([sys.executable, str(REPO / "tools" / "validate_catalog.py")],
                                  capture_output=True, text=True)
            self.assertIn("[R6] " + declarer["id"], proc.stdout)
            # every skill now has a skill.yaml, so R6 compares field by field rather than
            # checking the package source prefix
            self.assertIn("package", proc.stdout)
        finally:
            if existed:
                with open(target, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(original)
            else:
                target.unlink(missing_ok=True)
            if not pkg_existed:
                pkg_target.unlink(missing_ok=True)

    def test_tools_package_import_and_validator_edge_cases(self):
        """tools.build_catalog works via package import without tools/ on sys.path;
        validate_catalog enforces comma-string requires (R6), package platforms (P1),
        and isolated repo= on check_tools_registry (R14)."""
        import contextlib
        import copy
        import io
        import tempfile
        from unittest import mock

        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import tools.build_catalog as bc; "
                "assert len(bc.domain_registries()) == 12; "
                "assert bc.tools_registry() is not None",
            ],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

        import tools.validate_catalog as validator

        self.assertEqual(validator.PLATFORM_IDS, set(build_catalog.PLATFORM_IDS))

        # 1. R6 catches comma-separated string `requires` drift in skill.yaml
        sample_skill = read("skills")["skills"][0]
        target_id = sample_skill["id"]
        target_manifest = REPO / sample_skill["source"] / "skill.yaml"
        real_top_level_yaml = validator.top_level_yaml

        def comma_requires(path):
            data = dict(real_top_level_yaml(path))
            if path == target_manifest:
                data["requires"] = "kpbot-app-tuner, kpbot-code-optimizer"
            return data

        buf_r6 = io.StringIO()
        with mock.patch.object(validator, "top_level_yaml", side_effect=comma_requires), contextlib.redirect_stdout(buf_r6):
            rc_r6 = validator.main(["--strict"])
        self.assertEqual(rc_r6, 1)
        self.assertIn(f"[R6] {target_id}: catalog requires differs from skill.yaml", buf_r6.getvalue())

        # 2. P1 catches unknown platform and non-iterable scalar inside package.platforms cleanly
        real_load = validator.load
        for bad_value in (["claude", "nonexistent-platform"], 5, []):
            def bad_pkg_platform(name, _val=bad_value):
                doc = copy.deepcopy(real_load(name))
                if name == "packages":
                    first_pkg = next(iter(doc["packages"]))
                    doc["packages"][first_pkg]["platforms"] = _val
                return doc

            buf_p1 = io.StringIO()
            with mock.patch.object(validator, "load", side_effect=bad_pkg_platform), contextlib.redirect_stdout(buf_p1):
                rc_p1 = validator.main(["--strict"])
            self.assertEqual(rc_p1, 1, repr(bad_value))
            self.assertIn("[P1]", buf_p1.getvalue(), repr(bad_value))
            self.assertIn("invalid package platforms", buf_p1.getvalue(), repr(bad_value))

        # 2b. Unhashable domain / package values in catalog/skills.json report clean [R5] errors without TypeError
        for field in ("domain", "package"):
            def bad_skill_field(name, _field=field):
                doc = copy.deepcopy(real_load(name))
                if name == "skills":
                    doc["skills"][0][_field] = []
                return doc

            buf_r5 = io.StringIO()
            with mock.patch.object(validator, "load", side_effect=bad_skill_field), contextlib.redirect_stdout(buf_r5):
                rc_r5 = validator.main(["--strict"])
            self.assertEqual(rc_r5, 1, field)
            self.assertIn("[R5]", buf_r5.getvalue(), field)

        # 3. check_tools_registry honours isolated repo= parameter without touching global REPO
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            tools_dir = tmp / "skills" / "tools"
            (tools_dir / "demo-tool").mkdir(parents=True)
            (tools_dir / "demo-tool" / "SKILL.md").write_text(
                "---\nname: demo-tool\ndescription: demo\n---\n", encoding="utf-8"
            )
            (tools_dir / "README.md").write_text("# Tools\n", encoding="utf-8")
            (tools_dir / "tools.yaml").write_text(
                "location: tools\nplugins:\n  kpbot-tools-demo:\n    title: Demo\n",
                encoding="utf-8",
            )
            pkg_manifest = tmp / "skills" / "packages" / "kpbot-tools-demo" / ".claude-plugin"
            pkg_manifest.mkdir(parents=True)
            (pkg_manifest / "plugin.json").write_text(json.dumps({"name": "kpbot-tools-demo"}), encoding="utf-8")
            rep = validator.Report()
            validator.check_tools_registry(
                rep,
                [{"id": "demo-tool", "source": "skills/tools/demo-tool/", "package": "kpbot-tools-demo", "domain": "tools"}],
                {"kpbot-tools-demo": {"source": "skills/packages/kpbot-tools-demo/", "platforms": ["claude"]}},
                repo=tmp,
            )
            self.assertEqual(rep.errors, [])

    def test_materialized_catalog_rejects_new_skill_until_rebuilt(self):
        """In a source checkout with materialized catalog/*.json, adding a new
        skill without rebuilding must fail closed as stale rather than silently
        omitting the new skill."""
        import shutil
        import tempfile

        if str(REPO / "tools") not in sys.path:
            sys.path.insert(0, str(REPO / "tools"))
        import catalog_select

        with tempfile.TemporaryDirectory() as tmp_str:
            tmp = Path(tmp_str)
            (tmp / "tools").mkdir()
            shutil.copy2(REPO / "tools" / "build_catalog.py", tmp / "tools" / "build_catalog.py")
            shutil.copy2(REPO / "tools" / "catalog_select.py", tmp / "tools" / "catalog_select.py")
            (tmp / "skills/demo/.claude-plugin").mkdir(parents=True)
            (tmp / "skills/demo/.claude-plugin/plugin.json").write_text(
                json.dumps({"name": "demo", "platforms": ["claude"]}),
                encoding="utf-8",
            )
            (tmp / "skills/demo/skills/alpha").mkdir(parents=True)
            (tmp / "skills/demo/skills/alpha/SKILL.md").write_text(
                "---\nname: alpha\ndescription: alpha skill\n---\n",
                encoding="utf-8",
            )

            built = subprocess.run(
                [sys.executable, str(tmp / "tools" / "build_catalog.py")],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(built.returncode, 0, built.stderr or built.stdout)
            self.assertEqual([r[0] for r in catalog_select.load("claude", tmp)], ["alpha"])

            # Add a new skill without rebuilding the materialized catalog -> must fail closed.
            (tmp / "skills/demo/skills/beta").mkdir(parents=True)
            (tmp / "skills/demo/skills/beta/SKILL.md").write_text(
                "---\nname: beta\ndescription: beta skill\n---\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "stale"):
                catalog_select.load("claude", tmp)

            # Rebuilding restores consistency and exposes both skills.
            rebuilt = subprocess.run(
                [sys.executable, str(tmp / "tools" / "build_catalog.py")],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(rebuilt.returncode, 0, rebuilt.stderr or rebuilt.stdout)
            self.assertEqual([r[0] for r in catalog_select.load("claude", tmp)], ["alpha", "beta"])

            # Removing materialized catalog/*.json returns to clean-checkout in-memory derivation.
            (tmp / "catalog/skills.json").unlink()
            (tmp / "catalog/packages.json").unlink()
            self.assertEqual([r[0] for r in catalog_select.load("claude", tmp)], ["alpha", "beta"])
            self.assertFalse((tmp / "catalog/skills.json").exists())


if __name__ == "__main__":
    unittest.main()
