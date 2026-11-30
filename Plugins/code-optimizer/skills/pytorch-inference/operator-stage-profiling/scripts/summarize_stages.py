"""Aggregate stage durations from CSV; never combine wall and worker time."""
import argparse
import csv
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path

INT_RE = re.compile(r"[0-9]+")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    options = parser.parse_args()
    samples = defaultdict(lambda: defaultdict(int))
    wall_by_call = defaultdict(dict)
    try:
        source = options.input.open(newline="")
    except OSError as exc:
        parser.error(f"cannot open {options.input}: {exc.strerror or exc}")
    with source:
        rows = csv.DictReader(source)
        if not {"call", "stage", "kind", "duration_ns"} <= set(rows.fieldnames or []):
            parser.error("expected CSV fields: call,stage,kind,duration_ns")
        for row in rows:
            call, stage, kind = (row[key] for key in ("call", "stage", "kind"))
            raw_duration = row["duration_ns"]
            if not isinstance(raw_duration, str) or not INT_RE.fullmatch(raw_duration):
                parser.error(f"line {rows.line_num}: expected non-negative integer duration_ns")
            duration = int(raw_duration)
            if not call or not stage or kind not in ("wall", "worker"):
                parser.error(f"line {rows.line_num}: invalid call, stage, or kind")
            calls = samples[stage, kind]
            if kind == "wall":
                if call in calls:
                    parser.error(f"line {rows.line_num}: duplicate wall interval for {call}/{stage}")
                wall_by_call[call][stage] = duration
            calls[call] += duration
    for call, stages in wall_by_call.items():
        if "total" in stages:
            sub_max = max((dur for st, dur in stages.items() if st != "total"), default=0)
            if stages["total"] < sub_max:
                parser.error(f"call {call}: total wall ({stages['total']}) is smaller than substage wall ({sub_max})")
    if not samples:
        parser.error("no samples")
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["stage", "kind", "calls", "median_ms_per_call", "max_ms_per_call"])
    for (stage, kind), calls in sorted(samples.items()):
        writer.writerow([stage, kind, len(calls), statistics.median(calls.values()) / 1e6,
                         max(calls.values()) / 1e6])


if __name__ == "__main__":
    main()
