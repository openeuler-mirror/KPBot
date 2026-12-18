"""kptools-ascend-profiling-free-window-stats 的契约测试（合成窗口/trace）。"""

import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/domains/profiling-observability/ascend-free-window/kptools-ascend-profiling-free-window-stats"
SCRIPT = SKILL / "scripts/free_window_stats.py"

SPEC = importlib.util.spec_from_file_location("free_window_stats_mod", SCRIPT)
fs = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fs)

PY = 1
OA = 300


def ev(name, ts, dur, pid, tid=1, args=None):
    item = {"ph": "X", "name": name, "ts": str(ts), "dur": str(dur), "pid": pid, "tid": tid}
    if args is not None:
        item["args"] = args
    return item


def meta(pid, name):
    return {"ph": "M", "name": "process_name", "pid": pid, "args": {"name": name}}


def step(index, ts=0, dur=200000):
    return ev("ProfilerStep#%d" % index, ts, dur, PY)


def free_event(ts, dur):
    return ev("Free", ts, dur, OA)


def hw_task(name, ts, dur):
    return ev(name, ts, dur, 100, args={"Task Type": "AI_CORE", "Physic Stream Id": 1})


def write_capture(root, events):
    out = Path(root) / "ASCEND_PROFILER_OUTPUT"
    out.mkdir(parents=True, exist_ok=True)
    (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
    return out


def win(name, start_us, duration_us, step_id=0, stream=None, free_class=None):
    item = {"id": name, "step": step_id, "start_us": start_us, "end_us": start_us + duration_us,
            "duration_us": duration_us, "stream": stream, "device_wide": stream is None,
            "evidence": ["synthetic"]}
    if free_class is not None:
        item["free_class"] = free_class
    return item


def windows_json(path, windows):
    Path(path).write_text(json.dumps({"free_windows": windows}), encoding="utf-8")
    return path


def base_events():
    return [meta(PY, "Python"), meta(OA, "Overlap Analysis"), step(0)]


class StatsTests(unittest.TestCase):
    def test_percentiles_and_histogram(self):
        windows = [win("w%d" % index, index * 1000, value, free_class="dispatch")
                   for index, value in enumerate([1, 2, 3, 4, 5, 6, 7, 8, 9, 100])]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            path = windows_json(Path(d) / "fw.json", windows)
            env = fs.analyse_capture(out, free_windows_json=str(path))
            overall = env["statistics"]["overall"]
            self.assertEqual(overall["n"], 10)
            self.assertAlmostEqual(overall["p50_us"], 5.5, places=3)
            self.assertAlmostEqual(overall["max_us"], 100.0, places=3)
            self.assertEqual(sum(bin["count"] for bin in overall["histogram"]), 10)

    def test_pareto_and_gini(self):
        windows = [win("w%d" % index, index * 1000, value, free_class="comm")
                   for index, value in enumerate([1, 1, 1, 1, 96])]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            path = windows_json(Path(d) / "fw.json", windows)
            env = fs.analyse_capture(out, free_windows_json=str(path))
            pareto = env["statistics"]["overall"]["pareto"]
            self.assertAlmostEqual(pareto["top_shares_pct"]["1"], 96.0, places=1)
            self.assertAlmostEqual(pareto["top_shares_pct"]["10"], 100.0, places=1)
            self.assertGreater(pareto["gini"], 0.5)

    def test_periodicity_detects_lag4(self):
        durations = [1, 2, 3, 4] * 20
        windows = [win("w%d" % index, index * 1000, value, free_class="comm")
                   for index, value in enumerate(durations)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            path = windows_json(Path(d) / "fw.json", windows)
            env = fs.analyse_capture(out, free_windows_json=str(path), max_lag=20)
            row = env["periodicity"]["by_class_step"][0]
            self.assertEqual(row["class"], "comm")
            self.assertTrue(any(peak["lag"] == 4 and peak["significant"]
                                for peak in row["peaks"]))
            self.assertEqual(env["periodicity"]["summary"], "significant")

    def test_step_boundary_not_period(self):
        windows = []
        for step_id in (0, 1):
            for index in range(20):
                windows.append(win("s%d-%d" % (step_id, index),
                                   step_id * 100000 + index * 1000,
                                   (index * 7 % 5) + 1, step_id=step_id,
                                   free_class="dispatch"))
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, [meta(PY, "Python"), meta(OA, "Overlap Analysis"),
                                    step(0, 0, 100000), step(1, 100000, 100000)])
            path = windows_json(Path(d) / "fw.json", windows)
            env = fs.analyse_capture(out, free_windows_json=str(path), max_lag=50)
            for row in env["periodicity"]["by_class_step"]:
                self.assertLessEqual(row["max_lag"], 10)
                self.assertFalse(any(peak["lag"] == 20 for peak in row["peaks"]))

    def test_clusters(self):
        windows = [win("w%d" % index, index * 1000, value, free_class="aicpu")
                   for index, value in enumerate([1, 1, 10, 10, 100, 100])]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            path = windows_json(Path(d) / "fw.json", windows)
            env = fs.analyse_capture(out, free_windows_json=str(path), clusters=3)
            clusters = env["statistics"]["overall"]["clusters"]
            self.assertEqual(len(clusters), 3)
            self.assertEqual([entry["count"] for entry in clusters], [2, 2, 2])

    def test_five_class_grouping(self):
        labels = ["dispatch", "comm", "h2d", "aicpu", "else"]
        windows = [win("w%d" % index, index * 1000, 10 + index, free_class=label)
                   for index, label in enumerate(labels)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            path = windows_json(Path(d) / "fw.json", windows)
            env = fs.analyse_capture(out, free_windows_json=str(path))
            classes = [entry["class"] for entry in env["statistics"]["by_class"]]
            self.assertEqual(classes, labels)
            self.assertEqual(env["data_quality"]["labeled_windows"], 5)
            self.assertEqual(env["data_quality"]["unlabeled_windows"], 0)

    def test_unlabeled_and_single_window(self):
        windows = [win("w1", 1000, 10)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            path = windows_json(Path(d) / "fw.json", windows)
            env = fs.analyse_capture(out, free_windows_json=str(path))
            self.assertEqual(env["statistics"]["by_class"][0]["class"], "unlabeled")
            self.assertTrue(any(item["metric"] == "unlabeled_windows" for item in env["findings"]))
            self.assertTrue(any(item["metric"] == "window_count" for item in env["findings"]))
            self.assertEqual(env["data_quality"]["confidence"], "medium")

    def test_empty_windows(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            env = fs.analyse_capture(out)
            self.assertEqual(env["statistics"]["overall"]["n"], 0)
            self.assertTrue(any(item["severity"] == "high" for item in env["findings"]))

    def test_ids_and_phase(self):
        windows = [win("custom-1", 1000, 10, free_class="dispatch")]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            path = windows_json(Path(d) / "fw.json", windows)
            phase = Path(d) / "phase.json"
            phase.write_text(json.dumps({"0": "prefill"}), encoding="utf-8")
            env = fs.analyse_capture(out, free_windows_json=str(path), phase_json=str(phase))
            self.assertEqual(env["free_windows"][0]["id"], "custom-1")
            self.assertEqual(env["statistics"]["by_phase"][0]["value"], "prefill")

    def test_cli_deterministic_and_html(self):
        windows = [win("w%d" % index, index * 1000, value, free_class="dispatch")
                   for index, value in enumerate([1, 2, 3, 4])]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            path = windows_json(Path(d) / "fw.json", windows)
            first, second, html = Path(d) / "a.json", Path(d) / "b.json", Path(d) / "a.html"
            for index, target in enumerate((first, second)):
                command = [sys.executable, str(SCRIPT), str(out), "--free-windows-json",
                           str(path), "--json", str(target)]
                if index == 0:
                    command += ["--out-html", str(html)]
                proc = subprocess.run(command, capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn("Free 窗口统计画像", proc.stdout)
            self.assertEqual(json.loads(first.read_text(encoding="utf-8")),
                             json.loads(second.read_text(encoding="utf-8")))
            self.assertIn("<html", html.read_text(encoding="utf-8"))

    def test_chinese_class_aliases_and_dimensions(self):
        windows = [
            win("w1", 1000, 10, step_id=0, stream=1, free_class="下发"),
            win("w2", 2000, 20, step_id=1, stream=2, free_class="通信"),
            win("w3", 3000, 30, step_id=1, stream=2, free_class="H2D"),
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, [meta(PY, "Python"), meta(OA, "Overlap Analysis"),
                                    step(0, 0, 100000), step(1, 100000, 100000)])
            path = windows_json(Path(d) / "fw.json", windows)
            env = fs.analyse_capture(out, free_windows_json=str(path))
            classes = [entry["class"] for entry in env["statistics"]["by_class"]]
            self.assertEqual(classes, ["dispatch", "comm", "h2d"])
            self.assertEqual([entry["value"] for entry in env["statistics"]["by_step"]], [0, 1])
            self.assertEqual([entry["value"] for entry in env["statistics"]["by_stream"]], [1, 2])

    def test_derived_windows_are_unlabeled(self):
        events = base_events() + [free_event(1000, 100),
                                hw_task("op", 500, 10)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            env = fs.analyse_capture(out)
            self.assertFalse(env["data_quality"]["windows_from_external"])
            self.assertEqual(env["free_windows"][0]["free_class"], "unlabeled")
            self.assertEqual(env["data_quality"]["confidence"], "medium")

    def test_constant_durations_no_periodicity(self):
        windows = [win("w%d" % index, index * 1000, 5, free_class="dispatch")
                   for index in range(20)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            path = windows_json(Path(d) / "fw.json", windows)
            env = fs.analyse_capture(out, free_windows_json=str(path))
            self.assertEqual(env["periodicity"]["by_class_step"], [])
            self.assertEqual(env["periodicity"]["summary"], "none")

    def test_min_free_us_filter(self):
        windows = [win("small", 1000, 1, free_class="dispatch"),
                   win("large", 2000, 10, free_class="dispatch")]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            path = windows_json(Path(d) / "fw.json", windows)
            env = fs.analyse_capture(out, free_windows_json=str(path), min_free_us=5)
            self.assertEqual(env["statistics"]["overall"]["n"], 1)
            self.assertEqual(env["free_windows"][0]["id"], "large")

    def test_min_free_us_filters_all_external_windows(self):
        windows = [win("small", 1000, 1, free_class="dispatch"),
                   win("small2", 2000, 2, free_class="dispatch")]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            path = windows_json(Path(d) / "fw.json", windows)
            env = fs.analyse_capture(out, free_windows_json=str(path), min_free_us=100)
            self.assertEqual(env["statistics"]["overall"]["n"], 0)
            self.assertTrue(any(item["rule"] == "no_window" for item in env["findings"]))
            self.assertEqual(env["data_quality"]["window_source"], "external:free_windows_json")

    def test_aicpu_and_dsa_busy_counted_for_complement(self):
        events = [meta(PY, "Python"),
                  ev("aicpu_op", 0, 1000, 100, args={"Task Type": "AI_CPU"}),
                  ev("dsa_op", 2000, 1000, 100, args={"Task Type": "DSA_SQE"})]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            env = fs.analyse_capture(out)
            self.assertTrue(env["free_windows"])
            self.assertEqual(len(env["free_windows"]), 1)
            self.assertAlmostEqual(env["free_windows"][0]["duration_us"], 1000.0)
            self.assertIn("device_busy_complement", env["data_quality"]["window_source"])

    def test_rank_mismatch_and_unverifiable(self):
        events = base_events()
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            (out.parent / "profiler_info_0.json").write_text(
                json.dumps({"rank_id": 0}), encoding="utf-8")
            with self.assertRaises(FileNotFoundError):
                fs.analyse_capture(out, rank=1)
            run = subprocess.run([sys.executable, str(SCRIPT), str(out), "--rank", "1"],
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 3, run.stderr)
            self.assertIn("rank=1", run.stderr)
            (out.parent / "profiler_info_0.json").unlink()
            env = fs.analyse_capture(out, rank=2)
            self.assertTrue(any("无法核实 rank" in item for item in env["data_quality"]["degraded"]))

    def test_stream_scope_filters_external_windows(self):
        windows = [win("s1", 1000, 10, stream=1, free_class="dispatch"),
                   win("s2", 2000, 10, stream=2, free_class="dispatch"),
                   win("wide", 3000, 10, stream=None, free_class="dispatch")]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            path = windows_json(Path(d) / "fw.json", windows)
            env = fs.analyse_capture(out, free_windows_json=str(path), stream=1)
            self.assertEqual([w["id"] for w in env["free_windows"]], ["s1", "wide"])
            self.assertTrue(any("过滤外部窗口" in item for item in env["data_quality"]["degraded"]))
            env = fs.analyse_capture(out, free_windows_json=str(path))
            self.assertEqual(len(env["free_windows"]), 3)

    def test_scope_unconfirmed_degrades_when_untagged(self):
        windows = [win("wide1", 1000, 10), win("wide2", 2000, 10)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            path = windows_json(Path(d) / "fw.json", windows)
            env = fs.analyse_capture(out, free_windows_json=str(path), stream=3)
            self.assertEqual(len(env["free_windows"]), 2)
            self.assertTrue(any("范围无法确认" in item for item in env["data_quality"]["degraded"]))

    def test_disjoint_external_windows_fallback(self):
        windows = [win("before", 1000, 10), win("after", 5000, 10)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, [meta(PY, "Python"), meta(OA, "Overlap Analysis"),
                                    step(0, 0, 100)])
            path = windows_json(Path(d) / "fw.json", windows)
            env = fs.analyse_capture(out, free_windows_json=str(path))
            self.assertFalse(env["data_quality"]["windows_from_external"])
            self.assertTrue(any("无任何窗口相交" in item for item in env["data_quality"]["degraded"]))
            partial = [win("before", 1000, 10), win("inside", 50, 10)]
            path = windows_json(Path(d) / "fw2.json", partial)
            env = fs.analyse_capture(out, free_windows_json=str(path))
            self.assertEqual([w["id"] for w in env["free_windows"]], ["inside"])
            self.assertTrue(any("无交集的外部窗口" in item for item in env["data_quality"]["degraded"]))

    def test_html_and_markdown_escape_external_ids(self):
        windows = [win("<script>alert(1)</script>", 1000, 10)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            path = windows_json(Path(d) / "fw.json", windows)
            env = fs.analyse_capture(out, free_windows_json=str(path))
            markup = fs.render_html(env, "")
            self.assertNotIn("<script>", markup)
            self.assertIn("&lt;script&gt;", markup)
            text = fs.render_markdown(env)
            self.assertNotIn("<script>alert", text)

    def test_unusable_input_exit_3_but_sidecar_degrades(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "ASCEND_PROFILER_OUTPUT"
            out.mkdir(parents=True)
            (out / "trace_view.json").write_text("{ not json", encoding="utf-8")
            with self.assertRaises(FileNotFoundError):
                fs.analyse_capture(out)
            run = subprocess.run([sys.executable, str(SCRIPT), str(out)],
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 3, run.stderr)
            self.assertNotIn("Traceback", run.stderr)
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "ASCEND_PROFILER_OUTPUT"
            out.mkdir(parents=True)
            (out / "trace_view.json").write_text("{ not json", encoding="utf-8")
            (out / "task_time.csv").write_text(
                "task_start(us),task_stop(us),kernel_name,kernel_type\n0,100,op,AI_CORE\n",
                encoding="utf-8")
            env = fs.analyse_capture(out)
            self.assertTrue(any("解析失败" in item for item in env["data_quality"]["degraded"]))

    def test_malformed_trace_elements_degrade(self):
        events = [meta(PY, "Python"), step(0), "not-an-event", 7, None,
                  {"ph": "X", "name": "bad", "ts": "abc", "dur": "1", "pid": OA}]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            path = windows_json(Path(d) / "fw.json", [win("w1", 1000, 10)])
            env = fs.analyse_capture(out, free_windows_json=str(path))
            self.assertTrue(any("非对象元素" in item for item in env["data_quality"]["degraded"]))
            self.assertEqual(env["statistics"]["overall"]["n"], 1)

    def test_malformed_profiler_info_does_not_crash(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, base_events())
            (out.parent / "profiler_info_0.json").write_text(json.dumps([1, 2]),
                                                              encoding="utf-8")
            self.assertIsNone(fs.detect_rank(out))

    def test_external_window_type_mismatch_degrades(self):
        windows = [
            {"id": "ok", "step": 0, "start_ns": 1000000, "end_ns": 2000000,
             "stream": None, "evidence": ["synthetic"]},
            {"id": "strstep", "step": "warmup", "start_ns": 3000000, "end_ns": 4000000,
             "stream": None, "evidence": ["synthetic"]},
            {"id": "dictstep", "step": {"a": 1}, "phase": {"b": 2},
             "start_ns": 5000000, "end_ns": 6000000, "stream": None, "evidence": ["synthetic"]},
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, [meta(PY, "Python"), meta(OA, "Overlap Analysis"),
                                    step(0, 0, 10000)])
            path = windows_json(Path(d) / "fw.json", windows)
            env = fs.analyse_capture(out, free_windows_json=str(path))
            self.assertEqual(env["statistics"]["overall"]["n"], 3)
            loaded = fs.load_free_windows(str(path), [])
            by_id = {w["id"]: w for w in loaded}
            self.assertIsNone(by_id["dictstep"]["step"])
            self.assertEqual(by_id["dictstep"]["phase"], "unknown")
            self.assertIsNone(by_id["strstep"]["step"])


class SkillIntegrityTests(unittest.TestCase):
    def test_frontmatter_references_and_evals(self):
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        frontmatter = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        self.assertIsNotNone(frontmatter, "SKILL.md 缺少 frontmatter")
        self.assertIn("name: %s" % SKILL.name, frontmatter.group(1))
        self.assertTrue((SKILL / "references/stat-methods.md").is_file())
        self.assertTrue((SKILL / "assets/report.css").is_file())
        evals = json.loads((SKILL / "evals/eval_queries.json").read_text(encoding="utf-8"))
        queries = evals["queries"]
        self.assertGreaterEqual(len(queries), 10)
        self.assertGreaterEqual(sum(1 for query in queries if query["should_trigger"]), 6)
        self.assertGreaterEqual(sum(1 for query in queries if not query["should_trigger"]), 4)


if __name__ == "__main__":
    unittest.main()
