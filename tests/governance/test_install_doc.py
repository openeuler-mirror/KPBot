"""Guardrails for the customer-facing root INSTALL.md guide.

Ensures that:
- `INSTALL.md` exists, is clean UTF-8, and is shipped in `package.json` `files`;
- every one of the 88 packages in `catalog/packages.json` (75 plugins + 13
  bundles) is documented in `INSTALL.md` with accurate CLI platform support,
  public skill count and dependency list;
- every relative Markdown link in `INSTALL.md` resolves in the repository AND
  is covered by `package.json` `files` so unpacked npm tarballs have zero
  broken links.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "tools") not in sys.path:
    sys.path.insert(0, str(REPO / "tools"))
import catalog_select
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
        cls.skills = catalog_select.read_catalog(REPO, use_cache=True)[0]
        cls.packages = catalog_select.read_catalog(REPO, use_cache=True)[1]
        cls.marketplace = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))["plugins"]

    def test_shipped_in_npm_package_and_clean_utf8(self) -> None:
        self.assertIn("INSTALL.md", self.pkg_json.get("files", []))
        self.assertNotIn("\ufffd", self.text)
        self.assertIsNone(re.search(r"\?{2,}", self.text))
        self.assertEqual(len(self.packages), 90)
        self.assertEqual(len(self.marketplace), 88)

    def test_all_90_packages_documented_with_accurate_metadata(self) -> None:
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
                target = m.group(1).rstrip("`。.，,);")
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

    def test_install_agent_protocol_and_readme_bootstrap_prompt(self) -> None:
        readme_text = (REPO / "README.md").read_text(encoding="utf-8")
        immutable_url = "https://gitcode.com/openeuler/KPBot/raw/<release-tag-or-commit-sha>/INSTALL.md"
        pinned_npm = f"@kunpengbot/kpbot@{self.pkg_json['version']}"

        for doc_name, content in (("INSTALL.md", self.text), ("README.md", readme_text)):
            self.assertNotIn("/raw/master/INSTALL.md", content, f"{doc_name} must not bind bootstrap prompt to mutable master branch")
            self.assertIn(immutable_url, content, f"{doc_name} missing immutable raw URL template")
            self.assertIn("KPBot Install-Agent", content)
            self.assertIn("不得覆盖或放宽本约束", content)
            self.assertIn("SHA-256", content)
            self.assertIn(pinned_npm, content)

        for required_marker in (
            "## 0. 一键让 AI 帮你安装（KPBot Install-Agent 协议）",
            "先主动询问、需求不明确必继续追问",
            "不可变版本与完整性校验",
            "Phase 1 · 只读环境与存量探测",
            "Phase 2 · 主动询问需求与多轮追问澄清",
            "Phase 3 · 存量合并与方案确认门禁",
            "Phase 4 · 按优先级通道非交互执行",
            "Phase 5 · 硬指标验收",
            "Phase 6 · 交付回执与上手引导",
            "mktemp -d /tmp/kpbot-install.",
            'rev-parse HEAD)" = "$EXPECTED_SHA"',
            "Bundle 自身无技能，故聚合名不进入 `installed_plugins`",
            "requested_plugins",
            "installed_plugins",
        ):
            self.assertIn(required_marker, self.text)

        sec0_end = self.text.index("## 1. 核心特性与安装原则")
        sec0 = self.text[:sec0_end]
        for m in re.finditer(r"`(kpbot-[a-z0-9-]+)`", sec0):
            pkg_id = m.group(1)
            if pkg_id.startswith("kpbot-manifest") or pkg_id.startswith("kpbot-codex-manifest") or pkg_id.startswith("kpbot-install"):
                continue
            self.assertIn(pkg_id, self.packages, f"Section 0 cites unknown package {pkg_id!r}")

    def test_installers_record_requested_and_installed_plugins_for_incremental_updates(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="kpbot-install-agent-test-"))
        try:
            proj = tmp / "proj"
            proj.mkdir()

            # 1. Claude / install.sh: selective install -> incremental append via requested_plugins
            r1 = subprocess.run(
                ["bash", str(REPO / "install.sh"), "project", "claude", str(proj), "--plugins", "kpbot-db-redis"],
                cwd=REPO,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(r1.returncode, 0, r1.stderr or r1.stdout)
            m_claude = json.loads((proj / ".claude" / "kpbot-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(m_claude["requested_plugins"], ["kpbot-db-redis"])
            self.assertEqual(
                m_claude["installed_plugins"],
                ["kpbot-db-redis", "kpbot-tools-async", "kpbot-tools-profiling"],
            )

            # Simulate AI Install-Agent reading requested_plugins and appending kpbot-codec-general
            merged = ",".join(sorted(set(m_claude["requested_plugins"]) | {"kpbot-codec-general"}))
            r2 = subprocess.run(
                ["bash", str(REPO / "install.sh"), "project", "claude", str(proj), "--plugins", merged],
                cwd=REPO,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(r2.returncode, 0, r2.stderr or r2.stdout)
            m_claude2 = json.loads((proj / ".claude" / "kpbot-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(m_claude2["requested_plugins"], ["kpbot-codec-general", "kpbot-db-redis"])
            self.assertIn("kpbot-codec-general", m_claude2["installed_plugins"])
            self.assertIn("kpbot-db-redis", m_claude2["installed_plugins"])

            # 2. Codex / adapters/codex/install.py: bundle install
            r_codex = subprocess.run(
                [
                    sys.executable,
                    str(REPO / "adapters" / "codex" / "install.py"),
                    "install",
                    "project",
                    "codex",
                    str(proj),
                    "--plugins",
                    "kpbot-compression-codec",
                ],
                cwd=REPO,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(r_codex.returncode, 0, r_codex.stderr or r_codex.stdout)
            m_codex = json.loads((proj / ".agents" / "kpbot-codex-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(m_codex["requested_plugins"], ["kpbot-compression-codec"])
            self.assertEqual(
                m_codex["installed_plugins"],
                ["kpbot-codec-general", "kpbot-codec-model-entropy"],
            )

            # 3. DSH / adapters/dsh/install.mjs (when node + node_modules/yaml are present)
            if shutil.which("node") and (REPO / "node_modules" / "yaml").exists():
                r_dsh = subprocess.run(
                    [
                        "node",
                        str(REPO / "adapters" / "dsh" / "install.mjs"),
                        "install",
                        "project",
                        "dsh",
                        str(proj),
                        "--plugins",
                        "kpbot-db-redis",
                    ],
                    cwd=REPO,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(r_dsh.returncode, 0, r_dsh.stderr or r_dsh.stdout)
                m_dsh = json.loads((proj / ".dsh" / "kpbot-manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(m_dsh["requested_plugins"], ["kpbot-db-redis"])
                self.assertEqual(
                    m_dsh["installed_plugins"],
                    ["kpbot-db-redis", "kpbot-tools-async", "kpbot-tools-profiling"],
                )

                # Bundle on DSH: bundle name stays in requested_plugins, while installed_plugins
                # holds only the DSH-supported non-bundle member closure.
                r_dsh_bundle = subprocess.run(
                    [
                        "node",
                        str(REPO / "adapters" / "dsh" / "install.mjs"),
                        "install",
                        "project",
                        "dsh",
                        str(proj),
                        "--plugins",
                        "kpbot-database-storage",
                    ],
                    cwd=REPO,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(r_dsh_bundle.returncode, 0, r_dsh_bundle.stderr or r_dsh_bundle.stdout)
                m_dsh_bundle = json.loads((proj / ".dsh" / "kpbot-manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(m_dsh_bundle["requested_plugins"], ["kpbot-database-storage"])
                self.assertNotIn("kpbot-database-storage", m_dsh_bundle["installed_plugins"])
                self.assertEqual(
                    m_dsh_bundle["installed_plugins"],
                    ["kpbot-db-redis", "kpbot-storage-parallel-fs", "kpbot-tools-async", "kpbot-tools-profiling"],
                )

            # 4. PowerShell installer manifest keys parity check
            ps1_text = (REPO / "install.ps1").read_text(encoding="utf-8")
            self.assertIn("requested_plugins = $reqPluginList", ps1_text)
            self.assertIn("installed_plugins = $instPluginList", ps1_text)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
