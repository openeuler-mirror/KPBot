#!/usr/bin/env python3
"""T5-0：Ascend/torch_npu profiling 的 Free 窗口统一推导。

按计划 7.2 冻结口径，从单份 capture 产出可复用的 Free 窗口列表（JSON），
供 T5-1~T5-16 作为可选加速输入；也可独立用于查看设备空闲区间。

Free 窗口来源优先级（均标注 source）：
  1. ascend_pytorch_profiler_*.db:OVERLAP_ANALYSIS(type=FREE)
  2. trace_view.json 的 Overlap Analysis 轨道（name=Free）
  3. 设备工作区间并集取补集（trace 设备任务 / task_time.csv）
  4. 都不可用 → 输出空窗口 + 明确降级原因（不静默失败）

step 来源优先级：
  1. trace_view.json 的 ProfilerStep#N
  2. ascend_pytorch_profiler_*.db:STEP_TIME
  3. kernel_details.csv 的 Step Id + Start Time/Duration
  4. 无时间锚点 → 整 trace 单 scope，step=null、低置信度

用法:
  free_windows.py <capture> [--json out.json] [--out-html out.html]
                  [--min-free-us 0] [--merge-epsilon-us 0]
                  [--rank N] [--stream N] [--tol-pct 15] [--top 20]
"""

import argparse
import csv
import html
import json
import re
import sqlite3
import sys
from pathlib import Path

SCHEMA_VERSION = 1
SKILL_NAME = "kptools-ascend-profiling-free-windows"

AI_TASK_TYPES = {"AI_CORE", "AI_VECTOR_CORE", "MIX_AIC", "MIX_AIV", "AI_CPU", "DSA_SQE"}
COPY_TASK_TYPES = {"SDMA_SQE", "PCIE_DMA_SQE"}
OA_NAMES = {"Computing", "Communication", "Communication(Not Overlapped)", "Free"}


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
    """把 µs 数值（int/float/字符串，可带小数）解析为整数纳秒，避免大时间戳浮点丢精度。"""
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


def merge_intervals(intervals, epsilon):
    """默认只合并严格重叠的区间；epsilon>0 时才合并相邻区间。

    下游需要覆盖每一个 Free 区间，默认不做任何间隔合并。
    """
    out = []
    for start, end in sorted(intervals):
        if out and (start < out[-1][1] or (epsilon > 0 and start - out[-1][1] <= epsilon)):
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return [(a, b) for a, b in out]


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


# --------------------------------------------------------------------------- #
# step 来源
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


def steps_from_db(db_path):
    if not db_path:
        return []
    steps = []
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
        rows = con.execute("SELECT id,startNs,endNs FROM STEP_TIME ORDER BY id").fetchall()
        con.close()
    except sqlite3.Error:
        return []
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


def normalize_steps(steps, degradations):
    """step 区间互斥化：按起点排序后，把重叠 step 的终点裁剪到下一 step 起点。

    kernel_details.csv/ProfilerStep 聚合出的 step 区间可能跨步重叠（末尾 kernel
    延伸到下一 step），直接使用会让同一时间片被累计进多个 step 的窗口；
    裁剪后窗口互斥、Free 总量不虚高。
    """
    if not steps:
        return steps
    ordered = sorted(steps, key=lambda s: (s["start_ns"], s["end_ns"]))
    clipped = 0
    for index, step in enumerate(ordered[:-1]):
        nxt = ordered[index + 1]
        if step["end_ns"] > nxt["start_ns"]:
            step["end_ns"] = nxt["start_ns"]
            clipped += 1
    kept = [step for step in ordered if step["end_ns"] > step["start_ns"]]
    if clipped:
        degradations.append("step 区间重叠 %d 处，已按起点顺序裁剪为互斥区间" % clipped)
    return kept


def resolve_steps(events, output_dir, db_path, degradations):
    steps = steps_from_trace(events)
    if steps:
        return normalize_steps(steps, degradations), "trace_view.json:ProfilerStep"
    steps = steps_from_db(db_path)
    if steps:
        return normalize_steps(steps, degradations), "%s:STEP_TIME" % Path(db_path).name
    steps = steps_from_kernel_details(output_dir)
    if steps:
        return normalize_steps(steps, degradations), "kernel_details.csv:Step Id"
    degradations.append("无 ProfilerStep#N / STEP_TIME / kernel_details Step Id，按整 trace 单 scope 处理（step=null）")
    return [], "none"


# --------------------------------------------------------------------------- #
# 设备算子与 Free 来源
# --------------------------------------------------------------------------- #
def process_names(events):
    names = {}
    for event in events:
        if event.get("ph") == "M" and event.get("name") == "process_name":
            names[event.get("pid")] = str((event.get("args") or {}).get("name") or "")
    return names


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
    if low.startswith("hcom") or "reduce" in low:
        return "communication"
    if pname == "communication":
        if low.startswith("memcpy"):
            return "memcpy"
        # 冻结口径：Communication 轨的通信任务默认计入设备忙碌；仅豁免控制/通知类任务。
        if low.startswith(("event_", "notify_", "nop", "mem_", "profiling_")):
            return None
        return "communication"
    return None


def extract_ops(events, pnames):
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
        stream = arg_value(event, "Physic Stream Id", "stream id", "streamId")
        try:
            stream = int(stream) if stream is not None else event.get("tid")
        except (TypeError, ValueError):
            stream = event.get("tid")
        ops.append({
            "start_ns": start_ns,
            "end_ns": start_ns + dur_ns,
            "name": str(event.get("name") or "").strip(),
            "kind": kind,
            "stream": stream,
            "pid": pid,
        })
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
                ops.append({
                    "start_ns": start,
                    "end_ns": stop,
                    "name": name,
                    "kind": kind,
                    "stream": int(stream) if stream is not None else None,
                    "pid": None,
                })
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
        type_ids = {int(i) for i, n in con.execute(
            "SELECT id,name FROM ENUM_OVERLAP_ANALYSIS_TYPE"
        ) if str(n).upper() == "FREE"}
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
        dominant = max({row[2] for row in rows}, key=lambda d: sum(1 for r in rows if r[2] == d))
        rows = [row for row in rows if row[2] == dominant]
        degradations.append("db OVERLAP_ANALYSIS 含多个 deviceId，取窗口最多的 device=%s" % dominant)
    intervals = sorted((a, b) for a, b, _ in rows)
    return intervals, "%s:OVERLAP_ANALYSIS(FREE)" % Path(db_path).name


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
    intervals.sort()
    return intervals


def resolve_free(events, pnames, output_dir, db_path, device, stream, degradations, notes):
    ops = extract_ops(events, pnames)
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


# --------------------------------------------------------------------------- #
# 窗口构造
# --------------------------------------------------------------------------- #
def assign_and_clip(intervals, steps):
    if not steps:
        return [(a, b, None) for a, b in intervals]
    out = []
    for start, end in intervals:
        segments = []
        covered = []
        for step in steps:
            a = max(start, step["start_ns"])
            b = min(end, step["end_ns"])
            if b > a:
                segments.append((a, b, step["id"]))
                covered.append((a, b))
        out.extend(segments)
        # 跨 step 边界的残段（step 区间之外）不能静默丢弃；保留为 step=null 的窗口。
        leftovers = complement(covered, start, end) if covered else [(start, end)]
        out.extend((a, b, None) for a, b in leftovers)
    out.sort(key=lambda item: (item[0], item[1]))
    return out


def first_busy_by_step(steps, ops):
    """每 step 首个计算/通信任务起点，用于识别 step 前的 Preparing。

    Overlap Analysis 的 Free 不把 memcpy 计为忙碌，因此准备段判定不能用 memcpy。
    """
    out = {}
    for step in steps:
        starts = [op["start_ns"] for op in ops
                  if op["kind"] in ("compute", "communication")
                  and op["end_ns"] > step["start_ns"] and op["start_ns"] < step["end_ns"]]
        if starts:
            out[step["id"]] = min(starts)
    return out


def make_windows(segments, min_free_us, merge_epsilon_ns, window_source,
                 device, device_wide, stream, steps, ops):
    first_busy = first_busy_by_step(steps, ops)
    groups = {}
    for start, end, sid in segments:
        groups.setdefault(sid, []).append((start, end))
    kept, dropped = [], 0
    dropped_total = 0
    preparing = {}
    raw_per_step = {}
    min_free_ns = int(round(min_free_us * 1000.0))
    for sid in sorted(groups, key=lambda x: (x is None, -1 if x is None else x)):
        for start, end in merge_intervals(groups[sid], merge_epsilon_ns):
            duration = end - start
            raw_per_step[sid] = raw_per_step.get(sid, 0) + duration
            # step 起点到首个计算/通信算子之间的空闲标为 Preparing，但保留在窗口列表中，
            # 保证下游可覆盖每一个 Free 区间。
            is_preparing = bool(sid in first_busy and end <= first_busy[sid])
            if min_free_ns > 0 and duration < min_free_ns:
                dropped += 1
                dropped_total += duration
                continue
            if is_preparing:
                preparing[sid] = preparing.get(sid, 0) + duration
            kept.append((sid, start, end, duration, is_preparing))
    kept.sort(key=lambda item: (item[1], item[2]))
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
    return windows, dropped, dropped_total, preparing, raw_per_step


def read_step_free_sidecar(output_dir):
    """返回 {step: {"free": us, "preparing": us}}。

    Overlap Analysis 的 FREE 区间通常覆盖 StepTraceTime 的 Free + Preparing，
    因此交叉校验用 [free, free+preparing] 作为可接受区间。
    """
    adb = Path(output_dir) / "analysis.db"
    if adb.exists():
        try:
            con = sqlite3.connect("file:%s?mode=ro" % adb, uri=True)
            cols = {r[1] for r in con.execute("PRAGMA table_info(StepTraceTime)").fetchall()}
            if {"step", "free", "stage"} <= cols:
                has_prep = "preparing" in cols
                sql = "SELECT step,free,stage%s FROM StepTraceTime" % (",preparing" if has_prep else ",0")
                rows = con.execute(sql).fetchall()
                con.close()
                best = {}
                for sid, free, stage, prep in rows:
                    try:
                        sid, free, stage, prep = int(sid), float(free), float(stage), float(prep)
                    except (TypeError, ValueError):
                        continue
                    if sid not in best or stage > best[sid]["stage"]:
                        best[sid] = {"free": free, "preparing": max(0.0, prep), "stage": stage}
                if best:
                    return {sid: {"free": v["free"], "preparing": v["preparing"]}
                            for sid, v in best.items()}, "analysis.db:StepTraceTime"
            else:
                con.close()
        except sqlite3.Error:
            pass
    csv_path = Path(output_dir) / "step_trace_time.csv"
    if csv_path.exists():
        best = {}
        try:
            with open(csv_path, encoding="utf-8-sig", errors="replace", newline="") as handle:
                for row in csv.DictReader(handle):
                    try:
                        sid = int(str(row.get("Step") or "").strip())
                        free = float(str(row.get("Free") or 0).strip())
                        stage = float(str(row.get("Stage") or 0).strip())
                        prep = float(str(row.get("Preparing") or 0).strip())
                    except (TypeError, ValueError):
                        continue
                    if sid not in best or stage > best[sid]["stage"]:
                        best[sid] = {"free": free, "preparing": max(0.0, prep), "stage": stage}
        except (OSError, csv.Error):
            return {}, None
        if best:
            return {sid: {"free": v["free"], "preparing": v["preparing"]}
                    for sid, v in best.items()}, "step_trace_time.csv"
    return {}, None


def cross_check(raw_per_step, output_dir, tol_pct):
    sidecar, source = read_step_free_sidecar(output_dir)
    if not sidecar:
        return {"source": None, "per_step": [], "max_abs_pct": None, "warn": False}
    # step_trace_time.csv 的 Free 与 analysis.db:StepTraceTime 口径不同（实测可差 20%~90%），
    # 只展示偏差、不触发告警；仅 analysis.db 作为权威校验源。
    csv_only = source == "step_trace_time.csv"
    per_step = {sid: value for sid, value in raw_per_step.items() if sid is not None}
    rows, max_abs, warn = [], 0.0, False
    for sid in sorted(sidecar):
        free = sidecar[sid]["free"]
        high = free + sidecar[sid]["preparing"]
        actual = per_step.get(sid, 0) / 1000.0
        if free <= actual <= high:
            deviation, within = 0.0, True
        elif actual < free:
            deviation = ((actual - free) / free * 100.0) if free else None
            within = False
        else:
            deviation = ((actual - high) / high * 100.0) if high else None
            within = False
        if deviation is not None:
            max_abs = max(max_abs, abs(deviation))
            warn = warn or (abs(deviation) > tol_pct and not csv_only)
        rows.append({"step": sid, "windows_us": round(actual, 3),
                     "sidecar_free_us": round(free, 3),
                     "sidecar_free_plus_preparing_us": round(high, 3),
                     "deviation_pct": round(deviation, 2) if deviation is not None else None,
                     "within_range": within})
    result = {"source": source, "per_step": rows,
              "max_abs_pct": round(max_abs, 2), "warn": warn}
    if csv_only:
        result["note"] = "step_trace_time.csv 的 Free 与 analysis.db:StepTraceTime 口径不同，仅作参考，不触发告警"
    return result


# --------------------------------------------------------------------------- #
# 输出
# --------------------------------------------------------------------------- #
def build_envelope(capture, output_dir, trace_path, steps, step_source, windows,
                   window_source, dropped, dropped_total, min_free_us,
                   device, stream, check, notes, degradations, preparing, rank=None):
    device_wide = stream is None
    confidence = "high"
    if not windows:
        confidence = "low"
    elif step_source == "none" or not device_wide:
        confidence = "low" if step_source == "none" else "medium"
    elif "kernel_details" in (step_source or "") or "device_busy" in (window_source or ""):
        confidence = "medium"
    if degradations and confidence == "high":
        confidence = "medium"
    for window in windows:
        window["confidence"] = confidence
    total_ns = sum(w["duration_ns"] for w in windows)
    preparing_windows = sum(1 for w in windows if w.get("is_preparing"))
    findings = []
    if not windows:
        findings.append({
            "severity": "high", "metric": "free_windows", "rule": "no_window",
            "recommendation": "检查 capture 是否包含 Overlap Analysis/设备任务，或补 step 侧车",
            "evidence": window_source,
        })
    elif check.get("warn"):
        findings.append({
            "severity": "medium", "metric": "free_total_check",
            "rule": "sidecar_deviation_gt_%s%%" % check.get("tol"),
            "recommendation": "窗口总量与侧车 Free 偏差较大，报告已标注，结论请结合原始数据复核",
            "evidence": check.get("source") or "",
        })
    if dropped:
        findings.append({
            "severity": "low", "metric": "dropped_windows", "rule": "below_min_free_us",
            "recommendation": "短窗口已按 --min-free-us 丢弃，占比见 data_quality",
            "evidence": "min_free_us=%s" % min_free_us,
        })
    if windows:
        largest = max(windows, key=lambda w: w["duration_ns"])
        findings.append({
            "severity": "low", "metric": "largest_free_window",
            "rule": "max_duration",
            "recommendation": "最长窗口 %s: %.3fms @ %.1fus" % (
                largest["id"], largest["duration_ns"] / 1e6, largest["start_us"]),
            "evidence": largest["evidence"][0],
        })
    if preparing_windows:
        findings.append({
            "severity": "low", "metric": "preparing_windows", "rule": "marked_not_dropped",
            "recommendation": "其中 %d 个为 Preparing，已保留并用 is_preparing 标记" % preparing_windows,
            "evidence": "data_quality.preparing",
        })
    if windows:
        summary = "共 %d 个 Free 窗口（含 Preparing %d 个），合计 %.3fms；最长 %.3fms；来源 %s" % (
            len(windows), preparing_windows, total_ns / 1e6,
            max(w["duration_ns"] for w in windows) / 1e6, window_source)
    else:
        summary = "未推导出 Free 窗口：%s" % (degradations[-1] if degradations else "无可用数据")
    return {
        "skill": SKILL_NAME,
        "schema_version": SCHEMA_VERSION,
        "inputs": {
            "capture": str(output_dir),
            "trace": str(trace_path),
            "rank": rank,
            "device": device,
            "stream": stream,
            "device_wide": device_wide,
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
            "confidence": confidence,
            "step_source": step_source,
            "window_source": window_source,
            "min_free_us": min_free_us,
            "merge_epsilon_us": None,
            "dropped_windows": dropped,
            "dropped_total_us": ns_to_us(dropped_total),
            "preparing": {
                "windows": preparing_windows,
                "total_us": ns_to_us(sum(preparing.values())),
                "per_step": [{"step": sid, "us": ns_to_us(preparing[sid]),
                              "ns": preparing[sid]}
                             for sid in sorted(preparing)],
            },
            "free_total_check": check,
        },
    }


def render_markdown(env, top=20):
    lines = ["# Free 窗口推导", "", env["summary"], "",
             "| 指标 | 值 |", "|---|---|"]
    dq = env["data_quality"]
    lines.append("| step 来源 | %s |" % dq["step_source"])
    lines.append("| 窗口来源 | %s |" % dq["window_source"])
    lines.append("| 置信度 | %s |" % dq["confidence"])
    lines.append("| 丢弃窗口 | %d（%.3fms） |" % (dq["dropped_windows"], dq["dropped_total_us"] / 1000.0))
    lines.append("| Preparing（已保留并标记） | %d 个 / %.3fms |" % (
        dq["preparing"]["windows"], dq["preparing"]["total_us"] / 1000.0))
    if dq["free_total_check"].get("source"):
        lines.append("| 侧车校验 | %s，max|Δ%%|=%.2f%% |" % (
            dq["free_total_check"]["source"],
            dq["free_total_check"].get("max_abs_pct") or 0.0))
        if dq["free_total_check"].get("note"):
            lines.append("| 校验说明 | %s |" % dq["free_total_check"]["note"])
    lines += ["", "## 窗口 Top %d" % top, "",
              "| id | step | start(us) | dur(ms) | 来源 |", "|---|---|---|---|---|"]
    for window in sorted(env["free_windows"], key=lambda w: -w["duration_us"])[:top]:
        lines.append("| %s | %s | %.1f | %.3f | %s |" % (
            window["id"], window["step"], window["start_us"],
            window["duration_us"] / 1000.0, window["evidence"][0]))
    if dq["degraded"]:
        lines += ["", "## 降级", ""] + ["- %s" % item for item in dq["degraded"]]
    return "\n".join(lines) + "\n"


def esc(value):
    return html.escape("" if value is None else str(value), quote=True)


def render_html(env, css, top=50):
    rows = []
    for window in sorted(env["free_windows"], key=lambda w: -w["duration_us"])[:top]:
        rows.append("<tr><td>%s</td><td>%s</td><td>%.1f</td><td>%.3f</td><td>%.1f</td><td>%s</td></tr>" % (
            esc(window["id"]), esc(window["step"]), window["start_us"],
            window["duration_us"] / 1000.0, window["end_us"], esc(window["evidence"][0])))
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
        segs.append('<div class="fseg" style="left:%.4f%%;width:%.4f%%;background:#4A78A0" title="%s %.1fus"></div>' % (
            left, width, esc(window["id"]), window["duration_us"]))
    degraded = "".join("<li>%s</li>" % esc(item) for item in env["data_quality"]["degraded"]) or "<li>无</li>"
    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>Free 窗口推导</title><style>%s</style></head><body>
<div class="page on"><h1>Free 窗口推导</h1>
<div class="sect"><p class="title-line">%s</p>
<p class="sem">step 来源：%s ；窗口来源：%s ；置信度：%s</p>
<div class="flame" style="height:26px;position:relative">%s</div>
<p class="sem">蓝色为 Free 窗口时间轴（按 step 范围归一化）。</p></div>
<div class="sect"><h3>窗口 Top %d</h3><table>
<tr><th>id</th><th>step</th><th>start(us)</th><th>dur(ms)</th><th>end(us)</th><th>来源</th></tr>
%s</table></div>
<div class="sect"><h3>降级说明</h3><ul>%s</ul></div>
</div></body></html>""" % (css, esc(env["summary"]), esc(env["data_quality"]["step_source"]),
                          esc(env["data_quality"]["window_source"]),
                          esc(env["data_quality"]["confidence"]), "".join(segs),
                          top, "".join(rows), degraded)


def load_css():
    path = Path(__file__).resolve().parents[1] / "assets" / "report.css"
    if path.exists():
        return path.read_text(encoding="utf-8")
    return "body{font-family:sans-serif;margin:20px}"


def analyse_capture(path, min_free_us=0.0, merge_epsilon_us=0.0,
                    rank=None, device=None, stream=None, tol_pct=15.0):
    notes, degradations = [], []
    output_dir, trace_path = locate_capture(path, rank)
    detected_rank = detect_rank(output_dir)
    if rank is None:
        rank = detected_rank
    elif detected_rank is not None and detected_rank != rank:
        degradations.append("请求 rank=%s，但所选 capture 的 profiler_info 标注 rank=%s"
                            % (rank, detected_rank))
    elif detected_rank is None:
        degradations.append("未找到 profiler_info_*.json，无法校验 rank=%s" % rank)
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
        degradations.append("缺少 trace_view.json，仅尝试 db/task_time 侧车")

    pnames = process_names(events)
    for root in (output_dir, output_dir.parent):
        for suffix in ("profiler_info_*.json", "profiler_metadata.json"):
            for meta_path in root.glob(suffix):
                notes.append(meta_path.name)
    if rank is None and not pnames and not db_path:
        degradations.append("未识别 rank，按默认 capture 处理")

    steps, step_source = resolve_steps(events, output_dir, db_path, degradations)
    intervals, window_source, device_wide, ops = resolve_free(
        events, pnames, output_dir, db_path, device, stream, degradations, notes)
    if device is not None and ":OVERLAP_ANALYSIS(FREE)" not in (window_source or ""):
        degradations.append(
            "仅 db:OVERLAP_ANALYSIS 携带 deviceId；当前来源 %s 不按 --device 过滤，窗口 device 置 null"
            % window_source)
        device = None
    segments = assign_and_clip(intervals, steps)
    windows, dropped, dropped_total, preparing, raw_per_step = make_windows(
        segments, min_free_us, merge_epsilon_us * 1000.0, window_source,
        device, device_wide, stream, steps, ops)
    check = cross_check(raw_per_step, output_dir, tol_pct)
    check["tol"] = tol_pct
    if check.get("warn"):
        degradations.append("窗口 Free 总量与 %s 偏差 %.2f%%（>%.0f%%），已标注"
                            % (check.get("source"), check.get("max_abs_pct") or 0.0, tol_pct))

    env = build_envelope(str(path), output_dir, trace_path, steps, step_source or "none",
                         windows, window_source, dropped, dropped_total,
                         min_free_us, device, stream, check, notes,
                         degradations, preparing, rank)
    env["data_quality"]["merge_epsilon_us"] = merge_epsilon_us
    return env


def main(argv=None):
    ap = argparse.ArgumentParser(description="推导 Ascend profiling 的 Free 窗口")
    ap.add_argument("capture")
    ap.add_argument("--json")
    ap.add_argument("--out-html")
    ap.add_argument("--min-free-us", type=float, default=0.0,
                    help="默认 0：保留全部窗口；>0 时丢弃更短的窗口")
    ap.add_argument("--merge-epsilon-us", type=float, default=0.0)
    ap.add_argument("--rank", type=int, default=None)
    ap.add_argument("--device", type=int, default=None)
    ap.add_argument("--stream", type=int, default=None)
    ap.add_argument("--tol-pct", type=float, default=15.0)
    ap.add_argument("--top", type=int, default=20)
    args = ap.parse_args(argv)

    try:
        env = analyse_capture(args.capture, args.min_free_us, args.merge_epsilon_us,
                              args.rank, args.device, args.stream, args.tol_pct)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 3

    try:
        if args.json:
            Path(args.json).write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")
        if args.out_html:
            Path(args.out_html).write_text(render_html(env, load_css(), args.top), encoding="utf-8")
    except OSError as exc:
        print("ERROR: 输出路径不可写: %s" % exc, file=sys.stderr)
        return 3
    try:
        sys.stdout.write(render_markdown(env, args.top))
    except UnicodeEncodeError:
        sys.stdout.buffer.write(render_markdown(env, args.top).encode("utf-8", "replace"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
