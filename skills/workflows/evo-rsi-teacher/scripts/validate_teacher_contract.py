#!/usr/bin/env python3
"""Validate evo-rsi-teacher input task packets and output strategy-card issuance contracts."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any


VALID_ACTIONS = ("synthesize_card", "repair_or_split_card")
VALID_ACTIONS_TAKEN = ("issue_new", "split_cards", "tighten_guard", "strengthen_tier2", "abort_unverified")
VALID_STATUSES = ("ready_for_student_reverify", "stop_revision")
SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def validate_teacher_input(packet: dict[str, Any]) -> dict[str, Any]:
    """Validate an incoming evo-rsi-teacher synthesis or repair/split task packet."""
    errors: list[str] = []
    if not isinstance(packet, dict):
        return {"valid": False, "errors": ["input packet must be a JSON object"]}

    action = packet.get("action")
    if action not in VALID_ACTIONS:
        errors.append(f"invalid action: {action!r}")

    for key in ("run_dir", "parent_sha", "accepted_slot_dir", "evo_scripts_dir", "target_project_root"):
        val = packet.get(key)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"missing or empty required field: {key}")

    if action == "repair_or_split_card":
        if not str(packet.get("active_card_path") or "").strip():
            errors.append("repair_or_split_card requires active_card_path")
        traces = packet.get("failed_student_traces")
        if not isinstance(traces, list) or not traces:
            errors.append("repair_or_split_card requires non-empty failed_student_traces")

    return {"valid": len(errors) == 0, "errors": errors}


def validate_teacher_output(result: dict[str, Any]) -> dict[str, Any]:
    """Validate an outgoing evo-rsi-teacher JSON contract and public_only card proofs."""
    errors: list[str] = []
    if not isinstance(result, dict):
        return {"valid": False, "errors": ["output result must be a JSON object"]}

    action_taken = result.get("action_taken")
    if action_taken not in VALID_ACTIONS_TAKEN:
        errors.append(f"invalid action_taken: {action_taken!r}")

    status = result.get("status")
    if status not in VALID_STATUSES:
        errors.append(f"invalid status: {status!r}")

    if not isinstance(result.get("breakpoint_summary"), str) or not str(result.get("breakpoint_summary")).strip():
        errors.append("missing or empty breakpoint_summary")

    cards = result.get("issued_cards")
    if not isinstance(cards, list):
        errors.append("issued_cards must be a list")
    elif status == "ready_for_student_reverify":
        if not cards:
            errors.append("ready_for_student_reverify requires at least one issued card")
        for idx, card in enumerate(cards):
            if not isinstance(card, dict):
                errors.append(f"issued_cards[{idx}] must be an object")
                continue
            if not str(card.get("card_id") or "").strip():
                errors.append(f"issued_cards[{idx}] missing card_id")
            if not str(card.get("card_path") or "").strip():
                errors.append(f"issued_cards[{idx}] missing card_path")
            if not SHA256_RE.match(str(card.get("sha256") or "")):
                errors.append(f"issued_cards[{idx}] invalid sha256")
            if card.get("public_only_verified") is not True:
                errors.append(f"issued_cards[{idx}] must have public_only_verified=true")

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

    res = validate_teacher_input(doc) if args.mode == "input" else validate_teacher_output(doc)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["valid"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
