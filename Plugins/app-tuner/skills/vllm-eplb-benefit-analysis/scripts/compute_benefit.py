#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""compute_benefit.py -- turn raw EPLB measurements into a benefit verdict.

Consumes ``eplb_run_manifest.json`` (from deploy-validate) and a measurements
JSON of the form::

    {"groups": {"off": [t1, t2, t3, t4],
                "dynamic": [...],
                "force": [...]}}

TTFT is lower-is-better. For each group the warm-up round (first) is dropped
when the manifest asks for it and more than one round exists. Then:

    benefit_abs  = off_mean - dynamic_mean     (positive = better)
    benefit_pct  = benefit_abs / off_mean * 100
    headroom_abs = dynamic_mean - force_mean    (positive = force still faster)

Decision: keep_dynamic / revert_off / rerun_params / inconclusive.

This script reads only; it never touches templates or services.
"""
import argparse
import json
import os
import statistics
import sys

SCHEMA_VERSION = 1


def die(msg, code=2):
    print("ERROR: %s" % msg, file=sys.stderr)
    sys.exit(code)


def load_json(path, what):
    if not path or not os.path.isfile(path):
        die("%s not found: %s" % (what, path))
    try:
        return json.load(open(path, encoding="utf-8"))
    except ValueError as exc:
        die("cannot parse %s JSON: %s" % (what, exc))



NEGATED_BALANCED = ("unbalanced", "nonbalanced", "non-balanced",
                    "not_balanced", "not-balanced")


def infer_dataset_kind(manifest, override):
    if override and override != "unknown":
        return override
    ds = str((manifest.get("experiment") or {}).get("dataset") or "").lower()
    # "unbalanced" contains "balanced"; check negations before the positive
    # branch, otherwise a truly imbalanced dataset is classified as balanced.
    if any(t in ds for t in NEGATED_BALANCED):
        return "imbalanced"
    if "imbalanc" in ds or "skew" in ds:
        return "imbalanced"
    if "balanced" in ds or "online" in ds or "mixed" in ds:
        return "balanced"
    return "unknown"


def group_mean(rounds, drop_warmup, expected_rounds=None):
    raw_all = list(rounds)
    # The warm-up round is the FIRST POSITION, even when that round is null.
    # Filtering nulls first and then dropping raw[1] would silently discard the
    # second real measurement and shift the group mean.
    considered = raw_all[1:] if drop_warmup else raw_all
    raw = [float(x) for x in considered if x is not None]
    warmup_only = bool(drop_warmup and raw_all and raw_all[0] is not None and not raw)
    info = {"rounds_raw": raw_all, "valid_rounds": len(raw), "usable": False}
    if not raw:
        info.update({"rounds_kept": 0, "mean_ms": None, "mean_raw": None,
                     "min_ms": None, "max_ms": None, "spread_ms": None,
                     "spread_pct": None, "warmup_only": warmup_only})
        return info

    mismatched = expected_rounds is not None and len(raw) != expected_rounds
    info["rounds_expected"] = expected_rounds
    info["rounds_mismatch"] = mismatched

    kept = raw
    mean_raw = statistics.mean(kept)
    spread = max(kept) - min(kept)
    info.update({
        "rounds_kept": len(kept),
        "mean_ms": round(mean_raw, 2),
        "mean_raw": mean_raw,
        "min_ms": round(min(kept), 2),
        "max_ms": round(max(kept), 2),
        "spread_ms": round(spread, 2),
        "spread_pct": round(spread / mean_raw * 100, 2) if mean_raw else 0.0,
        "warmup_only": False,
        "usable": True,
    })
    return info


def build_report(manifest, measurements, min_benefit_pct, dataset_kind):
    exp = manifest.get("experiment") or {}
    drop = bool(exp.get("drop_warmup_round", True))
    expected_rounds = exp.get("rounds")
    groups = measurements.get("groups") or measurements
    if not isinstance(groups, dict):
        die("measurements must contain a 'groups' object")

    dataset_kind = infer_dataset_kind(manifest, dataset_kind)

    stats = {}
    for name in ("off", "dynamic", "force"):
        if groups.get(name) is not None:
            stats[name] = group_mean(groups[name], drop, expected_rounds)

    warnings = []
    notes = []
    for name, st in stats.items():
        if st.get("warmup_only"):
            warnings.append("%s 组只回传了预热轮，剔除后没有有效测量" % name)
        elif not st.get("usable"):
            warnings.append("%s 组没有有效测量" % name)
        else:
            if st.get("rounds_mismatch"):
                warnings.append("%s 组有效轮数 %d 与清单 rounds=%s 不一致"
                                % (name, st["valid_rounds"], expected_rounds))
            if st["rounds_kept"] < 2:
                warnings.append("%s 组剔除预热后不足 2 轮，均值不稳" % name)
            if st["spread_pct"] is not None and st["spread_pct"] > 20:
                warnings.append("%s 组轮次波动 %.1f%% 超过均值 20%%，结论需复测" % (name, st["spread_pct"]))

    off_st, dyn_st = stats.get("off"), stats.get("dynamic")
    if not off_st or not off_st.get("usable") or not dyn_st or not dyn_st.get("usable"):
        return {
            "schema_version": SCHEMA_VERSION,
            "decision": "inconclusive",
            "reason": "缺少可用的 off 或 dynamic 测量，无法计算收益",
            "stop_rule": {"min_benefit_pct": min_benefit_pct, "drop_warmup_round": drop,
                          "min_rounds_kept": 2, "max_spread_pct": 20},
            "dataset_kind": dataset_kind,
            "benefit": None,
            "headroom": None,
            "groups": stats,
            "warnings": warnings,
            "notes": notes,
        }

    off = off_st["mean_raw"]
    dyn = dyn_st["mean_raw"]
    benefit_abs_raw = off - dyn
    benefit_pct_raw = benefit_abs_raw / off * 100 if off else 0.0
    benefit_abs = round(benefit_abs_raw, 2)
    benefit_pct = round(benefit_pct_raw, 2)

    force_st = stats.get("force")
    headroom = None
    if force_st and force_st.get("usable"):
        force = force_st["mean_raw"]
        headroom = {
            "dynamic_minus_force_ms": round(dyn - force, 2),
            "off_minus_force_ms": round(off - force, 2),
            "headroom_pct_of_off": round((dyn - force) / off * 100, 2) if off else 0.0,
            "headroom_pct_of_dynamic": round((dyn - force) / dyn * 100, 2) if dyn else 0.0,
        }

    participating = [off_st, dyn_st] + ([force_st] if force_st and force_st.get("usable") else [])
    unstable = any(st["rounds_kept"] < 2 or (st["spread_pct"] or 0) > 20 for st in participating)

    if dataset_kind == "balanced" and benefit_pct_raw < min_benefit_pct:
        notes.append("数据集为接近均衡的在线流量：dynamic 变慢属预期，不能据此上线")

    has_headroom = bool(headroom and headroom["dynamic_minus_force_ms"] >= 0.02 * off)

    if unstable:
        decision = "inconclusive"
        reason = "存在组波动超过均值 20% 或有效轮数不足 2，先复测再判定"
    elif benefit_pct_raw >= min_benefit_pct:
        decision = "keep_dynamic"
        reason = "dynamic 相对 off 降低 %.2f%% TTFT，达到门槛 %.2f%%" % (benefit_pct_raw, min_benefit_pct)
        if has_headroom:
            notes.append("force 仍比 dynamic 快 %.2f%%：可回到参数分析加大冗余/调窗口再试"
                         % headroom["headroom_pct_of_dynamic"])
    elif benefit_pct_raw <= -min_benefit_pct:
        decision = "revert_off"
        reason = "dynamic 相对 off 升高 %.2f%% TTFT，负收益" % (-benefit_pct_raw)
        if dataset_kind == "balanced":
            notes.append("负收益出现在均衡流量上属预期；请用不均衡数据集复测再判定")
    elif has_headroom:
        decision = "rerun_params"
        reason = ("dynamic 收益 %.2f%% 不显著，但 force 仍比 dynamic 快 %.2f%%，"
                  "更像是参数未吃满而非 EPLB 无效"
                  % (benefit_pct_raw, headroom["headroom_pct_of_dynamic"]))
    else:
        decision = "inconclusive"
        reason = "dynamic 与 off 差异 %.2f%%，在噪声门槛 %.2f%% 内" % (benefit_pct_raw, min_benefit_pct)

    if dataset_kind == "unknown" and decision in ("keep_dynamic", "revert_off"):
        notes.append(
            "数据集形态未确认（manifest 未提供可推断的 dataset，且未传 --dataset-kind）："
            "该结论依赖“流量确实不均衡”，上线或回退前请人工确认实际流量形态")

    return {
        "schema_version": SCHEMA_VERSION,
        "decision": decision,
        "reason": reason,
        "stop_rule": {"min_benefit_pct": min_benefit_pct, "drop_warmup_round": drop,
                      "min_rounds_kept": 2, "max_spread_pct": 20},
        "dataset_kind": dataset_kind,
        "benefit": {
            "ttft_lower_is_better": True,
            "absolute_ms": benefit_abs,
            "relative_pct": benefit_pct,
            "relative_pct_raw": round(benefit_pct_raw, 4),
            "formula": "off_mean - dynamic_mean",
        },
        "headroom": headroom,
        "groups": stats,
        "warnings": warnings,
        "notes": notes,
    }



def to_markdown(report):
    lines = ["# EPLB 收益分析", ""]
    lines.append("## 结论")
    lines.append("`%s` — %s" % (report["decision"], report.get("reason", "")))
    lines.append("")
    lines.append("## 各组 TTFT（剔预热后均值）")
    lines.append("| group | kept | mean ms | min | max |")
    lines.append("|---|---|---|---|---|")
    for name, st in (report.get("groups") or {}).items():
        def fmt(value):
            return "%.2f" % value if isinstance(value, (int, float)) else "—"
        lines.append("| %s | %d | %s | %s | %s |"
                     % (name, st.get("rounds_kept", 0), fmt(st.get("mean_ms")),
                        fmt(st.get("min_ms")), fmt(st.get("max_ms"))))
    b = report.get("benefit") or {}
    if b:
        lines.append("")
        lines.append("绝对收益 `off - dynamic` = %.2f ms，相对收益 %.2f%%。" %
                     (b.get("absolute_ms", 0.0), b.get("relative_pct", 0.0)))
    if report.get("headroom"):
        h = report["headroom"]
        lines.append("距 force 上限：`dynamic - force` = %.2f ms（off 的 %.2f%%，"
                     "dynamic 的 %.2f%%）。" %
                     (h["dynamic_minus_force_ms"], h["headroom_pct_of_off"],
                      h.get("headroom_pct_of_dynamic", 0.0)))
    if report.get("notes"):
        lines.append("")
        lines.append("## 建议")
        for n in report["notes"]:
            lines.append("- " + n)
    if report.get("warnings"):
        lines.append("")
        lines.append("## 告警")
        for w in report["warnings"]:
            lines.append("- " + w)
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description="Compute EPLB benefit from raw measurements")
    ap.add_argument("--manifest", default=None, help="optional eplb_run_manifest.json")
    ap.add_argument("--measurements", required=True, help="measurements JSON with groups")
    ap.add_argument("--out", required=True, help="write benefit report JSON")
    ap.add_argument("--md", default=None, help="optional markdown report path")
    ap.add_argument("--min-benefit-pct", type=float, default=1.0,
                    help="relative TTFT improvement threshold for keep_dynamic (default 1.0)")
    ap.add_argument("--dataset-kind", choices=["imbalanced", "balanced", "unknown"],
                    default="unknown")
    args = ap.parse_args()

    if not (0 < args.min_benefit_pct <= 100):
        die("--min-benefit-pct must be in (0, 100] (got %r)" % args.min_benefit_pct, 2)

    manifest = load_json(args.manifest, "manifest") if args.manifest else {}
    measurements = load_json(args.measurements, "measurements")
    report = build_report(manifest, measurements, args.min_benefit_pct, args.dataset_kind)

    text = json.dumps(report, ensure_ascii=False, indent=2)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write(text + "\n")
    print(text)
    if args.md:
        with open(args.md, "w", encoding="utf-8") as fh:
            fh.write(to_markdown(report))
    return 0 if report["decision"] != "inconclusive" else 3


if __name__ == "__main__":
    sys.exit(main())
