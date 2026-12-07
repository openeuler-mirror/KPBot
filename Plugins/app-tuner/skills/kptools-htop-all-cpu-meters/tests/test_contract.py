#!/usr/bin/env python3
"""Offline contract for the htop CPU meter configuration tool.

No test reads or writes the caller's real htoprc. Process detection is tested
against a synthetic procfs, and normal CLI invocations mock only the htop PID
query so the result never depends on an interactive htop running on the host.
"""

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "configure_htop_cpu_meters.py"
FIXTURES = ROOT / "tests" / "fixtures"
SPEC = importlib.util.spec_from_file_location("htop_cpu_meters_contract", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
RESULTS = Path(__file__).resolve().parents[1] / "cases" / "contract" / "results"
RESULTS.mkdir(parents=True, exist_ok=True)


def invoke(config, *arguments, htop_pids=()):
    command = ["--config", str(config), *arguments]
    stdout = io.StringIO()
    stderr = io.StringIO()
    with mock.patch.object(MODULE, "running_htop_pids", return_value=list(htop_pids)):
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                returncode = MODULE.main(command)
            except SystemExit as error:
                returncode = error.code
    return returncode, stdout.getvalue(), stderr.getvalue()


def unmanaged_lines(data):
    text = MODULE.decode(data) if isinstance(data, bytes) else data
    return [line for line in text.splitlines(keepends=True)
            if MODULE.managed_key(line) is None]


class HtopCpuMetersContract(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="kpbot-htop-contract-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.directory = self.root / "htop"
        self.directory.mkdir()
        self.config = self.directory / "htoprc"

    def use_fixture(self, name):
        self.config.write_bytes((FIXTURES / name).read_bytes())

    def backups(self):
        return sorted(self.directory.glob("htoprc.kpbot-backup-*"))

    def test_01_fixed_values_and_meter_mode_arity(self):
        expected = (
            ("column_meters_0", "LeftCPUs4 CPU Memory Swap"),
            ("column_meter_modes_0", "1 1 1 1"),
            ("column_meters_1", "RightCPUs4 Tasks LoadAverage Uptime"),
            ("column_meter_modes_1", "1 2 2 2"),
        )
        self.assertEqual(MODULE.MANAGED_SETTINGS, expected)
        for meters_index, modes_index in ((0, 1), (2, 3)):
            meters = MODULE.MANAGED_SETTINGS[meters_index][1].split()
            modes = MODULE.MANAGED_SETTINGS[modes_index][1].split()
            self.assertEqual(len(meters), 4)
            self.assertEqual(len(modes), len(meters))
            self.assertTrue(all(mode in ("1", "2") for mode in modes))

    def test_02_preview_prints_diff_without_writes(self):
        self.use_fixture("htoprc-existing.txt")
        before = self.config.read_bytes()
        metadata_before = self.config.stat()
        files_before = sorted(path.name for path in self.directory.iterdir())
        code, output, error = invoke(self.config)
        self.assertEqual((code, error), (0, ""))
        self.assertIn("状态：would_change", output)
        self.assertIn("column_meters_0=LeftCPUs4 CPU Memory Swap", output)
        self.assertIn("未写入任何文件", output)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertEqual(self.config.stat().st_mtime_ns, metadata_before.st_mtime_ns)
        self.assertEqual(sorted(path.name for path in self.directory.iterdir()), files_before)
        self.assertEqual(self.backups(), [])

    def test_03_apply_sets_exact_values_and_preserves_every_other_line(self):
        self.use_fixture("htoprc-existing.txt")
        before = self.config.read_bytes()
        code, output, error = invoke(self.config, "--apply")
        self.assertEqual((code, error), (0, ""))
        self.assertIn("状态：updated", output)
        self.assertIn("通过回读校验", output)
        self.assertEqual(MODULE.compliance_errors(MODULE.decode(self.config.read_bytes())), [])
        self.assertIn(b"show_cpu_usage=0\n", self.config.read_bytes())
        self.assertIn(b"left_meters=LeftCPUs Memory Swap\n", self.config.read_bytes())
        self.assertEqual(unmanaged_lines(self.config.read_bytes()), unmanaged_lines(before))
        self.assertFalse(list(self.directory.glob(".htoprc.kpbot-new-*")))

    def test_04_backup_is_byte_exact_and_original_mode_is_preserved(self):
        self.use_fixture("htoprc-existing.txt")
        before = self.config.read_bytes()
        self.config.chmod(0o640)
        code, output, error = invoke(self.config, "--apply")
        self.assertEqual((code, error), (0, ""))
        backups = self.backups()
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), before)
        self.assertEqual(backups[0].stat().st_mode & 0o777, 0o640)
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o640)
        self.assertIn(str(backups[0]), output)
        backups[0].replace(self.config)
        self.assertEqual(self.config.read_bytes(), before)

    def test_05_repeat_apply_is_unchanged_and_adds_no_backup(self):
        self.use_fixture("htoprc-existing.txt")
        self.assertEqual(invoke(self.config, "--apply")[0], 0)
        after_first = self.config.read_bytes()
        mtime_first = self.config.stat().st_mtime_ns
        backup_count = len(self.backups())
        code, output, error = invoke(self.config, "--apply")
        self.assertEqual((code, error), (0, ""))
        self.assertIn("状态：unchanged", output)
        self.assertIn("未创建备份", output)
        self.assertEqual(self.config.read_bytes(), after_first)
        self.assertEqual(self.config.stat().st_mtime_ns, mtime_first)
        self.assertEqual(len(self.backups()), backup_count)

    def test_06_missing_file_preview_has_no_parent_or_file_side_effect(self):
        missing = self.root / "new-parent" / "htoprc"
        code, output, error = invoke(missing)
        self.assertEqual((code, error), (0, ""))
        self.assertIn("状态：would_change", output)
        self.assertFalse(missing.exists())
        self.assertFalse(missing.parent.exists())

    def test_07_missing_file_apply_creates_private_config_then_checks_ok(self):
        missing = self.root / "new-parent" / "htoprc"
        code, output, error = invoke(missing, "--apply")
        self.assertEqual((code, error), (0, ""))
        self.assertIn("状态：updated", output)
        self.assertIn("备份：无", output)
        self.assertEqual(missing.stat().st_mode & 0o777, 0o600)
        self.assertEqual(MODULE.compliance_errors(MODULE.decode(missing.read_bytes())), [])
        self.assertEqual(list(missing.parent.glob("htoprc.kpbot-backup-*")), [])
        code, output, error = invoke(missing, "--check")
        self.assertEqual((code, error), (0, ""))
        self.assertIn("状态：ok", output)

    def test_08_duplicate_keys_collapse_but_comments_and_legacy_keys_survive(self):
        self.use_fixture("htoprc-duplicates.txt")
        code, output, error = invoke(self.config, "--apply")
        self.assertEqual((code, error), (0, ""))
        text = MODULE.decode(self.config.read_bytes())
        values = MODULE.managed_values(text)
        for key, value in MODULE.MANAGED_SETTINGS:
            self.assertEqual(values[key], [value])
        self.assertEqual(text.count("# column_meters_0=ThisCommentMustStay"), 1)
        self.assertIn("left_meters=LegacyLeft Memory\n", text)
        self.assertIn("fields=0 1 2\n", text)

    def test_09_check_rejects_wrong_values_without_modifying_file(self):
        self.use_fixture("htoprc-existing.txt")
        before = self.config.read_bytes()
        code, output, error = invoke(self.config, "--check")
        self.assertEqual(code, 1)
        self.assertEqual(output, "")
        self.assertIn("状态：noncompliant", error)
        self.assertIn("column_meters_0: current=", error)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertEqual(self.backups(), [])

    def test_10_check_rejects_duplicates_and_missing_file(self):
        self.use_fixture("htoprc-duplicates.txt")
        before = self.config.read_bytes()
        code, output, error = invoke(self.config, "--check")
        self.assertEqual(code, 1)
        self.assertEqual(output, "")
        self.assertIn("column_meters_0: current=", error)
        self.assertEqual(self.config.read_bytes(), before)
        missing = self.root / "missing" / "htoprc"
        code, output, error = invoke(missing, "--check")
        self.assertEqual(code, 1)
        self.assertIn("配置文件不存在", error)
        self.assertFalse(missing.parent.exists())

    def test_11_symlink_is_rejected_without_touching_target(self):
        target = self.root / "target-sentinel"
        target.write_bytes(b"do-not-touch\n")
        self.config.symlink_to(target)
        code, output, error = invoke(self.config, "--apply")
        self.assertEqual(code, 1)
        self.assertEqual(output, "")
        self.assertIn("符号链接", error)
        self.assertTrue(self.config.is_symlink())
        self.assertEqual(target.read_bytes(), b"do-not-touch\n")
        self.assertEqual(self.backups(), [])

    def test_12_non_regular_path_is_rejected(self):
        self.config.mkdir()
        code, output, error = invoke(self.config, "--apply")
        self.assertEqual(code, 1)
        self.assertEqual(output, "")
        self.assertIn("不是普通文件", error)
        self.assertTrue(self.config.is_dir())
        self.assertEqual(self.backups(), [])

    def test_13_running_same_uid_htop_blocks_apply_without_signals(self):
        self.use_fixture("htoprc-existing.txt")
        before = self.config.read_bytes()
        with mock.patch("os.kill") as kill:
            code, output, error = invoke(self.config, "--apply", htop_pids=(123, 456))
        self.assertEqual(code, 1)
        self.assertEqual(output, "")
        self.assertIn("检测到当前用户的 htop 正在运行", error)
        self.assertIn("123, 456", error)
        self.assertIn("未写入任何文件", error)
        kill.assert_not_called()
        self.assertEqual(self.config.read_bytes(), before)
        self.assertEqual(self.backups(), [])

    def test_14_synthetic_procfs_only_matches_exact_htop_comm(self):
        proc = self.root / "proc"
        for pid, command in ((101, "htop\n"), (102, "htop-debug\n"),
                             (103, "bash\n"), (104, "htop")):
            directory = proc / str(pid)
            directory.mkdir(parents=True)
            (directory / "comm").write_text(command, encoding="utf-8")
        (proc / "self").mkdir()
        (proc / "self" / "comm").write_text("htop\n", encoding="utf-8")
        (proc / "105").mkdir()
        self.assertEqual(MODULE.running_htop_pids(proc), [101, 104])

    def test_15_crlf_style_is_preserved_for_changed_and_appended_lines(self):
        self.config.write_bytes(
            b"fields=0 1\r\ncolumn_meters_0=wrong\r\ncolor_scheme=5\r\n"
        )
        code, output, error = invoke(self.config, "--apply")
        self.assertEqual((code, error), (0, ""))
        data = self.config.read_bytes()
        self.assertTrue(data.startswith(b"fields=0 1\r\ncolumn_meters_0=LeftCPUs4 CPU Memory Swap\r\n"))
        self.assertTrue(data.endswith(b"column_meter_modes_1=1 2 2 2\r\n"))
        self.assertNotIn(b"\n", data.replace(b"\r\n", b""))
        self.assertIn(b"color_scheme=5\r\n", data)

    def test_16_no_final_newline_never_glues_an_appended_key(self):
        self.config.write_bytes(b"fields=0 1 2")
        code, output, error = invoke(self.config, "--apply")
        self.assertEqual((code, error), (0, ""))
        data = self.config.read_bytes()
        self.assertTrue(data.startswith(b"fields=0 1 2\ncolumn_meters_0="))
        self.assertNotIn(b"2column_meters", data)
        self.assertEqual(MODULE.compliance_errors(MODULE.decode(data)), [])

    def test_17_unrelated_non_utf8_bytes_survive(self):
        self.config.write_bytes(b"custom=\xff\x80\ncolumn_meters_0=old\n# \xfe\n")
        code, output, error = invoke(self.config, "--apply")
        self.assertEqual((code, error), (0, ""))
        data = self.config.read_bytes()
        self.assertIn(b"custom=\xff\x80\n", data)
        self.assertIn(b"# \xfe\n", data)
        self.assertEqual(MODULE.compliance_errors(MODULE.decode(data)), [])

    def test_18_unexpected_arguments_return_two_without_creating_file(self):
        missing = self.root / "never-created" / "htoprc"
        code, output, error = invoke(missing, "--apply", "--check")
        self.assertEqual(code, 2)
        self.assertIn("not allowed with argument", error)
        self.assertFalse(missing.parent.exists())

    def test_19_real_cli_help_documents_modes_scopes_and_exit_codes(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--help"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        for phrase in ("LeftCPUs4", "RightCPUs4", "--apply", "--check",
                       "Exit codes:", "0:", "1:", "2:", "~/.config/htop/htoprc"):
            self.assertIn(phrase, result.stdout)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(HtopCpuMetersContract)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    report = {
        "success": result.wasSuccessful(),
        "requires_live_htop_tui": False,
        "uses_temporary_config_and_synthetic_procfs": True,
        "tests": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "skipped": len(result.skipped),
    }
    (RESULTS / "result.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    sys.exit(0 if result.wasSuccessful() else 1)
