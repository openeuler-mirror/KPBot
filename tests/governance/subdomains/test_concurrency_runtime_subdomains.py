"""skills/domains/concurrency-runtime/ ships as two subdomain plugins + bundle kpbot-concurrency-runtime."""

from __future__ import annotations

import unittest

from tests.governance.subdomains._base import ALL_PLATFORMS, SubdomainSplitMixin, catalog_select

EXPECTED_LIBCO_PUBLIC = {
    "libco-aarch64-context-switch",
    "libco-schedule-tier-optimization",
    "libco-stack-copy-optimization",
}
EXPECTED_LIBCO_INTERNAL = {
    "libco-stack-copy-align64": "libco-stack-copy-optimization",
    "libco-stack-copy-block-kernels": "libco-stack-copy-optimization",
    "libco-stack-copy-remainder": "libco-stack-copy-optimization",
    "libco-stack-copy-save-swap": "libco-stack-copy-optimization",
    "libco-stack-copy-instruction-schedule": "libco-schedule-tier-optimization",
    "libco-stack-copy-tier-tuning": "libco-schedule-tier-optimization",
}
EXPECTED_LIBCO_ALL = EXPECTED_LIBCO_PUBLIC | set(EXPECTED_LIBCO_INTERNAL)
EXPECTED_FOLLY = {"folly-future-optimization"}


class ConcurrencyRuntimeSubdomainSplit(SubdomainSplitMixin, unittest.TestCase):
    DOMAIN = "concurrency-runtime"
    BUNDLE = "kpbot-concurrency-runtime"
    EXPECTED_SUBDOMAINS = {
        "libco": "kpbot-concurrency-libco",
        "folly": "kpbot-concurrency-folly",
    }
    EXPECTED_CLOSURES = {
        "kpbot-concurrency-libco": {"kpbot-concurrency-libco"},
        "kpbot-concurrency-folly": {"kpbot-concurrency-folly", "kpbot-tools-ab-bench"},
    }
    MAX_OWN_CHARS = 1000
    MAX_CLOSURE_CHARS = 4500
    SIZE_EXCEPTION_SUBDOMAINS = {"folly": 1000}
    CHECK_ORCHESTRATOR_INDEXES = True
    EXTRA_LINK_DOCS = (
        "README.md",
        "docs/code-optimizer/README.md",
        "docs/governance/repo-structure.md",
    )

    def test_exact_skill_membership_and_internal_hierarchy(self) -> None:
        cr_skills = [s for s in self.skills if s.get("domain") == self.DOMAIN]
        self.assertEqual(len(cr_skills), 10)

        libco_ids = {s["id"] for s in cr_skills if s.get("package") == "kpbot-concurrency-libco"}
        folly_ids = {s["id"] for s in cr_skills if s.get("package") == "kpbot-concurrency-folly"}
        self.assertEqual(libco_ids, EXPECTED_LIBCO_ALL)
        self.assertEqual(folly_ids, EXPECTED_FOLLY)

        for sid in EXPECTED_LIBCO_PUBLIC:
            entry = self.skills_by_id[sid]
            self.assertEqual((entry["visibility"], entry["subdomain"]), ("public", "libco"))
            self.assertEqual(entry["source"], f"skills/domains/concurrency-runtime/libco/{sid}/")

        for sid, parent in EXPECTED_LIBCO_INTERNAL.items():
            entry = self.skills_by_id[sid]
            self.assertEqual(
                (entry["visibility"], entry["parent"], entry["subdomain"], entry["package"]),
                ("internal", parent, "libco", "kpbot-concurrency-libco"),
            )
            self.assertEqual(entry["source"], f"skills/domains/concurrency-runtime/libco/{sid}/")

        folly = self.skills_by_id["folly-future-optimization"]
        self.assertEqual((folly["subdomain"], folly["package"]), ("folly", "kpbot-concurrency-folly"))
        self.assertEqual(folly["source"], "skills/domains/concurrency-runtime/folly/folly-future-optimization/")
        self.assertEqual(
            set(folly.get("requires") or []),
            {"allocator-ab-trial", "alternating-ab-protocol", "binary-compile-forensics"},
        )
        self.assertEqual(
            set(folly.get("suggests") or []),
            {"compiler-flag-tuning", "llvm-mca-analysis", "performance-library-selection"},
        )

        co_ids = {s["id"] for s in self.skills if s.get("package") == "code-optimizer"}
        self.assertTrue(co_ids.isdisjoint(EXPECTED_LIBCO_ALL | EXPECTED_FOLLY))

    def test_selective_install_sets(self) -> None:
        ab_bench_by_tool = {
            tool: {row[0] for row in catalog_select.load(tool, plugins=["kpbot-tools-ab-bench"])}
            for tool in ALL_PLATFORMS
        }
        for tool in ALL_PLATFORMS:
            self.assertEqual(
                {row[0] for row in catalog_select.load(tool, plugins=["kpbot-concurrency-libco"])},
                EXPECTED_LIBCO_ALL,
                tool,
            )
            self.assertEqual(
                {row[0] for row in catalog_select.load(tool, plugins=["kpbot-concurrency-folly"])},
                EXPECTED_FOLLY | ab_bench_by_tool[tool],
                tool,
            )
            self.assertEqual(
                {row[0] for row in catalog_select.load(tool, plugins=[self.BUNDLE])},
                EXPECTED_LIBCO_ALL | EXPECTED_FOLLY | ab_bench_by_tool[tool],
                tool,
            )


if __name__ == "__main__":
    unittest.main()
