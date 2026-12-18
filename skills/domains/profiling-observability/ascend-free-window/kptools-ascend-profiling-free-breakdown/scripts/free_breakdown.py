#!/usr/bin/env python3
"""NPU Free 时间细化分类。

把四分类中的 Free（设备空闲）按可行动子类拆分，回答“Free 时间到底在等什么”：
  host_busy > sync_wait > dispatch_gap > comm_align > memcpy_gap > unknown
（优先级从高到低，先匹配先归因）。

输入：capture 目录 / ASCEND_PROFILER_OUTPUT / trace_view.json（可选 analysis.db、
kernel_details.csv、ascend_pytorch_profiler_*.db 侧车）。

输出：--json（附录 A.1 信封，mode=single）+ --out-html 报告。

用法：
  python3 scripts/free_breakdown.py <capture> --json result.json --out-html report.html
"""

import argparse
import bisect
import csv
import glob
import html
import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        _s.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
SKILL_DIR = HERE.parent
SKILLS_DIR = SKILL_DIR.parent
CSS_PATH = SKILL_DIR / "assets" / "report.css"

OA_NAMES = {"Computing", "Communication", "Communication(Not Overlapped)", "Free"}
HOST_CATS = {"cpu_op", "enqueue", "dequeue"}
# 真正能代表 host 计算的叶子事件类别；python_function / user_annotation 是
# 跨整步的包装/栈帧，不能作为 host 覆盖证据（否则 Free 几乎全判 host_busy）。
HOST_EVIDENCE_CATS = {"cpu_op", "enqueue", "dequeue", "host_api", "operator",
                     "cann_api", "pytorch_api"}
WRAPPER_CATS = {"python_function", "user_annotation"}
AI_TASK_TYPES = {"AI_CORE", "AI_VECTOR_CORE", "MIX_AIC", "MIX_AIV", "AI_CPU", "DSA_SQE"}
CLASSES = ["host_busy", "sync_wait", "dispatch_gap", "comm_align", "memcpy_gap", "unknown"]

SYNC_HINTS = ("synchroniz", "query", "wait")
COMM_HINTS = ("hcom", "allreduce", "allgather", "reducescatter", "alltoall", "broadcast")
MEMCPY_HINTS = ("memcpy", "memset", "copy")


# ---------------------------------------------------------------------------
# 通用
# ---------------------------------------------------------------------------
def _ns(v):
    return int(round(float(v) * 1000.0))


def union(intervals):
    out = []
    for a, b in sorted((int(s), int(e)) for s, e in intervals if e > s):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def cover(intervals, a, b):
    return sum(max(0, min(e, b) - max(s, a)) for s, e in union(intervals))


def complement(intervals, a, b):
    out, prev = [], a
    for s, e in union(intervals):
        if e <= a or s >= b:
            continue
        if s > prev:
            out.append((prev, min(s, b)))
        prev = max(prev, e)
        if prev >= b:
            break
    if prev < b:
        out.append((prev, b))
    return out


def cover_sorted(starts, intervals, a, b):
    """已排序且互不重叠的区间集合与 [a,b] 的交集长度（bisect + 局部扫描）。"""
    if not intervals:
        return 0
    i = bisect.bisect_right(starts, a) - 1
    if i < 0:
        i = 0
    total = 0
    n = len(intervals)
    while i < n and intervals[i][0] < b:
        s, e = intervals[i]
        if e > a:
            total += min(e, b) - max(s, a)
        i += 1
    return total


def complement_sorted(intervals, a, b):
    """已排序且互不重叠区间集合在 [a,b] 内的补集。"""
    out, prev = [], a
    starts = [s for s, _e in intervals]
    i = bisect.bisect_right(starts, a) - 1
    if i < 0:
        i = 0
    n = len(intervals)
    while i < n and intervals[i][0] < b:
        s, e = intervals[i]
        if e <= a:
            i += 1
            continue
        if s > prev:
            out.append((prev, min(s, b)))
        prev = max(prev, e)
        if prev >= b:
            break
        i += 1
    if prev < b:
        out.append((prev, b))
    return out


def distance_to_sorted(starts, intervals, a, b):
    """窗口到已排序区间集合的最小距离（重叠为 0，bisect 定位邻域）。"""
    if not intervals:
        return None
    i = bisect.bisect_right(starts, b)
    best = None
    for j in (i - 1, i):
        if 0 <= j < len(intervals):
            s, e = intervals[j]
            if e < a:
                d = a - e
            elif s > b:
                d = s - b
            else:
                return 0
            if best is None or d < best:
                best = d
    return best


def locate_capture(path):
    p = Path(path).expanduser().resolve()
    if p.is_file():
        return p.parent, p
    if not p.exists():
        raise FileNotFoundError(f"输入不存在: {p}")
    out = p / "ASCEND_PROFILER_OUTPUT"
    if out.is_dir():
        trace = out / "trace_view.json"
        return out, trace if trace.exists() else None
    trace = p / "trace_view.json"
    if trace.exists() or (p / "analysis.db").exists():
        return p, trace if trace.exists() else None
    traces = sorted(p.rglob("trace_view.json"))
    if traces:
        return traces[0].parent, traces[0]
    raise FileNotFoundError(f"未找到 profiling 数据: {p}")


def load_trace(trace_path):
    if not trace_path or not Path(trace_path).exists():
        return [], None, 0
    with open(trace_path, encoding="utf-8", errors="replace") as fh:
        data = json.load(fh)
    if isinstance(data, dict):
        data = data.get("traceEvents") or data.get("events") or []
    events, ui_zero = [], None
    for e in data:
        if not isinstance(e, dict) or e.get("ph") != "X" or e.get("ts") is None:
            continue
        if ui_zero is None:
            ui_zero = _ns(e["ts"])
        events.append(
            (_ns(e["ts"]), _ns(e.get("dur") or 0), str(e.get("name") or ""),
             e.get("cat"), e.get("pid"), e.get("tid"), e.get("args") or {})
        )
    events.sort(key=lambda x: x[0])
    cnt = {}
    for _s, _d, _n, cat, pid, _t, _a in events:
        if cat in HOST_CATS:
            cnt[pid] = cnt.get(pid, 0) + 1
    # 无 cpu_op/enqueue/dequeue 时不假设首个事件（可能是设备）是 host：
    # 保留 None，只对已识别的 host 统计覆盖，避免把同 PID 的 kernel 排除出设备忙区间。
    host_pid = max(cnt, key=cnt.get) if cnt else None
    return events, host_pid, ui_zero or 0


def is_device_task(ev, host_pid):
    _, dur, name, cat, pid, _, args = ev
    if dur <= 0 or pid == host_pid or name in OA_NAMES:
        return False
    if "Synchronize" in name or "ProfilerStep#" in name:
        return False
    tt = str(args.get("Task Type") or args.get("task type") or "")
    # 真实 CANN trace 的设备任务类型在 args["Task Type"]，cat 常为 None。
    return (("task id" in args) or (cat in AI_TASK_TYPES) or (tt in AI_TASK_TYPES)
            or (name in ("Memcpy", "Memset")))


# ---------------------------------------------------------------------------
# step 与侧车
# ---------------------------------------------------------------------------
def _dbs(out_dir):
    return sorted(glob.glob(str(out_dir / "ascend_pytorch_profiler_*.db")))


def _step_time(out_dir):
    best = []
    for db in _dbs(out_dir):
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            rows = con.execute("SELECT id,startNs,endNs FROM STEP_TIME ORDER BY id").fetchall()
            con.close()
        except sqlite3.Error:
            continue
        rows = [(int(i), int(s), int(e)) for i, s, e in rows if e > s]
        if len(rows) > len(best):
            best = rows
    return best


def _native_free(out_dir):
    """analysis.db:StepTraceTime 的 free/preparing/stage，用于交叉核对与纯侧车降级。"""
    path = out_dir / "analysis.db"
    if not path.exists():
        return {}
    con = None
    rows = []
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            rows = con.execute(
                "SELECT step, free, preparing, stage FROM StepTraceTime"
            ).fetchall()
        except sqlite3.Error:
            rows = [
                (s, f, p, None)
                for s, f, p in con.execute("SELECT step, free, preparing FROM StepTraceTime")
            ]
    except sqlite3.Error:
        return {}
    finally:
        if con is not None:
            con.close()
    out = {}
    for s, f, p, stage in rows:
        free_ms = float(f or 0) / 1000.0
        prep_ms = float(p or 0) / 1000.0
        stage_ms = float(stage) / 1000.0 if stage is not None else free_ms + prep_ms
        if stage_ms < free_ms + prep_ms:
            stage_ms = free_ms + prep_ms
        out[int(s)] = {
            "free_ms": free_ms,
            "prep_ms": prep_ms,
            "stage_ms": stage_ms,
            "free_valid": f is not None,
        }
    return out


def _native_per_step(native_free):
    """纯侧车模式：用 StepTraceTime 构造 per_step；全部 Free 记为 unknown。"""
    per_step = []
    totals = {c: 0.0 for c in CLASSES}
    acc = 0.0
    for sid in sorted(native_free):
        v = native_free[sid]
        free_ms = round(v["free_ms"], 3)
        prep_ms = round(v["prep_ms"], 3)
        stage_ms = round(v["stage_ms"], 3)
        if stage_ms <= 0:
            stage_ms = free_ms + prep_ms
        item = {
            "step": sid,
            "start_ms": round(acc, 3),
            "end_ms": round(acc + stage_ms, 3),
            "dur_ms": stage_ms,
            "preparing_ms": prep_ms,
            "free_ms": free_ms,
            "free_ratio": round(free_ms / stage_ms, 4) if stage_ms else 0.0,
        }
        for c in CLASSES:
            item[f"{c}_ms"] = free_ms if c == "unknown" else 0.0
        totals["unknown"] += free_ms
        per_step.append(item)
        acc += stage_ms
    return per_step, totals, totals["unknown"], acc


def _csv_kernel_intervals(out_dir):
    """kernel_details.csv 的逐条设备执行区间（ns），用于 trace 缺设备事件时的 busy 补集。"""
    path = out_dir / "kernel_details.csv"
    if not path.exists():
        return []
    out = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for r in csv.DictReader(fh):
            try:
                start = float((r.get("Start Time(us)") or "").strip()) * 1000
                dur = float((r.get("Duration(us)") or "0").strip()) * 1000
            except (TypeError, ValueError):
                continue
            if dur > 0:
                out.append((int(start), int(start + dur)))
    return out


def _detect_steps(trace_path, events, out_dir):
    st = _step_time(out_dir)
    if st:
        return st, "STEP_TIME"
    path = out_dir / "kernel_details.csv"
    if path.exists():
        groups = {}
        with open(path, encoding="utf-8", errors="replace") as fh:
            for r in csv.DictReader(fh):
                try:
                    sid = int((r.get("Step Id") or "").strip())
                    start = float((r.get("Start Time(us)") or "").strip()) * 1000
                    dur = float((r.get("Duration(us)") or "0").strip()) * 1000
                except (TypeError, ValueError):
                    continue
                g = groups.setdefault(sid, [start, start + dur])
                g[0] = min(g[0], start)
                g[1] = max(g[1], start + dur)
        if groups:
            return [(sid, int(groups[sid][0]), int(groups[sid][1])) for sid in sorted(groups)], "kernel_details"
    if trace_path and events:
        for cand in (
            SKILLS_DIR / "kptools-ascend-profiling-analysis-nostack/scripts/detect_steps.py",
            *SKILLS_DIR.glob("*/kptools-ascend-profiling-analysis-nostack/scripts/detect_steps.py"),
            *(
                SKILLS_DIR.parent.glob("*/kptools-ascend-profiling-analysis-nostack/scripts/detect_steps.py")
                if (SKILLS_DIR.parent / "domain.yaml").is_file()
                else ()
            ),
        ):
            if Path(cand).exists():
                spec = importlib.util.spec_from_file_location("fb_detect_steps", cand)
                m = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(m)
                try:
                    res = m.detect(str(trace_path))
                    steps = [(s["id"], s["start_ns"], s["end_ns"]) for s in res["steps"]]
                    if steps:
                        return steps, f"detect_steps({res.get('source')})"
                except Exception:
                    pass
                break
    lo = min(e[0] for e in events) if events else 0
    hi = max(e[0] + e[1] for e in events if e[1] > 0) if events else lo
    return [(0, lo, hi)], "window"


# ---------------------------------------------------------------------------
# 归因
# ---------------------------------------------------------------------------
def classify_window(a, b, ctx):
    total = b - a
    if total <= 0:
        return "unknown"

    host_cov = cover_sorted(ctx["host_starts"], ctx["host"], a, b)
    sync_cov = cover_sorted(ctx["sync_starts"], ctx["sync"], a, b)
    if host_cov / total >= 0.5 and sync_cov / total < 0.3:
        return "host_busy"

    if sync_cov / total >= 0.2:
        return "sync_wait"

    # dispatch_gap：最近一次 enqueue 必须发生在上一个设备任务之后，
    # 避免很早以前的 stale enqueue 把后续普通空闲误判为下发间隙。
    prev_dev_end = None
    i = bisect.bisect_right(ctx["dev_ends"], a) - 1
    if i >= 0:
        prev_dev_end = ctx["dev_ends"][i]
    last_enq_end = None
    j = bisect.bisect_right(ctx["enqueue_ends"], b) - 1
    if j >= 0:
        last_enq_end = ctx["enqueue_ends"][j]
    prev_enq = last_enq_end is not None and (
        prev_dev_end is None or last_enq_end >= prev_dev_end
    )
    next_dev = ctx["next_device_start"](b)
    if prev_enq and next_dev is not None and host_cov / total < 0.3:
        return "dispatch_gap"

    eps = max(int(0.3e6), int(0.2 * total))
    if ctx["comm"] and distance_to_sorted(ctx["comm_starts"], ctx["comm"], a, b) <= eps:
        return "comm_align"
    if ctx["memcpy"] and distance_to_sorted(ctx["memcpy_starts"], ctx["memcpy"], a, b) <= eps:
        return "memcpy_gap"
    return "unknown"


def analyze(path, min_window_ms=0.05):
    out_dir, trace_path = locate_capture(path)
    events, host_pid, ui_zero = load_trace(trace_path)
    notes, degradations = [], []
    sidecars = [trace_path.name] if trace_path else []
    if trace_path is None:
        degradations.append("未找到 trace_view.json，仅能用侧车总 Free，无法细分类")

    steps, step_source = _detect_steps(trace_path, events, out_dir)
    if not steps:
        raise ValueError("未切出 step")
    native_free = _native_free(out_dir)
    if native_free:
        sidecars.append("analysis.db:StepTraceTime")
    csv_intervals = _csv_kernel_intervals(out_dir)
    if csv_intervals:
        sidecars.append("kernel_details.csv")
    # 纯侧车仅指「无 trace 且无 CSV 执行区间」；有 CSV 时仍可算设备 busy 补集。
    pure_sidecar = (not events) and bool(native_free) and not csv_intervals
    if not events and not native_free:
        degradations.append("没有可用的 trace 与 analysis.db，无法计算 Free")

    oa_busy, comm_ivs = [], []
    host_ivs, sync_ivs, memcpy_ivs = [], [], []
    enqueue_ends = []
    dev_ivs = []
    for ev in events:
        ts, dur, name, cat, pid, _tid, args = ev
        if dur <= 0:
            continue
        end = ts + dur
        if name in ("Computing", "Communication(Not Overlapped)", "Communication"):
            oa_busy.append((ts, end))
        if name == "Communication":
            comm_ivs.append((ts, end))
        low = name.lower()
        if any(h in low for h in SYNC_HINTS) and not name.startswith("ProfilerStep#"):
            # 设备级同步（AscendCL@aclrtSynchronizeDevice*）常落在 CANN pid，
            # 不能只统计 host_pid，否则真实 trace 的同步等待恒为 0。
            sync_ivs.append((ts, end))
        if pid == host_pid:
            is_wrapper = cat in WRAPPER_CATS or name.startswith("ProfilerStep#")
            if cat == "enqueue":
                enqueue_ends.append(end)
            if not is_wrapper and (cat in HOST_EVIDENCE_CATS or name.startswith("aten::")):
                host_ivs.append((ts, end))
        if is_device_task(ev, host_pid):
            dev_ivs.append((ts, end))
            low = name.lower()
            if any(h in low for h in COMM_HINTS):
                comm_ivs.append((ts, end))
            if name in ("Memcpy", "Memset") or any(h in low for h in MEMCPY_HINTS):
                memcpy_ivs.append((ts, end))
        if name in ("Memcpy", "Memset") or cat in ("HostToDevice", "DeviceToHost"):
            memcpy_ivs.append((ts, end))

    if not events:
        degradations.append("trace 不可用，Free 只能整块计入 unknown")
    if not dev_ivs and not oa_busy and csv_intervals:
        dev_ivs = list(csv_intervals)
        if events:
            degradations.append("trace 无设备任务/Overlap Analysis，设备忙区间改用 kernel_details.csv")
    busy = union(oa_busy) if oa_busy else union(dev_ivs)
    if not busy:
        degradations.append("无设备 busy 区间，Free 无法切窗")

    dev_starts = sorted(s for s, _e in union(dev_ivs))
    dev_ends = sorted(e for _s, e in union(dev_ivs))

    def next_device_start(t):
        i = bisect.bisect_left(dev_starts, t)
        return dev_starts[i] if i < len(dev_starts) else None

    host_u, sync_u, comm_u, memcpy_u = (union(host_ivs), union(sync_ivs),
                                         union(comm_ivs), union(memcpy_ivs))
    ctx = {
        "host": host_u,
        "host_starts": [s for s, _e in host_u],
        "sync": sync_u,
        "sync_starts": [s for s, _e in sync_u],
        "comm": comm_u,
        "comm_starts": [s for s, _e in comm_u],
        "memcpy": memcpy_u,
        "memcpy_starts": [s for s, _e in memcpy_u],
        "enqueue_ends": sorted(enqueue_ends),
        "dev_ends": dev_ends,
        "next_device_start": next_device_start,
    }

    min_window_ns = int(min_window_ms * 1e6)
    per_step = []
    windows = []
    for sid, start, end in steps:
        windows_all = complement_sorted(busy, start, end)
        # 首个从 step 起点开始的空窗：仅当本步有设备活动、且该窗口不是
        # host/sync 主导时才算 Preparing，避免把 step 起点的 host_busy/
        # sync_wait 大片空闲藏进 Preparing。
        prep_ns = 0
        if windows_all and windows_all[0][0] <= start + 1000:
            a, b = windows_all[0]
            dur = b - a
            step_has_busy = any(s < end and e > start for s, e in busy)
            # 与 classify_window 共用同一判定：host_busy / sync_wait 主导的窗口不得计入 Preparing。
            first_cls = classify_window(a, b, ctx) if dur > 0 else "unknown"
            if (
                step_has_busy
                and dur > 0
                and first_cls not in ("host_busy", "sync_wait")
            ):
                prep_ns = dur
                windows_all = windows_all[1:]
        counts = {c: 0 for c in CLASSES}
        for a, b in windows_all:
            dur = b - a
            if dur < min_window_ns:
                continue
            cls = classify_window(a, b, ctx)
            counts[cls] += dur
            windows.append({"step": sid, "start_ms": round((a - ui_zero) / 1e6, 3),
                            "dur_ms": round(dur / 1e6, 3), "class": cls})
        total = sum(counts.values())
        item = {
            "step": sid,
            "start_ms": round((start - ui_zero) / 1e6, 3),
            "end_ms": round((end - ui_zero) / 1e6, 3),
            "dur_ms": round((end - start) / 1e6, 3),
            "preparing_ms": round(prep_ns / 1e6, 3),
            "free_ms": round(total / 1e6, 3),
            "free_ratio": round(total / (end - start), 4) if end > start else 0.0,
        }
        for c in CLASSES:
            item[f"{c}_ms"] = round(counts[c] / 1e6, 3)
        per_step.append(item)

    totals = {c: sum(s[f"{c}_ms"] for s in per_step) for c in CLASSES}
    free_total = sum(totals.values())
    span = sum(s["dur_ms"] for s in per_step) or 1.0
    unknown_ratio = totals["unknown"] / free_total if free_total else 0.0
    if pure_sidecar:
        step_source = "analysis.db:StepTraceTime"
        per_step, totals, free_total, native_span = _native_per_step(native_free)
        span = native_span or 1.0
        unknown_ratio = 1.0 if free_total > 0 else 0.0
        windows = []
        degradations.append(
            "纯侧车模式：仅 analysis.db:StepTraceTime，全部 Free 计入 unknown；无事件级窗口"
        )
        notes.append(
            "纯侧车模式：start_ms/end_ms 由 StepTraceTime 的 stage 累加重建，不是 trace 时间戳"
        )
    if unknown_ratio > 0.3:
        degradations.append(f"unknown 占比 {unknown_ratio:.0%} > 30%，Free 归因可信度有限")

    native_total = sum(v["free_ms"] for v in native_free.values())
    native_checkable = bool(native_free) and all(
        v.get("free_valid") for v in native_free.values()
    )
    native_mismatch = False
    if native_free and not pure_sidecar:
        if native_checkable:
            # 有效零值也参与核对：阈值取 max(20%, 0.5ms)。
            delta = abs(free_total - native_total)
            if delta > max(0.2 * native_total, 0.5):
                native_mismatch = True
                degradations.append(
                    f"计算 Free {free_total:.3f}ms 与 analysis.db {native_total:.3f}ms 偏差 > 阈值"
                )
        else:
            notes.append("analysis.db Free 字段存在缺失（NULL），跳过与 trace 的交叉核对")

    metrics = [
        {"name": "free_total_ms", "unit": "ms", "base": round(free_total, 3), "cand": None,
         "delta": None, "delta_pct": None, "verdict": "info", "noise_band": None,
         "evidence": "analysis.db:StepTraceTime" if pure_sidecar else "各 step 设备 busy 补集"},
        {"name": "free_ratio", "unit": "ratio", "base": round(free_total / span, 4) if span else 0.0,
         "cand": None, "delta": None, "delta_pct": None, "verdict": "info", "noise_band": None,
         "evidence": "free_total / step 总跨度"},
    ]
    for c in CLASSES:
        metrics.append(
            {"name": f"free_{c}_ms", "unit": "ms", "base": round(totals[c], 3), "cand": None,
             "delta": None, "delta_pct": None,
             "verdict": "regressed" if c == "unknown" and unknown_ratio > 0.3 else "info",
             "noise_band": None, "evidence": "归因优先级: " + " > ".join(CLASSES[:-1])}
        )
    metrics.append(
        {"name": "free_unknown_pct", "unit": "pct", "base": round(unknown_ratio * 100.0, 2), "cand": None,
         "delta": None, "delta_pct": None,
         "verdict": "regressed" if unknown_ratio > 0.3 else "info",
         "noise_band": None, "evidence": "unknown / free_total"}
    )

    windows.sort(key=lambda w: w["dur_ms"], reverse=True)
    conf = "high"
    if not events:
        conf = "low"
    elif (
        not busy
        or unknown_ratio > 0.3
        or step_source in ("window", "detect_steps(trace)")
    ):
        conf = "medium"
    if native_mismatch and conf == "high":
        conf = "medium"

    if free_total > 0:
        summary = (
            f"Free {free_total:.3f}ms，占比 {free_total / span:.0%}；"
            f"主要构成 {max(CLASSES, key=lambda c: totals[c])}，unknown {unknown_ratio:.0%}"
        )
    else:
        summary = "Free 0.000ms；没有可归因的设备空闲窗口"
    notes.extend([
        "子类优先级：host_busy > sync_wait > dispatch_gap > comm_align > memcpy_gap > unknown",
        "comm_align/memcpy_gap 阈值 = max(0.3ms, 20% 窗口)；短于 --min-window-ms 的窗口忽略",
        "Preparing 仅在 step 有设备活动且首空窗非 host/sync 主导时计入",
    ])
    return {
        "skill": "kptools-ascend-profiling-free-breakdown",
        "schema_version": 1,
        "mode": "single",
        "inputs": {"base": str(Path(path).resolve()), "cand": None, "steps": step_source},
        "data_quality": {"sidecars": sidecars, "degraded": degradations, "confidence": conf},
        "metrics": metrics,
        "per_step": per_step,
        "free_windows": windows[:50],
        "summary": summary,
        "notes": notes,
    }


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------
def esc(s):
    return html.escape(str(s), quote=True)


def _css():
    try:
        return CSS_PATH.read_text(encoding="utf-8")
    except OSError:
        return "body{font-family:sans-serif;margin:24px}"


def _table(headers, rows):
    head = "".join(f"<th>{esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


COLORS = {
    "host_busy": "#B08968", "sync_wait": "#A88C8C", "dispatch_gap": "#6F8FA3",
    "comm_align": "#95879F", "memcpy_gap": "#869B85", "unknown": "#C9CFD4",
}


def render_html(result):
    rows = [[m["name"], m["base"], m["unit"], esc(m["evidence"])] for m in result["metrics"]]
    step_rows = []
    for s in result["per_step"]:
        step_rows.append(
            [s["step"], s["dur_ms"], s["free_ms"], f'{s["free_ratio"]:.1%}', s["preparing_ms"]]
            + [s[f"{c}_ms"] for c in CLASSES]
        )
    bars = []
    span = sum(s["dur_ms"] for s in result["per_step"]) or 1
    for s in result["per_step"]:
        width = s["dur_ms"] / span * 100
        segs = []
        acc = 0.0
        for c in CLASSES:
            v = s[f"{c}_ms"]
            if v <= 0:
                continue
            left = acc / s["dur_ms"] * 100 if s["dur_ms"] else 0
            w = v / s["dur_ms"] * 100
            segs.append(
                f'<div class="fseg" style="left:{left:.3f}%;width:{w:.3f}%;'
                f'background:{COLORS[c]}" title="{c}: {v}ms">{c}</div>'
            )
            acc += v
        bars.append(
            f'<div style="position:relative;height:22px;width:{width:.3f}%;display:inline-block">'
            f'{"".join(segs)}</div>'
        )
    wrows = [[w["step"], w["start_ms"], w["dur_ms"], w["class"]] for w in result["free_windows"]]
    degraded = "".join(f"<li>{esc(d)}</li>" for d in result["data_quality"]["degraded"]) or "<li>无</li>"
    notes_html = "".join(f"<li>{esc(n)}</li>" for n in result["notes"]) or "<li>无</li>"
    legend = "".join(
        f'<span class="chip" style="background:{COLORS[c]}"></span>{c}' for c in CLASSES
    )
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>Free 细化分类</title><style>{_css()}</style></head><body><div class="page on">
<h1>NPU Free 时间细化分类</h1>
<div class="sect"><p class="sem">输入：{esc(result["inputs"]["base"])}</p>
<p class="sem">{esc(result["summary"])}；置信度 <b>{esc(result["data_quality"]["confidence"])}</b></p>
<p class="sem">step 来源：{esc(result["inputs"]["steps"])}</p>
<div class="flame" style="height:26px;white-space:nowrap">{"".join(bars)}</div>
<p class="sem">{legend}</p></div>
<h2 class="s-P1">判定指标</h2><div class="sect">{_table(["指标","值","单位","依据"], rows)}</div>
<h2 class="s-P2">每 step 构成</h2><div class="sect">{_table(["step","dur(ms)","free(ms)","free 占比","preparing(ms)"]
        + [f"{c}(ms)" for c in CLASSES], step_rows)}</div>
<h2 class="s-P2">Top Free 窗口</h2><div class="sect">{_table(["step","start(ms)","dur(ms)","归因"], wrows)}</div>
<h2 class="s-P3">降级项</h2><div class="sect"><ul>{degraded}</ul></div>
<h2 class="s-P3">说明</h2><div class="sect"><ul>{notes_html}</ul></div>
<h2 class="s-P3">归因优先级与限制</h2><div class="sect">
<p class="sem">优先级：host_busy &gt; sync_wait &gt; dispatch_gap &gt; comm_align &gt; memcpy_gap &gt; unknown。</p>
<p class="sem">Free 窗口 = step 内设备 busy 的补集；step 起点首个空窗仅在本步有设备活动且不是 host/sync 主导时按 Preparing 处理。
comm_align / memcpy_gap 用“窗口到通信/拷贝事件的距离”判定，阈值 max(0.3ms, 20% 窗口)。
unknown 占比超过 30% 时显式告警，不给出确定性结论；纯侧车模式的时间戳为 StepTraceTime 累加重建。</p></div>
</div></body></html>"""


def validate(env):
    """家族统一信封自检：必需字段/类型/枚举检查。"""
    errs = []
    if not isinstance(env, dict):
        return ["信封必须是 JSON 对象"]
    for k in ("skill", "schema_version", "mode", "inputs", "data_quality",
              "metrics", "per_step", "summary", "notes"):
        if k not in env:
            errs.append(f"缺 {k}")
    if env.get("schema_version") != 1:
        errs.append("schema_version 应为 1")
    if env.get("mode") not in ("pair", "single"):
        errs.append("mode 非法")
    dq = env.get("data_quality") or {}
    for k in ("sidecars", "degraded", "confidence"):
        if k not in dq:
            errs.append(f"data_quality 缺 {k}")
    if dq.get("confidence") not in ("high", "medium", "low"):
        errs.append("confidence 非法")
    if not isinstance(dq.get("sidecars"), list):
        errs.append("sidecars 非数组")
    if not isinstance(dq.get("degraded"), list):
        errs.append("degraded 非数组")
    metrics = env.get("metrics")
    if not isinstance(metrics, list) or not metrics:
        errs.append("metrics 必须是非空数组")
        metrics = metrics if isinstance(metrics, list) else []
    for i, m in enumerate(metrics):
        if not isinstance(m, dict):
            errs.append(f"metrics[{i}] 非对象")
            continue
        for k in ("name", "unit", "base", "cand", "delta", "verdict", "evidence"):
            if k not in m:
                errs.append(f"metrics[{i}] 缺 {k}")
        if m.get("verdict") not in ("improved", "regressed", "noise", "info"):
            errs.append(f"metrics[{i}].verdict 非法")
        if not m.get("evidence"):
            errs.append(f"metrics[{i}].evidence 不能为空")
    if not isinstance(env.get("per_step"), list):
        errs.append("per_step 非数组")
    if not isinstance(env.get("summary"), str) or not env.get("summary"):
        errs.append("summary 必须是非空字符串")
    if not isinstance(env.get("notes"), list):
        errs.append("notes 非数组")
    return errs


def main(argv=None):
    ap = argparse.ArgumentParser(description="NPU Free 时间细化分类")
    ap.add_argument("capture")
    ap.add_argument("--json", dest="json_path")
    ap.add_argument("--out-html", dest="html_path")
    ap.add_argument("--min-window-ms", type=float, default=0.05)
    args = ap.parse_args(argv)
    try:
        result = analyze(args.capture, args.min_window_ms)
    except Exception as exc:
        if args.html_path:
            Path(args.html_path).write_text(
                f"<!doctype html><meta charset='utf-8'><h1>Free 分析失败</h1><p>{esc(exc)}</p>",
                encoding="utf-8")
        print(f"错误: {exc}", file=sys.stderr)
        return 3
    errs = validate(result)
    if errs:
        print("警告：JSON 不符合家族统一信封: " + "; ".join(errs), file=sys.stderr)
    if args.json_path:
        Path(args.json_path).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.html_path:
        Path(args.html_path).write_text(render_html(result), encoding="utf-8")
    print(result["summary"])
    for d in result["data_quality"]["degraded"]:
        print(f"  degrade: {d}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
