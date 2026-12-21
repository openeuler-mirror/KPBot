"""kptools-ascend-profiling-dispatch-bottleneck 的契约测试（合成 db/trace）。"""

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
SKILL = ROOT / "skills/domains/profiling-observability/ascend-bottlenecks/kptools-ascend-profiling-dispatch-bottleneck"
SCRIPT = SKILL / "scripts/dispatch_bottleneck.py"

SPEC = importlib.util.spec_from_file_location("dispatch_bottleneck_mod", SCRIPT)
db_mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(db_mod)

PY = 1
CANN = 2
HW = 100
OA = 300


def ev(name, ts, dur, pid, tid=1, args=None, cat=None):
    item = {"ph": "X", "name": name, "ts": str(ts), "dur": str(dur), "pid": pid, "tid": tid}
    if args is not None:
        item["args"] = args
    if cat is not None:
        item["cat"] = cat
    return item


def meta(pid, name):
    return {"ph": "M", "name": "process_name", "pid": pid, "args": {"name": name}}


def step(index, ts, dur=10000):
    return ev("ProfilerStep#%d" % index, ts, dur, PY, tid=149)


def node_launch(item, ts, dur=5):
    return ev("Node@launch", ts, dur, CANN, tid=216, args={"item_id": item})


def hw_task(name, ts, dur, task_type="AI_CORE"):
    return ev(name, ts, dur, HW, tid=1, args={"Task Type": task_type, "Physic Stream Id": 1})


def flow(ph, flow_id, ts, tid=149):
    return {"ph": ph, "name": "enqueue_to_dequeue", "id": flow_id, "cat": "async_task_queue",
            "pid": PY, "tid": tid, "ts": str(ts)}


def graph_event(name, ts, dur=10):
    return ev(name, ts, dur, CANN, tid=216)


def computing(ts, dur):
    return ev("Computing", ts, dur, OA, tid=0)


def free(ts, dur):
    return ev("Free", ts, dur, OA, tid=0)


def base_meta():
    return [meta(PY, "Python"), meta(CANN, "CANN"), meta(HW, "Ascend Hardware"),
            meta(OA, "Overlap Analysis")]


def make_db(path, apis, tasks, steps, strings, pytorch=None):
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE STRING_IDS(id INTEGER, value TEXT)")
    for sid, value in strings.items():
        con.execute("INSERT INTO STRING_IDS VALUES(?,?)", (sid, value))
    con.execute("CREATE TABLE CANN_API(startNs INTEGER, endNs INTEGER, type INTEGER, "
                "globalTid INTEGER, connectionId INTEGER, name TEXT)")
    for start, end, typ, tid, conn, name in apis:
        con.execute("INSERT INTO CANN_API VALUES(?,?,?,?,?,?)",
                    (int(start * 1000), int(end * 1000), typ, tid, conn, str(name)))
    con.execute("CREATE TABLE TASK(startNs INTEGER, endNs INTEGER, deviceId INTEGER, "
                "connectionId INTEGER, globalTaskId INTEGER, globalPid INTEGER, "
                "taskType INTEGER, contextId INTEGER, streamId INTEGER, taskId INTEGER, "
                "modelId INTEGER)")
    for start, end, conn in tasks:
        con.execute("INSERT INTO TASK VALUES(?,?,0,?,NULL,0,9,0,1,0,0)",
                    (int(start * 1000), int(end * 1000), conn))
    con.execute("CREATE TABLE PYTORCH_API(startNs INTEGER, endNs INTEGER, globalTid INTEGER, "
                "connectionId INTEGER, name TEXT)")
    for start, end, name_id, name in pytorch or []:
        con.execute("INSERT INTO PYTORCH_API VALUES(?,?,0,0,?)",
                    (int(start * 1000), int(end * 1000), str(name_id)))
    con.execute("CREATE TABLE STEP_TIME(id INTEGER, startNs INTEGER, endNs INTEGER)")
    for sid, start, end in steps:
        con.execute("INSERT INTO STEP_TIME VALUES(?,?,?)",
                    (sid, int(start * 1000), int(end * 1000)))
    con.commit()
    con.close()


def write_capture(root, events, apis=None, tasks=None, steps=None, strings=None,
                  pytorch=None, trace=True, db=True):
    out = Path(root) / "ASCEND_PROFILER_OUTPUT"
    out.mkdir(parents=True, exist_ok=True)
    if trace:
        (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
    if db:
        merged = dict(strings or {})
        for _, _, name_id, name in pytorch or []:
            merged[name_id] = name
        make_db(out / "ascend_pytorch_profiler_0.db", apis or [], tasks or [],
                steps or [(0, 0, 10000)], merged, pytorch)
    (out.parent / "profiler_info_0.json").write_text(
        json.dumps({"rank_id": 0}), encoding="utf-8")
    return out


def free_json(path, items):
    Path(path).write_text(json.dumps({"free_windows": items}), encoding="utf-8")
    return path


class DispatchTests(unittest.TestCase):
    def test_db_pairing_and_pair_rate(self):
        apis = [
            (1000, 1005, 10000, 216, 10, 1),
            (2000, 2010, 10000, 216, 11, 1),
            (3000, 3005, 10000, 216, 13, 1),
            (4000, 4010, 20000, 216, 12, 2),
        ]
        tasks = [(1010, 1020, 10), (2200, 2210, 11), (3100, 3105, 13), (3110, 3115, 13)]
        events = base_meta() + [step(0, 0)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, apis, tasks, strings={1: "launch", 2: "aclrtMemcpyAsync"})
            env = db_mod.analyse_capture(out)
            self.assertEqual(len(env["dispatch_windows"]), 2)
            self.assertAlmostEqual(env["dispatch_windows"][0]["latency_us"], 10.0, places=3)
            self.assertAlmostEqual(env["dispatch_windows"][1]["latency_us"], 200.0, places=3)
            self.assertAlmostEqual(env["pairing"]["pair_rate"], 2.0 / 3.0, places=3)
            self.assertEqual(env["latency_summary"]["excluded"].get("memcpy"), 1)
            self.assertNotIn("launch", env["latency_summary"]["excluded"])

    def test_negative_latency_ratio(self):
        apis = [
            (2000, 2005, 10000, 216, 10, 1),
            (3000, 3005, 10000, 216, 11, 1),
        ]
        tasks = [(1995, 2000, 10), (3010, 3015, 11)]
        events = base_meta() + [step(0, 0)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, apis, tasks, strings={1: "launch"})
            data = db_mod.analyse_capture(out)["latency_summary"]["launch"]
            self.assertAlmostEqual(data["negative_ratio"], 0.5, places=3)
            self.assertEqual(data["samples"], 1)
            self.assertAlmostEqual(data["p50_us"], 10.0, places=3)

    def test_trace_fallback_launch_and_queue(self):
        events = base_meta() + [
            step(0, 0),
            node_launch("op_a", 1000),
            hw_task("op_a", 1010, 10),
            flow("s", 7, 1000), flow("f", 7, 1030),
            flow("s", 8, 2000), flow("f", 8, 2050),
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, db=False)
            env = db_mod.analyse_capture(out)
            self.assertEqual(env["latency_summary"]["source"], "trace")
            self.assertEqual(len(env["dispatch_windows"]), 1)
            self.assertAlmostEqual(env["dispatch_windows"][0]["latency_us"], 10.0, places=3)
            self.assertAlmostEqual(env["latency_summary"]["queue"]["p50_us"], 30.0, places=3)

    def test_repeated_flow_id_pairs_in_time_order(self):
        events = base_meta() + [
            step(0, 0),
            flow("s", 9, 1000), flow("f", 9, 1030),
            flow("s", 9, 2000), flow("f", 9, 2050),
        ]
        with tempfile.TemporaryDirectory() as d:
            env = db_mod.analyse_capture(write_capture(d, events, db=False))
            queue = env["latency_summary"]["queue"]
            self.assertEqual(queue["samples"], 2)
            self.assertAlmostEqual(queue["p50_us"], 30.0, places=3)
            self.assertAlmostEqual(queue["p99_us"], 50.0, places=3)

    def test_graph_mode_and_meta_override(self):
        events = base_meta() + [step(0, 0), graph_event("aclmdlRICaptureTaskUpdateBegin", 1000)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, db=False)
            env = db_mod.analyse_capture(out)
            self.assertEqual(env["mode"]["value"], "graph")
            meta_path = Path(d) / "meta.json"
            meta_path.write_text(json.dumps({"mode": "eager"}), encoding="utf-8")
            env = db_mod.analyse_capture(out, meta_path=str(meta_path))
            self.assertEqual(env["mode"]["value"], "eager")

    def test_overlap_and_free_annotation(self):
        apis = [(1000, 1005, 10000, 216, 10, 1)]
        tasks = [(1010, 1020, 10)]
        events = base_meta() + [step(0, 0), computing(1000, 100), free(1000, 50)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, apis, tasks, strings={1: "launch"})
            path = free_json(Path(d) / "fw.json",
                             [{"id": "fw1", "start_us": 1000, "end_us": 1050}])
            env = db_mod.analyse_capture(out, free_windows_json=str(path))
            window = env["dispatch_windows"][0]
            self.assertAlmostEqual(window["overlap_ratio"], 1.0, places=3)
            self.assertEqual(window["free_window_ids"], ["fw1"])

    def test_p95_warning(self):
        apis = [(1000 + i * 1000, 1005 + i * 1000, 10000, 216, 100 + i, 1) for i in range(20)]
        tasks = [(1200 + i * 1000, 1210 + i * 1000, 100 + i) for i in range(20)]
        events = base_meta() + [step(0, 0)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, apis, tasks, strings={1: "launch"})
            env = db_mod.analyse_capture(out, p95_warn_us=100.0)
            self.assertGreater(env["latency_summary"]["launch"]["p95_us"], 100.0)
            self.assertTrue(any(item["metric"] == "launch_p95" for item in env["findings"]))

    def test_unsupported_without_launch_data(self):
        events = base_meta() + [step(0, 0)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, db=False)
            env = db_mod.analyse_capture(out)
            self.assertEqual(env["dispatch_windows"], [])
            self.assertTrue(any(item["severity"] == "high" for item in env["findings"]))

    def test_cli_deterministic_and_html(self):
        apis = [(1000, 1005, 10000, 216, 10, 1)]
        tasks = [(1010, 1020, 10)]
        events = base_meta() + [step(0, 0)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, apis, tasks, strings={1: "launch"})
            first, second, html = Path(d) / "a.json", Path(d) / "b.json", Path(d) / "a.html"
            for index, target in enumerate((first, second)):
                command = [sys.executable, str(SCRIPT), str(out), "--json", str(target)]
                if index == 0:
                    command += ["--out-html", str(html)]
                proc = subprocess.run(command, capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn("下发瓶颈窗口定位", proc.stdout)
            self.assertEqual(json.loads(first.read_text(encoding="utf-8")),
                             json.loads(second.read_text(encoding="utf-8")))
            self.assertIn("<html", html.read_text(encoding="utf-8"))

    def test_host_api_top(self):
        apis = [(1000, 1005, 10000, 216, 10, 1)]
        tasks = [(1010, 1020, 10)]
        pytorch = [(1000, 1100, 5, "aten::add"), (2000, 2300, 6, "aten::matmul")]
        events = base_meta() + [step(0, 0)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, apis, tasks, strings={1: "launch"},
                                pytorch=pytorch)
            env = db_mod.analyse_capture(out)
            self.assertEqual(env["latency_summary"]["host_api"][0]["api"], "aten::matmul")
            self.assertTrue(env["latency_summary"]["blocking_top"])

    def test_steps_source_from_db(self):
        apis = [(1000, 1005, 10000, 216, 10, 1)]
        tasks = [(1010, 1020, 10)]
        events = base_meta()
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, apis, tasks, strings={1: "launch"})
            env = db_mod.analyse_capture(out)
            self.assertEqual(env["steps"][0]["source"], "ascend_pytorch_profiler_0.db:STEP_TIME")

    def test_host_api_uses_leaf_events(self):
        apis = [(1000, 1005, 10000, 216, 10, 1)]
        tasks = [(1010, 1020, 10)]
        pytorch = [(1000, 2000, 5, "parent_scope"), (1100, 1200, 6, "leaf_op")]
        events = base_meta() + [step(0, 0, 10000)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, apis, tasks, strings={1: "launch"},
                                pytorch=pytorch)
            env = db_mod.analyse_capture(out)
            names = [entry["api"] for entry in env["latency_summary"]["host_api"]]
            self.assertIn("leaf_op", names)
            self.assertNotIn("parent_scope", names)



    def test_graph_hint_aclmdlriexecuteasync(self):
        events = base_meta() + [step(0, 0), graph_event("aclmdlRIExecuteAsync", 1000)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, db=False)
            env = db_mod.analyse_capture(out)
            self.assertEqual(env["mode"]["value"], "graph")

    def test_dsa_sqe_trace_task_counts(self):
        events = base_meta() + [
            step(0, 0),
            node_launch("dsa_op", 1000),
            hw_task("dsa_op", 1010, 10, task_type="DSA_SQE"),
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, db=False)
            env = db_mod.analyse_capture(out)
            self.assertEqual(len(env["dispatch_windows"]), 1)

    def test_trace_excludes_copy_and_comm_tasks(self):
        events = base_meta() + [
            step(0, 0),
            node_launch("memcpy_task", 1000),
            hw_task("memcpy_task", 1010, 10, task_type="PCIE_DMA_SQE"),
            node_launch("hccl_task", 2000),
            hw_task("hccl_task", 2010, 10, task_type="AI_CORE"),
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, db=False)
            env = db_mod.analyse_capture(out)
            self.assertEqual(env["pairing"]["trace"]["excluded_copy_comm"], 2)
            self.assertEqual(env["dispatch_windows"], [])

    def test_per_step_negative_ratio(self):
        apis = [(2000, 2005, 10000, 216, 10, 1),
                (3000, 3005, 10000, 216, 11, 1)]
        tasks = [(1995, 2000, 10), (3010, 3015, 11)]
        events = base_meta() + [step(0, 0)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, apis, tasks, strings={1: "launch"})
            env = db_mod.analyse_capture(out)
            entry = env["latency_summary"]["per_step"][0]
            self.assertEqual(entry["count"], 1)
            self.assertAlmostEqual(entry["p50_us"], 10.0, places=3)
            self.assertAlmostEqual(entry["negative_ratio"], 0.5, places=3)

    def test_missing_percentiles_are_null(self):
        apis = [(1000, 1005, 10000, 216, 10, 1)]
        tasks = [(1010, 1020, 10)]
        events = base_meta() + [step(0, 0)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, apis, tasks, strings={1: "launch"})
            env = db_mod.analyse_capture(out)
            queue = env["latency_summary"]["queue"]
            self.assertEqual(queue["samples"], 0)
            self.assertIsNone(queue["p50_us"])
            self.assertIn("不可用", env["summary"])
        apis = [(2000, 2005, 10000, 216, 10, 1)]
        tasks = [(1995, 2000, 10)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, apis, tasks, strings={1: "launch"})
            env = db_mod.analyse_capture(out)
            launch = env["latency_summary"]["launch"]
            self.assertEqual(launch["samples"], 0)
            self.assertIsNone(launch["p50_us"])
            self.assertAlmostEqual(launch["negative_ratio"], 1.0, places=3)
            self.assertIn("不可用", env["summary"])

    def test_queue_depth_uses_step_window(self):
        events = base_meta() + [
            step(0, 5000, 10000),
            flow("s", 1, 100), flow("f", 1, 1100),
            flow("s", 2, 200), flow("f", 2, 1200),
            flow("s", 3, 6000), flow("f", 3, 6100),
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, db=False)
            env = db_mod.analyse_capture(out)
            self.assertEqual(env["thread_summary"]["queue_depth"]["max"], 1)

    def test_queue_p95_not_p99_warning(self):
        events = base_meta() + [step(0, 0)]
        latencies = [10] * 19 + [152]
        for index, latency in enumerate(latencies):
            start = 1000 + index * 300
            events += [flow("s", 100 + index, start),
                       flow("f", 100 + index, start + latency)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, db=False)
            env = db_mod.analyse_capture(out, p95_warn_us=100.0)
            queue = env["latency_summary"]["queue"]
            self.assertAlmostEqual(queue["p95_us"], 10.0, places=3)
            self.assertAlmostEqual(queue["p99_us"], 152.0, places=3)
            self.assertFalse(any(item["metric"] == "queue_p95" for item in env["findings"]))

    def test_html_escapes_db_api_name(self):
        apis = [(1000, 1005, 10000, 216, 10, 1)]
        tasks = [(1010, 1020, 10)]
        events = base_meta() + [step(0, 0)]
        dangerous = "aclrtLaunchKernel<script>alert(1)</script>"
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, apis, tasks, strings={1: dangerous})
            htmlp = Path(d) / "r.html"
            run = subprocess.run(
                [sys.executable, str(SCRIPT), str(out), "--out-html", str(htmlp)],
                capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            text = htmlp.read_text(encoding="utf-8")
            self.assertNotIn(dangerous, text)
            self.assertIn("&lt;script&gt;", text)

    def test_rank_and_db_rank_validation(self):
        apis = [(1000, 1005, 10000, 216, 10, 1)]
        tasks = [(1010, 1020, 10)]
        events = base_meta() + [step(0, 0)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, apis, tasks, strings={1: "launch"})
            with self.assertRaises(FileNotFoundError):
                db_mod.analyse_capture(out, rank=1)
            (out / "ascend_pytorch_profiler_0.db").rename(
                out / "ascend_pytorch_profiler_1.db")
            env = db_mod.analyse_capture(out)
            self.assertTrue(any("不一致" in item
                                for item in env["data_quality"]["degraded"]))

    def test_malformed_inputs_degrade(self):
        events = [meta(PY, "Python"), "not-an-event", 7, None,
                  {"ph": "X", "name": "Node@launch", "pid": CANN, "ts": "1000",
                   "dur": "5", "args": ["bad"]}]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, db=False)
            (out.parent / "profiler_info_0.json").write_text(json.dumps(["bad"]),
                                                             encoding="utf-8")
            env = db_mod.analyse_capture(out)
            self.assertTrue(any("非对象元素" in item
                                for item in env["data_quality"]["degraded"]))
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, db=False)
            (out / "trace_view.json").write_text(json.dumps({"not": "a-list"}),
                                                 encoding="utf-8")
            env = db_mod.analyse_capture(out)
            self.assertTrue(any("不是事件数组" in item
                                for item in env["data_quality"]["degraded"]))


    def test_hidden_ratio_null_without_computing(self):
        apis = [(1000, 1005, 10000, 216, 10, 1)]
        tasks = [(1010, 1020, 10)]
        events = [meta(PY, "Python"), step(0, 0)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, apis, tasks, strings={1: "launch"})
            env = db_mod.analyse_capture(out)
            self.assertIsNone(env["latency_summary"]["hidden_ratio"])
            self.assertTrue(any("hidden_ratio" in item
                                for item in env["data_quality"]["degraded"]))
            self.assertIn("不可用", env["summary"])

    def test_hidden_ratio_with_computing(self):
        apis = [(1000, 1005, 10000, 216, 10, 1)]
        tasks = [(1010, 1020, 10)]
        events = base_meta() + [step(0, 0), computing(1000, 100)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, apis, tasks, strings={1: "launch"})
            env = db_mod.analyse_capture(out)
            self.assertAlmostEqual(env["latency_summary"]["hidden_ratio"], 1.0, places=3)


class SkillIntegrityTests(unittest.TestCase):
    def test_frontmatter_references_and_evals(self):
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        frontmatter = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        self.assertIsNotNone(frontmatter, "SKILL.md 缺少 frontmatter")
        self.assertIn("name: %s" % SKILL.name, frontmatter.group(1))
        self.assertTrue((SKILL / "references/dispatch-metrics.md").is_file())
        self.assertTrue((SKILL / "assets/report.css").is_file())
        evals = json.loads((SKILL / "evals/eval_queries.json").read_text(encoding="utf-8"))
        queries = evals["queries"]
        self.assertGreaterEqual(len(queries), 10)
        self.assertGreaterEqual(sum(1 for query in queries if query["should_trigger"]), 6)
        self.assertGreaterEqual(sum(1 for query in queries if not query["should_trigger"]), 4)


if __name__ == "__main__":
    unittest.main()
