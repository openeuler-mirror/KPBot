#!/usr/bin/env python3
"""Verify the RFC 1951 distance base/extra-bit formula.

The formula is:
    ebc(s)   = max(0, (s >> 1) - 1)
    start(s) = s + 1                                  if s < 4
             = 2**ebc * (2 + (s - 2*ebc - 2)) + 1     otherwise
    mask(s)  = 2**ebc - 1

The truth table below comes from RFC 1951, not from the formula. Optionally
parse an assembly source file, given as `--asm FILE` or as a positional
argument, and compare its distance lookup table with the same truth table.
Only one table layout is recognised:

    dist_scalar_lookup:
            .byte   0x01, 0x00, 0x00, 0x00     # start_lo, start_hi, extra_bits, pad
            ...                                 # 30 entries, codes 0..29

i.e. a `dist_scalar_lookup:` label followed by nothing but `.byte` values
(any number per line, hex or decimal) up to `.size` or the next label, four
bytes per entry. Comments are ignored, and block comments are blanked before
the label is searched, so a table quoted inside a comment is never the one
being checked. A label that only exists inside a preprocessor conditional
(`#if 0`, `#if defined(X)`) is not used either: pass assembly preprocessed
for the target build (`gcc -E` / `clang -E` output). A table written any
other way (.hword/.word, another field order) is "not recognised" and gives
exit 2, not a mismatch.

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


_LABEL_RE = re.compile(r"^[A-Za-z_.$][A-Za-z0-9_.$]*\s*:")
_BYTE_VALUE_RE = re.compile(r"^(0[xX][0-9a-fA-F]+|\d+)$")
TABLE_LABEL = "dist_scalar_lookup"


def _strip_comment(line: str) -> str:
    line = re.sub(r"/\*.*?\*/", " ", line)
    line = re.sub(r"/\*.*$", " ", line)  # unterminated block comment
    line = re.sub(r"//.*$", " ", line)
    line = re.sub(r"@.*$", " ", line)  # ARM traditional comment
    line = re.sub(r"\s#.*$", " ", line)  # trailing '#', not a '#' at column 0
    return line


def _blank_block_comments(text: str) -> str:
    """Blank out /* ... */ block comments, newlines included in the count.

    A correct table quoted as an example inside a comment, or a commented-out
    label placed before the real one, must never be the table that gets
    checked; otherwise the script would report PASS for code it never read.
    """
    return re.sub(r"/\*.*?(\*/|\Z)", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)


_PP_OPEN_RE = re.compile(r"#\s*(?:if|ifdef|ifndef)\b")
_PP_MID_RE = re.compile(r"#\s*(?:elif|else)\b")
_PP_ANY_RE = re.compile(r"#\s*(?:if|ifdef|ifndef|elif|else|endif)\b")
_LABEL_LINE_RE = re.compile(r"^\s*" + TABLE_LABEL + r"\s*:")


def _conditional_depths(lines):
    """Preprocessor nesting level of each line.

    A `#if`/`#ifdef`/`#ifndef` opens one level, `#endif` closes it; `#else`
    and `#elif` stay inside the level they belong to. Code inside a level is
    only compiled for some build configurations, which this script cannot
    know: `#if 0` never is, `#if defined(X)` depends on X.
    """
    depths, depth = [], 0
    for line in lines:
        if _PP_OPEN_RE.match(line.strip()):
            depth += 1
        elif _PP_MID_RE.match(line.strip()):
            pass
        elif _PP_ANY_RE.match(line.strip()):  # #endif
            depth = max(depth - 1, 0)
        depths.append(depth)
    return depths


def parse_dist_table(text: str):
    """Parse the distance table in the only layout this script recognises.

    Layout (also documented in references/inflate-benchmark-and-validation.md):
    a `dist_scalar_lookup:` label followed by nothing but `.byte` values -- any
    number per line, hex or decimal -- up to `.size` or the next label. Every
    4 bytes are one entry: start_lo, start_hi (little-endian base distance),
    extra_bits, pad. There must be exactly 30 entries, for codes 0..29.

    Only a label that is not inside a preprocessor conditional is used: a
    table inside `#if 0` or `#if defined(X)` may not be the one the build
    compiles, so if that is the only label there is, the caller gets "not
    performed" and is asked for preprocessed assembly. Comments are ignored,
    and block comments are blanked before the label is searched.

    Returns (entries, None), or ([], reason) when the layout is not
    recognised. The caller must then report "not performed", not a mismatch:
    a correct table written another way (.hword/.word, another field order)
    would otherwise be judged FAIL.
    """
    text = _blank_block_comments(text)
    # join line continuations first, so a long .byte list may wrap
    lines = text.replace("\\\r\n", " ").replace("\\\n", " ").split("\n")
    depths = _conditional_depths(lines)
    hits = [i for i, l in enumerate(lines) if _LABEL_LINE_RE.match(l)]
    if not hits:
        return [], "%s label not found" % TABLE_LABEL
    first = next((i for i in hits if depths[i] == 0), None)
    if first is None:
        return [], (
            "the %s label appears only inside a preprocessor conditional (#if/#ifdef/#ifndef): pass assembly "
            "preprocessed for the target build (for example `gcc -E` output), so the table that is really "
            "compiled is the one checked" % TABLE_LABEL
        )

    data = []
    for line in lines[first + 1:]:
        if _PP_ANY_RE.match(line.strip()):
            # a conditional starting or ending here means part of the table
            # may not be compiled; this script cannot tell which part
            return [], "a preprocessor conditional (#if/#else/#endif) starts or ends inside the table; pass preprocessed assembly"
        stripped = _strip_comment(line).strip()
        if not stripped:
            continue
        if stripped.startswith(".size") or _LABEL_RE.match(stripped):
            break  # end of the table
        m = re.match(r"^\.byte\s+(.+)$", stripped)
        if not m:
            return [], "unsupported line under the label, only .byte is recognised: %r" % stripped[:60]
        values = [v.strip() for v in m.group(1).split(",")]
        if not all(_BYTE_VALUE_RE.match(v) for v in values):
            return [], "cannot read the .byte values in: %r" % stripped[:60]
        for v in values:
            n = int(v, 16) if v.lower().startswith("0x") else int(v, 10)
            if n > 0xFF:
                return [], ".byte value out of range in: %r" % stripped[:60]
            data.append(n)

    if not data:
        return [], "no .byte data under the %s label" % TABLE_LABEL
    if len(data) % 4:
        return [], "%d .byte values under the label is not a multiple of 4" % len(data)
    entries = [(data[i] | (data[i + 1] << 8), data[i + 2]) for i in range(0, len(data), 4)]
    if len(entries) != 30:
        return [], "expected 30 entries, got %d (RFC 1951 has 30 distance codes)" % len(entries)
    return entries, None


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

    entries, why = parse_dist_table(text)
    if why:
        reason = why
        if why.endswith("label not found"):
            if allow_missing:
                print("  skip: dist_scalar_lookup not found (--allow-missing-table)")
                return True
            reason += "; pass --allow-missing-table to skip it"
        # The table could not be read as documented: nothing was compared, so
        # this is "not performed" (exit 2), never a content mismatch.
        print(
            f"  ERROR: assembly table not checked ({reason}); the cross-check "
            "was NOT performed. Expected layout: dist_scalar_lookup: followed by "
            ".byte values, 4 bytes per entry (start_lo, start_hi, extra_bits, pad), "
            "30 entries; see references/inflate-benchmark-and-validation.md.",
            file=sys.stderr,
        )
        return None

    if verbose:
        print(f"  parsed {len(entries)} entries")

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
    parser.add_argument("asm", nargs="?", type=Path, metavar="FILE",
                        help="assembly file with the dist_scalar_lookup table (same as --asm FILE)")
    parser.add_argument("--asm", dest="asm_option", type=Path, metavar="FILE",
                        help="assembly file with the dist_scalar_lookup table (same as the positional argument)")
    parser.add_argument("-q", "--quiet", action="store_true", help="only print failures/summary")
    parser.add_argument("--allow-missing-table", action="store_true",
                        help="treat an assembly file without dist_scalar_lookup as a skip "
                             "instead of an error (exit 2)")
    args = parser.parse_args()

    if args.asm is not None and args.asm_option is not None:
        parser.error("give the assembly file either as --asm FILE or as a positional argument, not both")
    asm = args.asm if args.asm is not None else args.asm_option

    verbose = not args.quiet
    # Each check yields True / False / None (None = could not be performed).
    outcomes = [check_formula(verbose), check_coverage(verbose)]
    if asm is not None:
        outcomes.append(check_asm_table(asm, verbose, args.allow_missing_table))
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
