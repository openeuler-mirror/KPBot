#!/usr/bin/env python3
"""Verify the RFC 1951 distance base/extra-bit formula.

The formula is:
    ebc(s)   = max(0, (s >> 1) - 1)
    start(s) = s + 1                                  if s < 4
             = 2**ebc * (2 + (s - 2*ebc - 2)) + 1     otherwise
    mask(s)  = 2**ebc - 1

The truth table below comes from RFC 1951, not from the formula. Optionally
parse an assembly source file and compare its distance lookup table
(`dist_scalar_lookup`) with the same truth table.

Exit code: 0 = all checks pass; 1 = mismatch (the formula or the assembly
table differs from RFC 1951); 2 = invalid input, i.e. an --asm file was given
but cannot be read, or it contains no `dist_scalar_lookup` table, so the
cross-check could not be performed. Passing --asm is an explicit request for
that check, so a missing table is an error by default and never counts as a
pass; --allow-missing-table downgrades it to a skip.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path


# RFC 1951 distance codes: code -> (extra_bits, base_distance)
RFC = {
    0: (0, 1),
    1: (0, 2),
    2: (0, 3),
    3: (0, 4),
    4: (1, 5),
    5: (1, 7),
    6: (2, 9),
    7: (2, 13),
    8: (3, 17),
    9: (3, 25),
    10: (4, 33),
    11: (4, 49),
    12: (5, 65),
    13: (5, 97),
    14: (6, 129),
    15: (6, 193),
    16: (7, 257),
    17: (7, 385),
    18: (8, 513),
    19: (8, 769),
    20: (9, 1025),
    21: (9, 1537),
    22: (10, 2049),
    23: (10, 3073),
    24: (11, 4097),
    25: (11, 6145),
    26: (12, 8193),
    27: (12, 12289),
    28: (13, 16385),
    29: (13, 24577),
}


def ebc_formula(s: int) -> int:
    return max(0, (s >> 1) - 1)


def start_formula(s: int) -> int:
    e = ebc_formula(s)
    return (s + 1) if s < 4 else (1 << e) * (2 + (s - 2 * e - 2)) + 1


def mask_formula(s: int) -> int:
    return (1 << ebc_formula(s)) - 1


def check_formula(verbose: bool) -> bool:
    if verbose:
        print("=" * 68)
        print("[1] formula vs RFC 1951 table (all 30 distance codes)")
        print("=" * 68)
    failures = []
    for s in range(30):
        e_rfc, base_rfc = RFC[s]
        e_f, base_f = ebc_formula(s), start_formula(s)
        ok = (e_f, base_f) == (e_rfc, base_rfc)
        if not ok:
            failures.append(s)
        if verbose:
            print(
                f"  s={s:2d}  RFC(ebc={e_rfc:2d},base={base_rfc:5d})  "
                f"formula(ebc={e_f:2d},base={base_f:5d},mask=0b{mask_formula(s):b})  "
                f"{'OK' if ok else 'MISMATCH'}"
            )
    if verbose:
        print(f"\n  failures: {len(failures)} / 30  {failures if failures else ''}")
    return not failures


def check_coverage(verbose: bool) -> bool:
    if verbose:
        print("\n" + "=" * 68)
        print("[2] contiguous coverage of distances 1..32768")
        print("=" * 68)
    covered = []
    for s in range(30):
        e = ebc_formula(s)
        covered.extend(start_formula(s) + v for v in range(1 << e))
    expected = list(range(1, 32769))
    ok = sorted(covered) == expected
    if verbose:
        if ok:
            print("  coverage 1..32768: True (no gaps, no duplicates)")
        else:
            cs = set(covered)
            gap = sorted(set(expected) - cs)[:10]
            missing = len(set(expected) - cs)
            duplicates = len(covered) - len(cs)
            print(f"  FAIL: first gaps={gap} missing={missing} duplicates={duplicates}")
    return ok


def check_asm_table(path: Path, verbose: bool, allow_missing: bool = False):
    """Return True (checked and equal), False (checked and different) or
    None (the check could not be performed -> invalid input, exit 2)."""
    if verbose:
        print("\n" + "=" * 68)
        print(f"[3] parse assembly distance table: {path}")
        print("=" * 68)
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        # An unreadable --asm path is a bad invocation, not a pass.
        print(f"  ERROR: cannot read assembly file ({exc})", file=sys.stderr)
        return None

    match = re.search(
        r"dist_scalar_lookup:\s*\n(.*?)(?:\.size\s+dist_scalar_lookup|\.L[a-z_]+:|\Z)",
        text,
        re.S,
    )
    if not match:
        if allow_missing:
            print("  skip: dist_scalar_lookup not found (--allow-missing-table)")
            return True
        print(
            f"  ERROR: dist_scalar_lookup not found in {path}; the table "
            "cross-check was NOT performed (pass --allow-missing-table to skip it)",
            file=sys.stderr,
        )
        return None

    entries = []
    for line in match.group(1).splitlines():
        m = re.match(
            r"\s*\.byte\s+"
            r"(0x[0-9a-fA-F]+)\s*,\s*(0x[0-9a-fA-F]+)\s*,\s*"
            r"(0x[0-9a-fA-F]+)\s*,\s*(0x[0-9a-fA-F]+)",
            line,
        )
        if m:
            b = [int(x, 16) for x in m.groups()]
            start = b[0] | (b[1] << 8)
            ebc = b[2]
            entries.append((start, ebc))

    if verbose:
        print(f"  parsed {len(entries)} entries")
    if len(entries) != 30:
        print(f"  WARNING: expected 30 entries, got {len(entries)}", file=sys.stderr)
        return False

    failures = []
    for s, (start, ebc) in enumerate(entries):
        e_rfc, base_rfc = RFC[s]
        ok = (start, ebc) == (base_rfc, e_rfc)
        if not ok:
            failures.append((s, (start, ebc), (base_rfc, e_rfc)))
        if verbose:
            print(
                f"  s={s:2d}  asm(start={start:5d},ebc={ebc:2d})  "
                f"RFC(start={base_rfc:5d},ebc={e_rfc:2d})  {'OK' if ok else 'MISMATCH'}"
            )
    if verbose:
        print(f"\n  failures: {len(failures)}  {failures if failures else ''}")
    return not failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("asm", nargs="?", type=Path, help="optional .S file with dist_scalar_lookup")
    parser.add_argument("-q", "--quiet", action="store_true", help="only print failures/summary")
    parser.add_argument("--allow-missing-table", action="store_true",
                        help="treat an --asm file without dist_scalar_lookup as a skip "
                             "instead of an error (exit 2)")
    args = parser.parse_args()

    verbose = not args.quiet
    # Each check yields True / False / None (None = could not be performed).
    outcomes = [check_formula(verbose), check_coverage(verbose)]
    if args.asm:
        outcomes.append(check_asm_table(args.asm, verbose, args.allow_missing_table))
    elif verbose:
        print("\n[3] no assembly file given; skipping table cross-check")

    # A real mismatch (1) is the more important verdict; otherwise an
    # unperformable check (2) must not be reported as a pass.
    if any(r is False for r in outcomes):
        code = 1
    elif any(r is None for r in outcomes):
        code = 2
    else:
        code = 0

    print("\nRESULT:", "PASS" if code == 0 else "FAIL")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
