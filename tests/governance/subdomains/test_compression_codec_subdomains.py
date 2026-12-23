"""skills/domains/compression-codec/ ships as two subdomain plugins + bundle kpbot-compression-codec."""

from __future__ import annotations

import json
import unittest

from tests.governance.subdomains._base import ALL_PLATFORMS, REPO, SubdomainSplitMixin, catalog_select

EXPECTED_MODEL_ENTROPY = {
    "fp8-lossless-compression-selection",
    "openzl-bench-protocol",
    "openzl-compression-tuning",
    "zipnn-bench-protocol",
    "zipnn-compression-optimization",
}
EXPECTED_GENERAL_PUBLIC = {
    "kpbot-isa-l-crc32-optimization",
    "kpbot-isa-l-gzip-inflate-optimization",
    "lz4-hash-candidate-optimization",
}
ALL_PUBLIC_CODEC = EXPECTED_MODEL_ENTROPY | EXPECTED_GENERAL_PUBLIC


class CompressionCodecSubdomainSplit(SubdomainSplitMixin, unittest.TestCase):
    DOMAIN = "compression-codec"
    BUNDLE = "kpbot-compression-codec"
    EXPECTED_SUBDOMAINS = {
        "model-entropy": "kpbot-codec-model-entropy",
        "general-codec": "kpbot-codec-general",
    }
    EXPECTED_CLOSURES = {
        "kpbot-codec-model-entropy": {"kpbot-codec-model-entropy"},
        "kpbot-codec-general": {"kpbot-codec-general"},
    }
    PLUGIN_OWN_CHAR_LIMITS = {
        "kpbot-codec-model-entropy": 2000,
        "kpbot-codec-general": 1000,
    }
    CHECK_ORCHESTRATOR_INDEXES = True
    EXTRA_LINK_DOCS = (
        "README.md",
        "docs/code-optimizer/README.md",
        "docs/governance/repo-structure.md",
    )

    def test_exact_skill_membership_and_internal_parent_rule(self) -> None:
        cc_skills = [s for s in self.skills if s.get("domain") == self.DOMAIN]
        self.assertEqual(len(cc_skills), 9)

        me_ids = {s["id"] for s in cc_skills if s.get("package") == "kpbot-codec-model-entropy"}
        gc_ids = {s["id"] for s in cc_skills if s.get("package") == "kpbot-codec-general"}
        self.assertEqual(me_ids, EXPECTED_MODEL_ENTROPY)
        self.assertEqual(gc_ids, EXPECTED_GENERAL_PUBLIC)

        for sid in EXPECTED_MODEL_ENTROPY:
            entry = self.skills_by_id[sid]
            self.assertEqual(entry["subdomain"], "model-entropy")
            self.assertTrue(entry["source"].startswith("skills/domains/compression-codec/model-entropy/"), entry["source"])

        for sid in EXPECTED_GENERAL_PUBLIC:
            entry = self.skills_by_id[sid]
            self.assertEqual(entry["subdomain"], "general-codec")
            self.assertTrue(entry["source"].startswith("skills/domains/compression-codec/general-codec/"), entry["source"])

        # R11: internal child of kpbot-app-tuner lives in general-codec/ and ships with app-tuner
        uadk = self.skills_by_id["uadk-accelerator-optimization"]
        self.assertEqual(
            (uadk["domain"], uadk["subdomain"], uadk["visibility"], uadk["parent"], uadk["package"]),
            ("compression-codec", "general-codec", "internal", "kpbot-app-tuner", "app-tuner"),
        )
        self.assertEqual(uadk["source"], "skills/domains/compression-codec/general-codec/uadk-accelerator-optimization/")

        co_ids = {s["id"] for s in self.skills if s.get("package") == "code-optimizer"}
        self.assertTrue(co_ids.isdisjoint(ALL_PUBLIC_CODEC))

        co_pjson = json.loads(
            (REPO / "skills/packages/code-optimizer/.claude-plugin/plugin.json").read_text(encoding="utf-8")
        )
        for moved_kw in ("openzl", "compression", "entropy", "entropy-coding", "huffman", "fse", "lossless"):
            self.assertNotIn(moved_kw, co_pjson.get("keywords", []))
        self.assertNotIn("OpenZL", co_pjson.get("description", ""))

    def test_selective_install_sets(self) -> None:
        for tool in ALL_PLATFORMS:
            self.assertEqual(
                {row[0] for row in catalog_select.load(tool, plugins=["kpbot-codec-model-entropy"])},
                EXPECTED_MODEL_ENTROPY,
                tool,
            )
            self.assertEqual(
                {row[0] for row in catalog_select.load(tool, plugins=["kpbot-codec-general"])},
                EXPECTED_GENERAL_PUBLIC,
                tool,
            )
            self.assertEqual(
                {row[0] for row in catalog_select.load(tool, plugins=[self.BUNDLE])},
                ALL_PUBLIC_CODEC,
                tool,
            )
        app_tuner_claude = {row[0] for row in catalog_select.load("claude", plugins=["app-tuner"])}
        self.assertIn("uadk-accelerator-optimization", app_tuner_claude)


if __name__ == "__main__":
    unittest.main()
