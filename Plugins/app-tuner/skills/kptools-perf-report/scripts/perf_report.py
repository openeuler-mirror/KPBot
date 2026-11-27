#!/usr/bin/env python3
"""Generate a performance profile report from a kptools-perf-collect run dir.

The report generator is self-contained: it reads the collected manifest and
raw artifacts, then writes HTML + Markdown + a machine-readable JSON summary.
It never imports another skill's code; the only contract is the manifest shape.
"""

import argparse
import html
import json
from pathlib import Path
import re
import sys

SCHEMA_VERSION = 1
SKILL = "kptools-perf-report"

TOP_LEVEL_METRICS = {
    "Bad Speculation": "bad_speculation",
    "Frontend Bound": "frontend_bound",
    "Retiring": "retiring",
    "Backend Bound": "backend_bound",
}
SUB_METRICS = {
    "Core Bound": "core_bound",
    "Memory Bound": "memory_bound",
    "Resource Bound": "resource_bound",
    "L1 Bound": "l1_bound",
    "L2 Bound": "l2_bound",
    "L3 Bound": "l3_bound",
    "Mem Bound": "mem_bound",
    "Store Bound": "store_bound",
    "L1I Cache Miss": "l1i_cache_miss",
    "L1I TLB Miss": "l1i_tlb_miss",
    "Branch Mispredicts": "branch_mispredicts",
    "Machine Clears": "machine_clears",
    "Fetch Latency Bound": "fetch_latency_bound",
    "Fetch Bandwidth Bound": "fetch_bandwidth_bound",
    "Exe Ports Util": "exe_ports_util",
    "Forward hazard": "forward_hazard",
    "DTLB": "dtlb",
    "Pipeline": "pipeline",
}

THRESHOLDS = {
    "backend_bound": (60.0, "high"),
    "memory_bound": (30.0, "high"),
    "core_bound": (30.0, "high"),
    "frontend_bound": (15.0, "medium"),
    "bad_speculation": (5.0, "medium"),
    "l1_bound": (20.0, "medium"),
    "l3_bound": (10.0, "medium"),
    "mem_bound": (5.0, "medium"),
    "retiring_low": (20.0, "medium"),
}

SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2, "info": 3}


class FileTooLarge(Exception):
    pass


MAX_TEXT_BYTES = 8 * 1024 * 1024


def read_text(path):
    # Read at most the limit + 1 byte so oversized files never get fully
    # buffered before the guard triggers.
    try:
        with path.open("rb") as fh:
            data = fh.read(MAX_TEXT_BYTES + 1)
    except OSError:
        return None
    if len(data) > MAX_TEXT_BYTES:
        raise FileTooLarge(f"文件超过 8MB，拒绝整体读取: {path}")
    for encoding in ("utf-8", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return None


SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")

# A.2 manifest item key -> 采集目录名（CLI item 名）
CANONICAL_DIRS = {
    "hotspot": "perf_hotspot",
    "threads": "ps_threads",
    "npu_smi": "npu_util",
    "nmon": "cpu_util",
}


def load_manifest(run_dir):
    path = run_dir / "manifest.json"
    if not path.is_file():
        return None, path
    if not _within(run_dir, path):
        return None, path
    try:
        text = read_text(path)
        data = json.loads(text) if text is not None else None
    except (OSError, json.JSONDecodeError, FileTooLarge):
        return None, path
    return (data, path) if isinstance(data, dict) else (None, path)


def item_map(manifest):
    if not isinstance(manifest, dict):
        return {}
    items = manifest.get("items")
    return items if isinstance(items, dict) else {}


def resolve_item(items, names):
    for name in names:
        if name in items:
            return name, items[name]
    for name in names:
        for key, value in items.items():
            if key.lower() == name.lower():
                return key, value
    return None, None


def _within(base, candidate):
    try:
        candidate.resolve().relative_to(base.resolve())
        return True
    except (OSError, ValueError):
        return False


def _safe_rel(rel):
    if not isinstance(rel, str) or not rel:
        return None
    path = Path(rel)
    if path.is_absolute() or ".." in path.parts:
        return None
    return path


def item_files(run_dir, name, item):
    files = []
    base = run_dir.resolve()
    dirs = []
    if isinstance(name, str) and SAFE_NAME.fullmatch(name):
        dirs.append(name)
        alias = CANONICAL_DIRS.get(name)
        if alias and alias not in dirs:
            dirs.append(alias)

    item_status = item.get("status") if isinstance(item, dict) else None
    raw = item.get("files") if isinstance(item, dict) else None
    if isinstance(raw, list):
        for rel in raw:
            path = _safe_rel(rel)
            if path is None:
                continue
            candidates = [base / path]
            candidates.extend(base / directory / path for directory in dirs)
            for candidate in candidates:
                if _within(base, candidate) and candidate.is_file():
                    files.append(candidate)
                    break

    if not files and item_status not in {"skipped", "failed"}:
        for directory in dirs:
            candidate_dir = base / directory
            if candidate_dir.is_dir() and _within(base, candidate_dir):
                files = sorted(
                    p for p in candidate_dir.rglob("*")
                    if p.is_file() and _within(base, p)
                )
                break
    return files


def find_named(files, names):
    for name in names:
        for path in files:
            if path.name == name:
                return path
    for name in names:
        for path in files:
            if name in path.name:
                return path
    return None


def evidence(path, line=None):
    text = str(path)
    if line:
        text += f":{line}"
    return text


def add_finding(findings, severity, category, metric, value, rule, recommendation, source):
    findings.append(
        {
            "severity": severity,
            "category": category,
            "metric": metric,
            "value": value,
            "rule": rule,
            "recommendation": recommendation,
            "evidence": source,
        }
    )


def parse_topdown(run_dir, items):
    name, item = resolve_item(items, ["topdown"])
    files = item_files(run_dir, name or "topdown", item)
    metrics = {}
    extras = {}
    source = {}
    files_read = []
    for path in files:
        text = read_text(path)
        if not text:
            continue
        files_read.append(path)
        for lineno, line in enumerate(text.splitlines(), 1):
            clean = re.sub(r"^[\s├└│─┬┼]+", "", line).strip()
            if not clean:
                continue
            if clean.startswith("IPC") or clean.startswith("Cycles") or clean.startswith("Instructions"):
                m = re.match(r"^(IPC|Cycles|Instructions)\s+([0-9,]+(?:\.[0-9]+)?)$", clean)
                if m:
                    key = m.group(1).lower()
                    value = float(m.group(2).replace(",", ""))
                    extras[key] = value
                    source[key] = evidence(path, lineno)
                continue
            m = re.match(r"^(.+?)\s+([0-9]+(?:\.[0-9]+)?)$", clean)
            if not m:
                continue
            label, raw_value = m.group(1).strip(), float(m.group(2))
            key = TOP_LEVEL_METRICS.get(label) or SUB_METRICS.get(label)
            if not key:
                continue
            metrics[key] = raw_value
            source[key] = evidence(path, lineno)
    if not metrics and not extras:
        return {
            "status": "unparsed" if files else "missing",
            "files": [str(p) for p in files],
            "metrics": {},
            "source": {},
            "findings": [],
            "primary": None,
        }

    findings = []
    def check(metric, severity=None):
        if metric not in metrics or metric not in THRESHOLDS:
            return
        threshold, default_sev = THRESHOLDS[metric]
        value = metrics[metric]
        if value <= threshold:
            return
        sev = severity or default_sev
        label = metric
        rule = f"{label}={value:.2f}% > {threshold:.0f}%"
        recommendation = RECOMMENDATIONS.get(metric, "结合热点与线程分布继续下钻")
        add_finding(findings, sev, "topdown", label, value, rule, recommendation, source.get(metric, ""))

    for metric in ("backend_bound", "memory_bound", "core_bound", "frontend_bound",
                   "bad_speculation", "l1_bound", "l3_bound", "mem_bound"):
        check(metric)
    if "retiring" in metrics and metrics["retiring"] < THRESHOLDS["retiring_low"][0]:
        add_finding(
            findings,
            "medium",
            "topdown",
            "retiring",
            metrics["retiring"],
            f"retiring={metrics['retiring']:.2f}% < {THRESHOLDS['retiring_low'][0]:.0f}%",
            "有效退休比例低：先排查停顿来源，再考虑算法/数据布局优化",
            source.get("retiring", ""),
        )

    findings.sort(key=lambda f: (SEVERITY_RANK.get(f["severity"], 9), -abs(f["value"] or 0)))

    # 主结论按 references/topdown-interpretation.md 的优先级选择：
    # Backend 与 Memory/Core 同时命中时优先更具体的子类，其余按表顺序。
    by_metric = {f["metric"]: f for f in findings}
    primary = None
    if "backend_bound" in by_metric and ("memory_bound" in by_metric or "core_bound" in by_metric):
        for metric in ("memory_bound", "core_bound"):
            if metric in by_metric:
                primary = by_metric[metric]
                break
    if primary is None:
        for metric in ("backend_bound", "memory_bound", "core_bound", "frontend_bound",
                       "bad_speculation", "retiring", "l1_bound", "l3_bound", "mem_bound"):
            if metric in by_metric:
                primary = by_metric[metric]
                break
    if primary is None and metrics.get("backend_bound", 0) > 0:
        primary = {
            "severity": "info",
            "category": "topdown",
            "metric": "backend_bound",
            "value": metrics["backend_bound"],
            "rule": "未超过阈值",
            "recommendation": "topdown 各主要分支未超过阈值，结合热点/线程分布判断",
            "evidence": source.get("backend_bound", ""),
        }
    return {
        "status": "ok",
        "files": [str(p) for p in files_read],
        "metrics": {**metrics, **extras},
        "source": source,
        "findings": findings,
        "primary": primary,
    }


RECOMMENDATIONS = {
    "backend_bound": "Backend 受限：区分 Memory Bound 与 Core Bound，再针对性优化访存或执行端口",
    "memory_bound": "访存停顿：改善缓存局部性、减少随机访问、考虑预取或数据布局调整",
    "core_bound": "执行单元饱和：减少指令依赖、提升 ILP、评估向量化/算法简化",
    "frontend_bound": "前端受限：缩减代码体积、冷热分离、关注 L1I 命中",
    "bad_speculation": "分支预测失败：使用分支友好写法，减少不可预测分支",
    "l1_bound": "L1 压力：减少数据足迹，改善访问模式",
    "l3_bound": "L3 压力：关注跨核/跨 NUMA 访问与共享数据",
    "mem_bound": "内存带宽/延迟：减少内存流量，检查 NUMA 亲和",
}


def parse_hotspot(run_dir, items, top_n):
    name, item = resolve_item(items, ["perf_hotspot", "hotspot"])
    files = item_files(run_dir, name or "perf_hotspot", item)
    self_file = find_named(files, ["hotspot_nostack.txt"])
    total_file = find_named(files, ["hotspot_report.txt"]) or self_file
    if not self_file and not total_file:
        return {"status": "missing" if not files else "unparsed", "files": [str(p) for p in files],
                "self": [], "total": [], "top": [], "sum_top_pct": 0.0}

    def parse(path):
        if not path:
            return []
        text = read_text(path)
        if not text:
            return []
        entries = []
        for lineno, line in enumerate(text.splitlines(), 1):
            m = re.match(r"^\s*([0-9]+(?:\.[0-9]+)?)%\s+(.+?)\s*$", line)
            if not m:
                continue
            pct = float(m.group(1))
            rest = m.group(2).strip()
            parts = re.split(r"\s{2,}", rest)
            if len(parts) >= 3:
                command, dso, symbol = parts[0], parts[1], parts[-1]
            elif len(parts) == 2:
                command, dso, symbol = "", parts[0], parts[1]
            else:
                command, dso, symbol = "", "", parts[0]
            symbol = re.sub(r"^\[[.k]\]\s*", "", symbol)
            entries.append(
                {"pct": pct, "command": command, "dso": dso, "symbol": symbol,
                 "evidence": evidence(path, lineno)}
            )
        entries.sort(key=lambda e: (-e["pct"], e["symbol"]))
        return entries

    total_entries = parse(total_file)
    if not self_file:
        # hotspot_report.txt 是带调用栈视图，不是 self 口径；不能冒充 self 排名。
        return {
            "status": "unparsed",
            "files": [str(p) for p in files],
            "self_basis": "missing-nostack",
            "self": [],
            "total": total_entries[:top_n],
            "top": [],
            "sum_top_pct": 0.0,
            "error": "缺少 hotspot_nostack.txt，无法得到 self 口径热点",
        }
    self_entries = parse(self_file)
    top = self_entries[:top_n]
    return {
        "status": "ok" if self_entries else "unparsed",
        "files": [str(p) for p in files],
        "self_basis": "nostack",
        "self": self_entries[:top_n],
        "total": total_entries[:top_n],
        "top": top,
        "sum_top_pct": round(sum(e["pct"] for e in top), 2),
    }


def parse_threads(run_dir, items, top_n=10):
    name, item = resolve_item(items, ["ps_threads", "threads"])
    files = item_files(run_dir, name or "ps_threads", item)
    path = find_named(files, ["threads.txt"])
    if not path:
        return {"status": "missing" if not files else "unparsed", "files": [str(p) for p in files],
                "threads": [], "top": [], "anomalies": []}
    text = read_text(path)
    if not text:
        return {"status": "unparsed", "files": [str(path)], "threads": [], "top": [], "anomalies": []}

    header = None
    col = {}
    rows = []
    skipped_rows = 0
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped:
            continue
        if "PID" in stripped and "TID" in stripped and ("%CPU" in stripped or "CPU" in stripped):
            header = stripped.split()
            col = {name: idx for idx, name in enumerate(header)}
            continue
        if not header or not re.match(r"^\s*\d", line):
            continue
        # COMMAND (last column) may contain spaces; keep it in one field.
        parts = stripped.split(None, len(header) - 1)
        if len(parts) != len(header):
            skipped_rows += 1
            continue
        try:
            row = {
                "pid": parts[col.get("PID", 0)],
                "tid": parts[col.get("TID", 1)],
                "cpu": float(parts[col["%CPU"]]) if "%CPU" in col else 0.0,
                "mem": float(parts[col["%MEM"]]) if "%MEM" in col else 0.0,
                "time": parts[col["TIME"]] if "TIME" in col else "",
                "stat": parts[col["STAT"]] if "STAT" in col else "",
                "comm": parts[col["COMMAND"]] if "COMMAND" in col else "",
                "evidence": evidence(path, lineno),
            }
        except (ValueError, IndexError):
            continue
        rows.append(row)

    rows.sort(key=lambda r: (-r["cpu"], r["tid"]))
    anomalies = []
    for row in rows:
        if row["cpu"] >= 50.0:
            anomalies.append(
                {
                    "severity": "high",
                    "metric": "thread_cpu",
                    "rule": f"tid={row['tid']} %CPU={row['cpu']:.1f} >= 50",
                    "thread": row,
                    "recommendation": "热点线程：结合 perf/py-spy 热点函数继续定位",
                    "evidence": row["evidence"],
                }
            )
        if row["stat"].startswith("D"):
            anomalies.append(
                {
                    "severity": "medium",
                    "metric": "thread_state_d",
                    "rule": f"tid={row['tid']} STAT={row['stat']}（不可中断等待）",
                    "thread": row,
                    "recommendation": "检查 IO/NUMA/锁等待，结合磁盘与网络指标确认",
                    "evidence": row["evidence"],
                }
            )
    return {
        "status": "ok" if rows else "unparsed",
        "files": [str(path)],
        "threads": rows,
        "top": rows[:top_n],
        "thread_count": len(rows),
        "sum_cpu": round(sum(r["cpu"] for r in rows), 2),
        "skipped_rows": skipped_rows,
        "anomalies": anomalies,
    }


def parse_affinity(run_dir, items):
    name, item = resolve_item(items, ["thread_affinity", "affinity"])
    files = item_files(run_dir, name or "thread_affinity", item)
    samples = find_named(files, ["samples.jsonl"])
    if not samples:
        return {"status": "missing" if not files else "unparsed", "files": [str(p) for p in files],
                "ticks": 0, "threads": [], "anomalies": []}
    text = read_text(samples)
    if not text:
        return {"status": "unparsed", "files": [str(samples)], "ticks": 0, "threads": [], "anomalies": []}

    state = {}
    ticks = 0
    for lineno, line in enumerate(text.splitlines(), 1):
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(record, dict):
            continue
        threads = record.get("threads")
        if not isinstance(threads, list):
            continue
        ticks += 1
        for thread in threads:
            if not isinstance(thread, dict) or thread.get("tid") is None:
                continue
            tid = str(thread.get("tid"))
            info = state.setdefault(
                tid,
                {"tid": tid, "comm": thread.get("comm", ""), "psr": [], "allowed": [], "first_line": lineno},
            )
            if thread.get("comm"):
                info["comm"] = thread["comm"]
            if isinstance(thread.get("psr"), (int, str)):
                info["psr"].append(thread["psr"])
            if isinstance(thread.get("allowed"), str):
                info["allowed"].append(thread["allowed"])

    rows = []
    anomalies = []
    for info in state.values():
        psr = info["psr"]
        allowed = info["allowed"]
        migrations = sum(1 for a, b in zip(psr, psr[1:]) if a != b)
        allowed_changes = sum(1 for a, b in zip(allowed, allowed[1:]) if a != b)
        source = evidence(samples, info["first_line"])
        row = {
            "tid": info["tid"],
            "comm": info["comm"],
            "samples": len(psr),
            "migrations": migrations,
            "allowed_changes": allowed_changes,
            "distinct_cpus": len(set(psr)),
            "evidence": source,
        }
        rows.append(row)
        if migrations >= max(3, ticks // 2):
            anomalies.append(
                {
                    "severity": "medium",
                    "metric": "thread_migration",
                    "rule": f"tid={row['tid']} migrations={migrations} ticks={ticks}",
                    "thread": row,
                    "recommendation": "线程迁移频繁：检查绑核、NUMA 亲和与调度竞争",
                    "evidence": source,
                }
            )
        if allowed_changes:
            anomalies.append(
                {
                    "severity": "low",
                    "metric": "affinity_mask_change",
                    "rule": f"tid={row['tid']} allowed mask changed {allowed_changes} times",
                    "thread": row,
                    "recommendation": "确认运行期是否有外部任务修改亲和性",
                    "evidence": source,
                }
            )
    rows.sort(key=lambda r: (-r["migrations"], r["tid"]))
    return {
        "status": "ok" if state else "unparsed",
        "files": [str(samples)],
        "ticks": ticks,
        "threads": rows[:20],
        "anomalies": anomalies,
    }


def parse_nmon(run_dir, items):
    name, item = resolve_item(items, ["cpu_util", "nmon"])
    files = item_files(run_dir, name or "cpu_util", item)
    path = find_named(files, ["nmon.json"])
    text = None
    source_path = path
    if path:
        raw = read_text(path)
        if raw:
            try:
                envelope = json.loads(raw)
                text = envelope.get("data") if isinstance(envelope, dict) else None
                if not isinstance(text, str):
                    text = None
            except json.JSONDecodeError:
                text = raw
    if text is None:
        nmon_file = find_named(files, [".nmon"])
        if nmon_file:
            text = read_text(nmon_file)
            source_path = nmon_file
    if not text:
        return {"status": "missing" if not files else "unparsed", "files": [str(p) for p in files],
                "cpu": {}, "anomalies": []}

    header = None
    rows = []
    for lineno, line in enumerate(text.splitlines(), 1):
        parts = line.split(",")
        if parts[0] != "CPU_ALL":
            continue
        if header is None and any("%" in p for p in parts):
            header = parts
            continue
        if header and len(parts) >= len(header):
            rows.append((lineno, parts))
    if not rows:
        return {"status": "unparsed", "files": [str(source_path)], "cpu": {}, "anomalies": []}

    def idx(token):
        for i, name in enumerate(header):
            if token in name:
                return i
        return None

    user_i, sys_i, wait_i, idle_i = idx("User%"), idx("Sys%"), idx("Wait%"), idx("Idle%")
    values = {"user": [], "sys": [], "wait": [], "idle": []}
    for _, parts in rows:
        for key, index in (("user", user_i), ("sys", sys_i), ("wait", wait_i), ("idle", idle_i)):
            if index is not None:
                try:
                    values[key].append(float(parts[index]))
                except (ValueError, IndexError):
                    pass
    cpu = {}
    for key, items_list in values.items():
        if items_list:
            cpu[key] = round(sum(items_list) / len(items_list), 2)
    anomalies = []
    if cpu.get("wait", 0) > 10:
        anomalies.append(
            {
                "severity": "medium",
                "metric": "cpu_wait",
                "rule": f"cpu_wait={cpu['wait']:.2f}% > 10%",
                "recommendation": "CPU wait 偏高：排查磁盘/网络 IO 与阻塞型系统调用",
                "evidence": evidence(source_path, rows[0][0]),
            }
        )
    if cpu.get("idle", 100) < 20:
        anomalies.append(
            {
                "severity": "medium",
                "metric": "cpu_idle",
                "rule": f"cpu_idle={cpu['idle']:.2f}% < 20%",
                "recommendation": "CPU 空闲低：结合线程分布与热点确认是否算力饱和",
                "evidence": evidence(source_path, rows[0][0]),
            }
        )
    if cpu.get("sys", 0) > 30:
        anomalies.append(
            {
                "severity": "low",
                "metric": "cpu_sys",
                "rule": f"cpu_sys={cpu['sys']:.2f}% > 30%",
                "recommendation": "系统态占比高：检查 syscall、锁竞争、驱动/中断开销",
                "evidence": evidence(source_path, rows[0][0]),
            }
        )
    return {"status": "ok", "files": [str(source_path)], "cpu": cpu, "anomalies": anomalies}


def parse_npu(run_dir, items):
    name, item = resolve_item(items, ["npu_util", "npu_smi"])
    files = item_files(run_dir, name or "npu_util", item)
    path = find_named(files, ["npu_smi.txt"])
    if not path:
        return {"status": "missing" if not files else "unparsed", "files": [str(p) for p in files],
                "lines": [], "utilization": []}
    text = read_text(path) or ""
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    util = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        if re.search(r"(AICore|Aivector|HBM|NPU)", line, re.IGNORECASE) and re.search(r"\d", line):
            util.append({"line": line.strip(), "evidence": evidence(path, lineno)})
    return {"status": "ok" if util else "unparsed", "files": [str(path)],
            "lines": lines[:40], "utilization": util[:20]}


IO_NET_MAX_LINES = 40


def _parse_io_net_section(run_dir, items, names, filename):
    name, item = resolve_item(items, names)
    files = item_files(run_dir, name or names[0], item)
    path = find_named(files, [filename])
    if not path:
        return {"status": "missing" if not files else "unparsed",
                "files": [str(p) for p in files], "text": ""}
    text = read_text(path) or ""
    lines = text.splitlines()
    section = {"status": "ok", "files": [str(path)],
               "text": "\n".join(lines[:IO_NET_MAX_LINES])}
    if len(lines) > IO_NET_MAX_LINES:
        section["truncated"] = True
        section["total_lines"] = len(lines)
    return section


def parse_io_net(run_dir, items):
    sections = {}
    for key, names, filename in (
        ("disk", ["disk_io"], "compare_table.txt"),
        ("network", ["net_dev"], "compare_table.txt"),
    ):
        try:
            sections[key] = _parse_io_net_section(run_dir, items, names, filename)
        except Exception as exc:  # 单个章节失败不能破坏另一章节的结构
            sections[key] = {"status": "unparsed", "files": [], "text": "",
                             "error": f"{type(exc).__name__}: {exc}"}
    return sections


def parse_environment(env_dir):
    if not env_dir:
        return {"status": "not_provided"}
    env_dir = Path(env_dir)
    base = env_dir.resolve()
    manifest_path = env_dir / "manifest.json"
    if not manifest_path.is_file():
        return {"status": "missing", "dir": str(env_dir)}
    if not _within(base, manifest_path):
        return {"status": "unparsed", "dir": str(env_dir),
                "error": "manifest.json 越出 env-dir，拒绝读取"}
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"status": "unparsed", "dir": str(env_dir)}
    if not isinstance(manifest, dict):
        return {"status": "unparsed", "dir": str(env_dir)}

    modules = manifest.get("modules") if isinstance(manifest.get("modules"), dict) else {}
    facts = {}
    evidence_map = {}
    def grab(module, pattern, label):
        item = modules.get(module, {})
        filename = item.get("file") if isinstance(item, dict) else None
        if not isinstance(filename, str) or not filename:
            return
        rel = _safe_rel(filename)
        if rel is None:
            return
        path = env_dir / rel
        if not _within(base, path):
            return
        text = read_text(path)
        if not text:
            return
        for lineno, line in enumerate(text.splitlines(), 1):
            m = re.search(pattern, line, re.IGNORECASE)
            if m:
                facts[label] = m.group(1).strip()
                evidence_map[label] = evidence(path, lineno)
                break

    grab("cpu", r"Model name\s*:\s*(.+)", "cpu_model")
    grab("cpu", r"BIOS Model name\s*:\s*(.+)", "cpu_model")
    grab("mem", r"MemTotal:\s*(\d+\s*kB)", "mem_total")
    grab("bios", r"(?:BIOS Revision|Version)\s*:\s*(.+)", "bios_version")
    grab("gpu", r"(npu-smi\s+\S+)", "npu_tool")

    return {
        "status": "ok" if facts else "unparsed",
        "dir": str(env_dir),
        "modules": {k: (v.get("status") if isinstance(v, dict) else "unknown") for k, v in modules.items()},
        "facts": facts,
        "evidence": evidence_map,
        "missing_tools": manifest.get("missing_tools", []),
    }


def _guard(parser, default, *args):
    try:
        return parser(*args)
    except Exception as exc:  # 单个解析器异常不应中断整份报告
        section = dict(default)
        section["status"] = "unparsed"
        section["error"] = f"{type(exc).__name__}: {exc}"
        return section


def build_report(run_dir, env_dir, top_n):
    manifest, manifest_path = load_manifest(run_dir)
    items = item_map(manifest)
    topdown = _guard(parse_topdown, {"files": [], "metrics": {}, "source": {}, "findings": [], "primary": None}, run_dir, items)
    hotspot = _guard(parse_hotspot, {"files": [], "self": [], "total": [], "top": [], "sum_top_pct": 0.0}, run_dir, items, top_n)
    threads = _guard(parse_threads, {"files": [], "threads": [], "top": [], "anomalies": [], "thread_count": 0, "sum_cpu": 0.0}, run_dir, items, top_n)
    affinity = _guard(parse_affinity, {"files": [], "ticks": 0, "threads": [], "anomalies": []}, run_dir, items)
    system = _guard(parse_nmon, {"files": [], "cpu": {}, "anomalies": []}, run_dir, items)
    npu = _guard(parse_npu, {"files": [], "lines": [], "utilization": []}, run_dir, items)
    io_net = _guard(
        parse_io_net,
        {"disk": {"status": "unparsed", "files": [], "text": ""},
         "network": {"status": "unparsed", "files": [], "text": ""}},
        run_dir, items,
    )
    if not isinstance(io_net, dict) or "disk" not in io_net or "network" not in io_net:
        io_net = {
            "disk": {"status": "unparsed", "files": [], "text": "",
                     "error": (io_net or {}).get("error", "io_net 解析失败")},
            "network": {"status": "unparsed", "files": [], "text": ""},
        }
    for key in ("disk", "network"):
        io_net.setdefault(key, {"status": "missing", "files": [], "text": ""})
    environment = _guard(parse_environment, {"status": "unparsed"}, env_dir)

    findings = []
    if topdown.get("findings"):
        findings.extend(topdown["findings"])
    for anomaly in threads.get("anomalies", []):
        findings.append(
            {
                "severity": anomaly["severity"],
                "category": "threads",
                "metric": anomaly["metric"],
                "value": None,
                "rule": anomaly["rule"],
                "recommendation": anomaly["recommendation"],
                "evidence": anomaly.get("evidence", ""),
            }
        )
    for anomaly in affinity.get("anomalies", []):
        findings.append(
            {
                "severity": anomaly["severity"],
                "category": "affinity",
                "metric": anomaly["metric"],
                "value": None,
                "rule": anomaly["rule"],
                "recommendation": anomaly["recommendation"],
                "evidence": anomaly.get("evidence", ""),
            }
        )
    for anomaly in system.get("anomalies", []):
        findings.append(
            {
                "severity": anomaly["severity"],
                "category": "system",
                "metric": anomaly["metric"],
                "value": None,
                "rule": anomaly["rule"],
                "recommendation": anomaly["recommendation"],
                "evidence": anomaly.get("evidence", ""),
            }
        )
    findings.sort(key=lambda f: (SEVERITY_RANK.get(f["severity"], 9), f["category"], f["metric"]))

    item_status = {}
    for name, item in items.items():
        if isinstance(item, dict):
            item_status[name] = item.get("status", "unknown")
    degraded = []
    if manifest is None:
        degraded.append("manifest.json 缺失或不可解析，按目录结构降级推断")
    elif isinstance(manifest.get("degradations"), list):
        degraded.extend(str(x) for x in manifest["degradations"])

    confidence = "high"
    if manifest is None:
        confidence = "low"
    elif any(status in {"failed", "skipped"} for status in item_status.values()):
        confidence = "medium"
    section_status = {
        "topdown": topdown.get("status"),
        "hotspot": hotspot.get("status"),
        "threads": threads.get("status"),
        "affinity": affinity.get("status"),
        "system": system.get("status"),
        "npu": npu.get("status"),
        "disk": io_net["disk"].get("status"),
        "network": io_net["network"].get("status"),
    }
    if manifest is None:
        confidence = "low"
    elif any(status not in {"ok"} for status in section_status.values()):
        confidence = "medium"
    if topdown.get("status") != "ok" and hotspot.get("status") != "ok":
        confidence = "low"
    section_objects = {
        "topdown": topdown, "hotspot": hotspot, "threads": threads,
        "affinity": affinity, "system": system, "npu": npu,
        "disk": io_net["disk"], "network": io_net["network"],
    }
    for name, status in section_status.items():
        if status not in {"ok"}:
            degraded.append(f"section {name}: {status}")
    for name, section in section_objects.items():
        if isinstance(section, dict) and section.get("error"):
            degraded.append(f"section {name}: {section['error']}")
    skipped_rows = threads.get("skipped_rows") or 0
    if skipped_rows:
        degraded.append(f"threads: {skipped_rows} 行字段数与表头不一致，已跳过")
    for key in ("disk", "network"):
        section = io_net[key]
        if section.get("truncated"):
            degraded.append(
                f"io_net {key}: 对比表共 {section['total_lines']} 行，"
                f"报告仅保留前 {IO_NET_MAX_LINES} 行")

    target = manifest.get("target") if manifest else None
    if not isinstance(target, dict):
        target = None
    duration_s = target.get("duration_s") if target else None
    if duration_s is None and manifest:
        duration_s = manifest.get("duration_s")

    if topdown.get("primary") and topdown["primary"].get("severity") != "info":
        summary = f"topdown: {topdown['primary']['rule']}"
    elif findings:
        summary = f"{findings[0]['category']} / {findings[0]['metric']}: {findings[0]['rule']}"
    else:
        summary = "未发现超过阈值的项；请结合原始产物继续分析"

    return {
        "skill": SKILL,
        "schema_version": SCHEMA_VERSION,
        "inputs": {"run_dir": str(run_dir), "env_dir": str(env_dir) if env_dir else None},
        "data_quality": {
            "manifest": str(manifest_path) if manifest is not None else None,
            "items": item_status,
            "degraded": degraded,
            "confidence": confidence,
        },
        "summary": summary,
        "findings": findings,
        "sections": {
            "overview": {
                "target": target,
                "phase": manifest.get("phase") if manifest else None,
                "duration_s": duration_s,
                "environment": manifest.get("environment") if manifest else None,
                "requested_items": manifest.get("requested_items") if manifest else [],
            },
            "topdown": topdown,
            "hotspot": hotspot,
            "threads": threads,
            "affinity": affinity,
            "system": system,
            "npu": npu,
            "io_net": io_net,
            "environment": environment,
        },
    }


def md_escape(value):
    text = "" if value is None else str(value)
    for old, new in (("\\", "\\\\"), ("|", "\\|"), ("<", "&lt;"), (">", "&gt;"),
                     ("`", "\\`"), ("\n", " "), ("\r", " ")):
        text = text.replace(old, new)
    return text


def md_code_block(text):
    text = "" if text is None else str(text)
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}\n{text}\n{fence}"


def render_markdown(report):
    sections = report["sections"]
    lines = []
    lines.append("# 性能画像报告\n")
    lines.append(f"- 结论：{md_escape(report['summary'])}")
    lines.append(f"- 数据质量：{report['data_quality']['confidence']}")
    lines.append(f"- 采集目录：`{report['inputs']['run_dir']}`")
    if report["inputs"].get("env_dir"):
        lines.append(f"- 环境快照：`{report['inputs']['env_dir']}`")
    lines.append("\n## 数据质量\n")
    lines.append("| item | 状态 |")
    lines.append("|---|---|")
    for name, status in sorted(report["data_quality"]["items"].items()):
        lines.append(f"| {md_escape(name)} | {md_escape(status)} |")
    if report["data_quality"]["degraded"]:
        lines.append("\n降级说明：")
        for item in report["data_quality"]["degraded"]:
            lines.append(f"- {md_escape(item)}")

    lines.append("\n## 主要发现\n")
    if report["findings"]:
        lines.append("| 严重度 | 分类 | 指标/规则 | 建议 | 证据 |")
        lines.append("|---|---|---|---|---|")
        for finding in report["findings"]:
            lines.append(
                f"| {md_escape(finding['severity'])} | {md_escape(finding['category'])} | "
                f"{md_escape(finding['rule'])} | {md_escape(finding['recommendation'])} | "
                f"{md_escape(finding['evidence'])} |"
            )
    else:
        lines.append("未发现超过阈值的项。")

    topdown = sections["topdown"]
    lines.append("\n## Topdown 判定\n")
    if topdown["status"] != "ok":
        lines.append(f"状态：{topdown['status']}（未采集或无法解析）")
    else:
        lines.append("| 指标 | 值(%) | 来源 |")
        lines.append("|---|---|---|")
        for key, value in topdown["metrics"].items():
            lines.append(f"| {md_escape(key)} | {value:.2f} | {md_escape(topdown.get('source', {}).get(key, ''))} |")
        if topdown.get("findings"):
            lines.append("\n判定：")
            for finding in topdown["findings"]:
                lines.append(
                    f"- [{md_escape(finding['severity'])}] {md_escape(finding['rule'])}；"
                    f"{md_escape(finding['recommendation'])}"
                    f"（{md_escape(finding['evidence'])}）"
                )

    hotspot = sections["hotspot"]
    lines.append("\n## 热点函数 Top N\n")
    if hotspot["status"] != "ok":
        lines.append(f"状态：{hotspot['status']}（未采集或无法解析）")
    else:
        lines.append("| self% | 符号 | DSO | 证据 |")
        lines.append("|---|---|---|---|")
        for entry in hotspot["top"]:
            lines.append(
                f"| {entry['pct']:.2f} | {md_escape(entry['symbol'])} | "
                f"{md_escape(entry['dso'])} | {md_escape(entry['evidence'])} |"
            )
        lines.append(f"\nTop {len(hotspot['top'])} 合计 self：{hotspot['sum_top_pct']:.2f}%")
        lines.append(f"self 口径：{hotspot.get('self_basis', 'unknown')}（nostack=无子调用栈；report=含调用栈回退）")

    threads = sections["threads"]
    lines.append("\n## 线程分布\n")
    if threads["status"] != "ok":
        lines.append(f"状态：{threads['status']}（未采集或无法解析）")
    else:
        lines.append(f"线程数：{threads.get('thread_count', 0)}；%CPU 合计：{threads.get('sum_cpu', 0):.2f}")
        lines.append("\n| TID | %CPU | %MEM | STAT | COMMAND |")
        lines.append("|---|---|---|---|---|")
        for row in threads["top"]:
            lines.append(
                f"| {md_escape(row['tid'])} | {row['cpu']:.1f} | {row['mem']:.1f} | "
                f"{md_escape(row['stat'])} | {md_escape(row['comm'])} |"
            )

    affinity = sections["affinity"]
    lines.append("\n## 线程亲和与迁移\n")
    if affinity["status"] != "ok":
        lines.append(f"状态：{affinity['status']}（未采集或无法解析）")
    else:
        lines.append(f"采样 ticks：{affinity['ticks']}")
        lines.append("\n| TID | COMM | samples | migrations | distinct_cpus |")
        lines.append("|---|---|---|---|---|")
        for row in affinity["threads"]:
            lines.append(
                f"| {md_escape(row['tid'])} | {md_escape(row['comm'])} | {row['samples']} | "
                f"{row['migrations']} | {row['distinct_cpus']} |"
            )

    system = sections["system"]
    lines.append("\n## 系统资源\n")
    if system["status"] != "ok":
        lines.append(f"状态：{system['status']}（未采集或无法解析）")
    else:
        for key, value in system.get("cpu", {}).items():
            lines.append(f"- CPU {key}: {value:.2f}%")
        for anomaly in system.get("anomalies", []):
            lines.append(
                f"- [{md_escape(anomaly['severity'])}] {md_escape(anomaly['rule'])}；"
                f"{md_escape(anomaly['recommendation'])}"
            )

    npu = sections["npu"]
    lines.append("\n## NPU\n")
    if npu["status"] != "ok":
        lines.append(f"状态：{npu['status']}（未采集或无法识别利用率行，以下保留原始行）")
        for raw in npu.get("lines", [])[:10]:
            lines.append(f"- {md_escape(raw)}")
    else:
        for entry in npu.get("utilization", [])[:10]:
            lines.append(f"- {md_escape(entry['line'])}（{md_escape(entry['evidence'])}）")

    io_net = sections["io_net"]
    lines.append("\n## 磁盘/网络三阶段对比\n")
    for key, section in io_net.items():
        lines.append(f"\n### {key}\n")
        if section.get("status") != "ok":
            lines.append(f"状态：{md_escape(section.get('status'))}")
        else:
            lines.append(md_code_block(section.get("text", "")))
            if section.get("truncated"):
                lines.append(f"（对比表共 {section.get('total_lines')} 行，仅显示前 "
                             f"{IO_NET_MAX_LINES} 行）")

    env = sections["environment"]
    lines.append("\n## 环境快照\n")
    if env["status"] != "ok":
        lines.append(f"状态：{env['status']}（可用 --env-dir 提供 kptools-env-collect 输出）")
    else:
        for key, value in env.get("facts", {}).items():
            lines.append(
                f"- {md_escape(key)}: {md_escape(value)}"
                f"（{md_escape(env['evidence'].get(key, ''))}）"
            )

    return "\n".join(lines) + "\n"


def render_html(report):
    css_path = Path(__file__).resolve().parent.parent / "assets/report.css"
    css = read_text(css_path) or "body{font-family:sans-serif;margin:2em}table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:4px}"
    sections = report["sections"]
    esc = html.escape

    def table(headers, rows):
        out = ["<table><thead><tr>"]
        out.extend(f"<th>{esc(str(h))}</th>" for h in headers)
        out.append("</tr></thead><tbody>")
        for row in rows:
            out.append("<tr>" + "".join(f"<td>{esc(str(c))}</td>" for c in row) + "</tr>")
        out.append("</tbody></table>")
        return "".join(out)

    parts = [
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>",
        "<title>性能画像报告</title>",
        f"<style>{css}</style></head><body>",
        "<h1>性能画像报告</h1>",
        f"<p class='summary'>{esc(report['summary'])}</p>",
        f"<p>数据质量：<b>{esc(report['data_quality']['confidence'])}</b>；采集目录：<code>{esc(report['inputs']['run_dir'])}</code></p>",
    ]
    if report["inputs"].get("env_dir"):
        parts.append(f"<p>环境快照：<code>{esc(report['inputs']['env_dir'])}</code></p>")

    parts.append("<h2>数据质量</h2>")
    parts.append(table(["item", "状态"], sorted(report["data_quality"]["items"].items())))
    if report["data_quality"]["degraded"]:
        parts.append("<ul>" + "".join(f"<li>{esc(x)}</li>" for x in report["data_quality"]["degraded"]) + "</ul>")

    parts.append("<h2>主要发现</h2>")
    if report["findings"]:
        parts.append(table(
            ["严重度", "分类", "指标/规则", "建议", "证据"],
            [[f["severity"], f["category"], f["rule"], f["recommendation"], f["evidence"]] for f in report["findings"]],
        ))
    else:
        parts.append("<p>未发现超过阈值的项。</p>")

    topdown = sections["topdown"]
    parts.append("<h2>Topdown 判定</h2>")
    if topdown["status"] == "ok":
        parts.append(table(["指标", "值(%)", "来源"],
                           [[k, f"{v:.2f}", topdown.get("source", {}).get(k, "")] for k, v in topdown["metrics"].items()]))
        if topdown.get("findings"):
            parts.append("<ul>" + "".join(
                f"<li>[{esc(f['severity'])}] {esc(f['rule'])}；{esc(f['recommendation'])}（{esc(f['evidence'])}）</li>"
                for f in topdown["findings"]) + "</ul>")
    else:
        parts.append(f"<p>状态：{esc(topdown['status'])}（未采集或无法解析）</p>")

    hotspot = sections["hotspot"]
    parts.append("<h2>热点函数 Top N</h2>")
    if hotspot["status"] == "ok":
        parts.append(table(["self%", "符号", "DSO", "证据"],
                           [[f"{e['pct']:.2f}", e["symbol"], e["dso"], e["evidence"]] for e in hotspot["top"]]))
        parts.append(f"<p>Top {len(hotspot['top'])} 合计 self：{hotspot['sum_top_pct']:.2f}%；self 口径：{esc(hotspot.get('self_basis', 'unknown'))}</p>")
    else:
        parts.append(f"<p>状态：{esc(hotspot['status'])}（未采集或无法解析）</p>")

    threads = sections["threads"]
    parts.append("<h2>线程分布</h2>")
    if threads["status"] == "ok":
        parts.append(f"<p>线程数：{threads.get('thread_count', 0)}；%CPU 合计：{threads.get('sum_cpu', 0):.2f}</p>")
        parts.append(table(["TID", "%CPU", "%MEM", "STAT", "COMMAND"],
                           [[r["tid"], f"{r['cpu']:.1f}", f"{r['mem']:.1f}", r["stat"], r["comm"]] for r in threads["top"]]))
    else:
        parts.append(f"<p>状态：{esc(threads['status'])}（未采集或无法解析）</p>")

    affinity = sections["affinity"]
    parts.append("<h2>线程亲和与迁移</h2>")
    if affinity["status"] == "ok":
        parts.append(f"<p>采样 ticks：{affinity['ticks']}</p>")
        parts.append(table(["TID", "COMM", "samples", "migrations", "distinct_cpus"],
                           [[r["tid"], r["comm"], r["samples"], r["migrations"], r["distinct_cpus"]] for r in affinity["threads"]]))
    else:
        parts.append(f"<p>状态：{esc(affinity['status'])}（未采集或无法解析）</p>")

    system = sections["system"]
    parts.append("<h2>系统资源</h2>")
    if system["status"] == "ok":
        parts.append(table(["指标", "值(%)"], [[f"CPU {k}", f"{v:.2f}"] for k, v in system.get("cpu", {}).items()]))
        if system.get("anomalies"):
            parts.append("<ul>" + "".join(
                f"<li>[{esc(a['severity'])}] {esc(a['rule'])}；{esc(a['recommendation'])}</li>" for a in system["anomalies"]
            ) + "</ul>")
    else:
        parts.append(f"<p>状态：{esc(system['status'])}（未采集或无法解析）</p>")

    npu = sections["npu"]
    parts.append("<h2>NPU</h2>")
    if npu["status"] == "ok":
        parts.append("<ul>" + "".join(
            f"<li>{esc(e['line'])}（{esc(e['evidence'])}）</li>" for e in npu.get("utilization", [])[:10]
        ) + "</ul>")
    else:
        parts.append(f"<p>状态：{esc(npu['status'])}（未采集或无法识别利用率行，以下保留原始行）</p>")
        if npu.get("lines"):
            parts.append("<ul>" + "".join(
                f"<li>{esc(raw)}</li>" for raw in npu.get("lines", [])[:10]
            ) + "</ul>")

    parts.append("<h2>磁盘/网络三阶段对比</h2>")
    for key, section in sections["io_net"].items():
        parts.append(f"<h3>{esc(key)}</h3>")
        if section.get("status") == "ok":
            parts.append(f"<pre>{esc(section.get('text', ''))}</pre>")
            if section.get("truncated"):
                parts.append(f"<p>对比表共 {esc(str(section.get('total_lines')))} 行，仅显示前 "
                             f"{IO_NET_MAX_LINES} 行</p>")
        else:
            parts.append(f"<p>状态：{esc(section.get('status'))}</p>")

    env = sections["environment"]
    parts.append("<h2>环境快照</h2>")
    if env["status"] == "ok":
        parts.append(table(["项", "值", "来源"],
                           [[k, v, env["evidence"].get(k, "")] for k, v in env.get("facts", {}).items()]))
    else:
        parts.append(f"<p>状态：{esc(env['status'])}（可用 --env-dir 提供 kptools-env-collect 输出）</p>")

    parts.append("</body></html>")
    return "".join(parts)


_REPORT_NAMES = {"report.html", "report.md", "report.json"}


def _file_identity(path):
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_dev, st.st_ino)


def _resolve_outputs(run_dir, env_dir, outs):
    """拒绝输出覆盖输入采集文件（含硬链接）、输出同名、符号链接。"""
    inputs = set()
    input_ids = set()
    for root in (run_dir, env_dir):
        if not root:
            continue
        base = Path(root)
        if base.is_dir():
            for p in base.rglob("*"):
                if p.is_file() and p.name not in _REPORT_NAMES:
                    inputs.add(p.resolve())
                    ident = _file_identity(p)
                    if ident is not None:
                        input_ids.add(ident)
    seen = set()
    resolved = []
    for flag, raw in outs:
        path = Path(raw).expanduser()
        if path.is_symlink():
            raise ValueError(f"{flag} {path} 是符号链接，拒绝写入")
        rp = path.resolve()
        if rp in seen:
            raise ValueError(f"{flag} 与其他输出指向同一文件: {rp}")
        if rp in inputs:
            raise ValueError(f"{flag} {rp} 指向输入采集文件，拒绝覆盖")
        if rp.exists() and _file_identity(rp) in input_ids:
            raise ValueError(f"{flag} {rp} 与输入采集文件是同一 inode（硬链接），拒绝覆盖")
        seen.add(rp)
        resolved.append(rp)
    return resolved


def main(argv=None):
    parser = argparse.ArgumentParser(description="Generate a performance profile report from a perf-collect run dir")
    parser.add_argument("run_dir", help="kptools-perf-collect output directory")
    parser.add_argument("--out-html", default=None, help="HTML output path (default: <run_dir>/report.html)")
    parser.add_argument("--out-md", default=None, help="Markdown output path (default: <run_dir>/report.md)")
    parser.add_argument("--json", default=None, help="JSON summary output path (default: <run_dir>/report.json)")
    parser.add_argument("--env-dir", default=None, help="optional kptools-env-collect output directory")
    parser.add_argument("--top", type=int, default=10, help="Top N for hotspot/threads (default: 10)")
    args = parser.parse_args(argv)
    if args.top < 1:
        parser.error("--top must be >= 1")

    run_dir = Path(args.run_dir)
    if not run_dir.is_dir():
        print(f"ERROR: run dir not found: {run_dir}", file=sys.stderr)
        return 2
    env_dir = Path(args.env_dir) if args.env_dir else None
    out_html = Path(args.out_html) if args.out_html else run_dir / "report.html"
    out_md = Path(args.out_md) if args.out_md else run_dir / "report.md"
    out_json = Path(args.json) if args.json else run_dir / "report.json"
    try:
        out_html, out_md, out_json = _resolve_outputs(
            run_dir, env_dir, (("--out-html", out_html), ("--out-md", out_md), ("--json", out_json))
        )
    except ValueError as exc:
        print(f"ERROR: 输出路径不安全: {exc}", file=sys.stderr)
        return 2

    report = build_report(run_dir, env_dir, args.top)
    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(render_html(report), encoding="utf-8")
    out_md.write_text(render_markdown(report), encoding="utf-8")
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"report: {out_html}")
    print(f"markdown: {out_md}")
    print(f"json: {out_json}")
    print(f"summary: {report['summary']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
