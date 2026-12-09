#!/usr/bin/env python3
"""Run the offline DIMM contracts from the tier-A case directory."""

from pathlib import Path
import subprocess
import sys


CASE_DIR = Path(__file__).resolve().parent
SKILL_DIR = CASE_DIR.parents[1]
TEST = SKILL_DIR / "tests" / "test_contract.py"


def main():
    # test_contract.py writes CASE_DIR/results/result.json from its own path.
    completed = subprocess.run([sys.executable, str(TEST)], cwd=str(SKILL_DIR), check=False)
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
