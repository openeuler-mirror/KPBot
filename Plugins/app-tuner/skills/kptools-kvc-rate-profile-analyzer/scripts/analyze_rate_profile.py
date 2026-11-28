#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""analyze_rate_profile.py — KVC 速率剖面与利用率分析器（v0）

输入：一个或多个采集目录（chipN.csv + 全局 WINDOW 标记 + 可选 summary.json，
或仅 bw_timeline.csv），可选 bench epoch JSON（压测矩阵产物形态）。

输出：Markdown 报告（固定 9 节）+ 可选 --json 机器可读结果。

口径铁律：时间平均（总量÷窗口÷芯片数）与峰值样本（最高 1s 窗口读数，标注为
真实峰值的采样下界）必须同时报告；两者数量级差 = 供给间歇度，是结论不是噪声。
"""
import argparse
import glob
import json
import math
import os
import re
import sys

MIB = 1024.0 ** 2
GIB = 1024.0 ** 3

WIN_RE = re.compile(r"^#\s*WINDOW\s+(\S+)\s+start=(.*?)\s+end=(.*)$")
CHIPHDR_RE = re.compile(r"^#\s*roce_chip\s+start\s+(\S+)\s+chip=(\d+)\s+interval=([\d.]+)")
TS_DT_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

DEFAULT_COLUMNS = ["ts", "tx_octets", "tx_packets", "rx_octets", "rx_packets",
                   "tx_err", "rx_err", "pfc_tx_frames", "pfc_rx_frames"]


def parse_ts(s):
    s = s.strip().strip(",")
    try:
        return float(s)
    except ValueError:
        pass
    if TS_DT_RE.match(s):
        import datetime
        return datetime.datetime.strptime(s, "%Y-%m-%d %H:%M:%S").timestamp()
    return None


class Interval(object):
    __slots__ = ("t0", "t1", "dtx", "drx", "rate")

    def __init__(self, t0, t1, dtx, drx):
        self.t0, self.t1, self.dtx, self.drx = t0, t1, dtx, drx
        self.rate = dtx / (t1 - t0) / MIB if t1 > t0 else 0.0


class ChipSeries(object):
    def __init__(self, dirname, idx, path):
        self.dirname = dirname
        self.idx = idx
        self.path = path
        self.ts, self.tx, self.rx = [], [], []
        self.pfc_rx, self.pfc_tx = [], []
        self.err = []
        self.has_pfc = True
        self.has_err = True

    def rows(self):
        return len(self.ts)


class DirData(object):
    def __init__(self, name, path):
        self.name = name
        self.path = path
        self.chips = {}          # idx -> ChipSeries
        self.summary = None
        self.notes = []
        self.aggregate_only = False


def load_chip_file(path, dirname, chip_idx, markers, conflicts, unknown_cols):
    cs = ChipSeries(dirname, chip_idx, path)
    colmap = None
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.rstrip("\r\n")
            if not line.strip():
                continue
            if line.startswith("#"):
                m = WIN_RE.match(line)
                if m:
                    name = m.group(1)
                    s, e = parse_ts(m.group(2)), parse_ts(m.group(3))
                    if s is None or e is None or e <= s:
                        conflicts.append((dirname, name, line, "unparsable"))
                        continue
                    if name in markers:
                        if abs(markers[name][0] - s) > 1e-6 or abs(markers[name][1] - e) > 1e-6:
                            conflicts.append((dirname, name, line, "bounds differ"))
                    else:
                        markers[name] = (s, e)
                continue
            first = line.split(",")[0].strip()
            if colmap is None and parse_ts(first) is None:
                # 列头行
                names = [c.strip() for c in line.split(",")]
                if "ts" in names:
                    colmap = {}
                    for i, n in enumerate(names):
                        colmap[n] = i
                    for n in names:
                        if n not in DEFAULT_COLUMNS:
                            unknown_cols.add("%s:%s" % (dirname, n))
                    if "pfc_rx_frames" not in names or "pfc_tx_frames" not in names:
                        cs.has_pfc = False
                    if "tx_err" not in names or "rx_err" not in names:
                        cs.has_err = False
                continue
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 5:
                continue
            t = parse_ts(parts[0])
            if t is None:
                continue

            def col(name, default=0):
                if colmap is None:
                    i = DEFAULT_COLUMNS.index(name)
                    return int(parts[i]) if i < len(parts) else default
                i = colmap.get(name)
                return int(parts[i]) if (i is not None and i < len(parts)) else default

            cs.ts.append(t)
            cs.tx.append(col("tx_octets"))
            cs.rx.append(col("rx_octets"))
            cs.pfc_tx.append(col("pfc_tx_frames"))
            cs.pfc_rx.append(col("pfc_rx_frames"))
            cs.err.append(col("tx_err") + col("rx_err"))
    return cs


def load_bw_timeline(path, dirname):
    """bw_timeline.csv（v0 推断格式）：ts[,chip],tx_mbps[,rx_mbps]。
    无 chip 列 → 聚合-only（每芯片口径降级）。速率为读数，相邻读数均分构造区间。"""
    rows = []
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        header = None
        for raw in f:
            line = raw.rstrip("\r\n").strip()
            if not line or line.startswith("#"):
                continue
            parts = [p.strip() for p in line.split(",")]
            if header is None:
                header = parts
                continue
            t = parse_ts(parts[0])
            if t is None:
                continue
            rows.append((t, parts))
    chips = {}
    aggregate_only = (header is not None and "chip" not in [h.lower() for h in header])
    for (t, parts) in rows:
        if aggregate_only:
            idx = -1
            txr = float(parts[1]) if len(parts) > 1 else 0.0
        else:
            ci = [h.lower() for h in header].index("chip")
            idx = int(float(parts[ci]))
            ti = [h.lower() for h in header].index("tx_mbps")
            txr = float(parts[ti])
            if idx < 0:
                # chip=-1 与无 chip 列同义：聚合-only
                idx = -1
        if idx not in chips:
            chips[idx] = []
        chips[idx].append((t, txr))
    if -1 in chips:
        if any(k >= 0 for k in chips):
            # 混合了聚合行与逐芯片行：聚合行会与逐芯片行重复计入，丢弃聚合行
            del chips[-1]
        else:
            # 只有 chip=-1 行：与无 chip 列同义，聚合-only
            aggregate_only = True
    out = {}
    for idx, samples in chips.items():
        samples.sort()
        cs = ChipSeries(dirname, idx, path)
        prev_t, prev_r = None, None
        cum = 0.0
        cs.ts.append(samples[0][0])
        cs.tx.append(0)
        cs.rx.append(0)
        cs.pfc_rx.append(0)
        cs.pfc_tx.append(0)
        cs.err.append(0)
        for (t, r) in samples[1:]:
            dt = t - samples[0][0] if prev_t is None else t - prev_t
            rate = (r + (prev_r if prev_r is not None else r)) / 2.0
            cum += rate * dt * MIB
            cs.ts.append(t)
            cs.tx.append(int(cum))
            cs.rx.append(0)
            cs.pfc_rx.append(0)
            cs.pfc_tx.append(0)
            cs.err.append(0)
            prev_t = t
            prev_r = r
        out[idx] = cs
    return out, aggregate_only


def load_collection(dirs):
    all_dirs = []
    markers = {}
    conflicts = []
    unknown_cols = set()
    for d in dirs:
        dd = DirData(os.path.basename(os.path.normpath(d)), os.path.abspath(d))
        chip_files = sorted(glob.glob(os.path.join(d, "chip*.csv")))
        if chip_files:
            for path in chip_files:
                m = re.search(r"chip(\d+)\.csv$", os.path.basename(path))
                idx = int(m.group(1)) if m else len(dd.chips)
                dd.chips[idx] = load_chip_file(path, dd.name, idx, markers,
                                               conflicts, unknown_cols)
        elif os.path.exists(os.path.join(d, "bw_timeline.csv")):
            chips, agg_only = load_bw_timeline(os.path.join(d, "bw_timeline.csv"), dd.name)
            dd.chips = chips
            dd.aggregate_only = agg_only
            if agg_only:
                dd.notes.append("bw_timeline 为聚合-only（无 chip 列），每芯片口径降级（每芯片列实为聚合值，禁用）")
        else:
            dd.notes.append("目录内无 chipN.csv / bw_timeline.csv，跳过")
            continue
        sp = os.path.join(d, "summary.json")
        if os.path.exists(sp):
            try:
                with open(sp, "r", encoding="utf-8") as f:
                    dd.summary = json.load(f)
            except Exception:
                dd.summary = None
                dd.notes.append("summary.json 解析失败")
        all_dirs.append(dd)
    return all_dirs, markers, list(conflicts), unknown_cols


def chip_intervals(cs):
    """相邻行差分 → 区间序列；负增量 = 计数器复位（记录并丢弃该区间）。"""
    ints, resets = [], []
    for i in range(1, len(cs.ts)):
        t0, t1 = cs.ts[i - 1], cs.ts[i]
        dt = t1 - t0
        if dt <= 0:
            continue
        dtx = cs.tx[i] - cs.tx[i - 1]
        drx = cs.rx[i] - cs.rx[i - 1]
        dpfc = (cs.pfc_rx[i] - cs.pfc_rx[i - 1]) if cs.has_pfc else 0
        if dtx < 0 or drx < 0 or dpfc < 0:
            resets.append((t1, cs.dirname, cs.idx))
            continue
        if dtx == 0 and drx == 0:
            ints.append(Interval(t0, t1, 0.0, 0.0))
        else:
            ints.append(Interval(t0, t1, dtx, drx))
    return ints, resets


def window_span(ws, we, n_chips, intervals_by_chip):
    """窗口总量（家族基线口径：这里区间已按行差分，窗口总量=区间积分）。"""
    tot = 0.0
    for (idx, ints) in intervals_by_chip.items():
        for iv in ints:
            lo, hi = max(iv.t0, ws), min(iv.t1, we)
            if hi > lo:
                tot += iv.dtx * (hi - lo) / (iv.t1 - iv.t0)
    return tot


def bucket_bytes(intervals, ws, we, B):
    n = int(math.ceil((we - ws) / B - 1e-9))
    if n <= 0:
        return [], []
    bts = [0.0] * n
    durs = []
    for k in range(n):
        d = min(B, we - (ws + k * B))
        durs.append(max(d, 1e-9))
    for iv in intervals:
        a, b = max(iv.t0, ws), min(iv.t1, we)
        if b <= a:
            continue
        rate = iv.dtx / (iv.t1 - iv.t0)
        k0 = max(0, int(math.floor((a - ws) / B - 1e-9)))
        k1 = min(n - 1, int(math.ceil((b - ws) / B + 1e-9)) - 1)
        for k in range(k0, k1 + 1):
            lo = max(a, ws + k * B)
            hi = min(b, ws + (k + 1) * B)
            if hi > lo:
                bts[k] += rate * (hi - lo)
    return bts, durs


def sliding_peak(bts, durs, k):
    """k 个连续桶为一窗的滑动峰值速率（bytes/dur）。窗短于 k 桶时取最高单桶速率（口径注明）。"""
    n = len(bts)
    if n == 0:
        return None
    if n < k:
        return max((b / d if d > 0 else 0.0) for b, d in zip(bts, durs))
    cur = sum(bts[:k])
    curd = sum(durs[:k])
    best = cur / curd
    for i in range(1, n - k + 1):
        cur += bts[i + k - 1] - bts[i - 1]
        curd += durs[i + k - 1] - durs[i - 1]
        r = cur / curd if curd > 0 else 0.0
        if r > best:
            best = r
    return best


def bytes_between(intervals, a, b, attr="dtx"):
    tot = 0.0
    for iv in intervals:
        lo, hi = max(iv.t0, a), min(iv.t1, b)
        if hi > lo:
            tot += getattr(iv, attr) * (hi - lo) / (iv.t1 - iv.t0)
    return tot


def chip_burst_runs(intervals, thr, gap_tol):
    runs = []
    for iv in intervals:
        if iv.rate < thr:
            continue
        if runs and (iv.t0 - runs[-1][1]) <= gap_tol + 1e-9:
            if iv.t1 > runs[-1][1]:
                runs[-1][1] = iv.t1
        else:
            runs.append([iv.t0, iv.t1])
    return runs


def merge_intervals(ivs, gap_tol):
    ivs = sorted(ivs)
    out = []
    for (a, b) in ivs:
        if out and (a - out[-1][1]) <= gap_tol + 1e-9:
            if b > out[-1][1]:
                out[-1][1] = b
        else:
            out.append([a, b])
    return out


def percentile(sorted_vals, p):
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    x = p / 100.0 * (len(sorted_vals) - 1)
    lo = int(math.floor(x))
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = x - lo
    return sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac


def fmt_m(v, unit="MB/s"):
    if v is None:
        return "-"
    if unit == "GB/s" and v is not None:
        return "%.1f GB/s" % (v * MIB / GIB)
    return "%.1f MB/s" % v


def fmt_gib(v_bytes):
    return "%.1f GB" % (v_bytes / GIB)


def main():
    ap = argparse.ArgumentParser(description="KVC 速率剖面与利用率分析器")
    ap.add_argument("dirs", nargs="+", help="采集目录（可多个：每目录一个源节点）")
    ap.add_argument("-o", "--out", default=None, help="Markdown 报告输出路径")
    ap.add_argument("--json", dest="json_out", default=None, help="机器可读结果输出路径")
    ap.add_argument("--bench", default=None, help="bench epoch JSON（缺省时在首个目录找 bench_*.json）")
    ap.add_argument("--burst-threshold-mbps", type=float, default=300.0,
                    help="突发阈值（每芯片 MB/s，默认 300）")
    ap.add_argument("--burst-gap-s", type=float, default=0.6,
                    help="突发段合并间隙容忍（秒，默认 0.6）")
    ap.add_argument("--bucket-s", type=float, default=0.2, help="桶剖面大小（秒，默认 0.2）")
    ap.add_argument("--peak-window-s", type=float, default=1.0,
                    help="峰值样本窗口（秒，默认 1.0）")
    ap.add_argument("--link-capacity-gbps", type=float, default=None,
                    help="每芯片链路能力（Gbps，规格口径）；不给则利用率节降级")
    ap.add_argument("--link-caliber", default=None, help="链路能力口径声明（必填当给能力时）")
    ap.add_argument("--dest-caliber", default="聚合口径（Σ全部输入目录全部芯片）",
                    help="聚合/封顶口径声明")
    ap.add_argument("--nonzero-floor-mbps", type=float, default=1.0,
                    help="非零样本判定下限（MB/s）")
    ap.add_argument("--cap-growth-pct", type=float, default=3.0,
                    help="封顶判定增长阈值（%%，默认 3）")
    args = ap.parse_args()

    degradations = []
    dirs_data, markers, conflicts, unknown_cols = load_collection(args.dirs)
    dirs_data = [d for d in dirs_data if d.chips]
    if not dirs_data:
        print("错误：没有任何可用输入目录", file=sys.stderr)
        sys.exit(2)
    for d in dirs_data:
        degradations.extend(d.notes)

    # ---- 全局窗口 ----
    windows = sorted(markers.items(), key=lambda kv: kv[1][0])
    if not windows:
        tmin = min(cs.ts[0] for d in dirs_data for cs in d.chips.values())
        tmax = max(cs.ts[-1] for d in dirs_data for cs in d.chips.values())
        windows = [("整文件", (tmin, tmax))]
        degradations.append("无 WINDOW 标记 → 降级为整文件单窗口（口径变宽，含窗口外流量）")
    win_list = [(n, s, e) for (n, (s, e)) in windows]
    if conflicts:
        degradations.append("WINDOW 标记同名异界 %d 处（取首见口径，涉及窗口结论降级）" % len(conflicts))

    # ---- 每芯片区间序列 + 复位检测 ----
    intervals = {}   # dirname -> chip idx -> [Interval]
    resets = []
    for d in dirs_data:
        intervals[d.name] = {}
        for (idx, cs) in d.chips.items():
            ints, rst = chip_intervals(cs)
            intervals[d.name][idx] = ints
            resets.extend(rst)
    if resets:
        for (t, dn, ci) in resets:
            hit = [n for (n, s, e) in win_list if s <= t <= e]
            degradations.append("计数器复位：%s/chip%d @t=%.1f（窗口 %s 结论降级）"
                                % (dn, ci, t, ",".join(hit) or "?"))

    # ---- 采样粒度 ----
    all_dts = [iv.t1 - iv.t0 for d in dirs_data for ints in intervals[d.name].values()
               for iv in ints]
    all_dts.sort()
    median_dt = percentile(all_dts, 50) if all_dts else None
    # 窗口间长间隙段（如采集重启/窗口空档）不算采样点，否则一个 189s 间隙只记 1 个零样本、
    # 与逐 0.2s 的零样本口径不一致，非零占比会被灌水
    gap_thr = (10.0 * median_dt) if median_dt else None
    n_gap_excluded = 0
    if gap_thr:
        n_gap_excluded = sum(1 for dt in all_dts if dt > gap_thr)
    B = args.bucket_s
    if median_dt and median_dt > B + 1e-9:
        B = round(median_dt, 3)
        degradations.append("轮询间隔（中位 %.2gs）大于桶宽 → 桶剖面降级为 %gs" % (median_dt, B))
    W = args.peak_window_s
    k_win = max(1, int(round(W / B))) if B > 0 else 1
    W_eff = k_win * B
    if abs(W_eff - W) > 1e-9:
        degradations.append("峰值窗口 %.1gs 非桶宽整数倍 → 实际按 %.1gs 计算" % (W, W_eff))

    # ---- 桶序列 / 峰值 / 窗口总量 ----
    win_stats = []          # {dir,window,dur,tx_bytes,rx_bytes,agg_rate,per_chip_avg,per_chip_peak,interm}
    peak_global = {"per_chip": 0.0, "where": None, "agg": 0.0, "where_dir": None, "where_window": None}
    bucket_store = {}       # (dir,window) -> (agg_bts, agg_durs, per_chip_bts {idx: bts})
    for (wn, ws, we) in win_list:
        for d in dirs_data:
            n_chips = len(d.chips)
            agg_bts, agg_durs = None, None
            per_chip_bts = {}
            tot_tx = 0.0
            tot_rx = 0.0
            per_chip_peak = None
            has_rows = False
            for (idx, ints) in intervals[d.name].items():
                for iv in ints:
                    if iv.t0 < we and iv.t1 > ws:
                        has_rows = True
                        break
                bts, durs = bucket_bytes(ints, ws, we, B)
                if not bts:
                    per_chip_bts[idx] = ([], [])
                    continue
                per_chip_bts[idx] = (bts, durs)
                pk = sliding_peak(bts, durs, k_win)
                if pk is not None and (per_chip_peak is None or pk > per_chip_peak):
                    per_chip_peak = pk
                tot_tx += sum(bts)
                tot_rx += bytes_between(ints, ws, we, attr="drx")
            # 聚合
            any_bts = any(len(v[0]) for v in per_chip_bts.values())
            if any_bts:
                n = max(len(v[0]) for v in per_chip_bts.values())
                agg_bts = [0.0] * n
                for (idx, (bts, durs)) in per_chip_bts.items():
                    for i, v in enumerate(bts):
                        agg_bts[i] += v
                agg_durs = [min(B, we - (ws + i * B)) for i in range(n)]
                agg_durs = [max(x, 1e-9) for x in agg_durs]
            dur = we - ws
            agg_rate = tot_tx / dur if dur > 0 else 0.0
            per_chip_avg = tot_tx / dur / n_chips if (dur > 0 and n_chips) else 0.0
            agg_pk = sliding_peak(agg_bts, agg_durs, k_win) if agg_bts else None
            interm = (per_chip_peak / per_chip_avg) if (per_chip_peak and per_chip_avg > 1e-9) else None
            if d.aggregate_only:
                # 聚合-only 目录：每芯片列是聚合值冒名，置空防误用
                per_chip_avg_val = None
                per_chip_peak_val = None
                interm = None
            else:
                per_chip_avg_val = per_chip_avg / MIB
                per_chip_peak_val = (per_chip_peak / MIB) if per_chip_peak else None
            win_stats.append({
                "dir": d.name, "window": wn, "start": ws, "end": we,
                "dur_s": round(dur, 3), "tx_bytes": round(tot_tx, 1),
                "rx_bytes": round(tot_rx, 1),
                "tx_gib": tot_tx / GIB, "rx_gib": tot_rx / GIB,
                "agg_avg_mibs": agg_rate / MIB,
                "per_chip_avg_mibs": per_chip_avg_val,
                "per_chip_peak_mibs": per_chip_peak_val,
                "agg_peak_mibs": (agg_pk / MIB) if agg_pk else None,
                "intermittency": interm,
                "has_rows": has_rows,
            })
            bucket_store[(d.name, wn)] = (agg_bts, agg_durs, per_chip_bts, ws, we)
            if per_chip_peak is not None and not d.aggregate_only \
                    and per_chip_peak / MIB > peak_global["per_chip"]:
                peak_global["per_chip"] = per_chip_peak / MIB
                peak_global["where"] = "%s @ %s" % (d.name, wn)
                peak_global["where_dir"] = d.name
                peak_global["where_window"] = wn

    # 全目录聚合桶 → 每窗口聚合峰值
    win_agg_peak = {}
    for (wn, ws, we) in win_list:
        n = 0
        for d in dirs_data:
            key = (d.name, wn)
            if key in bucket_store and bucket_store[key][0]:
                n = max(n, len(bucket_store[key][0]))
        if n == 0:
            continue
        agg = [0.0] * n
        for d in dirs_data:
            key = (d.name, wn)
            if key in bucket_store and bucket_store[key][0]:
                for i, v in enumerate(bucket_store[key][0]):
                    agg[i] += v
        durs = [min(B, we - (ws + i * B)) for i in range(n)]
        durs = [max(x, 1e-9) for x in durs]
        pk = sliding_peak(agg, durs, k_win)
        if pk is not None:
            win_agg_peak[wn] = pk / MIB
            if pk / MIB > peak_global["agg"]:
                peak_global["agg"] = pk / MIB

    # ---- 突发检测 ----
    bursts_by_win = {}   # window -> list of per-dir burst dicts
    for (wn, ws, we) in win_list:
        for d in dirs_data:
            runs_all = []
            active = {}
            for (idx, ints) in intervals[d.name].items():
                # 不过滤跨窗边界的区间：chip_burst_runs 在全区间上跑，之后裁剪到窗口内
                # （预过滤会把跨越窗口边界的突发整段丢掉）
                runs = chip_burst_runs(ints, args.burst_threshold_mbps, args.burst_gap_s)
                runs = [[max(a, ws), min(b, we)] for (a, b) in runs if min(b, we) > max(a, ws)]
                if runs:
                    active[idx] = runs
                    runs_all.extend(runs)
            if not runs_all:
                continue
            merged = merge_intervals(runs_all, args.burst_gap_s)
            key = (d.name, wn)
            (agg_bts, agg_durs, per_chip_bts, _, _) = bucket_store.get(key, (None, None, None, ws, we))
            blist = []
            for (a, b) in merged:
                vol = 0.0
                for (idx, ints) in intervals[d.name].items():
                    vol += bytes_between(ints, a, b)
                pk = None
                if agg_bts:
                    k0 = int(math.floor((a - ws) / B + 1e-9))
                    k1 = int(math.ceil((b - ws) / B + 1e-9))
                    sub = agg_bts[max(0, k0):min(len(agg_bts), k1)]
                    subd = agg_durs[max(0, k0):min(len(agg_durs), k1)]
                    if sub:
                        kk = min(k_win, len(sub))
                        pk = sliding_peak(sub, subd, kk)
                n_act = len(active)
                blist.append({
                    "t0": round(a, 3), "t1": round(b, 3),
                    "dur_s": round(b - a, 3),
                    "agg_bytes": round(vol, 1),
                    "agg_mean_mibs": vol / (b - a) / MIB if b > a else 0.0,
                    "agg_peak_mibs": (pk / MIB) if pk else None,
                    "chips_active": n_act, "chips_total": len(d.chips),
                })
            bursts_by_win.setdefault(wn, []).append({"dir": d.name, "window": wn, "bursts": blist})

    # ---- 锯齿 + PFC ----
    # PFC idle 的口径：窗口内非突发时段的 PFC 增量 = 窗口总量 − 全部突发窗增量之和
    # （不能拿"总量 − 单个突发"当 idle——那会把其他突发的 PFC 记成 idle）
    sawtooth = []
    for wn, dlist in bursts_by_win.items():
        for bd in dlist:
            d = next(x for x in dirs_data if x.name == bd["dir"])
            ws_, we_ = next((s, e) for (n, s, e) in win_list if n == wn)
            tot = 0
            burst_sum = 0
            per_burst = []
            for bw in bd["bursts"]:
                bsum = 0
                for (idx, cs) in d.chips.items():
                    for i in range(1, len(cs.ts)):
                        if bw["t0"] < cs.ts[i] <= bw["t1"]:
                            dp = cs.pfc_rx[i] - cs.pfc_rx[i - 1]
                            if dp > 0:
                                bsum += dp
                per_burst.append(bsum)
                burst_sum += bsum
            for (idx, cs) in d.chips.items():
                for i in range(1, len(cs.ts)):
                    if ws_ < cs.ts[i] <= we_:
                        dp = cs.pfc_rx[i] - cs.pfc_rx[i - 1]
                        if dp > 0:
                            tot += dp
            for bw, bsum in zip(bd["bursts"], per_burst):
                sawtooth.append({
                    "dir": bd["dir"], "window": wn, "burst_t0": bw["t0"],
                    "pfc_rx_burst": bsum, "pfc_rx_idle": max(0, tot - burst_sum),
                    "_bw": bw, "_d": d, "_ws": ws_, "_we": we_,
                })
    # 逐突发计算锯齿评分与判读
    for s in sawtooth:
        bw, d, ws_, we_ = s.pop("_bw"), s.pop("_d"), s.pop("_ws"), s.pop("_we")
        wn = s["window"]
        key = (s["dir"], wn)
        (agg_bts, agg_durs, _, _, _) = bucket_store.get(key, (None, None, None, None, None))
        score = None
        if agg_bts:
            k0 = max(0, int(math.floor((bw["t0"] - ws_) / B + 1e-9)))
            k1 = min(len(agg_bts), int(math.ceil((bw["t1"] - ws_) / B + 1e-9)))
            rates = [agg_bts[i] / agg_durs[i] / MIB for i in range(k0, k1)]
            if len(rates) >= 3:
                mean_r = sum(rates) / len(rates)
                amp = 0.1 * mean_r
                ds = [rates[i + 1] - rates[i] for i in range(len(rates) - 1)]
                qual = [i for i in range(len(ds)) if abs(ds[i]) >= amp]
                pairs = [i for i in qual if (i + 1) in qual]
                alt = [i for i in pairs if ds[i] * ds[i + 1] < 0]
                score = (len(alt) / len(pairs)) if pairs else 0.0
        flagged = score is not None and score >= 0.25
        if flagged and s["pfc_rx_burst"] > 5 * max(s["pfc_rx_idle"], 1):
            verdict = "锯齿与 PFC 节控吻合"
        elif flagged and not any(c.has_pfc for c in d.chips.values()):
            verdict = "锯齿存在，PFC 列缺失无法交叉"
        elif flagged:
            verdict = "锯齿存在，PFC 无伴随增量"
        else:
            verdict = "无明显锯齿"
        s["score"] = round(score, 3) if score is not None else None
        s["flagged"] = flagged
        s["verdict"] = verdict

    # ---- bench 对齐与请求归属 ----
    bench = {"provided": False, "offset_s": None, "offset_detail": [], "attributions": []}
    bench_path = args.bench
    if not bench_path:
        cands = sorted(glob.glob(os.path.join(args.dirs[0], "bench_*.json")))
        bench_path = cands[0] if cands else None
    if bench_path and os.path.exists(bench_path):
        try:
            with open(bench_path, "r", encoding="utf-8") as f:
                bj = json.load(f)
            bench["provided"] = True
            groups = bj.get("groups", [])
            requests = bj.get("requests", [])
            offsets = {}
            for g in groups:
                wn = g.get("name")
                wm = markers.get(wn)
                if wm:
                    off_s = wm[0] - float(g["start_epoch"])
                    off_e = wm[1] - float(g["end_epoch"])
                    if abs(off_s - off_e) <= 1.0:
                        offsets[wn] = (off_s + off_e) / 2.0
                        bench["offset_detail"].append(
                            "%s: 偏移 %+.2fs（首末双端一致）" % (wn, offsets[wn]))
                    else:
                        offsets[wn] = off_s
                        bench["offset_detail"].append(
                            "%s: 首末偏移不一致（%.2f/%.2f），取首端" % (wn, off_s, off_e))
                        degradations.append("时钟桥 %s 首末不一致，请求归属精度降级" % wn)
            if requests and not offsets:
                degradations.append("无 WINDOW↔bench 组同名桥接 → 请求归属按零偏移（未校时钟，归属可能整体漂移）")
            by_group = {}
            for r in requests:
                by_group.setdefault(r.get("group"), []).append(r)
            for gname, rs in by_group.items():
                rs.sort(key=lambda r: float(r["t0_epoch"]))
                off = offsets.get(gname, 0.0)
                for i, r in enumerate(rs):
                    t0c = float(r["t0_epoch"]) + off
                    t1c = float(r["ttft_epoch"]) + off
                    vol = 0.0
                    cov_dur = 0.0
                    nbur = 0
                    my_bursts = []
                    for bd in bursts_by_win.get(gname, []):
                        for bwin in bd["bursts"]:
                            ov = min(bwin["t1"], t1c) - max(bwin["t0"], t0c)
                            if ov > 0:
                                nbur += 1
                                cov_dur += ov
                                my_bursts.append(bwin)
                    for d in dirs_data:
                        for (idx, ints) in intervals[d.name].items():
                            vol += bytes_between(ints, t0c, t1c)
                    nxt = rs[i + 1] if i + 1 < len(rs) else None
                    period = (float(nxt["t0_epoch"]) - float(r["t0_epoch"])) if nxt else None
                    gap = None
                    if my_bursts:
                        # 本请求最后一个突发结束 → 下一突发（> ttft，必属后续请求）的间隔
                        last_end = max(b["t1"] for b in my_bursts)
                        nxt_first = None
                        for bd in bursts_by_win.get(gname, []):
                            for bwin in bd["bursts"]:
                                if bwin["t0"] > t1c - 1e-9 and (nxt_first is None or bwin["t0"] < nxt_first):
                                    nxt_first = bwin["t0"]
                        if nxt_first is not None and nxt_first > last_end:
                            gap = nxt_first - last_end
                    bench["attributions"].append({
                        "seq": r.get("seq"), "group": gname,
                        "t0_chip": round(t0c, 3), "ttft_chip": round(t1c, 3),
                        "bursts": nbur, "covered_burst_s": round(cov_dur, 3),
                        "volume_gib": round(vol / GIB, 3),
                        "ok": r.get("ok"),
                        "request_period_s": round(period, 3) if period is not None else None,
                        "inter_burst_gap_s": round(gap, 3) if gap is not None else None,
                    })
            if offsets:
                bench["offset_s"] = round(sum(offsets.values()) / len(offsets), 3)
        except Exception as ex:
            bench["provided"] = False
            degradations.append("bench JSON 解析失败：%s" % ex)
    else:
        degradations.append("无 bench epoch → 突发窗无法归属到请求（突发表仍给出，归属列降级）")

    # ---- 利用率 ----
    util = {"provided": False}
    if args.link_capacity_gbps is not None:
        if not args.link_caliber:
            degradations.append("给了链路能力但未给口径声明 → 利用率节降级（口径是结论的一部分）")
        else:
            cap_mibs = args.link_capacity_gbps * 1e9 / 8.0 / MIB
            total_chips = sum(len(d.chips) for d in dirs_data)
            util = {
                "provided": True,
                "caliber": args.link_caliber,
                "capacity_per_chip_mibs": round(cap_mibs, 1),
                "capacity_note": "换算：%g Gbps ×1e9/8/2^20 = %.1f MB/s（二进制）" % (args.link_capacity_gbps, cap_mibs),
                "per_chip_peak_util": peak_global["per_chip"] / cap_mibs if cap_mibs else None,
                "per_chip_peak_at": peak_global["where"],
                "agg_peak_util": peak_global["agg"] / (cap_mibs * total_chips) if (cap_mibs and total_chips) else None,
                "per_window": [
                    {"window": ws_["window"], "dir": ws_["dir"],
                     "per_chip_peak_util": (ws_["per_chip_peak_mibs"] / cap_mibs) if ws_["per_chip_peak_mibs"] else None}
                    for ws_ in win_stats
                ],
            }
    else:
        degradations.append("未提供链路能力与口径 → 利用率节降级为仅速率（禁止猜分母）")

    # ---- 封顶点 ----
    cap = {"provided": False}
    ordered_wins = [(n, win_agg_peak.get(n)) for (n, s, e) in win_list]
    ordered_vals = [(n, v) for (n, v) in ordered_wins if v is not None]
    if ordered_vals:
        gmax = max(v for (_, v) in ordered_vals)
        thr = gmax * (1 - args.cap_growth_pct / 100.0)
        capped_at = None
        for (n, v) in ordered_vals:
            if v >= thr:
                capped_at = n
                break
        cap = {
            "provided": True,
            "per_window_agg_peak_gibs": [
                {"window": n, "agg_peak_gibs": round(v * MIB / GIB, 2)} for (n, v) in ordered_vals
            ],
            "global_agg_peak_gibs": round(gmax * MIB / GIB, 2),
            "capped_at": capped_at,
            "dest_caliber": args.dest_caliber,
            "note": "封顶判定假设窗口序 = 供给递增档（bench 矩阵）；否则本表仅作各窗口聚合峰值参考",
        }
        if util.get("provided") and capped_at:
            # 源端出口分口径：封顶窗口内"每芯片"峰值（不是聚合峰值——分母口径必须同层）
            pc_peak = None
            for x in win_stats:
                if x["window"] == capped_at and x["per_chip_peak_mibs"]:
                    pc_peak = max(pc_peak or 0.0, x["per_chip_peak_mibs"])
            pc_util = (pc_peak / util["capacity_per_chip_mibs"]) if pc_peak else None
            cap["per_chip_peak_mibs_at_cap"] = pc_peak
            cap["per_chip_peak_util_at_cap"] = pc_util
            # 判别据（区分"共享收口"与"源端每 die 限幅"两个假设）：
            # 单源（少量芯片在传）窗口的每芯片峰值 vs 封顶窗口的每芯片峰值。
            # 显著更高 → 多源齐发时每芯片被压 → 支持共享收口；基本不变 → 支持源端限幅。
            ordered_names = [n for (n, _) in ordered_vals]
            if ordered_names.index(capped_at) > 0:
                solo_peak = None
                for x in win_stats:
                    if x["window"] != capped_at and x["window"] in ordered_names[:ordered_names.index(capped_at)] \
                            and x["per_chip_peak_mibs"]:
                        solo_peak = max(solo_peak or 0.0, x["per_chip_peak_mibs"])
                if solo_peak and pc_peak:
                    ratio = solo_peak / pc_peak
                    cap["solo_vs_cap_per_chip_peak_ratio"] = round(ratio, 3)
                    if ratio >= 1.15:
                        cap["discriminator"] = (
                            "判别据：单源突发每芯片峰值 %s vs 封顶档 %s（比值 %.2f，≥1.15）——"
                            "多源齐发时每芯片速率被压 → 支持共享收口（交换网/汇聚路径）判读"
                            % (fmt_m(solo_peak), fmt_m(pc_peak), ratio))
                    else:
                        cap["discriminator"] = (
                            "判别据：单源突发每芯片峰值 %s vs 封顶档 %s（比值 %.2f，<1.15）——"
                            "每芯片速率不随源数变化 → 不排除源端每 die 限幅（发送端 pacing/shaper），"
                            "需目的侧或交换机侧证据区分，共享交换网结论降级为并列假设"
                            % (fmt_m(solo_peak), fmt_m(pc_peak), ratio))
            if pc_util is not None and pc_util < 0.5:
                cap["location_reading"] = (
                    "源端出口分口径峰值利用率 %.1f%%（每芯片 %s，有明显余量），而聚合封顶于 %.1f GB/s "
                    "→ 瓶颈在共享交换网，不在网卡/端点（口径：%s）%s"
                    % (pc_util * 100, fmt_m(pc_peak),
                       gmax * MIB / GIB, args.dest_caliber,
                       "" if cap.get("discriminator") and "支持共享收口" in cap["discriminator"]
                       else "（该判读为假设级：见判别据，需交换机侧证据定论）"))
            else:
                cap["location_reading"] = (
                    "源端出口峰值已接近链路能力 → 瓶颈可能在端点/网卡侧，需结合报文层证据"
                    "（报文特征分析）再定性")

    # ---- 采样粒度声明 ----
    # 间隙段（Δt > 10×中位间隔，如窗口空档/采集重启）不计入样本统计：一个 189s 间隙
    # 只记 1 个零样本与逐 0.2s 零样本口径不一致，会把非零占比灌水
    samples = []
    for d in dirs_data:
        for ints in intervals[d.name].values():
            for iv in ints:
                if gap_thr is None or (iv.t1 - iv.t0) <= gap_thr:
                    samples.append(iv.rate)
    nonzero = sorted([r for r in samples if r > args.nonzero_floor_mbps])
    granularity = {
        "poll_interval_median_s": round(median_dt, 4) if median_dt else None,
        "bucket_s": round(B, 3),
        "peak_window_s": round(W_eff, 3),
        "nonzero_floor_mbps": args.nonzero_floor_mbps,
        "gap_intervals_excluded": n_gap_excluded,
        "nonzero_fraction": (len(nonzero) / len(samples)) if samples else None,
        "nonzero_count": len(nonzero),
        "sample_count": len(samples),
        "nonzero_min_mibs": nonzero[0] if nonzero else None,
        "nonzero_p5_mibs": percentile(nonzero, 5),
        "nonzero_p50_mibs": percentile(nonzero, 50),
        "nonzero_p95_mibs": percentile(nonzero, 95),
        "nonzero_max_mibs": nonzero[-1] if nonzero else None,
    }

    # ---- summary 交叉对账 ----
    crosscheck = []
    for d in dirs_data:
        if not d.summary:
            continue
        for w in d.summary.get("windows", {}):
            sb = float(d.summary["windows"][w].get("tx_bytes", 0))
            st = next((x["tx_bytes"] for x in win_stats if x["dir"] == d.name and x["window"] == w), None)
            if st is None or sb <= 0:
                continue
            rel = abs(st - sb) / sb
            crosscheck.append({
                "dir": d.name, "window": w,
                "diff_tx_bytes": round(st, 1), "summary_tx_bytes": sb,
                "rel_diff": round(rel, 6), "ok": rel <= 0.005,
            })

    # ---- 组装 JSON ----
    result = {
        "dirs": [{"name": d.name, "chips": len(d.chips),
                  "rows": sum(c.rows() for c in d.chips.values())} for d in dirs_data],
        "windows": [{"name": n, "start": round(s, 3), "end": round(e, 3)} for (n, s, e) in win_list],
        "window_conflicts": [
            {"dir": dn, "window": wn, "line": ln, "reason": rs} for (dn, wn, ln, rs) in conflicts],
        "unknown_columns": sorted(unknown_cols),
        "counter_resets": [{"t": round(t, 3), "dir": dn, "chip": ci} for (t, dn, ci) in resets],
        "window_stats": win_stats,
        "peak": {
            "peak_window_s": round(W_eff, 3),
            "global_per_chip_1s_mibs": round(peak_global["per_chip"], 1),
            "global_per_chip_where": peak_global["where"],
            "global_agg_1s_mibs": round(peak_global["agg"], 1),
            "global_agg_1s_gibs": round(peak_global["agg"] * MIB / GIB, 2),
        },
        "bursts": {
            "threshold_mibs": args.burst_threshold_mbps,
            "gap_tol_s": args.burst_gap_s,
            "by_window": bursts_by_win,
        },
        "sawtooth": sawtooth,
        "bench": bench,
        "utilization": util,
        "cap": cap,
        "granularity": granularity,
        "crosscheck": crosscheck,
        "degradations": degradations,
    }

    # ---- Markdown 渲染 ----
    L = []
    L.append("# KVC 速率剖面与利用率分析报告")
    L.append("")
    L.append("> 速率剖面以 TX（本侧发出，被采集节点视角）为主口径；RX 仅在 §2 镜像。")
    L.append("")
    L.append("## 1. 输入概览")
    L.append("")
    L.append("| 目录 | 芯片数 | 行数 |")
    L.append("| --- | --- | --- |")
    for d in result["dirs"]:
        L.append("| %s | %d | %d |" % (d["name"], d["chips"], d["rows"]))
    L.append("")
    L.append("- 轮询间隔（中位）：%s；桶宽 %gs；峰值窗口 %gs（滑动，步长=轮询间隔）"
             % (("%.2gs" % median_dt) if median_dt else "-", B, W_eff))
    L.append("- 窗口：%s" % "；".join("%s [%.1fs]" % (n, e - s) for (n, s, e) in win_list))
    if unknown_cols:
        L.append("- 未识别列：%s（格式漂移线索）" % ", ".join(sorted(unknown_cols)))
    L.append("- 降级清单：%s" % ("；".join(degradations) if degradations else "无"))
    L.append("")
    L.append("## 2. 窗口总量与时间平均（口径铁律·前半）")
    L.append("")
    L.append("时间平均 = ΣΔoctets ÷ 窗口时长 ÷ 芯片数（每目录芯片数口径）。RX 为镜像口径（对侧发入）。")
    L.append("")
    L.append("| 目录 | 窗口 | 时长(s) | TX 总量 | RX 总量 | 聚合平均 | 每芯片平均 |")
    L.append("| --- | --- | --- | --- | --- | --- | --- |")
    for ws_ in win_stats:
        nodata = "" if ws_.get("has_rows", True) else "（无采集行）"
        L.append("| %s | %s | %.0f | %s | %s | %s | %s%s |" % (
            ws_["dir"], ws_["window"], ws_["dur_s"], fmt_gib(ws_["tx_bytes"]),
            fmt_gib(ws_["rx_bytes"]),
            fmt_m(ws_["agg_avg_mibs"]) if ws_.get("has_rows", True) else "-",
            fmt_m(ws_["per_chip_avg_mibs"]) if ws_.get("has_rows", True) else "-",
            nodata))
    L.append("")
    L.append("## 3. 峰值样本（口径铁律·后半）")
    L.append("")
    L.append("- 全局每芯片最高 %gss 窗读数：**%s**（%s）" % (
        W_eff, fmt_m(peak_global["per_chip"]), peak_global["where"] or "-"))
    L.append("- 全局聚合最高 %gss 窗读数：**%s**" % (
        W_eff, fmt_m(peak_global["agg"], "GB/s")))
    L.append("")
    L.append("| 目录 | 窗口 | 每芯片峰值 | 每芯片时间平均 | 间歇度（倍） |")
    L.append("| --- | --- | --- | --- | --- |")
    for ws_ in win_stats:
        if not ws_.get("has_rows", True):
            L.append("| %s | %s | - | -（无采集行） | - |" % (ws_["dir"], ws_["window"]))
            continue
        L.append("| %s | %s | %s | %s | %s |" % (
            ws_["dir"], ws_["window"], fmt_m(ws_["per_chip_peak_mibs"]),
            fmt_m(ws_["per_chip_avg_mibs"]),
            ("%.0f×" % ws_["intermittency"]) if ws_["intermittency"] else "-"))
    L.append("")
    L.append("## 4. 桶剖面（%gs 桶）" % B)
    L.append("")
    # Top 突发窗的爬升-峰值-回落剖面（按聚合体量取前 5）
    top_bursts = []
    for wn, dlist in bursts_by_win.items():
        for bd in dlist:
            for bw in bd["bursts"]:
                top_bursts.append((bw["agg_bytes"], bd["dir"], wn, bw))
    top_bursts.sort(key=lambda x: -x[0])
    if top_bursts:
        L.append("**Top %d 突发窗剖面（爬升-峰值-回落，按体量）**" % min(5, len(top_bursts)))
        L.append("")
        L.append("| 目录 | 窗口 | 突发起 | 爬升 | 峰值桶速率 | 回落 |")
        L.append("| --- | --- | --- | --- | --- | --- |")
        for (_, dn, wn, bw) in top_bursts[:5]:
            key = (dn, wn)
            ws_ = next((s for (n, s, e) in win_list if n == wn))
            (agg_bts, agg_durs, _, _, _) = bucket_store.get(key, (None, None, None, ws_, None))
            climb_s, peak_r, fall_s, peak_txt = "-", "-", "-", "-"
            if agg_bts:
                k0 = max(0, int(math.floor((bw["t0"] - ws_) / B + 1e-9)))
                k1 = min(len(agg_bts), int(math.ceil((bw["t1"] - ws_) / B + 1e-9)))
                rates = [agg_bts[i] / agg_durs[i] / MIB for i in range(k0, k1)]
                if rates:
                    pidx = max(range(len(rates)), key=lambda i: rates[i])
                    peak_r = fmt_m(rates[pidx])
                    climb = rates[:pidx]
                    fall = rates[pidx + 1:]
                    climb_s = ("%gs @%s" % (len(climb) * B, fmt_m(sum(climb) / len(climb)))) if climb else "0（首桶即峰）"
                    fall_s = ("%gs @%s" % (len(fall) * B, fmt_m(sum(fall) / len(fall)))) if fall else "0（峰后即止）"
                    peak_txt = "桶#%d" % (pidx + 1)
            L.append("| %s | %s | %.1f | %s | %s（%s） | %s |" % (
                dn, wn, bw["t0"], climb_s, peak_r, peak_txt, fall_s))
        L.append("")
    if sawtooth:
        L.append("**锯齿与 PFC 交叉（全部突发窗，截断至 20 行）**")
        L.append("")
        L.append("| 目录 | 窗口 | 突发起 | 锯齿评分 | PFC(burst/idle) | 判读 |")
        L.append("| --- | --- | --- | --- | --- | --- |")
        for s in sawtooth[:20]:
            L.append("| %s | %s | %.1f | %s | %d/%d | %s |" % (
                s["dir"], s["window"], s["burst_t0"],
                ("%.2f" % s["score"]) if s["score"] is not None else "-",
                s["pfc_rx_burst"], s["pfc_rx_idle"], s["verdict"]))
        if len(sawtooth) > 20:
            L.append("")
            L.append("（共 %d 个突发窗，表截断至 20 行，完整结果见 --json）" % len(sawtooth))
    else:
        L.append("未检出突发窗（阈值 %g MB/s/芯片），桶剖面全空闲。" % args.burst_threshold_mbps)
    L.append("")
    L.append("## 5. 突发检测与请求归属")
    L.append("")
    L.append("阈值 %g MB/s/芯片；合并间隙 %gs。" % (args.burst_threshold_mbps, args.burst_gap_s))
    if bench["provided"]:
        L.append("时钟桥：%s" % "；".join(bench["offset_detail"] if bench["offset_detail"] else ["无同名窗口桥接"]))
        L.append("")
    for wn, dlist in bursts_by_win.items():
        for bd in dlist:
            L.append("**%s / %s**（%d 个突发窗）" % (bd["dir"], wn, len(bd["bursts"])))
            L.append("")
            L.append("| 起 | 止 | 时长(s) | 聚合均值 | 聚合峰值 | 参与芯片 |")
            L.append("| --- | --- | --- | --- | --- | --- |")
            for b in bd["bursts"]:
                L.append("| %.1f | %.1f | %.2f | %s | %s | %d/%d |" % (
                    b["t0"], b["t1"], b["dur_s"], fmt_m(b["agg_mean_mibs"]),
                    fmt_m(b["agg_peak_mibs"]), b["chips_active"], b["chips_total"]))
            L.append("")
    if bench["attributions"]:
        L.append("每请求归属（chip 时钟，已按偏移校正）：")
        L.append("")
        L.append("| seq | 组 | t0→ttft | 突发数 | 突发时长(s) | 请求周期(s) | 突发间隔(s) |")
        L.append("| --- | --- | --- | --- | --- | --- | --- |")
        for a in bench["attributions"]:
            L.append("| %s | %s | %.1f→%.1f | %d | %s | %s | %s |" % (
                a["seq"], a["group"], a["t0_chip"], a["ttft_chip"], a["bursts"],
                ("%.1f" % a["covered_burst_s"]) if a["covered_burst_s"] else "0",
                ("%.1f" % a["request_period_s"]) if a["request_period_s"] else "-",
                ("%.1f" % a["inter_burst_gap_s"]) if a["inter_burst_gap_s"] is not None else "-"))
        L.append("")
    L.append("## 6. 利用率")
    L.append("")
    if util.get("provided"):
        L.append("口径：**%s**（%s）" % (util["caliber"], util["capacity_note"]))
        L.append("")
        L.append("- 每芯片峰值利用率：**%.1f%%**（%s）" % (
            util["per_chip_peak_util"] * 100, util["per_chip_peak_at"] or "-"))
        L.append("- 聚合峰值利用率（Σ全部芯片）：%.1f%%" % (util["agg_peak_util"] * 100))
    else:
        L.append("未提供链路能力与口径 → **本节降级为仅速率**（§2/§3 的速率结论不受影响；禁止在无口径下报百分比）。")
    L.append("")
    L.append("## 7. 采样粒度声明")
    L.append("")
    g = granularity
    L.append("- 轮询间隔 %s；桶宽 %gs；峰值窗口 %gs。" % (
        ("%.2gs" % g["poll_interval_median_s"]) if g["poll_interval_median_s"] else "-",
        g["bucket_s"], g["peak_window_s"]))
    if g.get("gap_intervals_excluded"):
        L.append("- 窗口间隙段（Δt > 10×中位间隔）%d 个已剔除出样本统计（避免长间隙单样本稀释口径）。"
                 % g["gap_intervals_excluded"])
    if g["sample_count"]:
        L.append("- 非零样本占比：%.2f%%（%d/%d，阈值 %g MB/s）" % (
            g["nonzero_fraction"] * 100, g["nonzero_count"], g["sample_count"],
            args.nonzero_floor_mbps))
        if nonzero:
            L.append("- 非零样本速率离散：min %s / p5 %s / p50 %s / p95 %s / max %s（撞突发与撞空闲的离散度）" % (
                fmt_m(g["nonzero_min_mibs"]), fmt_m(g["nonzero_p5_mibs"]),
                fmt_m(g["nonzero_p50_mibs"]), fmt_m(g["nonzero_p95_mibs"]),
                fmt_m(g["nonzero_max_mibs"])))
    L.append("")
    L.append("## 8. 封顶点定位")
    L.append("")
    if cap.get("provided"):
        L.append("聚合口径：%s" % cap["dest_caliber"])
        L.append("")
        L.append("| 窗口 | 聚合峰值（滑动 1s） |")
        L.append("| --- | --- |")
        for row in cap["per_window_agg_peak_gibs"]:
            L.append("| %s | %.1f GB/s |" % (row["window"], row["agg_peak_gibs"]))
        L.append("")
        if cap.get("capped_at"):
            L.append("- **封顶判定：封顶于 %s**（其后窗口增长 < %g%%；全局聚合峰值 %.1f GB/s）"
                     % (cap["capped_at"], args.cap_growth_pct, cap["global_agg_peak_gibs"]))
        if cap.get("discriminator"):
            L.append("- %s" % cap["discriminator"])
        if cap.get("location_reading"):
            L.append("- 瓶颈位置判读：%s" % cap["location_reading"])
        L.append("- %s" % cap["note"])
    else:
        L.append("无可计算的窗口聚合峰值（无突发或无数据）。")
    L.append("")
    L.append("## 9. 结论")
    L.append("")
    dual_avg = next((x["per_chip_avg_mibs"] for x in win_stats
                     if x["dir"] == peak_global["where_dir"]
                     and x["window"] == peak_global["where_window"]), None)
    serial = [x for x in win_stats if x["intermittency"] and x["intermittency"] > 100]
    L.append("1. **双口径**：时间平均 %s（%s，§2）vs 峰值样本 %s（%s，§3）——同口径配对引用，"
             "单报任何一个都是口径错误。"
             % (fmt_m(dual_avg), peak_global["where"] or "-",
                fmt_m(peak_global["per_chip"]), peak_global["where"] or "-"))
    if serial:
        x = max(serial, key=lambda y: y["intermittency"])
        L.append("2. **间歇度**：%s/%s 峰值÷时间平均 = %.0f×（跨数量级）→ 供给间歇（数秒突发 + 长空闲），不是链路能力问题。"
                 % (x["dir"], x["window"], x["intermittency"]))
    nbur = sum(len(bd["bursts"]) for dlist in bursts_by_win.values() for bd in dlist)
    L.append("3. **突发结构**：共检出 %d 个突发窗（阈值 %g MB/s/芯片）；锯齿/PFC 判读见 §4。"
             % (nbur, args.burst_threshold_mbps))
    if util.get("provided"):
        L.append("4. **利用率**（口径 %s）：每芯片峰值 %.1f%%；百分比只在声明口径内有效，不可与其他机器组横比。"
                 % (util["caliber"], util["per_chip_peak_util"] * 100))
    if cap.get("capped_at"):
        L.append("5. **封顶点**：聚合封顶于 %s（%.1f GB/s）；%s"
                 % (cap["capped_at"], cap["global_agg_peak_gibs"], cap.get("location_reading", "")))
    L.append("")
    L.append("**结论边界（供给端论证核心）**：低利用率只证明\"场景没把网络喂饱\"，不能外推\"传输层时延敏感\"，"
             "更不能推出\"放大供给后带宽仍有余量\"。供给端成因（批处理配置/串行排队）在引擎日志侧"
             "（引擎日志采集 / 并发弹性分析），本报告只做传输层表现值。")
    L.append("")
    L.append("> **采样下界注**：峰值样本是 %gs 滑动窗口读数（步长=轮询间隔），是真实瞬时峰值的**下界**——"
             "窗口内更细的突刺被平均，轮询间隔内的结构不可分辨。1s 窗口读数禁止当\"带宽\"报告，必须标注为采样下界。" % W_eff)
    L.append("")
    if util.get("provided"):
        L.append("> **利用率口径注**：利用率百分比的分母为声明的链路能力口径\"%s\"。不同机器组"
                 "（如 200G/die 多租户 vs 400GE 独占 fabric）分母不同，百分比**不可横比**；"
                 "本报告的利用率数字只在声明口径内有效。" % util["caliber"])
    else:
        L.append("> **利用率口径注**：本次未声明链路能力口径；任何外部拿来的\"利用率百分比\"与本次速率结论不可直接比较"
                 "（分母口径未知）。")
    L.append("")

    report = "\n".join(L)

    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(report)
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, indent=2, ensure_ascii=False, default=float)
    print(report)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    main()
