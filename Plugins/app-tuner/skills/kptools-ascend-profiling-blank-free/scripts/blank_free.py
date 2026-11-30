#!/usr/bin/env python3
"""T5-6：判定空白 Free 窗口的类型。

空白定义：窗口内既无 kernel（AI Core/AIV/MIX/AICPU/memcpy/通信），也无 host 事件/栈。
同步/控制任务（EVENT_*/NOTIFY_*/MEM_*/*_SQE/NOP）不算证据。

空白类型（优先级）：
  sampling_gap   窗口在 session/step/trace 覆盖之外，或 db 有事件而 trace 无事件
  sidecar_missing 无 profiler db 且无 profiler_info，无法核对覆盖
  clock_offset   db 有事件，且 host↔device 偏移超过阈值
  vacuum_idle    覆盖完整、db 与 trace 均无事件
  unknown        证据不足或冲突（不推断“在等通信/输入”）

Free 窗口推导复制自 kptools-ascend-profiling-free-windows（T5-0）；本 skill 自包含。

用法:
  blank_free.py <capture> [--free-windows-json fw.json] [--align-json align.json]
                [--json out.json] [--out-html out.html]
                [--rank N] [--device N] [--stream N] [--min-free-us 0]
                [--clock-tol-us 5] [--top 20]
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
SKILL_NAME = "kptools-ascend-profiling-blank-free"

AI_TASK_TYPES = {"AI_CORE", "AI_VECTOR_CORE", "MIX_AIC", "MIX_AIV", "AI_CPU", "DSA_SQE"}
COPY_TASK_TYPES = {"SDMA_SQE", "PCIE_DMA_SQE"}
OA_NAMES = {"Computing", "Communication", "Communication(Not Overlapped)", "Free"}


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
        if event.get("ph") == "M" and event.get("name") == "process_name":
            names[event.get("pid")] = str((event.get("args") or {}).get("name") or "")
    return names


def detect_rank(output_dir):
    roots = [Path(output_dir), Path(output_dir).parent]
    for root in roots:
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


def trace_span_bounds(events):
    start = end = None
    for event in events:
        if not isinstance(event, dict) or event.get("ph") != "X":
            continue
        try:
            ts = parse_ns(event.get("ts"))
            dur = parse_ns(event.get("dur") or 0)
        except (TypeError, ValueError):
            continue
        start = ts if start is None else min(start, ts)
        end = ts + dur if end is None else max(end, ts + dur)
    return start, end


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
# 常量
# --------------------------------------------------------------------------- #
BLANK_TYPES = ("sampling_gap", "sidecar_missing", "clock_offset", "vacuum_idle", "unknown")
BLANK_LABELS = {"sampling_gap": "采样缺口", "sidecar_missing": "侧车缺失",
                "clock_offset": "时钟偏移", "vacuum_idle": "真空闲", "unknown": "unknown"}
KERNEL_TASK_TYPES = {237, 9, 253, 14, 49, 7}
DB_HOST_TABLES = ("PYTORCH_API", "CANN_API")
LAUNCH_HINTS = ("node@launch", "launchkernel")
EMPTY_PREP = {"iv": [], "st": []}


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
# 区间覆盖工具
# --------------------------------------------------------------------------- #
def pids_of(pnames, names):
    wanted = {n.strip().lower() for n in names}
    return {pid for pid, name in pnames.items() if name.strip().lower() in wanted}


def prep_signal(intervals):
    merged = union(intervals)
    return {"iv": merged, "st": [a for a, _ in merged]}


def coverage_ratio(prep, start, end):
    if end <= start or not prep["iv"]:
        return 0.0
    merged, starts = prep["iv"], prep["st"]
    pos = bisect.bisect_left(starts, end) - 1
    total, seen = 0, set()
    if pos >= 0:
        a, b = merged[pos]
        if b > start:
            total += min(b, end) - max(a, start)
            seen.add(pos)
    pos = bisect.bisect_left(starts, start)
    while pos < len(merged) and merged[pos][0] < end:
        a, b = merged[pos]
        if pos not in seen:
            total += max(0, min(b, end) - max(a, start))
        pos += 1
    return round(min(1.0, total / (end - start)), 6)


def within_span(span, start, end):
    if not span:
        return None
    return start >= span[0] and end <= span[1]


# --------------------------------------------------------------------------- #
# profiler 元数据
# --------------------------------------------------------------------------- #
def find_profiler_info(output_dir):
    for root in (output_dir, output_dir.parent):
        paths = sorted(root.glob("profiler_info_*.json"))
        if paths:
            return paths[0]
    return None


def load_profiler_meta(output_dir):
    path = find_profiler_info(output_dir)
    if path is None:
        return {"present": False, "path": None}
    meta = {"present": True, "path": path.name}
    try:
        data = read_json(path)
    except (OSError, ValueError):
        return meta
    if not isinstance(data, dict):
        return meta
    config = (data.get("config") or {}).get("common_config") or {}
    meta["schedule"] = config.get("schedule")
    meta["activities"] = config.get("activities")
    meta["with_stack"] = config.get("with_stack")
    meta["freq"] = (data.get("start_info") or {}).get("freq")
    meta["collection_end"] = (data.get("end_info") or {}).get("collectionTimeEnd")
    meta["rank"] = data.get("rank_id")
    return meta


# --------------------------------------------------------------------------- #
# db 侧车证据
# --------------------------------------------------------------------------- #
def table_names(con):
    try:
        return {row[0] for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    except sqlite3.Error:
        return set()


def load_db_evidence(db_path, device, degradations):
    result = {"present": False, "session": None, "kernel": [], "host": [], "steps": [],
              "path": Path(db_path).name if db_path else None}
    if not db_path:
        return result
    if not Path(db_path).exists():
        return result
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
        tables = table_names(con)
        if "SESSION_TIME_INFO" in tables:
            row = con.execute("SELECT startTimeNs,endTimeNs FROM SESSION_TIME_INFO LIMIT 1").fetchone()
            if row:
                result["session"] = (int(row[0]), int(row[1]))
        if "STEP_TIME" in tables:
            try:
                result["steps"] = [(int(sid), int(start), int(end)) for sid, start, end in
                                   con.execute("SELECT id,startNs,endNs FROM STEP_TIME")]
            except (sqlite3.Error, TypeError, ValueError):
                pass
        kernel_ids = set()
        for table in ("COMPUTE_TASK_INFO", "COMMUNICATION_TASK_INFO"):
            if table in tables:
                try:
                    kernel_ids.update(int(row[0]) for row in con.execute(
                        "SELECT globalTaskId FROM %s" % table))
                except (sqlite3.Error, TypeError, ValueError):
                    pass
        if "TASK" in tables:
            for start, end, dev, gid, ttype in con.execute(
                    "SELECT startNs,endNs,deviceId,globalTaskId,taskType FROM TASK"):
                try:
                    start, end = int(start), int(end)
                    dev_id = None if dev is None else int(dev)
                    gid = int(gid) if gid is not None else None
                    ttype = int(ttype) if ttype is not None else None
                except (TypeError, ValueError):
                    continue
                if end <= start:
                    continue
                if device is not None and dev_id not in (None, int(device)):
                    continue
                if (gid is not None and gid in kernel_ids) or ttype in KERNEL_TASK_TYPES:
                    result["kernel"].append((start, end))
        for table in DB_HOST_TABLES:
            if table in tables:
                try:
                    result["host"].extend((int(a), int(b)) for a, b in con.execute(
                        "SELECT startNs,endNs FROM %s" % table))
                except (sqlite3.Error, TypeError, ValueError):
                    pass
        con.close()
        result["present"] = True
    except sqlite3.Error as exc:
        degradations.append("读取 %s 失败（%s）" % (Path(db_path).name, exc))
    for key in ("kernel", "host"):
        result[key].sort()
    return result


# --------------------------------------------------------------------------- #
# trace 证据与偏移估计
# --------------------------------------------------------------------------- #
def build_trace_evidence(events, pnames, degradations):
    hw = pids_of(pnames, {"Ascend Hardware"})
    comm_proc = pids_of(pnames, {"Communication"})
    host_proc = pids_of(pnames, {"Python", "CANN"})
    oa = pids_of(pnames, {"Overlap Analysis"})
    kernel, host, raw_starts, stream_intervals = [], [], [], {}
    launches = {}
    for event in events:
        if event.get("ph") != "X":
            continue
        try:
            start_ns, dur_ns = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        name = str(event.get("name") or "").strip()
        low = name.lower()
        pid = event.get("pid")
        end_ns = start_ns + max(dur_ns, 0)
        task_type = task_type_of(event)
        stream = arg_value(event, "Physic Stream Id", "stream id", "streamId")
        try:
            stream = int(stream) if stream is not None else None
        except (TypeError, ValueError):
            stream = None
        if pid not in oa:
            raw_starts.extend([start_ns, end_ns])
        if pid in hw:
            is_kernel = (task_type in AI_TASK_TYPES or task_type == "AI_CPU"
                         or task_type in COPY_TASK_TYPES
                         or low.startswith(("hcom", "allreduce", "allgather", "memcpy")))
            if is_kernel:
                kernel.append((start_ns, end_ns))
                if stream is not None:
                    stream_intervals.setdefault(stream, []).append((start_ns, end_ns))
        elif pid in comm_proc:
            if low.startswith(("hcom", "allreduce", "allgather", "reduce_inline", "memcpy")):
                kernel.append((start_ns, end_ns))
                if stream is not None:
                    stream_intervals.setdefault(stream, []).append((start_ns, end_ns))
        elif pid in host_proc:
            if not low.startswith("profilerstep"):
                host.append((start_ns, end_ns))
            if any(hint in low for hint in LAUNCH_HINTS):
                item = arg_value(event, "item_id", "Item Id")
                if item:
                    launches.setdefault(str(item), []).append(start_ns)

    offset = None
    deltas = []
    for event in events:
        if event.get("ph") != "X":
            continue
        name = str(event.get("name") or "")
        if name not in launches:
            continue
        task_type = task_type_of(event)
        if task_type not in AI_TASK_TYPES and task_type not in COPY_TASK_TYPES:
            continue
        try:
            device_start = parse_ns(event.get("ts"))
        except (TypeError, ValueError):
            continue
        nearest = None
        for timestamp in launches[name]:
            delta = abs(device_start - timestamp)
            if delta <= 200_000 and (nearest is None or delta < nearest[0]):
                nearest = (delta, timestamp)
        if nearest is not None:
            deltas.append((device_start - nearest[1]) / 1000.0)
    if len(deltas) >= 20:
        ordered = sorted(deltas)
        spread = ordered[int(len(ordered) * 0.9)] - ordered[len(ordered) // 10]
        if spread <= 200:
            offset = {
                "offset_us": round(ordered[len(ordered) // 2], 3),
                "p10_us": round(ordered[len(ordered) // 10], 3),
                "p90_us": round(ordered[int(len(ordered) * 0.9)], 3),
                "samples": len(ordered),
                "method": "launch_match",
            }
            offset["spread_us"] = round(spread, 3)

    kernel.sort()
    host.sort()
    for stream in stream_intervals:
        stream_intervals[stream].sort()
    unique_starts = sorted(set(raw_starts))
    span = (unique_starts[0], unique_starts[-1]) if unique_starts else None
    return {
        "kernel": kernel,
        "host": host,
        "kernel_by_stream": {stream: prep_signal(value)
                             for stream, value in stream_intervals.items()},
        "trace_span": span,
        "offset": offset,
    }


def estimate_step_offset(steps, db_steps):
    if not steps or not db_steps:
        return None
    db_map = {sid: start for sid, start, _ in db_steps}
    deltas = []
    for step in steps:
        if step["id"] in db_map:
            deltas.append((step["start_ns"] - db_map[step["id"]]) / 1000.0)
    if len(deltas) < 2:
        return None
    ordered = sorted(deltas)
    median = ordered[len(ordered) // 2]
    spread = ordered[-1] - ordered[0]
    if spread > 100:
        return None
    return {"offset_us": round(median, 3), "p10_us": round(ordered[0], 3),
            "p90_us": round(ordered[-1], 3), "samples": len(ordered),
            "method": "step_anchor", "spread_us": round(spread, 3)}


def load_align(path, degradations):
    if not path:
        return None
    try:
        data = read_json(path)
    except (OSError, ValueError) as exc:
        degradations.append("读取 --align-json 失败（%s），改用内部偏移估计" % exc)
        return None
    candidates = [data]
    for key in ("alignment", "align"):
        if isinstance(data, dict) and isinstance(data.get(key), dict):
            candidates.append(data[key])
    if isinstance(data, dict) and isinstance(data.get("ranks"), list) and data["ranks"]:
        candidates.append(data["ranks"][0])
    for entry in candidates:
        if not isinstance(entry, dict):
            continue
        for key in ("offset_us", "offset", "device_offset_us"):
            if key in entry:
                try:
                    result = {
                        "offset_us": float(entry[key]),
                        "source": "align_json",
                        "residual_us": float(entry.get("residual_us", 0.0) or 0.0),
                        "confidence": entry.get("confidence"),
                    }
                except (TypeError, ValueError):
                    continue
                return result
    degradations.append("--align-json 中未找到 offset_us，改用内部偏移估计")
    return None


# --------------------------------------------------------------------------- #
# 空白判定
# --------------------------------------------------------------------------- #
def blank_result(blank_type, cause, evidence, confidence, coverage, subtype=None):
    return {
        "is_blank": True,
        "blank_type": blank_type,
        "blank_label": BLANK_LABELS[blank_type],
        "blank_cause": cause,
        "blank_evidence": evidence,
        "blank_confidence": confidence,
        "blank_subtype": subtype,
        "coverage": coverage,
    }


def classify_blank(window, ctx):
    start, end = window["start_ns"], window["end_ns"]
    if not ctx["trace_present"]:
        coverage = {"kernel": None, "host": None}
        return {
            "is_blank": None, "blank_type": "unknown", "blank_label": BLANK_LABELS["unknown"],
            "blank_cause": "缺少 trace 事件，无法判空白", "blank_evidence": ["trace_view.json:empty"],
            "blank_confidence": "low", "blank_subtype": "no_trace", "coverage": coverage,
        }
    stream = window.get("stream")
    if window.get("device_wide") is False and stream is not None:
        kernel_prep = ctx["kernel_by_stream"].get(stream, EMPTY_PREP)
    else:
        kernel_prep = ctx["kernel_prep"]
    kernel_cov = coverage_ratio(kernel_prep, start, end)
    host_cov = coverage_ratio(ctx["host_prep"], start, end)
    coverage = {"kernel": kernel_cov, "host": host_cov}
    if kernel_cov > 0 or host_cov > 0:
        return {"is_blank": False, "blank_type": None, "blank_label": None,
                "blank_cause": None, "blank_evidence": [], "blank_confidence": None,
                "blank_subtype": None, "coverage": coverage}

    db_kernel_cov = coverage_ratio(ctx["db_kernel_prep"], start, end)
    db_host_cov = coverage_ratio(ctx["db_host_prep"], start, end)
    coverage.update({"db_kernel": db_kernel_cov, "db_host": db_host_cov})
    in_session = within_span(ctx["session"], start, end)
    in_steps = within_span(ctx["steps_span"], start, end)
    coverage.update({"in_session": in_session, "in_steps": in_steps})
    tol_ns = ctx["clock_tol_ns"]
    offset = ctx["offset"]

    if not ctx["has_meta"]:
        return blank_result("sidecar_missing", "无 profiler db 与 profiler_info，无法核对覆盖",
                            ["capture:no_db_no_profiler_info"], "low", coverage, "no_meta")
    if in_session is False:
        return blank_result("sampling_gap", "窗口在 profiler session 之外",
                            ["%s:SESSION_TIME_INFO" % ctx["db_name"]], "medium", coverage,
                            "outside_session")
    if max(db_kernel_cov, db_host_cov) > 0:
        evidence = ["%s:TASK/PYTORCH_API" % ctx["db_name"]]
        if offset is None:
            return blank_result("unknown", "db 有事件但无法估计 host↔device 偏移",
                                evidence, "low", coverage, "db_events_without_offset")
        offset_us = offset["offset_us"]
        confidence = "high" if offset.get("spread_us", 0) <= 50 else "medium"
        if offset.get("confidence") == "low":
            confidence = "medium"
        evidence.append("offset=%.3fµs(%s)" % (offset_us, offset.get("method", "align")))
        if abs(offset_us) > ctx["clock_tol_us"]:
            return blank_result("clock_offset", "db 有事件，估计偏移 %.3fµs 超过 %.1fµs" % (
                offset_us, ctx["clock_tol_us"]), evidence, confidence, coverage,
                "offset_exceeds_tol")
        return blank_result("sampling_gap", "db 有事件而 trace 无事件，偏移在阈值内，判定采样缺口",
                            evidence, "high", coverage, "trace_missing_db_present")
    if in_steps is False:
        return blank_result("sampling_gap", "窗口在 step 覆盖范围之外",
                            ["trace_view.json:ProfilerStep"], "medium", coverage,
                            "outside_steps")
    trace_span = ctx["trace_span"]
    if trace_span and (end < trace_span[0] or start > trace_span[1]):
        return blank_result("sampling_gap", "窗口在 trace 事件范围之外",
                            ["trace_view.json:event_span"], "medium", coverage,
                            "outside_trace_span")
    if in_steps is True or in_session is True:
        confidence = "high" if ctx["db_present"] and offset is not None else "medium"
        evidence = ["trace_view.json:no_kernel_or_host"]
        if ctx["db_present"]:
            evidence.append("%s:TASK/PYTORCH_API=0" % ctx["db_name"])
        else:
            evidence.append("capture:no_db")
        evidence.append("trace_view.json:ProfilerStep")
        return blank_result("vacuum_idle", "覆盖完整，trace 与 db 均无 kernel/host 事件",
                            evidence, confidence, coverage, "no_events")
    return blank_result("unknown", "覆盖信息不足，无法区分真空闲与采样缺口",
                        ["trace_view.json:coverage"], "low", coverage, "insufficient_coverage")


# --------------------------------------------------------------------------- #
# 汇总
# --------------------------------------------------------------------------- #
def summarise(windows, blank_share_warn_pct, top):
    total_ns = sum(window["duration_ns"] for window in windows)
    blanks = [window for window in windows if window.get("is_blank") is True]
    by_type = {}
    for window in blanks:
        entry = by_type.setdefault(window["blank_type"], {"type": window["blank_type"],
                                                           "label": window["blank_label"],
                                                           "windows": 0, "total_ns": 0})
        entry["windows"] += 1
        entry["total_ns"] += window["duration_ns"]
    types = []
    for name in BLANK_TYPES:
        if name in by_type:
            entry = by_type[name]
            entry["total_us"] = ns_to_us(entry.pop("total_ns"))
            types.append(entry)
    blank_ns = sum(window["duration_ns"] for window in blanks)
    pct = round(blank_ns * 100.0 / total_ns, 2) if total_ns else 0.0
    largest = max(blanks, key=lambda w: (w["duration_ns"], w["id"])) if blanks else None
    ranked = sorted(blanks, key=lambda w: (-w["duration_ns"], w["id"]))[:top]
    return {
        "blank_windows": len(blanks),
        "blank_total_us": ns_to_us(blank_ns),
        "pct_of_free": pct,
        "warn": pct > blank_share_warn_pct,
        "threshold_pct": blank_share_warn_pct,
        "by_type": types,
        "largest": None if largest is None else {
            "id": largest["id"], "step": largest["step"],
            "duration_us": largest["duration_us"], "blank_type": largest["blank_type"]},
        "top": [{"id": window["id"], "step": window["step"],
                 "duration_us": window["duration_us"], "blank_type": window["blank_type"],
                 "blank_cause": window["blank_cause"]} for window in ranked],
        "coverage_total": {"windows": len(windows),
                           "free_total_us": ns_to_us(total_ns)},
    }


# --------------------------------------------------------------------------- #
# 分析主流程
# --------------------------------------------------------------------------- #
def analyse_capture(path, free_windows_json=None, align_json=None, min_free_us=0.0,
                    rank=None, device=None, stream=None, clock_tol_us=5.0,
                    blank_share_warn_pct=5.0, top=20):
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
    profiler = load_profiler_meta(output_dir)
    if profiler.get("present"):
        notes.append(profiler["path"])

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
        degradations.append("缺少 trace_view.json，无法判定空白，仅输出窗口与侧车信息")
    pnames = process_names(events)
    steps, step_source = resolve_steps(events, output_dir, db_path, degradations)

    windows = load_external_windows(free_windows_json, degradations) if free_windows_json else None
    windows_from_external = windows is not None
    if windows is not None:
        trace_start, trace_end = trace_span_bounds(events)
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
        evidence = windows[0].get("evidence")
        window_source = (evidence[0] if isinstance(evidence, list) and evidence
                         else evidence if isinstance(evidence, str)
                         else "external:free_windows_json")
        for window in windows:
            if window.get("confidence") is None:
                window["confidence"] = "medium"
            if window.get("step") is None:
                window["step"] = step_of((window["start_ns"] + window["end_ns"]) // 2, steps)
        notes.append("free_windows:%s" % free_windows_json)

    trace = build_trace_evidence(events, pnames, degradations)
    db_evidence = load_db_evidence(db_path, device, degradations)
    align = load_align(align_json, degradations)
    step_offset = estimate_step_offset(steps, db_evidence["steps"])
    offset = align if align is not None else step_offset or trace["offset"]
    if offset is not None and "method" not in offset:
        offset["method"] = offset.get("source", "align_json")
    if offset is not None:
        notes.append("offset=%s" % offset.get("method"))
    has_meta = db_evidence["present"] or profiler.get("present", False)
    if not db_evidence["present"]:
        degradations.append("缺少 profiler db，无法从 db 侧核对空白窗口")
    if not profiler.get("present"):
        degradations.append("缺少 profiler_info_*.json，session/采样配置不可核对")

    steps_span = None
    if steps:
        steps_span = (min(step["start_ns"] for step in steps),
                      max(step["end_ns"] for step in steps))
    ctx = {
        "trace_present": bool(events),
        "kernel_prep": prep_signal(trace["kernel"]),
        "host_prep": prep_signal(trace["host"]),
        "kernel_by_stream": trace["kernel_by_stream"],
        "db_kernel_prep": prep_signal(db_evidence["kernel"]),
        "db_host_prep": prep_signal(db_evidence["host"]),
        "session": db_evidence["session"],
        "steps_span": steps_span,
        "trace_span": trace["trace_span"],
        "offset": offset,
        "clock_tol_us": clock_tol_us,
        "clock_tol_ns": int(round(clock_tol_us * 1000.0)),
        "has_meta": has_meta,
        "db_present": db_evidence["present"],
        "db_name": db_evidence["path"] or "profiler.db",
    }
    for window in windows:
        result = classify_blank(window, ctx)
        window.update(result)
        for key in ("next_op", "prev_op", "free_class", "cause", "class_candidates"):
            window.pop(key, None)

    summary_data = summarise(windows, blank_share_warn_pct, top)
    total_ns = sum(window["duration_ns"] for window in windows)
    findings = []
    if not windows:
        findings.append({"severity": "high", "metric": "free_windows", "rule": "no_window",
                         "recommendation": "检查 capture 是否包含 Overlap Analysis/设备任务",
                         "evidence": window_source})
    if not events:
        findings.append({"severity": "high", "metric": "blank_decidable", "rule": "no_trace",
                         "recommendation": "缺少 trace 事件，空白类型无法判定",
                         "evidence": "trace_view.json:empty"})
    if any(window.get("blank_type") == "sidecar_missing" for window in windows):
        findings.append({"severity": "high", "metric": "sidecar_missing", "rule": "no_meta",
                         "recommendation": "缺少 profiler db 与 profiler_info，空白窗口只能标 unknown/sidecar_missing",
                         "evidence": "capture:sidecars"})
    if any(window.get("blank_type") == "clock_offset" for window in windows):
        findings.append({"severity": "medium", "metric": "clock_offset", "rule": "offset_exceeds_tol",
                         "recommendation": "host/device 偏移超过阈值，空白窗口可能是对齐问题而非真实空闲",
                         "evidence": "offset=%.3fµs" % offset["offset_us"] if offset else ""})
    if any(window.get("blank_type") == "sampling_gap" for window in windows):
        findings.append({"severity": "low", "metric": "sampling_gap", "rule": "coverage_hole",
                         "recommendation": "存在覆盖缺口（session/step/trace 之外或 trace 漏采），空白窗口不代表真实空闲",
                         "evidence": "blank_summary:by_type"})
    if summary_data["warn"]:
        findings.append({"severity": "medium", "metric": "blank_pct", "rule": "above_%s_pct" % blank_share_warn_pct,
                         "recommendation": "空白窗口占 Free %.2f%%，建议检查 profiler 采样与侧车完整性" % (
                             summary_data["pct_of_free"]),
                         "evidence": "blank_summary"})

    overall = "high"
    if not events or not windows:
        overall = "low"
    elif not has_meta or not db_evidence["present"] or \
            (summary_data["blank_windows"] and offset is None):
        overall = "medium"
    if offset is not None and offset.get("confidence") == "low" and overall == "high":
        overall = "medium"
    if degradations and overall == "high":
        overall = "medium"

    if not windows:
        summary = "未得到 Free 窗口：%s" % (degradations[-1] if degradations else "无可用数据")
    elif not events:
        summary = "共 %d 个 Free 窗口；缺少 trace 事件，空白类型无法判定" % len(windows)
    elif summary_data["blank_windows"] == 0:
        summary = "共 %d 个 Free 窗口（%.3fms），未发现空白 Free 窗口" % (
            len(windows), total_ns / 1e6)
    else:
        parts = "、".join("%s %d 个/%.3fms" % (entry["label"], entry["windows"], entry["total_us"] / 1000.0)
                          for entry in summary_data["by_type"])
        summary = "共 %d 个 Free 窗口（%.3fms）；空白 %d 个（%.2f%% / %.3fms）：%s" % (
            len(windows), total_ns / 1e6, summary_data["blank_windows"],
            summary_data["pct_of_free"], summary_data["blank_total_us"] / 1000.0, parts)

    windows.sort(key=lambda w: (w["start_ns"], w["end_ns"]))
    return {
        "skill": SKILL_NAME,
        "schema_version": SCHEMA_VERSION,
        "inputs": {
            "capture": str(output_dir),
            "trace": str(trace_path),
            "free_windows_json": str(free_windows_json) if free_windows_json else None,
            "align_json": str(align_json) if align_json else None,
            "rank": rank,
            "device": device,
            "stream": stream,
            "clock_tol_us": clock_tol_us,
        },
        "steps": [{"id": step["id"], "start_us": ns_to_us(step["start_ns"]),
                   "end_us": ns_to_us(step["end_ns"]),
                   "start_ns": step["start_ns"], "end_ns": step["end_ns"],
                   "source": step_source} for step in steps],
        "free_windows": windows,
        "blank_summary": summary_data,
        "findings": findings,
        "summary": summary,
        "data_quality": {
            "sidecars": notes,
            "degraded": degradations,
            "confidence": overall,
            "window_source": window_source,
            "step_source": step_source,
            "windows_from_external": windows_from_external,
            "session": db_evidence["session"],
            "steps_span": steps_span,
            "trace_span": trace["trace_span"],
            "offset": offset,
            "profiler": profiler,
            "db": {"present": db_evidence["present"], "path": db_evidence["path"],
                   "kernel_intervals": len(db_evidence["kernel"]),
                   "host_intervals": len(db_evidence["host"])},
            "blank_definition": "kernel(AI/AIV/MIX/AICPU/memcpy/comm) 与 host(Python/CANN) 均无覆盖；同步/控制任务不算证据",
        },
    }


# --------------------------------------------------------------------------- #
# 渲染
# --------------------------------------------------------------------------- #
def render_markdown(env, top=20):
    dq = env["data_quality"]
    data = env["blank_summary"]
    lines = ["# 空白 Free 窗口判定", "", env["summary"], "",
             "| 指标 | 值 |", "|---|---|"]
    lines.append("| step 来源 | %s |" % dq["step_source"])
    lines.append("| 窗口来源 | %s |" % dq["window_source"])
    lines.append("| 置信度 | %s |" % dq["confidence"])
    lines.append("| profiler db | %s |" % ("有" if dq["db"]["present"] else "无"))
    lines.append("| profiler_info | %s |" % ("有" if dq["profiler"].get("present") else "无"))
    if dq["offset"]:
        lines.append("| host↔device 偏移 | %.3fµs（%s，spread %.1fµs） |" % (
            dq["offset"]["offset_us"], dq["offset"].get("method", "align"),
            dq["offset"].get("spread_us", 0.0)))
    if data["by_type"]:
        lines += ["", "## 空白类型", "", "| 类型 | 窗口数 | 总时长(ms) |", "|---|---|---|"]
        for entry in data["by_type"]:
            lines.append("| %s | %d | %.3f |" % (
                esc(entry["label"]), entry["windows"], entry["total_us"] / 1000.0))
    if data["top"]:
        lines += ["", "## 空白窗口 Top %d" % top, "",
                  "| id | step | dur(µs) | 类型 | 原因 |", "|---|---|---|---|---|"]
        for entry in data["top"]:
            lines.append("| %s | %s | %.1f | %s | %s |" % (
                entry["id"], entry["step"], entry["duration_us"],
                BLANK_LABELS.get(entry["blank_type"], entry["blank_type"]),
                entry["blank_cause"]))
    if dq["degraded"]:
        lines += ["", "## 降级", ""] + ["- %s" % item for item in dq["degraded"]]
    return "\n".join(lines) + "\n"


def esc(value):
    return html.escape("" if value is None else str(value), quote=True)


def render_html(env, css, top=50):
    dq = env["data_quality"]
    data = env["blank_summary"]
    rows = []
    for entry in data["by_type"]:
        rows.append("<tr><td>%s</td><td>%d</td><td>%.3f</td></tr>" % (
            esc(entry["label"]), entry["windows"], entry["total_us"] / 1000.0))
    tops = []
    for entry in data["top"][:top]:
        tops.append("<tr><td>%s</td><td>%s</td><td>%.1f</td><td>%s</td><td>%s</td></tr>" % (
            esc(entry["id"]), esc(entry["step"]), entry["duration_us"],
            esc(BLANK_LABELS.get(entry["blank_type"], entry["blank_type"])), esc(entry["blank_cause"])))
    degraded = "".join("<li>%s</li>" % esc(item) for item in dq["degraded"]) or "<li>无</li>"
    offset = ("%.3fµs" % dq["offset"]["offset_us"]) if dq["offset"] else "unknown"
    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>空白 Free 窗口判定</title><style>%s</style></head><body>
<div class="page on"><h1>空白 Free 窗口判定</h1>
<div class="sect"><p class="title-line">%s</p>
<p class="sem">step 来源：%s ；窗口来源：%s ；置信度：%s</p>
<p class="sem">profiler db：%s ；profiler_info：%s ；host↔device 偏移：%s</p></div>
<div class="sect"><h3>空白类型</h3><table>
<tr><th>类型</th><th>窗口数</th><th>总时长(ms)</th></tr>
%s</table></div>
<div class="sect"><h3>空白窗口 Top %d</h3><table>
<tr><th>id</th><th>step</th><th>dur(µs)</th><th>类型</th><th>原因</th></tr>
%s</table></div>
<div class="sect"><h3>降级说明</h3><ul>%s</ul></div>
</div></body></html>""" % (
        css, esc(env["summary"]), esc(dq["step_source"]), esc(dq["window_source"]), esc(dq["confidence"]),
        "有" if dq["db"]["present"] else "无",
        "有" if dq["profiler"].get("present") else "无", offset,
        "".join(rows), top, "".join(tops), degraded)


def guard_output_paths(capture, free_json, outs):
    inputs = {Path(capture).resolve()}
    if free_json:
        inputs.add(Path(free_json).expanduser().resolve())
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


def main(argv=None):
    ap = argparse.ArgumentParser(description="判定空白 Free 窗口：真空闲/采样缺口/时钟偏移/侧车缺失")
    ap.add_argument("capture")
    ap.add_argument("--free-windows-json", default=None)
    ap.add_argument("--align-json", default=None)
    ap.add_argument("--json")
    ap.add_argument("--out-html")
    ap.add_argument("--rank", type=int, default=None)
    ap.add_argument("--device", type=int, default=None)
    ap.add_argument("--stream", type=int, default=None)
    ap.add_argument("--min-free-us", type=float, default=0.0)
    ap.add_argument("--clock-tol-us", type=float, default=5.0)
    ap.add_argument("--blank-warn-pct", type=float, default=5.0)
    ap.add_argument("--top", type=int, default=20)
    args = ap.parse_args(argv)

    try:
        env = analyse_capture(args.capture, args.free_windows_json, args.align_json,
                              args.min_free_us, args.rank, args.device, args.stream,
                              args.clock_tol_us, args.blank_warn_pct, args.top)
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
