#!/usr/bin/env python3
"""T5-4：把 Free 窗口归类为 下发 / 通信 / h2d / aicpu / else 五类。

口径（用户冻结）：
  - 通信：跨 rank/通信等待在窗口内结束并释放下一个算子，或窗口结束即进入通信窗口。
  - h2d：Host->Device 拷贝覆盖窗口/在窗口内完成（D2H/D2D 不计入，归 else）。
  - 下发：下一算子的 host 下发未提前入队（launch 发生在窗口内或之后），或窗口内
    host 下发/入队活动显著；graph replay 空档归入下发。
  - aicpu：AICPU 任务（非跨 rank 等待部分）覆盖窗口。
  - else：其余；内部保留 else_reason（host_busy/sync_wait/scheduler_gap/blank_idle/unknown）。

Free 窗口推导逻辑复制自 kptools-ascend-profiling-free-windows（T5-0），口径一致；
本 skill 自包含，不 import 其他 skill。

用法:
  free_classify.py <capture> [--free-windows-json fw.json]
                   [--json out.json] [--out-html out.html]
                   [--rank N] [--device N] [--stream N]
                   [--min-free-us 0] [--release-tol-us 2]
                   [--unknown-warn-pct 20] [--top 20]
"""

import argparse
import bisect
import csv
import html
import json
import re
import sqlite3
import sys
from pathlib import Path

SCHEMA_VERSION = 1
SKILL_NAME = "kptools-ascend-profiling-free-classify"

AI_TASK_TYPES = {"AI_CORE", "AI_VECTOR_CORE", "MIX_AIC", "MIX_AIV", "AI_CPU", "DSA_SQE"}
COPY_TASK_TYPES = {"SDMA_SQE", "PCIE_DMA_SQE"}
OA_NAMES = {"Computing", "Communication", "Communication(Not Overlapped)", "Free"}
SYNC_TASK_NAMES = {"EVENT_WAIT", "MEM_WAIT_VALUE", "NOTIFY_WAIT"}
SENTINEL_CONN = {"", "none", "null", "0", "-1", "4294967295", "18446744073709551615"}


# --------------------------------------------------------------------------- #
# 基础工具（与 T5-0 保持一致）
# --------------------------------------------------------------------------- #
def norm_key(key):
    return re.sub(r"[^a-z]", "", str(key).lower())


def fnum(value):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def task_type_of(event):
    args = event.get("args")
    if isinstance(args, dict):
        for key, value in args.items():
            if norm_key(key) == "tasktype":
                return str(value).strip()
    return ""


def arg_value(event, *names):
    args = event.get("args")
    if not isinstance(args, dict):
        return None
    wanted = {norm_key(n) for n in names}
    for key, value in args.items():
        if norm_key(key) in wanted:
            return value
    return None


def copy_direction(event):
    """明确拷贝方向：name/args 显式 H2D/D2H/D2D；仅 PCIe/link 线索不算方向。"""
    text = str(event.get("name") or "").lower()
    for hint in ("host_to_device", "hosttodevice", "h2d"):
        if hint in text:
            return "h2d"
    for hint in ("device_to_host", "device2host", "d2h"):
        if hint in text:
            return "d2h"
    for hint in ("device_to_device", "device2device", "inplacecopy", "d2d"):
        if hint in text:
            return "d2d"
    for key in ("kind", "direction", "dir", "copy type", "copytype"):
        value = str(arg_value(event, key) or "").lower()
        if not value:
            continue
        if "to_host" in value or value in ("d2h",):
            return "d2h"
        if "to_device" in value or value in ("h2d",):
            return "h2d"
        if "d2d" in value or "inplacecopy" in value:
            return "d2d"
    return None


def parse_ns(value):
    """把 µs 数值解析为整数纳秒，避免大时间戳浮点丢精度。"""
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


def valid_conn(value):
    if value is None:
        return None
    text = str(value).strip()
    return None if text.lower() in SENTINEL_CONN else text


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
    outputs = sorted(p.rglob("ASCEND_PROFILER_OUTPUT"), key=lambda x: (len(x.parts), str(x)))
    if rank is not None:
        matched = [out for out in outputs if detect_rank(out) == rank]
        if matched:
            outputs = matched
    if outputs:
        return outputs[0], outputs[0] / "trace_view.json"
    return p, p / "trace_view.json"


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8", errors="replace"))


def process_names(events):
    names = {}
    for event in events:
        if not isinstance(event, dict):
            continue
        if event.get("ph") == "M" and event.get("name") == "process_name":
            names[event.get("pid")] = str((event.get("args") or {}).get("name") or "")
    return names


def detect_rank(output_dir):
    roots = [Path(output_dir), Path(output_dir).parent]
    for root in roots:
        for path in sorted(root.glob("profiler_info_*.json")):
            try:
                rank = json.loads(path.read_text(encoding="utf-8", errors="replace")).get("rank_id")
                if rank is not None:
                    return int(rank)
            except (OSError, ValueError, TypeError):
                continue
    return None


def pick_db(output_dir, rank):
    dbs = sorted(Path(output_dir).glob("ascend_pytorch_profiler_*.db"))
    if not dbs:
        return None
    if rank is not None:
        for db in dbs:
            if db.stem.endswith("_%s" % rank):
                return db
    return dbs[0]


# --------------------------------------------------------------------------- #
# step
# --------------------------------------------------------------------------- #
def steps_from_trace(events):
    steps = []
    for event in events:
        if event.get("ph") != "X":
            continue
        name = str(event.get("name") or "")
        if not name.startswith("ProfilerStep#"):
            continue
        try:
            start_ns, dur_ns = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur_ns <= 0:
            continue
        try:
            sid = int(name.split("#", 1)[1])
        except (IndexError, ValueError):
            sid = len(steps)
        steps.append({"id": sid, "start_ns": start_ns, "end_ns": start_ns + dur_ns})
    steps.sort(key=lambda s: s["start_ns"])
    return steps


def steps_from_db(db_path):
    if not db_path:
        return []
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
        rows = con.execute("SELECT id,startNs,endNs FROM STEP_TIME ORDER BY id").fetchall()
        con.close()
    except sqlite3.Error:
        return []
    steps = []
    for sid, start_ns, end_ns in rows:
        try:
            start_ns, end_ns = int(start_ns), int(end_ns)
        except (TypeError, ValueError):
            continue
        if end_ns > start_ns:
            steps.append({"id": int(sid), "start_ns": start_ns, "end_ns": end_ns})
    steps.sort(key=lambda s: s["start_ns"])
    return steps


def steps_from_kernel_details(output_dir):
    path = Path(output_dir) / "kernel_details.csv"
    if not path.exists():
        return []
    spans = {}
    try:
        with open(path, encoding="utf-8-sig", errors="replace", newline="") as handle:
            for row in csv.DictReader(handle):
                try:
                    sid = int(float(str(row.get("Step Id") or row.get("StepId") or "").strip()))
                    start = parse_ns(row.get("Start Time(us)"))
                    dur = parse_ns(row.get("Duration(us)"))
                except (TypeError, ValueError):
                    continue
                if dur < 0:
                    continue
                if sid in spans:
                    spans[sid] = [min(spans[sid][0], start), max(spans[sid][1], start + dur)]
                else:
                    spans[sid] = [start, start + dur]
    except (OSError, csv.Error):
        return []
    return [{"id": sid, "start_ns": spans[sid][0], "end_ns": spans[sid][1]} for sid in sorted(spans)]


def resolve_steps(events, output_dir, db_path, degradations):
    steps = steps_from_trace(events)
    if steps:
        return steps, "trace_view.json:ProfilerStep"
    steps = steps_from_db(db_path)
    if steps:
        return steps, "%s:STEP_TIME" % Path(db_path).name
    steps = steps_from_kernel_details(output_dir)
    if steps:
        return steps, "kernel_details.csv:Step Id"
    degradations.append("无 ProfilerStep#N / STEP_TIME / kernel_details Step Id，按整 trace 单 scope 处理（step=null）")
    return [], "none"


def step_of(start_ns, steps):
    if not steps:
        return None
    starts = [s["start_ns"] for s in steps]
    index = bisect.bisect_right(starts, start_ns) - 1
    if index < 0:
        return steps[0]["id"]
    return steps[index]["id"]


# --------------------------------------------------------------------------- #
# Free 窗口（复制 T5-0 口径）
# --------------------------------------------------------------------------- #
def overlap_pids(events, pnames):
    pids = {pid for pid, name in pnames.items() if name.lower() == "overlap analysis"}
    if pids:
        return pids
    seen, free = {}, set()
    for event in events:
        if event.get("ph") != "X":
            continue
        name = str(event.get("name") or "")
        if name in OA_NAMES:
            seen.setdefault(event.get("pid"), set()).add(name)
            if name == "Free":
                free.add(event.get("pid"))
    return {pid for pid in free if seen.get(pid, set()) <= OA_NAMES}


def classify_kind(event, pname):
    name = str(event.get("name") or "").strip()
    low = name.lower()
    task_type = task_type_of(event)
    if task_type in AI_TASK_TYPES:
        return "compute"
    if task_type in COPY_TASK_TYPES or low.startswith("memcpy") or task_type.lower().startswith("memcpy"):
        return "memcpy"
    if low.startswith("hcom"):
        return "communication"
    if pname == "communication":
        if low.startswith("memcpy"):
            return "memcpy"
        if any(k in low for k in ("reduce", "allgather", "broadcast")):
            return "communication"
    return None


def extract_busy_ops(events, pnames):
    ops = []
    for event in events:
        if event.get("ph") != "X":
            continue
        try:
            start_ns, dur_ns = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur_ns <= 0:
            continue
        pid = event.get("pid")
        kind = classify_kind(event, (pnames.get(pid) or "").strip().lower())
        if kind is None:
            continue
        stream = arg_value(event, "Physic Stream Id", "stream id", "streamId")
        try:
            stream = int(stream) if stream is not None else event.get("tid")
        except (TypeError, ValueError):
            stream = event.get("tid")
        ops.append({"start_ns": start_ns, "end_ns": start_ns + dur_ns, "kind": kind, "stream": stream})
    ops.sort(key=lambda op: op["start_ns"])
    return ops


def ops_from_task_time(output_dir):
    path = Path(output_dir) / "task_time.csv"
    if not path.exists():
        return []
    ops = []
    try:
        with open(path, encoding="utf-8-sig", errors="replace", newline="") as handle:
            for row in csv.DictReader(handle):
                try:
                    start = parse_ns(row.get("task_start(us)"))
                    stop = parse_ns(row.get("task_stop(us)"))
                except (TypeError, ValueError):
                    continue
                if stop <= start:
                    continue
                name = str(row.get("kernel_name") or "").strip()
                ktype = str(row.get("kernel_type") or "").strip()
                if ktype in AI_TASK_TYPES:
                    kind = "compute"
                elif "memcpy" in name.lower() or ktype in COPY_TASK_TYPES:
                    kind = "memcpy"
                elif name.lower().startswith("hcom") or "reduce" in name.lower():
                    kind = "communication"
                else:
                    continue
                stream = fnum(row.get("stream_id"))
                ops.append({"start_ns": start, "end_ns": stop, "kind": kind,
                            "stream": int(stream) if stream is not None else None})
    except (OSError, csv.Error):
        return []
    ops.sort(key=lambda op: op["start_ns"])
    return ops


def free_from_db(db_path, device, degradations):
    if not db_path:
        return [], None
    rows = []
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
        try:
            type_ids = {int(i) for i, n in con.execute(
                "SELECT id,name FROM ENUM_OVERLAP_ANALYSIS_TYPE") if str(n).upper() == "FREE"}
        except sqlite3.Error:
            type_ids = {3}
        for start_ns, end_ns, dev, otype in con.execute(
                "SELECT startNs,endNs,deviceId,type FROM OVERLAP_ANALYSIS"):
            try:
                is_free = int(otype) in type_ids if type_ids else int(otype) == 3
                start_ns, end_ns = int(start_ns), int(end_ns)
                dev_id = None if dev is None else int(dev)
            except (TypeError, ValueError):
                continue
            if not is_free or end_ns <= start_ns:
                continue
            rows.append((start_ns, end_ns, dev_id))
        con.close()
    except sqlite3.Error as exc:
        degradations.append("读取 %s:OVERLAP_ANALYSIS 失败（%s），尝试 trace 轨道" % (Path(db_path).name, exc))
        return [], None
    if not rows:
        return [], None
    if device is not None:
        rows = [row for row in rows if row[2] in (None, int(device))]
    elif len({row[2] for row in rows}) > 1:
        dominant = max(sorted({row[2] for row in rows}), key=lambda d: sum(1 for r in rows if r[2] == d))
        rows = [row for row in rows if row[2] == dominant]
        degradations.append("db OVERLAP_ANALYSIS 含多个 deviceId，取窗口最多的 device=%s" % dominant)
    return sorted((a, b) for a, b, _ in rows), "%s:OVERLAP_ANALYSIS(FREE)" % Path(db_path).name


def free_from_trace_oa(events, pnames):
    pids = overlap_pids(events, pnames)
    intervals = []
    for event in events:
        if event.get("ph") != "X" or event.get("pid") not in pids:
            continue
        if str(event.get("name") or "") != "Free":
            continue
        try:
            start_ns, dur_ns = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur_ns > 0:
            intervals.append((start_ns, start_ns + dur_ns))
    intervals.sort()
    return intervals


def resolve_free(events, pnames, output_dir, db_path, device, stream, degradations, notes):
    ops = extract_busy_ops(events, pnames)
    if not ops:
        ops = ops_from_task_time(output_dir)
        if ops:
            notes.append("设备任务改用 task_time.csv 解析（trace 无可用设备任务）")
    if stream is not None:
        ops = [op for op in ops if op["stream"] == stream]
        if not ops:
            degradations.append("指定 stream=%s 无设备任务，无法推导 stream-level Free" % stream)
            return [], "unsupported:stream_has_no_ops", False, ops
    if stream is None:
        intervals, source = free_from_db(db_path, device, degradations)
        if intervals:
            return intervals, source, True, ops
        intervals = free_from_trace_oa(events, pnames)
        if intervals:
            return intervals, "trace_view.json:OverlapAnalysis(FREE)", True, ops
    if not ops:
        degradations.append("无可用设备任务（trace/task_time.csv），无法推导 Free 窗口")
        return [], "unsupported:no_device_ops", False, ops
    start = min(op["start_ns"] for op in ops)
    end = max(op["end_ns"] for op in ops)
    busy = [(op["start_ns"], op["end_ns"]) for op in ops]
    return complement(busy, start, end), "device_busy_complement", stream is None, ops


def assign_and_clip(intervals, steps):
    if not steps:
        return [(a, b, None) for a, b in intervals]
    out = []
    for start, end in intervals:
        segments = []
        for step in steps:
            a = max(start, step["start_ns"])
            b = min(end, step["end_ns"])
            if b > a:
                segments.append((a, b, step["id"]))
        out.extend(segments if segments else [(start, end, None)])
    out.sort(key=lambda item: (item[0], item[1]))
    return out


def first_busy_by_step(steps, ops):
    out = {}
    for step in steps:
        starts = [op["start_ns"] for op in ops
                  if op["kind"] in ("compute", "communication")
                  and op["end_ns"] > step["start_ns"] and op["start_ns"] < step["end_ns"]]
        if starts:
            out[step["id"]] = min(starts)
    return out


def make_windows(segments, min_free_us, window_source, device, device_wide, stream, steps, ops):
    first_busy = first_busy_by_step(steps, ops)
    kept = []
    min_free_ns = int(round(min_free_us * 1000.0))
    for start, end, sid in sorted(segments, key=lambda item: (item[0], item[1])):
        duration = end - start
        if min_free_ns > 0 and duration < min_free_ns:
            continue
        is_preparing = bool(sid in first_busy and end <= first_busy[sid])
        kept.append((sid, start, end, duration, is_preparing))
    windows = []
    width = max(4, len(str(len(kept))))
    for index, (sid, start, end, duration, is_preparing) in enumerate(kept, 1):
        windows.append({
            "id": ("free-%0*d" % (width, index)),
            "step": sid,
            "start_us": ns_to_us(start),
            "end_us": ns_to_us(end),
            "duration_us": ns_to_us(duration),
            "start_ns": start,
            "end_ns": end,
            "duration_ns": duration,
            "stream": None if device_wide else stream,
            "device": device,
            "device_wide": device_wide,
            "is_preparing": is_preparing,
            "prev_op": None,
            "next_op": None,
            "free_class": None,
            "cause": None,
            "evidence": [window_source],
            "confidence": None,
        })
    return windows


# --------------------------------------------------------------------------- #
# Computing 算子
# --------------------------------------------------------------------------- #
def computing_from_db(db_path, device, degradations):
    if not db_path:
        return [], None
    rows = []
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
        try:
            type_ids = {int(i) for i, n in con.execute(
                "SELECT id,name FROM ENUM_OVERLAP_ANALYSIS_TYPE")
                if str(n).upper() in ("COMPUTE", "COMPUTING")}
        except sqlite3.Error:
            type_ids = {0}
        for start_ns, end_ns, dev, otype in con.execute(
                "SELECT startNs,endNs,deviceId,type FROM OVERLAP_ANALYSIS"):
            try:
                is_compute = int(otype) in type_ids if type_ids else int(otype) == 0
                start_ns, end_ns = int(start_ns), int(end_ns)
                dev_id = None if dev is None else int(dev)
            except (TypeError, ValueError):
                continue
            if not is_compute or end_ns <= start_ns:
                continue
            rows.append((start_ns, end_ns, dev_id))
        con.close()
    except sqlite3.Error as exc:
        degradations.append("读取 %s:OVERLAP_ANALYSIS(COMPUTE) 失败（%s）" % (Path(db_path).name, exc))
        return [], None
    if not rows:
        return [], None
    if device is not None:
        rows = [row for row in rows if row[2] in (None, int(device))]
    elif len({row[2] for row in rows}) > 1:
        dominant = max(sorted({row[2] for row in rows}), key=lambda d: sum(1 for r in rows if r[2] == d))
        rows = [row for row in rows if row[2] == dominant]
        degradations.append("Computing 区间含多个 deviceId，取区间最多的 device=%s" % dominant)
    return sorted((a, b) for a, b, _ in rows), "%s:OVERLAP_ANALYSIS(COMPUTE)" % Path(db_path).name


def computing_from_trace_oa(events, pnames):
    pids = overlap_pids(events, pnames)
    intervals = []
    for event in events:
        if event.get("ph") != "X" or event.get("pid") not in pids:
            continue
        if str(event.get("name") or "") != "Computing":
            continue
        try:
            start_ns, dur_ns = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur_ns > 0:
            intervals.append((start_ns, start_ns + dur_ns))
    intervals.sort()
    return intervals


def device_tasks(events, pnames):
    """Ascend Hardware 上的设备任务（含同步/记录任务，仅用于内部配对）。"""
    hw_pids = {pid for pid, name in pnames.items() if name.strip().lower() == "ascend hardware"}
    tasks = []
    for event in events:
        if event.get("ph") != "X":
            continue
        if hw_pids and event.get("pid") not in hw_pids:
            continue
        args = event.get("args")
        if not isinstance(args, dict):
            continue
        if arg_value(event, "Physic Stream Id") is None and task_type_of(event) == "":
            continue
        try:
            start_ns, dur_ns = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur_ns < 0:
            continue
        stream = arg_value(event, "Physic Stream Id", "stream id", "streamId")
        try:
            stream = int(stream) if stream is not None else event.get("tid")
        except (TypeError, ValueError):
            stream = event.get("tid")
        tasks.append({
            "name": str(event.get("name") or "").strip(),
            "start_ns": start_ns,
            "end_ns": start_ns + dur_ns,
            "stream": stream,
            "conn": valid_conn(arg_value(event, "connection_id", "Connection ID", "connectionId")),
            "task_type": task_type_of(event),
        })
    tasks.sort(key=lambda t: (t["start_ns"], t["end_ns"]))
    return tasks


def load_kernel_rows(output_dir):
    path = Path(output_dir) / "kernel_details.csv"
    if not path.exists():
        return []
    rows = []
    try:
        with open(path, encoding="utf-8-sig", errors="replace", newline="") as handle:
            for row in csv.DictReader(handle):
                try:
                    start = parse_ns(row.get("Start Time(us)"))
                    dur = parse_ns(row.get("Duration(us)"))
                except (TypeError, ValueError):
                    continue
                if dur <= 0:
                    continue
                stream = fnum(row.get("Stream ID"))
                step = fnum(row.get("Step Id"))
                rows.append({
                    "name": str(row.get("Name") or "").strip(),
                    "op_type": str(row.get("Type") or "").strip(),
                    "start_ns": start,
                    "end_ns": start + dur,
                    "stream": int(stream) if stream is not None else None,
                    "step": int(step) if step is not None else None,
                    "task_id": str(row.get("Task ID") or "").strip() or None,
                })
    except (OSError, csv.Error):
        return []
    rows.sort(key=lambda r: (r["start_ns"], r["end_ns"]))
    return rows


def overlap_ns(start_a, end_a, start_b, end_b):
    return max(0, min(end_a, end_b) - max(start_a, start_b))


def overlaps_computing(op, intervals, min_ratio=0.5):
    starts = [a for a, _ in intervals]
    index = bisect.bisect_right(starts, op["start_ns"]) - 1
    for pos in (index, index + 1):
        if 0 <= pos < len(intervals):
            a, b = intervals[pos]
            need = max(1, int((op["end_ns"] - op["start_ns"]) * min_ratio))
            if overlap_ns(op["start_ns"], op["end_ns"], a, b) >= need:
                return True
    return False


def build_computing_ops(events, pnames, output_dir, db_path, device, steps, degradations, notes):
    intervals, source = computing_from_db(db_path, device, degradations)
    if not intervals:
        intervals = computing_from_trace_oa(events, pnames)
        if intervals:
            source = "trace_view.json:OverlapAnalysis(Computing)"
    tasks = device_tasks(events, pnames)
    kernel_rows = load_kernel_rows(output_dir)
    base, base_source = kernel_rows, "kernel_details.csv"
    if not base:
        base = [t for t in tasks if t["task_type"] in AI_TASK_TYPES]
        base_source = "trace_view.json:Task Type"
    ops = []
    if intervals:
        if not base:
            degradations.append("有 Computing 区间但无 kernel/task 明细，仅按区间输出算子（无名称/stream）")
            base = [{"name": "", "op_type": "", "start_ns": a, "end_ns": b, "stream": None,
                     "step": None, "task_id": None} for a, b in intervals]
            base_source = "overlap_analysis_only"
        for row in base:
            if not overlaps_computing(row, intervals):
                continue
            ops.append({
                "name": row["name"],
                "op_type": row.get("op_type", ""),
                "kind": "computing",
                "stream": row.get("stream"),
                "step": row.get("step") if row.get("step") is not None else step_of(row["start_ns"], steps),
                "start_ns": row["start_ns"],
                "end_ns": row["end_ns"],
                "task_id": row.get("task_id"),
                "matched": bool(row["name"]),
                "source": "computing_interval+" + base_source,
            })
        covered = union([(op["start_ns"], op["end_ns"]) for op in ops])
        for a, b in intervals:
            if not any(overlap_ns(a, b, c, d) >= (b - a) * 0.5 for c, d in covered):
                ops.append({
                    "name": "Computing#%d" % (len(ops) + 1),
                    "op_type": "",
                    "kind": "computing",
                    "stream": None,
                    "step": step_of(a, steps),
                    "start_ns": a,
                    "end_ns": b,
                    "task_id": None,
                    "matched": False,
                    "source": source + ":unmatched_kernel",
                })
        computing_source = "%s + %s" % (source, base_source)
    else:
        degradations.append("无 Overlap Analysis Computing/COMPUTE，按 Task Type/kernel 名称推断 Computing（降级）")
        if base is kernel_rows:
            filtered = [row for row in kernel_rows
                        if not any(key in row["name"].lower()
                                   for key in ("hcom", "memcpy", "allreduce", "reduce_", "sdma"))]
            ops = [{
                "name": row["name"], "op_type": row.get("op_type", ""), "kind": "computing",
                "stream": row.get("stream"),
                "step": row.get("step") if row.get("step") is not None else step_of(row["start_ns"], steps),
                "start_ns": row["start_ns"], "end_ns": row["end_ns"],
                "task_id": row.get("task_id"), "matched": True,
                "source": "kernel_details.csv:name_heuristic",
            } for row in filtered]
            computing_source = "kernel_details.csv:name_heuristic"
        elif base:
            ops = [{
                "name": row["name"], "op_type": row.get("op_type", ""), "kind": "computing",
                "stream": row.get("stream"),
                "step": row.get("step") if row.get("step") is not None else step_of(row["start_ns"], steps),
                "start_ns": row["start_ns"], "end_ns": row["end_ns"],
                "task_id": row.get("task_id"), "matched": True,
                "source": "trace_view.json:Task Type",
            } for row in base]
            computing_source = "trace_view.json:Task Type"
        else:
            computing_source = "unsupported"

    seen, unique = set(), []
    for op in ops:
        key = (op["start_ns"], op["end_ns"], op["name"], op["stream"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(op)
    unique.sort(key=lambda op: (op["start_ns"], op["end_ns"], op["name"]))
    width = max(4, len(str(len(unique))))
    for index, op in enumerate(unique, 1):
        op["id"] = "cmp-%0*d" % (width, index)
    if not unique:
        degradations.append("未识别到任何 Computing 算子，next_op 将全部为 null")
    return unique, computing_source



# --------------------------------------------------------------------------- #
# 外部窗口输入（T5-0 契约）
# --------------------------------------------------------------------------- #
def load_external_windows(path, degradations):
    try:
        data = read_json(path)
    except (OSError, ValueError) as exc:
        degradations.append("读取 --free-windows-json 失败（%s），改用本地推导" % exc)
        return None
    windows = data.get("free_windows") if isinstance(data, dict) else data
    if not isinstance(windows, list) or not windows:
        degradations.append("--free-windows-json 无 free_windows，改用本地推导")
        return None
    normalized = []
    for index, window in enumerate(windows):
        if not isinstance(window, dict):
            continue
        start_ns, end_ns = window.get("start_ns"), window.get("end_ns")
        try:
            if start_ns is not None and end_ns is not None:
                start_ns, end_ns = int(start_ns), int(end_ns)
            elif window.get("start_us") is not None and window.get("end_us") is not None:
                start_ns, end_ns = parse_ns(window["start_us"]), parse_ns(window["end_us"])
            else:
                continue
        except (TypeError, ValueError):
            continue
        if end_ns <= start_ns:
            continue
        item = dict(window)
        item.update({
            "id": window.get("id") or ("free-%04d" % (index + 1)),
            "start_ns": start_ns,
            "end_ns": end_ns,
            "start_us": ns_to_us(start_ns),
            "end_us": ns_to_us(end_ns),
            "duration_ns": end_ns - start_ns,
            "duration_us": ns_to_us(end_ns - start_ns),
        })
        normalized.append(item)
    if not normalized:
        degradations.append("--free-windows-json 无可用窗口，改用本地推导")
        return None
    normalized.sort(key=lambda w: (w["start_ns"], w["end_ns"]))
    return normalized


# --------------------------------------------------------------------------- #
# 分类信号
# --------------------------------------------------------------------------- #
CLASS_ORDER = ("comm", "h2d", "dispatch", "aicpu", "else")
CLASS_LABELS = {"comm": "通信", "h2d": "H2D", "dispatch": "下发",
                "aicpu": "AICPU", "else": "else"}
LAUNCH_HINTS = ("node@launch", "launchkernel", "enqueue@", "aclmdlricapturetaskupdate")
GRAPH_HINTS = ("graph_task", "graph_task_update", "capturetaskupdate", "graph replay")
H2D_HINTS = ("host_to_device", "hosttodevice", "memcpy_host_to_device", "h2d")
COMM_WAIT_NAMES = {"Notify_Wait", "NOTIFY_WAIT", "NOTIFY_WAIT_SQE", "Inter_Rank_Record"}
COMM_RECORD_NAMES = {"NOTIFY_RECORD", "Inter_Rank_Record", "Notify_Record"}
SYNC_DEVICE_NAMES = {"EVENT_WAIT", "MEM_WAIT_VALUE", "NOTIFY_WAIT"}
DEFAULT_THRESHOLDS = {
    "h2d_cov": 0.5,
    "aicpu_cov": 0.5,
    "launch_cov": 0.3,
    "graph_cov": 0.3,
    "host_cov": 0.5,
    "sync_cov": 0.5,
    "dispatch_lag_us": 1000.0,
}


def pids_of(pnames, names):
    wanted = {n.strip().lower() for n in names}
    return {pid for pid, name in pnames.items() if name.strip().lower() in wanted}


def comm_from_db(db_path, device, degradations):
    if not db_path:
        return [], None
    rows = []
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
        try:
            type_ids = {int(i) for i, n in con.execute(
                "SELECT id,name FROM ENUM_OVERLAP_ANALYSIS_TYPE")
                if str(n).upper() in ("COMMUNICATION", "COMM_NOT_OVERLAP_COMP")}
        except sqlite3.Error:
            type_ids = {1, 2}
        for start_ns, end_ns, dev, otype in con.execute(
                "SELECT startNs,endNs,deviceId,type FROM OVERLAP_ANALYSIS"):
            try:
                is_comm = int(otype) in type_ids
                start_ns, end_ns = int(start_ns), int(end_ns)
                dev_id = None if dev is None else int(dev)
            except (TypeError, ValueError):
                continue
            if not is_comm or end_ns <= start_ns:
                continue
            rows.append((start_ns, end_ns, dev_id))
        con.close()
    except sqlite3.Error as exc:
        degradations.append("读取 %s:OVERLAP_ANALYSIS(COMMUNICATION) 失败（%s）" % (
            Path(db_path).name, exc))
        return [], None
    if not rows:
        return [], None
    if device is not None:
        rows = [row for row in rows if row[2] in (None, int(device))]
    return sorted((a, b) for a, b, _ in rows), "%s:OVERLAP_ANALYSIS(COMMUNICATION)" % Path(db_path).name


def comm_from_trace_oa(events, pnames):
    pids = overlap_pids(events, pnames)
    intervals = []
    for event in events:
        if event.get("ph") != "X" or event.get("pid") not in pids:
            continue
        if str(event.get("name") or "") not in ("Communication", "Communication(Not Overlapped)"):
            continue
        try:
            start_ns, dur_ns = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur_ns > 0:
            intervals.append((start_ns, start_ns + dur_ns))
    intervals.sort()
    return intervals


def build_signals(events, pnames, output_dir, db_path, device, degradations, stream=None):
    hw = pids_of(pnames, {"Ascend Hardware"})
    comm_proc = pids_of(pnames, {"Communication"})
    python_proc = pids_of(pnames, {"Python"})
    host_proc = python_proc | pids_of(pnames, {"CANN"})
    signals = {key: [] for key in ("comm_wait", "comm_busy", "h2d", "launch",
                                   "aicpu", "sync", "host_busy", "graph")}
    h2d_unknown_direction = 0
    if stream is not None:
        degradations.append("stream 模式仅过滤设备任务；host/通信信号仍为 device-wide，分类结论为粗粒度")
    for event in events:
        if event.get("ph") != "X":
            continue
        try:
            start_ns, dur_ns = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur_ns < 0:
            continue
        end_ns = start_ns + dur_ns
        name = str(event.get("name") or "").strip()
        low = name.lower()
        pid = event.get("pid")
        task_type = task_type_of(event)
        if pid in hw:
            if stream is not None:
                ev_stream = arg_value(event, "Physic Stream Id", "stream id", "streamId")
                try:
                    ev_stream = int(ev_stream) if ev_stream is not None else None
                except (TypeError, ValueError):
                    ev_stream = None
                if ev_stream is not None and ev_stream != stream:
                    continue
            if task_type == "AI_CPU":
                signals["aicpu"].append((start_ns, end_ns))
            if name in SYNC_DEVICE_NAMES:
                signals["sync"].append((start_ns, end_ns))
            if name.upper() in COMM_RECORD_NAMES:
                signals["comm_busy"].append((start_ns, end_ns))
            if low.startswith(("hcom", "allreduce", "allgather")):
                signals["comm_busy"].append((start_ns, end_ns))
            if task_type in COPY_TASK_TYPES or low.startswith("memcpy"):
                link = " ".join(str(arg_value(event, "link type", "transport type") or "").lower().split())
                direction = copy_direction(event)
                if direction in ("d2h", "d2d"):
                    pass
                elif direction == "h2d":
                    signals["h2d"].append((start_ns, end_ns))
                elif "host" in link or "pcie" in link:
                    signals["h2d"].append((start_ns, end_ns))
                    h2d_unknown_direction += 1
        elif pid in comm_proc:
            if name in COMM_WAIT_NAMES:
                signals["comm_wait"].append((start_ns, end_ns))
            if name.upper() in COMM_RECORD_NAMES:
                signals["comm_busy"].append((start_ns, end_ns))
        elif pid in host_proc:
            if any(hint in low for hint in GRAPH_HINTS):
                signals["graph"].append((start_ns, end_ns))
            elif any(hint in low for hint in LAUNCH_HINTS):
                signals["launch"].append((start_ns, end_ns))
            elif any(hint in low for hint in H2D_HINTS):
                signals["h2d"].append((start_ns, end_ns))
            elif pid in python_proc and not low.startswith("profilerstep"):
                signals["host_busy"].append((start_ns, end_ns))
    if h2d_unknown_direction:
        degradations.append("H2D 候选中有 %d 个 PCIe 拷贝方向未知（未排除 D2H/D2D），结论保留不确定性"
                            % h2d_unknown_direction)
    if stream is None:
        intervals, source = comm_from_db(db_path, device, degradations)
        if not intervals:
            intervals = comm_from_trace_oa(events, pnames)
            source = "trace_view.json:OverlapAnalysis(Communication)" if intervals else source
        signals["comm_busy"].extend(intervals)
    else:
        source = "stream:%s:device_comm" % stream
    for key in signals:
        signals[key].sort()
    counts = {key: len(value) for key, value in signals.items()}
    return signals, counts, source


def prep_signal(intervals):
    merged = union(intervals)
    return {"iv": merged, "st": [a for a, _ in merged]}


def coverage_ratio(prep, start, end):
    if end <= start:
        return 0.0
    merged, starts = prep["iv"], prep["st"]
    if not merged:
        return 0.0
    # 从“起点 <= start 的最后一个区间”（可能跨过 start）开始，逐段裁剪累计到 end。
    # 直接 bisect_left(starts, start) 会漏掉跨越窗口起点的那段（区间 a<start<b）。
    pos = bisect.bisect_right(starts, start) - 1
    if pos < 0:
        pos = 0
    total = 0
    while pos < len(merged) and merged[pos][0] < end:
        a, b = merged[pos]
        if b > start:
            total += max(0, min(b, end) - max(a, start))
        pos += 1
    return round(min(1.0, total / (end - start)), 4)


def ends_at(prep, end, tol_ns):
    starts, merged = prep["st"], prep["iv"]
    if not merged:
        return False
    pos = bisect.bisect_left(starts, end - tol_ns) - 1
    while pos < 0:
        pos += 1
    limit = bisect.bisect_right(starts, end + tol_ns)
    for index in range(pos, min(limit, len(merged))):
        if abs(merged[index][1] - end) <= tol_ns:
            return True
    return False


def starts_at(prep, start, tol_ns):
    starts, merged = prep["st"], prep["iv"]
    if not merged:
        return False
    pos = bisect.bisect_left(starts, start - tol_ns)
    limit = bisect.bisect_right(starts, start + tol_ns)
    for index in range(pos, min(limit, len(merged))):
        if abs(merged[index][0] - start) <= tol_ns:
            return True
    return False


# --------------------------------------------------------------------------- #
# 下发时序
# --------------------------------------------------------------------------- #
def build_launch_index(events, pnames):
    hosts = pids_of(pnames, {"Python", "CANN"})
    index = {}
    for event in events:
        if event.get("ph") != "X" or event.get("pid") not in hosts:
            continue
        name = str(event.get("name") or "").lower()
        if not any(hint in name for hint in LAUNCH_HINTS):
            continue
        item = arg_value(event, "item_id", "Item Id")
        if not item:
            continue
        try:
            start_ns = parse_ns(event.get("ts"))
        except (TypeError, ValueError):
            continue
        index.setdefault(str(item), []).append(start_ns)
    for times in index.values():
        times.sort()
    return index


def launch_time_for(op, index, limit_ns=5_000_000):
    times = index.get(op.get("name"))
    if not times:
        return None
    best = None
    for timestamp in times:
        delta = abs(timestamp - op["start_ns"])
        if delta <= limit_ns and (best is None or delta < best[0]):
            best = (delta, timestamp)
    return best[1] if best else None


# --------------------------------------------------------------------------- #
# 归类
# --------------------------------------------------------------------------- #
def classify_window(window, preps, next_op, launch_ts, release_tol_ns, thresholds):
    start, end = window["start_ns"], window["end_ns"]
    cov = {key: coverage_ratio(value, start, end) for key, value in preps.items()}
    relation = "unknown"
    lag_limit_ns = int(thresholds["dispatch_lag_us"] * 1000.0)
    if next_op is not None and launch_ts is not None:
        lag_ns = launch_ts - end
        if launch_ts <= start - release_tol_ns or lag_ns < -lag_limit_ns:
            relation = "pre_enqueued"
        elif lag_ns <= lag_limit_ns:
            relation = "late"
        else:
            relation = "late_far"
    candidates = dict(cov)

    if ends_at(preps["comm_wait"], end, release_tol_ns) or \
            starts_at(preps["comm_busy"], end, release_tol_ns):
        released = ends_at(preps["comm_wait"], end, release_tol_ns)
        cause = ("通信等待在窗口内结束并释放下一个算子" if released
                 else "窗口结束即进入通信窗口")
        evidence = ["trace_view.json:Notify_Wait" if released else "trace_view.json:Communication"]
        if released and cov["comm_wait"] >= 0.5:
            confidence = "high"
        else:
            confidence = "medium"
        return "comm", cause, evidence, confidence, candidates, None

    if cov["h2d"] >= thresholds["h2d_cov"]:
        cause = "H2D 拷贝覆盖窗口"
        confidence = "high" if cov["h2d"] >= 0.8 else "medium"
        return "h2d", cause, ["trace_view.json:HostToDevice"], confidence, candidates, None

    if cov["graph"] >= thresholds["graph_cov"]:
        return ("dispatch", "graph replay 空档", ["trace_view.json:graph"],
                "medium", candidates, None)
    if next_op is not None and launch_ts is not None:
        if relation == "late":
            return ("dispatch", "下一算子 host launch 在窗口内/之后（未提前入队）",
                    ["trace_view.json:Node@launch"], "high", candidates, None)
    elif cov["launch"] >= thresholds["launch_cov"]:
        return ("dispatch", "窗口内存在 host 下发/入队活动",
                ["trace_view.json:Node@launch", "trace_view.json:Enqueue"], "medium",
                candidates, None)

    if cov["aicpu"] >= thresholds["aicpu_cov"]:
        cause = "AICPU 任务覆盖窗口"
        confidence = "high" if cov["aicpu"] >= 0.8 else "medium"
        return "aicpu", cause, ["trace_view.json:Task Type=AI_CPU"], confidence, candidates, None

    if relation == "pre_enqueued":
        return ("else", "算子已提前入队，设备侧仍空闲", ["trace_view.json:Node@launch"],
                "medium", candidates, "scheduler_gap")
    if max(cov.values()) == 0:
        return ("else", "窗口内无 host/device 信号", ["trace_view.json:coverage"],
                "low", candidates, "blank_idle")
    if cov["sync"] >= thresholds["sync_cov"]:
        return ("else", "本地同步等待（非跨 rank）", ["trace_view.json:EVENT_WAIT"],
                "medium", candidates, "sync_wait")
    if cov["host_busy"] >= thresholds["host_cov"]:
        return ("else", "host CPU 侧忙碌（非下发路径）", ["trace_view.json:Python"],
                "medium", candidates, "host_busy")
    return ("else", "证据不足", ["trace_view.json:coverage"], "low", candidates, "unknown")


# --------------------------------------------------------------------------- #
# 汇总
# --------------------------------------------------------------------------- #
def percentile(values, ratio):
    if not values:
        return 0
    ordered = sorted(values)
    index = int(round((len(ordered) - 1) * ratio))
    return ordered[max(0, min(len(ordered) - 1, index))]


def summarise(windows, unknown_warn_pct, top):
    total_ns = sum(window["duration_ns"] for window in windows)
    classes = []
    for name in CLASS_ORDER:
        items = [window for window in windows if window["free_class"] == name]
        durations = [window["duration_ns"] for window in items]
        subtotal = sum(durations)
        top_items = sorted(items, key=lambda w: (-w["duration_ns"], w["id"]))[:5]
        classes.append({
            "name": name,
            "label": CLASS_LABELS[name],
            "windows": len(items),
            "_total_ns": subtotal,
            "total_us": ns_to_us(subtotal),
            "pct": round(subtotal * 100.0 / total_ns, 2) if total_ns else 0.0,
            "p50_us": ns_to_us(percentile(durations, 0.5)),
            "p90_us": ns_to_us(percentile(durations, 0.9)),
            "max_us": ns_to_us(max(durations)) if durations else 0.0,
            "top": [{"id": window["id"], "duration_us": window["duration_us"]} for window in top_items],
        })
    pareto = []
    cumulative = 0.0
    for entry in sorted(classes, key=lambda item: -item["total_us"]):
        cumulative += entry["pct"]
        pareto.append({"name": entry["name"], "pct": entry["pct"],
                       "cum_pct": round(cumulative, 2)})
    reasons = {}
    for window in windows:
        if window["free_class"] != "else":
            continue
        reason = window.get("else_reason") or "unknown"
        entry = reasons.setdefault(reason, {"reason": reason, "windows": 0, "total_ns": 0})
        entry["windows"] += 1
        entry["total_ns"] += window["duration_ns"]
    else_reasons = sorted(reasons.values(), key=lambda item: -item["total_ns"])
    for entry in else_reasons:
        entry["total_us"] = ns_to_us(entry.pop("total_ns"))
    unknown = next((entry for entry in else_reasons if entry["reason"] == "unknown"), None)
    unknown_pct = (round(unknown["total_us"] * 100.0 / ns_to_us(total_ns), 2)
                   if unknown and total_ns else 0.0)
    classified_ns = sum(entry.pop("_total_ns") for entry in classes)
    sum_check = {
        "free_total_us": ns_to_us(total_ns),
        "classified_total_us": ns_to_us(classified_ns),
        "delta_us": ns_to_us(total_ns - classified_ns),
        "ok": classified_ns == total_ns,
    }
    overall_top = sorted(windows, key=lambda w: (-w["duration_ns"], w["id"]))[:top]
    return {
        "classes": classes,
        "pareto": pareto,
        "else_reasons": else_reasons,
        "unknown": {"windows": unknown["windows"] if unknown else 0,
                    "pct": unknown_pct,
                    "warn": unknown_pct > unknown_warn_pct,
                    "threshold_pct": unknown_warn_pct},
        "sum_check": sum_check,
        "top_windows": [{"id": window["id"], "class": window["free_class"],
                         "step": window["step"], "start_us": window["start_us"],
                         "duration_us": window["duration_us"],
                         "cause": window["cause"]} for window in overall_top],
    }


# --------------------------------------------------------------------------- #
# 分析主流程
# --------------------------------------------------------------------------- #
def analyse_capture(path, free_windows_json=None, min_free_us=0.0, rank=None,
                    device=None, stream=None, release_tol_us=2.0,
                    unknown_warn_pct=20.0, top=20, thresholds=None):
    thresholds = thresholds or dict(DEFAULT_THRESHOLDS)
    release_tol_ns = int(round(release_tol_us * 1000.0))
    notes, degradations = [], []
    output_dir, trace_path = locate_capture(path, rank)
    detected_rank = detect_rank(output_dir)
    if rank is None:
        rank = detected_rank
    elif detected_rank is not None and detected_rank != rank:
        degradations.append("请求 rank=%s，但所选 capture 的 profiler_info 标注 rank=%s"
                            % (rank, detected_rank))

    for name in ("trace_view.json", "analysis.db", "kernel_details.csv",
                 "task_time.csv", "step_trace_time.csv"):
        if (output_dir / name).exists():
            notes.append(name)
    db_path = pick_db(output_dir, rank)
    if db_path:
        notes.append(Path(db_path).name)

    events = []
    if trace_path.exists():
        try:
            events = read_json(trace_path)
            if not isinstance(events, list):
                raise ValueError("trace_view.json 不是事件数组")
            # 数组元素可能是非 dict（损坏/异构），下游一律按 dict 访问；先过滤避免 AttributeError。
            bad = sum(1 for e in events if not isinstance(e, dict))
            if bad:
                degradations.append("trace_view.json 含 %d 个非 dict 元素，已忽略" % bad)
                events = [e for e in events if isinstance(e, dict)]
        except (OSError, ValueError) as exc:
            degradations.append("trace_view.json 解析失败（%s），仅尝试侧车" % exc)
            events = []
    else:
        degradations.append("缺少 trace_view.json，仅尝试 db/task_time 侧车")

    pnames = process_names(events)
    steps, step_source = resolve_steps(events, output_dir, db_path, degradations)

    windows = load_external_windows(free_windows_json, degradations) if free_windows_json else None
    windows_from_external = windows is not None
    if windows is not None:
        trace_start = min((parse_ns(e["ts"]) for e in events
                           if e.get("ph") == "X" and e.get("ts") is not None), default=None)
        trace_end = max((parse_ns(e["ts"]) + parse_ns(e.get("dur") or 0) for e in events
                         if e.get("ph") == "X" and e.get("ts") is not None), default=None)
        if trace_start is not None and trace_end is not None:
            if windows[-1]["end_ns"] < trace_start or windows[0]["start_ns"] > trace_end:
                degradations.append("--free-windows-json 与当前 capture 时间范围不重叠，改用本地推导")
                windows = None
                windows_from_external = False
        if windows is not None and min_free_us > 0:
            min_ns = int(round(min_free_us * 1000.0))
            kept = [window for window in windows if window["duration_ns"] >= min_ns]
            if len(kept) != len(windows):
                degradations.append("按 --min-free-us 从外部窗口丢弃 %d 个" % (len(windows) - len(kept)))
                windows = kept
    if windows is None:
        intervals, window_source, device_wide, busy_ops = resolve_free(
            events, pnames, output_dir, db_path, device, stream, degradations, notes)
        segments = assign_and_clip(intervals, steps)
        windows = make_windows(segments, min_free_us, window_source, device,
                               device_wide, stream, steps, busy_ops)
        for window in windows:
            window["confidence"] = ("low" if step_source == "none"
                                    else ("medium" if "complement" in window_source else "high"))
        if degradations and all(w["confidence"] == "high" for w in windows):
            for window in windows:
                window["confidence"] = "medium"
    else:
        # --min-free-us 可能把外部窗口全部滤空；此时不能访问 windows[0]，
        # 保留“空结果”并优雅降级，而不是 IndexError 崩溃。
        if windows:
            evidence = windows[0].get("evidence")
            window_source = (evidence[0] if isinstance(evidence, list) and evidence
                             else evidence if isinstance(evidence, str)
                             else "external:free_windows_json")
            notes.append("free_windows:%s" % free_windows_json)
        else:
            window_source = "external:free_windows_json(empty)"
            device_wide = True
            notes.append("free_windows:%s（空列表，保留上游过滤结果）" % free_windows_json)
        for window in windows:
            if window.get("confidence") is None:
                window["confidence"] = "medium"
            if window.get("step") is None:
                window["step"] = step_of((window["start_ns"] + window["end_ns"]) // 2, steps)

    computing_ops, computing_source = build_computing_ops(
        events, pnames, output_dir, db_path, device, steps, degradations, notes)
    computing_starts = [op["start_ns"] for op in computing_ops]
    signals, counts, comm_source = build_signals(
        events, pnames, output_dir, db_path, device, degradations, stream)
    if not events:
        degradations.append("无 trace_view.json 事件，host/同步/拷贝信号缺失，归因置信度受限")
    preps = {key: prep_signal(value) for key, value in signals.items()}
    launches = build_launch_index(events, pnames)

    for window in windows:
        pos = bisect.bisect_left(computing_starts, window["end_ns"] - release_tol_ns)
        next_op = computing_ops[pos] if pos < len(computing_ops) else None
        launch_ts = launch_time_for(next_op, launches) if next_op is not None else None
        free_class, cause, evidence, confidence, candidates, else_reason = classify_window(
            window, preps, next_op, launch_ts, release_tol_ns, thresholds)
        window["free_class"] = free_class
        window["class_label"] = CLASS_LABELS[free_class]
        window["cause"] = cause
        window["class_evidence"] = evidence
        window["class_confidence"] = confidence
        window["class_candidates"] = candidates
        window["else_reason"] = else_reason
        window.pop("next_op", None)
        window.pop("prev_op", None)

    summary_data = summarise(windows, unknown_warn_pct, top)
    total_ns = sum(window["duration_ns"] for window in windows)
    overall = "high"
    if not windows:
        overall = "low"
    elif summary_data["unknown"]["warn"]:
        overall = "medium"
    if not computing_ops:
        degradations.append("未识别到 Computing 算子，下发/调度时序无法判定，部分窗口降级")
        if windows:
            overall = "low"
    if windows:
        ranks = {"low": 0, "medium": 1, "high": 2}
        window_conf = [window.get("class_confidence") or "low" for window in windows]
        window_conf += [window.get("confidence") or "low" for window in windows]
        worst = min(window_conf, key=lambda value: ranks.get(value, 0))
        if ranks.get(worst, 0) < ranks.get(overall, 0):
            overall = worst
    if degradations and overall == "high":
        overall = "medium"

    findings = []
    if not windows:
        findings.append({"severity": "high", "metric": "free_windows", "rule": "no_window",
                         "recommendation": "检查 capture 是否包含 Overlap Analysis/设备任务",
                         "evidence": window_source})
    if summary_data["unknown"]["warn"]:
        findings.append({"severity": "medium", "metric": "else_unknown_pct",
                         "rule": "above_%s_pct" % unknown_warn_pct,
                         "recommendation": "else 中 unknown 占比 %.2f%%，建议补充 trace/侧车证据后复核" % (
                             summary_data["unknown"]["pct"]),
                         "evidence": "free_windows:else_reason"})
    else_entry = next((entry for entry in summary_data["classes"] if entry["name"] == "else"), None)
    if else_entry and else_entry["pct"] > 50:
        findings.append({"severity": "medium", "metric": "else_pct", "rule": "above_50_pct",
                         "recommendation": "else 占比 %.2f%%，五类口径可能不足以解释该负载" % else_entry["pct"],
                         "evidence": "classification:classes"})
    if windows:
        largest = max(summary_data["classes"], key=lambda item: item["total_us"])
        findings.append({"severity": "low", "metric": "largest_class", "rule": "max_total",
                         "recommendation": "最大类为 %s（%s），占 %.2f%%" % (
                             largest["label"], largest["name"], largest["pct"]),
                         "evidence": "classification:classes"})
    if not summary_data["sum_check"]["ok"]:
        findings.append({"severity": "high", "metric": "sum_check", "rule": "mismatch",
                         "recommendation": "类别时长求和不等于 Free 总量，报告不可用于占比结论",
                         "evidence": "classification:sum_check"})

    if windows:
        shares = "、".join("%s %.2f%%" % (entry["label"], entry["pct"])
                           for entry in summary_data["classes"])
        summary = "共 %d 个 Free 窗口，合计 %.3fms；%s" % (
            len(windows), total_ns / 1e6, shares)
    else:
        summary = "未得到 Free 窗口：%s" % (degradations[-1] if degradations else "无可用数据")

    windows.sort(key=lambda w: (w["start_ns"], w["end_ns"]))
    return {
        "skill": SKILL_NAME,
        "schema_version": SCHEMA_VERSION,
        "inputs": {
            "capture": str(output_dir),
            "trace": str(trace_path),
            "free_windows_json": str(free_windows_json) if free_windows_json else None,
            "rank": rank,
            "device": device,
            "stream": stream,
            "release_tol_us": release_tol_us,
            "thresholds": thresholds,
        },
        "steps": [{"id": step["id"], "start_us": ns_to_us(step["start_ns"]),
                   "end_us": ns_to_us(step["end_ns"]),
                   "start_ns": step["start_ns"], "end_ns": step["end_ns"],
                   "source": step_source} for step in steps],
        "free_windows": windows,
        "classification": summary_data,
        "findings": findings,
        "summary": summary,
        "data_quality": {
            "sidecars": notes,
            "degraded": degradations,
            "confidence": overall,
            "window_source": window_source,
            "step_source": step_source,
            "computing_source": computing_source,
            "comm_source": comm_source,
            "windows_from_external": windows_from_external,
            "signal_counts": counts,
            "window_count": len(windows),
            "sum_check": summary_data["sum_check"],
        },
    }


# --------------------------------------------------------------------------- #
# 渲染
# --------------------------------------------------------------------------- #
def render_markdown(env, top=20):
    dq = env["data_quality"]
    data = env["classification"]
    lines = ["# Free 窗口五类归类", "", env["summary"], "",
             "| 指标 | 值 |", "|---|---|"]
    lines.append("| step 来源 | %s |" % dq["step_source"])
    lines.append("| 窗口来源 | %s |" % dq["window_source"])
    lines.append("| Computing 来源 | %s |" % dq["computing_source"])
    lines.append("| 置信度 | %s |" % dq["confidence"])
    lines.append("| else unknown 占比 | %.2f%%%s |" % (
        data["unknown"]["pct"], "（超阈值）" if data["unknown"]["warn"] else ""))
    lines.append("| 求和校验 | %s（Δ%.3fµs） |" % (
        "通过" if data["sum_check"]["ok"] else "失败", data["sum_check"]["delta_us"]))
    lines += ["", "## 类别汇总", "",
              "| 类 | 窗口数 | 总时长(ms) | 占比 | p50(µs) | p90(µs) | max(µs) |",
              "|---|---|---|---|---|---|---|"]
    for entry in data["classes"]:
        lines.append("| %s | %d | %.3f | %.2f%% | %.1f | %.1f | %.1f |" % (
            entry["label"], entry["windows"], entry["total_us"] / 1000.0,
            entry["pct"], entry["p50_us"], entry["p90_us"], entry["max_us"]))
    lines += ["", "## Pareto", "", "| 类 | 占比 | 累计 |", "|---|---|---|"]
    for entry in data["pareto"]:
        lines.append("| %s | %.2f%% | %.2f%% |" % (
            CLASS_LABELS[entry["name"]], entry["pct"], entry["cum_pct"]))
    if data["else_reasons"]:
        lines += ["", "## else 子原因", "", "| 子原因 | 窗口数 | 总时长(ms) |", "|---|---|---|"]
        for entry in data["else_reasons"]:
            lines.append("| %s | %d | %.3f |" % (
                esc(entry["reason"]), entry["windows"], entry["total_us"] / 1000.0))
    lines += ["", "## 时长 Top %d" % top, "",
              "| id | step | 类 | start(µs) | dur(ms) | 原因 |",
              "|---|---|---|---|---|---|"]
    for window in data["top_windows"]:
        lines.append("| %s | %s | %s | %.1f | %.3f | %s |" % (
            window["id"], window["step"], window["class"], window["start_us"],
            window["duration_us"] / 1000.0, window["cause"]))
    if dq["degraded"]:
        lines += ["", "## 降级", ""] + ["- %s" % item for item in dq["degraded"]]
    return "\n".join(lines) + "\n"


def esc(value):
    return html.escape("" if value is None else str(value), quote=True)


def render_html(env, css, top=50):
    dq = env["data_quality"]
    data = env["classification"]
    rows = []
    for entry in data["classes"]:
        rows.append(
            "<tr><td>%s</td><td>%d</td><td>%.3f</td><td>%.2f%%</td>"
            "<td>%.1f</td><td>%.1f</td><td>%.1f</td></tr>" % (
                esc(entry["label"]), entry["windows"], entry["total_us"] / 1000.0, entry["pct"],
                entry["p50_us"], entry["p90_us"], entry["max_us"]))
    tops = []
    for window in data["top_windows"][:top]:
        tops.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%.3f</td><td>%s</td></tr>" % (
            esc(window["id"]), esc(window["step"]), esc(CLASS_LABELS.get(window["class"], window["class"])),
            window["duration_us"] / 1000.0, esc(window["cause"])))
    reasons = "".join("<li>%s：%d 个 / %.3fms</li>" % (
        esc(entry["reason"]), entry["windows"], entry["total_us"] / 1000.0)
        for entry in data["else_reasons"]) or "<li>无</li>"
    degraded = "".join("<li>%s</li>" % esc(item) for item in dq["degraded"]) or "<li>无</li>"
    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>Free 窗口五类归类</title><style>%s</style></head><body>
<div class="page on"><h1>Free 窗口五类归类</h1>
<div class="sect"><p class="title-line">%s</p>
<p class="sem">step 来源：%s ；窗口来源：%s ；Computing 来源：%s ；置信度：%s</p>
<p class="sem">求和校验：%s（Δ%.3fµs）；unknown 占比：%.2f%%</p></div>
<div class="sect"><h3>类别汇总</h3><table>
<tr><th>类</th><th>窗口数</th><th>总时长(ms)</th><th>占比</th><th>p50(µs)</th><th>p90(µs)</th><th>max(µs)</th></tr>
%s</table></div>
<div class="sect"><h3>时长 Top %d</h3><table>
<tr><th>id</th><th>step</th><th>类</th><th>dur(ms)</th><th>原因</th></tr>
%s</table></div>
<div class="sect"><h3>else 子原因</h3><ul>%s</ul></div>
<div class="sect"><h3>降级说明</h3><ul>%s</ul></div>
</div></body></html>""" % (
        css, esc(env["summary"]), esc(dq["step_source"]), esc(dq["window_source"]),
        esc(dq["computing_source"]), esc(dq["confidence"]),
        "通过" if data["sum_check"]["ok"] else "失败", data["sum_check"]["delta_us"],
        data["unknown"]["pct"], "".join(rows), top, "".join(tops), reasons, degraded)


def guard_output_paths(capture, free_json, outs):
    inputs = {Path(capture).expanduser().resolve()}
    if free_json:
        inputs.add(Path(free_json).expanduser().resolve())
    # capture 可能是裸 trace_view.json（文件）。此时必须以 locate_capture 解析出的
    # output_dir 为基准保护整个目录（含 kernel_details.csv/task_time.csv/*.db 侧车），
    # 否则 --json 指向同目录侧车时不会被判为“输入”，会覆盖分析所用原始数据。
    raw = Path(capture).expanduser()
    try:
        out_dir, _ = locate_capture(capture)
    except FileNotFoundError:
        out_dir = raw.resolve().parent if raw.is_file() else raw.resolve()
    if out_dir.is_dir():
        inputs.update(q.resolve() for q in out_dir.rglob("*") if q.is_file())
        for pattern in ("trace_view.json", "kernel_details.csv", "task_time.csv",
                        "ascend_pytorch_profiler_*.db", "profiler_info_*.json"):
            inputs.update(q.resolve() for q in out_dir.glob(pattern))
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


def main(argv=None):
    ap = argparse.ArgumentParser(description="把 Free 窗口归类为下发/通信/H2D/AICPU/else")
    ap.add_argument("capture")
    ap.add_argument("--free-windows-json", default=None)
    ap.add_argument("--json")
    ap.add_argument("--out-html")
    ap.add_argument("--rank", type=int, default=None)
    ap.add_argument("--device", type=int, default=None)
    ap.add_argument("--stream", type=int, default=None)
    ap.add_argument("--min-free-us", type=float, default=0.0)
    ap.add_argument("--release-tol-us", type=float, default=2.0)
    ap.add_argument("--unknown-warn-pct", type=float, default=20.0)
    ap.add_argument("--top", type=int, default=20)
    args = ap.parse_args(argv)

    try:
        env = analyse_capture(args.capture, args.free_windows_json, args.min_free_us,
                              args.rank, args.device, args.stream,
                              args.release_tol_us, args.unknown_warn_pct, args.top)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 3

    try:
        guard_output_paths(args.capture, args.free_windows_json,
                           (("--json", args.json), ("--out-html", args.out_html)))
        if args.json:
            Path(args.json).write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")
        if args.out_html:
            Path(args.out_html).write_text(render_html(env, load_css(), args.top), encoding="utf-8")
    except (OSError, ValueError) as exc:
        print("ERROR: 输出路径不可用: %s" % exc, file=sys.stderr)
        return 3
    sys.stdout.write(render_markdown(env, args.top))
    return 0


if __name__ == "__main__":
    sys.exit(main())
