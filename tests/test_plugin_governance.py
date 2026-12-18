"""Tests for R15 token-budget warnings and tools/plugin_governance.py."""

import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(REPO / "tools"))

import plugin_governance  # noqa: E402
import validate_catalog  # noqa: E402


class TokenBudgetRuleTests(unittest.TestCase):
    def test_real_catalog_stays_within_budget_with_zero_r15_warnings(self):
        skills = json.loads((REPO / "catalog" / "skills.json").read_text(encoding="utf-8"))["skills"]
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
        report = plugin_governance.analyze_affected(["tools/catalog_select.py"], REPO)
        self.assertTrue(report["global_infrastructure_changed"])
        self.assertGreater(len(report["case_directories"]), 10)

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


if __name__ == "__main__":
    unittest.main()
