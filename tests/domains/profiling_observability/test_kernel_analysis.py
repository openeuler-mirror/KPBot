"""Contract tests for kptools-vllm-kernel-analysis.

Uses a mock perf binary that emits deterministic call chains for:
  - acl_thread (page-zeroing via dm_mem_alloc + eventfd + user lock),
  - VLLM::EngineCor (eventfd),
  - other_thread (page-zeroing, must be filtered out by the kernel share).
"""

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
SKILL = ROOT / "skills/domains/profiling-observability/host-observability/kptools-vllm-kernel-analysis"
SCRIPT = SKILL / "scripts/kernel_analysis.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("kernel_analysis_mod", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


FAKE_PERF = r"""#!/bin/bash
set -e
scenario="${FAKE_PERF_SCENARIO:-default}"
tid=""
prev=""
for a in "$@"; do
    if [ "$prev" = "--tid" ]; then tid="$a"; fi
    prev="$a"
done
[ -n "${PERF_FAKE_LOG:-}" ] && echo "$*" >> "$PERF_FAKE_LOG"

if [ "$scenario" = "notid" ]; then
    if [[ "$*" == *"-F comm,pid,tid"* && "$*" != *"ip"* ]]; then
        cat <<'EOF'
   acl_thread    100/101
 other_thread    100/103
EOF
        exit 0
    fi
    if [[ "$*" == *"--tid"* ]]; then
        exit 1
    fi
    emit_zero_real() {
        local comm="$1" t="$2" n="$3" i
        for i in $(seq 1 "$n"); do
            echo "$comm $t 0x0 __pi_clear_page ([kernel.kallsyms])"
            echo "	ffff0001 __pi_clear_page ([kernel.kallsyms])"
            echo "	ffff0002 do_mm_populate ([kernel.kallsyms])"
            echo "	ffff0004 __mmap (libc.so.6)"
            echo "	ffff0005 dm_mem_alloc (libascend_hal.so)"
            echo
        done
    }
    emit_zero_real acl_thread 101 6
    emit_zero_real other_thread 103 100
    exit 0
fi

if [ "${1:-}" = "report" ]; then
    if [ "$scenario" = "useronly" ]; then
        echo "# event : name = page-faults:u, , id = { 1 }, type = 1 (software), exclude_kernel = 1"
    else
        echo "# event : name = cycles:P, , id = { 1 }, type = 0 (PERF_TYPE_HARDWARE)"
    fi
    echo "# sample duration : 1000.000 ms"
    exit 0
fi

if [ "${1:-}" != "script" ]; then
    echo "unsupported perf invocation: $*" >&2
    exit 1
fi

if [[ "$*" != *"--tid"* ]]; then
    cat <<'EOF'
      acl_thread    100/101
VLLM::EngineCor    100/102
    other_thread    100/103
         swapper      0/0
EOF
    if [ -n "${PERF_BAD_COMM:-}" ]; then
        printf '  bad\xffname    200/109\n'
    fi
    exit 0
fi

if [ "$scenario" = "headerleaf" ] && [ "$tid" = "105" ]; then
    for i in 1 2 3; do
        echo "custom_thread 100/105 0xffff __pi_clear_page ([kernel.kallsyms])"
        echo
    done
    exit 0
fi
if [ "$scenario" = "module" ] && [ "$tid" = "107" ]; then
    for i in 1 2; do
        echo "custom_thread 100/107"
        echo "	ffff0001 nv_open ([nvidia])"
        echo "	ffff0002 el0_svc ([kernel.kallsyms])"
        echo "	ffff0003 open (libc.so.6)"
        echo
    done
    exit 0
fi
if [ "$scenario" = "callchain60" ] && [ "$tid" = "106" ]; then
    for i in 1 2 3 4 5 6; do
        echo "custom_thread 100/106"
        echo "	ffff0001 __pi_clear_page ([kernel.kallsyms])"
        echo "	ffff0002 dm_mem_alloc (libascend_hal.so)"
        echo
    done
    for i in 1 2 3 4; do
        echo "custom_thread 100/106"
        echo "	ffff0001 __pi_clear_page ([kernel.kallsyms])"
        echo
    done
    exit 0
fi

emit_zero() {
    local comm="$1" t="$2"
    cat <<EOF
$comm $t
	ffff0001 __pi_clear_page ([kernel.kallsyms])
	ffff0002 __do_huge_pmd_anonymous_page ([kernel.kallsyms])
	ffff0003 do_mm_populate ([kernel.kallsyms])
	ffff0004 __mmap (libc.so.6)
	ffff0005 dm_mem_alloc (libascend_hal.so)
EOF
}

emit_eventfd() {
    local comm="$1" t="$2"
    cat <<EOF
$comm $t
	ffff0010 eventfd_write ([kernel.kallsyms])
	ffff0011 vfs_write ([kernel.kallsyms])
	ffff0012 ksys_write ([kernel.kallsyms])
	ffff0013 el0_svc ([kernel.kallsyms])
	ffff0014 write (libc.so.6)
	ffff0015 eventfd_write (libc.so.6)
EOF
}

emit_user() {
    local comm="$1" t="$2"
    cat <<EOF
$comm $t
	ffff0020 pthread_mutex_lock (libc.so.6)
EOF
}

emit_leaf_only() {
    local comm="$1" t="$2"
    cat <<EOF
$comm $t
	ffff0001 __pi_clear_page ([kernel.kallsyms])
EOF
}

case "$tid" in
    101)
        for i in $(seq 1 6); do emit_zero acl_thread 101; echo; done
        for i in $(seq 1 2); do emit_eventfd acl_thread 101; echo; done
        for i in $(seq 1 2); do emit_user acl_thread 101; echo; done
        ;;
    102)
        for i in $(seq 1 5); do emit_eventfd VLLM::EngineCor 102; echo; done
        ;;
    103)
        for i in $(seq 1 100); do emit_zero other_thread 103; echo; done
        ;;
    104)
        for i in $(seq 1 6); do emit_leaf_only custom_thread 104; echo; done
        ;;
esac
exit 0
"""


class KernelAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kernel-analysis-test-"))
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.perf = self.bin / "perf"
        self.perf.write_text(FAKE_PERF, encoding="utf-8")
        self.perf.chmod(0o755)
        self.data = self.tmp / "perf.data"
        self.data.write_text("fake perf data\n", encoding="utf-8")
        (self.tmp / "run.txt").write_text(
            "python3 -m vllm --no-enforce-eager --cudagraph-mode FULL_DECODE_ONLY\n",
            encoding="utf-8",
        )
        self.args_log = self.tmp / "perf.log"

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def env(self, scenario="default"):
        env = os.environ.copy()
        env["PATH"] = str(self.bin) + os.pathsep + env.get("PATH", "")
        env["PERF_FAKE_LOG"] = str(self.args_log)
        env["FAKE_PERF_SCENARIO"] = scenario
        return env

    def run_cli(self, *args, scenario="default"):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            capture_output=True,
            text=True,
            env=self.env(scenario),
            timeout=120,
        )

    def report(self, out_dir):
        return json.loads((Path(out_dir) / "report.json").read_text(encoding="utf-8"))

    def test_default_threads_and_kernel_attribution(self):
        out = self.tmp / "out"
        proc = self.run_cli(str(self.data), "-o", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.report(out)

        self.assertEqual(data["context"]["mode"], "graph")
        self.assertEqual(data["context"]["phase"], "decode")
        by_tid = {t["tid"]: t for t in data["threads"]}
        self.assertIn(101, by_tid)
        self.assertIn(102, by_tid)
        self.assertNotIn(103, by_tid)
        self.assertIn("other_thread", data["data_quality"]["candidate_comms"])

        acl = by_tid[101]
        self.assertEqual(acl["total_samples"], 10)
        self.assertEqual(acl["kernel_samples"], 8)
        self.assertEqual(acl["kernel_pct"], 80.0)
        top = acl["top_kernel"][0]
        self.assertEqual(top["symbol"], "__pi_clear_page")
        self.assertEqual(top["count"], 6)
        self.assertEqual(top["category"], "page_zeroing")
        self.assertEqual(top["origins"][0]["label"], "runtime_workspace")
        self.assertEqual(top["origins"][0]["symbol"], "dm_mem_alloc")
        self.assertTrue(top["top_stacks"])
        self.assertTrue(any(f["metric"] == "page_zeroing_workspace" for f in data["findings"]))
        self.assertTrue(any(f["metric"] == "mode_graph_zeroing" for f in data["findings"]))

        engine = by_tid[102]
        self.assertEqual(engine["kernel_pct"], 100.0)
        self.assertEqual(engine["top_kernel"][0]["category"], "eventfd_ipc")

        self.assertTrue((out / "report.html").is_file())
        self.assertTrue((out / "report.md").is_file())
        html_text = (out / "report.html").read_text(encoding="utf-8")
        self.assertIn("__pi_clear_page", html_text)
        self.assertIn("dm_mem_alloc", html_text)
        md_text = (out / "report.md").read_text(encoding="utf-8")
        self.assertIn("## 主要发现", md_text)

        args = self.args_log.read_text(encoding="utf-8")
        self.assertIn("--tid 101", args)
        self.assertIn("--tid 102", args)

    def test_pid_filter_uses_real_perf_layout(self):
        out = self.tmp / "out"
        proc = self.run_cli(str(self.data), "-o", str(out), "--pid", "100")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.report(out)
        self.assertEqual({t["tid"] for t in data["threads"]}, {101, 102})

    def test_non_utf8_comm_does_not_crash(self):
        out = self.tmp / "out"
        env = self.env()
        env["PERF_BAD_COMM"] = "1"
        proc = subprocess.run([sys.executable, str(SCRIPT), str(self.data), "-o", str(out)],
                              capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((out / "report.json").is_file())

    def test_pct_columns_and_origins_are_numeric(self):
        out = self.tmp / "out"
        proc = self.run_cli(str(self.data), "-o", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        acl = next(t for t in self.report(out)["threads"] if t["tid"] == 101)
        top = acl["top_kernel"][0]
        self.assertEqual(top["pct_thread"], 60.0)
        self.assertEqual(top["pct_kernel"], 75.0)
        cats = {c["category"]: (c["pct_thread"], c["pct_kernel"]) for c in acl["categories"]}
        self.assertEqual(cats["page_zeroing"], (60.0, 75.0))
        self.assertEqual(cats["eventfd_ipc"], (20.0, 25.0))
        self.assertEqual(top["origins"][0]["pct_of_leaf"], 100.0)
        self.assertTrue(any("60.0%" in f["rule"] for f in acl["findings"]))

    def test_header_leaf_sample_is_kept(self):
        out = self.tmp / "out"
        proc = self.run_cli(str(self.data), "-o", str(out), "--tid", "105",
                            scenario="headerleaf")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        thread = self.report(out)["threads"][0]
        self.assertEqual(thread["total_samples"], 3)
        self.assertEqual(thread["kernel_samples"], 3)
        self.assertEqual(thread["leaf_only_samples"], 3)
        self.assertEqual(thread["top_kernel"][0]["symbol"], "__pi_clear_page")
        self.assertTrue(any("来源不可判定" in x or "不可判定" in x
                            for x in self.report(out)["data_quality"]["degraded"]))

    def test_meta_mode_and_phase_are_respected(self):
        meta = self.tmp / "meta.json"
        meta.write_text(json.dumps({"mode": "graph", "phase": "decode"}), encoding="utf-8")
        out = self.tmp / "out"
        proc = self.run_cli(str(self.data), "-o", str(out), "--meta", str(meta))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        ctx = self.report(out)["context"]
        self.assertEqual(ctx["mode"], "graph")
        self.assertEqual(ctx["phase"], "decode")

    def test_kernel_module_dso_is_counted_as_kernel(self):
        out = self.tmp / "out"
        proc = self.run_cli(str(self.data), "-o", str(out), "--tid", "107",
                            scenario="module")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        thread = self.report(out)["threads"][0]
        self.assertEqual(thread["kernel_samples"], 2)
        self.assertEqual(thread["top_kernel"][0]["symbol"], "nv_open")

    def test_callchain_60pct_is_medium(self):
        out = self.tmp / "out"
        proc = self.run_cli(str(self.data), "-o", str(out), "--tid", "106",
                            scenario="callchain60")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        thread = self.report(out)["threads"][0]
        self.assertEqual(thread["callchain_ratio"], 60.0)
        self.assertEqual(thread["confidence"], "medium")

    def test_read_origin_is_classified(self):
        mod = _load_script()
        self.assertEqual(mod.classify_origin({"sym": "read", "dso": "libc.so.6"})[0], "ipc")
        self.assertEqual(mod.classify_origin({"sym": "write", "dso": "libc.so.6"})[0], "ipc")

    def test_x86_symbols_are_classified(self):
        mod = _load_script()
        self.assertEqual(mod.classify_category("do_syscall_64"), "syscall_entry")
        self.assertEqual(mod.classify_category("clear_page_erms"), "page_zeroing")
        self.assertEqual(mod.classify_category("sysvec_apic_timer_interrupt"), "interrupt")

    def test_scheduler_category_and_report_shape(self):
        mod = _load_script()
        self.assertEqual(mod.classify_category("finish_task_switch"), "scheduler")
        self.assertEqual(mod.classify_category("__schedule"), "scheduler")
        out = self.tmp / "out"
        proc = self.run_cli(str(self.data), "-o", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.report(out)
        for key in ("threads", "context", "data_quality", "findings"):
            self.assertIn(key, data)
        for thread in data["threads"]:
            for key in ("comm", "tid", "kernel_pct", "user_pct", "categories",
                        "top_kernel", "findings", "confidence"):
                self.assertIn(key, thread)

    def test_hardlink_output_to_input_is_rejected(self):
        out = self.tmp / "report.json"
        os.link(self.data, out)
        proc = self.run_cli(str(self.data), "-o", str(self.tmp / "out"), "--json", str(out))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("硬链接", proc.stderr)
        self.assertEqual(self.data.read_text(encoding="utf-8"), "fake perf data\n")

    def test_other_thread_on_same_core_can_be_selected(self):
        out = self.tmp / "out"
        proc = self.run_cli(str(self.data), "-o", str(out), "--threads", "other_thread")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.report(out)
        self.assertEqual([t["tid"] for t in data["threads"]], [103])
        self.assertEqual(data["threads"][0]["kernel_samples"], 100)
        self.assertEqual(data["threads"][0]["kernel_pct"], 100.0)

    def test_explicit_tid(self):
        out = self.tmp / "out"
        proc = self.run_cli(str(self.data), "-o", str(out), "--tid", "101")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.report(out)
        self.assertEqual([t["tid"] for t in data["threads"]], [101])

    def test_eager_mode_override(self):
        out = self.tmp / "out"
        proc = self.run_cli(str(self.data), "-o", str(out), "--mode", "eager")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.report(out)
        self.assertEqual(data["context"]["mode"], "eager")
        self.assertTrue(any(f["metric"] == "mode_eager" for f in data["findings"]))

    def test_user_only_event_degrades(self):
        out = self.tmp / "out"
        proc = self.run_cli(str(self.data), "-o", str(out), scenario="useronly")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.report(out)
        self.assertTrue(data["data_quality"]["exclude_kernel"])
        self.assertEqual(data["data_quality"]["confidence"], "low")
        self.assertTrue(any("不包含内核样本" in x for x in data["data_quality"]["degraded"]))

    def test_missing_callchain_degrades(self):
        out = self.tmp / "out"
        proc = self.run_cli(str(self.data), "-o", str(out), "--tid", "104", scenario="nocallchain")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.report(out)
        thread = data["threads"][0]
        self.assertEqual(thread["kernel_samples"], 6)
        self.assertEqual(thread["callchain_ratio"], 0.0)
        self.assertEqual(thread["confidence"], "medium")
        self.assertTrue(any(f["metric"] == "callchain_missing" for f in thread["findings"]))
        self.assertTrue(any("调用链" in x for x in data["data_quality"]["degraded"]))

    def test_no_matched_thread_returns_3(self):
        proc = self.run_cli(str(self.data), "--threads", "not_a_thread")
        self.assertEqual(proc.returncode, 3)
        self.assertIn("acl_thread", proc.stderr)

    def test_missing_perf_data_returns_2(self):
        proc = self.run_cli(str(self.tmp / "nope.data"))
        self.assertEqual(proc.returncode, 2)

    def test_script_compiles(self):
        proc = subprocess.run(
            [sys.executable, "-m", "py_compile", str(SCRIPT)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_eval_queries_are_valid(self):
        data = json.loads((SKILL / "evals/eval_queries.json").read_text(encoding="utf-8"))
        self.assertEqual(data["skill_name"], "kptools-vllm-kernel-analysis")
        self.assertGreaterEqual(len(data["queries"]), 10)
        self.assertGreaterEqual(sum(1 for q in data["queries"] if q["should_trigger"]), 6)
        self.assertGreaterEqual(sum(1 for q in data["queries"] if not q["should_trigger"]), 4)


    def test_unknown_tid_returns_3(self):
        out = self.tmp / "out"
        proc = self.run_cli(str(self.data), "-o", str(out), "--tid", "999999")
        self.assertEqual(proc.returncode, 3, proc.stderr)

    def test_output_guard_rejects_input_overwrite(self):
        before = self.data.read_bytes()
        proc = self.run_cli(str(self.data), "--out-html", str(self.data))
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(self.data.read_bytes(), before)

    def test_middle_wildcard_is_rejected(self):
        out = self.tmp / "out"
        proc = self.run_cli(str(self.data), "-o", str(out),
                            "--threads", "vllm*worker")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("仅支持作为后缀通配", proc.stderr)

    def test_old_perf_without_tid_filters_by_header(self):
        out = self.tmp / "out"
        proc = self.run_cli(str(self.data), "-o", str(out), "--tid", "101", scenario="notid")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads((out / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(len(report["threads"]), 1)
        thread = report["threads"][0]
        self.assertEqual(thread["tid"], 101)
        # 只统计 101 的 6 个样本；103 的 100 个不能混入
        self.assertEqual(thread["total_samples"], 6)


if __name__ == "__main__":
    unittest.main()
