#!/usr/bin/env python3
import argparse
import glob
import json
import math
import os
import sys
from collections import Counter

DEFAULT_DIR = os.path.join(os.path.expanduser("~"), ".cache", "vllm_topdown")


def pct(vals, p):
    """nearest-rank：ceil(p/100*n)-1，避免 int 截断取到第 k+1 个样本。"""
    if not vals:
        return 0.0
    k = max(0, min(math.ceil(len(vals) * p / 100.0) - 1, len(vals) - 1))
    return vals[k]


def load_rows(path):
    rows = []
    skipped = 0
    with open(path) as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                skipped += 1
                print(f"[!] 跳过 {os.path.basename(path)}:{lineno} 非 JSON 行（可能被截断）",
                      file=sys.stderr)
                continue
            if not isinstance(row, dict):
                skipped += 1
                continue
            counts = row.get("counts")
            row["counts"] = counts if isinstance(counts, dict) else {}
            rows.append(row)
    if skipped:
        print(f"[!] {os.path.basename(path)} 共跳过 {skipped} 个畸形条目", file=sys.stderr)
    return rows


def main():
    ap = argparse.ArgumentParser(description="compare vllm kperf topdown jsonl files")
    ap.add_argument("--dir", default=DEFAULT_DIR,
                    help="数据目录 (默认 ~/.cache/vllm_topdown)")
    ap.add_argument("--decode-tok", type=int, default=16,
                    help="decode 门控 num_tokens (用户 max_num_seqs)")
    ap.add_argument("--prefill-tok", type=int, default=8192,
                    help="prefill 门控 num_tokens (用户 max-num-batched-tokens)")
    args = ap.parse_args()

    files = sorted(glob.glob(os.path.join(args.dir, "topdown_pid*.jsonl")),
                   key=os.path.getmtime)
    if not files:
        print(f"no topdown_pid*.jsonl under {args.dir}")
        return
    for f in files:
        try:
            rows = load_rows(f)
        except OSError as exc:
            print(f"{os.path.basename(f)}: 不可读 ({exc})")
            continue
        if not rows:
            print(f"{os.path.basename(f)}: EMPTY")
            continue
        hist = Counter(r.get("num_tokens") for r in rows)
        top = ", ".join(f"{t}x{c}" for t, c in hist.most_common(5))
        sessions = sorted({r.get("session") for r in rows if r.get("session")})
        sess = sessions[-1] if sessions else "unknown"
        if len(sessions) > 1:
            sess += f" (WARN: mixed {len(sessions)} sessions)"
        print(f"\n== {os.path.basename(f)}  mtime={os.path.getmtime(f):.0f} "
              f"rows={len(rows)} session={sess}")
        print(f"   num_tokens top5: {top}")
        dec = [r for r in rows if r.get("num_tokens") == args.decode_tok]
        pre = [r for r in rows if r.get("num_tokens") == args.prefill_tok]
        if dec:
            els = sorted(r.get("elapsed_ms") or 0 for r in dec)
            cyc = sorted((r.get("counts") or {}).get("r0011", 0) for r in dec)
            ins = sorted((r.get("counts") or {}).get("r0008", 0) for r in dec)
            print(f"   DECODE n={len(dec)}: elapsed p10={pct(els,10):.1f} "
                  f"p50={pct(els,50):.1f} p90={pct(els,90):.1f} max={els[-1]:.1f}")
            print(f"            cycles p10={pct(cyc,10)/1e6:.1f}M p50={pct(cyc,50)/1e6:.1f}M "
                  f"p90={pct(cyc,90)/1e6:.1f}M   inst p50={pct(ins,50)/1e6:.1f}M")
        if pre:
            els = sorted(r.get("elapsed_ms") or 0 for r in pre)
            print(f"   PREFILL n={len(pre)}: elapsed p50={pct(els,50):.1f} p90={pct(els,90):.1f}")
        print(f"   idx range: {rows[0].get('idx')}..{rows[-1].get('idx')} "
              f"(continuous={rows[-1].get('idx',0)-rows[0].get('idx',0)+1 == len(rows)})")


if __name__ == "__main__":
    main()
