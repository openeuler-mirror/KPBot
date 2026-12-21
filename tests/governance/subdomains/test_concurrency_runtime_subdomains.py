"""skills/domains/concurrency-runtime/ ships as two subdomain plugins + bundle kpbot-concurrency-runtime.

Pins the concurrency-runtime subdomain split (docs/governance/repo-structure.md section 1.2):

- every child of skills/domains/concurrency-runtime/ is domain.yaml, DOMAIN.md or one
  of the two registered subdomain directories (libco, folly);
- kpbot-concurrency-libco holds all 9 libco skills (3 public + 6 internal children of
  libco-stack-copy-optimization and libco-schedule-tier-optimization) with zero
  external plugin dependencies;
- kpbot-concurrency-folly holds folly-future-optimization and depends only on
  kpbot-tools-ab-bench (never on app-tuner or code-optimizer);
- both subdomain plugins and their transitive closures stay well within the ~4k token
  (~6000 char) budget;
- selective --plugins installs across all 6 platforms return exact expected skill sets,
  orchestrator domain-plugins.md indexes stay in sync, and relative links resolve.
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

CR_DIR = REPO / "skills" / "domains" / "concurrency-runtime"
BUNDLE = "kpbot-concurrency-runtime"
LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#\s]+)")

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


class ConcurrencyRuntimeSubdomainSplit(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.skills = json.loads((REPO / "catalog/skills.json").read_text(encoding="utf-8"))["skills"]
        cls.packages = json.loads((REPO / "catalog/packages.json").read_text(encoding="utf-8"))["packages"]
        cls.marketplace = json.loads((REPO / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
        cls.registry = platform_yaml.parse((CR_DIR / "domain.yaml").read_text(encoding="utf-8"))
        cls.skills_by_id = {s["id"]: s for s in cls.skills}

    def test_domain_root_and_marketplace_registration(self) -> None:
        self.assertEqual(self.registry["domain"], "concurrency-runtime")
        self.assertEqual(self.registry["bundle"]["plugin"], BUNDLE)
        subs = set(self.registry["subdomains"].keys())
        self.assertEqual(subs, {"libco", "folly"})
        self.assertEqual(self.registry["subdomains"]["libco"]["plugin"], "kpbot-concurrency-libco")
        self.assertEqual(self.registry["subdomains"]["folly"]["plugin"], "kpbot-concurrency-folly")
        self.assertTrue(self.registry["subdomains"]["folly"].get("size_exception"))

        for child in CR_DIR.iterdir():
            if child.name.startswith("."):
                continue
            if child.is_file():
                self.assertIn(child.name, {"domain.yaml", "DOMAIN.md"})
            else:
                self.assertIn(child.name, subs)
                self.assertTrue((child / "DOMAIN.md").is_file(), child)
                self.assertTrue((child / ".claude-plugin" / "plugin.json").is_file(), child)

        bundle = self.packages[BUNDLE]
        self.assertEqual(bundle["kind"], "bundle")
        self.assertEqual(
            set(bundle["dependencies"]),
            {"kpbot-concurrency-folly", "kpbot-concurrency-libco"},
        )

        mp_names = {p["name"] for p in self.marketplace["plugins"]}
        self.assertTrue(
            {BUNDLE, "kpbot-concurrency-libco", "kpbot-concurrency-folly"}.issubset(mp_names)
        )

    def test_exact_skill_membership_and_internal_hierarchy(self) -> None:
        cr_skills = [s for s in self.skills if s.get("domain") == "concurrency-runtime"]
        self.assertEqual(len(cr_skills), 10)

        libco_ids = {s["id"] for s in cr_skills if s.get("package") == "kpbot-concurrency-libco"}
        folly_ids = {s["id"] for s in cr_skills if s.get("package") == "kpbot-concurrency-folly"}
        self.assertEqual(libco_ids, EXPECTED_LIBCO_ALL)
        self.assertEqual(folly_ids, EXPECTED_FOLLY)

        for sid in EXPECTED_LIBCO_PUBLIC:
            entry = self.skills_by_id[sid]
            self.assertEqual(entry["visibility"], "public")
            self.assertEqual(entry["subdomain"], "libco")
            self.assertEqual(entry["source"], f"skills/domains/concurrency-runtime/libco/{sid}/")

        for sid, parent in EXPECTED_LIBCO_INTERNAL.items():
            entry = self.skills_by_id[sid]
            self.assertEqual(entry["visibility"], "internal")
            self.assertEqual(entry["parent"], parent)
            self.assertEqual(entry["subdomain"], "libco")
            self.assertEqual(entry["package"], "kpbot-concurrency-libco")
            self.assertEqual(entry["source"], f"skills/domains/concurrency-runtime/libco/{sid}/")

        folly = self.skills_by_id["folly-future-optimization"]
        self.assertEqual(folly["subdomain"], "folly")
        self.assertEqual(folly["package"], "kpbot-concurrency-folly")
        self.assertEqual(folly["source"], "skills/domains/concurrency-runtime/folly/folly-future-optimization/")
        self.assertEqual(
            set(folly.get("requires") or []),
            {"allocator-ab-trial", "alternating-ab-protocol", "binary-compile-forensics"},
        )
        self.assertEqual(
            set(folly.get("suggests") or []),
            {"compiler-flag-tuning", "llvm-mca-analysis", "performance-library-selection"},
        )

        # None of the 10 concurrency-runtime skills remain in code-optimizer
        co_ids = {s["id"] for s in self.skills if s.get("package") == "code-optimizer"}
        self.assertTrue(co_ids.isdisjoint(EXPECTED_LIBCO_ALL | EXPECTED_FOLLY))

        for wf in ("kpbot-app-tuner", "kpbot-code-optimizer"):
            idx = (
                REPO / "skills" / "workflows" / wf / "references" / "domain-plugins.md"
            ).read_text(encoding="utf-8")
            self.assertIn("`kpbot-concurrency-libco`", idx)
            self.assertIn("`kpbot-concurrency-folly`", idx)
            self.assertIn("`kpbot-concurrency-runtime`", idx)

    def test_no_monolith_dependency_and_token_budgets(self) -> None:
        self.assertEqual(
            catalog_select.resolve_plugins(self.packages, ["kpbot-concurrency-libco"]),
            {"kpbot-concurrency-libco"},
        )
        self.assertEqual(
            catalog_select.resolve_plugins(self.packages, ["kpbot-concurrency-folly"]),
            {"kpbot-concurrency-folly", "kpbot-tools-ab-bench"},
        )

        for plugin in ("kpbot-concurrency-libco", "kpbot-concurrency-folly"):
            closure = catalog_select.resolve_plugins(self.packages, [plugin])
            self.assertNotIn("app-tuner", closure)
            self.assertNotIn("code-optimizer", closure)

            own_chars = sum(
                validate_catalog.frontmatter_description_chars(REPO / s["source"] / "SKILL.md")
                for s in self.skills
                if s.get("package") == plugin and s.get("visibility") != "internal"
            )
            closure_chars = sum(
                validate_catalog.frontmatter_description_chars(REPO / s["source"] / "SKILL.md")
                for s in self.skills
                if s.get("package") in closure and s.get("visibility") != "internal"
            )
            self.assertGreater(own_chars, 0)
            self.assertLessEqual(own_chars, 1000, f"{plugin} own_chars={own_chars}")
            self.assertLess(closure_chars, 4500, f"{plugin} closure_chars={closure_chars}")

    def test_selective_install_sets_and_markdown_links(self) -> None:
        ab_bench_by_tool = {
            tool: {row[0] for row in catalog_select.load(tool, plugins=["kpbot-tools-ab-bench"])}
            for tool in ("claude", "opencode", "codex", "dsh", "trae", "workbuddy")
        }
        for tool in ("claude", "opencode", "codex", "dsh", "trae", "workbuddy"):
            libco_selected = {
                row[0] for row in catalog_select.load(tool, plugins=["kpbot-concurrency-libco"])
            }
            self.assertEqual(libco_selected, EXPECTED_LIBCO_ALL, tool)

            folly_selected = {
                row[0] for row in catalog_select.load(tool, plugins=["kpbot-concurrency-folly"])
            }
            self.assertEqual(folly_selected, EXPECTED_FOLLY | ab_bench_by_tool[tool], tool)

            bundle_selected = {
                row[0] for row in catalog_select.load(tool, plugins=[BUNDLE])
            }
            self.assertEqual(
                bundle_selected,
                EXPECTED_LIBCO_ALL | EXPECTED_FOLLY | ab_bench_by_tool[tool],
                tool,
            )

        docs = [
            CR_DIR / "DOMAIN.md",
            CR_DIR / "libco" / "DOMAIN.md",
            CR_DIR / "folly" / "DOMAIN.md",
            REPO / "README.md",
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


if __name__ == "__main__":
    unittest.main()
