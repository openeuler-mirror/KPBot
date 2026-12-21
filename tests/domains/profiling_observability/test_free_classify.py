"""kptools-ascend-profiling-free-classify 的契约测试（合成 trace/csv/db）。"""

import csv
import importlib.util
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SKILL = ROOT / "skills/domains/profiling-observability/ascend-free-window/kptools-ascend-profiling-free-classify"
SCRIPT = SKILL / "scripts/free_classify.py"

SPEC = importlib.util.spec_from_file_location("free_classify_mod", SCRIPT)
fc = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fc)

PY = 1
CANN = 2
HW = 100
COMM = 200
OA = 300


def ev(name, ts, dur, pid, tid=1, args=None):
    item = {"ph": "X", "name": name, "ts": str(ts), "dur": str(dur), "pid": pid, "tid": tid}
    if args is not None:
        item["args"] = args
    return item


def meta(pid, name):
    return {"ph": "M", "name": "process_name", "pid": pid, "args": {"name": name}}


def hw_task(name, ts, dur, task_type="AI_CORE", stream=1):
    return ev(name, ts, dur, HW, tid=stream,
              args={"Task Type": task_type, "Physic Stream Id": stream})


def python_event(name, ts, dur):
    return ev(name, ts, dur, PY, tid=149)


def launch(name, ts, dur=5):
    return ev("Node@launch", ts, dur, CANN, tid=216,
              args={"Thread Id": 216, "item_id": name, "connection_id": 1})


def oa(name, ts, dur):
    return ev(name, ts, dur, OA, tid=0)


def free(ts, dur):
    return oa("Free", ts, dur)


def computing(ts, dur):
    return oa("Computing", ts, dur)


def step(index, ts, dur):
    return ev("ProfilerStep#%d" % index, ts, dur, PY, tid=149, args={"Sequence number": -1})


def kernel_row(name, start_us, dur_us, stream=1, step_id=0):
    return {"Step Id": step_id, "Stream ID": stream, "Name": name, "Type": "Add",
            "Start Time(us)": "%.3f" % start_us, "Duration(us)": "%.3f" % dur_us,
            "Task ID": "0"}


def base_meta():
    return [meta(PY, "Python"), meta(CANN, "CANN"), meta(HW, "Ascend Hardware"),
            meta(COMM, "Communication"), meta(OA, "Overlap Analysis")]


def write_capture(root, events, kernel_rows=None, db_rows=None):
    out = Path(root) / "ASCEND_PROFILER_OUTPUT"
    out.mkdir(parents=True, exist_ok=True)
    (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
    if kernel_rows is not None:
        fields = ["Step Id", "Stream ID", "Name", "Type", "Start Time(us)", "Duration(us)", "Task ID"]
        with open(out / "kernel_details.csv", "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(kernel_rows)
    if db_rows is not None:
        con = sqlite3.connect(str(out / "ascend_pytorch_profiler_0.db"))
        con.execute("CREATE TABLE ENUM_OVERLAP_ANALYSIS_TYPE(id INTEGER, name TEXT)")
        con.executemany("INSERT INTO ENUM_OVERLAP_ANALYSIS_TYPE VALUES(?,?)",
                        [(0, "COMPUTE"), (1, "COMMUNICATION"), (2, "COMM_NOT_OVERLAP_COMP"),
                         (3, "FREE")])
        con.execute("CREATE TABLE OVERLAP_ANALYSIS(id INTEGER, deviceId INTEGER, "
                    "startNs INTEGER, endNs INTEGER, type INTEGER)")
        for index, (otype, start_us, end_us) in enumerate(db_rows):
            con.execute("INSERT INTO OVERLAP_ANALYSIS VALUES(?,0,?,?,?)",
                        (index, int(round(start_us * 1000)), int(round(end_us * 1000)), otype))
        con.commit()
        con.close()
    return out


def windows_json(path, items):
    Path(path).write_text(json.dumps({"skill": "kptools-ascend-profiling-free-windows",
                                      "schema_version": 1,
                                      "free_windows": items}, ensure_ascii=False), encoding="utf-8")
    return path


def window_item(name, start_us, end_us, step_id=0):
    return {"id": name, "step": step_id, "start_us": start_us, "end_us": end_us,
            "duration_us": end_us - start_us, "stream": None, "device_wide": True,
            "evidence": ["synthetic:trace"]}


class ClassifyTests(unittest.TestCase):
    def test_comm_release(self):
        events = base_meta() + [
            step(0, 0, 10000), computing(0, 1000), computing(2000, 100), free(1000, 1000),
            hw_task("op_a", 0, 1000), hw_task("op_b", 2000, 100),
            ev("Notify_Wait", 1200, 800, COMM, tid=1, args={"src rank": 0, "dst rank": 1}),
        ]
        rows = [kernel_row("op_a", 0, 1000), kernel_row("op_b", 2000, 100)]
        with tempfile.TemporaryDirectory() as d:
            env = fc.analyse_capture(write_capture(d, events, rows))
            window = env["free_windows"][0]
            self.assertEqual(window["free_class"], "comm")
            self.assertEqual(window["class_confidence"], "high")

    def test_comm_adjacent(self):
        events = base_meta() + [
            step(0, 0, 10000), computing(0, 1000), computing(2000, 100), free(1000, 1000),
            oa("Communication", 2000, 500),
            hw_task("op_a", 0, 1000), hw_task("op_b", 2000, 100),
        ]
        rows = [kernel_row("op_a", 0, 1000), kernel_row("op_b", 2000, 100)]
        with tempfile.TemporaryDirectory() as d:
            window = fc.analyse_capture(write_capture(d, events, rows))["free_windows"][0]
            self.assertEqual(window["free_class"], "comm")
            self.assertEqual(window["class_confidence"], "medium")

    def test_h2d(self):
        events = base_meta() + [
            step(0, 0, 10000), computing(0, 1000), computing(2000, 100), free(1000, 1000),
            hw_task("op_a", 0, 1000), hw_task("op_b", 2000, 100),
            ev("acl_memcpy_host_to_device", 1000, 1000, CANN, tid=216),
            launch("op_b", 1990),
        ]
        rows = [kernel_row("op_a", 0, 1000), kernel_row("op_b", 2000, 100)]
        with tempfile.TemporaryDirectory() as d:
            window = fc.analyse_capture(write_capture(d, events, rows))["free_windows"][0]
            self.assertEqual(window["free_class"], "h2d")
            self.assertEqual(window["class_confidence"], "high")

    def test_dispatch_late_launch(self):
        events = base_meta() + [
            step(0, 0, 10000), computing(0, 1000), computing(2000, 100), free(1000, 1000),
            hw_task("op_a", 0, 1000), hw_task("op_b", 2000, 100),
            launch("op_b", 1990),
        ]
        rows = [kernel_row("op_a", 0, 1000), kernel_row("op_b", 2000, 100)]
        with tempfile.TemporaryDirectory() as d:
            window = fc.analyse_capture(write_capture(d, events, rows))["free_windows"][0]
            self.assertEqual(window["free_class"], "dispatch")
            self.assertEqual(window["class_confidence"], "high")

    def test_dispatch_graph_replay(self):
        events = base_meta() + [
            step(0, 0, 10000), computing(0, 1000), computing(2000, 100), free(1000, 1000),
            hw_task("op_a", 0, 1000), hw_task("op_b", 2000, 100),
            python_event("graph_task_update_begin", 1000, 1000),
        ]
        rows = [kernel_row("op_a", 0, 1000), kernel_row("op_b", 2000, 100)]
        with tempfile.TemporaryDirectory() as d:
            window = fc.analyse_capture(write_capture(d, events, rows))["free_windows"][0]
            self.assertEqual(window["free_class"], "dispatch")
            self.assertEqual(window["class_confidence"], "medium")

    def test_aicpu_after_pre_enqueued_launch(self):
        events = base_meta() + [
            step(0, 0, 10000), computing(0, 1000), computing(2000, 100), free(1000, 1000),
            hw_task("op_a", 0, 1000), hw_task("op_b", 2000, 100),
            hw_task("aicpu_op", 1000, 1000, task_type="AI_CPU"),
            launch("op_b", 500),
        ]
        rows = [kernel_row("op_a", 0, 1000), kernel_row("op_b", 2000, 100)]
        with tempfile.TemporaryDirectory() as d:
            window = fc.analyse_capture(write_capture(d, events, rows))["free_windows"][0]
            self.assertEqual(window["free_class"], "aicpu")
            self.assertIn("trace_view.json:Task Type=AI_CPU", window["class_evidence"])

    def test_d2h_device_memcpy_not_h2d(self):
        events = base_meta() + [
            step(0, 0, 10000), computing(0, 1000), computing(2000, 100), free(1000, 1000),
            hw_task("op_a", 0, 1000), hw_task("op_b", 2000, 100),
            hw_task("memcpy_d2h", 1000, 1000, task_type="PCIE_DMA_SQE"),
            launch("op_b", 500),
        ]
        rows = [kernel_row("op_a", 0, 1000), kernel_row("op_b", 2000, 100)]
        with tempfile.TemporaryDirectory() as d:
            window = fc.analyse_capture(write_capture(d, events, rows))["free_windows"][0]
            self.assertNotEqual(window["free_class"], "h2d")

    def test_unknown_direction_pcie_keeps_uncertainty(self):
        events = base_meta() + [
            step(0, 0, 10000), computing(0, 1000), computing(2000, 100), free(1000, 1000),
            hw_task("op_a", 0, 1000), hw_task("op_b", 2000, 100),
            ev("memcpy_unknown", 1000, 1000, HW, tid=1,
               args={"Task Type": "PCIE_DMA_SQE", "Physic Stream Id": 1, "link type": "PCIE"}),
            launch("op_b", 500),
        ]
        rows = [kernel_row("op_a", 0, 1000), kernel_row("op_b", 2000, 100)]
        with tempfile.TemporaryDirectory() as d:
            env = fc.analyse_capture(write_capture(d, events, rows))
            window = env["free_windows"][0]
            self.assertEqual(window["free_class"], "h2d")
            self.assertTrue(any("方向未知" in item
                                for item in env["data_quality"]["degraded"]))

    def test_overall_confidence_capped_by_window(self):
        events = base_meta() + [
            step(0, 0, 10000), computing(0, 1000), free(1000, 1000),
        ]
        with tempfile.TemporaryDirectory() as d:
            env = fc.analyse_capture(write_capture(d, events))
            self.assertTrue(any(window["class_confidence"] == "low"
                                for window in env["free_windows"]))
            self.assertEqual(env["data_quality"]["confidence"], "low")

    def test_else_host_busy(self):
        events = base_meta() + [
            step(0, 0, 10000), computing(0, 1000), free(1000, 1000),
            hw_task("op_a", 0, 1000),
            python_event("aten::add", 1000, 600),
        ]
        rows = [kernel_row("op_a", 0, 1000)]
        with tempfile.TemporaryDirectory() as d:
            window = fc.analyse_capture(write_capture(d, events, rows))["free_windows"][0]
            self.assertEqual(window["free_class"], "else")
            self.assertEqual(window["else_reason"], "host_busy")

    def test_else_sync_wait(self):
        events = base_meta() + [
            step(0, 0, 10000), computing(0, 1000), free(1000, 1000),
            hw_task("op_a", 0, 1000),
            hw_task("EVENT_WAIT", 1000, 1000, task_type="EVENT_WAIT"),
        ]
        rows = [kernel_row("op_a", 0, 1000)]
        with tempfile.TemporaryDirectory() as d:
            window = fc.analyse_capture(write_capture(d, events, rows))["free_windows"][0]
            self.assertEqual(window["free_class"], "else")
            self.assertEqual(window["else_reason"], "sync_wait")

    def test_else_scheduler_gap(self):
        events = base_meta() + [
            step(0, 0, 10000), computing(0, 1000), computing(2000, 100), free(1000, 1000),
            hw_task("op_a", 0, 1000), hw_task("op_b", 2000, 100),
            launch("op_b", 500),
        ]
        rows = [kernel_row("op_a", 0, 1000), kernel_row("op_b", 2000, 100)]
        with tempfile.TemporaryDirectory() as d:
            window = fc.analyse_capture(write_capture(d, events, rows))["free_windows"][0]
            self.assertEqual(window["free_class"], "else")
            self.assertEqual(window["else_reason"], "scheduler_gap")

    def test_else_blank(self):
        events = base_meta() + [
            step(0, 0, 10000), computing(0, 1000), free(1000, 1000),
            hw_task("op_a", 0, 1000),
        ]
        rows = [kernel_row("op_a", 0, 1000)]
        with tempfile.TemporaryDirectory() as d:
            window = fc.analyse_capture(write_capture(d, events, rows))["free_windows"][0]
            self.assertEqual(window["free_class"], "else")
            self.assertEqual(window["else_reason"], "blank_idle")
            self.assertEqual(window["class_confidence"], "low")

    def test_priority_comm_h2d_dispatch_aicpu(self):
        events = base_meta() + [
            step(0, 0, 10000),
            computing(0, 1000), computing(2000, 100), computing(4000, 100),
            computing(6000, 100),
            free(1000, 1000), free(3000, 1000), free(5000, 1000),
            hw_task("op_a", 0, 1000), hw_task("op_b", 2000, 100),
            hw_task("op_c", 4000, 100), hw_task("op_d", 6000, 100),
            ev("Notify_Wait", 1200, 800, COMM, tid=1, args={"src rank": 0, "dst rank": 1}),
            ev("acl_memcpy_host_to_device", 3000, 1000, CANN, tid=216),
            launch("op_c", 3990),
            hw_task("aicpu_op", 5000, 1000, task_type="AI_CPU"),
            launch("op_d", 5990),
        ]
        rows = [kernel_row("op_a", 0, 1000), kernel_row("op_b", 2000, 100),
                kernel_row("op_c", 4000, 100), kernel_row("op_d", 6000, 100)]
        with tempfile.TemporaryDirectory() as d:
            env = fc.analyse_capture(write_capture(d, events, rows))
            classes = [window["free_class"] for window in env["free_windows"]]
            self.assertEqual(classes, ["comm", "h2d", "dispatch"])

    def test_sum_pareto_and_status(self):
        events = base_meta() + [
            step(0, 0, 10000),
            computing(0, 1000), computing(2000, 100),
            free(1000, 1000), free(3000, 1000),
            hw_task("op_a", 0, 1000), hw_task("op_b", 2000, 100),
            launch("op_b", 1990),
        ]
        rows = [kernel_row("op_a", 0, 1000), kernel_row("op_b", 2000, 100)]
        with tempfile.TemporaryDirectory() as d:
            env = fc.analyse_capture(write_capture(d, events, rows))
            self.assertTrue(env["classification"]["sum_check"]["ok"])
            self.assertAlmostEqual(env["classification"]["sum_check"]["delta_us"], 0.0)
            self.assertAlmostEqual(
                sum(entry["pct"] for entry in env["classification"]["classes"]), 100.0, places=1)
            self.assertAlmostEqual(env["classification"]["pareto"][-1]["cum_pct"], 100.0, places=1)

    def test_unknown_warning(self):
        events = base_meta() + [
            step(0, 0, 10000), computing(0, 1000), free(1000, 1000),
            hw_task("op_a", 0, 1000),
            python_event("aten::add", 1000, 200),
        ]
        rows = [kernel_row("op_a", 0, 1000)]
        with tempfile.TemporaryDirectory() as d:
            env = fc.analyse_capture(write_capture(d, events, rows), unknown_warn_pct=5.0)
            window = env["free_windows"][0]
            self.assertEqual(window["else_reason"], "unknown")
            self.assertTrue(env["classification"]["unknown"]["warn"])
            self.assertTrue(any(item["metric"] == "else_unknown_pct" for item in env["findings"]))

    def test_external_windows_preserve_ids(self):
        events = base_meta() + [
            step(0, 0, 10000), computing(0, 1000), computing(2000, 100),
            hw_task("op_a", 0, 1000), hw_task("op_b", 2000, 100),
            launch("op_b", 1990),
        ]
        rows = [kernel_row("op_a", 0, 1000), kernel_row("op_b", 2000, 100)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            path = windows_json(Path(d) / "fw.json", [window_item("custom-1", 1000, 2000)])
            env = fc.analyse_capture(out, free_windows_json=str(path))
            self.assertTrue(env["data_quality"]["windows_from_external"])
            self.assertEqual(env["free_windows"][0]["id"], "custom-1")
            self.assertEqual(env["free_windows"][0]["free_class"], "dispatch")

    def test_no_computing_data_degrades(self):
        events = base_meta() + [step(0, 0, 10000), free(1000, 1000)]
        with tempfile.TemporaryDirectory() as d:
            env = fc.analyse_capture(write_capture(d, events))
            self.assertEqual(len(env["free_windows"]), 1)
            self.assertTrue(any("Computing" in item for item in env["data_quality"]["degraded"]))
            self.assertTrue(env["classification"]["sum_check"]["ok"])
            self.assertEqual(env["data_quality"]["confidence"], "low")

    def test_cli_deterministic_and_html(self):
        events = base_meta() + [
            step(0, 0, 10000), computing(0, 1000), computing(2000, 100),
            free(1000, 1000),
            hw_task("op_a", 0, 1000), hw_task("op_b", 2000, 100),
            launch("op_b", 1990),
        ]
        rows = [kernel_row("op_a", 0, 1000), kernel_row("op_b", 2000, 100)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            first, second, html = Path(d) / "a.json", Path(d) / "b.json", Path(d) / "a.html"
            for index, target in enumerate((first, second)):
                command = [sys.executable, str(SCRIPT), str(out), "--json", str(target)]
                if index == 0:
                    command += ["--out-html", str(html)]
                proc = subprocess.run(command, capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn("Free 窗口五类归类", proc.stdout)
            self.assertEqual(json.loads(first.read_text(encoding="utf-8")),
                             json.loads(second.read_text(encoding="utf-8")))
            self.assertIn("<html", html.read_text(encoding="utf-8"))

    def test_parse_ns_precision(self):
        self.assertEqual(fc.parse_ns("1790064745194264.5"), 1790064745194264500)

    def test_d2h_is_not_h2d(self):
        events = base_meta() + [
            step(0, 0, 10000), computing(0, 1000), computing(2000, 100), free(1000, 1000),
            hw_task("op_a", 0, 1000), hw_task("op_b", 2000, 100),
            ev("acl_memcpy_device_to_host", 1000, 1000, CANN, tid=216),
            launch("op_b", 500),
        ]
        rows = [kernel_row("op_a", 0, 1000), kernel_row("op_b", 2000, 100)]
        with tempfile.TemporaryDirectory() as d:
            window = fc.analyse_capture(write_capture(d, events, rows))["free_windows"][0]
            self.assertEqual(window["free_class"], "else")
            self.assertEqual(window["else_reason"], "scheduler_gap")

    def test_comm_coverage_without_release_is_not_comm(self):
        events = base_meta() + [
            step(0, 0, 10000), computing(0, 1000), computing(2000, 100), free(1000, 1000),
            hw_task("op_a", 0, 1000), hw_task("op_b", 2000, 100),
            ev("Notify_Wait", 500, 2500, COMM, tid=1, args={"src rank": 0, "dst rank": 1}),
            launch("op_b", 500),
        ]
        rows = [kernel_row("op_a", 0, 1000), kernel_row("op_b", 2000, 100)]
        with tempfile.TemporaryDirectory() as d:
            window = fc.analyse_capture(write_capture(d, events, rows))["free_windows"][0]
            self.assertEqual(window["free_class"], "else")
            self.assertNotEqual(window["free_class"], "comm")

    def test_launch_far_after_window_is_not_dispatch(self):
        events = base_meta() + [
            step(0, 0, 10000), computing(0, 1000), computing(4000, 100), free(1000, 1000),
            hw_task("op_a", 0, 1000), hw_task("op_d", 4000, 100),
            launch("op_d", 3500),
        ]
        rows = [kernel_row("op_a", 0, 1000), kernel_row("op_d", 4000, 100)]
        with tempfile.TemporaryDirectory() as d:
            window = fc.analyse_capture(write_capture(d, events, rows))["free_windows"][0]
            self.assertNotEqual(window["free_class"], "dispatch")
            self.assertEqual(window["free_class"], "else")

    def test_db_overlap_sources(self):
        events = base_meta() + [
            step(0, 0, 10000),
            hw_task("op_b", 2000, 100),
        ]
        rows = [kernel_row("op_b", 2000, 100)]
        db_rows = [(3, 1000, 2000), (0, 2000, 2100), (1, 2500, 2600)]
        with tempfile.TemporaryDirectory() as d:
            env = fc.analyse_capture(write_capture(d, events, rows, db_rows))
            self.assertIn("OVERLAP_ANALYSIS(FREE)", env["data_quality"]["window_source"])
            self.assertIn("OVERLAP_ANALYSIS(COMPUTE)", env["data_quality"]["computing_source"])
            self.assertIn("OVERLAP_ANALYSIS(COMMUNICATION)", env["data_quality"]["comm_source"])

    def test_invalid_external_windows_falls_back(self):
        events = base_meta() + [
            step(0, 0, 10000), computing(0, 1000), computing(2000, 100),
            hw_task("op_a", 0, 1000), hw_task("op_b", 2000, 100),
            launch("op_b", 1990),
        ]
        rows = [kernel_row("op_a", 0, 1000), kernel_row("op_b", 2000, 100)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            env = fc.analyse_capture(out, free_windows_json=str(Path(d) / "missing.json"))
            self.assertFalse(env["data_quality"]["windows_from_external"])
            self.assertTrue(any("--free-windows-json" in item for item in env["data_quality"]["degraded"]))

    def test_empty_capture_has_clean_sum_check(self):
        with tempfile.TemporaryDirectory() as d:
            env = fc.analyse_capture(write_capture(d, []))
            self.assertEqual(env["free_windows"], [])
            self.assertTrue(env["classification"]["sum_check"]["ok"])
            self.assertEqual(env["data_quality"]["confidence"], "low")
            self.assertTrue(any(item["severity"] == "high" for item in env["findings"]))

    def test_stream_filter_applies_to_device_signals(self):
        events = base_meta() + [
            step(0, 0, 10000), computing(0, 1000), computing(2000, 100),
            hw_task("op_a", 0, 1000), hw_task("op_b", 2000, 100),
            hw_task("aicpu_op", 1000, 1000, task_type="AI_CPU", stream=1),
            launch("op_b", 500),
        ]
        rows = [kernel_row("op_a", 0, 1000), kernel_row("op_b", 2000, 100)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            path = windows_json(Path(d) / "fw.json", [window_item("w1", 1000, 2000)])
            window = fc.analyse_capture(out, free_windows_json=str(path), stream=1)["free_windows"][0]
            self.assertEqual(window["free_class"], "aicpu")
            window = fc.analyse_capture(out, free_windows_json=str(path), stream=2)["free_windows"][0]
            self.assertEqual(window["free_class"], "else")


class SkillIntegrityTests(unittest.TestCase):
    def test_frontmatter_references_and_evals(self):
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        frontmatter = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        self.assertIsNotNone(frontmatter, "SKILL.md 缺少 frontmatter")
        self.assertIn("name: %s" % SKILL.name, frontmatter.group(1))
        self.assertTrue((SKILL / "references/free-taxonomy.md").is_file())
        self.assertTrue((SKILL / "assets/report.css").is_file())
        evals = json.loads((SKILL / "evals/eval_queries.json").read_text(encoding="utf-8"))
        queries = evals["queries"]
        self.assertGreaterEqual(len(queries), 10)
        self.assertGreaterEqual(sum(1 for query in queries if query["should_trigger"]), 6)
        self.assertGreaterEqual(sum(1 for query in queries if not query["should_trigger"]), 4)


if __name__ == "__main__":
    unittest.main()
