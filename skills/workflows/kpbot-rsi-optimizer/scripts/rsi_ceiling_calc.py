#!/usr/bin/env python3
"""Deterministic USE resource ceiling calculator & mechanism-vs-business A/B validator (P0-2).

Enforces Kunpeng RSI P0-2 ("从资源压力推算业务空间"):
  1. Recomputable from raw counts: preserves raw supply count, measurement duration, raw business
     completions, and resource consumption numerator/denominator so another role can independently
     recompute `sustainable_supply / unit_business_demand`.
  2. Strict comparability guard: if a resource reference is nominal/datasheet-only or mismatches
     critical workload conditions (`block_size`, `durability_semantics`, `concurrency_regime`,
     `topology`, or unit mismatch), outputs `distance_status: "unknown"` with explicit
     `minimal_retest_items` rather than fabricating a theoretical ceiling.
  3. Dual-track A/B attribution (`compare-ab`): separates local mechanism change (e.g., per-request
     layout conversion time or disk wait reduction) from end-to-end business SLA gain (throughput +
     P99 + error-rate constraints). Local kernel speedup without business SLA gain is classified as
     `local_mechanism_only` and blocked from end-to-end baseline promotion.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path
from typing import Any

CONDITION_KEYS = ("block_size", "durability_semantics", "concurrency_regime", "topology")


def _normalize_unit(unit: str) -> str:
    return unit.strip().lower().replace(" ", "")


def estimate_resource_ceiling(spec: dict[str, Any]) -> dict[str, Any]:
    """Compute resource-bound throughput ceiling from raw quantities with comparability validation.

    Expected input schema:
    {
      "business_unit": "write_req",
      "observed_throughput_samples": [1200.0, 1180.0, 1210.0],
      "observed_p99_ms": 18.4,
      "p99_limit_ms": 20.0,
      "bottleneck_mode": "resource_rate" | "serial_wait_or_lock",
      "workload_conditions": {
        "block_size": "4k",
        "durability_semantics": "fdatasync_2replica",
        "concurrency_regime": "qd32",
        "topology": "3osd_nvme",
        "data_range": "100GB_uniform"
      },
      "resources": [
        {
          "name": "osd_nvme_iops",
          "supply_source": "measured_at_app_condition" | "nominal_datasheet" | "mismatched_microbench",
          "supply_raw_total": 450000.0,
          "supply_window_seconds": 10.0,
          "supply_unit": "io/s",
          "demand_raw_total": 36000.0,
          "completed_business_units": 12000,
          "demand_unit": "io",
          "reference_conditions": {
            "block_size": "4k",
            "durability_semantics": "fdatasync_2replica",
            "concurrency_regime": "qd32",
            "topology": "3osd_nvme"
          },
          "background_retry_batch_notes": "includes 2x replica write + journal commit"
        }
      ]
    }
    """
    b_unit = str(spec.get("business_unit") or "request")
    obs_samples = [float(x) for x in (spec.get("observed_throughput_samples") or []) if x is not None]
    if not obs_samples and spec.get("observed_throughput") is not None:
        obs_samples = [float(spec["observed_throughput"])]

    obs_median = statistics.median(obs_samples) if obs_samples else None
    obs_min = min(obs_samples) if obs_samples else None
    obs_max = max(obs_samples) if obs_samples else None
    obs_cv = (
        round(statistics.pstdev(obs_samples) / statistics.mean(obs_samples), 4)
        if len(obs_samples) >= 2 and statistics.mean(obs_samples) > 0
        else 0.0
    )

    wl_cond = spec.get("workload_conditions") or {}
    b_mode = spec.get("bottleneck_mode") or "resource_rate"

    resource_reports: list[dict[str, Any]] = []
    comparable_ceilings: list[tuple[float, str]] = []
    all_retest_items: list[str] = []

    for res in spec.get("resources") or []:
        rname = str(res.get("name") or "unnamed_resource")
        src = str(res.get("supply_source") or "unknown")
        ref_cond = res.get("reference_conditions") or {}

        incomparability_reasons: list[str] = []
        retest_items: list[str] = []

        if src == "nominal_datasheet":
            incomparability_reasons.append("supply_source is vendor nominal datasheet without target workload verification")
            retest_items.append(
                f"measure '{rname}' sustainable rate on target device matching workload conditions {wl_cond}"
            )
        elif src != "measured_at_app_condition":
            incomparability_reasons.append(f"supply_source='{src}' not verified at application operating point")
            retest_items.append(f"validate '{rname}' reference benchmark at application load point first")

        for ck in CONDITION_KEYS:
            w_val = wl_cond.get(ck)
            r_val = ref_cond.get(ck)
            if w_val is not None and r_val != w_val:
                incomparability_reasons.append(f"condition '{ck}' mismatch: reference={r_val!r} vs workload={w_val!r}")
                retest_items.append(f"re-measure '{rname}' with {ck}={w_val!r}")

        # Recompute sustainable supply rate & unit business demand from raw counts
        sup_window = float(res.get("supply_window_seconds") or 0.0)
        if res.get("supply_raw_total") is not None and sup_window > 0:
            sustainable_supply = float(res["supply_raw_total"]) / sup_window
        elif res.get("sustainable_supply_rate") is not None:
            sustainable_supply = float(res["sustainable_supply_rate"])
        else:
            sustainable_supply = 0.0
            incomparability_reasons.append("missing raw supply count / window")
            retest_items.append(f"collect raw supply count and duration for '{rname}'")

        comp_units = float(res.get("completed_business_units") or 0.0)
        if res.get("demand_raw_total") is not None and comp_units > 0:
            unit_demand = float(res["demand_raw_total"]) / comp_units
        elif res.get("unit_business_demand") is not None:
            unit_demand = float(res["unit_business_demand"])
        else:
            unit_demand = 0.0
            incomparability_reasons.append("missing raw demand total or completed_business_units")
            retest_items.append(f"collect total '{rname}' consumed and successful '{b_unit}' count in same window")

        sup_unit = _normalize_unit(str(res.get("supply_unit") or ""))
        dem_unit = _normalize_unit(str(res.get("demand_unit") or ""))
        expected_sup_prefix = dem_unit + "/s" if dem_unit else ""
        if sup_unit and dem_unit and sup_unit not in (expected_sup_prefix, dem_unit + "ps", dem_unit + "/sec"):
            incomparability_reasons.append(
                f"unit mismatch: supply_unit='{res.get('supply_unit')}' is not rate-consistent with demand_unit='{res.get('demand_unit')}' per second"
            )
            retest_items.append(f"align units of '{rname}' supply (per second) and per-{b_unit} demand")

        if incomparability_reasons or sustainable_supply <= 0 or unit_demand <= 0:
            for item in retest_items:
                if item not in all_retest_items:
                    all_retest_items.append(item)
            resource_reports.append(
                {
                    "resource": rname,
                    "comparable": False,
                    "distance_status": "unknown",
                    "incomparability_reasons": incomparability_reasons,
                    "minimal_retest_items": retest_items,
                    "raw_inputs": {
                        "supply_raw_total": res.get("supply_raw_total"),
                        "supply_window_seconds": res.get("supply_window_seconds"),
                        "demand_raw_total": res.get("demand_raw_total"),
                        "completed_business_units": res.get("completed_business_units"),
                    },
                }
            )
            continue

        ceiling_tput = sustainable_supply / unit_demand
        headroom_ratio = round(ceiling_tput / obs_median, 4) if obs_median and obs_median > 0 else None
        gap_pct = round((ceiling_tput - obs_median) / ceiling_tput * 100.0, 2) if obs_median and ceiling_tput > 0 else None
        comparable_ceilings.append((ceiling_tput, rname))

        resource_reports.append(
            {
                "resource": rname,
                "comparable": True,
                "distance_status": "known",
                "sustainable_supply_per_sec": round(sustainable_supply, 6),
                "unit_business_demand": round(unit_demand, 6),
                "supply_unit": res.get("supply_unit"),
                "demand_unit": f"{res.get('demand_unit')}/{b_unit}",
                "estimated_throughput_ceiling": round(ceiling_tput, 4),
                "ceiling_unit": f"{b_unit}/s",
                "headroom_multiplier_vs_observed": headroom_ratio,
                "remaining_capacity_gap_pct": gap_pct,
                "attribution_notes": res.get("background_retry_batch_notes") or "",
                "raw_inputs": {
                    "supply_raw_total": res.get("supply_raw_total"),
                    "supply_window_seconds": res.get("supply_window_seconds"),
                    "demand_raw_total": res.get("demand_raw_total"),
                    "completed_business_units": res.get("completed_business_units"),
                },
            }
        )

    if b_mode == "serial_wait_or_lock":
        binding = {
            "distance_status": "wait_dominated" if not comparable_ceilings else "known_with_wait_path",
            "guidance": "Critical path is dominated by queue/lock/serial wait; measure wait duration directly and run controlled concurrency/contention reduction experiment.",
        }
    elif comparable_ceilings:
        comparable_ceilings.sort(key=lambda item: item[0])
        tightest_val, tightest_name = comparable_ceilings[0]
        binding = {
            "distance_status": "known",
            "limiting_resource": tightest_name,
            "tightest_throughput_ceiling": round(tightest_val, 4),
            "ceiling_unit": f"{b_unit}/s",
            "observed_to_ceiling_ratio": round(obs_median / tightest_val, 4) if obs_median and tightest_val > 0 else None,
        }
    else:
        binding = {
            "distance_status": "unknown",
            "limiting_resource": None,
            "tightest_throughput_ceiling": None,
        }

    return {
        "business_unit": b_unit,
        "bottleneck_mode": b_mode,
        "workload_conditions": wl_cond,
        "observed_baseline": {
            "samples": obs_samples,
            "median_throughput": obs_median,
            "range": [obs_min, obs_max] if obs_samples else None,
            "cv": obs_cv,
            "observed_p99_ms": spec.get("observed_p99_ms"),
            "p99_limit_ms": spec.get("p99_limit_ms"),
        },
        "binding_summary": binding,
        "resources": resource_reports,
        "minimal_retest_items": all_retest_items,
    }


def compare_mechanism_and_business_ab(ab: dict[str, Any]) -> dict[str, Any]:
    """Classify an A/B experiment by checking both mechanism delta and end-to-end business SLA.

    Expected input schema:
    {
      "correctness_passed": true,
      "min_business_gain_pct": 2.0,
      "p99_limit_ms": 50.0,
      "max_p99_regression_pct": 1.0,
      "max_error_rate": 0.0,
      "mechanism": {
        "name": "layout_transpose_ms_per_req",
        "direction": "lower_is_better",
        "baseline": 4.2,
        "candidate": 0.6,
        "min_expected_change_pct": 10.0
      },
      "business": {
        "primary_metric": "throughput_qps",
        "direction": "higher_is_better",
        "baseline_primary": 210.0,
        "candidate_primary": 248.0,
        "baseline_p99_ms": 44.0,
        "candidate_p99_ms": 38.5,
        "candidate_error_rate": 0.0
      }
    }
    """
    if not ab.get("correctness_passed", False):
        return {
            "classification": "rejected_correctness",
            "promotable_to_business_baseline": False,
            "accept_local_mechanism_finding": False,
            "reason": "correctness check failed",
        }

    mech = ab.get("mechanism") or {}
    biz = ab.get("business") or {}

    m_base = float(mech.get("baseline") or 0.0)
    m_cand = float(mech.get("candidate") or 0.0)
    m_dir = mech.get("direction") or "lower_is_better"
    if m_base > 0:
        m_gain_pct = ((m_base - m_cand) / m_base * 100.0) if m_dir == "lower_is_better" else ((m_cand - m_base) / m_base * 100.0)
    else:
        m_gain_pct = 0.0
    mech_improved = m_gain_pct >= float(mech.get("min_expected_change_pct") or 1.0)

    b_base = float(biz.get("baseline_primary") or 0.0)
    b_cand = float(biz.get("candidate_primary") or 0.0)
    b_dir = biz.get("direction") or "higher_is_better"
    if b_base > 0:
        b_gain_pct = ((b_cand - b_base) / b_base * 100.0) if b_dir == "higher_is_better" else ((b_base - b_cand) / b_base * 100.0)
    else:
        b_gain_pct = 0.0

    min_biz_gain = float(ab.get("min_business_gain_pct") or 2.0)
    cand_err = float(biz.get("candidate_error_rate") or 0.0)
    max_err = float(ab.get("max_error_rate") or 0.0)
    err_ok = cand_err <= max_err

    p99_ok = True
    p99_reason = ""
    b_p99 = biz.get("baseline_p99_ms")
    c_p99 = biz.get("candidate_p99_ms")
    if c_p99 is not None:
        c_p99_f = float(c_p99)
        if ab.get("p99_limit_ms") is not None and c_p99_f > float(ab["p99_limit_ms"]):
            p99_ok = False
            p99_reason = f"candidate_p99_ms={c_p99_f} exceeds hard p99_limit_ms={ab['p99_limit_ms']}"
        elif b_p99 is not None and float(b_p99) > 0 and ab.get("max_p99_regression_pct") is not None:
            p99_reg = (c_p99_f - float(b_p99)) / float(b_p99) * 100.0
            # Only block P99 regression when P99 isn't itself the primary metric that improved
            if p99_reg > float(ab["max_p99_regression_pct"]):
                p99_ok = False
                p99_reason = f"P99 regressed by {p99_reg:.2f}% > max_p99_regression_pct={ab['max_p99_regression_pct']}%"

    biz_improved = b_gain_pct >= min_biz_gain and err_ok and p99_ok

    if not err_ok or not p99_ok:
        cls = "rejected_guardrail"
        promotable = False
        accept_local = mech_improved
        reason = p99_reason or f"candidate_error_rate={cand_err} > max_error_rate={max_err}"
    elif mech_improved and biz_improved:
        cls = "end_to_end_gain"
        promotable = True
        accept_local = True
        reason = f"both mechanism (+{m_gain_pct:.2f}%) and end-to-end business metric (+{b_gain_pct:.2f}%) improved within SLA guardrails"
    elif mech_improved and not biz_improved:
        cls = "local_mechanism_only"
        promotable = False
        accept_local = True
        reason = (
            f"local mechanism improved (+{m_gain_pct:.2f}%), but end-to-end business metric gain (+{b_gain_pct:.2f}%) "
            f"did not reach min_business_gain_pct={min_biz_gain}% (bottleneck lies off this path or migrated)"
        )
    elif not mech_improved and biz_improved:
        cls = "unattributed_business_shift"
        promotable = False
        accept_local = False
        reason = (
            f"business metric moved (+{b_gain_pct:.2f}%) without expected mechanism improvement ({m_gain_pct:.2f}%): "
            f"suspect measurement drift or unattributed side-effect; re-verify before accepting"
        )
    else:
        cls = "no_improvement"
        promotable = False
        accept_local = False
        reason = f"neither mechanism ({m_gain_pct:.2f}%) nor business metric ({b_gain_pct:.2f}%) achieved threshold"

    return {
        "classification": cls,
        "promotable_to_business_baseline": promotable,
        "accept_local_mechanism_finding": accept_local,
        "mechanism_gain_pct": round(m_gain_pct, 3),
        "business_gain_pct": round(b_gain_pct, 3),
        "guardrails_passed": err_ok and p99_ok,
        "recompute_resource_reference_required": promotable,
        "reason": reason,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_est = sub.add_parser("estimate", help="Estimate USE resource throughput ceiling from raw counts")
    p_est.add_argument("--input", type=Path, required=True, help="JSON file (or '-' for stdin)")

    p_ab = sub.add_parser("compare-ab", help="Validate mechanism delta vs end-to-end business SLA")
    p_ab.add_argument("--input", type=Path, required=True, help="JSON file (or '-' for stdin)")

    args = parser.parse_args(argv)
    raw = sys.stdin.read() if str(args.input) == "-" else args.input.read_text(encoding="utf-8")
    payload = json.loads(raw)

    if args.cmd == "estimate":
        res = estimate_resource_ceiling(payload)
        sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.cmd == "compare-ab":
        res = compare_mechanism_and_business_ab(payload)
        sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2) + "\n")
        return 0

    return 64


if __name__ == "__main__":
    sys.exit(main())
