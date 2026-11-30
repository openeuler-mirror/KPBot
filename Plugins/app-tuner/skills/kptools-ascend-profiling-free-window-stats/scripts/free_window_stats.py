#!/usr/bin/env python3
"""T5-12：Free 窗口集合统计画像（分布/直方图/周期/聚类/Pareto），按五分类分组。

窗口来源：
  - `--free-windows-json`：优先读取 T5-4（free-classify）输出（含 free_class）或 T5-0 窗口；
  - 缺失时按 T5-0 冻结口径本地推导，窗口标为 unlabeled。
五分类标签来自 T5-4，本 skill 不重新分类。

用法:
  free_window_stats.py <capture> [--free-windows-json fw.json] [--phase-json phase.json]
                       [--json out.json] [--out-html out.html]
                       [--rank N] [--device N] [--stream N] [--min-free-us 0]
                       [--bins 12] [--max-lag 50] [--clusters 3] [--top 20]
"""

import argparse
import bisect
import csv
import math
import html
import json
import re
import sqlite3
import sys
from pathlib import Path

SCHEMA_VERSION = 1
SKILL_NAME = "kptools-ascend-profiling-free-window-stats"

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
# 五分类与窗口读取
# --------------------------------------------------------------------------- #
CLASS_ORDER = ("dispatch", "comm", "h2d", "aicpu", "else", "unlabeled")
CLASS_LABELS = {"dispatch": "下发", "comm": "通信", "h2d": "H2D", "aicpu": "AICPU",
                "else": "else", "unlabeled": "未标注"}
CLASS_ALIASES = {"下发": "dispatch", "通信": "comm", "h2d": "h2d", "aicpu": "aicpu",
                 "else": "else", "其他": "else"}


def normalize_class(value):
    if value is None:
        return "unlabeled"
    text = str(value).strip()
    if not text:
        return "unlabeled"
    low = text.lower()
    if low in CLASS_LABELS:
        return low
    return CLASS_ALIASES.get(text, CLASS_ALIASES.get(low, "unlabeled"))


def load_free_windows(path, degradations):
    try:
        data = read_json(path)
    except (OSError, ValueError) as exc:
        degradations.append("读取 --free-windows-json 失败（%s），改用本地推导" % exc)
        return None
    windows = data.get("free_windows") if isinstance(data, dict) else data
    if not isinstance(windows, list) or not windows:
        degradations.append("--free-windows-json 无 free_windows，改用本地推导")
        return None
    result = []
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
        step = window.get("step")
        if isinstance(step, str) and re.fullmatch(r"-?\d+", step.strip()):
            step = int(step.strip())
        elif not isinstance(step, int) or isinstance(step, bool):
            step = int(step) if isinstance(step, float) else None
        phase = window.get("phase")
        if not isinstance(phase, str):
            phase = "unknown"
        item = dict(window)
        item.update({
            "id": str(window.get("id") or ("free-%04d" % (index + 1))),
            "start_ns": start_ns, "end_ns": end_ns,
            "duration_ns": end_ns - start_ns,
            "start_us": ns_to_us(start_ns), "end_us": ns_to_us(end_ns),
            "duration_us": ns_to_us(end_ns - start_ns),
            "step": step,
            "free_class": normalize_class(window.get("free_class")),
            "phase": phase,
        })
        result.append(item)
    if not result:
        degradations.append("--free-windows-json 无可用窗口，改用本地推导")
        return None
    result.sort(key=lambda item: (item["start_ns"], item["end_ns"]))
    return result


def load_phase_map(path, degradations):
    if not path:
        return {}
    try:
        data = read_json(path)
    except (OSError, ValueError) as exc:
        degradations.append("读取 --phase-json 失败（%s）" % exc)
        return {}
    mapping = {}
    if isinstance(data, dict):
        if isinstance(data.get("steps"), dict):
            data = data["steps"]
        for key, value in data.items():
            mapping[str(key)] = str(value)
            try:
                mapping[int(key)] = str(value)
            except (TypeError, ValueError):
                pass
    return mapping


# --------------------------------------------------------------------------- #
# 统计工具
# --------------------------------------------------------------------------- #
def percentile(sorted_values, ratio):
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return round(sorted_values[0], 3)
    position = (len(sorted_values) - 1) * ratio
    low = int(position)
    high = min(len(sorted_values) - 1, low + 1)
    fraction = position - low
    value = sorted_values[low] * (1 - fraction) + sorted_values[high] * fraction
    return round(value, 3)


def describe(values):
    if not values:
        return {"n": 0, "total_us": 0.0, "mean_us": 0.0, "std_us": 0.0, "cv": 0.0,
                "min_us": 0.0, "p25_us": 0.0, "p50_us": 0.0, "p75_us": 0.0,
                "p90_us": 0.0, "p95_us": 0.0, "p99_us": 0.0, "max_us": 0.0}
    ordered = sorted(values)
    total = sum(ordered)
    mean = total / len(ordered)
    variance = sum((value - mean) ** 2 for value in ordered) / len(ordered)
    std = variance ** 0.5
    return {
        "n": len(ordered), "total_us": round(total, 3), "mean_us": round(mean, 3),
        "std_us": round(std, 3), "cv": round(std / mean, 4) if mean else 0.0,
        "min_us": round(ordered[0], 3), "p25_us": percentile(ordered, 0.25),
        "p50_us": percentile(ordered, 0.5), "p75_us": percentile(ordered, 0.75),
        "p90_us": percentile(ordered, 0.9), "p95_us": percentile(ordered, 0.95),
        "p99_us": percentile(ordered, 0.99), "max_us": round(ordered[-1], 3),
    }


def histogram(values, bins):
    values = [value for value in values if value > 0]
    if not values:
        return []
    low, high = min(values), max(values)
    bins = max(1, int(bins))
    if low == high:
        return [{"lo_us": round(low, 3), "hi_us": round(high, 3),
                 "count": len(values), "pct": 100.0}]
    log_low, log_high = math.log10(low), math.log10(high)
    edges = [10 ** (log_low + (log_high - log_low) * i / bins) for i in range(bins + 1)]
    counts = [0] * bins
    for value in values:
        index = bins - 1
        for pos in range(bins):
            if value < edges[pos + 1]:
                index = pos
                break
        counts[index] += 1
    total = len(values)
    return [{"lo_us": round(edges[index], 3), "hi_us": round(edges[index + 1], 3),
             "count": counts[index], "pct": round(counts[index] * 100.0 / total, 2)}
            for index in range(bins)]


def gini(values):
    values = sorted(value for value in values if value >= 0)
    count = len(values)
    total = sum(values)
    if count == 0 or total == 0:
        return 0.0
    weighted = sum((index + 1) * value for index, value in enumerate(values))
    return round((2 * weighted) / (count * total) - (count + 1.0) / count, 4)


def pareto(windows, top):
    ordered = sorted(windows, key=lambda item: (-item["duration_us"], item["id"]))
    total = sum(item["duration_us"] for item in ordered)
    shares = {}
    for k in (1, 5, 10, 20, 50, 100):
        share = sum(item["duration_us"] for item in ordered[:k])
        shares[str(k)] = round(share * 100.0 / total, 2) if total else 0.0
    cumulative = 0.0
    rows = []
    for index, item in enumerate(ordered[:top], 1):
        cumulative += item["duration_us"]
        rows.append({"rank": index, "id": item["id"], "class": item["free_class"],
                     "step": item["step"], "duration_us": item["duration_us"],
                     "cum_pct": round(cumulative * 100.0 / total, 2) if total else 0.0})
    return {"gini": gini([item["duration_us"] for item in ordered]),
            "top_shares_pct": shares, "top": rows}


def acf(sequence, max_lag):
    count = len(sequence)
    if count < 4:
        return []
    mean = sum(sequence) / count
    variance = sum((value - mean) ** 2 for value in sequence) / count
    if variance == 0:
        return []
    limit = min(max_lag, count // 2)
    result = []
    for lag in range(1, limit + 1):
        covariance = sum((sequence[i] - mean) * (sequence[i + lag] - mean)
                         for i in range(count - lag)) / count
        result.append((lag, round(covariance / variance, 4)))
    return result


def periodicity(windows, max_lag):
    groups = {}
    for window in windows:
        groups.setdefault((window["free_class"], window.get("step")), []).append(window)
    rows = []
    significant = []
    for (free_class, step) in sorted(groups, key=lambda key: (CLASS_ORDER.index(key[0]),
                                                               key[1] is None,
                                                               str(key[1]) if key[1] is not None else "")):
        items = sorted(groups[(free_class, step)], key=lambda item: item["start_ns"])
        sequence = [item["duration_us"] for item in items]
        if len(sequence) < 8:
            continue
        values = acf(sequence, max_lag)
        if not values:
            continue
        threshold = max(0.2, 2.0 / (len(sequence) ** 0.5))
        peaks = sorted([(abs(value), lag, value) for lag, value in values],
                       reverse=True)[:3]
        peak_rows = [{"lag": lag, "acf": value, "significant": abs(value) >= threshold}
                     for _, lag, value in peaks]
        row = {"class": free_class, "step": step, "n": len(sequence),
               "max_lag": min(max_lag, len(sequence) // 2),
               "threshold": round(threshold, 4), "peaks": peak_rows}
        rows.append(row)
        if any(peak["significant"] for peak in peak_rows):
            significant.append(row)
    return rows, significant


def kmeans_1d(values, k):
    logs = sorted(math.log10(value) for value in values if value > 0)
    if not logs:
        return []
    unique = sorted(set(logs))
    k = max(1, min(int(k), len(unique)))
    centers = [unique[min(len(unique) - 1, int(round((len(unique) - 1) * (i + 0.5) / k)))]
               for i in range(k)]
    centers = sorted(set(round(center, 9) for center in centers))
    for _ in range(50):
        groups = [[] for _ in centers]
        for value in logs:
            index = min(range(len(centers)), key=lambda pos: abs(value - centers[pos]))
            groups[index].append(value)
        new_centers = []
        for index, group in enumerate(groups):
            new_centers.append(sum(group) / len(group) if group else centers[index])
        if all(abs(a - b) < 1e-9 for a, b in zip(centers, new_centers)):
            centers = new_centers
            break
        centers = new_centers
    assignments = [[] for _ in centers]
    for value in logs:
        index = min(range(len(centers)), key=lambda pos: abs(value - centers[pos]))
        assignments[index].append(value)
    clusters = []
    for index, group in enumerate(assignments):
        if not group:
            continue
        clusters.append({"center_log10": round(centers[index], 4),
                         "values": [10 ** value for value in group]})
    clusters.sort(key=lambda item: item["center_log10"])
    total = len(logs)
    result = []
    for index, cluster in enumerate(clusters, 1):
        values_us = cluster["values"]
        result.append({
            "id": "cluster-%d" % index,
            "count": len(values_us),
            "pct": round(len(values_us) * 100.0 / total, 2),
            "min_us": round(min(values_us), 3),
            "max_us": round(max(values_us), 3),
            "mean_us": round(sum(values_us) / len(values_us), 3),
            "center_log10": cluster["center_log10"],
        })
    return result


def group_report(windows, bins, clusters, top):
    values = [window["duration_us"] for window in windows]
    report = describe(values)
    report["histogram"] = histogram(values, bins)
    report["pareto"] = pareto(windows, top)
    report["clusters"] = kmeans_1d(values, clusters)
    return report


def group_by(windows, key):
    groups = {}
    for window in windows:
        groups.setdefault(window.get(key), []).append(window)
    return groups


def simple_group_table(windows, key, total):
    table = []
    for value, items in sorted(group_by(windows, key).items(),
                               key=lambda item: (item[0] is None,
                                                 str(item[0]).zfill(12))):
        values = sorted(item["duration_us"] for item in items)
        subtotal = sum(values)
        table.append({"value": "unknown" if value is None else value,
                      "n": len(items), "total_us": round(subtotal, 3),
                      "pct": round(subtotal * 100.0 / total, 2) if total else 0.0,
                      "p50_us": percentile(values, 0.5),
                      "p95_us": percentile(values, 0.95),
                      "max_us": round(values[-1], 3) if values else 0.0})
    return table

# --------------------------------------------------------------------------- #
# 分析主流程
# --------------------------------------------------------------------------- #
def derive_windows(events, pnames, output_dir, db_path, device, stream, steps,
                   min_free_us, degradations, notes):
    intervals, window_source, device_wide, busy_ops = resolve_free(
        events, pnames, output_dir, db_path, device, stream, degradations, notes)
    segments = assign_and_clip(intervals, steps)
    windows = make_windows(segments, min_free_us, window_source, device,
                           device_wide, stream, steps, busy_ops)
    for window in windows:
        window["free_class"] = "unlabeled"
        window["phase"] = "unknown"
    return windows, window_source


def analyse_capture(capture, free_windows_json=None, phase_json=None, min_free_us=0.0,
                    rank=None, device=None, stream=None, bins=12, max_lag=50,
                    clusters=3, top=20):
    notes, degradations = [], []
    output_dir, trace_path = locate_capture(capture, rank)
    detected_rank = detect_rank(output_dir)
    if rank is not None:
        if detected_rank is not None and detected_rank != rank:
            raise FileNotFoundError("请求 rank=%s，但所选 capture 为 rank=%s（%s）；"
                                    "请确认输入目录或去掉 --rank" % (rank, detected_rank, output_dir))
        if detected_rank is None:
            degradations.append("所选 capture 无法核实 rank（无 profiler_info rank_id），报告按请求 rank=%s 标注" % rank)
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
            usable = [event for event in events if isinstance(event, dict)]
            if len(usable) < len(events):
                degradations.append("trace_view.json 含 %d 个非对象元素，已跳过"
                                    % (len(events) - len(usable)))
                events = usable
        except (OSError, ValueError) as exc:
            degradations.append("trace_view.json 解析失败（%s）" % exc)
            events = []
    else:
        degradations.append("缺少 trace_view.json，仅尝试 db/task_time 侧车")
    if not events and db_path is None and not (output_dir / "task_time.csv").exists() \
            and not free_windows_json:
        raise FileNotFoundError("输入完全不可用：%s 无可解析的 trace_view.json，且无 "
                                 "db/task_time 侧车与 --free-windows-json" % output_dir)
    pnames = process_names(events)
    steps, step_source = resolve_steps(events, output_dir, db_path, degradations)

    windows = load_free_windows(free_windows_json, degradations) if free_windows_json else None
    windows_from_external = windows is not None
    if windows is not None:
        trace_start, trace_end = trace_span_bounds(events)
        if trace_start is not None and trace_end is not None:
            disjoint = [window for window in windows
                        if window["end_ns"] < trace_start or window["start_ns"] > trace_end]
            if len(disjoint) == len(windows):
                degradations.append("--free-windows-json 与当前 capture 无任何窗口相交，改用本地推导")
                windows = None
                windows_from_external = False
            elif disjoint:
                degradations.append("丢弃与 trace 时间范围无交集的外部窗口 %d 个（部分重叠的保留）"
                                    % len(disjoint))
                windows = [window for window in windows
                           if window["end_ns"] >= trace_start and window["start_ns"] <= trace_end]
        if windows is not None and (device is not None or stream is not None):
            def in_scope(window):
                if stream is not None and window.get("stream") is not None \
                        and window.get("stream") != stream:
                    return False
                if device is not None and window.get("device") is not None \
                        and window.get("device") != device:
                    return False
                return True

            tagged = any(window.get("stream") is not None or window.get("device") is not None
                         for window in windows)
            if not tagged:
                degradations.append("外部窗口未标注 stream/device，--device/--stream 范围无法确认，"
                                    "按全量统计")
            else:
                kept = [window for window in windows if in_scope(window)]
                if len(kept) != len(windows):
                    degradations.append("按 --device/--stream 过滤外部窗口：保留 %d/%d"
                                       % (len(kept), len(windows)))
                    windows = kept
        if windows is not None and min_free_us > 0:
            min_ns = int(round(min_free_us * 1000.0))
            kept = [window for window in windows if window["duration_ns"] >= min_ns]
            if len(kept) != len(windows):
                degradations.append("按 --min-free-us 从外部窗口丢弃 %d 个" % (len(windows) - len(kept)))
                windows = kept
    if windows is None:
        windows, window_source = derive_windows(
            events, pnames, output_dir, db_path, device, stream, steps,
            min_free_us, degradations, notes)
        for window in windows:
            window["confidence"] = ("low" if step_source == "none"
                                    else ("medium" if "complement" in window_source else "high"))
    else:
        if windows:
            evidence = windows[0].get("evidence")
            window_source = (evidence[0] if isinstance(evidence, list) and evidence
                             else evidence if isinstance(evidence, str)
                             else "external:free_windows_json")
        else:
            window_source = "external:free_windows_json"
        notes.append("free_windows:%s" % free_windows_json)
        for window in windows:
            if window.get("step") is None:
                window["step"] = step_of((window["start_ns"] + window["end_ns"]) // 2, steps)

    phase_map = load_phase_map(phase_json, degradations)
    if phase_map:
        notes.append("phase:%s" % Path(phase_json).name)
        for window in windows:
            if window.get("phase") in (None, "unknown"):
                step = window.get("step")
                window["phase"] = phase_map.get(str(step), phase_map.get(step, "unknown"))

    total = sum(window["duration_us"] for window in windows)
    overall = group_report(windows, bins, clusters, top)
    by_class = []
    for name in CLASS_ORDER:
        items = [window for window in windows if window["free_class"] == name]
        if not items:
            continue
        report = group_report(items, bins, clusters, top)
        report["class"] = name
        report["label"] = CLASS_LABELS[name]
        by_class.append(report)

    period_rows, significant = periodicity(windows, max_lag)
    top_windows = []
    for index, window in enumerate(sorted(windows, key=lambda item: (
            -item["duration_us"], item["id"]))[:top], 1):
        top_windows.append({
            "rank": index, "id": window["id"], "class": window["free_class"],
            "label": CLASS_LABELS.get(window["free_class"], window["free_class"]),
            "step": window.get("step"), "stream": window.get("stream"),
            "start_us": window.get("start_us"), "duration_us": window["duration_us"],
        })

    labeled = sum(1 for window in windows if window["free_class"] != "unlabeled")
    unlabeled = len(windows) - labeled
    findings = []
    if not windows:
        findings.append({"severity": "high", "metric": "free_windows", "rule": "no_window",
                         "recommendation": "检查 capture 是否包含 Overlap Analysis/设备任务",
                         "evidence": window_source})
    elif len(windows) == 1:
        findings.append({"severity": "low", "metric": "window_count", "rule": "single_window",
                         "recommendation": "只有 1 个 Free 窗口，分位/周期/聚类不具统计意义",
                         "evidence": window_source})
    if unlabeled:
        findings.append({"severity": "medium", "metric": "unlabeled_windows",
                         "rule": "missing_free_class",
                         "recommendation": "%d 个窗口缺少 free_class，未纳入五分类统计；请先运行 free-classify" % unlabeled,
                         "evidence": "free_windows:free_class"})
    if overall["pareto"]["top_shares_pct"].get("10", 0) > 50:
        findings.append({"severity": "low", "metric": "pareto", "rule": "top10_above_50_pct",
                         "recommendation": "Top-10 窗口占 Free %.1f%%，分布高度集中" % (
                             overall["pareto"]["top_shares_pct"]["10"]),
                         "evidence": "pareto"})
    if significant:
        findings.append({"severity": "low", "metric": "periodicity", "rule": "significant_peak",
                         "recommendation": "检测到 %d 个 class/step 序列存在显著 ACF 峰" % len(significant),
                         "evidence": "periodicity"})

    share_text = "、".join("%s %.2f%%" % (entry["label"], entry["total_us"] * 100.0 / total
                                         if total else 0.0) for entry in by_class
                           if entry["class"] != "unlabeled") or "无标注类"
    if windows:
        period_text = ("检测到 %d 组显著 ACF 峰" % len(significant)) if significant else "无显著 ACF 峰"
        summary = ("共 %d 个 Free 窗口（%.3fms）；p50/p95/p99 = %.2f/%.2f/%.2fµs；"
                   "Top-10 占 %.1f%%；五分类：%s；%s") % (
            len(windows), total / 1000.0, overall["p50_us"], overall["p95_us"],
            overall["p99_us"], overall["pareto"]["top_shares_pct"].get("10", 0.0),
            share_text, period_text)
    else:
        summary = "未得到 Free 窗口：%s" % (degradations[-1] if degradations else "无可用数据")

    overall_confidence = "high"
    if not windows:
        overall_confidence = "low"
    elif unlabeled or not windows_from_external:
        overall_confidence = "medium"
    if degradations and overall_confidence == "high":
        overall_confidence = "medium"

    windows.sort(key=lambda item: (item["start_ns"], item["end_ns"]))
    return {
        "skill": SKILL_NAME,
        "schema_version": SCHEMA_VERSION,
        "inputs": {"capture": str(output_dir), "rank": rank, "device": device,
                   "stream": stream,
                   "free_windows_json": str(free_windows_json) if free_windows_json else None,
                   "phase_json": str(phase_json) if phase_json else None,
                   "bins": bins, "max_lag": max_lag, "clusters": clusters},
        "steps": [{"id": step["id"], "start_us": ns_to_us(step["start_ns"]),
                   "end_us": ns_to_us(step["end_ns"]), "source": step_source}
                  for step in steps],
        "free_windows": windows,
        "statistics": {
            "overall": overall,
            "by_class": by_class,
            "by_step": simple_group_table(windows, "step", total),
            "by_stream": simple_group_table(windows, "stream", total),
            "by_phase": simple_group_table(windows, "phase", total),
        },
        "periodicity": {"by_class_step": period_rows,
                        "significant_groups": len(significant),
                        "summary": "significant" if significant else "none"},
        "top_windows": top_windows,
        "findings": findings,
        "summary": summary,
        "data_quality": {
            "sidecars": notes,
            "degraded": degradations,
            "confidence": overall_confidence,
            "window_source": window_source,
            "step_source": step_source,
            "windows_from_external": windows_from_external,
            "labeled_windows": labeled,
            "unlabeled_windows": unlabeled,
            "labels_consumed": "free_class（来自 free-classify）",
            "bins": bins, "max_lag": max_lag, "clusters": clusters,
        },
    }


# --------------------------------------------------------------------------- #
# 渲染
# --------------------------------------------------------------------------- #
def render_markdown(env, top=20):
    dq = env["data_quality"]
    stats = env["statistics"]
    overall = stats["overall"]
    lines = ["# Free 窗口统计画像", "", html.escape(str(env["summary"])), "",
             "| 指标 | 值 |", "|---|---|"]
    lines.append("| 窗口来源 | %s |" % html.escape(str(dq["window_source"])))
    lines.append("| 五分类来源 | %s |" % html.escape(str(dq["labels_consumed"])))
    lines.append("| 标注/未标注 | %d / %d |" % (dq["labeled_windows"], dq["unlabeled_windows"]))
    lines.append("| 置信度 | %s |" % dq["confidence"])
    lines.append("| n / 总时长 | %d / %.3fms |" % (
        overall["n"], overall["total_us"] / 1000.0))
    lines.append("| p50 / p90 / p95 / p99 / max | %.2f / %.2f / %.2f / %.2f / %.2f µs |" % (
        overall["p50_us"], overall["p90_us"], overall["p95_us"], overall["p99_us"],
        overall["max_us"]))
    lines.append("| Top-10 / Top-50 占比 | %.2f%% / %.2f%% |" % (
        overall["pareto"]["top_shares_pct"].get("10", 0.0),
        overall["pareto"]["top_shares_pct"].get("50", 0.0)))
    lines.append("| Gini | %.4f |" % overall["pareto"]["gini"])
    if stats["by_class"]:
        lines += ["", "## 五分类分布", "",
                  "| 类 | n | 总时长(ms) | 占比 | p50(µs) | p95(µs) | max(µs) | Gini |",
                  "|---|---|---|---|---|---|---|---|"]
        for entry in stats["by_class"]:
            lines.append("| %s | %d | %.3f | %.2f%% | %.2f | %.2f | %.2f | %.4f |" % (
                entry["label"], entry["n"], entry["total_us"] / 1000.0,
                entry["total_us"] * 100.0 / overall["total_us"] if overall["total_us"] else 0.0,
                entry["p50_us"], entry["p95_us"], entry["max_us"],
                entry["pareto"]["gini"]))
    if overall["histogram"]:
        lines += ["", "## 时长直方图（log10 分箱）", "",
                  "| 区间(µs) | 数量 | 占比 |", "|---|---|---|"]
        for entry in overall["histogram"]:
            lines.append("| %.3f ~ %.3f | %d | %.2f%% |" % (
                entry["lo_us"], entry["hi_us"], entry["count"], entry["pct"]))
    if overall["clusters"]:
        lines += ["", "## 时长聚类", "",
                  "| 簇 | 数量 | 占比 | 区间(µs) | 均值(µs) |", "|---|---|---|---|---|"]
        for entry in overall["clusters"]:
            lines.append("| %s | %d | %.2f%% | %.2f ~ %.2f | %.2f |" % (
                entry["id"], entry["count"], entry["pct"], entry["min_us"],
                entry["max_us"], entry["mean_us"]))
    if env["periodicity"]["by_class_step"]:
        lines += ["", "## 周期（step 内 ACF）", "",
                  "| 类 | step | n | 显著峰(lag/acf) |", "|---|---|---|---|"]
        for row in env["periodicity"]["by_class_step"][:top]:
            peaks = ", ".join("%d/%.2f%s" % (
                peak["lag"], peak["acf"], "*" if peak["significant"] else "")
                for peak in row["peaks"])
            lines.append("| %s | %s | %d | %s |" % (
                html.escape(CLASS_LABELS.get(row["class"], row["class"])),
                html.escape(str(row["step"])), row["n"], peaks))
    if env["top_windows"]:
        lines += ["", "## 窗口 Top %d" % top, "",
                  "| id | 类 | step | start(µs) | dur(µs) |", "|---|---|---|---|---|"]
        for entry in env["top_windows"]:
            lines.append("| %s | %s | %s | %.1f | %.2f |" % (
                html.escape(str(entry["id"])), html.escape(str(entry["label"])),
                entry["step"] if entry["step"] is None else html.escape(str(entry["step"])),
                entry["start_us"], entry["duration_us"]))
    if dq["degraded"]:
        lines += ["", "## 降级", ""] + ["- %s" % html.escape(str(item))
                                           for item in dq["degraded"]]
    return "\n".join(lines) + "\n"


def render_html(env, css, top=50):
    dq = env["data_quality"]
    stats = env["statistics"]
    overall = stats["overall"]
    class_rows = []
    for entry in stats["by_class"]:
        class_rows.append("<tr><td>%s</td><td>%d</td><td>%.3f</td><td>%.2f%%</td>"
                          "<td>%.2f</td><td>%.2f</td><td>%.2f</td></tr>" % (
                              html.escape(str(entry["label"])), entry["n"], entry["total_us"] / 1000.0,
                              entry["total_us"] * 100.0 / overall["total_us"]
                              if overall["total_us"] else 0.0,
                              entry["p50_us"], entry["p95_us"], entry["max_us"]))
    hist_rows = []
    for entry in overall["histogram"]:
        hist_rows.append("<tr><td>%.3f ~ %.3f</td><td>%d</td><td>%.2f%%</td></tr>" % (
            entry["lo_us"], entry["hi_us"], entry["count"], entry["pct"]))
    cluster_rows = []
    for entry in overall["clusters"]:
        cluster_rows.append("<tr><td>%s</td><td>%d</td><td>%.2f%%</td>"
                            "<td>%.2f ~ %.2f</td><td>%.2f</td></tr>" % (
                                html.escape(str(entry["id"])), entry["count"], entry["pct"],
                                entry["min_us"], entry["max_us"], entry["mean_us"]))
    top_rows = []
    for entry in env["top_windows"][:top]:
        top_rows.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%.1f</td><td>%.2f</td></tr>" % (
            html.escape(str(entry["id"])), html.escape(str(entry["label"])),
            entry["step"] if entry["step"] is None else html.escape(str(entry["step"])),
            entry["start_us"], entry["duration_us"]))
    degraded = "".join("<li>%s</li>" % html.escape(str(item)) for item in dq["degraded"]) or "<li>无</li>"
    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>Free 窗口统计画像</title><style>%s</style></head><body>
<div class="page on"><h1>Free 窗口统计画像</h1>
<div class="sect"><p class="title-line">%s</p>
<p class="sem">窗口来源：%s ；五分类来源：%s ；标注/未标注：%d/%d ；置信度：%s</p></div>
<div class="sect"><h3>总体</h3><p class="sem">n=%d，总时长 %.3fms；
p50/p90/p95/p99/max = %.2f/%.2f/%.2f/%.2f/%.2f µs；Gini %.4f</p>
<table><tr><th>项</th><th>值</th></tr>
<tr><td>Top-10 占比</td><td>%.2f%%</td></tr>
<tr><td>Top-50 占比</td><td>%.2f%%</td></tr></table></div>
<div class="sect"><h3>五分类分布</h3><table>
<tr><th>类</th><th>n</th><th>总时长(ms)</th><th>占比</th><th>p50(µs)</th><th>p95(µs)</th><th>max(µs)</th></tr>
%s</table></div>
<div class="sect"><h3>直方图</h3><table>
<tr><th>区间(µs)</th><th>数量</th><th>占比</th></tr>
%s</table></div>
<div class="sect"><h3>聚类</h3><table>
<tr><th>簇</th><th>数量</th><th>占比</th><th>区间(µs)</th><th>均值(µs)</th></tr>
%s</table></div>
<div class="sect"><h3>窗口 Top %d</h3><table>
<tr><th>id</th><th>类</th><th>step</th><th>start(µs)</th><th>dur(µs)</th></tr>
%s</table></div>
<div class="sect"><h3>降级说明</h3><ul>%s</ul></div>
</div></body></html>""" % (
        css, html.escape(str(env["summary"])), html.escape(str(dq["window_source"])),
        html.escape(str(dq["labels_consumed"])),
        dq["labeled_windows"], dq["unlabeled_windows"], dq["confidence"],
        overall["n"], overall["total_us"] / 1000.0, overall["p50_us"],
        overall["p90_us"], overall["p95_us"], overall["p99_us"], overall["max_us"],
        overall["pareto"]["gini"], overall["pareto"]["top_shares_pct"].get("10", 0.0),
        overall["pareto"]["top_shares_pct"].get("50", 0.0),
        "".join(class_rows), "".join(hist_rows), "".join(cluster_rows),
        top, "".join(top_rows), degraded)


def load_css():
    path = Path(__file__).resolve().parents[1] / "assets" / "report.css"
    if path.exists():
        return path.read_text(encoding="utf-8")
    return "body{font-family:sans-serif;margin:20px}"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Free 窗口集合统计画像（分布/直方图/周期/聚类/Pareto）")
    ap.add_argument("capture")
    ap.add_argument("--free-windows-json", default=None)
    ap.add_argument("--phase-json", default=None)
    ap.add_argument("--json")
    ap.add_argument("--out-html")
    ap.add_argument("--rank", type=int, default=None)
    ap.add_argument("--device", type=int, default=None)
    ap.add_argument("--stream", type=int, default=None)
    ap.add_argument("--min-free-us", type=float, default=0.0)
    ap.add_argument("--bins", type=int, default=12)
    ap.add_argument("--max-lag", type=int, default=50)
    ap.add_argument("--clusters", type=int, default=3)
    ap.add_argument("--top", type=int, default=20)
    args = ap.parse_args(argv)

    try:
        env = analyse_capture(args.capture, args.free_windows_json, args.phase_json,
                              args.min_free_us, args.rank, args.device, args.stream,
                              args.bins, args.max_lag, args.clusters, args.top)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 3

    if args.json:
        Path(args.json).write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.out_html:
        Path(args.out_html).write_text(render_html(env, load_css(), args.top), encoding="utf-8")
    sys.stdout.write(render_markdown(env, args.top))
    return 0


if __name__ == "__main__":
    sys.exit(main())
