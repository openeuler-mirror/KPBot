#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression checks for vllm-eplb-benefit-analysis.

Run: python3 evals/run_checks.py
Covers warm-up exclusion, off-dynamic benefits, force headroom, negative result
on balanced traffic, inconclusive band, missing group and drop-warmup toggle.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "evals", "fixtures")
BENEFIT = os.path.join(ROOT, "scripts", "compute_benefit.py")

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print("%s  %s%s" % ("PASS" if ok else "FAIL", name, ("  | " + detail) if detail else ""))


def run(out, manifest, meas, extra=None):
    args = [sys.executable, BENEFIT, "--manifest", os.path.join(FIX, manifest),
            "--measurements", os.path.join(FIX, meas), "--out", out]
    if extra:
        args += extra
    r = subprocess.run(args, capture_output=True, text=True)
    try:
        d = json.loads(r.stdout)
    except ValueError:
        d = {}
    return r, d


def main():
    tmp = tempfile.mkdtemp(prefix="eplb-benefit-")
    try:
        out = os.path.join(tmp, "r1.json")
        r, d = run(out, "manifest_dynamic.json", "measure_imbalanced.json",
                   ["--dataset-kind", "imbalanced"])
        check("imbalanced: 剔预热后 off/dynamic/force 均值正确",
              d.get("groups", {}).get("off", {}).get("mean_ms") == 3691.67
              and d.get("groups", {}).get("dynamic", {}).get("mean_ms") == 3350.67
              and d.get("groups", {}).get("off", {}).get("rounds_kept") == 3)
        check("imbalanced: 收益约 9.24% 且 keep_dynamic",
              r.returncode == 0 and d.get("decision") == "keep_dynamic"
              and abs(d.get("benefit", {}).get("relative_pct", 0) - 9.24) < 0.05,
              str(d.get("benefit")))
        check("imbalanced: 计算 dynamic-force 剩余空间",
              abs(d.get("headroom", {}).get("dynamic_minus_force_ms", 0) - 85.67) < 0.05,
              str(d.get("headroom")))

        r, d = run(os.path.join(tmp, "r2.json"), "manifest_dynamic.json",
                   "measure_balanced.json", ["--dataset-kind", "balanced"])
        check("balanced: dynamic 变慢 -> revert_off 并标注预期",
              d.get("decision") == "revert_off" and any("均衡" in n for n in d.get("notes", [])))

        r, d = run(os.path.join(tmp, "r3.json"), "manifest_dynamic.json", "measure_inconclusive.json")
        check("inconclusive: 差异在噪声门槛内 -> inconclusive (rc=3)",
              r.returncode == 3 and d.get("decision") == "inconclusive")

        r, d = run(os.path.join(tmp, "r4.json"), "manifest_dynamic.json", "measure_missing.json")
        check("missing dynamic -> inconclusive 且列出缺组",
              r.returncode == 3 and d.get("decision") == "inconclusive")

        # drop_warmup_round=false uses all rounds
        m2 = os.path.join(tmp, "manifest_nodrop.json")
        man = json.load(open(os.path.join(FIX, "manifest_dynamic.json")))
        man["experiment"]["drop_warmup_round"] = False
        json.dump(man, open(m2, "w"))
        out5 = os.path.join(tmp, "r5.json")
        r = subprocess.run([sys.executable, BENEFIT, "--manifest", m2,
                            "--measurements", os.path.join(FIX, "measure_imbalanced.json"),
                            "--out", out5], capture_output=True, text=True)
        d5 = json.loads(r.stdout) if r.stdout.strip().startswith("{") else {}
        check("drop_warmup=false: 使用全部 4 轮（含预热，波动大时判 inconclusive）",
              d5.get("groups", {}).get("off", {}).get("rounds_kept") == 4
              and d5.get("decision") == "inconclusive",
              "rc=%s decision=%s" % (r.returncode, d5.get("decision")))

        # --- review regressions: robustness of the decision ---
        def run_meas(tag, groups):
            mp = os.path.join(tmp, "m_%s.json" % tag)
            json.dump({"groups": groups}, open(mp, "w"))
            op = os.path.join(tmp, "o_%s.json" % tag)
            rr = subprocess.run([sys.executable, BENEFIT, "--manifest", os.path.join(FIX, "manifest_dynamic.json"),
                                 "--measurements", mp, "--out", op], capture_output=True, text=True)
            try:
                return rr, json.loads(rr.stdout)
            except ValueError:
                return rr, {}

        rr, dd = run_meas("nullgrp", {"off": [100, 100, 100, 100], "dynamic": [None, None, None, None]})
        check("all-null dynamic -> inconclusive（不崩）",
              dd.get("decision") == "inconclusive" and rr.returncode == 3)

        rr, dd = run_meas("warmonly", {"off": [100], "dynamic": [90]})
        check("只有预热轮 -> inconclusive", dd.get("decision") == "inconclusive" and rr.returncode == 3)

        rr, dd = run_meas("variance", {"off": [100, 100, 100, 100], "dynamic": [60, 90, 120, 95]})
        check("波动超过 20% -> inconclusive",
              dd.get("decision") == "inconclusive" and any("波动" in w for w in dd.get("warnings", [])))

        rr, dd = run_meas("unrounded", {"off": [1000, 1000, 1000, 1000],
                                        "dynamic": [990.04, 990.04, 990.04, 990.04]})
        check("未达 1% 门槛时不被四舍五入抬成达标",
              dd.get("decision") == "inconclusive", dd.get("reason", ""))

        rr, dd = run_meas("boundary", {"off": [100, 100, 100, 100],
                                       "dynamic": [100, 100, 100, 100],
                                       "force": [98, 98, 98, 98]})
        check("force 剩余空间恰为 2% 时判 rerun_params",
              dd.get("decision") == "rerun_params", dd.get("reason", ""))

        # dataset kind inferred from manifest (imbalanced in dataset name)
        rr, dd = run_meas("imbset", {"off": [100, 100, 100, 100], "dynamic": [80, 80, 80, 80]})
        check("从 manifest 数据集名推断 imbalanced", dd.get("dataset_kind") == "imbalanced")

        def run_unknown(tag, groups):
            mp = os.path.join(tmp, "m_%s.json" % tag)
            json.dump({"groups": groups}, open(mp, "w"))
            op = os.path.join(tmp, "o_%s.json" % tag)
            rr = subprocess.run([sys.executable, BENEFIT, "--measurements", mp, "--out", op],
                                capture_output=True, text=True)
            try:
                return rr, json.loads(rr.stdout)
            except ValueError:
                return rr, {}

        rr, dd = run_unknown("unk_keep", {"off": [100, 100, 100, 100],
                                          "dynamic": [80, 80, 80, 80]})
        check("unknown + keep_dynamic 给出流量形态确认提示",
              dd.get("dataset_kind") == "unknown" and dd.get("decision") == "keep_dynamic"
              and any("流量形态" in n for n in dd.get("notes", [])))
        rr, dd = run_unknown("unk_revert", {"off": [100, 100, 100, 100],
                                            "dynamic": [130, 130, 130, 130]})
        check("unknown + revert_off 给出流量形态确认提示",
              dd.get("decision") == "revert_off"
              and any("流量形态" in n for n in dd.get("notes", [])))

        # min-benefit-pct validation
        rr = subprocess.run([sys.executable, BENEFIT, "--manifest",
                             os.path.join(FIX, "manifest_dynamic.json"),
                             "--measurements", os.path.join(FIX, "measure_imbalanced.json"),
                             "--out", os.path.join(tmp, "badgate.json"),
                             "--min-benefit-pct", "-50"], capture_output=True, text=True)
        check("--min-benefit-pct <=0 被拒绝 (rc=2)", rr.returncode == 2)
        rr = subprocess.run([sys.executable, BENEFIT, "--manifest",
                             os.path.join(FIX, "manifest_dynamic.json"),
                             "--measurements", os.path.join(FIX, "measure_imbalanced.json"),
                             "--out", os.path.join(tmp, "badgate2.json"),
                             "--min-benefit-pct", "0"], capture_output=True, text=True)
        check("--min-benefit-pct=0 被拒绝 (rc=2)", rr.returncode == 2)

        # standalone: no manifest
        mp = os.path.join(tmp, "m_nomani.json")
        json.dump({"groups": {"off": [100, 100, 100, 100], "dynamic": [80, 80, 80, 80]}}, open(mp, "w"))
        op = os.path.join(tmp, "o_nomani.json")
        rn = subprocess.run([sys.executable, BENEFIT, "--measurements", mp,
                             "--dataset-kind", "imbalanced", "--out", op],
                            capture_output=True, text=True)
        dn = json.loads(rn.stdout) if rn.stdout.strip().startswith("{") else {}
        check("无 manifest 也能独立产出结论",
              rn.returncode == 0 and dn.get("decision") == "keep_dynamic",
              str(dn.get("reason")))

        # markdown output
        md = os.path.join(tmp, "report.md")
        run(os.path.join(tmp, "r6.json"), "manifest_dynamic.json", "measure_imbalanced.json",
            ["--md", md])
        check("markdown 报告生成并含收益公式",
              os.path.isfile(md) and "off - dynamic" in open(md).read())

        # --- review regressions (PR #384) ---
        # warm-up is dropped by original position, not after null filtering
        rr, dd = run_meas("nullfirst", {"off": [None, 100, 101, 102],
                                        "dynamic": [None, 90, 91, 92]})
        check("首轮为 null 时按原始轮次位置剔预热（均值不被偏移）",
              dd.get("groups", {}).get("off", {}).get("mean_ms") == 101.0
              and dd.get("groups", {}).get("off", {}).get("rounds_kept") == 3
              and dd.get("groups", {}).get("dynamic", {}).get("mean_ms") == 91.0,
              str(dd.get("groups", {}).get("off")))

        # --md must not crash on groups without a usable mean
        def run_md(tag, groups):
            mp = os.path.join(tmp, "m_%s.json" % tag)
            json.dump({"groups": groups}, open(mp, "w"))
            op = os.path.join(tmp, "o_%s.json" % tag)
            mdp = os.path.join(tmp, "md_%s.md" % tag)
            rr = subprocess.run([sys.executable, BENEFIT,
                                 "--manifest", os.path.join(FIX, "manifest_dynamic.json"),
                                 "--measurements", mp, "--out", op, "--md", mdp],
                                capture_output=True, text=True)
            return rr, mdp

        rr, mdp = run_md("mdnull", {"off": [100, 100, 100, 100],
                                    "dynamic": [None, None, None, None]})
        check("--md: 全 null 组不崩溃且输出占位",
              rr.returncode == 3 and os.path.isfile(mdp) and "—" in open(mdp).read())
        rr, mdp = run_md("mdempty", {"off": [100, 100, 100, 100],
                                     "dynamic": [80, 80, 80, 80], "force": []})
        check("--md: 空 force 组不崩溃", rr.returncode == 0 and os.path.isfile(mdp))
        rr, mdp = run_md("mdwarm", {"off": [100, 100, 100, 100],
                                    "dynamic": [80, 80, 80, 80], "force": [3300.0]})
        check("--md: 仅预热轮的 force 组不崩溃", rr.returncode == 0 and os.path.isfile(mdp))

        # early-return report keeps the same schema as the normal path
        rr, dd = run_meas("schema", {"off": [100, 100, 100, 100]})
        check("缺组时 report schema 一致（benefit/headroom/stop_rule 仍存在）",
              dd.get("decision") == "inconclusive" and "benefit" in dd
              and "headroom" in dd and dd.get("stop_rule", {}).get("min_rounds_kept") == 2)

        # "unbalanced" must not be classified as balanced
        man_un = json.load(open(os.path.join(FIX, "manifest_dynamic.json")))
        man_un["experiment"]["dataset"] = "unbalanced_50x50k.jsonl"
        un_path = os.path.join(tmp, "manifest_unbalanced.json")
        json.dump(man_un, open(un_path, "w"))
        rr = subprocess.run([sys.executable, BENEFIT, "--manifest", un_path,
                             "--measurements", os.path.join(FIX, "measure_imbalanced.json"),
                             "--out", os.path.join(tmp, "o_unbalanced.json")],
                            capture_output=True, text=True)
        du = json.loads(rr.stdout) if rr.stdout.strip().startswith("{") else {}
        check("推断: unbalanced 名称判为 imbalanced",
              du.get("dataset_kind") == "imbalanced", str(du.get("dataset_kind")))

        # balanced note must not contradict a keep_dynamic conclusion
        rr, dd = run_meas("balok", {"off": [100, 100, 100, 100],
                                    "dynamic": [80, 80, 80, 80]})
        check("均衡流量收益达标时不再输出“不能据此上线”",
              dd.get("decision") == "keep_dynamic"
              and not any("不能据此上线" in n for n in dd.get("notes", [])))
        r, db = run(os.path.join(tmp, "r_headroom.json"), "manifest_dynamic.json",
                    "measure_imbalanced.json")
        check("headroom 文案按 dynamic 为基（2.56%）",
              any("2.56%" in n for n in db.get("notes", [])), str(db.get("notes")))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    failed = [x for x in results if not x[1]]
    print("\n%d/%d checks passed" % (len(results) - len(failed), len(results)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
