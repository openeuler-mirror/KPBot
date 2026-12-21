"""Contract tests for the kptools-perf-collect workflow skill.

Tests exercise the real entry point with fast items only.  Hardware-heavy items
(perf/pyspy/austin/NPU) are covered through their dry-run/skip paths so the
suite stays deterministic on CI hosts without those devices.
"""

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills/tools/kptools-perf-collect"
ENTRY = SKILL / "scripts/collect.sh"


class PerfCollectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="perf-collect-test-"))
        self.run_dir = self.tmp / "run"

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

    def manifest(self, run_dir=None):
        path = Path(run_dir or self.run_dir) / "manifest.json"
        self.assertTrue(path.is_file(), f"missing manifest: {path}")
        return json.loads(path.read_text(encoding="utf-8"))

    def test_help_and_item_list(self):
        proc = self.run_collect("--help")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("kptools-perf-collect", proc.stdout)
        self.assertIn("--items", proc.stdout)
        self.assertIn("--run-dir", proc.stdout)

        proc = self.run_collect("--list-items")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for item in (
            "ps_threads",
            "thread_affinity",
            "perf_hotspot",
            "pyspy",
            "austin",
            "disk_io",
            "net_dev",
            "mem_affinity",
            "npu_util",
            "ub_bandwidth",
            "npu_profiling",
            "topdown",
            "cpu_util",
        ):
            self.assertIn(item, proc.stdout)

    def test_dry_run_plans_without_writing_artifacts(self):
        proc = self.run_collect(
            "--items", "ps_threads,npu_profiling,topdown",
            "--dry-run", "-p", str(os.getpid()),
            "--run-dir", str(self.run_dir),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.manifest()
        self.assertTrue(data["dry_run"])
        self.assertEqual(data["requested_items"], ["ps_threads", "npu_profiling", "topdown"])
        self.assertEqual(data["items"]["threads"]["status"], "skipped")
        self.assertIn("ps_threads.sh", data["items"]["threads"]["cmd"])
        self.assertIn("dry-run", data["items"]["threads"]["note"])
        self.assertEqual(data["items"]["npu_profiling"]["status"], "skipped")
        self.assertIn("--url", data["items"]["npu_profiling"]["note"])
        self.assertEqual(data["items"]["topdown"]["status"], "skipped")
        self.assertEqual(data["items"]["threads"]["files"], [])

    def test_ps_threads_collects_real_artifact(self):
        proc = self.run_collect(
            "--items", "ps_threads", "-p", str(os.getpid()),
            "-d", "1", "--run-dir", str(self.run_dir),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.manifest()
        item = data["items"]["threads"]
        self.assertEqual(item["status"], "ok")
        self.assertIn("ps_threads/threads.txt", item["files"])
        self.assertTrue((self.run_dir / "ps_threads/threads.txt").is_file())
        self.assertEqual(data["target"]["pid"], os.getpid())
        self.assertEqual(data["phase"], "during")
        for key in ("perf", "pyspy", "npu_smi", "iostat", "sar", "nmon"):
            self.assertIn(key, data["environment"])
        # A.2 契约字段
        for key in ("cmdline", "start_time", "duration_s"):
            self.assertIn(key, data["target"])
        for key in ("kernel", "arch", "perf_event_paranoid", "devkit"):
            self.assertIn(key, data["environment"])
        self.assertEqual(data["target"]["pid"], os.getpid())
        self.assertTrue(data["target"]["cmdline"])

    def test_unknown_item_fails_but_manifest_is_written(self):
        proc = self.run_collect(
            "--items", "not_an_item", "--dry-run", "-p", str(os.getpid()),
            "--run-dir", str(self.run_dir),
        )
        self.assertNotEqual(proc.returncode, 0)
        data = self.manifest()
        self.assertEqual(data["items"]["not_an_item"]["status"], "failed")
        self.assertIn("未知", data["items"]["not_an_item"]["note"])

    def test_item_name_cannot_escape_run_dir(self):
        escape = Path(tempfile.mkdtemp(prefix="perf-collect-escape-")) / "escape"
        item = f"../../{escape.parent.name}/{escape.name}"
        proc = self.run_collect(
            "--items", item, "--run-dir", str(self.run_dir),
        )
        self.assertNotEqual(proc.returncode, 0)
        data = self.manifest()
        self.assertEqual(data["items"][item]["status"], "failed")
        self.assertFalse(escape.exists(), "unknown item must not create directories")

    def test_name_resolution_excludes_collector_itself(self):
        token = f"kptools-perf-collect-no-such-{os.getpid()}"
        proc = self.run_collect(
            "-n", token, "--items", "ps_threads", "--dry-run",
            "--run-dir", str(self.run_dir),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.manifest()
        self.assertIsNone(data["target"]["pid"])
        self.assertEqual(data["items"]["threads"]["status"], "skipped")

    def test_missing_option_value_is_rejected(self):
        proc = self.run_collect("-p")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("需要一个参数值", proc.stderr)


    def _fake_perf(self):
        path = self.tmp / "fake-perf"
        path.write_text(
            "#!/bin/bash\n"
            "cmd=\"$1\"; shift\n"
            "if [[ \"$cmd\" == record ]]; then\n"
            "  out=\"\"\n"
            "  while [[ $# -gt 0 ]]; do\n"
            "    case \"$1\" in -o) out=\"$2\"; shift 2 ;; *) shift ;; esac\n"
            "  done\n"
            "  [[ -n \"$out\" ]] && printf 'fake-perf-data\\n' > \"$out\"\n"
            "elif [[ \"$cmd\" == report ]]; then\n"
            "  printf 'samples  percent  symbol\\n'\n"
            "fi\n"
            "exit 0\n",
            encoding="utf-8",
        )
        path.chmod(0o755)
        return path

    def test_fake_perf_runs_hotspot_item(self):
        fake = self._fake_perf()
        paranoid_file = self.tmp / "perf_event_paranoid"
        paranoid_file.write_text("1\n", encoding="utf-8")
        env = os.environ.copy()
        env["PERF_COLLECT_PARANOID_FILE"] = str(paranoid_file)
        proc = self.run_collect(
            "--items", "perf_hotspot", "-p", str(os.getpid()), "-d", "1",
            "--fake-perf", str(fake), "--run-dir", str(self.run_dir),
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.manifest()
        item = data["items"]["hotspot"]
        self.assertEqual(item["status"], "ok", item)
        self.assertIn("perf_hotspot/perf.data", item["files"])
        self.assertTrue(data["environment"]["perf"])

    def test_nonroot_high_paranoid_degrades_hotspot(self):
        # 用假的 id 命令模拟非 root，并通过测试钩子把 paranoid 固定为 2，
        # 验证降级分支而不依赖真实用户切换或宿主 sysctl。
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        fake_id = bin_dir / "id"
        fake_id.write_text("#!/bin/bash\n[[ \"$1\" == -u ]] && echo 1000 && exit 0\nexec /usr/bin/id \"$@\"\n", encoding="utf-8")
        fake_id.chmod(0o755)
        paranoid_file = self.tmp / "perf_event_paranoid"
        paranoid_file.write_text("2\n", encoding="utf-8")
        env = os.environ.copy()
        env["PATH"] = f"{bin_dir}:{env.get('PATH','')}"
        env["PERF_COLLECT_PARANOID_FILE"] = str(paranoid_file)
        proc = self.run_collect(
            "--items", "perf_hotspot", "-p", str(os.getpid()), "-d", "1",
            "--fake-perf", str(self._fake_perf()), "--run-dir", str(self.run_dir),
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.manifest()
        item = data["items"]["hotspot"]
        self.assertEqual(item["status"], "skipped")
        self.assertIn("perf_event_paranoid", item["note"])

    def test_invalid_phase_is_rejected(self):
        proc = self.run_collect(
            "--items", "ps_threads", "--phase", "middle",
            "-p", str(os.getpid()), "--run-dir", str(self.run_dir),
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("phase", proc.stderr)

    def test_disk_io_three_phase_workflow(self):
        if not shutil.which("iostat"):
            self.skipTest("iostat not installed")
        for phase in ("before", "during"):
            proc = self.run_collect(
                "--items", "disk_io", "--phase", phase, "-d", "1",
                "--run-dir", str(self.run_dir),
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
        proc = self.run_collect(
            "--items", "disk_io", "--phase", "compare",
            "--run-dir", str(self.run_dir),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.manifest()
        self.assertEqual(data["items"]["disk_io"]["status"], "ok")
        self.assertTrue((self.run_dir / "disk_io/compare_table.txt").is_file())
        self.assertTrue((self.run_dir / "disk_io/before.txt").is_file())
        self.assertTrue((self.run_dir / "disk_io/during.txt").is_file())

    def test_only_run_dir_is_written(self):
        proc = self.run_collect(
            "--items", "npu_util", "--dry-run",
            "--run-dir", str(self.run_dir),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual({p.name for p in self.tmp.iterdir()}, {self.run_dir.name})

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
        data = json.loads((SKILL / "evals/eval_queries.json").read_text(encoding="utf-8"))
        self.assertEqual(data["skill_name"], "kptools-perf-collect")
        self.assertGreaterEqual(len(data["queries"]), 10)
        positives = [q for q in data["queries"] if q["should_trigger"]]
        negatives = [q for q in data["queries"] if not q["should_trigger"]]
        self.assertGreaterEqual(len(positives), 6)
        self.assertGreaterEqual(len(negatives), 4)


    def test_compare_defaults_to_compare_items_only(self):
        proc = self.run_collect("--phase", "compare", "--dry-run",
                                "--run-dir", str(self.run_dir))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.manifest()
        self.assertEqual(data["requested_items"], ["disk_io", "net_dev", "mem_affinity"])

    def test_compare_rejects_live_item(self):
        proc = self.run_collect("--phase", "compare", "--items", "perf_hotspot",
                                "--dry-run", "--run-dir", str(self.run_dir))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("compare 阶段不支持", proc.stderr)

    def test_mem_compare_without_snapshots_fails(self):
        proc = self.run_collect("--phase", "compare", "--items", "mem_affinity",
                                "--run-dir", str(self.run_dir))
        self.assertNotEqual(proc.returncode, 0)
        data = self.manifest()
        self.assertEqual(data["items"]["mem_affinity"]["status"], "failed")

    def test_merge_manifest_keeps_first_phase(self):
        spec = importlib.util.spec_from_file_location(
            "merge_manifest", SKILL / "scripts/lib/merge_manifest.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        old = self.tmp / "old.json"
        new = self.tmp / "new.json"
        old.write_text(json.dumps({
            "phase": "during",
            "target": {"pid": 100},
            "requested_items": ["ps_threads"],
            "items": {"ps_threads": {"status": "ok", "files": ["ps_threads/threads.txt"]}},
        }), encoding="utf-8")
        new.write_text(json.dumps({
            "phase": "compare",
            "target": {"pid": None},
            "requested_items": ["disk_io"],
            "items": {"disk_io": {"status": "ok", "files": []}},
        }), encoding="utf-8")
        self.assertEqual(mod.main(str(old), str(new), "compare"), 0)
        merged = json.loads(new.read_text(encoding="utf-8"))
        self.assertEqual(merged["phases"]["during"]["target"], {"pid": 100})
        self.assertEqual(merged["phases"]["compare"]["requested_items"], ["disk_io"])
        self.assertIn("ps_threads", merged["items"])

    def test_merge_manifest_corrupt_old_keeps_file(self):
        spec = importlib.util.spec_from_file_location(
            "merge_manifest", SKILL / "scripts/lib/merge_manifest.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        old = self.tmp / "old.json"
        new = self.tmp / "new.json"
        old.write_bytes(b"\xff not json")
        new.write_text(json.dumps({"phase": "compare", "items": {}}), encoding="utf-8")
        self.assertEqual(mod.main(str(old), str(new), "compare"), 3)
        self.assertEqual(old.read_bytes(), b"\xff not json")

    def test_reused_item_dir_symlink_is_rejected(self):
        (self.run_dir / "ps_threads").mkdir(parents=True)
        outside = self.tmp / "outside.txt"
        outside.write_text("SECRET\n", encoding="utf-8")
        (self.run_dir / "ps_threads/collect.log").symlink_to(outside)
        proc = self.run_collect(
            "--items", "ps_threads", "-p", str(os.getpid()),
            "--run-dir", str(self.run_dir),
        )
        data = self.manifest()
        self.assertEqual(data["items"]["threads"]["status"], "failed")
        self.assertIn("符号链接", data["items"]["threads"]["note"])
        self.assertEqual(outside.read_text(encoding="utf-8"), "SECRET\n")

    def test_mem_affinity_unresolved_name_is_skipped(self):
        token = f"kptools-no-such-{os.getpid()}"
        proc = self.run_collect(
            "-n", token, "--items", "mem_affinity", "--run-dir", str(self.run_dir),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.manifest()
        self.assertEqual(data["items"]["mem_affinity"]["status"], "skipped")

    def test_disk_average_ignores_iostat_header(self):
        fake = self.tmp / "iostat"
        fake.write_text(
            "#!/bin/bash\n"
            "echo 'Linux 5.10.0 (host) 2026-11-27 _x86_64_ (8 CPU)'\n"
            "echo\n"
            "echo 'Device            tps    kB_read/s    kB_wrtn/s'\n"
            "echo 'sda              2.00         4.00         8.00'\n",
            encoding="utf-8")
        fake.chmod(0o755)
        env = os.environ.copy()
        env["PATH"] = str(self.tmp) + os.pathsep + env.get("PATH", "")
        proc = self.run_collect("--items", "disk_io", "--phase", "before", "-d", "1",
                                "--run-dir", str(self.run_dir), env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        text = (self.run_dir / "disk_io/before.txt").read_text(encoding="utf-8")
        self.assertFalse("Average: Linux" in text, text[:300])
        self.assertTrue("Average: sda" in text, text[:300])

    def test_third_party_notice_and_license(self):
        notice = (ROOT / "THIRD PARTY OPEN SOURCE SOFTWARE NOTICE").read_text(
            encoding="utf-8")
        self.assertIn("env-check-tool", notice)
        skill = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("license: GPL-3.0", skill)


if __name__ == "__main__":
    unittest.main()
