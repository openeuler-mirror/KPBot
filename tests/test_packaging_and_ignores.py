"""Guardrails for .gitignore, npm packaging exclusions, and OpenCode XDG_CONFIG_HOME parity."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


class PackagingAndIgnoreTests(unittest.TestCase):
    def test_gitignore_covers_split_subdomain_case_results(self) -> None:
        sample_paths = [
            "skills/domains/agentic-infra/cubesandbox/cubesandbox-deployment/cases/deployment-contract/results/out.json",
            "skills/domains/os-system-tuning/os-optimization/cases/demo/results/out.json",
            "skills/tools/kptools-memory-dimm-inventory/cases/contract/results/out.json",
            "skills/workflows/verify-optimization/cases/repeated-measurement-contract/results/out.json",
        ]
        gitignore_lines = {
            line.strip()
            for line in (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        }
        self.assertIn("skills/domains/*/*/cases/*/results/", gitignore_lines)
        self.assertIn("skills/domains/*/*/*/cases/*/results/", gitignore_lines)

        if shutil.which("git") is None:
            return

        if (REPO / ".git").exists():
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

    def test_package_json_excludes_bytecode_and_case_results_and_uses_gitcode_url(self) -> None:
        pkg = json.loads((REPO / "package.json").read_text(encoding="utf-8"))
        files = pkg.get("files", [])
        for exclusion in ("!**/__pycache__/**", "!**/*.pyc", "!skills/**/cases/*/results/**"):
            self.assertIn(exclusion, files)
        self.assertEqual(pkg.get("homepage"), "https://gitcode.com/openeuler/KPBot")
        self.assertEqual((pkg.get("repository") or {}).get("url"), "https://gitcode.com/openeuler/KPBot.git")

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
