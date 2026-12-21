"""Plugin selection and dependency resolution (docs/governance/repo-structure.md section 1.2).

Pins the mechanism that lets a split domain ship as several plugins:

- tools/catalog_select.py resolves --plugins through the generated
  "dependencies" of catalog/packages.json (bundles included) and keeps the
  historical install-everything behaviour when no plugin is named;
- tools/build_catalog.py derives plugin dependencies from skill.yaml
  `requires` only (never from `suggests`);
- tools/validate_catalog.py rejects dependency cycles and undefined plugins;
- install.sh and the Codex installer pass --plugins through.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import build_catalog  # noqa: E402
import catalog_select  # noqa: E402
import validate_catalog  # noqa: E402


def fake_repo(root, skills, packages):
    """Write a minimal repo (catalog + SKILL.md per skill) under root."""
    (root / "catalog").mkdir(parents=True)
    for s in skills:
        src = root / s["source"]
        src.mkdir(parents=True, exist_ok=True)
        (src / "SKILL.md").write_text(f"---\nname: {s['id']}\ndescription: x\n---\n", encoding="utf-8")
    (root / "catalog" / "skills.json").write_text(json.dumps({"skills": skills}), encoding="utf-8")
    (root / "catalog" / "packages.json").write_text(json.dumps({"packages": packages}), encoding="utf-8")


def pkg(platforms=("claude", "codex"), deps=(), kind=None, source="P/"):
    out = {"source": source, "platforms": list(platforms), "skills": {"include": [], "exclude": {}}}
    if deps:
        out["dependencies"] = list(deps)
    if kind:
        out["kind"] = kind
    return out


def skill(sid, package, platforms=("claude", "codex"), requires=()):
    return {"id": sid, "source": f"P/{package}/{sid}/", "package": package,
            "platforms": list(platforms), "requires": list(requires)}


class ResolvePlugins(unittest.TestCase):
    PACKAGES = {
        "core": pkg(),
        "tools": pkg(),
        "db-a": pkg(deps=["tools"]),
        "db-b": pkg(),
        "bundle": pkg(kind="bundle", deps=["db-a", "db-b"]),
    }

    def test_closure_follows_dependencies_transitively(self):
        self.assertEqual(catalog_select.resolve_plugins(self.PACKAGES, ["db-a"]), {"db-a", "tools"})

    def test_bundle_expands_to_its_members_and_their_dependencies(self):
        self.assertEqual(catalog_select.resolve_plugins(self.PACKAGES, ["bundle"]),
                         {"bundle", "db-a", "db-b", "tools"})

    def test_unknown_plugin_is_an_error_not_an_empty_set(self):
        with self.assertRaises(catalog_select.UnknownPluginError):
            catalog_select.resolve_plugins(self.PACKAGES, ["db-a", "typo"])
        with self.assertRaises(catalog_select.UnknownPluginError):
            catalog_select.resolve_plugins(self.PACKAGES, [" "])

    def test_cycle_terminates(self):
        packages = {"a": pkg(deps=["b"]), "b": pkg(deps=["a"])}
        self.assertEqual(catalog_select.resolve_plugins(packages, ["a"]), {"a", "b"})

    def test_comma_lists_and_repeats_are_merged(self):
        self.assertEqual(catalog_select.split_plugin_args(["a,b", "c", " ,d"]), ["a", "b", "c", "d"])


class LoadWithPlugins(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        skills = [skill("core-x", "core"), skill("tool-y", "tools"), skill("a-1", "db-a", requires=["tool-y"]),
                  skill("b-1", "db-b", platforms=("claude",))]
        packages = dict(ResolvePlugins.PACKAGES)
        fake_repo(self.tmp, skills, packages)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def ids(self, tool, plugins=None):
        return [row[0] for row in catalog_select.load(tool, self.tmp, plugins)]

    def test_no_plugins_selects_every_package(self):
        self.assertEqual(self.ids("claude"), ["a-1", "b-1", "core-x", "tool-y"])

    def test_plugins_select_the_closure_only(self):
        self.assertEqual(self.ids("claude", ["db-a"]), ["a-1", "tool-y"])
        self.assertEqual(self.ids("claude", ["bundle"]), ["a-1", "b-1", "tool-y"])

    def test_platform_rules_still_apply_inside_the_closure(self):
        self.assertEqual(self.ids("codex", ["bundle"]), ["a-1", "tool-y"])

    def test_cli_exit_codes(self):
        script = REPO / "tools" / "catalog_select.py"
        env = dict(os.environ)
        # run the selector against the fake repo by copying it next to the catalog
        (self.tmp / "tools").mkdir()
        shutil.copy2(script, self.tmp / "tools" / "catalog_select.py")
        run = lambda *a: subprocess.run([sys.executable, str(self.tmp / "tools" / "catalog_select.py"), *a],
                                        capture_output=True, text=True, env=env)
        ok = run("claude", "--plugins", "db-a")
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual([line.split("\t")[0] for line in ok.stdout.splitlines()], ["a-1", "tool-y"])
        self.assertEqual(run("claude", "--plugins=typo").returncode, 2)
        self.assertEqual(run("claude", "--plugins").returncode, 2)
        listed = run("claude", "--list-plugins")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        rows = {line.split("\t")[0]: line.split("\t") for line in listed.stdout.splitlines()}
        self.assertEqual(rows["bundle"][1:], ["bundle", "0", "db-a,db-b"])
        self.assertEqual(rows["db-a"][1:], ["plugin", "1", "tools"])


class DerivedDependencies(unittest.TestCase):
    def test_requires_across_packages_become_plugin_dependencies(self):
        skills = [
            {"id": "a-1", "package": "db-a", "requires": ["tool-y", "a-2"], "suggests": ["core-x"]},
            {"id": "a-2", "package": "db-a", "requires": []},
            {"id": "tool-y", "package": "tools", "requires": []},
            {"id": "core-x", "package": "core", "requires": []},
        ]
        packages = {"db-a": {}, "tools": {}, "core": {}}
        build_catalog.add_plugin_dependencies(skills, packages)
        # same-package requires and suggests never create a plugin dependency
        self.assertEqual(packages["db-a"], {"dependencies": ["tools"]})
        self.assertEqual(packages["tools"], {})
        self.assertEqual(packages["core"], {})

    def test_declared_plugin_dependencies_are_merged(self):
        skills = [{"id": "a-1", "package": "db-a", "requires": ["tool-y"]},
                  {"id": "tool-y", "package": "tools", "requires": []}]
        packages = {"db-a": {"dependencies": ["shared"]}, "tools": {}, "shared": {}}
        build_catalog.add_plugin_dependencies(skills, packages)
        self.assertEqual(packages["db-a"], {"dependencies": ["shared", "tools"]})

    def test_list_fields_accept_all_manifest_spellings(self):
        self.assertEqual(build_catalog.as_list(["a", None, "b"]), ["a", "b"])
        self.assertEqual(build_catalog.as_list("a, b,"), ["a", "b"])
        self.assertEqual(build_catalog.as_list(None), [])


class DependencyGraphRule(unittest.TestCase):
    def errors(self, packages):
        rep = validate_catalog.Report()
        validate_catalog.check_plugin_dependencies(rep, packages)
        return rep.errors

    def test_acyclic_graph_passes(self):
        self.assertEqual(self.errors({"a": {"dependencies": ["b"]}, "b": {}}), [])

    def test_cycle_and_undefined_plugin_are_errors(self):
        errors = self.errors({"a": {"dependencies": ["b"]}, "b": {"dependencies": ["a", "ghost"]}})
        self.assertTrue(any("cycle" in e and e.startswith("[R13]") for e in errors), errors)
        self.assertTrue(any("ghost" in e for e in errors), errors)


class RealCatalog(unittest.TestCase):
    def test_default_selection_is_unchanged_by_the_plugin_option(self):
        for tool in ("claude", "opencode", "codex", "dsh", "trae", "workbuddy"):
            everything = catalog_select.load(tool)
            names = sorted({row[3] for row in everything})
            if not names:
                continue
            self.assertEqual(catalog_select.load(tool, plugins=names), everything, tool)

    def test_generated_dependencies_are_acyclic(self):
        packages = json.loads((REPO / "catalog" / "packages.json").read_text(encoding="utf-8"))["packages"]
        rep = validate_catalog.Report()
        validate_catalog.check_plugin_dependencies(rep, packages)
        self.assertEqual(rep.errors, [])

    def test_generated_domain_docs_are_up_to_date(self):
        import build_domain_docs
        outputs, problems = build_domain_docs.render()
        self.assertEqual(problems, [])
        stale = [p.relative_to(REPO).as_posix() for p, text in outputs.items()
                 if not p.is_file() or p.read_text(encoding="utf-8") != text]
        self.assertEqual(stale, [], "rerun tools/build_domain_docs.py")


@unittest.skipIf(shutil.which("bash") is None, "bash not available")
class InstallerPassThrough(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_install(self, *args):
        env = dict(os.environ, HOME=str(self.tmp / "home"))
        return subprocess.run(["bash", str(REPO / "install.sh"), *args], capture_output=True, text=True, env=env,
                              cwd=str(self.tmp))

    def test_claude_install_is_limited_to_the_named_plugin(self):
        proc = self.run_install("project", "claude", str(self.tmp / "proj"), "--plugins", "memoryhub")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        installed = sorted(p.name for p in (self.tmp / "proj" / ".claude" / "skills").iterdir())
        self.assertEqual(installed, ["memoryhub"])

    def test_unknown_plugin_stops_before_touching_the_target(self):
        proc = self.run_install("project", "claude", str(self.tmp / "proj"), "--plugins=nope")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("unknown plugin", proc.stdout + proc.stderr)
        self.assertFalse((self.tmp / "proj" / ".claude").exists())

    def test_empty_plugins_value_is_an_error_not_a_full_install(self):
        for flag in (["--plugins="], ["--plugins", ""], ["--plugins= , "]):
            proc = self.run_install("project", "claude", str(self.tmp / "proj"), *flag)
            self.assertNotEqual(proc.returncode, 0, flag)
            self.assertIn("--plugins", proc.stderr, flag)
            self.assertFalse((self.tmp / "proj" / ".claude").exists(), flag)

    def test_list_plugins_prints_the_selector_table(self):
        proc = self.run_install("--list-plugins")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("app-tuner\tplugin\t", proc.stdout)

    def test_dsh_install_is_limited_to_the_named_plugin_closure(self):
        if shutil.which("node") is None or not (REPO / "node_modules" / "yaml").exists():
            self.skipTest("node + yaml dependency not available")
        listed = self.run_install("project", "dsh", "--list-plugins")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertIn("kpbot-pr-maintainer\tplugin\t1\t", listed.stdout)
        proc = self.run_install("project", "dsh", str(self.tmp / "proj"), "--plugins", "kpbot-pr-maintainer")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        installed = sorted(p.name for p in (self.tmp / "proj" / ".dsh" / "skills").iterdir())
        self.assertEqual(installed, ["kpbot-pr-maintainer"])
        bad = self.run_install("project", "dsh", str(self.tmp / "proj2"), "--plugins=nope")
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("unknown plugin", bad.stdout + bad.stderr)
        self.assertFalse((self.tmp / "proj2" / ".dsh").exists())

    def test_codex_install_is_limited_to_the_named_plugin(self):
        proc = self.run_install("project", "codex", str(self.tmp / "proj"), "--plugins", "openwiki-sync")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        installed = sorted(p.name for p in (self.tmp / "proj" / ".agents" / "skills").iterdir())
        self.assertEqual(installed, ["openwiki-sync"])


if __name__ == "__main__":
    unittest.main()
