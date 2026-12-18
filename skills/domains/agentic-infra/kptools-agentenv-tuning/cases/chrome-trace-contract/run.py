"""Tier A: AgentENV Chrome Trace schema, validation and CLI checks."""

import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/export_chrome_trace.py"
SPEC = importlib.util.spec_from_file_location("agentenv_chrome_trace", SCRIPT)
exporter = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(exporter)


def span(name, timestamp, duration_ms=10, key=None):
    record = {
        "name": name,
        "path": [name] if key is None else ["api_root", name],
        "timestamp": timestamp,
        "duration_ms": duration_ms,
        "busy_ms": duration_ms / 2,
        "idle_ms": duration_ms / 2,
        "line": 1,
        "fields": {"message": "close"},
    }
    if key is not None:
        record.update(key=key, operation=key.split(":")[0], stage=key.split(":")[1], status="ok")
    return record


def operation(name, timestamp, stages=None):
    root = span(f"api_{name}", timestamp, 100)
    root["path"] = ["sandboxes", f"api_{name}"]
    current = {
        "client_ms": 101,
        "root": root,
        "function_spans": [span(f"api_{name}", timestamp, 100)],
        "stages": stages or [],
        "firecracker": {},
    }
    if name == "resume":
        current["first_touch"] = {
            "firstExecMs": 20,
            "firstExecStartedAt": "2026-01-01T00:00:04.000Z",
            "firstExecEndedAt": "2026-01-01T00:00:04.020Z",
            "firstExecDeltaMs": 10,
            "secondExecMs": 10,
            "secondExecStartedAt": "2026-01-01T00:00:04.100Z",
            "secondExecEndedAt": "2026-01-01T00:00:04.110Z",
            "readColdMs": 30,
            "readColdMsStartedAt": "2026-01-01T00:00:04.200Z",
            "readColdMsEndedAt": "2026-01-01T00:00:04.230Z",
            "readColdDeltaMs": 20,
            "readColdBytes": 1048576,
        }
    return current


def summary(rounds=1):
    memory_stage = span("sandbox_stage", "2026-01-01T00:00:02.050Z", 20, "capture:memory_read_compact")
    fc_stage = span("sandbox_stage", "2026-01-01T00:00:02.040Z", 15, "capture:fc_pause")
    load_stage = span("sandbox_stage", "2026-01-01T00:00:03.040Z", 15, "launch:load_snapshot")
    pause = operation("pause", "2026-01-01T00:00:02.100Z", [fc_stage, memory_stage])
    pause["firecracker"] = {
        "pause_vm": {"count": 1, "values_ms": [14.5], "match_max_error_ms": 0.2}
    }
    pause["memory"] = [{
        "dirty_bytes": 2097152,
        "memory_read_bytes": 1048576,
        "memory_read_calls": 4,
        "memory_read_syscall_ms": 3.5,
    }]
    resume = operation("resume", "2026-01-01T00:00:03.100Z", [load_stage])
    resume["firecracker"] = {
        "load_snapshot": {"count": 1, "values_ms": [14.2], "match_max_error_ms": 0.3}
    }
    return {
        "node": "source-node",
        "validation": {
            "all_required_stages_complete": True,
            "all_native_api_links": True,
            "firecracker_links_complete": True,
            "first_touch_complete": True,
        },
        "rounds": [{
            "sandbox_id": f"sandbox-{index}",
            "operations": {
                "create": operation("create", "2026-01-01T00:00:01.100Z"),
                "pause": copy.deepcopy(pause),
                "resume": copy.deepcopy(resume),
            },
        } for index in range(rounds)],
    }


def write_summary(directory, node, document):
    path = Path(directory) / node / "chain-summary.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    return exporter.Source(node, path)


class ChromeTraceTests(unittest.TestCase):
    def test_single_node_event_contract(self):
        with tempfile.TemporaryDirectory(prefix="agentenv-trace-case-") as directory:
            trace, stats = exporter.export([write_summary(directory, "node-a", summary())])
        events = trace["traceEvents"]
        self.assertEqual(trace["otherData"]["format"], "Chrome Trace Event Format")
        self.assertEqual(stats["node-a"]["rounds"], 1)
        self.assertEqual(stats["node-a"]["request_roots"], 3)
        self.assertEqual(stats["node-a"]["lifecycle_links"], 2)
        self.assertEqual(stats["node-a"]["counters"], 2)
        self.assertEqual(sum(event["ph"] == "X" for event in events), 9)
        create_event = next(event for event in events if event.get("name") == "api_create")
        self.assertEqual(create_event["ts"], 1767225601000000.0)
        self.assertEqual(create_event["dur"], 100000.0)
        self.assertEqual(sum(event["ph"] == "s" for event in events), 2)
        self.assertEqual(sum(event["ph"] == "f" for event in events), 2)
        flow_events = [event for event in events if event["ph"] in ("s", "f")]
        self.assertTrue(all(isinstance(event["id"], int) for event in flow_events))
        self.assertEqual(len({event["id"] for event in flow_events}), 2)
        fc_event = next(event for event in events if event.get("name") == "capture:fc_pause")
        self.assertEqual(fc_event["ts"], 1767225602025000.0)
        self.assertEqual(fc_event["dur"], 15000.0)
        self.assertEqual(fc_event["args"]["firecracker_api_ms"], [14.5])
        first_exec = next(event for event in events if event.get("name") == "client:first_exec")
        self.assertEqual(first_exec["dur"], 20000)
        process = next(event for event in events if event.get("name") == "process_name")
        self.assertEqual(process["args"]["name"], "node-a")

    def test_dynamic_rounds_and_multiple_nodes(self):
        with tempfile.TemporaryDirectory(prefix="agentenv-trace-case-") as directory:
            sources = [
                write_summary(directory, "node-a", summary(rounds=2)),
                write_summary(directory, "node-b", summary(rounds=1)),
            ]
            trace, stats = exporter.export(sources)
        self.assertEqual(stats["node-a"]["rounds"], 2)
        self.assertEqual(stats["node-b"]["rounds"], 1)
        self.assertEqual(stats["node-a"]["request_roots"], 6)
        self.assertEqual(sum(event["ph"] == "s" for event in trace["traceEvents"]), 6)
        flow_ids = {event["id"] for event in trace["traceEvents"] if event["ph"] == "s"}
        self.assertEqual(len(flow_ids), 6)
        self.assertTrue(all(isinstance(flow_id, int) for flow_id in flow_ids))
        process_names = {
            event["args"]["name"] for event in trace["traceEvents"]
            if event.get("name") == "process_name"
        }
        self.assertEqual(process_names, {"node-a", "node-b"})

    def test_negative_first_touch_delta_is_preserved(self):
        document = summary()
        document["rounds"][0]["operations"]["resume"]["first_touch"]["firstExecDeltaMs"] = -2.5
        with tempfile.TemporaryDirectory(prefix="agentenv-trace-case-") as directory:
            trace, _ = exporter.export([write_summary(directory, "node-a", document)])
        event = next(event for event in trace["traceEvents"] if event.get("name") == "client:first_exec")
        self.assertEqual(event["args"]["first_minus_second_ms"], -2.5)

    def test_missing_read_cold_bytes_is_optional(self):
        document = summary()
        del document["rounds"][0]["operations"]["resume"]["first_touch"]["readColdBytes"]
        with tempfile.TemporaryDirectory(prefix="agentenv-trace-case-") as directory:
            source = write_summary(directory, "node-a", document)
            output = Path(directory) / "trace.json"
            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "--input", f"node-a={source.path}", "--output", str(output)],
                capture_output=True, text=True, check=False, timeout=10,
            )
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            self.assertNotIn("Traceback", completed.stdout + completed.stderr)
            trace = json.loads(output.read_text(encoding="utf-8"))
        counter = next(event for event in trace["traceEvents"] if event.get("name") == "first touch")
        self.assertNotIn("cold read MiB", counter["args"])
        self.assertEqual(counter["args"]["cold read ms"], 30)
        read_cold = next(event for event in trace["traceEvents"] if event.get("name") == "client:read_cold")
        self.assertNotIn("read_bytes", read_cold["args"])

    def test_varying_operation_counts_use_unique_tids(self):
        document = summary(rounds=2)
        document["rounds"][0]["operations"]["custom"] = operation(
            "custom", "2026-01-01T00:00:05.100Z"
        )
        with tempfile.TemporaryDirectory(prefix="agentenv-trace-case-") as directory:
            trace, _ = exporter.export([write_summary(directory, "node-a", document)])
        tracks = [
            event for event in trace["traceEvents"]
            if event.get("name") == "thread_name"
        ]
        tids = [event["tid"] for event in tracks]
        self.assertEqual(len(tracks), 7)
        self.assertEqual(len(set(tids)), 7)
        self.assertEqual(sorted(tids), list(range(1, 8)))

    def test_all_first_touch_timestamps_are_validated(self):
        fields = (
            "firstExecStartedAt", "firstExecEndedAt",
            "secondExecStartedAt", "secondExecEndedAt",
            "readColdMsStartedAt", "readColdMsEndedAt",
        )
        for field in fields:
            for value in ("not-a-timestamp", "2026-01-01T00:00:04.000"):
                with self.subTest(field=field, value=value):
                    document = summary()
                    document["rounds"][0]["operations"]["resume"]["first_touch"][field] = value
                    with tempfile.TemporaryDirectory(prefix="agentenv-trace-case-") as directory:
                        source = write_summary(directory, "node-a", document)
                        with self.assertRaises(exporter.ExportError):
                            exporter.export([source])

    def test_output_race_preserves_competing_file(self):
        with tempfile.TemporaryDirectory(prefix="agentenv-trace-case-") as directory:
            output = Path(directory) / "trace.json"
            real_link = exporter.os.link

            def competing_writer(source, target):
                Path(target).write_text("competing trace", encoding="utf-8")
                real_link(source, target)

            with mock.patch.object(exporter.os, "link", side_effect=competing_writer):
                with self.assertRaises(FileExistsError):
                    exporter.write_trace(output, {"traceEvents": []})
            self.assertEqual(output.read_text(encoding="utf-8"), "competing trace")
            self.assertFalse(list(Path(directory).glob(".trace.json.*.tmp")))

    def test_invalid_validation_and_timestamp_are_rejected(self):
        invalid = summary()
        invalid["validation"]["firecracker_links_complete"] = False
        naive = summary()
        naive["rounds"][0]["operations"]["create"]["root"]["timestamp"] = "2026-01-01T00:00:01.100"
        for document in (invalid, naive):
            with self.subTest(document=document["validation"]["firecracker_links_complete"]):
                with tempfile.TemporaryDirectory(prefix="agentenv-trace-case-") as directory:
                    source = write_summary(directory, "node-a", document)
                    with self.assertRaises(exporter.ExportError):
                        exporter.export([source])

    def test_cli_success_malformed_input_and_overwrite_protection(self):
        with tempfile.TemporaryDirectory(prefix="agentenv-trace-case-") as directory:
            source = write_summary(directory, "node-a", summary())
            output = Path(directory) / "trace.json"
            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "--input", f"node-a={source.path}", "--output", str(output)],
                capture_output=True, text=True, check=False, timeout=10,
            )
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            report = json.loads(completed.stdout)
            self.assertEqual(report["status"], "exported")
            self.assertEqual(report["nodes"]["node-a"]["rounds"], 1)
            original = output.read_text(encoding="utf-8")
            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "--input", f"node-a={source.path}", "--output", str(output)],
                capture_output=True, text=True, check=False, timeout=10,
            )
            self.assertEqual(completed.returncode, 2)
            self.assertEqual(output.read_text(encoding="utf-8"), original)

            malformed = Path(directory) / "malformed.json"
            malformed.write_text("not-json", encoding="utf-8")
            rejected = Path(directory) / "rejected.json"
            completed = subprocess.run(
                [sys.executable, str(SCRIPT), "--input", f"node-a={malformed}", "--output", str(rejected)],
                capture_output=True, text=True, check=False, timeout=10,
            )
            self.assertEqual(completed.returncode, 2)
            self.assertFalse(rejected.exists())
            self.assertNotIn("Traceback", completed.stdout + completed.stderr)


if __name__ == "__main__":
    result = unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(ChromeTraceTests)
    )
    destination = Path(__file__).parent / "results"
    destination.mkdir(exist_ok=True)
    (destination / "result.json").write_text(json.dumps({
        "success": result.wasSuccessful(),
        "tests_run": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "scope": "tier A offline conversion; no AgentENV runtime or Perfetto UI run",
    }, indent=2) + "\n", encoding="utf-8")
    raise SystemExit(0 if result.wasSuccessful() else 1)
