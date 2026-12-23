"""skills/domains/agent-memory/ ships as two subdomain plugins + bundle kpbot-agent-memory."""

from __future__ import annotations

import json
import unittest

from tests.governance.subdomains._base import REPO, SubdomainSplitMixin, catalog_select


class AgentMemorySubdomainSplit(SubdomainSplitMixin, unittest.TestCase):
    DOMAIN = "agent-memory"
    BUNDLE = "kpbot-agent-memory"
    EXPECTED_SUBDOMAINS = {
        "graph-memory": "kpbot-memory-graph",
        "mem0-locomo": "kpbot-memory-mem0",
    }
    EXPECTED_PACKAGE_COUNTS = {
        "kpbot-memory-graph": 18,
        "kpbot-memory-mem0": 3,
    }
    EXPECTED_CLOSURES = {
        "kpbot-memory-graph": {"kpbot-memory-graph", "kpbot-tools-ab-bench"},
        "kpbot-memory-mem0": {"kpbot-memory-mem0"},
    }
    MAX_CLOSURE_CHARS = 7200
    CHECK_ALL_DOMAIN_MDS = True
    CHECK_ORCHESTRATOR_INDEXES = True
    EXTRA_LINK_DOCS = (
        "skills/domains/os-system-tuning/DOMAIN.md",
        "skills/domains/benchmark-methodology/DOMAIN.md",
        "README.md",
        "docs/code-optimizer/README.md",
    )

    def test_rehomed_skills_and_metadata_hygiene(self) -> None:
        for sid in ("agent-memory-runtime-config", "agent-memory-bench-matrix"):
            entry = self.skills_by_id[sid]
            self.assertEqual(entry["domain"], "agent-memory", sid)
            self.assertEqual(entry["subdomain"], "graph-memory", sid)
            self.assertEqual(entry["package"], "kpbot-memory-graph", sid)
            self.assertEqual(entry["source"], f"skills/domains/agent-memory/graph-memory/{sid}/", sid)

        co_pjson = json.loads(
            (REPO / "skills" / "packages" / "code-optimizer" / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")
        )
        for moved_kw in ("agent-memory", "graphiti", "neo4j", "memorag"):
            self.assertNotIn(moved_kw, co_pjson.get("keywords", []))

    def test_bundle_exact_skill_sets(self) -> None:
        domain_ids = {s["id"] for s in self.skills if s.get("domain") == self.DOMAIN}
        self.assertEqual(len(domain_ids), 21)
        for tool in ("claude", "opencode", "codex", "trae", "workbuddy"):
            ab_ids = {
                s["id"]
                for s in self.skills
                if s.get("package") == "kpbot-tools-ab-bench" and tool in s.get("platforms", [])
            }
            selected_ids = {row[0] for row in catalog_select.load(tool, plugins=[self.BUNDLE])}
            self.assertEqual(selected_ids, domain_ids | ab_ids, tool)
        dsh_ab_ids = {row[0] for row in catalog_select.load("dsh", plugins=["kpbot-tools-ab-bench"])}
        self.assertEqual(
            {row[0] for row in catalog_select.load("dsh", plugins=[self.BUNDLE])},
            domain_ids | dsh_ab_ids,
        )


if __name__ == "__main__":
    unittest.main()
