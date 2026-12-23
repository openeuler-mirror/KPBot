"""skills/domains/microservice/ ships as four subdomain plugins + bundle kpbot-microservice.

Pins the microservice subdomain split (docs/governance/repo-structure.md section 1.2):

- every child of skills/domains/microservice/ is domain.yaml, DOMAIN.md or one
  of the four registered subdomain directories (kitex, nginx, golang, dpdk);
- go-cacheline-optimization is re-homed to skills/tools/ in kpbot-tools-profiling,
  kptools-dpdk-tuning is reunited with dpdk-optimization in microservice/dpdk/
  (alongside dpdk-tuning-runbook.md), and non-installed Kitex workflow/demo
  assets live under skills/domains/microservice/kitex/;
- none of the four kpbot-ms-* subdomain plugins depends on the app-tuner or
  code-optimizer monoliths;
- every kpbot-ms-* subdomain plugin (and its transitive closure) stays within
  the ~4k token (~6000 char) budget;
- the kpbot-microservice bundle expands to all four subdomain plugins across
  claude, opencode, codex, trae and workbuddy, and all relative links, subdomain
  workflow/demo references and Docker case contexts resolve cleanly.
"""

import json
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tools"))

import catalog_select  # noqa: E402
import platform_yaml  # noqa: E402

MS_DIR = REPO / "skills" / "domains" / "microservice"
EXPECTED_SUBDOMAINS = {
    "kitex": ("kpbot-ms-kitex", 8),
    "nginx": ("kpbot-ms-nginx", 5),
    "golang": ("kpbot-ms-golang", 8),
    "dpdk": ("kpbot-ms-dpdk", 2),
}
BUNDLE = "kpbot-microservice"
LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#\s]+)")


def catalog(name):
    if str(REPO / "tools") not in sys.path:
        sys.path.insert(0, str(REPO / "tools"))
    import catalog_select
    return catalog_select.read_catalog_doc(name, REPO)


def public_description_chars(skill):
    if skill.get("visibility") == "internal":
        return 0
    text = (REPO / skill["source"] / "SKILL.md").read_text(encoding="utf-8", errors="replace")
    m = re.search(r"^---\n(.*?)\n---", text, re.S)
    fm = m.group(1) if m else ""
    d = re.search(r"^description:\s*(.*?)(?=^\S[\w-]*:|\Z)", fm, re.S | re.M)
    return len(re.sub(r"\s+", " ", d.group(1)).strip()) if d else 0


class MicroserviceSubdomainSplit(unittest.TestCase):
    def setUp(self):
        self.skills = catalog("skills")["skills"]
        self.packages = catalog("packages")["packages"]
        self.registry = platform_yaml.parse((MS_DIR / "domain.yaml").read_text(encoding="utf-8"))

    def test_domain_root_holds_only_registered_subdomains(self):
        subs = set(self.registry["subdomains"].keys())
        self.assertEqual(subs, set(EXPECTED_SUBDOMAINS.keys()))
        for child in MS_DIR.iterdir():
            if child.name.startswith("."):
                continue
            if child.is_file():
                self.assertIn(child.name, {"domain.yaml", "DOMAIN.md"})
            else:
                self.assertIn(child.name, subs)
                self.assertTrue((child / "DOMAIN.md").is_file(), child)
                self.assertTrue((child / ".claude-plugin" / "plugin.json").is_file(), child)

    def test_plugin_counts_and_rehomed_assets(self):
        by_id = {s["id"]: s for s in self.skills}
        for sub, (plugin, expected_pkg_count) in EXPECTED_SUBDOMAINS.items():
            self.assertEqual(self.registry["subdomains"][sub]["plugin"], plugin)
            members = [s for s in self.skills if s.get("package") == plugin]
            self.assertEqual(len(members), expected_pkg_count, plugin)

        # go-cacheline-optimization lives flat in skills/tools/ under kpbot-tools-profiling
        gcl = by_id["go-cacheline-optimization"]
        self.assertEqual(gcl["domain"], "tools")
        self.assertIsNone(gcl.get("subdomain"))
        self.assertEqual(gcl["package"], "kpbot-tools-profiling")
        self.assertEqual(gcl["source"], "skills/tools/go-cacheline-optimization/")

        # kptools-dpdk-tuning is reunited with dpdk-optimization in microservice/dpdk/
        for sid in ("dpdk-optimization", "kptools-dpdk-tuning"):
            self.assertEqual(by_id[sid]["domain"], "microservice")
            self.assertEqual(by_id[sid]["subdomain"], "dpdk")
            self.assertEqual(by_id[sid]["package"], "kpbot-ms-dpdk")

        # Non-installed DPDK runbook & Kitex workflow/demo assets live in their owning subdomains
        self.assertTrue((MS_DIR / "dpdk" / "dpdk-tuning-runbook.md").is_file())
        self.assertTrue((MS_DIR / "kitex" / "WORKFLOW.md").is_file())
        self.assertTrue((MS_DIR / "kitex" / "assets" / "server_main.go").is_file())
        self.assertFalse((REPO / "docs" / "kitex").exists())
        self.assertFalse((REPO / "docs" / "dpdk-tuning-runbook.md").exists())
        self.assertFalse((MS_DIR / "docs").exists())

        # Both orchestrators expose the generated domain-plugin index, and neither core
        # monolith still advertises moved-out DPDK keywords
        for wf in ("kpbot-app-tuner", "kpbot-code-optimizer"):
            idx = (REPO / "skills" / "workflows" / wf / "references" / "domain-plugins.md").read_text(encoding="utf-8")
            self.assertIn("`kpbot-ms-dpdk`", idx)
            self.assertIn("`kpbot-ms-golang`", idx)
        for core in ("app-tuner", "code-optimizer"):
            pjson = json.loads((REPO / "skills" / "packages" / core / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
            self.assertNotIn("dpdk", pjson.get("keywords", []), core)

        # Plain-text app-tuner boundary references are explicitly declared in suggests
        self.assertIn("compiler-optimization", by_id["go-runtime-patch-build"].get("suggests", []))
        self.assertIn("application-config-optimization", by_id["go-syncpool-optimization"].get("suggests", []))
        for target in ("cpu-affinity-optimization", "network-optimization", "os-optimization"):
            self.assertIn(target, by_id["kptools-dpdk-tuning"].get("suggests", []))

    def test_no_microservice_subdomain_plugin_depends_on_core_monoliths(self):
        for _sub, (plugin, _count) in EXPECTED_SUBDOMAINS.items():
            closure = catalog_select.resolve_plugins(self.packages, [plugin])
            self.assertNotIn("app-tuner", closure, plugin)
            self.assertNotIn("code-optimizer", closure, plugin)
        for plugin in ("kpbot-ms-kitex", "kpbot-ms-golang"):
            self.assertEqual(
                catalog_select.resolve_plugins(self.packages, [plugin]),
                {plugin, "kpbot-tools-ab-bench"},
            )
        for plugin in ("kpbot-ms-nginx", "kpbot-ms-dpdk"):
            self.assertEqual(
                catalog_select.resolve_plugins(self.packages, [plugin]),
                {plugin},
            )

    def test_each_microservice_subdomain_plugin_and_closure_stay_within_4k_token_budget(self):
        for _sub, (plugin, _count) in EXPECTED_SUBDOMAINS.items():
            closure = catalog_select.resolve_plugins(self.packages, [plugin])
            own_chars = sum(public_description_chars(s) for s in self.skills if s.get("package") == plugin)
            closure_chars = sum(public_description_chars(s) for s in self.skills if s.get("package") in closure)
            self.assertLess(own_chars, 6000, f"{plugin} own description chars={own_chars} exceeds ~4k token budget")
            self.assertLess(closure_chars, 6000, f"{plugin} closure description chars={closure_chars} exceeds ~4k token budget")

    def test_bundle_expansion_links_and_docker_paths(self):
        bundle = self.packages[BUNDLE]
        expected_plugins = sorted(p for p, _ in EXPECTED_SUBDOMAINS.values())
        self.assertEqual(bundle["kind"], "bundle")
        self.assertEqual(sorted(bundle["dependencies"]), expected_plugins)
        for tool in ("claude", "opencode", "codex", "trae", "workbuddy"):
            selected_pkgs = {row[3] for row in catalog_select.load(tool, plugins=[BUNDLE])}
            self.assertTrue(set(expected_plugins).issubset(selected_pkgs), tool)
        dsh_pkgs = {row[3] for row in catalog_select.load("dsh", plugins=[BUNDLE])}
        self.assertEqual(dsh_pkgs, {"kpbot-ms-golang", "kpbot-ms-dpdk", "kpbot-tools-ab-bench"})

        # Verify relative links in DOMAIN.md and top-level docs resolve
        docs = [
            MS_DIR / "DOMAIN.md",
            REPO / "skills" / "domains" / "os-system-tuning" / "DOMAIN.md",
            REPO / "skills" / "tools" / "README.md",
            REPO / "README.md",
            REPO / "docs" / "code-optimizer" / "README.md",
            *(MS_DIR / sub / "DOMAIN.md" for sub in EXPECTED_SUBDOMAINS),
        ]
        for doc in docs:
            text = doc.read_text(encoding="utf-8")
            for m in LINK_RE.finditer(text):
                target = m.group(1)
                if "://" in target or target.startswith("mailto:"):
                    continue
                self.assertTrue((doc.parent / target).exists(), f"{doc}: broken link {target}")

        # Verify no stale top-level docs/kitex or docs/dpdk-tuning-runbook.md paths remain
        for md in MS_DIR.rglob("*.md"):
            content = md.read_text(encoding="utf-8")
            self.assertNotIn("skills/domains/microservice/docs/kitex", content, md)
            self.assertNotIn("docs/kitex", content, md)
            self.assertNotIn("docs/dpdk-tuning-runbook.md", content, md)

        # Verify Docker case.yaml context + dockerfile + COPY paths resolve
        for case_yaml in MS_DIR.rglob("case.yaml"):
            txt = case_yaml.read_text(encoding="utf-8")
            ctx_m = re.search(r"^\s*context:\s*(\S+)", txt, re.M)
            df_m = re.search(r"^\s*dockerfile:\s*(\S+)", txt, re.M)
            if not ctx_m or not df_m:
                continue
            ctx_dir = (case_yaml.parent / ctx_m.group(1)).resolve()
            self.assertEqual(ctx_dir, (REPO / "skills").resolve(), case_yaml)
            dockerfile = ctx_dir / df_m.group(1)
            self.assertTrue(dockerfile.is_file(), f"{case_yaml}: missing {dockerfile}")
            for copy_m in re.finditer(r"^COPY\s+(\S+)\s+\S+", dockerfile.read_text(encoding="utf-8"), re.M):
                src = copy_m.group(1)
                if not src.startswith("--"):
                    self.assertTrue((ctx_dir / src).exists(), f"{dockerfile}: missing COPY source {src}")


if __name__ == "__main__":
    unittest.main()
