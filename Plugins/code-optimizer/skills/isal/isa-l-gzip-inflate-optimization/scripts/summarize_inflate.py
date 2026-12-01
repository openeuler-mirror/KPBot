#!/usr/bin/env python3
"""Summarize ISA-L igzip inflate A/B raw logs.
 
Raw columns (tab-separated):
    corpus, file, version, rep, MBps, err
 
Reports median absolute MB/s and paired candidate/baseline ratios (median over
reps), plus geometric means per corpus and overall.
"""
 
from __future__ import annotations
 
import argparse
import math
import statistics
import sys
from collections import defaultdict
from pathlib import Path
 
 
def parse_raw(path: Path):
    runs: dict[tuple[str, str, str], dict[str, float]] = defaultdict(dict)
    errors = 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 6:
            continue
        corpus, f, version, rep, mbps, err = parts[:6]
        err_value = err[3:] if err.startswith("err") else err
        if err_value not in ("0", ""):
            errors += 1
        if mbps == "NA":
            continue
        try:
            value = float(mbps)
        except ValueError:
            continue
        rep = rep[3:] if rep.startswith("rep") else rep
        runs[(corpus, f, rep)][version] = value
    return runs, errors
 
 
def median(values: list[float]) -> float:
    return statistics.median(values) if values else float("nan")
 
 
def pair_median(runs, corpus, f, version, baseline) -> float:
    ratios = []
    for (c, name, _rep), values in runs.items():
        if c == corpus and name == f and version in values and baseline in values:
            base = values[baseline]
            if base > 0:
                ratios.append(values[version] / base)
    return median(ratios)
 
 
def geomean(values: list[float]) -> float:
    values = [v for v in values if v > 0 and math.isfinite(v)]
    if not values:
        return float("nan")
    return math.exp(sum(math.log(v) for v in values) / len(values))
 
 
def fmt(value: float) -> str:
    return "NA" if not math.isfinite(value) else f"{value:.2f}"
 
 
def fmt_ratio(value: float) -> str:
    return "NA" if not math.isfinite(value) else f"{value:.3f}x"
 
 
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path, help="raw.log produced by bench_inflate_ab.sh")
    parser.add_argument("--baseline", default="baseline", help="baseline version name")
    parser.add_argument("--out", type=Path, help="also write the table to this file")
    args = parser.parse_args()
 
    if not args.raw.is_file():
        parser.error(f"raw log not found: {args.raw}")
    runs, errors = parse_raw(args.raw)
    if not runs:
        print("ERROR: no benchmark rows found", file=sys.stderr)
        return 1
 
    versions = sorted({v for values in runs.values() for v in values})
    if args.baseline not in versions:
        print(f"ERROR: baseline {args.baseline!r} not found in {versions}", file=sys.stderr)
        return 1
    others = [v for v in versions if v != args.baseline]
 
    pairs = sorted({(k[0], k[1]) for k in runs})
    header = ["corpus", "file", f"{args.baseline}_MBps"]
    for v in others:
        header += [f"{v}_MBps", f"{v}_ratio"]
    lines = ["\t".join(header)]
 
    per_corpus: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    all_ratios: dict[str, list[float]] = defaultdict(list)
    for corpus, f in pairs:
        keys = [k for k in runs if k[0] == corpus and k[1] == f]
        base_values = [runs[k][args.baseline] for k in keys if args.baseline in runs[k]]
        if not base_values:
            continue
        row = [corpus, f, fmt(median(base_values))]
        for v in others:
            values = [runs[k][v] for k in keys if v in runs[k]]
            ratio = pair_median(runs, corpus, f, v, args.baseline)
            row += [fmt(median(values)), fmt_ratio(ratio)]
            if math.isfinite(ratio):
                per_corpus[corpus][v].append(ratio)
                all_ratios[v].append(ratio)
        lines.append("\t".join(row))
 
    for corpus in sorted(per_corpus):
        row = ["GEOMEAN", corpus, "-"]
        for v in others:
            row += ["-", fmt_ratio(geomean(per_corpus[corpus][v]))]
        lines.append("\t".join(row))
 
    if all_ratios:
        row = ["GEOMEAN", "ALL", "-"]
        for v in others:
            row += ["-", fmt_ratio(geomean(all_ratios[v]))]
        lines.append("\t".join(row))
 
    text = "\n".join(lines) + "\n"
    sys.stdout.write(text)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    if errors:
        print(f"WARNING: raw log contains {errors} rows with err != 0", file=sys.stderr)
    return 0
 
 
if __name__ == "__main__":
    raise SystemExit(main())
