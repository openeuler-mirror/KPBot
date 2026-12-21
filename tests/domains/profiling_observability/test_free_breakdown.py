"""kptools-ascend-profiling-free-breakdown 的合成夹具契约测试。"""

import importlib.util
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = (
    ROOT
    / "skills/domains/profiling-observability/ascend-free-window/kptools-ascend-profiling-free-breakdown/scripts/free_breakdown.py"
)
SPEC = importlib.util.spec_from_file_location("free_breakdown", SCRIPT)
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)

MS = 1_000_000
BASE_NS = 1_700_000_000_000_000_000


def _ev(name, pid, tid, start_ms, dur_ms, cat, args=None):
    e = {
        "ph": "X", "name": name, "pid": pid, "tid": tid,
        "ts": f"{(BASE_NS + start_ms * MS) / 1000.0:.3f}",
        "dur": dur_ms * MS / 1000.0,
        "cat": cat,
    }
    if args:
        e["args"] = args
    return e


def _kernel(name, start_ms, dur_ms):
    return _ev(name, 200, 1, start_ms, dur_ms, "AI_CORE", {"task id": 1})


def _write_trace(root, business, host_fill=True, comm=None, memcpy=None,
                 with_enqueue=True):
    """business: [(start_ms, dur_ms)] 设备 busy；host_fill 决定空闲窗是否有 host 计算。"""
    out = root / "ASCEND_PROFILER_OUTPUT"
    out.mkdir(parents=True, exist_ok=True)
    events = [
        _ev("ProfilerStep#0", 100, 100, 1, 24, "cpu_op"),
        _ev("ProfilerStep#1", 100, 100, 25, 15, "cpu_op"),
    ]
    if with_enqueue:
        events.append(_ev("Enqueue@aclnnMatmul", 100, 100, 5.9, 0.1, "enqueue"))
        events.append(_ev("Enqueue@aclnnMatmul", 100, 100, 17, 0.1, "enqueue"))
    for name, start, dur in business:
        events.append(_kernel(name, start, dur))
    if host_fill:
        # [5.2,10] host 计算；[15.2,18] host 阻塞在 sync。
        t = 5.2
        while t < 9.9:
            events.append(_ev("aten::copy_", 100, 100, t, 0.95, "cpu_op"))
            t += 1.0
        t = 15.2
        while t < 17.9:
            events.append(_ev("Event::synchronize", 100, 100, t, 0.95, "cpu_op"))
            t += 1.0
    if comm:
        for start, dur in comm:
            events.append(_kernel("hcom_allReduce", start, dur))
    if memcpy:
        for start, dur in memcpy:
            events.append(_kernel("Memcpy", start, dur))
    (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
    return out


def _write_step_time(out):
    con = sqlite3.connect(out / "ascend_pytorch_profiler_0.db")
    con.execute("CREATE TABLE STEP_TIME(id INTEGER, startNs INTEGER, endNs INTEGER)")
    con.execute("INSERT INTO STEP_TIME VALUES(0,?,?)", (BASE_NS + 1 * MS, BASE_NS + 25 * MS))
    con.execute("INSERT INTO STEP_TIME VALUES(1,?,?)", (BASE_NS + 25 * MS, BASE_NS + 40 * MS))
    con.commit()
    con.close()


def _metric(result, name):
    for m in result["metrics"]:
        if m["name"] == name:
            return m["base"]
    raise KeyError(name)


BUSINESS = [
    ("Kernel0", 1, 4),
    ("Kernel1", 10, 5),
    ("Kernel2", 25, 5),
]


class FreeBreakdownTests(unittest.TestCase):
    def _run(self, business=None, host_fill=True, comm=None, memcpy=None,
             step_time=True, with_enqueue=True):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        out = _write_trace(root, business or BUSINESS, host_fill, comm, memcpy,
                           with_enqueue)
        if step_time:
            _write_step_time(out)
        return mod.analyze(str(out))

    def test_priority_attribution(self):
        result = self._run()
        self.assertAlmostEqual(_metric(result, "free_host_busy_ms"), 5.0, places=1)
        self.assertAlmostEqual(_metric(result, "free_sync_wait_ms"), 10.0, places=1)
        self.assertAlmostEqual(_metric(result, "free_dispatch_gap_ms"), 0.0, places=1)
        self.assertAlmostEqual(_metric(result, "free_unknown_ms"), 10.0, places=1)
        self.assertAlmostEqual(_metric(result, "free_total_ms"), 25.0, places=0)
        self.assertLess(_metric(result, "free_unknown_pct"), 50.0)

    def test_dispatch_gap(self):
        result = self._run(business=[("Kernel0", 1, 3), ("Kernel1", 15, 5)],
                           host_fill=False)
        self.assertGreater(_metric(result, "free_dispatch_gap_ms"), 5.0)

    def test_comm_align(self):
        result = self._run(business=[("Kernel0", 1, 4), ("Kernel1", 11, 4)],
                           host_fill=False, comm=[(8.1, 0.5)], with_enqueue=False)
        self.assertGreater(_metric(result, "free_comm_align_ms"), 0.0)

    def test_unknown_warning(self):
        result = self._run(host_fill=False)
        self.assertGreater(_metric(result, "free_unknown_pct"), 30.0)
        self.assertTrue(any("unknown" in d for d in result["data_quality"]["degraded"]))
        self.assertEqual(result["data_quality"]["confidence"], "medium")
        unknown = [m for m in result["metrics"] if m["name"] == "free_unknown_pct"][0]
        self.assertEqual(unknown["verdict"], "regressed")

    def test_memcpy_gap(self):
        result = self._run(
            business=[("Kernel0", 1, 3), ("Kernel1", 18, 2)],
            host_fill=False, memcpy=[(10, 1)], with_enqueue=False,
        )
        self.assertGreater(_metric(result, "free_memcpy_gap_ms"), 0.0)
        self.assertGreater(_metric(result, "free_unknown_ms"), 0.0)

    def test_stale_enqueue_not_dispatch_gap(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "ASCEND_PROFILER_OUTPUT"
        out.mkdir(parents=True)
        events = [
            _ev("ProfilerStep#0", 100, 100, 0, 30, "cpu_op"),
            _ev("Enqueue@x", 100, 100, 1, 0.1, "enqueue"),
            _kernel("KernelA", 2, 1),
            _kernel("KernelB", 25, 1),
        ]
        (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
        con = sqlite3.connect(out / "ascend_pytorch_profiler_0.db")
        con.execute("CREATE TABLE STEP_TIME(id INTEGER, startNs INTEGER, endNs INTEGER)")
        con.execute("INSERT INTO STEP_TIME VALUES(0,?,?)", (BASE_NS, BASE_NS + 30 * MS))
        con.commit()
        con.close()
        result = mod.analyze(str(out))
        self.assertEqual(_metric(result, "free_dispatch_gap_ms"), 0.0)
        self.assertGreater(_metric(result, "free_unknown_ms"), 0.0)

    def test_no_busy_host_activity(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "ASCEND_PROFILER_OUTPUT"
        out.mkdir(parents=True)
        events = [_ev("ProfilerStep#0", 100, 100, 0, 20, "cpu_op")]
        t = 0
        while t < 18:
            events.append(_ev("aten::add", 100, 100, t, 1.0, "cpu_op"))
            t += 1
        (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
        con = sqlite3.connect(out / "ascend_pytorch_profiler_0.db")
        con.execute("CREATE TABLE STEP_TIME(id INTEGER, startNs INTEGER, endNs INTEGER)")
        con.execute("INSERT INTO STEP_TIME VALUES(0,?,?)", (BASE_NS, BASE_NS + 20 * MS))
        con.commit()
        con.close()
        result = mod.analyze(str(out))
        self.assertAlmostEqual(_metric(result, "free_total_ms"), 20.0, places=1)
        self.assertAlmostEqual(_metric(result, "free_host_busy_ms"), 20.0, places=1)
        self.assertAlmostEqual(result["per_step"][0]["preparing_ms"], 0.0, places=3)
        self.assertIn(result["data_quality"]["confidence"], ("low", "medium"))

    def test_leading_host_busy_not_preparing(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "ASCEND_PROFILER_OUTPUT"
        out.mkdir(parents=True)
        events = [_ev("ProfilerStep#0", 100, 100, 0, 20, "cpu_op")]
        t = 0
        while t < 18:
            events.append(_ev("aten::add", 100, 100, t, 1.0, "cpu_op"))
            t += 1
        events.append(_kernel("Kernel", 18, 2))
        (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
        con = sqlite3.connect(out / "ascend_pytorch_profiler_0.db")
        con.execute("CREATE TABLE STEP_TIME(id INTEGER, startNs INTEGER, endNs INTEGER)")
        con.execute("INSERT INTO STEP_TIME VALUES(0,?,?)", (BASE_NS, BASE_NS + 20 * MS))
        con.commit()
        con.close()
        result = mod.analyze(str(out))
        self.assertAlmostEqual(_metric(result, "free_total_ms"), 18.0, places=1)
        self.assertAlmostEqual(_metric(result, "free_host_busy_ms"), 18.0, places=1)
        self.assertAlmostEqual(result["per_step"][0]["preparing_ms"], 0.0, places=3)

    def test_no_events_summary(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "ASCEND_PROFILER_OUTPUT"
        out.mkdir(parents=True)
        (out / "trace_view.json").write_text("[]", encoding="utf-8")
        result = mod.analyze(str(out))
        self.assertEqual(_metric(result, "free_total_ms"), 0.0)
        self.assertIn("没有可归因", result["summary"])

    def test_pure_sidecar_degrades(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        out = root / "ASCEND_PROFILER_OUTPUT"
        out.mkdir(parents=True)
        con = sqlite3.connect(out / "analysis.db")
        con.execute("CREATE TABLE StepTraceTime(step INTEGER, free REAL, preparing REAL)")
        con.execute("INSERT INTO StepTraceTime VALUES(0, 12000, 1000)")
        con.commit()
        con.close()
        result = mod.analyze(str(out))
        self.assertEqual(result["data_quality"]["confidence"], "low")
        self.assertAlmostEqual(_metric(result, "free_unknown_ms"), 12.0, places=1)
        self.assertAlmostEqual(_metric(result, "free_unknown_pct"), 100.0, places=2)
        self.assertLessEqual(_metric(result, "free_ratio"), 1.0)
        self.assertAlmostEqual(result["per_step"][0]["unknown_ms"], 12.0, places=1)
        self.assertAlmostEqual(result["per_step"][0]["preparing_ms"], 1.0, places=3)
        self.assertIn("unknown 100%", result["summary"])

    def test_native_free_mismatch_degrades(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        out = _write_trace(root, BUSINESS, host_fill=False)
        _write_step_time(out)
        con = sqlite3.connect(out / "analysis.db")
        con.execute(
            "CREATE TABLE StepTraceTime(step INTEGER, free REAL, preparing REAL, stage REAL)"
        )
        con.execute("INSERT INTO StepTraceTime VALUES(0, 999000, 0, 1000000)")
        con.commit()
        con.close()
        result = mod.analyze(str(out))
        self.assertTrue(any("偏差" in d for d in result["data_quality"]["degraded"]))
        self.assertIn(result["data_quality"]["confidence"], ("low", "medium"))

    def test_pure_sidecar_multi_step(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "ASCEND_PROFILER_OUTPUT"
        out.mkdir(parents=True)
        con = sqlite3.connect(out / "analysis.db")
        con.execute(
            "CREATE TABLE StepTraceTime(step INTEGER, free REAL, preparing REAL, stage REAL)"
        )
        con.execute("INSERT INTO StepTraceTime VALUES(0, 12000, 1000, 20000)")
        con.execute("INSERT INTO StepTraceTime VALUES(1, 5000, 500, 10000)")
        con.commit()
        con.close()
        result = mod.analyze(str(out))
        self.assertEqual(len(result["per_step"]), 2)
        self.assertAlmostEqual(result["per_step"][0]["start_ms"], 0.0)
        self.assertAlmostEqual(result["per_step"][0]["end_ms"], 20.0)
        self.assertAlmostEqual(result["per_step"][1]["start_ms"], 20.0)
        self.assertAlmostEqual(result["per_step"][1]["end_ms"], 30.0)
        self.assertAlmostEqual(_metric(result, "free_total_ms"), 17.0, places=1)
        self.assertAlmostEqual(_metric(result, "free_ratio"), 17.0 / 30.0, places=3)
        self.assertAlmostEqual(_metric(result, "free_unknown_pct"), 100.0, places=2)

    def test_contract_fields(self):
        result = self._run()
        for key in ("skill", "schema_version", "mode", "inputs", "data_quality",
                    "metrics", "per_step", "summary", "notes"):
            self.assertIn(key, result)
        self.assertEqual(result["mode"], "single")
        for c in mod.CLASSES:
            self.assertIn(f"{c}_ms", result["per_step"][0])
        self.assertEqual(mod.validate(result), [])
        self.assertTrue(result["notes"])  # 家族方法学 caveat 无条件注入
        html = mod.render_html(result)
        self.assertIn("Free", html)



class ReviewFixTests(unittest.TestCase):
    def test_no_host_evidence_keeps_device_busy(self):
        # 只有设备任务、没有 host 证据时，不能把首个设备 PID 当 host。
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "ASCEND_PROFILER_OUTPUT"
            out.mkdir(parents=True)
            events = [
                _kernel("Kernel0", 1, 4),
                _kernel("Kernel1", 10, 5),
            ]
            (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
            _write_step_time(out)
            events_loaded, host_pid, _ = mod.load_trace(out / "trace_view.json")
            self.assertIsNone(host_pid)
            result = mod.analyze(str(out))
            self.assertEqual(_metric(result, "free_host_busy_ms"), 0.0)
            self.assertGreater(_metric(result, "free_total_ms"), 0.0)
            self.assertGreater(_metric(result, "free_unknown_ms"), 0.0)

    def test_csv_intervals_used_when_trace_has_no_device_tasks(self):
        # trace 无设备任务/Overlap 时，用 kernel_details.csv 的逐条区间算设备忙。
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "ASCEND_PROFILER_OUTPUT"
            out.mkdir(parents=True)
            (out / "trace_view.json").write_text(json.dumps([
                _ev("ProfilerStep#0", 100, 100, 1, 10, "cpu_op"),
            ]), encoding="utf-8")
            _write_step_time(out)
            # 覆盖 /tmp 中 STEP_TIME 的 step0 [1,25]：这里让 CSV 内核在 [1,5]、[7,11]，
            # 只有两个 step 都有数据才不会被过滤。用 step0/1 各两段。
            (out / "kernel_details.csv").write_text(
                "Step Id,Name,Type,Duration(us),Start Time(us)\n"
                "0,K0,AI_CORE,4000," + str((BASE_NS + 1 * MS) / 1000.0) + "\n"
                "0,K1,AI_CORE,4000," + str((BASE_NS + 7 * MS) / 1000.0) + "\n"
                "1,K2,AI_CORE,3000," + str((BASE_NS + 25 * MS) / 1000.0) + "\n"
                "1,K3,AI_CORE,3000," + str((BASE_NS + 32 * MS) / 1000.0) + "\n",
                encoding="utf-8")
            result = mod.analyze(str(out))
            # step0: busy [1,5]+[7,11] 内，step [1,25] 的 free 至少包含 [11,25]；
            # 关键是 csv 区间被使用（若不用则 free 覆盖 1..25 全部，free_total 更大）。
            free_total = _metric(result, "free_total_ms")
            self.assertAlmostEqual(free_total, 25.0, places=3)

    def test_leading_sync_window_not_counted_as_preparing(self):
        # 步首空窗 25% 同步、无 host 活动：按 classify_window 应为 sync_wait，不当 Preparing。
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "ASCEND_PROFILER_OUTPUT"
            out.mkdir(parents=True)
            (out / "trace_view.json").write_text(json.dumps([
                _ev("ProfilerStep#0", 100, 100, 1, 10, "cpu_op"),
                _ev("Event::synchronize", 100, 100, 1, 0.5, "cpu_op"),
                _kernel("Kernel0", 3, 8),
            ]), encoding="utf-8")
            _write_step_time(out)
            result = mod.analyze(str(out))
            self.assertEqual(result["per_step"][0]["preparing_ms"], 0.0)
            self.assertAlmostEqual(_metric(result, "free_sync_wait_ms"), 2.0, places=2)

    def test_valid_zero_native_free_is_checked(self):
        # analysis.db 明确记录 Free=0 时仍做交叉核对（绝对偏差阈值 0.5ms）。
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "ASCEND_PROFILER_OUTPUT"
            out.mkdir(parents=True)
            (out / "trace_view.json").write_text(json.dumps([
                _ev("ProfilerStep#0", 100, 100, 1, 10, "cpu_op"),
                _kernel("Kernel0", 1, 8),
            ]), encoding="utf-8")
            _write_step_time(out)
            con = sqlite3.connect(out / "analysis.db")
            con.execute(
                "CREATE TABLE StepTraceTime(step INTEGER, free REAL, preparing REAL, stage REAL)")
            con.execute("INSERT INTO StepTraceTime VALUES(0,0,0,10)")
            con.commit()
            con.close()
            result = mod.analyze(str(out))
            self.assertTrue(any("偏差" in x for x in result["data_quality"]["degraded"]))
            self.assertEqual(result["data_quality"]["confidence"], "medium")

    def test_wrapper_frames_not_counted_as_host_busy(self):
        # python_function 整步包装帧不能算作 host 覆盖，否则 Free 全被误判 host_busy。
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "ASCEND_PROFILER_OUTPUT"
            out.mkdir(parents=True)
            (out / "trace_view.json").write_text(json.dumps([
                _ev("ProfilerStep#0", 100, 100, 0, 20, "cpu_op"),
                _ev("_model_forward", 100, 100, 0, 20, "python_function"),
                _ev("aten::mm", 100, 100, 0, 1, "cpu_op"),
                _kernel("Kernel0", 5, 5),
            ]), encoding="utf-8")
            _write_step_time(out)
            result = mod.analyze(str(out))
            self.assertEqual(_metric(result, "free_host_busy_ms"), 0.0)

    def test_cover_sorted_matches_cover(self):
        raw = [(0, 2), (1, 3), (5, 7)]
        ivs = mod.union(raw)
        starts = [s for s, _e in ivs]
        for a, b in [(0, 10), (2, 6), (1, 5)]:
            self.assertEqual(mod.cover_sorted(starts, ivs, a, b),
                             mod.cover(raw, a, b))

class PromiseCoverageTests(unittest.TestCase):
    def _ctx(self, comm=(), memcpy=()):
        comm = list(comm)
        memcpy = list(memcpy)
        return {
            "host": [], "host_starts": [], "sync": [], "sync_starts": [],
            "comm": comm, "comm_starts": [s for s, _e in comm],
            "memcpy": memcpy, "memcpy_starts": [s for s, _e in memcpy],
            "enqueue_ends": [], "dev_ends": [], "next_device_start": lambda t: None,
        }

    def test_comm_distance_threshold(self):
        # eps = max(0.3ms, 20% of 1ms) = 0.3ms
        near = self._ctx(comm=[(1_250_000, 1_350_000)])   # 距窗口 [0,1ms] 0.25ms
        far = self._ctx(comm=[(3_250_000, 3_350_000)])    # 距窗口 2.25ms
        self.assertEqual(mod.classify_window(0, 1_000_000, near), "comm_align")
        self.assertEqual(mod.classify_window(0, 1_000_000, far), "unknown")

    def test_memcpy_distance_threshold(self):
        near = self._ctx(memcpy=[(1_250_000, 1_350_000)])
        far = self._ctx(memcpy=[(3_250_000, 3_350_000)])
        self.assertEqual(mod.classify_window(0, 1_000_000, near), "memcpy_gap")
        self.assertEqual(mod.classify_window(0, 1_000_000, far), "unknown")

    def test_task_type_device_recognition_and_free_prefix(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            out = root / "ASCEND_PROFILER_OUTPUT"
            out.mkdir(parents=True)
            events = [
                _ev("ProfilerStep#0", 100, 100, 0, 10, "cpu_op"),
                _ev("K", 200, 1, 0, 2, None, {"Task Type": "AI_CORE"}),
            ]
            (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
            result = mod.analyze(str(out))
        self.assertFalse(any("无设备 busy 区间" in x
                             for x in result["data_quality"]["degraded"]))
        names = {m["name"] for m in result["metrics"]}
        self.assertIn("free_host_busy_ms", names)
        self.assertIn("free_unknown_pct", names)
        self.assertLess(_metric(result, "free_total_ms"), 10.0)

    def test_sync_on_cann_pid_is_counted(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            out = root / "ASCEND_PROFILER_OUTPUT"
            out.mkdir(parents=True)
            events = [
                _ev("ProfilerStep#0", 100, 100, 0, 10, "cpu_op"),
                _ev("K", 200, 1, 0, 2, None, {"Task Type": "AI_CORE", "task id": 1}),
                _ev("AscendCL@aclrtSynchronizeDeviceWithTimeout", 300, 2, 4, 2, "cann"),
            ]
            (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
            result = mod.analyze(str(out))
        self.assertGreater(_metric(result, "free_sync_wait_ms"), 0.0)

    def test_short_windows_are_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            out = root / "ASCEND_PROFILER_OUTPUT"
            out.mkdir(parents=True)
            events = [
                _kernel("K", 0, 1),
                _kernel("K", 1.02, 1),
                _kernel("K", 2.04, 1.96),
            ]
            (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
            result = mod.analyze(str(out), min_window_ms=0.05)
        self.assertEqual(_metric(result, "free_total_ms"), 0.0)
        self.assertEqual(result["free_windows"], [])

    def test_no_device_busy_first_window_is_not_preparing(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            out = root / "ASCEND_PROFILER_OUTPUT"
            out.mkdir(parents=True)
            events = [_ev("ProfilerStep#0", 100, 100, 0, 10, "cpu_op")]
            (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
            result = mod.analyze(str(out))
        self.assertEqual(result["per_step"][0]["preparing_ms"], 0.0)
        self.assertGreater(result["per_step"][0]["free_ms"], 0.0)


if __name__ == "__main__":
    unittest.main()
