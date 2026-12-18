"""kptools-ascend-profiling-free-next-op 的契约测试（合成 trace/db/csv）。"""

import csv
import importlib.util
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/domains/profiling-observability/ascend-free-window/kptools-ascend-profiling-free-next-op"
SCRIPT = SKILL / "scripts/free_next_op.py"

SPEC = importlib.util.spec_from_file_location("free_next_op_mod", SCRIPT)
fn = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fn)

HW = 100
OA = 300


def ev(name, ts, dur, pid, tid=1, args=None, cat=None):
    item = {"ph": "X", "name": name, "ts": str(ts), "dur": str(dur), "pid": pid, "tid": tid}
    if cat is not None:
        item["cat"] = cat
    if args is not None:
        item["args"] = args
    return item


def meta(pid, name):
    return {"ph": "M", "name": "process_name", "pid": pid, "args": {"name": name}}


def hw_task(name, ts, dur, stream, task_type="AI_CORE", conn=None):
    args = {"Task Type": task_type, "Physic Stream Id": stream}
    if conn is not None:
        args["connection_id"] = conn
    return ev(name, ts, dur, HW, tid=stream, args=args)


def free(ts, dur):
    return ev("Free", ts, dur, OA, tid=0)


def computing(ts, dur):
    return ev("Computing", ts, dur, OA, tid=0)


def step(index, ts, dur):
    return ev("ProfilerStep#%d" % index, ts, dur, 1, tid=1, cat="cpu_op")


def kernel_row(name, start_us, dur_us, stream, step_id=0, op_type="Add"):
    return {"Step Id": step_id, "Stream ID": stream, "Name": name, "Type": op_type,
            "Start Time(us)": "%.3f" % start_us, "Duration(us)": "%.3f" % dur_us,
            "Task ID": "0"}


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
                        [(0, "COMPUTE"), (1, "COMMUNICATION"), (3, "FREE")])
        con.execute("CREATE TABLE OVERLAP_ANALYSIS(id INTEGER, deviceId INTEGER, "
                    "startNs INTEGER, endNs INTEGER, type INTEGER)")
        for index, (otype, start_us, end_us) in enumerate(db_rows):
            con.execute("INSERT INTO OVERLAP_ANALYSIS VALUES(?,0,?,?,?)",
                        (index, int(round(start_us * 1000)), int(round(end_us * 1000)), otype))
        con.commit()
        con.close()
    return out


def windows_json(path, windows):
    Path(path).write_text(json.dumps({"skill": "kptools-ascend-profiling-free-windows",
                                      "schema_version": 1,
                                      "free_windows": windows}, ensure_ascii=False), encoding="utf-8")
    return path


def window_item(name, start_us, end_us, step_id=0):
    return {"id": name, "step": step_id, "start_us": start_us, "end_us": end_us,
            "duration_us": end_us - start_us, "stream": None, "device_wide": True,
            "evidence": ["synthetic:trace"]}


class NextOpTests(unittest.TestCase):
    def test_next_op_skips_non_computing_and_counts_gap(self):
        events = [
            meta(1, "Python"), meta(HW, "Ascend Hardware"), meta(OA, "Overlap Analysis"),
            step(0, 0, 10000),
            computing(0, 1000), computing(3500, 100),
            free(1000, 2000),
            hw_task("op_a", 0, 1000, 1),
            hw_task("memcpy_async", 1500, 100, 1, task_type="SDMA_SQE"),
            hw_task("op_b", 3500, 100, 1),
        ]
        rows = [kernel_row("op_a", 0, 1000, 1), kernel_row("memcpy_async", 1500, 100, 1),
                kernel_row("op_b", 3500, 100, 1)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            env = fn.analyse_capture(out)
            self.assertEqual(len(env["free_windows"]), 1)
            win = env["free_windows"][0]
            self.assertEqual(win["next_op"]["name"], "op_b")
            self.assertEqual(win["next_gap_ns"], 500000)
            self.assertEqual(win["next_gap_us"], 500.0)
            self.assertNotEqual(win["next_op"]["name"], "memcpy_async")
            self.assertEqual(win["next_confidence"], "high")

    def test_dependency_unique_connection_resolves_to_computing(self):
        events = [
            meta(1, "Python"), meta(HW, "Ascend Hardware"), meta(OA, "Overlap Analysis"),
            step(0, 0, 10000),
            computing(0, 1000), computing(5000, 1000),
            free(1000, 4000),
            hw_task("op_x", 0, 1000, 8),
            hw_task("EVENT_RECORD", 1000, 0.1, 8, task_type="EVENT_RECORD", conn=99),
            hw_task("EVENT_WAIT", 4000, 1000, 7, task_type="EVENT_WAIT", conn=99),
            hw_task("op_y", 5000, 1000, 7),
        ]
        rows = [kernel_row("op_x", 0, 1000, 8), kernel_row("op_y", 5000, 1000, 7)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            env = fn.analyse_capture(out)
            win = env["free_windows"][0]
            self.assertEqual(win["next_op"]["name"], "op_y")
            self.assertEqual(win["dependency"]["type"], "computing_wait")
            self.assertEqual(win["dependency"]["confidence"], "high")
            self.assertEqual(win["dep_source_op"]["name"], "op_x")
            self.assertEqual(win["dependency"]["source_op_id"], win["dep_source_op"]["id"])

    def test_ambiguous_connection_is_unknown_and_leaks_no_sync_operator(self):
        events = [
            meta(1, "Python"), meta(HW, "Ascend Hardware"), meta(OA, "Overlap Analysis"),
            step(0, 0, 10000),
            computing(0, 1000), computing(5000, 1000),
            free(1000, 4000),
            hw_task("op_x", 0, 1000, 8),
            hw_task("EVENT_RECORD", 1000, 0.1, 8, task_type="EVENT_RECORD", conn=99),
            hw_task("NOP", 2000, 0.1, 8, task_type="NOP", conn=99),
            hw_task("EVENT_WAIT", 4000, 1000, 7, task_type="EVENT_WAIT", conn=99),
            hw_task("op_y", 5000, 1000, 7),
        ]
        rows = [kernel_row("op_x", 0, 1000, 8), kernel_row("op_y", 5000, 1000, 7)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            win = fn.analyse_capture(out)["free_windows"][0]
            self.assertEqual(win["dependency"]["type"], "unknown")
            self.assertEqual(win["dependency"]["reason"], "ambiguous_connection_id")
            self.assertEqual(win["dependency"]["confidence"], "low")
            self.assertIsNone(win["dep_source_op"])
            payload = json.dumps(win["dependency"], ensure_ascii=False)
            self.assertNotIn("EVENT", payload)
            self.assertNotIn("NOTIFY", payload)

    def test_no_dependency_signal(self):
        events = [
            meta(1, "Python"), meta(HW, "Ascend Hardware"), meta(OA, "Overlap Analysis"),
            step(0, 0, 10000),
            computing(0, 1000), computing(5000, 1000),
            free(1000, 4000),
            hw_task("op_x", 0, 1000, 8),
            hw_task("NOP", 4990, 9, 7, task_type="NOP"),
            hw_task("op_y", 5000, 1000, 7),
        ]
        rows = [kernel_row("op_x", 0, 1000, 8), kernel_row("op_y", 5000, 1000, 7)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            win = fn.analyse_capture(out)["free_windows"][0]
            self.assertEqual(win["dependency"]["type"], "none")
            self.assertEqual(win["dependency"]["reason"], "no_dependency_signal")
            self.assertIsNone(win["dep_source_op"])

    def test_no_next_op_at_tail(self):
        events = [
            meta(1, "Python"), meta(HW, "Ascend Hardware"), meta(OA, "Overlap Analysis"),
            step(0, 0, 10000),
            computing(0, 1000), free(1000, 2000),
            hw_task("op_a", 0, 1000, 1),
        ]
        rows = [kernel_row("op_a", 0, 1000, 1)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            win = fn.analyse_capture(out)["free_windows"][0]
            self.assertIsNone(win["next_op"])
            self.assertEqual(win["next_reason"], "no_computing_after_window")
            self.assertEqual(win["next_confidence"], "low")
            self.assertEqual(win["dependency"]["reason"], "next_op_missing")

    def test_cross_step_relation(self):
        events = [
            meta(1, "Python"), meta(HW, "Ascend Hardware"), meta(OA, "Overlap Analysis"),
            step(0, 0, 1000), step(1, 2000, 2000),
            computing(0, 900), computing(2000, 100),
            free(900, 100),
            hw_task("op_a", 0, 900, 1),
            hw_task("op_b", 2000, 100, 1),
        ]
        rows = [kernel_row("op_a", 0, 900, 1, 0), kernel_row("op_b", 2000, 100, 1, 1)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            win = fn.analyse_capture(out)["free_windows"][0]
            self.assertEqual(win["next_op"]["name"], "op_b")
            self.assertEqual(win["next_relation"], "cross_step")

    def test_external_windows_json_preserves_ids(self):
        events = [
            meta(1, "Python"), meta(HW, "Ascend Hardware"), meta(OA, "Overlap Analysis"),
            step(0, 0, 10000),
            computing(0, 1000), computing(2000, 1000),
            free(1000, 1000),
            hw_task("op_a", 0, 1000, 1), hw_task("op_b", 2000, 1000, 1),
        ]
        rows = [kernel_row("op_a", 0, 1000, 1), kernel_row("op_b", 2000, 1000, 1)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            path = windows_json(Path(d) / "fw.json", [window_item("custom-1", 1000, 2000)])
            env = fn.analyse_capture(out, free_windows_json=str(path))
            self.assertTrue(env["data_quality"]["windows_from_external"])
            self.assertEqual(env["free_windows"][0]["id"], "custom-1")
            self.assertEqual(env["free_windows"][0]["next_op"]["name"], "op_b")

    def test_invalid_external_windows_falls_back(self):
        events = [
            meta(1, "Python"), meta(HW, "Ascend Hardware"), meta(OA, "Overlap Analysis"),
            step(0, 0, 10000),
            computing(0, 1000), computing(2000, 1000),
            free(1000, 1000),
            hw_task("op_a", 0, 1000, 1), hw_task("op_b", 2000, 1000, 1),
        ]
        rows = [kernel_row("op_a", 0, 1000, 1), kernel_row("op_b", 2000, 1000, 1)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            env = fn.analyse_capture(out, free_windows_json=str(Path(d) / "missing.json"))
            self.assertFalse(env["data_quality"]["windows_from_external"])
            self.assertTrue(any("--free-windows-json" in item for item in env["data_quality"]["degraded"]))
            self.assertEqual(env["free_windows"][0]["next_op"]["name"], "op_b")

    def test_task_type_fallback_without_overlap_analysis(self):
        events = [
            meta(1, "Python"), meta(HW, "Ascend Hardware"),
            step(0, 0, 10000),
            hw_task("op_a", 0, 1000, 1),
            hw_task("op_b", 3000, 1000, 1),
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            env = fn.analyse_capture(out)
            self.assertEqual(env["data_quality"]["computing_source"], "trace_view.json:Task Type")
            self.assertEqual(env["free_windows"][0]["next_op"]["name"], "op_b")
            self.assertEqual(env["data_quality"]["confidence"], "low")

    def test_no_computing_data_still_reports(self):
        events = [
            meta(1, "Python"), meta(OA, "Overlap Analysis"),
            step(0, 0, 10000),
            free(1000, 2000),
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            env = fn.analyse_capture(out)
            self.assertEqual(len(env["free_windows"]), 1)
            self.assertIsNone(env["free_windows"][0]["next_op"])
            self.assertTrue(any("Computing" in item for item in env["data_quality"]["degraded"]))
            self.assertEqual(env["data_quality"]["confidence"], "low")

    def test_db_overlap_sources(self):
        events = [
            meta(1, "Python"), meta(HW, "Ascend Hardware"),
            step(0, 0, 10000),
            hw_task("op_b", 2000, 1000, 1),
        ]
        rows = [kernel_row("op_b", 2000, 1000, 1)]
        db_rows = [(3, 1000, 2000), (0, 2000, 3000)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows, db_rows)
            env = fn.analyse_capture(out)
            self.assertIn("OVERLAP_ANALYSIS(FREE)", env["data_quality"]["window_source"])
            self.assertIn("OVERLAP_ANALYSIS(COMPUTE)", env["data_quality"]["computing_source"])
            self.assertEqual(env["free_windows"][0]["next_op"]["name"], "op_b")

    def test_stream_filter_selects_only_that_stream(self):
        events = [
            meta(1, "Python"), meta(HW, "Ascend Hardware"), meta(OA, "Overlap Analysis"),
            step(0, 0, 10000),
            computing(0, 1000), computing(2000, 1000), computing(4000, 1000),
            free(1000, 5000),
            hw_task("op_a", 0, 1000, 1),
            hw_task("op_b", 2000, 1000, 2),
            hw_task("op_c", 4000, 1000, 1),
        ]
        rows = [kernel_row("op_a", 0, 1000, 1), kernel_row("op_b", 2000, 1000, 2),
                kernel_row("op_c", 4000, 1000, 1)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            path = windows_json(Path(d) / "fw.json", [window_item("w1", 1000, 1500)])
            env = fn.analyse_capture(out, free_windows_json=str(path))
            self.assertEqual(env["free_windows"][0]["next_op"]["name"], "op_b")
            env = fn.analyse_capture(out, free_windows_json=str(path), stream=1)
            self.assertEqual(env["free_windows"][0]["next_op"]["name"], "op_c")
            self.assertEqual(env["free_windows"][0]["next_gap_us"], 2500.0)

    def test_cli_is_deterministic(self):
        events = [
            meta(1, "Python"), meta(HW, "Ascend Hardware"), meta(OA, "Overlap Analysis"),
            step(0, 0, 10000),
            computing(0, 1000), computing(2000, 1000),
            free(1000, 1000),
            hw_task("op_a", 0, 1000, 1), hw_task("op_b", 2000, 1000, 1),
        ]
        rows = [kernel_row("op_a", 0, 1000, 1), kernel_row("op_b", 2000, 1000, 1)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            first, second = Path(d) / "a.json", Path(d) / "b.json"
            html = Path(d) / "a.html"
            for index, target in enumerate((first, second)):
                command = [sys.executable, str(SCRIPT), str(out), "--json", str(target)]
                if index == 0:
                    command += ["--out-html", str(html)]
                proc = subprocess.run(command, capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn("Free 后序 Computing 算子", proc.stdout)
            self.assertIn("<html", html.read_text(encoding="utf-8"))
            left = json.loads(first.read_text(encoding="utf-8"))
            right = json.loads(second.read_text(encoding="utf-8"))
            self.assertEqual(left, right)
            self.assertEqual(left["skill"], "kptools-ascend-profiling-free-next-op")
            self.assertEqual(left["schema_version"], 1)

    def test_parse_ns_keeps_sub_microsecond_precision(self):
        self.assertEqual(fn.parse_ns("1790064745194264.5"), 1790064745194264500)
        self.assertEqual(fn.parse_ns("1790064745194264.815\t"), 1790064745194264815)


    def test_empty_external_windows_preserved(self):
        events = [meta(1, "Python"), meta(HW, "Ascend Hardware"), meta(OA, "Overlap Analysis"),
                  step(0, 0, 10000), computing(0, 1000), free(1000, 2000)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = windows_json(Path(d) / "fw.json", [])
            env = fn.analyse_capture(out, jp)
            self.assertEqual(env["free_windows"], [])
            self.assertEqual(env["data_quality"]["window_source"],
                             "external:free_windows_json(empty)")

    def test_step_complement_keeps_both_sides(self):
        events = [meta(1, "Python"), meta(HW, "Ascend Hardware"), step(0, 0, 100),
                  hw_task("op_a", 30, 30, 1)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            env = fn.analyse_capture(out)
            self.assertEqual([(w["start_ns"], w["end_ns"]) for w in env["free_windows"]],
                             [(0, 30000), (60000, 100000)])

    def test_rank_searches_all_sources(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            out0 = write_capture(root / "r0", [
                meta(1, "Python"), meta(HW, "Ascend Hardware"), step(0, 0, 10000)])
            (out0.parent / "profiler_info_0.json").write_text(
                json.dumps({"rank_id": 0}), encoding="utf-8")
            out1 = root / "r1" / "ASCEND_PROFILER_OUTPUT"
            out1.mkdir(parents=True)
            (out1 / "kernel_details.csv").write_text(
                "Step Id,Stream ID,Name,Type,Start Time(us),Duration(us),Task ID\n"
                "0,1,op_a,Add,1000,10,1\n", encoding="utf-8")
            (out1.parent / "profiler_info_1.json").write_text(
                json.dumps({"rank_id": 1}), encoding="utf-8")
            output_dir, _trace = fn.locate_capture(root, rank=1)
            self.assertEqual(output_dir, out1.resolve())
            with self.assertRaises(FileNotFoundError):
                fn.locate_capture(root, rank=2)


class SkillIntegrityTests(unittest.TestCase):
    def test_frontmatter_references_and_evals(self):
        import re

        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        frontmatter = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        self.assertIsNotNone(frontmatter, "SKILL.md 缺少 frontmatter")
        self.assertIn("name: %s" % SKILL.name, frontmatter.group(1))
        self.assertTrue((SKILL / "references/next-op-rules.md").is_file())
        self.assertTrue((SKILL / "assets/report.css").is_file())
        evals = json.loads((SKILL / "evals/eval_queries.json").read_text(encoding="utf-8"))
        queries = evals["queries"]
        self.assertGreaterEqual(len(queries), 10)
        self.assertGreaterEqual(sum(1 for q in queries if q["should_trigger"]), 6)
        self.assertGreaterEqual(sum(1 for q in queries if not q["should_trigger"]), 4)


if __name__ == "__main__":
    unittest.main()
