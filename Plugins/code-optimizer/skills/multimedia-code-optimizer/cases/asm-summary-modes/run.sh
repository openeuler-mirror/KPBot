#!/bin/bash
# Tier-A runner for the C_ASM(NEON) / C_ASM(SVE) summary modes.
#
# Usage: bash cases/asm-summary-modes/run.sh
set -u

CASE_DIR="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$CASE_DIR/results"

python3 "$CASE_DIR/checks.py"
RC=$?

echo "[case] result: $CASE_DIR/results/result.json"
exit $RC
