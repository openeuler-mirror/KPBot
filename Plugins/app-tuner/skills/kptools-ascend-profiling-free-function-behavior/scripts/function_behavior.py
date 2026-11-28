#!/usr/bin/env python3
"""T5-5: Free 窗口内函数行为 + layer/模块/op/shape 映射。

回答两件事：
  1. Free 窗口里 host 函数在做什么（attention / moe / mlp / norm / kv_cache / sync / lock ...）
  2. 窗口能关联到哪个 layer / 模块 / op 类型 / shape

边界：
  - 只做语义映射；Free 归类归 T5-4，prev/next 归 T5-1/T5-2，因果归 T5-13。
  - layer 只从「设备算子计数周期 / 显式 config / --num-layers」推断，不把 op 名字当层。
  - Free 窗口内没有设备计算/通信，窗口的 layer 上下文取同一 step 内**下一个设备算子**
    （host 正在为它做准备）；窗口内 host op 行为单独统计。
  - T5-3 的 host_stack JSON 可选；读不到时自行解析 python_function（复制 T5-3 口径）。

用法:
  function_behavior.py <capture> [--free-windows-json fw.json] [--host-stack-json t5-3.json]
                       [--model-config config.json] [--num-layers N]
                       [--json out.json] [--out-html out.html] [--rank N] [--top 10]
"""

import argparse
import bisect
import csv
import html as html_mod
import json
import re
import sys
from pathlib import Path

SCHEMA_VERSION = 1
SKILL_NAME = "kptools-ascend-profiling-free-function-behavior"

COMPUTE_TASK_TYPES = {"AI_CORE", "AI_VECTOR_CORE", "MIX_AIC", "MIX_AIV", "AI_CPU", "DSA_SQE"}
COPY_TASK_TYPES = {"SDMA_SQE", "PCIE_DMA_SQE"}
OA_NAMES = {"Computing", "Communication", "Communication(Not Overlapped)", "Free"}
CONF_RANK = {"low": 0, "medium": 1, "high": 2}
# next-op layer 上下文的回退上限：只跳过少量无 layer 的算子和很短的时间，
# 避免把窗口关联到几十个算子/几毫秒之后的某一层。
MAX_CONTEXT_SKIP = 5
MAX_CONTEXT_GAP_NS = 200000

# 机械帧折叠：复制自 kptools-ascend-profiling-compare-stack/scripts/stack_diff.py
# （其又复制自 analysis/scripts/calltree.py）；去掉会误伤 lock/sync 内置方法的宽规则。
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

RE_AT_ADDR = re.compile(r"\s+at 0x[0-9a-fA-F]+")
RE_OBJECT_SUFFIX = re.compile(r"\s+object>$")
RE_PY_LINE = re.compile(r"(\.pyc?)\(\d+\)")
RE_TRAIL_FILE_LINE = re.compile(r"\s*\([^()]*:\d+\)\s*$")
RE_DIR_PREFIX = re.compile(
    r"(?:[A-Za-z]:)?[/\\]?(?:[\w.\-+@]+[/\\])+(?=[\w.\-+@]+\.pyc?)"
)
RE_HEX = re.compile(r"0x[0-9a-fA-F]{4,}")

# 函数/模块行为（优先级从高到低）
FUNCTION_RULES = (
    ("comm", ("hccl", "allreduce", "allgather", "reducescatter", "broadcast",
              "processgroup", "torch.distributed", "dist.all_")),
    ("sync", ("_npu_synchronize", "synchronize", "event::synchronize", "wait_event",
              "stream.wait", "event.wait", "ack_event")),
    ("graph", ("graphs.py", "graph_task", "acl_graph", "replay")),
    ("lock", ("lock", "acquire", "release", "threading.py", "queue.", "condition",
              "semaphore", "futex", "notify", ": wait")),
    ("attention", ("attention", "infer_attention", "flash_attn", "paged_attention",
                   "mla", "split_qkv", "qkv_proj", "o_proj")),
    ("rope", ("rotary", "rope_kernel", "apply_rope", "cos_sin", "cos/sin")),
    ("kv_cache", ("reshape_and_cache", "kv_cache", "cache_engine", "block_table",
                  "slot_mapping")),
    ("moe", ("moe", "expert", "gating", "topk_gating", "routing")),
    ("mlp", ("mlp", "swiglu", "silu", "gelu", "down_proj", "up_proj", "gate_up")),
    ("norm", ("rmsnorm", "layernorm", "layer_norm", "norm")),
    ("sampling", ("sampl", "apply_top_k", "apply_top_p", "topk_topp", "logits",
                  "argmax")),
    ("linear", ("matmul", "matmulv2", "gemm", "linear")),
    ("embedding", ("embedding", "embed_tokens", "gatherv2")),
    ("lm_head", ("lm_head", "logits_processor")),
    ("memory", ("malloc", "alloc", "empty_cache", "caching_allocator", "mem_pool",
                "memcpy", "copy_", "_to_copy", "copy_to_gpu")),
    ("dispatch", ("_ops.py", "dispatcher", "call_impl", "pybind", "record_function",
                  "aten::", "c10::")),
    ("logging", ("logging", "logger", "tqdm", "print")),
    ("io", ("socket", "epoll", "select.select", "poll(", "os.read", "os.write",
            "ioctl", "nanosleep", "s_isreg")),
    ("framework", ("torch", "torch_npu", "vllm", "transformers", "model_runner",
                   "forward", "aclrt", "privateuse1", "__import__", "npu_", "_abc_",
                   "_getframe")),
)

OP_MODULE_RULES = (
    ("comm", ("allreduce", "allgather", "reducescatter", "broadcast", "hcom")),
    ("sync", ("synchronize", "wait_event", "event_wait")),
    ("attention", ("fusedinferattention", "attention", "split_qkv", "rope")),
    ("kv_cache", ("reshape_and_cache", "cache", "slot_mapping")),
    ("moe", ("moe", "expert", "groupedmatmul", "routing")),
    ("mlp", ("swiglu", "silu", "gelu", "mlp")),
    ("norm", ("norm",)),
    ("embedding", ("embedding", "gatherv2")),
    ("memcpy", ("memcpy", "copy")),
    ("sampling", ("topk", "top_p", "topk_topp", "argmax", "logits", "sampl")),
    ("overhead", ("fill", "cast", "index", "mask", "slice", "zeroslike", "tile",
                  "greater", "less", "logical", "abs", "sub", "add", "mul")),
)

HOST_OP_RULES = (
    ("comm", ("allreduce", "allgather", "reducescatter", "broadcast", "hccl")),
    ("sync", ("synchronize", "wait_event", "destroy_event")),
    ("attention", ("fusedinferattention", "npu_fused_infer_attention", "attention")),
    ("memcpy", ("memcpy", "inplacecopy", "copy_", "copy_to_gpu")),
    ("norm", ("rmsnorm", "layernorm", "norm")),
    ("sampling", ("sampl", "topk", "topp", "argmax")),
    ("linear", ("matmul", "matmulv2", "gemm")),
    ("dispatch", ("record_event", "event::record", "empty_tensor", "as_strided",
                  "aten::", "slice", "view", "fill", "to(", "_to_copy")),
    ("framework", ("matmul", "matmulv2")),
)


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
    return dbs[0]


def int_or_none(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# step 与 Free 窗口（复制自 T5-0/T5-1/T5-3，注明来源）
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
                spans.setdefault(sid, [start, start + dur])
                spans[sid][0] = min(spans[sid][0], start)
                spans[sid][1] = max(spans[sid][1], start + dur)
    except (OSError, csv.Error):
        return []
    return [{"id": sid, "start_ns": spans[sid][0], "end_ns": spans[sid][1],
             "step_source": "kernel_details.csv:Step Id"} for sid in sorted(spans)]


def resolve_steps(events, output_dir, degradations):
    steps = steps_from_trace(events)
    if steps:
        return steps, "trace_view.json:ProfilerStep"
    steps = steps_from_kernel_details(output_dir)
    if steps:
        return steps, "kernel_details.csv:Step Id"
    degradations.append("无 ProfilerStep#N / kernel_details Step Id，step 置空")
    return [], "none"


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


def busy_from_trace(events):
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


def busy_from_csv(output_dir):
    busy_types = COMPUTE_TASK_TYPES | COPY_TASK_TYPES | {"COMMUNICATION"}
    intervals = []
    for path, start_col, end_col, type_col, end_is_duration in (
            (Path(output_dir) / "kernel_details.csv", "Start Time(us)", "Duration(us)",
             "Accelerator Core", True),
            (Path(output_dir) / "task_time.csv", "task_start(us)", "task_stop(us)",
             "kernel_type", False)):
        if not path.exists():
            continue
        try:
            with open(path, encoding="utf-8-sig", errors="replace", newline="") as handle:
                for row in csv.DictReader(handle):
                    if str(row.get(type_col) or "").strip() not in busy_types:
                        continue
                    try:
                        start = parse_ns(row.get(start_col))
                        end = (start + parse_ns(row.get(end_col)) if end_is_duration
                               else parse_ns(row.get(end_col)))
                    except (TypeError, ValueError):
                        continue
                    if end > start:
                        intervals.append((start, end))
        except (OSError, csv.Error):
            continue
    return intervals


def derive_windows(events, pnames, output_dir, steps, degradations, messages):
    intervals = free_from_trace_oa(events, pnames)
    source = "trace_view.json:OverlapAnalysis(FREE)" if intervals else None
    if not intervals:
        busy = busy_from_trace(events) or busy_from_csv(output_dir)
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
            windows.append({
                "id": None, "step": sid,
                "start_us": ns_to_us(start), "end_us": ns_to_us(end),
                "duration_us": ns_to_us(end - start),
                "start_ns": start, "end_ns": end, "duration_ns": end - start,
                "stream": None, "device": None, "device_wide": True,
                "is_preparing": False, "prev_op": None, "next_op": None,
                "free_class": None, "cause": None,
                "evidence": [source], "confidence": "medium" if "complement" in source else "high",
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
    for window in windows:
        try:
            if "start_ns" not in window:
                window["start_ns"] = parse_ns(window.get("start_us"))
            if "end_ns" not in window:
                window["end_ns"] = parse_ns(window.get("end_us"))
            window["start_ns"], window["end_ns"] = int(window["start_ns"]), int(window["end_ns"])
        except (TypeError, ValueError):
            return None, None, None
        window.setdefault("duration_ns", window["end_ns"] - window["start_ns"])
        window.setdefault("step", None)
        window.setdefault("stream", None)
        window.setdefault("device_wide", window.get("stream") is None)
        window.setdefault("confidence", "high")
        window.setdefault("prev_op", None)
        window.setdefault("next_op", None)
        window.setdefault("free_class", None)
        window.setdefault("cause", None)
    source = str(((payload.get("data_quality") or {}).get("window_source")) or "free_windows.json")
    return windows, steps, source


# --------------------------------------------------------------------------- #
# 函数归一化与行为/模块
# --------------------------------------------------------------------------- #
def norm_frame(name):
    text = str(name or "").strip()
    text = RE_AT_ADDR.sub("", text)
    text = RE_OBJECT_SUFFIX.sub(">", text)
    text = RE_PY_LINE.sub(r"\1(*)", text)
    text = RE_TRAIL_FILE_LINE.sub("", text)
    text = RE_DIR_PREFIX.sub("", text)
    text = RE_HEX.sub("0xADDR", text)
    return re.sub(r"\s+", " ", text).strip() or "<unknown>"


def is_mechanical(name):
    return any(part in str(name or "") for part in MECHANICAL_SUBSTR)


def classify(text, rules, default="other"):
    low = str(text or "").lower()
    for label, needles in rules:
        if any(needle in low for needle in needles):
            return label
    return default


def behavior_of_function(raw_name):
    raw = str(raw_name or "")
    behavior = classify(raw, FUNCTION_RULES)
    module = classify(raw, FUNCTION_RULES, default="unknown")
    return behavior, module


def layer_and_module_of_op(name, shapes, config):
    op = str(name or "")
    low = op.lower()
    module = classify(low, OP_MODULE_RULES)
    submodule = None
    if "matmul" in low and "grouped" not in low:
        module = "linear"
        submodule = matmul_submodule(shapes, config)
    elif module == "embedding":
        first = first_shape(shapes)
        if first and len(first) >= 2 and (config.get("vocab_size") and
                                          first[0] == config["vocab_size"]):
            submodule = "embedding"
    elif module == "attention":
        if "split_qkv" in low:
            submodule = "qkv"
        elif "reshape_and_cache" in low or "cache" in low:
            submodule = "kv_cache"
        elif "attention" in low:
            submodule = "core"
    elif module == "moe":
        if "gating" in low or "topk" in low:
            submodule = "gating"
        elif "routing" in low:
            submodule = "routing"
        elif "groupedmatmul" in low:
            submodule = "experts"
        elif "unpermute" in low:
            submodule = "combine"
    return module, submodule


def parse_shape_text(text):
    shapes = []
    for part in re.split(r"[;]", str(text or "")):
        part = part.strip().strip('"')
        if not part or part.upper() == "N/A":
            shapes.append(None)
            continue
        try:
            shapes.append([int(float(item)) for item in part.split(",") if item.strip()])
        except ValueError:
            shapes.append(None)
    return shapes


def first_shape(shapes):
    return shapes[0] if shapes else None


def matmul_submodule(shapes, config):
    if not shapes or len(shapes) < 2 or not shapes[0] or not shapes[1]:
        return None
    out_dim = shapes[1][0] if len(shapes[1]) >= 1 else None
    in_dim = shapes[0][-1] if shapes[0] else None
    hidden = config.get("hidden_size")
    heads = config.get("num_attention_heads")
    kv_heads = config.get("num_key_value_heads") or heads
    head_dim = config.get("head_dim")
    if hidden and heads and not head_dim:
        head_dim = hidden // heads
    qkv = hidden + 2 * kv_heads * head_dim if hidden and kv_heads and head_dim else None
    inter = config.get("intermediate_size") or config.get("moe_intermediate_size")
    vocab = config.get("vocab_size")
    if vocab and out_dim == vocab:
        return "lm_head"
    if qkv and out_dim == qkv:
        return "qkv"
    if inter and out_dim == inter:
        return "up/gate"
    if hidden and in_dim == inter:
        return "down"
    if hidden and out_dim == hidden:
        return "o_proj"
    return None


# --------------------------------------------------------------------------- #
# python_function 栈（复制 T5-3 口径）
# --------------------------------------------------------------------------- #
# 以下 python_function 区间树/self/折叠逻辑复制自
# kptools-ascend-profiling-free-host-stack/scripts/host_stack.py（T5-3），保持口径一致。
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
        rows.append({"raw": str(event.get("name") or ""), "pid": event.get("pid"),
                     "tid": event.get("tid"), "id": args.get("Python id"),
                     "parent_id": args.get("Python parent id"),
                     "start": start, "end": start + dur})
    return rows


def interval_tree(rows):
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


def exclusive_intervals(node):
    children = []
    for child in node["children"]:
        a, b = max(child["start"], node["start"]), min(child["end"], node["end"])
        if b > a:
            children.append((a, b))
    return complement(children, node["start"], node["end"])


def flatten_functions(roots, collapse):
    attributions = []
    collapsed_frames = 0
    stack = [(root, None, ()) for root in roots]
    while stack:
        node, kept_parent, kept_path = stack.pop()
        norm = norm_frame(node["raw"])
        mechanical = collapse and is_mechanical(node["raw"])
        if mechanical:
            collapsed_frames += 1
            if kept_parent is not None:
                for a, b in exclusive_intervals(node):
                    attributions.append((a, b, kept_parent["raw"], kept_parent["norm"],
                                         node["pid"], node["tid"]))
            for child in node["children"]:
                stack.append((child, kept_parent, kept_path))
            continue
        node["norm"] = norm
        path = kept_path + (norm,)
        for a, b in exclusive_intervals(node):
            attributions.append((a, b, node["raw"], norm, node["pid"], node["tid"]))
        for child in node["children"]:
            stack.append((child, node, path))
    return attributions, collapsed_frames


def window_functions(events, windows, collapse, degradations):
    roots = interval_tree(python_function_nodes(events))
    attributions, collapsed = flatten_functions(roots, collapse)
    if not attributions:
        return None, collapsed, 0.0
    per_thread = {}
    for start, end, _raw, _norm, pid, tid in attributions:
        if end > start:
            per_thread.setdefault((pid, tid), []).append((start, end))
    self_sum = sum(b - a for intervals in per_thread.values() for a, b in intervals)
    self_union = sum(b - a for intervals in per_thread.values() for a, b in union(intervals))
    self_overlap_pct = round(max(0, self_sum - self_union) / self_sum * 100, 2) if self_sum else 0.0
    starts = [w["start_ns"] for w in windows]
    result = [{} for _ in windows]
    for start, end, raw, norm, _pid, _tid in attributions:
        index = bisect.bisect_right(starts, end) - 1
        while index >= 0 and windows[index]["start_ns"] < end:
            window = windows[index]
            overlap = min(window["end_ns"], end) - max(window["start_ns"], start)
            if overlap > 0:
                entry = result[index].setdefault(norm, {"raw": raw, "self_ns": 0})
                entry["self_ns"] += overlap
            if window["start_ns"] <= start:
                break
            index -= 1
    return result, collapsed, self_overlap_pct


def functions_from_host_stack(path, windows, output_dir, trace_path, degradations):
    try:
        payload = read_json(path)
    except (OSError, ValueError) as exc:
        degradations.append("读取 --host-stack-json 失败（%s），改为本地解析" % exc)
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("free_windows"), list):
        degradations.append("--host-stack-json 无 free_windows，改为本地解析")
        return None
    if not json_matches(payload.get("inputs") or {}, output_dir, trace_path):
        degradations.append("--host-stack-json 与当前 capture 不匹配，改为本地解析")
        return None
    by_id = {}
    for window in payload["free_windows"]:
        if not isinstance(window, dict) or "id" not in window:
            continue
        stack = window.get("host_stack") or {}
        funcs = {}
        for item in stack.get("top_functions") or []:
            name = item.get("name")
            if not name:
                continue
            funcs[name] = {"raw": item.get("raw") or name,
                           "self_ns": int(round(float(item.get("self_us") or 0) * 1000))}
        by_id[window["id"]] = funcs
    result = []
    for window in windows:
        result.append(by_id.get(window.get("id"), {}))
    return result


# --------------------------------------------------------------------------- #
# 设备算子 / layer
# --------------------------------------------------------------------------- #
def load_kernel_rows(output_dir, degradations):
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
                sid = int_or_none(str(row.get("Step Id") or "").strip())
                rows.append({
                    "step": sid if sid is not None and sid >= 0 else None,
                    "name": str(row.get("Name") or "").strip(),
                    "start_ns": start, "end_ns": start + dur,
                    "duration_ns": dur,
                    "shapes": parse_shape_text(row.get("Input Shapes")),
                    "output_shapes": parse_shape_text(row.get("Output Shapes")),
                    "task_id": int_or_none(str(row.get("Task ID") or "").strip()),
                    "stream": int_or_none(str(row.get("Stream ID") or "").strip()),
                    "source": "kernel_details.csv",
                })
    except (OSError, csv.Error):
        degradations.append("kernel_details.csv 读取失败，无法做 op/layer 映射")
        return []
    rows.sort(key=lambda r: r["start_ns"])
    return rows


def infer_num_layers(rows, override, config, degradations, messages):
    if override is not None:
        return override, "cli", "high"
    configured = config.get("num_hidden_layers")
    if isinstance(configured, int) and configured > 0:
        return configured, "config", "high"
    by_step = {}
    for row in rows:
        if row["step"] is None:
            continue
        by_step.setdefault(row["step"], {}).setdefault(row["name"], 0)
        by_step[row["step"]][row["name"]] += 1
    if not by_step:
        return None, "none", "low"
    steps = sorted(by_step)
    names = set()
    for counts in by_step.values():
        names.update(counts)
    best = None
    for candidate in range(2, 257):
        exact = 0
        divisible = 0
        for name in names:
            counts = [by_step[step].get(name, 0) for step in steps]
            if not counts or max(counts) == 0:
                continue
            if all(count == candidate for count in counts):
                exact += 1
            if all(count and count % candidate == 0 for count in counts):
                divisible += 1
        if exact >= 2 and divisible >= 3:
            # 取“满足条件的最大的 L”：小 L（如 2）会整除所有偶数计数，但不是真实层数；
            # 真实层数通常有多个 type 恰好每层一次。
            best = (exact, candidate, divisible)
    if best is None:
        messages.append("无法从算子计数周期推断层数（需要 ≥2 个 type 恰好每层一次、≥3 个可整除）")
        return None, "none", "low"
    confidence = "high" if best[0] >= 4 else "medium"
    return best[1], "sequence_periodicity", confidence


def assign_layers(rows, num_layers):
    if not num_layers:
        for row in rows:
            row["layer"] = None
        return
    by_step_name = {}
    for row in rows:
        by_step_name.setdefault((row["step"], row["name"]), []).append(row)
    for (step, _name), group in by_step_name.items():
        group.sort(key=lambda r: r["start_ns"])
        count = len(group)
        if count % num_layers == 0:
            per_layer = count // num_layers
            for index, row in enumerate(group):
                row["layer"] = index // per_layer
        else:
            for row in group:
                row["layer"] = None


def layer_map(rows, config, num_layers):
    groups = {}
    for row in rows:
        key = (row["step"], row["layer"])
        group = groups.setdefault(key, {"step": row["step"], "layer": row["layer"],
                                        "duration_ns": 0, "count": 0, "modules": {},
                                        "ops": {}})
        module, submodule = layer_and_module_of_op(row["name"], row["shapes"], config)
        group["duration_ns"] += row["duration_ns"]
        group["count"] += 1
        group["modules"][module] = group["modules"].get(module, 0) + row["duration_ns"]
        op = group["ops"].setdefault(row["name"], {"count": 0, "duration_ns": 0,
                                                   "module": module, "submodule": submodule,
                                                   "shape": None})
        op["count"] += 1
        op["duration_ns"] += row["duration_ns"]
        if op["shape"] is None and row["shapes"]:
            op["shape"] = shape_text(row["shapes"])
    result = []
    for key in sorted(groups, key=lambda k: (k[0] if k[0] is not None else -1,
                                             1 if k[1] is None else 0,
                                             k[1] if k[1] is not None else -1)):
        group = groups[key]
        ops = sorted(group["ops"].items(), key=lambda kv: -kv[1]["duration_ns"])[:8]
        result.append({
            "step": group["step"], "layer": group["layer"],
            "duration_us": ns_to_us(group["duration_ns"]), "count": group["count"],
            "modules": {name: ns_to_us(value)
                        for name, value in sorted(group["modules"].items(),
                                                  key=lambda kv: -kv[1])},
            "top_ops": [{"op": name, "module": value["module"],
                         "submodule": value["submodule"], "shape": value["shape"],
                         "count": value["count"],
                         "duration_us": ns_to_us(value["duration_ns"])}
                        for name, value in ops],
        })
    return result


def shape_text(shapes):
    parts = []
    for shape in shapes:
        if shape is None:
            parts.append("N/A")
        else:
            parts.append(",".join(str(dim) for dim in shape))
    return ";".join(parts)


def next_op_context(window, rows_by_step, config, step):
    if step is None or step not in rows_by_step:
        return None, "no_step_or_rows"
    rows = rows_by_step[step]
    starts = [row["start_ns"] for row in rows]
    index = bisect.bisect_left(starts, window["end_ns"])
    relation = "next_op"
    if index >= len(rows):
        index = bisect.bisect_left(starts, window["start_ns"])
        relation = "next_op_overlap"
    if index >= len(rows):
        return None, "no_next_op"
    immediate = rows[index]
    row = immediate
    skipped = 0
    if row.get("layer") is None:
        look = index
        while (look < len(rows) and look - index <= MAX_CONTEXT_SKIP
               and rows[look]["start_ns"] - window["end_ns"] <= MAX_CONTEXT_GAP_NS
               and rows[look].get("layer") is None):
            look += 1
        if (look < len(rows) and look - index <= MAX_CONTEXT_SKIP
                and rows[look]["start_ns"] - window["end_ns"] <= MAX_CONTEXT_GAP_NS):
            skipped = look - index
            row = rows[look]
            relation = "next_layered_op"
    module, submodule = layer_and_module_of_op(row["name"], row["shapes"], config)
    confidence = ("high" if relation == "next_op" and row.get("layer") is not None
                  else "medium")
    return {
        "relation": relation, "op": row["name"], "module": module,
        "submodule": submodule, "layer": row.get("layer"),
        "immediate_op": None if row is immediate else immediate["name"],
        "skipped_ops": skipped,
        "shape": shape_text(row["shapes"]) if row["shapes"] else None,
        "gap_us": ns_to_us(max(0, row["start_ns"] - window["end_ns"])),
        "offset_from_start_us": ns_to_us(max(0, row["start_ns"] - window["start_ns"])),
        "confidence": confidence,
        "evidence": ["kernel_details.csv:Task ID=%s Step Id=%s @ %sus"
                     % (row.get("task_id"), row.get("step"), us_str(row["start_ns"]))],
    }, None


# --------------------------------------------------------------------------- #
# host op
# --------------------------------------------------------------------------- #
def host_op_behavior(name):
    return classify(name, HOST_OP_RULES)


def host_op_events(events):
    ops = []
    cpu_ops = [event for event in events if event.get("cat") == "cpu_op" and event.get("ph") == "X"]
    selected = cpu_ops or [event for event in events
                           if event.get("cat") == "enqueue" and event.get("ph") == "X"]
    for event in selected:
        try:
            start, dur = parse_ns(event.get("ts")), parse_ns(event.get("dur"))
        except (TypeError, ValueError):
            continue
        if dur <= 0:
            continue
        name = str(event.get("name") or "").strip()
        ops.append({"name": name, "start_ns": start, "end_ns": start + dur,
                    "duration_ns": dur, "behavior": host_op_behavior(name)})
    ops.sort(key=lambda op: op["start_ns"])
    return ops


def window_host_ops(window, host_ops):
    start, end = window["start_ns"], window["end_ns"]
    index = bisect.bisect_right([op["start_ns"] for op in host_ops], end) - 1
    found = {}
    while index >= 0 and host_ops[index]["start_ns"] < end:
        op = host_ops[index]
        overlap = min(op["end_ns"], end) - max(op["start_ns"], start)
        if overlap > 0:
            entry = found.setdefault(op["name"], {"name": op["name"],
                                                  "behavior": op["behavior"],
                                                  "module": op["behavior"],
                                                  "duration_ns": 0, "count": 0})
            entry["duration_ns"] += overlap
            entry["count"] += 1
        if op["start_ns"] <= start:
            break
        index -= 1
    result = list(found.values())
    result.sort(key=lambda item: -item["duration_ns"])
    for item in result:
        item["duration_us"] = ns_to_us(item.pop("duration_ns"))
    return result


def load_operator_details(output_dir):
    path = Path(output_dir) / "operator_details.csv"
    if not path.exists():
        return None
    aggregates = {}
    try:
        with open(path, encoding="utf-8-sig", errors="replace", newline="") as handle:
            for row in csv.DictReader(handle):
                name = str(row.get("Name") or "").strip()
                if not name:
                    continue
                host_self = float(row.get("Host Self Duration(us)") or 0)
                host_total = float(row.get("Host Total Duration(us)") or 0)
                entry = aggregates.setdefault(name, {"name": name,
                                                     "behavior": host_op_behavior(name),
                                                     "host_self_us": 0.0,
                                                     "host_total_us": 0.0, "count": 0})
                entry["host_self_us"] += host_self
                entry["host_total_us"] += host_total
                entry["count"] += 1
    except (OSError, ValueError, csv.Error):
        return None
    result = sorted(aggregates.values(), key=lambda item: -item["host_self_us"])
    return result


# --------------------------------------------------------------------------- #
# 汇总
# --------------------------------------------------------------------------- #
def behaviour_payload(per_window_funcs, host_ops, top):
    behaviors = {}
    functions = []
    for name, entry in sorted(per_window_funcs.items(), key=lambda kv: -kv[1]["self_ns"]):
        behavior, module = behavior_of_function(entry.get("raw") or name)
        functions.append({"name": name, "raw": entry.get("raw"), "behavior": behavior,
                          "module": module, "layer": None,
                          "self_us": ns_to_us(entry["self_ns"]),
                          "evidence": "trace_view.json:python_function"})
        key = (behavior, module)
        slot = behaviors.setdefault(key, {"behavior": behavior, "module": module,
                                          "self_ns": 0, "functions": []})
        slot["self_ns"] += entry["self_ns"]
        slot["functions"].append(name)
    functions.sort(key=lambda item: -item["self_us"])
    total = sum(item["self_ns"] for item in behaviors.values())
    top_behaviors = []
    for slot in sorted(behaviors.values(), key=lambda item: -item["self_ns"]):
        top_behaviors.append({"behavior": slot["behavior"], "module": slot["module"],
                              "self_us": ns_to_us(slot["self_ns"]),
                              "pct_of_stack": round(slot["self_ns"] / total * 100, 2) if total else 0.0,
                              "functions": slot["functions"][:8]})
    mapped = sum(1 for item in functions if item["behavior"] != "other")
    return {
        "top_behaviors": top_behaviors[:top],
        "top_functions": functions[:top],
        "host_ops": host_ops[:top],
        "unmapped_pct": round((len(functions) - mapped) / len(functions) * 100, 2) if functions else 0.0,
    }, top_behaviors




def aggregate_global(per_window_funcs, windows):
    functions = {}
    behaviors = {}
    for index, mapping in enumerate(per_window_funcs):
        for name, entry in mapping.items():
            behavior, module = behavior_of_function(entry.get("raw") or name)
            slot = functions.setdefault(name, {"name": name, "raw": entry.get("raw"),
                                               "behavior": behavior, "module": module,
                                               "layer": None, "self_ns": 0,
                                               "windows": set()})
            slot["self_ns"] += entry["self_ns"]
            slot["windows"].add(windows[index]["id"])
            key = (behavior, module)
            group = behaviors.setdefault(key, {"behavior": behavior, "module": module,
                                               "self_ns": 0, "functions": set()})
            group["self_ns"] += entry["self_ns"]
            group["functions"].add(name)
    total = sum(slot["self_ns"] for slot in functions.values())
    mapped = sum(slot["self_ns"] for slot in functions.values() if slot["behavior"] != "other")
    function_list = []
    for slot in sorted(functions.values(), key=lambda item: -item["self_ns"]):
        function_list.append({"name": slot["name"], "raw": slot["raw"],
                              "behavior": slot["behavior"], "module": slot["module"],
                              "layer": None, "self_us": ns_to_us(slot["self_ns"]),
                              "window_count": len(slot["windows"]),
                              "evidence": "python_function self 聚合"})
    behavior_list = []
    for slot in sorted(behaviors.values(), key=lambda item: -item["self_ns"]):
        behavior_list.append({"behavior": slot["behavior"], "module": slot["module"],
                              "self_us": ns_to_us(slot["self_ns"]),
                              "pct_of_stack": round(slot["self_ns"] / total * 100, 2) if total else 0.0,
                              "functions": sorted(slot["functions"])[:12]})
    unmapped = round((total - mapped) / total * 100, 2) if total else 0.0
    return function_list, behavior_list, unmapped


def aggregate_host_ops_from_events(host_ops, windows):
    aggregates = {}
    for window in windows:
        for item in window_host_ops(window, host_ops):
            entry = aggregates.setdefault(item["name"], {"name": item["name"],
                                                          "behavior": item["behavior"],
                                                          "host_self_us": 0.0,
                                                          "host_total_us": 0.0, "count": 0})
            entry["host_self_us"] += item["duration_us"]
            entry["host_total_us"] += item["duration_us"]
            entry["count"] += item["count"]
    return sorted(aggregates.values(), key=lambda item: -item["host_self_us"])


def build_env(capture, output_dir, trace_path, free_json, host_json, config_path,
              steps, step_source, windows, window_source, windows_from,
              kernel_rows, layer_rows, num_layers, layer_source, layer_confidence,
              host_ops, host_op_map, host_op_source, per_window_funcs, stack_source,
              collapsed_frames, stack_overlap_pct, degradations, messages, notes,
              rank, top, config):
    rows_by_step = by_step(kernel_rows)
    for index, window in enumerate(windows):
        funcs = per_window_funcs[index] if index < len(per_window_funcs) else {}
        payload, _ = behaviour_payload(funcs, window_host_ops(window, host_ops), top)
        step = window.get("step")
        if step is None and steps:
            for candidate in steps:
                if candidate["start_ns"] <= window["start_ns"] < candidate["end_ns"]:
                    step = candidate["id"]
                    break
        context, reason = next_op_context(window, rows_by_step, config, step)
        payload["layer_context"] = context
        payload["layer_context_reason"] = reason
        payload["stack_present"] = bool(funcs)
        window["function_behavior"] = payload
    function_list, behavior_list, unmapped = aggregate_global(per_window_funcs, windows)
    if host_op_map is None:
        host_op_map = aggregate_host_ops_from_events(host_ops, windows)
        host_op_source = "trace:enqueue/cpu_op"
    counters = {
        "windows": len(windows),
        "windows_with_behavior": sum(1 for w in windows
                                     if (w.get("function_behavior") or {}).get("stack_present")),
        "windows_with_layer_context": sum(1 for w in windows
                                          if (w.get("function_behavior") or {}).get("layer_context")),
        "functions": len(function_list),
        "unmapped_functions": sum(1 for item in function_list if item["behavior"] == "other"),
        "kernel_ops": len(kernel_rows),
        "layers": num_layers or 0,
        "host_ops": len(host_op_map),
    }
    shape_coverage = (round(sum(1 for row in kernel_rows
                                if any(row["shapes"]) or any(row["output_shapes"])) /
                            len(kernel_rows) * 100, 2) if kernel_rows else 0.0)
    stack_conf = {"python_function": "high", "t5_3_json": "medium", "none": "low"}.get(stack_source, "low")
    layer_conf = layer_confidence if num_layers else "low"
    if not windows:
        confidence = "low"
    elif stack_source == "none":
        confidence = "medium" if layer_conf == "high" else "low"
    else:
        confidence = stack_conf
        if CONF_RANK.get(layer_conf, 0) < CONF_RANK.get(confidence, 0):
            confidence = layer_conf
    if any("不匹配" in item or "失败" in item for item in degradations):
        confidence = "medium" if CONF_RANK.get(confidence, 0) > CONF_RANK["medium"] else confidence
    findings = []
    top_behavior = behavior_list[0] if behavior_list else None
    if not windows:
        findings.append({"severity": "high", "metric": "free_windows", "rule": "no_window",
                         "recommendation": "提供 T5-0 JSON 或含 Overlap Analysis 的 capture",
                         "evidence": window_source or ""})
    if stack_source == "none":
        findings.append({"severity": "medium", "metric": "host_stack", "rule": "no_stack",
                         "recommendation": "未发现 python_function/T5-3 栈；只能提供 op/layer 映射",
                         "evidence": str(trace_path)})
    elif top_behavior:
        findings.append({"severity": "medium" if top_behavior["pct_of_stack"] >= 50 else "low",
                         "metric": "top_function_behavior", "rule": "behavior_dominates",
                         "recommendation": "Free 期间 host 主行为 %s/%s，占栈时间 %.2f%%"
                                           % (top_behavior["behavior"], top_behavior["module"],
                                              top_behavior["pct_of_stack"]),
                         "evidence": "function_map"})
    if not num_layers:
        findings.append({"severity": "medium", "metric": "layer_map", "rule": "layer_unsupported",
                         "recommendation": "无法从算子计数/config 推断层数；layer 置空，只输出 module/op/shape",
                         "evidence": "kernel_details.csv"})
    if unmapped >= 30:
        findings.append({"severity": "low", "metric": "unmapped_functions", "rule": "unmapped_high",
                         "recommendation": "%.2f%% 的函数未命中行为规则，归 other" % unmapped,
                         "evidence": "FUNCTION_RULES"})
    if counters["windows"] and counters["windows_with_layer_context"] * 2 < counters["windows"]:
        findings.append({"severity": "low", "metric": "layer_context", "rule": "context_missing",
                         "recommendation": "%d/%d 个窗口没有 next-op layer 上下文"
                                           % (counters["windows"] - counters["windows_with_layer_context"],
                                              counters["windows"]),
                         "evidence": "kernel_details.csv"})
    if stack_overlap_pct is not None and stack_overlap_pct >= 5:
        findings.append({"severity": "medium", "metric": "self_overlap",
                         "rule": "same_thread_self_overlap",
                         "recommendation": "同线程栈 self 重叠 %.2f%%，函数耗时可能偏高；"
                                           "建议结合原始 trace 复核重叠帧" % stack_overlap_pct,
                         "evidence": "python_function"})
    if shape_coverage < 50 and kernel_rows:
        findings.append({"severity": "low", "metric": "shape_coverage", "rule": "shape_sparse",
                         "recommendation": "仅 %.1f%% 的设备算子有 shape，子模块判定置信度受限"
                                           % shape_coverage, "evidence": "kernel_details.csv"})
    if counters["windows"]:
        summary = ("共 %d 个 Free 窗口；行为覆盖 %d 个，主行为 %s/%s；层数 %s（%s）；"
                   "%d 个窗口有 next-op layer 上下文；unmapped %.2f%%")
        summary %= (counters["windows"], counters["windows_with_behavior"],
                    top_behavior["behavior"] if top_behavior else "none",
                    top_behavior["module"] if top_behavior else "none",
                    num_layers if num_layers else "null", layer_source,
                    counters["windows_with_layer_context"], unmapped)
    else:
        summary = "未得到 Free 窗口：%s" % (degradations[-1] if degradations else "无可用数据")
    return {
        "skill": SKILL_NAME,
        "schema_version": SCHEMA_VERSION,
        "inputs": {"capture": str(output_dir), "trace": str(trace_path),
                   "free_windows_json": str(free_json) if free_json else None,
                   "host_stack_json": str(host_json) if host_json else None,
                   "model_config": str(config_path) if config_path else None,
                   "rank": rank, "num_layers": num_layers},
        "steps": [{"id": s["id"], "start_ns": s["start_ns"], "end_ns": s["end_ns"],
                   "start_us": ns_to_us(s["start_ns"]), "end_us": ns_to_us(s["end_ns"]),
                   "source": s.get("step_source") or step_source} for s in steps],
        "free_windows": windows,
        "function_map": function_list[:max(top * 5, 50)],
        "behaviors": behavior_list,
        "layer_map": layer_rows,
        "host_op_map": host_op_map[:max(top * 3, 30)],
        "findings": findings,
        "summary": summary,
        "data_quality": {
            "sidecars": notes, "messages": messages, "degraded": degradations,
            "confidence": confidence,
            "window_source": window_source, "windows_from": windows_from,
            "step_source": step_source,
            "stack_source": stack_source,
            "stack_present": stack_source != "none",
            "op_source": "kernel_details.csv" if kernel_rows else None,
            "layer_source": layer_source, "num_layers": num_layers,
            "layer_confidence": layer_conf,
            "layer_map_scope": "device_op_sequence; window context = next device op",
            "shape_coverage_pct": shape_coverage,
            "host_op_source": host_op_source,
            "unmapped_pct": unmapped,
            "collapsed_frames": collapsed_frames,
            "self_overlap_pct": stack_overlap_pct,
            "counters": counters,
            "top": top,
        },
    }


def by_step(kernel_rows):
    groups = {}
    for row in kernel_rows:
        if row["step"] is not None:
            groups.setdefault(row["step"], []).append(row)
    for rows in groups.values():
        rows.sort(key=lambda row: row["start_ns"])
    return groups


def render_markdown(env, top=10):
    dq = env["data_quality"]
    lines = ["# Free 窗口函数行为与 layer 映射", "", env["summary"], "", "| 指标 | 值 |", "|---|---|"]
    lines.append("| 窗口来源 | %s（%s） |" % (dq["window_source"], dq["windows_from"]))
    lines.append("| 栈来源 | %s |" % dq["stack_source"])
    lines.append("| layer 来源 | %s（num_layers=%s，%s） |" % (
        dq["layer_source"], dq["num_layers"], dq["layer_confidence"]))
    lines.append("| 置信度 | %s |" % dq["confidence"])
    lines.append("| shape 覆盖 | %.1f%% |" % dq["shape_coverage_pct"])
    lines += ["", "## 函数行为 Top", "", "| behavior | module | self | 占栈时间 | 函数 |", "|---|---|---|---|---|"]
    for item in env["behaviors"][:top]:
        lines.append("| %s | %s | %.3fms | %.2f%% | %s |" % (
            item["behavior"], item["module"], item["self_us"] / 1000.0, item["pct_of_stack"],
            ", ".join(item["functions"][:4])))
    lines += ["", "## 全局函数 Top", "", "| behavior | module | self | 窗口数 | 函数 |", "|---|---|---|---|---|"]
    for item in env["function_map"][:top]:
        lines.append("| %s | %s | %.3fms | %d | %s |" % (
            item["behavior"], item["module"], item["self_us"] / 1000.0,
            item["window_count"], item["name"]))
    ranked = sorted(env["free_windows"],
                    key=lambda w: -((w.get("function_behavior") or {}).get("top_behaviors") or
                                    [{"self_us": 0}])[0].get("self_us", 0))
    lines += ["", "## 窗口 Top %d" % top, "",
              "| id | step | host 主行为 | 下一算子 | layer | 模块 | gap(µs) |",
              "|---|---|---|---|---|---|---|"]
    for window in ranked[:top]:
        body = window.get("function_behavior") or {}
        behavior = (body.get("top_behaviors") or [{}])[0]
        context = body.get("layer_context") or {}
        lines.append("| %s | %s | %s/%s | %s | %s | %s | %s |" % (
            window["id"], window.get("step"), behavior.get("behavior", "none"),
            behavior.get("module", "none"), context.get("op", "-"), context.get("layer", "-"),
            context.get("module", "-"), context.get("gap_us", "-")))
    lines += ["", "## layer 映射（前 %d）" % top, "", "| step | layer | 耗时(ms) | 算子数 | 模块 |",
              "|---|---|---|---|---|"]
    for item in env["layer_map"][:top]:
        modules = ", ".join("%s:%.3fms" % (name, value / 1000.0)
                            for name, value in list(item["modules"].items())[:3])
        lines.append("| %s | %s | %.3f | %d | %s |" % (
            item["step"], item["layer"], item["duration_us"] / 1000.0, item["count"], modules))
    if dq["degraded"]:
        lines += ["", "## 降级", ""] + ["- %s" % item for item in dq["degraded"]]
    return "\n".join(lines) + "\n"


def render_html(env, css, top=50):
    dq = env["data_quality"]
    rows = []
    for window in env["free_windows"][:top]:
        body = window.get("function_behavior") or {}
        behavior = (body.get("top_behaviors") or [{}])[0]
        context = body.get("layer_context") or {}
        rows.append("<tr><td>%s</td><td>%s</td><td>%s/%s</td><td>%s</td><td>%s</td>"
                    "<td>%s</td><td>%s</td></tr>" % (
                        html_mod.escape(window["id"]), window.get("step"),
                        html_mod.escape(str(behavior.get("behavior", "none"))),
                        html_mod.escape(str(behavior.get("module", "none"))),
                        html_mod.escape(str(context.get("op", "-"))),
                        html_mod.escape(str(context.get("layer", "-"))),
                        html_mod.escape(str(context.get("module", "-"))),
                        context.get("gap_us", "-")))
    steps = env["steps"]
    if steps:
        base = min(s["start_us"] for s in steps)
        total = (max(s["end_us"] for s in steps) - base) or 1.0
    elif env["free_windows"]:
        base = min(w["start_us"] for w in env["free_windows"])
        total = (max(w["end_us"] for w in env["free_windows"]) - base) or 1.0
    else:
        base, total = 0.0, 1.0
    colors = {"attention": "#4A78A0", "moe": "#A06A8A", "mlp": "#6A8AB0", "norm": "#8AB06A",
              "kv_cache": "#6AB0A0", "sync": "#8A6AB0", "lock": "#B08A6A", "comm": "#B06A6A",
              "sampling": "#B0A06A", "framework": "#9A9A9A", "dispatch": "#9A9A9A",
              "other": "#9A9A9A"}
    segs = []
    for window in env["free_windows"]:
        body = window.get("function_behavior") or {}
        behavior = (body.get("top_behaviors") or [{}])[0].get("behavior", "other")
        left = (window["start_us"] - base) / total * 100.0
        width = max(0.05, window["duration_us"] / total * 100.0)
        segs.append('<div class="fseg" style="left:%.4f%%;width:%.4f%%;background:%s" '
                    'title="%s %s"></div>' % (
                        left, width, colors.get(behavior, "#9A9A9A"),
                        html_mod.escape(window["id"]), html_mod.escape(behavior)))
    degraded = "".join("<li>%s</li>" % html_mod.escape(item)
                       for item in dq["degraded"]) or "<li>无</li>"
    return """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>Free 窗口函数行为与 layer 映射</title><style>%s</style></head><body>
<div class="page on"><h1>Free 窗口函数行为与 layer 映射</h1>
<div class="sect"><p class="title-line">%s</p>
<p class="sem">窗口：%s（%s）；栈：%s；layer：%s（%s）；置信度：%s</p>
<div class="flame" style="height:26px;position:relative">%s</div>
<p class="sem">颜色=窗口内 host 主导行为。</p></div>
<div class="sect"><h3>窗口（前 %d）</h3><table>
<tr><th>id</th><th>step</th><th>host 行为</th><th>下一算子</th><th>layer</th><th>模块</th><th>gap(µs)</th></tr>
%s</table></div>
<div class="sect"><h3>降级说明</h3><ul>%s</ul></div>
</div></body></html>""" % (
        css, html_mod.escape(env["summary"]), html_mod.escape(str(dq["window_source"])),
        dq["windows_from"], html_mod.escape(str(dq["stack_source"])),
        html_mod.escape(str(dq["layer_source"])), html_mod.escape(str(dq["num_layers"])),
        dq["confidence"], "".join(segs), top, "".join(rows), degraded)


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
def analyse_capture(path, free_windows_json=None, host_stack_json=None, model_config=None,
                    num_layers=None, rank=None, collapse=True, top=10):
    notes, messages, degradations = [], [], []
    output_dir, trace_path = locate_capture(path, rank)
    detected_rank = detect_rank(output_dir)
    if rank is None:
        rank = detected_rank
    elif detected_rank is not None and detected_rank != rank:
        degradations.append("请求 rank=%s，但所选 capture 的 profiler_info 标注 rank=%s"
                            % (rank, detected_rank))
    for name in ("trace_view.json", "analysis.db", "kernel_details.csv",
                 "operator_details.csv", "task_time.csv"):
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
            degradations.append("trace_view.json 解析失败（%s），仅尝试侧车" % exc)
            events = []
    else:
        degradations.append("缺少 trace_view.json，仅尝试侧车")
    steps, step_source = resolve_steps(events, output_dir, degradations)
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
        windows, window_source = derive_windows(events, process_names(events), output_dir,
                                                steps, degradations, messages)
        windows_from = "self_derived"
        if not windows:
            windows = []

    config = {}
    if model_config:
        try:
            config = read_json(model_config)
        except (OSError, ValueError) as exc:
            degradations.append("读取 --model-config 失败（%s）" % exc)
        if not isinstance(config, dict):
            degradations.append("--model-config 不是 JSON 对象，忽略")
            config = {}
        notes.append(Path(model_config).name)
    if num_layers is not None and num_layers <= 0:
        degradations.append("--num-layers 必须为正整数，忽略")
        num_layers = None

    kernel_rows = load_kernel_rows(output_dir, degradations)
    inferred, layer_source, layer_confidence = infer_num_layers(
        kernel_rows, num_layers, config, degradations, messages)
    if num_layers is None and inferred:
        num_layers = inferred
    if num_layers and (config.get("num_hidden_layers") or num_layers):
        check, _, _ = infer_num_layers(kernel_rows, None, {}, [], [])
        if check and check != num_layers:
            degradations.append("config/--num-layers=%s 与算子计数推断=%s 不一致，按显式值"
                                % (num_layers, check))
    assign_layers(kernel_rows, num_layers)
    layer_rows = layer_map(kernel_rows, config, num_layers) if num_layers else []
    if not num_layers:
        messages.append("layer 置空：未推断出层数（可提供 --model-config/--num-layers 或依赖算子计数周期）")

    host_ops = host_op_events(events)
    operator_details = load_operator_details(output_dir)
    host_op_source = "operator_details.csv" if operator_details is not None else "trace:enqueue/cpu_op"
    if operator_details is not None:
        host_op_map = [{"name": item["name"], "behavior": item["behavior"],
                        "module": item["behavior"], "host_self_us": round(item["host_self_us"], 3),
                        "host_total_us": round(item["host_total_us"], 3), "count": item["count"],
                        "evidence": "operator_details.csv"} for item in operator_details]
    else:
        host_op_map = None

    per_funcs = None
    stack_source = "none"
    collapsed_frames = 0
    stack_overlap_pct = None
    if host_stack_json:
        per_funcs = functions_from_host_stack(host_stack_json, windows, output_dir, trace_path,
                                              degradations)
        if per_funcs is not None and any(per_funcs):
            stack_source = "t5_3_json"
            notes.append(Path(host_stack_json).name)
        elif per_funcs is not None:
            messages.append("--host-stack-json 未提供可用函数，改为解析 python_function")
            per_funcs = None
    if per_funcs is None:
        parsed, collapsed_frames, stack_overlap_pct = window_functions(
            events, windows, collapse, degradations)
        if parsed is not None:
            per_funcs = parsed
            stack_source = "python_function"
        else:
            per_funcs = [{} for _ in windows]
            degradations.append("未发现可用的 python_function/T5-3 栈，函数行为置空")

    return build_env(str(path), output_dir, trace_path, free_windows_json, host_stack_json,
                     model_config, steps, step_source, windows, window_source, windows_from,
                     kernel_rows, layer_rows, num_layers, layer_source, layer_confidence,
                     host_ops, host_op_map, host_op_source, per_funcs, stack_source,
                     collapsed_frames, stack_overlap_pct, degradations, messages, notes,
                     rank, top, config)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Free 窗口函数行为与 layer/op/shape 映射")
    parser.add_argument("capture")
    parser.add_argument("--free-windows-json")
    parser.add_argument("--host-stack-json")
    parser.add_argument("--model-config")
    parser.add_argument("--num-layers", type=int, default=None)
    parser.add_argument("--json")
    parser.add_argument("--out-html")
    parser.add_argument("--rank", type=int, default=None)
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument("--no-collapse", action="store_true")
    args = parser.parse_args(argv)
    try:
        env = analyse_capture(args.capture, args.free_windows_json, args.host_stack_json,
                              args.model_config, args.num_layers, args.rank,
                              collapse=not args.no_collapse, top=args.top)
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    try:
        guard_output_paths(args.capture, (args.free_windows_json, args.host_stack_json),
                           (("--json", args.json), ("--out-html", args.out_html)))
        if args.json:
            Path(args.json).write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")
        if args.out_html:
            Path(args.out_html).write_text(render_html(env, load_css(), args.top),
                                           encoding="utf-8")
    except (OSError, ValueError) as exc:
        print("ERROR: 输出路径不可用: %s" % exc, file=sys.stderr)
        return 3
    sys.stdout.write(render_markdown(env, args.top))
    return 0


if __name__ == "__main__":
    sys.exit(main())
