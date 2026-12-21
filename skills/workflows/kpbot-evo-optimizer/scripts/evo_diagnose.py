#!/usr/bin/env python3
"""Tier 0-1 empirical bottleneck diagnoser and PMU before/after counter comparator."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import re
import sys
from typing import Any


EVENT_ALIASES = {
    "cycles": "cycles",
    "cpu-cycles": "cycles",
    "r0011": "cycles",
    "instructions": "instructions",
    "r0008": "instructions",
    "l1-dcache-load-misses": "l1d_misses",
    "l1d_cache_refill": "l1d_misses",
    "r0003": "l1d_misses",
    "l1-icache-load-misses": "l1i_misses",
    "l1i_cache_refill": "l1i_misses",
    "r0001": "l1i_misses",
    "llc-load-misses": "llc_misses",
    "l3d_cache_refill": "llc_misses",
    "ll_cache_miss_rd": "llc_misses",
    "r0037": "llc_misses",
    "r0017": "l2d_misses",
    "l2d_cache_refill": "l2d_misses",
    "dtlb-load-misses": "dtlb_misses",
    "l1d_tlb_refill": "dtlb_misses",
    "r0005": "dtlb_misses",
    "branch-misses": "branch_misses",
    "br_mis_pred": "branch_misses",
    "r0010": "branch_misses",
    "branches": "branches",
    "br_pred": "branches",
    "stalled-cycles-frontend": "stall_frontend",
    "stall_frontend": "stall_frontend",
    "r0023": "stall_frontend",
    "stalled-cycles-backend": "stall_backend",
    "stall_backend": "stall_backend",
    "r0024": "stall_backend",
}


def _clean_event_name(raw: str) -> str:
    base = raw.strip().lower().split(":")[0]
    return EVENT_ALIASES.get(base, base)


def parse_perf_stat_text(text: str) -> dict[str, float]:
    """Parse both standard human-readable `perf stat` output and `-x,` CSV format."""
    counters: dict[str, float] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        # CSV format: value,unit,event,...
        if "," in line and not re.search(r"\s{2,}", line):
            parts = [p.strip() for p in next(csv.reader([line]))]
            if len(parts) >= 3 and parts[0] and not parts[0].startswith("<"):
                try:
                    val = float(parts[0].replace(",", ""))
                except ValueError:
                    continue
                ev = _clean_event_name(parts[2])
                counters[ev] = counters.get(ev, 0.0) + val
                continue

        # Human-readable perf stat line: "  1,234,567      cycles:u    # 1.45 insn per cycle"
        m = re.match(r"^([0-9][0-9,]*\.?[0-9]*)\s+(?:[a-zA-Z%/]+\s+)?([A-Za-z0-9_.:-]+)", line)
        if m:
            num_s, ev_raw = m.group(1).replace(",", ""), m.group(2)
            if ev_raw.lower() in ("seconds", "msec", "usec"):
                continue
            try:
                val = float(num_s)
            except ValueError:
                continue
            ev = _clean_event_name(ev_raw)
            counters[ev] = counters.get(ev, 0.0) + val
        m_time = re.match(r"^([0-9]+\.[0-9]+)\s+seconds\s+time\s+elapsed", line)
        if m_time:
            counters["elapsed_sec"] = float(m_time.group(1))
    return counters


def classify_bottleneck(counters: dict[str, float]) -> dict[str, Any]:
    """Compute Kunpeng Top-Down derived ratios and map to strategy search domains."""
    cycles = counters.get("cycles", 0.0)
    insns = counters.get("instructions", 0.0)
    ipc = (insns / cycles) if cycles > 0 else None
    mpki_l1d = (counters.get("l1d_misses", 0.0) * 1000.0 / insns) if insns > 0 else 0.0
    mpki_llc = (counters.get("llc_misses", 0.0) * 1000.0 / insns) if insns > 0 else 0.0
    mpki_dtlb = (counters.get("dtlb_misses", 0.0) * 1000.0 / insns) if insns > 0 else 0.0
    mpki_br = (counters.get("branch_misses", 0.0) * 1000.0 / insns) if insns > 0 else 0.0
    fe_stall_pct = (counters.get("stall_frontend", 0.0) * 100.0 / cycles) if cycles > 0 else 0.0
    be_stall_pct = (counters.get("stall_backend", 0.0) * 100.0 / cycles) if cycles > 0 else 0.0

    domains: list[str] = []
    reasons: list[str] = []

    if mpki_llc >= 5.0 or mpki_dtlb >= 2.0 or (be_stall_pct >= 35.0 and mpki_l1d >= 15.0):
        domains.append("memory")
        reasons.append(
            f"high memory hierarchy stall (L1D MPKI={mpki_l1d:.2f}, LLC MPKI={mpki_llc:.2f}, dTLB MPKI={mpki_dtlb:.2f})"
        )
    if mpki_br >= 5.0 or fe_stall_pct >= 25.0:
        domains.append("frontend-branch")
        reasons.append(f"branch/frontend pressure (Branch MPKI={mpki_br:.2f}, FE stall={fe_stall_pct:.1f}%)")
    if ipc is not None and ipc < 1.2 and be_stall_pct >= 25.0 and "memory" not in domains:
        domains.append("simd")
        reasons.append(f"low IPC ({ipc:.2f}) with backend execution dependency/latency stall ({be_stall_pct:.1f}%)")
    if "simd" not in domains and (insns > 0 and mpki_llc < 5.0):
        domains.append("simd")
        reasons.append("compute/instruction count reduction via NEON/SVE vectorization or loop fusion")
    if "compiler" not in domains:
        domains.append("compiler")

    primary = domains[0] if domains else "simd"
    return {
        "ipc": round(ipc, 4) if ipc is not None else None,
        "l1d_mpki": round(mpki_l1d, 4),
        "llc_mpki": round(mpki_llc, 4),
        "dtlb_mpki": round(mpki_dtlb, 4),
        "branch_mpki": round(mpki_br, 4),
        "frontend_stall_pct": round(fe_stall_pct, 2),
        "backend_stall_pct": round(be_stall_pct, 2),
        "primary_domain": primary,
        "recommended_domains": domains,
        "diagnosis_reasons": reasons,
    }


def compare_pmu_before_after(before: dict[str, float], after: dict[str, float]) -> dict[str, Any]:
    """Verify genuine whole-process work reduction and detect auxiliary thread/library cost shifts."""
    deltas: dict[str, dict[str, float | None]] = {}
    for key in sorted(set(before) | set(after)):
        b_val = before.get(key)
        a_val = after.get(key)
        if b_val is not None and a_val is not None and b_val > 0:
            pct = round((a_val - b_val) * 100.0 / b_val, 3)
        else:
            pct = None
        deltas[key] = {"before": b_val, "after": a_val, "delta_pct": pct}

    cyc_delta = (deltas.get("cycles") or {}).get("delta_pct")
    elapsed_delta = (deltas.get("elapsed_sec") or {}).get("delta_pct")
    hidden_cost_shift = False
    warnings: list[str] = []

    if elapsed_delta is not None and cyc_delta is not None:
        # Wall time dropped >3% while total CPU cycles increased >3% -> work shifted across threads/cores
        if elapsed_delta < -3.0 and cyc_delta > 3.0:
            hidden_cost_shift = True
            warnings.append(
                f"wall time dropped ({elapsed_delta:.2f}%) but total CPU cycles rose (+{cyc_delta:.2f}%): check thread/helper cost shift"
            )

    genuine_reduction = (cyc_delta is not None and cyc_delta < -1.0) or (
        cyc_delta is None and elapsed_delta is not None and elapsed_delta < -1.0
    )
    return {
        "deltas": deltas,
        "genuine_work_reduction": genuine_reduction and not hidden_cost_shift,
        "hidden_cost_shift_detected": hidden_cost_shift,
        "warnings": warnings,
    }


def rank_tier0_cases(cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Tier-0 zero-collection targeting: rank workload cases by anchor gap or runtime weight."""
    scored = []
    for item in cases:
        name = str(item.get("name") or "default")
        latency = float(item.get("latency_us") or item.get("baseline_metric") or 0.0)
        theo = float(item.get("theoretical_floor_us") or 0.0)
        anchor_ratio = (theo / latency) if (theo > 0 and latency > 0) else None
        gap_score = (latency - theo) if (theo > 0 and latency > theo) else latency
        scored.append(
            {
                "name": name,
                "latency_us": latency,
                "theoretical_floor_us": theo if theo > 0 else None,
                "hardware_anchor_ratio": round(anchor_ratio, 4) if anchor_ratio is not None else None,
                "priority_gap_score": round(gap_score, 4),
            }
        )
    scored.sort(key=lambda x: x["priority_gap_score"], reverse=True)
    return scored


def resolve_libtool_target(binary_path: Path) -> dict[str, Any]:
    """Detect GNU libtool wrapper scripts and return the real .libs binary + LD_LIBRARY_PATH."""
    resolved = binary_path.resolve()
    info: dict[str, Any] = {
        "input_path": str(binary_path),
        "is_libtool_wrapper": False,
        "real_binary": str(resolved),
        "ld_library_path": None,
        "recommended_env_prefix": "",
    }
    if not resolved.is_file():
        return info
    try:
        head = resolved.read_bytes()[:2048]
    except OSError:
        return info
    if b"Generated by libtool" not in head and b"libtool_install_magic" not in head:
        return info

    info["is_libtool_wrapper"] = True
    parent_libs = resolved.parent / ".libs"
    candidates = [parent_libs / f"lt-{resolved.name}", parent_libs / resolved.name]
    for cand in candidates:
        if cand.is_file():
            info["real_binary"] = str(cand)
            break

    lib_dirs: list[str] = []
    if parent_libs.is_dir():
        lib_dirs.append(str(parent_libs))
    root_libs = resolved.parent.parent / ".libs"
    if root_libs.is_dir() and str(root_libs) not in lib_dirs:
        lib_dirs.append(str(root_libs))
    if lib_dirs:
        ld_val = ":".join(lib_dirs)
        info["ld_library_path"] = ld_val
        info["recommended_env_prefix"] = f"LD_LIBRARY_PATH={ld_val}"
    return info


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--perf-stat", type=Path, help="Path to perf stat text/CSV file")
    parser.add_argument("--compare-before", type=Path, help="Optional baseline perf stat text/CSV or JSON")
    parser.add_argument("--cases-json", type=Path, help="Optional Tier-0 benchmark cases JSON list")
    parser.add_argument("--resolve-bin", type=Path, help="Optional executable/libtool wrapper path to resolve for perf profiling")
    parser.add_argument("--out", type=Path, help="Optional output JSON file")
    args = parser.parse_args(argv)

    if not args.perf_stat and not args.cases_json and not args.resolve_bin:
        parser.error("at least one of --perf-stat, --cases-json, or --resolve-bin is required")

    report: dict[str, Any] = {"schema_version": 1}
    try:
        if args.resolve_bin:
            report["libtool_target"] = resolve_libtool_target(args.resolve_bin)
        if args.cases_json:
            raw_cases = json.loads(args.cases_json.read_text(encoding="utf-8"))
            if not isinstance(raw_cases, list):
                raise ValueError("--cases-json must contain a JSON array of case objects")
            report["tier0_ranked_cases"] = rank_tier0_cases(raw_cases)

        if args.perf_stat:
            current_counters = parse_perf_stat_text(args.perf_stat.read_text(encoding="utf-8", errors="replace"))
            report["counters"] = current_counters
            report["tier1_topdown"] = classify_bottleneck(current_counters)

            if args.compare_before:
                b_text = args.compare_before.read_text(encoding="utf-8", errors="replace")
                try:
                    b_doc = json.loads(b_text)
                    before_counters = b_doc.get("counters", b_doc) if isinstance(b_doc, dict) else {}
                except json.JSONDecodeError:
                    before_counters = parse_perf_stat_text(b_text)
                report["pmu_comparison"] = compare_pmu_before_after(before_counters, current_counters)

        payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(payload, encoding="utf-8")
        print(payload, end="")
        return 0
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
