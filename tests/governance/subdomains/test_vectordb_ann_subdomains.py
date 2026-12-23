"""skills/domains/vectordb-ann/ ships as five subdomain plugins + bundle kpbot-vectordb-ann."""

from __future__ import annotations

import unittest

from tests.governance.subdomains._base import SubdomainSplitMixin, catalog_select


class VectordbAnnSubdomainSplit(SubdomainSplitMixin, unittest.TestCase):
    DOMAIN = "vectordb-ann"
    BUNDLE = "kpbot-vectordb-ann"
    EXPECTED_SUBDOMAINS = {
        "common": "kpbot-vectordb-common",
        "faiss": "kpbot-vectordb-faiss",
        "diskann": "kpbot-vectordb-diskann",
        "milvus": "kpbot-vectordb-milvus",
        "engines": "kpbot-vectordb-engines",
    }
    EXPECTED_PACKAGE_COUNTS = {
        "kpbot-vectordb-common": 5,
        "kpbot-vectordb-faiss": 21,
        "kpbot-vectordb-diskann": 3,
        "kpbot-vectordb-milvus": 3,
        "kpbot-vectordb-engines": 5,
    }
    EXPECTED_CLOSURES = {
        "kpbot-vectordb-common": {"kpbot-vectordb-common"},
        "kpbot-vectordb-milvus": {"kpbot-vectordb-milvus"},
        "kpbot-vectordb-faiss": {"kpbot-vectordb-common", "kpbot-vectordb-faiss"},
        "kpbot-vectordb-diskann": {"kpbot-vectordb-common", "kpbot-vectordb-diskann"},
        "kpbot-vectordb-engines": {"kpbot-vectordb-common", "kpbot-vectordb-engines"},
    }
    MAX_CLOSURE_CHARS = 3200
    BUNDLE_FULL_TOOLS = ("claude", "opencode", "codex", "dsh")
    CHECK_ALL_DOMAIN_MDS = True

    def test_bundle_dsh_deployment_exclusions(self) -> None:
        domain_ids = {s["id"] for s in self.skills if s.get("domain") == self.DOMAIN}
        claude_ids = {row[0] for row in catalog_select.load("claude", plugins=[self.BUNDLE])}
        dsh_ids = {row[0] for row in catalog_select.load("dsh", plugins=[self.BUNDLE])}
        self.assertEqual(len(domain_ids), 37)
        self.assertEqual(claude_ids, domain_ids)
        self.assertEqual(
            dsh_ids,
            claude_ids - {"vectordbbench-deploy", "pgvector-deploy", "openviking-deploy"},
        )


if __name__ == "__main__":
    unittest.main()
