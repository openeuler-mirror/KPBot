#!/bin/bash
# Tier-A runner for the optimize mode's manual-consult gate.
#
# Runs checks.py; see that file for the assertion list.
#
# Usage: bash cases/manual-gate-contract/run.sh
set -u

CASE_DIR="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$CASE_DIR/results"

python3 "$CASE_DIR/checks.py"
RC=$?

echo "[case] result: $CASE_DIR/results/result.json"
exit $RC
