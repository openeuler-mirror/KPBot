"""Guardrails for the customer-facing root INSTALL.md guide.

Ensures that:
- `INSTALL.md` exists, is clean UTF-8, and is shipped in `package.json` `files`;
- every one of the 87 packages in `catalog/packages.json` (74 plugins + 13
  bundles) is documented in `INSTALL.md` with accurate CLI platform support,
  public skill count and dependency list;
- every relative Markdown link in `INSTALL.md` resolves in the repository AND
  is covered by `package.json` `files` so unpacked npm tarballs have zero
  broken links.
"""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))

import plugin_governance  # noqa: E402

LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#]+)\)")
CLI_TOOLS = ("claude", "opencode", "codex", "dsh")


class CustomerInstallDocTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.install_md = REPO / "INSTALL.md"
        cls.text = cls.install_md.read_text(encoding="utf-8")
        cls.pkg_json = json.loads((REPO / "package.json").read_text(encoding="utf-8"))
        cls.skills = json.loads((REPO / "catalog" / "skills.json").read_text(encoding="utf-8"))["skills"]
        cls.packages = json.loads((REPO / "catalog" / "packages.json").read_text(encoding="utf-8"))["packages"]
        cls.marketplace = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))["plugins"]

    def test_shipped_in_npm_package_and_clean_utf8(self) -> None:
        self.assertIn("INSTALL.md", self.pkg_json.get("files", []))
        self.assertNotIn("\ufffd", self.text)
        self.assertIsNone(re.search(r"\?{2,}", self.text))
        self.assertEqual(len(self.packages), 87)
        self.assertEqual(len(self.marketplace), 85)

    def test_all_87_packages_documented_with_accurate_metadata(self) -> None:
        pub_counts: dict[str, int] = {}
        for s in self.skills:
            if s.get("visibility") != "internal":
                pkg = s["package"]
                pub_counts[pkg] = pub_counts.get(pkg, 0) + 1

        # Parse table rows keyed by leading `| `<pkg>` |`
        rows_by_pkg: dict[str, list[str]] = {}
        for line in self.text.splitlines():
            if not line.startswith("| `"):
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            m = re.fullmatch(r"`([a-z0-9-]+)`", cells[0])
            if m:
                rows_by_pkg[m.group(1)] = cells

        for pkg_name, pkg in self.packages.items():
            self.assertIn(f"`{pkg_name}`", self.text, f"missing package {pkg_name} in INSTALL.md")
            if pkg.get("kind") == "bundle":
                continue

            self.assertIn(pkg_name, rows_by_pkg, f"non-bundle plugin {pkg_name} missing from tables")
            cells = rows_by_pkg[pkg_name]
            # Skill count cell is either column 1 (core/tools tables) or column 2 (subdomain tables)
            cnt_cell = cells[2] if cells[1].startswith("[`") else cells[1]
            m_cnt = re.match(r"^(\d+)", cnt_cell)
            self.assertIsNotNone(m_cnt, f"{pkg_name}: bad count cell {cnt_cell!r}")
            self.assertEqual(int(m_cnt.group(1)), pub_counts.get(pkg_name, 0), pkg_name)

            expected_plats = " / ".join(f"`{t}`" for t in CLI_TOOLS if t in (pkg.get("platforms") or []))
            plat_cell = cells[4] if cells[1].startswith("[`") else cells[3]
            self.assertEqual(plat_cell, expected_plats, f"{pkg_name} platforms drift")

            deps = pkg.get("dependencies") or []
            expected_deps = "、".join(f"`{d}`" for d in deps) if deps else "无"
            dep_cell = cells[5] if (cells[1].startswith("[`") or len(cells) == 7) else cells[4]
            self.assertEqual(dep_cell, expected_deps, f"{pkg_name} dependencies drift")

        budget_by_pkg = {r[0]: r for r in plugin_governance.budget_rows(REPO)}
        for pkg_name, row in budget_by_pkg.items():
            cells = rows_by_pkg[pkg_name]
            tok_cell = cells[3] if cells[1].startswith("[`") else cells[2]
            self.assertEqual(tok_cell, f"~{row[4]} tok", f"{pkg_name} own approx_tokens drift")

        single_target_examples = (
            ("Faiss", "kpbot-vectordb-faiss"),
            ("vLLM", "kpbot-ai-vllm-serving"),
            ("MySQL", "kpbot-db-mysql"),
            ("Redis", "kpbot-db-redis"),
        )
        closure_vals = [budget_by_pkg[p][7] for _, p in single_target_examples]
        lo_k = round(min(closure_vals) / 1000, 1)
        hi_k = round(max(closure_vals) / 1000, 1)
        self.assertIn(f"约 {lo_k:.1f}k～{hi_k:.1f}k tokens", self.text)
        for label, pkg_name in single_target_examples:
            self.assertIn(f"{label} ~{budget_by_pkg[pkg_name][7]:,}", self.text)

    def test_marketplace_cli_syntax_and_url_consistent_with_readme(self) -> None:
        readme_text = (REPO / "README.md").read_text(encoding="utf-8")
        for doc_name, content in (("INSTALL.md", self.text), ("README.md", readme_text)):
            self.assertNotIn("--marketplace", content, f"{doc_name} uses invalid --marketplace option")
            self.assertNotIn("marketplace add https://atomgit.com/", content, f"{doc_name} has stale marketplace add URL")
            for m in re.finditer(r"claude plugins install\s+(\S+)", content):
                target = m.group(1)
                self.assertTrue(
                    target.endswith("@kpbot-marketplace"),
                    f"{doc_name}: expected <plugin>@kpbot-marketplace, got {target!r}",
                )

    def test_all_relative_links_resolve_in_repo_and_npm_tarball(self) -> None:
        shipped_entries = self.pkg_json.get("files", [])
        shipped_dirs = [e.rstrip("/") + "/" for e in shipped_entries if e.endswith("/")]
        shipped_files = {e for e in shipped_entries if not e.endswith("/")}

        for match in LINK_RE.finditer(self.text):
            target = match.group(1).strip()
            if not target or "://" in target or target.startswith("mailto:"):
                continue
            resolved = (REPO / target).resolve()
            self.assertTrue(resolved.exists(), f"INSTALL.md: broken link {target!r}")
            rel = resolved.relative_to(REPO.resolve()).as_posix()
            in_npm = rel in shipped_files or any(rel.startswith(d) for d in shipped_dirs)
            self.assertTrue(in_npm, f"INSTALL.md links to {rel!r}, which is not in package.json files")


if __name__ == "__main__":
    unittest.main()
