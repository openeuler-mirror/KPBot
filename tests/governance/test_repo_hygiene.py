"""Repository-wide structural hygiene guardrails.

Enforces:
- zero non-ASCII tracked file paths across the repository;
- zero skill-level `.gitattributes` files (line-ending & binary rules live in root `.gitattributes`);
- zero pure-boilerplate skill-level `.gitignore` files already covered by root `.gitignore`;
- clean skill root directories (only standard root files + explicit legacy allowlist).
"""

from __future__ import annotations

import json
import os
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

import skill_integrity_checks  # noqa: E402

LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#]+)\)")

BOILERPLATE_IGNORE_LINES = {
    "results/",
    "/results/",
    "__pycache__/",
    "/__pycache__/",
    "scripts/__pycache__/",
    "*.pyc",
    "*.pyo",
    "cases/*/results/",
    "/cases/*/results/",
    "cases/*/results/**",
    "cases/contract/results/",
}

STANDARD_SKILL_ROOT_FILES = {
    "SKILL.md",
    "skill.yaml",
    "README.md",
    "workflow.yaml",
    "Dockerfile",
    ".dockerignore",
    ".gitignore",
    "requirements.txt",
    "requirements-lock.txt",
    "requirements-cpu-lock.txt",
    "package.json",
    "package-lock.json",
    "deployment.env.example",
}

LEGACY_SKILL_ROOT_ALLOWLIST = {
    "skills/domains/knowledge-meta/kunpeng-microarch": {
        "kunpeng920-microarchitecture.md",
        "kunpeng950-microarchitecture.md",
        "kunpeng_uarch_b-microarchitecture.md",
    },
}

SUBDOMAIN_EXTRA_ENTRIES_ALLOWLIST = {
    "skills/domains/microservice/dpdk": {"dpdk-tuning-runbook.md"},
    "skills/domains/microservice/kitex": {"WORKFLOW.md", "assets"},
    "skills/domains/benchmark-methodology/replay-harness": {"evals"},
}

STANDARD_SKILL_SUBDIRS = {
    "references",
    "scripts",
    "assets",
    "templates",
    "agents",
    "cases",
    "evals",
    "tests",
    "workflows",
}

LEGACY_SKILL_SUBDIR_ALLOWLIST = {
    "skills/domains/ai-runtime/vllm-serving/ascend-vllm-src": {"knowledge"},
    "skills/domains/ai-runtime/vllm-serving/kptools-vllm-ttft": {"payload"},
    "skills/domains/ai-runtime/vllm-tpsplit/kptools-tpsplit-check": {"examples"},
    "skills/domains/bigdata-stream/flink-native/flink-velox-quick-verify": {"scenarios"},
    "skills/domains/bigdata-stream/flink-nexmark/flink-nexmark-bench": {"conf"},
    "skills/domains/bigdata-stream/flink-nexmark/flink-velox-nexmark-agg": {"conf"},
    "skills/domains/bigdata-stream/flink-nexmark/flink-velox-nexmark-expr": {"conf"},
    "skills/domains/bigdata-stream/flink-nexmark/flink-velox-nexmark-join": {"conf"},
    "skills/domains/bigdata-stream/flink-nexmark/flink-velox-nexmark-rank": {"conf"},
    "skills/domains/bigdata-stream/flink-nexmark/flink-velox-performance-verify": {"conf"},
    "skills/domains/simd-codegen/loop-vectorization/apply-vectorization": {"docs"},
    "skills/domains/simd-codegen/media-containers/multimedia-code-optimizer": {"summary"},
    "skills/workflows/interactive-optimizer": {"state"},
    "skills/workflows/kpbot-code-optimizer": {"prompts"},
    "skills/workflows/kpbot-code-optimizer-workflow": {"prompts"},
}


class RepoHygieneTests(unittest.TestCase):
    def test_no_non_ascii_tracked_paths(self) -> None:
        if shutil.which("git") and (REPO / ".git").exists():
            raw = subprocess.check_output(["git", "ls-files", "-z"], cwd=REPO)
            paths = [p.decode("utf-8", errors="replace") for p in raw.split(b"\0") if p]
        else:
            paths = [p.relative_to(REPO).as_posix() for p in REPO.rglob("*") if p.is_file() and ".git" not in p.parts]
        non_ascii = [p for p in paths if any(ord(ch) > 127 for ch in p)]
        self.assertEqual(non_ascii, [], f"non-ASCII file paths are forbidden: {non_ascii}")

    def test_no_skill_level_gitattributes(self) -> None:
        found = sorted(p.relative_to(REPO).as_posix() for p in (REPO / "skills").rglob(".gitattributes"))
        self.assertEqual(found, [], f"skill-level .gitattributes must be consolidated into root .gitattributes: {found}")

    def test_no_boilerplate_skill_level_gitignore(self) -> None:
        offenders: list[str] = []
        for ignore_file in sorted((REPO / "skills").rglob(".gitignore")):
            lines = {
                line.strip()
                for line in ignore_file.read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.lstrip().startswith("#")
            }
            if lines and lines.issubset(BOILERPLATE_IGNORE_LINES):
                offenders.append(ignore_file.relative_to(REPO).as_posix())
        self.assertEqual(offenders, [], f"redundant boilerplate .gitignore files remained under skills/: {offenders}")

    def test_skill_roots_contain_only_standard_files(self) -> None:
        skills = catalog_select.read_catalog(REPO, use_cache=True)[0]
        offenders: list[str] = []
        for entry in skills:
            src = entry["source"].rstrip("/")
            skill_dir = REPO / src
            extra_allowed = LEGACY_SKILL_ROOT_ALLOWLIST.get(src, set())
            for child in sorted(skill_dir.iterdir()):
                if not child.is_file():
                    continue
                if child.name not in STANDARD_SKILL_ROOT_FILES and child.name not in extra_allowed:
                    offenders.append(child.relative_to(REPO).as_posix())
        self.assertEqual(offenders, [], f"unexpected loose files at skill root: {offenders}")

    def test_shared_skill_integrity_shims_pass(self) -> None:
        shims = [
            p
            for p in sorted((REPO / "skills").rglob("cases/skill-integrity/checks.py"))
            if "run_tier_a_checks" in p.read_text(encoding="utf-8")
        ]
        self.assertGreaterEqual(len(shims), 24)
        for shim in shims:
            case_dir = shim.parent
            skill_dir = case_dir.parents[1]
            rc = skill_integrity_checks.run_tier_a_checks(skill_dir, case_dir, write_results=False, quiet=True)
            self.assertEqual(rc, 0, f"shared Tier-A integrity check failed for {skill_dir.relative_to(REPO)}")

    def test_navigation_readmes_exist_and_links_resolve(self) -> None:
        docs_readme = REPO / "docs" / "README.md"
        wf_readme = REPO / "skills" / "workflows" / "README.md"
        self.assertTrue((REPO / "pyproject.toml").is_file())
        for doc in (docs_readme, wf_readme):
            self.assertTrue(doc.is_file(), f"missing navigation doc: {doc}")
            text = doc.read_text(encoding="utf-8")
            for target in LINK_RE.findall(text):
                if target.startswith(("http://", "https://", "mailto:", "skill://")):
                    continue
                self.assertTrue((doc.parent / target).exists(), f"{doc.relative_to(REPO)}: broken link {target!r}")

        wf_text = wf_readme.read_text(encoding="utf-8")
        wf_dirs = sorted(p.name for p in (REPO / "skills" / "workflows").iterdir() if p.is_dir() and (p / "SKILL.md").is_file())
        for wf_id in wf_dirs:
            self.assertIn(f"`{wf_id}`", wf_text, f"skills/workflows/README.md missing workflow skill {wf_id}")

    def test_subdomain_directories_have_no_unapproved_stray_entries(self) -> None:
        offenders: list[str] = []
        domains_root = REPO / "skills" / "domains"
        for domain_dir in sorted(p for p in domains_root.iterdir() if p.is_dir()):
            if not (domain_dir / "domain.yaml").is_file():
                continue
            for sub_dir in sorted(p for p in domain_dir.iterdir() if p.is_dir() and not p.name.startswith(".")):
                sub_rel = sub_dir.relative_to(REPO).as_posix()
                allowed_extra = SUBDOMAIN_EXTRA_ENTRIES_ALLOWLIST.get(sub_rel, set())
                for child in sorted(sub_dir.iterdir()):
                    if child.name in {"DOMAIN.md", ".claude-plugin"} or child.name in allowed_extra:
                        continue
                    if child.is_dir() and (child / "SKILL.md").is_file():
                        continue
                    offenders.append(child.relative_to(REPO).as_posix())
        self.assertEqual(offenders, [], f"unapproved stray entries under split subdomain dirs: {offenders}")

    def test_skill_subdirectories_match_standard_taxonomy(self) -> None:
        skills = catalog_select.read_catalog(REPO, use_cache=True)[0]
        offenders: list[str] = []
        for entry in skills:
            src = entry["source"].rstrip("/")
            skill_dir = REPO / src
            extra_allowed = LEGACY_SKILL_SUBDIR_ALLOWLIST.get(src, set())
            for child in sorted(skill_dir.iterdir()):
                if not child.is_dir() or child.name.startswith(".") or child.name == "__pycache__":
                    continue
                if child.name not in STANDARD_SKILL_SUBDIRS and child.name not in extra_allowed:
                    offenders.append(child.relative_to(REPO).as_posix())
        self.assertEqual(offenders, [], f"non-standard skill subdirectories must not be added: {offenders}")

        singular_public_tests = [
            p.relative_to(REPO).as_posix()
            for p in sorted((REPO / "skills" / "public").iterdir())
            if p.is_dir() and (p / "test").is_dir()
        ]
        self.assertEqual(singular_public_tests, [], f"use plural tests/ instead of test/: {singular_public_tests}")

    def test_root_gitattributes_enforces_lf_for_skill_text_and_binary_for_archives(self) -> None:
        if not (shutil.which("git") and (REPO / ".git").exists()):
            return
        text_samples = [
            "skills/domains/ai-runtime/ascend-pd-serving/kptools-pypto-deploy/skill.yaml",
            "skills/domains/ai-runtime/ascend-pd-serving/kptools-pypto-deploy/evals/eval_queries.json",
            "skills/domains/agentic-infra/cubesandbox/cubesandbox-async-spec-write/cases/spec-write-order/harness_test.go.txt",
        ]
        for rel in text_samples:
            out = subprocess.check_output(["git", "check-attr", "text", "eol", "--", rel], cwd=REPO, text=True)
            self.assertIn("text: auto", out, rel)
            self.assertIn("eol: lf", out, rel)

        binary_samples = [
            "skills/tools/kpbot-milestone-gantt/assets/milestone-schedule-template.xlsx",
            "skills/domains/knowledge-meta/arm-instructions-query/assets/sve_instructions.json.gz",
        ]
        for rel in binary_samples:
            out = subprocess.check_output(["git", "check-attr", "text", "--", rel], cwd=REPO, text=True)
            self.assertIn("text: unset", out, rel)

    def test_skill_integrity_shim_handles_standalone_copy_gracefully(self) -> None:
        src_skill = REPO / "skills" / "tools" / "opt-acceptance-gate"
        with tempfile.TemporaryDirectory(prefix="kpbot-shim-test-") as tmp:
            copied = Path(tmp) / "opt-acceptance-gate"
            shutil.copytree(src_skill, copied)
            shim = copied / "cases" / "skill-integrity" / "checks.py"

            env_no_repo = {k: v for k, v in os.environ.items() if k != "KPBOT_REPO"}
            res_missing = subprocess.run([sys.executable, str(shim)], capture_output=True, text=True, env=env_no_repo)
            self.assertEqual(res_missing.returncode, 2, res_missing.stderr)
            self.assertNotIn("StopIteration", res_missing.stderr)
            self.assertIn("KPBOT_REPO", res_missing.stderr)

            env_with_repo = {**env_no_repo, "KPBOT_REPO": str(REPO)}
            res_ok = subprocess.run([sys.executable, str(shim)], capture_output=True, text=True, env=env_with_repo)
            self.assertEqual(res_ok.returncode, 0, res_ok.stderr or res_ok.stdout)

    def test_compressed_arm_instruction_assets_report_actual_asset_source_filename(self) -> None:
        script = (
            REPO
            / "skills"
            / "domains"
            / "simd-codegen"
            / "loop-vectorization"
            / "apply-vectorization"
            / "scripts"
            / "query_arm_intrinsics.py"
        )
        asset_dir = script.parents[1] / "references" / "arm_instruction_assets"
        proc = subprocess.run(
            [sys.executable, str(script), "lookup", "--instruction", "PMULL", "--isa", "sve", "--json"],
            capture_output=True,
            text=True,
            check=True,
        )
        payload = json.loads(proc.stdout)
        matches = payload.get("matches") or []
        self.assertTrue(matches, "expected PMULL match from compressed SVE instruction asset")
        asset_source = matches[0].get("asset_source")
        self.assertEqual(asset_source, "sve_instructions.json.gz")
        self.assertTrue((asset_dir / asset_source).is_file())


if __name__ == "__main__":
    unittest.main()
