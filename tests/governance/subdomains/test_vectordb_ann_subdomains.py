"""skills/domains/vectordb-ann/ ships as five subdomain plugins + bundle kpbot-vectordb-ann.

Pins the vectordb-ann subdomain split (docs/governance/repo-structure.md section 1.2):

- every child of skills/domains/vectordb-ann/ is domain.yaml, DOMAIN.md or one
  of the five registered subdomain directories (common, faiss, diskann, milvus, engines);
- none of the five kpbot-vectordb-* subdomain plugins depends on the app-tuner or
  code-optimizer monoliths;
- every kpbot-vectordb-* subdomain plugin's public descriptions stay well within
  the ~4k token (~6000 char) budget (and every dependency closure stays <= ~2.1k tokens);
- faiss, diskann and engines depend on kpbot-vectordb-common for shared experiment
  and UT/ST validation methodology, while common and milvus have zero dependencies;
- DSH excludes the three Linux deployment skills (vectordbbench-deploy, pgvector-deploy,
  openviking-deploy) while keeping all 34 optimization/methodology skills;
- the kpbot-vectordb-ann bundle expands to all five subdomain plugins, and all relative
  links in DOMAIN.md documents resolve cleanly.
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

VD_DIR = REPO / "skills" / "domains" / "vectordb-ann"
EXPECTED_SUBDOMAINS = {
    "common": ("kpbot-vectordb-common", 5),
    "faiss": ("kpbot-vectordb-faiss", 21),
    "diskann": ("kpbot-vectordb-diskann", 3),
    "milvus": ("kpbot-vectordb-milvus", 3),
    "engines": ("kpbot-vectordb-engines", 5),
}
BUNDLE = "kpbot-vectordb-ann"
LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#\s]+)")


def catalog(name):
    if str(REPO / "tools") not in sys.path:
        sys.path.insert(0, str(REPO / "tools"))
    import catalog_select
    return catalog_select.read_catalog_doc(name, REPO)


def public_description_chars(skill):
    if skill.get("visibility") == "internal":
        return 0
    text = (REPO / skill["source"] / "SKILL.md").read_text(encoding="utf-8", errors="replace")
    m = re.search(r"^---\n(.*?)\n---", text, re.S)
    fm = m.group(1) if m else ""
    d = re.search(r"^description:\s*(.*?)(?=^\S[\w-]*:|\Z)", fm, re.S | re.M)
    return len(re.sub(r"\s+", " ", d.group(1)).strip()) if d else 0


class VectordbAnnSubdomainSplit(unittest.TestCase):
    def setUp(self):
        self.skills = catalog("skills")["skills"]
        self.packages = catalog("packages")["packages"]
        self.registry = platform_yaml.parse((VD_DIR / "domain.yaml").read_text(encoding="utf-8"))

    def test_domain_root_holds_only_registered_subdomains(self):
        subs = set(self.registry["subdomains"].keys())
        self.assertEqual(subs, set(EXPECTED_SUBDOMAINS.keys()))
        for child in VD_DIR.iterdir():
            if child.name.startswith("."):
                continue
            if child.is_file():
                self.assertIn(child.name, {"domain.yaml", "DOMAIN.md"})
            else:
                self.assertIn(child.name, subs)
                self.assertTrue((child / "DOMAIN.md").is_file(), child)
                self.assertTrue((child / ".claude-plugin" / "plugin.json").is_file(), child)

    def test_plugin_counts(self):
        for sub, (plugin, expected_pkg_count) in EXPECTED_SUBDOMAINS.items():
            self.assertEqual(self.registry["subdomains"][sub]["plugin"], plugin)
            members = [s for s in self.skills if s.get("package") == plugin]
            self.assertEqual(len(members), expected_pkg_count, plugin)

    def test_dependency_dag_and_zero_monolith_dependencies(self):
        for plugin in ("kpbot-vectordb-common", "kpbot-vectordb-milvus"):
            self.assertEqual(catalog_select.resolve_plugins(self.packages, [plugin]), {plugin})
        for plugin in ("kpbot-vectordb-faiss", "kpbot-vectordb-diskann", "kpbot-vectordb-engines"):
            self.assertEqual(
                catalog_select.resolve_plugins(self.packages, [plugin]),
                {"kpbot-vectordb-common", plugin},
            )

    def test_each_vectordb_subdomain_plugin_stays_within_4k_token_budget(self):
        for _sub, (plugin, _count) in EXPECTED_SUBDOMAINS.items():
            closure = catalog_select.resolve_plugins(self.packages, [plugin])
            chars = sum(public_description_chars(s) for s in self.skills if s.get("package") == plugin)
            closure_chars = sum(public_description_chars(s) for s in self.skills if s.get("package") in closure)
            self.assertLess(chars, 6000, f"{plugin} public description chars={chars} exceeds ~4k token budget")
            # ~1.5 chars/token -> ~2.1k tokens ~= 3150 chars
            self.assertLessEqual(
                closure_chars,
                3200,
                f"{plugin} closure description chars={closure_chars} exceeds ~2.1k token claim",
            )

    def test_bundle_dsh_filtering_and_docs_links(self):
        bundle = self.packages[BUNDLE]
        expected_plugins = sorted(p for p, _ in EXPECTED_SUBDOMAINS.values())
        self.assertEqual(bundle["kind"], "bundle")
        self.assertEqual(sorted(bundle["dependencies"]), expected_plugins)
        for tool in ("claude", "opencode", "codex", "dsh"):
            self.assertEqual(
                {row[3] for row in catalog_select.load(tool, plugins=[BUNDLE])},
                set(expected_plugins),
                tool,
            )
        domain_ids = {s["id"] for s in self.skills if s.get("domain") == "vectordb-ann"}
        claude_ids = {row[0] for row in catalog_select.load("claude", plugins=[BUNDLE])}
        dsh_ids = {row[0] for row in catalog_select.load("dsh", plugins=[BUNDLE])}
        self.assertEqual(len(domain_ids), 37)
        self.assertEqual(claude_ids, domain_ids)
        self.assertEqual(
            dsh_ids,
            claude_ids - {"vectordbbench-deploy", "pgvector-deploy", "openviking-deploy"},
        )

        for doc in sorted(VD_DIR.rglob("*.md")):
            text = doc.read_text(encoding="utf-8")
            for m in LINK_RE.finditer(text):
                target = m.group(1)
                if "://" in target or target.startswith(("mailto:", "#")):
                    continue
                self.assertTrue((doc.parent / target).exists(), f"{doc}: broken link {target}")


if __name__ == "__main__":
    unittest.main()
