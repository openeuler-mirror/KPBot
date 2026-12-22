"""skills/domains/bigdata-stream/ ships as seven subdomain plugins + bundle kpbot-bigdata-stream.

Pins the bigdata-stream subdomain split (docs/governance/repo-structure.md section 1.2):

- every child of skills/domains/bigdata-stream/ is domain.yaml, DOMAIN.md or
  one of the seven registered subdomain directories;
- the three generic operator codegen skills (codegen-interface-threading,
  codegen-openmp-integration, codegen-semantic-path-split) live under
  skills/domains/simd-codegen/;
- kpbot-bigdata-flink-velox-install depends on kpbot-bigdata-flink-velox-env
  (derived from its verify/dispatcher requires), while no kpbot-bigdata-*
  plugin depends on the app-tuner or code-optimizer monoliths;
- every kpbot-bigdata-* plugin stays within the ~4k-token (~6000 char)
  description budget;
- all relative links in generated DOMAIN.md files resolve cleanly.
"""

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

BD_DIR = REPO / "skills" / "domains" / "bigdata-stream"
EXPECTED_SUBDOMAINS = {
    "flink-velox-env": ("kpbot-bigdata-flink-velox-env", 10),
    "flink-velox-install": ("kpbot-bigdata-flink-velox-install", 5),
    "flink-nexmark": ("kpbot-bigdata-flink-nexmark", 6),
    "flink-native": ("kpbot-bigdata-flink-native", 5),
    "columnar-sql": ("kpbot-bigdata-columnar-sql", 15),
    "kafka": ("kpbot-bigdata-kafka", 3),
    "sra-dag": ("kpbot-bigdata-sra", 2),
}
BUNDLE = "kpbot-bigdata-stream"


def catalog(name):
    if str(REPO / "tools") not in sys.path:
        sys.path.insert(0, str(REPO / "tools"))
    import catalog_select
    return catalog_select.read_catalog_doc(name, REPO)


def public_description_chars(skill):
    if skill.get("visibility") == "internal":
        return 0
    return validate_catalog.frontmatter_description_chars(REPO / skill["source"] / "SKILL.md")


class BigdataStreamSubdomainSplit(unittest.TestCase):
    def setUp(self):
        self.skills = catalog("skills")["skills"]
        self.packages = catalog("packages")["packages"]
        self.registry = platform_yaml.parse((BD_DIR / "domain.yaml").read_text(encoding="utf-8"))

    def test_domain_root_holds_only_registered_subdomains(self):
        subs = set(self.registry["subdomains"].keys())
        self.assertEqual(subs, set(EXPECTED_SUBDOMAINS.keys()))
        for child in BD_DIR.iterdir():
            if child.name.startswith("."):
                continue
            if child.is_file():
                self.assertIn(child.name, {"domain.yaml", "DOMAIN.md"})
            else:
                self.assertIn(child.name, subs)
                self.assertTrue((child / "DOMAIN.md").is_file(), child)
                self.assertTrue((child / ".claude-plugin" / "plugin.json").is_file(), child)

    def test_plugin_counts_and_rehomed_codegen_skills(self):
        by_id = {s["id"]: s for s in self.skills}
        for sub, (plugin, expected_count) in EXPECTED_SUBDOMAINS.items():
            self.assertEqual(self.registry["subdomains"][sub]["plugin"], plugin)
            members = [s for s in self.skills if s.get("package") == plugin]
            self.assertEqual(len(members), expected_count, plugin)
        for sid in ("codegen-interface-threading", "codegen-openmp-integration", "codegen-semantic-path-split"):
            self.assertEqual(by_id[sid]["domain"], "simd-codegen")
            self.assertEqual(by_id[sid].get("subdomain"), "gemm-codegen")
            self.assertEqual(by_id[sid]["package"], "kpbot-simd-gemm-codegen")

    def test_dependency_graph_pulls_env_into_install_without_monoliths(self):
        install_closure = catalog_select.resolve_plugins(self.packages, ["kpbot-bigdata-flink-velox-install"])
        self.assertEqual(install_closure, {"kpbot-bigdata-flink-velox-install", "kpbot-bigdata-flink-velox-env"})
        for _sub, (plugin, _count) in EXPECTED_SUBDOMAINS.items():
            closure = catalog_select.resolve_plugins(self.packages, [plugin])
            self.assertNotIn("app-tuner", closure, plugin)
            self.assertNotIn("code-optimizer", closure, plugin)

    def test_each_bigdata_subdomain_plugin_stays_within_4k_token_budget(self):
        for _sub, (plugin, _count) in EXPECTED_SUBDOMAINS.items():
            chars = sum(public_description_chars(s) for s in self.skills if s.get("package") == plugin)
            self.assertLessEqual(chars, validate_catalog.PLUGIN_BUDGET_CHARS,
                                 f"{plugin} public description chars={chars} exceeds ~4k token budget")

    def test_bundle_marketplace_and_generated_domain_doc_links(self):
        bundle = self.packages[BUNDLE]
        expected_plugins = sorted(p for p, _ in EXPECTED_SUBDOMAINS.values())
        self.assertEqual(bundle["kind"], "bundle")
        self.assertEqual(sorted(bundle["dependencies"]), expected_plugins)
        self.assertEqual(
            {row[3] for row in catalog_select.load("claude", plugins=[BUNDLE])},
            set(expected_plugins),
        )
        mp = {
            p["name"]: p
            for p in json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))["plugins"]
        }
        for name in expected_plugins + [BUNDLE]:
            self.assertIn(name, mp)

        docs = (
            [BD_DIR / "DOMAIN.md", REPO / "skills/domains/simd-codegen/DOMAIN.md"]
            + [BD_DIR / sub / "DOMAIN.md" for sub in EXPECTED_SUBDOMAINS]
        )
        for doc in docs:
            text = doc.read_text(encoding="utf-8")
            for target in re.findall(r"\]\(([^)\s]+)\)", text):
                if re.match(r"^[a-z]+:", target) or target.startswith("#"):
                    continue
                bare = target.split("#")[0]
                if bare:
                    self.assertTrue((doc.parent / bare).exists(), f"broken link in {doc}: {target}")

    def test_strict_catalog_validator_passes(self):
        self.assertEqual(validate_catalog.main(["--strict"]), 0)


if __name__ == "__main__":
    unittest.main()
