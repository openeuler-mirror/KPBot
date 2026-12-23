"""skills/domains/benchmark-methodology/ ships as three subdomain plugins + bundle kpbot-benchmark-methodology."""

from __future__ import annotations

import json
import re
import unittest

from tests.governance.subdomains._base import REPO, SubdomainSplitMixin, catalog_select, platform_yaml

EXPECTED_REPLAY_HARNESS = {
    "benchmark-golden-volume-replay",
    "benchmark-multirunner-topology",
    "benchmark-phase-isolation",
    "benchmark-seed-stability",
    "benchmark-statistical-design",
    "kpbot-eat-task-prepare",
}
EXPECTED_VARIANCE_ATTRIBUTION = {
    "benchmark-cpu-efficiency-variance",
    "benchmark-wait-variance",
    "benchmark-workload-variance",
}
EXPECTED_KERNEL_PRECISION = {
    "analyze-prefetch-policy",
    "gemm-abi-std-testing",
    "kernel-business-performance-validation",
    "kunpeng-precision-optimization",
    "tuner-degenerate-axis",
}
NON_DSH_SKILLS = {
    "benchmark-cpu-efficiency-variance",
    "benchmark-wait-variance",
    "benchmark-workload-variance",
    "kunpeng-precision-optimization",
}
SUBDOMAIN_EXPECTATIONS = {
    "replay-harness": ("kpbot-bench-replay-harness", EXPECTED_REPLAY_HARNESS),
    "variance-attribution": ("kpbot-bench-variance-attribution", EXPECTED_VARIANCE_ATTRIBUTION),
    "kernel-precision": ("kpbot-bench-kernel-precision", EXPECTED_KERNEL_PRECISION),
}


class BenchmarkMethodologySubdomainSplit(SubdomainSplitMixin, unittest.TestCase):
    DOMAIN = "benchmark-methodology"
    BUNDLE = "kpbot-benchmark-methodology"
    EXPECTED_SUBDOMAINS = {sub: pkg for sub, (pkg, _) in SUBDOMAIN_EXPECTATIONS.items()}
    EXPECTED_CLOSURES = {pkg: {pkg} for pkg, _ in SUBDOMAIN_EXPECTATIONS.values()}
    MAX_OWN_CHARS = 2500
    CHECK_ORCHESTRATOR_INDEXES = True
    EXTRA_LINK_DOCS = (
        "README.md",
        "docs/app-tuner/README.md",
        "docs/code-optimizer/README.md",
        "docs/governance/repo-structure.md",
    )
    CHECK_DOCKER_CASES = True
    EXPECTED_DOCKER_CASES = 1

    def test_exact_skill_membership_and_eval_suite(self) -> None:
        self.assertTrue((self.domain_dir / "replay-harness" / "evals" / "evals.json").is_file())
        self.assertTrue((self.domain_dir / "replay-harness" / "evals" / "eval_queries.json").is_file())

        bm_skills = [s for s in self.skills if s.get("domain") == self.DOMAIN]
        self.assertEqual(len(bm_skills), 14)

        all_bm_ids: set[str] = set()
        for sub, (plugin, expected_ids) in SUBDOMAIN_EXPECTATIONS.items():
            actual_ids = {s["id"] for s in bm_skills if s.get("package") == plugin}
            self.assertEqual(actual_ids, expected_ids, plugin)
            all_bm_ids |= expected_ids
            for sid in expected_ids:
                entry = self.skills_by_id[sid]
                self.assertEqual(entry["subdomain"], sub)
                self.assertEqual(entry["source"], f"skills/domains/benchmark-methodology/{sub}/{sid}/")
                parsed_manifest = platform_yaml.load(REPO / entry["source"] / "skill.yaml")
                self.assertEqual(parsed_manifest["package"], plugin)

        for monolith in ("app-tuner", "code-optimizer"):
            mono_ids = {s["id"] for s in self.skills if s.get("package") == monolith}
            self.assertTrue(mono_ids.isdisjoint(all_bm_ids), monolith)

        co_pjson = json.loads(
            (REPO / "skills/packages/code-optimizer/.claude-plugin/plugin.json").read_text(encoding="utf-8")
        )
        self.assertNotIn("autotuner", co_pjson.get("keywords", []))

    def test_selective_installs_and_dsh_exclusions(self) -> None:
        all_expected = EXPECTED_REPLAY_HARNESS | EXPECTED_VARIANCE_ATTRIBUTION | EXPECTED_KERNEL_PRECISION
        for tool in ("claude", "opencode", "codex", "trae", "workbuddy"):
            for _sub, (plugin, expected_ids) in SUBDOMAIN_EXPECTATIONS.items():
                selected = {row[0] for row in catalog_select.load(tool, plugins=[plugin])}
                self.assertEqual(selected, expected_ids, f"{tool}/{plugin}")
            bundle_sel = {row[0] for row in catalog_select.load(tool, plugins=[self.BUNDLE])}
            self.assertEqual(bundle_sel, all_expected, tool)

        self.assertEqual(
            {row[0] for row in catalog_select.load("dsh", plugins=["kpbot-bench-replay-harness"])},
            EXPECTED_REPLAY_HARNESS,
        )
        self.assertEqual(
            {row[0] for row in catalog_select.load("dsh", plugins=["kpbot-bench-variance-attribution"])},
            EXPECTED_VARIANCE_ATTRIBUTION - NON_DSH_SKILLS,
        )
        self.assertEqual(
            {row[0] for row in catalog_select.load("dsh", plugins=["kpbot-bench-kernel-precision"])},
            EXPECTED_KERNEL_PRECISION - NON_DSH_SKILLS,
        )
        self.assertEqual(
            {row[0] for row in catalog_select.load("dsh", plugins=[self.BUNDLE])},
            all_expected - NON_DSH_SKILLS,
        )

    def test_external_callers_declare_dependency_or_suggests(self) -> None:
        all_bm_ids = EXPECTED_REPLAY_HARNESS | EXPECTED_VARIANCE_ATTRIBUTION | EXPECTED_KERNEL_PRECISION
        for s in self.skills:
            sid = s["id"]
            if sid in all_bm_ids:
                continue
            skill_md = REPO / s["source"] / "SKILL.md"
            if not skill_md.is_file():
                continue
            txt = skill_md.read_text(encoding="utf-8")
            closure = catalog_select.resolve_plugins(self.packages, [s["package"]])
            declared = set(s.get("requires") or []) | set(s.get("suggests") or [])
            for target_id in all_bm_ids:
                if target_id not in txt:
                    continue
                target_pkg = self.skills_by_id[target_id]["package"]
                self.assertTrue(
                    target_pkg in closure or target_id in declared,
                    f"{sid} ({s['package']}) references {target_id} ({target_pkg}) without package dependency or requires/suggests",
                )

        for caller_id, rel_md in (
            ("prefetch-optimization", "SKILL.md"),
            ("decide-optimization", "SKILL.md"),
            ("arm-instructions-query", "references/ch09-prefetch-intrinsics.md"),
        ):
            caller = self.skills_by_id[caller_id]
            self.assertIn("analyze-prefetch-policy", caller.get("suggests") or [], caller_id)
            md_txt = (REPO / caller["source"] / rel_md).read_text(encoding="utf-8")
            self.assertIn("kpbot-bench-kernel-precision", md_txt, f"{caller_id}:{rel_md}")

    def test_tier_a_case_paths_eval_names_and_dsh_notes(self) -> None:
        tier_a_checked = 0
        for case_yaml in sorted(self.domain_dir.rglob("case.yaml")):
            txt = case_yaml.read_text(encoding="utf-8")
            self.assertNotIn("benchmark/benchmark-", txt, case_yaml)
            if re.search(r"^\s*tier:\s*A\s*$", txt, re.M):
                tier_a_checked += 1
                ep_m = re.search(r'^\s*entrypoint:\s*\["(?:bash|python3)",\s*"([^"]+)"\]', txt, re.M)
                self.assertIsNotNone(ep_m, f"{case_yaml}: missing tier-A entrypoint")
                self.assertTrue(
                    (case_yaml.parent / ep_m.group(1)).is_file(),
                    f"{case_yaml}: entrypoint {ep_m.group(1)} not relative to case dir",
                )
                for fm in re.finditer(r"^\s*file:\s*(\S+)", txt, re.M):
                    self.assertFalse(
                        fm.group(1).startswith("cases/"),
                        f"{case_yaml}: assert file {fm.group(1)} should be case-dir relative",
                    )
        self.assertGreaterEqual(tier_a_checked, 12)

        for ev_name in ("evals.json", "eval_queries.json"):
            ev_data = json.loads((self.domain_dir / "replay-harness" / "evals" / ev_name).read_text(encoding="utf-8"))
            self.assertEqual(ev_data.get("skill_name"), "kpbot-bench-replay-harness", ev_name)

        self.assertIn("不含 `dsh`", (self.domain_dir / "DOMAIN.md").read_text(encoding="utf-8"))
        self.assertIn("不含 `dsh`", (self.domain_dir / "variance-attribution" / "DOMAIN.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
