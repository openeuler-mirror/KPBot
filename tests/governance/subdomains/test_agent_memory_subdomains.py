"""skills/domains/agent-memory/ ships as two subdomain plugins + bundle kpbot-agent-memory.

Pins the agent-memory subdomain split (docs/governance/repo-structure.md section 1.2):

- every child of skills/domains/agent-memory/ is domain.yaml, DOMAIN.md or one
  of the two registered subdomain directories (graph-memory, mem0-locomo);
- agent-memory-runtime-config (from os-system-tuning) and agent-memory-bench-matrix
  (from benchmark-methodology) are reunited with the 18-skill five-stage pipeline
  in graph-memory/ (kpbot-memory-graph);
- neither kpbot-memory-graph nor kpbot-memory-mem0 depends on the app-tuner or
  code-optimizer monoliths, and code-optimizer no longer advertises moved-out
  agent-memory keywords;
- each kpbot-memory-* plugin stays within the <6000 description-char (~4k token)
  per-plugin budget (and its transitive closure with kpbot-tools-ab-bench stays
  within <7200 description-chars / ~4.8k tokens);
- the kpbot-agent-memory bundle expands to exact skill sets across all six
  platforms (claude, opencode, codex, dsh, trae, workbuddy), and all relative
  Markdown links across agent-memory and referencing docs resolve cleanly.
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

AM_DIR = REPO / "skills" / "domains" / "agent-memory"
EXPECTED_SUBDOMAINS = {
    "graph-memory": ("kpbot-memory-graph", 18),
    "mem0-locomo": ("kpbot-memory-mem0", 3),
}
BUNDLE = "kpbot-agent-memory"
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


class AgentMemorySubdomainSplit(unittest.TestCase):
    def setUp(self):
        self.skills = catalog("skills")["skills"]
        self.packages = catalog("packages")["packages"]
        self.registry = platform_yaml.parse((AM_DIR / "domain.yaml").read_text(encoding="utf-8"))

    def test_domain_root_holds_only_registered_subdomains(self):
        subs = set(self.registry["subdomains"].keys())
        self.assertEqual(subs, set(EXPECTED_SUBDOMAINS.keys()))
        for child in AM_DIR.iterdir():
            if child.name.startswith("."):
                continue
            if child.is_file():
                self.assertIn(child.name, {"domain.yaml", "DOMAIN.md"})
            else:
                self.assertIn(child.name, subs)
                self.assertTrue((child / "DOMAIN.md").is_file(), child)
                self.assertTrue((child / ".claude-plugin" / "plugin.json").is_file(), child)

    def test_plugin_counts_rehomed_skills_and_metadata_hygiene(self):
        by_id = {s["id"]: s for s in self.skills}
        for sub, (plugin, expected_pkg_count) in EXPECTED_SUBDOMAINS.items():
            self.assertEqual(self.registry["subdomains"][sub]["plugin"], plugin)
            members = [s for s in self.skills if s.get("package") == plugin]
            self.assertEqual(len(members), expected_pkg_count, plugin)

        for sid in ("agent-memory-runtime-config", "agent-memory-bench-matrix"):
            self.assertEqual(by_id[sid]["domain"], "agent-memory", sid)
            self.assertEqual(by_id[sid]["subdomain"], "graph-memory", sid)
            self.assertEqual(by_id[sid]["package"], "kpbot-memory-graph", sid)
            self.assertEqual(
                by_id[sid]["source"],
                f"skills/domains/agent-memory/graph-memory/{sid}/",
                sid,
            )

        for wf in ("kpbot-app-tuner", "kpbot-code-optimizer"):
            idx = (REPO / "skills" / "workflows" / wf / "references" / "domain-plugins.md").read_text(encoding="utf-8")
            self.assertIn("`kpbot-memory-graph`", idx)
            self.assertIn("`kpbot-memory-mem0`", idx)

        co_pjson = json.loads((REPO / "skills" / "packages" / "code-optimizer" / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        for moved_kw in ("agent-memory", "graphiti", "neo4j", "memorag"):
            self.assertNotIn(moved_kw, co_pjson.get("keywords", []))

    def test_dependency_dag_and_zero_monolith_dependencies(self):
        self.assertEqual(
            catalog_select.resolve_plugins(self.packages, ["kpbot-memory-graph"]),
            {"kpbot-memory-graph", "kpbot-tools-ab-bench"},
        )
        self.assertEqual(
            catalog_select.resolve_plugins(self.packages, ["kpbot-memory-mem0"]),
            {"kpbot-memory-mem0"},
        )
        for _sub, (plugin, _count) in EXPECTED_SUBDOMAINS.items():
            closure = catalog_select.resolve_plugins(self.packages, [plugin])
            self.assertNotIn("app-tuner", closure, plugin)
            self.assertNotIn("code-optimizer", closure, plugin)

    def test_each_agent_memory_plugin_and_closure_stay_within_token_budget(self):
        for _sub, (plugin, _count) in EXPECTED_SUBDOMAINS.items():
            closure = catalog_select.resolve_plugins(self.packages, [plugin])
            own_chars = sum(public_description_chars(s) for s in self.skills if s.get("package") == plugin)
            closure_chars = sum(public_description_chars(s) for s in self.skills if s.get("package") in closure)
            self.assertLess(own_chars, 6000, f"{plugin} own description chars={own_chars} exceeds ~4k token budget")
            self.assertLess(closure_chars, 7200, f"{plugin} closure description chars={closure_chars} exceeds ~4.8k closure bound")

    def test_bundle_exact_skill_sets_and_markdown_links(self):
        bundle = self.packages[BUNDLE]
        expected_plugins = sorted(p for p, _ in EXPECTED_SUBDOMAINS.values())
        self.assertEqual(bundle["kind"], "bundle")
        self.assertEqual(sorted(bundle["dependencies"]), expected_plugins)

        domain_ids = {s["id"] for s in self.skills if s.get("domain") == "agent-memory"}
        self.assertEqual(len(domain_ids), 21)
        for tool in ("claude", "opencode", "codex", "trae", "workbuddy"):
            ab_ids = {s["id"] for s in self.skills if s.get("package") == "kpbot-tools-ab-bench" and tool in s.get("platforms", [])}
            selected_ids = {row[0] for row in catalog_select.load(tool, plugins=[BUNDLE])}
            self.assertEqual(selected_ids, domain_ids | ab_ids, tool)
        dsh_ab_ids = {row[0] for row in catalog_select.load("dsh", plugins=["kpbot-tools-ab-bench"])}
        self.assertEqual(
            {row[0] for row in catalog_select.load("dsh", plugins=[BUNDLE])},
            domain_ids | dsh_ab_ids,
        )

        docs = [
            *sorted(AM_DIR.rglob("*.md")),
            REPO / "skills" / "domains" / "os-system-tuning" / "DOMAIN.md",
            REPO / "skills" / "domains" / "benchmark-methodology" / "DOMAIN.md",
            REPO / "README.md",
            REPO / "docs" / "code-optimizer" / "README.md",
        ]
        for doc in docs:
            text = doc.read_text(encoding="utf-8")
            for m in LINK_RE.finditer(text):
                target = m.group(1)
                if "://" in target or target.startswith(("mailto:", "#")):
                    continue
                self.assertTrue((doc.parent / target).exists(), f"{doc}: broken link {target}")


if __name__ == "__main__":
    unittest.main()
