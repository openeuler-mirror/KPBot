#!/usr/bin/env python3
# coding=utf-8
import argparse
import csv
import glob
import json
import math
import os
import sys
from collections import defaultdict

DEFAULT_DIR = os.path.join(os.path.expanduser("~"), ".cache", "vllm_topdown")
CYCLES = "r0011"
EVENTS = ("r0011", "r0008", "r1f21", "r001b")
L1_KEYS = ("Frontend_Bound", "Bad_Speculation", "Retiring", "BackEnd_Bound")


def compute_l1(tot: dict):
    """Kunpeng 920G TopDown L1; requires all four events, else not computable."""
    if any(event not in tot for event in EVENTS):
        return None
    cyc, ret = tot.get("r0011", 0), tot.get("r0008", 0)
    fe, spec = tot.get("r1f21", 0), tot.get("r001b", 0)
    denom = 8 * cyc
    if denom <= 0:
        return None
    fe_p = fe / denom * 100.0
    ret_p = ret / denom * 100.0
    bad_p = (spec - ret) / denom * 100.0
    return {
        "Frontend_Bound": fe_p,
        "Bad_Speculation": bad_p,
        "Retiring": ret_p,
        "BackEnd_Bound": 100.0 - fe_p - bad_p - ret_p,
    }


def pct(sorted_vals, p):
    """nearest-rank：ceil(p/100*n)-1，避免 int 截断取到第 k+1 个样本。"""
    if not sorted_vals:
        return 0.0
    k = max(0, min(math.ceil(len(sorted_vals) * p / 100.0) - 1,
                   len(sorted_vals) - 1))
    return sorted_vals[k]


def load(files):
    rows = []
    skipped = 0
    for f in files:
        try:
            fh = open(f)
        except OSError as exc:
            print(f"[!] 跳过不可读文件 {f}: {exc}", file=sys.stderr)
            continue
        with fh:
            for lineno, line in enumerate(fh, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except (json.JSONDecodeError, ValueError):
                    skipped += 1
                    print(f"[!] 跳过 {os.path.basename(f)}:{lineno} 非 JSON 行（可能被截断）",
                          file=sys.stderr)
                    continue
                if not isinstance(r, dict):
                    skipped += 1
                    continue
                counts = r.get("counts")
                r["counts"] = counts if isinstance(counts, dict) else {}
                r["_src"] = os.path.basename(f)
                rows.append(r)
    if skipped:
        print(f"[!] 共跳过 {skipped} 个畸形 JSONL 条目", file=sys.stderr)
    return rows


def report(title, rows):
    tot = defaultdict(int)
    for r in rows:
        counts = r.get("counts") if isinstance(r.get("counts"), dict) else {}
        for k, v in counts.items():
            tot[k] += v
    els = sorted(r.get("elapsed_ms") or 0 for r in rows)
    cyc = sorted((r.get("counts") or {}).get(CYCLES, 0) for r in rows)
    ipc_win = sorted(
        ((r.get("counts") or {}).get("r0008", 0) / (r.get("counts") or {})["r0011"])
        for r in rows if (r.get("counts") or {}).get("r0011", 0) > 0
    )
    print(f"\n== {title} ==  windows={len(rows)}")
    if els and els[-1] > 0:
        print(f"   elapsed_ms : p50={pct(els, 50):8.1f}  p90={pct(els, 90):8.1f}  max={els[-1]:8.1f}")
    print(f"   cycles     : min={cyc[0]:<10d} p50={int(pct(cyc, 50)):<10d} max={cyc[-1]}")
    if ipc_win:
        print(f"   IPC/window : p10={pct(ipc_win, 10):5.2f}  p50={pct(ipc_win, 50):5.2f}  p90={pct(ipc_win, 90):5.2f}")
    if tot.get("r0011", 0) > 0:
        print(f"   IPC(总)    : {tot['r0008'] / tot['r0011']:5.2f}")
    complete = [r for r in rows
                if all(event in (r.get("counts") or {}) for event in EVENTS)]
    if len(complete) != len(rows):
        print(f"   [!] {len(rows) - len(complete)} 窗缺 PMU 事件，TopDown 仅用 {len(complete)} 个完整窗口")
    complete_tot = defaultdict(int)
    for r in complete:
        for k, v in (r.get("counts") or {}).items():
            complete_tot[k] += v
    l1 = compute_l1(dict(complete_tot))
    if l1:
        for k in L1_KEYS:
            print(f"   {k:17s} {l1[k]:6.2f}%")
    else:
        print("   TopDown    : 不可计算（窗口缺 IF_FETCH_BUBBLE/INST_SPEC 等事件；原始计数见下）")
    for e in EVENTS:
        print(f"   total {e}: {tot.get(e, 0)}")


def main():
    ap = argparse.ArgumentParser(description="parse vllm kperf topdown jsonl")
    ap.add_argument("file", nargs="?", help="jsonl 文件；不给则取目录中最新的")
    ap.add_argument("--dir", default=DEFAULT_DIR, help="数据目录 (默认 ~/.cache/vllm_topdown)")
    ap.add_argument("--all", action="store_true", help="聚合目录下全部 jsonl（多 rank）")
    ap.add_argument("--csv", help="额外导出逐窗口明细 CSV")
    ap.add_argument("--prefill-tok", type=int, default=8192)
    ap.add_argument("--decode-tok", type=int, default=16)
    args = ap.parse_args()

    if args.file:
        files = [args.file]
    else:
        files = sorted(
            glob.glob(os.path.join(args.dir, "topdown_pid*.jsonl")),
            key=os.path.getmtime,
        )
        if not files:
            sys.exit(f"no topdown_pid*.jsonl under {args.dir}")
        files = files[-1:] if not args.all else files

    rows = load(files)
    if not rows:
        sys.exit("no records in: " + ", ".join(files))
    sessions = sorted({r.get("session") for r in rows if r.get("session")})
    if len(sessions) > 1:
        keep = sessions[-1]
        dropped = sum(1 for r in rows if r.get("session") != keep)
        rows = [r for r in rows if r.get("session") == keep]
        print(f"[!] 检测到 {len(sessions)} 个采集会话，仅聚合最新 {keep}，丢弃 {dropped} 条旧记录",
              file=sys.stderr)
    elif not sessions:
        print("[!] 记录无 session 字段（旧格式），按文件聚合", file=sys.stderr)
    print("source: " + ", ".join(os.path.basename(f) for f in files))

    report("ALL", rows)

    # 分组: 精确匹配 num_tokens, 只保留干净稳态窗口
    #   PREFILL = num_tokens == 8192 (预算顶满 prefill)
    #   DECODE  = num_tokens == 16   (满 batch decode)
    # 其余(混批/爬坡/尾部)排除, 数量单独打印
    has_tokens = any(r.get("num_tokens") is not None for r in rows)
    if not has_tokens:
        print("\n[!] 数据无 num_tokens 字段（老格式），无法分组；上面为整体统计。")
    else:
        pt, dt = args.prefill_tok, args.decode_tok
        pre = [r for r in rows if r.get("num_tokens") == pt]
        dec = [r for r in rows if r.get("num_tokens") == dt]
        dropped = len(rows) - len(pre) - len(dec)
        print(f"\n分组: prefill= num_tokens=={pt} -> {len(pre)} 窗, "
              f"decode= num_tokens=={dt} -> {len(dec)} 窗, "
              f"排除 {dropped} 窗 (混批/爬坡/尾部)")
        if pre:
            report(f"PREFILL (num_tokens=={pt})", pre)
        else:
            print(f"[!] 没有 num_tokens=={pt} 的窗口")
        if dec:
            report(f"DECODE (num_tokens=={dt})", dec)
        else:
            print(f"[!] 没有 num_tokens=={dt} 的窗口")

    if args.csv:
        with open(args.csv, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["idx", "phase", "num_tokens", "elapsed_ms", "src", "ipc",
                        *EVENTS, *L1_KEYS])
            for r in rows:
                c = r.get("counts") if isinstance(r.get("counts"), dict) else {}
                ipc = (c.get("r0008", 0) / c["r0011"]) if c.get("r0011", 0) > 0 else ""
                l1 = compute_l1(c) or {}
                w.writerow(
                    [r.get("idx"), r.get("phase"), r.get("num_tokens"),
                     r.get("elapsed_ms"), r.get("_src"), round(ipc, 3) if ipc != "" else ""]
                    + [c.get(e, "") for e in EVENTS]
                    + [round(l1.get(k, 0.0), 3) for k in L1_KEYS]
                )
        print(f"\ncsv -> {args.csv}")


if __name__ == "__main__":
    main()
