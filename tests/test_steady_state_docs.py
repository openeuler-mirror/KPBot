"""Steady-state layout and plugin overview documentation guardrails.

Verifies that:
- zero legacy `skills/<plugin>/skills/<group>/<skill>` layout directories remain
  (only standalone single-skill plugins under `skills/public/<plugin>/skills/<plugin>/`);
- the 12 split domains (56 subdomain plugins + 12 domain bundles), 3 flat core
  foundation domains, and 10 shared tool plugins (+ `kpbot-tools` bundle) match
  the steady-state inventory documented in `docs/governance/repo-structure.md`,
  `README.md` and `docs/code-optimizer/README.md`;
- all relative Markdown links across `README.md`, `docs/governance/repo-structure.md`,
  `docs/app-tuner/README.md` and `docs/code-optimizer/README.md` resolve cleanly.
"""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))

import build_catalog  # noqa: E402
import validate_catalog  # noqa: E402

LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#]+)\)")


class SteadyStateArchitectureDocsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.skills = json.loads((REPO / "catalog" / "skills.json").read_text(encoding="utf-8"))["skills"]
        cls.packages = json.loads((REPO / "catalog" / "packages.json").read_text(encoding="utf-8"))["packages"]

    def test_no_legacy_monolith_skill_tree_remains(self) -> None:
        for s in self.skills:
            src = s["source"]
            self.assertTrue(
                src.startswith(("skills/domains/", "skills/tools/", "skills/workflows/", "skills/public/")),
                f"unexpected legacy skill source path: {src}",
            )
        for legacy_dir in ("code-optimizer", "app-tuner"):
            self.assertFalse((REPO / "skills" / legacy_dir).exists(), legacy_dir)
            self.assertFalse((REPO / "Plugins").exists())

    def test_steady_state_plugin_and_bundle_inventory_matches_docs(self) -> None:
        regs = dict((d.name, data) for d, data in build_catalog.domain_registries())
        self.assertEqual(len(regs), 12)
        subdomain_count = sum(len(data.get("subdomains") or {}) for data in regs.values())
        self.assertEqual(subdomain_count, 56)

        all_domains = {d.name for d in (REPO / "skills" / "domains").iterdir() if d.is_dir()}
        self.assertEqual(all_domains - set(regs), {"compiler-toolchain", "knowledge-meta", "os-system-tuning"})

        _, tools_reg = build_catalog.tools_registry()
        self.assertEqual(len(tools_reg.get("plugins") or {}), 10)

        bundles = sorted(name for name, pkg in self.packages.items() if (pkg or {}).get("kind") == "bundle")
        self.assertEqual(len(bundles), 13)

        repo_struct = (REPO / "docs" / "governance" / "repo-structure.md").read_text(encoding="utf-8")
        root_readme = (REPO / "README.md").read_text(encoding="utf-8")
        co_readme = (REPO / "docs" / "code-optimizer" / "README.md").read_text(encoding="utf-8")

        for bundle in bundles:
            self.assertIn(f"`{bundle}`", repo_struct, bundle)
            self.assertIn(f"`{bundle}`", root_readme, bundle)

        # Obsolete dual-track / pre-refactor prose must not regress
        self.assertNotIn("目录按新旧两种布局并存", repo_struct)
        self.assertNotIn("类型只作约定，不做 CI 强校验", repo_struct)
        for skill_type in sorted(validate_catalog.TYPES):
            self.assertIn(f"| `{skill_type}` |", repo_struct, f"missing skill type {skill_type} in repo-structure.md §3")
        internal_count = sum(1 for s in self.skills if s.get("visibility") == "internal")
        self.assertIn(f"当前共 {internal_count} 个", repo_struct)
        self.assertNotIn("code-optimizer/            # 代码优化插件 (104 skills)", root_readme)
        self.assertNotIn("catalog/\n  ├── .claude-plugin", root_readme)
        self.assertNotIn("Apache-2.0", co_readme)
        self.assertIn("Mulan PSL v2", co_readme)

        marketplace = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual(len(self.packages), 87)
        self.assertEqual(len(marketplace.get("plugins") or []), 85)
        mp_categories = {p["name"]: p.get("category") for p in marketplace.get("plugins") or []}
        core_table_m = re.search(
            r"### 核心工作流与独立插件\s+\|[^\n]+\n\|[-| ]+\n((?:\|[^\n]+\n)+)",
            root_readme,
        )
        self.assertIsNotNone(core_table_m)
        rows = [line.strip() for line in core_table_m.group(1).strip().splitlines() if line.strip()]
        self.assertEqual(len(rows), 8)
        for row in rows:
            cells = [c.strip() for c in row.strip("|").split("|")]
            name_m = re.search(r"\*\*\[([^\]]+)\]", cells[0])
            self.assertIsNotNone(name_m, row)
            pkg_name, cat = name_m.group(1), cells[1]
            if pkg_name in mp_categories:
                self.assertEqual(cat, mp_categories[pkg_name], pkg_name)
            else:
                self.assertEqual(cat, "—", pkg_name)

    def test_all_relative_links_in_top_level_architecture_docs_resolve(self) -> None:
        docs = [REPO / "README.md", *sorted((REPO / "docs").rglob("*.md"))]
        for doc in docs:
            text = doc.read_text(encoding="utf-8")
            self.assertNotIn("gitcode.com/mxj1314", text, f"{doc}: personal fork URL leaked")
            for match in LINK_RE.finditer(text):
                target = match.group(1).strip()
                if not target or "://" in target or target.startswith("mailto:"):
                    continue
                target_path = target.split()[0]
                self.assertTrue((doc.parent / target_path).exists(), f"{doc}: broken link {target!r}")

    def test_core_manifest_and_plugin_homepages_converged(self) -> None:
        co_manifest = json.loads(
            (REPO / "skills" / "packages" / "code-optimizer" / ".claude-plugin" / "plugin.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(
            co_manifest.get("dependencies"),
            self.packages["code-optimizer"].get("dependencies"),
        )
        for split_out_keyword in ("VSAG", "DiskANN", "pgvector", "TensorFlow 纯 CPU"):
            self.assertNotIn(split_out_keyword, co_manifest.get("description", ""))

        for manifest_path in sorted((REPO / "skills").rglob(".claude-plugin/plugin.json")):
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            homepage = data.get("homepage")
            if homepage:
                self.assertTrue(
                    homepage.startswith("https://gitcode.com/openeuler/KPBot"),
                    f"{manifest_path}: unexpected homepage {homepage!r}",
                )


        self.assertTrue(
            all(
                (manifest_path.read_text(encoding="utf-8"))
                for manifest_path in [REPO / "docs" / "governance" / "repo-structure.md"]
            )
        )

    def test_docs_root_holds_only_four_organized_subdirectories(self) -> None:
        docs_root = REPO / "docs"
        children = {p.name for p in docs_root.iterdir() if not p.name.startswith(".")}
        self.assertEqual(children, {"app-tuner", "code-optimizer", "governance", "platforms"})
        for child in children:
            self.assertTrue((docs_root / child).is_dir(), child)
        expected_governance = {
            "STANDARDS.md",
            "agent-case-security-notes.md",
            "case-spec.md",
            "repo-structure.md",
            "skill-manifest-schema.md",
            "skills-development-guide.md",
        }
        expected_platforms = {
            "codex.md",
            "dsh-validation.md",
            "dsh.md",
            "platform-adapters.md",
        }
        self.assertEqual({p.name for p in (docs_root / "governance").glob("*.md")}, expected_governance)
        self.assertEqual({p.name for p in (docs_root / "platforms").glob("*.md")}, expected_platforms)
        for retired in ("roadmap.md", "overlay-convergence.md", "dpdk-tuning-runbook.md", "kitex"):
            self.assertFalse((docs_root / retired).exists(), retired)


if __name__ == "__main__":
    unittest.main()
