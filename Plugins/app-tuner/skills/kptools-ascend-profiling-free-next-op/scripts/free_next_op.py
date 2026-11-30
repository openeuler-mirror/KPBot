#!/usr/bin/env python3
"""T5-2：给定 Free 窗口，找窗口结束之后第一个 Computing 算子。

Free 窗口只提供时间锚点；Computing 算子按全局时间序向后搜索，不要求与窗口相邻，
也不要求在窗口内。中间隔着哪些忙碌窗口（通信、拷贝等）不参与判断、不进入输出。

口径：
  - 候选算子只看 Computing：优先 db OVERLAP_ANALYSIS(COMPUTE) / trace Overlap
    Analysis(Computing) 区间与设备任务/ kernel_details 的交集；无 OA 时退化为
    Task Type 推断并降级。
  - 每个窗口取 start_ns >= window.end_ns 的首个 Computing 算子（容差 --match-tol-us）。
  - gap = next_op.start - window.end，包含中间所有其他窗口，不做拆分与归因。
  - 依赖只补一跳：若该算子被同步原语阻塞，且触发它的记录方同样是 Computing 算子，
    则输出 dep_source_op（另一个 Computing 算子）；否则 dependency=unknown/none。
    同步/通信事件只在内部用于配对，不作为算子、不作为原因输出。

Free 窗口推导逻辑复制自 kptools-ascend-profiling-free-windows（T5-0），口径一致；
本 skill 自包含，不 import 其他 skill。

用法:
  free_next_op.py <capture> [--free-windows-json fw.json]
                  [--json out.json] [--out-html out.html]
                  [--rank N] [--device N] [--stream N]
                  [--match-tol-us 2] [--min-free-us 0] [--top 20]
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
SKILL_NAME = "kptools-ascend-profiling-free-next-op"

AI_TASK_TYPES = {"AI_CORE", "AI_VECTOR_CORE", "MIX_AIC", "MIX_AIV", "AI_CPU", "DSA_SQE"}
COPY_TASK_TYPES = {"SDMA_SQE", "PCIE_DMA_SQE"}
OA_NAMES = {"Computing", "Communication", "Communication(Not Overlapped)", "Free"}
SYNC_TASK_NAMES = {"EVENT_WAIT", "MEM_WAIT_VALUE", "NOTIFY_WAIT"}
RECORD_TASK_NAMES = {"EVENT_RECORD", "NOTIFY_RECORD", "MEM_WRITE_VALUE"}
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
        output_dir = p.parent
        detected = detect_rank(output_dir)
        if rank is not None and detected is not None and detected != rank:
            raise FileNotFoundError("请求 rank=%s，但输入 capture 为 rank=%s（%s）；"
                                    "请确认输入路径或去掉 --rank" % (rank, detected, output_dir))
        return output_dir, p
    direct = p / "ASCEND_PROFILER_OUTPUT"
    if direct.is_dir():
        detected = detect_rank(direct)
        if rank is not None and detected is not None and detected != rank:
            raise FileNotFoundError("请求 rank=%s，但输入 capture 为 rank=%s（%s）；"
                                    "请确认输入路径或去掉 --rank" % (rank, detected, direct))
        return direct, direct / "trace_view.json"
    candidates = []
    for trace in sorted(p.rglob("trace_view.json"), key=lambda x: (len(x.parts), str(x))):
        candidates.append((detect_rank(trace.parent), trace.parent, trace))
    for out in sorted(p.rglob("ASCEND_PROFILER_OUTPUT"), key=lambda x: (len(x.parts), str(x))):
        candidates.append((detect_rank(out), out, out / "trace_view.json"))
    if rank is not None:
        matched = [item for item in candidates if item[0] == rank]
        if not matched:
            detected = sorted({item[0] for item in candidates if item[0] is not None})
            raise FileNotFoundError("未找到 rank=%s 的 capture（输入 %s；检测到 rank: %s）"
                                    % (rank, p, detected or "无 rank_id 标注"))
        candidates = matched
    for _detected, output_dir, trace_path in candidates:
        if trace_path.exists():
            return output_dir, trace_path
    if candidates:
        return candidates[0][1], candidates[0][2]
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


def resolve_free(events, pnames, output_dir, db_path, device, stream, steps, degradations, notes):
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
    if steps:
        start = min(step["start_ns"] for step in steps)
        end = max(step["end_ns"] for step in steps)
    else:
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
# 下一个算子 + 一跳依赖
# --------------------------------------------------------------------------- #
def build_index(tasks):
    by_stream = {}
    for task in tasks:
        by_stream.setdefault(task["stream"], []).append(task)
    index = {}
    for stream, items in by_stream.items():
        items.sort(key=lambda t: (t["end_ns"], t["start_ns"]))
        index[stream] = (items, [t["end_ns"] for t in items])
    return index


def last_task_ending_by(index, stream, limit_ns, exclude=None):
    entry = index.get(stream)
    if not entry:
        return None
    items, ends = entry
    pos = bisect.bisect_right(ends, limit_ns) - 1
    while pos >= 0 and exclude is not None and items[pos] is exclude:
        pos -= 1
    return items[pos] if pos >= 0 else None


def build_record_index(tasks):
    records = {}
    for task in tasks:
        if task["name"] in RECORD_TASK_NAMES and task["conn"]:
            records.setdefault(task["conn"], []).append(task)
    for conn, items in records.items():
        items.sort(key=lambda t: (t["end_ns"], t["start_ns"]))
        records[conn] = (items, [t["end_ns"] for t in items])
    return records


def find_record(records, conn, limit_ns):
    if not conn or conn not in records:
        return None
    items, ends = records[conn]
    pos = bisect.bisect_right(ends, limit_ns) - 1
    return items[pos] if pos >= 0 else None


def match_computing(computing_index, stream, start_ns, tol_ns):
    entry = computing_index.get(stream)
    if not entry:
        return None
    items, starts = entry
    pos = bisect.bisect_left(starts, start_ns - tol_ns)
    if pos < len(items) and abs(items[pos]["start_ns"] - start_ns) <= tol_ns:
        return items[pos]
    return None


def resolve_dependency(window, op, task_index, records, computing_index, conn_counts, tol_ns):
    base = {"type": "unknown", "source_op_id": None, "matched_by": None,
            "evidence": [], "reason": None, "confidence": "low"}
    if op is None or op.get("stream") is None:
        base["reason"] = "next_op_unmatched"
        return base
    wait = last_task_ending_by(task_index, op["stream"], op["start_ns"] + tol_ns)
    if wait is None or wait["name"] not in SYNC_TASK_NAMES:
        base["type"] = "none"
        base["reason"] = "no_dependency_signal"
        base["confidence"] = "medium"
        return base
    if wait["end_ns"] < op["start_ns"] - tol_ns or wait["start_ns"] > window["end_ns"] + tol_ns:
        base["type"] = "none"
        base["reason"] = "no_dependency_signal"
        base["confidence"] = "medium"
        return base
    if not wait["conn"]:
        base["reason"] = "wait_without_connection_id"
        base["evidence"] = ["trace_view.json:connection_id"]
        return base
    if conn_counts.get(wait["conn"], 0) > 2:
        base["reason"] = "ambiguous_connection_id"
        base["evidence"] = ["trace_view.json:connection_id"]
        return base
    record = find_record(records, wait["conn"], wait["end_ns"] + tol_ns)
    if record is None:
        base["reason"] = "unpaired_wait"
        base["evidence"] = ["trace_view.json:connection_id"]
        return base
    source_task = last_task_ending_by(task_index, record["stream"],
                                      record["start_ns"] + tol_ns, exclude=record)
    if source_task is None:
        base["reason"] = "recorder_without_source_op"
        base["evidence"] = ["trace_view.json:connection_id"]
        return base
    source_op = match_computing(computing_index, source_task["stream"], source_task["start_ns"], tol_ns)
    if source_op is None:
        base["reason"] = "recorder_not_computing"
        base["evidence"] = ["trace_view.json:connection_id"]
        return base
    base["type"] = "computing_wait"
    base["confidence"] = "high"
    base["source_op_id"] = source_op["id"]
    base["matched_by"] = "connection_id"
    base["evidence"] = ["trace_view.json:Computing", "trace_view.json:connection_id"]
    return base


def public_op(op):
    if op is None:
        return None
    return {
        "id": op["id"],
        "name": op["name"],
        "op_type": op.get("op_type") or None,
        "kind": "computing",
        "stream": op.get("stream"),
        "step": op.get("step"),
        "start_us": ns_to_us(op["start_ns"]),
        "end_us": ns_to_us(op["end_ns"]),
        "duration_us": ns_to_us(op["end_ns"] - op["start_ns"]),
        "start_ns": op["start_ns"],
        "end_ns": op["end_ns"],
        "task_id": op.get("task_id"),
        "source": op.get("source"),
        "matched": op.get("matched"),
    }


# --------------------------------------------------------------------------- #
# 外部窗口输入
# --------------------------------------------------------------------------- #
def load_external_windows(path, degradations):
    try:
        data = read_json(path)
    except (OSError, ValueError) as exc:
        degradations.append("读取 --free-windows-json 失败（%s），改用本地推导" % exc)
        return None
    windows = data.get("free_windows") if isinstance(data, dict) else data
    if not isinstance(windows, list):
        degradations.append("--free-windows-json 无 free_windows，改用本地推导")
        return None
    if not windows:
        return []
    normalized = []
    for index, window in enumerate(windows):
        if not isinstance(window, dict):
            continue
        start_ns = window.get("start_ns")
        end_ns = window.get("end_ns")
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
# 分析主流程
# --------------------------------------------------------------------------- #
def analyse_capture(path, free_windows_json=None, match_tol_us=2.0, min_free_us=0.0,
                    rank=None, device=None, stream=None):
    notes, degradations = [], []
    output_dir, trace_path = locate_capture(path, rank)
    detected_rank = detect_rank(output_dir)
    if rank is not None and detected_rank is not None and detected_rank != rank:
        raise FileNotFoundError("请求 rank=%s，但所选 capture 检测为 rank=%s（%s）；"
                                "请确认输入路径或去掉 --rank" % (rank, detected_rank, output_dir))
    if rank is not None and detected_rank is None:
        degradations.append("所选 capture 无法核实 rank（无 profiler_info rank_id），"
                            "报告按请求 rank=%s 标注" % rank)
    if rank is None:
        rank = detected_rank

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
        if windows and trace_start is not None and trace_end is not None:
            if windows[-1]["end_ns"] < trace_start or windows[0]["start_ns"] > trace_end:
                degradations.append("--free-windows-json 与当前 capture 时间范围不重叠，改用本地推导")
                windows = None
                windows_from_external = False
        if windows is not None and min_free_us > 0:
            min_ns = int(round(min_free_us * 1000.0))
            kept = [w for w in windows if w["duration_ns"] >= min_ns]
            if len(kept) != len(windows):
                degradations.append("按 --min-free-us 从外部窗口丢弃 %d 个" % (len(windows) - len(kept)))
                windows = kept
    if windows is None:
        intervals, window_source, device_wide, busy_ops = resolve_free(
            events, pnames, output_dir, db_path, device, stream, steps, degradations, notes)
        segments = assign_and_clip(intervals, steps)
        windows = make_windows(segments, min_free_us, window_source, device, device_wide, stream, steps, busy_ops)
        for window in windows:
            window["confidence"] = ("low" if not windows or step_source == "none"
                                    else ("medium" if "complement" in window_source else "high"))
        if degradations and all(w["confidence"] == "high" for w in windows):
            for window in windows:
                window["confidence"] = "medium"
    else:
        if not windows:
            window_source = "external:free_windows_json(empty)"
            device_wide = True
            notes.append("free_windows:%s（空列表，保留上游过滤结果）" % free_windows_json)
        else:
            evidence = windows[0].get("evidence")
            window_source = (evidence[0] if isinstance(evidence, list) and evidence
                             else evidence if isinstance(evidence, str)
                             else "external:free_windows_json")
            device_wide = bool(windows[0].get("device_wide", True))
        for window in windows:
            if window.get("confidence") is None:
                window["confidence"] = "medium"
            if window.get("start_ns") is None or window.get("end_ns") is None:
                window["start_ns"] = parse_ns(window["start_us"])
                window["end_ns"] = parse_ns(window["end_us"])
            if window.get("step") is None:
                window["step"] = step_of((window["start_ns"] + window["end_ns"]) // 2, steps)
        notes.append("free_windows:%s" % free_windows_json)

    computing_ops, computing_source = build_computing_ops(
        events, pnames, output_dir, db_path, device, steps, degradations, notes)
    if stream is not None:
        computing_ops = [op for op in computing_ops if op.get("stream") == stream]
        if windows and not computing_ops:
            degradations.append("指定 stream=%s 无 Computing 算子，next_op 将全部为 null" % stream)

    tasks = device_tasks(events, pnames)
    task_index = build_index(tasks)
    records = build_record_index(tasks)
    conn_counts = {}
    for task in tasks:
        if task["conn"]:
            conn_counts[task["conn"]] = conn_counts.get(task["conn"], 0) + 1
    computing_index = {}
    for op in computing_ops:
        computing_index.setdefault(op.get("stream"), []).append(op)
    for stream_id, items in computing_index.items():
        items.sort(key=lambda op: op["start_ns"])
        computing_index[stream_id] = (items, [op["start_ns"] for op in items])
    starts = [op["start_ns"] for op in computing_ops]
    tol_ns = int(round(match_tol_us * 1000.0))

    matched = missing = dep_computing = dep_unknown = dep_none = 0
    for window in windows:
        window_end = window["end_ns"]
        if window.get("device_wide") is False and window.get("stream") is not None:
            entry = computing_index.get(window["stream"])
            op = None
            if entry:
                items, op_starts = entry
                pos = bisect.bisect_left(op_starts, window_end - tol_ns)
                if pos < len(items):
                    op = items[pos]
        else:
            pos = bisect.bisect_left(starts, window_end - tol_ns)
            op = computing_ops[pos] if pos < len(computing_ops) else None

        if op is None:
            missing += 1
            window["next_op"] = None
            window["next_gap_ns"] = None
            window["next_gap_us"] = None
            window["next_relation"] = None
            window["next_reason"] = "no_computing_after_window"
            window["next_confidence"] = "low"
            window["dependency"] = {"type": "unknown", "source_op_id": None,
                                    "matched_by": None, "evidence": [],
                                    "reason": "next_op_missing"}
            window["dep_source_op"] = None
            continue

        matched += 1
        gap_ns = max(0, op["start_ns"] - window_end)
        window["next_op"] = public_op(op)
        window["next_gap_ns"] = gap_ns
        window["next_gap_us"] = ns_to_us(gap_ns)
        if window.get("step") is None or op.get("step") is None:
            window["next_relation"] = "unknown_step"
        elif window["step"] == op["step"]:
            window["next_relation"] = "same_step"
        else:
            window["next_relation"] = "cross_step"
        window["next_reason"] = None
        window["next_confidence"] = "high" if op.get("matched") and op.get("step") is not None else "medium"
        if computing_source.endswith("name_heuristic") or computing_source.endswith("Task Type"):
            window["next_confidence"] = "low"
        dependency = resolve_dependency(window, op, task_index, records,
                                        computing_index, conn_counts, tol_ns)
        window["dependency"] = dependency
        source_op = None
        if dependency["source_op_id"]:
            source_op = next((item for item in computing_ops
                              if item["id"] == dependency["source_op_id"]), None)
        window["dep_source_op"] = public_op(source_op)
        if dependency["type"] == "computing_wait":
            dep_computing += 1
        elif dependency["type"] == "none":
            dep_none += 1
        else:
            dep_unknown += 1

    total = len(windows)
    dep_resolved = dep_computing
    coverage_pct = round(matched * 100.0 / total, 2) if total else 0.0
    dep_pct = round(dep_resolved * 100.0 / matched, 2) if matched else 0.0
    gaps = [w["next_gap_ns"] for w in windows if w.get("next_gap_ns") is not None]
    max_gap = max(gaps) if gaps else 0
    max_window = max(windows, key=lambda w: w.get("next_gap_ns") or 0) if windows else None

    if total and matched == 0:
        overall = "low"
    elif not windows or step_source == "none" or computing_source == "unsupported":
        overall = "low"
    elif computing_source.endswith("Task Type") or "name_heuristic" in computing_source:
        overall = "low"
    elif "complement" in (window_source or "") or degradations:
        overall = "medium"
    else:
        overall = "high"

    findings = []
    if not computing_ops:
        findings.append({
            "severity": "high", "metric": "next_op_coverage", "rule": "no_computing_operator",
            "recommendation": "未识别到 Computing 算子，检查 trace Overlap Analysis/db COMPUTE 或 kernel_details",
            "evidence": computing_source,
        })
    elif missing:
        findings.append({
            "severity": "low", "metric": "next_op_coverage",
            "rule": "missing_next_op=%d/%d" % (missing, total),
            "recommendation": "部分窗口（trace 尾部/无 step）之后没有 Computing 算子，已显式标 null",
            "evidence": "free_windows:next_op",
        })
    if max_window is not None and max_gap > 0:
        findings.append({
            "severity": "low", "metric": "largest_next_gap", "rule": "max_gap",
            "recommendation": "最大间隔 %s：%.3fms（窗口 %s → 下一个 Computing）" % (
                max_window["id"], max_gap / 1e6,
                "%.1fus" % max_window["end_us"]),
            "evidence": "free_windows:next_gap_ns",
        })
    if matched and dep_unknown * 2 > matched:
        findings.append({
            "severity": "medium", "metric": "dependency_coverage", "rule": "unknown_gt_half",
            "recommendation": "过半窗口无法把下一个 Computing 追溯到另一个 Computing 依赖源，结论仅作时间序定位",
            "evidence": "free_windows:dependency",
        })
    if windows_from_external:
        findings.append({
            "severity": "low", "metric": "free_windows_source", "rule": "external_input",
            "recommendation": "Free 窗口来自 --free-windows-json，按 id 对齐",
            "evidence": free_windows_json or "",
        })

    if total:
        summary = ("共 %d 个 Free 窗口；%d 个找到后续 Computing 算子（%.2f%%）；"
                   "%d 个可追溯到另一 Computing 算子为依赖源（%.2f%% of matched）；最大间隔 %.3fms"
                   % (total, matched, coverage_pct, dep_resolved, dep_pct, max_gap / 1e6))
    else:
        summary = "未得到 Free 窗口：%s" % (degradations[-1] if degradations else "无可用数据")

    return {
        "skill": SKILL_NAME,
        "schema_version": SCHEMA_VERSION,
        "inputs": {
            "capture": str(output_dir),
            "trace": str(trace_path),
            "free_windows_json": str(free_windows_json) if free_windows_json else None,
            "rank": rank,
            "detected_rank": detected_rank,
            "device": device,
            "stream": stream,
            "match_tol_us": match_tol_us,
        },
        "steps": [{"id": s["id"], "start_us": ns_to_us(s["start_ns"]),
                   "end_us": ns_to_us(s["end_ns"]),
                   "start_ns": s["start_ns"], "end_ns": s["end_ns"],
                   "source": step_source} for s in steps],
        "free_windows": windows,
        "findings": findings,
        "summary": summary,
        "data_quality": {
            "sidecars": notes,
            "degraded": degradations,
            "confidence": overall,
            "window_source": window_source,
            "step_source": step_source,
            "computing_source": computing_source,
            "windows_from_external": windows_from_external,
            "matched_windows": matched,
            "missing_next_op": missing,
            "computing_operators": len(computing_ops),
            "dependency": {
                "computing_wait": dep_computing,
                "unknown": dep_unknown,
                "none": dep_none,
                "resolved_pct": dep_pct,
            },
            "max_gap_us": ns_to_us(max_gap),
        },
    }


# --------------------------------------------------------------------------- #
# 渲染
# --------------------------------------------------------------------------- #
def fmt_op(op):
    if not op:
        return "-"
    label = op.get("name") or "-"
    if op.get("stream") is not None:
        label += " (s%s)" % op["stream"]
    return label


def render_markdown(env, top=20):
    dq = env["data_quality"]
    lines = ["# Free 后序 Computing 算子", "", env["summary"], "",
             "| 指标 | 值 |", "|---|---|"]
    lines.append("| step 来源 | %s |" % dq["step_source"])
    lines.append("| 窗口来源 | %s |" % dq["window_source"])
    lines.append("| Computing 来源 | %s |" % dq["computing_source"])
    lines.append("| 置信度 | %s |" % dq["confidence"])
    lines.append("| 找到 next_op | %d / %d |" % (dq["matched_windows"],
                                              dq["matched_windows"] + dq["missing_next_op"]))
    lines.append("| 依赖源为 Computing | %d（%.1f%%） |" % (
        dq["dependency"]["computing_wait"], dq["dependency"]["resolved_pct"]))
    lines.append("| 依赖 unknown | %d |" % dq["dependency"]["unknown"])
    lines += ["", "## 间隔 Top %d" % top, "",
              "| id | step | free end(µs) | gap(ms) | next_op | 依赖源 |",
              "|---|---|---|---|---|---|"]
    ranked = sorted([w for w in env["free_windows"] if w.get("next_gap_ns") is not None],
                    key=lambda w: -w["next_gap_ns"])[:top]
    for window in ranked:
        lines.append("| %s | %s | %.1f | %.3f | %s | %s |" % (
            window["id"], window["step"], window["end_us"],
            window["next_gap_us"] / 1000.0, fmt_op(window["next_op"]),
            fmt_op(window.get("dep_source_op"))))
    if dq["degraded"]:
        lines += ["", "## 降级", ""] + ["- %s" % item for item in dq["degraded"]]
    return "\n".join(lines) + "\n"


def esc(value):
    return html.escape("" if value is None else str(value), quote=True)


def render_html(env, css, top=50):
    dq = env["data_quality"]
    rows = []
    ranked = sorted([w for w in env["free_windows"] if w.get("next_gap_ns") is not None],
                    key=lambda w: -w["next_gap_ns"])[:top]
    for window in ranked:
        rows.append("<tr><td>%s</td><td>%s</td><td>%.1f</td><td>%.3f</td><td>%s</td><td>%s</td></tr>" % (
            esc(window["id"]), esc(window["step"]), window["end_us"],
            window["next_gap_us"] / 1000.0, esc(fmt_op(window["next_op"])),
            esc(fmt_op(window.get("dep_source_op")))))
    degraded = "".join("<li>%s</li>" % esc(item) for item in dq["degraded"]) or "<li>无</li>"
    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>Free 后序 Computing 算子</title><style>%s</style></head><body>
<div class="page on"><h1>Free 后序 Computing 算子</h1>
<div class="sect"><p class="title-line">%s</p>
<p class="sem">step 来源：%s ；窗口来源：%s ；Computing 来源：%s ；置信度：%s</p>
<p class="sem">next_op 覆盖率：%d / %d ；依赖源为 Computing：%d（%.1f%%）；unknown：%d</p></div>
<div class="sect"><h3>间隔 Top %d</h3><table>
<tr><th>id</th><th>step</th><th>free end(µs)</th><th>gap(ms)</th><th>next_op</th><th>依赖源</th></tr>
%s</table></div>
<div class="sect"><h3>降级说明</h3><ul>%s</ul></div>
</div></body></html>""" % (
        css, esc(env["summary"]), esc(dq["step_source"]), esc(dq["window_source"]),
        esc(dq["computing_source"]), esc(dq["confidence"]),
        dq["matched_windows"], dq["matched_windows"] + dq["missing_next_op"],
        dq["dependency"]["computing_wait"], dq["dependency"]["resolved_pct"],
        dq["dependency"]["unknown"], top, "".join(rows), degraded)


def load_css():
    path = Path(__file__).resolve().parents[1] / "assets" / "report.css"
    if path.exists():
        return path.read_text(encoding="utf-8")
    return "body{font-family:sans-serif;margin:20px}"


def main(argv=None):
    ap = argparse.ArgumentParser(description="查找 Free 窗口之后的第一个 Computing 算子")
    ap.add_argument("capture")
    ap.add_argument("--free-windows-json", default=None)
    ap.add_argument("--json")
    ap.add_argument("--out-html")
    ap.add_argument("--rank", type=int, default=None)
    ap.add_argument("--device", type=int, default=None)
    ap.add_argument("--stream", type=int, default=None)
    ap.add_argument("--match-tol-us", type=float, default=2.0)
    ap.add_argument("--min-free-us", type=float, default=0.0)
    ap.add_argument("--top", type=int, default=20)
    args = ap.parse_args(argv)

    try:
        env = analyse_capture(args.capture, args.free_windows_json, args.match_tol_us,
                              args.min_free_us, args.rank, args.device, args.stream)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 3

    outs = [("--json", args.json), ("--out-html", args.out_html)]
    resolved = {}
    inputs = {Path(args.capture).resolve()}
    for extra in (args.free_windows_json,):
        if extra:
            inputs.add(Path(extra).expanduser().resolve())
    if Path(args.capture).is_dir():
        inputs.update(p.resolve() for p in Path(args.capture).rglob("*") if p.is_file())
    seen = set()
    for flag, raw in outs:
        if not raw:
            continue
        path = Path(raw).expanduser()
        rp = path.resolve()
        if rp in inputs or rp in seen:
            print("ERROR: %s %s 与输入或其他输出指向同一文件，拒绝覆盖" % (flag, path), file=sys.stderr)
            return 3
        seen.add(rp)
        resolved[flag] = path
    try:
        if "--json" in resolved:
            resolved["--json"].write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")
        if "--out-html" in resolved:
            resolved["--out-html"].write_text(render_html(env, load_css(), args.top), encoding="utf-8")
    except OSError as exc:
        print("ERROR: 输出路径不可写: %s" % exc, file=sys.stderr)
        return 3
    sys.stdout.write(render_markdown(env, args.top))
    return 0


if __name__ == "__main__":
    sys.exit(main())
