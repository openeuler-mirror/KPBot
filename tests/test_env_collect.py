"""Contract tests for the kptools-env-collect skill.

The tests run the real bash entry point against this host but only use modules
that are fast and safe (os / gpu).  A restricted PATH is used to exercise the
tool-missing degradation path without touching the host environment.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "Plugins/app-tuner/skills/kptools-env-collect"
ENTRY = SKILL / "scripts/collect.sh"


class EnvCollectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="env-collect-test-"))
        self.out_root = self.tmp / "out"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_collect(self, *args, env=None):
        return subprocess.run(
            ["bash", str(ENTRY), *args],
            cwd=self.tmp,
            env=env or os.environ.copy(),
            capture_output=True,
            text=True,
            timeout=180,
        )

    def manifest(self, root=None):
        root = Path(root or self.out_root)
        matches = sorted(root.glob("*/manifest.json"))
        self.assertEqual(len(matches), 1, f"expected one manifest under {root}, got {matches}")
        return matches[0], json.loads(matches[0].read_text(encoding="utf-8"))

    def test_help_lists_modules_and_options(self):
        proc = self.run_collect("-h")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("kptools-env-collect", proc.stdout)
        self.assertIn("--list", proc.stdout)
        self.assertIn("cpu", proc.stdout)
        self.assertIn("all", proc.stdout)

    def test_list_modules(self):
        proc = self.run_collect("--list")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for name in ("cpu", "mem", "disk", "net", "os", "gpu", "bios", "pkg", "irq"):
            self.assertIn(name, proc.stdout)

    def test_single_module_collects_file_and_manifest(self):
        proc = self.run_collect("-m", "os", "-o", str(self.out_root))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        path, data = self.manifest()
        out_dir = path.parent

        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["tool"], "kptools-env-collect")
        self.assertEqual(data["requested_modules"], ["os"])
        self.assertEqual(data["modules"]["os"]["status"], "ok")
        self.assertEqual(data["modules"]["os"]["file"], "os.txt")
        self.assertEqual(data["output_dir"], str(out_dir))
        self.assertIsInstance(data["missing_tools"], list)

        out_file = out_dir / "os.txt"
        self.assertTrue(out_file.is_file())
        self.assertGreater(out_file.stat().st_size, 0)

    def test_multiple_modules_and_deduplication(self):
        proc = self.run_collect("-m", "os, gpu,os", "-o", str(self.out_root))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        _, data = self.manifest()
        self.assertEqual(data["requested_modules"], ["os", "gpu"])
        self.assertEqual(set(data["modules"]), {"os", "gpu"})
        self.assertEqual(data["modules"]["os"]["status"], "ok")
        self.assertEqual(data["modules"]["gpu"]["status"], "ok")

    def test_unknown_module_fails_but_still_writes_manifest(self):
        proc = self.run_collect("-m", "does_not_exist", "-o", str(self.out_root))
        self.assertNotEqual(proc.returncode, 0)
        _, data = self.manifest()
        self.assertEqual(data["modules"]["does_not_exist"]["status"], "failed")

    def test_unknown_module_does_not_abort_requested_modules(self):
        proc = self.run_collect("-m", "os,does_not_exist", "-o", str(self.out_root))
        self.assertNotEqual(proc.returncode, 0)
        _, data = self.manifest()
        self.assertEqual(data["modules"]["os"]["status"], "ok")
        self.assertEqual(data["modules"]["does_not_exist"]["status"], "failed")

    def test_missing_tools_are_reported_as_degradation(self):
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        for tool in ("bash", "cat", "date", "dirname", "mkdir", "sed"):
            real = shutil.which(tool)
            if real:
                (bin_dir / tool).symlink_to(real)

        env = {
            "PATH": str(bin_dir),
            "HOME": str(self.tmp),
            "LANG": "C",
        }
        proc = self.run_collect("-m", "cpu", "-o", str(self.out_root), env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        path, data = self.manifest()
        self.assertEqual(data["modules"]["cpu"]["status"], "ok")
        # missing_tools 只覆盖本次请求模块的依赖；cpu 用到 numactl 与 dmidecode。
        self.assertIn("numactl", data["missing_tools"])
        self.assertIn("dmidecode", data["missing_tools"])
        for tool in ("ethtool", "smartctl", "ipmitool", "npu-smi"):
            self.assertNotIn(tool, data["missing_tools"])
        self.assertGreater((path.parent / "cpu.txt").stat().st_size, 0)

    def test_bios_without_dmidecode_still_ok(self):
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        for tool in ("bash", "cat", "date", "dirname", "mkdir", "sed", "ls",
                     "basename", "stat", "id", "uname", "awk", "grep", "head",
                     "tr", "cut", "sort", "uniq", "wc", "sleep"):
            real = shutil.which(tool)
            if real:
                (bin_dir / tool).symlink_to(real)
        env = {"PATH": str(bin_dir), "HOME": str(self.tmp), "LANG": "C"}
        proc = self.run_collect("-m", "bios", "-o", str(self.out_root), env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        path, data = self.manifest()
        self.assertEqual(data["modules"]["bios"]["status"], "ok")
        text = (path.parent / "bios.txt").read_text(encoding="utf-8", errors="replace")
        self.assertIn("SMT", text)
        self.assertIn("ACPI", text)

    def test_third_party_notice_registers_env_check_tool(self):
        notice = (ROOT / "THIRD PARTY OPEN SOURCE SOFTWARE NOTICE").read_text(encoding="utf-8")
        self.assertIn("env-check-tool", notice)
        skill = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("license: GPL-3.0", skill)

    def test_manifest_output_dir_is_absolute(self):
        proc = subprocess.run(
            ["bash", str(ENTRY), "-m", "os", "-o", "relative-out"],
            cwd=self.tmp,
            capture_output=True,
            text=True,
            timeout=180,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        _, data = self.manifest(self.tmp / "relative-out")
        self.assertTrue(Path(data["output_dir"]).is_absolute())

    def test_only_output_root_is_written(self):
        proc = self.run_collect("-m", "gpu", "-o", str(self.out_root))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(
            {p.name for p in self.tmp.iterdir()},
            {self.out_root.name},
            "entry point must not create files outside the requested output root",
        )

    def test_all_shell_scripts_parse(self):
        scripts = sorted(SKILL.glob("scripts/**/*.sh"))
        self.assertTrue(scripts)
        for script in scripts:
            proc = subprocess.run(
                ["bash", "-n", str(script)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, f"{script}: {proc.stderr}")

    def test_eval_queries_are_valid(self):
        eval_path = SKILL / "evals/eval_queries.json"
        data = json.loads(eval_path.read_text(encoding="utf-8"))
        self.assertEqual(data["skill_name"], "kptools-env-collect")
        self.assertGreaterEqual(len(data["queries"]), 10)
        positives = [q for q in data["queries"] if q["should_trigger"]]
        negatives = [q for q in data["queries"] if not q["should_trigger"]]
        self.assertGreaterEqual(len(positives), 6)
        self.assertGreaterEqual(len(negatives), 4)


if __name__ == "__main__":
    unittest.main()
