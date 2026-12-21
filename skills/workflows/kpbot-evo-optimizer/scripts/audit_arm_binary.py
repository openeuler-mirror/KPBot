#!/usr/bin/env python3
"""Tier-2 zero-benchmark static AArch64/Kunpeng binary & disassembly mechanism auditor.

Verifies at zero hardware queueing cost whether expected codegen transformations
actually materialized in the compiled object/binary, catching silent compiler
unroll/vectorization failures, inner-loop stack spills, and unintended scalar calls.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any


INSN_LINE_RE = re.compile(
    r"^\s*(?:[0-9a-fA-F]+:\s+)?(?:[0-9a-fA-F]{2,8}\s+)*([a-z][a-z0-9.]*)\s*(.*)$"
)
ASM_DIRECTIVE_PREFIXES = (".", "//", ";", "#", "/*", "*")

# AArch64 instruction classification patterns
SVE_REG_RE = re.compile(r"\b(?:z[0-9]{1,2}|p[0-9]{1,2})\.[bhsdq]\b|\bwhilel[te]\b|\bcnt[bhwd]\b")
NEON_REG_RE = re.compile(
    r"\bv[0-9]{1,2}\.(?:16b|8b|8h|4h|4s|2s|2d|1d|b|h|s|d)\b|\b(?:ld[1-4]r?|st[1-4]|fmla|fmls|fadd|fmul|eor|addv|faddp)\s+v[0-9]"
)
NEON_Q_PAIR_RE = re.compile(r"\b(?:ldp|stp|ldr|str)\s+q[0-9]{1,2}\b")
STACK_SPILL_RE = re.compile(r"\b(?:stp|str|ldp|ldr)\b[^;\n]*\[\s*sp\b")
# AAPCS64 callee-saved registers (x19..x28 and low-64-bit d8..d15) saved/restored at fixed [sp, #imm] slots
CALLEE_SAVED_STORE_RE = re.compile(
    r"^(?:stp|str)\s+(?:x(?:19|2[0-8])|d(?:8|9|1[0-5]))(?:\s*,\s*(?:x(?:19|2[0-8])|d(?:8|9|1[0-5])))?\s*,\s*\[\s*sp(?:\s*,\s*#[-0-9xXa-fA-F]+)?\s*\]$"
)
CALLEE_SAVED_LOAD_RE = re.compile(
    r"^(?:ldp|ldr)\s+(?:x(?:19|2[0-8])|d(?:8|9|1[0-5]))(?:\s*,\s*(?:x(?:19|2[0-8])|d(?:8|9|1[0-5])))?\s*,\s*\[\s*sp(?:\s*,\s*#[-0-9xXa-fA-F]+)?\s*\]$"
)
RET_MNEMONICS = frozenset({"ret", "retaa", "retab"})
BRANCH_BACK_RE = re.compile(r"^(?:b\.(?:ne|lt|le|lo|ls|gt|ge|hi|hs|pl|mi)|cbn?z|tbn?z)$")
SCALAR_CALL_RE = re.compile(r"^bl\s+.*?(?:memcpy|memset|memmove|expf?|logf?|sinf?|cosf?|powf?|div)\b")
LSE_ATOMIC_RE = re.compile(r"^(?:ldadd|ldclr|ldeor|ldset|swp|cas)[a-z]*$")
LLSC_ATOMIC_RE = re.compile(r"^(?:ldax?r|stlx?r)[bh]?$")
BARRIER_RE = re.compile(r"^(?:dmb|dsb|isb)$")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def extract_elf_identity(binary: Path) -> dict[str, Any]:
    """Extract ELF Build-ID and compiler flags (.comment / DWARF producer) when tools exist."""
    info: dict[str, Any] = {
        "path": str(binary),
        "sha256": sha256_file(binary),
        "build_id": None,
        "compiler_comment": None,
        "dwarf_producer": None,
    }
    readelf = shutil.which("readelf") or shutil.which("llvm-readelf")
    if readelf:
        r_note = subprocess.run([readelf, "-n", str(binary)], capture_output=True, text=True, check=False)
        m_bid = re.search(r"Build ID:\s*([0-9a-fA-F]+)", r_note.stdout)
        if m_bid:
            info["build_id"] = m_bid.group(1).lower()

        r_comment = subprocess.run([readelf, "-p", ".comment", str(binary)], capture_output=True, text=True, check=False)
        comments = [
            m.group(1).strip()
            for m in re.finditer(r"\[\s*[0-9a-fA-F]+\]\s+(.+)", r_comment.stdout)
            if m.group(1).strip()
        ]
        if comments:
            info["compiler_comment"] = "; ".join(dict.fromkeys(comments))

        r_dwarf = subprocess.run(
            [readelf, "--debug-dump=info", str(binary)], capture_output=True, text=True, check=False
        )
        m_prod = re.search(r"DW_AT_producer\s*:\s*(?:\([^)]*\):\s*)?(.+)", r_dwarf.stdout)
        if m_prod:
            info["dwarf_producer"] = m_prod.group(1).strip()
    elif shutil.which("otool"):
        r_uuid = subprocess.run(["otool", "-l", str(binary)], capture_output=True, text=True, check=False)
        m_uuid = re.search(r"uuid\s+([0-9A-Fa-f-]+)", r_uuid.stdout)
        if m_uuid:
            info["build_id"] = m_uuid.group(1).lower()
    return info


def _lookup_elf_func_range(binary: Path, symbol: str) -> tuple[int, int] | None:
    """Return (start_addr, stop_addr) from ELF symbol table when FUNC size > 0."""
    readelf = shutil.which("readelf") or shutil.which("llvm-readelf")
    if not readelf:
        return None
    res = subprocess.run([readelf, "-sW", str(binary)], capture_output=True, text=True, check=False)
    if res.returncode != 0:
        return None
    for line in res.stdout.splitlines():
        parts = line.split()
        if len(parts) < 8:
            continue
        sym_name = parts[-1].split("@")[0]
        if sym_name != symbol:
            continue
        try:
            addr = int(parts[1], 16)
            size = int(parts[2], 16) if parts[2].startswith("0x") else int(parts[2])
        except ValueError:
            continue
        if size > 0:
            return addr, addr + size
    return None


def disassemble_symbol(binary: Path, symbol: str | None = None) -> tuple[str, bool]:
    """Disassemble target symbol; returns (asm_text, exact_range_sliced)."""
    gnu_objdump = shutil.which("aarch64-linux-gnu-objdump") or shutil.which("objdump")
    llvm_objdump = shutil.which("llvm-objdump")

    if symbol and gnu_objdump:
        addr_range = _lookup_elf_func_range(binary, symbol)
        if addr_range is not None:
            start_addr, stop_addr = addr_range
            res = subprocess.run(
                [
                    gnu_objdump,
                    "-d",
                    "-C",
                    f"--start-address=0x{start_addr:x}",
                    f"--stop-address=0x{stop_addr:x}",
                    str(binary),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                return res.stdout, True

    if llvm_objdump:
        cmd = [llvm_objdump, "-d", "--demangle", str(binary)]
        if symbol:
            cmd.insert(2, f"--disassemble-symbols={symbol}")
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout, bool(symbol)

    if gnu_objdump:
        cmd = [gnu_objdump, "-d", "-C", str(binary)]
        if symbol:
            cmd.append(f"--disassemble={symbol}")
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode == 0 and res.stdout.strip():
            if symbol and f"<{symbol}" not in res.stdout and "--disassemble=" in " ".join(cmd):
                all_res = subprocess.run([gnu_objdump, "-d", "-C", str(binary)], capture_output=True, text=True, check=False)
                return slice_symbol_block(all_res.stdout, symbol), True
            return res.stdout, False

    raise RuntimeError("neither llvm-objdump nor objdump could disassemble target binary")


def slice_symbol_block(asm_text: str, symbol: str) -> str:
    """Extract disassembly or compiler `.s` block corresponding to `symbol`."""
    lines = asm_text.splitlines()
    # Check objdump header style: `0000000000000000 <symbol...>:`, or `.s` label style: `symbol:`
    pat_objdump = re.compile(rf"^[0-9a-fA-F]+\s+<[^>\n]*\b{re.escape(symbol)}\b[^>\n]*>:\s*$")
    pat_label = re.compile(rf"^_?{re.escape(symbol)}:\s*(?://.*)?$")

    captured: list[str] = []
    in_block = False
    mode = ""
    for line in lines:
        if not in_block:
            if pat_objdump.match(line.strip()):
                in_block = True
                mode = "objdump"
                captured.append(line)
            elif pat_label.match(line.strip()):
                in_block = True
                mode = "asm"
                captured.append(line)
        else:
            if mode == "objdump" and re.match(r"^[0-9a-fA-F]+\s+<[^>]+>:\s*$", line.strip()):
                break
            if mode == "asm" and (
                re.match(r"^\.size\s+", line.strip())
                or (re.match(r"^[A-Za-z_][A-Za-z0-9_$]*:\s*$", line.strip()) and not line.strip().startswith(".L"))
            ):
                if line.strip().startswith(".size"):
                    captured.append(line)
                break
            captured.append(line)
    return "\n".join(captured) if captured else asm_text


def analyze_instructions(asm_text: str) -> dict[str, Any]:
    """Count AArch64 SIMD, spill, callee-saved frame ops, loop-branch, atomic, barrier, and call instructions."""
    total_insns = 0
    sve_insns = 0
    neon_insns = 0
    spill_insns = 0
    callee_saved_frame_insns = 0
    branch_insns = 0
    scalar_lib_calls = 0
    lse_atomics = 0
    llsc_atomics = 0
    barriers = 0
    spill_samples: list[str] = []
    simd_samples: list[str] = []
    normalized_lines: list[str] = []

    decoded: list[tuple[str, str, bool]] = []
    seen_internal_label = False

    for raw in asm_text.splitlines():
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped.endswith(":"):
            if decoded:
                seen_internal_label = True
            continue
        if stripped.startswith(ASM_DIRECTIVE_PREFIXES):
            continue
        if "file format" in stripped or "Disassembly of section" in stripped:
            continue
        m = INSN_LINE_RE.match(stripped)
        if not m:
            continue
        mnemonic = m.group(1).lower()
        operands = m.group(2).split("//")[0].split(";")[0].strip()
        if mnemonic in ("file", "section", "global", "type", "size", "align", "p2align", "cfi_startproc", "cfi_endproc"):
            continue

        full_insn = f"{mnemonic} {operands}".strip()
        decoded.append((mnemonic, full_insn, seen_internal_label))

    total_insns = len(decoded)
    for idx, (mnemonic, full_insn, after_internal_label) in enumerate(decoded):
        normalized_lines.append(full_insn)

        if SVE_REG_RE.search(full_insn):
            sve_insns += 1
            if len(simd_samples) < 6:
                simd_samples.append(full_insn)
        elif NEON_REG_RE.search(full_insn) or NEON_Q_PAIR_RE.search(full_insn):
            neon_insns += 1
            if len(simd_samples) < 6:
                simd_samples.append(full_insn)

        is_frame_push_pop = (
            "!" in full_insn
            or re.search(r"\[\s*sp\s*\],\s*#", full_insn) is not None
            or "x29" in full_insn
            or "x30" in full_insn
        )
        if STACK_SPILL_RE.search(full_insn) and not is_frame_push_pop:
            is_prologue_callee_save = (
                idx < 20
                and not after_internal_label
                and CALLEE_SAVED_STORE_RE.match(full_insn) is not None
                and not any(
                    decoded[j][0] == "bl" or BRANCH_BACK_RE.match(decoded[j][0]) is not None
                    for j in range(idx)
                )
            )
            is_epilogue_callee_restore = False
            if not is_prologue_callee_save and CALLEE_SAVED_LOAD_RE.match(full_insn) is not None:
                lookahead = decoded[idx + 1 : min(total_insns, idx + 15)]
                for la_mnem, _, _ in lookahead:
                    if la_mnem in RET_MNEMONICS:
                        is_epilogue_callee_restore = True
                        break
                    if la_mnem == "bl" or BRANCH_BACK_RE.match(la_mnem) is not None:
                        break

            if is_prologue_callee_save or is_epilogue_callee_restore:
                callee_saved_frame_insns += 1
            else:
                spill_insns += 1
                if len(spill_samples) < 6:
                    spill_samples.append(full_insn)

        if BRANCH_BACK_RE.match(mnemonic):
            branch_insns += 1
        if SCALAR_CALL_RE.match(full_insn):
            scalar_lib_calls += 1
        if LSE_ATOMIC_RE.match(mnemonic):
            lse_atomics += 1
        if LLSC_ATOMIC_RE.match(mnemonic):
            llsc_atomics += 1
        if BARRIER_RE.match(mnemonic):
            barriers += 1

    simd_total = sve_insns + neon_insns
    return {
        "total_instructions": total_insns,
        "sve_instructions": sve_insns,
        "neon_instructions": neon_insns,
        "simd_total": simd_total,
        "simd_ratio": round(simd_total / total_insns, 4) if total_insns > 0 else 0.0,
        "stack_spill_instructions": spill_insns,
        "callee_saved_frame_instructions": callee_saved_frame_insns,
        "spill_ratio": round(spill_insns / total_insns, 4) if total_insns > 0 else 0.0,
        "conditional_branches": branch_insns,
        "scalar_fallback_calls": scalar_lib_calls,
        "lse_atomics": lse_atomics,
        "llsc_atomics": llsc_atomics,
        "memory_barriers": barriers,
        "simd_samples": simd_samples,
        "spill_samples": spill_samples,
        "_normalized_lines": normalized_lines,
    }


def parse_compiler_opt_log(log_text: str) -> dict[str, list[str]]:
    missed_vec: list[str] = []
    missed_unroll: list[str] = []
    for line in log_text.splitlines():
        low = line.lower()
        if "missed" in low or "not vectorized" in low or "remark:" in low:
            if "vectoriz" in low:
                missed_vec.append(line.strip())
            if "unroll" in low and ("not unroll" in low or "missed" in low or "ignored" in low):
                missed_unroll.append(line.strip())
    return {
        "missed_vectorization": missed_vec[:10],
        "missed_unroll": missed_unroll[:10],
    }


def evaluate_expectations(
    metrics: dict[str, Any],
    expect: dict[str, Any],
    baseline_metrics: dict[str, Any] | None = None,
    opt_remarks: dict[str, list[str]] | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Check pre-registered expected_instruction_delta rules against disassembled instructions."""
    checks: list[dict[str, Any]] = []
    lines = metrics.get("_normalized_lines") or []
    joined = "\n".join(lines)

    if metrics["total_instructions"] == 0:
        return "fail", [{"rule": "non_empty_symbol", "passed": False, "detail": "0 instructions decoded for target symbol"}]

    req_simd = expect.get("require_simd")
    if req_simd in ("sve", "neon", "any"):
        if req_simd == "sve":
            ok = metrics["sve_instructions"] > 0
        elif req_simd == "neon":
            ok = metrics["neon_instructions"] > 0
        else:
            ok = metrics["simd_total"] > 0
        checks.append(
            {
                "rule": f"require_simd:{req_simd}",
                "passed": ok,
                "detail": f"sve={metrics['sve_instructions']}, neon={metrics['neon_instructions']}",
            }
        )

    if expect.get("require_unroll") and opt_remarks and opt_remarks.get("missed_unroll"):
        checks.append(
            {
                "rule": "compiler_unroll_effective",
                "passed": False,
                "detail": f"compiler silently skipped unroll: {opt_remarks['missed_unroll'][0]}",
            }
        )
    elif expect.get("require_unroll") and baseline_metrics:
        # Unrolled body should either increase arithmetic density per conditional branch or grow total body
        b_density = baseline_metrics["total_instructions"] / max(1, baseline_metrics["conditional_branches"])
        c_density = metrics["total_instructions"] / max(1, metrics["conditional_branches"])
        ok = c_density > b_density * 1.15 or metrics["total_instructions"] > baseline_metrics["total_instructions"] * 1.2
        checks.append(
            {
                "rule": "unroll_density_increase",
                "passed": ok,
                "detail": f"insns/branch baseline={b_density:.2f} -> candidate={c_density:.2f}",
            }
        )
    elif expect.get("require_unroll"):
        checks.append(
            {
                "rule": "unroll_evidence_present",
                "passed": False,
                "detail": "require_unroll requires --baseline-binary/--baseline-asm or --opt-log to verify unrolling",
            }
        )

    max_spills = expect.get("max_spill_instructions")
    if isinstance(max_spills, int):
        ok = metrics["stack_spill_instructions"] <= max_spills
        checks.append(
            {
                "rule": f"max_spill_instructions<={max_spills}",
                "passed": ok,
                "detail": f"observed={metrics['stack_spill_instructions']} ({metrics['spill_samples'][:2]})",
            }
        )
    elif baseline_metrics is not None:
        # Default guard: block severe new spill explosion (>4 new inner-loop spills and >10% spill ratio)
        added_spills = metrics["stack_spill_instructions"] - baseline_metrics["stack_spill_instructions"]
        ok = not (added_spills > 4 and metrics["spill_ratio"] > 0.10)
        checks.append(
            {
                "rule": "no_severe_spill_explosion",
                "passed": ok,
                "detail": f"baseline_spills={baseline_metrics['stack_spill_instructions']}, candidate_spills={metrics['stack_spill_instructions']}",
            }
        )

    for pat in expect.get("must_contain_patterns") or []:
        ok = re.search(pat, joined, re.M | re.I) is not None
        checks.append({"rule": f"must_contain:{pat}", "passed": ok, "detail": "matched" if ok else "pattern not found in disassembly"})

    for pat in expect.get("must_absent_patterns") or []:
        ok = re.search(pat, joined, re.M | re.I) is None
        checks.append({"rule": f"must_absent:{pat}", "passed": ok, "detail": "absent" if ok else "forbidden pattern still present"})

    if baseline_metrics is not None and expect.get("require_codegen_change", True):
        b_lines = baseline_metrics.get("_normalized_lines") or []
        changed = lines != b_lines
        checks.append(
            {
                "rule": "codegen_actually_changed",
                "passed": changed,
                "detail": "instruction sequence changed vs baseline" if changed else "identical instruction sequence (no-op edit!)",
            }
        )

    if not checks:
        return (
            "fail",
            [
                {
                    "rule": "non_empty_expectation_or_baseline",
                    "passed": False,
                    "detail": "no baseline provided and no expectation rules configured in --expect-json (fail-closed)",
                }
            ],
        )

    all_passed = all(c["passed"] for c in checks)
    return ("pass" if all_passed else "fail"), checks


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    src_group = parser.add_mutually_exclusive_group(required=True)
    src_group.add_argument("--binary", type=Path, help="Compiled ELF object/library/executable")
    src_group.add_argument("--asm-file", type=Path, help="Compiler-emitted .s/.asm or objdump text file")

    parser.add_argument("--symbol", help="Target function symbol to inspect")
    parser.add_argument("--baseline-binary", type=Path, help="Optional parent binary for codegen diff")
    parser.add_argument("--baseline-asm", type=Path, help="Optional parent .s/.asm file for codegen diff")
    parser.add_argument("--opt-log", type=Path, help="Optional compiler -fopt-info / -Rpass-missed log")
    parser.add_argument("--expect-json", type=Path, help="Optional JSON specifying expected_instruction_delta")
    parser.add_argument("--out", type=Path, help="Output JSON report path")
    args = parser.parse_args(argv)

    try:
        identity: dict[str, Any] = {}
        exact_sliced = False
        if args.binary:
            if not args.binary.is_file():
                raise FileNotFoundError(f"binary not found: {args.binary}")
            identity = extract_elf_identity(args.binary)
            asm_raw, exact_sliced = disassemble_symbol(args.binary, args.symbol)
        else:
            if not args.asm_file.is_file():
                raise FileNotFoundError(f"asm file not found: {args.asm_file}")
            identity = {"path": str(args.asm_file), "sha256": sha256_file(args.asm_file)}
            asm_raw = args.asm_file.read_text(encoding="utf-8", errors="replace")

        asm_target = asm_raw if (exact_sliced or not args.symbol) else slice_symbol_block(asm_raw, args.symbol)
        metrics = analyze_instructions(asm_target)

        baseline_metrics = None
        if args.baseline_binary is not None:
            if not args.baseline_binary.is_file():
                raise FileNotFoundError(f"baseline binary not found: {args.baseline_binary}")
            b_raw, b_exact = disassemble_symbol(args.baseline_binary, args.symbol)
            baseline_metrics = analyze_instructions(
                b_raw if (b_exact or not args.symbol) else slice_symbol_block(b_raw, args.symbol)
            )
        elif args.baseline_asm is not None:
            if not args.baseline_asm.is_file():
                raise FileNotFoundError(f"baseline asm file not found: {args.baseline_asm}")
            b_raw = args.baseline_asm.read_text(encoding="utf-8", errors="replace")
            baseline_metrics = analyze_instructions(slice_symbol_block(b_raw, args.symbol) if args.symbol else b_raw)

        opt_remarks = None
        if args.opt_log is not None:
            if not args.opt_log.is_file():
                raise FileNotFoundError(f"opt-log file not found: {args.opt_log}")
            opt_remarks = parse_compiler_opt_log(args.opt_log.read_text(encoding="utf-8", errors="replace"))

        expect: dict[str, Any] = {}
        if args.expect_json is not None:
            if not args.expect_json.is_file():
                raise FileNotFoundError(f"expect-json file not found: {args.expect_json}")
            expect = json.loads(args.expect_json.read_text(encoding="utf-8"))

        verdict, checks = evaluate_expectations(metrics, expect, baseline_metrics, opt_remarks)
        public_metrics = {k: v for k, v in metrics.items() if not k.startswith("_")}
        public_baseline = (
            {k: v for k, v in baseline_metrics.items() if not k.startswith("_")} if baseline_metrics else None
        )

        report = {
            "schema_version": 1,
            "symbol": args.symbol,
            "binary_identity": identity,
            "metrics": public_metrics,
            "baseline_metrics": public_baseline,
            "compiler_remarks": opt_remarks,
            "checks": checks,
            "verdict": verdict,
        }
        payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(payload, encoding="utf-8")
        print(payload, end="")
        return 0 if verdict == "pass" else 2
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
