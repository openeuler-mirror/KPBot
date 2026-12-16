#!/usr/bin/env python3
"""T5-10：下发瓶颈窗口定位（enqueue/launch/dequeue、host API、acl_thread、graph replay）。

数据来源：
  - db: CANN_API / PYTORCH_API / TASK / CONNECTION_IDS（connectionId 唯一时配对 launch→task）
  - trace: async_task_queue flow（enqueue→dequeue）、Node@launch（fallback）、graph replay 事件
  - 不与 H2D/通信重复计：memcpy/通信 API 从 launch 延迟中排除并单独计数

用法:
  dispatch_bottleneck.py <capture> [--rank N] [--free-windows-json PATH]
                         [--meta PATH] [--json OUT] [--out-html OUT]
                         [--match-tol-us 2000] [--slow-us 50] [--p95-warn-us 100] [--top 20]
"""

import argparse
import bisect
import html
import json
import re
import sqlite3
import sys
from pathlib import Path

SCHEMA_VERSION = 1
SKILL_NAME = "kptools-ascend-profiling-dispatch-bottleneck"
LAUNCH_HINTS = ("node@launch", "launchkernel", "aclrtlaunchkernelwithhostargs")
GRAPH_HINTS = ("graph_task", "capturetask", "aclmdlriexecuteasync", "graph replay")
MEMCPY_HINTS = ("memcpy", "host_to_device", "device_to_host", "h2d", "d2h")
COMM_HINTS = ("hccl", "hcom", "allreduce", "allgather", "broadcast")
SYNC_HINTS = ("synchronize", "streamwaitevent", "recordevent", "waitevent")
AI_TASK_TYPES = {"AI_CORE", "AI_VECTOR_CORE", "MIX_AIC", "MIX_AIV", "AI_CPU", "DSA_SQE"}
COPY_TASK_TYPES = {"SDMA_SQE", "PCIE_DMA_SQE"}


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def fnum(value):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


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


def pick_db(output_dir, rank):
    dbs = sorted(Path(output_dir).glob("ascend_pytorch_profiler_*.db"))
    if not dbs:
        return None
    if rank is not None:
        for db in dbs:
            if db.stem.endswith("_%s" % rank):
                return db
        return None
    return dbs[0]


def db_rank(db_path):
    if not db_path:
        return None
    marker = db_path.stem.rsplit("_", 1)[-1]
    return int(marker) if re.fullmatch(r"\d+", marker) else None


def steps_from_trace(events):
    steps = {}
    for event in events:
        if not isinstance(event, dict) or event.get("ph") != "X":
            continue
        name = str(event.get("name") or "")
        if not name.startswith("ProfilerStep#"):
            continue
        try:
            steps[int(name.split("#", 1)[1])] = parse_ns(event.get("ts"))
        except (IndexError, ValueError, TypeError):
            continue
    return steps


def steps_from_db(db_path):
    steps = {}
    if not db_path or not Path(db_path).exists():
        return steps
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
        for sid, start in con.execute("SELECT id,startNs FROM STEP_TIME"):
            steps[int(sid)] = int(start)
        con.close()
    except (sqlite3.Error, TypeError, ValueError):
        pass
    return steps


def step_of(timestamp_ns, steps):
    if not steps:
        return None
    ids = sorted(steps)
    starts = [steps[sid] for sid in ids]
    pos = bisect.bisect_right(starts, timestamp_ns) - 1
    return ids[max(0, pos)] if ids else None


def overlap_ns(a_start, a_end, b_start, b_end):
    return max(0, min(a_end, b_end) - max(a_start, b_start))


def overlap_ratio(interval, intervals):
    if not intervals:
        return None
    start, end = interval
    total = 0
    for a, b in intervals:
        if a >= end:
            break
        total += overlap_ns(start, end, a, b)
    return round(min(1.0, total / max(1, end - start)), 4)


def pcts(values, negative=False):
    empty = {"samples": 0, "p50_us": None, "p90_us": None, "p95_us": None,
             "p99_us": None, "max_us": None, "negative_ratio": 0.0}
    data = sorted(values)
    if not data:
        return dict(empty)
    negatives = sum(1 for value in data if value < 0)
    if not negative:
        data = [value for value in data if value >= 0]
        if not data:
            empty["negative_ratio"] = 1.0
            return empty

    def pick(ratio):
        return round(data[min(len(data) - 1, int(round((len(data) - 1) * ratio)))], 3)

    return {"samples": len(data), "p50_us": pick(0.5), "p90_us": pick(0.9),
            "p95_us": pick(0.95), "p99_us": pick(0.99),
            "max_us": round(data[-1], 3),
            "negative_ratio": round(negatives / max(1, negatives + len(data)), 4)}


def api_category(name):
    low = str(name or "").lower()
    if any(hint in low for hint in MEMCPY_HINTS):
        return "memcpy"
    if any(hint in low for hint in COMM_HINTS):
        return "comm"
    if any(hint in low for hint in SYNC_HINTS):
        return "sync"
    if "capturetask" in low or "graph_task" in low:
        return "graph_capture"
    if low == "launch" or "launchkernel" in low or "aclmdlriexecuteasync" in low:
        return "launch"
    return "other"


# --------------------------------------------------------------------------- #
# db 证据
# --------------------------------------------------------------------------- #
def load_db(db_path, degradations):
    result = {"present": False, "apis": [], "pytorch": [], "tasks": [], "steps": {},
              "step_span": None, "path": Path(db_path).name if db_path else None}
    if not db_path or not Path(db_path).exists():
        return result
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
        tables = {row[0] for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if "STEP_TIME" in tables:
            spans = []
            for sid, start, end in con.execute("SELECT id,startNs,endNs FROM STEP_TIME"):
                try:
                    result["steps"][int(sid)] = int(start)
                    spans.append((int(start), int(end)))
                except (TypeError, ValueError):
                    pass
            if spans:
                result["step_span"] = (min(a for a, _ in spans), max(b for _, b in spans))
        strings = {}
        if "STRING_IDS" in tables:
            for sid, value in con.execute("SELECT id,value FROM STRING_IDS"):
                strings[sid] = value
                strings[str(sid)] = value
        if "CANN_API" in tables:
            for start, end, tid, conn, name in con.execute(
                    "SELECT startNs,endNs,globalTid,connectionId,name FROM CANN_API"):
                try:
                    start, end = int(start), int(end)
                except (TypeError, ValueError):
                    continue
                if result["step_span"] and not (result["step_span"][0] <= start <= result["step_span"][1]):
                    continue
                name = strings.get(name, str(name))
                result["apis"].append({
                    "name": str(name), "start_ns": start, "end_ns": end,
                    "duration_us": round((end - start) / 1000.0, 3),
                    "tid": tid, "conn": conn, "category": api_category(name)})
        if "PYTORCH_API" in tables:
            for start, end, tid, name in con.execute(
                    "SELECT startNs,endNs,globalTid,name FROM PYTORCH_API"):
                try:
                    start, end = int(start), int(end)
                except (TypeError, ValueError):
                    continue
                if result["step_span"] and not (result["step_span"][0] <= start <= result["step_span"][1]):
                    continue
                resolved = re.sub(r" at 0x[0-9a-fA-F]+", "", str(strings.get(name, name)))
                if resolved.startswith("ProfilerStep"):
                    continue
                result["pytorch"].append({
                    "name": resolved, "start_ns": start, "end_ns": end,
                    "duration_us": round((end - start) / 1000.0, 3), "tid": tid,
                    "leaf": True})
        if "TASK" in tables:
            for start, end, conn in con.execute(
                    "SELECT startNs,endNs,connectionId FROM TASK"):
                try:
                    start, end = int(start), int(end)
                except (TypeError, ValueError):
                    continue
                if end <= start:
                    continue
                result["tasks"].append({"start_ns": start, "end_ns": end, "conn": conn})
        con.close()
        result["present"] = True
    except sqlite3.Error as exc:
        degradations.append("读取 %s 失败（%s）" % (Path(db_path).name, exc))
    result["apis"].sort(key=lambda item: (item["start_ns"], item["name"]))
    result["pytorch"].sort(key=lambda item: (item["start_ns"], item["name"]))
    by_tid = {}
    for item in result["pytorch"]:
        by_tid.setdefault(item.get("tid"), []).append(item)
    for items in by_tid.values():
        items.sort(key=lambda item: (item["start_ns"], -item["end_ns"]))
        stack = []
        for item in items:
            while stack and item["start_ns"] >= stack[-1]["end_ns"]:
                stack.pop()
            if stack and item["end_ns"] <= stack[-1]["end_ns"]:
                stack[-1]["leaf"] = False
            stack.append(item)
    result["tasks"].sort(key=lambda item: item["start_ns"])
    return result


def pair_db_launches(apis, tasks, tol_ns, degradations):
    by_conn = {}
    for task in tasks:
        if task["conn"] is not None:
            by_conn.setdefault(task["conn"], []).append(task)
    windows = []
    counts = {"launch_apis": 0, "paired": 0, "no_conn": 0, "no_task": 0,
              "shared_conn": 0, "out_of_tol": 0}
    for api in apis:
        if api["category"] != "launch":
            continue
        counts["launch_apis"] += 1
        conn = api["conn"]
        if conn is None:
            counts["no_conn"] += 1
            continue
        candidates = by_conn.get(conn) or []
        if not candidates:
            counts["no_task"] += 1
            continue
        if len(candidates) > 1:
            counts["shared_conn"] += 1
            continue
        task = candidates[0]
        latency_us = (task["start_ns"] - api["start_ns"]) / 1000.0
        if abs(latency_us) > tol_ns / 1000.0:
            counts["out_of_tol"] += 1
            continue
        windows.append({
            "source": "db", "api_name": api["name"], "category": api["category"],
            "api_start_ns": api["start_ns"], "api_end_ns": api["end_ns"],
            "api_duration_us": api["duration_us"], "task_start_ns": task["start_ns"],
            "latency_us": round(latency_us, 3), "conn": conn, "tid": api["tid"],
        })
        counts["paired"] += 1
    return windows, counts


# --------------------------------------------------------------------------- #
# trace 证据
# --------------------------------------------------------------------------- #
def load_trace(trace_path, degradations):
    result = {"present": False, "flows": [], "launches": {}, "tasks": [],
              "graph_events": 0, "computing": [],
              "steps": {}, "step_span": None,
              "queue_depth": {"max": 0, "mean": 0.0}}
    if not trace_path.exists():
        return result
    try:
        events = read_json(trace_path)
    except (OSError, ValueError) as exc:
        degradations.append("解析 trace_view.json 失败（%s）" % exc)
        return result
    if not isinstance(events, list):
        degradations.append("trace_view.json 不是事件数组，queue/thread/graph 信息不可用")
        return result
    usable = [event for event in events if isinstance(event, dict)]
    if len(usable) < len(events):
        degradations.append("trace_view.json 含 %d 个非对象元素，已跳过" % (len(events) - len(usable)))
        events = usable

    def event_args(event):
        args = event.get("args")
        return args if isinstance(args, dict) else {}

    pnames = {}
    for event in events:
        if event.get("ph") == "M" and event.get("name") == "process_name":
            pnames[event.get("pid")] = str(event_args(event).get("name") or "")
    oa = {pid for pid, name in pnames.items() if name == "Overlap Analysis"}
    hw = {pid for pid, name in pnames.items() if name == "Ascend Hardware"}
    cann = {pid for pid, name in pnames.items() if name == "CANN"}
    starts, ends = {}, {}
    pending = []
    for event in events:
        ph = event.get("ph")
        if ph not in ("s", "f") or event.get("cat") != "async_task_queue":
            continue
        try:
            timestamp = parse_ns(event.get("ts"))
        except (TypeError, ValueError):
            continue
        if ph == "s":
            starts.setdefault(event.get("id"), []).append((timestamp, event.get("tid")))
        else:
            ends.setdefault(event.get("id"), []).append(timestamp)
    for flow_id, entries in starts.items():
        entry_times = sorted(entries)
        finish = sorted(ends.get(flow_id) or [])
        index = 0
        for start, tid in entry_times:
            while index < len(finish) and finish[index] < start:
                index += 1
            if index < len(finish):
                result["flows"].append({"start_ns": start, "end_ns": finish[index],
                                        "latency_us": round((finish[index] - start) / 1000.0, 3),
                                        "tid": tid})
                index += 1
    for event in events:
        if event.get("ph") != "X":
            continue
        name = str(event.get("name") or "").strip()
        low = name.lower()
        pid = event.get("pid")
        try:
            start = parse_ns(event.get("ts"))
            end = start + parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if pid in oa:
            if name == "Computing":
                result["computing"].append((start, end))
            continue
        if any(hint in low for hint in GRAPH_HINTS):
            result["graph_events"] += 1
        if low in ("node@launch",):
            item = event_args(event).get("item_id")
            if item:
                result["launches"].setdefault(str(item), []).append(start)
        if pid in hw:
            task_type = str(event_args(event).get("Task Type") or "")
            if task_type in AI_TASK_TYPES or task_type in COPY_TASK_TYPES or \
                    low.startswith(("hcom", "allreduce", "allgather")):
                result["tasks"].append({"name": name, "start_ns": start,
                                        "end_ns": end, "task_type": task_type})
    result["computing"].sort()
    result["tasks"].sort(key=lambda item: item["start_ns"])
    result["steps"] = steps_from_trace(events)
    spans = []
    for event in events:
        if event.get("ph") != "X":
            continue
        if not str(event.get("name") or "").startswith("ProfilerStep#"):
            continue
        try:
            start = parse_ns(event.get("ts"))
            spans.append((start, start + parse_ns(event.get("dur"))))
        except (TypeError, ValueError):
            continue
    if spans:
        result["step_span"] = (min(a for a, _ in spans), max(b for _, b in spans))
        lo, hi = result["step_span"]
        result["flows"] = [flow for flow in result["flows"] if lo <= flow["start_ns"] <= hi]
        result["tasks"] = [task for task in result["tasks"] if lo <= task["start_ns"] <= hi]
        result["launches"] = {name: [ts for ts in values if lo <= ts <= hi]
                              for name, values in result["launches"].items()}
        result["launches"] = {name: values for name, values in result["launches"].items() if values}
    # 队列深度与 flow 使用同一有效时间窗（step 过滤后再统计），
    # 避免 step 外积压抬高 max/mean。
    for flow in result["flows"]:
        pending.append((flow["start_ns"], 1))
        pending.append((flow["end_ns"], -1))
    if pending:
        pending.sort()
        current = peak = 0
        total_time = 0
        weighted = 0
        last = pending[0][0]
        for timestamp, delta in pending:
            weighted += current * (timestamp - last)
            total_time += timestamp - last
            current += delta
            peak = max(peak, current)
            last = timestamp
        result["queue_depth"] = {"max": peak,
                                 "mean": round(weighted / total_time, 3) if total_time else 0.0}
    result["present"] = bool(events)
    return result


def pair_trace_launches(trace, tol_ns):
    windows = []
    matched = 0
    excluded = 0
    for task in trace["tasks"]:
        # 与 DB 路径口径一致：拷贝/通信任务不进入 launch 延迟统计。
        if task["task_type"] in COPY_TASK_TYPES or \
                api_category(task["name"]) in ("comm", "memcpy"):
            excluded += 1
            continue
        candidates = trace["launches"].get(task["name"]) or []
        best = None
        for index, timestamp in enumerate(candidates):
            delta = task["start_ns"] - timestamp
            if -tol_ns <= delta <= tol_ns and (best is None or abs(delta) < abs(best[1])):
                best = (index, delta, timestamp)
        if best is None:
            continue
        matched += 1
        windows.append({
            "source": "trace", "api_name": "Node@launch", "category": "launch",
            "api_start_ns": best[2], "api_end_ns": best[2],
            "api_duration_us": None, "task_start_ns": task["start_ns"],
            "latency_us": round(best[1] / 1000.0, 3), "conn": None, "tid": None,
            "task_name": task["name"],
        })
    return windows, {"tasks": len(trace["tasks"]), "matched": matched,
                     "launches": sum(len(v) for v in trace["launches"].values()),
                     "excluded_copy_comm": excluded}


# --------------------------------------------------------------------------- #
# 模式 / Free 窗口
# --------------------------------------------------------------------------- #
def detect_mode(trace, meta_path, degradations):
    meta = {}
    if meta_path:
        try:
            data = read_json(meta_path)
            if isinstance(data, dict):
                meta = data
        except (OSError, ValueError) as exc:
            degradations.append("读取 --meta 失败（%s）" % exc)
    if isinstance(meta.get("mode"), str):
        return {"value": meta["mode"].lower(), "source": str(meta_path)}
    if meta.get("eager") is True:
        return {"value": "eager", "source": str(meta_path)}
    if meta.get("graph") is True:
        return {"value": "graph", "source": str(meta_path)}
    if trace["graph_events"] > 0:
        return {"value": "graph", "source": "trace_view.json:graph_events"}
    if trace["launches"]:
        return {"value": "eager", "source": "trace_view.json:Node@launch"}
    return {"value": "unknown", "source": None}


def load_free_windows(path, degradations):
    if not path:
        return []
    try:
        data = read_json(path)
    except (OSError, ValueError) as exc:
        degradations.append("读取 --free-windows-json 失败（%s），不做 Free 标注" % exc)
        return []
    windows = data.get("free_windows") if isinstance(data, dict) else data
    result = []
    for index, window in enumerate(windows or []):
        if not isinstance(window, dict):
            continue
        try:
            start = int(window.get("start_ns")) if window.get("start_ns") is not None \
                else parse_ns(window.get("start_us"))
            end = int(window.get("end_ns")) if window.get("end_ns") is not None \
                else parse_ns(window.get("end_us"))
        except (TypeError, ValueError):
            continue
        if end <= start:
            continue
        result.append({"id": window.get("id") or ("free-%04d" % (index + 1)),
                       "start_ns": start, "end_ns": end})
    result.sort(key=lambda item: (item["start_ns"], item["end_ns"]))
    return result


# --------------------------------------------------------------------------- #
# 分析
# --------------------------------------------------------------------------- #
def summarise_windows(windows, trace, flows, db_info, steps, slow_us, top):
    latency = [window["latency_us"] for window in windows]
    api_durations = [window["api_duration_us"] for window in windows
                     if window.get("api_duration_us") is not None]
    queue = [flow["latency_us"] for flow in flows]
    hidden = 0
    valid_overlaps = 0
    for window in windows:
        window["step"] = step_of(window["api_start_ns"], steps)
        window["window_start_ns"] = min(window["api_start_ns"], window["task_start_ns"])
        window["window_end_ns"] = max(window["api_start_ns"], window["task_start_ns"])
        overlap = overlap_ratio((window["window_start_ns"], window["window_end_ns"]),
                                trace["computing"])
        window["overlap_ratio"] = overlap
        if overlap is not None:
            valid_overlaps += 1
            if overlap >= 0.5:
                hidden += 1
        window["blocked"] = abs(window["latency_us"]) > slow_us
        window["confidence"] = ("high" if window["source"] == "db"
                                else ("medium" if window["source"] == "trace" else "low"))
        window["evidence"] = ["%s:launch" % window["source"]]
    ranked = sorted(windows, key=lambda item: (-abs(item["latency_us"]), item.get("api_name", "")))
    by_api = {}
    for window in windows:
        entry = by_api.setdefault(window["api_name"], {"api": window["api_name"],
                                                       "count": 0, "total_us": 0.0})
        entry["count"] += 1
        entry["total_us"] += abs(window["latency_us"])
    by_api_list = sorted(by_api.values(), key=lambda item: -item["total_us"])
    for entry in by_api_list:
        entry["total_us"] = round(entry["total_us"], 3)
    steps_summary = {}
    for window in windows:
        key = window.get("step")
        if key is None:
            continue
        entry = steps_summary.setdefault(key, {"step": key, "values": []})
        entry["values"].append(window["latency_us"])
    step_list = []
    for key in sorted(steps_summary):
        stats = pcts(steps_summary[key]["values"])
        step_list.append({"step": key, "count": stats["samples"],
                          "p50_us": stats["p50_us"], "p95_us": stats["p95_us"],
                          "max_us": stats["max_us"],
                          "negative_ratio": stats["negative_ratio"]})
    excluded = {}
    for api in db_info.get("apis", []):
        if api["category"] == "launch":
            continue
        excluded[api["category"]] = excluded.get(api["category"], 0) + 1
    host_api = {}
    pytorch_events = [api for api in db_info.get("pytorch", []) if api.get("leaf", True)]
    if not pytorch_events:
        pytorch_events = db_info.get("pytorch", [])
    for api in pytorch_events:
        entry = host_api.setdefault(api["name"], {"api": api["name"], "count": 0,
                                                  "total_us": 0.0, "max_us": 0.0})
        entry["count"] += 1
        entry["total_us"] += api["duration_us"]
        entry["max_us"] = max(entry["max_us"], api["duration_us"])
    host_api_list = sorted(host_api.values(), key=lambda item: -item["total_us"])[:top]
    for entry in host_api_list:
        entry["total_us"] = round(entry["total_us"], 3)
        entry["max_us"] = round(entry["max_us"], 3)
    blocking = []
    for window in windows:
        if not window["blocked"]:
            continue
        blocking.append({"layer": "cann", "name": window["api_name"],
                         "duration_us": window.get("api_duration_us"),
                         "latency_us": window["latency_us"]})
    for api in pytorch_events:
        if api["duration_us"] >= slow_us:
            blocking.append({"layer": "pytorch", "name": api["name"],
                             "duration_us": api["duration_us"], "latency_us": None})
    for api in db_info.get("apis", []):
        if api["category"] == "sync" and api["duration_us"] >= slow_us:
            blocking.append({"layer": "cann", "name": api["name"],
                             "duration_us": api["duration_us"], "latency_us": None})
    blocking.sort(key=lambda item: -max(item.get("duration_us") or 0,
                                        abs(item.get("latency_us") or 0)))
    blocking = blocking[:top]
    summary = {
        "source": windows[0]["source"] if windows else None,
        "launch": pcts(latency),
        "queue": pcts(queue),
        "api_duration": pcts(api_durations) if api_durations else None,
        "windows": len(windows),
        "blocked": sum(1 for window in windows if window["blocked"]),
        "hidden_ratio": round(hidden / valid_overlaps, 4) if valid_overlaps else None,
        "by_api": by_api_list[:top],
        "per_step": step_list,
        "excluded": excluded,
        "host_api": host_api_list,
        "blocking_top": blocking,
        "top": [{"id": window.get("id"), "source": window["source"],
                 "api": window["api_name"], "latency_us": window["latency_us"],
                 "step": window.get("step"), "blocked": window["blocked"]}
                for window in ranked[:top]],
    }
    return summary, ranked


def analyse_capture(capture, rank=None, free_windows_json=None, meta_path=None,
                    match_tol_us=2000.0, slow_us=50.0, p95_warn_us=100.0, top=20):
    notes, degradations = [], []
    output_dir, trace_path = locate_capture(capture, rank)
    detected_rank = detect_rank(output_dir)
    if rank is not None and detected_rank is not None and detected_rank != rank:
        raise FileNotFoundError("请求 rank=%s，但所选 capture 为 rank=%s（%s）；"
                                "请确认输入目录或去掉 --rank" % (rank, detected_rank, output_dir))
    dbs = sorted(Path(output_dir).glob("ascend_pytorch_profiler_*.db"))
    db_path = pick_db(output_dir, rank)
    if rank is not None and db_path is None and dbs:
        degradations.append("指定 rank=%s 的 profiler db 缺失（现有 %s），db 路径停用"
                            % (rank, ", ".join(db.name for db in dbs)))
    if db_path is not None:
        db_marker = db_rank(db_path)
        if detected_rank is not None and db_marker is not None and db_marker != detected_rank:
            degradations.append("所选 db %s 标注 rank=%s，与 trace capture rank=%s 不一致"
                                % (db_path.name, db_marker, detected_rank))
    for name in ("trace_view.json", "analysis.db", "kernel_details.csv",
                 "task_time.csv", "step_trace_time.csv"):
        if (output_dir / name).exists():
            notes.append(name)
    if db_path:
        notes.append(Path(db_path).name)

    db_info = load_db(db_path, degradations)
    trace = load_trace(trace_path, degradations)
    if not db_info["present"]:
        degradations.append("缺少 profiler db，仅使用 trace 路径（queue/launch 配对率较低）")
    if not trace["present"]:
        degradations.append("缺少 trace_view.json，queue/thread/graph 信息不可用")
    steps = trace["steps"]
    steps_source = "trace_view.json:ProfilerStep" if steps else None
    if not steps:
        steps = db_info["steps"] or steps_from_db(db_path)
        steps_source = "%s:STEP_TIME" % Path(db_path).name if db_path and steps else "none"
    mode = detect_mode(trace, meta_path, degradations)
    free_windows = load_free_windows(free_windows_json, degradations)

    tol_ns = int(round(match_tol_us * 1000.0))
    db_windows, pair_counts = pair_db_launches(db_info["apis"], db_info["tasks"], tol_ns,
                                               degradations)
    trace_windows, trace_counts = pair_trace_launches(trace, tol_ns)
    if db_windows:
        windows, source = db_windows, "db"
    else:
        windows, source = trace_windows, "trace"
    for window in windows:
        window["id"] = None
    windows.sort(key=lambda item: (item["api_start_ns"], item.get("task_start_ns", 0)))
    for index, window in enumerate(windows, 1):
        window["id"] = "disp-%04d" % index
        window["window_start_ns"] = min(window["api_start_ns"], window["task_start_ns"])
        window["window_end_ns"] = max(window["api_start_ns"], window["task_start_ns"])
    flows = trace["flows"]
    thread = {}
    for api in db_info["apis"]:
        if api["tid"] is None:
            continue
        entry = thread.setdefault(str(api["tid"]), {"tid": str(api["tid"]),
                                                    "calls": 0, "busy_us": 0.0})
        entry["calls"] += 1
        entry["busy_us"] += api["duration_us"]
    for entry in thread.values():
        entry["busy_us"] = round(entry["busy_us"], 3)
    thread_list = sorted(thread.values(), key=lambda item: -item["busy_us"])[:5]
    for entry in windows:
        entry["free_window_ids"] = []
        for free in free_windows:
            if overlap_ns(entry["window_start_ns"], entry["window_end_ns"],
                          free["start_ns"], free["end_ns"]) > 0:
                entry["free_window_ids"].append(free["id"])
    summary, ranked = summarise_windows(windows, trace, flows, db_info, steps,
                                        slow_us, top)
    if windows and summary["hidden_ratio"] is None:
        degradations.append("缺少 OA Computing 区间，重叠比/隐藏率不可用（hidden_ratio=null）")
    if source == "db":
        pair_rate = (round(pair_counts["paired"] / pair_counts["launch_apis"], 4)
                     if pair_counts["launch_apis"] else None)
    else:
        pair_rate = (round(trace_counts["matched"] / trace_counts["tasks"], 4)
                     if trace_counts["tasks"] else None)

    findings = []
    if not windows:
        findings.append({"severity": "high", "metric": "dispatch_windows", "rule": "unsupported",
                         "recommendation": "未找到可配对的 launch/API 记录，下发分析不可用",
                         "evidence": "CANN_API/TASK/Node@launch"})
    else:
        worst = ranked[0]
        findings.append({"severity": "medium", "metric": "top_latency",
                         "rule": "max_latency_us",
                         "recommendation": "%s 下发→启动 %.3fµs（source=%s，step=%s）" % (
                             worst["api_name"], worst["latency_us"], worst["source"],
                             worst.get("step")),
                         "evidence": worst["evidence"][0]})
        if summary["launch"]["p95_us"] is not None and summary["launch"]["p95_us"] > p95_warn_us:
            findings.append({"severity": "medium", "metric": "launch_p95",
                             "rule": "above_%s_us" % p95_warn_us,
                             "recommendation": "下发→启动 p95 %.3fµs，超过阈值 %.1fµs" % (
                                 summary["launch"]["p95_us"], p95_warn_us),
                             "evidence": "latency_summary.launch"})
        if pair_rate is not None and pair_rate < 0.5:
            findings.append({"severity": "medium", "metric": "pair_rate",
                             "rule": "below_50_pct",
                             "recommendation": "%s launch 配对率 %.1f%%，结论受限" % (
                                 source, pair_rate * 100),
                             "evidence": "pairing"})
    if mode["value"] == "graph" and trace["graph_events"]:
        findings.append({"severity": "low", "metric": "graph_mode", "rule": "graph_events",
                         "recommendation": "检测到 graph replay（%d 个事件），下发延迟以 graph execute 路径为主" % (
                             trace["graph_events"]),
                         "evidence": mode["source"] or ""})
    if summary["queue"]["samples"] and summary["queue"]["p95_us"] is not None \
            and summary["queue"]["p95_us"] > p95_warn_us:
        findings.append({"severity": "medium", "metric": "queue_p95", "rule": "above_%s_us" % p95_warn_us,
                         "recommendation": "enqueue→dequeue p95 %.3fµs，task queue 等待偏长" % (
                             summary["queue"]["p95_us"]),
                         "evidence": "latency_summary.queue"})

    overall = "high"
    if not windows:
        overall = "low"
    elif source != "db" or not trace["present"] or mode["value"] == "unknown":
        overall = "medium"
    if pair_rate is not None and pair_rate < 0.5 and overall == "high":
        overall = "medium"
    if degradations and overall == "high":
        overall = "medium"

    def tri(stats):
        if stats["p50_us"] is None:
            return "不可用/不可用/不可用"
        return "%.2f/%.2f/%.2f" % (stats["p50_us"], stats["p95_us"], stats["p99_us"])

    if windows:
        summary_text = ("共 %d 个下发窗口（source=%s）；launch→start p50/p95/p99 = "
                        "%sµs；enqueue→dequeue p50/p95/p99 = "
                        "%sµs；mode=%s") % (
            len(windows), source, tri(summary["launch"]),
            tri(summary["queue"]), mode["value"])
    else:
        summary_text = "未找到可配对的 launch/API 记录：unsupported"

    return {
        "skill": SKILL_NAME,
        "schema_version": SCHEMA_VERSION,
        "inputs": {"capture": str(output_dir), "rank": rank,
                   "free_windows_json": str(free_windows_json) if free_windows_json else None,
                   "meta": str(meta_path) if meta_path else None,
                   "match_tol_us": match_tol_us, "slow_us": slow_us},
        "steps": [{"id": sid, "start_ns": start, "source": steps_source}
                  for sid, start in sorted(steps.items())],
        "free_windows": free_windows,
        "dispatch_windows": windows,
        "latency_summary": summary,
        "thread_summary": {"threads": thread_list,
                           "queue_depth": trace["queue_depth"]},
        "mode": mode,
        "pairing": {"source": source, "db": pair_counts, "trace": trace_counts,
                    "pair_rate": pair_rate},
        "findings": findings,
        "summary": summary_text,
        "data_quality": {
            "sidecars": notes,
            "degraded": degradations,
            "confidence": overall,
            "db": db_info["present"],
            "trace": trace["present"],
            "steps": len(steps),
            "computing_intervals": len(trace["computing"]),
            "free_windows": len(free_windows),
        },
    }


# --------------------------------------------------------------------------- #
# 渲染
# --------------------------------------------------------------------------- #
def render_markdown(env, top=20):
    dq = env["data_quality"]
    data = env["latency_summary"]
    lines = ["# 下发瓶颈窗口定位", "", html.escape(str(env["summary"])), "",
             "| 指标 | 值 |", "|---|---|"]
    lines.append("| db / trace | %s / %s |" % ("有" if dq["db"] else "无",
                                              "有" if dq["trace"] else "无"))
    lines.append("| mode | %s（%s） |" % (env["mode"]["value"], env["mode"]["source"] or "-"))
    lines.append("| 配对率 | %s |" % ("-" if env["pairing"]["pair_rate"] is None
                                      else "%.1f%%" % (env["pairing"]["pair_rate"] * 100)))
    lines.append("| 置信度 | %s |" % dq["confidence"])
    def tri(stats):
        if stats["p50_us"] is None:
            return "不可用（samples=%d，negative_ratio=%s）" % (stats["samples"],
                                                              stats["negative_ratio"])
        return "%.2f / %.2f / %.2f µs" % (stats["p50_us"], stats["p95_us"], stats["p99_us"])

    lines.append("| launch p50/p95/p99 | %s |" % tri(data["launch"]))
    lines.append("| queue p50/p95/p99 | %s |" % tri(data["queue"]))
    lines.append("| hidden ratio | %s |" % (
        "不可用（缺 OA Computing）" if data.get("hidden_ratio") is None
        else "%.1f%%" % (data["hidden_ratio"] * 100)))
    if data["top"]:
        lines += ["", "## 下发窗口 Top %d（按 |latency|）" % top, "",
                  "| id | source | API | step | latency(µs) | blocked |",
                  "|---|---|---|---|---|---|"]
        for entry in data["top"]:
            lines.append("| %s | %s | %s | %s | %.3f | %s |" % (
                html.escape(str(entry.get("id") or "-")), html.escape(str(entry["source"])),
                html.escape(str(entry["api"])),
                html.escape(str(entry["step"])), entry["latency_us"],
                "是" if entry["blocked"] else "否"))
    if data["by_api"]:
        lines += ["", "## API 汇总", "", "| API | 次数 | abs(latency) 合计(µs) |",
                  "|---|---|---|"]
        for entry in data["by_api"][:top]:
            lines.append("| %s | %d | %.3f |" % (html.escape(str(entry["api"])),
                                                 entry["count"], entry["total_us"]))
    if data.get("host_api"):
        lines += ["", "## Host API Top", "", "| API | 次数 | 总时长(ms) | max(µs) |",
                  "|---|---|---|---|"]
        for entry in data["host_api"][:top]:
            lines.append("| %s | %d | %.3f | %.1f |" % (
                html.escape(str(entry["api"])), entry["count"],
                entry["total_us"] / 1000.0, entry["max_us"]))
    if dq["degraded"]:
        lines += ["", "## 降级", ""] + ["- %s" % html.escape(str(item))
                                       for item in dq["degraded"]]
    return "\n".join(lines) + "\n"


def render_html(env, css, top=50):
    dq = env["data_quality"]
    data = env["latency_summary"]
    rows = []
    for entry in data["top"][:top]:
        rows.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%.3f</td><td>%s</td></tr>" % (
            html.escape(str(entry.get("id") or "-")), html.escape(str(entry["source"])),
            html.escape(str(entry["api"])), html.escape(str(entry["step"])),
            entry["latency_us"], "是" if entry["blocked"] else "否"))
    apis = []
    for entry in data["by_api"][:top]:
        apis.append("<tr><td>%s</td><td>%d</td><td>%.3f</td></tr>" % (
            html.escape(str(entry["api"])), entry["count"], entry["total_us"]))
    degraded = "".join("<li>%s</li>" % html.escape(str(item))
                       for item in dq["degraded"]) or "<li>无</li>"
    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>下发瓶颈窗口定位</title><style>%s</style></head><body>
<div class="page on"><h1>下发瓶颈窗口定位</h1>
<div class="sect"><p class="title-line">%s</p>
<p class="sem">db/trace：%s/%s ；mode：%s ；配对率：%s ；置信度：%s</p>
<p class="sem">launch p50/p95/p99：%sµs ；queue p50/p95/p99：%sµs ；hidden ratio：%s</p></div>
<div class="sect"><h3>下发窗口 Top %d</h3><table>
<tr><th>id</th><th>source</th><th>API</th><th>step</th><th>latency(µs)</th><th>blocked</th></tr>
%s</table></div>
<div class="sect"><h3>API 汇总</h3><table>
<tr><th>API</th><th>次数</th><th>|latency| 合计(µs)</th></tr>
%s</table></div>
<div class="sect"><h3>降级说明</h3><ul>%s</ul></div>
</div></body></html>""" % (
        css, html.escape(str(env["summary"])), "有" if dq["db"] else "无",
        "有" if dq["trace"] else "无", html.escape(str(env["mode"]["value"])),
        "-" if env["pairing"]["pair_rate"] is None else "%.1f%%" % (env["pairing"]["pair_rate"] * 100),
        dq["confidence"],
        ("%.2f/%.2f/%.2f" % (data["launch"]["p50_us"], data["launch"]["p95_us"],
                              data["launch"]["p99_us"]))
        if data["launch"]["p50_us"] is not None else "不可用",
        ("%.2f/%.2f/%.2f" % (data["queue"]["p50_us"], data["queue"]["p95_us"],
                              data["queue"]["p99_us"]))
        if data["queue"]["p50_us"] is not None else "不可用",
        ("不可用" if data.get("hidden_ratio") is None
         else "%.1f%%" % (data["hidden_ratio"] * 100)),
        top, "".join(rows), "".join(apis), degraded)


def load_css():
    path = Path(__file__).resolve().parents[1] / "assets" / "report.css"
    if path.exists():
        return path.read_text(encoding="utf-8")
    return "body{font-family:sans-serif;margin:20px}"


def main(argv=None):
    ap = argparse.ArgumentParser(description="下发瓶颈窗口定位（enqueue/launch/dequeue、host API、graph）")
    ap.add_argument("capture")
    ap.add_argument("--rank", type=int, default=None)
    ap.add_argument("--free-windows-json", default=None)
    ap.add_argument("--meta", default=None)
    ap.add_argument("--json")
    ap.add_argument("--out-html")
    ap.add_argument("--match-tol-us", type=float, default=2000.0)
    ap.add_argument("--slow-us", type=float, default=50.0)
    ap.add_argument("--p95-warn-us", type=float, default=100.0)
    ap.add_argument("--top", type=int, default=20)
    args = ap.parse_args(argv)

    try:
        env = analyse_capture(args.capture, args.rank, args.free_windows_json, args.meta,
                              args.match_tol_us, args.slow_us, args.p95_warn_us, args.top)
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
