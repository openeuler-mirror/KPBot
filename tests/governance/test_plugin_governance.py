"""Tests for R15 token-budget warnings and tools/plugin_governance.py."""

import io
import json
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "tools") not in sys.path:
    sys.path.insert(0, str(REPO / "tools"))

import catalog_select  # noqa: E402
import plugin_governance  # noqa: E402
import validate_catalog  # noqa: E402


class TokenBudgetRuleTests(unittest.TestCase):
    def test_real_catalog_stays_within_budget_with_zero_r15_warnings(self):
        skills = catalog_select.read_catalog(REPO, use_cache=True)[0]
        rep = validate_catalog.Report()
        validate_catalog.check_plugin_token_budgets(rep, skills, REPO)
        self.assertEqual(rep.errors, [])
        self.assertEqual(rep.warnings, [])

    def test_oversized_plugin_emits_isolated_r15_warnings_and_honours_size_exception(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            dom_dir = tmp / "skills" / "domains" / "database-storage"
            skill_dir = dom_dir / "mysql" / "huge-skill"
            skill_dir.mkdir(parents=True)
            (dom_dir / "domain.yaml").write_text(
                "domain: database-storage\nsubdomains:\n  mysql:\n    plugin: kpbot-db-mysql\n",
                encoding="utf-8",
            )
            huge_desc = "x" * (validate_catalog.PLUGIN_BUDGET_CHARS + 500)
            (skill_dir / "SKILL.md").write_text(f"---\nname: huge-skill\ndescription: {huge_desc}\n---\n", encoding="utf-8")
            fake_skills = [{
                "id": "huge-skill",
                "source": "skills/domains/database-storage/mysql/huge-skill/",
                "package": "kpbot-db-mysql",
                "domain": "database-storage",
                "subdomain": "mysql",
                "visibility": "public",
            }]
            rep = validate_catalog.Report()
            validate_catalog.check_plugin_token_budgets(rep, fake_skills, tmp)
            self.assertEqual(rep.errors, [])
            # Must stay isolated to tmp registries (exactly 2 warnings: over-budget + 1-skill subdomain)
            self.assertEqual(len(rep.warnings), 2, rep.warnings)
            self.assertTrue(any(w.startswith("[R15] kpbot-db-mysql") and "4k-token budget" in w for w in rep.warnings),
                            rep.warnings)
            self.assertTrue(any("holds 1 skill(s)" in w for w in rep.warnings), rep.warnings)

            # Documenting size_exception suppresses R15 warnings
            (dom_dir / "domain.yaml").write_text(
                "domain: database-storage\nsubdomains:\n  mysql:\n    plugin: kpbot-db-mysql\n    size_exception: justified\n",
                encoding="utf-8",
            )
            rep_exc = validate_catalog.Report()
            validate_catalog.check_plugin_token_budgets(rep_exc, fake_skills, tmp)
            self.assertEqual(rep_exc.warnings, [])
        finally:
            shutil.rmtree(tmp)


class PluginGovernanceToolTests(unittest.TestCase):
    def test_budget_report_and_strict_budget_cli(self):
        rows = plugin_governance.budget_rows(REPO)
        by_name = {r[0]: r for r in rows}
        self.assertIn("kpbot-db-mysql", by_name)
        self.assertIn("kpbot-db-redis", by_name)
        self.assertIn("kpbot-tools-ebpf", by_name)
        self.assertTrue(all(not r[5] for r in rows), rows)
        # kpbot-db-redis requires kpbot-tools-profiling + kpbot-tools-async, so its closure > own skill count,
        # yet remains lightweight (no core monolith pulled into closure).
        redis_row = by_name["kpbot-db-redis"]
        self.assertGreater(redis_row[6], redis_row[2])
        self.assertLess(redis_row[7], 6000)
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(plugin_governance.main(["--budget", "--strict-budget", "--json"], repo=REPO), 0)
        parsed = json.loads(buf.getvalue())
        self.assertTrue(any(item["plugin"] == "kpbot-db-redis" and item["closure_public_skills"] > item["public_skills"]
                            for item in parsed))

        # Over-budget fixture returns exit code 1 under --strict-budget and 0 without it
        tmp = Path(tempfile.mkdtemp())
        try:
            (tmp / "catalog").mkdir()
            (tmp / "catalog" / "skills.json").write_text(
                json.dumps({"skills": [{
                    "id": "huge-tool",
                    "source": "skills/tools/huge-tool/",
                    "package": "kpbot-tools-huge",
                    "visibility": "public",
                }]}),
                encoding="utf-8",
            )
            (tmp / "catalog" / "packages.json").write_text(json.dumps({"packages": {}}), encoding="utf-8")
            tdir = tmp / "skills" / "tools" / "huge-tool"
            tdir.mkdir(parents=True)
            (tdir / "SKILL.md").write_text(
                f"---\nname: huge-tool\ndescription: {'y' * (validate_catalog.PLUGIN_BUDGET_CHARS + 100)}\n---\n",
                encoding="utf-8",
            )
            (tmp / "skills" / "tools" / "tools.yaml").write_text(
                "location: tools\nplugins:\n  kpbot-tools-huge:\n    title: Huge\n",
                encoding="utf-8",
            )
            with redirect_stdout(io.StringIO()):
                self.assertEqual(plugin_governance.main(["--budget"], repo=tmp), 0)
                self.assertEqual(plugin_governance.main(["--budget", "--strict-budget"], repo=tmp), 1)
        finally:
            shutil.rmtree(tmp)

    def test_affected_analysis_maps_skill_subdomain_and_leading_dot_files(self):
        report = plugin_governance.analyze_affected(
            ["skills/domains/database-storage/rocksdb/rocksdb-perf-diagnostics/SKILL.md"],
            REPO,
        )
        self.assertFalse(report["global_infrastructure_changed"])
        self.assertEqual(report["affected_plugins"], ["kpbot-db-rocksdb"])
        self.assertEqual(report["affected_skills"], ["rocksdb-perf-diagnostics"])
        self.assertIn(
            "skills/domains/database-storage/rocksdb/rocksdb-perf-diagnostics/cases",
            report["case_directories"],
        )

        # Subdomain-level DOMAIN.md and ./-prefixed .claude-plugin/plugin.json expand all cases/ in that subdomain
        for sub_path in (
            "skills/domains/database-storage/rocksdb/DOMAIN.md",
            "./skills/domains/database-storage/rocksdb/.claude-plugin/plugin.json",
        ):
            sub_report = plugin_governance.analyze_affected([sub_path], REPO)
            self.assertEqual(sub_report["affected_plugins"], ["kpbot-db-rocksdb"], sub_path)
            self.assertIn(
                "skills/domains/database-storage/rocksdb/rocksdb-perf-diagnostics/cases",
                sub_report["case_directories"],
                sub_path,
            )

        # Leading-dot hidden paths like .gitcode/CODEOWNERS are not corrupted by ./ stripping
        dot_report = plugin_governance.analyze_affected(["./.gitcode/CODEOWNERS"], REPO)
        self.assertFalse(dot_report["global_infrastructure_changed"])
        self.assertEqual(dot_report["affected_plugins"], [])
        self.assertEqual(dot_report["dependent_plugins"], [])

    def test_reverse_dependents_reported_for_shared_tool_plugin_changes(self):
        tool_file = "skills/tools/arm-spe-analysis/SKILL.md"
        direct_only = plugin_governance.analyze_affected([tool_file], REPO, include_dependents=False)
        self.assertEqual(direct_only["affected_plugins"], ["kpbot-tools-profiling"])
        self.assertIn("kpbot-db-redis", direct_only["dependent_plugins"])
        self.assertIn("kpbot-database-storage", direct_only["dependent_plugins"])
        self.assertIn("kpbot-tools", direct_only["dependent_plugins"])

        # With include_dependents=True, non-bundle consumer plugins' cases/ are expanded too
        tmp = Path(tempfile.mkdtemp())
        try:
            (tmp / "catalog").mkdir()
            (tmp / "catalog" / "skills.json").write_text(json.dumps({"skills": [
                {"id": "base-tool", "source": "skills/tools/base-tool/", "package": "pkg-tool"},
                {"id": "consumer-skill", "source": "skills/domains/d/sub/consumer-skill/", "package": "pkg-consumer"},
            ]}), encoding="utf-8")
            (tmp / "catalog" / "packages.json").write_text(json.dumps({"packages": {
                "pkg-tool": {"source": "skills/packages/pkg-tool/"},
                "pkg-consumer": {"source": "skills/domains/d/sub/", "dependencies": ["pkg-tool"]},
                "pkg-bundle": {"kind": "bundle", "source": "skills/domains/d/", "dependencies": ["pkg-consumer"]},
            }}), encoding="utf-8")
            (tmp / "skills/domains/d/sub/consumer-skill/cases").mkdir(parents=True)
            no_dep = plugin_governance.analyze_affected(["skills/tools/base-tool/SKILL.md"], tmp, include_dependents=False)
            self.assertEqual(no_dep["dependent_plugins"], ["pkg-bundle", "pkg-consumer"])
            self.assertEqual(no_dep["case_directories"], [])
            with_dep = plugin_governance.analyze_affected(["skills/tools/base-tool/SKILL.md"], tmp, include_dependents=True)
            self.assertEqual(with_dep["case_directories"], ["skills/domains/d/sub/consumer-skill/cases"])
        finally:
            shutil.rmtree(tmp)

    def test_global_infra_change_flags_global_infrastructure(self):
        for path in ("tools/catalog_select.py", "bin/kpbot", "skills/shared/core/print_logo.sh"):
            report = plugin_governance.analyze_affected([path], REPO)
            self.assertTrue(report["global_infrastructure_changed"], path)
            self.assertGreater(len(report["case_directories"]), 10, path)

    def test_codeowners_renders_populated_owners_from_fixture_registries(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            (tmp / "catalog").mkdir()
            (tmp / "catalog" / "skills.json").write_text(
                json.dumps({"skills": [{"id": "t1", "source": "skills/tools/t1/", "package": "kpbot-tools-demo"}]}),
                encoding="utf-8",
            )
            (tmp / "catalog" / "packages.json").write_text(json.dumps({"packages": {}}), encoding="utf-8")
            dom = tmp / "skills" / "domains" / "database-storage"
            dom.mkdir(parents=True)
            (dom / "domain.yaml").write_text(
                "domain: database-storage\nowners: [alice]\nsubdomains:\n  mysql:\n    plugin: kpbot-db-mysql\n    owners: [bob]\n",
                encoding="utf-8",
            )
            tools = tmp / "skills" / "tools"
            tools.mkdir(parents=True)
            (tools / "tools.yaml").write_text(
                "location: tools\nplugins:\n  kpbot-tools-demo:\n    owners: [carol]\n",
                encoding="utf-8",
            )
            rendered = plugin_governance.render_codeowners(tmp)
            self.assertIn("/skills/domains/database-storage/ @alice", rendered)
            self.assertIn("/skills/domains/database-storage/mysql/ @bob", rendered)
            self.assertIn("/skills/packages/kpbot-tools-demo/ @carol", rendered)
            self.assertIn("/skills/tools/t1/ @carol", rendered)

            out_file = tmp / ".gitcode" / "CODEOWNERS"
            with redirect_stdout(io.StringIO()):
                self.assertEqual(plugin_governance.main(["--codeowners", "--output", str(out_file)], repo=tmp), 0)
            self.assertEqual(out_file.read_text(encoding="utf-8"), rendered)
        finally:
            shutil.rmtree(tmp)

    def test_core_and_public_packages_included_in_budgets_and_r12_closure(self):
        skills, packages = plugin_governance.load_catalog(REPO)
        rows = plugin_governance.budget_rows(REPO)
        by_name = {r[0]: r for r in rows}
        non_bundle_pkgs = {name for name, pkg in packages.items() if (pkg or {}).get("kind") != "bundle"}
        self.assertEqual(set(by_name), non_bundle_pkgs)
        for core_pkg in ("code-optimizer", "app-tuner", "common"):
            self.assertIn(core_pkg, by_name)
            self.assertEqual(by_name[core_pkg][1], "core")
            self.assertLessEqual(by_name[core_pkg][3], validate_catalog.PLUGIN_BUDGET_CHARS, core_pkg)
            self.assertFalse(by_name[core_pkg][5], core_pkg)
        self.assertEqual(by_name["openwiki-sync"][1], "public")

        # Full-repo R12 passes with zero errors across all packages
        rep = validate_catalog.Report()
        validate_catalog.check_cross_plugin_references(rep, skills, packages, REPO)
        self.assertEqual(rep.errors, [])

        # Fixture test: core package R15 warning + plugin.json size_exception + R12 closure vs outside-closure check
        tmp = Path(tempfile.mkdtemp())
        try:
            (tmp / "catalog").mkdir()
            core_skill = tmp / "skills" / "workflows" / "core-entry"
            dep_skill = tmp / "skills" / "domains" / "d" / "sub1" / "dep-skill"
            ext_skill = tmp / "skills" / "domains" / "d" / "sub2" / "ext-skill"
            for d in (core_skill, dep_skill, ext_skill):
                d.mkdir(parents=True)
            (tmp / "skills" / "domains" / "d" / "domain.yaml").write_text(
                "domain: d\nsubdomains:\n  sub1:\n    plugin: pkg-dep\n    size_exception: ok\n"
                "  sub2:\n    plugin: pkg-ext\n    size_exception: ok\n",
                encoding="utf-8",
            )
            huge_desc = "z" * (validate_catalog.PLUGIN_BUDGET_CHARS + 200)
            (core_skill / "SKILL.md").write_text(
                f"---\nname: core-entry\ndescription: {huge_desc}\n---\nCalls `dep-skill` and `ext-skill`.\n",
                encoding="utf-8",
            )
            (dep_skill / "SKILL.md").write_text("---\nname: dep-skill\ndescription: dep\n---\n", encoding="utf-8")
            (ext_skill / "SKILL.md").write_text("---\nname: ext-skill\ndescription: ext\n---\n", encoding="utf-8")
            fake_skills = [
                {"id": "core-entry", "source": "skills/workflows/core-entry/", "package": "code-optimizer", "visibility": "public"},
                {"id": "dep-skill", "source": "skills/domains/d/sub1/dep-skill/", "package": "pkg-dep", "domain": "d", "subdomain": "sub1", "visibility": "public"},
                {"id": "ext-skill", "source": "skills/domains/d/sub2/ext-skill/", "package": "pkg-ext", "domain": "d", "subdomain": "sub2", "visibility": "public"},
            ]
            fake_pkgs = {
                "code-optimizer": {"source": "skills/packages/code-optimizer/", "dependencies": ["pkg-dep"]},
                "pkg-dep": {"source": "skills/domains/d/sub1/"},
                "pkg-ext": {"source": "skills/domains/d/sub2/"},
            }
            (tmp / "catalog" / "skills.json").write_text(json.dumps({"skills": fake_skills}), encoding="utf-8")
            (tmp / "catalog" / "packages.json").write_text(json.dumps({"packages": fake_pkgs}), encoding="utf-8")

            # R12 allows dep-skill (via code-optimizer dependency closure) but flags ext-skill
            r12_rep = validate_catalog.Report()
            validate_catalog.check_cross_plugin_references(r12_rep, fake_skills, fake_pkgs, tmp)
            self.assertEqual(len(r12_rep.errors), 1, r12_rep.errors)
            self.assertIn("core-entry: names ext-skill (plugin pkg-ext)", r12_rep.errors[0])

            # Internal child inside a split domain that ships in core package also honours core package closure
            child_skill = tmp / "skills" / "domains" / "d" / "sub2" / "internal-child"
            child_skill.mkdir(parents=True)
            (tmp / "skills" / "domains" / "d" / "DOMAIN.md").write_text("# d\n", encoding="utf-8")
            for sname, pname in (("sub1", "pkg-dep"), ("sub2", "pkg-ext")):
                (tmp / "skills" / "domains" / "d" / sname / "DOMAIN.md").write_text(f"# {sname}\n", encoding="utf-8")
                cdir = tmp / "skills" / "domains" / "d" / sname / ".claude-plugin"
                cdir.mkdir(parents=True, exist_ok=True)
                (cdir / "plugin.json").write_text(f'{{"name": "{pname}"}}\n', encoding="utf-8")
            (child_skill / "SKILL.md").write_text(
                "---\nname: internal-child\ndescription: child\n---\nUses `dep-skill` from parent package closure.\n",
                encoding="utf-8",
            )
            split_skills = fake_skills + [{
                "id": "internal-child",
                "source": "skills/domains/d/sub2/internal-child/",
                "package": "code-optimizer",
                "domain": "d",
                "subdomain": "sub2",
                "visibility": "internal",
                "parent": "core-entry",
            }]
            split_rep = validate_catalog.Report()
            validate_catalog.check_split_domains(split_rep, split_skills, fake_pkgs, tmp)
            self.assertEqual(split_rep.errors, [])

            # R15 warns on oversized code-optimizer, and plugin.json size_exception cannot self-exempt a core package
            r15_rep = validate_catalog.Report()
            validate_catalog.check_plugin_token_budgets(r15_rep, fake_skills, tmp, packages=fake_pkgs)
            self.assertEqual(len(r15_rep.warnings), 1, r15_rep.warnings)
            self.assertIn("[R15] code-optimizer", r15_rep.warnings[0])

            core_manifest = tmp / "skills" / "packages" / "code-optimizer" / ".claude-plugin"
            core_manifest.mkdir(parents=True)
            (core_manifest / "plugin.json").write_text(
                json.dumps({"name": "code-optimizer", "size_exception": True}), encoding="utf-8"
            )
            r15_no_backdoor = validate_catalog.Report()
            validate_catalog.check_plugin_token_budgets(r15_no_backdoor, fake_skills, tmp, packages=fake_pkgs)
            self.assertEqual(len(r15_no_backdoor.warnings), 1, r15_no_backdoor.warnings)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(plugin_governance.main(["--budget", "--strict-budget"], repo=tmp), 1)

            # Real catalog --budget surfaces EXC>4k for centralized domain.yaml exemption (cubesandbox)
            out_buf = io.StringIO()
            with redirect_stdout(out_buf):
                self.assertEqual(plugin_governance.main(["--budget", "--strict-budget"], repo=REPO), 0)
            self.assertIn(
                "kpbot-agentic-cubesandbox\tagentic-infra/cubesandbox\t40\t7352\t4901\t40\t4901\tEXC>4k",
                out_buf.getvalue(),
            )
            json_buf = io.StringIO()
            with redirect_stdout(json_buf):
                self.assertEqual(plugin_governance.main(["--budget", "--json"], repo=REPO), 0)
            cube_json = next(item for item in json.loads(json_buf.getvalue()) if item["plugin"] == "kpbot-agentic-cubesandbox")
            self.assertEqual(cube_json["status"], "EXC>4k")
            self.assertTrue(bool(cube_json["size_exception"]))
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
