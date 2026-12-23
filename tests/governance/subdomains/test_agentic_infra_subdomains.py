"""skills/domains/agentic-infra/ ships as three subdomain plugins + bundle kpbot-agentic-infra.

Pins the agentic-infra subdomain split (docs/governance/repo-structure.md section 1.2):

- every child of skills/domains/agentic-infra/ is domain.yaml, DOMAIN.md or one
  of the three registered subdomain directories (agentenv, agbench, cubesandbox);
- kpbot-eat-task-prepare is re-homed to skills/domains/benchmark-methodology/replay-harness/ and ships in kpbot-bench-replay-harness;
- none of the three kpbot-agentic-* subdomain plugins depends on the app-tuner or
  code-optimizer monoliths;
- agentenv and agbench stay within the ~4k token (~6000 char) budget, while cubesandbox
  declares an explicit size_exception as a single unified product plugin (~4.9k tokens);
- all 8 internal sub-skills of kptools-agentenv-tuning follow their parent into
  kpbot-agentic-agentenv (R11);
- DSH selective install on kpbot-agentic-cubesandbox installs only the 17 DSH-enabled
  source-optimization skills;
- the kpbot-agentic-infra bundle expands to all three subdomain plugins, and all relative
  links in DOMAIN.md documents and Docker case contexts resolve cleanly.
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

AI_DIR = REPO / "skills" / "domains" / "agentic-infra"
EXPECTED_SUBDOMAINS = {
    "agentenv": ("kpbot-agentic-agentenv", 12),        # 4 public + 8 internal children of kptools-agentenv-tuning
    "agbench": ("kpbot-agentic-agbench", 11),
    "cubesandbox": ("kpbot-agentic-cubesandbox", 40),  # 23 tune + 17 optimize (DSH-enabled)
}
BUNDLE = "kpbot-agentic-infra"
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


class AgenticInfraSubdomainSplit(unittest.TestCase):
    def setUp(self):
        self.skills = catalog("skills")["skills"]
        self.packages = catalog("packages")["packages"]
        self.registry = platform_yaml.parse((AI_DIR / "domain.yaml").read_text(encoding="utf-8"))

    def test_domain_root_holds_only_registered_subdomains(self):
        subs = set(self.registry["subdomains"].keys())
        self.assertEqual(subs, set(EXPECTED_SUBDOMAINS.keys()))
        for child in AI_DIR.iterdir():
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

        # Re-homed kpbot-eat-task-prepare lives in benchmark-methodology/replay-harness
        eat = by_id["kpbot-eat-task-prepare"]
        self.assertEqual(eat["domain"], "benchmark-methodology")
        self.assertEqual(eat.get("subdomain"), "replay-harness")
        self.assertEqual(eat["package"], "kpbot-bench-replay-harness")

        # All 8 internal children of kptools-agentenv-tuning ship in kpbot-agentic-agentenv
        children = [s for s in self.skills if s.get("parent") == "kptools-agentenv-tuning"]
        self.assertEqual(len(children), 8)
        for child in children:
            self.assertEqual(child["subdomain"], "agentenv")
            self.assertEqual(child["package"], "kpbot-agentic-agentenv")

    def test_no_agentic_subdomain_plugin_depends_on_core_monoliths(self):
        for _sub, (plugin, _count) in EXPECTED_SUBDOMAINS.items():
            closure = catalog_select.resolve_plugins(self.packages, [plugin])
            self.assertEqual(closure, {plugin})

    def test_token_budgets_and_cubesandbox_size_exception(self):
        for sub in ("agentenv", "agbench"):
            plugin, _ = EXPECTED_SUBDOMAINS[sub]
            chars = sum(public_description_chars(s) for s in self.skills if s.get("package") == plugin)
            self.assertLess(chars, 6000, f"{plugin} public description chars={chars} exceeds ~4k token budget")
        self.assertTrue(self.registry["subdomains"]["cubesandbox"].get("size_exception"))
        cube_chars = sum(
            public_description_chars(s) for s in self.skills if s.get("package") == "kpbot-agentic-cubesandbox"
        )
        self.assertLess(cube_chars, 8000)

    def test_bundle_dsh_filtering_and_docs_docker_paths(self):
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
        # DSH loads only the 17 DSH-enabled source-optimization skills from kpbot-agentic-cubesandbox
        dsh_rows = catalog_select.load("dsh", plugins=["kpbot-agentic-cubesandbox"])
        self.assertEqual(len(dsh_rows), 17)
        self.assertEqual(len(catalog_select.load("dsh", plugins=[BUNDLE])), 17)

        # Verify relative links in DOMAIN.md files resolve
        docs = [
            AI_DIR / "DOMAIN.md",
            REPO / "skills" / "domains" / "benchmark-methodology" / "DOMAIN.md",
            *(AI_DIR / sub / "DOMAIN.md" for sub in EXPECTED_SUBDOMAINS),
        ]
        for doc in docs:
            text = doc.read_text(encoding="utf-8")
            for m in LINK_RE.finditer(text):
                target = m.group(1)
                if "://" in target or target.startswith("mailto:"):
                    continue
                self.assertTrue((doc.parent / target).exists(), f"{doc}: broken link {target}")

        # Verify all 7 Docker case.yaml context + dockerfile + COPY paths resolve
        docker_cases = 0
        for case_yaml in AI_DIR.rglob("case.yaml"):
            txt = case_yaml.read_text(encoding="utf-8")
            ctx_m = re.search(r"^\s*context:\s*(\S+)", txt, re.M)
            df_m = re.search(r"^\s*dockerfile:\s*(\S+)", txt, re.M)
            if not ctx_m or not df_m:
                continue
            docker_cases += 1
            ctx_dir = (case_yaml.parent / ctx_m.group(1)).resolve()
            self.assertEqual(ctx_dir, (REPO / "skills").resolve(), case_yaml)
            dockerfile = ctx_dir / df_m.group(1)
            self.assertTrue(dockerfile.is_file(), f"{case_yaml}: missing {dockerfile}")
            for copy_m in re.finditer(r"^COPY\s+(\S+)\s+\S+", dockerfile.read_text(encoding="utf-8"), re.M):
                src = copy_m.group(1)
                if not src.startswith("--"):
                    self.assertTrue((ctx_dir / src).exists(), f"{dockerfile}: missing COPY source {src}")
        self.assertEqual(docker_cases, 7)


if __name__ == "__main__":
    unittest.main()
