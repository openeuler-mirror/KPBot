#!/usr/bin/env python3
"""Unified self-contained Tier-A verification suite for kpbot-rsi-optimizer.

Covers all 8 engine modules under `scripts/` (P0-1/P0-2/P0-3/P1-1/P1-2/P1-3 contracts,
multi-case branch isolation, patch_only untracked tracking, per-module preflight BFS,
NUMA/lease resource guards, CLI subcommands, and failure/recovery branches) with zero
external repository dependencies so it runs cleanly inside isolated skill sandboxes.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

CASE_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = CASE_DIR.parents[1] / "scripts"
for p in (str(SCRIPTS_DIR), str(CASE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import suite_adjudicate  # noqa: E402
import suite_core  # noqa: E402
import suite_harness  # noqa: E402
import suite_routing_guard  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results-dir", type=Path, default=None)
    args = parser.parse_args(argv)

    checks: dict[str, bool] = {}
    checks.update(suite_core.run_all())
    checks.update(suite_routing_guard.run_all())
    checks.update(suite_adjudicate.run_all())
    checks.update(suite_harness.run_all())

    result = {"success": all(checks.values()), "checks": checks}
    payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    out_dirs = [CASE_DIR / "results"]
    if args.results_dir is not None:
        rd = args.results_dir.resolve()
        if rd not in out_dirs:
            out_dirs.append(rd)
    for d in out_dirs:
        d.mkdir(parents=True, exist_ok=True)
        (d / "result.json").write_text(payload, encoding="utf-8")
    print(payload, end="")
    return 0 if result["success"] else 1


if __name__ == "__main__":
    sys.exit(main())
