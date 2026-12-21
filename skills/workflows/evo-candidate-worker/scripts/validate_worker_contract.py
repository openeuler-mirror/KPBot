#!/usr/bin/env python3
"""Validate evo-candidate-worker input task packets and output result contracts."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any


VALID_MODES = ("inner_explore", "clean_student")
VALID_STATUSES = ("tier2_passed", "tier2_rejected", "compile_failed", "skipped_by_guard", "contaminated_input")
VALID_TIER2_VERDICTS = ("pass", "fail", "degraded")
FORBIDDEN_STUDENT_GUIDANCE_KEYS = (
    "teacher_diff",
    "accepted_slot_dir",
    "evo_ledger",
    "failed_student_traces",
    "patch_path",
)


def validate_worker_input(packet: dict[str, Any]) -> dict[str, Any]:
    """Validate an incoming worker task packet and enforce clean_student isolation."""
    errors: list[str] = []
    if not isinstance(packet, dict):
        return {"valid": False, "errors": ["input packet must be a JSON object"]}

    for key in ("slot_id", "slot_worktree", "parent_sha", "evo_scripts_dir"):
        val = packet.get(key)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"missing or empty required field: {key}")

    mode = packet.get("worker_mode")
    if mode not in VALID_MODES:
        errors.append(f"invalid worker_mode: {mode!r}")

    target = packet.get("target")
    if not isinstance(target, dict) or not str(target.get("symbol") or "").strip():
        errors.append("target must be an object with non-empty symbol")

    guidance = packet.get("guidance")
    if not isinstance(guidance, dict):
        errors.append("guidance must be an object")
    elif mode == "clean_student":
        leaked = [k for k in FORBIDDEN_STUDENT_GUIDANCE_KEYS if k in guidance]
        if leaked:
            errors.append(f"contaminated_input: clean_student guidance forbids keys {leaked}")
        if not str(guidance.get("strategy_card_path") or "").strip():
            errors.append("clean_student guidance requires strategy_card_path")

    return {"valid": len(errors) == 0, "errors": errors}


def validate_worker_output(result: dict[str, Any]) -> dict[str, Any]:
    """Validate an outgoing worker JSON report against status and Tier-2 invariants."""
    errors: list[str] = []
    if not isinstance(result, dict):
        return {"valid": False, "errors": ["output result must be a JSON object"]}

    for key in ("slot_id", "parent_sha"):
        if not isinstance(result.get(key), str) or not str(result.get(key)).strip():
            errors.append(f"missing or empty required field: {key}")

    if result.get("worker_mode") not in VALID_MODES:
        errors.append(f"invalid worker_mode: {result.get('worker_mode')!r}")

    status = result.get("status")
    if status not in VALID_STATUSES:
        errors.append(f"invalid status: {status!r}")

    verdict = result.get("tier2_verdict")
    if status in ("tier2_passed", "tier2_rejected") and verdict not in VALID_TIER2_VERDICTS:
        errors.append(f"invalid tier2_verdict: {verdict!r}")

    if status == "tier2_passed":
        if result.get("compile_ok") is not True:
            errors.append("tier2_passed requires compile_ok=true")
        if verdict != "pass":
            errors.append("tier2_passed requires tier2_verdict='pass'")
        if not str(result.get("tier2_audit_path") or "").strip():
            errors.append("tier2_passed requires tier2_audit_path")

    if not isinstance(result.get("modified_files"), list):
        errors.append("modified_files must be a list")

    if not isinstance(result.get("decision_trace"), list):
        errors.append("decision_trace must be a list")

    return {"valid": len(errors) == 0, "errors": errors}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("input", "output"), required=True)
    parser.add_argument("--file", required=True, type=Path)
    args = parser.parse_args(argv)

    if not args.file.is_file():
        print(f"error: file not found: {args.file}", file=sys.stderr)
        return 1
    try:
        doc = json.loads(args.file.read_text(encoding="utf-8"))
    except ValueError as exc:
        print(f"error: invalid JSON: {exc}", file=sys.stderr)
        return 1

    res = validate_worker_input(doc) if args.mode == "input" else validate_worker_output(doc)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["valid"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
