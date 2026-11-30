"""Contract tests for the kptools-perf-report skill.

Fixtures are synthetic and mirror the kptools-perf-collect manifest + artifacts.
No real collection, NPU, or perf run is required.
"""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "Plugins/app-tuner/skills/kptools-perf-report"
SCRIPT = SKILL / "scripts/perf_report.py"


TOPDOWN = """Top-down metrics of the system:
Cycles              129,522,462,089
Instructions        178,765,476,766
IPC                 1.38

  Top-down Metrics                        Bound(%)
  Bad Speculation                             3.10
  Frontend Bound                             10.81
  Retiring                                   18.25
  Backend Bound                              68.84
  ├── Core Bound                             25.76
  └── Memory Bound                           35.08
      ├── L1 Bound                           21.30
      ├── L2 Bound                            4.99
      ├── L3 Bound                            7.67
      └── Mem Bound                           1.10
"""

HOTSPOT_SELF = """# Overhead  Command  Shared Object  Symbol
  45.00%  python  libfoo.so  [.] hot_func
  20.00%  python  python3    [.] main_loop
  10.00%  python  libc.so.6  [.] memcpy
"""

HOTSPOT_TOTAL = """# Overhead  Command  Shared Object  Symbol
  60.00%  python  libfoo.so  [.] hot_func
  25.00%  python  python3    [.] main_loop
"""

THREADS = """============================================
  线程资源快照
============================================

    PID     TID %CPU %MEM     TIME STAT COMMAND
 12345   12345 60.0  1.0 00:00:10 Rl   python3
 12345   12346 20.0  0.5 00:00:02 Sl   python3
 12345   12347  5.0  0.1 00:00:01 D    python3
"""

SAMPLES = "\n".join(
    [
        json.dumps({"meta": {"skill": "kptools-thread-affinity-collector", "pid": 12345}}),
        json.dumps({"ts": 1, "threads": [{"tid": 12345, "comm": "python3", "psr": 1, "allowed": "0-3"}, {"tid": 12346, "comm": "python3", "psr": 2, "allowed": "0-3"}]}),
        json.dumps({"ts": 2, "threads": [{"tid": 12345, "comm": "python3", "psr": 2, "allowed": "0-3"}, {"tid": 12346, "comm": "python3", "psr": 2, "allowed": "0-3"}]}),
        json.dumps({"ts": 3, "threads": [{"tid": 12345, "comm": "python3", "psr": 3, "allowed": "0-3"}, {"tid": 12346, "comm": "python3", "psr": 3, "allowed": "0-3"}]}),
        json.dumps({"ts": 4, "threads": [{"tid": 12345, "comm": "python3", "psr": 1, "allowed": "0-3"}, {"tid": 12346, "comm": "python3", "psr": 3, "allowed": "0-1"}]}),
        json.dumps({"ts": 5, "threads": [{"tid": 12345, "comm": "python3", "psr": 2, "allowed": "0-3"}, {"tid": 12346, "comm": "python3", "psr": 3, "allowed": "0-1"}]}),
        json.dumps({"ts": 6, "threads": [{"tid": 12345, "comm": "python3", "psr": 3, "allowed": "0-3"}, {"tid": 12346, "comm": "python3", "psr": 3, "allowed": "0-1"}]}),
    ]
)

NMON = json.dumps(
    {
        "skill": "kptools-nmon",
        "mode": "duration",
        "duration_sec": 3,
        "interval_sec": 1,
        "data": "AAA,progname,nmon,16\n"
        "CPU_ALL,CPU Total host,User%,Sys%,Wait%,Idle%\n"
        "CPU_ALL,CPU Total,10.0,5.0,15.0,70.0\n"
        "CPU_ALL,CPU Total,12.0,6.0,18.0,64.0\n",
    }
)

NPU = """npu-smi info watch
NPU 0 AICore 85% HBM 60% Temp 45C
NPU 1 AICore 10% HBM 5% Temp 40C
"""


class PerfReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="perf-report-test-"))
        self.run_dir = self.tmp / "run"
        self._write_full_fixture(self.run_dir)

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def _write_full_fixture(self, run_dir):
        items = {
            "topdown": {"status": "ok", "cmd": "", "files": ["topdown/topdown.txt"], "note": ""},
            "hotspot": {"status": "ok", "cmd": "", "files": ["perf_hotspot/hotspot_nostack.txt", "perf_hotspot/hotspot_report.txt"], "note": ""},
            "threads": {"status": "ok", "cmd": "", "files": ["ps_threads/threads.txt"], "note": ""},
            "thread_affinity": {"status": "ok", "cmd": "", "files": ["thread_affinity/trace/samples.jsonl"], "note": ""},
            "nmon": {"status": "ok", "cmd": "", "files": ["cpu_util/nmon.json"], "note": ""},
            "npu_smi": {"status": "ok", "cmd": "", "files": ["npu_util/npu_smi.txt"], "note": ""},
            "disk_io": {"status": "ok", "cmd": "", "files": ["disk_io/compare_table.txt"], "note": ""},
            "net_dev": {"status": "ok", "cmd": "", "files": ["net_dev/compare_table.txt"], "note": ""},
            "pyspy": {"status": "ok", "cmd": "", "files": ["pyspy/pyspy.svg"], "note": ""},
        }
        manifest = {
            "schema_version": 1,
            "tool": "kptools-perf-collect",
            "run_dir": str(run_dir),
            "dry_run": False,
            "phase": "during",
            "target": {
                "pid": 12345,
                "name": "python3",
                "cmdline": "python3 train.py",
                "start_time": "2026-11-27T11:00:00+0800",
                "duration_s": 30,
            },
            "environment": {
                "kernel": "5.10.0", "arch": "aarch64", "perf_event_paranoid": 2, "devkit": True,
                "perf": True, "pyspy": True, "npu_smi": True,
            },
            "requested_items": ["topdown", "perf_hotspot", "ps_threads", "thread_affinity", "cpu_util", "npu_util", "disk_io", "net_dev", "pyspy"],
            "items": items,
            "degradations": [],
        }
        self._write(run_dir / "manifest.json", json.dumps(manifest))
        self._write(run_dir / "topdown/topdown.txt", TOPDOWN)
        self._write(run_dir / "perf_hotspot/hotspot_nostack.txt", HOTSPOT_SELF)
        self._write(run_dir / "perf_hotspot/hotspot_report.txt", HOTSPOT_TOTAL)
        self._write(run_dir / "ps_threads/threads.txt", THREADS)
        self._write(run_dir / "thread_affinity/trace/samples.jsonl", SAMPLES)
        self._write(run_dir / "cpu_util/nmon.json", NMON)
        self._write(run_dir / "npu_util/npu_smi.txt", NPU)
        self._write(run_dir / "disk_io/compare_table.txt", "device before during delta\ndisk0 10 12 +2")
        self._write(run_dir / "net_dev/compare_table.txt", "iface before during delta\neth0 1 2 +1")
        self._write(run_dir / "pyspy/pyspy.svg", "<svg>flame</svg>")

    def run_report(self, *args, env=None):
        return subprocess.run(
            [sys_executable(), str(SCRIPT), *args],
            cwd=self.tmp,
            env=env or os.environ.copy(),
            capture_output=True,
            text=True,
            timeout=120,
        )

    def load_json(self, path):
        return json.loads(Path(path).read_text(encoding="utf-8"))

    def test_full_report_sections_and_findings(self):
        html = self.tmp / "report.html"
        md = self.tmp / "report.md"
        js = self.tmp / "report.json"
        proc = self.run_report(str(self.run_dir), "--out-html", str(html), "--out-md", str(md), "--json", str(js), "--top", "3")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(html.is_file())
        self.assertTrue(md.is_file())
        self.assertTrue(js.is_file())
        report = self.load_json(js)

        self.assertEqual(report["skill"], "kptools-perf-report")
        self.assertEqual(report["sections"]["topdown"]["status"], "ok")
        self.assertEqual(report["sections"]["topdown"]["metrics"]["backend_bound"], 68.84)
        self.assertEqual(report["sections"]["topdown"]["primary"]["metric"], "memory_bound")
        self.assertEqual(report["sections"]["overview"]["duration_s"], 30)
        self.assertEqual(report["sections"]["overview"]["target"]["cmdline"], "python3 train.py")
        rules = [f["rule"] for f in report["findings"]]
        self.assertTrue(any("backend_bound" in rule for rule in rules))
        self.assertTrue(any("memory_bound" in rule for rule in rules))
        self.assertTrue(any("retiring" in rule for rule in rules))
        self.assertTrue(all(f["evidence"] for f in report["findings"]))
        self.assertIn("topdown.txt", report["sections"]["topdown"]["source"]["backend_bound"])
        self.assertEqual(report["sections"]["hotspot"]["self_basis"], "nostack")

        hotspot = report["sections"]["hotspot"]
        self.assertEqual(hotspot["status"], "ok")
        self.assertEqual(hotspot["top"][0]["symbol"], "hot_func")
        self.assertGreater(hotspot["sum_top_pct"], 60.0)

        threads = report["sections"]["threads"]
        self.assertEqual(threads["status"], "ok")
        self.assertEqual(threads["thread_count"], 3)
        self.assertAlmostEqual(threads["sum_cpu"], 85.0, places=2)
        self.assertEqual(threads["top"][0]["tid"], "12345")
        self.assertTrue(any(a["metric"] == "thread_cpu" for a in threads["anomalies"]))
        self.assertTrue(any(a["metric"] == "thread_state_d" for a in threads["anomalies"]))

        affinity = report["sections"]["affinity"]
        self.assertEqual(affinity["status"], "ok")
        self.assertTrue(any(a["metric"] == "thread_migration" for a in affinity["anomalies"]))

        system = report["sections"]["system"]
        self.assertEqual(system["status"], "ok")
        self.assertEqual(system["cpu"], {"user": 11.0, "sys": 5.5, "wait": 16.5, "idle": 67.0})
        self.assertTrue(any(a["metric"] == "cpu_wait" for a in system["anomalies"]))

        self.assertEqual(report["sections"]["npu"]["status"], "ok")
        self.assertEqual(report["sections"]["io_net"]["disk"]["status"], "ok")
        self.assertEqual(report["sections"]["io_net"]["network"]["status"], "ok")

        html_text = html.read_text(encoding="utf-8")
        self.assertIn("性能画像报告", html_text)
        self.assertIn("topdown.txt", html_text)
        self.assertIn("hot_func", html_text)
        md_text = md.read_text(encoding="utf-8")
        self.assertIn("## Topdown 判定", md_text)
        self.assertIn("## 热点函数 Top N", md_text)

    def test_missing_items_degrade_without_failing(self):
        # Remove topdown and NPU artifacts but keep manifest items marked ok.
        (self.run_dir / "topdown/topdown.txt").unlink()
        (self.run_dir / "npu_util/npu_smi.txt").unlink()
        js = self.tmp / "report.json"
        proc = self.run_report(str(self.run_dir), "--json", str(js))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = self.load_json(js)
        self.assertIn(report["sections"]["topdown"]["status"], {"missing", "unparsed"})
        self.assertIn(report["sections"]["npu"]["status"], {"missing", "unparsed"})
        self.assertEqual(report["data_quality"]["confidence"], "medium")

    def test_non_utf8_manifest_degrades(self):
        (self.run_dir / "manifest.json").write_bytes(b"\xff\xfe bad json")
        js = self.tmp / "report.json"
        proc = self.run_report(str(self.run_dir), "--json", str(js))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = self.load_json(js)
        self.assertIsNone(report["data_quality"]["manifest"])
        self.assertEqual(report["data_quality"]["confidence"], "low")

    def test_manifest_symlink_outside_run_dir_is_ignored(self):
        outside = self.tmp / "outside-manifest.json"
        outside.write_text(json.dumps({"items": {}, "target": {"pid": 99999}}), encoding="utf-8")
        (self.run_dir / "manifest.json").unlink()
        (self.run_dir / "manifest.json").symlink_to(outside)
        js = self.tmp / "report.json"
        proc = self.run_report(str(self.run_dir), "--json", str(js))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = self.load_json(js)
        self.assertIsNone(report["data_quality"]["manifest"])
        self.assertNotEqual(report["sections"]["overview"]["target"], {"pid": 99999})

    def test_skipped_item_does_not_reuse_stale_files(self):
        manifest = json.loads((self.run_dir / "manifest.json").read_text(encoding="utf-8"))
        manifest["items"]["ps_threads"] = {"status": "skipped", "cmd": "", "files": [], "note": ""}
        (self.run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        js = self.tmp / "report.json"
        proc = self.run_report(str(self.run_dir), "--json", str(js))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        threads = self.load_json(js)["sections"]["threads"]
        self.assertIn(threads["status"], {"missing", "unparsed"})
        self.assertEqual(threads["threads"], [])

    def test_thread_command_with_spaces_is_parsed(self):
        (self.run_dir / "ps_threads/threads.txt").write_text(
            "    PID     TID %CPU %MEM     TIME STAT COMMAND\n"
            " 12345   12345 60.0  1.0 00:00:10 Rl   vllm worker\n"
            " 12345   12346 20.0  0.5 00:00:02 Sl   VM Thread\n",
            encoding="utf-8")
        js = self.tmp / "report.json"
        proc = self.run_report(str(self.run_dir), "--json", str(js))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        threads = self.load_json(js)["sections"]["threads"]
        self.assertEqual(threads["thread_count"], 2)
        self.assertEqual({t["comm"] for t in threads["threads"]}, {"vllm worker", "VM Thread"})

    def test_io_net_truncation_is_reported(self):
        rows = ["device before during delta"] + [f"disk{i} 1 2 +1" for i in range(60)]
        (self.run_dir / "disk_io/compare_table.txt").write_text("\n".join(rows), encoding="utf-8")
        js = self.tmp / "report.json"
        proc = self.run_report(str(self.run_dir), "--json", str(js))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = self.load_json(js)
        disk = report["sections"]["io_net"]["disk"]
        self.assertTrue(disk["truncated"])
        self.assertEqual(disk["total_lines"], 61)
        self.assertEqual(len(disk["text"].splitlines()), 40)
        self.assertTrue(any("共 61 行" in x for x in report["data_quality"]["degraded"]))

    def test_oversized_compare_table_keeps_both_sections(self):
        (self.run_dir / "disk_io/compare_table.txt").write_bytes(b"x" * (8 * 1024 * 1024 + 1))
        js = self.tmp / "report.json"
        md = self.tmp / "report.md"
        proc = self.run_report(str(self.run_dir), "--json", str(js), "--out-md", str(md))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = self.load_json(js)
        self.assertEqual(report["sections"]["io_net"]["disk"]["status"], "unparsed")
        self.assertEqual(report["sections"]["io_net"]["network"]["status"], "ok")
        self.assertIn("磁盘/网络三阶段对比", md.read_text(encoding="utf-8"))

    def test_npu_unparsed_renders_raw_lines(self):
        (self.run_dir / "npu_util/npu_smi.txt").write_text(
            "npu-smi info watch\nno metrics in this version\n", encoding="utf-8")
        js = self.tmp / "report.json"
        md = self.tmp / "report.md"
        proc = self.run_report(str(self.run_dir), "--json", str(js), "--out-md", str(md))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = self.load_json(js)
        self.assertEqual(report["sections"]["npu"]["status"], "unparsed")
        md_text = md.read_text(encoding="utf-8")
        self.assertIn("no metrics in this version", md_text)

    def test_hardlink_output_to_input_is_rejected(self):
        out = self.tmp / "report.json"
        os.link(self.run_dir / "manifest.json", out)
        proc = self.run_report(str(self.run_dir), "--json", str(out))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("硬链接", proc.stderr)
        self.assertGreater((self.run_dir / "manifest.json").stat().st_size, 0)

    def test_missing_manifest_scans_directories(self):
        alt = self.tmp / "no-manifest"
        self._write(alt / "ps_threads/threads.txt", THREADS)
        self._write(alt / "perf_hotspot/hotspot_nostack.txt", HOTSPOT_SELF)
        js = self.tmp / "no-manifest.json"
        proc = self.run_report(str(alt), "--json", str(js))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = self.load_json(js)
        self.assertIsNone(report["data_quality"]["manifest"])
        self.assertEqual(report["data_quality"]["confidence"], "low")
        self.assertEqual(report["sections"]["threads"]["status"], "ok")
        self.assertEqual(report["sections"]["hotspot"]["status"], "ok")
        self.assertTrue(any("manifest.json" in x for x in report["data_quality"]["degraded"]))

    def test_top_n_limits_hotspot_and_threads(self):
        js = self.tmp / "top.json"
        proc = self.run_report(str(self.run_dir), "--json", str(js), "--top", "1")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = self.load_json(js)
        self.assertEqual(len(report["sections"]["hotspot"]["top"]), 1)
        self.assertEqual(len(report["sections"]["threads"]["top"]), 1)

    def test_environment_merge(self):
        env_dir = self.tmp / "env"
        self._write(
            env_dir / "manifest.json",
            json.dumps(
                {
                    "schema_version": 1,
                    "tool": "kptools-env-collect",
                    "modules": {
                        "cpu": {"status": "ok", "file": "cpu.txt"},
                        "mem": {"status": "ok", "file": "mem.txt"},
                        "bios": {"status": "ok", "file": "bios.txt"},
                        "gpu": {"status": "ok", "file": "gpu.txt"},
                    },
                    "missing_tools": [],
                }
            ),
        )
        self._write(env_dir / "cpu.txt", "Model name          : Kunpeng 950\n")
        self._write(env_dir / "mem.txt", "MemTotal:       1048576 kB\n")
        self._write(env_dir / "bios.txt", "BIOS Revision: 2.0\n")
        self._write(env_dir / "gpu.txt", "npu-smi 24.1.0\n")
        js = self.tmp / "env.json"
        proc = self.run_report(str(self.run_dir), "--json", str(js), "--env-dir", str(env_dir))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = self.load_json(js)
        env = report["sections"]["environment"]
        self.assertEqual(env["status"], "ok")
        self.assertEqual(env["facts"]["cpu_model"], "Kunpeng 950")
        self.assertEqual(env["facts"]["mem_total"], "1048576 kB")
        self.assertEqual(env["facts"]["bios_version"], "2.0")
        self.assertTrue(all(env["evidence"].values()))

    def test_manifest_paths_outside_run_dir_are_rejected(self):
        secret = self.tmp / "secret" / "hotspot_nostack.txt"
        self._write(secret, "99.00%  root  secret.so  [.] leaked_symbol\n")
        manifest_path = self.run_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["items"]["hotspot"]["files"] = ["../secret/hotspot_nostack.txt"]
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        (self.run_dir / "perf_hotspot/hotspot_nostack.txt").unlink()
        (self.run_dir / "perf_hotspot/hotspot_report.txt").unlink()
        js = self.tmp / "escape.json"
        html = self.tmp / "escape.html"
        proc = self.run_report(str(self.run_dir), "--json", str(js), "--out-html", str(html))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = self.load_json(js)
        self.assertIn(report["sections"]["hotspot"]["status"], {"missing", "unparsed"})
        combined = js.read_text(encoding="utf-8") + html.read_text(encoding="utf-8")
        self.assertNotIn("leaked_symbol", combined)

    def test_absolute_manifest_paths_are_rejected(self):
        secret = self.tmp / "abs_npu_smi.txt"
        self._write(secret, "NPU 0 AICore 99%  leaked_npu\n")
        manifest_path = self.run_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["items"]["npu_smi"]["files"] = [str(secret)]
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        (self.run_dir / "npu_util/npu_smi.txt").unlink()
        js = self.tmp / "abs.json"
        proc = self.run_report(str(self.run_dir), "--json", str(js))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = self.load_json(js)
        self.assertIn(report["sections"]["npu"]["status"], {"missing", "unparsed"})
        self.assertNotIn("leaked_npu", js.read_text(encoding="utf-8"))

    def test_malformed_manifest_degrades_without_crash(self):
        (self.run_dir / "manifest.json").write_text("[]", encoding="utf-8")
        js = self.tmp / "bad-manifest.json"
        proc = self.run_report(str(self.run_dir), "--json", str(js))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = self.load_json(js)
        self.assertIsNone(report["data_quality"]["manifest"])
        self.assertEqual(report["data_quality"]["confidence"], "low")
        self.assertEqual(report["sections"]["threads"]["status"], "ok")

    def test_malformed_affinity_samples_degrade(self):
        self._write(self.run_dir / "thread_affinity/trace/samples.jsonl", "123\n{\"threads\": [1]}\n")
        js = self.tmp / "bad-affinity.json"
        proc = self.run_report(str(self.run_dir), "--json", str(js))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = self.load_json(js)
        self.assertEqual(report["sections"]["affinity"]["status"], "unparsed")

    def test_legacy_cli_manifest_names_still_work(self):
        legacy = self.tmp / "legacy"
        self._write(legacy / "ps_threads/threads.txt", THREADS)
        self._write(legacy / "perf_hotspot/hotspot_nostack.txt", HOTSPOT_SELF)
        legacy_manifest = {
            "schema_version": 1,
            "duration_s": 12,
            "target": {"pid": 1, "name": "legacy"},
            "items": {
                "ps_threads": {"status": "ok", "command": "", "files": ["threads.txt"]},
                "perf_hotspot": {"status": "ok", "command": "", "files": ["hotspot_nostack.txt"]},
            },
        }
        self._write(legacy / "manifest.json", json.dumps(legacy_manifest))
        js = self.tmp / "legacy.json"
        proc = self.run_report(str(legacy), "--json", str(js))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = self.load_json(js)
        self.assertEqual(report["sections"]["threads"]["status"], "ok")
        self.assertEqual(report["sections"]["hotspot"]["status"], "ok")
        self.assertEqual(report["sections"]["overview"]["duration_s"], 12)

    def test_a2_key_with_item_relative_files_uses_alias_dir(self):
        alt = self.tmp / "a2-item-relative"
        self._write(alt / "perf_hotspot/hotspot_nostack.txt", HOTSPOT_SELF)
        self._write(
            alt / "manifest.json",
            json.dumps({
                "schema_version": 1,
                "items": {"hotspot": {"status": "ok", "files": ["hotspot_nostack.txt"]}},
            }),
        )
        js = self.tmp / "a2-relative.json"
        proc = self.run_report(str(alt), "--json", str(js))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = self.load_json(js)
        self.assertEqual(report["sections"]["hotspot"]["status"], "ok")
        self.assertEqual(report["sections"]["hotspot"]["top"][0]["symbol"], "hot_func")

    def test_env_dir_paths_outside_are_rejected(self):
        env_dir = self.tmp / "env-escape"
        secret = self.tmp / "secret-env" / "cpu.txt"
        self._write(secret, "Model name : leaked_cpu\n")
        self._write(
            env_dir / "manifest.json",
            json.dumps({"modules": {"cpu": {"status": "ok", "file": "../secret-env/cpu.txt"}}}),
        )
        js = self.tmp / "env-escape.json"
        proc = self.run_report(str(self.run_dir), "--json", str(js), "--env-dir", str(env_dir))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = self.load_json(js)
        self.assertEqual(report["sections"]["environment"]["status"], "unparsed")
        self.assertNotIn("leaked_cpu", js.read_text(encoding="utf-8"))

    def test_markdown_escapes_html_and_code_fences(self):
        self._write(
            self.run_dir / "perf_hotspot/hotspot_nostack.txt",
            HOTSPOT_SELF + "  1.00%  x  lib.so  [.] <b>bad</b>\n",
        )
        self._write(self.run_dir / "disk_io/compare_table.txt", "```\nraw fence\n```")
        md = self.tmp / "escape.md"
        proc = self.run_report(str(self.run_dir), "--out-md", str(md))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        text = md.read_text(encoding="utf-8")
        self.assertIn("&lt;b&gt;bad&lt;/b&gt;", text)
        self.assertNotIn("<b>bad</b>", text)
        self.assertIn("````", text)

    def test_top_must_be_positive(self):
        proc = self.run_report(str(self.run_dir), "--top", "0")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("--top", proc.stderr)

    def test_invalid_run_dir_returns_2(self):
        proc = self.run_report(str(self.tmp / "does-not-exist"))
        self.assertEqual(proc.returncode, 2)

    def test_output_is_deterministic(self):
        a = self.tmp / "a.json"
        b = self.tmp / "b.json"
        self.assertEqual(self.run_report(str(self.run_dir), "--json", str(a)).returncode, 0)
        self.assertEqual(self.run_report(str(self.run_dir), "--json", str(b)).returncode, 0)
        self.assertEqual(a.read_text(encoding="utf-8"), b.read_text(encoding="utf-8"))

    def test_script_compiles(self):
        proc = subprocess.run(
            [sys_executable(), "-m", "py_compile", str(SCRIPT)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_eval_queries_are_valid(self):
        data = json.loads((SKILL / "evals/eval_queries.json").read_text(encoding="utf-8"))
        self.assertEqual(data["skill_name"], "kptools-perf-report")
        self.assertGreaterEqual(len(data["queries"]), 10)
        positives = [q for q in data["queries"] if q["should_trigger"]]
        negatives = [q for q in data["queries"] if not q["should_trigger"]]
        self.assertGreaterEqual(len(positives), 6)
        self.assertGreaterEqual(len(negatives), 4)


    def test_output_guard_rejects_input_and_duplicate_paths(self):
        manifest = self.run_dir / "manifest.json"
        before = manifest.read_bytes()
        proc = self.run_report(str(self.run_dir), "--out-html", str(manifest))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("拒绝覆盖", proc.stderr)
        self.assertEqual(manifest.read_bytes(), before)

        same = self.tmp / "same.json"
        proc = self.run_report(str(self.run_dir), "--json", str(same), "--out-html", str(same))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("同一文件", proc.stderr)

    def test_env_manifest_symlink_outside_is_rejected(self):
        secret = self.tmp / "secret"
        secret.mkdir()
        (secret / "manifest.json").write_text('{"modules": {}}', encoding="utf-8")
        env_dir = self.tmp / "env"
        env_dir.mkdir()
        (env_dir / "manifest.json").symlink_to(secret / "manifest.json")
        out = self.tmp / "r.json"
        proc = self.run_report(str(self.run_dir), "--env-dir", str(env_dir), "--json", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = self.load_json(out)
        self.assertEqual(report["sections"]["environment"]["status"], "unparsed")
        self.assertIn("越出", report["sections"]["environment"].get("error", ""))

    def test_hotspot_without_nostack_does_not_fake_self(self):
        (self.run_dir / "perf_hotspot/hotspot_nostack.txt").unlink()
        out = self.tmp / "r.json"
        proc = self.run_report(str(self.run_dir), "--json", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        hotspot = self.load_json(out)["sections"]["hotspot"]
        self.assertEqual(hotspot["status"], "unparsed")
        self.assertEqual(hotspot["top"], [])
        self.assertEqual(hotspot["self_basis"], "missing-nostack")


def sys_executable():
    import sys

    return sys.executable


if __name__ == "__main__":
    unittest.main()
