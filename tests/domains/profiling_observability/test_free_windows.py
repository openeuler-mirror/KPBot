"""kptools-ascend-profiling-free-windows 的契约测试（合成 trace/db/csv）。"""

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
SKILL = ROOT / "skills/domains/profiling-observability/ascend-free-window/kptools-ascend-profiling-free-windows"
SCRIPT = SKILL / "scripts/free_windows.py"

SPEC = importlib.util.spec_from_file_location("free_windows_mod", SCRIPT)
fw = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fw)


def ev(name, ts, dur, pid, tid=1, args=None, cat=None):
    item = {"ph": "X", "name": name, "ts": str(ts), "dur": str(dur), "pid": pid, "tid": tid}
    if cat is not None:
        item["cat"] = cat
    if args is not None:
        item["args"] = args
    return item


def meta(pid, name):
    return {"ph": "M", "name": "process_name", "pid": pid, "args": {"name": name}}


def dev(name, ts, dur, task_type, stream=1, pid=100):
    return ev(name, ts, dur, pid, tid=stream,
              args={"Task Type": task_type, "Physic Stream Id": stream})


def free(ts, dur, pid=300):
    return ev("Free", ts, dur, pid, tid=0)


def step(index, ts, dur):
    return ev("ProfilerStep#%d" % index, ts, dur, 1, tid=1, cat="cpu_op")


def write_capture(root, events, kernel_rows=None, step_time_rows=None, make_db=False, rank=None):
    out = Path(root) / "ASCEND_PROFILER_OUTPUT"
    out.mkdir(parents=True, exist_ok=True)
    (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
    if rank is not None:
        (out.parent / ("profiler_info_%s.json" % rank)).write_text(
            json.dumps({"rank_id": rank}), encoding="utf-8")
    if kernel_rows is not None:
        with open(out / "kernel_details.csv", "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=["Step Id", "Start Time(us)", "Duration(us)"])
            writer.writeheader()
            writer.writerows(kernel_rows)
    if step_time_rows is not None:
        fields = ["Device_id", "Step", "Free", "Stage", "Preparing"]
        with open(out / "step_trace_time.csv", "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(step_time_rows)
    if make_db:
        con = sqlite3.connect(str(out / "ascend_pytorch_profiler_0.db"))
        con.execute("CREATE TABLE STEP_TIME(id INTEGER, startNs INTEGER, endNs INTEGER)")
        con.execute("CREATE TABLE ENUM_OVERLAP_ANALYSIS_TYPE(id INTEGER, name TEXT)")
        con.execute("INSERT INTO ENUM_OVERLAP_ANALYSIS_TYPE VALUES(3, 'FREE')")
        con.execute("CREATE TABLE OVERLAP_ANALYSIS(id INTEGER, deviceId INTEGER, "
                    "startNs INTEGER, endNs INTEGER, type INTEGER)")
        con.execute("INSERT INTO STEP_TIME VALUES(0, 0, 10000000)")
        for index, (start_us, end_us) in enumerate([(3000, 3500), (4500, 5000), (6000, 10000)]):
            con.execute("INSERT INTO OVERLAP_ANALYSIS VALUES(?, 0, ?, ?, 3)",
                        (index, int(start_us * 1000), int(end_us * 1000)))
        con.commit()
        con.close()
    return out


def write_analysis_db(output_dir, rows):
    con = sqlite3.connect(str(Path(output_dir) / "analysis.db"))
    con.execute("CREATE TABLE StepTraceTime(deviceId INTEGER, step INTEGER, computing REAL, "
                "communication REAL, overlapped REAL, free REAL, stage REAL, preparing REAL)")
    for row in rows:
        con.execute("INSERT INTO StepTraceTime VALUES(?,?,?,?,?,?,?,?)",
                    (0, row["step"], 0, 0, 0, row["free"], row["stage"], row["preparing"]))
    con.commit()
    con.close()


def base_ops():
    return [
        dev("MatMul", 0, 3000, "AI_CORE", 1),
        dev("MatMul", 3500, 1000, "AI_CORE", 1),
        ev("hcom_allReduce", 5000, 1000, 200, tid=2, args={"task type": "hcom_allReduce"}),
    ]


def base_events():
    return [
        meta(1, "Python"), meta(100, "Ascend Hardware"), meta(200, "Communication"),
        meta(300, "Overlap Analysis"),
        step(0, 0, 10000),
    ] + base_ops() + [free(3000, 500), free(4500, 500), free(6000, 4000)]


class FreeWindowTests(unittest.TestCase):
    def test_trace_overlap_windows(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            env = fw.analyse_capture(out)
            self.assertEqual(env["skill"], "kptools-ascend-profiling-free-windows")
            self.assertEqual(env["data_quality"]["step_source"], "trace_view.json:ProfilerStep")
            self.assertEqual(env["data_quality"]["window_source"],
                             "trace_view.json:OverlapAnalysis(FREE)")
            self.assertEqual(env["data_quality"]["confidence"], "high")
            self.assertEqual(len(env["free_windows"]), 3)
            self.assertEqual([w["duration_us"] for w in env["free_windows"]], [500, 500, 4000])
            self.assertEqual([w["id"] for w in env["free_windows"]],
                             ["free-0001", "free-0002", "free-0003"])
            self.assertTrue(all(w["step"] == 0 for w in env["free_windows"]))
            self.assertTrue(all(w["device_wide"] for w in env["free_windows"]))

    def test_db_overlap_source(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware")] + base_ops()
            out = write_capture(d, events, make_db=True)
            env = fw.analyse_capture(out)
            self.assertIn("OVERLAP_ANALYSIS", env["data_quality"]["window_source"])
            self.assertEqual(env["data_quality"]["step_source"],
                             "ascend_pytorch_profiler_0.db:STEP_TIME")
            self.assertEqual([w["duration_us"] for w in env["free_windows"]], [500, 500, 4000])

    def test_rank_does_not_filter_device(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware")] + base_ops()
            out = write_capture(d, events, make_db=True)
            env = fw.analyse_capture(out, rank=1)
            self.assertEqual(len(env["free_windows"]), 3)
            self.assertEqual(env["inputs"]["rank"], 1)

    def test_rank_selects_matching_capture(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for r, duration in ((0, 500), (1, 700)):
                events = [meta(1, "Python"), meta(100, "Ascend Hardware"),
                          meta(300, "Overlap Analysis"), step(0, 0, 10000),
                          dev("MatMul", 0, 3000, "AI_CORE", 1),
                          free(3000, duration)]
                write_capture(root / ("rank%d" % r), events, rank=r)
            env = fw.analyse_capture(root, rank=1)
            self.assertEqual(env["inputs"]["rank"], 1)
            self.assertIn("rank1", env["inputs"]["capture"])
            self.assertEqual([w["duration_us"] for w in env["free_windows"]], [700])
            self.assertEqual(env["data_quality"]["degraded"], [])

    def test_rank_mismatch_is_reported(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events(), make_db=True, rank=0)
            env = fw.analyse_capture(out, rank=1)
            self.assertEqual(env["inputs"]["rank"], 1)
            degraded = " ".join(env["data_quality"]["degraded"])
            self.assertIn("rank=1", degraded)
            self.assertIn("rank=0", degraded)

    def test_csv_cross_check_never_warns(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events(),
                                step_time_rows=[{"Device_id": 0, "Step": 0,
                                                 "Free": 9000, "Stage": 10000, "Preparing": 0}])
            env = fw.analyse_capture(out)
            check = env["data_quality"]["free_total_check"]
            self.assertEqual(check["source"], "step_trace_time.csv")
            self.assertFalse(check["warn"])
            self.assertIn("仅作参考", check.get("note") or "")

    def test_busy_complement_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware"),
                      step(0, 0, 10000)] + base_ops()
            out = write_capture(d, events)
            env = fw.analyse_capture(out)
            self.assertEqual(env["data_quality"]["window_source"], "device_busy_complement")
            self.assertEqual([w["duration_us"] for w in env["free_windows"]], [500, 500])

    def test_preparing_marked_not_dropped(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware"),
                      meta(300, "Overlap Analysis"), step(0, 0, 10000),
                      dev("MatMul", 1000, 2000, "AI_CORE", 1),
                      free(0, 800), free(3000, 500)]
            out = write_capture(d, events)
            env = fw.analyse_capture(out)
            self.assertEqual(len(env["free_windows"]), 2)
            self.assertTrue(env["free_windows"][0]["is_preparing"])
            self.assertFalse(env["free_windows"][1]["is_preparing"])
            self.assertAlmostEqual(env["data_quality"]["preparing"]["total_us"], 800)
            self.assertEqual(env["data_quality"]["preparing"]["windows"], 1)

    def test_default_keeps_small_windows(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware"),
                      meta(300, "Overlap Analysis"), step(0, 0, 10000),
                      dev("MatMul", 0, 3000, "AI_CORE", 1),
                      free(3000, 5)]
            out = write_capture(d, events)
            env = fw.analyse_capture(out)
            self.assertEqual(len(env["free_windows"]), 1)
            self.assertEqual(env["free_windows"][0]["duration_us"], 5)
            self.assertEqual(env["data_quality"]["dropped_windows"], 0)

    def test_sub_microsecond_window_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware"),
                      meta(300, "Overlap Analysis"), step(0, 0, 10000),
                      dev("MatMul", 0, 3000, "AI_CORE", 1),
                      free(3000, 0.02)]
            out = write_capture(d, events)
            env = fw.analyse_capture(out)
            self.assertEqual(len(env["free_windows"]), 1)
            self.assertEqual(env["free_windows"][0]["duration_ns"], 20)
            self.assertEqual(env["free_windows"][0]["duration_us"], 0.02)

    def test_min_free_filter(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            env = fw.analyse_capture(out, min_free_us=600)
            self.assertEqual(len(env["free_windows"]), 1)
            self.assertEqual(env["free_windows"][0]["duration_us"], 4000)
            self.assertEqual(env["data_quality"]["dropped_windows"], 2)
            self.assertAlmostEqual(env["data_quality"]["dropped_total_us"], 1000)

    def test_min_free_excludes_dropped_from_preparing(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware"),
                      meta(300, "Overlap Analysis"), step(0, 0, 10000),
                      dev("MatMul", 1000, 1000, "AI_CORE", 1),
                      free(0, 100), free(3000, 500)]
            out = write_capture(d, events)
            env = fw.analyse_capture(out, min_free_us=200)
            self.assertEqual(env["data_quality"]["preparing"]["windows"], 0)
            self.assertEqual(env["data_quality"]["preparing"]["total_us"], 0)
            self.assertEqual(env["data_quality"]["preparing"]["per_step"], [])

    def test_window_ids_stay_sortable_above_9999(self):
        segments = [(i * 2000, i * 2000 + 1000, 0) for i in range(10000)]
        windows, _, _, _, _ = fw.make_windows(segments, 0.0, 0.0, "test",
                                              None, True, None, [], [])
        self.assertEqual(len(windows), 10000)
        self.assertEqual(windows[0]["id"], "free-00001")
        self.assertEqual(windows[-1]["id"], "free-10000")
        ids = [int(w["id"].split("-", 1)[1]) for w in windows]
        self.assertEqual(ids, sorted(ids))
        self.assertTrue(all(len(w["id"]) == len("free-00001") for w in windows))

    def test_unreadable_trace_caps_confidence(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, [], make_db=True)
            (out / "trace_view.json").write_text(
                "version https://git-lfs.github.com/spec/v1\n", encoding="utf-8")
            env = fw.analyse_capture(out)
            self.assertTrue(env["data_quality"]["degraded"])
            self.assertEqual(env["data_quality"]["confidence"], "medium")
            self.assertEqual(len(env["free_windows"]), 3)

    def test_findings_severity_enum(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            env = fw.analyse_capture(out)
            self.assertTrue(env["findings"])
            for finding in env["findings"]:
                self.assertIn(finding["severity"], {"high", "medium", "low"})

    def test_steps_from_kernel_details(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware"),
                      meta(300, "Overlap Analysis"),
                      dev("MatMul", 0, 3000, "AI_CORE", 1),
                      dev("MatMul", 4000, 1000, "AI_CORE", 1),
                      free(3000, 1000)]
            rows = [{"Step Id": 0, "Start Time(us)": 0, "Duration(us)": 3000},
                    {"Step Id": 0, "Start Time(us)": 4000, "Duration(us)": 1000}]
            out = write_capture(d, events, kernel_rows=rows)
            env = fw.analyse_capture(out)
            self.assertEqual(env["data_quality"]["step_source"], "kernel_details.csv:Step Id")
            self.assertEqual(len(env["free_windows"]), 1)
            self.assertEqual(env["free_windows"][0]["step"], 0)

    def test_no_steps_low_confidence(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware"),
                      meta(300, "Overlap Analysis"),
                      dev("MatMul", 0, 3000, "AI_CORE", 1), free(3000, 500)]
            out = write_capture(d, events)
            env = fw.analyse_capture(out)
            self.assertEqual(env["steps"], [])
            self.assertIsNone(env["free_windows"][0]["step"])
            self.assertEqual(env["data_quality"]["confidence"], "low")

    def test_stream_mode(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware"),
                      step(0, 0, 10000),
                      dev("MatMul", 0, 2000, "AI_CORE", 2),
                      dev("MatMul", 4000, 2000, "AI_CORE", 2),
                      dev("MatMul", 0, 5000, "AI_CORE", 3)]
            out = write_capture(d, events)
            env = fw.analyse_capture(out, stream=2)
            self.assertEqual(env["data_quality"]["window_source"], "device_busy_complement")
            self.assertFalse(env["free_windows"][0]["device_wide"])
            self.assertEqual(env["free_windows"][0]["stream"], 2)
            self.assertEqual(env["free_windows"][0]["duration_us"], 2000)

    def test_cross_check_accepts_preparing_range(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            write_analysis_db(out, [{"step": 0, "free": 4000, "stage": 6000, "preparing": 2000}])
            env = fw.analyse_capture(out)
            self.assertEqual(env["data_quality"]["free_total_check"]["source"],
                             "analysis.db:StepTraceTime")
            self.assertFalse(env["data_quality"]["free_total_check"]["warn"])
            self.assertTrue(env["data_quality"]["free_total_check"]["per_step"][0]["within_range"])

    def test_cross_check_warns_out_of_range(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            write_analysis_db(out, [{"step": 0, "free": 1000, "stage": 6000, "preparing": 0}])
            env = fw.analyse_capture(out)
            self.assertTrue(env["data_quality"]["free_total_check"]["warn"])

    def test_determinism(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            first = fw.analyse_capture(out)
            second = fw.analyse_capture(out)
            self.assertEqual(first["free_windows"], second["free_windows"])
            self.assertEqual(first["data_quality"], second["data_quality"])

    def test_cli_json_and_html(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(Path(d) / "cap", base_events())
            json_path = Path(d) / "out.json"
            html_path = Path(d) / "out.html"
            run = subprocess.run(
                [sys.executable, str(SCRIPT), str(out),
                 "--json", str(json_path), "--out-html", str(html_path)],
                capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["skill"], "kptools-ascend-profiling-free-windows")
            self.assertIn("free_windows", payload)
            self.assertIn("<html", html_path.read_text(encoding="utf-8"))


    def test_cross_step_free_keeps_out_of_step_segments(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(300, "Overlap Analysis"),
                      step(0, 5000, 5000), free(4000, 2000)]
            out = write_capture(d, events)
            env = fw.analyse_capture(out)
            self.assertEqual([(w["start_us"], w["end_us"], w["step"])
                              for w in env["free_windows"]],
                             [(4000.0, 5000.0, None), (5000.0, 6000.0, 0)])
            self.assertAlmostEqual(env["data_quality"]["preparing"]["total_us"]
                                   + sum(w["duration_us"] for w in env["free_windows"]), 2000.0)
            self.assertEqual(env["data_quality"]["dropped_windows"], 0)

    def test_device_filter_is_not_faked_for_trace_source(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            env = fw.analyse_capture(out, device=5)
            self.assertTrue(all(w["device"] is None for w in env["free_windows"]))
            self.assertIn("deviceId", " ".join(env["data_quality"]["degraded"]))

    def test_html_output_is_escaped(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(100, "Ascend Hardware")] + base_ops()
            out = write_capture(d, events, make_db=True)
            evil = "ascend_pytorch_profiler_<img src=x onerror=alert(1)>.db"
            (out / "ascend_pytorch_profiler_0.db").rename(out / evil)
            env = fw.analyse_capture(out)
            markup = fw.render_html(env, "")
            self.assertNotIn("<img src=x", markup)
            self.assertIn("&lt;img", markup)

    def test_communication_pid_defaults_to_busy(self):
        event = {"name": "some_sync_kernel", "args": {}}
        self.assertEqual(fw.classify_kind(event, "communication"), "communication")
        self.assertIsNone(fw.classify_kind({"name": "NOTIFY_WAIT", "args": {}}, "communication"))

    def test_cli_reports_unwritable_output_as_exit_3(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(Path(d) / "cap", base_events())
            run = subprocess.run(
                [sys.executable, str(SCRIPT), str(out),
                 "--json", str(Path(d) / "no_such_dir" / "out.json")],
                capture_output=True, text=True)
            self.assertEqual(run.returncode, 3, run.stderr)
            self.assertNotIn("Traceback", run.stderr)

    def test_overlapping_kernel_detail_steps_are_normalized(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(300, "Overlap Analysis"), free(0, 13000)]
            kernel_rows = [{"Step Id": 0, "Start Time(us)": 0, "Duration(us)": 8000},
                           {"Step Id": 1, "Start Time(us)": 5000, "Duration(us)": 8000}]
            out = write_capture(d, events, kernel_rows=kernel_rows)
            env = fw.analyse_capture(out)
            windows = env["free_windows"]
            self.assertEqual([(w["start_us"], w["end_us"], w["step"]) for w in windows],
                             [(0.0, 5000.0, 0), (5000.0, 13000.0, 1)])
            spans = [(w["start_ns"], w["end_ns"]) for w in windows]
            for i in range(len(spans) - 1):
                self.assertLessEqual(spans[i][1], spans[i + 1][0])
            self.assertEqual(sum(w["duration_us"] for w in windows), 13000.0)
            self.assertTrue(any("互斥" in note for note in env["data_quality"]["degraded"]))

    def test_overlapping_profiler_steps_are_normalized(self):
        with tempfile.TemporaryDirectory() as d:
            events = [meta(1, "Python"), meta(300, "Overlap Analysis"),
                      step(0, 0, 6000), step(1, 5000, 5000), free(0, 10000)]
            out = write_capture(d, events)
            env = fw.analyse_capture(out)
            windows = env["free_windows"]
            self.assertEqual([(w["start_us"], w["end_us"], w["step"]) for w in windows],
                             [(0.0, 5000.0, 0), (5000.0, 10000.0, 1)])
            self.assertEqual(sum(w["duration_us"] for w in windows), 10000.0)

    def test_reduce_inline_counts_as_communication(self):
        event = ev("Reduce_Inline", 0, 10, 100)
        self.assertEqual(fw.classify_kind(event, "ascend hardware"), "communication")
        self.assertEqual(fw.classify_kind(event, ""), "communication")
        ops = fw.extract_ops([event], {})
        self.assertEqual(ops[0]["kind"], "communication")

    def test_cli_stdout_is_gbk_safe(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(Path(d) / "cap", base_events())
            env = dict(__import__("os").environ)
            env["PYTHONIOENCODING"] = "gbk"
            run = subprocess.run([sys.executable, str(SCRIPT), str(out)],
                                 capture_output=True, env=env)
            self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", "replace"))
            self.assertIn("start(us)", run.stdout.decode("gbk", "replace"))


class SkillIntegrityTests(unittest.TestCase):
    def test_frontmatter_references_and_evals(self):
        import re

        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        frontmatter = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        self.assertIsNotNone(frontmatter, "SKILL.md 缺少 frontmatter")
        self.assertIn("name: %s" % SKILL.name, frontmatter.group(1))
        self.assertTrue((SKILL / "references/free-window-definition.md").is_file())
        self.assertTrue((SKILL / "assets/report.css").is_file())
        evals = json.loads((SKILL / "evals/eval_queries.json").read_text(encoding="utf-8"))
        queries = evals["queries"]
        self.assertGreaterEqual(len(queries), 10)
        self.assertGreaterEqual(sum(1 for q in queries if q["should_trigger"]), 6)
        self.assertGreaterEqual(sum(1 for q in queries if not q["should_trigger"]), 4)


if __name__ == "__main__":
    unittest.main()
