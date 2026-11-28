#!/usr/bin/env python3
"""T5-7: host/device 时间轴对齐（offset / drift / residual，逐 rank）。

锚点优先级：
  1. host `dequeue` 结束 → 同一 trace 内下一个 device task start（低分位/下包络）
  2. 其它锚点交叉校验：host synchronize 结束、ProfilerStep 起点
  3. profiler_info 的 syscnt/monotonic 偏移仅作为时钟域元数据（epoch 不同，默认不应用到 trace）
  4. 都不可用 → unsupported/low-confidence，不硬套 offset

逐 rank：父目录自动发现多个 capture；按 Step Id 配对，输出相对 reference rank 的 offset/drift/residual。
Free 对齐：给出更正前后 host 活动覆盖度，不改变 T5-0 的窗口定义。

用法:
  timeline_align.py <capture|parent_dir> [--free-windows-json fw.json]
                    [--json out.json] [--out-html out.html]
                    [--rank N] [--reference-rank 0] [--offset-quantile 0.01]
                    [--min-span-us 100000] [--tol-us 50] [--top 10]
"""

import argparse
import bisect
import json
import re
import sys
from pathlib import Path

SCHEMA_VERSION = 1
SKILL_NAME = "kptools-ascend-profiling-timeline-align"

COMPUTE_TASK_TYPES = {"AI_CORE", "AI_VECTOR_CORE", "MIX_AIC", "MIX_AIV", "AI_CPU", "DSA_SQE"}
COPY_TASK_TYPES = {"SDMA_SQE", "PCIE_DMA_SQE"}
OA_NAMES = {"Computing", "Communication", "Communication(Not Overlapped)", "Free"}
CONF_RANK = {"low": 0, "medium": 1, "high": 2}


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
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
    q = max(0.0, min(1.0, q))
    ordered = sorted(values)
    index = int(round((len(ordered) - 1) * q))
    return ordered[max(0, min(index, len(ordered) - 1))]


def median(values):
    if not values:
        return None
    ordered = sorted(values)
    n = len(ordered)
    return ordered[n // 2] if n % 2 else (ordered[n // 2 - 1] + ordered[n // 2]) / 2.0


def mad(values):
    if not values:
        return None
    center = median(values)
    return median([abs(value - center) for value in values])


def theil_sen(points):
    """points: [(x, y)] -> (intercept, slope, x0)."""
    if len(points) < 2:
        return None
    slopes = []
    for i in range(len(points)):
        for j in range(i + 1, len(points)):
            dx = points[j][0] - points[i][0]
            if dx:
                slopes.append((points[j][1] - points[i][1]) / dx)
    if not slopes:
        return None
    slope = median(slopes)
    x0 = median([point[0] for point in points])
    intercept = median([point[1] - slope * (point[0] - x0) for point in points])
    return intercept, slope, x0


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


def profiler_info(output_dir, rank):
    for root in (Path(output_dir), Path(output_dir).parent):
        candidates = ([root / ("profiler_info_%s.json" % rank)] if rank is not None else [])
        candidates += sorted(root.glob("profiler_info_*.json"))
        for path in candidates:
            if not path.exists():
                continue
            try:
                payload = read_json(path)
            except (OSError, ValueError):
                continue
            if not isinstance(payload, dict):
                continue
            if payload.get("rank_id") is not None and rank is not None and int(payload["rank_id"]) != rank:
                continue
            return payload
    return {}


def discover_captures(path, rank=None):
    p = Path(path).expanduser().resolve()
    if p.is_file():
        found = [(detect_rank(p.parent) if p.name == "trace_view.json" else None, p.parent)]
    else:
        direct = p / "ASCEND_PROFILER_OUTPUT"
        if direct.is_dir():
            found = [(detect_rank(direct), direct)]
        else:
            found = []
            seen = set()
            for trace in sorted(p.rglob("trace_view.json"), key=lambda x: (len(x.parts), str(x))):
                output_dir = trace.parent
                key = str(output_dir)
                if key in seen:
                    continue
                seen.add(key)
                found.append((detect_rank(output_dir), output_dir))
    if rank is not None:
        matched = [item for item in found if item[0] == rank]
        if not matched:
            detected = sorted({item[0] for item in found if item[0] is not None})
            raise FileNotFoundError(
                "未找到 rank=%s 的 capture（输入 %s；检测到 rank: %s）"
                % (rank, p, detected or "无 rank_id 标注"))
        found = matched
    return found


# --------------------------------------------------------------------------- #
# step / Free 窗口（复制自 T5-0/T5-1/T5-5，注明来源）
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
            if re.sub(r"[^a-z]", "", str(key).lower()) == "tasktype":
                return str(value).strip()
    return ""


def is_host_pid(pid, pnames):
    return (pnames.get(pid) or "").lower() in ("python", "cpu", "host")


def is_device_pid(pid, pnames):
    return (pnames.get(pid) or "").lower() in ("ascend hardware", "communication")


def device_events(events, pnames):
    rows = []
    for event in events:
        if event.get("ph") != "X":
            continue
        pid = event.get("pid")
        task_type = task_type_of(event)
        is_task = task_type in COMPUTE_TASK_TYPES | COPY_TASK_TYPES | {"COMMUNICATION"}
        if not is_task and not is_device_pid(pid, pnames):
            continue
        try:
            start, dur = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur <= 0:
            continue
        rows.append({"start_ns": start, "end_ns": start + dur, "name": str(event.get("name") or ""),
                     "task_type": task_type})
    rows.sort(key=lambda row: row["start_ns"])
    return rows


def host_events(events, pnames, cat):
    rows = []
    for event in events:
        if event.get("ph") != "X" or event.get("cat") != cat:
            continue
        if pnames and not is_host_pid(event.get("pid"), pnames):
            continue
        try:
            start, dur = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur <= 0:
            continue
        rows.append({"start_ns": start, "end_ns": start + dur, "name": str(event.get("name") or ""),
                     "pid": event.get("pid"), "tid": event.get("tid")})
    rows.sort(key=lambda row: row["start_ns"])
    return rows


def host_activity(events, pnames):
    intervals = []
    for cat in ("dequeue", "enqueue", "cpu_op", "python_function"):
        for row in host_events(events, pnames, cat):
            intervals.append((row["start_ns"], row["end_ns"]))
    return union(intervals)


def busy_from_trace(events, pnames):
    intervals = []
    for event in events:
        if event.get("ph") != "X":
            continue
        task_type = task_type_of(event)
        name = str(event.get("name") or "").lower()
        if not (task_type in COMPUTE_TASK_TYPES or task_type in COPY_TASK_TYPES
                or task_type == "COMMUNICATION" or name.startswith("hcom")):
            continue
        try:
            start, dur = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur > 0:
            intervals.append((start, start + dur))
    return intervals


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


def derive_windows(events, pnames, steps, degradations, messages):
    intervals = free_from_trace_oa(events, pnames)
    source = "trace_view.json:OverlapAnalysis(FREE)" if intervals else None
    if not intervals:
        busy = busy_from_trace(events, pnames)
        if busy:
            intervals = complement(busy, min(a for a, _ in busy), max(b for _, b in busy))
            source = "device_busy_complement"
            messages.append("Free 窗口由设备 busy 补集推导")
    if not intervals:
        degradations.append("无 Free 窗口侧车且无设备任务，无法推导窗口")
        return [], None
    segments = []
    for start, end in intervals:
        hit = False
        for step in steps:
            a, b = max(start, step["start_ns"]), min(end, step["end_ns"])
            if b > a:
                segments.append((a, b, step["id"]))
                hit = True
        if not hit:
            segments.append((start, end, None))
    groups = {}
    for start, end, sid in segments:
        groups.setdefault(sid, []).append((start, end))
    windows = []
    for sid in sorted(groups, key=lambda x: (x is None, -1 if x is None else x)):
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
    windows.sort(key=lambda w: (w["start_ns"], w["end_ns"]))
    width = max(4, len(str(len(windows))))
    for index, window in enumerate(windows, 1):
        window["id"] = "free-%0*d" % (width, index)
    return windows, source


def json_matches(inputs, output_dir, trace_path):
    if not isinstance(inputs, dict):
        return True

    def same(left, right):
        try:
            return Path(left).expanduser().resolve() == Path(right).expanduser().resolve()
        except (OSError, TypeError, ValueError):
            return False

    trace = inputs.get("trace")
    if trace and same(trace, trace_path):
        return True
    capture = inputs.get("capture")
    if capture and same(capture, output_dir):
        return True
    return not (trace or capture)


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
    if not json_matches(payload.get("inputs") or {}, output_dir, trace_path):
        degradations.append("--free-windows-json 与当前 capture 不匹配，改为本地推导")
        return None, None
    for window in windows:
        if not isinstance(window, dict):
            degradations.append("--free-windows-json 含非对象条目，改为本地推导")
            return None, None
        try:
            if "start_ns" not in window:
                window["start_ns"] = parse_ns(window.get("start_us"))
            if "end_ns" not in window:
                window["end_ns"] = parse_ns(window.get("end_us"))
            window["start_ns"], window["end_ns"] = int(window["start_ns"]), int(window["end_ns"])
        except (TypeError, ValueError):
            return None, None
        window.setdefault("duration_ns", window["end_ns"] - window["start_ns"])
    source = str(((payload.get("data_quality") or {}).get("window_source")) or "free_windows.json")
    return windows, source


# --------------------------------------------------------------------------- #
# 锚点与 offset/drift
# --------------------------------------------------------------------------- #
def dequeue_gaps(events, pnames, device_rows):
    starts = [row["start_ns"] for row in device_rows]
    gaps = []
    for row in host_events(events, pnames, "dequeue"):
        end = row["end_ns"]
        index = bisect.bisect_left(starts, end)
        if index < len(device_rows):
            gaps.append((end, device_rows[index]["start_ns"] - end))
    gaps.sort(key=lambda item: item[0])
    return gaps


def fit_offset(gaps, quantile_value, min_span_ns, min_anchors):
    """返回 dict(offset_ns, drift_ppm, drift_applied, residual, anchors, span_ns, bins)."""
    if not gaps:
        return None
    span = gaps[-1][0] - gaps[0][0]
    t0_ns = gaps[0][0]
    values = [value for _time, value in gaps]
    offset = quantile(values, quantile_value)
    drift_ppm = 0.0
    drift_applied = False
    slope = 0.0
    bins = []
    if len(gaps) >= min_anchors and span >= min_span_ns:
        bin_size = max(10_000_000, span // 12)
        bucket = {}
        for time_ns, value in gaps:
            bucket.setdefault(time_ns // bin_size, []).append(value)
        for key in sorted(bucket):
            bin_values = bucket[key]
            bins.append((key * bin_size + bin_size / 2.0 - t0_ns,
                         quantile(bin_values, quantile_value)))
        fit = theil_sen(bins)
        if fit is not None:
            intercept, slope, x0 = fit
            drift_ppm = slope * 1e6
            offset = intercept - slope * x0
            drift_applied = True
    residuals = [abs(value - (offset + slope * (time_ns - t0_ns)))
                 for time_ns, value in gaps]
    return {
        "offset_ns": offset,
        "t0_ns": t0_ns,
        "drift_ppm": round(drift_ppm, 4),
        "drift_applied": drift_applied,
        "residual": {"p50": ns_to_us(median(residuals)),
                     "p90": ns_to_us(quantile(residuals, 0.9)),
                     "max": ns_to_us(max(residuals))},
        "anchors": len(gaps),
        "span_us": ns_to_us(span),
        "bins": len(bins),
    }


def step_anchor_gaps(events, pnames, device_rows, steps):
    if not steps or not device_rows:
        return []
    starts = [row["start_ns"] for row in device_rows]
    gaps = []
    for step in steps:
        index = bisect.bisect_left(starts, step["start_ns"])
        # 只接受起点落在当前 step 内的设备任务；空 step 跳过，不借用后续 step 的任务。
        if index < len(device_rows) and step["start_ns"] <= device_rows[index]["start_ns"] < step["end_ns"]:
            gaps.append((step["start_ns"], device_rows[index]["start_ns"] - step["start_ns"]))
    return gaps


def sync_check(events, pnames, device_rows):
    syncs = [row for row in host_events(events, pnames, "cpu_op")
             if "synchronize" in row["name"].lower()]
    starts = [row["start_ns"] for row in device_rows]
    samples = []
    for row in syncs:
        index = bisect.bisect_left(starts, row["end_ns"]) - 1
        while index >= 0 and device_rows[index]["end_ns"] > row["end_ns"]:
            index -= 1
        if index >= 0:
            samples.append(row["end_ns"] - device_rows[index]["end_ns"])
    return {"events": len(syncs), "samples": len(samples),
            "min_us": ns_to_us(min(samples)) if samples else None,
            "median_us": ns_to_us(median(samples)) if samples else None}


def profiler_clock(info, trace_device_min_ns=None):
    start_info = info.get("start_info") or {}
    end_info = info.get("end_info") or {}
    freq = start_info.get("freq")
    start_cnt = start_info.get("start_cnt")
    start_mono = start_info.get("start_monotonic")
    collection_end = end_info.get("collectionTimeEnd")
    mono_end = end_info.get("MonotonicTimeEnd")
    result = {"syscnt_enable": start_info.get("syscnt_enable"), "freq": freq}
    if isinstance(start_cnt, (int, float)) and isinstance(freq, (int, float)) and freq:
        syscnt_ns = start_cnt / (freq * 1e6) * 1e9
        result["syscnt_start_us"] = round(syscnt_ns / 1000.0, 3)
        if isinstance(start_mono, (int, float)):
            result["monotonic_start_us"] = round(start_mono / 1000.0, 3)
            result["domain_offset_us"] = round((syscnt_ns - start_mono) / 1000.0, 3)
            result["domain"] = "syscnt_vs_monotonic"
    if isinstance(collection_end, (int, float)) and isinstance(mono_end, (int, float)):
        result["unix_minus_monotonic_ns"] = int(collection_end - mono_end)
        if trace_device_min_ns is not None and "syscnt_start_us" in result:
            trace_us = trace_device_min_ns / 1000.0
            result["trace_domain"] = "unix_us"
            result["trace_compatible"] = abs(trace_us - result["syscnt_start_us"]) < 1e9
    return result


def host_device_alignment(events, pnames, steps, quantile_value, min_span_ns,
                          min_anchors, tol_us, info, degradations):
    devices = device_events(events, pnames)
    gaps = dequeue_gaps(events, pnames, devices)
    method = "dequeue_next_device"
    if not gaps:
        gaps = step_anchor_gaps(events, pnames, devices, steps)
        method = "step_first_device"
    fit = fit_offset(gaps, quantile_value, min_span_ns, min_anchors)
    sync = sync_check(events, pnames, devices)
    coarse = profiler_clock(info, devices[0]["start_ns"] if devices else None)
    if fit is None:
        return {"offset_us": None, "drift_ppm": 0.0, "drift_applied": False,
                "residual_us": None, "anchors": 0, "span_us": 0, "method": "none",
                "confidence": "low", "sync_check": sync, "profiler_info": coarse}
    fit["offset_us"] = ns_to_us(fit.pop("offset_ns"))
    fit["t0_us"] = ns_to_us(fit.pop("t0_ns"))
    fit["method"] = method
    fit["sync_check"] = sync
    fit["profiler_info"] = coarse
    if method == "dequeue_next_device" and fit["anchors"] >= 50 and fit["span_us"] >= 100000:
        fit["confidence"] = "high" if fit["residual"]["p90"] <= max(tol_us, 50) else "medium"
    elif fit["anchors"] >= 8:
        fit["confidence"] = "medium"
    else:
        fit["confidence"] = "low"
    if not fit["drift_applied"]:
        fit["drift_ppm"] = 0.0
    return fit


def rank_alignment(rank_steps, reference_steps, rank):
    ref = {step["id"]: step["start_ns"] for step in reference_steps}
    points = []
    for step in rank_steps:
        if step["id"] in ref:
            points.append((ref[step["id"]], step["start_ns"] - ref[step["id"]]))
    if not points:
        return None
    values = [value for _t, value in points]
    offset = median(values)
    residuals = [value - offset for _t, value in points]
    spread = mad(values) or 0
    # warmup/step0 等离群不参与 drift 拟合；offset 始终用中位数。
    threshold = max(1000.0, 3 * spread)
    inliers = [point for point, value in zip(points, values)
               if abs(value - offset) <= threshold]
    if inliers and len(inliers) < len(points):
        offset = median([value for _t, value in inliers])
        residuals = [value - offset for _t, value in points]
    drift_ppm = 0.0
    applied = False
    if len(inliers) >= 5:
        span = inliers[-1][0] - inliers[0][0]
        if span >= 100_000_000:
            t0 = inliers[0][0]
            fit = theil_sen([(time_ns - t0, value) for time_ns, value in inliers])
            if fit is not None:
                intercept, slope, x0 = fit
                offset = intercept - slope * x0
                drift_ppm = slope * 1e6
                applied = True
                residuals = [value - (offset + slope * (t - t0)) for t, value in points]
    abs_res = [abs(value) for value in residuals]
    inlier_res = [abs(value - offset) for _t, value in inliers]
    p90 = quantile(inlier_res, 0.9)
    confidence = "low"
    if len(inliers) >= 3 and p90 is not None and p90 <= 10_000:
        confidence = "high"
    elif len(inliers) >= 2 and p90 is not None and p90 <= 500_000:
        confidence = "medium"
    return {"rank": rank, "offset_us": ns_to_us(offset),
            "t0_us": ns_to_us(inliers[0][0]) if applied and inliers else None,
            "drift_ppm": round(drift_ppm, 4), "drift_applied": applied,
            "residual_us": ns_to_us(max(abs_res)) if abs_res else None,
            "residual_p90_us": ns_to_us(p90) if p90 is not None else None,
            "outliers": len(points) - len(inliers),
            "matched_steps": len(points), "method": "step_id",
            "confidence": confidence}


# --------------------------------------------------------------------------- #
# Free 对齐
# --------------------------------------------------------------------------- #
def free_alignment(windows, host_activity_intervals, offset_ns, drift_ppm, drift_applied, t0_ns):
    host_sorted = union(host_activity_intervals)

    def coverage(intervals):
        total = 0
        covered = 0
        pointer = 0
        for start, end in intervals:
            total += end - start
            while pointer < len(host_sorted) and host_sorted[pointer][1] <= start:
                pointer += 1
            index = pointer
            while index < len(host_sorted) and host_sorted[index][0] < end:
                covered += overlap(start, end, host_sorted[index][0], host_sorted[index][1])
                index += 1
        return covered / total if total else 0.0

    free_total_us = ns_to_us(sum(window["end_ns"] - window["start_ns"] for window in windows))
    before = coverage([(window["start_ns"], window["end_ns"]) for window in windows])
    if offset_ns is None:
        return {"shift_us": None, "free_total_us": free_total_us,
                "host_activity_coverage_before": round(before, 4),
                "host_activity_coverage_after": None, "coverage_delta": None,
                "windows_shifted": 0, "drift_applied": False, "offset_available": False}
    aligned = []
    for window in windows:
        offset = offset_ns
        if drift_applied:
            offset += int(round(drift_ppm * 1e-6 * (window["start_ns"] - t0_ns)))
        window["aligned_start_ns"] = window["start_ns"] - offset
        window["aligned_end_ns"] = window["end_ns"] - offset
        window["alignment_offset_us"] = ns_to_us(offset)
        aligned.append((window["aligned_start_ns"], window["aligned_end_ns"]))
    after = coverage(aligned)
    return {"shift_us": ns_to_us(offset_ns), "free_total_us": free_total_us,
            "host_activity_coverage_before": round(before, 4),
            "host_activity_coverage_after": round(after, 4),
            "coverage_delta": round(after - before, 4),
            "windows_shifted": len(windows), "drift_applied": drift_applied,
            "offset_available": True}


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def analyse(path, free_windows_json=None, rank=None, reference_rank=0,
            offset_quantile=0.01, min_span_us=100000, tol_us=50, top=10,
            offset_source="auto"):
    captures = discover_captures(path, rank)
    if not captures:
        raise FileNotFoundError("未找到可读 capture: %s" % path)
    notes, messages, degradations = [], [], []
    ranks = []
    reference = None
    for item_rank, output_dir in captures:
        trace_path = output_dir / "trace_view.json"
        events = []
        if trace_path.exists():
            try:
                events = read_json(trace_path)
                if not isinstance(events, list):
                    raise ValueError("trace_view.json 不是事件数组")
                usable = [event for event in events if isinstance(event, dict)]
                if len(usable) < len(events):
                    degradations.append("rank=%s trace 含 %d 个非对象元素，已跳过"
                                        % (item_rank, len(events) - len(usable)))
                    events = usable
            except (OSError, ValueError) as exc:
                degradations.append("rank=%s trace 解析失败（%s）" % (item_rank, exc))
                events = []
        else:
            degradations.append("rank=%s 缺少 trace_view.json" % item_rank)
        pnames = process_names(events)
        steps = steps_from_trace(events)
        info = profiler_info(output_dir, item_rank)
        if item_rank is None:
            item_rank = info.get("rank_id") if isinstance(info, dict) else None
        if item_rank is None:
            item_rank = len(ranks)
            messages.append("capture 缺 rank_id，按发现顺序编号 rank=%s" % item_rank)
        host_device = host_device_alignment(events, pnames, steps, offset_quantile,
                                            int(min_span_us * 1000), 20, tol_us, info,
                                            degradations)
        ranks.append({"rank": item_rank, "capture": str(output_dir),
                      "host_device": host_device, "steps": steps, "events": events,
                      "pnames": pnames, "output_dir": output_dir,
                      "trace": trace_path, "info": info})
        if item_rank == reference_rank:
            reference = ranks[-1]
    for entry in ranks:
        host_device = entry["host_device"]
        coarse = host_device.get("profiler_info") or {}
        coarse_us = coarse.get("domain_offset_us")
        if offset_source == "profiler_info" and coarse_us is not None:
            host_device.update(offset_us=coarse_us, drift_ppm=0.0, drift_applied=False,
                               residual=None, method="profiler_info", confidence="low",
                               profiler_info_applied=True)
        elif offset_source == "profiler_info":
            # 显式请求的来源不可用时返回空 offset，不回退保留先前拟合的事件 offset。
            host_device.update(offset_us=None, drift_ppm=0.0, drift_applied=False,
                               residual=None, method="profiler_info_unavailable",
                               confidence="low", profiler_info_applied=False,
                               requested_source_unavailable=True)
        elif (offset_source == "auto" and host_device.get("offset_us") is None
              and coarse_us is not None and coarse.get("trace_compatible")):
            host_device.update(offset_us=coarse_us, drift_ppm=0.0, drift_applied=False,
                               residual=None, method="profiler_info", confidence="low",
                               profiler_info_applied=True)
    if reference is None:
        reference = ranks[0]
        messages.append("未找到 reference rank=%s，使用 rank=%s" % (reference_rank, reference["rank"]))
    for entry in ranks:
        if entry is reference:
            entry["rank_alignment"] = None
        else:
            entry["rank_alignment"] = rank_alignment(entry["steps"], reference["steps"],
                                                     entry["rank"])
        entry["host_device"]["confidence"] = entry["host_device"].get("confidence", "low")
    alignment = reference["host_device"]
    windows = None
    window_source = None
    if free_windows_json:
        windows, window_source = load_free_windows(free_windows_json, reference["output_dir"],
                                                   reference["trace"], degradations)
        if windows is not None:
            notes.append(Path(free_windows_json).name)
    if windows is None:
        windows, window_source = derive_windows(reference["events"], reference["pnames"],
                                                reference["steps"], degradations, messages)
    free_result = None
    if windows:
        activity = host_activity(reference["events"], reference["pnames"])
        offset_available = alignment.get("offset_us") is not None
        offset_ns = int(round(alignment["offset_us"] * 1000.0)) if offset_available else None
        t0 = (alignment.get("t0_us") or 0.0) * 1000.0
        if not t0:
            t0 = windows[0]["start_ns"] if windows else 0
        free_result = free_alignment(windows, activity, offset_ns,
                                     alignment.get("drift_ppm") or 0.0,
                                     bool(alignment.get("drift_applied")), t0)
        free_result["rank"] = reference["rank"]
        free_result["window_source"] = window_source
        if not offset_available:
            degradations.append("无可用 offset（%s），Free 对齐未执行：保留原始窗口与原始覆盖率"
                                % alignment.get("method", "none"))
        messages.append("free_alignment 只针对 reference rank=%s；其他 rank 仅输出 offset/rank 对齐" % reference["rank"])
    counters = {"captures": len(ranks), "host_device_offsets": len(ranks),
                "anchors": sum((entry["host_device"].get("anchors") or 0) for entry in ranks),
                "free_windows": len(windows or []),
                "rank_alignments": sum(1 for entry in ranks if entry.get("rank_alignment"))}
    confidence = "high"
    if not alignment or alignment.get("offset_us") is None:
        confidence = "low"
    else:
        confidence = alignment.get("confidence", "low")
        for entry in ranks:
            rank_conf = (entry.get("rank_alignment") or {}).get("confidence")
            if rank_conf and CONF_RANK.get(rank_conf, 0) < CONF_RANK.get(confidence, 0):
                confidence = rank_conf
    if any("失败" in item or "不匹配" in item for item in degradations):
        confidence = "medium" if CONF_RANK.get(confidence, 0) > CONF_RANK["medium"] else confidence
    findings = []
    if alignment.get("offset_us") is None:
        findings.append({"severity": "high", "metric": "host_device_offset", "rule": "no_anchor",
                         "recommendation": "未找到 dequeue/step 锚点；只能报告 profiler_info 时钟域，"
                                           "不能用其 syscnt 偏移直接应用 trace",
                         "evidence": "trace_view.json"})
    if alignment.get("profiler_info_applied"):
        findings.append({"severity": "medium", "metric": "offset_source", "rule": "profiler_info_forced",
                         "recommendation": "按 --offset-source 使用 profiler_info 的 syscnt 偏移；"
                                           "若 trace 为 UNIX 域，Free/rank 对齐可能失真，请复核",
                         "evidence": "profiler_info_*.json"})
    if alignment.get("profiler_info") and alignment["profiler_info"].get("domain_offset_us") is not None:
        findings.append({"severity": "low", "metric": "clock_domains", "rule": "profiler_info_syscnt",
                         "recommendation": "profiler_info syscnt-vs-monotonic 偏移 %.3fus，"
                                           "与 trace UNIX/US 域不同，默认不应用"
                                           % alignment["profiler_info"]["domain_offset_us"],
                         "evidence": "profiler_info_*.json"})
    if alignment.get("drift_ppm") is not None and not alignment.get("drift_applied"):
        findings.append({"severity": "low", "metric": "drift", "rule": "not_measurable",
                         "recommendation": "span/锚点不足，drift 置 0 且不应用", "evidence": "anchors"})
    if free_result and free_result["coverage_delta"] is not None and free_result["coverage_delta"] < -0.01:
        findings.append({"severity": "low", "metric": "free_alignment", "rule": "coverage_drop",
                         "recommendation": "对齐后 host 活动覆盖下降，建议复核 offset/窗口来源",
                         "evidence": "free_alignment"})
    ranked = [entry for entry in ranks if entry.get("rank_alignment")]
    if ranked:
        worst = max(ranked, key=lambda entry: entry["rank_alignment"].get("residual_p90_us") or 0)
        p90 = worst["rank_alignment"].get("residual_p90_us") or 0
        if p90 > tol_us:
            findings.append({"severity": "low", "metric": "rank_residual",
                             "rule": "rank_skew_residual",
                             "recommendation": "rank=%s 对齐残差 p90 %.3fus（>tol %.1fus），"
                                               "step 边界含调度 skew，结论需保留残差"
                                               % (worst["rank"], p90, tol_us),
                             "evidence": "rank_alignment"})
    if not reference["steps"]:
        findings.append({"severity": "medium", "metric": "steps", "rule": "no_step",
                         "recommendation": "无 ProfilerStep，rank 对齐不可用", "evidence": "trace_view.json"})
    after_pct = (free_result or {}).get("host_activity_coverage_after")
    summary = ("共 %d 个 capture；host-device offset %s（%s，%d 锚点，drift %s ppm）；"
               "reference rank=%s；Free %d 个，host 覆盖 %.2f%%→%s")
    summary %= (len(ranks),
                ("%.3fus" % alignment["offset_us"]) if alignment.get("offset_us") is not None else "null",
                alignment.get("method", "none"), alignment.get("anchors", 0),
                alignment.get("drift_ppm", 0.0), reference["rank"], len(windows or []),
                (free_result or {}).get("host_activity_coverage_before", 0.0) * 100,
                ("%.2f%%" % (after_pct * 100)) if after_pct is not None else "不可用")
    return {
        "skill": SKILL_NAME, "schema_version": SCHEMA_VERSION,
        "inputs": {"captures": [{"rank": entry["rank"], "capture": entry["capture"]}
                                for entry in ranks],
                   "reference_rank": reference["rank"], "free_windows_json": str(free_windows_json)
                   if free_windows_json else None,
                   "offset_quantile": offset_quantile, "min_span_us": min_span_us,
                   "tol_us": tol_us},
        "ranks": [{"rank": entry["rank"], "capture": entry["capture"],
                   "host_device": entry["host_device"], "rank_alignment": entry["rank_alignment"]}
                  for entry in ranks],
        "alignment": {"reference_rank": reference["rank"],
                      "offset_us": alignment.get("offset_us"),
                      "t0_us": alignment.get("t0_us"),
                      "drift_ppm": alignment.get("drift_ppm", 0.0),
                      "drift_applied": alignment.get("drift_applied", False),
                      "residual_us": (alignment.get("residual") or {}).get("p90"),
                      "confidence": confidence},
        "free_alignment": free_result,
        "free_windows": windows or [],
        "findings": findings, "summary": summary,
        "data_quality": {"sidecars": notes, "messages": messages, "degraded": degradations,
                         "confidence": confidence,
                         "anchors": counters["anchors"],
                         "drift_measurable": bool(alignment.get("drift_applied")),
                         "counters": counters,
                         "tol_us": tol_us, "offset_source": offset_source,
                         "clock_domains": alignment.get("profiler_info"),
                         "reference_rank": reference["rank"]},
    }


def render_markdown(env, top=10):
    dq = env["data_quality"]
    lines = ["# 时间轴对齐", "", env["summary"], "", "| 指标 | 值 |", "|---|---|"]
    lines.append("| reference rank | %s |" % dq["reference_rank"])
    lines.append("| 锚点 | %d |" % dq["anchors"])
    lines.append("| drift 可测 | %s |" % dq["drift_measurable"])
    lines.append("| 置信度 | %s |" % dq["confidence"])
    clock = dq.get("clock_domains") or {}
    if clock.get("domain_offset_us") is not None:
        lines.append("| profiler_info | syscnt-monotonic %.3fµs（trace_compatible=%s） |" % (
            clock["domain_offset_us"], clock.get("trace_compatible")))
    lines += ["", "## 逐 rank", "",
              "| rank | host-device offset(µs) | drift(ppm) | residual p90(µs) | 锚点 | 方法 | "
              "置信度 | rank offset(µs) | rank p90(µs) | rank 离群 |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for entry in env["ranks"][:top]:
        hd = entry["host_device"]
        ra = entry.get("rank_alignment") or {}
        lines.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            entry["rank"], hd.get("offset_us"), hd.get("drift_ppm"),
            (hd.get("residual") or {}).get("p90"), hd.get("anchors"), hd.get("method"),
            hd.get("confidence"), ra.get("offset_us", "-"),
            ra.get("residual_p90_us", "-"), ra.get("outliers", "-")))
    if env.get("free_alignment"):
        f = env["free_alignment"]
        lines += ["", "## Free 对齐", "",
                  "| 指标 | 值 |", "|---|---|",
                  "| shift | %.3fµs |" % f["shift_us"],
                  "| Free 总时长 | %.3fms |" % (f["free_total_us"] / 1000.0),
                  "| host 活动覆盖 before | %.2f%% |" % (f["host_activity_coverage_before"] * 100),
                  "| host 活动覆盖 after | %s |"
                  % (("%.2f%%" % (f["host_activity_coverage_after"] * 100))
                     if f.get("host_activity_coverage_after") is not None else "不可用")]
    if dq["degraded"]:
        lines += ["", "## 降级", ""] + ["- %s" % item for item in dq["degraded"]]
    return "\n".join(lines) + "\n"


def render_html(env, css, top=50):
    dq = env["data_quality"]
    rows = []
    for entry in env["ranks"][:top]:
        hd = entry["host_device"]
        ra = entry.get("rank_alignment") or {}
        rows.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td>"
                    "<td>%s</td><td>%s</td></tr>" % (
                        entry["rank"], hd.get("offset_us"), hd.get("drift_ppm"),
                        (hd.get("residual") or {}).get("p90"), hd.get("anchors"),
                        hd.get("confidence"), ra.get("offset_us", "-")))
    degraded = "".join("<li>%s</li>" % item for item in dq["degraded"]) or "<li>无</li>"
    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>时间轴对齐</title><style>%s</style></head><body>
<div class="page on"><h1>时间轴对齐</h1>
<div class="sect"><p class="title-line">%s</p>
<p class="sem">reference rank=%s；锚点=%d；drift 可测=%s；置信度=%s</p></div>
<div class="sect"><h3>逐 rank</h3><table>
<tr><th>rank</th><th>offset(µs)</th><th>drift(ppm)</th><th>residual p90(µs)</th>
<th>锚点</th><th>置信度</th><th>rank offset(µs)</th></tr>%s</table></div>
<div class="sect"><h3>降级说明</h3><ul>%s</ul></div>
</div></body></html>""" % (css, env["summary"], dq["reference_rank"], dq["anchors"],
                          dq["drift_measurable"], dq["confidence"], "".join(rows), degraded)


def load_css():
    path = Path(__file__).resolve().parents[1] / "assets" / "report.css"
    if path.exists():
        return path.read_text(encoding="utf-8")
    return "body{font-family:sans-serif;margin:20px}"


def main(argv=None):
    parser = argparse.ArgumentParser(description="host/device 时间轴对齐")
    parser.add_argument("capture")
    parser.add_argument("--free-windows-json")
    parser.add_argument("--json")
    parser.add_argument("--out-html")
    parser.add_argument("--rank", type=int, default=None)
    parser.add_argument("--reference-rank", type=int, default=0)
    parser.add_argument("--offset-quantile", type=float, default=0.01)
    parser.add_argument("--min-span-us", type=float, default=100000)
    parser.add_argument("--tol-us", type=float, default=50)
    parser.add_argument("--offset-source", choices=("auto", "event", "profiler_info"),
                        default="auto")
    parser.add_argument("--top", type=int, default=10)
    args = parser.parse_args(argv)
    try:
        env = analyse(args.capture, args.free_windows_json, args.rank, args.reference_rank,
                      args.offset_quantile, args.min_span_us, args.tol_us, args.top,
                      args.offset_source)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    if args.json:
        Path(args.json).write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.out_html:
        Path(args.out_html).write_text(render_html(env, load_css(), args.top),
                                       encoding="utf-8")
    sys.stdout.write(render_markdown(env, args.top))
    return 0


if __name__ == "__main__":
    sys.exit(main())
