"""Tests for R15 token-budget warnings and tools/plugin_governance.py."""

import json
import shutil
import tempfile
import unittest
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

    def test_oversized_plugin_emits_advisory_r15_warning_never_error(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            skill_dir = tmp / "Plugins" / "domains" / "database-storage" / "mysql" / "huge-skill"
            skill_dir.mkdir(parents=True)
            huge_desc = "x" * (validate_catalog.PLUGIN_BUDGET_CHARS + 500)
            (skill_dir / "SKILL.md").write_text(f"---\nname: huge-skill\ndescription: {huge_desc}\n---\n", encoding="utf-8")
            fake_skills = [{
                "id": "huge-skill",
                "source": "Plugins/domains/database-storage/mysql/huge-skill/",
                "package": "kpbot-db-mysql",
                "domain": "database-storage",
                "subdomain": "mysql",
                "visibility": "public",
            }]
            rep = validate_catalog.Report()
            validate_catalog.check_plugin_token_budgets(rep, fake_skills, tmp)
            self.assertEqual(rep.errors, [])
            self.assertTrue(any(w.startswith("[R15] kpbot-db-mysql") and "4k-token budget" in w for w in rep.warnings),
                            rep.warnings)
            # Single-skill subdomain without size_exception also triggers R15 advisory warning
            self.assertTrue(any("holds 1 skill(s)" in w for w in rep.warnings), rep.warnings)
        finally:
            shutil.rmtree(tmp)


class PluginGovernanceToolTests(unittest.TestCase):
    def test_budget_report_covers_all_split_and_tool_plugins(self):
        rows = plugin_governance.budget_rows(REPO)
        by_name = {r[0]: r for r in rows}
        self.assertIn("kpbot-db-mysql", by_name)
        self.assertIn("kpbot-tools-ebpf", by_name)
        self.assertTrue(all(not r[5] for r in rows), rows)

    def test_affected_analysis_maps_subdomain_and_tool_files_to_plugins_and_cases(self):
        report = plugin_governance.analyze_affected(
            ["Plugins/domains/database-storage/rocksdb/rocksdb-perf-diagnostics/SKILL.md"],
            REPO,
        )
        self.assertFalse(report["global_infrastructure_changed"])
        self.assertEqual(report["affected_plugins"], ["kpbot-db-rocksdb"])
        self.assertEqual(report["affected_skills"], ["rocksdb-perf-diagnostics"])
        self.assertIn(
            "Plugins/domains/database-storage/rocksdb/rocksdb-perf-diagnostics/cases",
            report["case_directories"],
        )

    def test_global_infra_change_flags_global_infrastructure(self):
        report = plugin_governance.analyze_affected(["tools/catalog_select.py"], REPO)
        self.assertTrue(report["global_infrastructure_changed"])
        self.assertGreater(len(report["case_directories"]), 10)

    def test_codeowners_renders_populated_owners_from_fixture_registries(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            (tmp / "catalog").mkdir()
            (tmp / "catalog" / "skills.json").write_text(
                json.dumps({"skills": [{"id": "t1", "source": "Plugins/tools/t1/", "package": "kpbot-tools-demo"}]}),
                encoding="utf-8",
            )
            (tmp / "catalog" / "packages.json").write_text(json.dumps({"packages": {}}), encoding="utf-8")
            dom = tmp / "Plugins" / "domains" / "database-storage"
            dom.mkdir(parents=True)
            (dom / "domain.yaml").write_text(
                "domain: database-storage\nowners: [alice]\nsubdomains:\n  mysql:\n    plugin: kpbot-db-mysql\n    owners: [bob]\n",
                encoding="utf-8",
            )
            tools = tmp / "Plugins" / "tools"
            tools.mkdir(parents=True)
            (tools / "tools.yaml").write_text(
                "location: tools\nplugins:\n  kpbot-tools-demo:\n    owners: [carol]\n",
                encoding="utf-8",
            )
            rendered = plugin_governance.render_codeowners(tmp)
            self.assertIn("/Plugins/domains/database-storage/ @alice", rendered)
            self.assertIn("/Plugins/domains/database-storage/mysql/ @bob", rendered)
            self.assertIn("/Plugins/packages/kpbot-tools-demo/ @carol", rendered)
            self.assertIn("/Plugins/tools/t1/ @carol", rendered)

            out_file = tmp / ".gitcode" / "CODEOWNERS"
            self.assertEqual(plugin_governance.main(["--codeowners", "--output", str(out_file)]), 0)
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
