"""Shared base class and reusable assertions for split-domain governance tests.

All 12 split domains under `skills/domains/<domain>/` share the same structural
contract (docs/governance/repo-structure.md section 1.2):
- domain root holds only `domain.yaml`, `DOMAIN.md`, and registered subdomain dirs;
- each subdomain has `DOMAIN.md` and `.claude-plugin/plugin.json`;
- bundle package has `kind == "bundle"` and depends on all subdomain plugins;
- every subdomain plugin and bundle is registered in `.claude-plugin/marketplace.json`;
- no subdomain plugin depends on `app-tuner` or `code-optimizer`;
- public description chars stay within budget (honoring explicit `size_exception`);
- all relative Markdown links in `DOMAIN.md` (and optional extra docs) resolve;
- optional Docker `case.yaml` context/dockerfile/COPY paths resolve under `skills/`.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[3]
if str(REPO / "tools") not in sys.path:
    sys.path.insert(0, str(REPO / "tools"))

import catalog_select  # noqa: E402
import platform_yaml  # noqa: E402
import validate_catalog  # noqa: E402

LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#\s]+)")
ALL_PLATFORMS = ("claude", "opencode", "codex", "dsh", "trae", "workbuddy")


def public_description_chars(skill: dict[str, Any]) -> int:
    if skill.get("visibility") == "internal":
        return 0
    return validate_catalog.frontmatter_description_chars(REPO / skill["source"] / "SKILL.md")


class SubdomainSplitMixin:
    """Reusable mixin for split-domain governance test cases.

    Subclass alongside `unittest.TestCase` (e.g. `class Foo(SubdomainSplitMixin, unittest.TestCase)`)
    so test runners never collect this mixin as an abstract test class.
    """

    DOMAIN: str = ""
    BUNDLE: str = ""
    # Mapping of subdomain directory name -> expected plugin name
    EXPECTED_SUBDOMAINS: dict[str, str] = {}
    # Optional per-plugin exact package skill counts: {plugin_name: count}
    EXPECTED_PACKAGE_COUNTS: dict[str, int] = {}
    # Optional per-plugin exact dependency closures: {plugin_name: {dep_plugins...}}
    EXPECTED_CLOSURES: dict[str, set[str]] = {}
    # Budget limits (chars; ~1.5 chars/token, 6000 chars ~= 4k tokens)
    MAX_OWN_CHARS: int = validate_catalog.PLUGIN_BUDGET_CHARS
    MAX_CLOSURE_CHARS: int | None = None
    # Per-plugin override limits: {plugin_name: max_chars}
    PLUGIN_OWN_CHAR_LIMITS: dict[str, int] = {}
    # Subdomains expected to declare `size_exception` in domain.yaml: {subdomain: max_chars}
    SIZE_EXCEPTION_SUBDOMAINS: dict[str, int] = {}
    # Platforms where bundle expansion must include every subdomain plugin
    BUNDLE_FULL_TOOLS: tuple[str, ...] = ("claude", "opencode", "codex")
    # Extra relative paths (from REPO) whose Markdown links should be verified
    EXTRA_LINK_DOCS: tuple[str, ...] = ()
    # If True, verify every *.md recursively under domain_dir instead of only DOMAIN.md files
    CHECK_ALL_DOMAIN_MDS: bool = False
    # If True, verify Docker case.yaml context/dockerfile/COPY paths under domain_dir
    CHECK_DOCKER_CASES: bool = False
    EXPECTED_DOCKER_CASES: int | None = None
    # If True, verify both orchestrator domain-plugins.md indexes list all plugins + bundle
    CHECK_ORCHESTRATOR_INDEXES: bool = False

    skills: list[dict[str, Any]]
    packages: dict[str, dict[str, Any]]
    skills_by_id: dict[str, dict[str, Any]]
    marketplace: dict[str, Any]
    marketplace_by_name: dict[str, dict[str, Any]]
    domain_dir: Path
    registry: dict[str, Any]

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.skills, cls.packages = catalog_select.read_catalog(REPO, use_cache=True)
        cls.skills_by_id = {s["id"]: s for s in cls.skills}
        cls.marketplace = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        cls.marketplace_by_name = {p["name"]: p for p in cls.marketplace["plugins"]}
        cls.domain_dir = REPO / "skills" / "domains" / cls.DOMAIN
        cls.registry = platform_yaml.parse((cls.domain_dir / "domain.yaml").read_text(encoding="utf-8"))

    # --- Reusable assertion helpers ---

    def expected_plugins(self) -> list[str]:
        return sorted(self.EXPECTED_SUBDOMAINS.values())

    def own_description_chars(self, plugin: str) -> int:
        return sum(public_description_chars(s) for s in self.skills if s.get("package") == plugin)

    def closure_description_chars(self, plugin: str) -> int:
        closure = catalog_select.resolve_plugins(self.packages, [plugin])
        return sum(public_description_chars(s) for s in self.skills if s.get("package") in closure)

    def assert_markdown_links_resolve(self, docs: list[Path]) -> None:
        for doc in docs:
            text = doc.read_text(encoding="utf-8")
            for match in LINK_RE.finditer(text):
                target = match.group(1)
                if "://" in target or target.startswith(("mailto:", "#")):
                    continue
                self.assertTrue((doc.parent / target).exists(), f"{doc}: broken link {target}")

    def assert_docker_cases_resolve(self, expected_count: int | None = None) -> int:
        checked = 0
        for case_yaml in sorted(self.domain_dir.rglob("case.yaml")):
            txt = case_yaml.read_text(encoding="utf-8")
            ctx_m = re.search(r"^\s*context:\s*(\S+)", txt, re.M)
            df_m = re.search(r"^\s*dockerfile:\s*(\S+)", txt, re.M)
            if not ctx_m or not df_m:
                continue
            checked += 1
            ctx_dir = (case_yaml.parent / ctx_m.group(1)).resolve()
            self.assertEqual(ctx_dir, (REPO / "skills").resolve(), case_yaml)
            dockerfile = ctx_dir / df_m.group(1)
            self.assertTrue(dockerfile.is_file(), f"{case_yaml}: missing {dockerfile}")
            for copy_m in re.finditer(r"^COPY\s+(\S+)\s+\S+", dockerfile.read_text(encoding="utf-8"), re.M):
                src = copy_m.group(1)
                if not src.startswith("--"):
                    self.assertTrue((ctx_dir / src).exists(), f"{dockerfile}: missing COPY source {src}")
        if expected_count is not None:
            self.assertEqual(checked, expected_count)
        return checked

    def assert_orchestrator_indexes_list_plugins(self) -> None:
        expected_names = [*self.expected_plugins(), self.BUNDLE]
        for wf in ("kpbot-app-tuner", "kpbot-code-optimizer"):
            idx = (REPO / "skills" / "workflows" / wf / "references" / "domain-plugins.md").read_text(encoding="utf-8")
            for name in expected_names:
                self.assertIn(f"`{name}`", idx, f"{wf}: missing {name}")

    # --- Universal split-domain contract tests inherited by every subclass ---

    def test_domain_root_and_marketplace_registration(self) -> None:
        self.assertEqual(self.registry["domain"], self.DOMAIN)
        self.assertEqual(self.registry["bundle"]["plugin"], self.BUNDLE)
        subs = set(self.registry["subdomains"].keys())
        self.assertEqual(subs, set(self.EXPECTED_SUBDOMAINS.keys()))
        for sub, plugin in self.EXPECTED_SUBDOMAINS.items():
            self.assertEqual(self.registry["subdomains"][sub]["plugin"], plugin)

        for child in self.domain_dir.iterdir():
            if child.name.startswith("."):
                continue
            if child.is_file():
                self.assertIn(child.name, {"domain.yaml", "DOMAIN.md"})
            else:
                self.assertIn(child.name, subs)
                self.assertTrue((child / "DOMAIN.md").is_file(), child)
                self.assertTrue((child / ".claude-plugin" / "plugin.json").is_file(), child)

        expected_plugins = self.expected_plugins()
        bundle = self.packages[self.BUNDLE]
        self.assertEqual(bundle["kind"], "bundle")
        self.assertEqual(sorted(bundle["dependencies"]), expected_plugins)

        for name in (*expected_plugins, self.BUNDLE):
            self.assertIn(name, self.marketplace_by_name, f"{name} missing from marketplace.json")

        expected_bundle_pkgs = set().union(
            *(self.EXPECTED_CLOSURES.get(plugin, {plugin}) for plugin in expected_plugins)
        )
        for tool in self.BUNDLE_FULL_TOOLS:
            selected_pkgs = {row[3] for row in catalog_select.load(tool, plugins=[self.BUNDLE])}
            self.assertEqual(selected_pkgs, expected_bundle_pkgs, f"{self.BUNDLE} on {tool}")

        if self.CHECK_ORCHESTRATOR_INDEXES:
            self.assert_orchestrator_indexes_list_plugins()

    def test_package_counts_and_dependencies(self) -> None:
        for plugin, expected_count in self.EXPECTED_PACKAGE_COUNTS.items():
            members = [s for s in self.skills if s.get("package") == plugin]
            self.assertEqual(len(members), expected_count, plugin)

        for plugin in self.expected_plugins():
            closure = catalog_select.resolve_plugins(self.packages, [plugin])
            self.assertNotIn("app-tuner", closure, plugin)
            self.assertNotIn("code-optimizer", closure, plugin)
            self.assertEqual(closure, self.EXPECTED_CLOSURES.get(plugin, {plugin}), plugin)

    def test_token_budgets(self) -> None:
        for sub, plugin in self.EXPECTED_SUBDOMAINS.items():
            own_chars = self.own_description_chars(plugin)
            self.assertGreater(own_chars, 0, plugin)
            if sub in self.SIZE_EXCEPTION_SUBDOMAINS:
                self.assertTrue(self.registry["subdomains"][sub].get("size_exception"), sub)
                limit = self.SIZE_EXCEPTION_SUBDOMAINS[sub]
            else:
                limit = self.PLUGIN_OWN_CHAR_LIMITS.get(plugin, self.MAX_OWN_CHARS)
            self.assertLessEqual(own_chars, limit, f"{plugin} own description chars={own_chars} exceeds limit {limit}")
            if self.MAX_CLOSURE_CHARS is not None:
                closure_chars = self.closure_description_chars(plugin)
                self.assertLessEqual(
                    closure_chars,
                    self.MAX_CLOSURE_CHARS,
                    f"{plugin} closure description chars={closure_chars} exceeds limit {self.MAX_CLOSURE_CHARS}",
                )

    def test_markdown_links_and_docker_cases(self) -> None:
        if self.CHECK_ALL_DOMAIN_MDS:
            docs = list(sorted(self.domain_dir.rglob("*.md")))
        else:
            docs = [self.domain_dir / "DOMAIN.md", *(self.domain_dir / sub / "DOMAIN.md" for sub in self.EXPECTED_SUBDOMAINS)]
        docs.extend(REPO / rel for rel in self.EXTRA_LINK_DOCS)
        self.assert_markdown_links_resolve(docs)
        if self.CHECK_DOCKER_CASES:
            self.assert_docker_cases_resolve(self.EXPECTED_DOCKER_CASES)
