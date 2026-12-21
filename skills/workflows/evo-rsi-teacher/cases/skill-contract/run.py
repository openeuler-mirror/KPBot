#!/usr/bin/env python3
"""Tier-A contract and script coverage runner for internal subskill evo-rsi-teacher."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys
import tempfile


CASE_DIR = Path(__file__).resolve().parent
SKILL_DIR = CASE_DIR.parents[1]
SCRIPTS_DIR = SKILL_DIR / "scripts"
PARENT_SKILL_DIR = SKILL_DIR.parent / "kpbot-evo-optimizer"
RESULTS_PATH = CASE_DIR / "results" / "result.json"

sys.path.insert(0, str(SCRIPTS_DIR))
import validate_teacher_contract as vtc  # noqa: E402

REQUIRED_TOKENS = (
    "synthesize_card",
    "repair_or_split_card",
    "breakpoint_diagnose.py",
    "card_compiler.py",
    "audit_public_only.py",
    "best_accepted.patch",
    "action_taken",
    "issued_cards",
    "public_only_verified",
    "breakpoint_summary",
)


def _exercise_validator(failures: list[str]) -> None:
    good_in = {
        "action": "repair_or_split_card",
        "run_dir": "/tmp/run",
        "parent_sha": "a" * 40,
        "accepted_slot_dir": "/tmp/slot_0",
        "evo_scripts_dir": "/tmp/scripts",
        "target_project_root": "/tmp/proj",
        "active_card_path": "/tmp/card.md",
        "failed_student_traces": [{"slot": "stu_0"}],
    }
    if not vtc.validate_teacher_input(good_in)["valid"]:
        failures.append("valid repair_or_split_card input rejected")
    if vtc.validate_teacher_input("not-a-dict")["valid"]:  # type: ignore[arg-type]
        failures.append("non-dict input not rejected")
    if vtc.validate_teacher_input({"action": "bad"})["valid"]:
        failures.append("invalid action not rejected")
    if vtc.validate_teacher_input(
        {"action": "repair_or_split_card", "run_dir": "/r", "parent_sha": "a", "accepted_slot_dir": "/s", "evo_scripts_dir": "/e", "target_project_root": "/p"}
    )["valid"]:
        failures.append("repair_or_split_card without active_card_path/traces not rejected")

    good_out = {
        "action_taken": "issue_new",
        "issued_cards": [
            {
                "card_id": "kunpeng-sve-accumulator-split-fp32",
                "card_path": "/tmp/card.md",
                "sha256": "a" * 64,
                "public_only_verified": True,
            }
        ],
        "breakpoint_summary": "clean synthesis",
        "status": "ready_for_student_reverify",
    }
    if not vtc.validate_teacher_output(good_out)["valid"]:
        failures.append("valid teacher output rejected")
    if vtc.validate_teacher_output("not-a-dict")["valid"]:  # type: ignore[arg-type]
        failures.append("non-dict output not rejected")
    if vtc.validate_teacher_output({"action_taken": "bad", "status": "bad", "breakpoint_summary": "", "issued_cards": "bad"})["valid"]:
        failures.append("invalid teacher output not rejected")
    if vtc.validate_teacher_output({"action_taken": "issue_new", "status": "ready_for_student_reverify", "breakpoint_summary": "x", "issued_cards": []})["valid"]:
        failures.append("empty issued_cards not rejected")
    if vtc.validate_teacher_output(
        {
            "action_taken": "issue_new",
            "status": "ready_for_student_reverify",
            "breakpoint_summary": "x",
            "issued_cards": ["not-obj", {"card_id": "", "card_path": "", "sha256": "short", "public_only_verified": False}],
        }
    )["valid"]:
        failures.append("malformed issued_cards entries not rejected")

    with tempfile.TemporaryDirectory() as tmp:
        p_in = Path(tmp) / "in.json"
        p_out = Path(tmp) / "out.json"
        p_bad = Path(tmp) / "bad.json"
        p_in.write_text(json.dumps(good_in), encoding="utf-8")
        p_out.write_text(json.dumps(good_out), encoding="utf-8")
        p_bad.write_text("{bad", encoding="utf-8")
        if vtc.main(["--mode", "input", "--file", str(p_in)]) != 0:
            failures.append("CLI valid input returned non-zero")
        if vtc.main(["--mode", "output", "--file", str(p_out)]) != 0:
            failures.append("CLI valid output returned non-zero")
        if vtc.main(["--mode", "input", "--file", str(Path(tmp) / "missing.json")]) != 1:
            failures.append("CLI missing file did not return 1")
        if vtc.main(["--mode", "input", "--file", str(p_bad)]) != 1:
            failures.append("CLI invalid JSON did not return 1")
        p_inv = Path(tmp) / "inv.json"
        p_inv.write_text(json.dumps({"action": "bad"}), encoding="utf-8")
        if vtc.main(["--mode", "input", "--file", str(p_inv)]) != 2:
            failures.append("CLI invalid contract did not return 2")


def main() -> int:
    failures: list[str] = []
    skill_md = SKILL_DIR / "SKILL.md"
    if not skill_md.is_file():
        failures.append("missing SKILL.md")
        text = ""
    else:
        text = skill_md.read_text(encoding="utf-8")

    fm = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    if not fm:
        failures.append("missing YAML frontmatter")
    else:
        fm_body = fm.group(1)
        if not re.search(rf"^name:\s*{re.escape(SKILL_DIR.name)}\s*$", fm_body, re.M):
            failures.append("frontmatter name must equal evo-rsi-teacher")
        if not re.search(r"^description:\s*\S+", fm_body, re.M):
            failures.append("frontmatter description must be non-empty")

    checked = 0
    for tok in REQUIRED_TOKENS:
        checked += 1
        if tok not in text:
            failures.append(f"missing required contract token in SKILL.md: {tok}")

    if PARENT_SKILL_DIR.is_dir():
        for rel in (
            "scripts/breakpoint_diagnose.py",
            "scripts/card_compiler.py",
            "scripts/audit_public_only.py",
            "references/assets/strategy-card.md",
        ):
            if not (PARENT_SKILL_DIR / rel).is_file():
                failures.append(f"parent dependency missing: {rel}")

    _exercise_validator(failures)

    result = {
        "success": len(failures) == 0,
        "contract_fields_checked": checked,
        "failures_count": len(failures),
        "failures": failures,
    }
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    RESULTS_PATH.write_text(payload, encoding="utf-8")
    print(payload, end="")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
