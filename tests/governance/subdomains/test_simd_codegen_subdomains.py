"""skills/domains/simd-codegen/ ships as four subdomain plugins + bundle kpbot-simd-codegen."""

from __future__ import annotations

import subprocess
import unittest

from tests.governance.subdomains._base import ALL_PLATFORMS, REPO, SubdomainSplitMixin, catalog_select

EXPECTED_LOOP_VEC = {
    "apply-vectorization",
    "asm-optimization",
    "branch-elimination",
    "loop-unrolling",
    "memory-access-optimization",
    "operation-fusion",
    "parallel-accumulator",
    "precision-transform",
    "prefetch-optimization",
    "scalar-vector-hybrid",
    "source-transform-autovec",
    "special-case-optimization",
}
EXPECTED_GEMM_CODEGEN = {
    "brgemm-optimization",
    "codegen-interface-threading",
    "codegen-openmp-integration",
    "codegen-semantic-path-split",
    "sme-small-m-fused-read",
}
EXPECTED_DATA_FORMATS = {
    "lance-bp-neon-optimize",
    "lance-rle-sve-optimize",
    "protobuf-optimization",
    "simdjson-optimization",
    "utf8-validation-neon",
}
EXPECTED_MEDIA_CONTAINERS = {
    "generic-timer-optimization",
    "hashmap-optimization",
    "multimedia-code-optimizer",
}
SUBDOMAIN_EXPECTATIONS = {
    "loop-vectorization": ("kpbot-simd-loop-vec", EXPECTED_LOOP_VEC),
    "gemm-codegen": ("kpbot-simd-gemm-codegen", EXPECTED_GEMM_CODEGEN),
    "data-formats": ("kpbot-simd-data-formats", EXPECTED_DATA_FORMATS),
    "media-containers": ("kpbot-simd-media-containers", EXPECTED_MEDIA_CONTAINERS),
}


class SimdCodegenSubdomainSplit(SubdomainSplitMixin, unittest.TestCase):
    DOMAIN = "simd-codegen"
    BUNDLE = "kpbot-simd-codegen"
    EXPECTED_SUBDOMAINS = {sub: pkg for sub, (pkg, _) in SUBDOMAIN_EXPECTATIONS.items()}
    EXPECTED_CLOSURES = {
        "kpbot-simd-loop-vec": {"kpbot-simd-loop-vec"},
        "kpbot-simd-gemm-codegen": {"kpbot-simd-gemm-codegen"},
        "kpbot-simd-media-containers": {"kpbot-simd-media-containers"},
        "kpbot-simd-data-formats": {
            "kpbot-simd-data-formats",
            "kpbot-tools-ab-bench",
            "kpbot-tools-microarch",
            "kpbot-tools-profiling",
        },
    }
    MAX_OWN_CHARS = 2500
    CHECK_ORCHESTRATOR_INDEXES = True
    EXTRA_LINK_DOCS = (
        "README.md",
        "docs/code-optimizer/README.md",
        "docs/governance/repo-structure.md",
    )
    CHECK_DOCKER_CASES = True
    EXPECTED_DOCKER_CASES = 6

    def test_exact_skill_membership_and_code_optimizer_dependency(self) -> None:
        sc_skills = [s for s in self.skills if s.get("domain") == self.DOMAIN]
        self.assertEqual(len(sc_skills), 25)

        all_sc_ids: set[str] = set()
        for sub, (plugin, expected_ids) in SUBDOMAIN_EXPECTATIONS.items():
            actual_ids = {s["id"] for s in sc_skills if s.get("package") == plugin}
            self.assertEqual(actual_ids, expected_ids, plugin)
            all_sc_ids |= expected_ids
            for sid in expected_ids:
                entry = self.skills_by_id[sid]
                self.assertEqual(entry["subdomain"], sub)
                self.assertEqual(entry["source"], f"skills/domains/simd-codegen/{sub}/{sid}/")

        co_ids = {s["id"] for s in self.skills if s.get("package") == "code-optimizer"}
        self.assertTrue(co_ids.isdisjoint(all_sc_ids))
        co_closure = catalog_select.resolve_plugins(self.packages, ["code-optimizer"])
        self.assertIn("kpbot-simd-loop-vec", co_closure)
        for vertical in ("kpbot-simd-gemm-codegen", "kpbot-simd-data-formats", "kpbot-simd-media-containers"):
            self.assertNotIn(vertical, co_closure)

    def test_selective_installs_and_platform_exclusions(self) -> None:
        for tool in ALL_PLATFORMS:
            self.assertEqual(
                {row[0] for row in catalog_select.load(tool, plugins=["kpbot-simd-loop-vec"])},
                EXPECTED_LOOP_VEC,
                tool,
            )
            self.assertEqual(
                {row[0] for row in catalog_select.load(tool, plugins=["kpbot-simd-gemm-codegen"])},
                EXPECTED_GEMM_CODEGEN,
                tool,
            )
            media_sel = {row[0] for row in catalog_select.load(tool, plugins=["kpbot-simd-media-containers"])}
            if tool in ("claude", "workbuddy"):
                self.assertEqual(media_sel, EXPECTED_MEDIA_CONTAINERS, tool)
            else:
                self.assertEqual(media_sel, EXPECTED_MEDIA_CONTAINERS - {"multimedia-code-optimizer"}, tool)

    def test_cross_domain_isa_script_and_no_stale_same_plugin_prose(self) -> None:
        isa_test = (
            REPO
            / "skills"
            / "domains"
            / "knowledge-meta"
            / "kunpeng-microarch"
            / "scripts"
            / "test_target_isa_capabilities.sh"
        )
        res = subprocess.run(["bash", str(isa_test)], capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, res.stderr or res.stdout)

        for skill_id in ("lance-bp-neon-optimize", "lance-rle-sve-optimize"):
            txt = (self.domain_dir / "data-formats" / skill_id / "SKILL.md").read_text(encoding="utf-8")
            self.assertNotIn("同插件的 `apply-vectorization`", txt)
            self.assertIn("kpbot-simd-loop-vec", txt)


if __name__ == "__main__":
    unittest.main()
