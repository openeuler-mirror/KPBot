"""skills/domains/compression-codec/ ships as two subdomain plugins + bundle kpbot-compression-codec.

Pins the compression-codec subdomain split (docs/governance/repo-structure.md section 1.2):

- every child of skills/domains/compression-codec/ is domain.yaml, DOMAIN.md or one
  of the two registered subdomain directories (model-entropy, general-codec);
- the 8 public skills map to kpbot-codec-model-entropy (5) and kpbot-codec-general (3),
  while uadk-accelerator-optimization (visibility: internal, parent: kpbot-app-tuner)
  lives in general-codec/ and continues to ship with app-tuner per R11;
- neither kpbot-codec-* subdomain plugin depends on app-tuner or code-optimizer;
- both kpbot-codec-* subdomain plugins (and their transitive closures) stay well
  within the ~4k token (~6000 char) budget;
- selective --plugins installs across all 6 platforms return exact expected skill sets,
  orchestrator domain-plugins.md indexes and code-optimizer plugin.json stay in sync,
  and all relative markdown links resolve cleanly.
"""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))

import catalog_select  # noqa: E402
import platform_yaml  # noqa: E402
import validate_catalog  # noqa: E402

CC_DIR = REPO / "skills" / "domains" / "compression-codec"
BUNDLE = "kpbot-compression-codec"
LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#\s]+)")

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


class CompressionCodecSubdomainSplit(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.skills = json.loads((REPO / "catalog/skills.json").read_text(encoding="utf-8"))["skills"]
        cls.packages = json.loads((REPO / "catalog/packages.json").read_text(encoding="utf-8"))["packages"]
        cls.marketplace = json.loads((REPO / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
        cls.registry = platform_yaml.parse((CC_DIR / "domain.yaml").read_text(encoding="utf-8"))
        cls.skills_by_id = {s["id"]: s for s in cls.skills}

    def test_domain_root_and_marketplace_registration(self) -> None:
        self.assertEqual(self.registry["domain"], "compression-codec")
        self.assertEqual(self.registry["bundle"]["plugin"], BUNDLE)
        subs = set(self.registry["subdomains"].keys())
        self.assertEqual(subs, {"model-entropy", "general-codec"})
        self.assertEqual(self.registry["subdomains"]["model-entropy"]["plugin"], "kpbot-codec-model-entropy")
        self.assertEqual(self.registry["subdomains"]["general-codec"]["plugin"], "kpbot-codec-general")

        for child in CC_DIR.iterdir():
            if child.name.startswith("."):
                continue
            if child.is_file():
                self.assertIn(child.name, {"domain.yaml", "DOMAIN.md"})
            else:
                self.assertIn(child.name, subs)
                self.assertTrue((child / "DOMAIN.md").is_file(), child)
                self.assertTrue((child / ".claude-plugin" / "plugin.json").is_file(), child)

        bundle = self.packages[BUNDLE]
        self.assertEqual(bundle["kind"], "bundle")
        self.assertEqual(
            set(bundle["dependencies"]),
            {"kpbot-codec-general", "kpbot-codec-model-entropy"},
        )

        mp_names = {p["name"] for p in self.marketplace["plugins"]}
        self.assertTrue(
            {BUNDLE, "kpbot-codec-model-entropy", "kpbot-codec-general"}.issubset(mp_names)
        )

    def test_exact_skill_membership_and_internal_parent_rule(self) -> None:
        cc_skills = [s for s in self.skills if s.get("domain") == "compression-codec"]
        self.assertEqual(len(cc_skills), 9)

        me_ids = {s["id"] for s in cc_skills if s.get("package") == "kpbot-codec-model-entropy"}
        gc_ids = {s["id"] for s in cc_skills if s.get("package") == "kpbot-codec-general"}
        self.assertEqual(me_ids, EXPECTED_MODEL_ENTROPY)
        self.assertEqual(gc_ids, EXPECTED_GENERAL_PUBLIC)

        for sid in EXPECTED_MODEL_ENTROPY:
            entry = self.skills_by_id[sid]
            self.assertEqual(entry["subdomain"], "model-entropy")
            self.assertTrue(
                entry["source"].startswith("skills/domains/compression-codec/model-entropy/"),
                entry["source"],
            )

        for sid in EXPECTED_GENERAL_PUBLIC:
            entry = self.skills_by_id[sid]
            self.assertEqual(entry["subdomain"], "general-codec")
            self.assertTrue(
                entry["source"].startswith("skills/domains/compression-codec/general-codec/"),
                entry["source"],
            )

        # R11: internal child of kpbot-app-tuner lives in general-codec/ and ships with app-tuner
        uadk = self.skills_by_id["uadk-accelerator-optimization"]
        self.assertEqual(uadk["domain"], "compression-codec")
        self.assertEqual(uadk["subdomain"], "general-codec")
        self.assertEqual(uadk["visibility"], "internal")
        self.assertEqual(uadk["parent"], "kpbot-app-tuner")
        self.assertEqual(uadk["package"], "app-tuner")
        self.assertEqual(
            uadk["source"],
            "skills/domains/compression-codec/general-codec/uadk-accelerator-optimization/",
        )

        # None of the 8 public compression-codec skills remain in code-optimizer
        co_ids = {s["id"] for s in self.skills if s.get("package") == "code-optimizer"}
        self.assertTrue(co_ids.isdisjoint(ALL_PUBLIC_CODEC))

        # Generated orchestrator domain-plugins.md indexes list both codec plugins,
        # and moved-out OpenZL keywords are cleaned from code-optimizer plugin.json
        for wf in ("kpbot-app-tuner", "kpbot-code-optimizer"):
            idx = (
                REPO / "skills" / "workflows" / wf / "references" / "domain-plugins.md"
            ).read_text(encoding="utf-8")
            self.assertIn("`kpbot-codec-model-entropy`", idx)
            self.assertIn("`kpbot-codec-general`", idx)
            self.assertIn("`kpbot-compression-codec`", idx)

        co_pjson = json.loads(
            (REPO / "skills/packages/code-optimizer/.claude-plugin/plugin.json").read_text(encoding="utf-8")
        )
        for moved_kw in ("openzl", "compression", "entropy", "entropy-coding", "huffman", "fse", "lossless"):
            self.assertNotIn(moved_kw, co_pjson.get("keywords", []))
        self.assertNotIn("OpenZL", co_pjson.get("description", ""))

    def test_no_monolith_dependency_and_token_budgets(self) -> None:
        for plugin, max_chars in (("kpbot-codec-model-entropy", 2000), ("kpbot-codec-general", 1000)):
            closure = catalog_select.resolve_plugins(self.packages, [plugin])
            self.assertEqual(closure, {plugin})
            self.assertNotIn("app-tuner", closure)
            self.assertNotIn("code-optimizer", closure)

            own_chars = sum(
                validate_catalog.frontmatter_description_chars(REPO / s["source"] / "SKILL.md")
                for s in self.skills
                if s.get("package") == plugin and s.get("visibility") != "internal"
            )
            self.assertGreater(own_chars, 0)
            self.assertLessEqual(own_chars, max_chars, f"{plugin} chars={own_chars}")

    def test_selective_install_sets_and_markdown_links(self) -> None:
        for tool in ("claude", "opencode", "codex", "dsh", "trae", "workbuddy"):
            me_selected = {
                row[0] for row in catalog_select.load(tool, plugins=["kpbot-codec-model-entropy"])
            }
            self.assertEqual(me_selected, EXPECTED_MODEL_ENTROPY, tool)

            gc_selected = {
                row[0] for row in catalog_select.load(tool, plugins=["kpbot-codec-general"])
            }
            self.assertEqual(gc_selected, EXPECTED_GENERAL_PUBLIC, tool)

            bundle_selected = {
                row[0] for row in catalog_select.load(tool, plugins=[BUNDLE])
            }
            self.assertEqual(bundle_selected, ALL_PUBLIC_CODEC, tool)

        app_tuner_claude = {row[0] for row in catalog_select.load("claude", plugins=["app-tuner"])}
        self.assertIn("uadk-accelerator-optimization", app_tuner_claude)

        docs = [
            CC_DIR / "DOMAIN.md",
            CC_DIR / "model-entropy" / "DOMAIN.md",
            CC_DIR / "general-codec" / "DOMAIN.md",
            REPO / "README.md",
            REPO / "docs" / "code-optimizer" / "README.md",
            REPO / "docs" / "governance" / "repo-structure.md",
        ]
        for doc in docs:
            text = doc.read_text(encoding="utf-8")
            for m in LINK_RE.finditer(text):
                target = m.group(1)
                if "://" in target or target.startswith("mailto:"):
                    continue
                self.assertTrue((doc.parent / target).exists(), f"{doc}: broken link {target}")


if __name__ == "__main__":
    unittest.main()
