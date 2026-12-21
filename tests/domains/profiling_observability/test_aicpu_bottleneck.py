"""kptools-ascend-profiling-aicpu-bottleneck 的契约测试。"""

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SKILL = ROOT / "skills/domains/profiling-observability/ascend-bottlenecks/kptools-ascend-profiling-aicpu-bottleneck"
SCRIPT = SKILL / "scripts/aicpu_bottleneck.py"

SPEC = importlib.util.spec_from_file_location("aicpu_mod", SCRIPT)
aicpu = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(aicpu)


def meta(pid, name):
    return {"ph": "M", "name": "process_name", "pid": pid, "args": {"name": name}}


def step(index, start_us, dur_us):
    return {"ph": "X", "name": "ProfilerStep#%d" % index, "pid": 1, "tid": 1,
            "ts": str(start_us), "dur": str(dur_us), "cat": "cpu_op"}


def aicpu_ev(name, start_us, dur_us=100, stream=136, task_id=1, pid=153024):
    return {"ph": "X", "name": name, "pid": pid, "tid": stream,
            "ts": str(start_us), "dur": str(dur_us),
            "args": {"Task Type": "AI_CPU", "Physic Stream Id": stream,
                     "Task Id": task_id, "connection_id": 9000 + task_id}}


def aicore_ev(name, start_us, dur_us=50, stream=47, task_id=100,
              task_type="AI_CORE", pid=153024):
    return {"ph": "X", "name": name, "pid": pid, "tid": stream,
            "ts": str(start_us), "dur": str(dur_us),
            "args": {"Task Type": task_type, "Physic Stream Id": stream,
                     "Task Id": task_id}}


def kernel_row(name, start_us, dur_us=100, step_id=0, task_id=1,
               accel="AI_CPU", state="static", shape="N/A", dtype="N/A", stream=136):
    return {"Step Id": str(step_id), "Task ID": str(task_id), "Stream ID": str(stream),
            "Name": name, "OP State": state, "Accelerator Core": accel,
            "Start Time(us)": str(start_us), "Duration(us)": str(dur_us),
            "Input Shapes": shape, "Input Data Types": dtype}


def comm_entry(family, start_us, wait_ms=0.2, sync_ms=None, transit_ms=0.0,
               size_mb=0.032768, suffix=0):
    return {
        "Communication Time Info": {
            "Start Timestamp(us)": start_us,
            "Elapse Time(ms)": wait_ms,
            "Transit Time(ms)": transit_ms,
            "Wait Time(ms)": wait_ms,
            "Synchronization Time(ms)": wait_ms if sync_ms is None else sync_ms,
        },
        "Communication Bandwidth Info": {
            "SDMA": {"Transit Size(MB)": size_mb, "Bandwidth(GB/s)": 19.7},
        },
        "name": "hcom_%s__%d" % (family, suffix),
    }


def communication(steps):
    result = {}
    for sid, entries in steps.items():
        collective = {}
        for index, item in enumerate(entries):
            key = "hcom_%s__%d" % (item["name"].split("__")[0].replace("hcom_", ""), index)
            collective[key] = {"Communication Time Info": item["Communication Time Info"],
                               "Communication Bandwidth Info": item["Communication Bandwidth Info"]}
        result["step%d" % sid] = {"collective": collective, "p2p": {}}
    return result


def write_capture(root, events, rows=None, comm=None):
    out = Path(root) / "ASCEND_PROFILER_OUTPUT"
    out.mkdir(parents=True, exist_ok=True)
    (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
    if rows is not None:
        fields = ["Step Id", "Task ID", "Stream ID", "Name", "OP State",
                  "Accelerator Core", "Start Time(us)", "Duration(us)",
                  "Input Shapes", "Input Data Types"]
        import csv
        with open(out / "kernel_details.csv", "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            for row in rows:
                writer.writerow(row)
    if comm is not None:
        (out / "communication.json").write_text(json.dumps(comm), encoding="utf-8")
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


def win(start_us, end_us, step_id=0):
    return {"start_ns": int(start_us * 1000), "end_ns": int(end_us * 1000),
            "step": step_id}


class AICPUBottleneckTests(unittest.TestCase):
    def analyse(self, root, events, rows=None, comm=None, windows=None, **kwargs):
        out = write_capture(root, events, rows, comm)
        jp = write_windows(Path(root) / "fw.json", out, windows or [win(0, 10000)])
        return aicpu.analyse_capture(out, jp, **kwargs)

    def test_communication_aicpu_not_fallback(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000),
                  aicpu_ev("allreduceAicpuKernel", 1000, 100, task_id=1)]
        rows = [kernel_row("allreduceAicpuKernel", 1000, 100, task_id=1)]
        comm = communication({0: [comm_entry("allReduce", 1000, wait_ms=0.4)]})
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, rows, comm)
            task = env["aicpu_windows"][0]
            self.assertEqual(task["reason"], "communication_aicpu")
            self.assertFalse(task["fallback"])
            self.assertAlmostEqual(task["comm_wait_us"], 400.0, places=3)
            self.assertEqual(task["queue_source"], "communication.json:Wait Time")
            self.assertEqual(env["aicpu_summary"]["by_reason"]["communication_aicpu"], 1)
            self.assertEqual(env["data_quality"]["comm_source"], "communication.json")
            self.assertAlmostEqual(task["comm_sync_us"], 400.0, places=3)
            self.assertAlmostEqual(task["comm_transit_us"], 0.0, places=3)
            self.assertEqual(task["comm_size_bytes"], 34360)
            self.assertAlmostEqual(task["comm_bandwidth_gbps"], 19.7, places=3)
            self.assertTrue(env["ai_core_comparison"][0]["aicpu_only"])

    def test_dynamic_shape_fallback(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000),
                  aicpu_ev("aclnnFoo_AicpuKernel", 1000, 100, task_id=2),
                  aicore_ev("aclnnFoo_AiCore_Foo", 1100, 40, task_id=102)]
        rows = [kernel_row("aclnnFoo_AicpuKernel", 1000, 100, task_id=2,
                           state="dynamic", shape="4;4", dtype="INT32"),
                kernel_row("aclnnFoo_AiCore_Foo", 1100, 40, task_id=102,
                           accel="AI_CORE", state="static", shape="4;4", dtype="INT32")]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, rows)
            task = env["aicpu_windows"][0]
            self.assertEqual(task["reason"], "dynamic_shape")
            self.assertTrue(task["fallback"])
            self.assertEqual(task["reason_source"], "kernel_details.csv:OP State")

    def test_small_shape_fallback_and_ratio(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000),
                  aicpu_ev("aclnnAdd_AicpuKernel", 1000, 80, task_id=3),
                  aicore_ev("aclnnAdd_AddAiCore_Add", 1100, 40, task_id=103)]
        rows = [kernel_row("aclnnAdd_AicpuKernel", 1000, 80, task_id=3,
                           shape="4;4", dtype="INT32"),
                kernel_row("aclnnAdd_AddAiCore_Add", 1100, 40, task_id=103,
                           accel="AI_CORE", shape="4;4", dtype="INT32")]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, rows)
            task = env["aicpu_windows"][0]
            self.assertEqual(task["reason"], "small_shape")
            self.assertTrue(task["fallback"])
            self.assertEqual(task["shape_elements"], 16)
            comparison = env["ai_core_comparison"][0]
            self.assertEqual(comparison["family"], "add")
            self.assertEqual(comparison["ai_core_count"], 1)
            self.assertAlmostEqual(comparison["duration_ratio"], 2.0, places=3)
            self.assertFalse(comparison["aicpu_only"])

    def test_unsupported_without_counterpart(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000),
                  aicpu_ev("aclnnFoo_AicpuKernel", 1000, 80, task_id=4),
                  aicore_ev("aclnnBar_AiCoreKernel", 1100, 40, task_id=104)]
        rows = [kernel_row("aclnnFoo_AicpuKernel", 1000, 80, task_id=4,
                           shape="4;4", dtype="INT32"),
                kernel_row("aclnnBar_AiCoreKernel", 1100, 40, task_id=104,
                           accel="AI_CORE", shape="4;4", dtype="INT32")]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, rows)
            task = env["aicpu_windows"][0]
            self.assertEqual(task["reason"], "unsupported")
            self.assertTrue(task["fallback"])
            self.assertEqual(task["reason_source"], "no_ai_core_counterpart")
            self.assertTrue(env["ai_core_comparison"][0]["aicpu_only"])

    def test_aicpu_only_trace_without_core_data_keeps_unknown(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000),
                  aicpu_ev("aclnnFoo_AicpuKernel", 1000, 80, task_id=4)]
        rows = [kernel_row("aclnnFoo_AicpuKernel", 1000, 80, task_id=4,
                           shape="4;4", dtype="INT32")]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, rows)
            task = env["aicpu_windows"][0]
            self.assertEqual(task["reason"], "unknown")
            self.assertIsNone(task["fallback"])
            self.assertFalse(env["data_quality"]["ai_core_available"])

    def test_ai_core_comparison_is_same_step_only(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 5000),
                  step(1, 5000, 5000),
                  aicpu_ev("aclnnAdd_AicpuKernel", 1000, 80, task_id=9),
                  aicore_ev("aclnnAdd_AddAiCore_Add", 6000, 40, task_id=109)]
        rows = [kernel_row("aclnnAdd_AicpuKernel", 1000, 80, step_id=0,
                           task_id=9, shape="4;4", dtype="INT32"),
                kernel_row("aclnnAdd_AddAiCore_Add", 6000, 40, step_id=1,
                           task_id=109, accel="AI_CORE", shape="4;4", dtype="INT32")]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, rows)
            comparison = env["ai_core_comparison"][0]
            self.assertEqual(comparison["family"], "add")
            self.assertEqual(comparison["ai_core_count"], 0)
            self.assertTrue(comparison["aicpu_only"])
            self.assertIsNone(comparison["duration_ratio"])

    def test_unknown_when_counterpart_shape_missing(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000),
                  aicpu_ev("aclnnAdd_AicpuKernel", 1000, 80, task_id=5),
                  aicore_ev("aclnnAdd_AddAiCore_Add", 1100, 40, task_id=105)]
        rows = [kernel_row("aclnnAdd_AicpuKernel", 1000, 80, task_id=5,
                           shape="N/A", dtype="N/A"),
                kernel_row("aclnnAdd_AddAiCore_Add", 1100, 40, task_id=105,
                           accel="AI_CORE", shape="N/A", dtype="N/A")]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, rows)
            task = env["aicpu_windows"][0]
            self.assertEqual(task["reason"], "unknown")
            self.assertIsNone(task["fallback"])

    def test_shape_and_dtype_known(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000),
                  aicpu_ev("aclnnAdd_AicpuKernel", 1000, 80, task_id=6),
                  aicore_ev("aclnnAdd_AddAiCore_Add", 1100, 40, task_id=106)]
        rows = [kernel_row("aclnnAdd_AicpuKernel", 1000, 80, task_id=6,
                           shape="4;4", dtype="INT32"),
                kernel_row("aclnnAdd_AddAiCore_Add", 1100, 40, task_id=106,
                           accel="AI_CORE", shape="4;4", dtype="INT32")]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, rows)
            self.assertEqual(env["aicpu_summary"]["shape_known_pct"], 100.0)
            self.assertEqual(env["aicpu_summary"]["dtype_known_pct"], 100.0)
            self.assertEqual(env["aicpu_windows"][0]["shape"], "4;4")

    def test_stream_gap_is_queue_fallback(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000),
                  aicpu_ev("aclnnFoo_AicpuKernel", 1000, 10, task_id=7),
                  aicpu_ev("aclnnBar_AicpuKernel", 1020, 10, task_id=8)]
        rows = [kernel_row("aclnnFoo_AicpuKernel", 1000, 10, task_id=7),
                kernel_row("aclnnBar_AicpuKernel", 1020, 10, task_id=8)]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, rows)
            second = [task for task in env["aicpu_windows"]
                      if task["op"] == "aclnnBar_AicpuKernel"][0]
            self.assertAlmostEqual(second["stream_gap_us"], 10.0, places=3)
            self.assertEqual(second["queue_source"], "stream_gap")

    def test_comm_pairing_by_step_order(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000),
                  aicpu_ev("allreduceAicpuKernel", 1000, 100, task_id=11),
                  aicpu_ev("allreduceAicpuKernel", 1200, 100, task_id=12)]
        rows = [kernel_row("allreduceAicpuKernel", 1000, 100, task_id=11),
                kernel_row("allreduceAicpuKernel", 1200, 100, task_id=12)]
        comm = communication({0: [comm_entry("allReduce", 1000, wait_ms=0.1),
                                  comm_entry("allReduce", 1200, wait_ms=0.3)]})
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, rows, comm)
            by_start = sorted(env["aicpu_windows"], key=lambda task: task["start_us"])
            self.assertEqual(by_start[0]["comm_match"], "step_order")
            self.assertAlmostEqual(by_start[0]["queue_wait_us"], 100.0, places=3)
            self.assertAlmostEqual(by_start[1]["queue_wait_us"], 300.0, places=3)
            self.assertEqual(env["data_quality"]["comm"]["matched_entries"], 2)

    def test_comm_ambiguous_group_is_not_forced(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000),
                  aicpu_ev("allgatherAicpuKernel", 1000, 100, task_id=21)]
        rows = [kernel_row("allgatherAicpuKernel", 1000, 100, task_id=21,
                           state="dynamic")]
        comm = communication({0: [comm_entry("allGather", 1000, wait_ms=0.1),
                                  comm_entry("allGather", 1000.5, wait_ms=0.2)]})
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, rows, comm)
            task = env["aicpu_windows"][0]
            self.assertEqual(task["reason"], "communication_aicpu")
            self.assertEqual(task["comm_match"], "ambiguous")
            self.assertIsNone(task["comm_wait_us"])
            self.assertEqual(env["data_quality"]["comm"]["match_rate_pct"], 0.0)
            self.assertEqual(env["data_quality"]["comm"]["ambiguous"][0]["comm_count"], 2)

    def test_free_overlap_union_not_sum(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000),
                  aicpu_ev("aclnnFoo_AicpuKernel", 1000, 100, task_id=31),
                  aicpu_ev("aclnnBar_AicpuKernel", 1050, 100, task_id=32)]
        rows = [kernel_row("aclnnFoo_AicpuKernel", 1000, 100, task_id=31),
                kernel_row("aclnnBar_AicpuKernel", 1050, 100, task_id=32)]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, rows, windows=[win(1000, 1200)])
            body = env["free_windows"][0]["aicpu_bottleneck"]
            self.assertAlmostEqual(body["overlap_us"], 150.0, places=3)
            self.assertAlmostEqual(body["overlap_pct"], 75.0, places=3)
            self.assertEqual(body["task_count"], 2)
            self.assertTrue(body["aicpu_in_free"])
            self.assertEqual(env["free_windows"][0]["id"], "free-0001")
            self.assertEqual(env["free_windows"][0]["step"], 0)

    def test_window_top_ops_use_clipped_busy(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000),
                  aicpu_ev("aclnnLong_AicpuKernel", 900, 300, task_id=35)]
        rows = [kernel_row("aclnnLong_AicpuKernel", 900, 300, task_id=35)]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, rows, windows=[win(1000, 1100)])
            body = env["free_windows"][0]["aicpu_bottleneck"]
            self.assertAlmostEqual(body["overlap_us"], 100.0, places=3)
            self.assertAlmostEqual(body["top_ops"][0]["busy_us"], 100.0, places=3)

    def test_free_overlap_ignores_between_window_gap(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000),
                  aicpu_ev("aclnnFoo_AicpuKernel", 1500, 100, task_id=41)]
        rows = [kernel_row("aclnnFoo_AicpuKernel", 1500, 100, task_id=41)]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, rows, windows=[win(0, 1000), win(3000, 4000)])
            self.assertEqual(env["aicpu_summary"]["free_overlap_us"], 0.0)
            self.assertEqual(env["aicpu_summary"]["free_overlap_pct"], 0.0)

    def test_no_aicpu(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000),
                  aicore_ev("aclnnAdd_AddAiCore_Add", 1000, 40)]
        rows = [kernel_row("aclnnAdd_AddAiCore_Add", 1000, 40, accel="AI_CORE")]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, rows)
            self.assertEqual(env["aicpu_summary"]["count"], 0)
            self.assertEqual(env["data_quality"]["confidence"], "low")
            self.assertTrue(any(item["rule"] == "no_aicpu" for item in env["findings"]))

    def test_no_kernel_csv_degradation(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000),
                  aicpu_ev("allreduceAicpuKernel", 1000, 100, task_id=51)]
        comm = communication({0: [comm_entry("allReduce", 1000)]})
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, None, comm)
            self.assertFalse(env["data_quality"]["kernel_csv_available"])
            self.assertEqual(env["data_quality"]["confidence"], "medium")
            self.assertEqual(env["aicpu_windows"][0]["reason"], "communication_aicpu")

    def test_csv_only_fallback(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000)]
        rows = [kernel_row("aclnnFoo_AicpuKernel", 1000, 100, task_id=61,
                           state="dynamic", shape="4;4", dtype="INT32")]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, rows)
            self.assertEqual(env["aicpu_summary"]["count"], 1)
            self.assertEqual(env["aicpu_windows"][0]["reason"], "dynamic_shape")
            self.assertEqual(env["data_quality"]["aicpu_csv_count"], 1)

    def test_determinism(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000),
                  aicpu_ev("allreduceAicpuKernel", 1000, 100, task_id=71)]
        rows = [kernel_row("allreduceAicpuKernel", 1000, 100, task_id=71)]
        comm = communication({0: [comm_entry("allReduce", 1000)]})
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events, rows, comm)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 10000)])
            first = aicpu.analyse_capture(out, jp)
            second = aicpu.analyse_capture(out, jp)
            self.assertEqual(first["aicpu_summary"], second["aicpu_summary"])
            self.assertEqual(first["data_quality"], second["data_quality"])

    def test_cli_json_and_html(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000),
                  aicpu_ev("allreduceAicpuKernel", 1000, 100, task_id=81)]
        rows = [kernel_row("allreduceAicpuKernel", 1000, 100, task_id=81)]
        comm = communication({0: [comm_entry("allReduce", 1000)]})
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(Path(d) / "cap", events, rows, comm)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 10000)])
            json_path = Path(d) / "out.json"
            html_path = Path(d) / "out.html"
            run = subprocess.run(
                [sys.executable, str(SCRIPT), str(out), "--free-windows-json", str(jp),
                 "--json", str(json_path), "--out-html", str(html_path)],
                capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["skill"], "kptools-ascend-profiling-aicpu-bottleneck")
            self.assertIn("aicpu_summary", payload)
            self.assertIn("<html", html_path.read_text(encoding="utf-8"))


    def test_dsa_sqe_counts_as_device_busy(self):
        events = [meta(153024, "Ascend Hardware"),
                  aicore_ev("dsa_a", 0, 1000, task_id=11, task_type="DSA_SQE"),
                  aicore_ev("dsa_b", 2000, 1000, task_id=12, task_type="DSA_SQE")]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            env = aicpu.analyse_capture(out)
            self.assertTrue(env["free_windows"])
            self.assertEqual(len(env["free_windows"]), 1)
            self.assertAlmostEqual(env["free_windows"][0]["duration_us"], 1000.0)
            self.assertIn("device_busy_complement", env["data_quality"]["free_window_source"])

    def test_hcom_prefix_pairs_by_family(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000),
                  aicpu_ev("hcom_allreduce_1", 1000, 100, task_id=21)]
        comm = communication({0: [comm_entry("allReduce", 1000)]})
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, comm=comm)
            task = env["aicpu_windows"][0]
            self.assertEqual(task["comm_match"], "step_order")
            self.assertEqual(env["data_quality"]["comm"]["ambiguous"], [])

    def test_comm_match_rate_uses_candidate_denominator(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000),
                  aicpu_ev("hcom_allreduce_1", 1000, 100, task_id=31)]
        comm = communication({0: [comm_entry("allReduce", 1000)],
                              1: [comm_entry("allGather", 5000)]})
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, comm=comm)
            quality = env["data_quality"]["comm"]
            self.assertEqual(quality["total_entries"], 2)
            self.assertEqual(quality["candidate_entries"], 1)
            self.assertEqual(quality["match_rate_pct"], 100.0)
            self.assertFalse(any(item["rule"] == "comm_pairing_incomplete"
                                 for item in env["findings"]))

    def test_malformed_sidecar_elements_degrade(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000),
                  aicpu_ev("allreduceAicpuKernel", 1000, 100, task_id=41)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            (out / "communication.json").write_text(json.dumps([1, 2]), encoding="utf-8")
            env = aicpu.analyse_capture(out)
            self.assertFalse(env["data_quality"]["comm"]["available"])
            self.assertTrue(any("顶层不是对象" in item
                                for item in env["data_quality"]["degraded"]))
            (out / "profiler_info_0.json").write_text(json.dumps(["bad"]),
                                                      encoding="utf-8")
            self.assertIsNone(aicpu.detect_rank(out))
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = Path(d) / "fw.json"
            jp.write_text(json.dumps({"inputs": ["x"], "free_windows": ["bad"]}),
                         encoding="utf-8")
            env = aicpu.analyse_capture(out, str(jp))
            self.assertTrue(any("非对象窗口条目" in item
                                for item in env["data_quality"]["degraded"]))
            jp.write_text(json.dumps({"inputs": ["x"],
                                      "free_windows": [{"start_ns": 0, "end_ns": 1000000}]}),
                         encoding="utf-8")
            env = aicpu.analyse_capture(out, str(jp))
            self.assertEqual(env["data_quality"]["window_count"], 1)

    def test_cli_refuses_overwriting_inputs_and_duplicate_outputs(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000),
                  aicpu_ev("allreduceAicpuKernel", 1000, 100, task_id=51)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            trace = out / "trace_view.json"
            original = trace.read_text(encoding="utf-8")
            run = subprocess.run(
                [sys.executable, str(SCRIPT), str(out), "--json", str(trace)],
                capture_output=True, text=True)
            self.assertEqual(run.returncode, 3, run.stderr)
            self.assertEqual(trace.read_text(encoding="utf-8"), original)
            target = Path(d) / "out.json"
            run = subprocess.run(
                [sys.executable, str(SCRIPT), str(out), "--json", str(target),
                 "--out-html", str(target)],
                capture_output=True, text=True)
            self.assertEqual(run.returncode, 3, run.stderr)
            self.assertFalse(target.exists())

    def test_cli_rejects_missing_rank(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 10000),
                  aicpu_ev("allreduceAicpuKernel", 1000, 100, task_id=61)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            (out.parent / "profiler_info_0.json").write_text(
                json.dumps({"rank_id": 0}), encoding="utf-8")
            run = subprocess.run([sys.executable, str(SCRIPT), str(out), "--rank", "1"],
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 3, run.stderr)
            self.assertIn("rank=1", run.stderr)
            (out.parent / "profiler_info_0.json").unlink()
            env = aicpu.analyse_capture(out, rank=2)
            self.assertTrue(any("无法核实 rank" in item
                                for item in env["data_quality"]["degraded"]))

    def test_ratio_computed_only_on_steps_with_both_sides(self):
        events = [meta(153024, "Ascend Hardware"), step(0, 0, 5000), step(1, 5000, 5000),
                  aicpu_ev("aclnnAdd_AicpuKernel", 1000, 10, task_id=71),
                  aicpu_ev("aclnnAdd_AicpuKernel", 6000, 100, task_id=72),
                  aicore_ev("aclnnAdd_AddAiCore_Add", 1100, 10, task_id=171)]
        rows = [kernel_row("aclnnAdd_AicpuKernel", 1000, 10, task_id=71,
                           shape="4;4", dtype="INT32"),
                kernel_row("aclnnAdd_AicpuKernel", 6000, 100, step_id=1, task_id=72,
                           shape="4;4", dtype="INT32"),
                kernel_row("aclnnAdd_AddAiCore_Add", 1100, 10, task_id=171,
                           accel="AI_CORE", shape="4;4", dtype="INT32")]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, rows)
            comparison = env["ai_core_comparison"][0]
            self.assertEqual(comparison["aicpu_count"], 2)
            self.assertEqual(comparison["aicpu_paired_count"], 1)
            self.assertAlmostEqual(comparison["duration_ratio"], 1.0, places=3)

    def test_window_fragments_outside_steps_kept_as_null(self):
        events = [meta(153024, "Ascend Hardware"), meta(300, "Overlap Analysis"),
                  step(0, 20, 10),
                  {"ph": "X", "name": "Free", "pid": 300, "tid": 0,
                   "ts": "10", "dur": "30"}]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            env = aicpu.analyse_capture(out)
            windows = [(w["start_us"], w["end_us"], w["step"]) for w in env["free_windows"]]
            self.assertEqual(windows, [(10.0, 20.0, None), (20.0, 30.0, 0), (30.0, 40.0, None)])
            self.assertAlmostEqual(sum(w["duration_us"] for w in env["free_windows"]), 30.0)

    def test_csv_step_ids_appear_in_by_step(self):
        events = []
        rows = [kernel_row("aclnnFoo_AicpuKernel", 1000, 80, step_id=7, task_id=81,
                           shape="4;4", dtype="INT32")]
        with tempfile.TemporaryDirectory() as d:
            env = self.analyse(d, events, rows)
            self.assertEqual(env["aicpu_summary"]["by_step"][0]["id"], 7)
            self.assertIsNone(env["aicpu_summary"]["by_step"][0]["start_us"])
            self.assertIsNone(env["aicpu_summary"]["by_step"][0]["end_us"])
            self.assertEqual(env["aicpu_summary"]["by_step"][0]["aicpu_count"], 1)


class SkillIntegrityTests(unittest.TestCase):
    def test_frontmatter_references_and_evals(self):
        import re

        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        frontmatter = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        self.assertIsNotNone(frontmatter, "SKILL.md 缺少 frontmatter")
        self.assertIn("name: %s" % SKILL.name, frontmatter.group(1))
        self.assertTrue((SKILL / "references/aicpu-attribution.md").is_file())
        self.assertTrue((SKILL / "assets/report.css").is_file())
        evals = json.loads((SKILL / "evals/eval_queries.json").read_text(encoding="utf-8"))
        queries = evals["queries"]
        self.assertGreaterEqual(len(queries), 10)
        self.assertGreaterEqual(sum(1 for q in queries if q["should_trigger"]), 6)
        self.assertGreaterEqual(sum(1 for q in queries if not q["should_trigger"]), 4)


if __name__ == "__main__":
    unittest.main()
