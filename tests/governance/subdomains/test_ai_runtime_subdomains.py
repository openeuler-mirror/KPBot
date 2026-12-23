"""skills/domains/ai-runtime/ ships as eight subdomain plugins + bundle kpbot-ai-runtime.

Pins the ai-runtime subdomain split (docs/governance/repo-structure.md section 1.2):

- every child of skills/domains/ai-runtime/ is domain.yaml, DOMAIN.md or one of
  the eight registered subdomain directories;
- none of the eight kpbot-ai-* subdomain plugins depends on the app-tuner or
  code-optimizer monoliths;
- every kpbot-ai-* subdomain plugin's public descriptions stay within the ~4k
  token (~6000 char) budget;
- internal sub-skills follow R11 (sub-skills of vllm-serving workflows ship with
  kpbot-ai-vllm-serving, while sub-skills of external app-tuner parents stay in
  app-tuner);
- the kpbot-ai-runtime bundle expands to all eight subdomain plugins across
  claude, opencode, codex and dsh, and all relative links in generated DOMAIN.md
  documents resolve cleanly.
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
import validate_catalog  # noqa: E402

AI_DIR = REPO / "skills" / "domains" / "ai-runtime"
EXPECTED_SUBDOMAINS = {
    "vllm-serving": ("kpbot-ai-vllm-serving", 39),     # 19 public + 20 internal children (+ ascend-vllm-src in kpbot-prof-ascend-core)
    "vllm-tpsplit": ("kpbot-ai-vllm-tpsplit", 7),
    "ascend-pd-serving": ("kpbot-ai-ascend-pd", 13),
    "kv-cache-transport": ("kpbot-ai-kv-cache", 9),
    "ascend-training": ("kpbot-ai-ascend-training", 7),  # + accelerator-optimization in app-tuner
    "pytorch-ort-cpu": ("kpbot-ai-pytorch-ort", 11),
    "tensorflow": ("kpbot-ai-tensorflow", 8),
    "ray-data": ("kpbot-ai-ray-data", 6),
}
BUNDLE = "kpbot-ai-runtime"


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


class AiRuntimeSubdomainSplit(unittest.TestCase):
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

    def test_plugin_counts_and_internal_parent_ownership(self):
        by_id = {s["id"]: s for s in self.skills}
        for sub, (plugin, expected_pkg_count) in EXPECTED_SUBDOMAINS.items():
            self.assertEqual(self.registry["subdomains"][sub]["plugin"], plugin)
            members = [s for s in self.skills if s.get("package") == plugin]
            self.assertEqual(len(members), expected_pkg_count, plugin)
        # External-parent internal sub-skills follow their parent's package while living in their subdomain dir
        self.assertEqual(by_id["ascend-vllm-src"]["subdomain"], "vllm-serving")
        self.assertEqual(by_id["ascend-vllm-src"]["package"], "kpbot-prof-ascend-core")
        self.assertEqual(by_id["accelerator-optimization"]["subdomain"], "ascend-training")
        self.assertEqual(by_id["accelerator-optimization"]["package"], "app-tuner")
        # Reunited internal summary sub-skills ship with their vllm-serving parent
        for sid in ("summarize-capture-findings", "summarize-fastokens-migration"):
            self.assertEqual(by_id[sid]["domain"], "ai-runtime")
            self.assertEqual(by_id[sid]["subdomain"], "vllm-serving")
            self.assertEqual(by_id[sid]["package"], "kpbot-ai-vllm-serving")

    def test_no_ai_subdomain_plugin_depends_on_core_monoliths(self):
        for _sub, (plugin, _count) in EXPECTED_SUBDOMAINS.items():
            closure = catalog_select.resolve_plugins(self.packages, [plugin])
            self.assertNotIn("app-tuner", closure, plugin)
            self.assertNotIn("code-optimizer", closure, plugin)

    def test_each_ai_subdomain_plugin_stays_within_4k_token_budget(self):
        for _sub, (plugin, _count) in EXPECTED_SUBDOMAINS.items():
            chars = sum(public_description_chars(s) for s in self.skills if s.get("package") == plugin)
            self.assertLess(chars, 6000, f"{plugin} public description chars={chars} exceeds ~4k token budget")

    def test_bundle_and_platform_exclusions(self):
        bundle = self.packages[BUNDLE]
        expected_plugins = sorted(p for p, _ in EXPECTED_SUBDOMAINS.values())
        self.assertEqual(bundle["kind"], "bundle")
        self.assertEqual(sorted(bundle["dependencies"]), expected_plugins)
        self.assertEqual(
            {row[3] for row in catalog_select.load("claude", plugins=[BUNDLE])},
            set(expected_plugins),
        )
        # Codex and DSH exclude the 7 Claude-pipeline tf-* skills on kpbot-ai-tensorflow, keeping only tf-inference-opt
        for tool in ("codex", "dsh"):
            tf_ids = [row[0] for row in catalog_select.load(tool, plugins=["kpbot-ai-tensorflow"])]
            self.assertEqual(tf_ids, ["tf-inference-opt"], tool)

    def test_marketplace_and_generated_domain_doc_links(self):
        mp = {
            p["name"]: p
            for p in json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))["plugins"]
        }
        for _sub, (plugin, _count) in EXPECTED_SUBDOMAINS.items():
            self.assertIn(plugin, mp)
        self.assertIn(BUNDLE, mp)

        for doc in [AI_DIR / "DOMAIN.md"] + [AI_DIR / sub / "DOMAIN.md" for sub in EXPECTED_SUBDOMAINS]:
            text = doc.read_text(encoding="utf-8")
            for target in re.findall(r"\]\(([^)\s]+)\)", text):
                if re.match(r"^[a-z]+:", target) or target.startswith("#"):
                    continue
                bare = target.split("#")[0]
                if bare:
                    self.assertTrue((doc.parent / bare).exists(), f"broken link in {doc}: {target}")

    def test_strict_catalog_validator_passes(self):
        self.assertEqual(validate_catalog.main(["--strict"]), 0)


if __name__ == "__main__":
    unittest.main()
