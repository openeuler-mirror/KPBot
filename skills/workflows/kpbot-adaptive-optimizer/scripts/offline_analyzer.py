#!/usr/bin/env python3
"""Offline flamegraph + Top-Down analyzer for kpbot-adaptive-optimizer (S1).

Parses offline telemetry artifacts without live runtime access:
  - Folded stacks (`.folded` / `.stacks`): `funcA;funcB;leaf 1234`
  - Flamegraph SVG (`.svg`): `<title>symbol (1,234 samples, 12.34%)</title>`
  - `perf report --stdio` text: `23.45%  cmd  dso  [.] symbol`
  - Top-Down CSV / key-value text: `Backend_Bound,62.4` or `Backend Bound: 62.4%`

Outputs structured hotspot rankings, Top-Down bottleneck classification,
auto-detected domain/mechanism triggers, and minimal recollection commands.
"""

from __future__ import annotations

import csv
import re
from collections import Counter
from pathlib import Path
from typing import Any

SVG_TITLE_RE = re.compile(r"<title>\s*(.+?)\s*\(([\d,]+)\s+samples?,\s*([\d.]+)%\)\s*</title>", re.I)
SVG_ROOT_NOISE = {
    "all", "total", "unknown", "_start", "main", "__libc_start_main",
    "__libc_start_call_main", "start_thread", "clone", "clone3", "[libc.so.6]",
}
PERF_REPORT_RE = re.compile(r"^\s*([\d.]+)%\s+\S+\s+\S+\s+\[[.kuhH]\]\s+(.+?)\s*$")
TOPDOWN_KV_RE = re.compile(
    r"(frontend[\s_-]*bound|backend[\s_-]*bound|bad[\s_-]*speculation|retiring|"
    r"memory[\s_-]*bound|core[\s_-]*bound|l1[\s_-]*bound|l2[\s_-]*bound|l3[\s_-]*bound|"
    r"dram[\s_-]*bound|ipc)\s*[,:=]\s*([\d.]+)%?",
    re.I,
)

PERF_STAT_IPC_RE = re.compile(r"#\s*([\d.]+)\s+insn per cycle", re.I)
PERF_STAT_LLC_MISS_RE = re.compile(r"LLC-load-misses\s+#\s*([\d.]+)%", re.I)
PERF_STAT_L1D_MISS_RE = re.compile(r"L1-dcache-load-misses\s+#\s*([\d.]+)%", re.I)
PERF_STAT_BRANCH_MISS_RE = re.compile(r"branch-misses\s+#\s*([\d.]+)%", re.I)
PERF_STAT_CS_RE = re.compile(r"([\d,]+)\s+context-switches\s+#\s*([\d.]+)\s*([KMG]?)/sec", re.I)

SYMBOL_DOMAIN_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("protobuf", ("google::protobuf", "protobuf", "tcparser", "mapmergefrom", "codedinputstream")),
    ("rocksdb", ("rocksdb::", "compaction", "sstable", "blockbasedtable")),
    ("dpdk", ("rte_eth_", "rte_ring_", "rte_pktmbuf")),
    ("hashmap", ("unordered_map", "flat_hash_map", "robin_hood", "hashtable", "rehash")),
    ("golang", ("runtime.gcdrain", "runtime.stealwork", "runtime.getempty", "runtime.mallocgc", "runtime.findobject", "runtime.casgstatus", "runtime.lock2")),
    ("memory", ("malloc", "free", "calloc", "realloc", "jemalloc", "tcmalloc", "page_fault", "clear_page", "runtime.gcdrain", "runtime.greyobject")),
    ("simd", ("memcpy", "memmove", "memset", "strlen", "memcmp", "utf8")),
    ("concurrency", ("pthread_mutex", "futex", "spin_lock", "osq_lock", "rwsem", "atomic", "finish_task_switch", "runtime.stealwork", "runtime.lock2", "lfstack")),
    ("vllm", ("vllm", "paged_attention", "torch::", "kv_cache")),
    ("mysql", ("innodb", "mysql", "mysqld", "row_search")),
]


def _normalize_td_key(raw: str) -> str:
    return re.sub(r"[\s-]+", "_", raw.strip().lower())


def parse_flamegraph_svg(path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8", errors="replace")
    rows: list[dict[str, Any]] = []
    for m in SVG_TITLE_RE.finditer(text):
        sym = m.group(1).strip()
        pct = float(m.group(3))
        if sym.lower() in SVG_ROOT_NOISE or pct >= 99.5:
            continue
        samples = int(m.group(2).replace(",", ""))
        rows.append({"symbol": sym, "pct": pct, "samples": samples, "metric": "inclusive", "source": path.name})
    dedup: dict[str, dict[str, Any]] = {}
    for r in rows:
        s = r["symbol"]
        if s not in dedup or r["pct"] > dedup[s]["pct"]:
            dedup[s] = r
    return sorted(dedup.values(), key=lambda x: (-x["pct"], x["symbol"]))


def parse_folded_stacks(path: Path) -> list[dict[str, Any]]:
    leaf_counts: Counter[str] = Counter()
    total = 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.rsplit(None, 1)
        if len(parts) != 2 or not parts[1].isdigit():
            continue
        stack, cnt_s = parts
        cnt = int(cnt_s)
        leaf = stack.split(";")[-1].strip()
        if leaf:
            leaf_counts[leaf] += cnt
            total += cnt
    if total <= 0:
        return []
    return [
        {
            "symbol": sym,
            "pct": round(cnt * 100.0 / total, 2),
            "samples": cnt,
            "metric": "self",
            "source": path.name,
        }
        for sym, cnt in leaf_counts.most_common(30)
    ]


def parse_perf_report_text(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = PERF_REPORT_RE.match(line)
        if m:
            rows.append({"symbol": m.group(2).strip(), "pct": float(m.group(1)), "samples": None, "source": path.name})
    return sorted(rows, key=lambda x: (-x["pct"], x["symbol"]))


def parse_perf_stat_text(path: Path) -> dict[str, float]:
    """Extract hardware PMU counters from `perf stat -d` text output."""
    text = path.read_text(encoding="utf-8", errors="replace")
    out: dict[str, float] = {}
    if m := PERF_STAT_IPC_RE.search(text):
        out["ipc"] = float(m.group(1))
    if m := PERF_STAT_LLC_MISS_RE.search(text):
        out["llc_load_miss_pct"] = float(m.group(1))
    if m := PERF_STAT_L1D_MISS_RE.search(text):
        out["l1d_load_miss_pct"] = float(m.group(1))
    if m := PERF_STAT_BRANCH_MISS_RE.search(text):
        out["branch_miss_pct"] = float(m.group(1))
    if m := PERF_STAT_CS_RE.search(text):
        rate = float(m.group(2))
        unit = m.group(3).upper()
        mult = {"K": 1e3, "M": 1e6, "G": 1e9}.get(unit, 1.0)
        out["context_switches_per_sec"] = round(rate * mult, 1)
    return out


def parse_topdown_metrics(path: Path) -> dict[str, float]:
    metrics: dict[str, float] = {}
    text = path.read_text(encoding="utf-8", errors="replace")

    # 1. Try CSV with header or metric,value pairs
    if path.suffix.lower() == ".csv":
        try:
            reader = list(csv.reader(text.splitlines()))
            if len(reader) >= 2:
                header = [_normalize_td_key(c) for c in reader[0]]
                # Case A: horizontal table (columns are metrics)
                if any(k in header for k in ("backend_bound", "frontend_bound", "retiring", "bad_speculation")):
                    for row in reader[1:]:
                        for col_k, val_s in zip(header, row):
                            try:
                                val = float(val_s.strip().rstrip("%"))
                                metrics[col_k] = val
                            except ValueError:
                                continue
                else:
                    # Case B: vertical key,value rows
                    for row in reader:
                        if len(row) >= 2:
                            k = _normalize_td_key(row[0])
                            if any(
                                kw in k
                                for kw in ("bound", "retiring", "speculation", "ipc")
                            ):
                                try:
                                    metrics[k] = float(row[1].strip().rstrip("%"))
                                except ValueError:
                                    continue
        except Exception:
            pass

    # 2. Regex scan for free-form key: value lines
    for m in TOPDOWN_KV_RE.finditer(text):
        k = _normalize_td_key(m.group(1))
        metrics.setdefault(k, float(m.group(2)))
    return metrics


def classify_topdown_bottleneck(metrics: dict[str, float]) -> dict[str, Any]:
    if not metrics:
        return {
            "primary_bottleneck": "UNKNOWN_NO_TOPDOWN",
            "severity": "unknown",
            "rationale": "未检测到 Top-Down 指标，建议补充 Level-1/Level-2 Top-Down 采集。",
            "recommended_focus": ["采集 perf stat Top-Down Level-1 指标（Frontend/Backend/Bad-Spec/Retiring）"],
        }

    l1_keys = ("backend_bound", "frontend_bound", "bad_speculation", "retiring")
    present_l1 = {k: metrics[k] for k in l1_keys if k in metrics}
    primary = max(present_l1, key=lambda k: present_l1[k]) if present_l1 else "unknown"
    val = present_l1.get(primary, 0.0)

    focus: list[str] = []
    sub = primary
    if primary == "backend_bound":
        mem = metrics.get("memory_bound", 0.0)
        core = metrics.get("core_bound", 0.0)
        if mem >= core and mem > 0:
            sub = "memory_bound"
            focus = [
                "检查 L3/DRAM 访问延迟与跨 NUMA 远端访问（numactl 绑核/本地内存分配）",
                "排查数据结构局部性、缓存行伪共享（False Sharing）与大页（THP/hugetlbfs）配置",
            ]
        elif core > 0:
            sub = "core_bound"
            focus = [
                "检查热点循环向量化（NEON/SVE）、指令吞吐与除法/标量依赖链",
                "检查编译器选项（-mcpu / -O3 / LTO）与寄存器溢出（Spill）",
            ]
        else:
            focus = ["缺少 Level-2 细分，优先补采 Memory Bound vs Core Bound 与 LLC-load-misses"]
    elif primary == "frontend_bound":
        focus = [
            "检查热点函数代码体积、iCache/iTLB miss 与过度内联",
            "评估 PGO/BOLT 代码布局优化与大页代码段映射",
        ]
    elif primary == "bad_speculation":
        focus = [
            "定位高分支误预测热点（branch-misses），尝试 branchless 改写或数据预排序",
            "减少多态虚函数间接跳转与不可预测条件分支",
        ]
    elif primary == "retiring":
        focus = [
            "流水线利用率高，优先从算法复杂度降阶、减少冗余指令与 SIMD 宽向量化切入",
        ]

    return {
        "primary_bottleneck": sub.upper(),
        "level1_dominant": primary,
        "dominant_pct": val,
        "metrics": metrics,
        "recommended_focus": focus,
    }


def analyze_offline_files(paths: list[Path], top_k: int = 10) -> dict[str, Any]:
    """Run unified offline parsing over flamegraphs, folded stacks, perf reports, perf stat, and Top-Down files."""
    hotspots: list[dict[str, Any]] = []
    topdown: dict[str, float] = {}
    perf_stat: dict[str, float] = {}
    parsed_files: list[dict[str, Any]] = []

    for p in paths:
        if not p.is_file():
            parsed_files.append({"path": str(p), "status": "missing"})
            continue
        ext = p.suffix.lower()
        low = p.name.lower()
        kind = "unknown"
        if ext == ".svg":
            hs = parse_flamegraph_svg(p)
            hotspots.extend(hs)
            kind = "flamegraph_svg"
        elif ext in (".folded", ".stacks"):
            hs = parse_folded_stacks(p)
            hotspots.extend(hs)
            kind = "folded_stacks"
        else:
            ps = parse_perf_stat_text(p)
            if ps:
                perf_stat.update(ps)
                kind = "perf_stat"
            td = parse_topdown_metrics(p)
            if td:
                topdown.update(td)
                kind = "topdown" if kind == "unknown" else f"{kind}+topdown"
            hs = parse_perf_report_text(p)
            if hs:
                hotspots.extend(hs)
                kind = "perf_report" if kind == "unknown" else f"{kind}+perf_report"
            if kind == "unknown" and ("flame" in low or "stack" in low):
                hs2 = parse_folded_stacks(p)
                if hs2:
                    hotspots.extend(hs2)
                    kind = "folded_stacks"
        parsed_files.append({"path": str(p), "kind": kind, "status": "parsed"})

    # Prefer exact self/exclusive folded stack metrics over SVG inclusive frames when both exist
    has_self = any(h.get("metric") == "self" for h in hotspots)
    pool = [h for h in hotspots if h.get("metric") == "self"] if has_self else hotspots
    best: dict[str, dict[str, Any]] = {}
    for h in pool:
        s = h["symbol"]
        if s not in best or h["pct"] > best[s]["pct"]:
            best[s] = h
    top_hotspots = sorted(best.values(), key=lambda x: (-x["pct"], x["symbol"]))[:top_k]

    # Detect domain triggers from hot symbols and perf stat signals
    detected_domains: list[str] = []
    for h in top_hotspots:
        low_sym = h["symbol"].lower()
        for domain, hints in SYMBOL_DOMAIN_RULES:
            if any(tok in low_sym for tok in hints) and domain not in detected_domains:
                detected_domains.append(domain)
    if perf_stat.get("llc_load_miss_pct", 0.0) >= 30.0 and "memory" not in detected_domains:
        detected_domains.append("memory")
    if perf_stat.get("context_switches_per_sec", 0.0) >= 5000.0 and "concurrency" not in detected_domains:
        detected_domains.append("concurrency")

    td_diag = classify_topdown_bottleneck(topdown)

    # Minimal recollection commands to disambiguate offline hypotheses
    minimal_recollect: list[str] = []
    if not topdown or ("backend_bound" in topdown and "memory_bound" not in topdown):
        if not perf_stat:
            minimal_recollect.append("perf stat -d -d -p <PID> -- sleep 15   # 补齐 LLC/dTLB/branch-misses 细分")
        else:
            minimal_recollect.append("kperf/devkit topdown -p <PID> -d 15   # 补齐 Level-1/Level-2 Top-Down 分解")
    if td_diag["primary_bottleneck"] in ("MEMORY_BOUND", "BACKEND_BOUND") or perf_stat.get("llc_load_miss_pct", 0.0) >= 30.0:
        minimal_recollect.append("numastat -p <PID> && perf c2c record -p <PID> -- sleep 10   # 核实跨 NUMA 访问与伪共享")
    if perf_stat.get("context_switches_per_sec", 0.0) >= 5000.0:
        minimal_recollect.append("pidstat -wt -p <PID> 1 5   # 区分自愿(cswch/s)与非自愿(nvcswch/s)上下文切换及热点线程")
    if not top_hotspots:
        minimal_recollect.append("perf record -F 99 -g -p <PID> -- sleep 30 && perf report --stdio --no-children | head -n 40")

    return {
        "schema_version": "1.0",
        "confidence": "L3_INFERRED",
        "parsed_files": parsed_files,
        "top_hotspots": top_hotspots,
        "perf_stat_metrics": perf_stat,
        "topdown_diagnosis": td_diag,
        "detected_domain_triggers": detected_domains,
        "minimal_recollect_cmds": minimal_recollect,
    }
