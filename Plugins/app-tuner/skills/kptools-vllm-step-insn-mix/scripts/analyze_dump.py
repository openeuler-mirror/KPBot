#!/usr/bin/env python3
"""Parse a DynamoRIO roi_classify dump and print the five-class instruction mix.

Dump line format (written by the client only on the ROI 1->0 transition):

    ROICLASS_END tid=%x ld-st=%d br=%d asimd=%d scalar-fp=%d dp-gpr=%d total=%d

Empty dump == end marker was never recognised (read HOST CPU only; see
references/environment.md troubleshooting).

Usage:
    python3 analyze_dump.py /tmp/roiclass_dump.txt
    python3 analyze_dump.py dump.txt --baseline references/baseline.json
    python3 analyze_dump.py dump.txt --json
"""
from __future__ import annotations

import argparse
import json
import os
import sys

FIELDS = ["ld-st", "br", "asimd", "scalar-fp", "dp-gpr"]


def parse(path: str) -> list[dict]:
    rows: list[dict] = []
    with open(path, encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            line = line.strip()
            if not line.startswith("ROICLASS_END"):
                continue
            kv: dict = {}
            for tok in line.split()[1:]:
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    kv[k] = v
            row = {"tid": kv.get("tid")}
            for f in FIELDS + ["total"]:
                row[f] = int(kv.get(f, 0))
            rows.append(row)
    return rows


def pct(n: int, total: int) -> float:
    return 100.0 * n / total if total else 0.0


def fmt_table(row: dict) -> str:
    t = row["total"]
    lines = [f"===== instruction mix (total={t:,}) =====",
             f"{'class':<10}{'count':>16}{'pct':>10}"]
    for f in FIELDS:
        lines.append(f"{f:<10}{row[f]:>16,}{pct(row[f], t):>9.2f}%")
    return "\n".join(lines)


def compare(row: dict, base: dict, tol_pct: float = 5.0) -> list[str]:
    out = []
    bt = base["total"]
    d = 100.0 * (row["total"] - bt) / bt if bt else 0.0
    verdict = "OK" if abs(d) <= tol_pct else "FAIL"
    out.append(f"total vs baseline: {row['total']:,} vs {bt:,} "
               f"({d:+.2f}%, tol ±{tol_pct}%) -> {verdict}")
    for f in ["dp-gpr", "ld-st", "br"]:
        delta = pct(row[f], row["total"]) - pct(base[f], bt)
        tag = "OK" if abs(delta) < 1.0 else "CHECK"
        out.append(f"  {f:<10} {pct(row[f], row['total']):6.2f}% vs "
                   f"{pct(base[f], bt):6.2f}%  (Δ {delta:+.2f}pp) {tag}")
    tiny = pct(row["asimd"] + row["scalar-fp"], row["total"])
    out.append(f"  asimd+scalar-fp = {tiny:.3f}% "
               f"({'expected <0.1%' if tiny < 0.1 else 'unexpectedly high'})")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dump")
    ap.add_argument("--baseline", default=None,
                    help="baseline JSON (see references/baseline.json)")
    ap.add_argument("--group", default="self-case-stub",
                    help="baseline group name (default: self-case-stub)")
    ap.add_argument("--tol", type=float, default=5.0, help="total tolerance %%")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--json-out", default=None,
                    help="write the used row (plus percentages) to this JSON file")
    args = ap.parse_args()

    if not os.path.exists(args.dump):
        print(f"ERROR: dump not found: {args.dump}", file=sys.stderr)
        return 2
    rows = parse(args.dump)
    if not rows:
        print("ERROR: no ROICLASS_END line found. Empty dump == end marker not "
              "recognised.\n  Check: (1) -code_api in DYNAMORIO_OPTIONS?  "
              "(2) roi_mark_end reached?  (3) client dumped to the right path?",
              file=sys.stderr)
        return 3
    if len(rows) > 1:
        print(f"WARNING: {len(rows)} ROICLASS_END lines; use the last one. "
              "Expected exactly one per capture.", file=sys.stderr)
    row = rows[-1]

    if args.json_out:
        used = dict(row)
        used["pct"] = {f: round(pct(row[f], row["total"]), 4) for f in FIELDS}
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump({"rows": rows, "used": used}, fh, indent=2, ensure_ascii=False)

    if args.json:
        print(json.dumps({"rows": rows, "used": row}, indent=2, ensure_ascii=False))
        return 0

    print(fmt_table(row))
    if args.baseline:
        base_all = json.load(open(args.baseline, encoding="utf-8"))
        if args.group not in base_all:
            print(f"WARNING: baseline group '{args.group}' absent; groups: "
                  f"{list(base_all)}", file=sys.stderr)
        else:
            print("\n----- baseline comparison (" + args.group + ") -----")
            print("\n".join(compare(row, base_all[args.group], args.tol)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
