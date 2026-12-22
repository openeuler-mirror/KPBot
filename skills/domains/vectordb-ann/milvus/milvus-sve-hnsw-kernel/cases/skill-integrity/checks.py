#!/usr/bin/env python3
"""Tier-A integrity checks shim delegating to tools/skill_integrity_checks.py."""

import os
import sys
from pathlib import Path
from typing import Optional

CASE_DIR = Path(__file__).resolve().parent
SKILL_DIR = CASE_DIR.parents[1]


def _find_tools_dir() -> Optional[Path]:
    env_repo = os.environ.get("KPBOT_REPO")
    if env_repo:
        cand = Path(env_repo).expanduser().resolve() / "tools"
        if (cand / "skill_integrity_checks.py").is_file():
            return cand
    for parent in CASE_DIR.parents:
        cand = parent / "tools"
        if (cand / "skill_integrity_checks.py").is_file():
            return cand
    return None


if __name__ == "__main__":
    tools_dir = _find_tools_dir()
    if tools_dir is None:
        print(
            "error: tools/skill_integrity_checks.py not found in ancestor directories; "
            "run from the KPBot repository checkout or set KPBOT_REPO=/path/to/KPBot.",
            file=sys.stderr,
        )
        sys.exit(2)
    sys.path.insert(0, str(tools_dir))
    from skill_integrity_checks import run_tier_a_checks  # noqa: E402

    sys.exit(run_tier_a_checks(SKILL_DIR, CASE_DIR))
