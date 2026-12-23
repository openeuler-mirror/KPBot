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

import contextlib
import copy
import io
import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "tools") not in sys.path:
    sys.path.insert(0, str(REPO / "tools"))
import catalog_select
sys.path.insert(0, str(REPO / "tools"))

import build_catalog  # noqa: E402
import validate_catalog  # noqa: E402

LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#]+)\)")


class SteadyStateArchitectureDocsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.skills = catalog_select.read_catalog(REPO, use_cache=True)[0]
        cls.packages = catalog_select.read_catalog(REPO, use_cache=True)[1]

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
        internal_skills = [s for s in self.skills if s.get("visibility") == "internal"]
        self.assertGreater(len(internal_skills), 0)
        for s in internal_skills:
            self.assertTrue(s.get("parent"), f"internal skill {s['id']} missing parent")
        self.assertNotIn("code-optimizer/            # 代码优化插件 (104 skills)", root_readme)
        self.assertNotIn("catalog/\n  ├── .claude-plugin", root_readme)
        self.assertNotIn("Apache-2.0", co_readme)
        self.assertIn("Mulan PSL v2", co_readme)

        marketplace = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        expected_claude = {name for name, pkg in self.packages.items() if "claude" in (pkg.get("platforms") or [])}
        self.assertEqual({p["name"] for p in marketplace.get("plugins") or []}, expected_claude)
        mp_categories = {p["name"]: p.get("category") for p in marketplace.get("plugins") or []}
        core_table_m = re.search(
            r"### 核心工作流与独立插件\s+\|[^\n]+\n\|[-| ]+\n((?:\|[^\n]+\n)+)",
            root_readme,
        )
        self.assertIsNotNone(core_table_m)
        rows = [line.strip() for line in core_table_m.group(1).strip().splitlines() if line.strip()]
        subdomain_plugins = {
            meta.get("plugin")
            for data in regs.values()
            for meta in (data.get("subdomains") or {}).values()
            if meta and meta.get("plugin")
        }
        tool_plugins = set((tools_reg.get("plugins") or {}).keys())
        expected_core_public = {
            name for name, pkg in self.packages.items()
            if (pkg or {}).get("kind") != "bundle"
            and name not in subdomain_plugins
            and name not in tool_plugins
        }
        self.assertEqual(len(rows), len(expected_core_public))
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
        docs = [REPO / "README.md", REPO / "tests" / "README.md", REPO / "tools" / "README.md", *sorted((REPO / "docs").rglob("*.md"))]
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

    def test_docs_root_holds_only_five_organized_subdirectories(self) -> None:
        docs_root = REPO / "docs"
        children = {p.name for p in docs_root.iterdir() if not p.name.startswith(".")}
        expected_dirs = {
            "adaptive-optimizer",
            "app-tuner",
            "code-optimizer",
            "governance",
            "platforms",
            "rsi-optimizer",
        }
        self.assertEqual(children, expected_dirs | {"README.md"})
        self.assertTrue((docs_root / "README.md").is_file())
        for child in expected_dirs:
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

    def test_tests_root_is_organized_into_categorized_subdirectories(self) -> None:
        tests_root = REPO / "tests"
        children = {
            p.name
            for p in tests_root.iterdir()
            if not p.name.startswith(".") and p.name != "__pycache__"
        }
        expected_root = {
            "README.md",
            "__init__.py",
            "domains",
            "fixtures",
            "governance",
            "platforms",
            "tool_skills",
            "workflows",
        }
        self.assertEqual(children, expected_root)
        for subdir in ("domains", "fixtures", "governance", "platforms", "tool_skills", "workflows"):
            self.assertTrue((tests_root / subdir).is_dir(), subdir)
        self.assertFalse((tests_root / "feedback").exists())
        self.assertFalse((tests_root / "tools").exists(), "tests/tools would shadow top-level tools/ on sys.path")

        subdomain_tests = {p.name for p in (tests_root / "governance" / "subdomains").glob("test_*_subdomains.py")}
        self.assertEqual(len(subdomain_tests), len(build_catalog.domain_registries()))
        feedback_tests = {p.name for p in (tests_root / "workflows" / "feedback").glob("test_*.py")}
        self.assertEqual(feedback_tests, {"test_feedback.py", "test_platform.py", "test_record.py"})

        expected_subdirs = {
            "governance": {"subdomains"},
            "platforms": set(),
            "workflows": {"feedback"},
            "tool_skills": set(),
        }
        for layer, allowed_nested in expected_subdirs.items():
            layer_dir = tests_root / layer
            nested = {
                p.name for p in layer_dir.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name != "__pycache__"
            }
            self.assertEqual(nested, allowed_nested, f"unexpected subdirectories under tests/{layer}")
            self.assertTrue((layer_dir / "__init__.py").is_file(), f"missing __init__.py in tests/{layer}")
            self.assertGreater(len(list(layer_dir.glob("test_*"))), 0, f"no test_* files in tests/{layer}")

        self.assertTrue((tests_root / "governance" / "subdomains" / "__init__.py").is_file())
        self.assertTrue((tests_root / "workflows" / "feedback" / "__init__.py").is_file())

        domains_dir = tests_root / "domains"
        self.assertTrue((domains_dir / "__init__.py").is_file())
        loose_domain_files = {
            p.name
            for p in domains_dir.iterdir()
            if p.is_file() and not p.name.startswith(".") and p.name != "__init__.py"
        }
        self.assertEqual(loose_domain_files, set(), "tests/domains/ root must not hold loose test files")
        valid_domain_pkgs = {
            d.name.replace("-", "_") for d in (REPO / "skills" / "domains").iterdir() if d.is_dir()
        }
        domain_subpkgs = {
            p.name for p in domains_dir.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name != "__pycache__"
        }
        self.assertTrue(
            {"ai_runtime", "compiler_toolchain", "profiling_observability", "vectordb_ann"}.issubset(domain_subpkgs)
        )
        self.assertTrue(domain_subpkgs.issubset(valid_domain_pkgs), domain_subpkgs - valid_domain_pkgs)
        for subpkg in domain_subpkgs:
            subpkg_dir = domains_dir / subpkg
            self.assertGreater(len(list(subpkg_dir.glob("test_*"))), 0, f"empty tests/domains/{subpkg}")
            if any(subpkg_dir.glob("*.py")):
                self.assertTrue((subpkg_dir / "__init__.py").is_file(), f"missing __init__.py in tests/domains/{subpkg}")

        repo_struct = (REPO / "docs" / "governance" / "repo-structure.md").read_text(encoding="utf-8")
        self.assertIn("governance/、platforms/、workflows/、tool_skills/、domains/、fixtures/", repo_struct)

        pkg = json.loads((REPO / "package.json").read_text(encoding="utf-8"))
        scripts = pkg.get("scripts") or {}
        self.assertEqual(scripts.get("test:dsh"), "node --test tests/platforms/test_dsh_*.mjs")
        self.assertEqual(scripts.get("test:install"), "bash tests/platforms/test_install_platform.sh")
        self.assertTrue((REPO / "tests" / "platforms" / "test_install_platform.sh").is_file())
        self.assertEqual(len(list((REPO / "tests" / "platforms").glob("test_dsh_*.mjs"))), 3)

    def test_skill_manifest_schema_doc_matches_validator_and_packages_json(self) -> None:
        schema_doc = (REPO / "docs" / "governance" / "skill-manifest-schema.md").read_text(encoding="utf-8")
        self.assertNotIn("文档约定，不做 CI 强校验", schema_doc)

        sec4_m = re.search(r"## 4\. 校验规则(.*?)(?:\n## 5\.|\Z)", schema_doc, re.S)
        self.assertIsNotNone(sec4_m)
        rule_rows: dict[str, tuple[str, str]] = {}
        for row_m in re.finditer(r"^\|\s*(R\d+|P\d+)\s*\|\s*(.+?)\s*\|\s*(阻断|告警)\s*\|\s*$", sec4_m.group(1), re.M):
            rid, desc, level = row_m.group(1), row_m.group(2).strip(), row_m.group(3)
            self.assertNotIn(rid, rule_rows, f"duplicate rule row {rid}")
            self.assertTrue(desc, rid)
            rule_rows[rid] = (desc, level)

        expected_rules = {*(f"R{i}" for i in range(1, 16)), "P1", "P2"}
        self.assertEqual(set(rule_rows), expected_rules)
        for rid, (_, level) in rule_rows.items():
            expected_level = "告警" if rid == "R15" else "阻断"
            self.assertEqual(level, expected_level, f"unexpected severity for {rid}")
        self.assertIn("`id` 存在且等于目录名", rule_rows["R5"][0])
        self.assertIn("`visibility: internal` 时必填 `parent`", rule_rows["R5"][0])
        self.assertIn("`id` / `type` / `domain`", rule_rows["R6"][0])
        self.assertIn("无 `skill.yaml` 的回退条目还要求 catalog 中的 `package` 与 `source` 实际所在包目录一致", rule_rows["R6"][0])
        self.assertIn("`platforms` 必须是非空的合法平台 ID 列表", rule_rows["P1"][0])
        self.assertIn("`skills.exclude`", rule_rows["P1"][0])

        for pid in sorted(validate_catalog.PLATFORM_IDS):
            self.assertIn(f"`{pid}`", schema_doc, pid)

        sec3_m = re.search(r"## 3\. `catalog/packages\.json`(.*?)\n## 4\.", schema_doc, re.S)
        self.assertIsNotNone(sec3_m)
        json_blocks = re.findall(r"```json\n(.*?)\n```", sec3_m.group(1), re.S)
        self.assertEqual(len(json_blocks), 2)
        checked_pkgs: set[str] = set()
        for block in json_blocks:
            parsed = json.loads(block)
            sample_pkgs = parsed["packages"] if "schema_version" in parsed and "packages" in parsed else parsed
            self.assertTrue(sample_pkgs)
            for pkg_name, sample_entry in sample_pkgs.items():
                self.assertIn(pkg_name, self.packages, pkg_name)
                self.assertEqual(sample_entry, self.packages[pkg_name], f"{pkg_name} drifted in skill-manifest-schema.md")
                checked_pkgs.add(pkg_name)
        self.assertIn("kpbot-db-redis", checked_pkgs)
        self.assertIn("kpbot-database-storage", checked_pkgs)

    def test_validator_rejects_internal_skill_without_parent(self) -> None:
        internal_skill = next(s for s in self.skills if s.get("visibility") == "internal" and s.get("parent"))
        target_id = internal_skill["id"]
        target_manifest_path = REPO / internal_skill["source"] / "skill.yaml"
        real_load = validate_catalog.load
        real_top_level_yaml = validate_catalog.top_level_yaml

        def fake_load(name: str) -> dict:
            doc = copy.deepcopy(real_load(name))
            if name == "skills":
                for entry in doc["skills"]:
                    if entry.get("id") == target_id:
                        entry.pop("parent", None)
            return doc

        def fake_top_level_yaml(path: Path) -> dict:
            data = dict(real_top_level_yaml(path))
            if path == target_manifest_path:
                data.pop("parent", None)
            return data

        buf = io.StringIO()
        with mock.patch.object(validate_catalog, "load", side_effect=fake_load), mock.patch.object(
            validate_catalog, "top_level_yaml", side_effect=fake_top_level_yaml
        ), contextlib.redirect_stdout(buf):
            rc = validate_catalog.main(["--strict"])
        self.assertEqual(rc, 1)
        self.assertIn(f"[R5] {target_id}: visibility is internal but parent is missing", buf.getvalue())

    def test_validator_rejects_missing_or_mismatched_skill_yaml_id(self) -> None:
        sample_skill = self.skills[0]
        target_id = sample_skill["id"]
        target_manifest_path = REPO / sample_skill["source"] / "skill.yaml"
        real_top_level_yaml = validate_catalog.top_level_yaml

        # Case 1: id omitted in skill.yaml
        def omit_id(path: Path) -> dict:
            data = dict(real_top_level_yaml(path))
            if path == target_manifest_path:
                data.pop("id", None)
            return data

        buf_missing = io.StringIO()
        with mock.patch.object(validate_catalog, "top_level_yaml", side_effect=omit_id), contextlib.redirect_stdout(
            buf_missing
        ):
            rc_missing = validate_catalog.main(["--strict"])
        self.assertEqual(rc_missing, 1)
        self.assertIn(f"[R5] {target_id}: id missing in skill.yaml", buf_missing.getvalue())
        self.assertIn(f"[R6] {target_id}: id is set in catalog but not declared in skill.yaml", buf_missing.getvalue())

        # Case 2: id in skill.yaml disagrees with directory / catalog id
        def wrong_id(path: Path) -> dict:
            data = dict(real_top_level_yaml(path))
            if path == target_manifest_path:
                data["id"] = "completely-wrong-id"
            return data

        buf_wrong = io.StringIO()
        with mock.patch.object(validate_catalog, "top_level_yaml", side_effect=wrong_id), contextlib.redirect_stdout(
            buf_wrong
        ):
            rc_wrong = validate_catalog.main(["--strict"])
        self.assertEqual(rc_wrong, 1)
        self.assertIn(
            f"[R5] {target_id}: skill.yaml id='completely-wrong-id' does not match directory {target_id!r}",
            buf_wrong.getvalue(),
        )
        self.assertIn(
            f"[R6] {target_id}: catalog id={target_id!r} but skill.yaml says 'completely-wrong-id'",
            buf_wrong.getvalue(),
        )


if __name__ == "__main__":
    unittest.main()
