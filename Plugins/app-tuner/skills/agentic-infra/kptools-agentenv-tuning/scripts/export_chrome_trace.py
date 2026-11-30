#!/usr/bin/env python3
"""Export AgentENV chain-summary.json files as Chrome Trace Event Format."""

import argparse
from dataclasses import dataclass
from datetime import datetime
import json
import math
import os
from pathlib import Path
import sys
import tempfile


OPERATION_ORDER = {"create": 0, "pause": 1, "resume": 2}
FC_STAGES = {
    "capture:fc_pause": "pause_vm",
    "capture:vm_state_snapshot": "diff_snapshot",
    "launch:load_snapshot": "load_snapshot",
    "launch:resume_vm": "resume_vm",
}
VALIDATION_FLAGS = (
    "all_required_stages_complete",
    "all_native_api_links",
    "firecracker_links_complete",
    "first_touch_complete",
)


class ExportError(ValueError):
    pass


@dataclass(frozen=True)
class Source:
    node: str
    path: Path


def mapping(value, context):
    if not isinstance(value, dict):
        raise ExportError(f"{context} must be an object")
    return value


def sequence(value, context):
    if not isinstance(value, list):
        raise ExportError(f"{context} must be an array")
    return value


def text(value, context):
    if not isinstance(value, str) or not value.strip():
        raise ExportError(f"{context} must be a non-empty string")
    return value


def number(value, context):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ExportError(f"{context} must be a number")
    if not math.isfinite(value) or value < 0:
        raise ExportError(f"{context} must be finite and non-negative")
    return float(value)


def signed_number(value, context):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ExportError(f"{context} must be a number")
    if not math.isfinite(value):
        raise ExportError(f"{context} must be finite")
    return float(value)


def timestamp_us(value, context):
    raw = text(value, context)
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as error:
        raise ExportError(f"{context} is not a valid ISO timestamp: {raw}") from error
    if parsed.tzinfo is None:
        raise ExportError(f"{context} must include a timezone: {raw}")
    return parsed.timestamp() * 1_000_000


def record_window(record, context):
    duration_ms = number(record.get("duration_ms"), f"{context}.duration_ms")
    end_us = timestamp_us(record.get("timestamp"), f"{context}.timestamp")
    return end_us - duration_ms * 1000, end_us, duration_ms * 1000


def ordered_operations(operations):
    return sorted(
        operations,
        key=lambda name: (OPERATION_ORDER.get(name, len(OPERATION_ORDER)), name),
    )


def optional_number(container, key):
    value = container.get(key)
    if value is None:
        return None
    return number(value, key)


def add_first_touch(events, current, source, sandbox_id, pid, tid):
    first_touch = mapping(current.get("first_touch"), "resume.first_touch")
    probes = (
        ("first_exec", "firstExecMs", "firstExecStartedAt", "firstExecEndedAt"),
        ("second_exec", "secondExecMs", "secondExecStartedAt", "secondExecEndedAt"),
        ("read_cold", "readColdMs", "readColdMsStartedAt", "readColdMsEndedAt"),
    )
    for name, duration_key, started_key, ended_key in probes:
        duration_ms = number(first_touch.get(duration_key), f"first_touch.{duration_key}")
        started_at = text(first_touch.get(started_key), f"first_touch.{started_key}")
        ended_at = text(first_touch.get(ended_key), f"first_touch.{ended_key}")
        started_us = timestamp_us(started_at, f"first_touch.{started_key}")
        timestamp_us(ended_at, f"first_touch.{ended_key}")
        args = {
            "node": source.node,
            "sandbox_id": sandbox_id,
            "operation": "resume_post",
            "measurement": "client wall time",
            "duration_ms": duration_ms,
            "started_at": started_at,
            "ended_at": ended_at,
            "logical_track": "post-resume client probe on the resume track",
        }
        if name == "first_exec" and first_touch.get("firstExecDeltaMs") is not None:
            args["first_minus_second_ms"] = signed_number(
                first_touch["firstExecDeltaMs"], "first_touch.firstExecDeltaMs"
            )
        if name == "read_cold":
            if first_touch.get("readColdDeltaMs") is not None:
                args["cold_minus_warm_ms"] = signed_number(
                    first_touch["readColdDeltaMs"], "first_touch.readColdDeltaMs"
                )
            if first_touch.get("readColdBytes") is not None:
                args["read_bytes"] = number(first_touch["readColdBytes"], "first_touch.readColdBytes")
        events.append({
            "ph": "X",
            "pid": pid,
            "tid": tid,
            "ts": started_us,
            "dur": duration_ms * 1000,
            "name": f"client:{name}",
            "cat": "agentenv.first_touch",
            "args": args,
        })
    if first_touch.get("readColdMsEndedAt") is not None:
        args = {
            "first exec ms": number(first_touch["firstExecMs"], "first_touch.firstExecMs"),
            "cold read ms": number(first_touch["readColdMs"], "first_touch.readColdMs"),
        }
        if first_touch.get("readColdBytes") is not None:
            args["cold read MiB"] = number(
                first_touch["readColdBytes"], "first_touch.readColdBytes"
            ) / 1048576
        events.append({
            "ph": "C",
            "pid": pid,
            "tid": tid,
            "ts": timestamp_us(first_touch["readColdMsEndedAt"], "first_touch.readColdMsEndedAt"),
            "name": "first touch",
            "args": args,
        })


def export_node(source, pid):
    try:
        summary = json.loads(source.path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ExportError(f"{source.path}: invalid JSON: {error}") from error
    summary = mapping(summary, str(source.path))
    validation = mapping(summary.get("validation"), f"{source.node}.validation")
    failed_flags = [flag for flag in VALIDATION_FLAGS if validation.get(flag) is not True]
    if failed_flags:
        raise ExportError(
            f"{source.node}: input validation is incomplete or failed: {', '.join(failed_flags)}"
        )
    rounds = sequence(summary.get("rounds"), f"{source.node}.rounds")
    if not rounds:
        raise ExportError(f"{source.node}: rounds must not be empty")

    events = []
    request_roots = 0
    next_tid = 1
    for round_index, round_value in enumerate(rounds, 1):
        round_data = mapping(round_value, f"{source.node}.rounds[{round_index - 1}]")
        sandbox_id = text(round_data.get("sandbox_id"), f"{source.node} round {round_index}.sandbox_id")
        operations = mapping(round_data.get("operations"), f"{source.node} round {round_index}.operations")
        if not operations:
            raise ExportError(f"{source.node} round {round_index}: operations must not be empty")
        operation_names = ordered_operations(operations)
        root_by_operation = {}

        for operation in operation_names:
            operation = text(operation, f"{source.node} round {round_index} operation")
            current = mapping(operations[operation], f"{source.node} round {round_index}.{operation}")
            tid = next_tid
            next_tid += 1
            events.extend([
                {"ph": "M", "pid": pid, "tid": tid, "name": "thread_name",
                 "args": {"name": f"{operation} · {sandbox_id} · round {round_index}"}},
                {"ph": "M", "pid": pid, "tid": tid, "name": "thread_sort_index",
                 "args": {"sort_index": tid}},
            ])
            function_spans = sequence(current.get("function_spans"), f"{operation}.function_spans")
            stages = sequence(current.get("stages"), f"{operation}.stages")
            records = [(record, False) for record in function_spans] + [(record, True) for record in stages]
            client_ms = optional_number(current, "client_ms")

            for record_value, is_stage in records:
                record = mapping(record_value, f"{operation} record")
                record_name = text(record.get("name"), f"{operation} record.name")
                path = sequence(record.get("path"), f"{operation} record.path")
                start_us, end_us, duration_us = record_window(record, f"{operation} record")
                stage_key = record.get("key") if is_stage else None
                name = text(stage_key, f"{operation} stage.key") if stage_key is not None else record_name
                args = {
                    "node": source.node,
                    "sandbox_id": sandbox_id,
                    "operation": operation,
                    "client_ms": client_ms,
                    "span_name": record_name,
                    "span_path": path,
                    "parent_span": path[-2] if len(path) > 1 else None,
                    "busy_ms": optional_number(record, "busy_ms"),
                    "idle_ms": optional_number(record, "idle_ms"),
                    "source_line": record.get("line"),
                    "duration_basis": "span.elapsed_ms" if is_stage else "time.busy + time.idle",
                    "start_basis": "close_timestamp - duration",
                    "logical_track": "one sandbox operation, not an OS thread",
                    "source_chain_summary": str(source.path),
                    "firecracker_log": str(source.path.parent / "firecracker" / sandbox_id / "firecracker.log"),
                }
                if is_stage:
                    args.update(
                        operation_group=record.get("operation"),
                        stage=record.get("stage"),
                        status=record.get("status"),
                    )
                else:
                    fields = record.get("fields", {})
                    args.update(mapping(fields, f"{operation} record.fields"))
                if stage_key in FC_STAGES:
                    firecracker = mapping(current.get("firecracker", {}), f"{operation}.firecracker")
                    action = firecracker.get(FC_STAGES[stage_key])
                    if action is not None:
                        action = mapping(action, f"{operation}.firecracker.{FC_STAGES[stage_key]}")
                        if action.get("count"):
                            args["firecracker_api_ms"] = action.get("values_ms", [])
                            args["firecracker_match_max_error_ms"] = action.get("match_max_error_ms")
                events.append({
                    "ph": "X", "pid": pid, "tid": tid, "ts": start_us, "dur": duration_us,
                    "name": name, "cat": f"agentenv.{operation}", "args": args,
                })
                if stage_key == "capture:memory_read_compact":
                    for memory_value in sequence(current.get("memory", []), f"{operation}.memory"):
                        memory = mapping(memory_value, f"{operation}.memory record")
                        events.append({
                            "ph": "C", "pid": pid, "tid": tid, "ts": end_us,
                            "name": "memory snapshot",
                            "args": {
                                "dirty MiB": number(memory.get("dirty_bytes"), "dirty_bytes") / 1048576,
                                "read MiB": number(memory.get("memory_read_bytes"), "memory_read_bytes") / 1048576,
                                "read calls": number(memory.get("memory_read_calls"), "memory_read_calls"),
                                "read syscall ms": number(memory.get("memory_read_syscall_ms"), "memory_read_syscall_ms"),
                            },
                        })

            root = mapping(current.get("root"), f"{operation}.root")
            root_start, root_end, _ = record_window(root, f"{operation}.root")
            root_by_operation[operation] = (tid, root_start, root_end)
            request_roots += 1
            if operation == "resume":
                add_first_touch(events, current, source, sandbox_id, pid, tid)

        for source_operation, target_operation in (("create", "pause"), ("pause", "resume")):
            if source_operation not in root_by_operation or target_operation not in root_by_operation:
                continue
            source_tid, _, source_end = root_by_operation[source_operation]
            target_tid, target_start, _ = root_by_operation[target_operation]
            flow_id = (pid << 32) + (round_index << 1) + (source_operation == "pause")
            events.append({
                "ph": "s", "pid": pid, "tid": source_tid, "ts": source_end,
                "id": flow_id, "name": "sandbox lifecycle", "cat": "agentenv.lifecycle",
                "args": {"sandbox_id": sandbox_id, "next_operation": target_operation},
            })
            events.append({
                "ph": "f", "pid": pid, "tid": target_tid, "ts": target_start,
                "id": flow_id, "name": "sandbox lifecycle", "cat": "agentenv.lifecycle",
                "bp": "e", "args": {"sandbox_id": sandbox_id, "previous_operation": source_operation},
            })

    source_node = text(summary.get("node", source.node), f"{source.node}.node")
    events.extend([
        {"ph": "M", "pid": pid, "tid": 0, "name": "process_name", "args": {"name": source.node}},
        {"ph": "M", "pid": pid, "tid": 0, "name": "source_node", "args": {"name": source_node}},
        {"ph": "M", "pid": pid, "tid": 0, "name": "process_labels",
         "args": {"labels": str(source.path)}},
        {"ph": "M", "pid": pid, "tid": 0, "name": "process_sort_index", "args": {"sort_index": pid}},
    ])
    return events, {
        "rounds": len(rounds),
        "complete_spans": sum(event["ph"] == "X" for event in events),
        "request_roots": request_roots,
        "lifecycle_links": sum(event["ph"] == "s" for event in events),
        "counters": sum(event["ph"] == "C" for event in events),
    }


def export(sources):
    events = []
    stats = {}
    for pid, source in enumerate(sources, 1):
        node_events, node_stats = export_node(source, pid)
        events.extend(node_events)
        stats[source.node] = node_stats
    events.sort(key=lambda event: (
        event.get("ts", 0), event.get("pid", 0), event.get("tid", 0),
        -event.get("dur", 0), event["ph"] != "M", event["ph"],
    ))
    return {
        "traceEvents": events,
        "displayTimeUnit": "ms",
        "otherData": {
            "format": "Chrome Trace Event Format",
            "nodes": ",".join(source.node for source in sources),
            "source_files": {source.node: str(source.path) for source in sources},
            "track_semantics": "tid is a logical sandbox-operation track, not an OS thread",
            "start_timestamp_semantics": "span close timestamp minus reported duration",
            "function_duration_semantics": "reported time.busy + time.idle; stages use exact elapsed_ms",
            "first_touch_timestamp_semantics": "client ISO timestamps locate events; dur uses measured elapsed time",
            "first_touch_probe_semantics": "first_exec, second_exec and read_cold are post-resume client wall-time probes",
            "node_statistics": json.dumps(stats, ensure_ascii=False, sort_keys=True),
        },
    }, stats


def parse_source(value):
    node, separator, path = value.partition("=")
    if not separator or not node.strip() or not path.strip():
        raise argparse.ArgumentTypeError("input must use NODE=/path/to/chain-summary.json")
    return Source(node=node.strip(), path=Path(path).expanduser())


def write_trace(output, trace):
    if output.exists():
        raise ExportError(f"output already exists: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=output.parent,
            prefix=f".{output.name}.", suffix=".tmp", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            json.dump(trace, stream, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            stream.write("\n")
        os.link(temporary, output)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input", action="append", type=parse_source, required=True, metavar="NODE=PATH",
        help="chain-summary.json input; repeat for multiple nodes",
    )
    parser.add_argument("--output", type=Path, required=True, help="new Chrome Trace JSON path")
    arguments = parser.parse_args(argv)
    nodes = [source.node for source in arguments.input]
    if len(set(nodes)) != len(nodes):
        parser.error("input node names must be unique")
    try:
        trace, stats = export(arguments.input)
        write_trace(arguments.output, trace)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(json.dumps({
        "status": "exported",
        "output": str(arguments.output),
        "format": "Chrome Trace Event Format",
        "trace_events": len(trace["traceEvents"]),
        "nodes": stats,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
