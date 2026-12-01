#!/usr/bin/env python3
"""Summarize ISA-L CRC A/B raw logs.
 
Raw columns (tab-separated; comma-separated is also accepted):
    version, rep, func, size, mode, MBps
 
Reports median absolute MB/s and paired candidate/baseline ratios (median over
reps), plus geometric means per (mode, func) and overall.
"""
 
from __future__ import annotations
 
import argparse
import math
import statistics
import sys
from collections import defaultdict
from pathlib import Path
 
 
FUNC_ORDER = ["crc32_gzip_refl", "crc32_ieee", "crc32_iscsi"]
MODE_ORDER = ["warm", "cold"]
 
 
def parse_raw(path: Path) -> dict[tuple[str, str, str, str], dict[str, float]]:
    runs: dict[tuple[str, str, str, str], dict[str, float]] = defaultdict(dict)
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("version,"):
            continue
        parts = line.split("\t") if "\t" in line else line.split(",")
        if len(parts) < 6:
            continue
        version, rep, func, size, mode, mbps = parts[:6]
        if mbps == "NA":
            continue
        try:
            value = float(mbps)
        except ValueError:
            continue
        rep = rep[3:] if rep.startswith("rep") else rep
        runs[(func, size, mode, rep)][version] = value
    return runs
 
 
def median(values: list[float]) -> float:
    return statistics.median(values) if values else float("nan")
 
 
def pair_median(runs, func, size, mode, version, baseline) -> float:
    ratios = []
    for (f, s, m, _rep), values in runs.items():
        if f == func and s == size and m == mode and version in values and baseline in values:
            base = values[baseline]
            if base > 0:
                ratios.append(values[version] / base)
    return median(ratios)
 
 
def geomean(values: list[float]) -> float:
    values = [v for v in values if v > 0 and math.isfinite(v)]
    if not values:
        return float("nan")
    return math.exp(sum(math.log(v) for v in values) / len(values))
 
 
def fmt(value: float, digits: int = 2) -> str:
    return "NA" if not math.isfinite(value) else f"{value:.{digits}f}"
 
 
def fmt_ratio(value: float) -> str:
    return "NA" if not math.isfinite(value) else f"{value:.3f}x"
 
 
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path, help="raw.log produced by bench_crc_ab.sh")
    parser.add_argument("--baseline", default="baseline", help="baseline version name")
    parser.add_argument("--out", type=Path, help="also write the table to this file")
    args = parser.parse_args()
 
    if not args.raw.is_file():
        parser.error(f"raw log not found: {args.raw}")
    runs = parse_raw(args.raw)
    if not runs:
        print("ERROR: no benchmark rows found", file=sys.stderr)
        return 1
 
    versions = sorted({v for values in runs.values() for v in values})
    if args.baseline not in versions:
        print(f"ERROR: baseline {args.baseline!r} not found in {versions}", file=sys.stderr)
        return 1
    others = [v for v in versions if v != args.baseline]
 
    funcs = sorted({k[0] for k in runs}, key=lambda x: (FUNC_ORDER.index(x) if x in FUNC_ORDER else 99, x))
    modes = sorted({k[2] for k in runs}, key=lambda x: (MODE_ORDER.index(x) if x in MODE_ORDER else 99, x))
    sizes = sorted({k[1] for k in runs}, key=lambda x: (int(x) if x.isdigit() else x))
 
    header = ["mode", "func", "bytes", f"{args.baseline}_MBps"]
    for v in others:
        header += [f"{v}_MBps", f"{v}_ratio"]
    lines = ["\t".join(header)]
 
    all_ratios: dict[str, list[float]] = defaultdict(list)
    for mode in modes:
        for func in funcs:
            group_ratios: dict[str, list[float]] = defaultdict(list)
            for size in sizes:
                keys = [k for k in runs if k[0] == func and k[1] == size and k[2] == mode]
                if not keys:
                    continue
                base_values = [runs[k][args.baseline] for k in keys if args.baseline in runs[k]]
                if not base_values:
                    continue
                row = [mode, func, size, fmt(median(base_values))]
                for v in others:
                    values = [runs[k][v] for k in keys if v in runs[k]]
                    ratio = pair_median(runs, func, size, mode, v, args.baseline)
                    row += [fmt(median(values)), fmt_ratio(ratio)]
                    if math.isfinite(ratio):
                        group_ratios[v].append(ratio)
                        all_ratios[v].append(ratio)
                lines.append("\t".join(row))
            if group_ratios:
                row = [f"GEOMEAN", mode, func, "-"]
                for v in others:
                    row += ["-", fmt_ratio(geomean(group_ratios[v]))]
                lines.append("\t".join(row))
 
    if all_ratios:
        row = ["GEOMEAN", "ALL", "ALL", "-"]
        for v in others:
            row += ["-", fmt_ratio(geomean(all_ratios[v]))]
        lines.append("\t".join(row))
 
    text = "\n".join(lines) + "\n"
    sys.stdout.write(text)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    return 0
 
 
if __name__ == "__main__":
    raise SystemExit(main())
