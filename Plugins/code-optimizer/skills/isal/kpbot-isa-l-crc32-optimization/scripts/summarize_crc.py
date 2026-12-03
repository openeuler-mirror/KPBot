#!/usr/bin/env python3
"""Summarize ISA-L CRC A/B raw logs.

Raw columns (tab-separated; comma-separated is also accepted):
    version, rep, func, size, mode, MBps

Reports median absolute MB/s and paired candidate/baseline ratios (median over
reps), plus geometric means per (mode, func) and overall.

Sizes are ordered by byte count, so "4K" and "4096" can be mixed in one log.

Pairing: an ABBA run must give every version the same reps. A (func, size,
mode) cell whose rep set differs between versions, or that is missing a
version, is "unpaired"; its extra reps are left out of the paired ratio. After
printing the table, any unpaired cell makes the script exit 1 (use
--allow-unpaired to only warn), because a silently thinner pairing is usually
a lost or aborted run.

Exit codes: 0 = ok; 1 = no rows, unknown baseline, or unpaired cell.
"""

from __future__ import annotations

import argparse
import math
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path


FUNC_ORDER = ["crc32_gzip_refl", "crc32_ieee", "crc32_iscsi"]
MODE_ORDER = ["warm", "cold"]
MAX_WARNINGS = 20

_SIZE_RE = re.compile(r"^(\d+)\s*([KMG]?)$", re.I)
_SIZE_MULT = {"": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3}


def size_key(size: str):
    """Sort key by byte count; a spelling other than <digits>[KMG] goes last."""
    m = _SIZE_RE.match(size.strip())
    if m:
        return (0, int(m.group(1)) * _SIZE_MULT[m.group(2).upper()], size)
    return (1, 0, size)


def parse_raw(path: Path):
    runs: dict[tuple[str, str, str, str], dict[str, float]] = defaultdict(dict)
    seen: set[str] = set()  # every version named by a data row, valid or not
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("version,"):
            continue
        parts = line.split("\t") if "\t" in line else line.split(",")
        if len(parts) < 6:
            continue
        version, rep, func, size, mode, mbps = parts[:6]
        if mbps != "NA":
            try:
                float(mbps)
            except ValueError:
                continue  # header or unparsable line: not a data row
        seen.add(version)
        if mbps == "NA":
            continue
        value = float(mbps)
        rep = rep[3:] if rep.startswith("rep") else rep
        runs[(func, size, mode, rep)][version] = value
    return runs, seen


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


def unpaired_cells(runs, versions):
    """Cells whose reps are not identical across all versions.

    Returns {cell: {version: count of extra reps, or "absent"}}.
    """
    reps = defaultdict(lambda: defaultdict(set))
    for (func, size, mode, rep), values in runs.items():
        for version in values:
            reps[(func, size, mode)][version].add(rep)
    bad = {}
    for cell, by_version in reps.items():
        paired = set.intersection(*(by_version.get(v, set()) for v in versions))
        extra = {}
        for v in versions:
            if v not in by_version:
                extra[v] = "absent"
            elif by_version[v] - paired:
                extra[v] = len(by_version[v] - paired)
        if extra:
            bad[cell] = extra
    return bad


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
    parser.add_argument("--allow-unpaired", action="store_true",
                        help="only warn when a cell's reps are not identical across versions (default: exit 1)")
    args = parser.parse_args()

    if not args.raw.is_file():
        parser.error(f"raw log not found: {args.raw}")
    runs, seen = parse_raw(args.raw)
    if not runs:
        print("ERROR: no benchmark rows found", file=sys.stderr)
        return 1

    versions = sorted({v for values in runs.values() for v in values})
    if args.baseline not in versions:
        print(f"ERROR: baseline {args.baseline!r} not found in {versions}", file=sys.stderr)
        return 1
    no_sample = sorted(seen - set(versions))
    if no_sample:
        print("ERROR: version(s) %s appear in the log but have no valid sample "
              "(every row is NA or unparsable)" % no_sample, file=sys.stderr)
        return 1
    others = [v for v in versions if v != args.baseline]

    funcs = sorted({k[0] for k in runs}, key=lambda x: (FUNC_ORDER.index(x) if x in FUNC_ORDER else 99, x))
    modes = sorted({k[2] for k in runs}, key=lambda x: (MODE_ORDER.index(x) if x in MODE_ORDER else 99, x))
    sizes = sorted({k[1] for k in runs}, key=size_key)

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

    unpaired = unpaired_cells(runs, versions)
    if unpaired:
        lost = sum(n for extra in unpaired.values() for n in extra.values() if n != "absent")
        for (func, size, mode), extra in sorted(unpaired.items())[:MAX_WARNINGS]:
            detail = ", ".join("%s: %s" % (v, ("absent" if n == "absent" else "+%d rep(s)" % n))
                               for v, n in extra.items())
            print("WARNING: %s/%s/%s: not paired across versions (%s)" % (func, size, mode, detail),
                  file=sys.stderr)
        if len(unpaired) > MAX_WARNINGS:
            print("WARNING: ... and %d more unpaired cell(s)" % (len(unpaired) - MAX_WARNINGS), file=sys.stderr)
        if not args.allow_unpaired:
            print(
                "ERROR: %d cell(s) are not paired across versions (%d rep(s) without a partner, "
                "'absent' = version missing). ABBA needs the same reps for every version; "
                "use --allow-unpaired to report only." % (len(unpaired), lost),
                file=sys.stderr,
            )
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
