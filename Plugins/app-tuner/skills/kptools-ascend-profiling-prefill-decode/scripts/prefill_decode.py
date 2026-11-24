#!/usr/bin/env python3
"""Prefill / Decode 阶段区分标注。

在没有 step 提示词的 vLLM trace 上，给每个 step 打阶段标签：
prefill / decode / mixed / unknown，并输出阶段时间线与占比。

信号（多信号打分，权重见 references/signals.md）：
  - kernel 签名：attention / GEMM / 采样类算子的数量与时长占比；
  - 单步 kernel 数与平均 kernel 时长（相对全局中位数）；
  - 小 kernel 占比（decode 典型）；
  - host enqueue 密度与通信时长占比。

输入：capture 目录 / ASCEND_PROFILER_OUTPUT / trace_view.json
     （可选 kernel_details.csv、ascend_pytorch_profiler_*.db、analysis.db）

用法：
  python3 scripts/prefill_decode.py <capture> --json result.json --out-html report.html \
      [--truth labels.json]
"""

import argparse
import bisect
import csv
import glob
import html
import importlib.util
import json
import sqlite3
import statistics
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
AI_TASK_TYPES = {"AI_CORE", "AI_VECTOR_CORE", "MIX_AIC", "MIX_AIV", "AI_CPU", "DSA_SQE"}

ATTENTION_HINTS = ("attention", "flash", "paged", "infer_attention", "prompt_flash", "mla", "_pa_")
SAMPLE_HINTS = ("topk", "top_k", "softmax", "argmax", "multinomial", "sampler", "sampling",
                "sort", "randomuniform", "penalty", "logits")
QUANT_HINTS = ("quant", "dequant", "dynamicquant", "w8a8", "w4a8", "antiquant")
GEMM_HINTS = ("matmul", "gemm", "linear")
COMM_HINTS = ("hcom", "allreduce", "allgather", "reducescatter", "alltoall", "broadcast")

LABELS = ("prefill", "decode", "mixed", "unknown")
CALIBRATED_VLLM_VERSION = "0.23.0rc1"
FOUR_CLASS = ("Computing", "Communication", "Communication(Not Overlapped)", "Free")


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


def _match(name, hints):
    low = name.lower()
    return any(h in low for h in hints)


def locate_capture(path):
    p = Path(path).expanduser().resolve()
    if p.is_file():
        name = p.name
        suffix = p.suffix.lower()
        # 按后缀分派：侧车文件不能当 trace 做 json.load。
        if suffix == ".json" and name != "analysis.db":
            return p.parent, p
        if name == "analysis.db" or suffix == ".db" or suffix == ".csv":
            if suffix == ".csv" and name != "kernel_details.csv":
                raise FileNotFoundError(f"不支持的 CSV 输入（仅 kernel_details.csv）: {p}")
            return p.parent, None
        raise FileNotFoundError(f"无法识别的输入文件（需要 trace_view.json / kernel_details.csv / *.db）: {p}")
    if not p.exists():
        raise FileNotFoundError(f"输入不存在: {p}")
    out = p / "ASCEND_PROFILER_OUTPUT"
    if out.is_dir():
        trace = out / "trace_view.json"
        return out, trace if trace.exists() else None
    trace = p / "trace_view.json"
    if trace.exists():
        return p, trace
    if ((p / "analysis.db").exists() or (p / "kernel_details.csv").exists()
            or any(p.glob("ascend_pytorch_profiler_*.db"))):
        return p, None
    traces = sorted(p.rglob("trace_view.json"))
    if traces:
        return traces[0].parent, traces[0]
    raise FileNotFoundError(
        f"缺少 trace_view.json，且无任何 step 侧车"
        f"（kernel_details.csv / ascend_pytorch_profiler_*.db / analysis.db）: {p}"
    )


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
    # 无 host 类别时不假设首个事件（可能是设备）是 host：保留 None，靠 task id/cat 识别设备。
    host_pid = max(cnt, key=cnt.get) if cnt else None
    return events, host_pid, ui_zero or 0


def is_device_task(ev, host_pid):
    _, dur, name, cat, pid, _, args = ev
    if dur <= 0 or pid == host_pid or name in OA_NAMES:
        return False
    if "Synchronize" in name or "ProfilerStep#" in name:
        return False
    return ("task id" in args) or (cat in AI_TASK_TYPES) or (name in ("Memcpy", "Memset"))


# ---------------------------------------------------------------------------
# step 与 kernel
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


def _steps_from_analysis_db(out_dir):
    """仅 analysis.db:StepTraceTime 时，用 stage（缺省 free+preparing）累加构造相对步边界。"""
    path = out_dir / "analysis.db"
    if not path.exists():
        return []
    rows = []
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            rows = con.execute("SELECT step, free, preparing, stage FROM StepTraceTime").fetchall()
        except sqlite3.Error:
            try:
                rows = [
                    (s, f, p, None)
                    for s, f, p in con.execute(
                        "SELECT step, free, preparing FROM StepTraceTime"
                    )
                ]
            except sqlite3.Error:
                rows = []
        con.close()
    except sqlite3.Error:
        return []
    steps, acc_ns = [], 0.0
    for sid, free, prep, stage in sorted(rows, key=lambda x: int(x[0])):
        try:
            sid = int(sid)
            free_ms = float(free or 0) / 1000.0
            prep_ms = float(prep or 0) / 1000.0
            dur_ms = float(stage) / 1000.0 if stage is not None else free_ms + prep_ms
        except (TypeError, ValueError):
            continue
        if dur_ms <= 0:
            continue
        start_ns = int(round(acc_ns))
        acc_ns += dur_ms * 1e6
        steps.append((sid, start_ns, int(round(acc_ns))))
    return steps


def detect_steps(trace_path, events, out_dir):
    """优先级：ProfilerStep#N → STEP_TIME → kernel_details → analysis.db → detect_steps.py → 整窗。"""
    marker = {}
    for ev in events:
        if ev[2].startswith("ProfilerStep#") and ev[1] > 0:
            try:
                sid = int(ev[2].split("#", 1)[1].split()[0])
            except (IndexError, ValueError):
                continue
            marker[sid] = (sid, ev[0], ev[0] + ev[1])
    if len(marker) >= 2:
        return [marker[k] for k in sorted(marker)], "ProfilerStep#N"
    st = _step_time(out_dir)
    if st:
        return st, "STEP_TIME"
    kd_path = out_dir / "kernel_details.csv"
    if kd_path.exists():
        groups = {}
        try:
            with open(kd_path, encoding="utf-8", errors="replace") as fh:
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
        except OSError:
            groups = {}
        if groups:
            return [(sid, int(groups[sid][0]), int(groups[sid][1])) for sid in sorted(groups)], "kernel_details"
    # analysis.db 的 StepTraceTime 是相对累加边界，没有绝对起点；有 trace 事件时
    # 直接使用会和 trace 的 ts 时间基错配（导致 kernel 全被区间过滤丢弃），
    # 因此只在完全没有 trace 事件时启用，与 SKILL 输入表口径一致。
    side_step = _steps_from_analysis_db(out_dir) if not events else []
    if side_step:
        return side_step, "analysis.db:StepTraceTime"
    if trace_path:
        for cand in (
            SKILLS_DIR / "kptools-ascend-profiling-analysis-nostack/scripts/detect_steps.py",
            *SKILLS_DIR.glob("*/kptools-ascend-profiling-analysis-nostack/scripts/detect_steps.py"),
        ):
            if Path(cand).exists():
                spec = importlib.util.spec_from_file_location("pd_detect_steps", cand)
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
    if not events:
        # 没有 trace 也没有任何侧车步边界：不伪造 0~0 的步，交由上层明确报告缺失。
        return [], "missing"
    lo = min(e[0] for e in events)
    his = [e[0] + e[1] for e in events if e[1] > 0]
    hi = max(his) if his else lo
    return [(0, lo, hi)], "window"


def _num_or_none(value):
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def load_kernels(out_dir, events, host_pid, steps):
    """返回 {step_id: [kernel dict]} 与来源。"""
    path = out_dir / "kernel_details.csv"
    if path.exists():
        groups = {}
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                for r in csv.DictReader(fh):
                    try:
                        sid = int((r.get("Step Id") or "").strip())
                        dur = float((r.get("Duration(us)") or "0").strip())
                    except (TypeError, ValueError):
                        continue
                    name = (r.get("Name") or "").strip()
                    if not name or dur <= 0:
                        continue
                    start_us = _num_or_none(r.get("Start Time(us)"))
                    item = {"name": name, "dur_us": dur,
                            "type": (r.get("Type") or "").strip()}
                    if start_us is not None:
                        item["start_ns"] = int(round(start_us * 1000))
                        item["end_ns"] = item["start_ns"] + int(round(dur * 1000))
                    groups.setdefault(sid, []).append(item)
        except OSError:
            groups = {}
        if groups:
            return groups, "kernel_details.csv"
    if not events:
        return {}, "none"
    starts = [s for _i, s, _e in steps]
    groups = {}
    for ev in events:
        if not is_device_task(ev, host_pid):
            continue
        idx = max(0, min(len(steps) - 1, bisect.bisect_right(starts, ev[0]) - 1))
        sid, step_start, step_end = steps[idx]
        # 只接受真正落在该步 [start,end) 内的事件，避免预热/空档/收尾挤进相邻步。
        if not (step_start <= ev[0] < step_end):
            continue
        groups.setdefault(sid, []).append(
            {"name": ev[2], "dur_us": ev[1] / 1000.0, "type": ev[3] or "",
             "start_ns": ev[0], "end_ns": ev[0] + ev[1]}
        )
    return groups, "trace_view.json"


def enqueue_by_step(events, host_pid, steps):
    starts = [s for _i, s, _e in steps]
    out = {}
    for ev in events:
        if ev[3] != "enqueue" or ev[4] != host_pid:
            continue
        idx = max(0, min(len(steps) - 1, bisect.bisect_right(starts, ev[0]) - 1))
        sid, step_start, step_end = steps[idx]
        if step_start <= ev[0] < step_end:
            out[sid] = out.get(sid, 0) + 1
    return out


# ---------------------------------------------------------------------------
# 特征与判定
# ---------------------------------------------------------------------------
def step_features(kernels):
    total = len(kernels)
    dur_total = sum(k["dur_us"] for k in kernels)
    attn = [k for k in kernels if _match(k["name"], ATTENTION_HINTS)]
    gemm = [k for k in kernels if _match(k["name"], GEMM_HINTS)]
    sample = [k for k in kernels if _match(k["name"], SAMPLE_HINTS)]
    quant = [k for k in kernels if _match(k["name"], QUANT_HINTS)]
    comm = [k for k in kernels if _match(k["name"], COMM_HINTS)]
    small = [k for k in kernels if k["dur_us"] < 50.0]
    return {
        "kernel_count": total,
        "kernel_dur_ms": round(dur_total / 1000.0, 3),
        "mean_kernel_us": round(dur_total / total, 3) if total else 0.0,
        "median_kernel_us": round(statistics.median(k["dur_us"] for k in kernels), 3) if total else 0.0,
        "attention_count": len(attn),
        "attention_dur_share": round(sum(k["dur_us"] for k in attn) / dur_total, 4) if dur_total else 0.0,
        "gemm_dur_share": round(sum(k["dur_us"] for k in gemm) / dur_total, 4) if dur_total else 0.0,
        "sample_count": len(sample),
        "sample_ratio": round(len(sample) / total, 4) if total else 0.0,
        "quant_count": len(quant),
        "quant_ratio": round(len(quant) / total, 4) if total else 0.0,
        "small_kernel_ratio": round(len(small) / total, 4) if total else 0.0,
        "comm_dur_share": round(sum(k["dur_us"] for k in comm) / dur_total, 4) if dur_total else 0.0,
    }


def _clipped_union_len(ivs, a, b):
    return sum(max(0, min(e, b) - max(s, a)) for s, e in union(ivs))


def four_class_by_step(steps, kernels):
    """按 step 汇总四分类时长（ms）；设备忙时长取 kernel 区间并集，重叠 kernel 不重复计时。"""
    out = {}
    for sid, start, end in steps:
        step_ns = max(0, end - start)
        step_us = step_ns / 1000.0
        ks = kernels.get(sid, [])
        busy_ivs = [
            (k["start_ns"], k["end_ns"]) for k in ks
            if k.get("start_ns") is not None and k.get("end_ns") is not None
        ]
        if len(busy_ivs) == len(ks):
            busy_ns = _clipped_union_len(busy_ivs, start, end)
        else:
            busy_ns = min(step_ns, int(round(sum(k["dur_us"] for k in ks) * 1000)))
        comm_ivs = [
            (k["start_ns"], k["end_ns"]) for k in ks
            if _match(k["name"], COMM_HINTS)
            and k.get("start_ns") is not None and k.get("end_ns") is not None
        ]
        if comm_ivs:
            comm_ns = _clipped_union_len(comm_ivs, start, end)
        else:
            comm_ns = min(busy_ns, int(round(
                sum(k["dur_us"] for k in ks if _match(k["name"], COMM_HINTS)) * 1000
            )))
        out[sid] = {
            "Computing": round(max(0, busy_ns - comm_ns) / 1e6, 3),
            "Communication": round(comm_ns / 1e6, 3),
            "Communication(Not Overlapped)": 0.0,
            "Free": round(max(0, step_ns - busy_ns) / 1e6, 3),
            "total_ms": round(step_us / 1000.0, 3),
        }
    return out


def _clamp(x):
    return max(0.0, min(1.0, x))


def classify(features, global_stats, enqueue_count=None):
    if features["kernel_count"] == 0:
        return "unknown", 0.0, {"prefill": 0.0, "decode": 0.0}
    med_dur = global_stats["median_dur_us"] or 1.0
    med_count = global_stats["median_count"] or 1
    dur_ratio = features["mean_kernel_us"] / med_dur
    count_ratio = features["kernel_count"] / float(med_count)

    size_score = _clamp((dur_ratio - 0.7) / 1.3)
    small_score = _clamp(features["small_kernel_ratio"] * 1.4)
    count_score = _clamp((count_ratio - 0.8) / 1.2)
    sample_score = _clamp(features["sample_ratio"] * 3.0)
    quant_score = _clamp(features["quant_ratio"] * 3.0)
    attn_score = _clamp(features["attention_dur_share"] * 2.0)
    gemm_score = _clamp(features["gemm_dur_share"] * 2.0)
    comm_score = _clamp(features["comm_dur_share"] * 1.5)
    enq_score = 0.0
    if enqueue_count is not None and global_stats.get("median_enqueue"):
        enq_score = _clamp(enqueue_count / (global_stats["median_enqueue"] * 2.0))

    prefill = (
        0.30 * attn_score
        + 0.26 * size_score
        + 0.16 * gemm_score
        + 0.10 * (1.0 - small_score)
        + 0.10 * (1.0 - count_score)
        + 0.08 * comm_score
    )
    decode = (
        0.24 * sample_score
        + 0.24 * (1.0 - size_score)
        + 0.20 * small_score
        + 0.14 * count_score
        + 0.10 * enq_score
        + 0.08 * quant_score
    )
    prefill = round(_clamp(prefill), 4)
    decode = round(_clamp(decode), 4)
    if max(prefill, decode) < 0.35:
        label, conf = "unknown", round(max(prefill, decode), 3)
    elif abs(prefill - decode) < 0.15 and min(prefill, decode) >= 0.4:
        label, conf = "mixed", round(0.5 + abs(prefill - decode), 3)
    elif prefill > decode:
        label, conf = "prefill", round(_clamp(prefill - decode + 0.4), 3)
    else:
        label, conf = "decode", round(_clamp(decode - prefill + 0.4), 3)
    return label, conf, {"prefill": prefill, "decode": decode}


def load_truth(path):
    if not path:
        return {}
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return {int(k): str(v) for k, v in data.items()}


def confusion_of(labels, truth):
    """labels/truth: {step: label}。词表外真值（如 warmup）归入 unknown 行，不静默丢弃。"""
    mat = {t: {p: 0 for p in LABELS} for t in LABELS}
    for sid, real in truth.items():
        # 未知标签作为独立的 unknown 真值行计入，避免 total 偏小、accuracy 偏乐观。
        if real not in LABELS:
            real = "unknown"
        pred = labels.get(sid, "unknown")
        if pred not in mat[real]:
            pred = "unknown"
        mat[real][pred] += 1
    total = sum(sum(row.values()) for row in mat.values())
    correct = sum(mat[t][t] for t in LABELS)
    return {
        "matrix": mat,
        "total": total,
        "accuracy": round(correct / total, 3) if total else 0.0,
    }


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def analyze(path, truth_path=None, vllm_version=None):
    out_dir, trace_path = locate_capture(path)
    events, host_pid, ui_zero = load_trace(trace_path)
    notes, degradations = [], []
    sidecars = [trace_path.name] if trace_path else []
    if trace_path is None:
        degradations.append("未找到 trace_view.json，kernel 与 enqueue 信号受限")

    steps, step_source = detect_steps(trace_path, events, out_dir)
    if not steps:
        raise ValueError("未切出 step")
    kernels, kernel_source = load_kernels(out_dir, events, host_pid, steps)
    if (not kernels and events and kernel_source == "trace_view.json"
            and any(is_device_task(ev, host_pid) for ev in events)):
        # 步边界与 trace 时间基不匹配（典型：误用了侧车相对边界）：回退整窗，
        # 而不是把真实存在的 kernel 全部丢弃后误报“无 kernel 明细”。
        lo = min(e[0] for e in events)
        hi = max(e[0] + e[1] for e in events if e[1] > 0) or lo
        steps = [(0, lo, hi)]
        step_source = "window(时间基不匹配回退)"
        kernels, kernel_source = load_kernels(out_dir, events, host_pid, steps)
        degradations.append("步边界与 trace 事件时间基不匹配，已回退整窗避免丢弃 kernel")
    if kernel_source != "none":
        sidecars.append(kernel_source)
    if not kernels:
        degradations.append("无 kernel 明细，所有 step 标 unknown")
    enq = enqueue_by_step(events, host_pid, steps)

    feats = {}
    for sid, _s, _e in steps:
        feats[sid] = step_features(kernels.get(sid, []))
    counts = [f["kernel_count"] for f in feats.values() if f["kernel_count"] > 0]
    durs = [f["mean_kernel_us"] for f in feats.values() if f["kernel_count"] > 0]
    enq_vals = [v for v in enq.values() if v > 0]
    global_stats = {
        "median_dur_us": statistics.median(durs) if durs else 0.0,
        "median_count": statistics.median(counts) if counts else 0,
        "median_enqueue": statistics.median(enq_vals) if enq_vals else 0,
    }

    per_step = []
    labels = {}
    for sid, start, end in steps:
        f = feats[sid]
        label, conf, scores = classify(f, global_stats, enq.get(sid))
        labels[sid] = label
        per_step.append({
            "step": sid,
            "start_ms": round((start - ui_zero) / 1e6, 3),
            "dur_ms": round((end - start) / 1e6, 3),
            "label": label,
            "confidence": conf,
            "prefill_score": scores["prefill"],
            "decode_score": scores["decode"],
            "enqueue_count": enq.get(sid, 0),
            **{k: f[k] for k in ("kernel_count", "kernel_dur_ms", "mean_kernel_us",
                                 "attention_dur_share", "gemm_dur_share", "sample_ratio",
                                 "quant_ratio", "small_kernel_ratio", "comm_dur_share")},
        })

    truth = load_truth(truth_path)
    conf_mat = None
    if truth:
        conf_mat = confusion_of(labels, truth)
        notes.append(f"与 labels 对照：accuracy={conf_mat['accuracy']}（{conf_mat['total']} 步）")

    n = len(per_step)
    if n <= 2:
        degradations.append(
            f"仅 {n} 个 step，中位数统计不稳定，阶段标签仅供参考"
        )
    dist = {l: sum(1 for s in per_step if s["label"] == l) for l in LABELS}
    unknown_ratio = dist["unknown"] / n if n else 0.0
    if unknown_ratio > 0.3:
        degradations.append(f"unknown 步占比 {unknown_ratio:.0%} > 30%，阶段判定可信度有限")
    span = sum(s["dur_ms"] for s in per_step) or 1.0
    phase_ms = {l: round(sum(s["dur_ms"] for s in per_step if s["label"] == l), 3)
                for l in ("prefill", "decode", "mixed", "unknown")}

    four = four_class_by_step(steps, kernels)
    phase_four = {}
    for lab in LABELS:
        agg = {k: 0.0 for k in (*FOUR_CLASS, "total_ms")}
        for s in per_step:
            if s["label"] != lab:
                continue
            f = four.get(s["step"])
            if not f:
                continue
            for k in agg:
                agg[k] += f[k]
        tot = agg["total_ms"] or 1.0
        item = {k: round(agg[k], 3) for k in agg}
        item["ratios"] = {k: round(agg[k] / tot, 4) for k in FOUR_CLASS}
        phase_four[lab] = item

    metrics = [
        {"name": "step_count", "unit": "count", "base": n, "cand": None, "delta": None,
         "delta_pct": None, "verdict": "info", "noise_band": None, "evidence": step_source},
        {"name": "prefill_ratio", "unit": "ratio", "base": dist["prefill"] / n if n else 0.0,
         "cand": None, "delta": None, "delta_pct": None, "verdict": "info",
         "noise_band": None, "evidence": "步数占比"},
        {"name": "decode_ratio", "unit": "ratio", "base": dist["decode"] / n if n else 0.0,
         "cand": None, "delta": None, "delta_pct": None, "verdict": "info",
         "noise_band": None, "evidence": "步数占比"},
        {"name": "mixed_ratio", "unit": "ratio", "base": dist["mixed"] / n if n else 0.0,
         "cand": None, "delta": None, "delta_pct": None, "verdict": "info",
         "noise_band": None, "evidence": "步数占比"},
        {"name": "unknown_ratio", "unit": "ratio", "base": round(unknown_ratio, 4),
         "cand": None, "delta": None, "delta_pct": None,
         "verdict": "regressed" if unknown_ratio > 0.3 else "info",
         "noise_band": None, "evidence": "步数占比"},
        {"name": "prefill_time_ratio", "unit": "ratio", "base": round(phase_ms["prefill"] / span, 4),
         "cand": None, "delta": None, "delta_pct": None, "verdict": "info",
         "noise_band": None, "evidence": "时长占比"},
        {"name": "decode_time_ratio", "unit": "ratio", "base": round(phase_ms["decode"] / span, 4),
         "cand": None, "delta": None, "delta_pct": None, "verdict": "info",
         "noise_band": None, "evidence": "时长占比"},
    ]
    if conf_mat:
        metrics.append(
            {"name": "label_accuracy", "unit": "ratio", "base": conf_mat["accuracy"],
             "cand": None, "delta": None, "delta_pct": None,
             "verdict": "info" if conf_mat["accuracy"] >= 0.9 else "regressed",
             "noise_band": None, "evidence": "--truth 对照"}
        )

    conf = "high"
    if not kernels or step_source in ("window", "detect_steps(trace)"):
        conf = "low"
    elif unknown_ratio > 0.3 or (conf_mat and conf_mat["accuracy"] < 0.9):
        conf = "medium"
    # 仅 1~2 个 step 时中位数/相对信号退化，不允许报 high。
    if n <= 2 and conf == "high":
        conf = "low" if n <= 1 else "medium"

    calibrated = vllm_version is None or vllm_version == CALIBRATED_VLLM_VERSION
    if vllm_version is None:
        notes.append(
            f"算子映射参考 vllm/vllm-ascend {CALIBRATED_VLLM_VERSION}；其他版本结论需下调置信度。"
        )
    elif not calibrated:
        notes.append(
            f"输入 vllm 版本 {vllm_version} 未校准（参考 {CALIBRATED_VLLM_VERSION}），置信度已下调。"
        )
        conf = "medium" if conf == "high" else conf
    return {
        "skill": "kptools-ascend-profiling-prefill-decode",
        "schema_version": 1,
        "mode": "single",
        "inputs": {"base": str(Path(path).resolve()), "cand": None, "steps": step_source},
        "data_quality": {"sidecars": list(dict.fromkeys(sidecars)), "degraded": degradations, "confidence": conf},
        "metrics": metrics,
        "per_step": per_step,
        "phase_summary": {"steps": dist, "time_ms": phase_ms, "four_class": phase_four},
        "calibration": {
            "reference_vllm": CALIBRATED_VLLM_VERSION,
            "input_vllm": vllm_version,
            "calibrated": calibrated,
        },
        "confusion": conf_mat,
        "summary": (
            f"{n} 步：prefill {dist['prefill']} / decode {dist['decode']} / "
            f"mixed {dist['mixed']} / unknown {dist['unknown']}；unknown {unknown_ratio:.0%}"
        ),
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
    body = "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


COLORS = {"prefill": "#6F8FA3", "decode": "#95879F", "mixed": "#B08968", "unknown": "#C9CFD4"}


def render_html(result):
    steps = result["per_step"]
    total = sum(s["dur_ms"] for s in steps) or 1.0
    bars, acc = [], 0.0
    for s in steps:
        left = acc / total * 100
        width = s["dur_ms"] / total * 100
        bars.append(
            f'<div class="fseg" style="left:{left:.3f}%;width:{width:.3f}%;'
            f'background:{COLORS[s["label"]]}" title="step {s["step"]} {s["label"]} '
            f'{s["dur_ms"]:.2f}ms conf={s["confidence"]}">{s["step"]}:{s["label"]}</div>'
        )
        acc += s["dur_ms"]
    rows = [[s["step"], s["start_ms"], s["dur_ms"], s["label"], s["confidence"],
             s["prefill_score"], s["decode_score"], s["kernel_count"], s["mean_kernel_us"],
             f'{s["attention_dur_share"]:.2f}', f'{s["sample_ratio"]:.2f}',
             f'{s.get("quant_ratio", 0.0):.2f}', s["enqueue_count"]]
            for s in steps]
    mrows = [[m["name"], m["base"], m["unit"], m["evidence"]] for m in result["metrics"]]
    four = (result.get("phase_summary") or {}).get("four_class") or {}
    four_rows = []
    for lab in LABELS:
        item = four.get(lab) or {}
        if not item.get("total_ms"):
            continue
        r = item.get("ratios", {})
        four_rows.append([
            lab, item.get("total_ms", 0),
            f'{r.get("Computing", 0):.2f}', f'{r.get("Communication", 0):.2f}',
            f'{r.get("Communication(Not Overlapped)", 0):.2f}', f'{r.get("Free", 0):.2f}',
        ])
    four_html = (
        _table(["阶段", "总时长(ms)", "Computing", "Communication",
                "Comm(Not Overlapped)", "Free"], four_rows)
        if four_rows else '<p class="sem">无四分类数据</p>'
    )
    conf_html = "<p>未提供 labels，未做混淆矩阵。</p>"
    if result["confusion"]:
        c = result["confusion"]
        mat = c["matrix"]
        conf_html = _table(
            ["真实\\预测"] + list(LABELS) + ["合计"],
            [[t] + [mat[t][p] for p in LABELS] + [sum(mat[t].values())] for t in LABELS],
        ) + f'<p class="sem">accuracy = {c["accuracy"]}（{c["total"]} 步）</p>'
    degraded = "".join(f"<li>{esc(d)}</li>" for d in result["data_quality"]["degraded"]) or "<li>无</li>"
    legend = "".join(f'<span class="chip" style="background:{COLORS[l]}"></span>{l}' for l in LABELS)
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>Prefill / Decode 阶段标注</title><style>{_css()}</style></head><body><div class="page on">
<h1>Prefill / Decode 阶段标注</h1>
<div class="sect"><p class="sem">输入：{esc(result["inputs"]["base"])}</p>
<p class="sem">{esc(result["summary"])}；置信度 <b>{esc(result["data_quality"]["confidence"])}</b></p>
<p class="sem">step 来源：{esc(result["inputs"]["steps"])}</p>
<div class="flame" style="height:24px;white-space:nowrap">{"".join(bars)}</div>
<p class="sem">{legend}</p></div>
<h2 class="s-P1">判定指标</h2><div class="sect">{_table(["指标","值","单位","依据"], mrows)}</div>
<h2 class="s-P2">每步特征与标签</h2><div class="sect">{_table(
      ["step","start(ms)","dur(ms)","label","置信度","prefill分","decode分","kernel数",
       "平均kernel(us)","attn时长占比","采样占比","量化占比","enqueue数"], rows)}</div>
<h2 class="s-P2">各阶段四分类</h2><div class="sect">{four_html}</div>
<h2 class="s-P2">混淆矩阵</h2><div class="sect">{conf_html}</div>
<h2 class="s-P3">降级项</h2><div class="sect"><ul>{degraded}</ul></div>
<h2 class="s-P3">判定口径与限制</h2><div class="sect">
<p class="sem">prefill/decode 是多信号打分（attention/GEMM 签名、平均 kernel 时长、小 kernel 占比、
kernel 数、采样/量化算子占比、通信时长占比、enqueue 密度），不是源码级阶段；mixed 表示信号同时较强。
各阶段四分类由 kernel 名称与 step 时长推导，Communication 按通信类 kernel 识别。
标签是近似结论，需结合 vLLM 版本与请求形态复核。</p></div>
</div></body></html>"""


def main(argv=None):
    ap = argparse.ArgumentParser(description="Prefill / Decode 阶段标注")
    ap.add_argument("capture")
    ap.add_argument("--json", dest="json_path")
    ap.add_argument("--out-html", dest="html_path")
    ap.add_argument("--truth", help='labels.json，形如 {"0":"prefill","1":"decode"}')
    ap.add_argument("--vllm-version", help=f"被测 vllm 版本；非 {CALIBRATED_VLLM_VERSION} 时下调置信度")
    args = ap.parse_args(argv)
    try:
        result = analyze(args.capture, args.truth, args.vllm_version)
    except Exception as exc:
        if args.html_path:
            Path(args.html_path).write_text(
                f"<!doctype html><meta charset='utf-8'><h1>阶段标注失败</h1><p>{esc(exc)}</p>",
                encoding="utf-8")
        print(f"错误: {exc}", file=sys.stderr)
        return 3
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
