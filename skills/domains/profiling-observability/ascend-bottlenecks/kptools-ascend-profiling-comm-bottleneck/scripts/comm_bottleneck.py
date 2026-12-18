#!/usr/bin/env python3
"""T5-8：通信瓶颈窗口定位（HCCL wait/transit/sync、overlap、rank skew、group/algo）。

数据来源优先级：
  1. analysis.db:CommAnalyzerTime（每 op 的 elapse/transit/wait/sync/idle）
  2. communication.json（同字段的 per-step 快照）
  3. trace Communication 进程的 hcom 事件（仅 elapse + wait 下界，低置信度）

不重复 Free 总占比：只做通信 op/窗口级分析；Free 窗口仅用于标注 op 与空闲的重叠。

用法:
  comm_bottleneck.py <capture> [--rank N] [--peers DIR ...] [--align-json PATH]
                     [--free-windows-json PATH] [--json OUT] [--out-html OUT]
                     [--min-elapse-ms 0.05] [--wait-ratio 0.5]
                     [--transit-ratio 0.3] [--skew-tol-us 100] [--top 20]
"""

import argparse
import bisect
import html
import json
import sqlite3
import sys
from pathlib import Path

SCHEMA_VERSION = 1
SKILL_NAME = "kptools-ascend-profiling-comm-bottleneck"
BOTTLENECK_ORDER = ("skew", "wait", "transit", "overlap_low", "normal")
BOTTLENECK_LABELS = {"skew": "rank skew", "wait": "暴露等待", "transit": "传输",
                     "overlap_low": "未重叠", "normal": "正常"}
OA_NAMES = {"Computing", "Communication", "Communication(Not Overlapped)", "Free"}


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


def parse_step(value):
    if value is None:
        return None
    text = str(value).strip().lower()
    if text.startswith("step"):
        text = text[4:]
    try:
        return int(float(text))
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
    outputs = sorted(p.rglob("ASCEND_PROFILER_OUTPUT"), key=lambda x: (len(x.parts), str(x)))
    if rank is not None:
        matched = [out for out in outputs if detect_rank(out) == rank]
        if not matched:
            detected = sorted({detect_rank(out) for out in outputs
                               if detect_rank(out) is not None})
            raise FileNotFoundError("未找到 rank=%s 的 capture（输入 %s；检测到 rank: %s）"
                                    % (rank, p, detected or "无 rank_id 标注"))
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
    return dbs[0]


def steps_from_trace(events):
    steps = {}
    for event in events:
        if not isinstance(event, dict) or event.get("ph") != "X":
            continue
        name = str(event.get("name") or "")
        if not name.startswith("ProfilerStep#"):
            continue
        try:
            steps[int(name.split("#", 1)[1])] = parse_ns(event.get("ts")) / 1000.0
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
            steps[int(sid)] = int(start) / 1000.0
        con.close()
    except (sqlite3.Error, TypeError, ValueError):
        pass
    return steps


def load_steps(output_dir, trace_path, db_path):
    steps = {}
    source = None
    if trace_path.exists():
        try:
            steps = steps_from_trace(read_json(trace_path))
            if steps:
                source = "trace_view.json:ProfilerStep"
        except (OSError, ValueError):
            steps = {}
    if not steps:
        steps = steps_from_db(db_path)
        if steps:
            source = "db:STEP_TIME"
    return steps, source


def union(intervals):
    out = []
    for start, end in sorted((a, b) for a, b in intervals if b > a):
        if out and start <= out[-1][1]:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return [(a, b) for a, b in out]


def overlap_ns(a_start, a_end, b_start, b_end):
    return max(0, min(a_end, b_end) - max(a_start, b_start))


def overlap_with(intervals, start, end):
    total = 0
    for a, b in intervals:
        if a >= end:
            break
        total += overlap_ns(start, end, a, b)
    return total


# --------------------------------------------------------------------------- #
# 通信数据加载
# --------------------------------------------------------------------------- #
def make_op(op_name, step, start_us, elapse_ms, transit_ms, wait_ms, sync_ms, idle_ms,
            group=None, comm_type=None, source=""):
    try:
        start_us = float(start_us)
    except (TypeError, ValueError):
        return None
    if start_us <= 0:
        return None
    elapse_ms = max(0.0, fnum(elapse_ms) or 0.0)
    transit_ms = max(0.0, fnum(transit_ms) or 0.0)
    wait_ms = max(0.0, fnum(wait_ms) or 0.0)
    sync_ms = max(0.0, fnum(sync_ms) or 0.0)
    idle_ms = max(0.0, fnum(idle_ms) or 0.0)
    if elapse_ms <= 0:
        elapse_ms = max(wait_ms + transit_ms + idle_ms, 0.001)
    op_name = str(op_name)
    if "@" in op_name:
        op_name, suffix = op_name.rsplit("@", 1)
        if group is None:
            group = suffix
    return {
        "op_name": op_name,
        "step": step,
        "group": group,
        "type": comm_type,
        "start_us": round(start_us, 3),
        "start_ns": int(round(start_us * 1000.0)),
        "elapse_ms": elapse_ms,
        "transit_ms": transit_ms,
        "wait_ms": wait_ms,
        "sync_ms": sync_ms,
        "idle_ms": idle_ms,
        "source": source,
    }


def load_comm_db(db_path, degradations):
    if not db_path or not Path(db_path).exists():
        return [], None
    ops = []
    try:
        con = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
        tables = {row[0] for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if "CommAnalyzerTime" not in tables:
            con.close()
            return [], None
        for row in con.execute(
                "SELECT hccl_op_name,group_name,start_timestamp,elapse_time,transit_time,"
                "wait_time,synchronization_time,idle_time,step,type FROM CommAnalyzerTime"):
            op = make_op(row[0], parse_step(row[8]), row[2], row[3], row[4], row[5],
                         row[6], row[7], row[1], row[9], "analysis.db:CommAnalyzerTime")
            if op is not None:
                ops.append(op)
        con.close()
    except sqlite3.Error as exc:
        degradations.append("读取 %s:CommAnalyzerTime 失败（%s），尝试 communication.json" % (
            Path(db_path).name, exc))
        return [], None
    if not ops:
        return [], None
    return ops, "analysis.db:CommAnalyzerTime"


def load_comm_json(output_dir, degradations):
    path = Path(output_dir) / "communication.json"
    if not path.exists():
        return [], None
    try:
        data = read_json(path)
    except (OSError, ValueError) as exc:
        degradations.append("解析 communication.json 失败（%s）" % exc)
        return [], None
    ops = []
    if not isinstance(data, dict):
        return [], None
    for step_key, step_data in data.items():
        if not isinstance(step_data, dict):
            continue
        step = parse_step(step_key)
        for comm_type in ("collective", "p2p"):
            entries = step_data.get(comm_type)
            if not isinstance(entries, dict):
                continue
            for name, entry in entries.items():
                # "Total Op Info" 是 step 级聚合条目（本 step 全部通信合计），
                # 若当逐 op 处理会与 allreduce 等条目重复计数，直接跳过。
                if isinstance(name, str) and name.strip().lower() == "total op info":
                    continue
                info = (entry or {}).get("Communication Time Info") if isinstance(entry, dict) else None
                if not isinstance(info, dict):
                    continue
                op = make_op(
                    name, step, info.get("Start Timestamp(us)"), info.get("Elapse Time(ms)"),
                    info.get("Transit Time(ms)"), info.get("Wait Time(ms)"),
                    info.get("Synchronization Time(ms)"), info.get("Idle Time(ms)"),
                    None, comm_type, "communication.json")
                if op is not None:
                    ops.append(op)
    if not ops:
        return [], None
    return ops, "communication.json"


def load_comm_trace(output_dir, trace_path, degradations):
    if not trace_path.exists():
        return [], None
    try:
        events = read_json(trace_path)
    except (OSError, ValueError) as exc:
        degradations.append("解析 trace_view.json 失败（%s）" % exc)
        return [], None
    if not isinstance(events, list):
        return [], None
    usable = [event for event in events if isinstance(event, dict)]
    if len(usable) < len(events):
        degradations.append("trace_view.json 含 %d 个非对象元素，通信事件解析时已跳过"
                            % (len(events) - len(usable)))
        events = usable
    pnames = {}
    for event in events:
        if event.get("ph") == "M" and event.get("name") == "process_name":
            args = event.get("args")
            pnames[event.get("pid")] = str(args.get("name") or "") \
                if isinstance(args, dict) else ""
    comm_pids = {pid for pid, name in pnames.items() if name.strip().lower() == "communication"}
    if not comm_pids:
        comm_pids = {pid for pid, name in pnames.items() if "communication" in name.lower()}
    waits = []
    hcoms = []
    for event in events:
        if event.get("ph") != "X":
            continue
        name = str(event.get("name") or "").strip()
        low = name.lower()
        pid = event.get("pid")
        if pid in comm_pids and low in ("notify_wait", "notify_wait_sqe"):
            try:
                start = parse_ns(event.get("ts"))
                waits.append((start, start + parse_ns(event.get("dur"))))
            except (TypeError, ValueError):
                pass
        if low.startswith(("hcom", "allreduce", "allgather")):
            # 有 Communication 进程元数据时只认该进程的事件，避免框架包装事件与
            # hcom 事件重叠导致同一段通信/等待被累计两次。
            if comm_pids and pid not in comm_pids:
                continue
            try:
                start = parse_ns(event.get("ts"))
                hcoms.append((start, start + parse_ns(event.get("dur")), name))
            except (TypeError, ValueError):
                pass
    waits.sort()
    if hcoms and not comm_pids:
        degradations.append("trace 缺少 Communication 进程元数据，hcom 仅按事件名匹配，"
                            "可能与框架 AllReduce/AllGather 包装事件重复计数")
    ops = []
    for start, end, name in hcoms:
        clipped = []
        for a, b in waits:
            a, b = max(a, start), min(b, end)
            if b > a:
                clipped.append((a, b))
        wait_intervals = union(clipped)
        wait_ns = sum(b - a for a, b in wait_intervals)
        op = make_op(name, None, start / 1000.0, (end - start) / 1e6, 0.0,
                     wait_ns / 1e6, None, None, None, "collective",
                     "trace_view.json:hcom")
        if op is not None:
            op["transit_ms"] = None
            op["sync_ms"] = None
            if comm_pids:
                op["wait_intervals_ns"] = [[a, b] for a, b in wait_intervals]
            else:
                # 无 Communication 进程元数据时 Notify_Wait 无法归属，wait 是缺失值而非实测 0。
                op["wait_ms"] = None
                op["wait_intervals_ns"] = None
                op["wait_unknown"] = True
            ops.append(op)
    if ops:
        if comm_pids:
            degradations.append("通信数据来自 trace hcom 事件：transit/sync 缺失（未知），wait 为下界")
        else:
            degradations.append("trace 缺少 Communication 进程元数据，Notify_Wait 不可采，"
                                "wait 标为未知（null），不按 0 计")
    return ops, ("trace_view.json:hcom" if ops else None)


def load_comm(output_dir, trace_path, db_path, degradations):
    ops, source = load_comm_db(db_path, degradations)
    if not ops:
        ops, source = load_comm_json(output_dir, degradations)
    if not ops:
        ops, source = load_comm_trace(output_dir, trace_path, degradations)
    return ops, source


def load_matrix(output_dir):
    path = Path(output_dir) / "communication_matrix.json"
    if not path.exists():
        return {}
    try:
        data = read_json(path)
    except (OSError, ValueError):
        return {}
    meta = {}
    if not isinstance(data, dict):
        return meta
    for step_data in data.values():
        if not isinstance(step_data, dict):
            continue
        for comm_type in ("collective", "p2p"):
            entries = step_data.get(comm_type)
            if not isinstance(entries, dict):
                continue
            for algo_key, peers in entries.items():
                if not isinstance(peers, dict):
                    continue
                algo = str(algo_key).split("@")[0]
                for pair, info in peers.items():
                    if not isinstance(info, dict):
                        continue
                    op_name = info.get("Op Name")
                    if not op_name:
                        continue
                    entry = meta.setdefault(str(op_name), {
                        "algo": algo, "size_mb": 0.0, "transit_ms": 0.0,
                        "transport": set(), "pairs": 0})
                    entry["size_mb"] += fnum(info.get("Transit Size(MB)")) or 0.0
                    entry["transit_ms"] += fnum(info.get("Transit Time(ms)")) or 0.0
                    transport = info.get("Transport Type")
                    if transport:
                        entry["transport"].add(str(transport))
                    entry["pairs"] += 1
    for entry in meta.values():
        transit_ms = entry["transit_ms"]
        entry["bandwidth_gbps"] = round(entry["size_mb"] / transit_ms, 3) if transit_ms > 0 else None
        entry["size_mb"] = round(entry["size_mb"], 4)
        entry["transit_ms"] = round(entry["transit_ms"], 6)
        entry["transport"] = sorted(entry["transport"])
    return meta


# --------------------------------------------------------------------------- #
# 重叠与 Free 标注
# --------------------------------------------------------------------------- #
def load_oa(output_dir, trace_path, db_path):
    computing, free = [], []
    source = None
    if db_path and Path(db_path).exists():
        try:
            con = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
            tables = {row[0] for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            type_ids = {}
            if "ENUM_OVERLAP_ANALYSIS_TYPE" in tables:
                for tid, name in con.execute("SELECT id,name FROM ENUM_OVERLAP_ANALYSIS_TYPE"):
                    type_ids[str(name).upper()] = int(tid)
            if "OVERLAP_ANALYSIS" in tables:
                for start, end, otype in con.execute(
                        "SELECT startNs,endNs,type FROM OVERLAP_ANALYSIS"):
                    try:
                        start, end, otype = int(start), int(end), int(otype)
                    except (TypeError, ValueError):
                        continue
                    if end <= start:
                        continue
                    if type_ids.get("COMPUTE") == otype or type_ids.get("COMPUTING") == otype:
                        computing.append((start, end))
                    elif type_ids.get("FREE") == otype:
                        free.append((start, end))
            if computing:
                source = "%s:OVERLAP_ANALYSIS" % Path(db_path).name
            con.close()
        except sqlite3.Error:
            pass
    if not computing or not free:
        if trace_path.exists():
            try:
                events = read_json(trace_path)
            except (OSError, ValueError):
                events = []
            if not isinstance(events, list):
                events = []
            pnames = {}
            for event in events:
                if not isinstance(event, dict):
                    continue
                if event.get("ph") == "M" and event.get("name") == "process_name":
                    args = event.get("args")
                    pnames[event.get("pid")] = str(args.get("name") or "") \
                        if isinstance(args, dict) else ""
            oa = {pid for pid, name in pnames.items() if name == "Overlap Analysis"}
            comp_t, free_t = [], []
            for event in events:
                if not isinstance(event, dict):
                    continue
                if event.get("ph") != "X" or event.get("pid") not in oa:
                    continue
                name = str(event.get("name") or "")
                try:
                    start = parse_ns(event.get("ts"))
                    end = start + parse_ns(event.get("dur"))
                except (TypeError, ValueError):
                    continue
                if name == "Computing":
                    comp_t.append((start, end))
                elif name == "Free":
                    free_t.append((start, end))
            if not computing:
                computing = sorted(comp_t)
                if computing:
                    source = "trace_view.json:OverlapAnalysis(Computing)"
            if not free:
                free = sorted(free_t)
    return sorted(computing), sorted(free), source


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
    return result


# --------------------------------------------------------------------------- #
# 多 rank 对齐与 skew
# --------------------------------------------------------------------------- #
QUALITY_SCORE = {"high": 3, "medium": 2, "low": 1}


def worst_quality(values):
    if not values:
        return "low"
    return min(values, key=lambda value: QUALITY_SCORE.get(value, 0))


def robust_median(values):
    if not values:
        return None
    ordered = sorted(values)
    median = ordered[len(ordered) // 2]
    deviations = sorted(abs(value - median) for value in ordered)
    mad = deviations[len(deviations) // 2]
    kept = [value for value in ordered if mad == 0 or abs(value - median) <= 3 * mad]
    if not kept:
        kept = ordered
    return kept[len(kept) // 2], kept[-1] - kept[0], len(kept)


def load_align_offsets(path, degradations):
    if not path:
        return {}
    try:
        data = read_json(path)
    except (OSError, ValueError) as exc:
        degradations.append("读取 --align-json 失败（%s），改用 step 锚点" % exc)
        return {}
    offsets = {}

    def absorb(entry):
        if not isinstance(entry, dict):
            return
        for key in ("offsets", "ranks", "rank_offsets"):
            value = entry.get(key)
            if isinstance(value, dict):
                for rank, offset in value.items():
                    try:
                        offsets[int(rank)] = float(offset)
                    except (TypeError, ValueError):
                        pass
            elif isinstance(value, list):
                for item in value:
                    if not isinstance(item, dict):
                        continue
                    if "rank" in item and "offset_us" in item:
                        try:
                            offsets[int(item["rank"])] = float(item["offset_us"])
                        except (TypeError, ValueError):
                            pass
    absorb(data)
    if isinstance(data, list):
        absorb({"ranks": data})
    return offsets


def load_capture_info(capture, rank=None, align_offsets=None):
    output_dir, trace_path = locate_capture(capture, rank)
    detected = detect_rank(output_dir)
    degradations = []
    if rank is not None and detected is not None and detected != rank:
        raise FileNotFoundError("请求 rank=%s，但所选 capture 检测为 rank=%s（%s）；"
                                "请确认输入路径或去掉 --rank" % (rank, detected, output_dir))
    if rank is not None and detected is None:
        degradations.append("所选 capture 无法核实 rank（无 profiler_info rank_id），"
                            "报告按请求 rank=%s 标注" % rank)
    rank = detected if rank is None else rank
    db_path = pick_db(output_dir, rank)
    analysis_db = Path(output_dir) / "analysis.db"
    ops, source = load_comm(output_dir, trace_path,
                            analysis_db if analysis_db.exists() else db_path, degradations)
    steps, step_source = load_steps(output_dir, trace_path, db_path)
    align_offset = None
    if align_offsets and rank in align_offsets:
        align_offset = {"offset_us": align_offsets[rank], "residual_us": 0.0,
                        "samples": 0, "method": "align_json", "quality": "high"}
    return {
        "capture": str(output_dir),
        "rank": rank,
        "ops": ops,
        "source": source,
        "steps": steps,
        "step_source": step_source,
        "degradations": degradations,
        "align": align_offset,
    }


def rank_offset(main, peer):
    if peer.get("align") is not None:
        result = dict(peer["align"])
        if main.get("align") is not None:
            result["offset_us"] = round(result["offset_us"] - main["align"]["offset_us"], 3)
        return result
    common = sorted(set(main["steps"]) & set(peer["steps"]))
    deltas = [main["steps"][sid] - peer["steps"][sid] for sid in common]
    result = robust_median(deltas)
    if result is None:
        return None
    offset, spread, samples = result
    if samples < 2:
        quality = "low"
    else:
        quality = "high" if spread <= 50 else ("medium" if spread <= 200 else "low")
    return {"offset_us": round(offset, 3), "residual_us": round(spread, 3),
            "samples": samples, "method": "step_anchor", "quality": quality}


def occurrence_map(ops):
    """(op_name, step) 组内按 start_us 排序的出现序号，供跨 rank 一一配对。

    同一 op_name 在同一 step 内可能多次出现（trace 来源 step 恒为 None，更强）；
    仅用 (op_name, step) 建字典会坍缩成一条并把某一条的 skew 广播给所有同名窗口。
    """
    groups = {}
    result = {}
    for op in sorted(ops, key=lambda o: (o["start_us"], o["op_name"])):
        base = (op["op_name"], op.get("step"))
        idx = groups.get(base, 0)
        groups[base] = idx + 1
        result[id(op)] = idx
    return result


def build_rank_skew(main, peers, offsets, degradations):
    rows = []
    if not peers:
        return rows, "unsupported"
    usable = []
    for peer in peers:
        offset = offsets.get(peer["rank"])
        if offset is None:
            degradations.append("rank=%s 无法对齐，跳过多 rank skew" % peer["rank"])
            continue
        usable.append((peer, offset))
    if not usable:
        return rows, "unsupported"
    def keyed(ops):
        # 配对键含组内出现序号，避免同名 op 多实例被字典坍缩、skew 错配广播。
        occ = occurrence_map(ops)
        return {(op["op_name"], op.get("step"), occ[id(op)]): op for op in ops}

    main_ops = keyed(main["ops"])
    peer_ops = {peer["rank"]: keyed(peer["ops"]) for peer, _ in usable}
    names = set(main_ops)
    for peer, _ in usable:
        names &= set(peer_ops[peer["rank"]])
    for name in sorted(names, key=lambda item: (str(item[0]), item[1] is None,
                                                -1 if item[1] is None else item[1], item[2])):
        main_op = main_ops[name]
        ranks = [{"rank": main["rank"], "offset_us": 0.0,
                  "start_us": main_op["start_us"],
                  "elapse_ms": main_op["elapse_ms"],
                  "wait_ms": main_op["wait_ms"]}]
        for peer, offset in usable:
            op = peer_ops[peer["rank"]][name]
            ranks.append({"rank": peer["rank"], "offset_us": offset["offset_us"],
                          "start_us": op["start_us"],
                          "elapse_ms": op["elapse_ms"], "wait_ms": op["wait_ms"]})
        for row in ranks:
            row["start_adj_us"] = round(row["start_us"] + row["offset_us"], 3)
            row["end_adj_us"] = round(row["start_adj_us"] + row["elapse_ms"] * 1000.0, 3)
        start_skew = max(row["start_adj_us"] for row in ranks) - min(row["start_adj_us"] for row in ranks)
        end_skew = max(row["end_adj_us"] for row in ranks) - min(row["end_adj_us"] for row in ranks)
        waits = [row["wait_ms"] for row in ranks]
        wait_skew = None if any(w is None for w in waits) else max(waits) - min(waits)
        straggler = max(ranks, key=lambda row: (
            row["start_adj_us"], -1 if row["rank"] is None else row["rank"]))["rank"]
        quality = worst_quality([offset["quality"] for _, offset in usable])
        rows.append({
            "op_name": name[0],
            "step": main_op["step"],
            "occurrence": name[2],
            "ranks": ranks,
            "start_skew_us": round(start_skew, 3),
            "end_skew_us": round(end_skew, 3),
            "wait_skew_us": None if wait_skew is None else round(wait_skew * 1000.0, 3),
            "straggler_rank": straggler,
            "alignment": quality,
        })
    return rows, "supported"


# --------------------------------------------------------------------------- #
# 归类与汇总
# --------------------------------------------------------------------------- #
def classify_op(op, overlap_computing_us, overlap_ratio, free_ratio, skew_us, thresholds,
                exposed_lower_us=None, exposed_upper_us=None, exposed_exact=False):
    elapse_us = max(op["elapse_ms"] * 1000.0, 1e-9)
    wait_us = op["wait_ms"] * 1000.0 if op["wait_ms"] is not None else None
    wait_ratio = wait_us / elapse_us if wait_us is not None else None
    transit_ratio = (op["transit_ms"] * 1000.0 / elapse_us
                     if op["transit_ms"] is not None else None)
    sync_ratio = (op["sync_ms"] * 1000.0 / elapse_us
                  if op["sync_ms"] is not None else None)
    idle_ratio = (op["idle_ms"] * 1000.0 / elapse_us
                  if op["idle_ms"] is not None else None)
    if exposed_lower_us is None:
        # 无 OA Computing 时无法判断 wait 是否被计算隐藏，暴露等待不可判定。
        exposed_us = None
        exposed_ratio = None
    else:
        exposed_us = max(0.0, exposed_lower_us)
        exposed_ratio = exposed_us / elapse_us
    if skew_us is not None and skew_us > thresholds["skew_tol_us"]:
        bottleneck = "skew"
    elif exposed_ratio is not None and exposed_ratio >= thresholds["wait_ratio"]:
        bottleneck = "wait"
    elif transit_ratio is not None and transit_ratio >= thresholds["transit_ratio"]:
        bottleneck = "transit"
    elif overlap_ratio is not None and overlap_ratio < thresholds["overlap_ratio"] \
            and op["elapse_ms"] >= thresholds["min_elapse_ms"]:
        bottleneck = "overlap_low"
    else:
        bottleneck = "normal"
    return bottleneck, {
        "wait_ratio": None if wait_ratio is None else round(wait_ratio, 4),
        "transit_ratio": None if transit_ratio is None else round(transit_ratio, 4),
        "sync_ratio": None if sync_ratio is None else round(sync_ratio, 4),
        "idle_ratio": None if idle_ratio is None else round(idle_ratio, 4),
        "exposed_wait_us": None if exposed_us is None else round(exposed_us, 3),
        "exposed_wait_lower_us": None if exposed_lower_us is None else round(exposed_us, 3),
        "exposed_wait_upper_us": None if exposed_upper_us is None else round(max(0.0, exposed_upper_us), 3),
        "exposed_ratio": None if exposed_ratio is None else round(exposed_ratio, 4),
        "exposed_upper_ratio": None if exposed_upper_us is None
        else round(max(0.0, exposed_upper_us) / elapse_us, 4),
        "exposed_basis": ("wait_interval∩computing" if exposed_exact
                          else ("aggregate_bounds" if exposed_lower_us is not None
                                else "unknown_no_computing")),
        "overlap_computing_us": None if overlap_computing_us is None
        else round(overlap_computing_us, 3),
        "overlap_ratio": None if overlap_ratio is None else round(overlap_ratio, 4),
        "free_overlap_ratio": None if free_ratio is None else round(free_ratio, 4),
        "skew_us": None if skew_us is None else round(skew_us, 3),
    }


def summarise(ops, rank_rows, multi_rank, top):
    total_elapse = sum(op["elapse_ms"] for op in ops)
    total_wait = (None if any(op["wait_ms"] is None for op in ops)
                  else sum(op["wait_ms"] for op in ops))
    total_transit = (None if any(op["transit_ms"] is None for op in ops)
                     else sum(op["transit_ms"] for op in ops))
    total_sync = (None if any(op["sync_ms"] is None for op in ops)
                  else sum(op["sync_ms"] for op in ops))
    exposed_values = [op.get("exposed_wait_us") for op in ops]
    total_exposed = (None if any(value is None for value in exposed_values)
                     else sum(exposed_values) / 1000.0)
    by_bottleneck = {}
    for op in ops:
        entry = by_bottleneck.setdefault(op["bottleneck"], {
            "name": op["bottleneck"], "label": BOTTLENECK_LABELS[op["bottleneck"]],
            "ops": 0, "total_ms": 0.0})
        entry["ops"] += 1
        entry["total_ms"] += op["elapse_ms"]
    by_bottleneck_list = []
    for name in BOTTLENECK_ORDER:
        if name in by_bottleneck:
            entry = by_bottleneck[name]
            entry["total_ms"] = round(entry["total_ms"], 4)
            by_bottleneck_list.append(entry)
    groups = {}
    algos = {}
    for op in ops:
        if op.get("group") is not None:
            groups[str(op["group"])] = groups.get(str(op["group"]), 0) + 1
        if op.get("algo"):
            algos[op["algo"]] = algos.get(op["algo"], 0) + 1
    top_wait = sorted([op for op in ops if op["wait_ms"] is not None],
                      key=lambda op: (-op["wait_ms"], op["op_name"]))[:top]
    top_transit = sorted([op for op in ops if op["transit_ms"] is not None],
                         key=lambda op: (-op["transit_ms"], op["op_name"]))[:top]
    top_exposed = sorted([op for op in ops if op.get("exposed_wait_us") is not None],
                         key=lambda op: (-op["exposed_wait_us"], op["op_name"]))[:top]
    top_skew = sorted([row for row in rank_rows if row["start_skew_us"] > 0],
                      key=lambda row: (-row["start_skew_us"], row["op_name"]))[:top]
    return {
        "ops": len(ops),
        "total_elapse_ms": round(total_elapse, 4),
        "total_wait_ms": None if total_wait is None else round(total_wait, 4),
        "total_transit_ms": None if total_transit is None else round(total_transit, 4),
        "total_sync_ms": None if total_sync is None else round(total_sync, 4),
        "total_exposed_wait_ms": None if total_exposed is None else round(total_exposed, 4),
        "exposed_ratio": (None if total_exposed is None or not total_elapse
                          else round(total_exposed / total_elapse, 4)),
        "wait_ratio": (None if total_wait is None or not total_elapse
                       else round(total_wait / total_elapse, 4)),
        "transit_ratio": (None if total_transit is None or not total_elapse
                          else round(total_transit / total_elapse, 4)),
        "by_bottleneck": by_bottleneck_list,
        "groups": [{"group": key, "ops": value} for key, value in sorted(groups.items())],
        "algos": [{"algo": key, "ops": value} for key, value in sorted(algos.items())],
        "top_wait": [op["id"] for op in top_wait],
        "top_transit": [op["id"] for op in top_transit],
        "top_exposed": [op["id"] for op in top_exposed],
        "top_skew": [row["op_name"] for row in top_skew],
        "matrix_matched": sum(1 for op in ops if op.get("algo")),
        "multi_rank": multi_rank,
    }


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def analyse_capture(capture, rank=None, peers=None, align_json=None,
                    free_windows_json=None, min_elapse_ms=0.05, wait_ratio=0.5,
                    transit_ratio=0.3, skew_tol_us=100.0, top=20,
                    overlap_ratio_threshold=0.2):
    notes, degradations = [], []
    output_dir, trace_path = locate_capture(capture, rank)
    db_path = pick_db(output_dir, rank)
    for name in ("trace_view.json", "analysis.db", "communication.json",
                 "communication_matrix.json"):
        if (output_dir / name).exists():
            notes.append(name)
    if db_path:
        notes.append(Path(db_path).name)

    align_offsets = load_align_offsets(align_json, degradations)
    if align_json:
        notes.append("align:%s" % Path(align_json).name)
    main = load_capture_info(capture, rank, align_offsets)
    rank = main["rank"]
    degradations.extend(main["degradations"])
    for path in [Path(p) for p in (peers or [])]:
        if not path.exists():
            degradations.append("peer 不存在: %s" % path)
    peer_infos = []
    for path in peers or []:
        if not Path(path).exists():
            continue
        info = load_capture_info(path, None, align_offsets)
        if info["rank"] == rank:
            degradations.append("peer %s 与主 capture rank 相同（%s），已忽略" % (path, rank))
            continue
        peer_infos.append(info)
        degradations.extend(info["degradations"])

    if not main["ops"]:
        env = {
            "skill": SKILL_NAME, "schema_version": SCHEMA_VERSION,
            "inputs": {"capture": str(output_dir), "rank": rank,
                       "peers": [str(p) for p in peers or []],
                       "align_json": str(align_json) if align_json else None,
                       "free_windows_json": str(free_windows_json) if free_windows_json else None},
            "steps": [],
            "free_windows": load_free_windows(free_windows_json, degradations),
            "comm_windows": [], "rank_skew": [], "comm_summary": {"ops": 0},
            "findings": [{"severity": "high", "metric": "comm_ops", "rule": "unsupported",
                          "recommendation": "未找到 CommAnalyzerTime/communication.json/hcom 事件，通信分析不可用",
                          "evidence": "analysis.db:CommAnalyzerTime"}],
            "summary": "未找到通信数据：unsupported",
            "data_quality": {"sidecars": notes, "degraded": degradations,
                             "confidence": "low", "comm_source": None,
                             "matrix": {"present": False, "matched_ops": 0},
                             "multi_rank": "unsupported"},
        }
        return fill_a1_envelope(env, output_dir, None, notes, None)

    matrix = load_matrix(output_dir)
    if not matrix:
        degradations.append("缺少 communication_matrix.json，algo/size/带宽留空")
    computing, free_oa, oa_source = load_oa(output_dir, trace_path, db_path)
    computing = union(computing)
    free_windows = load_free_windows(free_windows_json, degradations)
    free_windows.sort(key=lambda window: (window["start_ns"], window["end_ns"]))
    if free_windows:
        op_start = min(op["start_ns"] for op in main["ops"])
        op_end = max(int(round((op["start_us"] + op["elapse_ms"] * 1000.0) * 1000.0))
                     for op in main["ops"])
        # 按 start 排序后 [-1] 只是“最晚开始”，其 end 不一定是最大 end；
        # 用真实 min start / max end 判断整体是否与通信时间范围重叠。
        free_start = min(window["start_ns"] for window in free_windows)
        free_end = max(window["end_ns"] for window in free_windows)
        if free_end < op_start or free_start > op_end:
            degradations.append("--free-windows-json 与通信时间范围不重叠，忽略 Free 标注")
            free_windows = []
    free_intervals = [(window["start_ns"], window["end_ns"]) for window in free_windows]

    offsets = {}
    for peer in peer_infos:
        info = rank_offset(main, peer)
        if info is None:
            degradations.append("rank=%s 缺少 step 锚点，无法对齐" % peer["rank"])
            continue
        offsets[peer["rank"]] = info
        if info["quality"] == "low":
            degradations.append("rank=%s 对齐残差 %.1fµs，skew 仅作参考" % (
                peer["rank"], info["residual_us"]))
    rank_rows, multi_rank = build_rank_skew(main, peer_infos, offsets, degradations)
    skew_by_op = {(row["op_name"], row.get("step"), row.get("occurrence", 0)): row
                  for row in rank_rows}
    main_occ = occurrence_map(main["ops"])
    skew_missing_reported = set()

    thresholds = {"wait_ratio": wait_ratio, "transit_ratio": transit_ratio,
                  "skew_tol_us": skew_tol_us, "overlap_ratio": overlap_ratio_threshold,
                  "min_elapse_ms": min_elapse_ms}
    ops = sorted(main["ops"], key=lambda op: (op["start_us"], op.get("step") is not None,
                                              -1 if op.get("step") is None else op["step"],
                                              op["op_name"]))
    width = max(4, len(str(len(ops))))
    windows = []
    for index, op in enumerate(ops, 1):
        op["id"] = "comm-%0*d" % (width, index)
        start_ns = op["start_ns"]
        end_ns = int(round((op["start_us"] + op["elapse_ms"] * 1000.0) * 1000.0))
        op["end_ns"] = end_ns
        elapse_us = max(op["elapse_ms"] * 1000.0, 1e-9)
        if computing:
            overlap_computing_us = overlap_with(computing, start_ns, end_ns) / 1000.0
            overlap_ratio = overlap_computing_us / elapse_us
            wait_intervals = op.get("wait_intervals_ns")
            if wait_intervals:
                # 已知等待子区间时，暴露等待 = 等待区间中不与计算重叠的部分（精确）。
                exposed_ns = 0
                for wait_start, wait_end in wait_intervals:
                    exposed_ns += max(0, (wait_end - wait_start)
                                      - overlap_with(computing, wait_start, wait_end))
                exposed_lower_us = exposed_upper_us = exposed_ns / 1000.0
                exposed_exact = True
            elif op["wait_ms"] is not None:
                overlap_us = overlap_computing_us
                wait_us = op["wait_ms"] * 1000.0
                exposed_lower_us = max(0.0, wait_us - overlap_us)
                exposed_upper_us = wait_us
                exposed_exact = False
            else:
                # wait 本身未知（缺 Communication 进程元数据），暴露等待也不可判定。
                exposed_lower_us = exposed_upper_us = None
                exposed_exact = False
        else:
            overlap_computing_us = None
            overlap_ratio = None
            exposed_lower_us = exposed_upper_us = None
            exposed_exact = False
        free_overlap_ns = overlap_with(free_intervals, start_ns, end_ns) if free_intervals else None
        free_overlap_us = (free_overlap_ns / 1000.0) if free_overlap_ns is not None else None
        free_ratio = (free_overlap_us / elapse_us) if free_overlap_us is not None else None
        free_ids = []
        if free_intervals:
            for window in free_windows:
                if overlap_ns(start_ns, end_ns, window["start_ns"], window["end_ns"]) > 0:
                    free_ids.append(window["id"])
        skew = skew_by_op.get(
            (op["op_name"], op.get("step"), main_occ.get(id(op), 0)))
        if skew is None and multi_rank == "supported" and peer_infos \
                and op["op_name"] not in skew_missing_reported:
            skew_missing_reported.add(op["op_name"])
            degradations.append(
                "%s 无可唯一配对的 rank_skew（同名 op 各 rank 实例数不一致或缺失），"
                "该 op 的 skew 记为 null" % op["op_name"])
        skew_us = skew["start_skew_us"] if skew else None
        skew_trusted = bool(skew) and skew.get("alignment") in ("high", "medium")
        if skew and not skew_trusted:
            degradations.append("%s 对齐质量为 low，start skew %.1fµs 仅作参考，"
                                "不用于主瓶颈分类/告警" % (op["op_name"], skew["start_skew_us"]))
        bottleneck, metrics = classify_op(
            op, overlap_computing_us, overlap_ratio, free_ratio,
            skew_us if skew_trusted else None, thresholds,
            exposed_lower_us, exposed_upper_us, exposed_exact)
        metrics["overlap_computing_us"] = (None if overlap_computing_us is None
                                           else round(overlap_computing_us, 3))
        meta = matrix.get(op["op_name"], {})
        op.update(metrics)
        op["bottleneck"] = bottleneck
        op["algo"] = meta.get("algo")
        op["size_mb"] = meta.get("size_mb")
        op["bandwidth_gbps"] = meta.get("bandwidth_gbps")
        op["transport"] = meta.get("transport") or []
        op["free_window_ids"] = free_ids
        op["free_overlap_us"] = round(free_overlap_us, 3) if free_overlap_us is not None else None
        op["rank_skew"] = None if skew is None else {
            "start_skew_us": skew["start_skew_us"],
            "end_skew_us": skew["end_skew_us"],
            "wait_skew_us": skew["wait_skew_us"],
            "straggler_rank": skew["straggler_rank"],
            "alignment": skew["alignment"],
            "used_for_classification": skew_trusted,
        }
        op["confidence"] = ("high" if op["source"] == "analysis.db:CommAnalyzerTime"
                            else ("medium" if op["source"] == "communication.json" else "low"))
        evidence = [op["source"]]
        if computing and oa_source:
            evidence.append(oa_source)
        if free_ids:
            evidence.append("free_windows")
        if meta:
            evidence.append("communication_matrix.json")
        if skew:
            evidence.append("rank_skew")
        op["evidence"] = evidence
        windows.append(op)

    summary_data = summarise(windows, rank_rows, multi_rank, top)
    summary_data["skew_pair_rate"] = (
        round(len(rank_rows) * 1.0 / len(windows), 4)
        if windows and multi_rank == "supported" else None)
    total_elapse = summary_data["total_elapse_ms"]
    findings = []
    if summary_data["top_exposed"]:
        top_op = next(op for op in windows if op["id"] == summary_data["top_exposed"][0])
        findings.append({"severity": "medium", "metric": "top_exposed_wait",
                         "rule": "max_exposed_wait_ms",
                         "recommendation": "%s 暴露等待 %.3fms（wait %.3fms，overlap %.2f）" % (
                             top_op["op_name"], top_op["exposed_wait_us"] / 1000.0,
                             top_op["wait_ms"], top_op["overlap_ratio"] or 0.0),
                         "evidence": top_op["source"]})
    if total_elapse and summary_data["exposed_ratio"] is not None \
            and summary_data["exposed_ratio"] > 0.5:
        findings.append({"severity": "medium", "metric": "comm_exposed_wait_ratio",
                         "rule": "above_50_pct",
                         "recommendation": "通信暴露等待占 elapse %.1f%%，建议检查 rank 负载均衡与通信/计算重叠" % (
                             summary_data["exposed_ratio"] * 100),
                         "evidence": "comm_summary"})
    trusted_rows = [row for row in rank_rows if row.get("alignment") in ("high", "medium")]
    if trusted_rows:
        worst = max(trusted_rows, key=lambda row: row["start_skew_us"])
        if worst["start_skew_us"] > skew_tol_us:
            findings.append({"severity": "medium", "metric": "rank_skew",
                             "rule": "above_%s_us" % skew_tol_us,
                             "recommendation": "%s 起始 skew %.1fµs，straggler rank %s" % (
                                 worst["op_name"], worst["start_skew_us"],
                                 worst["straggler_rank"]),
                             "evidence": "rank_skew"})
    if not matrix:
        findings.append({"severity": "low", "metric": "comm_matrix", "rule": "missing",
                         "recommendation": "缺少 communication_matrix.json，无法给出 algo/size/带宽",
                         "evidence": "communication_matrix.json"})
    if multi_rank == "unsupported":
        findings.append({"severity": "low", "metric": "multi_rank", "rule": "unsupported",
                         "recommendation": "未提供 peers 或无法对齐，rank skew 不可用",
                         "evidence": "inputs.peers"})

    # 报告级置信度与单 op 口径一致：按来源分档，trace-only 为 low（wait 只是下界），
    # 与 SKILL.md / comm-metrics.md 的「trace 行置信度 low」保持一致。
    if not windows:
        overall = "low"
    elif main["source"] == "analysis.db:CommAnalyzerTime":
        overall = "high"
    elif main["source"] == "communication.json":
        overall = "medium"
    else:
        overall = "low"
    if overall != "low" and (
            not matrix or any(offset["quality"] != "high" for offset in offsets.values())):
        overall = "medium"
    if degradations and overall == "high":
        overall = "medium"

    if windows:
        top_op = (next((op for op in windows if op["id"] == summary_data["top_exposed"][0]), None)
                  if summary_data["top_exposed"] else None)
        exposed_total = summary_data["total_exposed_wait_ms"]
        exposed_text = ("不可判定（缺 OA Computing）" if exposed_total is None
                        else "%.3fms（%.1f%%）" % (
                            exposed_total, (summary_data["exposed_ratio"] or 0.0) * 100))
        transit_total = summary_data["total_transit_ms"]
        transit_text = "未知" if transit_total is None else "%.3fms" % transit_total
        wait_total = summary_data["total_wait_ms"]
        wait_text = ("不可判定（缺 Communication 进程元数据）" if wait_total is None
                     else "%.3fms" % wait_total)
        summary = ("共 %d 个通信 op，总 elapse %.3fms；wait %s，其中暴露 %s，"
                   "transit %s；最大暴露等待 %s %s；multi_rank=%s") % (
            summary_data["ops"], total_elapse, wait_text,
            exposed_text, transit_text,
            top_op["op_name"] if top_op else "-",
            "%.3fms" % (top_op["exposed_wait_us"] / 1000.0) if top_op else "-",
            multi_rank)
    else:
        summary = "未找到通信数据：unsupported"

    env = {
        "skill": SKILL_NAME,
        "schema_version": SCHEMA_VERSION,
        "inputs": {"capture": str(output_dir), "rank": rank,
                   "peers": [str(p) for p in peers or []],
                   "align_json": str(align_json) if align_json else None,
                   "free_windows_json": str(free_windows_json) if free_windows_json else None,
                   "thresholds": thresholds},
        "steps": [{"id": sid, "start_us": round(start, 3),
                   "source": main["step_source"]} for sid, start in sorted(main["steps"].items())],
        "free_windows": free_windows,
        "comm_windows": windows,
        "rank_skew": rank_rows,
        "comm_summary": summary_data,
        "findings": findings,
        "summary": summary,
        "data_quality": {
            "sidecars": notes,
            "degraded": degradations,
            "confidence": overall,
            "comm_source": main["source"],
            "matrix": {"present": bool(matrix),
                       "matched_ops": summary_data.get("matrix_matched", 0)},
            "multi_rank": multi_rank,
            "alignment": {str(rid): info for rid, info in offsets.items()},
            "computing_intervals": len(computing),
            "free_windows": len(free_windows),
        },
    }
    return fill_a1_envelope(env, output_dir, main["step_source"], notes, summary_data)


# --------------------------------------------------------------------------- #
# 渲染
# --------------------------------------------------------------------------- #
def render_markdown(env, top=20):
    dq = env["data_quality"]
    data = env["comm_summary"]
    def esc(value):
        return html.escape(str(value))

    def numfmt(value, fmt):
        return "不可判定" if value is None else fmt % value

    lines = ["# 通信瓶颈窗口定位", "", esc(env["summary"]), "",
             "| 指标 | 值 |", "|---|---|"]
    lines.append("| 通信来源 | %s |" % esc(dq["comm_source"] or "-"))
    lines.append("| 矩阵 | %s（匹配 %d op） |" % (
        "有" if dq["matrix"]["present"] else "无", dq["matrix"]["matched_ops"]))
    lines.append("| 多 rank | %s |" % esc(dq["multi_rank"]))
    lines.append("| 置信度 | %s |" % esc(dq["confidence"]))
    lines.append("| wait / exposed / sync | %s / %s / %s ms |" % (
        numfmt(data.get("total_wait_ms"), "%.3f"),
        numfmt(data.get("total_exposed_wait_ms"), "%.3f"),
        numfmt(data.get("total_sync_ms"), "%.3f")))
    if data.get("by_bottleneck"):
        lines += ["", "## 瓶颈分布", "", "| 类型 | op 数 | 总时长(ms) |", "|---|---|---|"]
        for entry in data["by_bottleneck"]:
            lines.append("| %s | %d | %.3f |" % (
                esc(entry["label"]), entry["ops"], entry["total_ms"]))
    if env["comm_windows"]:
        lines += ["", "## 通信 op Top %d（按暴露等待）" % top, "",
                  "| id | op | step | elapse(ms) | wait(ms) | exposed(µs) | transit(ms) | overlap | 类型 |",
                  "|---|---|---|---|---|---|---|---|---|"]
        by_id = {op["id"]: op for op in env["comm_windows"]}
        for op_id in data.get("top_exposed", [])[:top]:
            op = by_id[op_id]
            lines.append("| %s | %s | %s | %.3f | %s | %s | %s | %s | %s |" % (
                esc(op["id"]), esc(op["op_name"]), esc(op["step"]), op["elapse_ms"],
                numfmt(op["wait_ms"], "%.3f"), numfmt(op["exposed_wait_us"], "%.3f"),
                numfmt(op["transit_ms"], "%.3f"),
                "-" if op["overlap_ratio"] is None else "%.2f" % op["overlap_ratio"],
                esc(BOTTLENECK_LABELS[op["bottleneck"]])))
    if env["rank_skew"]:
        lines += ["", "## rank skew Top %d" % top, "",
                  "| op | start skew(µs) | straggler | alignment |", "|---|---|---|---|"]
        for row in sorted(env["rank_skew"], key=lambda item: -item["start_skew_us"])[:top]:
            lines.append("| %s | %.3f | %s | %s |" % (
                esc(row["op_name"]), row["start_skew_us"], esc(row["straggler_rank"]),
                esc(row["alignment"])))
    if dq["degraded"]:
        lines += ["", "## 降级", ""] + ["- %s" % esc(item) for item in dq["degraded"]]
    return "\n".join(lines) + "\n"


def render_html(env, css, top=50):
    dq = env["data_quality"]
    data = env["comm_summary"]

    def esc(value):
        return html.escape(str(value))

    def numfmt(value, fmt):
        return "不可判定" if value is None else fmt % value

    rows = []
    by_id = {op["id"]: op for op in env["comm_windows"]}
    for op_id in data.get("top_exposed", [])[:top]:
        op = by_id[op_id]
        rows.append("<tr><td>%s</td><td>%s</td><td>%s</td><td>%.3f</td><td>%s</td>"
                    "<td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                        esc(op["id"]), esc(op["op_name"]), esc(op["step"]), op["elapse_ms"],
                        numfmt(op["wait_ms"], "%.3f"), numfmt(op["exposed_wait_us"], "%.3f"),
                        numfmt(op["transit_ms"], "%.3f"),
                        "-" if op["overlap_ratio"] is None else "%.2f" % op["overlap_ratio"],
                        esc(BOTTLENECK_LABELS[op["bottleneck"]])))
    skew_rows = []
    for row in sorted(env["rank_skew"], key=lambda item: -item["start_skew_us"])[:top]:
        skew_rows.append("<tr><td>%s</td><td>%.3f</td><td>%s</td><td>%s</td></tr>" % (
            esc(row["op_name"]), row["start_skew_us"], esc(row["straggler_rank"]),
            esc(row["alignment"])))
    degraded = "".join("<li>%s</li>" % esc(item) for item in dq["degraded"]) or "<li>无</li>"
    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>通信瓶颈窗口定位</title><style>%s</style></head><body>
<div class="page on"><h1>通信瓶颈窗口定位</h1>
<div class="sect"><p class="title-line">%s</p>
<p class="sem">通信来源：%s ；矩阵：%s ；多 rank：%s ；置信度：%s</p></div>
<div class="sect"><h3>通信 op Top %d（按暴露等待）</h3><table>
<tr><th>id</th><th>op</th><th>step</th><th>elapse(ms)</th><th>wait(ms)</th>
<th>exposed(µs)</th><th>transit(ms)</th><th>overlap</th><th>类型</th></tr>
%s</table></div>
<div class="sect"><h3>rank skew Top %d</h3><table>
<tr><th>op</th><th>start skew(µs)</th><th>straggler</th><th>alignment</th></tr>
%s</table></div>
<div class="sect"><h3>降级说明</h3><ul>%s</ul></div>
</div></body></html>""" % (
        css, esc(env["summary"]), esc(dq["comm_source"] or "-"),
        "有" if dq["matrix"]["present"] else "无", esc(dq["multi_rank"]), esc(dq["confidence"]),
        top, "".join(rows), top, "".join(skew_rows), degraded)


def load_css():
    path = Path(__file__).resolve().parents[1] / "assets" / "report.css"
    if path.exists():
        return path.read_text(encoding="utf-8")
    return "body{font-family:sans-serif;margin:20px}"


def _metric(name, unit, value, evidence):
    value = float(value or 0.0)
    return {
        "name": name, "unit": unit,
        "base": round(value, 4), "cand": 0.0,
        "delta": round(value, 4),
        "delta_pct": round(100.0 if value >= 0.1 else 0.0, 3),
        "verdict": "info", "noise_band": 0.0, "evidence": evidence,
    }


def fill_a1_envelope(env, output_dir, step_source, notes, summary_data):
    """补齐仓库统一 A.1 信封字段（mode/inputs.base|cand|steps/metrics/per_step/notes）。

    本 skill 是单份采集分析（mode=single）；metrics 以单侧数值填 base、cand=0、
    delta=base、delta_pct=100（base>=0.1 时成立），verdict 记 info（非对比结论）。
    """
    inputs = env.setdefault("inputs", {})
    inputs.setdefault("base", str(output_dir))
    inputs.setdefault("cand", None)
    inputs.setdefault("steps", step_source or "auto")
    env.setdefault("mode", "single")
    env.setdefault("per_step", [])
    env.setdefault("notes", [str(n) for n in (notes or [])])
    if not env.get("metrics"):
        sd = summary_data or {}
        env["metrics"] = [
            _metric("communication_ops", "count", sd.get("ops"), "comm_summary"),
            _metric("total_elapse_ms", "ms", sd.get("total_elapse_ms"), "comm_summary"),
            _metric("exposed_wait_ms", "ms", sd.get("total_exposed_wait_ms"), "comm_summary"),
        ]
    return env


def validate_a1(env):
    """若同仓 compare skill 的 envelope.py 可用，复用其 validate() 做自检。"""
    try:
        import importlib.util
        skills_dir = Path(__file__).resolve().parents[2]
        path = skills_dir / "kptools-ascend-profiling-compare" / "scripts" / "envelope.py"
        if not path.exists() and (skills_dir.parent / "domain.yaml").is_file():
            hits = sorted(skills_dir.parent.glob("*/kptools-ascend-profiling-compare/scripts/envelope.py"))
            if hits:
                path = hits[0]
        if not path.exists():
            return []
        spec = importlib.util.spec_from_file_location("_a1_envelope", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.validate(env)
    except Exception as exc:  # 自检工具不可用不阻断输出
        return ["validate 自检不可用: %r" % (exc,)]


def main(argv=None):
    ap = argparse.ArgumentParser(description="通信瓶颈窗口定位（wait/transit/sync/skew/overlap）")
    ap.add_argument("capture")
    ap.add_argument("--rank", type=int, default=None)
    ap.add_argument("--peers", nargs="+", default=[])
    ap.add_argument("--align-json", default=None)
    ap.add_argument("--free-windows-json", default=None)
    ap.add_argument("--json")
    ap.add_argument("--out-html")
    ap.add_argument("--min-elapse-ms", type=float, default=0.05)
    ap.add_argument("--wait-ratio", type=float, default=0.5)
    ap.add_argument("--transit-ratio", type=float, default=0.3)
    ap.add_argument("--skew-tol-us", type=float, default=100.0)
    ap.add_argument("--top", type=int, default=20)
    args = ap.parse_args(argv)

    try:
        env = analyse_capture(args.capture, args.rank, args.peers, args.align_json,
                              args.free_windows_json, args.min_elapse_ms, args.wait_ratio,
                              args.transit_ratio, args.skew_tol_us, args.top)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 3

    if args.json:
        errs = validate_a1(env)
        if errs:
            print("ERROR: JSON 不符合 A.1 信封契约: " + "; ".join(errs), file=sys.stderr)
            return 4
        Path(args.json).write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.out_html:
        Path(args.out_html).write_text(render_html(env, load_css(), args.top), encoding="utf-8")
    sys.stdout.write(render_markdown(env, args.top))
    return 0


if __name__ == "__main__":
    sys.exit(main())
