"""kptools-ascend-profiling-blank-free 的契约测试（合成 trace/db/profiler_info）。"""

import importlib.util
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/domains/profiling-observability/ascend-bottlenecks/kptools-ascend-profiling-blank-free"
SCRIPT = SKILL / "scripts/blank_free.py"

SPEC = importlib.util.spec_from_file_location("blank_free_mod", SCRIPT)
bf = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bf)

PY = 1
CANN = 2
HW = 100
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


def host_event(name, ts, dur, pid=CANN):
    return ev(name, ts, dur, pid, tid=216)


def step(index, ts, dur):
    return ev("ProfilerStep#%d" % index, ts, dur, PY, tid=149)


def free(ts, dur):
    return ev("Free", ts, dur, OA, tid=0)


def base_meta():
    return [meta(PY, "Python"), meta(CANN, "CANN"), meta(HW, "Ascend Hardware"),
            meta(200, "Communication"), meta(OA, "Overlap Analysis")]


def make_db(path, session=None, steps=None, tasks=None, apis=None):
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE SESSION_TIME_INFO(startTimeNs INTEGER, endTimeNs INTEGER)")
    if session:
        con.execute("INSERT INTO SESSION_TIME_INFO VALUES(?,?)", session)
    con.execute("CREATE TABLE STEP_TIME(id INTEGER, startNs INTEGER, endNs INTEGER)")
    for row in steps or []:
        con.execute("INSERT INTO STEP_TIME VALUES(?,?,?)", row)
    con.execute("CREATE TABLE TASK(startNs INTEGER, endNs INTEGER, deviceId INTEGER, "
                "connectionId INTEGER, globalTaskId INTEGER, globalPid INTEGER, "
                "taskType INTEGER, contextId INTEGER, streamId INTEGER, taskId INTEGER, "
                "modelId INTEGER)")
    for start_ns, end_ns, task_type in tasks or []:
        con.execute("INSERT INTO TASK VALUES(?,?,0,0,NULL,0,?,0,1,0,0)",
                    (start_ns, end_ns, task_type))
    con.execute("CREATE TABLE PYTORCH_API(startNs INTEGER, endNs INTEGER, globalTid INTEGER, "
                "connectionId INTEGER, name TEXT, sequenceNumber INTEGER, fwdThreadId INTEGER, "
                "inputDtypes TEXT, inputShapes TEXT, callchainId INTEGER, type INTEGER)")
    for start_ns, end_ns, name in apis or []:
        con.execute("INSERT INTO PYTORCH_API VALUES(?,?,0,0,?,0,0,NULL,NULL,0,0)",
                    (start_ns, end_ns, name))
    con.commit()
    con.close()


def write_capture(root, events, session=None, db_steps=None, tasks=None, apis=None,
                  profiler=True, trace=True, db=True):
    out = Path(root) / "ASCEND_PROFILER_OUTPUT"
    out.mkdir(parents=True, exist_ok=True)
    if trace:
        (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
    if db:
        make_db(out / "ascend_pytorch_profiler_0.db", session, db_steps, tasks, apis)
    if profiler:
        info = {"config": {"common_config": {"schedule": {"wait": 0, "active": 4}}},
                "start_info": {"freq": 100},
                "end_info": {"collectionTimeEnd": 0},
                "rank_id": 0}
        (out.parent / "profiler_info_0.json").write_text(json.dumps(info), encoding="utf-8")
    return out


def windows_json(path, items):
    Path(path).write_text(json.dumps({"skill": "kptools-ascend-profiling-free-windows",
                                      "schema_version": 1,
                                      "free_windows": items}, ensure_ascii=False), encoding="utf-8")
    return path


def window_item(name, start_us, end_us, step_id=0, stream=None, device_wide=True):
    return {"id": name, "step": step_id, "start_us": start_us, "end_us": end_us,
            "duration_us": end_us - start_us, "stream": stream, "device_wide": device_wide,
            "evidence": ["synthetic:trace"]}


class BlankTests(unittest.TestCase):
    def test_vacuum_idle_ignores_control_tasks(self):
        events = base_meta() + [
            step(0, 0, 10000), step(1, 10000, 10000), free(1000, 1000),
            hw_task("EVENT_WAIT", 1200, 600, task_type="EVENT_WAIT"),
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, session=(0, 20000 * 1000),
                                db_steps=[(0, 0, 10000 * 1000), (1, 10000 * 1000, 20000 * 1000)])
            env = bf.analyse_capture(out)
            window = env["free_windows"][0]
            self.assertTrue(window["is_blank"])
            self.assertEqual(window["blank_type"], "vacuum_idle")
            self.assertEqual(window["blank_confidence"], "high")

    def test_sampling_gap_outside_steps(self):
        events = base_meta() + [step(0, 0, 1000), free(1500, 500)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, session=(0, 5000 * 1000),
                                db_steps=[(0, 0, 1000 * 1000)])
            window = bf.analyse_capture(out)["free_windows"][0]
            self.assertEqual(window["blank_type"], "sampling_gap")
            self.assertEqual(window["blank_subtype"], "outside_steps")

    def test_sampling_gap_trace_missing_db_present(self):
        events = base_meta() + [
            step(0, 0, 10000), step(1, 10000, 10000), free(1000, 1000),
        ]
        tasks = [(1200 * 1000, 1800 * 1000, 237)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, session=(0, 20000 * 1000), tasks=tasks,
                                db_steps=[(0, 0, 10000 * 1000), (1, 10000 * 1000, 20000 * 1000)])
            window = bf.analyse_capture(out)["free_windows"][0]
            self.assertEqual(window["blank_type"], "sampling_gap")
            self.assertEqual(window["blank_subtype"], "trace_missing_db_present")

    def test_clock_offset_from_step_anchor(self):
        events = base_meta() + [
            step(0, 1000, 10000), step(1, 11000, 10000), free(2000, 1000),
        ]
        tasks = [(2200 * 1000, 2800 * 1000, 237)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, session=(0, 30000 * 1000), tasks=tasks,
                                db_steps=[(0, 980 * 1000, 10980 * 1000),
                                          (1, 10980 * 1000, 20980 * 1000)])
            window = bf.analyse_capture(out)["free_windows"][0]
            self.assertEqual(window["blank_type"], "clock_offset")

    def test_clock_offset_from_align_json(self):
        events = base_meta() + [step(0, 0, 10000), free(1000, 1000)]
        tasks = [(1200 * 1000, 1800 * 1000, 237)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, session=(0, 10000 * 1000), tasks=tasks)
            align = Path(d) / "align.json"
            align.write_text(json.dumps({"offset_us": 25.0, "residual_us": 1.0,
                                         "confidence": "high"}), encoding="utf-8")
            window = bf.analyse_capture(out, align_json=str(align))["free_windows"][0]
            self.assertEqual(window["blank_type"], "clock_offset")

    def test_sidecar_missing(self):
        events = base_meta() + [step(0, 0, 10000), free(1000, 1000)]
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "ASCEND_PROFILER_OUTPUT"
            out.mkdir(parents=True)
            (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
            window = bf.analyse_capture(out)["free_windows"][0]
            self.assertEqual(window["blank_type"], "sidecar_missing")
            self.assertEqual(window["blank_confidence"], "low")

    def test_unknown_when_db_events_without_offset(self):
        events = base_meta() + [step(0, 0, 10000), free(1000, 1000)]
        tasks = [(1200 * 1000, 1800 * 1000, 237)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, session=(0, 10000 * 1000), tasks=tasks)
            window = bf.analyse_capture(out)["free_windows"][0]
            self.assertEqual(window["blank_type"], "unknown")
            self.assertEqual(window["blank_subtype"], "db_events_without_offset")

    def test_outside_session(self):
        events = base_meta() + [
            step(0, 1000, 20000), step(1, 21000, 10000), free(1600, 400),
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, session=(0, 1500 * 1000),
                                db_steps=[(0, 1000 * 1000, 21000 * 1000),
                                          (1, 21000 * 1000, 31000 * 1000)])
            window = bf.analyse_capture(out)["free_windows"][0]
            self.assertEqual(window["blank_type"], "sampling_gap")
            self.assertEqual(window["blank_subtype"], "outside_session")

    def test_non_blank_window(self):
        events = base_meta() + [
            step(0, 0, 10000), step(1, 10000, 10000), free(1000, 1000),
            hw_task("MatMul", 1000, 1000),
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, session=(0, 20000 * 1000),
                                db_steps=[(0, 0, 10000 * 1000), (1, 10000 * 1000, 20000 * 1000)])
            window = bf.analyse_capture(out)["free_windows"][0]
            self.assertFalse(window["is_blank"])
            self.assertIsNone(window["blank_type"])

    def test_external_windows_preserve_ids(self):
        events = base_meta() + [step(0, 0, 10000), step(1, 10000, 10000)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, session=(0, 20000 * 1000),
                                db_steps=[(0, 0, 10000 * 1000), (1, 10000 * 1000, 20000 * 1000)])
            path = windows_json(Path(d) / "fw.json", [window_item("custom-1", 1000, 2000)])
            env = bf.analyse_capture(out, free_windows_json=str(path))
            self.assertTrue(env["data_quality"]["windows_from_external"])
            self.assertEqual(env["free_windows"][0]["id"], "custom-1")
            self.assertTrue(env["free_windows"][0]["is_blank"])

    def test_blank_share_warning(self):
        events = base_meta() + [
            step(0, 0, 10000), step(1, 10000, 10000),
            free(1000, 1000), free(3000, 1000), free(5000, 1000),
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, session=(0, 20000 * 1000),
                                db_steps=[(0, 0, 10000 * 1000), (1, 10000 * 1000, 20000 * 1000)])
            env = bf.analyse_capture(out, blank_share_warn_pct=5.0)
            self.assertTrue(env["blank_summary"]["warn"])
            self.assertTrue(any(item["metric"] == "blank_pct" for item in env["findings"]))

    def test_no_trace_marks_undecidable(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, [], session=(0, 10000 * 1000), trace=False)
            path = windows_json(Path(d) / "fw.json", [window_item("w1", 1000, 2000)])
            env = bf.analyse_capture(out, free_windows_json=str(path))
            window = env["free_windows"][0]
            self.assertIsNone(window["is_blank"])
            self.assertEqual(window["blank_type"], "unknown")
            self.assertEqual(window["blank_subtype"], "no_trace")
            self.assertTrue(any(item["severity"] == "high" for item in env["findings"]))

    def test_cli_deterministic_and_html(self):
        events = base_meta() + [
            step(0, 0, 10000), step(1, 10000, 10000), free(1000, 1000),
            hw_task("MatMul", 3000, 500),
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, session=(0, 20000 * 1000),
                                db_steps=[(0, 0, 10000 * 1000), (1, 10000 * 1000, 20000 * 1000)])
            first, second, html = Path(d) / "a.json", Path(d) / "b.json", Path(d) / "a.html"
            for index, target in enumerate((first, second)):
                command = [sys.executable, str(SCRIPT), str(out), "--json", str(target)]
                if index == 0:
                    command += ["--out-html", str(html)]
                proc = subprocess.run(command, capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn("空白 Free 窗口判定", proc.stdout)
            self.assertEqual(json.loads(first.read_text(encoding="utf-8")),
                             json.loads(second.read_text(encoding="utf-8")))
            self.assertIn("<html", html.read_text(encoding="utf-8"))

    def test_comm_memcpy_counts_as_kernel(self):
        events = base_meta() + [
            step(0, 0, 10000), step(1, 10000, 10000), free(1000, 1000),
            ev("Memcpy", 1000, 1000, 200, tid=2),
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, session=(0, 20000 * 1000),
                                db_steps=[(0, 0, 10000 * 1000), (1, 10000 * 1000, 20000 * 1000)])
            window = bf.analyse_capture(out)["free_windows"][0]
            self.assertFalse(window["is_blank"])

    def test_aicpu_custom_name_counts_as_kernel(self):
        events = base_meta() + [
            step(0, 0, 10000), step(1, 10000, 10000), free(1000, 1000),
            hw_task("custom_aicpu_op", 1000, 1000, task_type="AI_CPU"),
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, session=(0, 20000 * 1000),
                                db_steps=[(0, 0, 10000 * 1000), (1, 10000 * 1000, 20000 * 1000)])
            window = bf.analyse_capture(out)["free_windows"][0]
            self.assertFalse(window["is_blank"])

    def test_db_host_api_triggers_sampling_gap(self):
        events = base_meta() + [
            step(0, 0, 10000), step(1, 10000, 10000), free(1000, 1000),
        ]
        apis = [(1200 * 1000, 1800 * 1000, "aten::add")]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, session=(0, 20000 * 1000), apis=apis,
                                db_steps=[(0, 0, 10000 * 1000), (1, 10000 * 1000, 20000 * 1000)])
            window = bf.analyse_capture(out)["free_windows"][0]
            self.assertEqual(window["blank_type"], "sampling_gap")
            self.assertEqual(window["blank_subtype"], "trace_missing_db_present")

    def test_stream_specific_kernel_coverage(self):
        events = base_meta() + [
            step(0, 0, 10000), step(1, 10000, 10000),
            hw_task("MatMul", 1000, 1000, stream=2),
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, session=(0, 20000 * 1000),
                                db_steps=[(0, 0, 10000 * 1000), (1, 10000 * 1000, 20000 * 1000)])
            path = windows_json(Path(d) / "fw.json", [
                window_item("s1", 1000, 2000, stream=1, device_wide=False)])
            window = bf.analyse_capture(out, free_windows_json=str(path))["free_windows"][0]
            self.assertTrue(window["is_blank"])
            path = windows_json(Path(d) / "fw2.json", [
                window_item("s2", 1000, 2000, stream=2, device_wide=False)])
            window = bf.analyse_capture(out, free_windows_json=str(path))["free_windows"][0]
            self.assertFalse(window["is_blank"])

    def test_no_db_but_profiler_info_vacuum_medium(self):
        events = base_meta() + [
            step(0, 0, 10000), step(1, 10000, 10000), free(1000, 1000),
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, profiler=True, db=False)
            window = bf.analyse_capture(out)["free_windows"][0]
            self.assertEqual(window["blank_type"], "vacuum_idle")
            self.assertEqual(window["blank_confidence"], "medium")


    def test_dsa_sqe_task_counts_as_kernel(self):
        events = base_meta() + [
            step(0, 0, 10000), step(1, 10000, 10000), free(1000, 1000),
            hw_task("dsa_sqe_op", 1000, 1000, task_type="DSA_SQE"),
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, session=(0, 20000 * 1000),
                                db_steps=[(0, 0, 10000 * 1000), (1, 10000 * 1000, 20000 * 1000)])
            window = bf.analyse_capture(out)["free_windows"][0]
            self.assertFalse(window["is_blank"])

    def test_malformed_trace_elements_degrade(self):
        events = base_meta() + [step(0, 0, 10000), free(1000, 1000),
                                "not-an-event", 7, None]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, session=(0, 20000 * 1000),
                                db_steps=[(0, 0, 10000 * 1000), (1, 10000 * 1000, 20000 * 1000)])
            env = bf.analyse_capture(out)
            self.assertTrue(any("非对象元素" in note for note in env["data_quality"]["degraded"]))
            self.assertTrue(env["free_windows"])

    def test_unparseable_ts_keeps_report(self):
        events = base_meta() + [step(0, 0, 10000), free(1000, 1000),
                                {"ph": "X", "name": "bad", "ts": "abc", "dur": "1", "pid": HW}]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, session=(0, 20000 * 1000),
                                db_steps=[(0, 0, 10000 * 1000), (1, 10000 * 1000, 20000 * 1000)])
            window_item_json = windows_json(
                Path(d) / "fw.json", [window_item("w1", 1000, 2000)])
            env = bf.analyse_capture(out, free_windows_json=str(window_item_json))
            self.assertTrue(env["free_windows"])

    def test_malformed_profiler_info_does_not_crash(self):
        events = base_meta() + [step(0, 0, 10000), free(1000, 1000)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, profiler=True, db=False)
            (out.parent / "profiler_info_0.json").write_text(json.dumps(["bad"]),
                                                             encoding="utf-8")
            self.assertIsNone(bf.detect_rank(out))
            window = bf.analyse_capture(out)["free_windows"][0]
            self.assertIsNotNone(window)


class SkillIntegrityTests(unittest.TestCase):
    def test_frontmatter_references_and_evals(self):
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        frontmatter = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        self.assertIsNotNone(frontmatter, "SKILL.md 缺少 frontmatter")
        self.assertIn("name: %s" % SKILL.name, frontmatter.group(1))
        self.assertTrue((SKILL / "references/blank-taxonomy.md").is_file())
        self.assertTrue((SKILL / "assets/report.css").is_file())
        evals = json.loads((SKILL / "evals/eval_queries.json").read_text(encoding="utf-8"))
        queries = evals["queries"]
        self.assertGreaterEqual(len(queries), 10)
        self.assertGreaterEqual(sum(1 for query in queries if query["should_trigger"]), 6)
        self.assertGreaterEqual(sum(1 for query in queries if not query["should_trigger"]), 4)


if __name__ == "__main__":
    unittest.main()
