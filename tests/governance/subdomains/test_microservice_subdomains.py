"""skills/domains/microservice/ ships as four subdomain plugins + bundle kpbot-microservice."""

from __future__ import annotations

import json
import unittest

from tests.governance.subdomains._base import REPO, SubdomainSplitMixin, catalog_select


class MicroserviceSubdomainSplit(SubdomainSplitMixin, unittest.TestCase):
    DOMAIN = "microservice"
    BUNDLE = "kpbot-microservice"
    EXPECTED_SUBDOMAINS = {
        "kitex": "kpbot-ms-kitex",
        "nginx": "kpbot-ms-nginx",
        "golang": "kpbot-ms-golang",
        "dpdk": "kpbot-ms-dpdk",
    }
    EXPECTED_PACKAGE_COUNTS = {
        "kpbot-ms-kitex": 8,
        "kpbot-ms-nginx": 5,
        "kpbot-ms-golang": 8,
        "kpbot-ms-dpdk": 2,
    }
    EXPECTED_CLOSURES = {
        "kpbot-ms-kitex": {"kpbot-ms-kitex", "kpbot-tools-ab-bench"},
        "kpbot-ms-golang": {"kpbot-ms-golang", "kpbot-tools-ab-bench"},
        "kpbot-ms-nginx": {"kpbot-ms-nginx"},
        "kpbot-ms-dpdk": {"kpbot-ms-dpdk"},
    }
    MAX_CLOSURE_CHARS = 6000
    BUNDLE_FULL_TOOLS = ("claude", "opencode", "codex", "trae", "workbuddy")
    CHECK_ORCHESTRATOR_INDEXES = True
    EXTRA_LINK_DOCS = (
        "skills/domains/os-system-tuning/DOMAIN.md",
        "skills/tools/README.md",
        "README.md",
        "docs/code-optimizer/README.md",
    )
    CHECK_DOCKER_CASES = True

    def test_rehomed_assets_and_boundary_suggests(self) -> None:
        gcl = self.skills_by_id["go-cacheline-optimization"]
        self.assertEqual((gcl["domain"], gcl.get("subdomain"), gcl["package"]), ("tools", None, "kpbot-tools-profiling"))
        self.assertEqual(gcl["source"], "skills/tools/go-cacheline-optimization/")

        for sid in ("dpdk-optimization", "kptools-dpdk-tuning"):
            self.assertEqual(
                (self.skills_by_id[sid]["domain"], self.skills_by_id[sid]["subdomain"], self.skills_by_id[sid]["package"]),
                ("microservice", "dpdk", "kpbot-ms-dpdk"),
            )

        self.assertTrue((self.domain_dir / "dpdk" / "dpdk-tuning-runbook.md").is_file())
        self.assertTrue((self.domain_dir / "kitex" / "WORKFLOW.md").is_file())
        self.assertTrue((self.domain_dir / "kitex" / "assets" / "server_main.go").is_file())
        self.assertFalse((REPO / "docs" / "kitex").exists())
        self.assertFalse((REPO / "docs" / "dpdk-tuning-runbook.md").exists())
        self.assertFalse((self.domain_dir / "docs").exists())

        for core in ("app-tuner", "code-optimizer"):
            pjson = json.loads(
                (REPO / "skills" / "packages" / core / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")
            )
            self.assertNotIn("dpdk", pjson.get("keywords", []), core)

        self.assertIn("compiler-optimization", self.skills_by_id["go-runtime-patch-build"].get("suggests", []))
        self.assertIn("application-config-optimization", self.skills_by_id["go-syncpool-optimization"].get("suggests", []))
        for target in ("cpu-affinity-optimization", "network-optimization", "os-optimization"):
            self.assertIn(target, self.skills_by_id["kptools-dpdk-tuning"].get("suggests", []))

    def test_dsh_bundle_filtering_and_no_stale_doc_paths(self) -> None:
        dsh_pkgs = {row[3] for row in catalog_select.load("dsh", plugins=[self.BUNDLE])}
        self.assertEqual(dsh_pkgs, {"kpbot-ms-golang", "kpbot-ms-dpdk", "kpbot-tools-ab-bench"})

        for md in self.domain_dir.rglob("*.md"):
            content = md.read_text(encoding="utf-8")
            self.assertNotIn("skills/domains/microservice/docs/kitex", content, md)
            self.assertNotIn("docs/kitex", content, md)
            self.assertNotIn("docs/dpdk-tuning-runbook.md", content, md)


if __name__ == "__main__":
    unittest.main()
