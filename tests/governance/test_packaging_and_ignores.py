"""Guardrails for .gitignore, npm packaging exclusions, examples sanitization, and OpenCode XDG_CONFIG_HOME parity."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BOILERPLATE_IGNORE_LINES = {"results/", "/results/", "__pycache__/", "/__pycache__/", "*.pyc", "*.pyo"}
RFC1918_RE = re.compile(r"\b(?:10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d{1,3}\.\d{1,3}\b")
MAC_RE = re.compile(r"\b(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}\b")
UUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
USER_PATH_RE = re.compile(r"/Users/[A-Za-z0-9_.-]+")
DMI_SERIAL_RE = re.compile(r"(?m)^[ \t]*Serial Number:[ \t]*(.+)$")
ALLOWED_MACS = {"00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff"}
GPT_TYPE_GUIDS = {
    "c12a7328-f81f-11d2-ba4b-00a0c93ec93b",
    "0fc63daf-8483-4772-8e79-3d69d8477de4",
    "e6d6d379-f507-44c2-a23c-238f2a3df928",
}
SAFE_DMI_SERIALS = {"to be filled by o.e.m.", "not specified", "no dimm", "unknown", "none", "<redacted>"}
COMPAT_PAIRS = (
    ("hardware-cpu.txt", "cpu-info.txt"),
    ("hardware-cpu.txt", "numa-topology.txt"),
    ("hardware-memory.txt", "memory-info.txt"),
    ("hardware-disk.txt", "disk-info.txt"),
    ("hardware-nic.txt", "nic-info.txt"),
    ("os-config.txt", "os-kernel.txt"),
    ("software-versions.txt", "compiler-runtime.txt"),
    ("os-config.txt", "thp-status.txt"),
    ("os-config.txt", "hugepages-status.txt"),
)


class PackagingAndIgnoreTests(unittest.TestCase):
    def test_gitignore_covers_split_subdomain_case_results(self) -> None:
        sample_paths = [
            "skills/domains/agentic-infra/cubesandbox/cubesandbox-deployment/cases/deployment-contract/results/out.json",
            "skills/domains/ai-runtime/ray-data/kptools-ray-data-benchmark/results/run-001/out.json",
            "skills/domains/profiling-observability/host-observability/kptools-numa-lmbench-bandwidth/results/out.json",
            "skills/domains/os-system-tuning/os-optimization/results/out.json",
            "skills/domains/os-system-tuning/os-optimization/cases/demo/results/out.json",
            "skills/tools/kptools-memory-dimm-inventory/results/out.json",
            "skills/tools/kptools-memory-dimm-inventory/cases/contract/results/out.json",
            "skills/workflows/verify-optimization/results/out.json",
            "skills/workflows/verify-optimization/cases/repeated-measurement-contract/results/out.json",
            "skills/public/kunpeng-knowledge/skills/kunpeng-knowledge/results/out.json",
            "skills/public/kunpeng-knowledge/skills/kunpeng-knowledge/cases/agent-wiki-query/results/out.json",
            "environment-backup/bios-info.txt",
            "env-backup-0626/bios-info.txt",
        ]
        gitignore_lines = {
            line.strip()
            for line in (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        }
        self.assertIn("/catalog/skills.json", gitignore_lines)
        self.assertIn("/catalog/packages.json", gitignore_lines)
        self.assertIn("/catalog/capabilities.json", gitignore_lines)
        self.assertIn("skills/domains/*/*/cases/*/results/", gitignore_lines)
        self.assertIn("skills/domains/*/*/*/cases/*/results/", gitignore_lines)
        self.assertIn("skills/public/*/skills/*/cases/*/results/", gitignore_lines)
        self.assertIn("/environment-backup*/", gitignore_lines)
        self.assertIn("/env-backup-*/", gitignore_lines)
        for retired_pattern in (
            "skills/*/skills/*/cases/*/results/",
            "skills/*/skills/*/*/cases/*/results/",
            "skills/*/skills/*/subskills/*/cases/*/results/",
        ):
            self.assertNotIn(retired_pattern, gitignore_lines, f"retired legacy ignore remained: {retired_pattern}")

        for case_ignore in (REPO / "skills").rglob("cases/*/.gitignore"):
            lines = {
                line.strip()
                for line in case_ignore.read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.lstrip().startswith("#")
            }
            self.assertFalse(
                bool(lines) and lines.issubset(BOILERPLATE_IGNORE_LINES),
                f"redundant boilerplate case .gitignore remained: {case_ignore.relative_to(REPO)}",
            )

        if shutil.which("git") is None:
            return

        if (REPO / ".git").exists():
            tracked = subprocess.check_output(["git", "ls-files"], cwd=REPO, text=True).splitlines()
            committed_results = [p for p in tracked if "/cases/" in p and "/results/" in p]
            self.assertEqual(committed_results, [], f"case run outputs must not be committed: {committed_results}")
            proc = subprocess.run(
                ["git", "check-ignore", *sample_paths],
                cwd=REPO,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"git check-ignore missed paths: {proc.stdout!r} {proc.stderr!r}")
            self.assertEqual(set(proc.stdout.strip().splitlines()), set(sample_paths))
        else:
            tmp = Path(tempfile.mkdtemp(prefix="kpbot-gitignore-test-"))
            try:
                subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
                shutil.copy2(REPO / ".gitignore", tmp / ".gitignore")
                proc = subprocess.run(
                    ["git", "check-ignore", *sample_paths],
                    cwd=tmp,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, f"git check-ignore missed paths: {proc.stdout!r} {proc.stderr!r}")
                self.assertEqual(set(proc.stdout.strip().splitlines()), set(sample_paths))
            finally:
                shutil.rmtree(tmp, ignore_errors=True)

    def test_examples_preserve_backup_outputs_and_sanitize_host_identifiers(self) -> None:
        for role in ("client", "server"):
            backup_dir = REPO / "examples" / "app-tuner" / "mysql-test" / "backup" / role / "env-backup-0626"
            self.assertTrue(backup_dir.is_dir(), f"missing example backup dir: {backup_dir}")
            self.assertTrue((backup_dir / "environment-backup-report.html").is_file())
            self.assertTrue((backup_dir / "command-manifest.txt").is_file())
            for src, dst in COMPAT_PAIRS:
                self.assertEqual(
                    (backup_dir / src).read_bytes(),
                    (backup_dir / dst).read_bytes(),
                    f"{role}: compatibility file {dst} diverged from {src}",
                )

        for ex_file in sorted((REPO / "examples").rglob("*")):
            if not ex_file.is_file():
                continue
            rel = ex_file.relative_to(REPO).as_posix()
            text = ex_file.read_text(encoding="utf-8", errors="replace")
            self.assertEqual(RFC1918_RE.findall(text), [], f"{rel}: unsanitized RFC1918 IP in examples/")
            real_macs = [m for m in MAC_RE.findall(text) if m.lower() not in ALLOWED_MACS]
            self.assertEqual(real_macs, [], f"{rel}: unsanitized MAC address in examples/: {real_macs[:5]}")
            real_uuids = [
                u
                for u in UUID_RE.findall(text)
                if u.lower() not in GPT_TYPE_GUIDS and not u.lower().startswith("00000000-0000-4000-8000-")
            ]
            self.assertEqual(real_uuids, [], f"{rel}: unsanitized UUID in examples/: {real_uuids[:5]}")
            self.assertEqual(USER_PATH_RE.findall(text), [], f"{rel}: personal /Users/ path in examples/")
            for dmi_serial in DMI_SERIAL_RE.findall(text):
                self.assertIn(
                    dmi_serial.strip().lower(),
                    SAFE_DMI_SERIALS,
                    f"{rel}: unsanitized DMI Serial Number: {dmi_serial!r}",
                )

    def test_package_json_excludes_bytecode_case_results_and_examples_and_uses_gitcode_url(self) -> None:
        pkg = json.loads((REPO / "package.json").read_text(encoding="utf-8"))
        files = pkg.get("files", [])
        for exclusion in (
            "!**/__pycache__/**",
            "!**/*.pyc",
            "!skills/**/cases/*/results/**",
            "!docs/README.md",
            "!skills/workflows/README.md",
        ):
            self.assertIn(exclusion, files)
        self.assertFalse(
            (REPO / "skills" / ".npmignore").exists(),
            "skills/.npmignore must not strip skill.yaml-declared cases/evals/tests resources from npm pack",
        )
        npmignore_lines = {
            line.strip()
            for line in (REPO / ".npmignore").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        }
        for ignore_entry in (
            "skills/**/cases/*/results/",
            "docs/README.md",
            "skills/workflows/README.md",
            "examples/",
        ):
            self.assertIn(ignore_entry, npmignore_lines)
        for forbidden_broad_ignore in (
            "skills/**/cases/",
            "skills/**/evals/",
            "skills/**/tests/",
            "skills/**/test/",
        ):
            self.assertNotIn(forbidden_broad_ignore, npmignore_lines)
        self.assertFalse(
            any(entry.rstrip("/") == "examples" or entry.startswith("examples/") for entry in files),
            "package.json files whitelist must not distribute examples/",
        )
        scripts = pkg.get("scripts") or {}
        self.assertIn("build_catalog.py", scripts.get("build:catalog", ""))
        self.assertIn("build_capability_index.py", scripts.get("build:catalog", ""))
        self.assertIn("python3", scripts.get("build:catalog", ""))
        self.assertIn("python", scripts.get("build:catalog", ""))
        self.assertIn("build:catalog", scripts.get("prepack", ""))
        self.assertIn("build:catalog", scripts.get("pack:inspect", ""))
        self.assertIn("build:catalog", scripts.get("prepublishOnly", ""))
        self.assertEqual(pkg.get("homepage"), "https://gitcode.com/openeuler/KPBot")
        self.assertEqual((pkg.get("repository") or {}).get("url"), "https://gitcode.com/openeuler/KPBot.git")

    def test_clean_tree_npm_pack_materializes_catalog_via_prepack(self) -> None:
        if shutil.which("npm") is None:
            self.skipTest("npm is required to verify clean-tree npm pack prepack lifecycle")
        catalog_files = [
            REPO / "catalog" / name
            for name in ("skills.json", "packages.json", "capabilities.json")
        ]
        saved = {p: p.read_bytes() for p in catalog_files if p.is_file()}
        tmp_cache = Path(tempfile.mkdtemp(prefix="kpbot-npm-cache-"))
        try:
            for p in catalog_files:
                p.unlink(missing_ok=True)
            proc = subprocess.run(
                ["npm", "pack", "--dry-run", "--json", "--cache", str(tmp_cache)],
                cwd=REPO,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            parsed = json.loads(proc.stdout)
            if isinstance(parsed, list):
                entry = parsed[0]
            else:
                entry = next(iter(parsed.values()))
            packed = {item["path"] for item in entry.get("files", [])}
            for expected in (
                "catalog/README.md",
                "catalog/skills.json",
                "catalog/packages.json",
                "catalog/capabilities.json",
            ):
                self.assertIn(expected, packed, f"clean-tree npm pack missed {expected}")
        finally:
            for p in catalog_files:
                if p in saved:
                    p.write_bytes(saved[p])
                else:
                    p.unlink(missing_ok=True)
            shutil.rmtree(tmp_cache, ignore_errors=True)

    def test_opencode_global_install_and_uninstall_honor_xdg_config_home(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="kpbot-xdg-test-"))
        try:
            fake_home = tmp / "home"
            xdg_home = tmp / "custom-xdg"
            fake_home.mkdir()
            xdg_home.mkdir()
            env = os.environ.copy()
            env["HOME"] = str(fake_home)
            env["XDG_CONFIG_HOME"] = str(xdg_home)

            inst = subprocess.run(
                ["bash", str(REPO / "install.sh"), "global", "opencode", "--plugins", "kpbot-pr-maintainer"],
                cwd=REPO,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(inst.returncode, 0, inst.stderr or inst.stdout)
            manifest = xdg_home / "opencode" / "kpbot-manifest.json"
            self.assertTrue(manifest.is_file(), "manifest not written under XDG_CONFIG_HOME/opencode")
            self.assertFalse((fake_home / ".config" / "opencode").exists())
            self.assertTrue((xdg_home / "opencode" / "skills" / "kpbot-pr-maintainer" / "SKILL.md").is_file())

            uninst = subprocess.run(
                ["bash", str(REPO / "bin" / "_uninstall.sh"), "global", "opencode"],
                cwd=REPO,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(uninst.returncode, 0, uninst.stderr or uninst.stdout)
            self.assertFalse(manifest.exists())
            self.assertFalse((xdg_home / "opencode" / "skills" / "kpbot-pr-maintainer").exists())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_opencode_global_install_and_uninstall_default_to_home_config_when_xdg_unset(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="kpbot-xdg-default-test-"))
        try:
            fake_home = tmp / "home"
            fake_home.mkdir()
            env = os.environ.copy()
            env["HOME"] = str(fake_home)
            env.pop("XDG_CONFIG_HOME", None)

            inst = subprocess.run(
                ["bash", str(REPO / "install.sh"), "global", "opencode", "--plugins", "kpbot-pr-maintainer"],
                cwd=REPO,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(inst.returncode, 0, inst.stderr or inst.stdout)
            default_root = fake_home / ".config" / "opencode"
            manifest = default_root / "kpbot-manifest.json"
            self.assertTrue(manifest.is_file(), "manifest not written under HOME/.config/opencode")
            self.assertTrue((default_root / "skills" / "kpbot-pr-maintainer" / "SKILL.md").is_file())

            uninst = subprocess.run(
                ["bash", str(REPO / "bin" / "_uninstall.sh"), "global", "opencode"],
                cwd=REPO,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(uninst.returncode, 0, uninst.stderr or uninst.stdout)
            self.assertFalse(manifest.exists())
            self.assertFalse((default_root / "skills" / "kpbot-pr-maintainer").exists())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
