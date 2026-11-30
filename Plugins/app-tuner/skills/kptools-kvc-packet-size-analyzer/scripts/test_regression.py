# -*- coding: utf-8 -*-
"""kvc-packet-size-analyzer 回归自检：改动 analyze_packet_size.py 后必跑。

夹具（gen_synth_chips.py 生成，锚例量级对齐）：
  clean         ：TX 合计 4,101/chip0 4,107（满 4096 MTU）、RX 2,822（67% 满帧）、
                  零错包、PFC rx 2,300、总量 83.2 GiB/1811s、summary 交叉 ✓
  dirty_err     ：chip3 rx_err +5 → 必须检出并降级（先归因，不下定性结论）
  dirty_reset   ：chip5 rx_octets 复位 → 必须剔该芯片、RX 交叉 ✗（TX 不受影响）
  no_markers    ：无窗口标记 → 整文件降级窗口（含窗口外增量的语义验证）

防护的陷阱：① 累计值直除（夹具初始偏移 octets/packets ≈ 2,500 B ≠ 4,101）
② 窗口外增量进窗口差分（前后段增量存在，断言被排除）③ 错包/复位下仍下结论。

检视意见回归（PR #520 第二轮）：
  missing_cols / pfc_all_missing：err/pfc 列缺失 → 按覆盖情况记未知/缺测，
      不得记 0 或假绿 all_zero
  agg_missing_packets：缺包数差分的芯片不得进合计均值（防均值/MTU 判定推高）
  dev_chip_abs：最大偏离芯片按绝对偏差选取、方向保留（100/4000/4000 → 选 100）
  cross_zero_expect：预期/实测同为 0 → ✓（相对差标不适用，不当对账失败）
  bad_summary：坏 summary.json → 降级 note + 照常产出报告（不裸崩）
  output_guard：-o/--json 指向输入文件、gen --out 指向已有目录 → 拒绝覆盖
  window_name_sanitize：--window 用户可控名称消毒（|/换行 → _）
  verdict_quality_gate：错包窗口 TX/RX/jumbo 定性暂缓（测量值保留）
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import analyze_packet_size as ap  # noqa: E402
import gen_synth_chips as gd  # noqa: E402

TX_TOTAL_PKTS = gd.TX_TOTAL_PKTS
RX_TOTAL_PKTS = gd.RX_TOTAL_PKTS
RX_PKTS_PER_CHIP = RX_TOTAL_PKTS // 16  # 1,125,000（整除）


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


def analyze_dir(root, cli_windows=None):
    chips, _ = ap.load_inputs(root)
    wins, _ = ap.resolve_windows(chips, cli_windows or [])
    summary, _ = ap.load_summary(os.path.join(root, "summary.json"))
    return ap.analyze(chips, wins, ap.Opts(), summary)


def run_clean(tmp):
    root = os.path.join(tmp, "clean")
    gd.generate(root)
    res = analyze_dir(root)
    check(len(res["windows"]) == 1, "应有 1 个窗口")
    w = res["windows"][0]
    check(w["name"] == "s1b", f"窗口名 {w['name']}")
    check(abs(w["duration_s"] - 1811) <= 1.0, f"时长 {w['duration_s']}")

    tx = w["tx"]["agg"]
    check(abs(tx["avg"] - 4101) < 1.5, f"TX 合计均值 {tx['avg']}（累计直除陷阱会得 ~2500）")
    check(tx["packets"] == TX_TOTAL_PKTS,
          f"TX 窗口包数 {tx['packets']}（窗口外增量未排除）")
    check(abs(w["tx"]["per_chip"][0]["avg"] - 4107) < 1.5,
          f"chip0 TX 均值 {w['tx']['per_chip'][0]['avg']}")
    sp = w["tx"]["spread"]
    check(sp["max"] - sp["min"] >= 5.0, f"chip 离散度不足: {sp}")

    rx = w["rx"]["agg"]
    check(abs(rx["avg"] - 2822) < 2.0, f"RX 合计均值 {rx['avg']}")

    tm = w["mtu"]["tx"]
    f4096 = [f for f in tm["fits"] if f["payload"] == 4096]
    check(len(f4096) == 1 and abs(f4096[0]["residual"] - 5) < 1.5,
          f"TX 4096 拟合 {tm['fits']}")
    check(not tm["jumbo"], "TX 不应判 jumbo")
    check(not w["mtu"]["rx"]["fits"], "RX 不应命中满帧档")

    mix = w["mixture"]["dirs"]["rx"]
    a225 = [r["alpha"] for r in mix["rows"] if r["small"] == 225][0]
    check(a225 is not None and abs(a225 - 0.67) < 0.005, f"α(225) = {a225}")

    check(w["err"]["all_zero"], "干净样本应零错包")
    check(w["pfc"]["rx"] == 2300 and w["pfc"]["tx"] == 0,
          f"PFC {w['pfc']}")

    check(abs(w["totals"]["tx_bytes"] / ap.GIB - 83.2) < 0.01, "TX 总量 GiB")
    cross = w["summary_cross"]
    check(cross["tx"]["ok"] and cross["rx"]["ok"], f"summary 交叉 {cross}")
    check(w["totals"]["tx_bytes"] == cross["tx"]["expect"], "TX 差分应与 summary 精确一致")

    md = ap.render_md(res)
    for sec in ("输入概览", "窗口差分口径", "每方向平均报文", "MTU 净荷拟合",
                "混合比", "错包校验", "PFC 帧增量", "窗口总量与对账", "结论"):
        check(sec in md, f"报告缺章节: {sec}")
    check("方向口径注" in md and "总量放大豁免注" in md, "两注缺失")
    return root


def run_dirty_err(tmp):
    root = os.path.join(tmp, "dirty_err")
    gd.generate(root, err_chip=3, err_count=5)
    res = analyze_dir(root)
    w = res["windows"][0]
    check(not w["err"]["all_zero"], "错包必须检出")
    check(any(e["chip"] == 3 and e["dir"] == "rx" and e["delta"] == 5
              for e in w["err"]["nonzero"]), f"错包清单 {w['err']['nonzero']}")
    md = ap.render_md(res)
    check("降级" in md, "报告必须声明降级")
    check("先归因" in md, "结论必须先归因，不下定性结论")
    # 错包不影响其余口径的数值计算本身
    check(abs(w["tx"]["agg"]["avg"] - 4101) < 1.5, "TX 均值不应受 err 注入影响")


def run_dirty_reset(tmp):
    root = os.path.join(tmp, "dirty_reset")
    gd.generate(root, reset_chip=5)
    res = analyze_dir(root)
    w = res["windows"][0]
    check(any(r["chip"] == 5 and r["counter"] == "rx_octets" for r in w["reset"]),
          f"复位必须检出 {w['reset']}")
    check(5 not in w["rx"]["per_chip"], "复位芯片应从 RX 合计剔除")
    check(w["rx"]["agg"]["packets"] == RX_TOTAL_PKTS - RX_PKTS_PER_CHIP,
          f"RX 合计包数 {w['rx']['agg']['packets']}")
    check(5 in w["tx"]["per_chip"], "TX 未复位，chip5 不应从 TX 剔除")
    cross = w["summary_cross"]
    check(cross["tx"]["ok"], "TX 交叉应 ✓（TX 无复位）")
    check(not cross["rx"]["ok"], "RX 交叉应 ✗（复位芯片被剔除，两侧口径不再对齐）")
    md = ap.render_md(res)
    check("复位" in md, "报告必须点名复位")


def run_dirty_reset_regrow(tmp):
    """检视意见回归：窗口中途复位 + 末行回基线之上——端点差值为正，
    只有逐行递减扫描能检出（此前只比窗口两端 → w["reset"]=[] 假绿）。"""
    root = os.path.join(tmp, "dirty_reset_regrow")
    gd.generate(root, reset_regrow_chip=7)
    res = analyze_dir(root)
    w = res["windows"][0]
    check(any(r["chip"] == 7 and r["counter"] == "rx_octets" for r in w["reset"]),
          f"复位回长形态必须经逐行递减扫描检出（端点差值为正）：{w['reset']}")
    check(7 not in w["rx"]["per_chip"], "复位回长芯片应从 RX 合计剔除")
    check(7 in w["tx"]["per_chip"], "TX 未复位，chip7 不应从 TX 剔除")
    md = ap.render_md(res)
    check("复位" in md, "报告必须点名复位")


def run_jumbo_above_candidates(tmp):
    """检视意见回归（P2）：均值高于全部 MTU 候选档（一线 jumbo 常态）——
    此前 min() 空序列 ValueError 崩溃无产物，应降级注明。"""
    root = os.path.join(tmp, "clean_jumbo")
    gd.generate(root)
    res = analyze_dir(root)
    w = res["windows"][0]
    # 构造超档均值：TX 均值 16,606 > 最大候选 16,384
    res2 = {"input": res["input"], "windows": []}
    for w0 in res["windows"]:
        w2 = dict(w0)
        w2["mtu"] = {}
        for d in ("tx", "rx"):
            mean_val = 16606.0
            fits, jumbo = ap._fit_mtu(mean_val, ap.Opts().mtu_candidates,
                                      ap.Opts().header_tol)
            w2["mtu"][d] = {"mean": mean_val, "fits": fits, "jumbo": jumbo,
                            "verdict": ap._mtu_verdict(mean_val, fits, jumbo,
                                                       ap.Opts().mtu_candidates)}
        res2["windows"].append(w2)
    v = res2["windows"][0]["mtu"]["tx"]["verdict"]
    check("无法定档" in v and "高于全部候选净荷" in v,
          f"超档均值应降级注明而非 min() 崩溃：{v}")
    check("16,384" in v, f"降级文案应点名最大候选与超出量：{v}")
    # 锚例数据 + --mtu-candidates 1024,1500（TX 均值 4,101 同样超档）也走降级
    chips, _ = ap.load_inputs(root)
    wins, _ = ap.resolve_windows(chips, [])
    opts = ap.Opts(mtu_candidates=[1024, 1500])
    res3 = ap.analyze(chips, wins, opts, ap.load_summary(os.path.join(root, "summary.json"))[0])
    v3 = res3["windows"][0]["mtu"]["tx"]["verdict"]
    check("无法定档" in v3, f"锚例数据限候选 1024,1500 时应降级：{v3}")
    md = ap.render_md(res3, opts)
    check("无法定档" in md, "报告应呈现降级而非崩溃")


def _write_chip_csv(path, chip, ts_rows, win_name="w1",
                    win=("2026-11-27 10:00:05", "2026-11-27 10:09:55"),
                    cols=None):
    cols = list(cols) if cols is not None else list(gd.COLS)
    lines = [f"# roce_chip start 2026-11-27 10:00:00 chip={chip} interval=5",
             f"# WINDOW {win_name} start={win[0]} end={win[1]}",
             "ts," + ",".join(cols)]
    for ts, vals in ts_rows:
        lines.append(ts + "," + ",".join(str(vals[c]) for c in cols))
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")


def _drop_columns(src, dst, drop_cols):
    """把 chip CSV 的指定列整列删除（构造"缺 err/pfc 列"负样本）。"""
    with open(src, encoding="utf-8") as f:
        lines = f.read().splitlines()
    header_idx = next(i for i, ln in enumerate(lines)
                      if ln and not ln.startswith("#") and ln.split(",")[0] == "ts")
    names = lines[header_idx].split(",")[1:]
    kill = set()
    for c in drop_cols:
        if c in names:
            kill.add(names.index(c) + 1)
    out = []
    for i, ln in enumerate(lines):
        if i < header_idx or not ln.strip():
            out.append(ln)
            continue
        parts = ln.split(",")
        out.append(",".join(p for j, p in enumerate(parts) if j not in kill))
    with open(dst, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out) + "\n")


def run_missing_cols(tmp):
    """检视意见回归：err 列全缺 → 零错包必须记"未知"而非 all_zero=true 假绿；
    某芯片缺 pfc 列 → 该芯片缺测注明，不按 0 计。"""
    root = os.path.join(tmp, "missing_cols")
    gd.generate(root)
    for c in range(16):
        _drop_columns(os.path.join(root, f"chip{c}.csv"),
                     os.path.join(root, f"chip{c}.csv"),
                     ["tx_err", "rx_err"])
    _drop_columns(os.path.join(root, "chip2.csv"),
                  os.path.join(root, "chip2.csv"),
                  ["pfc_tx_frames", "pfc_rx_frames"])
    res = analyze_dir(root)
    w = res["windows"][0]
    check(not w["err"]["all_zero"], "err 列全缺时不得给零错包通过结论")
    check(w["err"]["dirs"]["tx"]["status"] == "unknown"
          and w["err"]["dirs"]["rx"]["status"] == "unknown",
          f"err 列全缺应记未知：{w['err']['dirs']}")
    check(w["pfc"]["tx"] is not None and w["pfc"]["rx"] is not None,
          "部分芯片有 pfc 数据时总量仍应给出（chip2 缺测注明）")
    check(w["pfc_cov"]["tx"]["missing"] == [2] and w["pfc_cov"]["rx"]["missing"] == [2],
          f"chip2 缺 pfc 列应进缺测清单：{w['pfc_cov']}")
    check(w["pfc"]["rx"] == 2300 - gd._distribute(2300, 16)[2],
          f"pfc 合计应只含有数据芯片：{w['pfc']['rx']}")
    md = ap.render_md(res)
    check("未知" in md and "缺列" in md, "报告必须呈现缺测/未知而非假绿")


def run_pfc_all_missing(tmp):
    """检视意见回归：pfc 列全缺 → 全部缺测时返回未知（None），报告写"未知"。"""
    root = os.path.join(tmp, "pfc_all_missing")
    gd.generate(root)
    for c in range(16):
        _drop_columns(os.path.join(root, f"chip{c}.csv"),
                      os.path.join(root, f"chip{c}.csv"),
                      ["pfc_tx_frames", "pfc_rx_frames"])
    res = analyze_dir(root)
    w = res["windows"][0]
    check(w["pfc"]["tx"] is None and w["pfc"]["rx"] is None,
          f"pfc 全缺应为 None（未知）而非 0：{w['pfc']}")
    md = ap.render_md(res)
    check("未知" in md, "PFC 全缺时报告必须写未知")


def run_agg_missing_packets(tmp):
    """检视意见回归：某芯片有字节差分、缺包数差分——其字节不得进均值分母口径
    （合计均值与 MTU 判定会被推高），均值只用双有效的同一组芯片。"""
    root = os.path.join(tmp, "agg_missing_pkt")
    gd.generate(root)
    _drop_columns(os.path.join(root, "chip3.csv"),
                  os.path.join(root, "chip3.csv"),
                  ["rx_packets"])
    res = analyze_dir(root)
    w = res["windows"][0]
    check(w["rx"]["agg"]["missing_packets"] == [3],
          f"缺包数差分的芯片应列入缺项：{w['rx']['agg']}")
    check(3 not in w["rx"]["agg"]["avg_chips"], "chip3 不得进均值口径")
    check(abs(w["rx"]["agg"]["avg"] - 2822) < 2.0,
          f"均值应不受缺包数芯片影响（仍 ~2822）：{w['rx']['agg']['avg']}")
    # 字节总量仍计入全部有字节数的芯片（对账口径不丢源）
    clean = analyze_dir(os.path.join(tmp, "clean"))
    check(w["rx"]["bytes"] == clean["windows"][0]["rx"]["bytes"],
          "chip3 的字节数仍应计入总量对账")
    md = ap.render_md(res)
    check("缺包数差分" in md, "报告必须注明均值口径排除了缺包数芯片")


def run_dev_chip_abs(tmp):
    """检视意见回归：三芯片均值 100/4000/4000、合计 2700——最大偏离应选
    chip0（|−2600|）而非均值最大的 4000 芯片；偏差方向保留正负号。"""
    root = os.path.join(tmp, "dev_abs")
    os.makedirs(root, exist_ok=True)
    for c, rx_bytes in ((0, 100_000), (1, 4_000_000), (2, 4_000_000)):
        rows = [("2026-11-27 10:00:00",
                 dict(tx_octets=4_096_000, tx_packets=1000, rx_octets=1000,
                      rx_packets=10, tx_err=0, rx_err=0,
                      pfc_tx_frames=0, pfc_rx_frames=0)),
                ("2026-11-27 10:09:00",
                 dict(tx_octets=4_096_000 + 4_096_000, tx_packets=2000,
                      rx_octets=1000 + rx_bytes, rx_packets=1010,
                      tx_err=0, rx_err=0, pfc_tx_frames=0, pfc_rx_frames=0))]
        _write_chip_csv(os.path.join(root, f"chip{c}.csv"), c, rows)
    res = analyze_dir(root)
    w = res["windows"][0]
    sp = w["rx"]["spread"]
    check(sp["max_dev_chip"] == 0, f"最大偏离应选 chip0（绝对偏差最大）：{sp}")
    check(abs(sp["max_dev"] - (-2600.0)) < 1.0,
          f"偏差方向应保留符号（chip0 = −2600）：{sp['max_dev']}")
    check(abs(w["rx"]["agg"]["avg"] - 2700.0) < 1.0,
          f"合计均值应 2700：{w['rx']['agg']['avg']}")


def run_cross_zero_expect(tmp):
    """检视意见回归：无流量方向预期/实测同为 0 → ok 应 ✓（相对差标不适用），
    而非相对差 None 被当对账失败。"""
    root = os.path.join(tmp, "cross_zero")
    os.makedirs(root, exist_ok=True)
    vals = dict(tx_octets=1000, tx_packets=10, rx_octets=500, rx_packets=5,
                tx_err=0, rx_err=0, pfc_tx_frames=0, pfc_rx_frames=0)
    rows = [("2026-11-27 10:00:00", vals),
            ("2026-11-27 10:09:00", vals)]  # 零差分
    _write_chip_csv(os.path.join(root, "chip0.csv"), 0, rows)
    with open(os.path.join(root, "summary.json"), "w", encoding="utf-8") as f:
        json.dump({"windows": {"w1": {"tx_bytes": 0, "rx_bytes": 0,
                                      "duration_s": 590}}}, f)
    res = analyze_dir(root)
    cross = res["windows"][0]["summary_cross"]
    check(cross["tx"]["ok"] is True and cross["rx"]["ok"] is True,
          f"0 vs 0 应判 ✓：{cross}")
    check(cross["tx"]["rel"] is None, "预期为 0 时相对差应标不适用")
    md = ap.render_md(res)
    check("不适用" in md, "报告中相对差应标注不适用（预期为 0）")


def run_bad_summary(tmp):
    """检视意见回归：summary.json 存在但坏 JSON → 降级 note + 照常产出报告，
    而非 JSONDecodeError 裸崩（rc=1 无产物）。"""
    root = os.path.join(tmp, "bad_summary")
    gd.generate(root)
    with open(os.path.join(root, "summary.json"), "w", encoding="utf-8") as f:
        f.write('{"windows": {"s1b": {"tx_bytes": 89')  # 截断的坏 JSON
    out_md = os.path.join(tmp, "bad_summary_report.md")
    proc = subprocess.run(
        [sys.executable, os.path.join(HERE, "analyze_packet_size.py"),
         root, "-o", out_md],
        capture_output=True, text=True, encoding="utf-8", timeout=120)
    check(proc.returncode == 0, f"坏 summary 应降级不崩溃：rc={proc.returncode} "
                                f"{proc.stderr[-300:]}")
    check("Traceback" not in proc.stderr, "坏 summary 不应裸 traceback")
    with open(out_md, encoding="utf-8") as fh:
        md = fh.read()
    check("解析失败" in md, "报告应注明 summary 解析失败并降级交叉对账")


def run_output_guard(tmp):
    """检视意见回归：-o/--json 指向输入文件（chip0.csv / summary.json）必须拒绝，
    不得覆盖输入数据（家族 guard 惯例）。"""
    root = os.path.join(tmp, "guard_src")
    gd.generate(root)
    chip0 = os.path.join(root, "chip0.csv")
    with open(chip0, encoding="utf-8") as fh:
        first_line_before = fh.readline()
    for flag, target in (("-o", chip0), ("--json", os.path.join(root, "summary.json"))):
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, "analyze_packet_size.py"),
             root, flag, target],
            capture_output=True, text=True, encoding="utf-8", timeout=120)
        check(proc.returncode != 0, f"{flag} 指向输入文件应被拒绝")
        out = proc.stderr + proc.stdout
        check("冲突" in out and "Traceback" not in out,
              f"拒绝信息应可读且点名冲突：{out[-200:]}")
    with open(chip0, encoding="utf-8") as fh:
        check(fh.readline() == first_line_before, "chip0.csv 不得被覆盖")
    with open(os.path.join(root, "summary.json"), encoding="utf-8") as fh:
        check(json.load(fh)["windows"], "summary.json 不得被覆盖")
    # gen_synth_chips 的 --out 指向已有目录同样拒绝
    proc = subprocess.run(
        [sys.executable, os.path.join(HERE, "gen_synth_chips.py"), "--out", root],
        capture_output=True, text=True, encoding="utf-8", timeout=120)
    check(proc.returncode != 0, "gen --out 指向已有采集目录应被拒绝")
    check("拒绝覆盖" in (proc.stderr + proc.stdout),
          "gen 拒绝信息应提示使用新的输出目录")
    with open(chip0, encoding="utf-8") as fh:
        check(fh.readline() == first_line_before, "gen 也不得覆盖 chip0.csv")


def run_window_name_sanitize(tmp, clean_root):
    """检视意见回归：--window 用户可控名称含 |/换行 → 消毒后进报告，不破坏
    Markdown 表格结构。"""
    chips, _ = ap.load_inputs(clean_root)
    wins, notes = ap.resolve_windows(
        chips, [["evil|name", "2026-11-27 10:00:05", "2026-11-27 10:09:55"]])
    names = [w["name"] for w in wins]
    check("evil_name" in names, f"窗口名应被消毒：{names}")
    check("evil|name" not in names, "原始名不得进入结果")
    check(any("消毒" in n for n in notes), f"消毒应留 note：{notes}")
    res = ap.analyze(chips, wins, ap.Opts(), None)
    md = ap.render_md(res)
    check("evil|name" not in md, "报告不得含未消毒的管道符窗口名")
    check("evil_name" in md, "报告应含消毒后窗口名")


def run_verdict_quality_gate(tmp):
    """检视意见回归：错包非零的窗口，受影响方向（本夹具为 RX）必须暂缓定性
    （保留测量值）；TX 方向不受 err 污染，定性保留；jumbo 判定同窗口质量门控。"""
    root = os.path.join(tmp, "quality_gate")
    gd.generate(root, err_chip=3, err_count=5)
    res = analyze_dir(root)
    w = res["windows"][0]
    check(w["mtu"]["tx"]["fits"], "夹具 TX 本应拟合 4096（测量值保留前提）")
    md = ap.render_md(res)
    check("暂缓定性" in md, "受影响方向（RX）结论必须暂缓定性")
    check("（测量值保留；该方向窗口质量异常" in md, "测量值保留必须显式声明")
    check("jumbo 判定暂缓" in md, "jumbo 判定同窗口质量门控")
    # RX 定性结论不得出现（混合流判读被门控）
    rx_lines = [ln for ln in md.splitlines() if ln.startswith("- **RX（")]
    check(all("非纯控制流" not in ln for ln in rx_lines),
          f"受影响方向的定性结论必须门控：{rx_lines}")


def run_cli_param_guard(tmp, clean_root):
    """检视意见回归（P3）：--mtu-candidates/--small-frames 非数字或非正数
    应 SystemExit 点名参数，而非裸 ValueError traceback。"""
    for flag, bad in (("--mtu-candidates", "abc"), ("--mtu-candidates", "1024,0"),
                      ("--small-frames", "66,abc"), ("--small-frames", "-128")):
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, "analyze_packet_size.py"),
             clean_root, "-o", os.path.join(tmp, "guard.md"), flag, bad],
            capture_output=True, text=True, encoding="utf-8", timeout=120)
        check(proc.returncode != 0, f"{flag} {bad} 应被拒绝")
        out = proc.stderr + proc.stdout
        check(flag in out, f"拒绝信息应点名 {flag}（{bad}），实际 {out[-200:]}")
        check("Traceback" not in out, f"{flag} {bad} 不应裸 traceback")


def run_no_markers(tmp):
    root = os.path.join(tmp, "no_markers")
    gd.generate(root, no_window_markers=True)
    chips, _ = ap.load_inputs(root)
    wins, notes = ap.resolve_windows(chips, [])
    check(len(wins) == 1 and wins[0].get("synthetic"), "应降级为整文件窗口")
    check(any("整文件" in n for n in notes), f"应注明降级 {notes}")
    res = ap.analyze(chips, wins, ap.Opts(), None)
    w = res["windows"][0]
    # 整文件窗口语义：首行→末行，含窗口外增量（post 每 chip 8 行 × 8 包 × 16 芯片）
    check(w["tx"]["agg"]["packets"] == TX_TOTAL_PKTS + 16 * 64,
          f"整文件 TX 包数 {w['tx']['agg']['packets']}（语义验证）")
    md = ap.render_md(res)
    check("整文件" in md, "报告必须注明整文件降级窗口")


def run_cli_smoke(tmp, clean_root):
    out_md = os.path.join(tmp, "cli_report.md")
    out_json = os.path.join(tmp, "cli_results.json")
    proc = subprocess.run(
        [sys.executable, os.path.join(HERE, "analyze_packet_size.py"),
         clean_root, "-o", out_md, "--json", out_json],
        capture_output=True, text=True, encoding="utf-8")
    check(proc.returncode == 0, f"CLI 退出码 {proc.returncode}: {proc.stderr[-500:]}")
    check(os.path.exists(out_md) and os.path.exists(out_json), "CLI 未落盘产物")
    with open(out_md, encoding="utf-8") as fh:
        md = fh.read()
    for sec in ("输入概览", "窗口差分口径", "每方向平均报文", "MTU 净荷拟合",
                "混合比", "错包校验", "PFC 帧增量", "窗口总量与对账", "结论"):
        check(sec in md, f"CLI 报告缺章节: {sec}")
    with open(out_json, encoding="utf-8") as fh:
        data = json.load(fh)
    check(abs(data["windows"][0]["tx"]["agg"]["avg"] - 4101) < 1.5,
          "CLI json 的 TX 均值不符")


def main():
    with tempfile.TemporaryDirectory(prefix="kvc_pkt_regr_") as tmp:
        clean_root = run_clean(tmp)
        run_dirty_err(tmp)
        run_dirty_reset(tmp)
        run_dirty_reset_regrow(tmp)
        run_no_markers(tmp)
        run_jumbo_above_candidates(tmp)
        run_cli_param_guard(tmp, clean_root)
        run_missing_cols(tmp)
        run_pfc_all_missing(tmp)
        run_agg_missing_packets(tmp)
        run_dev_chip_abs(tmp)
        run_cross_zero_expect(tmp)
        run_bad_summary(tmp)
        run_output_guard(tmp)
        run_window_name_sanitize(tmp, clean_root)
        run_verdict_quality_gate(tmp)
        run_cli_smoke(tmp, clean_root)
    print("ALL REGRESSION CHECKS PASSED")


if __name__ == "__main__":
    main()
