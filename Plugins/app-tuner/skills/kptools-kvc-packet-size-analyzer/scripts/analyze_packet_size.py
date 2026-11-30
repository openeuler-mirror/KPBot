# -*- coding: utf-8 -*-
"""KVC RoCE chip 计数器差分分析：每方向平均报文、MTU 拟合、混合比、PFC、错包、总量对账。

输入：chipN.csv（kvc-roce-counter-poll 产物，v0 推断格式，详见 references/input-format.md）
+ 窗口标记（行内 `# WINDOW` 行 / CLI `--window`）+ 可选 summary.json（采集器窗口总量）。

输出：Markdown 报文特征报告（stdout + 默认落盘 kvc_packet_size_report.md）
+ `--json` 机器可读结果（回归测试与下游工具消费）。

分析项（全部脚本计算，禁止手算）：
  1. 窗口差分：平均报文 = Δoctets ÷ Δpackets（同窗口同芯片，比值消窗口口径）
  2. 双方向分开：TX/RX 两条流，RX 结论带方向口径注
  3. chip 口径：单 chip 与全部芯片合计分别算 + 离散度
  4. MTU 净荷拟合：均值 − 净荷 = 残差（协议头量级）；jumbo 判定
  5. RX 混合比：满帧占比 α 敏感性表（小帧尺寸假设依赖）
  6. 错包校验：Δerr 全 0 是全部结论可信前提
  7. PFC 帧增量：流控活跃证据
  8. 窗口总量与 summary.json 交叉对账（相对差 ≤ 0.5% 判 ✓）
"""
import argparse
import bisect
import glob
import json
import os
import re
import sys
from datetime import datetime

GIB = 1024.0 ** 3
COUNTERS = ("tx_octets", "tx_packets", "rx_octets", "rx_packets",
            "tx_err", "rx_err", "pfc_tx_frames", "pfc_rx_frames")
DIR_OF = {"tx": ("tx_octets", "tx_packets", "tx_err", "pfc_tx_frames"),
          "rx": ("rx_octets", "rx_packets", "rx_err", "pfc_rx_frames")}
DIR_LABEL = {"tx": "TX（本侧发出）", "rx": "RX（对侧发入）"}

CHIP_FILE_RE = re.compile(r"chip(\d+)\.csv$", re.IGNORECASE)
WINDOW_RE = re.compile(r"#\s*WINDOW\s+(\S+)\s+start=(.+?)\s+end=(.+?)\s*$")

DIRECTION_NOTE = (
    "**方向口径注（必附）**：TX=本侧发出、RX=对侧发入（以采集节点视角）。两方向分别"
    "对应哪段传输链路（P→D / 池→P / ACK 回流）取决于采集节点角色与对端，计数器不携带"
    "该信息；RX 方向的业务含义为推测，跨方向/跨链路引用必须标注\"推断\"。")

AMPLIFY_NOTE = (
    "**总量放大豁免注（必附）**：报文大小结论由同窗口同芯片 Δ/Δ 比值得出，与总量放大"
    "倍数无关（放大复制同样的报文流，分子分母同乘）。即使跨源对账"
    "（kptools-kvc-crosscheck-analyzer）发现 N× 放大，本报告的平均报文/MTU 拟合/混合比结论"
    "不受影响。")


def fmt(v, spec=",.0f"):
    return ("{:" + spec + "}").format(v) if v is not None else "-"


def fmt_avg(v):
    """平均报文：整数主展示（4101.4 → 4,101），保留一位小数时才带小数。"""
    if v is None:
        return "-"
    if abs(v - round(v)) < 0.05:
        return f"{v:,.0f}"
    return f"{v:,.1f}"


def fmt_bytes(v):
    if v is None:
        return "-"
    return f"{v:,.0f} B（{v / GIB:.2f} GiB）"


# ---------- 输入解析 ----------

def parse_ts(s):
    s = s.strip()
    try:
        return float(s)  # epoch 秒
    except ValueError:
        pass
    for pat in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"):
        try:
            return datetime.strptime(s, pat).timestamp()
        except ValueError:
            continue
    return None


def load_chip(path):
    """解析单份 chip CSV → {chip, rows:[(ts,{counter:val})], windows, ignored}。"""
    chip_id = None
    m = CHIP_FILE_RE.search(os.path.basename(path))
    if m:
        chip_id = int(m.group(1))
    rows, windows, ignored = [], [], set()
    col_names = None
    skipped = 0
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        for raw in f:
            line = raw.strip()
            if not line:
                continue
            if line.startswith("#"):
                wm = WINDOW_RE.match(line)
                if wm:
                    st, en = parse_ts(wm.group(2)), parse_ts(wm.group(3))
                    if st is not None and en is not None and en > st:
                        windows.append({"name": wm.group(1), "start": st, "end": en})
                continue
            parts = [p.strip() for p in line.split(",")]
            if col_names is None:
                if parse_ts(parts[0]) is None and not parts[0].replace(".", "").isdigit():
                    col_names = parts          # 列头行
                    continue
                col_names = ["ts"] + list(COUNTERS)  # 无列头：按契约列序
            ts = parse_ts(parts[0])
            if ts is None:
                skipped += 1
                continue
            vals = {}
            for name, cell in zip(col_names[1:], parts[1:]):
                if name not in COUNTERS:
                    ignored.add(name)
                    continue
                try:
                    vals[name] = int(cell)
                except ValueError:
                    try:
                        vals[name] = float(cell)
                    except ValueError:
                        skipped += 1
            rows.append((ts, vals))
    rows.sort(key=lambda r: r[0])
    return {"chip": chip_id, "rows": rows, "windows": windows,
            "ignored": sorted(ignored), "path": path, "skipped": skipped}


def load_inputs(path):
    """输入路径（目录或单文件）→ (chips: {chip_id: chip}, notes)。"""
    notes = []
    files = []
    if os.path.isdir(path):
        files = sorted(glob.glob(os.path.join(path, "chip*.csv")),
                       key=lambda p: (CHIP_FILE_RE.search(os.path.basename(p)) is None,
                                      p))
        if not files:
            notes.append("目录内未发现 chip*.csv 文件")
    elif os.path.isfile(path):
        files = [path]
    else:
        raise FileNotFoundError(f"输入不存在: {path}")
    chips = {}
    for p in files:
        ch = load_chip(p)
        cid = ch["chip"] if ch["chip"] is not None else 0
        if cid in chips:
            notes.append(f"chip{cid} 重复（{ch['path']}），后者覆盖前者")
        chips[cid] = ch
        if not ch["rows"]:
            notes.append(f"{os.path.basename(p)} 无有效数据行")
    return chips, notes


def sanitize_window_name(name):
    """窗口名最小消毒（检视意见：--window / # WINDOW 均为用户可控字符串，未转义
    直插 Markdown 标题与表格——| 拆列、换行伪造行）。strip + 管道/换行替换。"""
    s = str(name).strip()
    for ch in ("|", "\n", "\r"):
        s = s.replace(ch, "_")
    return s


def resolve_windows(chips, cli_windows):
    """合并窗口标记（文件内 + CLI）→ (windows, notes)。

    窗口是全局信号：任一 chip 文件内出现即生效；同名冲突 → 取首个并降级注明。
    完全没有窗口时降级为"整文件单窗口"（每 chip 基线=自身首行，终线=自身末行口径
    由统一窗口边界实现），报告注明。
    """
    notes = []
    merged = {}
    for cid in sorted(chips):
        for w in chips[cid]["windows"]:
            raw = w["name"]
            w = dict(w, name=sanitize_window_name(raw))
            if w["name"] != str(raw).strip():
                notes.append(f"窗口名 '{raw}' 含特殊字符（|/换行），已消毒为 '{w['name']}'")
            if w["name"] in merged:
                if (merged[w["name"]]["start"], merged[w["name"]]["end"]) != (w["start"], w["end"]):
                    notes.append(f"窗口 {w['name']} 在不同文件中边界冲突，取首个（降级）")
            else:
                merged[w["name"]] = w
    for cw in cli_windows or []:
        name, st, en = cw[0], parse_ts(cw[1]), parse_ts(cw[2])
        sname = sanitize_window_name(name)
        if sname != str(name).strip():
            notes.append(f"窗口名 '{name}' 含特殊字符（|/换行），已消毒为 '{sname}'")
        if st is None or en is None or en <= st:
            notes.append(f"--window {sname} 时间解析失败或区间非法，忽略")
            continue
        if sname in merged:
            notes.append(f"--window {sname} 与文件内标记同名，取 CLI 值")
        merged[sname] = {"name": sname, "start": st, "end": en}
    if merged:
        windows = [merged[k] for k in merged]
        windows.sort(key=lambda w: w["start"])
        return windows, notes
    nonempty = [chips[c] for c in chips if chips[c]["rows"]]
    if not nonempty:
        return [], notes
    first = min(ch["rows"][0][0] for ch in nonempty)
    last = max(ch["rows"][-1][0] for ch in nonempty)
    notes.append("未提供任何窗口标记（文件内无 # WINDOW 且未给 --window）→ 降级为"
                 "整文件单窗口：窗口口径含全部轮询期流量，含窗口外增量")
    return [{"name": "(整文件)", "start": first, "end": last, "synthetic": True}], notes


def load_summary(path):
    """读 summary.json → (data, note)。检视意见：文件存在但坏 JSON（截断/手改坏）
    时 json.load 裸抛 JSONDecodeError、main 未捕获 → 整报告无产物，违背"始终
    产出报告"契约。与 chip CSV 侧同级容错：坏文件降级为 None + note，交叉对账
    降级为仅报实测总量。"""
    if not path or not os.path.isfile(path):
        return None, None
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            return json.load(f), None
    except ValueError as e:
        return None, (f"summary.json 解析失败（{e}）→ 交叉对账降级为仅报实测总量，"
                      "请检查该文件是否被截断/手改坏")


# ---------- 窗口差分 ----------

def window_diff(chip, win):
    """单芯片窗口差分：Δ = 终线(末行 ts≤end) − 基线(末行 ts≤start)。"""
    rows = chip["rows"]
    ts_list = [r[0] for r in rows]
    i_base = bisect.bisect_right(ts_list, win["start"]) - 1
    i_final = bisect.bisect_right(ts_list, win["end"]) - 1
    cal = {"baseline_ts": None, "final_ts": None,
           "left_trunc": False, "right_trunc": False, "no_coverage": False}
    if i_final < 0:
        cal["no_coverage"] = True
        return None, cal, []
    if i_base < 0:
        i_base = 0
        cal["left_trunc"] = True
    cal["baseline_ts"] = rows[i_base][0]
    cal["final_ts"] = rows[i_final][0]
    # 真右截断 = 窗口终点晚于末行（数据没跟上）；终点落在轮询网格间隙不算截断
    cal["right_trunc"] = i_final == len(rows) - 1 and ts_list[i_final] < win["end"]
    base, final = rows[i_base][1], rows[i_final][1]
    deltas, resets = {}, []
    for c in COUNTERS:
        if c not in base or c not in final:
            deltas[c] = None
            continue
        d = final[c] - base[c]
        deltas[c] = d
        if d < 0:
            resets.append(c)
    # 逐行递减扫描（检视意见：只比窗口两端会漏检"中途复位 + 末行回基线之上"
    # 形态——计数器单调性断裂在行间数据里，端点差值被回长抵消后为正）
    for k in range(i_base, i_final):
        prev, cur = rows[k][1], rows[k + 1][1]
        for c in COUNTERS:
            if c in prev and c in cur and cur[c] < prev[c] and c not in resets:
                resets.append(c)
    return deltas, cal, resets


# ---------- 分析 ----------

class Opts:
    def __init__(self, **kw):
        self.mtu_candidates = [1024, 1500, 4096, 8192, 16384]
        self.header_tol = 64
        self.small_frames = [66, 128, 225, 256, 512]
        self.full_frame_bytes = None
        self.cross_tol = 0.005
        for k, v in kw.items():
            setattr(self, k, v)


def _dir_block(deltas, oct_c, pkt_c):
    octets = deltas.get(oct_c)
    packets = deltas.get(pkt_c)
    avg = octets / packets if (octets is not None and packets) else None
    return {"octets": octets, "packets": packets, "avg": avg}


def _fit_mtu(mean_val, candidates, header_tol):
    fits = []
    for p in sorted(candidates):
        residual = mean_val - p
        if 0 <= residual <= header_tol:
            fits.append({"payload": p, "residual": residual})
    jumbo = any(f["payload"] >= 8192 for f in fits)
    return fits, jumbo


def _mtu_verdict(mean_val, fits, jumbo, candidates):
    if fits:
        f = max(fits, key=lambda x: x["payload"])
        txt = (f"均值 ≈ 净荷 {f['payload']:,} B + 残差 {f['residual']:.0f} B → 满帧证据")
        if jumbo:
            txt += "（命中 ≥8192 档：jumbo 证据）"
        return txt
    cands = sorted(candidates)
    below = [p for p in cands if p <= mean_val]
    above = [p for p in cands if p > mean_val]
    if below and above:
        return (f"均值介于 {below[-1]:,} 与 {above[0]:,} 净荷之间"
                f"→ 未满帧（混合流，见混合比节）")
    if below:
        # 均值高于全部候选净荷（一线 jumbo 常态：如均值 16,606 B > 最大候选 16,384 B）
        # ——不可定档但不得崩溃：降级注明，由用户扩 --mtu-candidates 或给 --full-frame-bytes
        return (f"均值高于全部候选净荷（超出最大候选 {cands[-1]:,} B 达 "
                f"{mean_val - cands[-1]:,.0f} B）→ 无法定档：候选档不含该均值所在档，"
                "请扩大 --mtu-candidates（jumbo 需含 ≥16,384 档）或以 --full-frame-bytes "
                "指定满帧口径后再拟合")
    return "均值低于全部候选净荷 → 小包/混合流"


def analyze(chips, windows, opts, summary=None):
    results = {"input": _input_block(chips), "windows": []}
    sum_wins = (summary or {}).get("windows", {})
    for win in windows:
        results["windows"].append(_analyze_window(chips, win, opts, sum_wins))
    return results


def _input_block(chips):
    files = []
    for cid in sorted(chips):
        ch = chips[cid]
        files.append({"file": os.path.basename(ch["path"]), "chip": cid,
                      "rows": len(ch["rows"]), "ignored_cols": ch["ignored"],
                      "skipped_rows": ch["skipped"]})
    return {"chips": len(chips), "files": files, "notes": []}


def _analyze_window(chips, win, opts, sum_wins):
    w = {"name": win["name"], "start": win["start"], "end": win["end"],
         "synthetic": bool(win.get("synthetic")),
         "duration_s": win["end"] - win["start"],
         "caliber": {}, "caliber_notes": [], "reset": []}
    per_chip_raw = {}
    reset_map = {}
    for cid in sorted(chips):
        chip = chips[cid]
        if not chip["rows"]:
            w["caliber_notes"].append(f"chip{cid} 无数据行，跳过")
            continue
        deltas, cal, resets = window_diff(chip, win)
        w["caliber"][cid] = cal
        if cal["no_coverage"]:
            w["caliber_notes"].append(f"chip{cid} 窗口无覆盖（终点早于首行）")
            continue
        if cal["left_trunc"]:
            w["caliber_notes"].append(f"chip{cid} 窗口起点早于首行：基线取首行（左截断）")
        if cal["right_trunc"]:
            w["caliber_notes"].append(f"chip{cid} 窗口终点晚于末行：终线取末行（右截断）")
        if resets:
            for c in resets:
                w["reset"].append({"chip": cid, "counter": c, "delta": deltas[c]})
            reset_map[cid] = set(resets)
            w["caliber_notes"].append(
                f"chip{cid} 计数器负增量（复位/回绕: {', '.join(resets)}）→ 涉及方向剔除")
        per_chip_raw[cid] = deltas

    err_nonzero = []
    err_cov = {d: {"have": [], "missing": []} for d in ("tx", "rx")}
    w["pfc"] = {}
    w["pfc_cov"] = {}
    for d in ("tx", "rx"):
        oct_c, pkt_c, err_c, pfc_c = DIR_OF[d]
        per_chip, tot_oct, tot_pkt, pfc_sum = {}, 0, 0, 0
        pfc_have = []
        for cid, deltas in per_chip_raw.items():
            if reset_map.get(cid) and (reset_map[cid] & set(DIR_OF[d])):
                continue  # 该方向计数器已复位污染，剔除该方向
            blk = _dir_block(deltas, oct_c, pkt_c)
            per_chip[cid] = blk
            if blk["octets"] is not None:
                tot_oct += blk["octets"]
                tot_pkt += blk["packets"] or 0
            e = deltas.get(err_c)
            if e is None:
                # 检视意见：输入允许省略 tx_err/rx_err——两列缺失时差分为空，
                # 不能记成"零错包"，按方向记录覆盖情况
                err_cov[d]["missing"].append(cid)
            else:
                err_cov[d]["have"].append(cid)
                if e > 0:
                    err_nonzero.append({"chip": cid, "dir": d, "delta": e})
            p = deltas.get(pfc_c)
            if p is not None:
                pfc_have.append(cid)
                pfc_sum += p
        # 检视意见：PFC 列全缺时缺测 ≠ 0——全缺记未知（None）并注明覆盖芯片
        w["pfc"][d] = pfc_sum if pfc_have else None
        w["pfc_cov"][d] = {"have": pfc_have,
                           "missing": sorted(c for c in per_chip if c not in pfc_have)}
        # 检视意见：合计均值只用"字节数与包数差分均有效"的同一组芯片——缺包数
        # 的芯片字节进分子、包数按零进分母会把合计均值与 MTU 判定推高；可用字节
        # 总量（对账口径）仍计全部有字节数的芯片，缺项另列
        valid = sorted(c for c, b in per_chip.items()
                       if b["octets"] is not None and b["packets"])
        v_oct = sum(per_chip[c]["octets"] for c in valid)
        v_pkt = sum(per_chip[c]["packets"] for c in valid)
        agg_avg = v_oct / v_pkt if v_pkt else None
        missing_pkt = sorted(c for c, b in per_chip.items()
                             if b["octets"] is not None and not b["packets"])
        avgs = [b["avg"] for b in per_chip.values() if b["avg"] is not None]
        spread = None
        if avgs and agg_avg is not None:
            sd = (sum((a - agg_avg) ** 2 for a in avgs) / len(avgs)) ** 0.5
            # 检视意见：最大偏离芯片按 |均值−合计均值| 绝对偏差选取（此前按均值
            # 最大值选点，4000/4000/100 三芯片会错选 4000 而非偏离最大的 100），
            # 偏差方向保留正负号
            dev_chip = max((c for c in per_chip if per_chip[c]["avg"] is not None),
                           key=lambda c: abs(per_chip[c]["avg"] - agg_avg))
            spread = {"min": min(avgs), "max": max(avgs), "stddev": sd,
                      "max_dev_chip": dev_chip,
                      "max_dev": per_chip[dev_chip]["avg"] - agg_avg}
        w[d] = {"per_chip": per_chip,
                "agg": {"octets": tot_oct, "packets": tot_pkt, "avg": agg_avg,
                        "avg_chips": valid, "missing_packets": missing_pkt},
                "spread": spread,
                "bytes": tot_oct}

    # MTU 拟合（逐方向）
    w["mtu"] = {}
    for d in ("tx", "rx"):
        mean_val = w[d]["agg"]["avg"]
        if mean_val is None:
            w["mtu"][d] = {"mean": None, "fits": [], "jumbo": False, "verdict": "无数据"}
            continue
        fits, jumbo = _fit_mtu(mean_val, opts.mtu_candidates, opts.header_tol)
        w["mtu"][d] = {"mean": mean_val, "fits": fits, "jumbo": jumbo,
                       "verdict": _mtu_verdict(mean_val, fits, jumbo, opts.mtu_candidates)}

    # 混合比：满帧尺寸 F（CLI > 同窗口 TX 实测均值[TX 判满帧时]）
    full_frame, source = None, None
    if opts.full_frame_bytes:
        full_frame, source = float(opts.full_frame_bytes), "CLI 指定"
    elif w["mtu"]["tx"]["fits"] and w["tx"]["agg"]["avg"]:
        full_frame, source = w["tx"]["agg"]["avg"], "同窗口 TX 实测均值（TX 已判满帧）"
    w["mixture"] = {"full_frame": full_frame, "full_frame_source": source, "dirs": {}}
    for d in ("tx", "rx"):
        mean_val = w[d]["agg"]["avg"]
        if full_frame is None or mean_val is None or mean_val >= full_frame:
            continue
        rows = []
        for s in opts.small_frames:
            if full_frame <= s:
                rows.append({"small": s, "alpha": None})
                continue
            alpha = (mean_val - s) / (full_frame - s)
            rows.append({"small": s, "alpha": alpha if 0 <= alpha <= 1 else None})
        w["mixture"]["dirs"][d] = {"mean": mean_val, "rows": rows}

    # 错包：按方向记录覆盖情况（检视意见：err 列缺失时差分为空 → 旧实现
    # all_zero=true 假绿；仅在所需芯片均有有效差分且全为零时才给通过结论）
    def _err_status(d):
        nz = [e for e in err_nonzero if e["dir"] == d]
        if nz:
            return "nonzero"
        if not err_cov[d]["have"]:
            return "unknown"
        if err_cov[d]["missing"]:
            return "partial"
        return "zero"

    w["err"] = {"dirs": {d: {"status": _err_status(d),
                             "chips_with_data": err_cov[d]["have"],
                             "chips_missing": err_cov[d]["missing"]}
                          for d in ("tx", "rx")},
                "nonzero": err_nonzero}
    w["err"]["all_zero"] = all(w["err"]["dirs"][d]["status"] == "zero"
                               for d in ("tx", "rx"))

    # 总量 + summary 交叉（仅当 summary 含该窗口条目时可用）
    w["totals"] = {"tx_bytes": w["tx"]["bytes"], "rx_bytes": w["rx"]["bytes"]}
    cross = {"available": w["name"] in sum_wins}
    for key, d in (("tx", "tx"), ("rx", "rx")):
        exp = sum_wins.get(w["name"], {}).get(f"{key}_bytes")
        act = w["totals"][f"{d}_bytes"]
        if exp is None or act is None:
            cross[key] = {"expect": exp, "actual": act, "rel": None, "ok": None}
        elif exp == 0:
            # 检视意见：预期为 0 时直接比较实测是否为 0（0 vs 0 应 ✓ 而非
            # 相对差 None 被当 ✗）；相对差单独标不适用
            cross[key] = {"expect": exp, "actual": act, "rel": None,
                          "ok": act == 0, "rel_na": "预期为 0，相对差不适用"}
        else:
            rel = abs(act - exp) / exp
            cross[key] = {"expect": exp, "actual": act, "rel": rel,
                          "ok": rel <= opts.cross_tol}
    exp_dur = sum_wins.get(w["name"], {}).get("duration_s")
    if exp_dur is None:
        # 检视意见：summary 缺 duration_s 时旧实现 ok=False 假 ✗——缺字段
        # 是 N/A 不是对账失败
        cross["duration"] = {"expect": None, "actual": w["duration_s"], "ok": None}
    else:
        cross["duration"] = {"expect": exp_dur, "actual": w["duration_s"],
                             "ok": abs(w["duration_s"] - exp_dur) <= max(1.0, 0.005 * exp_dur)}
    w["summary_cross"] = cross
    return w


# ---------- 报告渲染 ----------

def _ts_str(t):
    if t is None:
        return "-"
    return datetime.fromtimestamp(t).strftime("%H:%M:%S")


def _ok_mark(v):
    """对账判定三态渲染（检视意见：缺字段 ok=None 被渲染成假 ✗，误导排查方向）。"""
    if v is None:
        return "N/A"
    return "✓" if v else "✗"


def _chip_table(w, d):
    lines = [f"### 窗口 {w['name']} — {DIR_LABEL[d]}", "",
             "| 芯片 | Δoctets | Δpackets | 平均报文 (B) |",
             "| --- | --- | --- | --- |"]
    for cid in sorted(w[d]["per_chip"]):
        b = w[d]["per_chip"][cid]
        lines.append(f"| chip{cid} | {fmt(b['octets'])} | {fmt(b['packets'])} | {fmt_avg(b['avg'])} |")
    agg = w[d]["agg"]
    n = len(w[d]["per_chip"])
    n_valid = len(agg.get("avg_chips") or [])
    lines.append(f"| **合计（{n} 芯片）** | {fmt(agg['octets'])} | {fmt(agg['packets'])} | "
                 f"**{fmt_avg(agg['avg'])}** |")
    if n_valid != n:
        lines.append("")
        lines.append(f"注：合计均值由字节数与包数差分均有效的 {n_valid}/{n} 颗芯片计算"
                     f"（缺包数差分：chip{', chip'.join(str(c) for c in agg.get('missing_packets', []))}"
                     "——其字节数仍计入总量对账，但不进均值）。")
    sp = w[d]["spread"]
    if sp:
        lines.append("")
        lines.append(f"离散度：min {fmt_avg(sp['min'])} / max {fmt_avg(sp['max'])} / "
                     f"σ {sp['stddev']:.1f}；最大偏离 chip{sp['max_dev_chip']}"
                     f"（{sp['max_dev']:+,.1f} B vs 合计均值）")
    return "\n".join(lines)


def _mtu_table(w, d, opts):
    m = w["mtu"][d]
    lines = [f"### {DIR_LABEL[d]}", ""]
    if m["mean"] is None:
        lines.append("无数据。")
        return "\n".join(lines)
    lines.append(f"均值 {fmt_avg(m['mean'])} B。判定：{m['verdict']}。")
    lines += ["", "| 净荷候选 (B) | 残差 = 均值−净荷 (B) | 判定 |", "| --- | --- | --- |"]
    for p in sorted(opts.mtu_candidates):
        r = m["mean"] - p
        if 0 <= r <= opts.header_tol:
            verdict = "✓ 满帧（残差在容忍内）"
        elif r < 0:
            verdict = "均值低于净荷"
        else:
            verdict = "超出容忍（>" + str(opts.header_tol) + "）"
        lines.append(f"| {p:,} | {r:+,.0f} | {verdict} |")
    return "\n".join(lines)


def _mixture_section(w, opts):
    mx = w["mixture"]
    lines = []
    if mx["full_frame"] is None:
        lines.append("满帧尺寸不可得（无 TX 满帧口径且未给 --full-frame-bytes）→ 混合比跳过。")
        return "\n".join(lines)
    lines.append(f"满帧尺寸 F = {fmt_avg(mx['full_frame'])} B（{mx['full_frame_source']}）。")
    for d in ("tx", "rx"):
        blk = mx["dirs"].get(d)
        if not blk:
            continue
        lines += ["", f"### {DIR_LABEL[d]}：均值 {fmt_avg(blk['mean'])} B < F",
                  "", "| 小帧假设 (B) | 满帧占比 α |", "| --- | --- |"]
        for r in blk["rows"]:
            a = r["alpha"]
            lines.append(f"| {r['small']:,} | {f'{a:.3f}' if a is not None else '（该假设下无解）' } |")
    lines += ["", "**注**：α = (均值 − 小帧假设) ÷ (F − 小帧假设)。计数器只有总量，小帧"
              "真实尺寸解不出——α 是假设依赖的估计值，引用时必须带小帧假设，禁止说"
              "\"实测满帧占比\"。"]
    return "\n".join(lines)


def _conclusions(w, opts):
    out = []
    name = w["name"]
    if w["reset"]:
        chips = ", ".join(f"chip{r['chip']}" for r in w["reset"])
        out.append(f"- **前提异常（{name}）**：{chips} 计数器负增量（复位/回绕），涉及方向"
                   f"已剔除（另一方向若计数器未复位仍有效）——先归因复位原因再引用该"
                   f"芯片总量结论。")
    # 检视意见：窗口质量（错包非零 / 计数器复位）异常时，只要余下数据能拟合 MTU
    # 就照常写"满 MTU 数据帧"定性——应先检查窗口质量，异常时保留测量值和受影响
    # 方向、暂缓定性
    affected = {e["dir"] for e in w["err"]["nonzero"]}
    for r in w["reset"]:
        affected.add(r["counter"].split("_")[0])
    tx, rx = w["tx"]["agg"], w["rx"]["agg"]
    tm = w["mtu"]["tx"]
    if tx["avg"] is not None:
        if "tx" in affected:
            out.append(f"- **TX（{name}）**：平均 {fmt_avg(tx['avg'])} B（测量值保留；该方向"
                       f"窗口质量异常——错包非零/计数器复位，暂缓定性，先归因再引用）。")
        elif tm["fits"]:
            f = max(tm["fits"], key=lambda x: x["payload"])
            out.append(f"- **TX（{name}）**：平均 {fmt_avg(tx['avg'])} B ≈ MTU 净荷 "
                       f"{f['payload']:,} B + 残差 {f['residual']:.0f} B → 满 MTU 数据帧："
                       f"应用层大批量被传输层打满切片（批量存在的证据链在 "
                       f"kptools-kvc-structure-analyzer——先证批量，再归因切片）。")
        else:
            out.append(f"- **TX（{name}）**：平均 {fmt_avg(tx['avg'])} B，未命中满帧档"
                       f"（{tm['verdict']}）。")
        if "tx" in affected or "rx" in affected:
            out.append(f"- **jumbo（{name}）**：窗口质量异常（错包非零/复位），jumbo 判定"
                       f"暂缓——先归因窗口质量再定性。")
        elif any(m["jumbo"] for m in w["mtu"].values()):
            out.append(f"- **jumbo（{name}）**：命中 ≥8192 净荷档，有 jumbo 证据。")
        else:
            # 检视意见：均值未命中 8192 档 ≠ 排除大帧存在（8256+128 各一帧均值
            # 4192 的样本确实含大帧）——未命中表述为均值未拟合该档，排除大帧需
            # 包长分布或逐帧证据
            out.append(f"- **jumbo（{name}）**：未命中 jumbo 档（均值口径未拟合 ≥8192 "
                       f"净荷——不能据此排除个别大帧；排除大帧需包长分布或逐帧证据）。")
    rmix = w["mixture"]["dirs"].get("rx")
    if rx["avg"] is not None:
        if "rx" in affected:
            out.append(f"- **RX（{name}）**：平均 {fmt_avg(rx['avg'])} B（测量值保留；该方向"
                       f"窗口质量异常——错包非零/计数器复位，暂缓定性，先归因再引用）。")
        elif rmix:
            vals = [r for r in rmix["rows"] if r["alpha"] is not None]
            if vals:
                lo = min(r["alpha"] for r in vals)
                hi = max(r["alpha"] for r in vals)
                smin = min(r["small"] for r in vals)
                smax = max(r["small"] for r in vals)
                rng = f"{lo:.2f}" if hi - lo < 0.005 else f"{lo:.2f}–{hi:.2f}"
                out.append(f"- **RX（{name}）**：平均 {fmt_avg(rx['avg'])} B < 满帧 "
                           f"{fmt_avg(w['mixture']['full_frame'])} B，小帧 {smin}–{smax} B "
                           f"假设区间内满帧占比 ~{rng}（敏感性见 §5）→ 混合流、"
                           f"非纯控制流。方向业务含义是推测（见方向口径注）。")
            else:
                out.append(f"- **RX（{name}）**：平均 {fmt_avg(rx['avg'])} B，全部小帧假设下"
                            f"混合比无解——先复核 F 与均值口径。")
        else:
            out.append(f"- **RX（{name}）**：平均 {fmt_avg(rx['avg'])} B。")
    err = w["err"]
    if err["all_zero"]:
        out.append(f"- **错包（{name}）**：Δerr 全 0（零错包前提满足，结论可信）。")
    else:
        parts = []
        for d in ("tx", "rx"):
            st = err["dirs"][d]
            label = d.upper()
            if st["status"] == "nonzero":
                items = ", ".join(f"chip{e['chip']} +{e['delta']}"
                                  for e in err["nonzero"] if e["dir"] == d)
                parts.append(f"{label} 非零（{items}）")
            elif st["status"] == "unknown":
                parts.append(f"{label} 未知（全部芯片缺 {d}_err 列差分）")
            elif st["status"] == "partial":
                parts.append(f"{label} 未全覆盖（chip{', chip'.join(str(c) for c in st['chips_missing'])}"
                             " 缺 err 列差分，其余为零）")
            else:
                parts.append(f"{label} Δerr 全 0")
        out.append(f"- **错包（{name}）**：{'；'.join(parts)}→ 零错包前提未满足的窗口/方向"
                    f"结论降级：先归因错包来源（链路质量/计数器口径），归因清楚前"
                    f"不下定性结论。")
    pfc = w["pfc"]
    pfc_parts = []
    pfc_any_nonzero = False
    for d in ("tx", "rx"):
        v = pfc[d]
        cov = w["pfc_cov"][d]
        if v is None:
            pfc_parts.append(f"{d.upper()} 未知（全部芯片缺 pfc_{d}_frames 列差分）")
        elif cov["missing"]:
            pfc_parts.append(f"{d.upper()} Δ{fmt(v)} 帧（有数据芯片 {len(cov['have'])} 颗，"
                             f"chip{', chip'.join(str(c) for c in cov['missing'])} 缺列）")
        else:
            pfc_parts.append(f"{d.upper()} Δ{fmt(v)} 帧")
            if v:
                pfc_any_nonzero = True
    out.append(f"- **PFC（{name}）**：{' / '.join(pfc_parts)}"
               + ("（非零：流控已触发，供 kvc-rate-profile-analyzer 交叉）"
                  if pfc_any_nonzero else "") + "。")
    tot = w["totals"]
    cross = w["summary_cross"]
    cross_txt = ""
    if cross["available"]:
        okt, okr = cross["tx"]["ok"], cross["rx"]["ok"]
        cross_txt = ("；summary 交叉：TX " + _ok_mark(okt) + " / RX " + _ok_mark(okr)
                     + ("（对不上先查两侧窗口边界定义是否一致，不是先怀疑数据）"
                        if (okt is False or okr is False) else ""))
    out.append(f"- **总量（{name}）**：TX {fmt_bytes(tot['tx_bytes'])} / RX "
                f"{fmt_bytes(tot['rx_bytes'])} / {w['duration_s']:,.0f} s{cross_txt}。")
    return out


def render_md(results, opts=None):
    opts = opts or Opts()
    inp = results["input"]
    L = ["# KVC 报文大小特征分析报告", ""]
    L += ["## 1. 输入概览", "",
          f"- 输入芯片数：{inp['chips']}", ""]
    L += ["| 文件 | 芯片 | 数据行 | 未识别列 | 跳过行 |", "| --- | --- | --- | --- | --- |"]
    for fdesc in inp["files"]:
        L.append(f"| {fdesc['file']} | chip{fdesc['chip']} | {fdesc['rows']} | "
                 f"{', '.join(fdesc['ignored_cols']) or '-'} | {fdesc['skipped_rows']} |")
    L += [""]
    for n in inp["notes"]:
        L.append(f"- 注：{n}")

    for w in results["windows"]:
        L += [f"## 2. 窗口差分口径 — {w['name']}", ""]
        L.append(f"窗口 [{datetime.fromtimestamp(w['start']).strftime('%F %T')}, "
                 f"{datetime.fromtimestamp(w['end']).strftime('%F %T')}]，"
                 f"时长 {w['duration_s']:,.0f} s。"
                 + ("（整文件降级窗口，含窗口外流量）" if w["synthetic"] else ""))
        L += ["", "| 芯片 | 基线行 ts | 终线行 ts | 备注 |", "| --- | --- | --- | --- |"]
        for cid in sorted(w["caliber"]):
            cal = w["caliber"][cid]
            note = []
            if cal["left_trunc"]:
                note.append("左截断")
            if cal["right_trunc"]:
                note.append("右截断")
            if cal["no_coverage"]:
                note.append("无覆盖")
            L.append(f"| chip{cid} | {_ts_str(cal['baseline_ts'])} | {_ts_str(cal['final_ts'])} | "
                     f"{'; '.join(note) or '-'} |")
        L += [""]
        for n in w["caliber_notes"]:
            L.append(f"- 告警：{n}")

        L += ["## 3. 每方向平均报文（chip 口径）", ""]
        L.append(_chip_table(w, "tx"))
        L += ["", _chip_table(w, "rx"), ""]

        L += ["## 4. MTU 净荷拟合", ""]
        L.append(_mtu_table(w, "tx", opts))
        L += ["", _mtu_table(w, "rx", opts), "",
              "注：残差是计数器口径下的头开销估计（octets 记法随计数器定义），主要作"
              "拟合判据，不作协议栈解剖。", ""]

        L += ["## 5. RX 混合比估计（满帧占比）", "", _mixture_section(w, opts), ""]

        L += ["## 6. 错包校验", ""]
        for d in ("tx", "rx"):
            st = w["err"]["dirs"][d]
            label = d.upper()
            if st["status"] == "zero":
                L.append(f"窗口 {w['name']} {label}：Δerr 全 0 ✓（全部芯片均有有效差分）。")
            elif st["status"] == "nonzero":
                L.append(f"窗口 {w['name']} {label}：错包非零——")
                for e in w["err"]["nonzero"]:
                    if e["dir"] == d:
                        L.append(f"- chip{e['chip']} {label} +{e['delta']}")
                L.append("错包非零 = 计数器口径可能已污染，该方向包长结论降级（先归因）。")
            elif st["status"] == "unknown":
                L.append(f"窗口 {w['name']} {label}：未知（全部芯片缺 {d}_err 列差分，"
                         "零错包前提无法核验）。")
            else:
                L.append(f"窗口 {w['name']} {label}：未全覆盖（chip"
                         + ", chip".join(str(c) for c in st["chips_missing"])
                         + " 缺 err 列差分，有数据芯片均为零）——零错包前提未全覆盖。")
        L += [""]

        L += ["## 7. PFC 帧增量", ""]
        pfc_parts = []
        for d in ("tx", "rx"):
            v = w["pfc"][d]
            cov = w["pfc_cov"][d]
            if v is None:
                pfc_parts.append(f"{d.upper()} 未知（全部芯片缺 pfc_{d}_frames 列差分）")
            elif cov["missing"]:
                pfc_parts.append(
                    f"{d.upper()} Δ{fmt(v)} 帧（有数据芯片 {len(cov['have'])} 颗：chip"
                    + ", chip".join(str(c) for c in cov["have"]) + "；chip"
                    + ", chip".join(str(c) for c in cov["missing"]) + " 缺列）")
            else:
                pfc_parts.append(f"{d.upper()} Δ{fmt(v)} 帧"
                                 + ("→ 流控活跃证据，供 kvc-rate-profile-analyzer 交叉" if v else ""))
        L.append(f"窗口 {w['name']}：" + " / ".join(pfc_parts) + "。")
        L += [""]

        L += ["## 8. 窗口总量与对账", "",
              f"窗口 {w['name']}（实测 = 逐芯片差分求和）：",
              f"- TX：{fmt_bytes(w['totals']['tx_bytes'])}",
              f"- RX：{fmt_bytes(w['totals']['rx_bytes'])}",
              f"- duration：{w['duration_s']:,.0f} s", ""]
        cross = w["summary_cross"]
        if cross["available"]:
            L += ["| 项 | 采集器 summary | 本报告差分 | 相对差 | 判定 |", "| --- | --- | --- | --- | --- |"]
            for key in ("tx", "rx"):
                c = cross[key]
                if c["rel"] is not None:
                    rel = f"{c['rel']:.4%}"
                elif c.get("rel_na"):
                    rel = c["rel_na"]
                else:
                    rel = "-"
                ok_txt = _ok_mark(c["ok"]) + ("（缺字段）" if c["ok"] is None else "")
                L.append(f"| {key.upper()} bytes | {fmt(c['expect'])} | {fmt(c['actual'])} | "
                          f"{rel} | {ok_txt} |")
            cd = cross["duration"]
            L.append(f"| duration (s) | {fmt(cd['expect'])} | {fmt(cd['actual'])} | - | "
                     f"{_ok_mark(cd['ok'])}{'（缺字段）' if cd['ok'] is None else ''} |")
            if any(cross[k]["ok"] is False for k in ("tx", "rx")):
                L += ["", "对不上先查两侧窗口边界定义是否一致（采集器合计可能含窗口外"
                      "尾巴 / 复位芯片被剔除），不是先怀疑数据。"]
            if any(cross[k]["ok"] is None for k in ("tx", "rx", "duration")):
                L += ["", "N/A = summary 缺该字段（字段缺失是数据不齐，不是对账失败——"
                      "两侧窗口边界定义核查建议同上）。"]
        else:
            L.append("无 summary 交叉数据（无 summary.json，或其中无该窗口条目）→ "
                     "交叉对账降级为仅报实测总量。")
        L += [""]

        L += ["## 9. 结论", ""] + _conclusions(w, opts) + [""]

    L += ["---", "", DIRECTION_NOTE, "", AMPLIFY_NOTE, ""]
    return "\n".join(L)


# ---------- CLI ----------

def _parse_csv_ints(s, flag):
    """逗号分隔正整数列表（检视意见：非数字/非正数项裸 ValueError 崩溃）——
    逐项校验并以 SystemExit 点名参数，拒绝信息可操作。"""
    out = []
    for item in s.split(","):
        item = item.strip()
        if not item:
            continue
        try:
            val = int(item)
        except ValueError:
            raise SystemExit(f"{flag} 含非数字项 '{item}'（应为正整数逗号分隔，"
                             f"如 1024,1500,4096,8192,16384）")
        if val <= 0:
            raise SystemExit(f"{flag} 含非正数项 {val}（必须为正整数）")
        out.append(val)
    if not out:
        raise SystemExit(f"{flag} 未提供任何有效值")
    return out


def _guard_output_paths(input_paths, output_paths):
    """家族 guard 惯例（检视意见：-o 指向 chip0.csv 实测直接销毁 16 份原始计数
    数据；--json 指向 summary.json 同理可毁对账基准）——输出与输入文件集冲突
    即拒绝，写前失败给出可读错误。"""
    def norm(p):
        return os.path.normcase(os.path.abspath(p))
    input_set = {norm(p) for p in input_paths}
    for p in output_paths:
        if p and norm(p) in input_set:
            raise SystemExit(
                f"错误：输出路径与输入文件冲突（{p}）——拒绝覆盖输入数据，"
                f"请指定新的输出文件（-o/--json 不要指向 chip*.csv 或 summary.json）")


def main(argv=None):
    p = argparse.ArgumentParser(
        description="KVC RoCE chip 计数器差分分析（报文大小特征）")
    p.add_argument("input", help="chip CSV 目录或单个 chipN.csv")
    p.add_argument("-o", "--output", default="kvc_packet_size_report.md")
    p.add_argument("--json", dest="json_out", default=None, help="机器可读结果输出路径")
    p.add_argument("--mtu-candidates", default="1024,1500,4096,8192,16384")
    p.add_argument("--header-tol", type=int, default=64)
    p.add_argument("--small-frames", default="66,128,225,256,512")
    p.add_argument("--full-frame-bytes", type=int, default=None)
    p.add_argument("--window", nargs=3, action="append",
                   metavar=("NAME", "START", "END"), help="手工窗口，可多次")
    p.add_argument("--summary", default=None, help="summary.json 路径（默认输入目录内查找）")
    args = p.parse_args(argv)

    opts = Opts(mtu_candidates=_parse_csv_ints(args.mtu_candidates, "--mtu-candidates"),
                header_tol=args.header_tol,
                small_frames=_parse_csv_ints(args.small_frames, "--small-frames"),
                full_frame_bytes=args.full_frame_bytes)

    chips, notes = load_inputs(args.input)
    windows, wnotes = resolve_windows(chips, args.window)
    summary_path = args.summary or (
        os.path.join(args.input, "summary.json") if os.path.isdir(args.input) else None)
    summary, sum_note = load_summary(summary_path)
    if sum_note:
        notes.append(sum_note)
    # 输出覆盖守卫：输入文件集 = 全部 chip CSV（含单文件输入）+ summary.json
    input_paths = [chips[c]["path"] for c in chips]
    if summary_path and os.path.isfile(summary_path):
        input_paths.append(summary_path)
    _guard_output_paths(input_paths, [args.output, args.json_out])

    res = analyze(chips, windows, opts, summary)
    res["input"]["notes"] = notes + wnotes

    md = render_md(res, opts)
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    print(md)
    try:
        with open(args.output, "w", encoding="utf-8", newline="\n") as f:
            f.write(md + "\n")
    except OSError as e:
        raise SystemExit(f"错误：报告写入失败（{args.output}）: {e}")
    if args.json_out:
        try:
            with open(args.json_out, "w", encoding="utf-8", newline="\n") as f:
                json.dump(res, f, ensure_ascii=False, indent=2, default=str)
        except OSError as e:
            raise SystemExit(f"错误：JSON 结果写入失败（{args.json_out}）: {e}")
    print(f"\n[report] {args.output}" + (f" / [json] {args.json_out}" if args.json_out else ""),
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
