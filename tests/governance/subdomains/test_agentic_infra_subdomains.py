"""skills/domains/agentic-infra/ ships as three subdomain plugins + bundle kpbot-agentic-infra."""

from __future__ import annotations

import unittest

from tests.governance.subdomains._base import SubdomainSplitMixin, catalog_select


class AgenticInfraSubdomainSplit(SubdomainSplitMixin, unittest.TestCase):
    DOMAIN = "agentic-infra"
    BUNDLE = "kpbot-agentic-infra"
    EXPECTED_SUBDOMAINS = {
        "agentenv": "kpbot-agentic-agentenv",
        "agbench": "kpbot-agentic-agbench",
        "cubesandbox": "kpbot-agentic-cubesandbox",
    }
    EXPECTED_PACKAGE_COUNTS = {
        "kpbot-agentic-agentenv": 12,     # 4 public + 8 internal children of kptools-agentenv-tuning
        "kpbot-agentic-agbench": 11,
        "kpbot-agentic-cubesandbox": 40,  # 23 tune + 17 optimize (DSH-enabled)
    }
    EXPECTED_CLOSURES = {
        "kpbot-agentic-agentenv": {"kpbot-agentic-agentenv"},
        "kpbot-agentic-agbench": {"kpbot-agentic-agbench"},
        "kpbot-agentic-cubesandbox": {"kpbot-agentic-cubesandbox"},
    }
    SIZE_EXCEPTION_SUBDOMAINS = {"cubesandbox": 8000}
    EXTRA_LINK_DOCS = ("skills/domains/benchmark-methodology/DOMAIN.md",)
    CHECK_DOCKER_CASES = True
    EXPECTED_DOCKER_CASES = 7

    def test_rehomed_skill_and_internal_ownership(self) -> None:
        eat = self.skills_by_id["kpbot-eat-task-prepare"]
        self.assertEqual(eat["domain"], "benchmark-methodology")
        self.assertEqual(eat.get("subdomain"), "replay-harness")
        self.assertEqual(eat["package"], "kpbot-bench-replay-harness")

        children = [s for s in self.skills if s.get("parent") == "kptools-agentenv-tuning"]
        self.assertEqual(len(children), 8)
        for child in children:
            self.assertEqual(child["subdomain"], "agentenv")
            self.assertEqual(child["package"], "kpbot-agentic-agentenv")

    def test_dsh_selective_filtering(self) -> None:
        # DSH loads only the 17 DSH-enabled source-optimization skills from kpbot-agentic-cubesandbox
        self.assertEqual(len(catalog_select.load("dsh", plugins=["kpbot-agentic-cubesandbox"])), 17)
        self.assertEqual(len(catalog_select.load("dsh", plugins=[self.BUNDLE])), 17)


if __name__ == "__main__":
    unittest.main()
