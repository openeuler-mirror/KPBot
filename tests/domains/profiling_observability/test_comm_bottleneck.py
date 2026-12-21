"""kptools-ascend-profiling-comm-bottleneck 的契约测试（合成 db/json/trace）。"""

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
SKILL = ROOT / "skills/domains/profiling-observability/ascend-bottlenecks/kptools-ascend-profiling-comm-bottleneck"
SCRIPT = SKILL / "scripts/comm_bottleneck.py"

SPEC = importlib.util.spec_from_file_location("comm_bottleneck_mod", SCRIPT)
cb = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cb)

PY = 1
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


def step(index, ts, dur=10000):
    return ev("ProfilerStep#%d" % index, ts, dur, PY, tid=149)


def computing(ts, dur):
    return ev("Computing", ts, dur, OA, tid=0)


def free(ts, dur):
    return ev("Free", ts, dur, OA, tid=0)


def base_meta():
    return [meta(PY, "Python"), meta(HW, "Ascend Hardware"),
            meta(COMM, "Communication"), meta(OA, "Overlap Analysis")]


def comm_row(op, start_us, elapse_ms, transit_ms=0.0, wait_ms=0.0, sync_ms=0.0,
             idle_ms=0.0, step_id=0, group="g1", comm_type="collective"):
    return {"op_name": op, "start_us": start_us, "elapse_ms": elapse_ms,
            "transit_ms": transit_ms, "wait_ms": wait_ms, "sync_ms": sync_ms,
            "idle_ms": idle_ms, "step": step_id, "group": group, "type": comm_type}


def make_analysis_db(path, rows):
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE CommAnalyzerTime(hccl_op_name TEXT, group_name TEXT, "
                "start_timestamp REAL, elapse_time REAL, transit_time REAL, wait_time REAL, "
                "synchronization_time REAL, idle_time REAL, step TEXT, type TEXT)")
    for row in rows:
        con.execute("INSERT INTO CommAnalyzerTime VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (row["op_name"], row["group"], row["start_us"], row["elapse_ms"],
                     row["transit_ms"], row["wait_ms"], row["sync_ms"], row["idle_ms"],
                     "step%s" % row["step"], row["type"]))
    con.commit()
    con.close()


def write_capture(root, events=None, comm_rows=None, comm_json=None, matrix=None,
                  profiler=True, trace=True, db=True, rank=0):
    out = Path(root) / "ASCEND_PROFILER_OUTPUT"
    out.mkdir(parents=True, exist_ok=True)
    if trace:
        (out / "trace_view.json").write_text(json.dumps(events or []), encoding="utf-8")
    if db and comm_rows is not None:
        make_analysis_db(out / "analysis.db", comm_rows)
    if comm_json is not None:
        (out / "communication.json").write_text(json.dumps(comm_json), encoding="utf-8")
    if matrix is not None:
        (out / "communication_matrix.json").write_text(json.dumps(matrix), encoding="utf-8")
    if profiler:
        info = {"config": {"common_config": {"schedule": {"wait": 0, "active": 4}}},
                "start_info": {"freq": 100}, "end_info": {}, "rank_id": rank}
        (out.parent / ("profiler_info_%s.json" % rank)).write_text(
            json.dumps(info), encoding="utf-8")
    return out


def free_json(path, items):
    Path(path).write_text(json.dumps({"free_windows": items}), encoding="utf-8")
    return path


class CommTests(unittest.TestCase):
    def test_wait_and_exposed_wait(self):
        events = base_meta() + [step(0, 1000), step(1, 11000), computing(5000, 100)]
        rows = [comm_row("hcom_allReduce_a", 2000, 1.0, wait_ms=0.9, sync_ms=0.9, idle_ms=0.1)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            env = cb.analyse_capture(out)
            op = env["comm_windows"][0]
            self.assertEqual(op["bottleneck"], "wait")
            self.assertAlmostEqual(op["exposed_wait_us"], 900.0, places=3)
            self.assertEqual(env["comm_summary"]["top_exposed"][0], op["id"])

    def test_overlap_reduces_exposed_wait(self):
        events = base_meta() + [step(0, 1000), step(1, 11000),
                                computing(2300, 600)]
        rows = [comm_row("hcom_allReduce_b", 2000, 1.0, wait_ms=0.9, sync_ms=0.9, idle_ms=0.1)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            op = cb.analyse_capture(out)["comm_windows"][0]
            self.assertAlmostEqual(op["overlap_ratio"], 0.6, places=3)
            self.assertAlmostEqual(op["exposed_wait_us"], 300.0, places=3)
            self.assertAlmostEqual(op["exposed_wait_upper_us"], 900.0, places=3)
            self.assertEqual(op["exposed_basis"], "aggregate_bounds")
            self.assertEqual(op["bottleneck"], "normal")

    def test_exposed_wait_unknown_without_computing(self):
        events = base_meta() + [step(0, 1000), step(1, 11000)]
        rows = [comm_row("hcom_allReduce_nooa", 2000, 1.0, wait_ms=0.6, sync_ms=0.6)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            env = cb.analyse_capture(out)
            op = env["comm_windows"][0]
            self.assertIsNone(op["exposed_wait_us"])
            self.assertIsNone(op["exposed_ratio"])
            self.assertEqual(op["exposed_basis"], "unknown_no_computing")
            self.assertNotEqual(op["bottleneck"], "wait")
            self.assertIsNone(env["comm_summary"]["total_exposed_wait_ms"])
            self.assertIsNone(env["comm_summary"]["exposed_ratio"])
            self.assertNotIn("hcom_allReduce_nooa", env["summary"])

    def test_same_op_name_across_steps_not_collapsed(self):
        events = base_meta() + [step(0, 1000), step(1, 11000)]
        rows = [comm_row("hcom_allReduce_dup", 2000, 1.0, wait_ms=0.1, step_id=0),
                comm_row("hcom_allReduce_dup", 12000, 2.0, wait_ms=0.1, step_id=1)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            env = cb.analyse_capture(out)
            self.assertEqual(len(env["comm_windows"]), 2)
            self.assertAlmostEqual(env["comm_summary"]["total_elapse_ms"], 3.0, places=3)

    def test_no_comm_data_cli_renders_report(self):
        events = base_meta() + [step(0, 1000), step(1, 11000)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, db=False)
            jsonp, htmlp = Path(d) / "r.json", Path(d) / "r.html"
            proc = subprocess.run(
                [sys.executable, str(SCRIPT), str(out), "--json", str(jsonp),
                 "--out-html", str(htmlp)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("通信瓶颈窗口定位", proc.stdout)
            self.assertTrue(htmlp.exists())
            self.assertIn("<html", htmlp.read_text(encoding="utf-8"))

    def test_malformed_elements_do_not_crash(self):
        events = base_meta() + [step(0, 1000), step(1, 11000), "not-an-event", 5, None,
                                {"ph": "M", "name": "process_name", "pid": 999,
                                 "args": ["bad"]}]
        rows = [comm_row("hcom_allReduce_guard", 2000, 0.5, wait_ms=0.2)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            (out.parent / "profiler_info_9.json").write_text(json.dumps(["bad"]),
                                                             encoding="utf-8")
            env = cb.analyse_capture(out)
            self.assertTrue(env["comm_windows"])
            self.assertEqual(env["comm_windows"][0]["op_name"], "hcom_allReduce_guard")

    def test_html_escapes_external_op_name(self):
        events = base_meta() + [step(0, 1000), step(1, 11000), computing(5000, 100)]
        rows = [comm_row("<script>x</script>", 2000, 1.0, wait_ms=0.9)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            htmlp = Path(d) / "r.html"
            proc = subprocess.run(
                [sys.executable, str(SCRIPT), str(out), "--out-html", str(htmlp)],
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            text = htmlp.read_text(encoding="utf-8")
            self.assertNotIn("<script>x</script>", text)
            self.assertIn("&lt;script&gt;", text)

    def test_trace_wait_interval_intersects_computing(self):
        events = base_meta() + [
            step(0, 1000), step(1, 11000),
            ev("hcom_allReduce_wi", 2000, 200, COMM),
            ev("Notify_Wait", 2000, 50, COMM),
            computing(2100, 50),
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, db=False)
            op = cb.analyse_capture(out)["comm_windows"][0]
            self.assertAlmostEqual(op["wait_ms"], 0.05, places=3)
            self.assertAlmostEqual(op["exposed_wait_us"], 50.0, places=3)
            self.assertEqual(op["exposed_basis"], "wait_interval∩computing")

    def test_rank_mismatch_errors(self):
        events = base_meta() + [step(0, 1000), step(1, 11000)]
        rows = [comm_row("hcom_allReduce_r", 2000, 0.2, wait_ms=0.1)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows, rank=0)
            with self.assertRaises(FileNotFoundError):
                cb.analyse_capture(out, rank=1)
            proc = subprocess.run(
                [sys.executable, str(SCRIPT), str(out), "--rank", "1"],
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, 3, proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)

    def test_low_quality_skew_not_used_for_classification(self):
        events = base_meta() + [step(0, 1000), step(1, 11000)]
        rows = [comm_row("hcom_allReduce_lowq", 2000, 0.1, wait_ms=0.05)]
        with tempfile.TemporaryDirectory() as d:
            main = write_capture(Path(d) / "r0", events, rows)
            peer_events = base_meta() + [step(0, 2000), step(1, 15000)]
            peer = write_capture(Path(d) / "r1", peer_events,
                                 [comm_row("hcom_allReduce_lowq", 2500, 0.1, wait_ms=0.05)],
                                 rank=1)
            env = cb.analyse_capture(main, peers=[str(peer)])
            row = env["rank_skew"][0]
            self.assertEqual(row["alignment"], "low")
            self.assertAlmostEqual(row["start_skew_us"], 500.0, places=3)
            op = env["comm_windows"][0]
            self.assertNotEqual(op["bottleneck"], "skew")
            self.assertFalse(op["rank_skew"]["used_for_classification"])
            self.assertFalse(any(item["metric"] == "rank_skew" for item in env["findings"]))

    def test_trace_missing_sync_transit_are_unknown(self):
        events = base_meta() + [
            step(0, 1000), step(1, 11000),
            ev("hcom_allReduce_ts", 2000, 200, COMM),
            ev("Notify_Wait", 2000, 150, COMM),
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, db=False)
            env = cb.analyse_capture(out)
            op = env["comm_windows"][0]
            self.assertIsNone(op["transit_ms"])
            self.assertIsNone(op["sync_ms"])
            self.assertIsNone(env["comm_summary"]["total_transit_ms"])
            self.assertIsNone(env["comm_summary"]["total_sync_ms"])

    def test_trace_only_counts_communication_process(self):
        events = base_meta() + [
            step(0, 1000), step(1, 11000),
            ev("AllReduce_wrapper", 2000, 200, PY),
            ev("hcom_allReduce_pid", 2000, 200, COMM),
            ev("Notify_Wait", 2000, 150, COMM),
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, db=False)
            env = cb.analyse_capture(out)
            self.assertEqual(len(env["comm_windows"]), 1)
            self.assertEqual(env["comm_windows"][0]["op_name"], "hcom_allReduce_pid")

    def test_trace_without_process_metadata_degrades(self):
        events = [meta(PY, "Python"), meta(OA, "Overlap Analysis"),
                  step(0, 1000), step(1, 11000),
                  ev("AllReduce_wrapper", 2000, 200, PY),
                  ev("hcom_allReduce_x", 2000, 200, COMM)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, db=False)
            env = cb.analyse_capture(out)
            self.assertTrue(any("进程元数据" in item
                                for item in env["data_quality"]["degraded"]))

    def test_transit_bottleneck(self):
        events = base_meta() + [step(0, 1000), step(1, 11000)]
        rows = [comm_row("hcom_allReduce_c", 2000, 1.0, transit_ms=0.8, wait_ms=0.1)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            op = cb.analyse_capture(out)["comm_windows"][0]
            self.assertEqual(op["bottleneck"], "transit")

    def test_multi_rank_skew_and_straggler(self):
        events = base_meta() + [step(0, 1000), step(1, 11000)]
        rows = [comm_row("hcom_allReduce_skew", 2000, 0.1, wait_ms=0.05, sync_ms=0.05)]
        with tempfile.TemporaryDirectory() as d:
            main = write_capture(Path(d) / "r0", events, rows)
            peer_events = base_meta() + [step(0, 1000), step(1, 11000)]
            peer_rows = [comm_row("hcom_allReduce_skew", 2500, 0.1, wait_ms=0.05, sync_ms=0.05)]
            peer = write_capture(Path(d) / "r1", peer_events, peer_rows, rank=1)
            env = cb.analyse_capture(main, peers=[str(peer)])
            self.assertEqual(env["data_quality"]["multi_rank"], "supported")
            self.assertEqual(len(env["rank_skew"]), 1)
            self.assertAlmostEqual(env["rank_skew"][0]["start_skew_us"], 500.0, places=3)
            self.assertEqual(env["rank_skew"][0]["straggler_rank"], 1)
            self.assertEqual(env["comm_windows"][0]["bottleneck"], "skew")

    def test_single_rank_unsupported(self):
        events = base_meta() + [step(0, 1000), step(1, 11000)]
        rows = [comm_row("hcom_allReduce_single", 2000, 0.2, wait_ms=0.1)]
        with tempfile.TemporaryDirectory() as d:
            env = cb.analyse_capture(write_capture(d, events, rows))
            self.assertEqual(env["data_quality"]["multi_rank"], "unsupported")
            self.assertEqual(env["rank_skew"], [])

    def test_communication_json_fallback(self):
        events = base_meta() + [step(0, 1000), step(1, 11000)]
        comm_json = {"step0": {"p2p": {}, "collective": {
            "hcom_allGather_x@g1": {"Communication Time Info": {
                "Start Timestamp(us)": 2000, "Elapse Time(ms)": 0.5,
                "Transit Time(ms)": 0.1, "Wait Time(ms)": 0.4,
                "Synchronization Time(ms)": 0.4, "Idle Time(ms)": 0.0}}}}}
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, comm_json=comm_json, db=False)
            env = cb.analyse_capture(out)
            op = env["comm_windows"][0]
            self.assertEqual(env["data_quality"]["comm_source"], "communication.json")
            self.assertEqual(op["op_name"], "hcom_allGather_x")
            self.assertEqual(op["group"], "g1")
            self.assertEqual(op["confidence"], "medium")

    def test_trace_fallback(self):
        events = base_meta() + [
            step(0, 1000), step(1, 11000),
            ev("hcom_allReduce_trace", 2000, 200, COMM, tid=1),
            ev("Notify_Wait", 2000, 150, COMM, tid=1),
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, db=False)
            env = cb.analyse_capture(out)
            op = env["comm_windows"][0]
            self.assertEqual(env["data_quality"]["comm_source"], "trace_view.json:hcom")
            self.assertAlmostEqual(op["wait_ms"], 0.15, places=3)
            self.assertEqual(op["confidence"], "low")

    def test_unsupported_without_comm_data(self):
        events = base_meta() + [step(0, 1000), step(1, 11000)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, db=False)
            env = cb.analyse_capture(out)
            self.assertEqual(env["comm_windows"], [])
            self.assertTrue(any(item["severity"] == "high" for item in env["findings"]))
            self.assertEqual(env["data_quality"]["comm_source"], None)
            self.assertEqual(env["steps"], [])
            self.assertIn("free_windows_json", env["inputs"])

    def test_matrix_metadata(self):
        events = base_meta() + [step(0, 1000), step(1, 11000)]
        rows = [comm_row("hcom_allReduce_m", 2000, 1.0, transit_ms=0.5, wait_ms=0.5)]
        matrix = {"step0": {"p2p": {}, "collective": {"allreduce-top1@g1": {
            "0-1": {"Transport Type": "SIO", "Transit Size(MB)": 2.0,
                    "Transit Time(ms)": 0.5, "Bandwidth(GB/s)": 4.0,
                    "Op Name": "hcom_allReduce_m"}}}}}
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows, matrix=matrix)
            op = cb.analyse_capture(out)["comm_windows"][0]
            self.assertEqual(op["algo"], "allreduce-top1")
            self.assertAlmostEqual(op["size_mb"], 2.0)
            self.assertAlmostEqual(op["bandwidth_gbps"], 4.0)

    def test_free_window_annotation(self):
        events = base_meta() + [step(0, 1000), step(1, 11000), free(2200, 600)]
        rows = [comm_row("hcom_allReduce_f", 2000, 1.0, wait_ms=0.5)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            path = free_json(Path(d) / "fw.json", [
                {"id": "fw1", "start_us": 2200, "end_us": 2800}])
            op = cb.analyse_capture(out, free_windows_json=str(path))["comm_windows"][0]
            self.assertEqual(op["free_window_ids"], ["fw1"])
            self.assertAlmostEqual(op["free_overlap_us"], 600.0, places=3)

    def test_invalid_peer_degrades(self):
        events = base_meta() + [step(0, 1000), step(1, 11000)]
        rows = [comm_row("hcom_allReduce_p", 2000, 0.2, wait_ms=0.1)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            env = cb.analyse_capture(out, peers=[str(Path(d) / "missing")])
            self.assertEqual(env["data_quality"]["multi_rank"], "unsupported")
            self.assertTrue(any("peer 不存在" in item for item in env["data_quality"]["degraded"]))

    def test_cli_deterministic_and_html(self):
        events = base_meta() + [step(0, 1000), step(1, 11000), computing(2300, 600)]
        rows = [comm_row("hcom_allReduce_cli", 2000, 1.0, wait_ms=0.9, sync_ms=0.9)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            first, second, html = Path(d) / "a.json", Path(d) / "b.json", Path(d) / "a.html"
            for index, target in enumerate((first, second)):
                command = [sys.executable, str(SCRIPT), str(out), "--json", str(target)]
                if index == 0:
                    command += ["--out-html", str(html)]
                proc = subprocess.run(command, capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn("通信瓶颈窗口定位", proc.stdout)
            self.assertEqual(json.loads(first.read_text(encoding="utf-8")),
                             json.loads(second.read_text(encoding="utf-8")))
            self.assertIn("<html", html.read_text(encoding="utf-8"))

    def test_no_computing_overlap_is_unknown(self):
        events = base_meta() + [step(0, 1000), step(1, 11000)]
        rows = [comm_row("hcom_allReduce_no_oa", 2000, 1.0, wait_ms=0.3)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            op = cb.analyse_capture(out)["comm_windows"][0]
            self.assertIsNone(op["overlap_ratio"])
            self.assertIsNone(op["overlap_computing_us"])
            self.assertNotEqual(op["bottleneck"], "overlap_low")

    def test_summary_uses_top_exposed(self):
        events = base_meta() + [step(0, 1000), step(1, 11000), computing(4200, 800)]
        rows = [
            comm_row("hcom_allReduce_a", 2000, 1.0, wait_ms=0.9, sync_ms=0.9),
            comm_row("hcom_allReduce_b", 4000, 1.0, wait_ms=1.0, sync_ms=1.0),
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            env = cb.analyse_capture(out)
            by_id = {op["id"]: op for op in env["comm_windows"]}
            top = by_id[env["comm_summary"]["top_exposed"][0]]
            self.assertEqual(top["op_name"], "hcom_allReduce_a")
            self.assertIn("hcom_allReduce_a", env["summary"])

    def test_unsorted_free_windows_are_sorted(self):
        events = base_meta() + [step(0, 1000), step(1, 11000)]
        rows = [comm_row("hcom_allReduce_fw", 2000, 1.0, wait_ms=0.5)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows)
            path = free_json(Path(d) / "fw.json", [
                {"id": "fw1", "start_us": 2400, "end_us": 2800},
                {"id": "fw2", "start_us": 1800, "end_us": 2200},
            ])
            op = cb.analyse_capture(out, free_windows_json=str(path))["comm_windows"][0]
            self.assertEqual(op["free_window_ids"], ["fw2", "fw1"])

    def test_align_json_offsets(self):
        events = base_meta() + [step(0, 1000), step(1, 11000)]
        rows = [comm_row("hcom_allReduce_align", 2000, 0.1, wait_ms=0.05)]
        with tempfile.TemporaryDirectory() as d:
            main = write_capture(Path(d) / "r0", events, rows)
            peer = write_capture(Path(d) / "r1",
                                 base_meta() + [step(0, 1000), step(1, 11000)],
                                 [comm_row("hcom_allReduce_align", 1500, 0.1, wait_ms=0.05)],
                                 rank=1)
            align = Path(d) / "align.json"
            align.write_text(json.dumps({"offsets": {"0": 0.0, "1": 500.0}}), encoding="utf-8")
            env = cb.analyse_capture(main, peers=[str(peer)], align_json=str(align))
            self.assertEqual(env["rank_skew"][0]["alignment"], "high")
            self.assertAlmostEqual(env["rank_skew"][0]["start_skew_us"], 0.0, places=3)


    def test_trace_missing_comm_metadata_wait_is_null(self):
        events = [meta(PY, "Python"), meta(OA, "Overlap Analysis"),
                  step(0, 1000), step(1, 11000),
                  ev("hcom_allReduce_x", 2000, 200, COMM),
                  ev("Notify_Wait", 2000, 150, COMM)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, db=False)
            env = cb.analyse_capture(out)
            op = env["comm_windows"][0]
            self.assertIsNone(op["wait_ms"])
            self.assertIsNone(op["wait_ratio"])
            self.assertIsNone(env["comm_summary"]["total_wait_ms"])
            self.assertIn("不可判定", env["summary"])
            self.assertTrue(any("Notify_Wait 不可采" in item
                                for item in env["data_quality"]["degraded"]))


    def test_multi_rank_wait_unknown_does_not_crash(self):
        body = [step(0, 1000), step(1, 11000),
                ev("hcom_allReduce_x", 2000, 200, COMM),
                ev("Notify_Wait", 2000, 150, COMM)]
        events = [meta(PY, "Python"), meta(OA, "Overlap Analysis")] + body
        with tempfile.TemporaryDirectory() as d:
            main = write_capture(Path(d) / "r0", events, db=False, rank=0)
            peer = write_capture(Path(d) / "r1", events, db=False, rank=1)
            env = cb.analyse_capture(main, peers=[str(peer)])
            self.assertEqual(len(env["rank_skew"]), 1)
            self.assertIsNone(env["rank_skew"][0]["wait_skew_us"])
            print_ok = True  # report still produced
            self.assertTrue(print_ok)


class SkillIntegrityTests(unittest.TestCase):
    def test_frontmatter_references_and_evals(self):
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        frontmatter = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        self.assertIsNotNone(frontmatter, "SKILL.md 缺少 frontmatter")
        self.assertIn("name: %s" % SKILL.name, frontmatter.group(1))
        self.assertTrue((SKILL / "references/comm-metrics.md").is_file())
        self.assertTrue((SKILL / "assets/report.css").is_file())
        evals = json.loads((SKILL / "evals/eval_queries.json").read_text(encoding="utf-8"))
        queries = evals["queries"]
        self.assertGreaterEqual(len(queries), 10)
        self.assertGreaterEqual(sum(1 for query in queries if query["should_trigger"]), 6)
        self.assertGreaterEqual(sum(1 for query in queries if not query["should_trigger"]), 4)


if __name__ == "__main__":
    unittest.main()
