#!/bin/bash
# Tier-A runner for the A/B gate and the bench-asset contracts.
#
# Usage: bash cases/bench-gate-contract/run.sh
set -u

CASE_DIR="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$CASE_DIR/results"

python3 "$CASE_DIR/checks.py"
RC=$?

echo "[case] result: $CASE_DIR/results/result.json"
exit $RC
