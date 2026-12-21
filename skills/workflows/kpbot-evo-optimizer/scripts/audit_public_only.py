#!/usr/bin/env python3
"""Audit frozen strategy cards for strict `public_only` isolation (zero target repo symbol or code leakage)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any


GENERIC_ALLOWLIST = frozenset(
    {
        # C/C++/Rust keywords & primitive types
        "int", "long", "short", "char", "void", "bool", "float", "double", "size_t", "ssize_t",
        "uint8_t", "uint16_t", "uint32_t", "uint64_t", "int8_t", "int16_t", "int32_t", "int64_t",
        "uintptr_t", "ptrdiff_t", "const", "static", "inline", "restrict", "__restrict", "__restrict__",
        "__builtin_expect", "__builtin_prefetch", "alignas", "sizeof", "return", "struct", "class",
        "template", "typename", "namespace", "public", "private", "vector", "string", "array",
        "memcpy", "memset", "memmove", "malloc", "calloc", "AlignedAlloc", "posix_memalign", "free",
        "std", "usize", "isize", "f32", "f64", "u8", "u16", "u32", "u64", "i32", "i64", "mut", "pub",
        # Generic pedagogical variable/function names allowed in Before & After snippets
        "src", "dst", "buf", "ptr", "out", "inp", "len", "count", "size", "idx", "stride", "offset",
        "sum", "acc", "acc0", "acc1", "acc2", "acc3", "val", "tmp", "res", "ret", "data", "key",
        "head", "tail", "node", "next", "prev", "row", "col", "rows", "cols", "block", "tile",
        "main", "init", "run", "test", "bench",
    }
)

SOURCE_EXTS = {".c", ".cc", ".cpp", ".cxx", ".h", ".hpp", ".hxx", ".rs", ".s", ".S"}
CONFIG_EXTS = {".cnf", ".conf", ".ini", ".toml", ".yaml", ".yml", ".properties"}
FUNC_DEF_RE = re.compile(
    r"\b([A-Za-z_][A-Za-z0-9_]{5,})\s*\([^;{}]*\)\s*(?:const\s*)?(?:noexcept\s*)?\{"
)
TYPE_DEF_RE = re.compile(r"\b(?:struct|class|enum|fn)\s+([A-Za-z_][A-Za-z0-9_]{5,})\b")

# Host / environment private literal detectors for OS, hardware, and app-config strategy cards
RFC1918_IPV4_RE = re.compile(
    r"(?<![0-9.])(?:10\.(?:[0-9]{1,3}\.){2}[0-9]{1,3}|192\.168\.[0-9]{1,3}\.[0-9]{1,3}|172\.(?:1[6-9]|2[0-9]|3[01])\.[0-9]{1,3}\.[0-9]{1,3})(?![0-9.])"
)
MAC_ADDR_RE = re.compile(r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b")
UUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
PERSONAL_HOME_RE = re.compile(r"/(?:ho" + r"me|Us" + r"ers)/([A-Za-z0-9_.-]+)")
SAFE_HOME_PLACEHOLDERS = frozenset({"user", "username", "app", "service", "work", "demo", "example"})


def _is_arm_intrinsic(ident: str) -> bool:
    low = ident.lower()
    return (
        low.startswith(("sv", "vld", "vst", "vadd", "vmul", "vfma", "vmla", "vsub", "veor", "vorr", "vand", "vdup", "vreinterpret", "vpadd"))
        or low.startswith(("float32x", "float64x", "int32x", "uint8x", "uint32x", "uint64x", "svfloat", "svint", "svuint", "svbool"))
    )


def harvest_target_private_identifiers(target_repo: Path) -> tuple[set[str], set[str], set[str]]:
    """Collect target repo's distinctive file stems, function/type symbols, and normalized code lines."""
    file_names: set[str] = set()
    symbols: set[str] = set()
    code_lines: set[str] = set()

    target_repo = target_repo.resolve()
    for path in target_repo.rglob("*"):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(target_repo).parts
        if any(p.startswith(".") or p in ("build", "target", "optimization_reports") for p in rel_parts):
            continue
        if path.suffix in SOURCE_EXTS:
            stem = path.stem
            if len(stem) >= 6 and stem.lower() not in GENERIC_ALLOWLIST:
                file_names.add(path.name)
            text = path.read_text(encoding="utf-8", errors="replace")
            for m in FUNC_DEF_RE.finditer(text):
                sym = m.group(1)
                if sym not in GENERIC_ALLOWLIST and not _is_arm_intrinsic(sym):
                    symbols.add(sym)
            for m in TYPE_DEF_RE.finditer(text):
                sym = m.group(1)
                if sym not in GENERIC_ALLOWLIST and not _is_arm_intrinsic(sym):
                    symbols.add(sym)
            for raw_line in text.splitlines():
                norm = re.sub(r"\s+", " ", raw_line.strip())
                if len(norm) >= 28 and not norm.startswith(("//", "/*", "*", "#", "include")):
                    code_lines.add(norm)
        elif path.suffix in CONFIG_EXTS:
            text = path.read_text(encoding="utf-8", errors="replace")
            for raw_line in text.splitlines():
                norm = re.sub(r"\s+", " ", raw_line.strip())
                if len(norm) >= 28 and not norm.startswith(("#", ";", "//")):
                    code_lines.add(norm)
    return file_names, symbols, code_lines


def harvest_patch_added_lines(patch_path: Path) -> set[str]:
    if not patch_path.is_file():
        raise FileNotFoundError(f"teacher diff file not found: {patch_path}")
    added: set[str] = set()
    for raw in patch_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if raw.startswith("+") and not raw.startswith("+++"):
            norm = re.sub(r"\s+", " ", raw[1:].strip())
            if len(norm) >= 24 and not norm.startswith(("//", "/*", "*", "#")):
                added.add(norm)
    return added


def audit_card_public_only(
    card_text: str,
    target_repo: Path | None = None,
    teacher_diff: Path | None = None,
    forbidden_terms: list[str] | None = None,
) -> dict[str, Any]:
    leaks: list[dict[str, Any]] = []

    file_names: set[str] = set()
    symbols: set[str] = set()
    repo_lines: set[str] = set()
    if target_repo is not None:
        if not target_repo.is_dir():
            raise FileNotFoundError(f"target repo directory not found: {target_repo}")
        file_names, symbols, repo_lines = harvest_target_private_identifiers(target_repo)

    patch_lines = harvest_patch_added_lines(teacher_diff) if teacher_diff is not None else set()
    extra_forbidden = {t.strip() for t in (forbidden_terms or []) if t.strip()}

    card_lines = card_text.splitlines()
    consecutive_overlap = 0
    for lineno, raw in enumerate(card_lines, start=1):
        norm = re.sub(r"\s+", " ", raw.strip())
        for fname in sorted(file_names):
            if fname in raw:
                leaks.append({"line": lineno, "kind": "target_filename", "token": fname, "excerpt": raw.strip()[:120]})

        for term in sorted(extra_forbidden):
            if re.search(rf"\b{re.escape(term)}\b", raw):
                leaks.append({"line": lineno, "kind": "explicit_forbidden_term", "token": term, "excerpt": raw.strip()[:120]})

        for ident in set(re.findall(r"\b[A-Za-z_][A-Za-z0-9_]{5,}\b", raw)):
            if ident in symbols:
                leaks.append({"line": lineno, "kind": "target_private_symbol", "token": ident, "excerpt": raw.strip()[:120]})

        for m_ip in RFC1918_IPV4_RE.finditer(raw):
            leaks.append({"line": lineno, "kind": "private_host_ipv4", "token": m_ip.group(0), "excerpt": raw.strip()[:120]})

        for m_mac in MAC_ADDR_RE.finditer(raw):
            leaks.append({"line": lineno, "kind": "private_mac_address", "token": m_mac.group(0), "excerpt": raw.strip()[:120]})

        for m_uuid in UUID_RE.finditer(raw):
            leaks.append({"line": lineno, "kind": "private_device_uuid", "token": m_uuid.group(0), "excerpt": raw.strip()[:120]})

        for m_home in PERSONAL_HOME_RE.finditer(raw):
            acct = m_home.group(1)
            if acct.lower() not in SAFE_HOME_PLACEHOLDERS:
                leaks.append({"line": lineno, "kind": "personal_host_path", "token": m_home.group(0), "excerpt": raw.strip()[:120]})

        if norm in repo_lines or norm in patch_lines:
            consecutive_overlap += 1
            if consecutive_overlap >= 2 or norm in patch_lines:
                leaks.append(
                    {
                        "line": lineno,
                        "kind": "verbatim_code_line_overlap",
                        "token": norm[:60],
                        "excerpt": raw.strip()[:120],
                    }
                )
        else:
            consecutive_overlap = 0

    return {
        "schema_version": 1,
        "public_only_verified": len(leaks) == 0,
        "leak_count": len(leaks),
        "scanned_target_symbols": len(symbols),
        "scanned_patch_lines": len(patch_lines),
        "leaks": leaks[:25],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--card", required=True, type=Path, help="Candidate strategy card path")
    parser.add_argument("--target-repo", type=Path, help="Target repository root to check for symbol/line leakage")
    parser.add_argument("--teacher-diff", type=Path, help="Optional teacher patch file to check for verbatim diff leakage")
    parser.add_argument("--forbid", action="append", help="Additional forbidden target identifiers")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)

    try:
        if not args.card.is_file():
            raise FileNotFoundError(f"card file not found: {args.card}")

        card_text = args.card.read_text(encoding="utf-8")
        report = audit_card_public_only(
            card_text=card_text,
            target_repo=args.target_repo,
            teacher_diff=args.teacher_diff,
            forbidden_terms=args.forbid,
        )
        payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(payload, encoding="utf-8")
        print(payload, end="")
        return 0 if report["public_only_verified"] else 2
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
