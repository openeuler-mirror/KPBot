"""skills/domains/benchmark-methodology/ ships as three subdomain plugins + bundle kpbot-benchmark-methodology.

Pins the benchmark-methodology subdomain split (docs/governance/repo-structure.md section 1.2):

- every child of skills/domains/benchmark-methodology/ is domain.yaml, DOMAIN.md or one
  of the three registered subdomain directories (replay-harness, variance-attribution,
  kernel-precision);
- none of the three kpbot-bench-* subdomain plugins depends on app-tuner,
  code-optimizer or any external plugin;
- all three kpbot-bench-* subdomain plugins stay well within the ~4k token
  (~6000 char) budget;
- selective --plugins installs across all 6 platforms return exact expected skill sets
  (respecting DSH exclusions on app-tuner-layer variance and precision skills),
  replay-harness/evals/ stays non-installed, Docker case paths resolve against skills/,
  and all relative markdown links resolve cleanly.
"""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tools"))

import catalog_select  # noqa: E402
import platform_yaml  # noqa: E402
import validate_catalog  # noqa: E402

BM_DIR = REPO / "skills" / "domains" / "benchmark-methodology"
BUNDLE = "kpbot-benchmark-methodology"
LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#\s]+)")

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


class BenchmarkMethodologySubdomainSplit(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.skills = json.loads((REPO / "catalog/skills.json").read_text(encoding="utf-8"))["skills"]
        cls.packages = json.loads((REPO / "catalog/packages.json").read_text(encoding="utf-8"))["packages"]
        cls.marketplace = json.loads((REPO / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
        cls.registry = platform_yaml.parse((BM_DIR / "domain.yaml").read_text(encoding="utf-8"))
        cls.skills_by_id = {s["id"]: s for s in cls.skills}

    def test_domain_root_and_marketplace_registration(self) -> None:
        self.assertEqual(self.registry["domain"], "benchmark-methodology")
        self.assertEqual(self.registry["bundle"]["plugin"], BUNDLE)
        subs = set(self.registry["subdomains"].keys())
        self.assertEqual(subs, set(SUBDOMAIN_EXPECTATIONS))

        for child in BM_DIR.iterdir():
            if child.name.startswith("."):
                continue
            if child.is_file():
                self.assertIn(child.name, {"domain.yaml", "DOMAIN.md"})
            else:
                self.assertIn(child.name, subs)
                self.assertTrue((child / "DOMAIN.md").is_file(), child)
                self.assertTrue((child / ".claude-plugin" / "plugin.json").is_file(), child)

        # Subdomain-level LOCOMO harness evaluation suite lives under replay-harness/evals/
        self.assertTrue((BM_DIR / "replay-harness" / "evals" / "evals.json").is_file())
        self.assertTrue((BM_DIR / "replay-harness" / "evals" / "eval_queries.json").is_file())

        expected_plugins = {p for p, _ in SUBDOMAIN_EXPECTATIONS.values()}
        bundle = self.packages[BUNDLE]
        self.assertEqual(bundle["kind"], "bundle")
        self.assertEqual(set(bundle["dependencies"]), expected_plugins)

        mp_names = {p["name"] for p in self.marketplace["plugins"]}
        self.assertTrue((expected_plugins | {BUNDLE}).issubset(mp_names))

    def test_exact_skill_membership_and_orchestrator_indexes(self) -> None:
        bm_skills = [s for s in self.skills if s.get("domain") == "benchmark-methodology"]
        self.assertEqual(len(bm_skills), 14)

        all_bm_ids = set()
        for sub, (plugin, expected_ids) in SUBDOMAIN_EXPECTATIONS.items():
            self.assertEqual(self.registry["subdomains"][sub]["plugin"], plugin)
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

        for wf in ("kpbot-app-tuner", "kpbot-code-optimizer"):
            idx = (
                REPO / "skills" / "workflows" / wf / "references" / "domain-plugins.md"
            ).read_text(encoding="utf-8")
            for plugin, _ in SUBDOMAIN_EXPECTATIONS.values():
                self.assertIn(f"`{plugin}`", idx)
            self.assertIn(f"`{BUNDLE}`", idx)

        co_pjson = json.loads(
            (REPO / "skills/packages/code-optimizer/.claude-plugin/plugin.json").read_text(encoding="utf-8")
        )
        self.assertNotIn("autotuner", co_pjson.get("keywords", []))

    def test_zero_external_dependencies_and_token_budgets(self) -> None:
        for _sub, (plugin, _expected) in SUBDOMAIN_EXPECTATIONS.items():
            closure = catalog_select.resolve_plugins(self.packages, [plugin])
            self.assertEqual(closure, {plugin})
            own_chars = sum(
                validate_catalog.frontmatter_description_chars(REPO / s["source"] / "SKILL.md")
                for s in self.skills
                if s.get("package") == plugin and s.get("visibility") != "internal"
            )
            self.assertGreater(own_chars, 0)
            self.assertLessEqual(own_chars, 2500, f"{plugin} own_chars={own_chars}")

    def test_selective_installs_links_and_docker_cases(self) -> None:
        all_expected = EXPECTED_REPLAY_HARNESS | EXPECTED_VARIANCE_ATTRIBUTION | EXPECTED_KERNEL_PRECISION
        for tool in ("claude", "opencode", "codex", "trae", "workbuddy"):
            for _sub, (plugin, expected_ids) in SUBDOMAIN_EXPECTATIONS.items():
                selected = {row[0] for row in catalog_select.load(tool, plugins=[plugin])}
                self.assertEqual(selected, expected_ids, f"{tool}/{plugin}")
            bundle_sel = {row[0] for row in catalog_select.load(tool, plugins=[BUNDLE])}
            self.assertEqual(bundle_sel, all_expected, tool)

        # Exact DSH sets exclude non-DSH skills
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
            {row[0] for row in catalog_select.load("dsh", plugins=[BUNDLE])},
            all_expected - NON_DSH_SKILLS,
        )

        # Verify relative markdown links resolve
        docs = [
            BM_DIR / "DOMAIN.md",
            *(BM_DIR / sub / "DOMAIN.md" for sub in SUBDOMAIN_EXPECTATIONS),
            REPO / "README.md",
            REPO / "docs" / "app-tuner" / "README.md",
            REPO / "docs" / "code-optimizer" / "README.md",
            REPO / "docs" / "governance" / "repo-structure.md",
        ]
        for doc in docs:
            text = doc.read_text(encoding="utf-8")
            for m in LINK_RE.finditer(text):
                target = m.group(1)
                if "://" in target or target.startswith("mailto:"):
                    continue
                self.assertTrue((doc.parent / target).exists(), f"{doc}: broken link {target}")

        # Verify gemm-abi-std-testing Docker case.yaml context + dockerfile + COPY paths resolve
        docker_checked = 0
        for case_yaml in sorted(BM_DIR.rglob("case.yaml")):
            txt = case_yaml.read_text(encoding="utf-8")
            ctx_m = re.search(r"^\s*context:\s*(\S+)", txt, re.M)
            df_m = re.search(r"^\s*dockerfile:\s*(\S+)", txt, re.M)
            if not ctx_m or not df_m:
                continue
            docker_checked += 1
            ctx_dir = (case_yaml.parent / ctx_m.group(1)).resolve()
            self.assertEqual(ctx_dir, (REPO / "skills").resolve(), case_yaml)
            dockerfile = ctx_dir / df_m.group(1)
            self.assertTrue(dockerfile.is_file(), f"{case_yaml}: missing {dockerfile}")
            for copy_m in re.finditer(r"^COPY\s+(\S+)\s+\S+", dockerfile.read_text(encoding="utf-8"), re.M):
                src = copy_m.group(1)
                if not src.startswith("--"):
                    self.assertTrue((ctx_dir / src).exists(), f"{dockerfile}: missing COPY source {src}")
        self.assertEqual(docker_checked, 1)

    def test_external_callers_declare_dependency_or_suggests(self) -> None:
        all_bm_ids = (
            EXPECTED_REPLAY_HARNESS | EXPECTED_VARIANCE_ATTRIBUTION | EXPECTED_KERNEL_PRECISION
        )
        by_id = {s["id"]: s for s in self.skills}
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
                target_pkg = by_id[target_id]["package"]
                self.assertTrue(
                    target_pkg in closure or target_id in declared,
                    f"{sid} ({s['package']}) references {target_id} ({target_pkg}) without package dependency or requires/suggests",
                )

        # Explicit check for the 3 analyze-prefetch-policy callers across SKILL.md and references/
        for caller_id, rel_md in (
            ("prefetch-optimization", "SKILL.md"),
            ("decide-optimization", "SKILL.md"),
            ("arm-instructions-query", "references/ch09-prefetch-intrinsics.md"),
        ):
            caller = by_id[caller_id]
            self.assertIn("analyze-prefetch-policy", caller.get("suggests") or [], caller_id)
            md_txt = (REPO / caller["source"] / rel_md).read_text(encoding="utf-8")
            self.assertIn("kpbot-bench-kernel-precision", md_txt, f"{caller_id}:{rel_md}")

    def test_tier_a_case_paths_eval_names_and_dsh_notes(self) -> None:
        tier_a_checked = 0
        for case_yaml in sorted(BM_DIR.rglob("case.yaml")):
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
            ev_data = json.loads((BM_DIR / "replay-harness" / "evals" / ev_name).read_text(encoding="utf-8"))
            self.assertEqual(ev_data.get("skill_name"), "kpbot-bench-replay-harness", ev_name)

        self.assertIn("不含 `dsh`", (BM_DIR / "DOMAIN.md").read_text(encoding="utf-8"))
        self.assertIn("不含 `dsh`", (BM_DIR / "variance-attribution" / "DOMAIN.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
