"""kptools-ascend-profiling-h2d-bottleneck 的契约测试。"""

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SKILL = ROOT / "skills/domains/profiling-observability/ascend-bottlenecks/kptools-ascend-profiling-h2d-bottleneck"
SCRIPT = SKILL / "scripts/h2d_bottleneck.py"

SPEC = importlib.util.spec_from_file_location("h2d_mod", SCRIPT)
h2d = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(h2d)


def meta(pid, name):
    return {"ph": "M", "name": "process_name", "pid": pid, "args": {"name": name}}


def step(index, start_us, dur_us):
    return {"ph": "X", "name": "ProfilerStep#%d" % index, "pid": 1, "tid": 1,
            "ts": str(start_us), "dur": str(dur_us), "cat": "cpu_op"}


def host_api(name, start_us, dur_us=10, pid=149):
    return {"ph": "X", "cat": "cpu_op", "name": name, "pid": pid, "tid": 149,
            "ts": str(start_us), "dur": str(dur_us), "args": {}}


def cann(conn, start_us, dur_us=5, pid=152831):
    return {"ph": "X", "name": "AscendCL@aclrtMemcpyAsync", "pid": pid, "tid": 216,
            "ts": str(start_us), "dur": str(dur_us), "args": {"connection_id": conn}}


def dev_async(conn, start_us, dur_us=10, pid=100, stream=47):
    return {"ph": "X", "name": "MEMCPY_ASYNC", "pid": pid, "tid": stream,
            "ts": str(start_us), "dur": str(dur_us),
            "args": {"Task Type": "PCIE_DMA_SQE", "Physic Stream Id": stream,
                     "connection_id": conn}}


def dev_memcpy(start_us, dur_us=5, size=1024, pid=200):
    return {"ph": "X", "name": "Memcpy", "pid": pid, "tid": 2,
            "ts": str(start_us), "dur": str(dur_us),
            "args": {"task type": "Memcpy", "link type": "ON_CHIP",
                     "transport type": "SDMA", "size(Byte)": size}}


def compute(start_us, dur_us=10, pid=100):
    return {"ph": "X", "name": "MatMul", "pid": pid, "tid": 1,
            "ts": str(start_us), "dur": str(dur_us), "args": {"Task Type": "AI_CORE"}}


def sync(start_us, dur_us=5, pid=149):
    return {"ph": "X", "cat": "cpu_op", "name": "Event::synchronize", "pid": pid,
            "tid": 149, "ts": str(start_us), "dur": str(dur_us), "args": {}}


def write_capture(root, events, rank=0):
    out = Path(root) / "ASCEND_PROFILER_OUTPUT"
    out.mkdir(parents=True, exist_ok=True)
    (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
    return out


def write_windows(path, out, specs):
    payload = {"skill": "kptools-ascend-profiling-free-windows", "schema_version": 1,
               "inputs": {"capture": str(out), "trace": str(out / "trace_view.json"), "rank": 0},
               "free_windows": []}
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


def win(start_us, end_us):
    return {"start_ns": int(start_us * 1000), "end_ns": int(end_us * 1000), "step": 0}


def base_events():
    return [
        meta(149, "Python"), meta(152831, "CANN"), meta(100, "Ascend Hardware"),
        meta(200, "Communication"), step(0, 0, 10000),
        host_api("acl_memcpy_host_to_device", 1000),
        cann(1001, 1015),
        dev_async(1001, 1030),
        host_api("acl_memcpy_device_to_host", 2000),
        cann(1002, 2015),
        dev_async(1002, 2030),
        dev_memcpy(3000),
        dev_async(9999, 4000),
        compute(3000, 10),
        sync(1035, 5),
    ]


class H2DTests(unittest.TestCase):
    def analyse(self, root, events, windows=None, **kwargs):
        out = write_capture(root, events)
        jp = write_windows(Path(root) / "fw.json", out, windows or [win(0, 10000)])
        return h2d.analyse_capture(out, jp, **kwargs)

    def test_directions_bytes_and_d2d(self):
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, base_events())
            summary = env["copy_summary"]
            self.assertEqual(summary["h2d"]["count"], 1)
            self.assertEqual(summary["d2h"]["count"], 1)
            self.assertEqual(summary["d2d"]["count"], 1)
            self.assertEqual(summary["unknown"]["count"], 1)
            self.assertEqual(summary["d2d"]["bytes"], 1024)
            self.assertIsNone(summary["h2d"]["bytes"])
            self.assertAlmostEqual(summary["d2d"]["bandwidth_gbps"], 1.638, places=3)
            self.assertEqual(env["data_quality"]["bytes_known_pct"], 25.0)

    def test_d2d_not_mislabeled_h2d(self):
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, base_events())
            self.assertEqual(env["copy_summary"]["h2d"]["count"], 1)
            self.assertEqual(env["copy_summary"]["d2d"]["count"], 1)
            d2d = [row for row in env["top_copies"] if row["direction"] == "d2d"][0]
            self.assertEqual(d2d["direction_source"], "onchip-sdma")

    def test_unknown_not_h2d(self):
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, base_events())
            self.assertEqual(env["copy_summary"]["unknown"]["count"], 1)
            unknown = [row for row in env["top_copies"] if row["direction"] == "unknown"][0]
            self.assertEqual(unknown["bytes"], None)

    def test_sync_overlap(self):
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, base_events())
            self.assertAlmostEqual(env["copy_summary"]["h2d"]["sync_pct"], 50.0, places=3)

    def test_compute_overlap(self):
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, base_events())
            self.assertAlmostEqual(env["copy_summary"]["d2d"]["compute_overlap_pct"], 100.0, places=3)

    def test_queue_wait(self):
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, base_events())
            self.assertAlmostEqual(env["copy_summary"]["h2d"]["queue_wait_p50_us"], 10.0, places=3)

    def test_window_attribution(self):
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, base_events(), windows=[win(0, 5000)])
            body = env["free_windows"][0]["h2d_bottleneck"]
            self.assertEqual(body["directions"]["h2d"]["count"], 1)
            self.assertGreater(body["copy_free_share_pct"], 0)
            self.assertEqual(body["directions"]["h2d"]["bytes_known_pct"], 0.0)

    def test_host_only_fallback(self):
        events = [meta(149, "Python"), step(0, 0, 10000),
                  host_api("acl_memcpy_host_to_device", 1000)]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events)
            self.assertEqual(env["copy_summary"]["h2d"]["count"], 1)
            self.assertEqual(env["copy_summary"]["h2d"]["busy_us"], 10.0)
            self.assertIsNone(env["copy_summary"]["h2d"]["queue_wait_p50_us"])

    def test_host_only_queue_wait_unknown(self):
        events = [meta(149, "Python"), step(0, 0, 10000),
                  host_api("acl_memcpy_host_to_device", 1000)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 10000)])
            env = h2d.analyse_capture(out, jp)
            self.assertIsNone(env["copy_summary"]["h2d"]["queue_wait_p50_us"])
            self.assertIsNone(env["copy_summary"]["h2d"]["queue_wait_p90_us"])
            for copy in env["top_copies"]:
                self.assertNotIn("queue_wait_us", copy)

    def test_overlapping_copies_do_not_double_count_compute(self):
        events = [meta(149, "Python"), meta(100, "Ascend Hardware"), step(0, 0, 10000),
                  dev_async(1, 1000, 100, stream=1), dev_async(2, 1000, 100, stream=2),
                  compute(1000, 100)]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events)
            summary = env["copy_summary"]["unknown"]
            self.assertEqual(summary["count"], 2)
            self.assertLessEqual(summary["compute_overlap_pct"], 100.0)
            self.assertAlmostEqual(summary["compute_overlap_pct"], 100.0, places=3)

    def test_host_only_records_not_consumed_as_device(self):
        events = [meta(149, "Python"), step(0, 0, 10000),
                  host_api("acl_memcpy_host_to_device", 1000),
                  host_api("acl_memcpy_host_to_device", 2000)]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events)
            self.assertEqual(env["copy_summary"]["h2d"]["count"], 2)
            for copy in env["top_copies"]:
                self.assertNotIn("queue_wait_us", copy)

    def test_host_and_cann_without_device_keeps_host_only(self):
        events = [meta(149, "Python"), meta(152831, "CANN"), step(0, 0, 10000),
                  host_api("acl_memcpy_host_to_device", 1000),
                  cann(5, 1015, 5)]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events)
            self.assertEqual(env["copy_summary"]["h2d"]["count"], 1)
            self.assertFalse(any(item["rule"] == "no_copy" for item in env["findings"]))

    def test_window_metrics_use_clipped_intervals(self):
        events = [meta(149, "Python"), step(0, 0, 10000), dev_async(9, 0, 100)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(90, 100)])
            env = h2d.analyse_capture(out, jp)
            body = env["free_windows"][0]["h2d_bottleneck"]
            self.assertAlmostEqual(body["copy_busy_us"], 10.0, places=3)
            self.assertAlmostEqual(body["directions"]["unknown"]["busy_us"], 10.0, places=3)
            self.assertAlmostEqual(body["top_copies"][0]["duration_us"], 100.0, places=3)

    def test_sidecar_backfills_unknown_direction(self):
        events = [meta(149, "Python"), step(0, 0, 10000), dev_async(9, 1000, 10)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 10000)])
            sidecar = Path(d) / "h2d.json"
            sidecar.write_text(json.dumps({"copies": [
                {"start_us": 1000, "duration_us": 10, "direction": "h2d", "bytes": 2048}
            ]}), encoding="utf-8")
            env = h2d.analyse_capture(out, jp, sidecar_json=sidecar)
            self.assertEqual(env["copy_summary"]["h2d"]["count"], 1)
            self.assertEqual(env["copy_summary"]["unknown"]["count"], 0)
            h2d_copy = [c for c in env["top_copies"] if c["direction"] == "h2d"][0]
            self.assertEqual(h2d_copy["direction_source"], "sidecar")
            self.assertEqual(h2d_copy["bytes"], 2048)

    def test_sidecar_ambiguous_backfill_marks_degraded(self):
        events = [meta(149, "Python"), step(0, 0, 10000),
                  dev_async(8, 1000, 10, stream=1), dev_async(9, 1000, 10, stream=2)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 10000)])
            sidecar = Path(d) / "h2d.json"
            sidecar.write_text(json.dumps({"copies": [
                {"start_us": 1000, "duration_us": 10, "direction": "h2d"}
            ]}), encoding="utf-8")
            env = h2d.analyse_capture(out, jp, sidecar_json=sidecar)
            self.assertTrue(any("歧义" in item
                                for item in env["data_quality"]["degraded"]))

    def test_rank_mismatch_errors_and_reports_detected(self):
        events = [meta(149, "Python"), step(0, 0, 10000)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(Path(d) / "cap", events)
            (out.parent / "profiler_info_0.json").write_text(
                json.dumps({"rank_id": 0}), encoding="utf-8")
            with self.assertRaises(FileNotFoundError):
                h2d.analyse_capture(out, rank=1)
            env = h2d.analyse_capture(out)
            self.assertEqual(env["inputs"]["detected_rank"], 0)
            run = subprocess.run(
                [sys.executable, str(SCRIPT), str(out), "--rank", "1"],
                capture_output=True, text=True)
            self.assertEqual(run.returncode, 3, run.stderr)
            self.assertNotIn("Traceback", run.stderr)

    def test_malformed_inputs_degrade(self):
        bad_meta = {"ph": "M", "name": "process_name", "pid": 149, "args": ["bad"]}
        bad_x = {"ph": "X", "name": "MEMCPY_ASYNC", "pid": 100, "tid": 1,
                 "ts": "1000", "dur": "10", "args": "bad"}
        events = [bad_meta, "not-an-event", 7, None, bad_x]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            (out.parent / "profiler_info_0.json").write_text(json.dumps(["bad"]),
                                                             encoding="utf-8")
            sidecar = Path(d) / "h2d.json"
            sidecar.write_text(json.dumps({"copies": [
                "bad", {"start_us": 1000, "duration_us": 10, "direction": "h2d"}
            ]}), encoding="utf-8")
            env = h2d.analyse_capture(out, sidecar_json=sidecar)
            self.assertTrue(any("非对象" in item
                                for item in env["data_quality"]["degraded"]))

    def test_html_escapes_window_source(self):
        events = [meta(149, "Python"), step(0, 0, 10000)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = Path(d) / "fw.json"
            jp.write_text(json.dumps({
                "inputs": {"capture": str(out), "trace": str(out / "trace_view.json")},
                "free_windows": [{"id": "f1", "start_ns": 0, "end_ns": 1000000}],
                "data_quality": {"window_source": "<script>alert(1)</script>"},
            }), encoding="utf-8")
            htmlp = Path(d) / "r.html"
            run = subprocess.run(
                [sys.executable, str(SCRIPT), str(out), "--free-windows-json", str(jp),
                 "--out-html", str(htmlp)], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            text = htmlp.read_text(encoding="utf-8")
            self.assertNotIn("<script>alert(1)</script>", text)
            self.assertIn("&lt;script&gt;", text)

    def test_free_windows_missing_id_render_ok(self):
        events = [meta(149, "Python"), step(0, 0, 10000)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = Path(d) / "fw.json"
            jp.write_text(json.dumps({"free_windows": [
                {"start_ns": 0, "end_ns": 1000000}
            ]}), encoding="utf-8")
            run = subprocess.run(
                [sys.executable, str(SCRIPT), str(out), "--free-windows-json", str(jp)],
                capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn("free-0001", run.stdout)

    def test_no_copy(self):
        events = [meta(149, "Python"), step(0, 0, 10000)]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events)
            self.assertEqual(env["copy_summary"]["h2d"]["count"], 0)
            self.assertEqual(env["data_quality"]["confidence"], "low")
            self.assertTrue(any(item["rule"] == "no_copy" for item in env["findings"]))

    def test_sidecar_fills_bytes(self):
        events = [meta(149, "Python"), step(0, 0, 10000)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 10000)])
            sidecar = Path(d) / "h2d.json"
            sidecar.write_text(json.dumps({"copies": [
                {"start_us": 1000, "duration_us": 10, "direction": "h2d", "bytes": 2048}
            ]}), encoding="utf-8")
            env = h2d.analyse_capture(out, jp, sidecar_json=sidecar)
            self.assertEqual(env["copy_summary"]["h2d"]["count"], 1)
            self.assertEqual(env["copy_summary"]["h2d"]["bytes"], 2048)
            self.assertEqual(env["copy_summary"]["h2d"]["bytes_known_pct"], 100.0)

    def test_stream_contention(self):
        events = [meta(149, "Python"), meta(100, "Ascend Hardware"), step(0, 0, 10000),
                  dev_async(9999, 1000, 10, stream=1),
                  dev_async(9998, 1000, 10, stream=2)]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events)
            unknown = env["copy_summary"]["unknown"]
            self.assertEqual(unknown["max_concurrent"], 2)
            self.assertGreater(unknown["contention_ratio"], 1.0)

    def test_determinism(self):
        with tempfile.TemporaryDirectory() as d:
            events = base_events()
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 10000)])
            first = h2d.analyse_capture(out, jp)
            second = h2d.analyse_capture(out, jp)
            self.assertEqual(first["copy_summary"], second["copy_summary"])
            self.assertEqual(first["data_quality"], second["data_quality"])

    def test_cli_json_and_html(self):
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(Path(d) / "cap", base_events())
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 10000)])
            json_path = Path(d) / "out.json"
            html_path = Path(d) / "out.html"
            run = subprocess.run(
                [sys.executable, str(SCRIPT), str(out), "--free-windows-json", str(jp),
                 "--json", str(json_path), "--out-html", str(html_path)],
                capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["skill"], "kptools-ascend-profiling-h2d-bottleneck")
            self.assertIn("copy_summary", payload)
            self.assertIn("<html", html_path.read_text(encoding="utf-8"))


class SkillIntegrityTests(unittest.TestCase):
    def test_frontmatter_references_and_evals(self):
        import re

        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        frontmatter = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        self.assertIsNotNone(frontmatter, "SKILL.md 缺少 frontmatter")
        self.assertIn("name: %s" % SKILL.name, frontmatter.group(1))
        self.assertTrue((SKILL / "references/h2d-attribution.md").is_file())
        self.assertTrue((SKILL / "assets/report.css").is_file())
        evals = json.loads((SKILL / "evals/eval_queries.json").read_text(encoding="utf-8"))
        queries = evals["queries"]
        self.assertGreaterEqual(len(queries), 10)
        self.assertGreaterEqual(sum(1 for q in queries if q["should_trigger"]), 6)
        self.assertGreaterEqual(sum(1 for q in queries if not q["should_trigger"]), 4)


if __name__ == "__main__":
    unittest.main()
