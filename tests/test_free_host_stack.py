"""kptools-ascend-profiling-free-host-stack 的契约测试（合成栈/窗口/perf）。"""

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/domains/profiling-observability/ascend-free-window/kptools-ascend-profiling-free-host-stack"
SCRIPT = SKILL / "scripts/host_stack.py"

SPEC = importlib.util.spec_from_file_location("host_stack_mod", SCRIPT)
hs = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(hs)


def meta(pid, name):
    return {"ph": "M", "name": "process_name", "pid": pid, "args": {"name": name}}


def thread_meta(pid, tid, name):
    return {"ph": "M", "name": "thread_name", "pid": pid, "tid": tid, "args": {"name": name}}


def step(index, start_us, dur_us):
    return {"ph": "X", "name": "ProfilerStep#%d" % index, "pid": 1, "tid": 1,
            "ts": str(start_us), "dur": str(dur_us), "cat": "cpu_op"}


def pf(name, start_us, dur_us, ident, parent=None, pid=149, tid=149):
    return {"ph": "X", "cat": "python_function", "name": name, "pid": pid, "tid": tid,
            "ts": str(start_us), "dur": str(dur_us),
            "args": {"Python id": ident, "Python parent id": parent}}


def cpu_op(name, start_us, dur_us, stack, pid=149, tid=149):
    return {"ph": "X", "cat": "cpu_op", "name": name, "pid": pid, "tid": tid,
            "ts": str(start_us), "dur": str(dur_us), "args": {"Call stack": stack}}


def free_event(start_us, dur_us, pid=300):
    return {"ph": "X", "name": "Free", "pid": pid, "tid": 0,
            "ts": str(start_us), "dur": str(dur_us)}


def write_capture(root, events, write_trace=True):
    out = Path(root) / "ASCEND_PROFILER_OUTPUT"
    out.mkdir(parents=True, exist_ok=True)
    if write_trace:
        (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
    return out


def write_windows(path, out, specs, steps=None):
    payload = {"skill": "kptools-ascend-profiling-free-windows", "schema_version": 1,
               "inputs": {"capture": str(out), "trace": str(out / "trace_view.json"), "rank": 0},
               "free_windows": []}
    if steps is not None:
        payload["steps"] = [{"id": sid, "start_ns": a, "end_ns": b,
                             "source": "trace_view.json:ProfilerStep"} for sid, a, b in steps]
    for index, spec in enumerate(specs, 1):
        window = dict(spec)
        window.setdefault("id", "free-%04d" % index)
        window.setdefault("step", 0)
        window.setdefault("stream", None)
        window.setdefault("device_wide", True)
        window.setdefault("device", None)
        window.setdefault("is_preparing", False)
        window.setdefault("prev_op", None)
        window.setdefault("next_op", None)
        window.setdefault("free_class", None)
        window.setdefault("cause", None)
        window.setdefault("evidence", ["test"])
        window.setdefault("confidence", "high")
        window.setdefault("duration_ns", window["end_ns"] - window["start_ns"])
        window.setdefault("start_us", round(window["start_ns"] / 1000.0, 3))
        window.setdefault("end_us", round(window["end_ns"] / 1000.0, 3))
        window.setdefault("duration_us", round(window["duration_ns"] / 1000.0, 3))
        payload["free_windows"].append(window)
    Path(path).write_text(json.dumps(payload), encoding="utf-8")
    return Path(path)


def win(start_us, end_us, step_id=0, **extra):
    spec = {"start_ns": int(start_us * 1000), "end_ns": int(end_us * 1000), "step": step_id}
    spec.update(extra)
    return spec


class HostStackTests(unittest.TestCase):
    def analyse(self, root, events, windows, **kwargs):
        out = write_capture(root, events)
        jp = write_windows(Path(root) / "fw.json", out, windows)
        return hs.analyse_capture(out, jp, **kwargs)

    def test_nested_self_and_total(self):
        events = [meta(149, "Python"), thread_meta(149, 149, "MainThread"), step(0, 0, 10),
                  pf("root", 0, 10, 1, None), pf("child", 2, 4, 2, 1),
                  pf("grand", 3, 1, 3, 2)]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, [win(0, 10)])
            stack = env["free_windows"][0]["host_stack"]
            coverage = stack["coverage"]
            self.assertAlmostEqual(coverage["thread_cpu_us"], 10.0, places=3)
            self.assertAlmostEqual(coverage["wall_covered_us"], 10.0, places=3)
            self.assertAlmostEqual(coverage["cpu_wall_ratio"], 1.0, places=3)
            names = {item["name"]: item for item in stack["top_functions"]}
            self.assertAlmostEqual(names["root"]["self_us"], 6.0, places=3)
            self.assertAlmostEqual(names["child"]["self_us"], 3.0, places=3)
            self.assertAlmostEqual(names["grand"]["self_us"], 1.0, places=3)

    def test_window_intersection_partial(self):
        events = [meta(149, "Python"), step(0, 0, 10),
                  pf("root", 0, 10, 1, None), pf("child", 2, 4, 2, 1),
                  pf("grand", 3, 1, 3, 2)]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, [win(3, 8)])
            coverage = env["free_windows"][0]["host_stack"]["coverage"]
            self.assertAlmostEqual(coverage["thread_cpu_us"], 5.0, places=3)
            self.assertAlmostEqual(coverage["wall_covered_us"], 5.0, places=3)
            self.assertAlmostEqual(coverage["wall_coverage_pct"], 100.0, places=3)

    def test_cross_window_frame(self):
        events = [meta(149, "Python"), step(0, 0, 10),
                  pf("root", 0, 10, 1, None), pf("child", 2, 4, 2, 1)]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, [win(1, 3), win(4, 7)])
            first, second = [w["host_stack"] for w in env["free_windows"]]
            self.assertAlmostEqual(first["coverage"]["thread_cpu_us"], 2.0, places=3)
            self.assertAlmostEqual(second["coverage"]["thread_cpu_us"], 3.0, places=3)

    def test_two_threads_wall_vs_cpu(self):
        events = [meta(149, "Python"), thread_meta(149, 149, "MainThread"),
                  thread_meta(149, 313, "Worker"), step(0, 0, 10),
                  pf("main_fn", 0, 10, 1, None, tid=149),
                  pf("worker_fn", 0, 10, 2, None, tid=313)]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, [win(0, 10)])
            coverage = env["free_windows"][0]["host_stack"]["coverage"]
            self.assertAlmostEqual(coverage["wall_covered_us"], 10.0, places=3)
            self.assertAlmostEqual(coverage["thread_cpu_us"], 20.0, places=3)
            self.assertAlmostEqual(coverage["cpu_wall_ratio"], 2.0, places=3)
            roles = {t["name"]: t["role"] for t in env["free_windows"][0]["host_stack"]["top_threads"]}
            self.assertEqual(roles["MainThread"], "main")
            self.assertEqual(roles["Worker"], "worker")

    def test_normalize_lock_addresses(self):
        events = [meta(149, "Python"), step(0, 0, 10),
                  pf("<built-in method acquire of _thread.lock object at 0x1>", 0, 5, 1, None),
                  pf("<built-in method acquire of _thread.lock object at 0x2>", 5, 5, 2, None)]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, [win(0, 10)])
            functions = env["free_windows"][0]["host_stack"]["top_functions"]
            self.assertEqual(len(functions), 1)
            self.assertEqual(functions[0]["category"], "lock")
            self.assertAlmostEqual(functions[0]["self_us"], 10.0, places=3)

    def test_collapse_mechanical_frames(self):
        events = [meta(149, "Python"), step(0, 0, 10),
                  pf("vllm_forward", 0, 10, 1, None),
                  pf("<built-in method of pybind11_detail_function_record_v1_system>", 2, 3, 2, 1)]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, [win(0, 10)], collapse=True)
            stack = env["free_windows"][0]["host_stack"]
            names = {item["name"]: item for item in stack["top_functions"]}
            self.assertAlmostEqual(names["vllm_forward"]["self_us"], 10.0, places=3)
            self.assertNotIn("<built-in method of pybind11_detail_function_record_v1_system>", names)
            self.assertEqual(env["data_quality"]["collapsed_frames"], 1)
            self.assertAlmostEqual(env["data_quality"]["collapsed_self_us"], 3.0, places=3)

    def test_category_rules(self):
        cases = [
            ("torch.distributed.all_reduce", "comm"),
            ("<built-in function _npu_synchronize>", "sync"),
            ("<built-in method acquire of _thread.lock>", "lock"),
            ("os.read", "syscall"),
            ("torch_npu.npu.malloc", "alloc"),
            ("memcpy", "memcpy"),
            ("logging.info", "logging"),
            ("vllm_forward", "frontend"),
            ("torch._ops.call", "framework"),
            ("random_fn", "other"),
        ]
        for name, expected in cases:
            self.assertEqual(hs.categorize(hs.norm_frame(name)), expected, name)

    def test_top_stacks_path(self):
        events = [meta(149, "Python"), step(0, 0, 10),
                  pf("root", 0, 10, 1, None), pf("child", 2, 4, 2, 1),
                  pf("leaf", 3, 1, 3, 2)]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, [win(0, 10)])
            stacks = env["free_windows"][0]["host_stack"]["top_stacks"]
            leaf = [item for item in stacks if item["path"] == ["root", "child", "leaf"]]
            self.assertTrue(leaf)
            self.assertAlmostEqual(leaf[0]["self_us"], 1.0, places=3)

    def test_no_stack_unsupported(self):
        events = [meta(149, "Python"), step(0, 0, 10)]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, [win(0, 10)])
            self.assertEqual(env["data_quality"]["stack_source"], "none")
            self.assertEqual(env["data_quality"]["confidence"], "low")
            self.assertEqual(env["data_quality"]["counters"]["windows_without_stack"], 1)
            self.assertTrue(any(item["rule"] == "no_stack" for item in env["findings"]))

    def test_cpu_op_call_stack_fallback(self):
        events = [meta(149, "Python"), step(0, 0, 10),
                  cpu_op("sync_call", 2, 3, ["leaf_fn", "root_fn"])]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, [win(0, 10)])
            self.assertEqual(env["data_quality"]["stack_source"], "cpu_op_call_stack")
            self.assertEqual(env["free_windows"][0]["host_stack"]["confidence"], "medium")
            functions = env["free_windows"][0]["host_stack"]["top_functions"]
            self.assertEqual(functions[0]["name"], "leaf_fn")
            self.assertAlmostEqual(functions[0]["self_us"], 3.0, places=3)

    def test_perf_script_samples(self):
        events = [meta(149, "Python"), step(0, 0, 10)]
        perf = """python 1234/1234 [000] 0.002000: 250000 cycles:
        ffffffff81000000 leaf_sym (/bin/app)
        ffffffff81000100 root_sym (/bin/app)

python 1234/1234 [000] 0.003000: 250000 cycles:
        ffffffff81000000 leaf_sym (/bin/app)
        ffffffff81000100 root_sym (/bin/app)
"""
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 10000)])
            pp = Path(d) / "perf.txt"
            pp.write_text(perf, encoding="utf-8")
            env = hs.analyse_capture(out, jp, perf_script=pp)
            self.assertEqual(env["data_quality"]["metric_basis"], "samples")
            stack = env["free_windows"][0]["host_stack"]
            self.assertEqual(stack["coverage"]["window_samples"], 2)
            self.assertEqual(stack["top_functions"][0]["samples"], 2)
            self.assertEqual(stack["top_stacks"][0]["path"], ["root_sym", "leaf_sym"])

    def test_perf_unaligned_and_offset(self):
        events = [meta(149, "Python"), step(0, 0, 10)]
        perf = """python 1234/1234 [000] 0.100000: 1 cycles:
        ffffffff81000000 leaf_sym (/bin/app)
"""
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 10000)])
            pp = Path(d) / "perf.txt"
            pp.write_text(perf, encoding="utf-8")
            bad = hs.analyse_capture(out, jp, perf_script=pp)
            self.assertTrue(any("--perf-time-offset-us" in item for item in bad["data_quality"]["degraded"]))
            good = hs.analyse_capture(out, jp, perf_script=pp, perf_time_offset_us=-99000.0)
            self.assertEqual(good["free_windows"][0]["host_stack"]["coverage"]["window_samples"], 1)

    def test_perf_data_via_perf_script(self):
        events = [meta(149, "Python"), step(0, 0, 10)]
        perf_text = """python 1234/1234 [000] 0.002000: 1 cycles:
        ffffffff81000000 leaf_sym (/bin/app)
        ffffffff81000100 root_sym (/bin/app)
"""
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 10000)])
            data = Path(d) / "perf.data"
            data.write_bytes(b"fake")
            fake = mock.Mock(returncode=0, stdout=perf_text, stderr="")
            with mock.patch.object(hs.shutil, "which", return_value="/usr/bin/perf"), \
                    mock.patch.object(hs.subprocess, "run", return_value=fake):
                env = hs.analyse_capture(out, jp, perf_data=data)
            self.assertEqual(env["data_quality"]["metric_basis"], "samples")
            self.assertEqual(env["free_windows"][0]["host_stack"]["coverage"]["window_samples"], 1)

    def test_cpu_op_stack_order(self):
        events = [meta(149, "Python"), step(0, 0, 10),
                  cpu_op("leaf_call", 2, 3, ["root_fn", "leaf_fn"])]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, [win(0, 10)], cpuop_order="root_first")
            stack = env["free_windows"][0]["host_stack"]
            self.assertEqual(stack["top_functions"][0]["name"], "leaf_fn")
            self.assertEqual(stack["top_stacks"][0]["path"], ["root_fn", "leaf_fn"])

    def test_preserves_window_ids(self):
        events = [meta(149, "Python"), step(0, 0, 10), pf("fn", 0, 10, 1, None)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out,
                               [dict(win(0, 5), id="free-0007"), dict(win(5, 10), id="free-0009")])
            env = hs.analyse_capture(out, jp)
            self.assertEqual([w["id"] for w in env["free_windows"]], ["free-0007", "free-0009"])
            self.assertEqual(env["data_quality"]["windows_from"], "t5_0_json")

    def test_json_mismatch_rederives(self):
        events = [meta(149, "Python"), thread_meta(153568, 0, "Computing"),
                  meta(153568, "Overlap Analysis"), step(0, 0, 10),
                  pf("fn", 0, 10, 1, None), free_event(2, 3)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            payload = json.loads(write_windows(Path(d) / "fw.json", out, [win(0, 5)])
                                 .read_text(encoding="utf-8"))
            payload["inputs"]["capture"] = "/tmp/other/ASCEND_PROFILER_OUTPUT"
            payload["inputs"]["trace"] = "/tmp/other/ASCEND_PROFILER_OUTPUT/trace_view.json"
            bad = Path(d) / "bad.json"
            bad.write_text(json.dumps(payload), encoding="utf-8")
            env = hs.analyse_capture(out, bad)
            self.assertEqual(env["data_quality"]["windows_from"], "self_derived")
            self.assertTrue(any("不匹配" in item for item in env["data_quality"]["degraded"]))

    def test_self_overlap_detected(self):
        events = [meta(149, "Python"), step(0, 0, 10),
                  pf("root", 0, 10, 1, None), pf("B", 2, 3, 2, 1), pf("C", 4, 3, 3, 1)]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, [win(0, 10)])
            self.assertGreater(env["data_quality"]["self_overlap_pct"], 0)
            self.assertTrue(any(item["metric"] == "self_overlap" for item in env["findings"]))

    def test_no_collapse_keeps_mechanical(self):
        events = [meta(149, "Python"), step(0, 0, 10),
                  pf("vllm_forward", 0, 10, 1, None),
                  pf("<built-in method of pybind11_detail_function_record_v1_system>", 2, 3, 2, 1)]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, [win(0, 10)], collapse=False)
            self.assertEqual(env["data_quality"]["collapsed_frames"], 0)
            names = [item["name"] for item in env["free_windows"][0]["host_stack"]["top_functions"]]
            self.assertTrue(any("pybind11_detail" in name for name in names))

    def test_determinism(self):
        events = [meta(149, "Python"), step(0, 0, 10),
                  pf("root", 0, 10, 1, None), pf("child", 2, 4, 2, 1)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 10)])
            first = hs.analyse_capture(out, jp)
            second = hs.analyse_capture(out, jp)
            self.assertEqual(first["free_windows"], second["free_windows"])
            self.assertEqual(first["data_quality"], second["data_quality"])

    def test_cli_json_and_html(self):
        events = [meta(149, "Python"), step(0, 0, 10), pf("fn", 0, 10, 1, None)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(Path(d) / "cap", events)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 10)])
            json_path = Path(d) / "out.json"
            html_path = Path(d) / "out.html"
            run = subprocess.run(
                [sys.executable, str(SCRIPT), str(out), "--free-windows-json", str(jp),
                 "--json", str(json_path), "--out-html", str(html_path)],
                capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["skill"], "kptools-ascend-profiling-free-host-stack")
            self.assertIn("host_stack", payload["free_windows"][0])
            self.assertIn("<html", html_path.read_text(encoding="utf-8"))


    def test_find_windows_includes_frame_before_equal_start(self):
        windows = [{"start_ns": 0, "end_ns": 10000},
                   {"start_ns": 20000, "end_ns": 30000}]
        found = list(hs.find_windows(windows, [0, 20000], 5000, 20000))
        self.assertEqual(found, [(0, 5000)])

    def test_empty_call_stack_does_not_block_perf(self):
        self.assertFalse(hs.has_call_stack({"cat": "cpu_op", "args": {"Call stack": ""}}))
        self.assertTrue(hs.has_call_stack(
            {"cat": "cpu_op", "args": {"Call stack": "root;leaf"}}))

    def test_zero_coverage_window_confidence_matches(self):
        events = [meta(149, "Python"), step(0, 0, 200), pf("fn", 0, 10, 1, None)]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, [win(0, 10), win(100, 110)])
            payload = env["free_windows"][1]
            self.assertEqual(payload["host_stack"]["confidence"], "low")
            self.assertEqual(payload["host_stack_confidence"], "low")

    def test_malformed_window_entries_degrade(self):
        events = [meta(149, "Python"), step(0, 0, 10), pf("fn", 0, 10, 1, None)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = Path(d) / "fw.json"
            jp.write_text(json.dumps({
                "inputs": {"capture": str(out), "trace": str(out / "trace_view.json")},
                "free_windows": ["bad", {"start_ns": 0, "end_ns": 10000}],
            }), encoding="utf-8")
            env = hs.analyse_capture(out, jp)
            self.assertEqual(len(env["free_windows"]), 1)
            self.assertTrue(any("非对象窗口" in item
                                for item in env["data_quality"]["degraded"]))

    def test_ns_only_window_backfills_render_fields(self):
        events = [meta(149, "Python"), step(0, 0, 10), pf("fn", 0, 10, 1, None)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(Path(d) / "cap", events)
            jp = Path(d) / "fw.json"
            jp.write_text(json.dumps({
                "inputs": {"capture": str(out), "trace": str(out / "trace_view.json")},
                "free_windows": [{"start_ns": 0, "end_ns": 10000}],
            }), encoding="utf-8")
            htmlp = Path(d) / "r.html"
            run = subprocess.run(
                [sys.executable, str(SCRIPT), str(out), "--free-windows-json", str(jp),
                 "--out-html", str(htmlp)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertTrue(htmlp.exists())
            self.assertIn("free-0001", run.stdout)

    def test_output_path_collision_rejected(self):
        events = [meta(149, "Python"), step(0, 0, 10), pf("fn", 0, 10, 1, None)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(Path(d) / "cap", events)
            trace = out / "trace_view.json"
            before = trace.read_text(encoding="utf-8")
            run = subprocess.run(
                [sys.executable, str(SCRIPT), str(out), "--json", str(trace)],
                capture_output=True, text=True)
            self.assertEqual(run.returncode, 3, run.stderr)
            self.assertEqual(trace.read_text(encoding="utf-8"), before)


class SkillIntegrityTests(unittest.TestCase):
    def test_frontmatter_references_and_evals(self):
        import re

        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        frontmatter = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        self.assertIsNotNone(frontmatter, "SKILL.md 缺少 frontmatter")
        self.assertIn("name: %s" % SKILL.name, frontmatter.group(1))
        self.assertTrue((SKILL / "references/host-stack-rules.md").is_file())
        self.assertTrue((SKILL / "assets/report.css").is_file())
        evals = json.loads((SKILL / "evals/eval_queries.json").read_text(encoding="utf-8"))
        queries = evals["queries"]
        self.assertGreaterEqual(len(queries), 10)
        self.assertGreaterEqual(sum(1 for q in queries if q["should_trigger"]), 6)
        self.assertGreaterEqual(sum(1 for q in queries if not q["should_trigger"]), 4)


if __name__ == "__main__":
    unittest.main()
