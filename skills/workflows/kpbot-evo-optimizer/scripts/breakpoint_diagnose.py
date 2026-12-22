#!/usr/bin/env python3
"""Outer-loop RSI trajectory breakpoint diagnoser: pinpoints earliest student failure cause for card repair/splitting."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any


def _load_optional_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def diagnose_single_slot(slot_dir: Path, accepted_tier2: dict[str, Any]) -> dict[str, Any]:
    worker = _load_optional_json(slot_dir / "worker_result.json")
    tier2 = _load_optional_json(slot_dir / ".evo_tier2_audit.json") or _load_optional_json(slot_dir / "tier2_audit.json")
    tier3 = _load_optional_json(slot_dir / ".evo_tier3_eval.json") or _load_optional_json(slot_dir / "tier3_eval.json")

    mod_files = worker.get("modified_files") or ((tier3.get("git_identity") or {}).get("modified_files")) or []
    trace = worker.get("decision_trace") or []
    earliest_step = trace[0] if trace else {"step": 1, "choice": "initial_transform", "reason": "no trace recorded"}

    # 1. Compile failure or empty/truncated edit -> card span too wide
    if worker.get("compile_ok") is False or worker.get("status") == "compile_failed" or len(mod_files) > 3:
        return {
            "slot": slot_dir.name,
            "failure_class": "card_span_too_wide",
            "earliest_breakpoint": earliest_step,
            "recommended_rsi_action": "split_cards",
            "rationale": "student failed compilation or touched >3 files in one jump; split into atomic, independently compilable strategy cards",
        }

    # 2. Tier-2 static binary mechanism failed -> compiler ignored transform or spill explosion
    if tier2 and tier2.get("verdict") == "fail":
        failed_rules = [c.get("rule", "") for c in (tier2.get("checks") or []) if not c.get("passed")]
        metrics = tier2.get("metrics") or {}
        if any("spill" in r for r in failed_rules) or metrics.get("stack_spill_instructions", 0) > 4:
            return {
                "slot": slot_dir.name,
                "failure_class": "register_spill_regression",
                "earliest_breakpoint": earliest_step,
                "failed_tier2_rules": failed_rules,
                "recommended_rsi_action": "tighten_guard",
                "rationale": f"excessive AArch64 stack spills ({metrics.get('stack_spill_instructions')}); cap unroll/accumulator count in Strategy Card Check/Skip",
            }
        return {
            "slot": slot_dir.name,
            "failure_class": "codegen_ignored",
            "earliest_breakpoint": earliest_step,
            "failed_tier2_rules": failed_rules,
            "recommended_rsi_action": "strengthen_tier2",
            "rationale": f"compiler did not emit expected instructions ({failed_rules}); specify explicit intrinsics/__restrict__/unroll structure in Strategy Card",
        }

    # 3. Tier-3 correctness failure -> boundary / tail-loop invariant bug
    t3_verdict = tier3.get("verdict")
    if t3_verdict == "correctness_failed":
        return {
            "slot": slot_dir.name,
            "failure_class": "correctness_boundary_bug",
            "earliest_breakpoint": trace[-1] if trace else earliest_step,
            "recommended_rsi_action": "tighten_guard",
            "rationale": "functional test failed (typically tail-loop/alignment/NaN edge case); tighten invariant & fallback path in Strategy Card",
        }

    # 4. Tier-3 performance regression or below threshold -> precondition guard too loose
    if t3_verdict in ("regressed", "below_threshold"):
        gain = ((tier3.get("paired_benchmark") or {}).get("gain_pct"))
        acc_simd = ((accepted_tier2.get("metrics") or {}).get("simd_total"))
        stu_simd = ((tier2.get("metrics") or {}).get("simd_total"))
        return {
            "slot": slot_dir.name,
            "failure_class": "guard_too_loose",
            "earliest_breakpoint": trace[-1] if trace else earliest_step,
            "observed_gain_pct": gain,
            "recommended_rsi_action": "tighten_guard",
            "rationale": (
                f"student codegen passed Tier-2 (student_simd={stu_simd} vs teacher_simd={acc_simd}) "
                f"but paired gain={gain}%; add concrete workload/trip-count Skip counterexample"
            ),
        }

    return {
        "slot": slot_dir.name,
        "failure_class": "measurement_or_unknown",
        "earliest_breakpoint": earliest_step,
        "recommended_rsi_action": "abort_unverified",
        "rationale": f"unresolved verdict (tier2={tier2.get('verdict')}, tier3={t3_verdict})",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument("--accepted-dir", type=Path, help="Teacher/parent accepted slot directory")
    parser.add_argument("--failed-dirs", required=True, help="Comma-separated failed student slot directories")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)

    accepted_t2 = {}
    if args.accepted_dir and args.accepted_dir.is_dir():
        accepted_t2 = _load_optional_json(args.accepted_dir / ".evo_tier2_audit.json") or _load_optional_json(
            args.accepted_dir / "tier2_audit.json"
        )

    failed_paths = [Path(p.strip()).resolve() for p in args.failed_dirs.split(",") if p.strip()]
    diagnoses = [diagnose_single_slot(p, accepted_t2) for p in failed_paths]

    # Pick dominant recommended action
    priority = ["split_cards", "strengthen_tier2", "tighten_guard", "abort_unverified"]
    actions = [d["recommended_rsi_action"] for d in diagnoses]
    primary_action = min(actions, key=lambda a: priority.index(a) if a in priority else 99) if actions else "abort_unverified"

    report = {
        "schema_version": 1,
        "run_dir": str(args.run_dir.resolve()),
        "primary_recommended_action": primary_action,
        "slot_diagnoses": diagnoses,
    }
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(payload, encoding="utf-8")
    print(payload, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
