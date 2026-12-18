#!/usr/bin/env python3
"""T5-3: Free 窗口的 host 调用栈归因（python_function / cpu_op Call stack / perf script）。

每个 Free 窗口内，把 host 侧调用栈按「线程 / 函数 self / 调用路径 / 类别」聚合，
并给出 wall 覆盖度与线程 CPU 时间。栈来源优先级：
  1. trace_view.json 的 cat=python_function（with_stack=true，推荐）
  2. trace_view.json 的 cpu_op 事件 args["Call stack"]
  3. perf script 文本（--perf-script）或由 --perf-data 通过 perf script 转换
  4. 都不可用 → unsupported，不伪造栈

窗口优先读 T5-0 输出（--free-windows-json）；读不到或与当前 capture 不匹配时，
按 T5-0 冻结口径本地推导（db OVERLAP_ANALYSIS → trace Overlap Analysis → 设备 busy 补集）。

用法:
  host_stack.py <capture> [--free-windows-json fw.json] [--json out.json]
                [--out-html out.html] [--rank N] [--top-functions 10] [--top-stacks 5]
                [--no-collapse] [--perf-script PATH | --perf-data PATH]
                [--perf-time-offset-us 0] [--cpu-op-stack-order leaf_first|root_first]
"""

import argparse
import bisect
import csv
import html as html_mod
import json
import re
import shutil
import subprocess
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

SCHEMA_VERSION = 1
SKILL_NAME = "kptools-ascend-profiling-free-host-stack"

COMPUTE_TASK_TYPES = {"AI_CORE", "AI_VECTOR_CORE", "MIX_AIC", "MIX_AIV", "AI_CPU", "DSA_SQE"}
COPY_TASK_TYPES = {"SDMA_SQE", "PCIE_DMA_SQE"}
OA_NAMES = {"Computing", "Communication", "Communication(Not Overlapped)", "Free"}
CONF_RANK = {"low": 0, "medium": 1, "high": 2}

# 机械帧折叠规则：复制自 kptools-ascend-profiling-compare-stack/scripts/stack_diff.py
# （其又复制自 analysis/scripts/calltree.py），按 T5-3 需要去掉会误伤 lock/sync 内置方法的
# "<built-in method" 宽规则。collapse 后 self 时间上提给最近的保留祖先。
MECHANICAL_SUBSTR = (
    ": _call_impl",
    "_record_function_enter_new",
    "_record_function_exit",
    "pybind11_detail_function_record",
    "_dispatcher",
    "profiler_interface.py",
    ": decorate_context",
    "torch/_ops.py",
    "torch/autograd/profiler.py",
)

RE_PY_LINE = re.compile(r"(\.pyc?)\(\d+\)")
RE_TRAIL_FILE_LINE = re.compile(r"\s*\([^()]*:\d+\)\s*$")
RE_DIR_PREFIX = re.compile(
    r"(?:[A-Za-z]:)?[/\\]?(?:[\w.\-+@]+[/\\])+(?=[\w.\-+@]+\.pyc?)"
)
RE_AT_ADDR = re.compile(r"\s+at 0x[0-9a-fA-F]+")
RE_OBJECT_SUFFIX = re.compile(r"\s+object>$")
RE_HEX = re.compile(r"0x[0-9a-fA-F]{4,}")

CATEGORY_RULES = (
    ("comm", ("hccl", "allreduce", "allgather", "reducescatter", "broadcast", "nccl",
              "processgroup", "torch.distributed", "dist.", "reduce_inline")),
    ("sync", ("_npu_synchronize", "synchronize", "event::", "wait_event", "stream_wait",
              "stream.wait", "record_stream", "event.wait", "ack_event")),
    ("gil", ("take_gil", "drop_gil", "pygilstate", "ceval", "_pyeval", "gilstate")),
    ("lock", ("lock", "acquire", "release", "queue.", "condition", "semaphore",
              "futex", "notify", ": wait", "event.wait")),
    ("syscall", ("select", "epoll", "poll", "socket", "recv", "send", "os.read", "os.write",
                 "read(", "write(", "ioctl", "syscall", "nanosleep", "open(")),
    ("alloc", ("malloc", "calloc", "realloc", "free", "alloc", "empty_cache",
               "caching_allocator", "mem_pool")),
    ("memcpy", ("memcpy", "memset", "copy_", "_to_copy", "copy_to_gpu", "h2d", "d2h")),
    ("logging", ("logging", "logger", "print", "tqdm", "log(")),
    ("frontend", ("vllm", "transformers", "tokenizer", "attention", "model_runner",
                  "forward", "prefill", "decode", "sampling")),
    ("framework", ("torch", "torch_npu", "aten", "c10", "pybind", "aclrt", "acl", "runtime")),
)


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def parse_ns(value):
    """µs 数值（int/float/字符串，可带小数）→ 整数纳秒。"""
    text = str(value).strip()
    if not text:
        raise ValueError("empty time")
    if "." in text and "e" not in text.lower():
        whole, frac = text.split(".", 1)
        sign = -1 if whole.startswith("-") else 1
        whole = whole.lstrip("+-")
        return sign * (int(whole) * 1000 + int((frac + "000")[:3]))
    return int(round(float(text) * 1000.0))


def parse_seconds_ns(text):
    """perf 时间戳（秒，可带小数）→ 整数纳秒，避免大数浮点误差。"""
    try:
        value = Decimal(str(text).strip())
    except (InvalidOperation, ValueError):
        raise ValueError("bad perf time: %r" % text)
    return int(value * Decimal(1000000000))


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


def int_or_none(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# step 与 Free 窗口
# 以下推导复制自 kptools-ascend-profiling-free-windows/scripts/free_windows.py（T5-0）
# 与 kptools-ascend-profiling-free-prev-op/scripts/prev_op.py（T5-1），保持冻结口径一致；
# 按计划 7.1.1“复制并注明来源”，不 import 未合入 skill。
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
        con = __import__("sqlite3").connect("file:%s?mode=ro" % db_path, uri=True)
        rows = con.execute("SELECT id,startNs,endNs FROM STEP_TIME ORDER BY id").fetchall()
        con.close()
    except Exception:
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


def free_from_db(db_path, device, degradations):
    if not db_path:
        return [], None
    try:
        con = __import__("sqlite3").connect("file:%s?mode=ro" % db_path, uri=True)
        type_ids = {int(i) for i, name in con.execute(
            "SELECT id,name FROM ENUM_OVERLAP_ANALYSIS_TYPE") if str(name).upper() == "FREE"}
        rows = []
        for start_ns, end_ns, dev, otype in con.execute(
                "SELECT startNs,endNs,deviceId,type FROM OVERLAP_ANALYSIS"):
            try:
                is_free = int(otype) in type_ids if type_ids else int(otype) == 3
                start_ns, end_ns = int(start_ns), int(end_ns)
                dev_id = None if dev is None else int(dev)
            except (TypeError, ValueError):
                continue
            if is_free and end_ns > start_ns:
                rows.append((start_ns, end_ns, dev_id))
        con.close()
    except Exception:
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


def task_type_of(event):
    args = event.get("args")
    if isinstance(args, dict):
        for key, value in args.items():
            if re.sub(r"[^a-z]", "", str(key).lower()) == "tasktype":
                return str(value).strip()
    return ""


def process_names(events):
    names = {}
    for event in events:
        if event.get("ph") == "M" and event.get("name") == "process_name":
            names[event.get("pid")] = str((event.get("args") or {}).get("name") or "")
    return names


def busy_from_trace(events, stream):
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
        if dur <= 0:
            continue
        op_stream = int_or_none((event.get("args") or {}).get("Physic Stream Id"))
        if stream is not None and op_stream != stream:
            continue
        intervals.append((start, start + dur))
    return intervals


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
                        end = (start + parse_ns(row.get(end_col))
                               if end_is_duration else parse_ns(row.get(end_col)))
                    except (TypeError, ValueError):
                        continue
                    if end > start:
                        intervals.append((start, end))
        except (OSError, csv.Error):
            continue
    return intervals


def derive_windows(events, pnames, output_dir, db_path, steps, device, stream,
                   degradations, messages):
    intervals, source = ([], None) if stream is not None else free_from_db(db_path, device, degradations)
    if not intervals and stream is None:
        intervals = free_from_trace_oa(events, pnames)
        if intervals:
            source = "trace_view.json:OverlapAnalysis(FREE)"
    if not intervals:
        busy = busy_from_trace(events, stream) or busy_from_csv(output_dir, stream)
        if busy:
            start, end = min(a for a, _ in busy), max(b for _, b in busy)
            intervals = complement(busy, start, end)
            source = "device_busy_complement"
            messages.append("Free 窗口由设备 busy 补集推导")
    if not intervals:
        degradations.append("无 Free 窗口侧车且无设备任务，无法推导窗口")
        return [], None
    segments = []
    for start, end in intervals:
        if not steps:
            segments.append((start, end, None))
            continue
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
        merged = union(groups[sid])
        for start, end in merged:
            windows.append({
                "id": None, "step": sid,
                "start_us": ns_to_us(start), "end_us": ns_to_us(end),
                "duration_us": ns_to_us(end - start),
                "start_ns": start, "end_ns": end, "duration_ns": end - start,
                "stream": None if stream is None else stream,
                "device": device,
                "device_wide": stream is None,
                "is_preparing": False,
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
    return not (trace or capture)


def load_free_windows(path, output_dir, trace_path, degradations):
    try:
        payload = read_json(path)
    except (OSError, ValueError) as exc:
        degradations.append("读取 --free-windows-json 失败（%s），改为本地推导" % exc)
        return None, None, None
    windows = payload.get("free_windows") if isinstance(payload, dict) else None
    if not isinstance(windows, list) or not windows:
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
        window.setdefault("step", None)
        window.setdefault("start_us", round(window["start_ns"] / 1000.0, 3))
        window.setdefault("end_us", round(window["end_ns"] / 1000.0, 3))
        window.setdefault("duration_ns", window["end_ns"] - window["start_ns"])
        window.setdefault("duration_us", round(window["duration_ns"] / 1000.0, 3))
        window.setdefault("stream", None)
        window.setdefault("device_wide", window.get("stream") is None)
        window.setdefault("confidence", "high")
        window.setdefault("prev_op", None)
        window.setdefault("next_op", None)
        window.setdefault("free_class", None)
        window.setdefault("cause", None)
        valid.append(window)
    if not valid:
        degradations.append("--free-windows-json 无有效窗口，改为本地推导")
        return None, None, None
    data_quality = payload.get("data_quality")
    if not isinstance(data_quality, dict):
        data_quality = {}
    source = str(data_quality.get("window_source") or "free_windows.json")
    return valid, steps, source


# --------------------------------------------------------------------------- #
# 栈帧：归一化、类别、折叠
# --------------------------------------------------------------------------- #
def norm_frame(name):
    text = str(name or "").strip()
    text = RE_AT_ADDR.sub("", text)
    text = RE_OBJECT_SUFFIX.sub(">", text)
    text = RE_PY_LINE.sub(r"\1(*)", text)
    text = RE_TRAIL_FILE_LINE.sub("", text)
    text = RE_DIR_PREFIX.sub("", text)
    text = RE_HEX.sub("0xADDR", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text or "<unknown>"


def is_mechanical(name):
    return any(part in str(name or "") for part in MECHANICAL_SUBSTR)


def categorize(name, dso=None):
    if dso and "kernel" in str(dso).lower():
        return "kernel"
    low = str(name or "").lower()
    for category, needles in CATEGORY_RULES:
        if any(needle in low for needle in needles):
            return category
    return "other"


def thread_maps(events):
    names, proc = {}, {}
    for event in events:
        if event.get("ph") != "M":
            continue
        args = event.get("args") or {}
        if event.get("name") == "thread_name":
            names[(event.get("pid"), event.get("tid"))] = str(args.get("name") or "")
        elif event.get("name") == "process_name":
            proc[event.get("pid")] = str(args.get("name") or "")
    return names, proc


def thread_label(pid, tid, names, proc):
    name = names.get((pid, tid)) or ("Thread %s" % tid if tid is not None else "unknown")
    process = proc.get(pid) or ""
    role = "main" if pid is not None and tid == pid else "worker"
    return {"pid": pid, "tid": tid, "name": name, "process": process, "role": role}


# --------------------------------------------------------------------------- #
# python_function 树
# --------------------------------------------------------------------------- #
def python_function_nodes(events):
    rows = []
    for event in events:
        if event.get("cat") != "python_function" or event.get("ph") != "X":
            continue
        try:
            start, dur = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur <= 0:
            continue
        args = event.get("args") or {}
        rows.append({
            "raw": str(event.get("name") or ""),
            "pid": event.get("pid"), "tid": event.get("tid"),
            "id": args.get("Python id"), "parent_id": args.get("Python parent id"),
            "start": start, "end": start + dur,
        })
    return rows


def interval_tree(rows):
    """按 (pid,tid) 的区间嵌套建树（parent id 不可用时的兜底）。"""
    groups = {}
    for row in rows:
        groups.setdefault((row["pid"], row["tid"]), []).append(row)
    roots = []
    for _key, group in groups.items():
        group.sort(key=lambda r: (r["start"], -r["end"]))
        stack = []
        for row in group:
            node = dict(row)
            node["children"] = []
            while stack and stack[-1]["end"] <= row["start"]:
                stack.pop()
            index = len(stack) - 1
            while index >= 0 and stack[index]["end"] < row["end"]:
                index -= 1
            if index + 1 < len(stack):
                del stack[index + 1:]
            if index >= 0:
                stack[index]["children"].append(node)
            else:
                roots.append(node)
            stack.append(node)
    return roots


def build_python_roots(rows):
    # 统一用区间嵌套建树：python_function 的 parent id 在 C/Python 交叠时会出现
    # 时间上重叠的兄弟帧，按 self 求和会超过线程 wall；区间树保证同线程 self 不重叠。
    return interval_tree(rows), "interval_nesting"


def exclusive_intervals(node):
    intervals = []
    for child in sorted(node["children"], key=lambda c: c["start"]):
        a, b = max(child["start"], node["start"]), min(child["end"], node["end"])
        if b > a:
            intervals.append((a, b))
    return complement(intervals, node["start"], node["end"])


def flatten_python(roots, collapse):
    """返回 (attributions, totals, stats)。attribution: self 区间 + 路径。"""
    attributions, totals = [], []
    collapsed_frames = 0
    collapsed_self_ns = 0
    unrecognized_roots = 0
    stack = []
    for root in roots:
        stack.append((root, None, ()))
    while stack:
        node, kept_parent, kept_path = stack.pop()
        norm = norm_frame(node["raw"])
        category = categorize(node["raw"]) or categorize(norm)
        mechanical = collapse and is_mechanical(node["raw"])
        self_intervals = exclusive_intervals(node)
        if mechanical:
            collapsed_frames += 1
            collapsed_self_ns += sum(b - a for a, b in self_intervals)
            if kept_parent is not None:
                path = kept_path + (kept_parent["norm"],)
                for a, b in self_intervals:
                    attributions.append((a, b, kept_parent["norm"], kept_parent["category"],
                                         kept_parent["path"], node["pid"], node["tid"], True))
            else:
                unrecognized_roots += sum(b - a for a, b in self_intervals)
            for child in node["children"]:
                stack.append((child, kept_parent, kept_path))
            continue
        node["norm"], node["category"], node["parent"] = norm, category, kept_parent
        path = kept_path + (norm,)
        node["path"] = path
        for a, b in self_intervals:
            attributions.append((a, b, norm, category, path, node["pid"], node["tid"], False))
        totals.append((node["start"], node["end"], norm, category, path, node["pid"], node["tid"]))
        for child in node["children"]:
            stack.append((child, node, path))
    stats = {"collapsed_frames": collapsed_frames, "collapsed_self_ns": collapsed_self_ns,
             "collapsed_unattributed_ns": unrecognized_roots}
    return attributions, totals, stats


# --------------------------------------------------------------------------- #
# cpu_op Call stack
# --------------------------------------------------------------------------- #
def parse_call_stack(value, order="leaf_first"):
    if isinstance(value, list):
        frames = []
        for item in value:
            if isinstance(item, dict):
                frame = item.get("name") or item.get("func") or item.get("function") or item.get("symbol")
                if not frame:
                    file_name = item.get("file") or item.get("filename") or ""
                    line = item.get("line") or item.get("lineno") or ""
                    frame = "%s:%s" % (file_name, line) if file_name or line else None
            else:
                frame = str(item)
            frame = norm_frame(frame)
            if frame and frame != "<unknown>":
                frames.append(frame)
    elif isinstance(value, str):
        frames = [norm_frame(part) for part in re.split(r"[;\n]", value) if part.strip()]
    else:
        return []
    if order == "leaf_first":
        frames = list(reversed(frames))
    return frames


def cpuop_attributions(events, order):
    attributions, totals = [], []
    for event in events:
        if event.get("cat") != "cpu_op" or event.get("ph") != "X":
            continue
        args = event.get("args") or {}
        frames = None
        for key, value in args.items():
            if re.sub(r"[^a-z]", "", str(key).lower()) in ("callstack", "stack"):
                frames = parse_call_stack(value, order)
                break
        if not frames:
            continue
        try:
            start, dur = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur <= 0:
            continue
        path = tuple(frames)                 # parse_call_stack 已统一为 root -> leaf
        leaf = path[-1]
        category = categorize(leaf)
        pid, tid = event.get("pid"), event.get("tid")
        attributions.append((start, start + dur, leaf, category, path, pid, tid, False))
        for frame in path:
            totals.append((start, start + dur, frame, categorize(frame), path, pid, tid))
    return attributions, totals, {"collapsed_frames": 0, "collapsed_self_ns": 0,
                                  "collapsed_unattributed_ns": 0}


# --------------------------------------------------------------------------- #
# perf script
# --------------------------------------------------------------------------- #
PERF_HEADER = re.compile(
    r"^\s*(?P<comm>.*?)\s+(?P<pid>\d+)(?:/(?P<tid>\d+))?\s+"
    r"(?:\[(?P<cpu>\d+)\]\s+)?(?P<time>\d+\.\d+):\s*(?P<rest>.*)$"
)
PERF_FRAME = re.compile(
    r"^\s+(?:[0-9a-f]+:?\s+)?(?P<sym>.+?)(?:\s+\((?P<dso>[^)]*)\))?\s*$"
)


def perf_script_text(path, degradations):
    path = Path(path).expanduser()
    perf = shutil.which("perf")
    if not perf:
        degradations.append("--perf-data 需要 perf 可执行文件；也可用 --perf-script 提供已导出的文本")
        return None
    try:
        run = subprocess.run([perf, "script", "-i", str(path)], capture_output=True,
                             text=True, timeout=600)
    except (OSError, subprocess.SubprocessError) as exc:
        degradations.append("perf script 失败（%s）" % exc)
        return None
    if run.returncode != 0 or not run.stdout.strip():
        degradations.append("perf script 无输出（%s）" % (run.stderr.strip()[:200] or "unknown"))
        return None
    return run.stdout


def parse_perf_script(text, offset_ns, windows):
    samples = []
    current = None
    frames = []
    for line in text.splitlines():
        header = PERF_HEADER.match(line)
        if header:
            if current and frames:
                samples.append((current, frames))
            try:
                timestamp = parse_seconds_ns(header.group("time")) + offset_ns
            except ValueError:
                timestamp = None
            current = {"timestamp": timestamp, "pid": int(header.group("pid")),
                       "tid": int(header.group("tid") or header.group("pid")),
                       "comm": (header.group("comm") or "").strip()}
            frames = []
            continue
        if current is None:
            continue
        frame = PERF_FRAME.match(line)
        if frame:
            symbol = frame.group("sym").strip()
            symbol = re.sub(r"\+0x[0-9a-f]+$", "", symbol)
            if symbol:
                frames.append((norm_frame(symbol), (frame.group("dso") or "").strip()))
            continue
        if not line.strip():
            if current and frames:
                samples.append((current, frames))
            current, frames = None, []
    if current and frames:
        samples.append((current, frames))
    attributions = []
    comms = {}
    for meta, frames in samples:
        if meta["timestamp"] is None:
            continue
        path = tuple(reversed([frame[0] for frame in frames]))
        leaf = path[-1]
        comms[(meta["pid"], meta["tid"])] = meta["comm"]
        # 按“样点数”归因（不把 cycles/period 冒充时间）
        attributions.append((meta["timestamp"], meta["timestamp"], leaf, categorize(leaf, frames[0][1]),
                             path, meta["pid"], meta["tid"], 1))
    return attributions, comms


# --------------------------------------------------------------------------- #
# 窗口归因
# --------------------------------------------------------------------------- #
def find_windows(windows, starts, start, end):
    # 从起点严格小于帧结束时间的最后一个窗口开始回溯，起点等于 end 的窗口不参与。
    index = bisect.bisect_left(starts, end) - 1
    while index >= 0 and windows[index]["start_ns"] < end:
        window = windows[index]
        overlap = min(window["end_ns"], end) - max(window["start_ns"], start)
        if overlap > 0:
            yield index, overlap
        if window["start_ns"] <= start:
            break
        index -= 1


def empty_window_stats():
    return {"functions": {}, "stacks": {}, "threads": {}, "categories": {}, "totals": {}}


def accumulate(funcs, stacks, threads, categories, name, category, path, pid, tid, weight, raw=None):
    entry = funcs.setdefault(name, {"self": 0, "total": 0, "count": 0, "threads": set(),
                                    "raw": raw or name, "category": category})
    entry["self"] += weight
    entry["count"] += 1
    entry["threads"].add((pid, tid))
    stack = stacks.setdefault(path, {"self": 0, "count": 0, "threads": set()})
    stack["self"] += weight
    stack["count"] += 1
    stack["threads"].add((pid, tid))
    thread = threads.setdefault((pid, tid), {"self": 0})
    thread["self"] += weight
    categories[category] = categories.get(category, 0) + weight


def thread_list(threads, labels):
    return [labels(pid, tid) for pid, tid in sorted(threads, key=lambda x: (x[0] or -1, x[1] or -1))]


def payload_function(name, entry, window_metric, total_metric, basis, labels):
    item = {"name": name, "category": entry.get("category") or categorize(name),
            "count": entry["count"], "threads": thread_list(entry["threads"], labels),
            "raw": entry.get("raw")}
    if basis == "time":
        weight = entry["self"]
        item.update({
            "self_ns": int(weight), "self_us": ns_to_us(weight),
            "total_ns": int(entry.get("total", 0)), "total_us": ns_to_us(entry.get("total", 0)),
            "self_pct_of_window": round(weight / window_metric * 100, 2) if window_metric else 0.0,
            "self_pct_of_cpu": round(weight / total_metric * 100, 2) if total_metric else 0.0,
        })
    else:
        weight = entry["self"]
        item.update({"samples": int(weight),
                     "sample_pct_of_window": round(weight / window_metric * 100, 2)
                     if window_metric else 0.0,
                     "sample_pct_of_cpu": round(weight / total_metric * 100, 2)
                     if total_metric else 0.0})
    return item


def build_window_payload(stats, window_metric, total_metric, basis, labels,
                         top_functions, top_stacks, min_weight):
    functions = []
    for name, entry in stats["functions"].items():
        if entry["self"] < min_weight:
            continue
        if basis == "time" and name in stats["totals"]:
            entry["total"] = stats["totals"][name]
        functions.append(payload_function(name, entry, window_metric, total_metric, basis, labels))
    functions.sort(key=lambda item: (-(item.get("self_ns") if basis == "time" else item["samples"]),
                                     item["name"]))
    stacks = []
    for path, entry in stats["stacks"].items():
        if entry["self"] < min_weight:
            continue
        item = {"path": list(path), "count": entry["count"],
                "threads": thread_list(entry["threads"], labels)}
        if basis == "time":
            item.update({"self_ns": int(entry["self"]), "self_us": ns_to_us(entry["self"])})
        else:
            item["samples"] = int(entry["self"])
        stacks.append(item)
    stacks.sort(key=lambda item: (-(item.get("self_ns") if basis == "time" else item["samples"]),
                                  len(item["path"])))
    threads = []
    for (pid, tid), entry in stats["threads"].items():
        item = labels(pid, tid)
        if basis == "time":
            item.update({"self_ns": int(entry["self"]), "self_us": ns_to_us(entry["self"]),
                         "self_pct_of_window": round(entry["self"] / window_metric * 100, 2)
                         if window_metric else 0.0})
        else:
            item["samples"] = int(entry["self"])
        threads.append(item)
    threads.sort(key=lambda item: -(item.get("self_ns") if basis == "time" else item["samples"]))
    categories = {}
    for category, value in sorted(stats["categories"].items(), key=lambda kv: -kv[1]):
        if basis == "time":
            categories[category] = {"self_ns": int(value), "self_us": ns_to_us(value),
                                    "pct_of_cpu": round(value / total_metric * 100, 2)
                                    if total_metric else 0.0}
        else:
            categories[category] = {"samples": int(value),
                                    "pct_of_cpu": round(value / total_metric * 100, 2)
                                    if total_metric else 0.0}
    return {"top_functions": functions[:top_functions], "top_stacks": stacks[:top_stacks],
            "top_threads": threads, "categories": categories}


def analyse_stacks(events, windows, basis, collapse, cpuop_order, top_functions,
                   top_stacks, min_self_us, perf_attributions=None, threads_meta=None,
                   proc_meta=None):
    labels = lambda pid, tid: thread_label(pid, tid, threads_meta or {}, proc_meta or {})
    starts = [w["start_ns"] for w in windows]
    per_window = [empty_window_stats() for _ in windows]
    global_stats = empty_window_stats()
    min_weight = max(1, int(round(min_self_us * 1000.0))) if basis == "time" else 1
    stats_info = {"collapsed_frames": 0, "collapsed_self_ns": 0, "collapsed_unattributed_ns": 0}
    tree_mode = "none"
    total_cpu = 0

    if basis == "time":
        rows = python_function_nodes(events)
        roots, tree_mode = build_python_roots(rows)
        attributions, totals, stats_info = flatten_python(roots, collapse)
        if not attributions:
            cpu_attributions, cpu_totals, _ = cpuop_attributions(events, cpuop_order)
            if cpu_attributions:
                attributions, totals = cpu_attributions, cpu_totals
                tree_mode = "cpu_op_call_stack"
        if not attributions:
            tree_mode = "none"
        for start, end, name, category, path, pid, tid in totals:
            for index, overlap in find_windows(windows, starts, start, end):
                per_window[index]["totals"][name] = per_window[index]["totals"].get(name, 0) + overlap
                global_stats["totals"][name] = global_stats["totals"].get(name, 0) + overlap
        per_thread_self = {}
        for start, end, _name, _category, _path, pid, tid, _collapsed in attributions:
            if end > start:
                per_thread_self.setdefault((pid, tid), []).append((start, end))
        self_sum = sum(b - a for intervals in per_thread_self.values() for a, b in intervals)
        self_union = sum(b - a for intervals in per_thread_self.values() for a, b in union(intervals))
        self_overlap_ns = max(0, self_sum - self_union)
        self_overlap_pct = round(self_overlap_ns / self_sum * 100, 2) if self_sum else 0.0
        coverage_intervals = []
        collapsed_window_ns = 0
        for start, end, name, category, path, pid, tid, from_collapsed in attributions:
            if end <= start or tree_mode == "none":
                continue
            coverage_intervals.append((start, end))
            for index, overlap in find_windows(windows, starts, start, end):
                accumulate(per_window[index]["functions"], per_window[index]["stacks"],
                           per_window[index]["threads"], per_window[index]["categories"],
                           name, category, path, pid, tid, overlap)
                accumulate(global_stats["functions"], global_stats["stacks"],
                           global_stats["threads"], global_stats["categories"],
                           name, category, path, pid, tid, overlap)
                total_cpu += overlap
                if from_collapsed:
                    collapsed_window_ns += overlap
        merged = union(coverage_intervals)
        j = 0
        window_payloads = []
        for index, window in enumerate(windows):
            duration = window["end_ns"] - window["start_ns"]
            window_cpu = sum(entry["self"] for entry in per_window[index]["functions"].values())
            while j < len(merged) and merged[j][1] <= window["start_ns"]:
                j += 1
            k, covered = j, 0
            while k < len(merged) and merged[k][0] < window["end_ns"]:
                covered += min(merged[k][1], window["end_ns"]) - max(merged[k][0], window["start_ns"])
                k += 1
            body = build_window_payload(per_window[index], duration, window_cpu, basis, labels,
                                        top_functions, top_stacks, min_weight)
            body.update({
                "stack_source": tree_mode, "metric_basis": basis,
                "coverage": {
                    "wall_covered_us": ns_to_us(covered),
                    "wall_coverage_pct": round(covered / duration * 100, 2) if duration else 0.0,
                    "thread_cpu_us": ns_to_us(window_cpu),
                    "cpu_wall_ratio": round(window_cpu / duration, 3) if duration else 0.0,
                    "outside_stack_us": ns_to_us(max(0, duration - covered)),
                },
                "confidence": ("low" if tree_mode == "none" or covered <= 0
                               else ("high" if tree_mode in ("python_parent_id",
                                                             "interval_nesting") else "medium")),
            })
            window_payloads.append(body)
        total_wall = sum(w["end_ns"] - w["start_ns"] for w in windows)
        global_payload = build_window_payload(global_stats, max(1, total_wall), max(1, total_cpu),
                                              basis, labels, max(top_functions, 20),
                                              max(top_stacks, 10), min_weight)
        function_count = len(global_stats["functions"])
    else:
        self_overlap_ns, self_overlap_pct = 0, 0.0
        total_samples = 0
        for timestamp, _end, name, category, path, pid, tid, period in perf_attributions or []:
            index = bisect.bisect_right(starts, timestamp) - 1
            if index < 0 or windows[index]["end_ns"] <= timestamp:
                continue
            accumulate(per_window[index]["functions"], per_window[index]["stacks"],
                       per_window[index]["threads"], per_window[index]["categories"],
                       name, category, path, pid, tid, period)
            accumulate(global_stats["functions"], global_stats["stacks"],
                       global_stats["threads"], global_stats["categories"],
                       name, category, path, pid, tid, period)
            total_samples += period
        window_payloads = []
        for index, window in enumerate(windows):
            window_samples = sum(e["self"] for e in per_window[index]["functions"].values())
            body = build_window_payload(per_window[index], max(1, window_samples),
                                        max(1, window_samples), basis, labels,
                                        top_functions, top_stacks, min_weight)
            body.update({"stack_source": "perf_script", "metric_basis": basis,
                         "coverage": {"window_samples": window_samples},
                         "confidence": "medium" if window_samples else "low"})
            window_payloads.append(body)
        global_payload = build_window_payload(global_stats, max(1, total_samples),
                                              max(1, total_samples), basis, labels,
                                              max(top_functions, 20), max(top_stacks, 10),
                                              min_weight)
        tree_mode = "perf_script" if total_samples else "none"
        function_count = len(global_stats["functions"])
    stats_info["collapsed_self_window_ns"] = (collapsed_window_ns
                                              if basis == "time" else 0)
    return {"per_window": window_payloads, "global": global_payload, "tree_mode": tree_mode,
            "basis": basis, "stats": stats_info, "total_cpu_ns": total_cpu,
            "self_overlap_ns": self_overlap_ns if basis == "time" else 0,
            "self_overlap_pct": self_overlap_pct if basis == "time" else 0.0,
            "function_count": function_count,
            "thread_count": len(global_stats["threads"])}


# --------------------------------------------------------------------------- #
# 输出
# --------------------------------------------------------------------------- #
def build_envelope(capture, output_dir, trace_path, free_json, steps, step_source,
                   windows, window_source, windows_from, stack_result, degradations,
                   messages, notes, rank, device, stream, top_functions, top_stacks):
    per = stack_result["per_window"]
    categories_total = stack_result["global"]["categories"]
    basis = stack_result["basis"]
    counters = {"windows": len(windows), "windows_with_stack": 0, "windows_without_stack": 0,
                "threads": stack_result.get("thread_count", 0),
                "functions": stack_result.get("function_count", 0)}
    for window, payload in zip(windows, per):
        window["host_stack"] = payload
        if payload["top_functions"]:
            window["host_stack_confidence"] = payload["confidence"]
            counters["windows_with_stack"] += 1
        else:
            window["host_stack_confidence"] = "low"
            counters["windows_without_stack"] += 1
    confidence = "high"
    if not windows or not stack_result.get("function_count"):
        confidence = "low"
    elif basis == "samples":
        confidence = "medium"
    elif stack_result["tree_mode"] == "cpu_op_call_stack":
        confidence = "medium"
    if counters["windows"] and counters["windows_without_stack"] * 2 > counters["windows"]:
        confidence = "medium" if CONF_RANK.get(confidence, 0) > CONF_RANK["medium"] else confidence
    if any("不匹配" in item or "失败" in item for item in degradations):
        confidence = "medium" if CONF_RANK.get(confidence, 0) > CONF_RANK["medium"] else confidence
    findings = []
    if not windows:
        findings.append({"severity": "high", "metric": "free_windows", "rule": "no_window",
                         "recommendation": "提供 T5-0 JSON 或含 Overlap Analysis 的 capture",
                         "evidence": window_source or ""})
    elif not stack_result.get("function_count"):
        findings.append({"severity": "high", "metric": "host_stack", "rule": "no_stack",
                         "recommendation": "未发现 python_function/cpu_op Call stack/perf 栈；请用 with_stack=true 重新采集",
                         "evidence": str(trace_path)})
    else:
        if counters["windows_without_stack"]:
            findings.append({"severity": "low", "metric": "stack_coverage", "rule": "window_without_stack",
                             "recommendation": "%d/%d 个窗口没有可用栈帧"
                                               % (counters["windows_without_stack"], counters["windows"]),
                             "evidence": stack_result["tree_mode"]})
        top_category = next(iter(categories_total.items()), None)
        if top_category:
            findings.append({"severity": "medium" if top_category[1].get("pct_of_cpu", 0) >= 50 else "low",
                             "metric": "top_host_category", "rule": "category_dominates",
                             "recommendation": "Free 期间 host 主要类别 %s，占线程 CPU %.2f%%"
                                               % (top_category[0], top_category[1].get("pct_of_cpu", 0)),
                             "evidence": "categories"})
        if stack_result["stats"].get("collapsed_frames"):
            findings.append({"severity": "low", "metric": "collapsed_frames", "rule": "mechanical_frames",
                             "recommendation": "折叠机械帧 %d 个，self 已上提给父帧"
                                               % stack_result["stats"]["collapsed_frames"],
                             "evidence": "MECHANICAL_SUBSTR"})
        if stack_result.get("self_overlap_pct", 0) >= 5:
            findings.append({"severity": "medium", "metric": "self_overlap",
                             "rule": "same_thread_self_overlap",
                             "recommendation": "同线程 self 区间重叠 %.2f%%，CPU 口径可能高于线程 wall；"
                                               "建议结合原始 trace 复核重叠帧"
                                               % stack_result["self_overlap_pct"],
                             "evidence": "self_overlap_pct"})
        if basis == "samples":
            findings.append({"severity": "low", "metric": "metric_basis", "rule": "perf_samples",
                             "recommendation": "栈来源为 perf 样点，指标按 sample 计数，不代表毫秒",
                             "evidence": "perf_script"})
    if windows:
        if basis == "time":
            covered = sum(p["coverage"]["wall_covered_us"] for p in per) / 1000.0
            total = sum(w["end_ns"] - w["start_ns"] for w in windows) / 1e6
            summary = ("共 %d 个 Free 窗口，host CPU %.3fms（wall %.3fms，%.2fx）；wall 栈覆盖 %.1f%%；"
                       "主类别 %s；%d 个窗口无栈")
            summary %= (len(windows), stack_result["total_cpu_ns"] / 1e6, total,
                        (stack_result["total_cpu_ns"] / 1e6) / total if total else 0.0,
                        covered / total * 100 if total else 0.0,
                        next(iter(categories_total), "none"), counters["windows_without_stack"])
        else:
            samples = sum(p["coverage"].get("window_samples", 0) for p in per)
            summary = ("共 %d 个 Free 窗口；perf 样点 %d 个（按 sample 计数）；主类别 %s；%d 个窗口无栈"
                       % (len(windows), samples, next(iter(categories_total), "none"),
                          counters["windows_without_stack"]))
    else:
        summary = "未得到 Free 窗口：%s" % (degradations[-1] if degradations else "无可用数据")
    return {
        "skill": SKILL_NAME,
        "schema_version": SCHEMA_VERSION,
        "inputs": {
            "capture": str(output_dir), "trace": str(trace_path),
            "free_windows_json": str(free_json) if free_json else None,
            "rank": rank, "device": device, "stream": stream, "device_wide": stream is None,
        },
        "steps": [{"id": s["id"], "start_us": ns_to_us(s["start_ns"]), "end_us": ns_to_us(s["end_ns"]),
                   "start_ns": s["start_ns"], "end_ns": s["end_ns"],
                   "source": s.get("step_source") or step_source} for s in steps],
        "free_windows": windows,
        "threads": stack_result["global"]["top_threads"],
        "categories": categories_total,
        "top_functions": stack_result["global"]["top_functions"],
        "findings": findings,
        "summary": summary,
        "data_quality": {
            "sidecars": notes, "messages": messages, "degraded": degradations,
            "confidence": confidence,
            "window_source": window_source, "windows_from": windows_from,
            "step_source": step_source,
            "stack_source": stack_result["tree_mode"], "metric_basis": basis,
            "stack_present": stack_result["tree_mode"] != "none",
            "with_stack": stack_result["tree_mode"] in ("python_parent_id", "interval_nesting"),
            "collapsed_frames": stack_result["stats"].get("collapsed_frames", 0),
            "collapsed_self_us": ns_to_us(stack_result["stats"].get("collapsed_self_window_ns", 0)),
            "collapsed_self_total_us": ns_to_us(stack_result["stats"].get("collapsed_self_ns", 0)),
            "self_overlap_us": ns_to_us(stack_result.get("self_overlap_ns", 0)),
            "self_overlap_pct": stack_result.get("self_overlap_pct", 0.0),
            "collapsed_unattributed_us": ns_to_us(stack_result["stats"].get("collapsed_unattributed_ns", 0)),
            "counters": counters,
            "top_n_functions": top_functions, "top_n_stacks": top_stacks,
        },
    }


def render_markdown(env, top=20):
    dq = env["data_quality"]
    lines = ["# Free 窗口 host 调用栈归因", "", env["summary"], "", "| 指标 | 值 |", "|---|---|"]
    lines.append("| 窗口来源 | %s（%s） |" % (dq["window_source"], dq["windows_from"]))
    lines.append("| 栈来源 | %s（%s） |" % (dq["stack_source"], dq["metric_basis"]))
    lines.append("| 置信度 | %s |" % dq["confidence"])
    lines.append("| 有栈窗口 | %d / %d |" % (dq["counters"]["windows_with_stack"], dq["counters"]["windows"]))
    lines.append("| 折叠机械帧 | %d（%.3fms） |" % (dq["collapsed_frames"], dq["collapsed_self_us"] / 1000.0))
    weight_name = "self" if dq["metric_basis"] == "time" else "samples"
    share_name = "占 host CPU" if dq["metric_basis"] == "time" else "占比"
    lines += ["", "## 全局 top 函数", "",
              "| 类别 | %s | %s | 线程 | 函数 |" % (weight_name, share_name),
              "|---|---|---|---|---|"]
    for item in env["top_functions"][:top]:
        weight = ("%.3fms" % (item.get("self_us", 0) / 1000.0) if dq["metric_basis"] == "time"
                  else str(item.get("samples", 0)))
        pct = (item.get("self_pct_of_cpu", 0) if dq["metric_basis"] == "time"
               else item.get("sample_pct_of_cpu", 0))
        lines.append("| %s | %s | %.2f%% | %s | %s |" % (
            item["category"], weight, pct,
            ",".join(str(t["tid"]) for t in item["threads"]), item["name"]))
    lines += ["", "## 全局类别", "",
              "| 类别 | %s | %s |" % (weight_name, share_name),
              "|---|---|---|"]
    for category, value in env["categories"].items():
        weight = ("%.3fms" % (value.get("self_us", 0) / 1000.0) if dq["metric_basis"] == "time"
                  else str(value.get("samples", 0)))
        lines.append("| %s | %s | %.2f%% |" % (category, weight, value.get("pct_of_cpu", 0)))
    metric_basis = dq["metric_basis"]
    total_samples = sum(w.get("host_stack", {}).get("coverage", {}).get("window_samples", 0)
                        for w in env["free_windows"]) or 1

    def rank_key(window):
        coverage = (window.get("host_stack") or {}).get("coverage") or {}
        return -(coverage.get("thread_cpu_us", 0) if metric_basis == "time"
                 else coverage.get("window_samples", 0))

    ranked = sorted(env["free_windows"], key=rank_key)
    metric_head = "host CPU(µs)" if metric_basis == "time" else "samples"
    cover_head = "覆盖%" if dq["metric_basis"] == "time" else "样点"
    lines += ["", "## 窗口 Top %d" % top, "",
              "| id | step | wall(µs) | %s | %s | 主类别 | 主函数 |" % (metric_head, cover_head),
              "|---|---|---|---|---|---|---|"]
    for window in ranked[:top]:
        stack = window.get("host_stack") or {}
        categories = stack.get("categories") or {}
        top_category = next(iter(categories), "none")
        top_function = (stack.get("top_functions") or [{}])[0].get("name", "")
        coverage = stack.get("coverage") or {}
        if dq["metric_basis"] == "time":
            metric, cover = "%.1f" % coverage.get("thread_cpu_us", 0), "%.1f" % coverage.get("wall_coverage_pct", 0)
        else:
            metric = "%d" % coverage.get("window_samples", 0)
            cover = "%.1f%%" % (coverage.get("window_samples", 0) / total_samples * 100)
        lines.append("| %s | %s | %.1f | %s | %s | %s | %s |" % (
            window["id"], window.get("step"), window.get("duration_us", 0),
            metric, cover, top_category, top_function))
    if dq["degraded"]:
        lines += ["", "## 降级", ""] + ["- %s" % item for item in dq["degraded"]]
    return "\n".join(lines) + "\n"


def render_html(env, css, top=50):
    dq = env["data_quality"]
    rows = []
    metric_basis = dq["metric_basis"]
    total_samples = sum(w.get("host_stack", {}).get("coverage", {}).get("window_samples", 0)
                        for w in env["free_windows"]) or 1

    def rank_key(window):
        coverage = (window.get("host_stack") or {}).get("coverage") or {}
        return -(coverage.get("thread_cpu_us", 0) if metric_basis == "time"
                 else coverage.get("window_samples", 0))

    ranked = sorted(env["free_windows"], key=rank_key)
    for window in ranked[:top]:
        stack = window.get("host_stack") or {}
        categories = stack.get("categories") or {}
        top_category = next(iter(categories), "none")
        top_function = (stack.get("top_functions") or [{}])[0].get("name", "")
        coverage = stack.get("coverage") or {}
        if dq["metric_basis"] == "time":
            metric, cover = "%.1f" % coverage.get("thread_cpu_us", 0), "%.1f" % coverage.get("wall_coverage_pct", 0)
        else:
            metric = "%d" % coverage.get("window_samples", 0)
            cover = "%.1f%%" % (coverage.get("window_samples", 0) / total_samples * 100)
        rows.append("<tr><td>%s</td><td>%s</td><td>%.1f</td><td>%s</td><td>%s</td>"
                    "<td>%s</td><td>%s</td></tr>" % (
                        html_mod.escape(window["id"]), window.get("step"), window.get("duration_us", 0),
                        metric, cover, html_mod.escape(top_category), html_mod.escape(str(top_function))))
    steps = env["steps"]
    if steps:
        base = min(s["start_us"] for s in steps)
        total = (max(s["end_us"] for s in steps) - base) or 1.0
    elif env["free_windows"]:
        base = min(w["start_us"] for w in env["free_windows"])
        total = (max(w["end_us"] for w in env["free_windows"]) - base) or 1.0
    else:
        base, total = 0.0, 1.0
    colors = {"lock": "#B08A6A", "sync": "#8A6AB0", "comm": "#A06A8A", "syscall": "#6A8AB0",
              "alloc": "#8AB06A", "memcpy": "#6AB0A0", "logging": "#B0A06A",
              "frontend": "#6A6AB0", "framework": "#4A78A0", "other": "#9A9A9A", "gil": "#B06A6A",
              "kernel": "#606060"}
    segs = []
    for window in env["free_windows"]:
        stack = window.get("host_stack") or {}
        categories = stack.get("categories") or {}
        top_category = next(iter(categories), "other")
        left = (window["start_us"] - base) / total * 100.0
        width = max(0.05, window["duration_us"] / total * 100.0)
        segs.append('<div class="fseg" style="left:%.4f%%;width:%.4f%%;background:%s" '
                    'title="%s %s"></div>' % (
                        left, width, colors.get(top_category, "#9A9A9A"),
                        html_mod.escape(window["id"]), html_mod.escape(top_category)))
    degraded = "".join("<li>%s</li>" % html_mod.escape(item)
                       for item in dq["degraded"]) or "<li>无</li>"
    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>Free 窗口 host 调用栈归因</title><style>%s</style></head><body>
<div class="page on"><h1>Free 窗口 host 调用栈归因</h1>
<div class="sect"><p class="title-line">%s</p>
<p class="sem">窗口：%s（%s）；栈：%s（%s）；置信度：%s</p>
<div class="flame" style="height:26px;position:relative">%s</div>
<p class="sem">颜色=窗口内 host 主导类别；悬停看窗口 id。</p></div>
<div class="sect"><h3>窗口 Top %d（按 %s）</h3><table>
<tr><th>id</th><th>step</th><th>wall(µs)</th><th>%s</th><th>%s</th>
<th>主类别</th><th>主函数</th></tr>%s</table></div>
<div class="sect"><h3>降级说明</h3><ul>%s</ul></div>
</div></body></html>""" % (css, html_mod.escape(env["summary"]),
                          html_mod.escape(str(dq["window_source"])), dq["windows_from"],
                          html_mod.escape(str(dq["stack_source"])), dq["metric_basis"],
                          dq["confidence"], "".join(segs), top,
                          "host CPU" if metric_basis == "time" else "样点",
                          "host CPU(µs)" if metric_basis == "time" else "samples",
                          "覆盖%%" if metric_basis == "time" else "样点",
                          "".join(rows), degraded)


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


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def has_call_stack(event):
    if event.get("cat") != "cpu_op":
        return False
    args = event.get("args")
    if not isinstance(args, dict):
        return False
    for key, value in args.items():
        if re.sub(r"[^a-z]", "", str(key).lower()) in ("callstack", "stack"):
            return bool(parse_call_stack(value))
    return False


def analyse_capture(path, free_windows_json=None, rank=None, device=None, stream=None,
                    perf_script=None, perf_data=None, perf_time_offset_us=0.0,
                    cpuop_order="leaf_first", collapse=True, top_functions=10,
                    top_stacks=5, min_self_us=0.0):
    notes, messages, degradations = [], [], []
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
        if rank is not None and not db_path.stem.endswith("_%s" % rank):
            degradations.append("未找到 rank=%s 的 db，回退使用 %s" % (rank, db_path.name))

    events = []
    if trace_path.exists():
        try:
            events = read_json(trace_path)
            if not isinstance(events, list):
                raise ValueError("trace_view.json 不是事件数组")
        except (OSError, ValueError) as exc:
            degradations.append("trace_view.json 解析失败（%s），仅尝试侧车/perf" % exc)
            events = []
    else:
        degradations.append("缺少 trace_view.json，仅尝试侧车/perf")

    pnames = process_names(events)
    steps, step_source = resolve_steps(events, output_dir, db_path, degradations)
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
    if windows is None:
        windows, window_source = derive_windows(
            events, pnames, output_dir, db_path, steps, device, stream, degradations, messages)
        windows_from = "self_derived"
        if not windows:
            windows = []

    threads_meta, proc_meta = thread_maps(events)
    basis = "time"
    perf_attributions = None
    has_python_stack = any(event.get("cat") == "python_function" for event in events)
    has_cpu_stack = any(has_call_stack(event) for event in events)
    if not has_python_stack and not has_cpu_stack:
        perf_text = None
        if perf_script:
            try:
                perf_text = Path(perf_script).read_text(encoding="utf-8", errors="replace")
                notes.append(Path(perf_script).name)
            except OSError as exc:
                degradations.append("读取 --perf-script 失败（%s）" % exc)
        elif perf_data:
            perf_text = perf_script_text(perf_data, degradations)
            if perf_text is not None:
                notes.append(Path(perf_data).name)
        if perf_text:
            perf_attributions, perf_threads = parse_perf_script(
                perf_text, int(round(perf_time_offset_us * 1000.0)), windows)
            for (pid, tid), comm in perf_threads.items():
                threads_meta.setdefault((pid, tid), comm or ("Thread %s" % tid))
            basis = "samples"
            if not perf_attributions:
                degradations.append("perf script 未解析出样点")
            else:
                starts = [window["start_ns"] for window in windows]
                attributed = sum(1 for item in perf_attributions
                                 if bisect.bisect_right(starts, item[0]) > 0
                                 and windows[bisect.bisect_right(starts, item[0]) - 1]["end_ns"] > item[0])
                messages.append("栈来源改用 perf script（%d 个样点，按 sample 计数）"
                                % len(perf_attributions))
                if not attributed:
                    degradations.append("perf 样点未落入任何 Free 窗口，请用 --perf-time-offset-us 对齐时钟")
                elif attributed < len(perf_attributions):
                    messages.append("perf 样点中 %d/%d 落入 Free 窗口"
                                    % (attributed, len(perf_attributions)))
        else:
            degradations.append("未发现 python_function / cpu_op Call stack / perf 样点，"
                                "不产出 host 栈（请用 with_stack=true 重新采集）")

    stack_result = analyse_stacks(
        events, windows, basis, collapse, cpuop_order, top_functions, top_stacks,
        min_self_us, perf_attributions=perf_attributions,
        threads_meta=threads_meta, proc_meta=proc_meta)

    if stack_result["tree_mode"] == "none" and (has_python_stack or has_cpu_stack):
        degradations.append("存在 python_function/cpu_op 栈事件，但未解析出可用帧")
    env = build_envelope(str(path), output_dir, trace_path, free_windows_json, steps, step_source,
                         windows, window_source, windows_from, stack_result, degradations,
                         messages, notes, rank, device, stream, top_functions, top_stacks)
    return env


def main(argv=None):
    parser = argparse.ArgumentParser(description="Free 窗口 host 调用栈归因")
    parser.add_argument("capture")
    parser.add_argument("--free-windows-json")
    parser.add_argument("--json")
    parser.add_argument("--out-html")
    parser.add_argument("--rank", type=int, default=None)
    parser.add_argument("--device", type=int, default=None)
    parser.add_argument("--stream", type=int, default=None)
    parser.add_argument("--top-functions", type=int, default=10)
    parser.add_argument("--top-stacks", type=int, default=5)
    parser.add_argument("--min-self-us", type=float, default=0.0)
    parser.add_argument("--no-collapse", action="store_true")
    parser.add_argument("--cpu-op-stack-order", choices=("leaf_first", "root_first"),
                        default="leaf_first")
    parser.add_argument("--perf-script")
    parser.add_argument("--perf-data")
    parser.add_argument("--perf-time-offset-us", type=float, default=0.0)
    args = parser.parse_args(argv)

    try:
        env = analyse_capture(
            args.capture, args.free_windows_json, args.rank, args.device, args.stream,
            perf_script=args.perf_script, perf_data=args.perf_data,
            perf_time_offset_us=args.perf_time_offset_us,
            cpuop_order=args.cpu_op_stack_order, collapse=not args.no_collapse,
            top_functions=args.top_functions, top_stacks=args.top_stacks,
            min_self_us=args.min_self_us)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 3

    try:
        guard_output_paths(args.capture,
                           (args.free_windows_json, args.perf_script, args.perf_data),
                           (("--json", args.json), ("--out-html", args.out_html)))
        if args.json:
            Path(args.json).write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")
        if args.out_html:
            Path(args.out_html).write_text(render_html(env, load_css(), args.top_functions),
                                           encoding="utf-8")
    except (OSError, ValueError) as exc:
        print("ERROR: 输出路径不可用: %s" % exc, file=sys.stderr)
        return 3
    sys.stdout.write(render_markdown(env, args.top_functions))
    return 0


if __name__ == "__main__":
    sys.exit(main())
