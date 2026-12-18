#!/usr/bin/env python3
"""T5-9: Free 窗口 / 全局的 H2D/D2H 拷贝瓶颈定位。

方向判定优先级（冻结）：
  显式 args(kind/direction) → host API 名称 → host API 最近的 CANN aclrtMemcpyAsync
  事件 → connection_id → 设备 MEMCPY_ASYNC → link/transport：ON_CHIP/SIO/SDMA → d2d
  → unknown。unknown 永不默认 H2D。

指标：拷贝窗口、方向/字节/带宽、sync 占比、与计算/Free 重叠、queue wait、
同方向 copy engine 争用。没有 size 就 bytes/bandwidth=null，不伪造。

用法:
  h2d_bottleneck.py <capture> [--free-windows-json fw.json] [--h2d-json sidecar.json]
                    [--json out.json] [--out-html out.html] [--rank N]
                    [--pair-window-us 2000] [--top 10] [--min-bytes 0]
"""

import argparse
import bisect
import html
import json
import re
import sys
from pathlib import Path

SCHEMA_VERSION = 1
SKILL_NAME = "kptools-ascend-profiling-h2d-bottleneck"

COMPUTE_TASK_TYPES = {"AI_CORE", "AI_VECTOR_CORE", "MIX_AIC", "MIX_AIV", "AI_CPU", "DSA_SQE"}
COPY_TASK_TYPES = {"SDMA_SQE", "PCIE_DMA_SQE"}
OA_NAMES = {"Computing", "Communication", "Communication(Not Overlapped)", "Free"}
CONF_RANK = {"low": 0, "medium": 1, "high": 2}
DIRECTIONS = ("h2d", "d2h", "d2d", "unknown")
SYNC_KEYWORDS = ("synchronize", "sync_stream", "syncdevice")
SIZE_KEYS = ("bytes", "size", "datasize", "length", "bytecount", "sizebyte", "sizeb", "bytesize")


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
    return ordered[max(0, min(int(round((len(ordered) - 1) * q)), len(ordered) - 1))]


def median(values):
    if not values:
        return None
    ordered = sorted(values)
    n = len(ordered)
    return ordered[n // 2] if n % 2 else (ordered[n // 2 - 1] + ordered[n // 2]) / 2.0


def norm_key(key):
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\([^)]*\)", "", str(key)).lower())


def num(value):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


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
    traces = sorted(p.rglob("trace_view.json"), key=lambda x: (len(x.parts), str(x)))
    if rank is not None:
        matched = [trace for trace in traces if detect_rank(trace.parent) == rank]
        if not matched:
            detected = sorted({detect_rank(trace.parent) for trace in traces
                               if detect_rank(trace.parent) is not None})
            raise FileNotFoundError("未找到 rank=%s 的 capture（输入 %s；检测到 rank: %s）"
                                    % (rank, p, detected or "无 rank_id 标注"))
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


# --------------------------------------------------------------------------- #
# step / Free 窗口（复制自 T5-0/T5-1/T5-5，注明来源）
# --------------------------------------------------------------------------- #
def process_names(events):
    names = {}
    for event in events:
        if not isinstance(event, dict):
            continue
        if event.get("ph") == "M" and event.get("name") == "process_name":
            args = event.get("args")
            names[event.get("pid")] = str(args.get("name") or "") \
                if isinstance(args, dict) else ""
    return names


def task_type_of(event):
    args = event.get("args")
    if isinstance(args, dict):
        for key, value in args.items():
            if norm_key(key) == "tasktype":
                return str(value).strip()
    return ""


def steps_from_trace(events):
    steps = []
    for event in events:
        if not isinstance(event, dict) or event.get("ph") != "X":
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


def device_busy(events, pnames):
    intervals = []
    for event in events:
        if not isinstance(event, dict) or event.get("ph") != "X":
            continue
        task_type = task_type_of(event)
        name = str(event.get("name") or "").lower()
        if not (task_type in COMPUTE_TASK_TYPES or task_type in COPY_TASK_TYPES
                or task_type == "COMMUNICATION" or "memcpy" in name or name.startswith("hcom")):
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
            if not isinstance(event, dict) or event.get("ph") != "X":
                continue
            name = str(event.get("name") or "")
            if name in OA_NAMES:
                seen.setdefault(event.get("pid"), set()).add(name)
                if name == "Free":
                    free.add(event.get("pid"))
        pids = {pid for pid in free if seen.get(pid, set()) <= OA_NAMES}
    intervals = []
    for event in events:
        if not isinstance(event, dict) or event.get("ph") != "X" or event.get("pid") not in pids:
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
        busy = device_busy(events, pnames)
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
        window.setdefault("duration_ns", window["end_ns"] - window["start_ns"])
        valid.append(window)
    if not valid:
        degradations.append("--free-windows-json 无有效窗口，改为本地推导")
        return None, None
    data_quality = payload.get("data_quality")
    if not isinstance(data_quality, dict):
        data_quality = {}
    source = str(data_quality.get("window_source") or "free_windows.json")
    return valid, source


# --------------------------------------------------------------------------- #
# 拷贝识别
# --------------------------------------------------------------------------- #
def args_value(event, *names):
    args = event.get("args") if isinstance(event, dict) else None
    if not isinstance(args, dict):
        return None
    wanted = {norm_key(name) for name in names}
    for key, value in args.items():
        if norm_key(key) in wanted:
            return value
    return None


def size_of(args):
    if not isinstance(args, dict):
        return None
    for key, value in args.items():
        if norm_key(key) in SIZE_KEYS:
            parsed = num(value)
            if parsed and parsed > 0:
                return int(parsed)
    return None


def direction_name(name):
    low = str(name or "").lower()
    if "host_to_device" in low or "host2device" in low or "h2d" in low:
        return "h2d"
    if "device_to_host" in low or "device2host" in low or "d2h" in low:
        return "d2h"
    if "device_to_device" in low or "device2device" in low or "d2d" in low or "inplacecopy" in low:
        return "d2d"
    return None


def is_sync(name):
    low = str(name or "").lower()
    return any(keyword in low for keyword in SYNC_KEYWORDS)


def is_copy_name(name):
    low = str(name or "").lower()
    return ("memcpy" in low or "memset" in low or "inplacecopy" in low)


def is_descriptor(name):
    return str(name or "").strip().lower() in ("sdma_sqe", "pcie_dma_sqe")


def host_copy_events(events, pnames):
    rows = []
    for event in events:
        if not isinstance(event, dict) or event.get("ph") != "X" or event.get("cat") != "cpu_op":
            continue
        name = str(event.get("name") or "")
        if not is_copy_name(name) or is_descriptor(name):
            continue
        if str(pnames.get(event.get("pid")) or "").lower() not in ("python", "cpu", "host", ""):
            continue
        if "aten::copy_" in name:
            continue
        direction = direction_name(name)
        if direction is None:
            continue
        try:
            start, dur = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur <= 0:
            continue
        async_kind = (True if "async" in name.lower() else
                      (False if "sync" in name.lower() and "async" not in name.lower() else None))
        rows.append({"start_ns": start, "end_ns": start + dur, "name": name,
                     "direction": direction, "bytes": size_of(event.get("args")),
                     "async": async_kind})
    rows.sort(key=lambda row: row["start_ns"])
    return rows


def cann_copy_events(events, pnames):
    rows = []
    for event in events:
        if not isinstance(event, dict) or event.get("ph") != "X":
            continue
        name = str(event.get("name") or "")
        if not name.startswith("AscendCL@aclrtMemcpy"):
            continue
        try:
            start, dur = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur <= 0:
            continue
        conn = args_value(event, "connection_id", "connection id")
        rows.append({"start_ns": start, "end_ns": start + dur, "connection_id": conn, "name": name})
    rows.sort(key=lambda row: row["start_ns"])
    return rows


def conn_directions(cann_rows, host_rows, pair_window_ns):
    """CANN aclrtMemcpyAsync 事件 ↔ 最近的前序 host API → connection_id 方向。"""
    starts = [row["start_ns"] for row in host_rows]
    mapping = {}
    for cann in cann_rows:
        conn = cann.get("connection_id")
        if conn is None:
            continue
        index = bisect.bisect_right(starts, cann["start_ns"]) - 1
        while index >= 0 and cann["start_ns"] - host_rows[index]["start_ns"] <= pair_window_ns:
            host = host_rows[index]
            async_kind = host.get("async")
            if async_kind is None:
                async_kind = (True if "async" in str(cann.get("name") or "").lower() else
                              (False if "sync" in str(cann.get("name") or "").lower() else None))
            mapping[conn] = {"direction": host["direction"], "host_api": host["name"],
                             "submit_end_ns": max(host["end_ns"], cann["end_ns"]),
                             "host_start_ns": host["start_ns"], "host_end_ns": host["end_ns"],
                             "cann_end_ns": cann["end_ns"], "async": async_kind}
            break
        index = index - 1 if index >= 0 else index
    return mapping


def device_copy_events(events, pnames, conn_map):
    copies = []
    for event in events:
        if not isinstance(event, dict) or event.get("ph") != "X":
            continue
        name = str(event.get("name") or "")
        args = event.get("args")
        if not isinstance(args, dict):
            args = {}
        task_type = task_type_of(event)
        if is_descriptor(name):
            continue
        is_copy = (task_type.lower() == "memcpy"
                   or name.lower() in ("memcpy", "memcpy_async")
                   or (task_type in COPY_TASK_TYPES and "memcpy" in name.lower() and not is_descriptor(name)))
        if not is_copy or "memset" in name.lower():
            continue
        try:
            start, dur = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur <= 0:
            continue
        direction = direction_name(name)
        direction_source = "name" if direction else None
        if not direction:
            for key, value in args.items():
                if norm_key(key) in ("kind", "direction", "dir", "copytype", "copytype"):
                    mapped = direction_name(str(value))
                    if mapped:
                        direction, direction_source = mapped, "args"
                        break
        link = str(args.get("link type") or args.get("link_type") or "").lower()
        transport = str(args.get("transport type") or args.get("transport_type") or "").lower()
        if not direction and ("on_chip" in link or "onchip" in link or transport == "sdma"):
            direction, direction_source = "d2d", "onchip-sdma"
        conn = args.get("connection_id")
        async_kind = None
        if conn is not None and conn in conn_map:
            async_kind = conn_map[conn].get("async")
            if not direction:
                direction = conn_map[conn]["direction"]
                direction_source = "cann-connection"
        copies.append({
            "start_ns": start, "end_ns": start + dur, "duration_ns": dur,
            "name": name, "direction": direction or "unknown",
            "direction_source": direction_source or "unknown",
            "bytes": size_of(args), "stream": args.get("Physic Stream Id") or args.get("stream id"),
            "connection_id": conn, "task_type": task_type,
            "task_id": args.get("Task Id") or args.get("task id"),
            "source": "trace_view.json:device", "device": True,
            "async": async_kind, "memory_type": "unknown",
        })
    copies.sort(key=lambda row: row["start_ns"])
    return copies


def match_host_copies(copies, host_rows, pair_window_ns, conn_map):
    """未匹配到设备事件的 host API 作为 host-only 拷贝补入；已匹配的不重复计数。"""
    used_hosts = set()
    for copy in copies:
        info = conn_map.get(copy.get("connection_id"))
        if info:
            # 只有设备拷贝实际使用了该 connection 映射，才把对应 host API 视为已匹配。
            used_hosts.add((info["host_start_ns"], info["host_end_ns"]))
            copy["queue_wait_ns"] = max(0, copy["start_ns"] - info["submit_end_ns"])
            copy["host_api"] = info["host_api"]
            if copy.get("async") is None:
                copy["async"] = info.get("async")
    device_count = len(copies)
    starts = [copy["start_ns"] for copy in copies]
    matched = set()
    host_only = []
    for host in host_rows:
        if (host["start_ns"], host["end_ns"]) in used_hosts:
            continue
        index = bisect.bisect_left(starts, host["start_ns"])
        chosen = None
        while index < device_count and copies[index]["start_ns"] - host["start_ns"] <= pair_window_ns:
            copy = copies[index]
            if (copy["direction"] == host["direction"] and index not in matched
                    and copy["direction"] != "unknown"):
                chosen = index
                break
            index += 1
        if chosen is not None:
            matched.add(chosen)
            copies[chosen]["queue_wait_ns"] = max(0, copies[chosen]["start_ns"] - host["end_ns"])
            copies[chosen]["host_api"] = host["name"]
            continue
        host_only.append({"start_ns": host["start_ns"], "end_ns": host["end_ns"],
                          "duration_ns": host["end_ns"] - host["start_ns"],
                          "name": host["name"], "direction": host["direction"],
                          "direction_source": "host-api", "bytes": host["bytes"],
                          "stream": None, "connection_id": None, "task_type": None,
                          "source": "trace_view.json:host_api", "device": False,
                          "queue_wait_ns": None, "host_api": host["name"], "task_id": None,
                          "async": host.get("async"), "memory_type": "unknown"})
    copies.extend(host_only)
    copies.sort(key=lambda row: row["start_ns"])


def sidecar_copies(path, degradations):
    if not path:
        return []
    try:
        payload = read_json(path)
    except (OSError, ValueError) as exc:
        degradations.append("读取 --h2d-json 失败（%s）" % exc)
        return []
    rows = payload.get("copies") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        degradations.append("--h2d-json 无 copies 列表，忽略")
        return []
    result = []
    for row in rows:
        if not isinstance(row, dict):
            degradations.append("--h2d-json 含非对象行条目，已跳过")
            continue
        try:
            start = int(round(float(row.get("start_us")) * 1000))
            duration = int(round(float(row.get("duration_us") or row.get("dur_us")) * 1000))
        except (TypeError, ValueError):
            continue
        if duration <= 0:
            continue
        direction = str(row.get("direction") or "unknown").lower()
        if direction not in DIRECTIONS:
            direction = "unknown"
        result.append({"start_ns": start, "end_ns": start + duration,
                       "duration_ns": duration, "name": row.get("name") or "sidecar_copy",
                       "direction": direction, "direction_source": "sidecar",
                       "bytes": int(num(row.get("bytes"))) if num(row.get("bytes")) else None,
                       "stream": row.get("stream"), "connection_id": None, "task_type": None,
                       "source": "h2d-json", "device": False, "queue_wait_ns": None,
                       "task_id": None,
                       "async": row.get("async"), "memory_type": row.get("memory_type") or "unknown"})
    return result


def merge_sidecar(copies, extra, degradations):
    for item in extra:
        candidates = [copy for copy in copies
                      if abs(copy["start_ns"] - item["start_ns"]) <= 1000]
        same = [copy for copy in candidates if copy["direction"] == item["direction"]]
        matched = same[0] if same else None
        if matched is None:
            unknown = [copy for copy in candidates if copy["direction"] == "unknown"]
            if len(unknown) == 1:
                # 同起点唯一 unknown 拷贝：用 sidecar 回填方向与来源。
                matched = unknown[0]
                matched["direction"] = item["direction"]
                matched["direction_source"] = "sidecar"
                matched["source"] += "+sidecar"
            elif len(unknown) > 1:
                for copy in unknown:
                    copy["sidecar_ambiguous"] = True
                item["sidecar_ambiguous"] = True
                degradations.append("sidecar 记录 start=%sus 可匹配 %d 个 unknown 拷贝，方向回填标记歧义"
                                    % (us_str(item["start_ns"]), len(unknown)))
        if matched is not None:
            if not matched.get("bytes") and item.get("bytes"):
                matched["bytes"] = item["bytes"]
                if "+sidecar" not in matched["source"]:
                    matched["source"] += "+sidecar"
            if matched.get("async") is None and item.get("async") is not None:
                matched["async"] = item["async"]
            if matched.get("memory_type") in (None, "unknown") and item.get("memory_type"):
                matched["memory_type"] = item["memory_type"]
            continue
        copies.append(item)
    copies.sort(key=lambda row: row["start_ns"])


# --------------------------------------------------------------------------- #
# 指标
# --------------------------------------------------------------------------- #
def compute_busy(events, pnames, output_dir):
    intervals = []
    for event in events:
        if not isinstance(event, dict) or event.get("ph") != "X":
            continue
        if task_type_of(event) in COMPUTE_TASK_TYPES:
            try:
                start, dur = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
            except (TypeError, ValueError):
                continue
            if dur > 0:
                intervals.append((start, start + dur))
    if intervals:
        return union(intervals)
    path = Path(output_dir) / "kernel_details.csv"
    if path.exists():
        import csv
        try:
            with open(path, encoding="utf-8-sig", errors="replace", newline="") as handle:
                for row in csv.DictReader(handle):
                    if str(row.get("Accelerator Core") or "").strip() not in COMPUTE_TASK_TYPES:
                        continue
                    try:
                        start = parse_ns(row.get("Start Time(us)"))
                        dur = parse_ns(row.get("Duration(us)"))
                    except (TypeError, ValueError):
                        continue
                    if dur > 0:
                        intervals.append((start, start + dur))
        except (OSError, csv.Error):
            pass
    return union(intervals)


def sync_intervals(events, pnames):
    intervals = []
    for event in events:
        if not isinstance(event, dict) or event.get("ph") != "X":
            continue
        if not is_sync(event.get("name")):
            continue
        try:
            start, dur = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur > 0:
            intervals.append((start, start + dur))
    return union(intervals)


def intersect_len(intervals, others):
    if not intervals or not others:
        return 0
    result = 0
    for start, end in intervals:
        for a, b in others:
            result += overlap(start, end, a, b)
    return result


def max_concurrent(rows):
    events = []
    for row in rows:
        events.append((row["start_ns"], 1))
        events.append((row["end_ns"], -1))
    events.sort()
    current = best = 0
    for _time, delta in events:
        current += delta
        best = max(best, current)
    return best


def direction_summary(copies, direction, compute_union, sync_union, free_union=None):
    rows = [copy for copy in copies if copy["direction"] == direction]
    if not rows:
        return {"count": 0, "busy_us": 0.0, "sum_us": 0.0,
                "bytes": None, "bytes_known_count": 0, "bytes_known_pct": 0.0,
                "bandwidth_gbps": None, "sync_pct": None, "compute_overlap_pct": None,
                "queue_wait_p50_us": None, "queue_wait_p90_us": None,
                "streams": [], "contention_ratio": None, "max_concurrent": 0,
                "free_share_pct": None, "async_known_pct": 0.0, "async_true_pct": 0.0,
                "memory_type": "unknown"}
    intervals = [(row["start_ns"], row["end_ns"]) for row in rows]
    merged = union(intervals)
    busy = sum(b - a for a, b in merged)
    sum_dur = sum(row["duration_ns"] for row in rows)
    known = [row for row in rows if row.get("bytes")]
    bytes_total = sum(row["bytes"] for row in known) if known else None
    known_busy = sum(b - a for a, b in union([(row["start_ns"], row["end_ns"]) for row in known])) if known else 0
    bandwidth = (bytes_total * 8.0 / known_busy) if bytes_total and known_busy else None
    sync_hit = intersect_len(merged, sync_union)
    compute_hit = intersect_len(merged, compute_union)
    queues = [row["queue_wait_ns"] for row in rows if row.get("queue_wait_ns") is not None]
    streams = {}
    for row in rows:
        key = str(row.get("stream"))
        slot = streams.setdefault(key, {"stream": row.get("stream"), "count": 0, "busy_us": 0.0})
        slot["count"] += 1
        slot["busy_us"] = ns_to_us(slot["busy_us"] * 1000 + row["duration_ns"])
    return {
        "count": len(rows), "busy_us": ns_to_us(busy), "sum_us": ns_to_us(sum_dur),
        "bytes": bytes_total, "bytes_known_count": len(known),
        "bytes_known_pct": round(len(known) / len(rows) * 100, 2),
        "bandwidth_gbps": round(bandwidth, 3) if bandwidth else None,
        "sync_pct": round(sync_hit / busy * 100, 2) if busy and sync_union else None,
        "compute_overlap_pct": round(compute_hit / busy * 100, 2) if busy and compute_union else None,
        "queue_wait_p50_us": ns_to_us(median(queues)) if queues else None,
        "queue_wait_p90_us": ns_to_us(quantile(queues, 0.9)) if queues else None,
        "streams": sorted(streams.values(), key=lambda item: -item["busy_us"]),
        "contention_ratio": round(sum_dur / busy, 3) if busy else None,
        "max_concurrent": max_concurrent(rows),
        "free_share_pct": round(intersect_len(merged, free_union) / busy * 100, 2)
        if busy and free_union else None,
        "async_known_pct": round(sum(1 for row in rows if row.get("async") is not None) /
                                  len(rows) * 100, 2) if rows else 0.0,
        "async_true_pct": round(sum(1 for row in rows if row.get("async") is True) /
                                 len(rows) * 100, 2) if rows else 0.0,
        "memory_type": "unknown",
    }


def copy_payload(copy):
    payload = {"name": copy["name"], "direction": copy["direction"],
               "direction_source": copy["direction_source"],
               "async": copy.get("async"), "memory_type": copy.get("memory_type", "unknown"),
               "start_us": ns_to_us(copy["start_ns"]), "duration_us": ns_to_us(copy["duration_ns"]),
               "bytes": copy.get("bytes"), "stream": copy.get("stream"),
               "source": copy["source"], "device": copy.get("device")}
    if copy.get("bytes") and copy["duration_ns"]:
        payload["bandwidth_gbps"] = round(copy["bytes"] * 8.0 / copy["duration_ns"], 3)
    for key in ("queue_wait_ns", "host_api", "connection_id", "task_type"):
        if copy.get(key) is not None:
            payload[key.replace("_ns", "_us") if key == "queue_wait_ns" else key] = (
                ns_to_us(copy[key]) if key == "queue_wait_ns" else copy[key])
    evidence = [copy["source"]]
    if copy.get("task_id") is not None:
        evidence.append("%s:Task Id=%s @ %sus" % (copy["source"], copy["task_id"],
                                                  us_str(copy["start_ns"])))
    elif copy.get("connection_id") is not None:
        evidence.append("%s:connection_id=%s @ %sus" % (copy["source"], copy["connection_id"],
                                                       us_str(copy["start_ns"])))
    else:
        evidence.append("%s:%s @ %sus" % (copy["source"], copy["name"], us_str(copy["start_ns"])))
    payload["evidence"] = evidence
    return payload


def window_payload(window, copies, compute_union, sync_union, top):
    rows = [copy for copy in copies if overlap(window["start_ns"], window["end_ns"],
                                               copy["start_ns"], copy["end_ns"]) > 0]
    duration = window["end_ns"] - window["start_ns"]
    clipped = []
    for copy in rows:
        start = max(window["start_ns"], copy["start_ns"])
        end = min(window["end_ns"], copy["end_ns"])
        item = dict(copy)
        item["start_ns"], item["end_ns"] = start, end
        item["duration_ns"] = end - start
        clipped.append(item)
    copy_intervals = [(copy["start_ns"], copy["end_ns"]) for copy in clipped]
    copy_busy = sum(b - a for a, b in union(copy_intervals))
    summary = {}
    for direction in DIRECTIONS:
        summary[direction] = direction_summary(clipped, direction, compute_union, sync_union,
                                               [(window["start_ns"], window["end_ns"])])
    top_copies = sorted(rows, key=lambda copy: -copy["duration_ns"])[:top]
    dirs = [copy["direction"] for copy in rows]
    unknown_pct = round(dirs.count("unknown") / len(rows) * 100, 2) if rows else 0.0
    return {"directions": summary, "copy_count": len(rows),
            "copy_busy_us": ns_to_us(copy_busy),
            "copy_free_share_pct": round(copy_busy / duration * 100, 2) if duration else 0.0,
            "direction_unknown_pct": unknown_pct,
            "top_copies": [copy_payload(copy) for copy in top_copies]}


def build_env(capture, output_dir, trace_path, free_json, sidecar_json, steps, windows,
              window_source, copies, compute_union, sync_union, degradations, messages,
              notes, rank, top, min_bytes, pair_window_us):
    filtered = [copy for copy in copies
                if not min_bytes or (copy.get("bytes") or 0) >= min_bytes]
    free_union = union([(window["start_ns"], window["end_ns"]) for window in windows])
    summary = {direction: direction_summary(filtered, direction, compute_union, sync_union, free_union)
               for direction in DIRECTIONS}
    for window in windows:
        window["h2d_bottleneck"] = window_payload(window, filtered, compute_union, sync_union, top)
    all_dirs = [copy["direction"] for copy in copies]
    unknown_pct = round(all_dirs.count("unknown") / len(copies) * 100, 2) if copies else 0.0
    bytes_known = sum(1 for copy in copies if copy.get("bytes"))
    bytes_known_pct = round(bytes_known / len(copies) * 100, 2) if copies else 0.0
    counters = {"copies": len(copies), "filtered": len(filtered),
                "h2d": summary["h2d"]["count"], "d2h": summary["d2h"]["count"],
                "d2d": summary["d2d"]["count"], "unknown": summary["unknown"]["count"],
                "free_windows": len(windows), "device_copies": sum(1 for c in copies if c.get("device"))}
    confidence = "high"
    critical_dirs = [summary[direction] for direction in ("h2d", "d2h")
                     if summary[direction]["count"]]
    critical_bytes_unknown = any(item["bytes_known_pct"] < 50 for item in critical_dirs)
    if not copies:
        confidence = "low"
    elif unknown_pct > 20 or bytes_known_pct < 50 or critical_bytes_unknown:
        confidence = "medium"
    if unknown_pct > 50:
        confidence = "low"
    if any("失败" in item or "不匹配" in item for item in degradations):
        confidence = "medium" if CONF_RANK.get(confidence, 0) > CONF_RANK["medium"] else confidence
    findings = []
    if not copies:
        findings.append({"severity": "high", "metric": "copies", "rule": "no_copy",
                         "recommendation": "未发现 H2D/D2H/D2D 拷贝事件，无法定位拷贝瓶颈",
                         "evidence": str(trace_path)})
    if unknown_pct >= 20:
        findings.append({"severity": "medium", "metric": "direction_unknown",
                         "rule": "unknown_direction_high",
                         "recommendation": "%.2f%% 拷贝无方向证据，未计入 H2D/D2H；建议补 connection/API 关联"
                                           % unknown_pct, "evidence": "direction_source"})
    if copies and bytes_known_pct < 50:
        findings.append({"severity": "low", "metric": "bytes_known", "rule": "size_unknown",
                         "recommendation": "仅 %.2f%% 拷贝有字节数；H2D/D2H 带宽留空，不伪造"
                                           % bytes_known_pct, "evidence": "size(Byte)"})
    for direction in ("h2d", "d2h"):
        item = summary[direction]
        if item["count"] and item["bytes_known_pct"] < 50:
            findings.append({"severity": "low", "metric": "%s_bytes" % direction,
                             "rule": "direction_size_unknown",
                             "recommendation": "%s 拷贝 bytes 已知率 %.2f%%，带宽/字节结论受限"
                                               % (direction.upper(), item["bytes_known_pct"]),
                             "evidence": "size(Byte)"})
    for direction in ("h2d", "d2h"):
        item = summary[direction]
        if item["count"] and item.get("sync_pct") is not None and item["sync_pct"] >= 50:
            findings.append({"severity": "medium", "metric": "%s_sync" % direction,
                             "rule": "sync_copy_high",
                             "recommendation": "%s 拷贝有 %.2f%% 与 synchronize 重叠，优先检查同步/异步 API"
                                               % (direction.upper(), item["sync_pct"]),
                             "evidence": "sync_intervals"})
        if item["count"] and item.get("queue_wait_p90_us") is not None and item["queue_wait_p90_us"] > 100:
            findings.append({"severity": "low", "metric": "%s_queue" % direction,
                             "rule": "queue_wait_high",
                             "recommendation": "%s queue wait p90 %.3fus，检查下发/引擎排队"
                                               % (direction.upper(), item["queue_wait_p90_us"]),
                             "evidence": "host_api"})
        if item["count"] and item.get("contention_ratio") and item["contention_ratio"] > 1.2:
            findings.append({"severity": "low", "metric": "%s_contention" % direction,
                             "rule": "copy_engine_contention",
                             "recommendation": "%s sum/busy=%.2f，同向拷贝存在并发/排队"
                                               % (direction.upper(), item["contention_ratio"]),
                             "evidence": "streams"})
    if windows and summary["h2d"].get("free_share_pct") is not None:
        h2d_share = summary["h2d"]["free_share_pct"]
        if h2d_share >= 50:
            findings.append({"severity": "low", "metric": "h2d_in_free", "rule": "copy_in_free",
                             "recommendation": "H2D 有 %.1f%% 的 busy 落在 Free 窗口，属于 host 预取/等待拷贝"
                                               % h2d_share, "evidence": "free_windows"})
    if windows:
        summary_text = ("共 %d 个 Free 窗口、%d 笔拷贝；H2D %d（%.3fms，bytes known %d）、"
                        "D2H %d、D2D %d、unknown %d（%.2f%%）；bytes known %.2f%%")
        summary_text %= (len(windows), len(copies), summary["h2d"]["count"],
                         summary["h2d"]["busy_us"] / 1000.0,
                         summary["h2d"]["bytes_known_count"], summary["d2h"]["count"],
                         summary["d2d"]["count"], summary["unknown"]["count"],
                         unknown_pct, bytes_known_pct)
    else:
        summary_text = ("未得到 Free 窗口；全局 %d 笔拷贝，H2D %d、D2H %d、D2D %d、unknown %d"
                        % (len(copies), summary["h2d"]["count"], summary["d2h"]["count"],
                           summary["d2d"]["count"], summary["unknown"]["count"]))
    return {
        "skill": SKILL_NAME, "schema_version": SCHEMA_VERSION,
        "inputs": {"capture": str(output_dir), "trace": str(trace_path),
                   "free_windows_json": str(free_json) if free_json else None,
                   "h2d_json": str(sidecar_json) if sidecar_json else None,
                   "rank": rank, "pair_top": top, "min_bytes": min_bytes},
        "steps": [{"id": step["id"], "start_us": ns_to_us(step["start_ns"]),
                   "end_us": ns_to_us(step["end_ns"]), "start_ns": step["start_ns"],
                   "end_ns": step["end_ns"]} for step in steps],
        "free_windows": windows,
        "copy_summary": summary,
        "top_copies": [copy_payload(copy) for copy in sorted(filtered, key=lambda c: -c["duration_ns"])[:top]],
        "findings": findings, "summary": summary_text,
        "data_quality": {"sidecars": notes, "messages": messages, "degraded": degradations,
                         "confidence": confidence,
                         "window_source": window_source,
                         "counters": counters,
                         "direction_unknown_pct": unknown_pct,
                         "bytes_known_pct": bytes_known_pct,
                         "sync_available": bool(sync_union),
                         "compute_overlap_available": bool(compute_union),
                         "pair_window_us": pair_window_us},
    }


# --------------------------------------------------------------------------- #
# 渲染
# --------------------------------------------------------------------------- #
def render_markdown(env, top=10):
    dq = env["data_quality"]

    def esc(value):
        return html.escape(str(value))

    lines = ["# H2D/D2H 拷贝瓶颈", "", esc(env["summary"]), "", "| 指标 | 值 |", "|---|---|"]
    lines.append("| 窗口来源 | %s |" % esc(dq.get("window_source")))
    lines.append("| 置信度 | %s |" % esc(dq["confidence"]))
    lines.append("| 方向 unknown | %.2f%% |" % dq["direction_unknown_pct"])
    lines.append("| bytes known | %.2f%% |" % dq["bytes_known_pct"])
    lines += ["", "## 方向汇总", "",
              "| 方向 | count | busy(ms) | bytes | bandwidth(Gbps) | sync% | compute overlap% | "
              "queue p90(µs) | contention | free% | streams |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
    for direction in DIRECTIONS:
        item = env["copy_summary"][direction]
        lines.append("| %s | %d | %.3f | %s | %s | %s | %s | %s | %s | %s | %d |" % (
            direction, item["count"], item["busy_us"] / 1000.0,
            item["bytes"] if item["bytes"] is not None else "-",
            item["bandwidth_gbps"] if item["bandwidth_gbps"] is not None else "-",
            item["sync_pct"] if item["sync_pct"] is not None else "-",
            item["compute_overlap_pct"] if item["compute_overlap_pct"] is not None else "-",
            item["queue_wait_p90_us"] if item["queue_wait_p90_us"] is not None else "-",
            item["contention_ratio"] if item["contention_ratio"] is not None else "-",
            item["free_share_pct"] if item.get("free_share_pct") is not None else "-",
            len(item["streams"])))
    ranked = sorted(env["free_windows"],
                    key=lambda w: -(w.get("h2d_bottleneck") or {}).get("copy_busy_us", 0))
    lines += ["", "## 窗口 Top %d（按拷贝 busy）" % top, "",
              "| id | step | wall(µs) | H2D count | H2D busy(µs) | D2H count | copy/free% | unknown% |",
              "|---|---|---|---|---|---|---|---|"]
    for window in ranked[:top]:
        body = window.get("h2d_bottleneck") or {}
        h2d = (body.get("directions") or {}).get("h2d", {})
        d2h = (body.get("directions") or {}).get("d2h", {})
        lines.append("| %s | %s | %.1f | %d | %.1f | %d | %.2f | %.2f |" % (
            esc(window.get("id")), esc(window.get("step")), window.get("duration_us", 0),
            h2d.get("count", 0), h2d.get("busy_us", 0), d2h.get("count", 0),
            body.get("copy_free_share_pct", 0), body.get("direction_unknown_pct", 0)))
    lines += ["", "## 拷贝 Top", "",
              "| direction | start(µs) | dur(µs) | bytes | bandwidth(Gbps) | stream | source |",
              "|---|---|---|---|---|---|---|"]
    for copy in env["top_copies"][:top]:
        lines.append("| %s | %.1f | %.3f | %s | %s | %s | %s |" % (
            esc(copy["direction"]), copy["start_us"], copy["duration_us"],
            copy["bytes"] if copy.get("bytes") is not None else "-",
            copy.get("bandwidth_gbps", "-"), esc(copy.get("stream", "-")),
            esc(copy["source"])))
    if dq["degraded"]:
        lines += ["", "## 降级", ""] + ["- %s" % esc(item) for item in dq["degraded"]]
    return "\n".join(lines) + "\n"


def render_html(env, css, top=50):
    dq = env["data_quality"]

    def esc(value):
        return html.escape(str(value))

    rows = []
    for direction in DIRECTIONS:
        item = env["copy_summary"][direction]
        rows.append("<tr><td>%s</td><td>%d</td><td>%.3f</td><td>%s</td><td>%s</td>"
                    "<td>%s</td><td>%s</td><td>%s</td></tr>" % (
                        esc(direction), item["count"], item["busy_us"] / 1000.0,
                        item["bytes"] if item["bytes"] is not None else "-",
                        item["bandwidth_gbps"] if item["bandwidth_gbps"] is not None else "-",
                        item["sync_pct"] if item["sync_pct"] is not None else "-",
                        item["compute_overlap_pct"] if item["compute_overlap_pct"] is not None else "-",
                        item["contention_ratio"] if item["contention_ratio"] is not None else "-"))
    degraded = "".join("<li>%s</li>" % esc(item) for item in dq["degraded"]) or "<li>无</li>"
    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>H2D/D2H 拷贝瓶颈</title><style>%s</style></head><body>
<div class="page on"><h1>H2D/D2H 拷贝瓶颈</h1>
<div class="sect"><p class="title-line">%s</p>
<p class="sem">窗口来源：%s；置信度：%s；方向 unknown %.2f%%；bytes known %.2f%%</p></div>
<div class="sect"><h3>方向汇总</h3><table>
<tr><th>方向</th><th>count</th><th>busy(ms)</th><th>bytes</th><th>bandwidth(Gbps)</th>
<th>sync%%</th><th>compute overlap%%</th><th>contention</th></tr>%s</table></div>
<div class="sect"><h3>降级说明</h3><ul>%s</ul></div>
</div></body></html>""" % (css, esc(env["summary"]), esc(dq.get("window_source")),
                          esc(dq["confidence"]), dq["direction_unknown_pct"],
                          dq["bytes_known_pct"], "".join(rows), degraded)


def load_css():
    path = Path(__file__).resolve().parents[1] / "assets" / "report.css"
    if path.exists():
        return path.read_text(encoding="utf-8")
    return "body{font-family:sans-serif;margin:20px}"


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def analyse_capture(path, free_windows_json=None, sidecar_json=None, rank=None,
                    pair_window_us=2000, top=10, min_bytes=0):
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
    for name in ("trace_view.json", "kernel_details.csv", "task_time.csv",
                 "operator_details.csv"):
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
    windows = None
    window_source = None
    if free_windows_json:
        windows, window_source = load_free_windows(free_windows_json, output_dir,
                                                   trace_path, degradations)
        if windows is not None:
            notes.append(Path(free_windows_json).name)
    if windows is None:
        windows, window_source = derive_windows(events, pnames, steps, degradations, messages)

    host_rows = host_copy_events(events, pnames)
    cann_rows = cann_copy_events(events, pnames)
    pair_window_ns = int(round(pair_window_us * 1000.0))
    conn_map = conn_directions(cann_rows, host_rows, pair_window_ns)
    copies = device_copy_events(events, pnames, conn_map)
    match_host_copies(copies, host_rows, pair_window_ns, conn_map)
    if sidecar_json:
        merge_sidecar(copies, sidecar_copies(sidecar_json, degradations), degradations)
        notes.append(Path(sidecar_json).name)
    if not copies:
        degradations.append("未发现 H2D/D2H/D2D 拷贝事件")

    compute_union = compute_busy(events, pnames, output_dir)
    sync_union = sync_intervals(events, pnames)
    env = build_env(str(path), output_dir, trace_path, free_windows_json,
                    sidecar_json, steps, windows, window_source, copies,
                    compute_union, sync_union, degradations, messages, notes,
                    rank, top, min_bytes, pair_window_us)
    env["inputs"]["detected_rank"] = detected_rank
    return env


def main(argv=None):
    parser = argparse.ArgumentParser(description="Free 窗口 H2D/D2H 拷贝瓶颈")
    parser.add_argument("capture")
    parser.add_argument("--free-windows-json")
    parser.add_argument("--h2d-json")
    parser.add_argument("--json")
    parser.add_argument("--out-html")
    parser.add_argument("--rank", type=int, default=None)
    parser.add_argument("--pair-window-us", type=float, default=2000)
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument("--min-bytes", type=int, default=0)
    args = parser.parse_args(argv)
    try:
        env = analyse_capture(args.capture, args.free_windows_json, args.h2d_json,
                              args.rank, args.pair_window_us, args.top, args.min_bytes)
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
