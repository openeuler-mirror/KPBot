"""kptools-ascend-profiling-timeline-align 的契约测试。"""

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SKILL = ROOT / "skills/domains/profiling-observability/ascend-trace-core/kptools-ascend-profiling-timeline-align"
SCRIPT = SKILL / "scripts/timeline_align.py"

SPEC = importlib.util.spec_from_file_location("timeline_align_mod", SCRIPT)
ta = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ta)


def meta(pid, name):
    return {"ph": "M", "name": "process_name", "pid": pid, "args": {"name": name}}


def step(index, start_us, dur_us):
    return {"ph": "X", "name": "ProfilerStep#%d" % index, "pid": 1, "tid": 1,
            "ts": str(start_us), "dur": str(dur_us), "cat": "cpu_op"}


def deq(start_us, dur_us=2, pid=149, tid=216):
    return {"ph": "X", "cat": "dequeue", "name": "Dequeue@task", "pid": pid, "tid": tid,
            "ts": str(start_us), "dur": str(dur_us), "args": {}}


def dev(name, start_us, dur_us=1, pid=100, task_type="AI_CORE"):
    return {"ph": "X", "name": name, "pid": pid, "tid": 1, "ts": str(start_us),
            "dur": str(dur_us), "args": {"Task Type": task_type}}


def write_capture(root, events, rank=0, info=None, write_trace=True):
    out = Path(root) / "ASCEND_PROFILER_OUTPUT"
    out.mkdir(parents=True, exist_ok=True)
    if write_trace:
        (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
    if info is not None:
        (out.parent / ("profiler_info_%s.json" % rank)).write_text(json.dumps(info), encoding="utf-8")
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


def win(start_us, end_us, **extra):
    spec = {"start_ns": int(start_us * 1000), "end_ns": int(end_us * 1000), "step": 0}
    spec.update(extra)
    return spec


def info(rank=0, start_cnt=62057965331851, start_monotonic=620546815178110,
         collection_end=1790064745623709967, monotonic_end=620553282488937):
    return {"rank_id": rank,
            "start_info": {"syscnt_enable": True, "freq": 100, "start_cnt": start_cnt,
                           "start_monotonic": start_monotonic},
            "end_info": {"collectionTimeEnd": collection_end, "MonotonicTimeEnd": monotonic_end}}


class AlignTests(unittest.TestCase):
    def test_known_offset(self):
        events = [meta(149, "Python"), meta(100, "Ascend Hardware"),
                  step(0, 0, 30000)]
        for index in range(20):
            dequeue = 1000 + index * 1000
            events.append(deq(dequeue))
            events.append(dev("task_%d" % index, dequeue + 2 + 100 + (index % 3)))
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 30000)])
            env = ta.analyse(out, jp)
            offset = env["alignment"]["offset_us"]
            self.assertIsNotNone(offset)
            self.assertAlmostEqual(offset, 100.0, delta=3.0)
            self.assertFalse(env["alignment"]["drift_applied"])

    def test_known_drift(self):
        events = [meta(149, "Python"), meta(100, "Ascend Hardware"), step(0, 0, 250000)]
        for index in range(120):
            start = index * 2000
            events.append(deq(start))
            drift_us = 100e-6 * start
            events.append(dev("task_%d" % index, start + 2 + 50 + drift_us + 2))
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 250000)])
            env = ta.analyse(out, jp, min_span_us=100000)
            self.assertTrue(env["alignment"]["drift_applied"])
            self.assertAlmostEqual(env["alignment"]["drift_ppm"], 100.0, delta=20.0)
            self.assertAlmostEqual(env["alignment"]["offset_us"], 52.0, delta=8.0)

    def test_short_span_drift_not_measurable(self):
        events = [meta(149, "Python"), meta(100, "Ascend Hardware"), step(0, 0, 20000)]
        for index in range(30):
            start = index * 500
            events.append(deq(start))
            events.append(dev("task_%d" % index, start + 2 + 10))
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 20000)])
            env = ta.analyse(out, jp)
            self.assertFalse(env["alignment"]["drift_applied"])
            self.assertEqual(env["alignment"]["drift_ppm"], 0.0)

    def test_no_anchor_degrades(self):
        events = [meta(149, "Python"), step(0, 0, 10000)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 10000)])
            env = ta.analyse(out, jp)
            self.assertIsNone(env["alignment"]["offset_us"])
            self.assertEqual(env["data_quality"]["confidence"], "low")
            self.assertTrue(any(item["rule"] == "no_anchor" for item in env["findings"]))

    def test_no_offset_keeps_original_windows(self):
        events = [meta(149, "Python"), meta(100, "Ascend Hardware"), step(0, 0, 10000)]
        for index in range(5):
            start = 1000 + index * 1000
            events.append(deq(start))
            events.append(dev("task_%d" % index, start + 2 + 10))
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 10000)])
            windows = json.loads(Path(jp).read_text(encoding="utf-8"))["free_windows"]
            host = [(500_000, 1_500_000), (2_500_000, 3_500_000)]
            result = ta.free_alignment(windows, host, None, 0.0, False, 0)
            self.assertIsNone(result["shift_us"])
            self.assertIsNone(result["host_activity_coverage_after"])
            self.assertIsNone(result["coverage_delta"])
            self.assertEqual(result["windows_shifted"], 0)
            self.assertAlmostEqual(result["host_activity_coverage_before"], 0.2)
            self.assertNotIn("aligned_start_ns", windows[0])

    def test_offset_source_profiler_info_unavailable_clears_offset(self):
        events = [meta(149, "Python"), meta(100, "Ascend Hardware"), step(0, 0, 30000)]
        for index in range(20):
            start = 1000 + index * 1000
            events.append(deq(start))
            events.append(dev("task_%d" % index, start + 2 + 10))
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, info={"rank_id": 0})
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 30000)])
            env = ta.analyse(out, jp, offset_source="profiler_info")
            self.assertIsNone(env["alignment"]["offset_us"])
            self.assertEqual(env["ranks"][0]["host_device"]["method"], "profiler_info_unavailable")
            self.assertTrue(env["ranks"][0]["host_device"]["requested_source_unavailable"])

    def test_drift_coverage_after_uses_aligned_windows(self):
        windows = [{"id": "w1", "start_ns": 0, "end_ns": 1000},
                   {"id": "w2", "start_ns": 1_000_000_000, "end_ns": 1_000_001_000}]
        host = [(0, 1000), (1_000_000_000 - 100_000, 1_000_000_000 - 100_000 + 1000)]
        result = ta.free_alignment(windows, host, 0, 100.0, True, 0)
        self.assertTrue(result["drift_applied"])
        self.assertAlmostEqual(result["host_activity_coverage_after"], 1.0)

    def test_step_anchor_rejects_out_of_step_task(self):
        events = [meta(149, "Python"), meta(100, "Ascend Hardware")]
        device_rows = [{"start_ns": 250_000, "end_ns": 260_000, "name": "t", "task_type": "AI_CORE"}]
        steps = [{"id": 0, "start_ns": 0, "end_ns": 100_000}]
        self.assertEqual(ta.step_anchor_gaps(events, {}, device_rows, steps), [])
        steps = [{"id": 0, "start_ns": 0, "end_ns": 300_000}]
        gaps = ta.step_anchor_gaps(events, {}, device_rows, steps)
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0][1], 250_000)

    def test_malformed_trace_elements_degrade(self):
        events = [meta(149, "Python"), meta(100, "Ascend Hardware"), step(0, 0, 10000),
                  "not-an-event", 5, None]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 10000)])
            env = ta.analyse(out, jp)
            self.assertTrue(any("非对象元素" in item for item in env["data_quality"]["degraded"]))

    def test_malformed_profiler_info_does_not_crash(self):
        events = [meta(149, "Python"), step(0, 0, 10000)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, info=info())
            (out.parent / "profiler_info_0.json").write_text(json.dumps([1, 2]),
                                                             encoding="utf-8")
            self.assertIsNone(ta.detect_rank(out))
            env = ta.analyse(out)
            self.assertEqual(env["data_quality"]["counters"]["captures"], 1)

    def test_free_windows_json_nonobject_entry_degrades(self):
        events = [meta(149, "Python"), meta(100, "Ascend Hardware"), step(0, 0, 10000)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = Path(d) / "fw.json"
            jp.write_text(json.dumps({"free_windows": ["not-a-window"]}), encoding="utf-8")
            env = ta.analyse(out, str(jp))
            self.assertTrue(any("非对象条目" in item for item in env["data_quality"]["degraded"]))

    def test_missing_rank_errors_for_direct_capture(self):
        events = [meta(149, "Python"), step(0, 0, 10000)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rank=0, info=info(0))
            with self.assertRaises(FileNotFoundError):
                ta.analyse(out, rank=1)
            run = subprocess.run(
                [sys.executable, str(SCRIPT), str(out), "--rank", "1"],
                capture_output=True, text=True)
            self.assertEqual(run.returncode, 3, run.stderr)
            self.assertIn("rank=1", run.stderr)
            self.assertNotIn("Traceback", run.stderr)


    def test_profiler_info_only(self):
        events = [meta(149, "Python"), step(0, 0, 10000)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, info=info())
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 10000)])
            env = ta.analyse(out, jp)
            self.assertIsNone(env["alignment"]["offset_us"])
            clock = env["data_quality"]["clock_domains"]
            self.assertEqual(clock["domain"], "syscnt_vs_monotonic")
            self.assertAlmostEqual(clock["domain_offset_us"], 32838140.4, delta=1.0)

    def test_profiler_info_domain_not_applied(self):
        events = [meta(149, "Python"), meta(100, "Ascend Hardware"), step(0, 0, 30000)]
        for index in range(20):
            start = 1000 + index * 1000
            events.append(deq(start))
            events.append(dev("task_%d" % index, start + 2 + 10))
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, info=info())
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 30000)])
            env = ta.analyse(out, jp)
            self.assertAlmostEqual(env["alignment"]["offset_us"], 10.0, delta=3.0)
            self.assertFalse(env["data_quality"]["clock_domains"]["trace_compatible"])
            self.assertTrue(any(item["rule"] == "profiler_info_syscnt" for item in env["findings"]))

    def test_offset_source_profiler_info_forced(self):
        events = [meta(149, "Python"), meta(100, "Ascend Hardware"), step(0, 0, 30000)]
        for index in range(20):
            start = 1000 + index * 1000
            events.append(deq(start))
            events.append(dev("task_%d" % index, start + 2 + 10))
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, info=info())
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 30000)])
            env = ta.analyse(out, jp, offset_source="profiler_info")
            self.assertAlmostEqual(env["alignment"]["offset_us"], 32838140.4, delta=1.0)
            self.assertEqual(env["data_quality"]["offset_source"], "profiler_info")
            self.assertTrue(any(item["rule"] == "profiler_info_forced" for item in env["findings"]))

    def test_rank_alignment_outlier_robust(self):
        ref = [{"id": index, "start_ns": index * 20_000_000} for index in range(6)]
        rank = [{"id": index, "start_ns": index * 20_000_000 + (-5000 if index == 0 else 5) * 1000}
                for index in range(6)]
        result = ta.rank_alignment(rank, ref, 1)
        self.assertAlmostEqual(result["offset_us"], 5.0, delta=0.1)
        self.assertEqual(result["outliers"], 1)
        self.assertGreaterEqual(result["matched_steps"], 6)

    def test_rank_alignment_drift(self):
        ref = [{"id": index, "start_ns": index * 40_000_000} for index in range(7)]
        rank = [{"id": index, "start_ns": index * 40_000_000 + int(50_000 + 100e-6 * index * 40_000_000)}
                for index in range(7)]
        result = ta.rank_alignment(rank, ref, 1)
        self.assertTrue(result["drift_applied"])
        self.assertAlmostEqual(result["drift_ppm"], 100.0, delta=20.0)

    def test_multi_rank_capture(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for rank in (0, 1):
                events = [meta(149, "Python"), meta(100, "Ascend Hardware"),
                          step(0, 0, 10000), deq(1000),
                          dev("task", 1000 + 2 + (10 if rank else 0))]
                write_capture(root / ("rank%d" % rank), events, rank=rank, info=info(rank))
            env = ta.analyse(root, reference_rank=0)
            self.assertEqual(len(env["ranks"]), 2)
            by_rank = {entry["rank"]: entry for entry in env["ranks"]}
            self.assertIsNone(by_rank[0]["rank_alignment"])
            self.assertIsNotNone(by_rank[1]["rank_alignment"])

    def test_single_rank_no_rank_alignment(self):
        events = [meta(149, "Python"), meta(100, "Ascend Hardware"),
                  step(0, 0, 10000), deq(1000), dev("task", 1012)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 10000)])
            env = ta.analyse(out, jp)
            self.assertIsNone(env["ranks"][0]["rank_alignment"])

    def test_free_alignment_coverage(self):
        windows = [{"id": "free-0001", "step": 0, "start_ns": 5000, "end_ns": 6000},
                   {"id": "free-0002", "step": 0, "start_ns": 20000, "end_ns": 21000}]
        host = [(0, 1000), (15000, 16000)]
        result = ta.free_alignment(windows, host, 5000, 0.0, False, 0)
        self.assertEqual(result["host_activity_coverage_before"], 0.0)
        self.assertEqual(result["host_activity_coverage_after"], 1.0)
        self.assertEqual(windows[0]["aligned_start_ns"], 0)
        self.assertEqual(windows[0]["aligned_end_ns"], 1000)

    def test_free_windows_aligned_fields(self):
        events = [meta(149, "Python"), meta(100, "Ascend Hardware"), step(0, 0, 10000)]
        for index in range(20):
            start = 1000 + index * 500
            events.append(deq(start))
            events.append(dev("task_%d" % index, start + 2 + 10))
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 10000)])
            env = ta.analyse(out, jp)
            window = env["free_windows"][0]
            self.assertIn("aligned_start_ns", window)
            self.assertIn("alignment_offset_us", window)

    def test_determinism(self):
        events = [meta(149, "Python"), meta(100, "Ascend Hardware"),
                  step(0, 0, 30000)]
        for index in range(20):
            start = 1000 + index * 1000
            events.append(deq(start))
            events.append(dev("task_%d" % index, start + 2 + 10))
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 30000)])
            first = ta.analyse(out, jp)
            second = ta.analyse(out, jp)
            self.assertEqual(first["alignment"], second["alignment"])
            self.assertEqual(first["data_quality"], second["data_quality"])

    def test_cli_json_and_html(self):
        events = [meta(149, "Python"), meta(100, "Ascend Hardware"),
                  step(0, 0, 30000)]
        for index in range(20):
            start = 1000 + index * 1000
            events.append(deq(start))
            events.append(dev("task_%d" % index, start + 2 + 10))
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(Path(d) / "cap", events)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 30000)])
            json_path = Path(d) / "out.json"
            html_path = Path(d) / "out.html"
            run = subprocess.run(
                [sys.executable, str(SCRIPT), str(out), "--free-windows-json", str(jp),
                 "--json", str(json_path), "--out-html", str(html_path)],
                capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["skill"], "kptools-ascend-profiling-timeline-align")
            self.assertIn("alignment", payload)
            self.assertIn("<html", html_path.read_text(encoding="utf-8"))


class SkillIntegrityTests(unittest.TestCase):
    def test_frontmatter_references_and_evals(self):
        import re

        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        frontmatter = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        self.assertIsNotNone(frontmatter, "SKILL.md 缺少 frontmatter")
        self.assertIn("name: %s" % SKILL.name, frontmatter.group(1))
        self.assertTrue((SKILL / "references/alignment-rules.md").is_file())
        self.assertTrue((SKILL / "assets/report.css").is_file())
        evals = json.loads((SKILL / "evals/eval_queries.json").read_text(encoding="utf-8"))
        queries = evals["queries"]
        self.assertGreaterEqual(len(queries), 10)
        self.assertGreaterEqual(sum(1 for q in queries if q["should_trigger"]), 6)
        self.assertGreaterEqual(sum(1 for q in queries if not q["should_trigger"]), 4)


if __name__ == "__main__":
    unittest.main()
