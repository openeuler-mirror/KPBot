"""skills/domains/profiling-observability/ ships as five subdomain plugins + bundle kpbot-profiling-observability."""

from __future__ import annotations

import unittest

from tests.governance.subdomains._base import SubdomainSplitMixin


class ProfilingObservabilitySubdomainSplit(SubdomainSplitMixin, unittest.TestCase):
    DOMAIN = "profiling-observability"
    BUNDLE = "kpbot-profiling-observability"
    EXPECTED_SUBDOMAINS = {
        "ascend-trace-core": "kpbot-prof-ascend-core",
        "ascend-trace-compare": "kpbot-prof-ascend-compare",
        "ascend-free-window": "kpbot-prof-ascend-free",
        "ascend-bottlenecks": "kpbot-prof-ascend-bottleneck",
        "host-observability": "kpbot-prof-host-observability",
    }
    EXPECTED_PACKAGE_COUNTS = {
        "kpbot-prof-ascend-core": 10,         # 9 public in dir + ascend-vllm-src internal child
        "kpbot-prof-ascend-compare": 11,
        "kpbot-prof-ascend-free": 8,
        "kpbot-prof-ascend-bottleneck": 5,
        "kpbot-prof-host-observability": 5,   # + 2 internal kpbot-app-tuner children in app-tuner
    }
    EXPECTED_CLOSURES = {
        "kpbot-prof-ascend-compare": {"kpbot-prof-ascend-core", "kpbot-prof-ascend-compare"},
        "kpbot-prof-ascend-free": {"kpbot-prof-ascend-core", "kpbot-prof-ascend-free"},
    }
    EXTRA_LINK_DOCS = (
        "skills/domains/agent-memory/DOMAIN.md",
        "skills/domains/ai-runtime/DOMAIN.md",
        "skills/domains/ai-runtime/vllm-serving/DOMAIN.md",
    )
    CHECK_DOCKER_CASES = True

    def test_rehomed_skill_and_internal_ownership(self) -> None:
        am = self.skills_by_id["agent-memory-topdown-analysis"]
        self.assertEqual(am["domain"], "agent-memory")
        self.assertEqual(am.get("subdomain"), "graph-memory")
        self.assertEqual(am["package"], "kpbot-memory-graph")

        for sid, sub in (
            ("vllm-ascend-profiling", "ascend-trace-core"),
            ("kptools-htop-all-cpu-meters", "host-observability"),
            ("kptools-numa-lmbench-bandwidth", "host-observability"),
        ):
            self.assertEqual(self.skills_by_id[sid]["subdomain"], sub)
            self.assertEqual(self.skills_by_id[sid]["package"], "app-tuner")

        self.assertEqual(self.skills_by_id["ascend-vllm-src"]["parent"], "kptools-ascend-profiling-analysis")
        self.assertEqual(self.skills_by_id["ascend-vllm-src"]["package"], "kpbot-prof-ascend-core")


if __name__ == "__main__":
    unittest.main()
