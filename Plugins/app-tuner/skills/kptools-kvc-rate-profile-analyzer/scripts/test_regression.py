#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_regression.py — kptools-kvc-rate-profile-analyzer 回归自检

干净样本全断言 + 负样本全检出。改动 analyze_rate_profile.py /
gen_synth_timeline.py 后必须跑通本脚本再交付。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
GEN = os.path.join(HERE, "gen_synth_timeline.py")
ANA = os.path.join(HERE, "analyze_rate_profile.py")

FAILS = []
PASSES = []


def check(name, cond, detail=""):
    if cond:
        PASSES.append(name)
        print("  [PASS] %s" % name)
    else:
        FAILS.append(name)
        print("  [FAIL] %s  %s" % (name, detail))


def run(cmd):
    p = subprocess.run([sys.executable] + cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if p.returncode != 0:
        print(p.stdout[-2000:] if p.stdout else "")
        print(p.stderr[-2000:] if p.stderr else "", file=sys.stderr)
    return p


def analyze(root, extra=None, jsonname="out.json"):
    out = os.path.join(root, jsonname)
    dirs = [os.path.join(root, "src%d" % i) for i in range(4)]
    cmd = [ANA] + dirs + ["--bench", os.path.join(root, "bench_synth.json"),
                          "--json", out,
                          "--link-capacity-gbps", "200",
                          "--link-caliber", "200G/die 多租户测试组",
                          "--dest-caliber", "单目的聚合（4×源节点→单一目的节点）",
                          "-o", os.path.join(root, "report.md")]
    if extra:
        cmd = [ANA] + extra
    p = run(cmd)
    j = None
    if os.path.exists(out):
        with open(out, "r", encoding="utf-8") as f:
            j = json.load(f)
    return p, j


MIB_ = 1024.0 * 1024.0
CHIP_COLS = "ts,tx_octets,tx_packets,rx_octets,rx_packets,tx_err,rx_err,pfc_tx_frames,pfc_rx_frames"


def mk_chip(path, rows, markers=None):
    """最小 chip CSV：rows = [(ts, tx_bytes)]，累计值由调用方给出。"""
    lines = []
    for (n, s, e) in (markers or []):
        lines.append("# WINDOW %s start=%s end=%s" % (n, s, e))
    lines.append(CHIP_COLS)
    for (t, tx) in rows:
        lines.append("%s,%d,%d,0,0,0,0,0,0" % (t, tx, max(0, int(tx / 4100.0))))
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")


def mk_bench(path, groups, requests):
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"groups": groups, "requests": requests}, f, indent=1)


def main():
    tmp = tempfile.mkdtemp(prefix="kvcrp_reg_")
    clean = os.path.join(tmp, "clean")
    try:
        print("== 生成干净合成数据 ==")
        run([GEN, clean])

        print("== 干净样本：全参数分析 ==")
        p, j = analyze(clean)
        check("analyzer exit 0", p.returncode == 0, p.stderr[-500:] if p.stderr else "")
        check("json produced", j is not None)
        if j is None:
            print("FATAL: no json; abort")
            return 1

        ws = {(x["dir"], x["window"]): x for x in j["window_stats"]}
        s = ws[("src0", "s_serial")]
        check("time-avg per-chip ~2.9 (anchor)", abs(s["per_chip_avg_mibs"] - 2.907) < 0.05,
              "got %s" % s["per_chip_avg_mibs"])
        check("peak sample ~2634 (anchor, lower bound)",
              abs(j["peak"]["global_per_chip_1s_mibs"] - 2634.0) < 6.0,
              "got %s" % j["peak"]["global_per_chip_1s_mibs"])
        g = j["granularity"]
        check("nonzero min ~35 (anchor)", abs(g["nonzero_min_mibs"] - 35.0) < 3.0,
              "got %s" % g["nonzero_min_mibs"])
        check("nonzero max ~2634 (anchor)", abs(g["nonzero_max_mibs"] - 2634.0) < 6.0,
              "got %s" % g["nonzero_max_mibs"])
        check("nonzero fraction computed", g["nonzero_fraction"] is not None and 0 < g["nonzero_fraction"] < 0.2,
              "got %s" % g["nonzero_fraction"])
        check("bucket 0.2s not degraded", g["bucket_s"] == 0.2 and g["poll_interval_median_s"] <= 0.2,
              "bucket=%s interval=%s" % (g["bucket_s"], g["poll_interval_median_s"]))

        # 突发：s_serial src0 = 2 个 1.0s 突发
        sb = j["bursts"]["by_window"].get("s_serial", [])
        src0 = [x for x in sb if x["dir"] == "src0"]
        check("s_serial bursts = 2", len(src0) == 1 and len(src0[0]["bursts"]) == 2,
              "got %s" % [len(x["bursts"]) for x in src0])
        if src0 and len(src0[0]["bursts"]) == 2:
            durs = [b["dur_s"] for b in src0[0]["bursts"]]
            check("s_serial burst dur ~1.0s each", all(abs(d - 1.0) < 0.06 for d in durs),
                  "got %s" % durs)
            check("s_serial burst agg mean ~42GB/s", all(abs(b["agg_mean_mibs"] - 42144) < 1500 for b in src0[0]["bursts"]),
                  "got %s" % [b["agg_mean_mibs"] for b in src0[0]["bursts"]])

        # 时钟桥 +1.5
        check("clock offset ~+1.5", j["bench"]["offset_s"] is not None and abs(j["bench"]["offset_s"] - 1.5) < 0.05,
              "got %s" % j["bench"]["offset_s"])
        att = [a for a in j["bench"]["attributions"] if a["group"] == "s_serial"]
        check("s_serial 2 requests attributed", len(att) == 2, "got %d" % len(att))
        if len(att) == 2:
            check("req covered burst ~1.0s", all(abs(a["covered_burst_s"] - 1.0) < 0.06 for a in att),
                  "got %s" % [a["covered_burst_s"] for a in att])
            check("inter-burst gap ~899 (≈请求周期)", att[0]["inter_burst_gap_s"] is not None
                  and abs(att[0]["inter_burst_gap_s"] - 899.0) < 3.0,
                  "got %s" % att[0]["inter_burst_gap_s"])
            check("request period 900", att[0]["request_period_s"] is not None
                  and abs(att[0]["request_period_s"] - 900.0) < 0.1,
                  "got %s" % att[0]["request_period_s"])

        # 锯齿 + PFC
        saw4 = [x for x in j["sawtooth"] if x["window"] == "s_conc4"]
        check("s_conc4 sawtooth flagged", len(saw4) >= 4 and all(x["flagged"] for x in saw4),
              "got %s" % [(x["flagged"], x["score"]) for x in saw4])
        check("sawtooth verdict: 锯齿与 PFC 节控吻合", any("吻合" in x["verdict"] for x in saw4),
              "got %s" % [x["verdict"] for x in saw4])
        check("sawtooth PFC idle = 0 (not other bursts)", all(x["pfc_rx_idle"] == 0 for x in saw4),
              "got %s" % [x["pfc_rx_idle"] for x in saw4])

        # 封顶
        check("capped at s_conc16", j["cap"].get("capped_at") == "s_conc16",
              "got %s" % j["cap"].get("capped_at"))
        check("cap in 150-180 GB/s", 150 <= j["cap"]["global_agg_peak_gibs"] <= 180,
              "got %s" % j["cap"]["global_agg_peak_gibs"])
        check("bottleneck reading: shared fabric", "共享交换网" in j["cap"].get("location_reading", ""),
              "got %s" % j["cap"].get("location_reading", ""))

        # 利用率
        u = j["utilization"]
        check("utilization provided with caliber", u.get("provided") and "200G/die" in u.get("caliber", ""))
        check("per-chip peak util ~11%", u.get("per_chip_peak_util") is not None
              and abs(u["per_chip_peak_util"] - 0.1105) < 0.006,
              "got %s" % u.get("per_chip_peak_util"))
        check("agg peak util ~10.5%", u.get("agg_peak_util") is not None
              and abs(u["agg_peak_util"] - 0.1049) < 0.006,
              "got %s" % u.get("agg_peak_util"))

        # 对账
        check("summary crosscheck all ok", j["crosscheck"] and all(c["ok"] for c in j["crosscheck"]),
              "got %s" % [(c["dir"], c["window"], c["rel_diff"]) for c in j["crosscheck"] if not c["ok"]])

        # 干净跑无降级
        check("clean run no degradations", not j["degradations"],
              "got %s" % j["degradations"])

        # ---- 新特性：RX 镜像 / 无采集行 / 判别据 / 桶剖面 / 间隙剔除 ----
        s_rx = ws[("src0", "s_serial")]
        check("RX mirror totals present (≈0.1% TX)",
              s_rx.get("rx_bytes", 0) > 0 and abs(s_rx["rx_bytes"] / s_rx["tx_bytes"] - 0.001) < 0.01,
              "rx=%s tx=%s" % (s_rx.get("rx_bytes"), s_rx["tx_bytes"]))
        check("no-data dir flagged (src1-3 @ s_serial)",
              all(not ws[(d, "s_serial")].get("has_rows", True) for d in ("src1", "src2", "src3"))
              and ws[("src0", "s_serial")].get("has_rows", False),
              "got %s" % [(d, ws[(d, "s_serial")].get("has_rows")) for d in ("src0", "src1")])
        capj = j["cap"]
        check("discriminator present (solo vs cap per-chip ratio)",
              capj.get("solo_vs_cap_per_chip_peak_ratio") is not None
              and abs(capj["solo_vs_cap_per_chip_peak_ratio"] - 2634.0 / 2500.0) < 0.01,
              "got %s" % capj.get("solo_vs_cap_per_chip_peak_ratio"))
        check("discriminator flags per-die-shaper alternative (ratio<1.15)",
              "不排除源端每 die 限幅" in capj.get("discriminator", ""),
              "got %s" % capj.get("discriminator", ""))
        check("location reading marked hypothesis-grade",
              "假设级" in capj.get("location_reading", ""),
              "got %s" % capj.get("location_reading", ""))
        report_path = os.path.join(clean, "report.md")
        check("report has climb-peak-fall profile section",
              os.path.exists(report_path) and "爬升" in open(report_path, encoding="utf-8").read()
              and "峰值桶速率" in open(report_path, encoding="utf-8").read())
        check("gap intervals excluded from sample stats",
              j["granularity"].get("gap_intervals_excluded", 0) >= 6,
              "got %s" % j["granularity"].get("gap_intervals_excluded"))

        # ---- 负样本 1：无 bench ----
        print("== 负样本：无 bench epoch ==")
        out1 = os.path.join(clean, "nobench.json")
        p1 = run([ANA] + [os.path.join(clean, "src%d" % i) for i in range(4)]
                 + ["--json", out1, "-o", os.path.join(clean, "r_nobench.md")])
        with open(out1, "r", encoding="utf-8") as f:
            j1 = json.load(f)
        check("no-bench: attribution degraded", not j1["bench"]["provided"]
              and any("bench" in d for d in j1["degradations"]),
              "degs=%s" % j1["degradations"])

        # ---- 负样本 2：无链路能力 ----
        print("== 负样本：无链路能力 ==")
        out2 = os.path.join(clean, "nocap.json")
        run([ANA] + [os.path.join(clean, "src%d" % i) for i in range(4)]
            + ["--bench", os.path.join(clean, "bench_synth.json")]
            + ["--json", out2, "-o", os.path.join(clean, "r_nocap.md")])
        with open(out2, "r", encoding="utf-8") as f:
            j2 = json.load(f)
        check("no-capacity: utilization degraded", not j2["utilization"]["provided"]
              and any("链路能力" in d for d in j2["degradations"]))

        # ---- 负样本 3：计数器复位 ----
        print("== 负样本：计数器复位注入 ==")
        rst = os.path.join(tmp, "reset")
        run([GEN, rst, "--inject-reset"])
        out3 = os.path.join(rst, "out.json")
        run([ANA] + [os.path.join(rst, "src%d" % i) for i in range(4)]
            + ["--bench", os.path.join(rst, "bench_synth.json")]
            + ["--json", out3, "-o", os.path.join(rst, "r.md")])
        with open(out3, "r", encoding="utf-8") as f:
            j3 = json.load(f)
        check("reset detected & flagged", j3["counter_resets"]
              and any("复位" in d for d in j3["degradations"]))

        # ---- 负样本 4：窗口标记冲突 ----
        print("== 负样本：WINDOW 标记冲突 ==")
        mcf = os.path.join(tmp, "conflict")
        run([GEN, mcf, "--inject-marker-conflict"])
        out4 = os.path.join(mcf, "out.json")
        run([ANA] + [os.path.join(mcf, "src%d" % i) for i in range(4)]
            + ["--json", out4, "-o", os.path.join(mcf, "r.md")])
        with open(out4, "r", encoding="utf-8") as f:
            j4 = json.load(f)
        check("marker conflict detected", j4["window_conflicts"]
              and any("异界" in d for d in j4["degradations"]))

        # ---- 负样本 5：bw_timeline 聚合-only ----
        print("== 负样本：bw_timeline 聚合-only ==")
        bwd = os.path.join(tmp, "bwdemo")
        run([GEN, os.path.join(tmp, "bwsrc"), "--bw-demo", bwd])
        out5 = os.path.join(bwd, "out.json")
        p5 = run([ANA, bwd, "--json", out5, "-o", os.path.join(bwd, "r.md")])
        check("bw_timeline run exit 0", p5.returncode == 0)
        with open(out5, "r", encoding="utf-8") as f:
            j5 = json.load(f)
        check("bw_timeline aggregate-only degraded",
              any("聚合-only" in d for d in j5["degradations"]),
              "degs=%s" % j5["degradations"])
        check("bw_timeline per-chip caliber suppressed (None)",
              all(x["per_chip_peak_mibs"] is None and x["per_chip_avg_mibs"] is None
                  for x in j5["window_stats"]))

        # ---- 检视意见回归（PR #543 第二轮） ----
        print("== 检视意见回归 ==")

        # 1. 输入不可读 → exit 3（此前 exit 2 / 畸形值裸 traceback exit 1）
        bad = os.path.join(tmp, "bad_in")
        os.makedirs(bad, exist_ok=True)
        p_e3 = run([ANA, bad, "--json", os.path.join(bad, "o.json")])
        check("unusable dirs exit 3", p_e3.returncode == 3,
              "rc=%s" % p_e3.returncode)
        check("exit-3 single-line error names 输入不可读",
              "输入不可读" in (p_e3.stderr or "") and "Traceback" not in (p_e3.stderr or ""))

        # 2. 不可用目录混在有效输入中 → 降级清单点名（不再静默少源）
        mix = os.path.join(tmp, "mixdir")
        os.makedirs(os.path.join(mix, "good"), exist_ok=True)
        os.makedirs(os.path.join(mix, "oops"), exist_ok=True)
        mk_chip(os.path.join(mix, "good", "chip0.csv"),
                [(0.0, 0), (10.0, 400 * MIB_)], markers=[("w1", 0.0, 10.0)])
        out_m = os.path.join(mix, "o.json")
        p_m = run([ANA, os.path.join(mix, "good"), os.path.join(mix, "oops"),
                   "--json", out_m, "-o", os.path.join(mix, "r.md")])
        with open(out_m, "r", encoding="utf-8") as f:
            j_m = json.load(f)
        check("skipped dir surfaced in degradations",
              any("oops" in d and "不可用" in d for d in j_m["degradations"]),
              "degs=%s" % j_m["degradations"])

        # 3. 计数器值畸形（"123.5"）→ exit 3 单行错误点名列名，不裸 traceback
        mal = os.path.join(tmp, "malformed")
        os.makedirs(mal, exist_ok=True)
        with open(os.path.join(mal, "chip0.csv"), "w", encoding="utf-8", newline="\n") as f:
            f.write(CHIP_COLS + "\n0.0,0,0,0,0,0,0,0,0\n1.0,123.5,10,0,0,0,0,0,0\n")
        p_mal = run([ANA, mal, "--json", os.path.join(mal, "o.json")])
        check("malformed counter value exit 3", p_mal.returncode == 3,
              "rc=%s" % p_mal.returncode)
        check("malformed error names column, no traceback",
              "tx_octets" in (p_mal.stderr or "") and "Traceback" not in (p_mal.stderr or ""))

        # 4. 仅表头 chip CSV → 跳过并注明，报告不中止
        hdr = os.path.join(tmp, "hdronly")
        os.makedirs(hdr, exist_ok=True)
        with open(os.path.join(hdr, "chip1.csv"), "w", encoding="utf-8", newline="\n") as f:
            f.write(CHIP_COLS + "\n")
        mk_chip(os.path.join(hdr, "chip0.csv"),
                [(0.0, 0), (10.0, 400 * MIB_)], markers=[("w1", 0.0, 10.0)])
        p_h = run([ANA, hdr, "--json", os.path.join(hdr, "o.json")])
        with open(os.path.join(hdr, "o.json"), "r", encoding="utf-8") as f:
            j_h = json.load(f)
        check("header-only chip skipped with note",
              p_h.returncode == 0 and any("chip1" in d and "表头" in d for d in j_h["degradations"]),
              "rc=%s degs=%s" % (p_h.returncode, j_h["degradations"]))

        # 5. 同名输入目录 → 唯一来源 ID（不再后者覆盖前者）
        dup = os.path.join(tmp, "dupnames")
        for sub, rate in (("node-a/collect", 100), ("node-b/collect", 400)):
            d = os.path.join(dup, sub)
            os.makedirs(d, exist_ok=True)
            mk_chip(os.path.join(d, "chip0.csv"),
                    [(0.0, 0), (10.0, rate * MIB_)], markers=[("w1", 0.0, 10.0)])
        out_d = os.path.join(dup, "o.json")
        run([ANA, os.path.join(dup, "node-a", "collect"),
             os.path.join(dup, "node-b", "collect"),
             "--json", out_d, "-o", os.path.join(dup, "r.md")])
        with open(out_d, "r", encoding="utf-8") as f:
            j_d = json.load(f)
        dnames = sorted(x["dir"] for x in j_d["window_stats"])
        check("duplicate dir names get unique ids",
              dnames == ["collect", "collect#2"], "got %s" % dnames)
        avgs = {x["dir"]: x["per_chip_avg_mibs"] for x in j_d["window_stats"]}
        check("both dup dirs' rates preserved",
              abs(avgs["collect"] - 10.0) < 1.0 and abs(avgs["collect#2"] - 40.0) < 1.0,
              "got %s" % avgs)

        # 6. bw_timeline 首样本参与首区间（100→300 相隔 1s → 按均值 200 积分）
        bwt = os.path.join(tmp, "bwtrap")
        os.makedirs(bwt, exist_ok=True)
        with open(os.path.join(bwt, "bw_timeline.csv"), "w", encoding="utf-8", newline="\n") as f:
            f.write("ts,tx_mbps,rx_mbps\n0.0,100.0,0.1\n1.0,300.0,0.1\n")
        out_b = os.path.join(bwt, "o.json")
        run([ANA, bwt, "--json", out_b, "-o", os.path.join(bwt, "r.md")])
        with open(out_b, "r", encoding="utf-8") as f:
            j_b = json.load(f)
        ws_b = j_b["window_stats"][0]
        check("bw first-sample trapezoid (100/300 → mean 200)",
              abs(ws_b["tx_bytes"] - 200 * MIB_) < 1e5, "got %s" % ws_b["tx_bytes"])
        check("bw rx parsed (not zeroed)",
              ws_b["rx_bytes"] is not None and ws_b["rx_bytes"] > 0,
              "rx=%s" % ws_b["rx_bytes"])

        # 7. bw_timeline 无 rx 列 → RX 不可用（不冒充 0）
        bwx = os.path.join(tmp, "bwnorx")
        os.makedirs(bwx, exist_ok=True)
        with open(os.path.join(bwx, "bw_timeline.csv"), "w", encoding="utf-8", newline="\n") as f:
            f.write("ts,tx_mbps\n0.0,100.0\n1.0,300.0\n")
        out_x = os.path.join(bwx, "o.json")
        run([ANA, bwx, "--json", out_x, "-o", os.path.join(bwx, "r.md")])
        with open(out_x, "r", encoding="utf-8") as f:
            j_x = json.load(f)
        check("bw without rx col: rx unavailable",
              j_x["window_stats"][0]["rx_bytes"] is None
              and any("RX 不可用" in d for d in j_x["degradations"]),
              "degs=%s" % j_x["degradations"])

        # 8. 聚合-only + 链路能力 → 聚合利用率分母不可算（不把 chip=-1 计作芯片）
        out_u = os.path.join(bwd, "u.json")
        run([ANA, bwd, "--json", out_u, "--link-capacity-gbps", "200",
             "--link-caliber", "口径X", "-o", os.path.join(bwd, "ru.md")])
        with open(out_u, "r", encoding="utf-8") as f:
            j_u = json.load(f)
        check("agg-only: agg util denominator unknown",
              j_u["utilization"]["agg_peak_util"] is None
              and j_u["utilization"]["agg_util_chips"] is None,
              "util=%s" % j_u["utilization"].get("agg_peak_util"))
        ru = open(os.path.join(bwd, "ru.md"), encoding="utf-8").read()
        check("agg-only report: util 未知 + 端点判读不可用",
              "未知" in ru and "端点瓶颈判读" in ru)

        # 9. 短于峰值窗的输入 → 峰值按短窗口径标注实际时长
        short = os.path.join(tmp, "shortwin")
        os.makedirs(short, exist_ok=True)
        mk_chip(os.path.join(short, "chip0.csv"),
                [(0.0, 0), (0.4, 400 * MIB_)], markers=[("w1", 0.0, 0.4)])
        out_s = os.path.join(short, "o.json")
        run([ANA, short, "--json", out_s, "-o", os.path.join(short, "r.md")])
        with open(out_s, "r", encoding="utf-8") as f:
            j_s = json.load(f)
        check("short window: peak caliber marked",
              j_s["window_stats"][0]["peak_window_actual_s"] is not None
              and any("短于峰值窗" in d for d in j_s["degradations"]),
              "degs=%s" % j_s["degradations"])
        rs = open(os.path.join(short, "r.md"), encoding="utf-8").read()
        check("short window report shows actual duration", "短窗" in rs)

        # 10. bench 自动发现扫全部目录（放第二目录也能找到）
        disc = os.path.join(tmp, "disc")
        os.makedirs(os.path.join(disc, "d1"), exist_ok=True)
        os.makedirs(os.path.join(disc, "d2"), exist_ok=True)
        mk_chip(os.path.join(disc, "d1", "chip0.csv"),
                [(0.0, 0), (2.0, 400 * MIB_), (3.0, 400 * MIB_)],
                markers=[("w1", 0.0, 3.0)])
        mk_bench(os.path.join(disc, "d2", "bench_x.json"),
                 [{"name": "w1", "start_epoch": 0.0, "end_epoch": 3.0}],
                 [{"seq": 1, "group": "w1", "t0_epoch": 0.5, "ttft_epoch": 2.5,
                   "ok": True, "usage_tokens": 100}])
        out_di = os.path.join(disc, "o.json")
        p_di = run([ANA, os.path.join(disc, "d1"), os.path.join(disc, "d2"),
                    "--json", out_di, "-o", os.path.join(disc, "r.md")])
        with open(out_di, "r", encoding="utf-8") as f:
            j_di = json.load(f)
        check("bench discovered in second dir",
              j_di["bench"]["provided"] and j_di["bench"]["attributions"],
              "bench=%s" % j_di["bench"]["provided"])

        # 11. 部分桥接 → 未桥组零偏移 + 表内 * 标注 + 降级注明
        pb = os.path.join(tmp, "pbridge")
        os.makedirs(pb, exist_ok=True)
        mk_chip(os.path.join(pb, "chip0.csv"),
                [(1.5, 0), (2.5, 400 * MIB_), (3.5, 400 * MIB_)],
                markers=[("wA", 1.5, 3.5)])
        mk_bench(os.path.join(pb, "bench.json"),
                 [{"name": "wA", "start_epoch": 0.0, "end_epoch": 2.0},
                  {"name": "wB", "start_epoch": 0.0, "end_epoch": 2.0}],
                 [{"seq": 1, "group": "wA", "t0_epoch": 0.5, "ttft_epoch": 1.5,
                   "ok": True, "usage_tokens": 10},
                  {"seq": 2, "group": "wB", "t0_epoch": 0.5, "ttft_epoch": 1.5,
                   "ok": True, "usage_tokens": 10}])
        out_pb = os.path.join(pb, "o.json")
        run([ANA, pb, "--bench", os.path.join(pb, "bench.json"),
             "--json", out_pb, "-o", os.path.join(pb, "r.md")])
        with open(out_pb, "r", encoding="utf-8") as f:
            j_pb = json.load(f)
        att_wb = [a for a in j_pb["bench"]["attributions"] if a["group"] == "wB"]
        att_wa = [a for a in j_pb["bench"]["attributions"] if a["group"] == "wA"]
        check("partial bridge: unbridged group marked + degraded",
              att_wb and att_wb[0]["clock"] == "unbridged"
              and any("部分桥接" in d for d in j_pb["degradations"]),
              "degs=%s" % j_pb["degradations"])
        check("partial bridge: bridged group stays bridged",
              att_wa and att_wa[0]["clock"] == "bridged")
        rpb = open(os.path.join(pb, "r.md"), encoding="utf-8").read()
        check("partial bridge report annotates zero-offset rows", "未校时钟" in rpb)

        # 12. 两来源同时突发 → 覆盖时长按并集（1.5s 不再记 3s）
        uni = os.path.join(tmp, "union")
        for sub in ("s1", "s2"):
            d = os.path.join(uni, sub)
            os.makedirs(d, exist_ok=True)
            mk_chip(os.path.join(d, "chip0.csv"),
                    [(0.0, 0), (1.0, 0), (2.0, 400 * MIB_),
                     (3.0, 800 * MIB_), (4.0, 800 * MIB_)],
                    markers=[("w1", 0.0, 4.0)])
        mk_bench(os.path.join(uni, "bench.json"),
                 [{"name": "w1", "start_epoch": 0.0, "end_epoch": 4.0}],
                 [{"seq": 1, "group": "w1", "t0_epoch": 0.5, "ttft_epoch": 2.5,
                   "ok": True, "usage_tokens": 100}])
        out_un = os.path.join(uni, "o.json")
        run([ANA, os.path.join(uni, "s1"), os.path.join(uni, "s2"),
             "--bench", os.path.join(uni, "bench.json"),
             "--json", out_un, "-o", os.path.join(uni, "r.md")])
        with open(out_un, "r", encoding="utf-8") as f:
            j_un = json.load(f)
        cov = j_un["bench"]["attributions"][0]["covered_burst_s"]
        check("concurrent sources: coverage is union",
              abs(cov - 1.5) < 0.06, "got %s" % cov)
        check("overlapping request volume marked shared",
              j_un["bench"]["attributions"][0]["volume_shared"] is False)

        # 13. 封顶证据不足：最后一档仍增长 / 仅单窗口 → 不报封顶
        lastgrow = os.path.join(tmp, "lastgrow")
        os.makedirs(lastgrow, exist_ok=True)
        mk_chip(os.path.join(lastgrow, "chip0.csv"),
                [(0.0, 0), (2.0, 100 * MIB_),
                 (4.0, 100 * MIB_ + 1000 * MIB_),
                 (6.0, 100 * MIB_ + 1000 * MIB_ + 3000 * MIB_)],
                markers=[("w_lo", 0.0, 2.0), ("w_mid", 2.0, 4.0), ("w_hi", 4.0, 6.0)])
        out_lg = os.path.join(lastgrow, "o.json")
        run([ANA, lastgrow, "--json", out_lg, "-o", os.path.join(lastgrow, "r.md")])
        with open(out_lg, "r", encoding="utf-8") as f:
            j_lg = json.load(f)
        check("last-tier still growing: cap not confirmed",
              j_lg["cap"].get("capped_at") is None
              and j_lg["cap"].get("insufficient_evidence"),
              "cap=%s" % j_lg["cap"].get("capped_at"))

        # 14. 多源前置窗口不得当单源对照 → 判别据如实降级
        multisrc = os.path.join(tmp, "multisrc")
        for sub in ("s1", "s2"):
            d = os.path.join(multisrc, sub)
            os.makedirs(d, exist_ok=True)
            mk_chip(os.path.join(d, "chip0.csv"),
                    [(0.0, 0), (2.0, 100 * MIB_), (4.0, 300 * MIB_),
                     (6.0, 1700 * MIB_), (8.0, 2800 * MIB_)],
                    markers=[("w1", 0.0, 2.0), ("w2", 2.0, 4.0),
                             ("w3", 4.0, 6.0), ("w4", 6.0, 8.0)])
        out_ms = os.path.join(multisrc, "o.json")
        run([ANA, os.path.join(multisrc, "s1"), os.path.join(multisrc, "s2"),
             "--link-capacity-gbps", "100", "--link-caliber", "口径Y",
             "--json", out_ms, "-o", os.path.join(multisrc, "r.md")])
        with open(out_ms, "r", encoding="utf-8") as f:
            j_ms = json.load(f)
        check("multi-source prior windows: discriminator degrades honestly",
              j_ms["cap"].get("capped_at") == "w3"
              and "无可确认的单源对照" in j_ms["cap"].get("discriminator", ""),
              "cap=%s disc=%s" % (j_ms["cap"].get("capped_at"),
                                  j_ms["cap"].get("discriminator")))

        # 15. 首窗即封顶 → 判别据不可算显式声明
        firstcap = os.path.join(tmp, "firstcap")
        os.makedirs(firstcap, exist_ok=True)
        mk_chip(os.path.join(firstcap, "chip0.csv"),
                [(0.0, 0), (2.0, 800 * MIB_), (4.0, 810 * MIB_)],
                markers=[("w_hi", 0.0, 2.0), ("w_post", 2.0, 4.0)])
        out_fc = os.path.join(firstcap, "o.json")
        run([ANA, firstcap, "--link-capacity-gbps", "100", "--link-caliber", "口径Z",
             "--json", out_fc, "-o", os.path.join(firstcap, "r.md")])
        with open(out_fc, "r", encoding="utf-8") as f:
            j_fc = json.load(f)
        check("first-window cap: discriminator declared uncomputable",
              j_fc["cap"].get("capped_at") == "w_hi"
              and "首窗" in j_fc["cap"].get("discriminator", "")
              and any("判别据不可算" in d or "判别据缺失" in d for d in j_fc["degradations"]),
              "cap=%s disc=%s" % (j_fc["cap"].get("capped_at"),
                                  j_fc["cap"].get("discriminator")))

        # 16. 不相交突发段 → 参与芯片数按当前突发段交集计算
        disj = os.path.join(tmp, "disjoint")
        os.makedirs(disj, exist_ok=True)
        mk_chip(os.path.join(disj, "chip0.csv"),
                [(0.0, 0), (1.0, 400 * MIB_), (8.0, 400 * MIB_)])
        mk_chip(os.path.join(disj, "chip1.csv"),
                [(0.0, 0), (4.0, 0), (5.0, 400 * MIB_), (8.0, 400 * MIB_)])
        out_dj = os.path.join(disj, "o.json")
        run([ANA, disj, "--json", out_dj, "-o", os.path.join(disj, "r.md")])
        with open(out_dj, "r", encoding="utf-8") as f:
            j_dj = json.load(f)
        bursts_dj = j_dj["bursts"]["by_window"]["整文件"][0]["bursts"]
        check("disjoint bursts: chips_active per segment",
              len(bursts_dj) == 2
              and all(b["chips_active"] == 1 for b in bursts_dj),
              "got %s" % [(b["t0"], b["chips_active"]) for b in bursts_dj])

        print("")
        print("== 回归结果：%d PASS / %d FAIL ==" % (len(PASSES), len(FAILS)))
        if FAILS:
            for f_ in FAILS:
                print("  FAIL: %s" % f_)
            return 1
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    sys.exit(main())
