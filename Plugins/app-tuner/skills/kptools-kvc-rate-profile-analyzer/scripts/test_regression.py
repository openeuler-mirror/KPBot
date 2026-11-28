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
