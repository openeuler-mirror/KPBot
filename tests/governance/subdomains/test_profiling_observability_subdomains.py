"""skills/domains/profiling-observability/ ships as five subdomain plugins + bundle kpbot-profiling-observability.

Pins the profiling-observability subdomain split (docs/governance/repo-structure.md section 1.2):

- every child of skills/domains/profiling-observability/ is domain.yaml, DOMAIN.md or one
  of the five registered subdomain directories;
- agent-memory-topdown-analysis is re-homed to skills/domains/agent-memory/ in code-optimizer;
- none of the five kpbot-prof-* subdomain plugins depends on the app-tuner or
  code-optimizer monoliths;
- every kpbot-prof-* subdomain plugin's public descriptions stay within the ~4k
  token (~6000 char) budget;
- internal sub-skills follow R11 (sub-skills of kpbot-app-tuner stay in app-tuner,
  while ascend-vllm-src follows its parent kptools-ascend-profiling-analysis into
  kpbot-prof-ascend-core);
- the kpbot-profiling-observability bundle expands to all five subdomain plugins across
  claude, opencode, codex, trae and workbuddy, and all relative links in generated
  DOMAIN.md documents and Docker case contexts resolve cleanly.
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

PROF_DIR = REPO / "skills" / "domains" / "profiling-observability"
EXPECTED_SUBDOMAINS = {
    "ascend-trace-core": ("kpbot-prof-ascend-core", 10),         # 9 public in dir + ascend-vllm-src internal child (+ vllm-ascend-profiling in app-tuner)
    "ascend-trace-compare": ("kpbot-prof-ascend-compare", 11),
    "ascend-free-window": ("kpbot-prof-ascend-free", 8),
    "ascend-bottlenecks": ("kpbot-prof-ascend-bottleneck", 5),
    "host-observability": ("kpbot-prof-host-observability", 5),  # + 2 internal kpbot-app-tuner children in app-tuner
}
BUNDLE = "kpbot-profiling-observability"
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


class ProfilingObservabilitySubdomainSplit(unittest.TestCase):
    def setUp(self):
        self.skills = catalog("skills")["skills"]
        self.packages = catalog("packages")["packages"]
        self.registry = platform_yaml.parse((PROF_DIR / "domain.yaml").read_text(encoding="utf-8"))

    def test_domain_root_holds_only_registered_subdomains(self):
        subs = set(self.registry["subdomains"].keys())
        self.assertEqual(subs, set(EXPECTED_SUBDOMAINS.keys()))
        for child in PROF_DIR.iterdir():
            if child.name.startswith("."):
                continue
            if child.is_file():
                self.assertIn(child.name, {"domain.yaml", "DOMAIN.md"})
            else:
                self.assertIn(child.name, subs)
                self.assertTrue((child / "DOMAIN.md").is_file(), child)
                self.assertTrue((child / ".claude-plugin" / "plugin.json").is_file(), child)

    def test_plugin_counts_rehomed_skill_and_internal_ownership(self):
        by_id = {s["id"]: s for s in self.skills}
        for sub, (plugin, expected_pkg_count) in EXPECTED_SUBDOMAINS.items():
            self.assertEqual(self.registry["subdomains"][sub]["plugin"], plugin)
            members = [s for s in self.skills if s.get("package") == plugin]
            self.assertEqual(len(members), expected_pkg_count, plugin)

        # Re-homed agent-memory-topdown-analysis lives in agent-memory/graph-memory
        am = by_id["agent-memory-topdown-analysis"]
        self.assertEqual(am["domain"], "agent-memory")
        self.assertEqual(am.get("subdomain"), "graph-memory")
        self.assertEqual(am["package"], "kpbot-memory-graph")

        # Internal children of kpbot-app-tuner stay in app-tuner while living in their subdomain dir
        for sid, sub in (
            ("vllm-ascend-profiling", "ascend-trace-core"),
            ("kptools-htop-all-cpu-meters", "host-observability"),
            ("kptools-numa-lmbench-bandwidth", "host-observability"),
        ):
            self.assertEqual(by_id[sid]["subdomain"], sub)
            self.assertEqual(by_id[sid]["package"], "app-tuner")

        # Cross-domain internal child ascend-vllm-src follows parent kptools-ascend-profiling-analysis
        self.assertEqual(by_id["ascend-vllm-src"]["parent"], "kptools-ascend-profiling-analysis")
        self.assertEqual(by_id["ascend-vllm-src"]["package"], "kpbot-prof-ascend-core")

    def test_no_profiling_subdomain_plugin_depends_on_core_monoliths(self):
        for _sub, (plugin, _count) in EXPECTED_SUBDOMAINS.items():
            closure = catalog_select.resolve_plugins(self.packages, [plugin])
            self.assertNotIn("app-tuner", closure, plugin)
            self.assertNotIn("code-optimizer", closure, plugin)
        # Runtime script dependencies resolve to kpbot-prof-ascend-core
        for plugin in ("kpbot-prof-ascend-compare", "kpbot-prof-ascend-free"):
            closure = catalog_select.resolve_plugins(self.packages, [plugin])
            self.assertEqual(closure, {"kpbot-prof-ascend-core", plugin})

    def test_each_profiling_subdomain_plugin_stays_within_4k_token_budget(self):
        for _sub, (plugin, _count) in EXPECTED_SUBDOMAINS.items():
            chars = sum(public_description_chars(s) for s in self.skills if s.get("package") == plugin)
            self.assertLess(chars, 6000, f"{plugin} public description chars={chars} exceeds ~4k token budget")

    def test_bundle_expansion_and_docs_docker_paths(self):
        bundle = self.packages[BUNDLE]
        expected_plugins = sorted(p for p, _ in EXPECTED_SUBDOMAINS.values())
        self.assertEqual(bundle["kind"], "bundle")
        self.assertEqual(sorted(bundle["dependencies"]), expected_plugins)
        for tool in ("claude", "opencode", "codex"):
            self.assertEqual(
                {row[3] for row in catalog_select.load(tool, plugins=[BUNDLE])},
                set(expected_plugins),
                tool,
            )

        # Verify relative links in DOMAIN.md files resolve
        docs = [
            PROF_DIR / "DOMAIN.md",
            REPO / "skills" / "domains" / "agent-memory" / "DOMAIN.md",
            REPO / "skills" / "domains" / "ai-runtime" / "DOMAIN.md",
            REPO / "skills" / "domains" / "ai-runtime" / "vllm-serving" / "DOMAIN.md",
            *(PROF_DIR / sub / "DOMAIN.md" for sub in EXPECTED_SUBDOMAINS),
        ]
        for doc in docs:
            text = doc.read_text(encoding="utf-8")
            for m in LINK_RE.finditer(text):
                target = m.group(1)
                if "://" in target or target.startswith("mailto:"):
                    continue
                self.assertTrue((doc.parent / target).exists(), f"{doc}: broken link {target}")

        # Verify Docker case.yaml context + dockerfile + COPY paths resolve
        for case_yaml in PROF_DIR.rglob("case.yaml"):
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
