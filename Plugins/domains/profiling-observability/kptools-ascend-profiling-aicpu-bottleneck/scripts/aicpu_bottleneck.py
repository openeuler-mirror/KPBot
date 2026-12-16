#!/usr/bin/env python3
"""T5-11: Free 窗口 / step 内的 AICPU 瓶颈定位。

窗口与 step 推导复用 T5-0/T5-9 的口径（复制并注明来源）：
  Free 优先取 trace Overlap Analysis 的 FREE；缺失时用设备 busy 补集。
  AICPU 主源为 trace 的 Task Type=AI_CPU，kernel_details.csv 补充 OP State、
  shape/dtype；communication.json 可选补充通信 wait/sync/transit。
  AICPU 时间始终与 AI Core 分开，不把 AICPU 当 AI Core，也不改写 Free 窗口。
"""

import argparse
import bisect
import csv
import html
import json
import re
import sys
from pathlib import Path

SCHEMA_VERSION = 1
SKILL_NAME = "kptools-ascend-profiling-aicpu-bottleneck"
AICPU_TASK_TYPE = "AI_CPU"
AI_CORE_TASK_TYPES = {"AI_CORE", "AI_VECTOR_CORE", "MIX_AIC", "MIX_AIV"}
COMM_TASK_TYPES = {"COMMUNICATION"}
COPY_TASK_TYPES = {"SDMA_SQE", "PCIE_DMA_SQE"}
OA_NAMES = {"Computing", "Communication", "Communication(Not Overlapped)", "Free"}
CONF_RANK = {"low": 0, "medium": 1, "high": 2}
REASONS = ("communication_aicpu", "dynamic_shape", "small_shape", "unsupported", "unknown")
COMM_KEYWORDS = ("allreduce", "allgather", "reducescatter", "broadcast", "alltoall",
                 "hcom", "hccl", "c10d", "all_reduce", "all_gather")
BACKEND_TOKENS = {"aclnn", "npu", "ascend", "aicpu", "aicpukernel", "aicore", "ai",
                  "core", "vectorcore", "kernel", "mix", "aic", "aiv", "aivector"}


def parse_ns(value):
    text = str(value).strip()
    if not text:
        raise ValueError("empty time")
    if "." in text and "e" not in text.lower():
        whole, frac = text.split(".", 1)
        sign = -1 if whole.startswith("-") else 1
        whole = whole.lstrip("+-")
        return sign * (int(whole) * 1000 + int((frac + "000")[:3]))
    return int(round(float(text) * 1000.0))


def ns_to_us(value):
    return round(int(value) / 1000.0, 3)


def us_str(ns):
    ns = int(ns)
    return "%d.%03d" % (ns // 1000, ns % 1000)


def num(value):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def int_or_none(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def norm_key(key):
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\([^)]*\)", "", str(key)).lower())


def union(intervals):
    out = []
    for start, end in sorted((a, b) for a, b in intervals if b > a):
        if out and start <= out[-1][1]:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return [(a, b) for a, b in out]


def complement(intervals, start, end):
    gaps, prev = [], start
    for a, b in union(intervals):
        if a > prev:
            gaps.append((prev, min(a, end)))
        prev = max(prev, b)
        if prev >= end:
            break
    if prev < end:
        gaps.append((prev, end))
    return [(a, b) for a, b in gaps if b > a]


def overlap(a, b, c, d):
    return max(0, min(b, d) - max(a, c))


def quantile(values, q):
    if not values:
        return None
    ordered = sorted(values)
    q = max(0.0, min(1.0, q))
    return ordered[max(0, min(int(round((len(ordered) - 1) * q)), len(ordered) - 1))]


def median(values):
    if not values:
        return None
    ordered = sorted(values)
    n = len(ordered)
    return ordered[n // 2] if n % 2 else (ordered[n // 2 - 1] + ordered[n // 2]) / 2.0


def arg_value(event, *names):
    args = event.get("args") or {}
    wanted = {norm_key(name) for name in names}
    for key, value in args.items():
        if norm_key(key) in wanted:
            return value
    return None


def task_type_of(event):
    args = event.get("args")
    if isinstance(args, dict):
        for key, value in args.items():
            if norm_key(key) == "tasktype":
                return str(value).strip()
    return ""


def locate_capture(path, rank=None):
    p = Path(path).expanduser().resolve()
    if not p.exists():
        raise FileNotFoundError("输入不存在: %s" % p)
    if p.is_file():
        return (p.parent, p) if p.name == "trace_view.json" else (p.parent, p.parent / "trace_view.json")
    direct = p / "ASCEND_PROFILER_OUTPUT"
    if direct.is_dir():
        return direct, direct / "trace_view.json"
    traces = sorted(p.rglob("trace_view.json"), key=lambda x: (len(x.parts), str(x)))
    if rank is not None:
        matched = [trace for trace in traces if detect_rank(trace.parent) == rank]
        if matched:
            traces = matched
    if traces:
        return traces[0].parent, traces[0]
    return p, p / "trace_view.json"


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8", errors="replace"))


def detect_rank(output_dir):
    for root in (Path(output_dir), Path(output_dir).parent):
        for path in sorted(root.glob("profiler_info_*.json")):
            try:
                info = json.loads(path.read_text(encoding="utf-8", errors="replace"))
                if not isinstance(info, dict):
                    continue
                rank = info.get("rank_id")
                if rank is not None:
                    return int(rank)
            except (OSError, ValueError, TypeError):
                continue
    return None


def process_names(events):
    names = {}
    for event in events:
        if event.get("ph") == "M" and event.get("name") == "process_name":
            names[event.get("pid")] = str((event.get("args") or {}).get("name") or "")
    return names


def steps_from_trace(events):
    steps = []
    for event in events:
        if event.get("ph") != "X":
            continue
        name = str(event.get("name") or "")
        if not name.startswith("ProfilerStep#"):
            continue
        try:
            start, dur = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur <= 0:
            continue
        try:
            sid = int(name.split("#", 1)[1])
        except (IndexError, ValueError):
            sid = len(steps)
        steps.append({"id": sid, "start_ns": start, "end_ns": start + dur})
    steps.sort(key=lambda step: step["start_ns"])
    return steps


def step_for(start_ns, steps):
    for step in steps:
        if step["start_ns"] <= start_ns < step["end_ns"]:
            return step["id"]
    return None


def shape_elements(text):
    value = str(text or "").strip().strip('"')
    if not value or value.upper() in ("N/A", "NA", "UNKNOWN", "NONE"):
        return None
    parts = re.split(r"[;,xX\s]+", value)
    dims = [int(part) for part in parts if re.fullmatch(r"\d+", part)]
    if not dims:
        return None
    result = 1
    for dim in dims:
        result *= dim
    return result


def dtype_text(text):
    value = str(text or "").strip().strip('"')
    if not value or value.upper() in ("N/A", "NA", "UNKNOWN", "NONE"):
        return None
    return value


def op_family(name):
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(name or ""))
    parts = [part for part in re.split(r"[^a-z0-9]+", text.lower()) if part]
    parts = [part for part in parts if part not in BACKEND_TOKENS]
    if not parts:
        return "unknown"
    return parts[0]


def is_communication(name):
    low = str(name or "").lower()
    return any(keyword in low for keyword in COMM_KEYWORDS)


def comm_family(name):
    """通信配对的家族键：两侧统一剥 hcom_ 前缀 + 忽略大小写后再做 op_family。"""
    text = re.sub(r"^hcom[_-]*", "", str(name or ""), flags=re.IGNORECASE)
    return op_family(text)


def load_kernel_rows(output_dir, degradations, messages):
    path = Path(output_dir) / "kernel_details.csv"
    if not path.exists():
        degradations.append("缺少 kernel_details.csv，OP State/shape/dtype 不可用")
        return []
    rows = []
    try:
        with open(path, encoding="utf-8-sig", errors="replace", newline="") as handle:
            for raw in csv.DictReader(handle):
                name = str(raw.get("Name") or "").strip()
                if not name:
                    continue
                try:
                    start = parse_ns(raw.get("Start Time(us)"))
                    dur = parse_ns(raw.get("Duration(us)"))
                except (TypeError, ValueError):
                    continue
                if dur <= 0:
                    continue
                shape = raw.get("Input Shapes")
                dtype = raw.get("Input Data Types")
                rows.append({
                    "step": int_or_none(raw.get("Step Id")),
                    "task_id": str(raw.get("Task ID") or "").strip(),
                    "stream": int_or_none(raw.get("Stream ID")),
                    "name": name,
                    "op": name,
                    "op_family": op_family(name),
                    "op_state": str(raw.get("OP State") or "").strip() or None,
                    "accel": str(raw.get("Accelerator Core") or "").strip(),
                    "start_ns": start,
                    "end_ns": start + dur,
                    "duration_ns": dur,
                    "shape": None if not str(shape or "").strip() else str(shape).strip(),
                    "shape_elements": shape_elements(shape),
                    "dtype": dtype_text(dtype),
                })
    except (OSError, csv.Error) as exc:
        degradations.append("kernel_details.csv 解析失败（%s）" % exc)
        return []
    if not rows:
        degradations.append("kernel_details.csv 无有效任务行")
    else:
        messages.append("kernel_details.csv 提供 OP State/shape/dtype")
    return rows


def apply_row(task, row):
    if row is None:
        return
    for key in ("step", "task_id", "stream", "op_state", "shape", "shape_elements", "dtype"):
        if task.get(key) is None and row.get(key) is not None:
            task[key] = row.get(key)
    task["csv_matched"] = True
    task["evidence"].append("kernel_details.csv:Step Id=%s OP State=%s" %
                            (row.get("step"), row.get("op_state")))


def trace_aicpu_tasks(events, steps):
    tasks = []
    for event in events:
        if event.get("ph") != "X" or task_type_of(event) != AICPU_TASK_TYPE:
            continue
        try:
            start, dur = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur <= 0:
            continue
        args = event.get("args") or {}
        stream = arg_value(event, "Physic Stream Id", "Stream Id", "stream id")
        if stream is None:
            stream = event.get("tid")
        task = {
            "source": "trace_view.json:AI_CPU",
            "start_ns": start,
            "end_ns": start + dur,
            "duration_ns": dur,
            "step": step_for(start, steps),
            "stream": int_or_none(stream),
            "task_id": str(args.get("Task Id") or "").strip() or None,
            "connection_id": args.get("connection_id"),
            "model_id": args.get("Model Id"),
            "op": str(event.get("name") or ""),
            "op_family": op_family(event.get("name")),
            "op_state": None,
            "shape": None,
            "shape_elements": None,
            "dtype": None,
            "csv_matched": False,
            "evidence": ["trace_view.json:Task Id=%s @ %sus" % (args.get("Task Id"), us_str(start))],
        }
        tasks.append(task)
    return tasks


def csv_aicpu_tasks(rows, steps):
    tasks = []
    for row in rows:
        if row.get("accel") != AICPU_TASK_TYPE:
            continue
        step = row.get("step")
        if step is None:
            step = step_for(row["start_ns"], steps)
        tasks.append({
            "source": "kernel_details.csv:AI_CPU",
            "start_ns": row["start_ns"],
            "end_ns": row["end_ns"],
            "duration_ns": row["duration_ns"],
            "step": step,
            "stream": row.get("stream"),
            "task_id": row.get("task_id") or None,
            "connection_id": None,
            "model_id": None,
            "op": row["name"],
            "op_family": row["op_family"],
            "op_state": row.get("op_state"),
            "shape": row.get("shape"),
            "shape_elements": row.get("shape_elements"),
            "dtype": row.get("dtype"),
            "csv_matched": True,
            "evidence": ["kernel_details.csv:Step Id=%s Task ID=%s" %
                         (row.get("step"), row.get("task_id"))],
        })
    return tasks


def enrich_tasks(tasks, rows):
    by_key, by_name = {}, {}
    for row in rows:
        by_key.setdefault((row.get("task_id"), row["name"]), []).append(row)
        by_name.setdefault(row["name"], []).append(row)
    for starts in by_name.values():
        starts.sort(key=lambda row: row["start_ns"])
    for task in tasks:
        candidates = by_key.get((task.get("task_id"), task["op"])) or []
        if candidates:
            apply_row(task, min(candidates, key=lambda row: abs(row["start_ns"] - task["start_ns"])))
            continue
        candidates = by_name.get(task["op"]) or []
        if candidates:
            index = bisect.bisect_left([row["start_ns"] for row in candidates], task["start_ns"])
            nearby = [row for row in candidates[max(0, index - 1):index + 1]]
            if nearby:
                row = min(nearby, key=lambda item: abs(item["start_ns"] - task["start_ns"]))
                if abs(row["start_ns"] - task["start_ns"]) <= 1000:
                    apply_row(task, row)


def attach_communication(tasks, output_dir, degradations, messages):
    path = Path(output_dir) / "communication.json"
    if not path.exists():
        degradations.append("缺少 communication.json，通信 wait/sync 不可用")
        return [], {}, {"available": False, "total_entries": 0, "matched_entries": 0,
                        "match_rate_pct": 0.0, "ambiguous": []}
    try:
        payload = read_json(path)
    except (OSError, ValueError) as exc:
        degradations.append("communication.json 解析失败（%s）" % exc)
        return [], {}, {"available": False, "total_entries": 0, "matched_entries": 0,
                        "match_rate_pct": 0.0, "ambiguous": []}
    if not isinstance(payload, dict):
        degradations.append("communication.json 顶层不是对象，通信 wait/sync 不可用")
        return [], {}, {"available": False, "total_entries": 0, "matched_entries": 0,
                        "match_rate_pct": 0.0, "ambiguous": []}
    entries = []
    for key, step_payload in payload.items():
        if not str(key).lower().startswith("step") or not isinstance(step_payload, dict):
            continue
        step = int_or_none(str(key)[4:])
        collective = step_payload.get("collective") or {}
        for name, item in collective.items():
            low = str(name).lower()
            if low.startswith("total") or not isinstance(item, dict):
                continue
            info = item.get("Communication Time Info") or {}
            start_us = num(info.get("Start Timestamp(us)"))
            if start_us is None:
                continue
            family = comm_family(low.split("__")[0])
            bw = item.get("Communication Bandwidth Info") or {}
            size_mb, bandwidth, link = None, None, None
            for link_name, link_info in bw.items():
                if not isinstance(link_info, dict):
                    continue
                size = num(link_info.get("Transit Size(MB)"))
                if size is not None and size > 0 and (size_mb is None or size > size_mb):
                    size_mb = size
                    bandwidth = num(link_info.get("Bandwidth(GB/s)"))
                    link = link_name
            wait_ms = num(info.get("Wait Time(ms)"))
            sync_ms = num(info.get("Synchronization Time(ms)"))
            transit_ms = num(info.get("Transit Time(ms)"))
            entries.append({
                "name": name, "step": step, "family": family,
                "start_ns": int(round(start_us * 1000.0)),
                "wait_ns": int(round(wait_ms * 1e6)) if wait_ms is not None else None,
                "sync_ns": int(round(sync_ms * 1e6)) if sync_ms is not None else None,
                "transit_ns": int(round(transit_ms * 1e6)) if transit_ms is not None else None,
                "size_bytes": int(round(size_mb * 1024 * 1024)) if size_mb is not None else None,
                "bandwidth_gbps": bandwidth, "link": link,
            })
    entries.sort(key=lambda row: (row["step"] if row["step"] is not None else -1, row["start_ns"]))
    by_step_family = {}
    for entry in entries:
        by_step_family.setdefault((entry["step"], entry["family"]), []).append(entry)
    tasks_by_step_family = {}
    for task in tasks:
        if is_communication(task["op"]):
            tasks_by_step_family.setdefault((task["step"], comm_family(task["op"])), []).append(task)
    matched = 0
    ambiguous = []
    for key, group in tasks_by_step_family.items():
        comms = by_step_family.get(key) or []
        group.sort(key=lambda task: task["start_ns"])
        comms.sort(key=lambda row: row["start_ns"])
        if comms and len(group) == len(comms):
            for task, entry in zip(group, comms):
                task["comm"] = entry
                task["comm_match"] = "step_order"
                task["comm_wait_ns"] = entry["wait_ns"]
                task["comm_sync_ns"] = entry["sync_ns"]
                task["comm_transit_ns"] = entry["transit_ns"]
                task["comm_size_bytes"] = entry["size_bytes"]
                task["comm_bandwidth_gbps"] = entry["bandwidth_gbps"]
                task["comm_link"] = entry["link"]
                task["queue_wait_ns"] = entry["wait_ns"]
                task["queue_source"] = "communication.json:Wait Time"
                task["evidence"].append("communication.json:%s" % entry["name"])
            matched += len(comms)
        else:
            for task in group:
                task["comm_match"] = "ambiguous"
            ambiguous.append({"step": key[0], "family": key[1],
                              "aicpu_count": len(group), "comm_count": len(comms)})
    candidate_keys = set(tasks_by_step_family.keys())
    candidates = [entry for entry in entries
                 if (entry["step"], entry["family"]) in candidate_keys]
    step_summary = {}
    for entry in entries:
        slot = step_summary.setdefault(entry["step"], {
            "step": entry["step"], "count": 0, "wait_us": 0.0, "sync_us": 0.0,
            "transit_us": 0.0, "size_bytes": 0, "count_with_size": 0})
        slot["count"] += 1
        for key in ("wait_ns", "sync_ns", "transit_ns"):
            if entry.get(key) is not None:
                slot[key.replace("_ns", "_us")] = round(
                    slot[key.replace("_ns", "_us")] + entry[key] / 1000.0, 3)
        if entry.get("size_bytes"):
            slot["size_bytes"] += entry["size_bytes"]
            slot["count_with_size"] += 1
    messages.append("communication.json 提供 %d 条通信时间" % len(entries))
    quality = {
        "available": True,
        "total_entries": len(entries),
        "candidate_entries": len(candidates),
        "matched_entries": matched,
        "match_rate_pct": round(matched / len(candidates) * 100.0, 2) if candidates else 100.0,
        "ambiguous": ambiguous,
        "step_summary": [step_summary[key] for key in sorted(
            step_summary, key=lambda item: (item is None, -1 if item is None else item))],
    }
    return entries, step_summary, quality


def attach_stream_gaps(tasks, events):
    streams = {}
    for event in events:
        if event.get("ph") != "X" or not task_type_of(event):
            continue
        stream = arg_value(event, "Physic Stream Id", "Stream Id", "stream id")
        if stream is None:
            continue
        try:
            start, dur = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur > 0:
            streams.setdefault(str(stream), []).append((start, start + dur))
    starts = {}
    for key, rows in streams.items():
        rows.sort()
        starts[key] = [row[0] for row in rows]
    for task in tasks:
        key = str(task.get("stream"))
        rows = streams.get(key)
        if not rows:
            continue
        index = bisect.bisect_left(starts[key], task["start_ns"]) - 1
        while index >= 0 and rows[index][0] == task["start_ns"]:
            index -= 1
        if index >= 0:
            task["stream_gap_ns"] = max(0, task["start_ns"] - rows[index][1])
        if task.get("queue_wait_ns") is None and task.get("stream_gap_ns") is not None:
            task["queue_wait_ns"] = task["stream_gap_ns"]
            task["queue_source"] = "stream_gap"


def free_from_trace_oa(events, pnames):
    pids = {pid for pid, name in pnames.items() if name.lower() == "overlap analysis"}
    if not pids:
        seen, free = {}, set()
        for event in events:
            if event.get("ph") != "X":
                continue
            name = str(event.get("name") or "")
            if name in OA_NAMES:
                seen.setdefault(event.get("pid"), set()).add(name)
                if name == "Free":
                    free.add(event.get("pid"))
        pids = {pid for pid in free if seen.get(pid, set()) <= OA_NAMES}
    intervals = []
    for event in events:
        if event.get("ph") != "X" or event.get("pid") not in pids:
            continue
        if str(event.get("name") or "") != "Free":
            continue
        try:
            start, dur = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur > 0:
            intervals.append((start, start + dur))
    return sorted(intervals)


def device_busy(events):
    intervals = []
    for event in events:
        if event.get("ph") != "X":
            continue
        task_type = task_type_of(event)
        name = str(event.get("name") or "").lower()
        if not (task_type in AI_CORE_TASK_TYPES or task_type in COPY_TASK_TYPES
                or task_type in COMM_TASK_TYPES or task_type == AICPU_TASK_TYPE
                or task_type == "DSA_SQE"
                or task_type == "MEMCPY" or "memcpy" in name or name.startswith("hcom")):
            continue
        try:
            start, dur = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur > 0:
            intervals.append((start, start + dur))
    return intervals


def derive_windows(events, pnames, steps, degradations, messages):
    intervals = free_from_trace_oa(events, pnames)
    source = "trace_view.json:OverlapAnalysis(FREE)" if intervals else None
    if not intervals:
        busy = device_busy(events)
        if busy:
            intervals = complement(busy, min(a for a, _ in busy), max(b for _, b in busy))
            source = "device_busy_complement"
            messages.append("Free 窗口由设备 busy 补集推导")
    if not intervals:
        degradations.append("无 Free 窗口且无设备任务，无法推导窗口")
        return [], None
    segments = []
    for start, end in intervals:
        covered = []
        for step in steps:
            a, b = max(start, step["start_ns"]), min(end, step["end_ns"])
            if b > a:
                segments.append((a, b, step["id"]))
                covered.append((a, b))
        # 未被任何 step 覆盖的残段保留为 step=null，不静默丢弃
        leftovers = complement(covered, start, end) if covered else [(start, end)]
        segments.extend((a, b, None) for a, b in leftovers)
    groups = {}
    for start, end, sid in segments:
        groups.setdefault(sid, []).append((start, end))
    windows = []
    for sid in sorted(groups, key=lambda item: (item is None, -1 if item is None else item)):
        for start, end in union(groups[sid]):
            windows.append({"id": None, "step": sid,
                            "start_us": ns_to_us(start), "end_us": ns_to_us(end),
                            "duration_us": ns_to_us(end - start),
                            "start_ns": start, "end_ns": end, "duration_ns": end - start,
                            "stream": None, "device": None, "device_wide": True,
                            "is_preparing": False, "prev_op": None, "next_op": None,
                            "free_class": None, "cause": None,
                            "evidence": [source],
                            "confidence": "medium" if "complement" in source else "high"})
    windows.sort(key=lambda item: (item["start_ns"], item["end_ns"]))
    width = max(4, len(str(len(windows))))
    for index, window in enumerate(windows, 1):
        window["id"] = "free-%0*d" % (width, index)
    return windows, source


def load_free_windows(path, output_dir, trace_path, degradations):
    try:
        payload = read_json(path)
    except (OSError, ValueError) as exc:
        degradations.append("读取 --free-windows-json 失败（%s），改为本地推导" % exc)
        return None, None
    windows = payload.get("free_windows") if isinstance(payload, dict) else None
    if not isinstance(windows, list) or not windows:
        degradations.append("--free-windows-json 无 free_windows，改为本地推导")
        return None, None

    def same(left, right):
        try:
            return Path(left).expanduser().resolve() == Path(right).expanduser().resolve()
        except (OSError, TypeError, ValueError):
            return False

    inputs = payload.get("inputs")
    if not isinstance(inputs, dict):
        inputs = {}
    if inputs and not (same(inputs.get("trace"), trace_path) or same(inputs.get("capture"), output_dir)):
        degradations.append("--free-windows-json 与当前 capture 不匹配，改为本地推导")
        return None, None
    for window in windows:
        if not isinstance(window, dict):
            degradations.append("--free-windows-json 含非对象窗口条目，改为本地推导")
            return None, None
        try:
            if "start_ns" not in window:
                window["start_ns"] = parse_ns(window.get("start_us"))
            if "end_ns" not in window:
                window["end_ns"] = parse_ns(window.get("end_us"))
            window["start_ns"] = int(window["start_ns"])
            window["end_ns"] = int(window["end_ns"])
        except (TypeError, ValueError):
            degrade = "--free-windows-json 窗口时间无效，改为本地推导"
            if degrade not in degradations:
                degradations.append(degrade)
            return None, None
        window.setdefault("duration_ns", window["end_ns"] - window["start_ns"])
        if window["end_ns"] <= window["start_ns"]:
            degrade = "--free-windows-json 存在空窗口，改为本地推导"
            if degrade not in degradations:
                degradations.append(degrade)
            return None, None
    source = str(((payload.get("data_quality") or {}).get("window_source")) or "free_windows.json")
    return windows, source


def clipped_union(tasks, start, end):
    intervals = [(max(start, task["start_ns"]), min(end, task["end_ns"]))
                 for task in tasks if overlap(start, end, task["start_ns"], task["end_ns"]) > 0]
    return union(intervals)


def free_overlap_intervals(tasks, windows):
    intervals = []
    for window in windows:
        intervals.extend(clipped_union(tasks, window["start_ns"], window["end_ns"]))
    return union(intervals)


def ranked_items(tasks, key, top):
    groups = {}
    for task in tasks:
        slot = groups.setdefault(task[key], {"key": task[key], "count": 0, "busy_us": 0.0})
        slot["count"] += 1
        slot["busy_us"] = round(slot["busy_us"] + task["duration_ns"] / 1000.0, 3)
    return sorted(groups.values(), key=lambda item: (-item["busy_us"], -item["count"], item["key"]))[:top]


def ranked_window_items(tasks, key, start, end, top):
    groups = {}
    for task in tasks:
        clipped = overlap(start, end, task["start_ns"], task["end_ns"])
        if clipped <= 0:
            continue
        slot = groups.setdefault(task[key], {"key": task[key], "count": 0, "busy_us": 0.0})
        slot["count"] += 1
        slot["busy_us"] = round(slot["busy_us"] + clipped / 1000.0, 3)
    return sorted(groups.values(), key=lambda item: (-item["busy_us"], -item["count"], item["key"]))[:top]


def window_payload(window, tasks, top):
    start, end = window["start_ns"], window["end_ns"]
    rows = [task for task in tasks
            if overlap(start, end, task["start_ns"], task["end_ns"]) > 0]
    clipped = []
    for task in rows:
        clipped.append((max(start, task["start_ns"]), min(end, task["end_ns"])))
    busy_ns = sum(b - a for a, b in union(clipped))
    duration = end - start
    return {
        "overlap_us": ns_to_us(busy_ns),
        "overlap_pct": round(busy_ns / duration * 100.0, 2) if duration else 0.0,
        "task_count": len(rows),
        "aicpu_in_free": bool(rows),
        "top_ops": ranked_window_items(rows, "op", start, end, top),
        "top_reasons": ranked_window_items(rows, "reason", start, end, top),
    }


def ai_core_rows(rows, events, steps):
    csv_rows = [row for row in rows if row.get("accel") in AI_CORE_TASK_TYPES]
    if csv_rows:
        return csv_rows, "kernel_details.csv"
    result = []
    for event in events:
        if event.get("ph") != "X" or task_type_of(event) not in AI_CORE_TASK_TYPES:
            continue
        try:
            start, dur = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur <= 0:
            continue
        name = str(event.get("name") or "")
        result.append({"step": step_for(start, steps), "name": name, "op": name,
                       "op_family": op_family(name), "start_ns": start,
                       "end_ns": start + dur, "duration_ns": dur})
    return result, "trace_view.json" if result else None


def apply_reasons(tasks, core_step_index, threshold, core_available=True):
    for task in tasks:
        counterpart = core_step_index.get((task.get("step"), task["op_family"])) or []
        task["ai_core_counterpart"] = {
            "count": len(counterpart),
            "median_us": ns_to_us(median([row["duration_ns"] for row in counterpart]))
            if counterpart else None,
        } if counterpart else None
        if is_communication(task["op"]):
            task["reason"], task["fallback"] = "communication_aicpu", False
            task["reason_source"] = "name"
        elif str(task.get("op_state") or "").lower().startswith("dynamic"):
            task["reason"], task["fallback"] = "dynamic_shape", True
            task["reason_source"] = "kernel_details.csv:OP State"
        elif not core_available:
            # 缺少可用的 AI Core 对照数据时，不支持"无同族对照→unsupported"的判定，
            # 按正文约定输出 unknown 且 fallback=null。
            task["reason"], task["fallback"] = "unknown", None
            task["reason_source"] = None
        elif not counterpart:
            task["reason"], task["fallback"] = "unsupported", True
            task["reason_source"] = "no_ai_core_counterpart"
        elif task.get("shape_elements") is not None and task["shape_elements"] < threshold:
            task["reason"], task["fallback"] = "small_shape", True
            task["reason_source"] = "kernel_details.csv:Input Shapes"
        else:
            task["reason"], task["fallback"] = "unknown", None
            task["reason_source"] = None


def ai_core_comparison(tasks, core_rows):
    families = {}
    for task in tasks:
        families.setdefault(task["op_family"], {"aicpu": [], "core": [], "steps": set()})
        families[task["op_family"]]["aicpu"].append(task)
        families[task["op_family"]]["steps"].add(task.get("step"))
    for row in core_rows:
        families.setdefault(row["op_family"], {"aicpu": [], "core": [], "steps": set()})
        families[row["op_family"]]["core"].append(row)
    result = []
    for family, slot in families.items():
        aicpu, core = slot["aicpu"], slot["core"]
        if not aicpu:
            continue
        task_steps = {task.get("step") for task in aicpu}
        core_same_step = [row for row in core if row.get("step") in task_steps]
        same_step = sum(1 for task in aicpu
                        if any(row.get("step") == task.get("step") for row in core))
        paired_steps = {row.get("step") for row in core} & task_steps
        aicpu_paired = [task for task in aicpu if task.get("step") in paired_steps]
        core_paired = [row for row in core if row.get("step") in paired_steps]
        aicpu_median = median([task["duration_ns"] for task in aicpu_paired]) if aicpu_paired else None
        core_median = median([row["duration_ns"] for row in core_paired]) if core_paired else None
        result.append({
            "family": family,
            "aicpu_count": len(aicpu),
            "aicpu_paired_count": len(aicpu_paired),
            "aicpu_busy_us": ns_to_us(sum(b - a for a, b in union(
                [(task["start_ns"], task["end_ns"]) for task in aicpu]))),
            "ai_core_count": len(core_same_step),
            "ai_core_busy_us": ns_to_us(sum(b - a for a, b in union(
                [(row["start_ns"], row["end_ns"]) for row in core_same_step]))),
            "duration_ratio": round(aicpu_median / core_median, 3)
            if aicpu_median and core_median else None,
            "ratio_basis": "median:pairs_in_steps_with_both_sides",
            "same_step_counterpart_count": same_step,
            "aicpu_only": same_step == 0,
        })
    result.sort(key=lambda item: (-item["aicpu_busy_us"], item["family"]))
    return result


def ai_core_step_index(core_rows):
    index = {}
    for row in core_rows:
        index.setdefault((row.get("step"), row["op_family"]), []).append(row)
    return index


def step_summaries(tasks, steps):
    boundaries = {step["id"]: step for step in steps}
    ids = set(boundaries)
    for task in tasks:
        if task.get("step") is not None:
            ids.add(task["step"])
    result = []
    for sid in sorted(ids, key=lambda item: (item is None, -1 if item is None else item)):
        step = boundaries.get(sid)
        rows = [task for task in tasks if task.get("step") == sid]
        result.append({
            "id": sid,
            "start_us": ns_to_us(step["start_ns"]) if step else None,
            "end_us": ns_to_us(step["end_ns"]) if step else None,
            "aicpu_count": len(rows),
            "execution_us": ns_to_us(sum(task["duration_ns"] for task in rows)),
            "by_reason": {reason: sum(1 for task in rows if task["reason"] == reason)
                          for reason in REASONS},
            "top_ops": ranked_items(rows, "op", 5),
        })
    return result


def task_payload(task):
    payload = {
        "id": task["id"], "step": task.get("step"), "stream": task.get("stream"),
        "op": task["op"], "op_family": task["op_family"],
        "start_us": ns_to_us(task["start_ns"]), "end_us": ns_to_us(task["end_ns"]),
        "duration_us": ns_to_us(task["duration_ns"]),
        "execution_us": ns_to_us(task["duration_ns"]),
        "stream_gap_us": ns_to_us(task["stream_gap_ns"]) if task.get("stream_gap_ns") is not None else None,
        "queue_wait_us": ns_to_us(task["queue_wait_ns"]) if task.get("queue_wait_ns") is not None else None,
        "queue_source": task.get("queue_source"),
        "comm_match": task.get("comm_match"),
        "comm_wait_us": ns_to_us(task["comm_wait_ns"]) if task.get("comm_wait_ns") is not None else None,
        "comm_sync_us": ns_to_us(task["comm_sync_ns"]) if task.get("comm_sync_ns") is not None else None,
        "comm_transit_us": ns_to_us(task["comm_transit_ns"]) if task.get("comm_transit_ns") is not None else None,
        "comm_size_bytes": task.get("comm_size_bytes"),
        "comm_bandwidth_gbps": task.get("comm_bandwidth_gbps"),
        "reason": task["reason"], "fallback": task["fallback"],
        "reason_source": task.get("reason_source"),
        "op_state": task.get("op_state"), "shape": task.get("shape"),
        "shape_elements": task.get("shape_elements"), "dtype": task.get("dtype"),
        "ai_core_counterpart": task.get("ai_core_counterpart"),
        "evidence": task.get("evidence", []),
    }
    return payload


def build_env(capture, output_dir, trace_path, free_json, steps, windows, window_source,
              tasks, csv_rows, core_rows, comm_quality, degradations, messages, notes,
              rank, top, threshold):
    tasks.sort(key=lambda task: (task["start_ns"], task["end_ns"], task["op"]))
    width = max(4, len(str(len(tasks))))
    for index, task in enumerate(tasks, 1):
        task["id"] = "aicpu-%0*d" % (width, index)
    core_index = ai_core_step_index(core_rows)
    apply_reasons(tasks, core_index, threshold, core_available=bool(core_rows))
    for task in tasks:
        if task.get("queue_wait_ns") is None:
            task["queue_source"] = None

    for window in windows:
        window["aicpu_bottleneck"] = window_payload(window, tasks, top)

    free_total_ns = sum(b - a for a, b in union(
        [(window["start_ns"], window["end_ns"]) for window in windows]))
    free_intervals = free_overlap_intervals(tasks, windows) if windows else []
    free_overlap_ns = sum(b - a for a, b in free_intervals)
    free_overlap_tasks = sum(
        1 for task in tasks
        if any(overlap(task["start_ns"], task["end_ns"], window["start_ns"], window["end_ns"]) > 0
               for window in windows))

    queues = [task["queue_wait_ns"] for task in tasks if task.get("queue_wait_ns") is not None]
    gaps = [task["stream_gap_ns"] for task in tasks if task.get("stream_gap_ns") is not None]
    shape_known = sum(1 for task in tasks if task.get("shape_elements") is not None)
    dtype_known = sum(1 for task in tasks if task.get("dtype"))
    comparison = ai_core_comparison(tasks, core_rows)
    aicpu_only = [item for item in comparison if item["aicpu_only"]]

    by_reason = {reason: sum(1 for task in tasks if task["reason"] == reason) for reason in REASONS}
    by_reason_detail = {}
    for reason in REASONS:
        rows = [task for task in tasks if task["reason"] == reason]
        by_reason_detail[reason] = {
            "count": len(rows),
            "busy_us": ns_to_us(sum(b - a for a, b in union(
                [(task["start_ns"], task["end_ns"]) for task in rows]))),
            "execution_us": ns_to_us(sum(task["duration_ns"] for task in rows)),
        }
    summary = {
        "count": len(tasks),
        "busy_us": ns_to_us(sum(b - a for a, b in union(
            [(task["start_ns"], task["end_ns"]) for task in tasks]))),
        "execution_us": ns_to_us(sum(task["duration_ns"] for task in tasks)),
        "stream_gap_us": ns_to_us(sum(gaps)) if gaps else 0.0,
        "queue_wait_us": ns_to_us(sum(queues)) if queues else 0.0,
        "queue_wait_p50_us": ns_to_us(median(queues)) if queues else None,
        "queue_wait_p90_us": ns_to_us(quantile(queues, 0.9)) if queues else None,
        "queue_known_count": len(queues),
        "comm_wait_us": ns_to_us(sum(task["comm_wait_ns"] for task in tasks
                                     if task.get("comm_wait_ns") is not None)),
        "comm_sync_us": ns_to_us(sum(task["comm_sync_ns"] for task in tasks
                                     if task.get("comm_sync_ns") is not None)),
        "comm_transit_us": ns_to_us(sum(task["comm_transit_ns"] for task in tasks
                                        if task.get("comm_transit_ns") is not None)),
        "by_reason": by_reason,
        "by_reason_detail": by_reason_detail,
        "by_op": ranked_items(tasks, "op", top),
        "by_step": step_summaries(tasks, steps),
        "free_overlap_us": ns_to_us(free_overlap_ns),
        "free_overlap_pct": round(free_overlap_ns / free_total_ns * 100.0, 2) if free_total_ns else 0.0,
        "free_overlap_tasks": free_overlap_tasks,
        "free_total_us": ns_to_us(free_total_ns),
        "shape_known_count": shape_known,
        "shape_known_pct": round(shape_known / len(tasks) * 100.0, 2) if tasks else 0.0,
        "dtype_known_count": dtype_known,
        "dtype_known_pct": round(dtype_known / len(tasks) * 100.0, 2) if tasks else 0.0,
        "comm": comm_quality,
        "ai_core_family_count": len(comparison),
    }

    findings = []
    if not tasks:
        findings.append({"severity": "high", "metric": "aicpu_count", "rule": "no_aicpu",
                         "recommendation": "未发现 AICPU 任务，无法定位 AICPU 瓶颈",
                         "evidence": str(trace_path)})
    if free_overlap_ns > 0:
        findings.append({"severity": "medium", "metric": "free_overlap_us",
                         "rule": "aicpu_in_free",
                         "recommendation": "AICPU 有 %.3fms（占 Free %.2f%%）落在 Free 窗口内；"
                                           "Free 并非完全空闲，不要把这段当 AI Core 或普通 Free"
                                           % (free_overlap_ns / 1e6,
                                              free_overlap_ns / free_total_ns * 100.0
                                              if free_total_ns else 0.0),
                         "evidence": "free_windows[*].aicpu_bottleneck"})
    if by_reason["communication_aicpu"]:
        findings.append({"severity": "low", "metric": "communication_aicpu",
                         "rule": "communication_aicpu",
                         "recommendation": "%d 个 AICPU 任务为通信类（execution %.3fms），"
                                           "不按 AI Core fallback 计"
                                           % (by_reason["communication_aicpu"],
                                              by_reason_detail["communication_aicpu"]["execution_us"] / 1000.0),
                         "evidence": "name"})
    if by_reason["dynamic_shape"]:
        findings.append({"severity": "medium", "metric": "dynamic_shape",
                         "rule": "dynamic_shape_fallback",
                         "recommendation": "%d 个非通信 AICPU 任务为 dynamic shape，"
                                           "优先检查能否转为静态 shape" % by_reason["dynamic_shape"],
                         "evidence": "OP State"})
    if by_reason["small_shape"]:
        findings.append({"severity": "medium", "metric": "small_shape",
                         "rule": "small_shape_fallback",
                         "recommendation": "%d 个 AICPU 任务 shape 小于 %d 元素，"
                                           "检查 AI Core 小算子启动开销" % (by_reason["small_shape"], threshold),
                         "evidence": "Input Shapes"})
    if by_reason["unsupported"]:
        findings.append({"severity": "medium", "metric": "unsupported",
                         "rule": "no_ai_core_counterpart",
                         "recommendation": "%d 个非通信 AICPU 任务无同 step AI Core 同族算子，"
                                           "确认是否只能走 AICPU" % by_reason["unsupported"],
                         "evidence": "no_ai_core_counterpart"})
    if tasks and shape_known < len(tasks):
        findings.append({"severity": "low", "metric": "shape_known_pct",
                         "rule": "aicpu_shape_unknown",
                         "recommendation": "仅 %.2f%% AICPU 任务有 shape，shape 缺失时不推断 fallback"
                                           % summary["shape_known_pct"],
                         "evidence": "kernel_details.csv:Input Shapes"})
    if comm_quality.get("available") and comm_quality.get("match_rate_pct", 0) < 100:
        findings.append({"severity": "low", "metric": "comm_match_rate_pct",
                         "rule": "comm_pairing_incomplete",
                         "recommendation": "communication.json 逐任务配对率 %.2f%%；"
                                           "分组数量不一致的通信保持 ambiguous，不硬配"
                                           % comm_quality["match_rate_pct"],
                         "evidence": "communication.json"})
    if tasks and not comparison:
        findings.append({"severity": "low", "metric": "ai_core_comparison",
                         "rule": "no_ai_core",
                         "recommendation": "无 AI Core 任务，无法给出 AICPU/AI Core 对照",
                         "evidence": "AI_CORE/AI_VECTOR_CORE/MIX_*"})
    if aicpu_only:
        findings.append({"severity": "low", "metric": "aicpu_only_families",
                         "rule": "aicpu_only",
                         "recommendation": "%d 个 AICPU 族无同 step AI Core 同族任务，标为 aicpu_only"
                                           % len(aicpu_only),
                         "evidence": "ai_core_comparison"})

    confidence = "high"
    unknown_pct = by_reason["unknown"] / len(tasks) * 100.0 if tasks else 0.0
    trace_tasks = sum(1 for task in tasks if task["source"].startswith("trace"))
    if not tasks:
        confidence = "low"
    elif not csv_rows or not windows or not trace_tasks:
        confidence = "medium"
    elif unknown_pct > 20:
        confidence = "medium"
    elif any("解析失败" in item or "不匹配" in item for item in degradations):
        confidence = "medium"
    if not tasks and not csv_rows:
        confidence = "low"

    if windows:
        summary_text = ("共 %d 个 Free 窗口、%d 个 AICPU 任务（execution %.3fms，busy %.3fms）；"
                        "与 Free 重叠 %.3fms（%.2f%% of Free）；reason：communication %d、"
                        "dynamic %d、small %d、unsupported %d、unknown %d"
                        % (len(windows), len(tasks), summary["execution_us"] / 1000.0,
                           summary["busy_us"] / 1000.0, free_overlap_ns / 1e6,
                           summary["free_overlap_pct"], by_reason["communication_aicpu"],
                           by_reason["dynamic_shape"], by_reason["small_shape"],
                           by_reason["unsupported"], by_reason["unknown"]))
    else:
        summary_text = ("未得到 Free 窗口；全局 %d 个 AICPU 任务（execution %.3fms），"
                        "reason：communication %d、dynamic %d、small %d、unsupported %d、unknown %d"
                        % (len(tasks), summary["execution_us"] / 1000.0,
                           by_reason["communication_aicpu"], by_reason["dynamic_shape"],
                           by_reason["small_shape"], by_reason["unsupported"],
                           by_reason["unknown"]))

    return {
        "skill": SKILL_NAME, "schema_version": SCHEMA_VERSION,
        "inputs": {"capture": str(output_dir), "trace": str(trace_path),
                   "free_windows_json": str(free_json) if free_json else None,
                   "rank": rank, "top": top, "small_shape_elements": threshold},
        "steps": [{"id": step["id"], "start_us": ns_to_us(step["start_ns"]),
                   "end_us": ns_to_us(step["end_ns"]), "start_ns": step["start_ns"],
                   "end_ns": step["end_ns"]} for step in steps],
        "free_windows": windows,
        "aicpu_summary": summary,
        "aicpu_windows": [task_payload(task) for task in
                          sorted(tasks, key=lambda item: (-item["duration_ns"], item["start_ns"]))[:top]],
        "ai_core_comparison": comparison,
        "findings": findings, "summary": summary_text,
        "data_quality": {
            "sidecars": notes, "messages": messages, "degraded": degradations,
            "confidence": confidence,
            "aicpu_source": "trace_view.json:AI_CPU" if any(
                task["source"].startswith("trace") for task in tasks)
            else ("kernel_details.csv:AI_CPU" if tasks else None),
            "aicpu_trace_count": sum(1 for task in tasks if task["source"].startswith("trace")),
            "aicpu_csv_count": sum(1 for task in tasks if task["source"].startswith("kernel")),
            "kernel_csv_available": bool(csv_rows),
            "kernel_csv_matched": sum(1 for task in tasks if task.get("csv_matched")),
            "shape_known_pct": summary["shape_known_pct"],
            "dtype_known_pct": summary["dtype_known_pct"],
            "ai_core_available": bool(core_rows),
            "ai_core_count": len(core_rows),
            "comm_source": "communication.json" if comm_quality.get("available") else None,
            "comm_match_rate_pct": comm_quality.get("match_rate_pct", 0.0),
            "free_window_source": window_source,
            "free_overlap_available": bool(windows),
            "window_count": len(windows),
            "comm": comm_quality,
            "counters": {"aicpu": len(tasks), "free_windows": len(windows),
                         "free_overlap_tasks": free_overlap_tasks,
                         "ai_core_families": len(comparison)},
        },
    }


def render_markdown(env, top=10):
    dq = env["data_quality"]
    summary = env["aicpu_summary"]
    lines = ["# AICPU 瓶颈", "", env["summary"], "", "| 指标 | 值 |", "|---|---|"]
    lines.append("| 窗口来源 | %s |" % dq.get("free_window_source"))
    lines.append("| 置信度 | %s |" % dq["confidence"])
    lines.append("| AICPU 任务 | %d |" % summary["count"])
    lines.append("| execution | %.3f ms |" % (summary["execution_us"] / 1000.0))
    lines.append("| Free 内 AICPU | %.3f ms（%.2f%%） |" %
                 (summary["free_overlap_us"] / 1000.0, summary["free_overlap_pct"]))
    lines.append("| shape known | %.2f%% |" % summary["shape_known_pct"])
    lines.append("| queue p90 | %s |" %
                 ("%.3f µs" % summary["queue_wait_p90_us"]
                  if summary["queue_wait_p90_us"] is not None else "-"))
    lines += ["", "## fallback 原因", "", "| reason | count | busy(ms) | execution(ms) |",
              "|---|---|---|---|"]
    for reason in REASONS:
        detail = summary["by_reason_detail"][reason]
        lines.append("| %s | %d | %.3f | %.3f |" % (
            reason, detail["count"], detail["busy_us"] / 1000.0,
            detail["execution_us"] / 1000.0))
    lines += ["", "## Top AICPU 族", "", "| family | count | execution(ms) | AI Core | ratio | aicpu_only |",
              "|---|---|---|---|---|---|"]
    for item in env["ai_core_comparison"][:top]:
        lines.append("| %s | %d | %.3f | %d | %s | %s |" % (
            item["family"], item["aicpu_count"], item["aicpu_busy_us"] / 1000.0,
            item["ai_core_count"], item["duration_ratio"] if item["duration_ratio"] is not None else "-",
            "yes" if item["aicpu_only"] else "no"))
    ranked = sorted(env["free_windows"],
                    key=lambda window: -(window.get("aicpu_bottleneck") or {}).get("overlap_us", 0))
    lines += ["", "## Free 窗口 Top %d（按 AICPU 重叠）" % top, "",
              "| id | step | wall(µs) | AICPU(µs) | overlap% | tasks |",
              "|---|---|---|---|---|---|"]
    for window in ranked[:top]:
        body = window.get("aicpu_bottleneck") or {}
        lines.append("| %s | %s | %.1f | %.3f | %.2f | %d |" % (
            window["id"], window.get("step"), window.get("duration_us", 0),
            body.get("overlap_us", 0), body.get("overlap_pct", 0), body.get("task_count", 0)))
    lines += ["", "## AICPU Top", "", "| op | step | duration(µs) | reason | queue(µs) |",
              "|---|---|---|---|---|"]
    for task in env["aicpu_windows"][:top]:
        lines.append("| %s | %s | %.3f | %s | %s |" % (
            task["op"], task["step"], task["duration_us"], task["reason"],
            task["queue_wait_us"] if task["queue_wait_us"] is not None else "-"))
    if dq["degraded"]:
        lines += ["", "## 降级", ""] + ["- %s" % item for item in dq["degraded"]]
    return "\n".join(lines) + "\n"


def render_html(env, css, top=50):
    dq = env["data_quality"]
    summary = env["aicpu_summary"]
    reason_rows = []
    for reason in REASONS:
        detail = summary["by_reason_detail"][reason]
        reason_rows.append("<tr><td>%s</td><td>%d</td><td>%.3f</td><td>%.3f</td></tr>" % (
            reason, detail["count"], detail["busy_us"] / 1000.0,
            detail["execution_us"] / 1000.0))
    window_rows = []
    for window in sorted(env["free_windows"],
                         key=lambda item: -(item.get("aicpu_bottleneck") or {}).get("overlap_us", 0))[:top]:
        body = window.get("aicpu_bottleneck") or {}
        window_rows.append("<tr><td>%s</td><td>%s</td><td>%.1f</td><td>%.3f</td><td>%.2f</td><td>%d</td></tr>" % (
            html.escape(str(window["id"])), html.escape(str(window.get("step"))),
            window.get("duration_us", 0), body.get("overlap_us", 0),
            body.get("overlap_pct", 0), body.get("task_count", 0)))
    task_rows = []
    for task in env["aicpu_windows"][:top]:
        task_rows.append("<tr><td>%s</td><td>%s</td><td>%.3f</td><td>%s</td><td>%s</td></tr>" % (
            html.escape(str(task["op"])), html.escape(str(task["step"])),
            task["duration_us"], html.escape(str(task["reason"])),
            task["queue_wait_us"] if task["queue_wait_us"] is not None else "-"))
    degraded = "".join("<li>%s</li>" % html.escape(item) for item in dq["degraded"]) or "<li>无</li>"
    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>AICPU 瓶颈</title><style>%s</style></head><body>
<div class="page on"><h1>AICPU 瓶颈</h1>
<div class="sect"><p class="title-line">%s</p>
<p class="sem">窗口来源：%s；置信度：%s；Free 内 AICPU %.3fms；shape known %.2f%%</p></div>
<div class="sect"><h3>fallback 原因</h3><table>
<tr><th>reason</th><th>count</th><th>busy(ms)</th><th>execution(ms)</th></tr>%s</table></div>
<div class="sect"><h3>Free 窗口 Top</h3><table>
<tr><th>id</th><th>step</th><th>wall(µs)</th><th>AICPU(µs)</th><th>overlap%%</th><th>tasks</th></tr>%s</table></div>
<div class="sect"><h3>AICPU Top</h3><table>
<tr><th>op</th><th>step</th><th>duration(µs)</th><th>reason</th><th>queue(µs)</th></tr>%s</table></div>
<div class="sect"><h3>降级说明</h3><ul>%s</ul></div>
</div></body></html>""" % (css, html.escape(env["summary"]), html.escape(str(dq.get("free_window_source"))),
                          dq["confidence"], summary["free_overlap_us"] / 1000.0,
                          summary["shape_known_pct"], "".join(reason_rows),
                          "".join(window_rows), "".join(task_rows), degraded)


def guard_output_paths(capture, extras, outs):
    inputs = {Path(capture).resolve()}
    for extra in extras:
        if extra:
            inputs.add(Path(extra).expanduser().resolve())
    base = Path(capture)
    if base.is_dir():
        inputs.update(q.resolve() for q in base.rglob("*") if q.is_file())
    seen = set()
    for flag, raw in outs:
        if not raw:
            continue
        rp = Path(raw).expanduser().resolve()
        if rp in inputs or rp in seen:
            raise ValueError("%s 与输入或其他输出指向同一文件，拒绝覆盖" % flag)
        seen.add(rp)
    return True


def load_css():
    path = Path(__file__).resolve().parents[1] / "assets" / "report.css"
    if path.exists():
        return path.read_text(encoding="utf-8")
    return "body{font-family:sans-serif;margin:20px}"


def analyse_capture(path, free_windows_json=None, rank=None, top=10, small_shape_elements=1024):
    notes, messages, degradations = [], [], []
    output_dir, trace_path = locate_capture(path, rank)
    detected_rank = detect_rank(output_dir)
    if rank is None:
        rank = detected_rank
    elif detected_rank is not None and detected_rank != rank:
        raise FileNotFoundError("请求 rank=%s，但所选 capture 为 rank=%s（%s）；"
                                "请确认输入目录或去掉 --rank" % (rank, detected_rank, output_dir))
    elif detected_rank is None:
        degradations.append("所选 capture 无法核实 rank（无 profiler_info rank_id），报告按请求 rank=%s 标注" % rank)
    for name in ("trace_view.json", "kernel_details.csv", "communication.json",
                 "operator_details.csv", "task_time.csv"):
        if (output_dir / name).exists():
            notes.append(name)
    events = []
    if trace_path.exists():
        try:
            events = read_json(trace_path)
            if not isinstance(events, list):
                raise ValueError("trace_view.json 不是事件数组")
            usable = [event for event in events if isinstance(event, dict)]
            if len(usable) < len(events):
                degradations.append("trace_view.json 含 %d 个非对象元素，已跳过"
                                    % (len(events) - len(usable)))
                events = usable
        except (OSError, ValueError) as exc:
            degradations.append("trace_view.json 解析失败（%s）" % exc)
            events = []
    else:
        degradations.append("缺少 trace_view.json")
    pnames = process_names(events)
    steps = steps_from_trace(events)
    if not steps:
        messages.append("trace 无 ProfilerStep，step 主要来自 kernel_details.csv")
    windows = None
    window_source = None
    if free_windows_json:
        windows, window_source = load_free_windows(free_windows_json, output_dir,
                                                   trace_path, degradations)
        if windows is not None:
            notes.append(Path(free_windows_json).name)
    if windows is None:
        windows, window_source = derive_windows(events, pnames, steps,
                                                degradations, messages)
    rows = load_kernel_rows(output_dir, degradations, messages)
    tasks = trace_aicpu_tasks(events, steps)
    if not tasks:
        tasks = csv_aicpu_tasks(rows, steps)
        if tasks:
            messages.append("trace 无 AI_CPU，使用 kernel_details.csv 的 AI_CPU 行")
    enrich_tasks(tasks, rows)
    attach_stream_gaps(tasks, events)
    _, comm_step_summary, comm_quality = attach_communication(
        tasks, output_dir, degradations, messages)
    if comm_step_summary:
        comm_quality["step_summary"] = comm_quality.get("step_summary") or [
            comm_step_summary[key] for key in sorted(
                comm_step_summary, key=lambda item: (item is None, -1 if item is None else item))]
    if not tasks:
        degradations.append("未发现 AICPU 任务")
    core_rows, core_source = ai_core_rows(rows, events, steps)
    if core_rows:
        messages.append("AI Core 对照来自 %s（%d 行）" % (core_source, len(core_rows)))
    else:
        degradations.append("无 AI Core 任务，AI Core 对照不可用")
    return build_env(str(path), output_dir, trace_path, free_windows_json, steps,
                     windows or [], window_source, tasks, rows, core_rows,
                     comm_quality, degradations, messages, notes, rank, top,
                     small_shape_elements)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Free 窗口 AICPU 瓶颈")
    parser.add_argument("capture")
    parser.add_argument("--free-windows-json")
    parser.add_argument("--json")
    parser.add_argument("--out-html")
    parser.add_argument("--rank", type=int, default=None)
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument("--small-shape-elements", type=int, default=1024)
    args = parser.parse_args(argv)
    try:
        env = analyse_capture(args.capture, args.free_windows_json, args.rank,
                              args.top, args.small_shape_elements)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    try:
        guard_output_paths(args.capture, (args.free_windows_json,),
                           (("--json", args.json), ("--out-html", args.out_html)))
        if args.json:
            Path(args.json).write_text(json.dumps(env, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
        if args.out_html:
            Path(args.out_html).write_text(render_html(env, load_css(), args.top), encoding="utf-8")
    except (OSError, ValueError) as exc:
        print("ERROR: 输出路径不可用: %s" % exc, file=sys.stderr)
        return 3
    sys.stdout.write(render_markdown(env, args.top))
    return 0


if __name__ == "__main__":
    sys.exit(main())
