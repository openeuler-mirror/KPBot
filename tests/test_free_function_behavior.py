"""kptools-ascend-profiling-free-function-behavior 的契约测试。"""

import csv
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/domains/profiling-observability/ascend-free-window/kptools-ascend-profiling-free-function-behavior"
SCRIPT = SKILL / "scripts/function_behavior.py"

SPEC = importlib.util.spec_from_file_location("function_behavior_mod", SCRIPT)
fb = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fb)


def meta(pid, name):
    return {"ph": "M", "name": "process_name", "pid": pid, "args": {"name": name}}


def step(index, start_us, dur_us):
    return {"ph": "X", "name": "ProfilerStep#%d" % index, "pid": 1, "tid": 1,
            "ts": str(start_us), "dur": str(dur_us), "cat": "cpu_op"}


def pf(name, start_us, dur_us, ident, parent=None, pid=149, tid=149):
    return {"ph": "X", "cat": "python_function", "name": name, "pid": pid, "tid": tid,
            "ts": str(start_us), "dur": str(dur_us),
            "args": {"Python id": ident, "Python parent id": parent}}


def cpu_op(name, start_us, dur_us, pid=149, tid=149):
    return {"ph": "X", "cat": "cpu_op", "name": name, "pid": pid, "tid": tid,
            "ts": str(start_us), "dur": str(dur_us), "args": {}}


def write_capture(root, events, kernel_rows=None, operator_rows=None, write_trace=True):
    out = Path(root) / "ASCEND_PROFILER_OUTPUT"
    out.mkdir(parents=True, exist_ok=True)
    if write_trace:
        (out / "trace_view.json").write_text(json.dumps(events), encoding="utf-8")
    if kernel_rows is not None:
        fields = ["Step Id", "Device_id", "Task ID", "Stream ID", "Name", "Type",
                  "Accelerator Core", "Start Time(us)", "Duration(us)",
                  "Input Shapes", "Output Shapes"]
        with open(out / "kernel_details.csv", "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields, restval="")
            writer.writeheader()
            writer.writerows(kernel_rows)
    if operator_rows is not None:
        fields = ["Name", "Input Shapes", "Call Stack", "Host Self Duration(us)",
                  "Host Total Duration(us)", "Device Self Duration(us)",
                  "Device Total Duration(us)"]
        with open(out / "operator_details.csv", "w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields, restval="")
            writer.writeheader()
            writer.writerows(operator_rows)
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


def krow(name, start_us, dur_us, step_id=0, shapes="8,2048", task_id=1):
    return {"Step Id": step_id, "Device_id": 0, "Task ID": task_id, "Stream ID": 1,
            "Name": name, "Type": name, "Accelerator Core": "AI_CORE",
            "Start Time(us)": str(start_us), "Duration(us)": str(dur_us),
            "Input Shapes": shapes, "Output Shapes": ""}


def logic_rows(csv_rows):
    rows = []
    for row in csv_rows:
        start = int(float(str(row["Start Time(us)"])) * 1000)
        dur = int(float(str(row["Duration(us)"])) * 1000)
        rows.append({"step": int(row["Step Id"]), "name": row["Name"],
                     "start_ns": start, "end_ns": start + dur, "duration_ns": dur,
                     "shapes": fb.parse_shape_text(row["Input Shapes"]),
                     "output_shapes": [], "task_id": 1, "stream": 1, "source": "test"})
    return rows


def layer_rows():
    rows = []
    task = 1
    for layer in range(3):
        for name, count in (("FusedInferAttentionScore", 1), ("MoeGatingTopK", 1),
                            ("AddRmsNormBias", 2)):
            for _ in range(count):
                rows.append(krow(name, task * 10, 5, shapes="8,16,128;8,2048"))
                task += 1
    rows.append(krow("aclnnMatmul_MatMulCommon_MatMulV2", 200, 5, shapes="8,2048;2560,2048"))
    rows.append(krow("aclnnMatmul_MatMulCommon_MatMulV2", 210, 5, shapes="8,2048;2560,2048"))
    rows.append(krow("aclnnMatmul_MatMulCommon_MatMulV2", 220, 5, shapes="8,2048;2560,2048"))
    rows.append(krow("aclnnMatmul_MatMulCommon_MatMulV2", 230, 5, shapes="8,2048;2560,2048"))
    return rows


class FunctionBehaviorTests(unittest.TestCase):
    def analyse(self, root, events, kernel_rows, windows, **kwargs):
        out = write_capture(root, events, kernel_rows=kernel_rows)
        jp = write_windows(Path(root) / "fw.json", out, windows)
        return out, jp, fb.analyse_capture(out, jp, **kwargs)

    def test_function_behavior_rules(self):
        self.assertEqual(fb.behavior_of_function("vllm_ascend/attention/attention_v1.py(1): forward")[0],
                         "attention")
        self.assertEqual(fb.behavior_of_function("torch_npu/npu/graphs.py(99): replay")[0], "graph")
        self.assertEqual(fb.behavior_of_function("<built-in method acquire of _thread.lock>")[0], "lock")
        self.assertEqual(fb.behavior_of_function("<built-in function _npu_synchronize>")[0], "sync")
        self.assertEqual(fb.behavior_of_function("compiler.py(1): get_property_key")[0], "other")

    def test_shape_parser_tolerant(self):
        shapes = fb.parse_shape_text('"8, 16, 128;3728,128,256;N/A;;1;7"')
        self.assertEqual(shapes[0], [8, 16, 128])
        self.assertEqual(shapes[1], [3728, 128, 256])
        self.assertIsNone(shapes[2])
        self.assertIsNone(shapes[3])
        self.assertEqual(shapes[4:], [[1], [7]])

    def test_op_module_mapping(self):
        config = {"hidden_size": 2048, "num_attention_heads": 16, "num_key_value_heads": 2,
                  "vocab_size": 151936, "intermediate_size": 768}
        self.assertEqual(fb.layer_and_module_of_op("FusedInferAttentionScore", [], config)[0],
                         "attention")
        module, sub = fb.layer_and_module_of_op("MoeGatingTopK", [], config)
        self.assertEqual((module, sub), ("moe", "gating"))
        self.assertEqual(fb.layer_and_module_of_op("AddRmsNormBias", [], config)[0], "norm")
        module, sub = fb.layer_and_module_of_op(
            "aclnnMatmul_MatMulCommon_MatMulV2",
            fb.parse_shape_text("8,2048;2560,2048"), config)
        self.assertEqual((module, sub), ("linear", "qkv"))
        module, sub = fb.layer_and_module_of_op(
            "aclnnMatmul_MatMulCommon_MatMulV2",
            fb.parse_shape_text("8,2048;151936,2048"), config)
        self.assertEqual((module, sub), ("linear", "lm_head"))

    def test_layer_inference_and_assignment(self):
        rows = logic_rows(layer_rows())
        num, source, confidence = fb.infer_num_layers(rows, None, {}, [], [])
        self.assertEqual(num, 3)
        self.assertEqual(source, "sequence_periodicity")
        self.assertIn(confidence, ("high", "medium"))
        fb.assign_layers(rows, num)
        attention = [row["layer"] for row in rows if row["name"] == "FusedInferAttentionScore"]
        norm = [row["layer"] for row in rows if row["name"] == "AddRmsNormBias"]
        matmul = [row["layer"] for row in rows if "MatMul" in row["name"]]
        self.assertEqual(attention, [0, 1, 2])
        self.assertEqual(norm, [0, 0, 1, 1, 2, 2])
        self.assertTrue(all(layer is None for layer in matmul))

    def test_num_layers_config_override(self):
        rows = logic_rows(layer_rows())
        num, source, confidence = fb.infer_num_layers(rows, None, {"num_hidden_layers": 2}, [], [])
        self.assertEqual((num, source), (2, "config"))
        self.assertEqual(confidence, "high")

    def test_no_layer_inference(self):
        rows = logic_rows([krow("FusedInferAttentionScore", 0, 5), krow("Other", 10, 5),
                           krow("Another", 20, 5)])
        num, source, confidence = fb.infer_num_layers(rows, None, {}, [], [])
        self.assertIsNone(num)
        self.assertEqual(source, "none")
        self.assertEqual(confidence, "low")

    def test_next_op_immediate_and_layered_fallback(self):
        near = [
            {"step": 0, "name": "fill", "start_ns": 100_000, "end_ns": 105_000,
             "duration_ns": 5_000, "shapes": [[1]], "output_shapes": [], "task_id": 1,
             "stream": 1, "layer": None},
            {"step": 0, "name": "FusedInferAttentionScore", "start_ns": 120_000,
             "end_ns": 125_000, "duration_ns": 5_000, "shapes": [[8, 16, 128]],
             "output_shapes": [], "task_id": 2, "stream": 1, "layer": 0},
        ]
        context, reason = fb.next_op_context({"start_ns": 0, "end_ns": 95_000, "step": 0},
                                             fb.by_step(near), {}, 0)
        self.assertIsNone(reason)
        self.assertEqual(context["relation"], "next_layered_op")
        self.assertEqual(context["layer"], 0)
        far = [near[0], dict(near[1], start_ns=1_000_000, end_ns=1_005_000)]
        context, reason = fb.next_op_context({"start_ns": 0, "end_ns": 95_000, "step": 0},
                                             fb.by_step(far), {}, 0)
        self.assertIsNone(reason)
        self.assertEqual(context["relation"], "next_op")
        self.assertIsNone(context["layer"])

    def test_host_ops_in_window(self):
        events = [meta(149, "Python"), step(0, 0, 10),
                  cpu_op("aclnnFusedInferAttentionScoreV3", 1, 2),
                  cpu_op("acl_memcpy_host_to_device", 2, 1),
                  cpu_op("aten::as_strided", 3, 1)]
        with tempfile.TemporaryDirectory() as d:
            out, _, env = self.analyse(d, events, [], [win(0, 10)])
            host_ops = env["free_windows"][0]["function_behavior"]["host_ops"]
            behaviors = {item["behavior"] for item in host_ops}
            self.assertIn("attention", behaviors)
            self.assertIn("memcpy", behaviors)
            self.assertIn("dispatch", behaviors)
            self.assertTrue(env["host_op_map"])
            self.assertEqual(env["data_quality"]["host_op_source"], "trace:enqueue/cpu_op")

    def test_operator_details_global(self):
        operator_rows = [
            {"Name": "aclnnFusedInferAttentionScoreV3", "Host Self Duration(us)": "5",
             "Host Total Duration(us)": "6"},
            {"Name": "acl_memcpy_host_to_device", "Host Self Duration(us)": "1",
             "Host Total Duration(us)": "1"},
        ]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, [], operator_rows=operator_rows)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 10)])
            env = fb.analyse_capture(out, jp)
            names = {item["name"]: item for item in env["host_op_map"]}
            self.assertEqual(names["aclnnFusedInferAttentionScoreV3"]["behavior"], "attention")
            self.assertEqual(env["data_quality"]["host_op_source"], "operator_details.csv")

    def test_consume_t5_3_json(self):
        events = [meta(149, "Python"), step(0, 0, 10)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 10)])
            hp = Path(d) / "host.json"
            hp.write_text(json.dumps({
                "skill": "kptools-ascend-profiling-free-host-stack",
                "inputs": {"capture": str(out), "trace": str(out / "trace_view.json")},
                "free_windows": [{"id": "free-0001", "host_stack": {"top_functions": [
                    {"name": "attention_v1.py(*): forward",
                     "raw": "vllm_ascend/attention/attention_v1.py(1): forward",
                     "self_us": 5.0}]}}],
            }), encoding="utf-8")
            env = fb.analyse_capture(out, jp, host_stack_json=hp)
            self.assertEqual(env["data_quality"]["stack_source"], "t5_3_json")
            self.assertEqual(env["free_windows"][0]["function_behavior"]["top_behaviors"][0]["behavior"],
                             "attention")

    def test_host_stack_mismatch_falls_back(self):
        events = [meta(149, "Python"), step(0, 0, 10),
                  pf("attention_v1.py(1): forward", 0, 5, 1)]
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, events)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 10)])
            hp = Path(d) / "host.json"
            hp.write_text(json.dumps({"inputs": {"capture": "/tmp/other"}, "free_windows": []}),
                          encoding="utf-8")
            env = fb.analyse_capture(out, jp, host_stack_json=hp)
            self.assertEqual(env["data_quality"]["stack_source"], "python_function")
            self.assertTrue(any("不匹配" in item for item in env["data_quality"]["degraded"]))

    def test_no_stack_degrade_keeps_layer_map(self):
        rows = layer_rows()
        with tempfile.TemporaryDirectory() as d:
            out, _, env = self.analyse(d, [meta(149, "Python"), step(0, 0, 10)], rows,
                                       [win(0, 10)])
            self.assertEqual(env["data_quality"]["stack_source"], "none")
            self.assertFalse(env["free_windows"][0]["function_behavior"]["stack_present"])
            self.assertEqual(env["data_quality"]["num_layers"], 3)
            self.assertTrue(env["layer_map"])

    def test_no_shape_does_not_guess_layer(self):
        rows = [krow("MoeGatingTopK_layer_99", 100, 5, shapes="N/A")]
        with tempfile.TemporaryDirectory() as d:
            out, _, env = self.analyse(d, [meta(149, "Python"), step(0, 0, 10)], rows,
                                       [win(0, 10)])
            self.assertIsNone(env["data_quality"]["num_layers"])
            context = env["free_windows"][0]["function_behavior"]["layer_context"]
            self.assertIsNone(context["layer"])
            self.assertEqual(context["module"], "moe")

    def test_determinism(self):
        rows = layer_rows()
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, [meta(149, "Python"), step(0, 0, 10)], kernel_rows=rows)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 100)])
            first = fb.analyse_capture(out, jp)
            second = fb.analyse_capture(out, jp)
            self.assertEqual(first["free_windows"], second["free_windows"])
            self.assertEqual(first["data_quality"], second["data_quality"])

    def test_cli_json_and_html(self):
        rows = layer_rows()
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(Path(d) / "cap", [meta(149, "Python"), step(0, 0, 10)],
                                kernel_rows=rows)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 100)])
            json_path = Path(d) / "out.json"
            html_path = Path(d) / "out.html"
            run = subprocess.run(
                [sys.executable, str(SCRIPT), str(out), "--free-windows-json", str(jp),
                 "--json", str(json_path), "--out-html", str(html_path)],
                capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertEqual(payload["skill"], "kptools-ascend-profiling-free-function-behavior")
            self.assertIn("function_behavior", payload["free_windows"][0])
            self.assertIn("<html", html_path.read_text(encoding="utf-8"))


    def test_malformed_trace_elements_degrade(self):
        rows = layer_rows()
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, [meta(149, "Python"), step(0, 0, 10), "not-an-event",
                                    42, None], kernel_rows=rows)
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 100)])
            env = fb.analyse_capture(out, jp)
            self.assertTrue(any("非对象元素" in note for note in env["data_quality"]["degraded"]))
            self.assertTrue(env["free_windows"])
            self.assertIn("function_behavior", env["free_windows"][0])

    def test_malformed_profiler_info_degrades_rank(self):
        rows = layer_rows()
        with tempfile.TemporaryDirectory() as d:
            out = write_capture(d, [meta(149, "Python"), step(0, 0, 10)], kernel_rows=rows)
            (out / "profiler_info_0.json").write_text(json.dumps([1, 2, 3]), encoding="utf-8")
            self.assertIsNone(fb.detect_rank(out))
            jp = write_windows(Path(d) / "fw.json", out, [win(0, 100)])
            env = fb.analyse_capture(out, jp)
            self.assertTrue(env["free_windows"])


class SkillIntegrityTests(unittest.TestCase):
    def test_frontmatter_references_and_evals(self):
        import re

        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        frontmatter = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        self.assertIsNotNone(frontmatter, "SKILL.md 缺少 frontmatter")
        self.assertIn("name: %s" % SKILL.name, frontmatter.group(1))
        self.assertTrue((SKILL / "references/function-behavior-map.md").is_file())
        self.assertTrue((SKILL / "assets/report.css").is_file())
        evals = json.loads((SKILL / "evals/eval_queries.json").read_text(encoding="utf-8"))
        queries = evals["queries"]
        self.assertGreaterEqual(len(queries), 10)
        self.assertGreaterEqual(sum(1 for q in queries if q["should_trigger"]), 6)
        self.assertGreaterEqual(sum(1 for q in queries if not q["should_trigger"]), 4)


if __name__ == "__main__":
    unittest.main()
