#!/usr/bin/env python3
"""T5-1: Free 窗口前一个 computing 算子的统一推导。

只把 Computing 类算子（AI_CORE / AI_VECTOR_CORE / MIX_AIC / MIX_AIV / AI_CPU /
DSA_SQE）视为 prev_op；通信与拷贝算子不参与选择。选取规则（冻结）：
  end_ns <= window.start_ns（严格，窗口起点正在跑的算子不算“已完成”）
  设备级窗口跨所有 stream 取 end 最大者；单 stream 窗口只看该 stream
  优先同 step；同 step 无候选时才取上一 step 的算子并标 relation=cross_step

Free 窗口优先读 T5-0 输出（--free-windows-json）；读不到或与当前 capture 不匹配时，
按 T5-0 冻结口径本地推导（db OVERLAP_ANALYSIS → trace Overlap Analysis → 设备 busy 补集）。

用法:
  prev_op.py <capture> [--free-windows-json fw.json] [--json out.json]
             [--out-html out.html] [--rank N] [--device N] [--stream N] [--top 20]
"""

import argparse
import bisect
import csv
import html as html_mod
import json
import re
import sqlite3
import sys
from pathlib import Path

SCHEMA_VERSION = 1
SKILL_NAME = "kptools-ascend-profiling-free-prev-op"

COMPUTE_TASK_TYPES = {"AI_CORE", "AI_VECTOR_CORE", "MIX_AIC", "MIX_AIV", "AI_CPU", "DSA_SQE"}
COPY_TASK_TYPES = {"SDMA_SQE", "PCIE_DMA_SQE"}
OA_NAMES = {"Computing", "Communication", "Communication(Not Overlapped)", "Free"}
CONF_RANK = {"low": 0, "medium": 1, "high": 2}


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def norm_key(key):
    return re.sub(r"[^a-z]", "", str(key).lower())


def fnum(value):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def parse_ns(value):
    """把 µs 数值（int/float/字符串，可带小数）解析为整数纳秒。"""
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


def merge_overlaps(intervals):
    out = []
    for start, end in sorted(intervals):
        if out and start < out[-1][1]:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return [(a, b) for a, b in out]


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
    # 先在所有支持的来源中查找请求的 rank，再选择 trace 或侧车，避免先命中其他 rank 的 trace。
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


def detect_rank(output_dir):
    for root in (Path(output_dir), Path(output_dir).parent):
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
        steps.append({"id": sid, "start_ns": start_ns, "end_ns": start_ns + dur_ns,
                      "step_source": "trace_view.json:ProfilerStep"})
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
            steps.append({"id": int(sid), "start_ns": start_ns, "end_ns": end_ns,
                          "step_source": "%s:STEP_TIME" % Path(db_path).name})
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
                    sid = int(float(str(row.get("Step Id") or "").strip()))
                    start = parse_ns(row.get("Start Time(us)"))
                    dur = parse_ns(row.get("Duration(us)"))
                except (TypeError, ValueError):
                    continue
                if sid < 0 or dur < 0:
                    continue
                if sid in spans:
                    spans[sid] = [min(spans[sid][0], start), max(spans[sid][1], start + dur)]
                else:
                    spans[sid] = [start, start + dur]
    except (OSError, csv.Error):
        return []
    return [{"id": sid, "start_ns": spans[sid][0], "end_ns": spans[sid][1],
             "step_source": "kernel_details.csv:Step Id"} for sid in sorted(spans)]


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
    degradations.append("无 ProfilerStep#N / STEP_TIME / kernel_details Step Id，step 置空")
    return [], "none"


def assign_steps(ops, steps):
    if not steps:
        return
    starts = [step["start_ns"] for step in steps]
    for op in ops:
        if op.get("step") is not None:
            continue
        index = bisect.bisect_right(starts, op["start_ns"]) - 1
        if index >= 0 and op["start_ns"] < steps[index]["end_ns"]:
            op["step"] = steps[index]["id"]
            op["step_source"] = "step_range"


# --------------------------------------------------------------------------- #
# 算子提取（只取 Computing）
# --------------------------------------------------------------------------- #
def process_names(events):
    names = {}
    for event in events:
        if event.get("ph") == "M" and event.get("name") == "process_name":
            names[event.get("pid")] = str((event.get("args") or {}).get("name") or "")
    return names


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


def classify_kind(event, pname):
    name = str(event.get("name") or "").strip()
    low = name.lower()
    task_type = task_type_of(event)
    if task_type in COMPUTE_TASK_TYPES:
        return "compute"
    if task_type in COPY_TASK_TYPES or low.startswith("memcpy") or task_type.lower().startswith("memcpy"):
        return "copy"
    if low.startswith("hcom"):
        return "communication"
    if pname == "communication":
        if low.startswith("memcpy"):
            return "copy"
        if any(k in low for k in ("reduce", "allgather", "broadcast")):
            return "communication"
        return None
    return None


def int_or_none(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def ops_from_trace(events, pnames):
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
        pname = (pnames.get(pid) or "").strip().lower()
        kind = classify_kind(event, pname)
        if kind is None:
            continue
        stream = int_or_none(arg_value(event, "Physic Stream Id", "stream id", "streamId"))
        if stream is None:
            stream = int_or_none(event.get("tid"))
        ops.append({
            "name": str(event.get("name") or "").strip(),
            "task_type": task_type_of(event),
            "kind": kind,
            "start_ns": start_ns,
            "end_ns": start_ns + dur_ns,
            "stream": stream,
            "task_id": int_or_none(arg_value(event, "Task Id", "task id", "taskId")),
            "connection_id": int_or_none(arg_value(event, "connection_id", "connection id")),
            "model_id": int_or_none(arg_value(event, "Model Id", "model id")),
            "pid": pid,
            "step": None,
            "step_source": None,
            "source": "trace_view.json:Ascend Hardware" if pname == "ascend hardware" else "trace_view.json:%s" % (pname or "device"),
        })
    ops.sort(key=lambda op: op["start_ns"])
    return ops


def read_kernel_details(output_dir):
    path = Path(output_dir) / "kernel_details.csv"
    if not path.exists():
        return []
    ops = []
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
                core = str(row.get("Accelerator Core") or "").strip()
                if core not in COMPUTE_TASK_TYPES:
                    continue
                sid = int_or_none(str(row.get("Step Id") or "").strip())
                ops.append({
                    "name": str(row.get("Name") or "").strip(),
                    "op_type": str(row.get("Type") or "").strip() or None,
                    "task_type": core,
                    "kind": "compute",
                    "start_ns": start,
                    "end_ns": start + dur,
                    "stream": int_or_none(str(row.get("Stream ID") or "").strip()),
                    "task_id": int_or_none(str(row.get("Task ID") or "").strip()),
                    "connection_id": None,
                    "model_id": int_or_none(str(row.get("Model ID") or "").strip()),
                    "pid": None,
                    "step": sid if sid is not None and sid >= 0 else None,
                    "step_source": "kernel_details.csv:Step Id" if sid is not None and sid >= 0 else None,
                    "device": int_or_none(str(row.get("Device_id") or "").strip()),
                    "op_state": str(row.get("OP State") or "").strip() or None,
                    "input_shapes": str(row.get("Input Shapes") or "").strip() or None,
                    "input_data_types": str(row.get("Input Data Types") or "").strip() or None,
                    "input_formats": str(row.get("Input Formats") or "").strip() or None,
                    "output_shapes": str(row.get("Output Shapes") or "").strip() or None,
                    "output_data_types": str(row.get("Output Data Types") or "").strip() or None,
                    "output_formats": str(row.get("Output Formats") or "").strip() or None,
                    "block_num": int_or_none(str(row.get("Block Num") or "").strip()),
                    "mix_block_num": int_or_none(str(row.get("Mix Block Num") or "").strip()),
                    "hf32_eligible": str(row.get("HF32 Eligible") or "").strip() or None,
                    "source": "kernel_details.csv",
                })
    except (OSError, csv.Error):
        return []
    ops.sort(key=lambda op: op["start_ns"])
    return ops


def read_task_time(output_dir):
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
                core = str(row.get("kernel_type") or "").strip()
                if core not in COMPUTE_TASK_TYPES:
                    continue
                ops.append({
                    "name": str(row.get("kernel_name") or "").strip(),
                    "task_type": core,
                    "kind": "compute",
                    "start_ns": start,
                    "end_ns": stop,
                    "stream": int_or_none(str(row.get("stream_id") or "").strip()),
                    "task_id": int_or_none(str(row.get("task_id") or "").strip()),
                    "connection_id": None,
                    "model_id": None,
                    "pid": None,
                    "step": None,
                    "step_source": None,
                    "device": int_or_none(str(row.get("Device_id") or "").strip()),
                    "source": "task_time.csv",
                })
    except (OSError, csv.Error):
        return []
    ops.sort(key=lambda op: op["start_ns"])
    return ops


def kernel_details_index(output_dir):
    path = Path(output_dir) / "kernel_details.csv"
    if not path.exists():
        return {}, 0
    index, duplicates = {}, 0
    try:
        with open(path, encoding="utf-8-sig", errors="replace", newline="") as handle:
            for row in csv.DictReader(handle):
                try:
                    start = parse_ns(row.get("Start Time(us)"))
                except (TypeError, ValueError):
                    continue
                stream = int_or_none(str(row.get("Stream ID") or "").strip())
                key = (stream, start)
                if key in index:
                    duplicates += 1
                    continue
                index[key] = row
    except (OSError, csv.Error):
        return {}, 0
    return index, duplicates


def enrich_ops(ops, output_dir):
    index, duplicates = kernel_details_index(output_dir)
    if not index:
        return 0, 0
    enriched = 0
    for op in ops:
        row = index.get((op.get("stream"), op["start_ns"]))
        if row is None:
            continue
        enriched += 1
        if not op.get("op_type"):
            op["op_type"] = str(row.get("Type") or "").strip() or None
        if not op.get("name"):
            op["name"] = str(row.get("Name") or "").strip()
        sid = int_or_none(str(row.get("Step Id") or "").strip())
        if op.get("step") is None and sid is not None and sid >= 0:
            op["step"] = sid
            op["step_source"] = "kernel_details.csv:Step Id"
        for field, column in (("op_state", "OP State"), ("input_shapes", "Input Shapes"),
                              ("input_data_types", "Input Data Types"), ("input_formats", "Input Formats"),
                              ("output_shapes", "Output Shapes"), ("output_data_types", "Output Data Types"),
                              ("output_formats", "Output Formats"), ("hf32_eligible", "HF32 Eligible")):
            if not op.get(field):
                value = str(row.get(column) or "").strip()
                if value:
                    op[field] = value
        for field, column in (("block_num", "Block Num"), ("mix_block_num", "Mix Block Num")):
            if op.get(field) is None:
                op[field] = int_or_none(str(row.get(column) or "").strip())
    return enriched, duplicates


def task_connection_index(db_path):
    if not db_path:
        return {}
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
        rows = con.execute("SELECT streamId,taskId,startNs,connectionId FROM TASK").fetchall()
        con.close()
    except sqlite3.Error:
        return {}
    index = {}
    for stream, task_id, start_ns, connection in rows:
        stream, task_id = int_or_none(stream), int_or_none(task_id)
        start_ns, connection = int_or_none(start_ns), int_or_none(connection)
        if stream is None or task_id is None or start_ns is None or connection is None:
            continue
        index[(stream, task_id, start_ns)] = connection
    return index


def enrich_connection_ids(ops, db_path):
    """用 db TASK 的 (streamId, taskId, startNs) 补 connection_id；只补缺，不覆盖 trace。"""
    index = task_connection_index(db_path)
    if not index:
        return 0
    enriched = 0
    for op in ops:
        if op.get("connection_id") is not None:
            continue
        connection = index.get((op.get("stream"), op.get("task_id"), op.get("start_ns")))
        if connection is not None:
            op["connection_id"] = connection
            enriched += 1
    return enriched


def build_ops(events, pnames, output_dir, degradations, messages):
    trace_ops = ops_from_trace(events, pnames)
    kd_ops = read_kernel_details(output_dir)
    tt_ops = read_task_time(output_dir)
    compute_ops = [op for op in trace_ops if op["kind"] == "compute"]
    if compute_ops:
        enriched, duplicates = enrich_ops(compute_ops, output_dir)
        if enriched:
            messages.append("shape/op_type 由 kernel_details.csv 富化 %d/%d 个算子" % (enriched, len(compute_ops)))
        if duplicates:
            messages.append("kernel_details.csv 有 %d 行 (Stream ID,Start Time) 重复，富化取首行" % duplicates)
        return compute_ops, "trace_view.json:Ascend Hardware", "kernel_details.csv" if enriched else None
    if kd_ops:
        messages.append("trace 无可用设备事件，算子改用 kernel_details.csv")
        return kd_ops, "kernel_details.csv", "kernel_details.csv"
    if tt_ops:
        messages.append("trace/kernel_details 无可用 Computing 算子，改用 task_time.csv")
        return tt_ops, "task_time.csv", None
    return [], "none", None


# --------------------------------------------------------------------------- #
# Free 窗口（可选消费 T5-0，读不到时本地推导）
#
# 以下窗口推导函数复制自 kptools-ascend-profiling-free-windows/scripts/free_windows.py
# （T5-0），保持冻结口径一致；按计划 7.1.1“复制并注明来源”，不 import 未合入 skill。
# --------------------------------------------------------------------------- #
def free_from_db(db_path, device, degradations):
    if not db_path:
        return [], None
    rows = []
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
        type_ids = {int(i) for i, name in con.execute(
            "SELECT id,name FROM ENUM_OVERLAP_ANALYSIS_TYPE") if str(name).upper() == "FREE"}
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
    except sqlite3.Error:
        return [], None
    if not rows:
        return [], None
    if device is not None:
        rows = [row for row in rows if row[2] in (None, int(device))]
    elif len({row[2] for row in rows}) > 1:
        dominant = max({row[2] for row in rows}, key=lambda d: sum(1 for r in rows if r[2] == d))
        rows = [row for row in rows if row[2] == dominant]
        degradations.append("db OVERLAP_ANALYSIS 含多个 deviceId，取窗口最多的 device=%s" % dominant)
    return sorted((a, b) for a, b, _ in rows), "%s:OVERLAP_ANALYSIS(FREE)" % Path(db_path).name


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


def free_from_trace_oa(events, pnames):
    pids = overlap_pids(events, pnames)
    if not pids:
        return []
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
    return sorted(intervals)


def busy_from_csv(output_dir, stream):
    busy_types = COMPUTE_TASK_TYPES | COPY_TASK_TYPES | {"COMMUNICATION"}
    intervals = []
    for path, start_col, end_col, type_col, stream_col, end_is_duration in (
            (Path(output_dir) / "kernel_details.csv", "Start Time(us)", "Duration(us)",
             "Accelerator Core", "Stream ID", True),
            (Path(output_dir) / "task_time.csv", "task_start(us)", "task_stop(us)",
             "kernel_type", "stream_id", False)):
        if not path.exists():
            continue
        try:
            with open(path, encoding="utf-8-sig", errors="replace", newline="") as handle:
                for row in csv.DictReader(handle):
                    if str(row.get(type_col) or "").strip() not in busy_types:
                        continue
                    op_stream = int_or_none(str(row.get(stream_col) or "").strip())
                    if stream is not None and op_stream != stream:
                        continue
                    try:
                        start = parse_ns(row.get(start_col))
                        end = start + parse_ns(row.get(end_col)) if end_is_duration else parse_ns(row.get(end_col))
                    except (TypeError, ValueError):
                        continue
                    if end > start:
                        intervals.append((start, end))
        except (OSError, csv.Error):
            continue
    return intervals


def busy_intervals(events, pnames, output_dir, stream):
    ops = ops_from_trace(events, pnames)
    if ops:
        if stream is not None:
            ops = [op for op in ops if op["stream"] == stream]
        return [(op["start_ns"], op["end_ns"]) for op in ops]
    return busy_from_csv(output_dir, stream)


def derive_windows(events, pnames, output_dir, db_path, steps, device, stream, degradations, messages):
    busy = busy_intervals(events, pnames, output_dir, stream)
    intervals, source = ([], None) if stream is not None else free_from_db(db_path, device, degradations)
    if not intervals and stream is None:
        intervals = free_from_trace_oa(events, pnames)
        if intervals:
            source = "trace_view.json:OverlapAnalysis(FREE)"
    if not intervals and busy:
        # 有 step 锚点时按完整 step 区间求补，避免只对首个到末个 busy 之间求补而丢掉两端空闲。
        if steps:
            start = min(step["start_ns"] for step in steps)
            end = max(step["end_ns"] for step in steps)
        else:
            start, end = min(a for a, _ in busy), max(b for _, b in busy)
        intervals = complement(busy, start, end)
        source = "device_busy_complement"
        messages.append("Free 窗口由设备 busy 补集推导")
    if not intervals:
        degradations.append("无 Free 窗口侧车且无设备任务，无法推导窗口")
        return [], None
    step_map = {step["id"]: step for step in steps}
    first_busy = {}
    for step in steps:
        starts = [a for a, _ in busy
                  if step["start_ns"] <= a < step["end_ns"]]
        first_busy[step["id"]] = min(starts) if starts else step["end_ns"]
    segments = []
    for start, end in intervals:
        if not steps:
            segments.append((start, end, None))
            continue
        for step in steps:
            a, b = max(start, step["start_ns"]), min(end, step["end_ns"])
            if b > a:
                segments.append((a, b, step["id"]))
        if not any(step["start_ns"] < end and step["end_ns"] > start for step in steps):
            segments.append((start, end, None))
    groups = {}
    for start, end, sid in segments:
        groups.setdefault(sid, []).append((start, end))
    windows = []
    for sid in sorted(groups, key=lambda x: (x is None, -1 if x is None else x)):
        for start, end in merge_overlaps(groups[sid]):
            is_preparing = False
            if sid is not None and sid in step_map:
                step = step_map[sid]
                if (abs(start - step["start_ns"]) <= 1000
                        and end <= first_busy.get(sid, step["end_ns"]) + 1000):
                    is_preparing = True
            windows.append({
                "id": None,
                "step": sid,
                "start_us": ns_to_us(start), "end_us": ns_to_us(end),
                "duration_us": ns_to_us(end - start),
                "start_ns": start, "end_ns": end, "duration_ns": end - start,
                "stream": None if stream is None else stream,
                "device": device,
                "device_wide": stream is None,
                "is_preparing": is_preparing,
                "prev_op": None, "next_op": None, "free_class": None, "cause": None,
                "evidence": [source],
                "confidence": "medium" if "complement" in (source or "") else "high",
            })
    windows.sort(key=lambda w: (w["start_ns"], w["end_ns"]))
    width = max(4, len(str(len(windows))))
    for index, window in enumerate(windows, 1):
        window["id"] = "free-%0*d" % (width, index)
    return windows, source


def json_matches(json_inputs, output_dir, trace_path):
    if not isinstance(json_inputs, dict):
        return True
    def same(left, right):
        try:
            return Path(left).expanduser().resolve() == Path(right).expanduser().resolve()
        except (OSError, TypeError, ValueError):
            return False
    trace = json_inputs.get("trace")
    if trace and same(trace, trace_path):
        return True
    capture = json_inputs.get("capture")
    if capture and same(capture, output_dir):
        return True
    # 同时缺 inputs.trace 与 inputs.capture 时无法核实来源，不能直接接受窗口。
    return False


def load_free_windows(path, output_dir, trace_path, degradations):
    try:
        payload = read_json(path)
    except (OSError, ValueError) as exc:
        degradations.append("读取 --free-windows-json 失败（%s），改为本地推导" % exc)
        return None, None, None
    windows = payload.get("free_windows") if isinstance(payload, dict) else None
    if not isinstance(windows, list):
        degradations.append("--free-windows-json 无 free_windows，改为本地推导")
        return None, None, None
    if not json_matches(payload.get("inputs") or {}, output_dir, trace_path):
        degradations.append("--free-windows-json 与当前 capture 不匹配，忽略并本地推导")
        return None, None, None
    steps = []
    for step in payload.get("steps") or []:
        try:
            steps.append({"id": int(step["id"]), "start_ns": int(step["start_ns"]),
                          "end_ns": int(step["end_ns"]),
                          "step_source": str(step.get("source") or "free_windows.json:steps")})
        except (TypeError, ValueError, KeyError):
            continue
    steps.sort(key=lambda s: s["start_ns"])
    valid = []
    for index, window in enumerate(windows, 1):
        if not isinstance(window, dict):
            degradations.append("--free-windows-json 含非对象窗口条目，已跳过")
            continue
        try:
            if "start_ns" not in window:
                window["start_ns"] = parse_ns(window.get("start_us"))
            if "end_ns" not in window:
                window["end_ns"] = parse_ns(window.get("end_us"))
            window["start_ns"], window["end_ns"] = int(window["start_ns"]), int(window["end_ns"])
        except (TypeError, ValueError):
            degradations.append("--free-windows-json 窗口缺少有效 start/end，已跳过")
            continue
        window.setdefault("id", "free-%04d" % index)
        window.setdefault("start_us", ns_to_us(window["start_ns"]))
        window.setdefault("end_us", ns_to_us(window["end_ns"]))
        window.setdefault("duration_ns", window["end_ns"] - window["start_ns"])
        window.setdefault("duration_us", ns_to_us(window["duration_ns"]))
        window.setdefault("prev_op", None)
        window.setdefault("next_op", None)
        window.setdefault("free_class", None)
        window.setdefault("cause", None)
        window.setdefault("stream", None)
        window.setdefault("device_wide", window.get("stream") is None)
        window.setdefault("confidence", "high")
        valid.append(window)
    data_quality = payload.get("data_quality")
    if not isinstance(data_quality, dict):
        data_quality = {}
    source = str(data_quality.get("window_source") or "free_windows.json")
    return valid, steps, source


# --------------------------------------------------------------------------- #
# prev_op 选择
# --------------------------------------------------------------------------- #
class OpIndex(object):
    def __init__(self, ops):
        self.ops = ops
        self.cache = {}

    def latest(self, step, stream, start_ns, device=None):
        key = (step, stream, device)
        if key not in self.cache:
            subset = [op for op in self.ops
                      if (step is None or op.get("step") == step)
                      and (stream is None or op.get("stream") == stream)
                      and (device is None or op.get("device") is None
                           or op.get("device") == device)]
            subset.sort(key=lambda op: (
                op["end_ns"], op["start_ns"],
                -(op["stream"] if op.get("stream") is not None else -1),
                -(op["task_id"] if op.get("task_id") is not None else -1),
            ))
            self.cache[key] = ([op["end_ns"] for op in subset], subset)
        ends, subset = self.cache[key]
        index = bisect.bisect_right(ends, start_ns)
        return subset[index - 1] if index else None

    def any(self, step, stream, device=None):
        self.latest(step, stream, -1, device)
        return bool(self.cache[(step, stream, device)][1])


def prev_confidence(relation, op, op_source):
    confidence = "high"
    if op_source.startswith("kernel_details") or op_source.startswith("task_time"):
        confidence = "medium"
    if op.get("step_source") == "step_range":
        confidence = "medium"
    if relation == "cross_step":
        confidence = "medium"
    if relation == "unknown_step":
        confidence = "low"
    return confidence


def op_payload(op, window, op_source):
    payload = {
        "name": op.get("name"),
        "op_type": op.get("op_type"),
        "task_type": op.get("task_type"),
        "kind": "compute",
        "stream": op.get("stream"),
        "device": op.get("device") if op.get("device") is not None else window.get("device"),
        "step": op.get("step"),
        "step_source": op.get("step_source"),
        "start_ns": op["start_ns"], "end_ns": op["end_ns"],
        "duration_ns": op["end_ns"] - op["start_ns"],
        "start_us": ns_to_us(op["start_ns"]), "end_us": ns_to_us(op["end_ns"]),
        "duration_us": ns_to_us(op["end_ns"] - op["start_ns"]),
        "task_id": op.get("task_id"),
        "connection_id": op.get("connection_id"),
        "model_id": op.get("model_id"),
        "source": op.get("source") or op_source,
    }
    for field in ("op_state", "input_shapes", "input_data_types", "input_formats",
                  "output_shapes", "output_data_types", "output_formats",
                  "block_num", "mix_block_num", "hf32_eligible"):
        if op.get(field) is not None:
            payload[field] = op[field]
    evidence = ["%s:Task Id=%s @ %sus" % (payload["source"], op.get("task_id"), us_str(op["start_ns"]))]
    if op.get("step_source") == "kernel_details.csv:Step Id":
        evidence.append("kernel_details.csv:Task ID=%s Step Id=%s" % (op.get("task_id"), op.get("step")))
    payload["evidence"] = evidence
    return payload


def resolve_prev(window, index, op_source, multi_device=False, mark_ambiguous=None):
    start = int(window["start_ns"])
    step = window.get("step")
    stream = None if window.get("device_wide", True) else int_or_none(window.get("stream"))
    device = int_or_none(window.get("device"))
    if device is None and multi_device and mark_ambiguous is not None:
        mark_ambiguous("多设备来源，窗口未标注 device，前序算子归属无法确认")
    op = None
    relation = None
    if step is not None:
        op = index.latest(step, stream, start, device)
        if op is not None:
            relation = "same_step"
    if op is None:
        op = index.latest(None, stream, start, device)
        if op is not None:
            if step is None or op.get("step") is None:
                relation = "unknown_step"
            elif op.get("step") == step:
                relation = "same_step"
            else:
                relation = "cross_step"
    if op is None:
        if not index.any(None, None, device):
            reason = "no_compute_op"
        elif stream is not None and not index.any(None, stream, device):
            reason = "no_compute_on_stream"
        else:
            reason = "no_completed_compute_op"
        return None, None, None, reason
    gap = start - op["end_ns"]
    if multi_device and op.get("device") is None and mark_ambiguous is not None:
        mark_ambiguous("前序算子来源未标注 device，多设备场景下归属无法确认")
    return op_payload(op, window, op_source), gap, relation, None


# --------------------------------------------------------------------------- #
# 输出
# --------------------------------------------------------------------------- #
def build_envelope(capture, output_dir, trace_path, free_json, steps, step_source,
                   windows, window_source, windows_from, ops, op_source, shape_source,
                   degradations, notes, messages, rank, device, stream):
    index = OpIndex(ops)
    devices = {op.get("device") for op in ops if op.get("device") is not None}
    multi_device = len(devices) > 1
    ambiguous = set()

    def mark_ambiguous(message):
        if message not in ambiguous:
            ambiguous.add(message)
            degradations.append(message)

    counters = {"windows": len(windows), "prev_found": 0, "same_step": 0,
                "cross_step": 0, "unknown_step": 0, "no_prev": 0,
                "shape_enriched": 0, "shape_missing": 0}
    for window in windows:
        prev, gap, relation, reason = resolve_prev(window, index, op_source,
                                                   multi_device, mark_ambiguous)
        if prev is None:
            window["prev_op"] = None
            window["prev_gap_ns"] = None
            window["prev_gap_us"] = None
            window["prev_relation"] = None
            window["prev_confidence"] = "low"
            window["prev_reason"] = reason
            counters["no_prev"] += 1
            continue
        window["prev_op"] = prev
        window["prev_gap_ns"] = gap
        window["prev_gap_us"] = ns_to_us(gap)
        window["prev_relation"] = relation
        window["prev_confidence"] = prev_confidence(relation, prev, op_source)
        window["prev_reason"] = None
        counters["prev_found"] += 1
        counters[relation] = counters.get(relation, 0) + 1
        if "input_shapes" in prev or "output_shapes" in prev:
            counters["shape_enriched"] += 1
        else:
            counters["shape_missing"] += 1
    confidence = "high"
    if not windows or not ops or counters["prev_found"] == 0:
        confidence = "low"
    elif op_source.startswith("task_time") or not steps:
        confidence = "low"
    elif not op_source.startswith("trace"):
        confidence = "medium"
    elif counters["cross_step"] * 2 > counters["prev_found"]:
        confidence = "medium"
    elif windows_from != "t5_0_json" and window_source == "device_busy_complement":
        confidence = "medium"
    if windows and counters["no_prev"] * 2 > counters["windows"]:
        confidence = "medium" if CONF_RANK.get(confidence, 0) > CONF_RANK["medium"] else confidence
    if any("不匹配" in item or "解析失败" in item for item in degradations):
        confidence = "medium" if CONF_RANK.get(confidence, 0) > CONF_RANK["medium"] else confidence
    findings = []
    if not windows:
        findings.append({"severity": "high", "metric": "free_windows", "rule": "no_window",
                         "recommendation": "提供 T5-0 JSON 或含 Overlap Analysis/设备任务的 capture",
                         "evidence": window_source or ""})
    elif not ops:
        findings.append({"severity": "high", "metric": "compute_ops", "rule": "no_compute_op",
                         "recommendation": "capture 无 Computing 算子（trace/kernel_details/task_time），无法定位 prev_op",
                         "evidence": op_source})
    else:
        if counters["no_prev"]:
            ratio = counters["no_prev"] / float(counters["windows"])
            findings.append({"severity": "medium" if ratio >= 0.5 else "low",
                             "metric": "prev_coverage", "rule": "missing_prev_ratio",
                             "recommendation": "%d/%d 个窗口无前序 Computing 算子（首窗口或起点前无已完成算子）"
                                               % (counters["no_prev"], counters["windows"]),
                             "evidence": op_source})
        if counters["cross_step"]:
            findings.append({"severity": "low", "metric": "cross_step_prev", "rule": "previous_step",
                             "recommendation": "%d 个窗口的前序算子在上一 step，已用 relation 标记"
                                               % counters["cross_step"], "evidence": "prev_relation"})
        if counters["shape_missing"]:
            findings.append({"severity": "low", "metric": "shape_missing", "rule": "no_kernel_details_shape",
                             "recommendation": "%d 个 prev_op 无 shape（kernel_details 未覆盖）"
                                               % counters["shape_missing"], "evidence": shape_source or "none"})
        gaps = [w["prev_gap_ns"] for w in windows if w.get("prev_gap_ns") is not None]
        if gaps:
            largest = max((w for w in windows if w.get("prev_gap_ns") is not None),
                          key=lambda w: w["prev_gap_ns"])
            findings.append({"severity": "low", "metric": "largest_prev_gap", "rule": "max_gap",
                             "recommendation": "最长“算子结束→Free 起点”gap %.3fms（%s @ step %s）"
                                               % (largest["prev_gap_ns"] / 1e6, largest["id"], largest.get("step")),
                             "evidence": largest["prev_op"]["evidence"][0] if largest.get("prev_op") else ""})
    if windows:
        gaps = [w["prev_gap_ns"] for w in windows if w.get("prev_gap_ns") is not None]
        median = sorted(gaps)[len(gaps) // 2] / 1000.0 if gaps else 0.0
        summary = ("共 %d 个 Free 窗口，%d 个找到前序 Computing 算子（同 step %d / 跨 step %d / step 未知 %d），"
                   "%d 个无前序；gap 中位数 %.3fus，最长 %.3fms；算子来源 %s")
        summary %= (counters["windows"], counters["prev_found"], counters["same_step"],
                    counters["cross_step"], counters["unknown_step"], counters["no_prev"],
                    median, (max(gaps) / 1e6 if gaps else 0.0), op_source)
    else:
        summary = "未得到 Free 窗口：%s" % (degradations[-1] if degradations else "无可用数据")
    return {
        "skill": SKILL_NAME,
        "schema_version": SCHEMA_VERSION,
        "inputs": {
            "capture": str(output_dir),
            "trace": str(trace_path),
            "free_windows_json": str(free_json) if free_json else None,
            "rank": rank,
            "device": device,
            "stream": stream,
            "device_wide": stream is None,
        },
        "steps": [{"id": s["id"], "start_us": ns_to_us(s["start_ns"]), "end_us": ns_to_us(s["end_ns"]),
                   "start_ns": s["start_ns"], "end_ns": s["end_ns"],
                   "source": s.get("step_source") or step_source} for s in steps],
        "free_windows": windows,
        "findings": findings,
        "summary": summary,
        "data_quality": {
            "sidecars": notes,
            "messages": messages,
            "degraded": degradations,
            "confidence": confidence,
            "window_source": window_source,
            "windows_from": windows_from,
            "step_source": step_source,
            "op_source": op_source,
            "shape_source": shape_source,
            "strict_end_le_start": True,
            "compute_task_types": sorted(COMPUTE_TASK_TYPES),
            "counters": counters,
        },
    }


def md_cell(value):
    return str("" if value is None else value).replace("|", "\\|").replace("\n", " ")


def render_markdown(env, top=20):
    lines = ["# Free 窗口前序 Computing 算子", "", env["summary"], "", "| 指标 | 值 |", "|---|---|"]
    dq = env["data_quality"]
    lines.append("| 窗口来源 | %s（%s） |" % (dq["window_source"], dq["windows_from"]))
    lines.append("| 算子来源 | %s |" % dq["op_source"])
    lines.append("| step 来源 | %s |" % dq["step_source"])
    lines.append("| 置信度 | %s |" % dq["confidence"])
    counters = dq["counters"]
    lines.append("| 前序命中 | %d / %d（同 step %d，跨 step %d，未知 %d） |" % (
        counters["prev_found"], counters["windows"], counters["same_step"],
        counters["cross_step"], counters["unknown_step"]))
    lines.append("| 无前序 | %d |" % counters["no_prev"])
    lines += ["", "## 窗口 Top %d（按 gap 降序）" % top, "",
              "| id | step | start(µs) | prev 算子 | type | stream | 耗时(µs) | gap(µs) | relation |",
              "|---|---|---|---|---|---|---|---|---|"]
    ranked = [w for w in env["free_windows"] if w.get("prev_gap_ns") is not None]
    ranked.sort(key=lambda w: -w["prev_gap_ns"])
    for window in ranked[:top]:
        prev = window["prev_op"]
        lines.append("| %s | %s | %.1f | %s | %s | %s | %.1f | %.3f | %s |" % (
            md_cell(window["id"]), md_cell(window.get("step")), window["start_us"],
            md_cell(prev.get("name")), md_cell(prev.get("task_type")), md_cell(prev.get("stream")),
            prev.get("duration_us"), window["prev_gap_us"], md_cell(window.get("prev_relation"))))
    missing = [w for w in env["free_windows"] if w.get("prev_op") is None]
    if missing:
        lines += ["", "## 无前序窗口（前 %d）" % top, "",
                  "| id | step | start(µs) | reason |", "|---|---|---|---|"]
        for window in missing[:top]:
            lines.append("| %s | %s | %.1f | %s |" % (
                md_cell(window["id"]), md_cell(window.get("step")), window["start_us"],
                md_cell(window.get("prev_reason"))))
    if dq["degraded"]:
        lines += ["", "## 降级", ""] + ["- %s" % item for item in dq["degraded"]]
    return "\n".join(lines) + "\n"


def render_html(env, css, top=50):
    rows = []
    ranked = [w for w in env["free_windows"] if w.get("prev_gap_ns") is not None]
    ranked.sort(key=lambda w: -w["prev_gap_ns"])
    for window in ranked[:top]:
        prev = window["prev_op"]
        rows.append("<tr><td>%s</td><td>%s</td><td>%.1f</td><td>%s</td><td>%s</td><td>%s</td>"
                    "<td>%.1f</td><td>%.3f</td><td>%s</td></tr>" % (
                        html_mod.escape(window["id"]), window.get("step"), window["start_us"],
                        html_mod.escape(str(prev.get("name"))), html_mod.escape(str(prev.get("task_type"))),
                        prev.get("stream"), prev.get("duration_us"), window["prev_gap_us"],
                        window.get("prev_relation")))
    steps = env["steps"]
    if steps:
        base = min(s["start_us"] for s in steps)
        total = (max(s["end_us"] for s in steps) - base) or 1.0
    elif env["free_windows"]:
        base = min(w["start_us"] for w in env["free_windows"])
        total = (max(w["end_us"] for w in env["free_windows"]) - base) or 1.0
    else:
        base, total = 0.0, 1.0
    segs = []
    for window in env["free_windows"]:
        left = (window["start_us"] - base) / total * 100.0
        width = max(0.05, window["duration_us"] / total * 100.0)
        prev = window.get("prev_op")
        title = "%s step=%s prev=%s gap=%.3fus" % (
            window["id"], window.get("step"),
            (prev or {}).get("name") or window.get("prev_reason"), window.get("prev_gap_us") or 0.0)
        segs.append('<div class="fseg" style="left:%.4f%%;width:%.4f%%;background:%s" title="%s"></div>' % (
            left, width, "#4A78A0" if prev else "#B08A6A", html_mod.escape(title)))
    degraded = "".join("<li>%s</li>" % html_mod.escape(item)
                       for item in env["data_quality"]["degraded"]) or "<li>无</li>"
    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>Free 前序 Computing 算子</title><style>%s</style></head><body>
<div class="page on"><h1>Free 前序 Computing 算子</h1>
<div class="sect"><p class="title-line">%s</p>
<p class="sem">窗口来源：%s（%s）；算子来源：%s；置信度：%s</p>
<div class="flame" style="height:26px;position:relative">%s</div>
<p class="sem">蓝色窗口=找到前序算子，棕色=无前序；悬停看 gap。</p></div>
<div class="sect"><h3>窗口 Top %d（按 gap 降序）</h3><table>
<tr><th>id</th><th>step</th><th>start(µs)</th><th>prev</th><th>type</th><th>stream</th>
<th>dur(µs)</th><th>gap(µs)</th><th>relation</th></tr>
%s</table></div>
<div class="sect"><h3>降级说明</h3><ul>%s</ul></div>
</div></body></html>""" % (css, html_mod.escape(env["summary"]),
                          html_mod.escape(str(env["data_quality"]["window_source"])),
                          env["data_quality"]["windows_from"],
                          html_mod.escape(str(env["data_quality"]["op_source"])),
                          env["data_quality"]["confidence"], "".join(segs), top, "".join(rows), degraded)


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


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def analyse_capture(path, free_windows_json=None, rank=None, device=None, stream=None):
    notes, messages, degradations = [], [], []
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
        if rank is not None and not db_path.stem.endswith("_%s" % rank):
            degradations.append("未找到 rank=%s 的 db，回退使用 %s" % (rank, db_path.name))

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
        degradations.append("缺少 trace_view.json，仅尝试侧车")

    pnames = process_names(events)
    steps, step_source = resolve_steps(events, output_dir, db_path, degradations)
    ops, op_source, shape_source = build_ops(events, pnames, output_dir, degradations, messages)
    enriched_connections = enrich_connection_ids(ops, db_path)
    if enriched_connections:
        messages.append("connection_id 由 db TASK 补全 %d 个算子" % enriched_connections)
    assign_steps(ops, steps)
    if not ops:
        degradations.append("未找到 Computing 算子（trace/kernel_details/task_time）")

    windows = None
    window_source = None
    windows_from = None
    if free_windows_json:
        windows, json_steps, window_source = load_free_windows(
            free_windows_json, output_dir, trace_path, degradations)
        if windows is not None:
            windows_from = "t5_0_json"
            notes.append(Path(free_windows_json).name)
            if json_steps:
                steps = json_steps
                step_source = str(json_steps[0].get("step_source") or "free_windows.json:steps")
                for op in ops:
                    if op.get("step_source") == "step_range":
                        op["step"], op["step_source"] = None, None
                assign_steps(ops, steps)
    if windows is None:
        windows, window_source = derive_windows(
            events, pnames, output_dir, db_path, steps, device, stream, degradations, messages)
        windows_from = "self_derived"
        if not windows:
            windows = []

    env = build_envelope(str(path), output_dir, trace_path, free_windows_json, steps, step_source,
                         windows, window_source, windows_from, ops, op_source, shape_source,
                         degradations, notes, messages, rank, device, stream)
    env["data_quality"]["ops_indexed"] = len(ops)
    env["inputs"]["detected_rank"] = detected_rank
    return env


def main(argv=None):
    parser = argparse.ArgumentParser(description="推导 Free 窗口前一个 Computing 算子")
    parser.add_argument("capture")
    parser.add_argument("--free-windows-json")
    parser.add_argument("--json")
    parser.add_argument("--out-html")
    parser.add_argument("--rank", type=int, default=None)
    parser.add_argument("--device", type=int, default=None)
    parser.add_argument("--stream", type=int, default=None)
    parser.add_argument("--top", type=int, default=20)
    args = parser.parse_args(argv)

    try:
        env = analyse_capture(args.capture, args.free_windows_json, args.rank, args.device, args.stream)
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
