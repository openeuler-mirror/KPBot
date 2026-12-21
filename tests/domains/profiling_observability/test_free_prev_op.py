"""kptools-ascend-profiling-free-prev-op 的契约测试（合成 trace/csv/db/json）。"""

import csv
import importlib.util
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SKILL = ROOT / "skills/domains/profiling-observability/ascend-free-window/kptools-ascend-profiling-free-prev-op"
SCRIPT = SKILL / "scripts/prev_op.py"

SPEC = importlib.util.spec_from_file_location("prev_op_mod", SCRIPT)
po = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(po)


def ev(name, ts_us, dur_us, pid, tid=1, args=None, cat=None):
    item = {"ph": "X", "name": name, "ts": str(ts_us), "dur": str(dur_us), "pid": pid, "tid": tid}
    if cat is not None:
        item["cat"] = cat
    if args is not None:
        item["args"] = args
    return item


def meta(pid, name):
    return {"ph": "M", "name": "process_name", "pid": pid, "args": {"name": name}}


def dev(name, ts_us, dur_us, task_type, stream=1, pid=100, task_id=1):
    return ev(name, ts_us, dur_us, pid, tid=stream,
              args={"Task Type": task_type, "Physic Stream Id": stream, "Task Id": task_id})


def step(index, ts_us, dur_us):
    return ev("ProfilerStep#%d" % index, ts_us, dur_us, 1, tid=1, cat="cpu_op")


def free_event(ts_us, dur_us, pid=300):
    return ev("Free", ts_us, dur_us, pid, tid=0)


def write_capture(root, events, kernel_rows=None, make_db=False, write_trace=True,
                  task_rows=None, task_db_rows=None):
    out = Path(root) / "ASCEND_PROFILER_OUTPUT"
    out.mkdir(parents=True, exist_ok=True)
    if write_trace:
        (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
    if kernel_rows is not None:
        fields = ["Step Id", "Device_id", "Task ID", "Stream ID", "Name", "Type",
                  "Accelerator Core", "Start Time(us)", "Duration(us)",
                  "Input Shapes", "Input Data Types", "Output Shapes", "Output Data Types"]
        with open(out / "kernel_details.csv", "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields, restval="")
            writer.writeheader()
            writer.writerows(kernel_rows)
    if task_rows is not None:
        fields = ["Device_id", "kernel_name", "kernel_type", "stream_id", "task_id",
                  "task_time(us)", "task_start(us)", "task_stop(us)"]
        with open(out / "task_time.csv", "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields, restval="")
            writer.writeheader()
            writer.writerows(task_rows)
    if task_db_rows is not None:
        con = sqlite3.connect(str(out / "ascend_pytorch_profiler_0.db"))
        con.execute("CREATE TABLE IF NOT EXISTS TASK(startNs INTEGER, endNs INTEGER, deviceId INTEGER, "
                    "connectionId INTEGER, globalTaskId INTEGER, globalPid INTEGER, taskType INTEGER, "
                    "contextId INTEGER, streamId INTEGER, taskId INTEGER, modelId INTEGER)")
        for row in task_db_rows:
            con.execute("INSERT INTO TASK VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (row["startNs"], row["endNs"], 0, row["connectionId"], 0, 0, 0, 0,
                         row["streamId"], row["taskId"], 0))
        con.commit()
        con.close()
    if make_db:
        con = sqlite3.connect(str(out / "ascend_pytorch_profiler_0.db"))
        con.execute("CREATE TABLE STEP_TIME(id INTEGER, startNs INTEGER, endNs INTEGER)")
        con.execute("CREATE TABLE ENUM_OVERLAP_ANALYSIS_TYPE(id INTEGER, name TEXT)")
        con.execute("INSERT INTO ENUM_OVERLAP_ANALYSIS_TYPE VALUES(3, 'FREE')")
        con.execute("CREATE TABLE OVERLAP_ANALYSIS(id INTEGER, deviceId INTEGER, "
                    "startNs INTEGER, endNs INTEGER, type INTEGER)")
        con.execute("INSERT INTO STEP_TIME VALUES(0, 0, 10000000)")
        for index, (start_us, end_us) in enumerate([(3000, 3500), (4500, 5000)]):
            con.execute("INSERT INTO OVERLAP_ANALYSIS VALUES(?, 0, ?, ?, 3)",
                        (index, int(start_us * 1000), int(end_us * 1000)))
        con.commit()
        con.close()
    return out


def write_windows(path, out, specs, steps=None):
    payload = {
        "skill": "kptools-ascend-profiling-free-windows",
        "schema_version": 1,
        "inputs": {"capture": str(out), "trace": str(out / "trace_view.json"), "rank": 0},
        "free_windows": [],
    }
    if steps is not None:
        payload["steps"] = [{"id": sid, "start_ns": start, "end_ns": end,
                             "source": "trace_view.json:ProfilerStep"} for sid, start, end in steps]
    for index, spec in enumerate(specs, 1):
        window = dict(spec)
        window.setdefault("id", "free-%04d" % index)
        window.setdefault("step", 0)
        window.setdefault("stream", None)
        window.setdefault("device_wide", window["stream"] is None)
        window.setdefault("device", None)
        window.setdefault("is_preparing", False)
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


def base_events():
    return [
        meta(1, "Python"), meta(100, "Ascend Hardware"), meta(200, "Communication"),
        step(0, 0, 10000),
        dev("A", 0, 3000, "AI_CORE", 1, task_id=11),
        dev("B", 2000, 3000, "AI_CORE", 1, task_id=12),
    ]


def win(start_ns, step_id=0, stream=None, device_wide=None, end_ns=None, **extra):
    spec = {"start_ns": int(start_ns), "end_ns": int(end_ns if end_ns is not None else start_ns + 1000),
            "step": step_id, "stream": stream}
    if device_wide is not None:
        spec["device_wide"] = device_wide
    spec.update(extra)
    return spec


class PrevOpTests(unittest.TestCase):
    def test_same_step_latest(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            jp = write_windows(Path(d) / "fw.json", out, [win(6_000_000)])
            env = po.analyse_capture(out, jp)
            window = env["free_windows"][0]
            self.assertEqual(window["prev_op"]["name"], "B")
            self.assertEqual(window["prev_relation"], "same_step")
            self.assertEqual(window["prev_gap_ns"], 1_000_000)
            self.assertEqual(env["data_quality"]["windows_from"], "t5_0_json")

    def test_device_wide_picks_latest_across_streams(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware"), step(0, 0, 10000),
                      dev("S1", 0, 4000, "AI_CORE", 1, task_id=11),
                      dev("S2", 1000, 3500, "AI_CORE", 2, task_id=12)]
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(5_000_000)])
            env = po.analyse_capture(out, jp)
            prev = env["free_windows"][0]["prev_op"]
            self.assertEqual(prev["name"], "S2")
            self.assertEqual(prev["stream"], 2)

    def test_stream_mode_filters(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware"), step(0, 0, 10000),
                      dev("S1", 0, 4000, "AI_CORE", 1, task_id=11),
                      dev("S2", 1000, 3500, "AI_CORE", 2, task_id=12)]
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out,
                               [win(5_000_000, stream=1, device_wide=False)])
            env = po.analyse_capture(out, jp)
            self.assertEqual(env["free_windows"][0]["prev_op"]["name"], "S1")
            self.assertEqual(env["free_windows"][0]["prev_op"]["stream"], 1)

    def test_strict_end_le_start(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware"), step(0, 0, 10000),
                      dev("A", 0, 3000, "AI_CORE", 1, task_id=11),
                      dev("B", 2000, 3000, "AI_CORE", 1, task_id=12)]
            out = write_capture(d, events)
            exact = write_windows(Path(d) / "exact.json", out, [win(5_000_000)])
            env = po.analyse_capture(out, exact)
            self.assertEqual(env["free_windows"][0]["prev_op"]["name"], "B")
            self.assertEqual(env["free_windows"][0]["prev_gap_ns"], 0)
            after = write_windows(Path(d) / "after.json", out, [win(4_999_999)])
            env = po.analyse_capture(out, after)
            self.assertEqual(env["free_windows"][0]["prev_op"]["name"], "A")

    def test_non_compute_ops_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware"), meta(200, "Communication"),
                      step(0, 0, 10000),
                      dev("A", 0, 3000, "AI_CORE", 1, task_id=11),
                      dev("hcom_allReduce", 3000, 1500, "COMMUNICATION", 2, pid=200, task_id=12),
                      dev("Memcpy", 4500, 400, "SDMA_SQE", 3, task_id=13)]
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(5_000_000)])
            env = po.analyse_capture(out, jp)
            self.assertEqual(env["free_windows"][0]["prev_op"]["name"], "A")
            self.assertEqual(env["free_windows"][0]["prev_gap_ns"], 2_000_000)

    def test_same_step_preferred_over_previous_step(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware"),
                      step(0, 0, 10000), step(1, 10000, 10000),
                      dev("A", 0, 3000, "AI_CORE", 1, task_id=11),
                      dev("C", 15000, 1000, "AI_CORE", 1, task_id=12)]
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out,
                               [win(16_000_000, step_id=1)], steps=[(0, 0, 10_000_000),
                                                                    (1, 10_000_000, 20_000_000)])
            env = po.analyse_capture(out, jp)
            window = env["free_windows"][0]
            self.assertEqual(window["prev_op"]["name"], "C")
            self.assertEqual(window["prev_relation"], "same_step")

    def test_cross_step_prev_is_reported(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware"),
                      step(0, 0, 10000), step(1, 10000, 10000),
                      dev("A", 9000, 500, "AI_CORE", 1, task_id=11)]
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out,
                               [win(10_500_000, step_id=1, is_preparing=True)],
                               steps=[(0, 0, 10_000_000), (1, 10_000_000, 20_000_000)])
            env = po.analyse_capture(out, jp)
            window = env["free_windows"][0]
            self.assertEqual(window["prev_op"]["name"], "A")
            self.assertEqual(window["prev_relation"], "cross_step")
            self.assertEqual(window["prev_gap_ns"], 1_000_000)
            self.assertEqual(window["prev_confidence"], "medium")

    def test_tie_break_prefers_later_start(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware"), step(0, 0, 10000),
                      dev("A", 1000, 4000, "AI_CORE", 1, task_id=11),
                      dev("B", 3000, 2000, "AI_CORE", 1, task_id=12)]
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(6_000_000)])
            env = po.analyse_capture(out, jp)
            self.assertEqual(env["free_windows"][0]["prev_op"]["name"], "B")

    def test_shape_enrichment_from_kernel_details(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware"), step(0, 0, 10000),
                      dev("A", 0, 3000, "AI_CORE", 1, task_id=11)]
            rows = [{"Step Id": 0, "Device_id": 0, "Task ID": 11, "Stream ID": 1, "Name": "A",
                     "Type": "MatMulV2", "Accelerator Core": "AI_CORE",
                     "Start Time(us)": "0", "Duration(us)": "3000",
                     "Input Shapes": '"128;256"', "Input Data Types": "FLOAT16",
                     "Output Shapes": '"128;512"', "Output Data Types": "FLOAT16"}]
            out = write_capture(d, events, kernel_rows=rows)
            jp = write_windows(Path(d) / "fw.json", out, [win(5_000_000)])
            env = po.analyse_capture(out, jp)
            prev = env["free_windows"][0]["prev_op"]
            self.assertEqual(prev["op_type"], "MatMulV2")
            self.assertEqual(prev["input_shapes"], '"128;256"')
            self.assertEqual(env["data_quality"]["shape_source"], "kernel_details.csv")

    def test_preserves_window_ids_and_fields(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            jp = write_windows(Path(d) / "fw.json", out,
                               [dict(win(6_000_000), id="free-0007", confidence="high"),
                                dict(win(8_000_000), id="free-0009")])
            env = po.analyse_capture(out, jp)
            self.assertEqual([w["id"] for w in env["free_windows"]], ["free-0007", "free-0009"])
            self.assertEqual(env["free_windows"][0]["confidence"], "high")
            self.assertEqual(env["data_quality"]["windows_from"], "t5_0_json")

    def test_json_capture_mismatch_degrades_and_rederives(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events(), make_db=True)
            payload = json.loads(write_windows(Path(d) / "fw.json", out, [win(6_000_000)])
                                 .read_text(encoding="utf-8"))
            payload["inputs"]["capture"] = "/tmp/other-capture/ASCEND_PROFILER_OUTPUT"
            payload["inputs"]["trace"] = "/tmp/other-capture/ASCEND_PROFILER_OUTPUT/trace_view.json"
            bad = Path(d) / "bad.json"
            bad.write_text(json.dumps(payload), encoding="utf-8")
            env = po.analyse_capture(out, bad)
            self.assertEqual(env["data_quality"]["windows_from"], "self_derived")
            self.assertTrue(any("不匹配" in item for item in env["data_quality"]["degraded"]))
            self.assertTrue(env["free_windows"])

    def test_self_derive_windows_from_trace_oa(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware"), meta(300, "Overlap Analysis"),
                      step(0, 0, 10000),
                      dev("A", 0, 3000, "AI_CORE", 1, task_id=11),
                      free_event(3000, 2000), free_event(7000, 1000)]
            out = write_capture(d, events)
            env = po.analyse_capture(out)
            self.assertEqual(env["data_quality"]["windows_from"], "self_derived")
            self.assertEqual(len(env["free_windows"]), 2)
            self.assertEqual(env["free_windows"][1]["prev_op"]["name"], "A")

    def test_csv_only_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [{"Step Id": 0, "Device_id": 0, "Task ID": 11, "Stream ID": 1, "Name": "A",
                     "Type": "MatMulV2", "Accelerator Core": "AI_CORE",
                     "Start Time(us)": "0", "Duration(us)": "3000"}]
            out = write_capture(d, [], kernel_rows=rows, make_db=True, write_trace=False)
            jp = write_windows(Path(d) / "fw.json", out, [win(5_000_000)])
            env = po.analyse_capture(out, jp)
            self.assertEqual(env["data_quality"]["op_source"], "kernel_details.csv")
            self.assertEqual(env["free_windows"][0]["prev_op"]["name"], "A")
            self.assertEqual(env["data_quality"]["confidence"], "medium")

    def test_no_compute_op(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware"), meta(200, "Communication"),
                      step(0, 0, 10000),
                      dev("hcom_allReduce", 0, 4000, "COMMUNICATION", 2, pid=200, task_id=11)]
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(5_000_000)])
            env = po.analyse_capture(out, jp)
            window = env["free_windows"][0]
            self.assertIsNone(window["prev_op"])
            self.assertEqual(window["prev_reason"], "no_compute_op")
            self.assertTrue(any(item["metric"] == "compute_ops" for item in env["findings"]))

    def test_no_completed_compute_op(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware"), step(0, 0, 10000),
                      dev("A", 6000, 1000, "AI_CORE", 1, task_id=11)]
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(3_000_000)])
            env = po.analyse_capture(out, jp)
            window = env["free_windows"][0]
            self.assertIsNone(window["prev_op"])
            self.assertEqual(window["prev_reason"], "no_completed_compute_op")

    def test_no_compute_on_stream(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware"), step(0, 0, 10000),
                      dev("A", 0, 3000, "AI_CORE", 1, task_id=11)]
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out,
                               [win(5_000_000, stream=2, device_wide=False)])
            env = po.analyse_capture(out, jp)
            window = env["free_windows"][0]
            self.assertIsNone(window["prev_op"])
            self.assertEqual(window["prev_reason"], "no_compute_on_stream")

    def test_no_step_relation_unknown(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware"),
                      dev("A", 0, 3000, "AI_CORE", 1, task_id=11)]
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(5_000_000, step_id=None)])
            env = po.analyse_capture(out, jp)
            window = env["free_windows"][0]
            self.assertEqual(window["prev_relation"], "unknown_step")
            self.assertEqual(window["prev_confidence"], "low")
            self.assertEqual(env["data_quality"]["confidence"], "low")

    def test_task_time_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [{"Device_id": 0, "kernel_name": "A", "kernel_type": "AI_CORE",
                     "stream_id": 1, "task_id": 11, "task_time(us)": "3000",
                     "task_start(us)": "0", "task_stop(us)": "3000"}]
            out = write_capture(d, [], task_rows=rows, write_trace=False)
            jp = write_windows(Path(d) / "fw.json", out, [win(5_000_000)])
            env = po.analyse_capture(out, jp)
            self.assertEqual(env["data_quality"]["op_source"], "task_time.csv")
            self.assertEqual(env["free_windows"][0]["prev_op"]["name"], "A")
            self.assertEqual(env["data_quality"]["confidence"], "low")

    def test_db_task_fills_connection_id(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [{"Step Id": 0, "Device_id": 0, "Task ID": 11, "Stream ID": 1, "Name": "A",
                     "Type": "MatMulV2", "Accelerator Core": "AI_CORE",
                     "Start Time(us)": "0", "Duration(us)": "3000"}]
            out = write_capture(d, [], kernel_rows=rows, write_trace=False, make_db=True,
                                task_db_rows=[{"startNs": 0, "endNs": 3_000_000, "connectionId": 999,
                                               "streamId": 1, "taskId": 11}])
            jp = write_windows(Path(d) / "fw.json", out, [win(5_000_000)])
            env = po.analyse_capture(out, jp)
            self.assertEqual(env["free_windows"][0]["prev_op"]["connection_id"], 999)
            self.assertTrue(any("connection_id" in item for item in env["data_quality"]["messages"]))

    def test_determinism(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            jp = write_windows(Path(d) / "fw.json", out, [win(6_000_000), win(4_500_000)])
            first = po.analyse_capture(out, jp)
            second = po.analyse_capture(out, jp)
            self.assertEqual(first["free_windows"], second["free_windows"])
            self.assertEqual(first["data_quality"], second["data_quality"])

    def test_cli_json_and_html(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(Path(d) / "cap", base_events())
            jp = write_windows(Path(d) / "fw.json", out, [win(6_000_000)])
            json_path = Path(d) / "out.json"
            html_path = Path(d) / "out.html"
            run = subprocess.run(
                [sys.executable, str(SCRIPT), str(out), "--free-windows-json", str(jp),
                 "--json", str(json_path), "--out-html", str(html_path)],
                capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["skill"], "kptools-ascend-profiling-free-prev-op")
            self.assertIn("prev_op", payload["free_windows"][0])
            self.assertIn("<html", html_path.read_text(encoding="utf-8"))


    def test_malformed_window_entries_degrade(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            jp = Path(d) / "fw.json"
            jp.write_text(json.dumps({
                "inputs": {"capture": str(out), "trace": str(out / "trace_view.json")},
                "free_windows": ["bad", {"start_ns": 6_000_000, "end_ns": 6_001_000, "step": 0}],
            }), encoding="utf-8")
            env = po.analyse_capture(out, jp)
            self.assertEqual(len(env["free_windows"]), 1)
            self.assertTrue(any("非对象窗口" in item
                                for item in env["data_quality"]["degraded"]))

    def test_empty_free_windows_are_valid(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            jp = Path(d) / "fw.json"
            jp.write_text(json.dumps({
                "inputs": {"capture": str(out), "trace": str(out / "trace_view.json")},
                "free_windows": [],
            }), encoding="utf-8")
            env = po.analyse_capture(out, jp)
            self.assertEqual(env["free_windows"], [])
            self.assertEqual(env["data_quality"]["windows_from"], "t5_0_json")

    def test_missing_source_inputs_rederive(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            jp = Path(d) / "fw.json"
            jp.write_text(json.dumps({
                "free_windows": [{"start_ns": 6_000_000, "end_ns": 6_001_000, "step": 0}],
            }), encoding="utf-8")
            env = po.analyse_capture(out, jp)
            self.assertEqual(env["data_quality"]["windows_from"], "self_derived")
            self.assertTrue(any("不匹配" in item
                                for item in env["data_quality"]["degraded"]))

    def test_step_complement_and_preparing(self):
        events = [meta(1, "Python"), meta(100, "Ascend Hardware"), step(0, 0, 100),
                  dev("A", 30, 30, "AI_CORE", 1, task_id=11)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            env = po.analyse_capture(out)
            windows = env["free_windows"]
            self.assertEqual([(w["start_ns"], w["end_ns"]) for w in windows],
                             [(0, 30000), (60000, 100000)])
            self.assertTrue(windows[0]["is_preparing"])
            self.assertFalse(windows[1]["is_preparing"])

    def test_all_zero_gaps_with_missing_prev_does_not_crash(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            jp = write_windows(Path(d) / "fw.json", out, [win(0), win(5_000_000)])
            env = po.analyse_capture(out, jp)
            self.assertIsNone(env["free_windows"][0]["prev_gap_ns"])
            self.assertEqual(env["free_windows"][1]["prev_gap_ns"], 0)
            self.assertTrue(any(item["metric"] == "largest_prev_gap"
                                for item in env["findings"]))

    def test_rank_searches_all_sources(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            out0 = write_capture(root / "r0", base_events())
            (out0.parent / "profiler_info_0.json").write_text(
                json.dumps({"rank_id": 0}), encoding="utf-8")
            out1 = root / "r1" / "ASCEND_PROFILER_OUTPUT"
            out1.mkdir(parents=True)
            (out1 / "kernel_details.csv").write_text(
                "Step Id,Device_id,Task ID,Start Time(us),Duration(us),Accelerator Core\n"
                "0,0,1,1000,10,AI_CORE\n", encoding="utf-8")
            (out1.parent / "profiler_info_1.json").write_text(
                json.dumps({"rank_id": 1}), encoding="utf-8")
            output_dir, trace_path = po.locate_capture(root, rank=1)
            self.assertEqual(output_dir, out1.resolve())
            with self.assertRaises(FileNotFoundError):
                po.locate_capture(root, rank=2)

    def test_device_filtered_prev_in_multi_device(self):
        rows = [{"Step Id": 0, "Device_id": 0, "Task ID": 11, "Stream ID": 1, "Name": "X",
                 "Type": "MatMul", "Accelerator Core": "AI_CORE",
                 "Start Time(us)": "0", "Duration(us)": "3000"},
                {"Step Id": 0, "Device_id": 1, "Task ID": 12, "Stream ID": 1, "Name": "Y",
                 "Type": "MatMul", "Accelerator Core": "AI_CORE",
                 "Start Time(us)": "0", "Duration(us)": "4000"}]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, [], kernel_rows=rows, make_db=True, write_trace=False)
            jp = write_windows(Path(d) / "fw.json", out, [win(5_000_000, device=0)])
            env = po.analyse_capture(out, jp)
            self.assertEqual(env["free_windows"][0]["prev_op"]["name"], "X")
            jp2 = write_windows(Path(d) / "fw2.json", out, [win(5_000_000)])
            env2 = po.analyse_capture(out, jp2)
            self.assertTrue(any("device" in item and "无法确认" in item
                                for item in env2["data_quality"]["degraded"]))

    def test_output_path_collision_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(Path(d) / "cap", base_events())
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
        self.assertTrue((SKILL / "references/prev-op-rules.md").is_file())
        self.assertTrue((SKILL / "assets/report.css").is_file())
        evals = json.loads((SKILL / "evals/eval_queries.json").read_text(encoding="utf-8"))
        queries = evals["queries"]
        self.assertGreaterEqual(len(queries), 10)
        self.assertGreaterEqual(sum(1 for q in queries if q["should_trigger"]), 6)
        self.assertGreaterEqual(sum(1 for q in queries if not q["should_trigger"]), 4)


if __name__ == "__main__":
    unittest.main()
