#!/usr/bin/env python3
"""Analyze why vLLM focus threads spend time in kernel space.

The tool filters a perf.data capture down to the requested thread TIDs, walks
each sample's call chain, and attributes kernel leaf functions to:
  - a kernel subsystem / function category,
  - the user-space call path that entered the kernel,
  - an explanation and next action, conditioned on eager/graph mode and phase.

Outputs report.html / report.md / report.json.
"""

import argparse
import collections
import html
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

SCHEMA_VERSION = 1
SKILL = "kptools-vllm-kernel-analysis"

DEFAULT_THREADS = [
    "vllm",
    "vllm_enginecor",
    "vllm_dpcoordin",
    "vllm_worker*",
    "acl_thread",
    "release_thread",
    "rt_recycle*",
]

FRAME_RE = re.compile(r"^\s+(?:0x)?([0-9a-fA-F]+)\s+(.+?)\s+\((.+?)\)\s*$")
FRAME_NODSO_RE = re.compile(r"^\s+(?:0x)?([0-9a-fA-F]+)\s+(.+?)\s*$")
# Leaf-only sample: perf puts ip/sym/dso on the sample header line when there
# is no call chain (perf record without -g, or a truncated stack).
HEADER_LEAF_RE = re.compile(r"^\s*(?:\S+)\s+\d+(?:/\d+)?\s+(?:0x)?([0-9a-fA-F]+)\s+(.+?)\s+\((.+?)\)\s*$")
HEADER_LEAF_NODSO_RE = re.compile(r"^\s*(?:\S+)\s+\d+(?:/\d+)?\s+(?:0x)?([0-9a-fA-F]+)\s+(.+?)\s*$")

USER_DSOS = {"[vdso]", "[vsyscall]", "[uprobes]"}

# Ordered: earlier rules win.  Keep page-zeroing before the generic page-fault
# rule because __pi_clear_page is the leaf we want to name explicitly.
KB_RULES = [
    (r"__pi_clear_page|^clear_page$|^clear_page_(rep|orig|erms)$|^clear_huge_page$|prep_compound_page|post_alloc_hook", "page_zeroing"),
    (r"do_mm_populate|__mm_populate|populate_vma_page_range|__get_user_pages|faultin_page", "mmap_populate"),
    (r"do_page_fault|handle_mm_fault|huge_pmd_anonymous_page", "page_fault"),
    (r"el0_svc|invoke_syscall|do_el0_svc|el0t_64_sync|do_notify_resume|do_syscall_64|entry_SYSCALL_64|do_int80_syscall_32", "syscall_entry"),
    (r"eventfd_", "eventfd_ipc"),
    (r"futex_|do_futex", "futex_lock"),
    (r"finish_task_switch|__schedule|^schedule$|__cond_resched|rcu_all_qs|do_wait_intr_irq|tick_nohz", "scheduler"),
    (r"vfs_read|vfs_write|ksys_read|ksys_write|new_sync_read|new_sync_write|fput|__fget_files|__fget_light|close_fd|get_unused_fd|fd_install", "file_fd"),
    (r"__kmalloc|kmem_cache_alloc|kfree|__slab_alloc|alloc_pages|free_pages", "kernel_alloc"),
    (r"copy_from_user|copy_to_user|__arch_copy", "copy_user"),
    (r"mutex_|rwsem|spin_lock|rt_mutex", "kernel_lock"),
    (r"tcp_|udp_|sock_|skb_|napi_|net_rx|net_tx", "network"),
    (r"irq|softirq|handle_irq|gic_|sysvec|apic_timer", "interrupt"),
    (r"davinci|hisi|devmm|svm|dma_|iommu|smmu", "driver_npu"),
]

CATEGORY_META = {
    "page_zeroing": {
        "label": "匿名大页/页清零",
        "function": "内核为新分配的大页或匿名页做清零（__pi_clear_page / clear_page 等）。",
        "why_high": "每次 mmap + MAP_POPULATE 或首次缺页都会触发清零；若 runtime workspace/内存池每次 alloc/free 而不复用，清零成本会全部记在触发分配的线程上。",
        "actions": "检查 dm_mem_alloc/dm_mem_free、halMemAlloc/halMemFree 是否有缓存复用；确认 MAP_POPULATE 是否必要；图模式稳态 decode 不应持续出现清零，若出现先排查 capture 外的动态 workspace。",
    },
    "mmap_populate": {
        "label": "mmap/MAP_POPULATE 预触页",
        "function": "mmap 后主动 populate 页表并建立物理页（do_mm_populate / __get_user_pages 等）。",
        "why_high": "调用方希望避免运行期缺页，但 MAP_POPULATE 把成本前移到 mmap 系统调用；分配次数多时总成本仍然很高。",
        "actions": "确认是否必须 MAP_POPULATE；检查分配器是否每次新建映射；优先复用已有 buffer/内存池。",
    },
    "page_fault": {
        "label": "缺页/大页映射",
        "function": "首次访问或大页映射建立时的缺页处理。",
        "why_high": "未预触的 buffer 在首次写入时逐页缺页；大量小 buffer 或频繁新建映射会放大。",
        "actions": "复用 buffer、批量分配、减少每步新建张量/工作区；检查是否按算子反复 mmap。",
    },
    "syscall_entry": {
        "label": "系统调用入口",
        "function": "用户态进入内核的系统调用入口/返回路径（el0_svc / invoke_syscall）。",
        "why_high": "系统调用次数多或单次 syscall 重（mmap/read/write/ioctl）；eager 逐算子下发、频繁 IPC 会放大。",
        "actions": "按用户态来源定位具体 syscall；合并小 IO、减少每步 mmap/eventfd/fd 操作；图模式重点看 replay 前后的同步调用。",
    },
    "eventfd_ipc": {
        "label": "eventfd/IPC",
        "function": "eventfd 读写、信号通知、线程/进程间唤醒。",
        "why_high": "runtime/task queue 通过 eventfd 做通知；acl_thread 等线程可能在等待或触发通知，占比高不一定是计算。",
        "actions": "结合线程状态与任务队列看是否空等；检查 async scheduling、task queue 开关、每步 eventfd 创建/销毁。",
    },
    "futex_lock": {
        "label": "futex/锁等待",
        "function": "用户态锁在内核的 futex 等待/唤醒。",
        "why_high": "多线程竞争同一锁，或锁持有者被抢占；可能放大为内核态等待。",
        "actions": "确认锁竞争点（用户态热点中的 pthread_mutex/rwlock）；减少共享状态、缩小临界区。",
    },
    "scheduler": {
        "label": "调度/上下文切换",
        "function": "上下文切换、调度、cond_resched、idle 退出等。",
        "why_high": "线程频繁阻塞/唤醒或被抢占；绑核不当、过提交、频繁短等待都会放大。",
        "actions": "检查线程绑核与 CPU 竞争、是否有忙等/短睡；结合线程迁移与 runqueue 指标。",
    },
    "file_fd": {
        "label": "文件/fd 操作",
        "function": "read/write/fput/fd 查找与关闭等 VFS 路径。",
        "why_high": "每步创建/关闭 fd（eventfd、queue、socket、日志文件）或大量小读写。",
        "actions": "检查 eventfd/queue/socket 是否每步创建销毁；复用 fd；减少日志/小 IO。",
    },
    "kernel_alloc": {
        "label": "内核内存分配",
        "function": "slab/page allocator 的内核内存申请与释放。",
        "why_high": "内核对象（skb、fd、page、buffer）频繁分配；可能由 IO/网络/驱动路径触发。",
        "actions": "定位用户态触发点；复用对象、批量处理、减少每步新建内核对象。",
    },
    "copy_user": {
        "label": "用户/内核拷贝",
        "function": "copy_from_user / copy_to_user 等跨态拷贝。",
        "why_high": "大块或高频数据拷贝；ioctl/read/write 参数传递、驱动交互会放大。",
        "actions": "减少拷贝次数/大小；检查是否有不必要的 ioctl/read/write；考虑零拷贝或批量接口。",
    },
    "kernel_lock": {
        "label": "内核锁",
        "function": "内核 mutex/rwsem/spinlock 竞争。",
        "why_high": "多线程/多进程并发访问同一内核资源；驱动或 VFS 层热点。",
        "actions": "结合并发度与调用栈定位资源；减少并发冲突或串行化范围。",
    },
    "network": {
        "label": "网络协议栈",
        "function": "TCP/UDP/socket/skb 收发路径。",
        "why_high": "网络通信量大或小包多；HCCL/控制面 socket 可能触发。",
        "actions": "区分数据面与同步面；检查 socket 复用、批量发送、网络参数。",
    },
    "interrupt": {
        "label": "中断/软中断",
        "function": "硬中断/软中断处理。",
        "why_high": "网卡/设备中断密集；可能表现为内核态占比高但不属于目标线程主动工作。",
        "actions": "核对中断亲和性与分布；区分目标线程样本与中断上下文样本。",
    },
    "driver_npu": {
        "label": "NPU 驱动/IO",
        "function": "昇腾驱动、DMA、SMMU、设备内存管理等内核路径。",
        "why_high": "设备内存映射、DMA、页表操作频繁；与 runtime/驱动交互模式相关。",
        "actions": "结合 runtime 调用栈确认是否每算子重复映射/拷贝；检查驱动与 CANN 版本。",
    },
    "other": {
        "label": "其他内核函数",
        "function": "未归入已知类别的内核叶子函数。",
        "why_high": "需要结合完整调用栈和内核源码判断；可能是特定驱动/子系统路径。",
        "actions": "查看 top stack 与 dso；补充符号表；必要时用 ftrace/perf probe 下钻。",
    },
}

ORIGIN_RULES = [
    (r"dm_mem_alloc|dm_mem_free|halmemalloc|halmemfree|dm_mem_", "runtime_workspace", "CANN runtime workspace/内存池"),
    (r"__mmap|mmap|munmap|malloc|free|cfree", "libc_alloc", "libc 内存分配/映射"),
    (r"eventfd|sem_post|sem_wait|\bread\b|\bwrite\b", "ipc", "eventfd/IPC 读写"),
    (r"nnopbase|aclnn|aclrtlaunch|launchkernel|acldestroytensor|acldestroytensorlist", "op_launch", "算子下发/tiling/资源释放"),
    (r"pthread_mutex|pthread_rwlock", "lock", "用户态锁"),
    (r"torch_npu|libtorch", "torch_npu", "torch_npu 运行时"),
    (r"hccl", "hccl", "HCCL 通信"),
    (r"socket|send|recv|connect", "network", "socket 网络"),
]


def run(cmd):
    return subprocess.run(cmd, capture_output=True, encoding="utf-8",
                          errors="replace")


def normalize_comm(name):
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def validate_patterns(patterns):
    bad = [p for p in patterns if "*" in p[:-1]]
    return bad


def match_comm(pattern, comm):
    raw = pattern.strip()
    prefix = raw.endswith("*")
    needle = normalize_comm(raw[:-1] if prefix else raw)
    haystack = normalize_comm(comm)
    if not needle:
        return False
    return haystack.startswith(needle) if prefix else haystack == needle


def short_dso(dso):
    if not dso:
        return ""
    name = dso.rstrip("/").split("/")[-1]
    return name


def dso_kind(dso):
    """Classify a perf DSO as kernel/user/unknown.

    perf shows out-of-tree kernel modules as bracketed names such as
    ``[nvidia]``; those are kernel samples even though they are not
    ``[kernel.kallsyms]``.  ``[unknown]``/missing DSO cannot be classified.
    """
    text = (dso or "").strip()
    if not text:
        return "unknown"
    if any(marker in text for marker in
           ("kernel.kallsyms", "guest.kernel.kallsyms", "vmlinux")):
        return "kernel"
    if text.startswith("[") and text.endswith("]"):
        if text in USER_DSOS:
            return "user"
        if text == "[unknown]":
            return "unknown"
        # Any other bracketed DSO is a kernel module.
        return "kernel"
    return "user"


def is_kernel_dso(dso):
    return dso_kind(dso) == "kernel"


def discover(perf_data, pid_filter=None):
    """Stream ``perf script -F comm,pid,tid`` instead of buffering all output.

    perf prints the comm first and the pid/tid pair as one ``<pid>/<tid>``
    token afterwards; the -F order does not change that layout.
    """
    cmd = ["perf", "script", "-i", str(perf_data), "-F", "comm,pid,tid"]
    comm_to_tids = {}
    with tempfile.TemporaryFile("w+t", encoding="utf-8") as errf:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errf,
                                encoding="utf-8", errors="replace")
        assert proc.stdout is not None
        for line in proc.stdout:
            stripped = line.rstrip("\n")
            if not stripped.strip() or stripped.lstrip().startswith("#"):
                continue
            try:
                comm, pidtid = stripped.rsplit(None, 1)
            except ValueError:
                continue
            if "/" not in pidtid:
                continue
            pid_s, tid_s = pidtid.split("/", 1)
            if not pid_s.isdigit() or not tid_s.isdigit():
                continue
            if pid_filter is not None and int(pid_s) != pid_filter:
                continue
            comm_to_tids.setdefault(comm.strip(), set()).add(int(tid_s))
        proc.wait()
        if proc.returncode != 0:
            errf.seek(0)
            return None, errf.read().strip() or "perf script 失败", cmd
    return comm_to_tids, None, cmd


def match_threads(requested, comm_to_tids):
    matched = []
    unmatched = []
    for pattern in requested:
        tids = set()
        comms = []
        for comm, discovered in comm_to_tids.items():
            if match_comm(pattern, comm):
                tids.update(discovered)
                comms.append(comm)
        if tids:
            matched.append({"pattern": pattern, "tids": sorted(tids), "comms": sorted(comms)})
        else:
            unmatched.append(pattern)
    return matched, unmatched


def _stream_script(cmd):
    """Run perf script and return (samples, error).  Output is consumed line by
    line so a multi-million-line capture never has to fit in memory."""
    samples = []
    block = []
    with tempfile.TemporaryFile("w+t", encoding="utf-8") as errf:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errf,
                                encoding="utf-8", errors="replace")
        assert proc.stdout is not None
        for line in proc.stdout:
            if not line.strip():
                if block:
                    samples.append(block)
                    block = []
                continue
            block.append(line.rstrip("\n"))
        if block:
            samples.append(block)
        proc.wait()
        if proc.returncode != 0:
            errf.seek(0)
            return None, errf.read().strip() or "perf script 失败"
    return samples, None


def parse_script_blocks(perf_data, tid):
    # Prefer the dso field: without it we cannot split kernel/user samples.
    candidates = [
        (["perf", "script", "-i", str(perf_data), "--tid", str(tid), "-F", "comm,tid,ip,sym,dso"], False),
        # Older perf without --tid: read all; aggregate_thread filters by header TID.
        (["perf", "script", "-i", str(perf_data), "-F", "comm,tid,ip,sym,dso"], False),
        (["perf", "script", "-i", str(perf_data), "--tid", str(tid), "-F", "comm,tid,ip,sym"], True),
        (["perf", "script", "-i", str(perf_data), "-F", "comm,tid,ip,sym"], True),
    ]
    cmd = candidates[0][0]
    dso_missing = False
    last_err = "perf script 失败"
    for candidate, missing in candidates:
        cmd = candidate
        samples, err = _stream_script(candidate)
        if samples is not None:
            return samples, None, cmd, missing
        last_err = err
    return None, last_err, cmd, dso_missing


def aggregate_thread(samples, tid):
    total = 0
    kernel = 0
    user = 0
    callchains = 0
    unknown_dso = 0
    leaf_only = 0
    kernel_leaves = collections.Counter()
    user_leaves = collections.Counter()
    leaf_origins = collections.Counter()
    leaf_stacks = collections.Counter()
    stack_examples = {}
    frames_per_kernel = collections.Counter()

    for block in samples:
        if not block:
            continue
        header = block[0]
        if header.lstrip().startswith("#"):
            continue
        # perf script -F may put dso/sym after tid; check TID as a token instead of
        # assuming it is the last field (older perf fallback relies on this filter).
        header_tokens = header.split()
        if not any(tok == str(tid) or tok.rsplit("/", 1)[-1] == str(tid)
                   for tok in header_tokens):
            continue
        frames = []
        for line in block[1:]:
            m = FRAME_RE.match(line)
            if m:
                frames.append({"sym": m.group(2).strip(), "dso": m.group(3).strip()})
                continue
            m = FRAME_NODSO_RE.match(line)
            if m:
                frames.append({"sym": m.group(2).strip(), "dso": ""})
        header_leaf = False
        if not frames:
            m = HEADER_LEAF_RE.match(header)
            if m:
                frames = [{"sym": m.group(2).strip(), "dso": m.group(3).strip()}]
                header_leaf = True
            else:
                m = HEADER_LEAF_NODSO_RE.match(header)
                if not m:
                    continue
                frames = [{"sym": m.group(2).strip(), "dso": ""}]
                header_leaf = True
        total += 1
        leaf = frames[0]
        kind = dso_kind(leaf["dso"])
        if kind == "unknown":
            unknown_dso += 1
            continue
        if kind == "user":
            user += 1
            user_leaves[leaf["sym"]] += 1
            continue
        kernel += 1
        if header_leaf:
            leaf_only += 1
        if len(frames) > 1:
            callchains += 1
        kernel_leaves[leaf["sym"]] += 1
        frames_per_kernel[len(frames)] += 1
        if header_leaf:
            leaf_origins[(leaf["sym"], "unknown", "leaf_only", "")] += 1
            display_frames = [leaf]
            stack_key = tuple((f["sym"], short_dso(f["dso"])) for f in display_frames)
            leaf_stacks[(leaf["sym"], stack_key)] += 1
            stack_examples.setdefault(stack_key, display_frames)
            continue

        kernel_frames = []
        user_frames = []
        in_kernel = True
        for frame in frames:
            if in_kernel and is_kernel_dso(frame["dso"]):
                kernel_frames.append(frame)
            else:
                in_kernel = False
                user_frames.append(frame)

        origin = pick_origin(user_frames)
        origin_label, origin_desc = classify_origin(origin)
        origin_sym = origin["sym"] if origin else "kernel_only"
        origin_dso = origin["dso"] if origin else ""
        leaf_origins[(leaf["sym"], origin_label, origin_sym, origin_dso)] += 1

        display_frames = kernel_frames + user_frames[:3]
        stack_key = tuple((f["sym"], short_dso(f["dso"])) for f in display_frames)
        leaf_stacks[(leaf["sym"], stack_key)] += 1
        stack_examples.setdefault(stack_key, display_frames)

    return {
        "total": total,
        "kernel": kernel,
        "user": user,
        "callchains": callchains,
        "unknown_dso": unknown_dso,
        "leaf_only": leaf_only,
        "kernel_leaves": kernel_leaves,
        "user_leaves": user_leaves,
        "leaf_origins": leaf_origins,
        "leaf_stacks": leaf_stacks,
        "stack_examples": stack_examples,
        "frames_per_kernel": frames_per_kernel,
    }


def classify_category(symbol):
    text = symbol or ""
    for pattern, category in KB_RULES:
        if re.search(pattern, text, re.IGNORECASE):
            return category
    return "other"


ORIGIN_PRIORITY = [
    "runtime_workspace",
    "op_launch",
    "hccl",
    "network",
    "ipc",
    "lock",
    "libc_alloc",
    "torch_npu",
]


def pick_origin(user_frames):
    """Prefer the runtime/operator frame over the libc syscall wrapper."""
    if not user_frames:
        return None
    labels = [(frame, classify_origin(frame)[0]) for frame in user_frames[:8]]
    for wanted in ORIGIN_PRIORITY:
        for frame, label in labels:
            if label == wanted:
                return frame
    return user_frames[0]


def classify_origin(frame):
    if not frame:
        return "kernel_only", "无用户态来源（只有内核栈）"
    text = (frame["sym"] + " " + frame["dso"]).lower()
    for pattern, label, description in ORIGIN_RULES:
        if re.search(pattern, text, re.IGNORECASE):
            return label, description
    return "unknown", "未识别的用户态来源"


def top_stacks_for_leaf(agg, leaf, limit=3):
    rows = []
    for (symbol, stack_key), count in agg["leaf_stacks"].items():
        if symbol != leaf:
            continue
        rows.append((count, stack_key))
    rows.sort(key=lambda x: (-x[0], x[1]))
    out = []
    for count, stack_key in rows[:limit]:
        frames = agg["stack_examples"].get(stack_key, [])
        out.append(
            {
                "count": count,
                "pct_of_leaf": round(count / max(1, agg["kernel_leaves"][leaf]) * 100, 2),
                "stack": [
                    f"{'[k]' if is_kernel_dso(f['dso']) else '[u]'} {f['sym']} ({short_dso(f['dso'])})"
                    for f in frames
                ],
            }
        )
    return out


def origins_for_leaf(agg, leaf, limit=5):
    rows = []
    for (symbol, label, origin_sym, origin_dso), count in agg["leaf_origins"].items():
        if symbol != leaf:
            continue
        rows.append((count, label, origin_sym, origin_dso))
    rows.sort(key=lambda x: (-x[0], x[1]))
    out = []
    for count, label, origin_sym, origin_dso in rows[:limit]:
        default_desc = {
            "kernel_only": "无用户态来源（只有内核栈）",
            "unknown": "未识别的用户态来源",
        }.get(label, "未识别")
        out.append(
            {
                "label": label,
                "description": next((d for p, l, d in ORIGIN_RULES if l == label), default_desc),
                "symbol": origin_sym,
                "dso": short_dso(origin_dso),
                "count": count,
                "pct_of_leaf": round(count / max(1, agg["kernel_leaves"][leaf]) * 100, 2),
            }
        )
    return out


def build_thread(comm, tid, agg, context, top_n, kernel_threshold, category_threshold):
    total = agg["total"]
    kernel = agg["kernel"]
    kernel_pct = round(kernel / total * 100, 2) if total else 0.0
    user_pct = round((total - kernel) / total * 100, 2) if total else 0.0
    callchain_ratio = round(agg["callchains"] / kernel * 100, 2) if kernel else 0.0

    categories = collections.Counter()
    for symbol, count in agg["kernel_leaves"].items():
        categories[classify_category(symbol)] += count

    top_kernel = []
    for symbol, count in agg["kernel_leaves"].most_common(top_n):
        category = classify_category(symbol)
        meta = CATEGORY_META[category]
        top_kernel.append(
            {
                "symbol": symbol,
                "count": count,
                "pct_thread": round(count / total * 100, 2) if total else 0.0,
                "pct_kernel": round(count / kernel * 100, 2) if kernel else 0.0,
                "category": category,
                "category_label": meta["label"],
                "function": meta["function"],
                "why_high": meta["why_high"],
                "actions": meta["actions"],
                "origins": origins_for_leaf(agg, symbol),
                "top_stacks": top_stacks_for_leaf(agg, symbol),
            }
        )

    category_rows = []
    for category, count in categories.most_common():
        meta = CATEGORY_META[category]
        category_rows.append(
            {
                "category": category,
                "label": meta["label"],
                "count": count,
                "pct_thread": round(count / total * 100, 2) if total else 0.0,
                "pct_kernel": round(count / kernel * 100, 2) if kernel else 0.0,
                "function": meta["function"],
                "why_high": meta["why_high"],
                "actions": meta["actions"],
            }
        )

    findings = []
    if kernel_pct >= 50:
        findings.append(
            {
                "severity": "high",
                "metric": "kernel_share",
                "rule": f"{comm} 的内核态样本占 {kernel_pct:.1f}% (>= 50%)",
                "recommendation": "优先看下面的内核类别与来源；内核态高通常来自分配/清零、syscall、IPC 或调度等待。",
                "evidence": f"{comm} tid={tid}",
            }
        )
    elif kernel_pct >= kernel_threshold:
        findings.append(
            {
                "severity": "medium",
                "metric": "kernel_share",
                "rule": f"{comm} 的内核态样本占 {kernel_pct:.1f}% (>= {kernel_threshold:.0f}%)",
                "recommendation": "结合类别占比和用户态来源判断是计算、等待还是分配开销。",
                "evidence": f"{comm} tid={tid}",
            }
        )

    for row in category_rows:
        if row["pct_thread"] < category_threshold:
            continue
        severity = "high" if row["pct_thread"] >= 30 else "medium"
        findings.append(
            {
                "severity": severity,
                "metric": f"category:{row['category']}",
                "rule": f"{comm}: {row['label']} 占线程样本 {row['pct_thread']:.1f}%，占内核样本 {row['pct_kernel']:.1f}%",
                "recommendation": f"{row['why_high']} 建议：{row['actions']}",
                "evidence": f"{comm} tid={tid}",
            }
        )

    # Specific attribution for the classic workspace-zeroing pattern.
    page_zero = next((r for r in category_rows if r["category"] == "page_zeroing"), None)
    if page_zero and page_zero["pct_thread"] >= category_threshold:
        origin_labels = collections.Counter()
        for symbol, count in agg["kernel_leaves"].items():
            if classify_category(symbol) != "page_zeroing":
                continue
            for (leaf, label, origin_sym, origin_dso), c in agg["leaf_origins"].items():
                if leaf == symbol:
                    origin_labels[label] += c
        if origin_labels.get("runtime_workspace") or origin_labels.get("libc_alloc"):
            findings.append(
                {
                    "severity": "high",
                    "metric": "page_zeroing_workspace",
                    "rule": f"{comm}: 大页清零占 {page_zero['pct_thread']:.1f}%，用户态来源指向 workspace/mmap 分配",
                    "recommendation": "检查 runtime workspace/内存池是否每算子 alloc/free、是否复用；评估 MAP_POPULATE；图模式稳态 decode 不应持续出现清零。",
                    "evidence": f"{comm} tid={tid}",
                }
            )

    if context["mode"] == "eager" and any(
        r["category"] in {"page_zeroing", "syscall_entry", "mmap_populate", "file_fd"} and r["pct_thread"] >= category_threshold
        for r in category_rows
    ):
        findings.append(
            {
                "severity": "medium",
                "metric": "mode_eager",
                "rule": "eager 模式下出现较高的分配/syscall/清零内核占比",
                "recommendation": "eager 逐算子下发会放大这些开销；先确认 workspace/内存池复用与每步 fd/eventfd 创建，再考虑图模式或批量下发。",
                "evidence": f"{comm} tid={tid}",
            }
        )
    if context["mode"] == "graph" and page_zero and page_zero["pct_thread"] >= category_threshold:
        findings.append(
            {
                "severity": "medium",
                "metric": "mode_graph_zeroing",
                "rule": "图模式稳态仍出现较高的大页清零",
                "recommendation": "检查 capture/replay 路径外的动态分配、临时 workspace、每步新建 buffer；图内应尽量使用预分配内存池。",
                "evidence": f"{comm} tid={tid}",
            }
        )
    if context["mode"] == "graph" and any(
        r["category"] in {"eventfd_ipc", "scheduler", "futex_lock"} and r["pct_thread"] >= category_threshold
        for r in category_rows
    ):
        findings.append(
            {
                "severity": "medium",
                "metric": "mode_graph_sync",
                "rule": "图模式下 IPC/调度类内核占比高",
                "recommendation": "图 replay 的同步/通知可能让线程在内核等待；结合 task queue、async scheduling 与绑核情况判断是空等还是真实开销。",
                "evidence": f"{comm} tid={tid}",
            }
        )

    if kernel and callchain_ratio < 80:
        findings.append(
            {
                "severity": "low",
                "metric": "callchain_missing",
                "rule": f"仅 {callchain_ratio:.1f}% 的内核样本带调用链",
                "recommendation": "来源归因不可靠；请用 perf record -g 重新采集，或补充符号表。",
                "evidence": f"{comm} tid={tid}",
            }
        )

    confidence = "high"
    if not total:
        confidence = "low"
    elif kernel == 0:
        confidence = "low"
    elif callchain_ratio < 80:
        confidence = "medium"

    return {
        "comm": comm,
        "tid": tid,
        "total_samples": total,
        "kernel_samples": kernel,
        "user_samples": total - kernel,
        "kernel_pct": kernel_pct,
        "user_pct": user_pct,
        "callchain_ratio": callchain_ratio,
        "unknown_dso_samples": agg["unknown_dso"],
        "leaf_only_samples": agg["leaf_only"],
        "categories": category_rows,
        "top_kernel": top_kernel,
        "top_user": [{"symbol": s, "count": c} for s, c in agg["user_leaves"].most_common(top_n)],
        "findings": findings,
        "confidence": confidence,
    }


def read_header(perf_data):
    proc = run(["perf", "report", "-i", str(perf_data), "--header-only"])
    if proc.returncode != 0:
        return {}
    text = proc.stdout
    info = {}
    m = re.search(r"^# cmdline\s*:\s*(.+)$", text, re.MULTILINE)
    if m:
        info["cmdline"] = m.group(1).strip()
    event_lines = re.findall(r"^# event\s*:\s*(.+)$", text, re.MULTILINE)
    first_event = event_lines[0] if event_lines else ""
    m = re.search(r"name\s*=\s*([^,]+)", first_event)
    if m:
        info["event"] = m.group(1).strip()
    m = re.search(r"^# sample duration\s*:\s*([0-9.]+)\s*ms", text, re.MULTILINE)
    if m:
        info["sample_duration_ms"] = float(m.group(1))
    info["exclude_kernel"] = bool(
        (info.get("event") or "").endswith(":u") or re.search(r"exclude_kernel\s*=\s*1", first_event)
    )
    return info


def collect_context_text(perf_data, meta_path):
    chunks = []
    sources = []
    explicit = {}
    if meta_path:
        path = Path(meta_path)
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            chunks.append(text)
            sources.append(str(path))
            try:
                obj = json.loads(text)
                if isinstance(obj, dict):
                    if obj.get("mode") in {"eager", "graph", "unknown"}:
                        explicit["mode"] = obj["mode"]
                    if obj.get("phase") in {"prefill", "decode", "mixed", "unknown"}:
                        explicit["phase"] = obj["phase"]
                    for key in ("mode", "phase", "args", "cmdline", "workload"):
                        if key in obj:
                            chunks.append(str(obj[key]))
            except json.JSONDecodeError:
                pass
    for name in ("run.txt", "cmdline", "cmdline.txt", "meta.json", "run_meta.json", "manifest.json"):
        path = perf_data.parent / name
        if path.is_file() and path.stat().st_size <= 256 * 1024:
            try:
                chunks.append(path.read_text(encoding="utf-8", errors="replace"))
                sources.append(str(path))
            except OSError:
                pass
    header = read_header(perf_data)
    if header.get("cmdline"):
        # Do not let the perf output filename (e.g. acl_decode3.perf.data)
        # leak "decode" into phase inference.
        cmdline = re.sub(r"\S*\.perf\.data\S*", "", header["cmdline"])
        chunks.append(cmdline)
    return "\n".join(chunks), sorted(set(sources)), header, explicit


def infer_context(text, mode_arg, phase_arg, explicit=None):
    explicit = explicit or {}
    lower = text.lower()
    mode = "unknown"
    if "--enforce-eager" in lower or "enforce_eager=true" in lower:
        mode = "eager"
    elif "cudagraph" in lower or "cudagraph_mode" in lower or "full_decode_only" in lower:
        mode = "graph"
    elif "--no-enforce-eager" in lower:
        mode = "unknown"
    if explicit.get("mode"):
        mode = explicit["mode"]
    if mode_arg != "auto":
        mode = mode_arg

    phase = "unknown"
    if "prefill" in lower and "decode" in lower:
        phase = "mixed"
    elif "prefill" in lower:
        phase = "prefill"
    elif "decode" in lower or "steady" in lower:
        phase = "decode"
    if explicit.get("phase"):
        phase = explicit["phase"]
    if phase_arg != "auto":
        phase = phase_arg
    return mode, phase


def context_hypotheses(context):
    notes = []
    if context["mode"] == "eager":
        notes.append("eager 模式逐算子下发：syscall、mmap/清零、每个算子的分配/释放通常高于图模式。")
    elif context["mode"] == "graph":
        notes.append("图模式：稳态 decode 应以 replay 为主；若仍有大量 mmap/清零/eventfd，说明开销在 capture 外的动态路径或 replay 同步。")
    else:
        notes.append("未识别 eager/graph：用 --mode eager|graph 明确模式后，结论会更具体。")
    if context["phase"] == "prefill":
        notes.append("prefill 阶段算子更大，kernel 内计算占比通常更高；host 侧分配/下发占比相对低。")
    elif context["phase"] == "decode":
        notes.append("decode 阶段小算子密集，host 下发、IPC、调度与分配占比更敏感。")
    elif context["phase"] == "mixed":
        notes.append("prefill/decode 混合：建议按阶段拆开采集，避免两类开销互相稀释。")
    return notes


def format_comm_tids(comm_to_tids):
    return ", ".join(
        f"{comm}:{tid}"
        for comm in sorted(comm_to_tids or {})
        for tid in sorted(comm_to_tids[comm])
    ) or "(none)"


def build_report(perf_data, thread_patterns, explicit_tids, pid_filter, mode_arg, phase_arg, meta_path,
                 top_n, kernel_threshold, category_threshold):
    degradations = []
    comm_to_tids, err, discover_cmd = discover(perf_data, pid_filter)
    if comm_to_tids is None:
        return None, f"perf script failed: {err}"

    if explicit_tids:
        tid_to_comm = {}
        for comm, tids in comm_to_tids.items():
            for tid in tids:
                tid_to_comm[tid] = comm
        discovered_tids = set(tid_to_comm)
        missing = [tid for tid in explicit_tids if tid not in discovered_tids]
        if missing:
            # discovery 可能不完整；仍尝试 perf script --tid，最终以是否有样本为准。
            degradations.append("--tid 未在 comm/tid 发现列表中出现: " + ",".join(str(t) for t in missing))
        targets = [
            {"comm": tid_to_comm.get(tid, f"tid_{tid}"), "tid": tid, "pattern": "explicit"}
            for tid in explicit_tids
        ]
        unmatched = []
    else:
        matched, unmatched = match_threads(thread_patterns, comm_to_tids)
        targets = []
        for item in matched:
            for tid in item["tids"]:
                comm = next((c for c in item["comms"] if tid in comm_to_tids.get(c, set())), "unknown")
                targets.append({"comm": comm, "tid": tid, "pattern": item["pattern"]})

    if targets:
        deduped = {}
        for target in targets:
            deduped.setdefault(target["tid"], target)
        targets = list(deduped.values())

    if not targets:
        return None, f"没有匹配到目标线程。已发现的 comm:tid: {format_comm_tids(comm_to_tids)}"

    context_text, context_sources, header, explicit = collect_context_text(perf_data, meta_path)
    mode, phase = infer_context(context_text, mode_arg, phase_arg, explicit)
    context = {
        "mode": mode,
        "phase": phase,
        "sources": context_sources,
        "event": header.get("event"),
        "exclude_kernel": header.get("exclude_kernel", False),
        "sample_duration_ms": header.get("sample_duration_ms"),
    }
    if context["exclude_kernel"] or (context["event"] or "").endswith(":u"):
        degradations.append(
            f"perf 事件 {context['event']} 不包含内核样本（exclude_kernel 或 :u），内核占比会偏低/为 0。"
        )

    threads = []
    for target in targets:
        samples, script_err, script_cmd, dso_missing = parse_script_blocks(perf_data, target["tid"])
        if samples is None:
            degradations.append(f"{target['comm']} tid={target['tid']}: perf script 失败: {script_err}")
            continue
        if dso_missing:
            degradations.append(
                f"{target['comm']} tid={target['tid']}: perf 输出缺少 dso 字段，无法可靠区分内核/用户态"
            )
        agg = aggregate_thread(samples, target["tid"])
        thread = build_thread(
            target["comm"], target["tid"], agg, context, top_n, kernel_threshold, category_threshold
        )
        if dso_missing:
            thread["confidence"] = "low"
        thread["script_command"] = " ".join(script_cmd)
        threads.append(thread)
        if thread["callchain_ratio"] < 80 and thread["kernel_samples"]:
            degradations.append(f"{target['comm']} tid={target['tid']}: 调用链不完整，来源归因置信度降低。")
        if thread["unknown_dso_samples"]:
            degradations.append(
                f"{target['comm']} tid={target['tid']}: {thread['unknown_dso_samples']} 个样本 DSO 无法判定内核/用户态，已单列不计入占比。")
        if thread["leaf_only_samples"]:
            degradations.append(
                f"{target['comm']} tid={target['tid']}: {thread['leaf_only_samples']} 个内核样本只有叶子帧，用户态来源不可判定。")

    if explicit_tids:
        zero = [t for t in threads if t["total_samples"] == 0]
        threads = [t for t in threads if t["total_samples"] > 0]
        for t in zero:
            degradations.append(f"{t['comm']} tid={t['tid']}: 没有样本")
        if not threads:
            return None, (
                "--tid 指定的 TID 均不在 perf.data 样本中: "
                + ",".join(str(t) for t in explicit_tids)
                + f"。已发现的 comm:tid: {format_comm_tids(comm_to_tids)}"
            )
    if not threads:
        return None, "目标线程存在，但没有解析到样本"

    threads.sort(key=lambda t: (-t["kernel_pct"], -t["kernel_samples"], t["comm"], t["tid"]))
    all_findings = []
    for thread in threads:
        all_findings.extend(thread["findings"])
    severity_rank = {"high": 0, "medium": 1, "low": 2}
    all_findings.sort(key=lambda f: (severity_rank.get(f["severity"], 9), f["metric"]))

    total_samples = sum(t["total_samples"] for t in threads)
    kernel_samples = sum(t["kernel_samples"] for t in threads)
    kernel_pct = round(kernel_samples / total_samples * 100, 2) if total_samples else 0.0
    if threads:
        top = threads[0]
        top_category = top["categories"][0]["label"] if top["categories"] else "无"
        summary = (
            f"{top['comm']} 内核态 {top['kernel_pct']:.1f}%"
            f"（{top['kernel_samples']}/{top['total_samples']}），"
            f"主要类别 {top_category}；模式={mode} 阶段={phase}"
        )
    else:
        summary = "未解析到线程样本"

    confidence = "high"
    if any(t["confidence"] == "low" for t in threads):
        confidence = "medium"
    if total_samples == 0 or kernel_samples == 0:
        confidence = "low"
    if context["exclude_kernel"]:
        confidence = "low"

    report = {
        "schema_version": SCHEMA_VERSION,
        "skill": SKILL,
        "inputs": {
            "perf_data": str(perf_data),
            "meta": str(meta_path) if meta_path else None,
            "threads": thread_patterns,
            "explicit_tids": explicit_tids,
        },
        "context": context,
        "context_hypotheses": context_hypotheses(context),
        "data_quality": {
            "event": context["event"],
            "exclude_kernel": context["exclude_kernel"],
            "sample_duration_ms": context["sample_duration_ms"],
            "target_threads": [{"comm": t["comm"], "tid": t["tid"]} for t in threads],
            "candidate_comms": {k: sorted(v) for k, v in sorted(comm_to_tids.items())},
            "unmatched_threads": unmatched,
            "degraded": degradations,
            "confidence": confidence,
        },
        "summary": summary,
        "threads": threads,
        "findings": all_findings,
        "totals": {
            "threads": len(threads),
            "samples": total_samples,
            "kernel_samples": kernel_samples,
            "kernel_pct": kernel_pct,
        },
    }
    return report, None


def esc(value):
    return html.escape("" if value is None else str(value))


def md_cell(value):
    text = "" if value is None else str(value)
    for old, new in (("\\", "\\\\"), ("|", "\\|"), ("<", "&lt;"), (">", "&gt;"),
                     ("`", "\\`"), ("\n", " "), ("\r", " ")):
        text = text.replace(old, new)
    return text


def render_markdown(report):
    lines = ["# vLLM 线程内核态分析\n"]
    lines.append(f"- 结论：{report['summary']}")
    lines.append(f"- 模式/阶段：{report['context']['mode']} / {report['context']['phase']}")
    lines.append(f"- 数据质量：{report['data_quality']['confidence']}")
    lines.append(f"- perf.data：`{report['inputs']['perf_data']}`\n")

    lines.append("## 目标线程与内核占比\n")
    lines.append("| comm | tid | samples | kernel% | user% | top kernel | callchain% |")
    lines.append("|---|---|---|---|---|---|---|")
    for t in report["threads"]:
        top = t["top_kernel"][0]["symbol"] if t["top_kernel"] else "-"
        lines.append(
            f"| {md_cell(t['comm'])} | {t['tid']} | {t['total_samples']} | {t['kernel_pct']:.1f} | "
            f"{t['user_pct']:.1f} | {md_cell(top)} | {t['callchain_ratio']:.1f} |"
        )

    lines.append("\n## 主要发现\n")
    if report["findings"]:
        lines.append("| 严重度 | 指标 | 规则 | 建议 | 证据 |")
        lines.append("|---|---|---|---|---|")
        for f in report["findings"]:
            lines.append(
                f"| {md_cell(f['severity'])} | {md_cell(f['metric'])} | {md_cell(f['rule'])} | "
                f"{md_cell(f['recommendation'])} | {md_cell(f['evidence'])} |"
            )
    else:
        lines.append("未发现超过阈值的内核项。")

    for t in report["threads"]:
        lines.append(f"\n## 线程 {t['comm']} (tid={t['tid']})\n")
        lines.append(f"- 样本：{t['total_samples']}；内核 {t['kernel_samples']} ({t['kernel_pct']:.1f}%)；用户 {t['user_samples']} ({t['user_pct']:.1f}%)")
        lines.append(f"- 调用链完整度：{t['callchain_ratio']:.1f}%")
        lines.append("\n### 内核类别\n")
        lines.append("| 类别 | 占线程% | 占内核% | 功能 | 建议 |")
        lines.append("|---|---|---|---|---|")
        for row in t["categories"]:
            lines.append(
                f"| {md_cell(row['label'])} | {row['pct_thread']:.1f} | {row['pct_kernel']:.1f} | "
                f"{md_cell(row['function'])} | {md_cell(row['actions'])} |"
            )
        lines.append("\n### 内核叶子函数 Top\n")
        lines.append("| 函数 | 次数 | 占线程% | 占内核% | 类别 | 用户态来源 | 原因 |")
        lines.append("|---|---|---|---|---|---|---|")
        for row in t["top_kernel"]:
            origins = "; ".join(
                f"{o['label']}:{o['symbol']}({o['dso']})" for o in row["origins"][:2]
            )
            lines.append(
                f"| {md_cell(row['symbol'])} | {row['count']} | {row['pct_thread']:.1f} | "
                f"{row['pct_kernel']:.1f} | {md_cell(row['category_label'])} | {md_cell(origins)} | "
                f"{md_cell(row['why_high'])} |"
            )
        for row in t["top_kernel"][:3]:
            if not row["top_stacks"]:
                continue
            lines.append(f"\n#### {row['symbol']} top stack\n")
            for stack in row["top_stacks"]:
                lines.append(f"- {stack['count']} 次（该函数 {stack['pct_of_leaf']:.1f}%）")
                lines.append("```")
                lines.extend(stack["stack"])
                lines.append("```")

    lines.append("\n## 模式/阶段解读\n")
    for note in report["context_hypotheses"]:
        lines.append(f"- {note}")

    lines.append("\n## 数据质量与降级\n")
    lines.append(f"- 事件：{report['data_quality']['event']}")
    lines.append(f"- 目标线程：{', '.join(t['comm'] + ':' + str(t['tid']) for t in report['threads'])}")
    if report["data_quality"]["unmatched_threads"]:
        lines.append(f"- 未匹配线程模式：{', '.join(report['data_quality']['unmatched_threads'])}")
    for item in report["data_quality"]["degraded"]:
        lines.append(f"- {item}")
    return "\n".join(lines) + "\n"


def render_html(report):
    css_path = Path(__file__).resolve().parent.parent / "assets/report.css"
    try:
        css = css_path.read_text(encoding="utf-8")
    except OSError:
        css = "body{font-family:sans-serif;margin:2em}table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:4px}"

    def table(headers, rows):
        out = ["<table><thead><tr>"]
        out.extend(f"<th>{esc(h)}</th>" for h in headers)
        out.append("</tr></thead><tbody>")
        for row in rows:
            out.append("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in row) + "</tr>")
        out.append("</tbody></table>")
        return "".join(out)

    parts = [
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>",
        "<title>vLLM 线程内核态分析</title>",
        f"<style>{css}</style></head><body>",
        "<h1>vLLM 线程内核态分析</h1>",
        f"<p class='summary'>{esc(report['summary'])}</p>",
        f"<p>模式/阶段：<b>{esc(report['context']['mode'])}</b> / <b>{esc(report['context']['phase'])}</b>；"
        f"数据质量：<b>{esc(report['data_quality']['confidence'])}</b></p>",
    ]
    parts.append("<h2>目标线程与内核占比</h2>")
    parts.append(
        table(
            ["comm", "tid", "samples", "kernel%", "user%", "top kernel", "callchain%"],
            [
                [
                    t["comm"], t["tid"], t["total_samples"], f"{t['kernel_pct']:.1f}",
                    f"{t['user_pct']:.1f}", t["top_kernel"][0]["symbol"] if t["top_kernel"] else "-",
                    f"{t['callchain_ratio']:.1f}",
                ]
                for t in report["threads"]
            ],
        )
    )
    parts.append("<h2>主要发现</h2>")
    if report["findings"]:
        parts.append(
            table(
                ["严重度", "指标", "规则", "建议", "证据"],
                [[f["severity"], f["metric"], f["rule"], f["recommendation"], f["evidence"]] for f in report["findings"]],
            )
        )
    else:
        parts.append("<p>未发现超过阈值的内核项。</p>")

    for t in report["threads"]:
        parts.append(f"<h2>线程 {esc(t['comm'])} (tid={esc(t['tid'])})</h2>")
        parts.append(
            f"<p>样本 {t['total_samples']}；内核 {t['kernel_samples']} ({t['kernel_pct']:.1f}%)；"
            f"用户 {t['user_samples']} ({t['user_pct']:.1f}%)；调用链完整度 {t['callchain_ratio']:.1f}%</p>"
        )
        parts.append("<h3>内核类别</h3>")
        parts.append(
            table(
                ["类别", "占线程%", "占内核%", "功能", "建议"],
                [[r["label"], f"{r['pct_thread']:.1f}", f"{r['pct_kernel']:.1f}", r["function"], r["actions"]] for r in t["categories"]],
            )
        )
        parts.append("<h3>内核叶子函数 Top</h3>")
        parts.append(
            table(
                ["函数", "次数", "占线程%", "占内核%", "类别", "用户态来源", "原因"],
                [
                    [
                        r["symbol"], r["count"], f"{r['pct_thread']:.1f}", f"{r['pct_kernel']:.1f}",
                        r["category_label"],
                        "; ".join(f"{o['label']}:{o['symbol']}({o['dso']})" for o in r["origins"][:2]),
                        r["why_high"],
                    ]
                    for r in t["top_kernel"]
                ],
            )
        )
        for r in t["top_kernel"][:3]:
            if not r["top_stacks"]:
                continue
            parts.append(f"<h4>{esc(r['symbol'])} top stack</h4>")
            for stack in r["top_stacks"]:
                parts.append(f"<p>{stack['count']} 次（该函数 {stack['pct_of_leaf']:.1f}%）</p>")
                parts.append("<pre>" + esc("\n".join(stack["stack"])) + "</pre>")

    parts.append("<h2>模式/阶段解读</h2><ul>")
    parts.extend(f"<li>{esc(n)}</li>" for n in report["context_hypotheses"])
    parts.append("</ul>")
    parts.append("<h2>数据质量与降级</h2><ul>")
    parts.append(f"<li>事件：{esc(report['data_quality']['event'])}</li>")
    for item in report["data_quality"]["degraded"]:
        parts.append(f"<li>{esc(item)}</li>")
    parts.append("</ul></body></html>")
    return "".join(parts)


_CONTEXT_NAMES = ("run.txt", "cmdline", "cmdline.txt", "meta.json", "run_meta.json", "manifest.json")


def _input_files(perf_data, meta_path):
    out = {Path(perf_data).resolve()}
    if meta_path:
        p = Path(meta_path).expanduser()
        if p.is_file():
            out.add(p.resolve())
    base = Path(perf_data).resolve().parent
    for name in _CONTEXT_NAMES:
        p = base / name
        if p.is_file():
            out.add(p.resolve())
    return out


def _file_identity(path):
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_dev, st.st_ino)


def _check_outputs(perf_data, meta_path, out_dir, outs):
    inputs = _input_files(perf_data, meta_path)
    input_ids = {ident for ident in (_file_identity(p) for p in inputs)
                 if ident is not None}
    if out_dir.is_symlink():
        raise ValueError(f"输出目录是符号链接: {out_dir}")
    if out_dir.exists() and not out_dir.is_dir():
        raise ValueError(f"输出目录已存在且不是目录: {out_dir}")
    seen = set()
    resolved = []
    for flag, raw in outs:
        p = Path(raw).expanduser()
        if p.is_symlink():
            raise ValueError(f"{flag} {p} 是符号链接，拒绝写入")
        rp = p.resolve()
        if rp in seen:
            raise ValueError(f"{flag} 与其他输出指向同一文件: {rp}")
        if rp in inputs:
            raise ValueError(f"{flag} {rp} 指向输入文件，拒绝覆盖")
        if rp.exists() and _file_identity(rp) in input_ids:
            raise ValueError(f"{flag} {rp} 与输入文件是同一 inode（硬链接），拒绝覆盖")
        seen.add(rp)
        resolved.append(rp)
    return resolved


def main(argv=None):
    parser = argparse.ArgumentParser(description="Analyze kernel-space hotspots of vLLM focus threads")
    parser.add_argument("perf_data", help="perf.data captured with call stacks (-g)")
    parser.add_argument("-o", "--out-dir", default=None, help="output dir (default: <perf.data dir>/kernel-analysis)")
    parser.add_argument("--threads", default=",".join(DEFAULT_THREADS),
                        help="comma-separated thread name patterns; * is a prefix wildcard")
    parser.add_argument("--tid", default=None, help="explicit comma-separated TIDs")
    parser.add_argument("--pid", type=int, default=None, help="only discover threads from this PID")
    parser.add_argument("--mode", default="auto", choices=["auto", "eager", "graph", "unknown"])
    parser.add_argument("--phase", default="auto", choices=["auto", "prefill", "decode", "mixed", "unknown"])
    parser.add_argument("--meta", default=None, help="optional JSON/text file with mode/phase/args/cmdline")
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument("--kernel-threshold", type=float, default=20.0)
    parser.add_argument("--category-threshold", type=float, default=10.0)
    parser.add_argument("--out-html", default=None)
    parser.add_argument("--out-md", default=None)
    parser.add_argument("--json", default=None)
    args = parser.parse_args(argv)

    perf_data = Path(args.perf_data)
    if not perf_data.is_file():
        print(f"ERROR: perf.data not found: {perf_data}", file=sys.stderr)
        return 2
    if not shutil.which("perf"):
        print("ERROR: perf not installed", file=sys.stderr)
        return 2

    if args.top < 1:
        print("ERROR: --top 必须 >= 1", file=sys.stderr)
        return 2
    if args.kernel_threshold < 0 or args.category_threshold < 0:
        print("ERROR: --kernel-threshold / --category-threshold 必须 >= 0", file=sys.stderr)
        return 2

    out_dir = Path(args.out_dir) if args.out_dir else perf_data.parent / "kernel-analysis"
    out_html = Path(args.out_html) if args.out_html else out_dir / "report.html"
    out_md = Path(args.out_md) if args.out_md else out_dir / "report.md"
    out_json = Path(args.json) if args.json else out_dir / "report.json"
    try:
        out_html, out_md, out_json = _check_outputs(
            perf_data, args.meta, out_dir,
            (("--out-html", out_html), ("--out-md", out_md), ("--json", out_json)),
        )
    except ValueError as exc:
        print(f"ERROR: 输出路径不安全: {exc}", file=sys.stderr)
        return 2

    explicit_tids = None
    if args.tid:
        try:
            explicit_tids = sorted({int(x) for x in args.tid.split(",") if x.strip()})
        except ValueError:
            print("ERROR: --tid must be comma-separated integers", file=sys.stderr)
            return 2

    patterns = [x.strip() for x in args.threads.split(",") if x.strip()]
    bad_patterns = validate_patterns(patterns)
    if bad_patterns:
        print("ERROR: '*' 仅支持作为后缀通配: " + ", ".join(bad_patterns), file=sys.stderr)
        return 2
    report, err = build_report(
        perf_data, patterns, explicit_tids, args.pid, args.mode, args.phase, args.meta,
        args.top, args.kernel_threshold, args.category_threshold,
    )
    if report is None:
        print(f"ERROR: {err}", file=sys.stderr)
        return 3

    out_dir.mkdir(parents=True, exist_ok=True)
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(render_html(report), encoding="utf-8")
    out_md.write_text(render_markdown(report), encoding="utf-8")
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"html: {out_html}")
    print(f"markdown: {out_md}")
    print(f"json: {out_json}")
    print(f"summary: {report['summary']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
