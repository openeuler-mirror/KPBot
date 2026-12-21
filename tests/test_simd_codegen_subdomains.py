"""skills/domains/simd-codegen/ ships as four subdomain plugins + bundle kpbot-simd-codegen.

Pins the simd-codegen subdomain split (docs/governance/repo-structure.md section 1.2):

- every child of skills/domains/simd-codegen/ is domain.yaml, DOMAIN.md or one
  of the four registered subdomain directories (loop-vectorization, gemm-codegen,
  data-formats, media-containers);
- code-optimizer declares kpbot-simd-loop-vec as a plugin dependency so the core
  C/C++ optimization pipeline retains all 12 general loop/SIMD skills out of the
  box, while none of the four kpbot-simd-* plugins depends on app-tuner or
  code-optimizer;
- multimedia-code-optimizer remains restricted to claude and workbuddy across
  both full and selective --plugins installs;
- every kpbot-simd-* plugin stays well within the ~4k token (~6000 char) own
  description budget, all Docker case.yaml context/dockerfile/COPY paths resolve
  against skills/, and all relative markdown links resolve cleanly.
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

SC_DIR = REPO / "skills" / "domains" / "simd-codegen"
BUNDLE = "kpbot-simd-codegen"
LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#\s]+)")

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


class SimdCodegenSubdomainSplit(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.skills = json.loads((REPO / "catalog/skills.json").read_text(encoding="utf-8"))["skills"]
        cls.packages = json.loads((REPO / "catalog/packages.json").read_text(encoding="utf-8"))["packages"]
        cls.marketplace = json.loads((REPO / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
        cls.registry = platform_yaml.parse((SC_DIR / "domain.yaml").read_text(encoding="utf-8"))
        cls.skills_by_id = {s["id"]: s for s in cls.skills}

    def test_domain_root_and_marketplace_registration(self) -> None:
        self.assertEqual(self.registry["domain"], "simd-codegen")
        self.assertEqual(self.registry["bundle"]["plugin"], BUNDLE)
        subs = set(self.registry["subdomains"].keys())
        self.assertEqual(subs, set(SUBDOMAIN_EXPECTATIONS))

        for child in SC_DIR.iterdir():
            if child.name.startswith("."):
                continue
            if child.is_file():
                self.assertIn(child.name, {"domain.yaml", "DOMAIN.md"})
            else:
                self.assertIn(child.name, subs)
                self.assertTrue((child / "DOMAIN.md").is_file(), child)
                self.assertTrue((child / ".claude-plugin" / "plugin.json").is_file(), child)

        expected_plugins = {p for p, _ in SUBDOMAIN_EXPECTATIONS.values()}
        bundle = self.packages[BUNDLE]
        self.assertEqual(bundle["kind"], "bundle")
        self.assertEqual(set(bundle["dependencies"]), expected_plugins)

        mp_names = {p["name"] for p in self.marketplace["plugins"]}
        self.assertTrue((expected_plugins | {BUNDLE}).issubset(mp_names))

    def test_exact_skill_membership_and_code_optimizer_dependency(self) -> None:
        sc_skills = [s for s in self.skills if s.get("domain") == "simd-codegen"]
        self.assertEqual(len(sc_skills), 25)

        all_sc_ids = set()
        for sub, (plugin, expected_ids) in SUBDOMAIN_EXPECTATIONS.items():
            self.assertEqual(self.registry["subdomains"][sub]["plugin"], plugin)
            actual_ids = {s["id"] for s in sc_skills if s.get("package") == plugin}
            self.assertEqual(actual_ids, expected_ids, plugin)
            all_sc_ids |= expected_ids
            for sid in expected_ids:
                entry = self.skills_by_id[sid]
                self.assertEqual(entry["subdomain"], sub)
                self.assertEqual(entry["source"], f"skills/domains/simd-codegen/{sub}/{sid}/")

        # code-optimizer retains kpbot-simd-loop-vec via plugin dependency, not direct package ownership
        co_ids = {s["id"] for s in self.skills if s.get("package") == "code-optimizer"}
        self.assertTrue(co_ids.isdisjoint(all_sc_ids))
        co_closure = catalog_select.resolve_plugins(self.packages, ["code-optimizer"])
        self.assertIn("kpbot-simd-loop-vec", co_closure)
        for vertical in ("kpbot-simd-gemm-codegen", "kpbot-simd-data-formats", "kpbot-simd-media-containers"):
            self.assertNotIn(vertical, co_closure)

        for wf in ("kpbot-app-tuner", "kpbot-code-optimizer"):
            idx = (
                REPO / "skills" / "workflows" / wf / "references" / "domain-plugins.md"
            ).read_text(encoding="utf-8")
            for plugin, _ in SUBDOMAIN_EXPECTATIONS.values():
                self.assertIn(f"`{plugin}`", idx)
            self.assertIn(f"`{BUNDLE}`", idx)

    def test_no_monolith_dependency_and_token_budgets(self) -> None:
        self.assertEqual(
            catalog_select.resolve_plugins(self.packages, ["kpbot-simd-loop-vec"]),
            {"kpbot-simd-loop-vec"},
        )
        self.assertEqual(
            catalog_select.resolve_plugins(self.packages, ["kpbot-simd-gemm-codegen"]),
            {"kpbot-simd-gemm-codegen"},
        )
        self.assertEqual(
            catalog_select.resolve_plugins(self.packages, ["kpbot-simd-media-containers"]),
            {"kpbot-simd-media-containers"},
        )
        self.assertEqual(
            catalog_select.resolve_plugins(self.packages, ["kpbot-simd-data-formats"]),
            {
                "kpbot-simd-data-formats",
                "kpbot-tools-ab-bench",
                "kpbot-tools-microarch",
                "kpbot-tools-profiling",
            },
        )

        for _sub, (plugin, _expected) in SUBDOMAIN_EXPECTATIONS.items():
            closure = catalog_select.resolve_plugins(self.packages, [plugin])
            self.assertNotIn("app-tuner", closure, plugin)
            self.assertNotIn("code-optimizer", closure, plugin)

            own_chars = sum(
                validate_catalog.frontmatter_description_chars(REPO / s["source"] / "SKILL.md")
                for s in self.skills
                if s.get("package") == plugin and s.get("visibility") != "internal"
            )
            self.assertGreater(own_chars, 0)
            self.assertLessEqual(own_chars, 2500, f"{plugin} own_chars={own_chars}")

    def test_selective_installs_platform_exclusions_links_and_docker_cases(self) -> None:
        for tool in ("claude", "opencode", "codex", "dsh", "trae", "workbuddy"):
            loop_sel = {row[0] for row in catalog_select.load(tool, plugins=["kpbot-simd-loop-vec"])}
            self.assertEqual(loop_sel, EXPECTED_LOOP_VEC, tool)

            gemm_sel = {row[0] for row in catalog_select.load(tool, plugins=["kpbot-simd-gemm-codegen"])}
            self.assertEqual(gemm_sel, EXPECTED_GEMM_CODEGEN, tool)

            media_sel = {row[0] for row in catalog_select.load(tool, plugins=["kpbot-simd-media-containers"])}
            if tool in ("claude", "workbuddy"):
                self.assertEqual(media_sel, EXPECTED_MEDIA_CONTAINERS, tool)
            else:
                self.assertEqual(media_sel, EXPECTED_MEDIA_CONTAINERS - {"multimedia-code-optimizer"}, tool)

        # Verify relative markdown links resolve
        docs = [
            SC_DIR / "DOMAIN.md",
            *(SC_DIR / sub / "DOMAIN.md" for sub in SUBDOMAIN_EXPECTATIONS),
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

        # Verify Docker case.yaml context + dockerfile + COPY paths resolve against skills/
        docker_checked = 0
        for case_yaml in sorted(SC_DIR.rglob("case.yaml")):
            txt = case_yaml.read_text(encoding="utf-8")
            ctx_m = re.search(r"^\s*context:\s*(\S+)", txt, re.M)
            df_m = re.search(r"^\s*dockerfile:\s*(\S+)", txt, re.M)
            if not ctx_m or not df_m:
                continue
            docker_checked += 1
            ctx_dir = (case_yaml.parent / ctx_m.group(1)).resolve()
            self.assertEqual(ctx_dir, (REPO / "skills").resolve(), case_yaml)
            dockerfile = ctx_dir / df_m.group(1)
            self.assertTrue(dockerfile.is_file(), f"{case_yaml}: missing {dockerfile}")
            for copy_m in re.finditer(r"^COPY\s+(\S+)\s+\S+", dockerfile.read_text(encoding="utf-8"), re.M):
                src = copy_m.group(1)
                if not src.startswith("--"):
                    self.assertTrue((ctx_dir / src).exists(), f"{dockerfile}: missing COPY source {src}")
        self.assertEqual(docker_checked, 6)

    def test_cross_domain_isa_script_and_no_stale_same_plugin_prose(self) -> None:
        import subprocess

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
            txt = (SC_DIR / "data-formats" / skill_id / "SKILL.md").read_text(encoding="utf-8")
            self.assertNotIn("同插件的 `apply-vectorization`", txt)
            self.assertIn("kpbot-simd-loop-vec", txt)


if __name__ == "__main__":
    unittest.main()
