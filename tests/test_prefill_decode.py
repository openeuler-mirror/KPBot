"""kptools-ascend-profiling-prefill-decode 的合成夹具契约测试。"""

import importlib.util
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (
    ROOT
    / "skills/domains/profiling-observability/ascend-trace-core/kptools-ascend-profiling-prefill-decode/scripts/prefill_decode.py"
)
SPEC = importlib.util.spec_from_file_location("prefill_decode", SCRIPT)
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)

MS = 1_000_000
BASE_NS = 1_700_000_000_000_000_000

PREFILL = [
    ("FusedInferAttentionScore", 2000.0),
    ("MatMulV2", 1200.0),
    ("MatMulV2", 1000.0),
    ("AddRmsNorm", 300.0),
    ("Cast", 50.0),
]
DECODE = (
    [("MatMulV2", 15.0)] * 40
    + [("Softmax", 8.0)] * 5
    + [("TopK", 5.0)] * 3
    + [("Sort", 6.0)] * 2
)
MIXED = (
    [("FusedInferAttentionScore", 800.0), ("MatMulV2", 200.0)]
    + [("MatMulV2", 15.0)] * 20
    + [("Softmax", 8.0)] * 4
    + [("TopK", 5.0)] * 2
)


def _build(root, specs):
    """specs: [(label, kernels)]；返回 truth dict。"""
    out = root / "ASCEND_PROFILER_OUTPUT"
    out.mkdir(parents=True, exist_ok=True)
    events = []
    rows = ["Step Id,Name,Type,Duration(us),Start Time(us)"]
    t_ms = 1.0
    truth = {}
    for sid, (label, kernels) in enumerate(specs):
        dur_ms = sum(k[1] for k in kernels) / 1000.0 + 1.0
        events.append({
            "ph": "X", "name": f"ProfilerStep#{sid}", "pid": 100, "tid": 100,
            "ts": f"{(BASE_NS + t_ms * MS) / 1000.0:.3f}", "dur": dur_ms * 1000.0,
            "cat": "cpu_op",
        })
        offset = t_ms
        for name, dur_us in kernels:
            rows.append(f"{sid},{name},AI_CORE,{dur_us},{BASE_NS / 1000.0 + offset * 1000:.1f}")
            offset += dur_us / 1000.0
        truth[sid] = label
        t_ms += dur_ms + 1.0
    (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
    (out / "kernel_details.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    return truth


class PrefillDecodeTests(unittest.TestCase):
    def _run(self, specs, vllm_version=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        truth = _build(root, specs)
        truth_path = root / "labels.json"
        truth_path.write_text(json.dumps({str(k): v for k, v in truth.items()}), encoding="utf-8")
        return mod.analyze(str(root), str(truth_path), vllm_version)

    def test_pure_prefill(self):
        result = self._run([("prefill", PREFILL)] * 4)
        self.assertEqual({s["label"] for s in result["per_step"]}, {"prefill"})
        self.assertGreaterEqual(result["confusion"]["accuracy"], 0.9)

    def test_pure_decode(self):
        result = self._run([("decode", DECODE)] * 4)
        self.assertEqual({s["label"] for s in result["per_step"]}, {"decode"})

    def test_interleaved(self):
        specs = [("prefill", PREFILL), ("decode", DECODE)] * 3
        result = self._run(specs)
        self.assertGreaterEqual(result["confusion"]["accuracy"], 0.9)

    def test_chunked_mixed(self):
        result = self._run([("mixed", MIXED)] * 4)
        labels = {s["label"] for s in result["per_step"]}
        self.assertTrue(labels <= {"mixed", "prefill", "decode"})
        self.assertGreaterEqual(result["confusion"]["accuracy"], 0.9)

    def test_unknown_when_no_kernels(self):
        result = self._run([("unknown", [])])
        self.assertEqual(result["per_step"][0]["label"], "unknown")
        self.assertGreater(result["metrics"][4]["base"], 0.0)

    def test_contract_fields(self):
        result = self._run([("prefill", PREFILL), ("decode", DECODE)])
        for key in ("skill", "schema_version", "mode", "inputs", "data_quality",
                    "metrics", "per_step", "summary", "notes"):
            self.assertIn(key, result)
        self.assertIn("confusion", result)
        for s in result["per_step"]:
            for k in ("label", "confidence", "prefill_score", "decode_score", "kernel_count"):
                self.assertIn(k, s)
        self.assertIn("four_class", result["phase_summary"])
        self.assertIn("calibration", result)
        html = mod.render_html(result)
        self.assertIn("Prefill", html)
        self.assertIn("各阶段四分类", html)

    def test_unknown_warns_and_degrades(self):
        result = self._run([("unknown", [])])
        self.assertEqual(result["per_step"][0]["label"], "unknown")
        self.assertTrue(any("unknown" in d for d in result["data_quality"]["degraded"]))
        um = next(m for m in result["metrics"] if m["name"] == "unknown_ratio")
        self.assertEqual(um["verdict"], "regressed")
        self.assertIn(result["data_quality"]["confidence"], ("medium", "low"))

    def test_no_profilerstep_uses_kernel_details(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        _build(root, [("prefill", PREFILL), ("decode", DECODE)])
        out = root / "ASCEND_PROFILER_OUTPUT"
        events = [
            e for e in json.loads((out / "trace_view.json").read_text(encoding="utf-8"))
            if not e["name"].startswith("ProfilerStep#")
        ]
        (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
        result = mod.analyze(str(root))
        self.assertTrue(result["inputs"]["steps"].startswith("kernel_details"))
        self.assertEqual(len(result["per_step"]), 2)
        self.assertEqual({s["label"] for s in result["per_step"]}, {"prefill", "decode"})

    def test_four_class_and_default_calibration(self):
        result = self._run([("prefill", PREFILL), ("decode", DECODE)])
        four = result["phase_summary"]["four_class"]
        self.assertIn("Computing", four["prefill"])
        self.assertGreater(four["prefill"]["total_ms"], 0)
        self.assertEqual(result["calibration"]["reference_vllm"], "0.23.0rc1")
        self.assertTrue(result["calibration"]["calibrated"])

    def test_version_calibration_downgrades(self):
        result = self._run([("prefill", PREFILL)], vllm_version="0.20.0")
        self.assertFalse(result["calibration"]["calibrated"])
        self.assertIn(result["data_quality"]["confidence"], ("medium", "low"))
        self.assertTrue(any("未校准" in n for n in result["notes"]))

    def test_zero_duration_events_fall_back_to_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            steps, source = mod.detect_steps(
                None, [(1, 0, "x", "cpu_op", 1, 1, {})], Path(tmp)
            )
        self.assertEqual(source, "window")
        self.assertEqual(len(steps), 1)

    def test_comm_and_quant_signals_in_scores(self):
        base = {
            "kernel_count": 10, "kernel_dur_ms": 1.0, "mean_kernel_us": 100.0,
            "attention_dur_share": 0.0, "gemm_dur_share": 0.0, "sample_ratio": 0.0,
            "quant_ratio": 0.0, "small_kernel_ratio": 0.0, "comm_dur_share": 0.0,
        }
        gs = {"median_dur_us": 100.0, "median_count": 10, "median_enqueue": 10}
        base_scores = mod.classify(dict(base), gs, 10)[2]
        comm_scores = mod.classify({**base, "comm_dur_share": 0.8}, gs, 10)[2]
        quant_scores = mod.classify({**base, "quant_ratio": 0.5}, gs, 10)[2]
        self.assertGreater(comm_scores["prefill"], base_scores["prefill"])
        self.assertGreater(quant_scores["decode"], base_scores["decode"])



class ReviewFixTests(unittest.TestCase):
    def _run(self, specs):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        truth = _build(root, specs)
        truth_path = root / "labels.json"
        truth_path.write_text(
            json.dumps({str(k): v for k, v in truth.items()}), encoding="utf-8")
        return mod.analyze(str(root), str(truth_path))

    def test_trace_kernels_only_inside_step_window(self):
        steps = [(0, 0, 1_000), (1, 2_000, 3_000)]
        events = [
            (500, 100, "K0", "AI_CORE", 200, 1, {"task id": 1}),
            (1_500, 100, "Gap", "AI_CORE", 200, 1, {"task id": 2}),
            (2_500, 100, "K1", "AI_CORE", 200, 1, {"task id": 3}),
        ]
        groups, source = mod.load_kernels(Path("/nonexistent"), events, 100, steps)
        self.assertEqual(source, "trace_view.json")
        self.assertEqual([k["name"] for k in groups.get(0, [])], ["K0"])
        self.assertEqual([k["name"] for k in groups.get(1, [])], ["K1"])
        self.assertNotIn("Gap", sum((v for v in groups.values()), []))
        enq = mod.enqueue_by_step(
            [(500, 10, "Enqueue@x", "enqueue", 100, 1, {}),
             (1_500, 10, "Enqueue@y", "enqueue", 100, 1, {})],
            100, steps)
        self.assertEqual(enq, {0: 1})

    def test_analysis_db_only_constructs_steps(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            con = sqlite3.connect(root / "analysis.db")
            con.execute(
                "CREATE TABLE StepTraceTime(step INTEGER, free REAL, preparing REAL, stage REAL)")
            con.execute("INSERT INTO StepTraceTime VALUES(0,1000,500,10000)")
            con.execute("INSERT INTO StepTraceTime VALUES(1,2000,1000,20000)")
            con.commit()
            con.close()
            result = mod.analyze(str(root))
            self.assertEqual(result["inputs"]["steps"], "analysis.db:StepTraceTime")
            self.assertEqual([s["step"] for s in result["per_step"]], [0, 1])
            self.assertAlmostEqual(result["per_step"][0]["dur_ms"], 10.0, places=3)
            self.assertAlmostEqual(result["per_step"][1]["dur_ms"], 20.0, places=3)

    def test_kernel_details_csv_file_as_input(self):
        with tempfile.TemporaryDirectory() as d:
            compact = Path(d)
            csv_path = compact / "kernel_details.csv"
            csv_path.write_text(
                "Step Id,Name,Type,Duration(us),Start Time(us)\n"
                "0,MatMul,AI_CORE,100,1700000000000\n",
                encoding="utf-8")
            result = mod.analyze(str(csv_path))
            self.assertEqual(result["inputs"]["steps"], "kernel_details")

    def test_profiler_db_file_as_input(self):
        with tempfile.TemporaryDirectory() as d:
            compact = Path(d)
            db = compact / "ascend_pytorch_profiler_0.db"
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE STEP_TIME(id INTEGER, startNs INTEGER, endNs INTEGER)")
            con.execute("INSERT INTO STEP_TIME VALUES(0,?,?)",
                        (1_700_000_000_000, 1_700_000_010_000))
            con.commit(); con.close()
            result = mod.analyze(str(db))
            self.assertEqual(result["inputs"]["steps"], "STEP_TIME")

    def test_empty_dir_reports_missing_sidecars(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(FileNotFoundError) as ctx:
                mod.analyze(d)
            self.assertIn("缺少 trace_view.json", str(ctx.exception))

    def test_trace_with_analysis_db_uses_trace_timebase(self):
        # 有 trace 时不能用 analysis.db 的相对边界，否则时间基错配会丢光 kernel。
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "ASCEND_PROFILER_OUTPUT"
            out.mkdir(parents=True)
            events = []
            for i in range(5):
                events.append({
                    "ph": "X", "name": "MatMul", "pid": 200, "tid": 1,
                    "ts": f"{1_700_000_000_000 + i * 10_000}", "dur": "5000",
                    "cat": "AI_CORE", "args": {"task id": i},
                })
            (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
            con = sqlite3.connect(out / "analysis.db")
            con.execute(
                "CREATE TABLE StepTraceTime(step INTEGER, free REAL, preparing REAL, stage REAL)")
            con.execute("INSERT INTO StepTraceTime VALUES(0,1000,500,10000)")
            con.execute("INSERT INTO StepTraceTime VALUES(1,2000,1000,20000)")
            con.commit(); con.close()
            result = mod.analyze(str(out))
            self.assertNotEqual(result["inputs"]["steps"], "analysis.db:StepTraceTime")
            total = sum(s["kernel_count"] for s in result["per_step"])
            self.assertGreater(total, 0)
            sidecars = result["data_quality"]["sidecars"]
            self.assertEqual(len(sidecars), len(set(sidecars)))

    def test_no_host_evidence_keeps_device_kernels(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "ASCEND_PROFILER_OUTPUT"
            out.mkdir(parents=True)
            events = [{
                "ph": "X", "name": "MatMul", "pid": 200, "tid": 1,
                "ts": "1000.0", "dur": "5000.0", "cat": "AI_CORE",
                "args": {"task id": 1},
            }]
            (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
            loaded, host_pid, _ = mod.load_trace(out / "trace_view.json")
            self.assertIsNone(host_pid)
            result = mod.analyze(str(out))
            self.assertGreater(result["per_step"][0]["kernel_count"], 0)

    def test_four_class_uses_kernel_interval_union(self):
        steps = [(0, 0, 10_000_000)]  # 10ms
        kernels = {0: [
            {"name": "MatMul", "dur_us": 5000, "start_ns": 0, "end_ns": 5_000_000},
            {"name": "MatMul", "dur_us": 5000, "start_ns": 0, "end_ns": 5_000_000},
        ]}
        four = mod.four_class_by_step(steps, kernels)[0]
        self.assertAlmostEqual(four["Computing"], 5.0, places=3)
        self.assertAlmostEqual(four["Free"], 5.0, places=3)
        self.assertAlmostEqual(four["total_ms"], 10.0, places=3)

    def test_confusion_counts_out_of_vocab_truth(self):
        # 词表外真值（如 warmup）归入 unknown 行，不能静默丢弃导致 total 偏小。
        mat = mod.confusion_of(
            {0: "prefill", 1: "decode"},
            {0: "prefill", 1: "warmup", 2: "decode"},
        )
        self.assertEqual(mat["total"], 3)
        self.assertEqual(mat["matrix"]["unknown"]["decode"], 1)
        self.assertEqual(mat["matrix"]["decode"]["unknown"], 1)

    def test_one_or_two_steps_confidence_not_high(self):
        result = self._run([("prefill", PREFILL), ("decode", DECODE)])
        self.assertEqual(len(result["per_step"]), 2)
        self.assertIn(result["data_quality"]["confidence"], ("low", "medium"))
        self.assertTrue(any("个 step" in d for d in result["data_quality"]["degraded"]))

if __name__ == "__main__":
    unittest.main()
