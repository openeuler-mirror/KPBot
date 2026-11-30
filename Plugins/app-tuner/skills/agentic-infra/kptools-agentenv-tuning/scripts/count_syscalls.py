"""Count pwrite64 / process_vm_readv calls and size buckets from an strace log.

Reads a text strace log (produced with -f, optionally --seccomp-bpf) and emits a
JSON summary of call counts and transferred-size distributions. A --compare mode
reports before/after ratios. Stdlib only; never executes anything.
"""

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

WATCHED = ("pwrite64", "process_vm_readv")
RESULT = re.compile(r"\)\s*=\s*(-?\d+)(?:\s+E[A-Z0-9_]+(?:\s+\([^)]*\))?)?$")
RESUMED = re.compile(r"<\.\.\. (pwrite64|process_vm_readv) resumed>")
BUFFER_SIZE = 1024 * 1024
BUCKETS = (
    ("small_lt_64k", lambda size: size < 64 * 1024),
    ("mid_64k_to_lt_1m", lambda size: 64 * 1024 <= size < BUFFER_SIZE),
    ("bulk_1m", lambda size: size == BUFFER_SIZE),
    ("over_1m", lambda size: size > BUFFER_SIZE),
)


def classify(size):
    for name, match in BUCKETS:
        if match(size):
            return name
    raise AssertionError(size)


def parse_log(path):
    counts = {name: 0 for name in WATCHED}
    errors = {name: 0 for name in WATCHED}
    buckets = {name: Counter() for name in WATCHED}
    bytes_total = {name: 0 for name in WATCHED}
    unparsed = 0
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        watched = next((name for name in WATCHED if f"{name}(" in stripped), None)
        if watched is None:
            resumed = RESUMED.search(stripped)
            watched = resumed.group(1) if resumed else None
        if watched is None:
            continue
        result = RESULT.search(stripped)
        if result is None:
            unparsed += 1
            continue
        transferred = int(result.group(1))
        if transferred < 0:
            errors[watched] += 1
            continue
        counts[watched] += 1
        bytes_total[watched] += transferred
        buckets[watched][classify(transferred)] += 1
    summary = {
        "source": str(path),
        "calls": counts,
        "errors": errors,
        "bytes": bytes_total,
        "unparsed_watched_lines": unparsed,
        "buckets": {name: dict(counter) for name, counter in buckets.items()},
    }
    return summary


def compare(before, after):
    report = {}
    for name in WATCHED:
        base, candidate = before["calls"][name], after["calls"][name]
        entry = {"before_calls": base, "after_calls": candidate}
        if candidate > 0:
            entry["call_ratio_before_over_after"] = round(base / candidate, 2)
        before_bytes = before["bytes"][name]
        after_bytes = after["bytes"][name]
        if before_bytes > 0:
            entry["bytes_change_pct"] = round(100.0 * (after_bytes - before_bytes) / before_bytes, 2)
        else:
            entry["bytes_change_pct"] = None
        entry["after_buckets"] = after["buckets"][name]
        report[name] = entry
    return {
        "before": before["source"],
        "after": after["source"],
        "note": "call_ratio_before_over_after is the batching factor; bytes_change_pct should stay near 0 and is null when before bytes are zero",
        "syscalls": report,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--strace", type=Path, help="strace log to summarize")
    modes.add_argument("--compare", nargs=2, type=Path, metavar=("BEFORE_JSON", "AFTER_JSON"),
                       help="compare two prior summaries")
    parser.add_argument("--output", type=Path, help="optional output JSON path; must not already exist")
    args = parser.parse_args()

    if args.strace:
        payload = parse_log(args.strace)
    else:
        payload = compare(json.loads(args.compare[0].read_text(encoding="utf-8")),
                          json.loads(args.compare[1].read_text(encoding="utf-8")))
    text = json.dumps(payload, indent=2, ensure_ascii=False)
    if args.output:
        if args.output.exists():
            raise SystemExit(f"ERROR: output exists, refusing to overwrite: {args.output}")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


if __name__ == "__main__":
    sys.exit(main())
