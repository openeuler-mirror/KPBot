"""skills/domains/bigdata-stream/ ships as seven subdomain plugins + bundle kpbot-bigdata-stream."""

from __future__ import annotations

import unittest

from tests.governance.subdomains._base import SubdomainSplitMixin


class BigdataStreamSubdomainSplit(SubdomainSplitMixin, unittest.TestCase):
    DOMAIN = "bigdata-stream"
    BUNDLE = "kpbot-bigdata-stream"
    EXPECTED_SUBDOMAINS = {
        "flink-velox-env": "kpbot-bigdata-flink-velox-env",
        "flink-velox-install": "kpbot-bigdata-flink-velox-install",
        "flink-nexmark": "kpbot-bigdata-flink-nexmark",
        "flink-native": "kpbot-bigdata-flink-native",
        "columnar-sql": "kpbot-bigdata-columnar-sql",
        "kafka": "kpbot-bigdata-kafka",
        "sra-dag": "kpbot-bigdata-sra",
    }
    EXPECTED_PACKAGE_COUNTS = {
        "kpbot-bigdata-flink-velox-env": 10,
        "kpbot-bigdata-flink-velox-install": 5,
        "kpbot-bigdata-flink-nexmark": 6,
        "kpbot-bigdata-flink-native": 5,
        "kpbot-bigdata-columnar-sql": 15,
        "kpbot-bigdata-kafka": 3,
        "kpbot-bigdata-sra": 2,
    }
    EXPECTED_CLOSURES = {
        "kpbot-bigdata-flink-velox-install": {
            "kpbot-bigdata-flink-velox-install",
            "kpbot-bigdata-flink-velox-env",
        },
    }
    BUNDLE_FULL_TOOLS = ("claude",)
    EXTRA_LINK_DOCS = ("skills/domains/simd-codegen/DOMAIN.md",)

    def test_rehomed_codegen_skills(self) -> None:
        for sid in ("codegen-interface-threading", "codegen-openmp-integration", "codegen-semantic-path-split"):
            self.assertEqual(self.skills_by_id[sid]["domain"], "simd-codegen")
            self.assertEqual(self.skills_by_id[sid].get("subdomain"), "gemm-codegen")
            self.assertEqual(self.skills_by_id[sid]["package"], "kpbot-simd-gemm-codegen")


if __name__ == "__main__":
    unittest.main()
