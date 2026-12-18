"""Contract tests for kptools-vllm-thread-hotspots.

The tests use a mock `perf` and mock FlameGraph scripts so they run on hosts
without perf events or vLLM.  They verify thread discovery, name matching,
filtering command construction and report/manifest outputs.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/domains/profiling-observability/host-observability/kptools-vllm-thread-hotspots"
ANALYZE = SKILL / "scripts/thread_hotspots.py"
COLLECT = SKILL / "scripts/collect.sh"


FAKE_PERF = r"""#!/bin/bash
set -e
if [ "${1:-}" = "script" ]; then
    if [[ "$*" == *"-F comm,pid,tid"* ]]; then
        # Real perf layout: right-aligned comm followed by a single pid/tid token.
        cat <<'EOF'
            vllm    100/100
VLLM::EngineCor     90/101
VLLM::DPCoordin     90/102
VLLM::Worker_DP     90/103
VLLM::Worker_TP     90/104
      acl_thread    100/105
  release_thread    100/106
   RT_RECYCLE_12    100/107
         python3    100/108
EOF
        if [[ "${PERF_BAD_COMM:-}" = "1" ]]; then
            printf '      bad\xffname    90/201\n'
        fi
    else
        echo "vllm 100 0.0: 100 cycles:"
        echo "    ffffffff81000000 func_a+0x10 ([kernel.kallsyms])"
    fi
    exit 0
fi
if [ "${1:-}" = "report" ]; then
    [ -n "${PERF_ARGS_LOG:-}" ] && echo "$*" >> "$PERF_ARGS_LOG"
    if [ -n "${PERF_REPORT_FAIL:-}" ]; then
        if [[ -z "${PERF_FAIL_OPTION_ONLY:-}" || "$*" == *"--percentage relative"* ]]; then
            echo "$PERF_REPORT_FAIL" >&2
            exit 1
        fi
    fi
    if [[ "$*" == *"--sort dso"* ]]; then
        cat <<'EOF'
# Overhead  Shared Object
  60.00%  [kernel.kallsyms]
  40.00%  libc.so.6
EOF
    else
        cat <<'EOF'
# Overhead  Symbol
  60.00%  [k] func_a
  40.00%  [.] func_b
EOF
    fi
    exit 0
fi
if [ "${1:-}" = "record" ]; then
    [ -n "${PERF_ARGS_LOG:-}" ] && echo "RECORD $*" >> "$PERF_ARGS_LOG"
    prev=""
    for arg in "$@"; do
        if [ "$prev" = "-o" ]; then
            printf 'fake perf data\n' > "$arg"
        fi
        prev="$arg"
    done
    exit 0
fi
echo "unsupported perf invocation: $*" >&2
exit 1
"""

STACKCOLLAPSE = r"""#!/usr/bin/perl
use strict;
use warnings;
while (my $line = <STDIN>) { }
print "func_a 1\n";
"""

FLAMEGRAPH = r"""#!/usr/bin/perl
use strict;
use warnings;
while (my $line = <STDIN>) { }
print "<svg>fake flamegraph</svg>\n";
"""


class ThreadHotspotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="thread-hotspots-test-"))
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.perf = self.bin / "perf"
        self.perf.write_text(FAKE_PERF, encoding="utf-8")
        self.perf.chmod(0o755)
        self.data = self.tmp / "perf.data"
        self.data.write_text("fake perf data\n", encoding="utf-8")
        self.args_log = self.tmp / "perf-args.log"

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def env(self, path_override=None):
        env = os.environ.copy()
        env["PATH"] = (path_override if path_override is not None else str(self.bin)) + os.pathsep + env.get("PATH", "")
        env["PERF_ARGS_LOG"] = str(self.args_log)
        return env

    def run_analyze(self, *args, env=None):
        return subprocess.run(
            [sys.executable, str(ANALYZE), *args],
            capture_output=True,
            text=True,
            env=env or self.env(),
            timeout=120,
        )

    def manifest(self, out_dir):
        return json.loads((Path(out_dir) / "manifest.json").read_text(encoding="utf-8"))

    def test_default_vllm_threads_are_filtered(self):
        out = self.tmp / "out"
        proc = self.run_analyze(str(self.data), "-o", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.manifest(out)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["tids"], [100, 101, 102, 103, 104, 105, 106, 107])
        self.assertNotIn(108, data["tids"])
        self.assertIn("VLLM::EngineCor", data["discovered_comms"])
        self.assertIn("VLLM::DPCoordin", data["discovered_comms"])
        self.assertIn("VLLM::Worker_DP", data["discovered_comms"])
        self.assertIn("RT_RECYCLE_12", data["discovered_comms"])
        self.assertTrue((out / "hotspot_functions.txt").is_file())
        self.assertTrue((out / "hotspot_libs.txt").is_file())
        self.assertTrue((out / "manifest.json").is_file())

        args = self.args_log.read_text(encoding="utf-8")
        self.assertIn("--tid 100,101,102,103,104,105,106,107", args)
        self.assertIn("-g none --no-children", args)
        self.assertIn("--percentage relative", args)
        self.assertIn("--sort symbol", args)
        self.assertIn("--sort dso", args)
        self.assertIn("--stdio", args)
        self.assertNotIn("--tid 100,101,102,103,104,105,106,107,108", args)

    def test_case_and_separator_normalization(self):
        out = self.tmp / "out"
        proc = self.run_analyze(
            str(self.data), "-o", str(out),
            "--threads", "VLLM::ENGINECOR,vllm_dpcoordin,ACL-THREAD",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.manifest(out)
        self.assertEqual(data["tids"], [101, 102, 105])
        self.assertEqual(data["unmatched_threads"], [])

    def test_rt_recycle_prefix_match(self):
        out = self.tmp / "out"
        proc = self.run_analyze(str(self.data), "-o", str(out), "--threads", "rt_recycle*")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.manifest(out)
        self.assertEqual(data["tids"], [107])

    def test_custom_thread_list(self):
        out = self.tmp / "out"
        proc = self.run_analyze(str(self.data), "-o", str(out), "--threads", "python3")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.manifest(out)
        self.assertEqual(data["tids"], [108])

    def test_explicit_tid_skips_matching(self):
        out = self.tmp / "out"
        proc = self.run_analyze(str(self.data), "-o", str(out), "--tid", "101,105")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.manifest(out)
        self.assertEqual(data["tids"], [101, 105])
        self.assertIn("explicit", data["matched"])
        self.assertIn("--tid 101,105", self.args_log.read_text(encoding="utf-8"))

    def test_unmatched_threads_fail_with_discovered_list(self):
        out = self.tmp / "out"
        proc = self.run_analyze(str(self.data), "-o", str(out), "--threads", "not_a_thread")
        self.assertEqual(proc.returncode, 3)
        self.assertIn("VLLM::EngineCor", proc.stderr)
        data = self.manifest(out)
        self.assertEqual(data["status"], "failed")
        self.assertFalse((out / "hotspot_functions.txt").exists())

    def test_partial_match_warns_but_reports(self):
        out = self.tmp / "out"
        proc = self.run_analyze(str(self.data), "-o", str(out), "--threads", "vllm,not_a_thread")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.manifest(out)
        self.assertEqual(data["tids"], [100])
        self.assertEqual(data["unmatched_threads"], ["not_a_thread"])
        self.assertTrue(any("not_a_thread" in x for x in data["degradations"]))

    def test_flamegraph_generation_uses_unfiltered_data(self):
        fg = self.tmp / "FlameGraph"
        fg.mkdir()
        (fg / "stackcollapse-perf.pl").write_text(STACKCOLLAPSE, encoding="utf-8")
        (fg / "flamegraph.pl").write_text(FLAMEGRAPH, encoding="utf-8")
        (fg / "stackcollapse-perf.pl").chmod(0o755)
        (fg / "flamegraph.pl").chmod(0o755)
        out = self.tmp / "out"
        proc = self.run_analyze(str(self.data), "-o", str(out), "--flamegraph-dir", str(fg))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        svg = out / "flamegraph.svg"
        self.assertTrue(svg.is_file())
        self.assertIn("fake flamegraph", svg.read_text(encoding="utf-8"))
        data = self.manifest(out)
        self.assertEqual(data["outputs"]["flamegraph"], str(svg))

    def test_missing_perf_data_returns_2(self):
        proc = self.run_analyze(str(self.tmp / "nope.data"))
        self.assertEqual(proc.returncode, 2)

    def test_missing_perf_returns_2(self):
        proc = self.run_analyze(str(self.data), env=self.env(path_override=str(self.tmp / "empty-bin")))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("perf", proc.stderr.lower())

    def test_collect_wrapper_records_with_call_graph(self):
        out = self.tmp / "collect-out"
        proc = subprocess.run(
            ["bash", str(COLLECT), "-p", "12345", "-d", "1", "-o", str(out)],
            capture_output=True,
            text=True,
            env=self.env(),
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((out / "perf.data").is_file())
        self.assertTrue((out / "hotspot_functions.txt").is_file())
        self.assertTrue((out / "hotspot_libs.txt").is_file())
        args = self.args_log.read_text(encoding="utf-8")
        self.assertIn("RECORD record -p 12345 -g -F 99 -o", args)

    def test_pid_filter_uses_real_perf_layout(self):
        out = self.tmp / "out"
        proc = self.run_analyze(str(self.data), "-o", str(out), "--pid", "90")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.manifest(out)["tids"], [101, 102, 103, 104])

    def test_non_utf8_comm_does_not_crash(self):
        out = self.tmp / "out"
        env = self.env()
        env["PERF_BAD_COMM"] = "1"
        proc = self.run_analyze(str(self.data), "-o", str(out),
                                "--threads", "badname", env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(201, self.manifest(out)["tids"])

    def test_stale_reports_are_removed_and_not_printed(self):
        out = self.tmp / "out"
        out.mkdir()
        stale = out / "hotspot_functions.txt"
        stale.write_text("OLD REPORT\n", encoding="utf-8")
        env = self.env()
        env["PERF_REPORT_FAIL"] = "Segmentation fault"
        proc = self.run_analyze(str(self.data), "-o", str(out), env=env)
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(stale.exists())
        self.assertNotIn("functions:", proc.stdout)

    def test_report_fallback_only_on_option_error(self):
        out = self.tmp / "out"
        env = self.env()
        env["PERF_REPORT_FAIL"] = "error: unknown option `percentage'"
        env["PERF_FAIL_OPTION_ONLY"] = "1"
        proc = self.run_analyze(str(self.data), "-o", str(out), env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(any("不支持 --percentage relative" in x
                            for x in self.manifest(out)["degradations"]))

    def test_hard_report_failure_keeps_original_error(self):
        out = self.tmp / "out"
        env = self.env()
        env["PERF_REPORT_FAIL"] = "Segmentation fault"
        proc = self.run_analyze(str(self.data), "-o", str(out), env=env)
        self.assertEqual(proc.returncode, 1)
        degradations = self.manifest(out)["degradations"]
        self.assertTrue(any("Segmentation fault" in x for x in degradations))
        self.assertFalse(any("不支持 --percentage relative" in x for x in degradations))

    def test_symlink_output_dir_is_rejected(self):
        real = self.tmp / "real-out"
        real.mkdir()
        link = self.tmp / "link-out"
        link.symlink_to(real)
        proc = self.run_analyze(str(self.data), "-o", str(link))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("符号链接", proc.stderr)

    def test_mixed_tid_is_reported(self):
        out = self.tmp / "out"
        fake = self.bin / "perf"
        script = fake.read_text(encoding="utf-8").replace(
            "         python3    100/108",
            "         python3    100/108\n       renamed    100/101")
        fake.write_text(script, encoding="utf-8")
        proc = self.run_analyze(str(self.data), "-o", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(any("样本可能混合" in x for x in self.manifest(out)["degradations"]))

    def test_help(self):
        proc = self.run_analyze("--help")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("thread", proc.stdout.lower())

    def test_eval_queries_are_valid(self):
        data = json.loads((SKILL / "evals/eval_queries.json").read_text(encoding="utf-8"))
        self.assertEqual(data["skill_name"], "kptools-vllm-thread-hotspots")
        self.assertGreaterEqual(len(data["queries"]), 10)
        self.assertGreaterEqual(sum(1 for q in data["queries"] if q["should_trigger"]), 6)
        self.assertGreaterEqual(sum(1 for q in data["queries"] if not q["should_trigger"]), 4)

    def test_script_compiles(self):
        proc = subprocess.run(
            [sys.executable, "-m", "py_compile", str(ANALYZE)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)


    def test_explicit_tid_must_exist_in_samples(self):
        out = self.tmp / "out"
        proc = self.run_analyze(str(self.data), "-o", str(out), "--tid", "999999")
        self.assertEqual(proc.returncode, 3, proc.stderr)
        self.assertEqual(self.manifest(out)["status"], "failed")

    def test_middle_wildcard_is_rejected(self):
        out = self.tmp / "out"
        proc = self.run_analyze(str(self.data), "-o", str(out),
                                "--threads", "vllm*worker")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("仅支持作为后缀通配", proc.stderr)

    def test_collect_rejects_missing_option_value(self):
        proc = subprocess.run(
            ["bash", str(COLLECT), "-p"],
            capture_output=True, text=True, env=self.env(), timeout=60,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("需要一个参数值", proc.stderr)


if __name__ == "__main__":
    unittest.main()
