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
    summary = ap.load_summary(os.path.join(root, "summary.json"))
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
    res3 = ap.analyze(chips, wins, opts, ap.load_summary(os.path.join(root, "summary.json")))
    v3 = res3["windows"][0]["mtu"]["tx"]["verdict"]
    check("无法定档" in v3, f"锚例数据限候选 1024,1500 时应降级：{v3}")
    md = ap.render_md(res3, opts)
    check("无法定档" in md, "报告应呈现降级而非崩溃")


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
        run_cli_smoke(tmp, clean_root)
    print("ALL REGRESSION CHECKS PASSED")


if __name__ == "__main__":
    main()
