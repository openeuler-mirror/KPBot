#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gen_synth_timeline.py — 合成 KVC 速率剖面采集目录（v0 推断格式）

复现锚例量级（供回归与演示，禁止把锚例数字写进交付结论）：
- 时间平均 2.9 MB/s/chip（s_serial, src0，16 芯片）
- 峰值样本 2,634 MB/s（每芯片滑动 1s 窗读数，s_serial）
- 非零样本离散 35–2,634 MB/s（s_conc4 爬升边沿 → s_serial 峰值）
- 单目的聚合封顶 150–180 GB/s（s_conc16/32，4 源节点 × 16 芯片）
- 锯齿 + PFC 节控吻合（s_conc4 波内 2400/1900 交替 + PFC 低桶增量）
- 时钟偏移 +1.5s（chip 时钟 = bench epoch + 1.5，由 WINDOW 标记桥接校正）

产物布局：
  <out>/src0/ … src3/       4 个源节点采集目录（各 16 芯片 chip CSV）
  <out>/srcN/summary.json   每目录窗口总量（交叉对账用）
  <out>/bench_synth.json    bench epoch（压测矩阵产物形态）

负样本注入（回归用）：
  --inject-reset            chip3@src0 在 s_conc4 空闲段注入计数器回跳
  --inject-marker-conflict  src0/chip5.csv 写入同名异界 WINDOW 标记
  --bw-demo <dir>           额外生成一个仅含 bw_timeline.csv 的迷你目录
"""
import argparse
import json
import os
import sys

MIB = 1024.0 * 1024.0

POLL = 0.2
CHIPS = 16
NSRC = 4
CLOCK_OFFSET = 1.5  # chip_ts = bench_epoch + CLOCK_OFFSET

# 窗口（chip 时钟口径）：名称, start, end
WINDOWS = [
    ("s_serial", 1.5, 1812.5),      # 1811 s
    ("s_conc4", 2001.5, 2301.5),    # 300 s
    ("s_conc16", 3001.5, 3301.5),   # 300 s
    ("s_conc32", 4001.5, 4301.5),   # 300 s
]

RATE_SERIAL_PEAK = 2634.0   # MiB/s per chip（锚例峰值样本）
RATE_CONC_SUST = 2500.0     # s_conc16 每芯片持续速率
RATE_CONC32_SUST = 2520.0   # s_conc32（聚合 +0.8% → 封顶判定）


def bench_group(name):
    for n, s, e in WINDOWS:
        if n == name:
            return {
                "name": n,
                "start_epoch": round(s - CLOCK_OFFSET, 3),
                "end_epoch": round(e - CLOCK_OFFSET, 3),
                "wall_s": round(e - s, 3),
            }
    return None


def src0_segments():
    """src0 的 TX 速率分段（其余源节点只有 mega 段）。"""
    segs = []
    # s_serial：2 个 1.0s 突发 @ 2634 MB/s/chip
    for t in (101.5, 1001.5):
        segs.append((t, t + 1.0, RATE_SERIAL_PEAK))
    # s_conc4：4 波，每波 1.6s：0.2 爬升@35 + 锯齿 2400/1900×3 + 0.2 尾@300
    for k in range(4):
        w = 2021.5 + 60.0 * k
        segs += [
            (w, w + 0.2, 35.0),
            (w + 0.2, w + 0.4, 2400.0),
            (w + 0.4, w + 0.6, 1900.0),
            (w + 0.6, w + 0.8, 2400.0),
            (w + 0.8, w + 1.0, 1900.0),
            (w + 1.0, w + 1.2, 2400.0),
            (w + 1.2, w + 1.4, 1900.0),
            (w + 1.4, w + 1.6, 300.0),
        ]
    return segs


def mega_segments(base_list, rate):
    return [(b, b + 6.0, rate) for b in base_list]


CONC16_BASES = (3031.5, 3121.5, 3211.5)
CONC32_BASES = (4031.5, 4121.5, 4211.5)


def dir_segments(dir_idx):
    if dir_idx == 0:
        segs = list(src0_segments())
    else:
        segs = []
    segs += mega_segments(CONC16_BASES, RATE_CONC_SUST)
    segs += mega_segments(CONC32_BASES, RATE_CONC32_SUST)
    return segs


def dir_windows(dir_idx):
    """src0 覆盖全部窗口；src1..3 只覆盖 s_conc16/s_conc32。"""
    if dir_idx == 0:
        return list(WINDOWS)
    return [w for w in WINDOWS if w[0] in ("s_conc16", "s_conc32")]


def pfc_events():
    """(时刻, 帧数)：s_conc4 低桶处 PFC rx 增量，帧计入覆盖该时刻的轮询区间。"""
    evs = []
    for k in range(4):
        w = 2021.5 + 60.0 * k
        evs += [(w + 0.6, 8), (w + 1.0, 8), (w + 1.4, 8)]
    return evs


def integrate(segs, a, b):
    total = 0.0
    for (s0, s1, r) in segs:
        lo, hi = max(s0, a), min(s1, b)
        if hi > lo:
            total += r * (hi - lo) * MIB
    return total


def poll_grid(wins):
    ts = []
    for (_, s, e) in wins:
        n = int(round((e - s) / POLL))
        ts.extend(s + i * POLL for i in range(n + 1))
    return sorted(ts)


def fmt_ts(t):
    return ("%.3f" % t).rstrip("0").rstrip(".")


def emit_chip_csv(path, dir_idx, chip_idx, segs, evs, base, put_markers,
                  inject_reset_at=None):
    grid = poll_grid(dir_windows(dir_idx))
    tx_cum = base
    pk_cum = int(base / 4100.0)
    rx_cum = int(base * 0.001)
    rpk_cum = rx_cum // 590
    pfc_cum = 0
    lines = []
    if put_markers:
        first = fmt_ts(grid[0])
        lines.append("# roce_chip start %s chip=%d interval=%g" % (first, chip_idx, POLL))
        for (n, s, e) in dir_windows(dir_idx):
            lines.append("# WINDOW %s start=%s end=%s" % (n, fmt_ts(s), fmt_ts(e)))
    lines.append("ts,tx_octets,tx_packets,rx_octets,rx_packets,tx_err,rx_err,pfc_tx_frames,pfc_rx_frames")
    prev = None
    for t in grid:
        if prev is None:
            dtx = 0.0
        else:
            dtx = integrate(segs, prev, t)
        tx_cum += dtx
        if inject_reset_at is not None and abs(t - inject_reset_at) < 1e-9:
            tx_cum -= 500_000_000  # 计数器回跳 → 负增量
        dpfc = sum(f for (te, f) in evs if prev is not None and prev < te <= t)
        pfc_cum += dpfc
        pk_cum += int(round(dtx / 4100.0))
        drx = int(dtx * 0.001)
        rx_cum += drx
        rpk_cum += drx // 590
        lines.append(",".join([
            fmt_ts(t), str(int(tx_cum)), str(pk_cum), str(int(rx_cum)),
            str(rpk_cum), "0", "0", "0", str(pfc_cum),
        ]))
        prev = t
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    return int(tx_cum)  # 末值（未用）


def emit_marker_conflict(path):
    """在已生成的 chip5.csv 头部插入一条同名异界 WINDOW 标记。"""
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()
    bad = "# WINDOW s_conc4 start=%s end=%s\n" % (fmt_ts(2001.5), fmt_ts(2311.5))
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(bad + content)


def build_requests():
    reqs = []
    seq = [1]

    def add(group, t0, ttft, usage):
        reqs.append({
            "seq": seq[0], "group": group,
            "t0_epoch": round(t0, 3), "ttft_epoch": round(ttft, 3),
            "ok": True, "usage_tokens": usage,
        })
        seq[0] += 1

    # s_serial：2 个请求（t0 = 100.0 / 1000.0，chip 时钟 101.5/1001.5 起突发）
    add("s_serial", 100.0, 103.5, 13946)
    add("s_serial", 1000.0, 1003.5, 13810)
    # s_conc4：4 波 × 2 请求（bench 波起点 2020+60k）
    for k in range(4):
        wb = 2020.0 + 60.0 * k
        add("s_conc4", wb - 0.1, wb + 1.9, 14100 + k)
        add("s_conc4", wb + 0.1, wb + 2.3, 13900 + k)
    # s_conc16：3 突发（bench [3030,3036]/[3120,3126]/[3210,3216]）× 队列 6/5/5
    for (bs, be), cnt in zip([(3030.0, 3036.0), (3120.0, 3126.0), (3210.0, 3216.0)],
                             (6, 5, 5)):
        for i in range(cnt):
            add("s_conc16", bs - 1.0 + 0.2 * i, be + 0.5 + 0.3 * i, 13950 + i)
    # s_conc32：3 突发（bench [4030,4036]/[4120,4126]/[4210,4216]）× 队列 11/11/10
    for (bs, be), cnt in zip([(4030.0, 4036.0), (4120.0, 4126.0), (4210.0, 4216.0)],
                             (11, 11, 10)):
        for i in range(cnt):
            add("s_conc32", bs - 1.0 + 0.15 * i, be + 0.4 + 0.25 * i, 14000 + i)
    return reqs


def main():
    ap = argparse.ArgumentParser(description="合成 KVC 速率剖面采集目录")
    ap.add_argument("out", help="输出根目录")
    ap.add_argument("--inject-reset", action="store_true")
    ap.add_argument("--inject-marker-conflict", action="store_true")
    ap.add_argument("--bw-demo", metavar="DIR", default=None,
                    help="额外生成仅含 bw_timeline.csv 的迷你目录")
    args = ap.parse_args()

    root = os.path.abspath(args.out)
    os.makedirs(root, exist_ok=True)

    evs = pfc_events()
    for d in range(NSRC):
        dirname = "src%d" % d
        dpath = os.path.join(root, dirname)
        os.makedirs(dpath, exist_ok=True)
        segs = dir_segments(d)
        for c in range(CHIPS):
            base = 1_000_000_000 + c * 17_000_000 + d * 3_000_000
            reset_at = 2050.1 if (args.inject_reset and d == 0 and c == 3) else None
            emit_chip_csv(os.path.join(dpath, "chip%d.csv" % c), d, c, segs, evs,
                          base, put_markers=(c == 0), inject_reset_at=reset_at)
        if args.inject_marker_conflict and d == 0:
            emit_marker_conflict(os.path.join(dpath, "chip5.csv"))
        # summary.json：窗口总量（分段精确积分 → 与差分必然对上）
        win_summary = {}
        for (n, s, e) in dir_windows(d):
            tx = integrate(segs, s, e) * CHIPS
            rx = tx * 0.001
            win_summary[n] = {
                "tx_bytes": int(tx), "rx_bytes": int(rx),
                "duration_s": round(e - s, 3),
            }
        with open(os.path.join(dpath, "summary.json"), "w", encoding="utf-8") as f:
            json.dump({"windows": win_summary}, f, indent=2, ensure_ascii=False)

    bench = {
        "tag": "synth_matrix",
        "groups": [bench_group(n) for (n, _, _) in WINDOWS],
        "requests": build_requests(),
    }
    with open(os.path.join(root, "bench_synth.json"), "w", encoding="utf-8") as f:
        json.dump(bench, f, indent=2, ensure_ascii=False)

    if args.bw_demo:
        bw_dir = os.path.abspath(args.bw_demo)
        os.makedirs(bw_dir, exist_ok=True)
        rows = ["ts,tx_mbps,rx_mbps"]
        t = 10.0
        while t <= 20.0:
            r = 1800.0 if (int(t * 5) % 2 == 0) else 900.0
            rows.append("%s,%.1f,%.1f" % (fmt_ts(t), r, r * 0.001))
            t += 0.2
        with open(os.path.join(bw_dir, "bw_timeline.csv"), "w",
                  encoding="utf-8", newline="\n") as f:
            f.write("\n".join(rows) + "\n")

    print("synthetic collection written to: %s" % root)
    print("  dirs: src0..src%d (%d chips each, poll=%gs)" % (NSRC - 1, CHIPS, POLL))
    print("  bench: %s" % os.path.join(root, "bench_synth.json"))
    if args.inject_reset:
        print("  [negative] counter reset injected @ src0/chip3 t=2050.0")
    if args.inject_marker_conflict:
        print("  [negative] marker conflict injected @ src0/chip5.csv (s_conc4)")
    if args.bw_demo:
        print("  [demo] bw_timeline-only dir: %s" % args.bw_demo)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    main()
