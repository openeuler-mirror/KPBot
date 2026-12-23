"""Every skill declares where it lives: one of the 15 domains, workflows/ or tools/.

docs/governance/repo-structure.md section 4 defines the locations; the classification was
assigned per skill by reading each description (tools/ holds what is not bound to
any domain object, workflows/ the pipeline stages). This pins the result so a new
skill cannot land without a domain, and so the split between the three kinds of
location stays visible.
"""

import json
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "tools") not in sys.path:
    sys.path.insert(0, str(REPO / "tools"))
import catalog_select  # noqa: E402
DOMAINS = {
    "profiling-observability", "os-system-tuning", "simd-codegen", "compiler-toolchain",
    "ai-runtime", "database-storage", "bigdata-stream", "vectordb-ann", "agent-memory",
    "agentic-infra", "benchmark-methodology", "compression-codec", "concurrency-runtime",
    "microservice", "knowledge-meta",
}
LOCATIONS = DOMAINS | {"workflows", "tools"}


def skills():
    return catalog_select.read_catalog(REPO, use_cache=True)[0]


class DomainAssignment(unittest.TestCase):
    def test_every_skill_has_a_valid_domain(self):
        bad = [(s["id"], s.get("domain")) for s in skills() if s.get("domain") not in LOCATIONS]
        self.assertEqual(bad, [], bad[:5])

    def test_the_three_locations_are_all_populated(self):
        by = {loc: 0 for loc in LOCATIONS}
        for s in skills():
            by[s["domain"]] += 1
        self.assertGreater(by["workflows"], 15)
        self.assertGreater(by["tools"], 80)
        # arm-isa-microarch was split into knowledge-meta (reference data) and tools (analysis)
        self.assertNotIn("arm-isa-microarch", by)
        self.assertGreater(by["knowledge-meta"], 5)

    def test_arm_reference_knowledge_lives_in_knowledge_meta(self):
        ids = {s["id"]: s["domain"] for s in skills()}
        for sid in ("arm-instructions-query", "kunpeng-microarch", "kunpeng-pmu-event-remap"):
            self.assertEqual(ids[sid], "knowledge-meta", sid)

    def test_domain_bound_tools_stay_in_their_domain(self):
        # tools/ is for what serves any object; these serve one stack and stay with it
        ids = {s["id"]: s["domain"] for s in skills()}
        for sid in ("kptools-ascend-profiling", "mysql-vm-deployment", "kptools-clickhouse-benchmark",
                    "kptools-prompt-capture"):
            self.assertIn(ids[sid], DOMAINS, sid)
            self.assertNotEqual(ids[sid], "tools", sid)

    def test_domain_matches_the_skills_own_manifest(self):
        # the catalog is generated from skill.yaml; a hand edit to either side must not drift
        import sys
        sys.path.insert(0, str(REPO / "tools"))
        import build_catalog
        problems = []
        for s in skills():
            manifest = build_catalog.top_level_yaml(REPO / s["source"] / "skill.yaml")
            if manifest.get("domain") != s.get("domain"):
                problems.append((s["id"], manifest.get("domain"), s.get("domain")))
        self.assertEqual(problems, [], problems[:5])


if __name__ == "__main__":
    unittest.main()
