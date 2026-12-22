#!/usr/bin/env python3
"""Polymorphic Tier-2 zero-benchmark-cost effective-state & safety gate across all Kunpeng optimization surfaces.

Surfaces supported:
  - code       : ELF symbol disassembly diff, SVE/NEON/LSE instruction presence/absence, stack spill ceiling.
  - compiler   : Build flag effective audit (ELF .comment / build log) + ELF codegen diff via audit_arm_binary.
  - lib-swap   : Dynamic linkage (DT_NEEDED / LD_PRELOAD), architecture match, and exported hot symbol verification.
  - app-config : Live daemon/config readback (expected == effective) + memory/thread/NUMA resource redline checks.
  - os-param   : Kernel sysctl / procfs / THP / affinity readback + single-NUMA / RAM physical boundary checks.
  - hw-param   : Kunpeng prefetch / cpufreq / NIC ethtool / block-queue sysfs readback + hardware capability checks.
  - hybrid     : Runs every check family present in --expect-json and requires all of them to pass.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
from typing import Any

from audit_arm_binary import (
    analyze_instructions,
    disassemble_symbol,
    evaluate_expectations,
    extract_elf_identity,
    parse_compiler_opt_log,
    slice_symbol_block,
)
from lease_manager import detect_machine_fingerprint, parse_core_range


VALID_SURFACES = ("code", "compiler", "lib-swap", "app-config", "os-param", "hw-param", "hybrid")


def _numa_node_memory_bytes(node_name: str) -> int:
    """Read single NUMA node MemTotal in bytes from Linux sysfs when available."""
    m = re.fullmatch(r"node([0-9]+)", str(node_name).strip())
    if not m:
        return 0
    meminfo = Path(f"/sys/devices/system/node/{node_name}/meminfo")
    if meminfo.is_file():
        text = meminfo.read_text(encoding="utf-8", errors="replace")
        hit = re.search(r"MemTotal:\s*([0-9]+)\s*kB", text)
        if hit:
            return int(hit.group(1)) * 1024
    return 0


def _host_total_memory_bytes() -> int:
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        text = meminfo.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"^MemTotal:\s*([0-9]+)\s*kB", text, re.M)
        if m:
            return int(m.group(1)) * 1024
    if platform.system().lower() == "darwin":
        try:
            res = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, check=False)
            if res.returncode == 0 and res.stdout.strip().isdigit():
                return int(res.stdout.strip())
        except OSError:
            pass
    return 0


def _normalize_sysfs_value(raw: str) -> str:
    """Extract active bracketed token from Linux sysfs selectors such as 'always madvise [never]'."""
    s = raw.strip()
    m = re.search(r"\[([^\]]+)\]", s)
    return m.group(1).strip() if m else s


def _read_effective_value(item: dict[str, Any], allow_cmd_probes: bool = False) -> tuple[bool, str, str]:
    src = str(item.get("source", "file")).lower()
    if src == "sysctl":
        key = str(item["key"])
        proc_p = Path("/proc/sys") / key.replace(".", "/")
        if proc_p.is_file():
            return True, proc_p.read_text(encoding="utf-8", errors="replace").strip(), f"proc:{proc_p}"
        res = subprocess.run(["sysctl", "-n", key], capture_output=True, text=True, check=False) if shutil.which("sysctl") else None
        if res and res.returncode == 0:
            return True, res.stdout.strip(), f"sysctl:{key}"
        return False, (res.stderr.strip() if res else "") or "sysctl_not_found", f"sysctl:{key}"

    if src in ("file", "sysfs", "procfs"):
        fp = Path(str(item["path"]))
        if not fp.is_file():
            return False, "FILE_MISSING", str(fp)
        raw = fp.read_text(encoding="utf-8", errors="replace")
        val = _normalize_sysfs_value(raw) if item.get("extract_bracket_active", True) and src == "sysfs" else raw.strip()
        if item.get("extract_bracket_active") and src != "sysfs":
            val = _normalize_sysfs_value(raw)
        return True, val, str(fp)

    if src in ("ini_or_kv", "kv", "conf"):
        fp = Path(str(item["path"]))
        key = str(item["key"])
        if not fp.is_file():
            return False, "CONFIG_FILE_MISSING", f"{fp}:{key}"
        found_val: str | None = None
        key_re = re.compile(rf"^\s*{re.escape(key)}\s*(?:=|:|\s)\s*(.+?)\s*$")
        for raw_line in fp.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.startswith(("#", ";", "//")):
                continue
            # Strip trailing inline comments
            clean = re.split(r"\s+#|\s+;", stripped, maxsplit=1)[0].strip()
            m = key_re.match(clean)
            if m:
                found_val = m.group(1).strip().strip("\"'")
        if found_val is None:
            return False, "KEY_NOT_SET", f"{fp}:{key}"
        return True, found_val, f"{fp}:{key}"

    if src == "env":
        key = str(item["key"])
        if item.get("env_file"):
            ok, val, loc = _read_effective_value({"source": "kv", "path": item["env_file"], "key": key})
            return ok, val, loc
        if key in os.environ:
            return True, os.environ[key], f"env:{key}"
        return False, "ENV_UNSET", f"env:{key}"

    if src == "cmd":
        cmd = str(item["cmd"])
        if not allow_cmd_probes:
            return False, "CMD_PROBE_DISABLED (pass --allow-cmd-probes after reviewing spec)", f"cmd:{cmd}"
        res = subprocess.run(["/bin/sh", "-c", cmd], capture_output=True, text=True, check=False, timeout=20)
        if res.returncode != 0:
            return False, f"EXIT_{res.returncode}:{res.stderr.strip()[:120]}", f"cmd:{cmd}"
        return True, res.stdout.strip(), f"cmd:{cmd}"

    return False, f"UNKNOWN_SOURCE:{src}", src


def _compare_value(actual_s: str, op: str, expected: Any) -> bool:
    op = op.lower()
    if op in ("eq", "=="):
        try:
            return float(actual_s) == float(expected)
        except (TypeError, ValueError):
            return actual_s == str(expected)
    if op in ("ne", "!="):
        return not _compare_value(actual_s, "eq", expected)
    if op == "in":
        items = expected if isinstance(expected, (list, tuple, set)) else [expected]
        return actual_s in {str(x) for x in items}
    if op == "contains":
        return str(expected) in actual_s
    if op == "regex":
        return re.search(str(expected), actual_s, re.M) is not None
    if op in ("ge", ">=", "le", "<=", "gt", ">", "lt", "<"):
        val_a = float(actual_s)
        val_e = float(expected)
        if op in ("ge", ">="):
            return val_a >= val_e
        if op in ("le", "<="):
            return val_a <= val_e
        if op in ("gt", ">"):
            return val_a > val_e
        return val_a < val_e
    raise ValueError(f"unsupported comparison operator: {op}")


def evaluate_compiler_checks(
    compiler_spec: dict[str, Any],
    binary: Path | None = None,
    build_log: Path | None = None,
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    must_present = list(compiler_spec.get("must_present_flags") or [])
    must_absent = list(compiler_spec.get("must_absent_flags") or [])
    if not must_present and not must_absent:
        return [
            {
                "rule": "compiler_flags_specified",
                "passed": False,
                "detail": "compiler_checks requires non-empty must_present_flags or must_absent_flags",
            }
        ]

    evidence_parts: list[str] = []
    if build_log and build_log.is_file():
        txt = build_log.read_text(encoding="utf-8", errors="replace").strip()
        if txt:
            evidence_parts.append(txt)
    if binary and binary.is_file():
        readelf = shutil.which("readelf") or shutil.which("llvm-readelf")
        if readelf:
            res = subprocess.run([readelf, "-p", ".comment", str(binary)], capture_output=True, text=True, check=False)
            if res.returncode == 0 and res.stdout.strip():
                evidence_parts.append(res.stdout.strip())
    combined = "\n".join(evidence_parts)
    if not combined.strip():
        return [
            {
                "rule": "compiler_evidence_present",
                "passed": False,
                "detail": "no compiler flag evidence found (pass --build-log or --binary with readable ELF .comment)",
            }
        ]

    for flag in must_present:
        ok = str(flag) in combined
        checks.append(
            {
                "rule": f"compiler_flag_present:{flag}",
                "passed": ok,
                "detail": "present in build log / ELF .comment" if ok else "flag missing (silently dropped or overridden by build system)",
            }
        )
    for flag in must_absent:
        ok = str(flag) not in combined
        checks.append(
            {
                "rule": f"compiler_flag_absent:{flag}",
                "passed": ok,
                "detail": "absent" if ok else "conflicting compiler flag still active in build",
            }
        )
    return checks


def _inspect_library_exports(lib_path: Path) -> set[str]:
    syms: set[str] = set()
    for cmd in (
        ["nm", "-D", "--defined-only", str(lib_path)],
        ["nm", "-gU", str(lib_path)],
        ["readelf", "-Ws", str(lib_path)],
    ):
        if not shutil.which(cmd[0]):
            continue
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode == 0 and res.stdout.strip():
            for tok in re.findall(r"\b([A-Za-z_][A-Za-z0-9_@.]*)\b", res.stdout):
                clean = tok.split("@", 1)[0].lstrip("_")
                syms.add(clean)
                syms.add(tok.split("@", 1)[0])
            if syms:
                break
    return syms


def _inspect_binary_needed_libs(binary: Path) -> str:
    outputs: list[str] = []
    for cmd in (["readelf", "-d", str(binary)], ["ldd", str(binary)], ["otool", "-L", str(binary)]):
        if not shutil.which(cmd[0]):
            continue
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode == 0 and res.stdout:
            outputs.append(res.stdout)
    return "\n".join(outputs)


def evaluate_lib_swap_checks(
    lib_spec: dict[str, Any],
    binary: Path | None = None,
    preload_env: str | None = None,
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    binding_mode = str(lib_spec.get("binding_mode", "preload" if preload_env else "linked")).lower()
    if binding_mode not in ("preload", "linked"):
        return [
            {
                "rule": "lib_binding_mode_valid",
                "passed": False,
                "detail": f"unsupported binding_mode={binding_mode!r} (expected 'preload' or 'linked')",
            }
        ]
    preload_val = preload_env if preload_env is not None else str(lib_spec.get("ld_preload") or os.environ.get("LD_PRELOAD") or "")
    has_binary = binary is not None and binary.is_file()
    if binding_mode == "linked" and not has_binary:
        checks.append(
            {
                "rule": "lib_linked_binary_provided",
                "passed": False,
                "detail": "binding_mode='linked' requires --binary pointing to an existing compiled target to verify dynamic linkage",
            }
        )
    needed_blob = _inspect_binary_needed_libs(binary) if has_binary and binary is not None else ""

    raw_libs = list(lib_spec.get("replacement_libs") or [])
    if not raw_libs:
        checks.append(
            {
                "rule": "replacement_libs_specified",
                "passed": False,
                "detail": "lib-swap checks require at least one library in replacement_libs",
            }
        )

    resolved_lib_paths: list[Path] = []
    for raw_lib in raw_libs:
        lib_str = str(raw_lib)
        lp = Path(lib_str)
        if "/" in lib_str or lp.exists():
            exists_ok = lp.is_file() and lp.stat().st_size > 0
            checks.append(
                {
                    "rule": f"lib_file_exists:{lp.name}",
                    "passed": exists_ok,
                    "detail": f"size={lp.stat().st_size}B" if exists_ok else f"library file missing or empty: {lp}",
                }
            )
            if exists_ok:
                resolved_lib_paths.append(lp)
            lib_token = lp.name
        else:
            lib_token = lib_str

        if binding_mode == "preload":
            bound_ok = lib_str in preload_val or lib_token in preload_val
            checks.append(
                {
                    "rule": f"lib_preloaded:{lib_token}",
                    "passed": bound_ok,
                    "detail": f"LD_PRELOAD={preload_val}" if bound_ok else f"{lib_token} not active in LD_PRELOAD ({preload_val!r})",
                }
            )
        elif binding_mode == "linked" and has_binary:
            bound_ok = bool(needed_blob.strip()) and (lib_token in needed_blob)
            checks.append(
                {
                    "rule": f"lib_linked_needed:{lib_token}",
                    "passed": bound_ok,
                    "detail": "matched in ELF DT_NEEDED / dynamic table"
                    if bound_ok
                    else f"{lib_token} missing from binary dynamic linkage (unused library ignored by --as-needed or unreadable dynamic table)",
                }
            )

    req_symbols = [str(s) for s in (lib_spec.get("expected_symbols") or [])]
    if req_symbols:
        if not resolved_lib_paths:
            checks.append(
                {
                    "rule": "lib_exports_verifiable",
                    "passed": False,
                    "detail": "expected_symbols specified but no readable replacement_libs path resolved",
                }
            )
        else:
            exported: set[str] = set()
            for lp in resolved_lib_paths:
                exported |= _inspect_library_exports(lp)
            for sym in req_symbols:
                ok = sym in exported or sym.lstrip("_") in exported
                checks.append(
                    {
                        "rule": f"lib_exports_symbol:{sym}",
                        "passed": ok,
                        "detail": "exported in dynamic symbol table" if ok else f"symbol {sym} not exported by replacement library (will silently fall back!)",
                    }
                )
    return checks


def evaluate_effective_and_resource_checks(
    effective_checks: list[dict[str, Any]],
    resource_guards: dict[str, Any],
    allow_cmd_probes: bool = False,
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    for item in effective_checks:
        label = str(item.get("name") or item.get("key") or item.get("path") or item.get("cmd") or "check")
        ok_read, actual, loc = _read_effective_value(item, allow_cmd_probes=allow_cmd_probes)
        if not ok_read:
            checks.append({"rule": f"effective_readback:{label}", "passed": False, "detail": f"read failed ({loc}): {actual}"})
            continue
        op = str(item.get("op", "eq"))
        expected = item.get("expected")
        try:
            matched = _compare_value(actual, op, expected)
        except Exception as exc:
            checks.append({"rule": f"effective_readback:{label}", "passed": False, "detail": f"compare error on {actual!r}: {exc}"})
            continue
        checks.append(
            {
                "rule": f"effective_readback:{label}",
                "passed": matched,
                "detail": f"loc={loc} actual={actual!r} ({op} {expected!r})",
            }
        )
        if "baseline_value" in item and item.get("require_change_from_baseline", True):
            changed = not _compare_value(actual, "eq", item["baseline_value"])
            checks.append(
                {
                    "rule": f"effective_changed_from_baseline:{label}",
                    "passed": changed,
                    "detail": f"baseline={item['baseline_value']!r} -> actual={actual!r}" if changed else f"no-op config edit: live value stayed {actual!r}",
                }
            )

    if resource_guards:
        fp = detect_machine_fingerprint()
        host_ram = _host_total_memory_bytes()
        cpu_cnt = int(fp.get("cpu_count") or 1)
        numa_map = resource_guards.get("numa_nodes_override") or fp.get("numa_nodes") or {}
        require_single_numa = bool(resource_guards.get("require_single_numa_node", True))

        req_cores: list[int] = []
        cpulist_checks: list[dict[str, Any]] = []
        single_node_hit: str | None = None
        spanned_nodes: list[str] = []
        if "cpulist" in resource_guards:
            try:
                req_cores = parse_core_range(str(resource_guards["cpulist"]))
            except Exception as exc:
                req_cores = []
                cpulist_checks.append(
                    {
                        "rule": "cpulist_valid_on_host",
                        "passed": False,
                        "detail": f"invalid cpulist={resource_guards['cpulist']!r}: {exc}",
                    }
                )
            if req_cores:
                req_set = set(req_cores)
                all_valid_cores: set[int] = set()
                for n_name, n_spec in numa_map.items():
                    n_set = set(parse_core_range(str(n_spec)))
                    all_valid_cores |= n_set
                    if req_set & n_set:
                        spanned_nodes.append(str(n_name))
                    if req_set.issubset(n_set):
                        single_node_hit = str(n_name)
                in_host = (
                    req_set.issubset(all_valid_cores)
                    if all_valid_cores
                    else (min(req_cores) >= 0 and max(req_cores) < cpu_cnt)
                )
                cpulist_checks.append(
                    {
                        "rule": "cpulist_valid_on_host",
                        "passed": in_host,
                        "detail": f"cores={resource_guards['cpulist']} valid"
                        if in_host
                        else f"cores={resource_guards['cpulist']} out of host CPU range",
                    }
                )
                if require_single_numa and len(numa_map) > 1:
                    cpulist_checks.append(
                        {
                            "rule": "cpulist_single_numa_locality",
                            "passed": single_node_hit is not None,
                            "detail": f"confined to {single_node_hit}"
                            if single_node_hit
                            else f"cross-NUMA spanning detected for cpulist={resource_guards['cpulist']} across {numa_map}",
                        }
                    )

        if "memory_budget_bytes" in resource_guards:
            mem_req = int(resource_guards["memory_budget_bytes"])
            max_ratio = float(resource_guards.get("max_memory_ratio", 0.85))
            total_host_cap = int(resource_guards.get("host_memory_bytes_override") or host_ram)
            numa_mem_override = (
                resource_guards.get("numa_memory_bytes_override")
                if isinstance(resource_guards.get("numa_memory_bytes_override"), dict)
                else {}
            )
            has_host_override = bool(
                resource_guards.get("host_memory_bytes_override") or resource_guards.get("numa_nodes_override")
            )

            if resource_guards.get("node_memory_bytes_override"):
                cap = int(resource_guards["node_memory_bytes_override"])
                cap_scope = "node_override"
            elif single_node_hit and single_node_hit in numa_mem_override:
                cap = int(numa_mem_override[single_node_hit])
                cap_scope = f"{single_node_hit}_override"
            elif len(numa_map) > 1 and (single_node_hit is not None or require_single_numa):
                sysfs_node_mem = (
                    _numa_node_memory_bytes(single_node_hit)
                    if (single_node_hit and not has_host_override)
                    else 0
                )
                if sysfs_node_mem > 0:
                    cap = sysfs_node_mem
                    cap_scope = f"{single_node_hit}_sysfs"
                else:
                    cap = total_host_cap // len(numa_map) if total_host_cap > 0 else 0
                    cap_scope = f"single_numa({single_node_hit or 'per_node'}/{len(numa_map)})"
            elif len(numa_map) > 1 and spanned_nodes:
                cap = (total_host_cap * len(spanned_nodes)) // len(numa_map) if total_host_cap > 0 else 0
                cap_scope = f"spanned_numa({len(spanned_nodes)}/{len(numa_map)})"
            else:
                cap = total_host_cap
                cap_scope = "host"

            if cap > 0:
                limit = int(cap * max_ratio)
                ok = 0 < mem_req <= limit
                checks.append(
                    {
                        "rule": f"memory_budget_within_{int(max_ratio * 100)}pct_ram",
                        "passed": ok,
                        "detail": f"requested={mem_req}B <= limit={limit}B ({cap_scope}={cap}B)"
                        if ok
                        else f"OOM/remote-NUMA swap hazard: requested={mem_req}B exceeds {limit}B ({cap_scope}={cap}B)",
                    }
                )

        if "thread_count" in resource_guards:
            th_req = int(resource_guards["thread_count"])
            max_th_ratio = float(resource_guards.get("max_threads_per_cpu_ratio", 2.0))
            if resource_guards.get("allowed_cpus_override"):
                cpu_base = int(resource_guards["allowed_cpus_override"])
            elif req_cores:
                cpu_base = len(set(req_cores))
            else:
                cpu_base = cpu_cnt
            th_limit = max(1, int(cpu_base * max_th_ratio))
            ok = 0 < th_req <= th_limit
            checks.append(
                {
                    "rule": "thread_pool_oversubscription_guard",
                    "passed": ok,
                    "detail": f"threads={th_req} <= limit={th_limit} (cpus={cpu_base})"
                    if ok
                    else f"context-switch storm hazard: threads={th_req} > limit={th_limit} (pinned/allowed cpus={cpu_base})",
                }
            )

        checks.extend(cpulist_checks)

    return checks


def run_tier2_audit(
    surface: str,
    expect: dict[str, Any],
    binary: Path | None = None,
    asm_file: Path | None = None,
    symbol: str | None = None,
    baseline_binary: Path | None = None,
    baseline_asm: Path | None = None,
    opt_log: Path | None = None,
    build_log: Path | None = None,
    preload_env: str | None = None,
    extra_symbols: list[str] | None = None,
    allow_cmd_probes: bool = False,
) -> dict[str, Any]:
    if surface not in VALID_SURFACES:
        raise ValueError(f"unsupported surface: {surface}")

    for label, p_arg in (
        ("binary", binary),
        ("asm-file", asm_file),
        ("baseline-binary", baseline_binary),
        ("baseline-asm", baseline_asm),
        ("opt-log", opt_log),
        ("build-log", build_log),
    ):
        if p_arg is not None and not p_arg.is_file():
            raise FileNotFoundError(f"{label} not found: {p_arg}")

    # Merge --symbol, --extra-symbol, and expect["target_symbols"] without breaking single-symbol callers
    target_symbols: list[str | None] = []
    for raw_s in [
        symbol,
        *(extra_symbols or []),
        *(expect.get("target_symbols") if isinstance(expect.get("target_symbols"), list) else []),
    ]:
        if raw_s is not None and str(raw_s).strip() and str(raw_s).strip() not in target_symbols:
            target_symbols.append(str(raw_s).strip())
    if not target_symbols:
        target_symbols = [None]

    all_checks: list[dict[str, Any]] = []
    binary_metrics: dict[str, Any] | None = None
    per_symbol_metrics: dict[str, dict[str, Any]] = {}
    identity: dict[str, Any] = {}

    has_binary_checks_dict = isinstance(expect.get("binary_checks"), dict)
    has_compiler_checks_dict = isinstance(expect.get("compiler_checks"), dict)
    needs_asm_evidence = (
        surface == "code"
        or (surface in ("compiler", "hybrid") and has_binary_checks_dict)
        or (surface == "compiler" and not has_compiler_checks_dict)
    )
    run_asm = surface in ("code", "compiler") or (
        surface == "hybrid"
        and (has_binary_checks_dict or ((binary is not None or asm_file is not None) and bool(target_symbols[0] or asm_file)))
    )
    if run_asm and (binary is not None or asm_file is not None):
        if binary is not None:
            identity = extract_elf_identity(binary)
        else:
            assert asm_file is not None
            identity = {"path": str(asm_file), "sha256": None}

        remarks = (
            parse_compiler_opt_log(opt_log.read_text(encoding="utf-8", errors="replace"))
            if (opt_log and opt_log.is_file())
            else None
        )
        multi_sym = len(target_symbols) > 1
        for cur_sym in target_symbols:
            exact_sliced = False
            if binary is not None:
                asm_raw, exact_sliced = disassemble_symbol(binary, cur_sym)
            else:
                assert asm_file is not None
                asm_raw = asm_file.read_text(encoding="utf-8", errors="replace")
            sliced = asm_raw if (exact_sliced or not cur_sym) else slice_symbol_block(asm_raw, cur_sym)
            metrics = analyze_instructions(sliced)

            base_metrics = None
            if baseline_binary and baseline_binary.is_file():
                b_raw, b_exact = disassemble_symbol(baseline_binary, cur_sym)
                base_metrics = analyze_instructions(b_raw if (b_exact or not cur_sym) else slice_symbol_block(b_raw, cur_sym))
            elif baseline_asm and baseline_asm.is_file():
                b_raw = baseline_asm.read_text(encoding="utf-8", errors="replace")
                base_metrics = analyze_instructions(slice_symbol_block(b_raw, cur_sym) if cur_sym else b_raw)

            asm_expect = expect["binary_checks"] if has_binary_checks_dict else (
                {} if (surface == "compiler" and has_compiler_checks_dict and base_metrics is not None) else expect
            )
            if has_binary_checks_dict or surface == "code" or base_metrics is not None or not has_compiler_checks_dict:
                _, asm_checks = evaluate_expectations(metrics, asm_expect, base_metrics, remarks)
                if multi_sym and cur_sym:
                    asm_checks = [{**c, "rule": f"[{cur_sym}]{c['rule']}"} for c in asm_checks]
                all_checks.extend(asm_checks)
            metrics.pop("_normalized_lines", None)
            if binary_metrics is None:
                binary_metrics = metrics
            if cur_sym:
                per_symbol_metrics[cur_sym] = metrics
    elif surface == "code":
        raise ValueError("--surface code requires --binary or --asm-file")
    elif needs_asm_evidence:
        all_checks.append(
            {
                "rule": "binary_or_asm_evidence_present",
                "passed": False,
                "detail": "binary_checks / compiler codegen verification requires --binary or --asm-file",
            }
        )

    if surface in ("compiler", "hybrid") and has_compiler_checks_dict:
        all_checks.extend(evaluate_compiler_checks(expect["compiler_checks"], binary=binary, build_log=build_log))

    if surface in ("lib-swap", "hybrid"):
        lib_spec = expect.get("lib_checks") if isinstance(expect.get("lib_checks"), dict) else (expect if surface == "lib-swap" else None)
        if lib_spec is not None:
            all_checks.extend(evaluate_lib_swap_checks(lib_spec, binary=binary, preload_env=preload_env))

    eff_list = list(expect.get("effective_checks") or [])
    func_probe = expect.get("functional_probe")
    if isinstance(func_probe, dict) and func_probe.get("cmd"):
        eff_list.append(
            {
                "name": str(func_probe.get("name") or "functional_probe"),
                "source": "cmd",
                "cmd": str(func_probe["cmd"]),
                "op": str(func_probe.get("op", "contains")),
                "expected": func_probe.get("expected", ""),
            }
        )
    res_guards = expect.get("resource_guards") or {}
    if surface in ("app-config", "os-param", "hw-param", "hybrid") or eff_list or res_guards:
        all_checks.extend(
            evaluate_effective_and_resource_checks(eff_list, res_guards, allow_cmd_probes=allow_cmd_probes)
        )

    if not all_checks:
        all_checks.append(
            {
                "rule": "non_empty_tier2_contract",
                "passed": False,
                "detail": f"no Tier-2 checks configured in expect-json for surface={surface}",
            }
        )

    verdict = "pass" if all(c["passed"] for c in all_checks) else "fail"
    out_report: dict[str, Any] = {
        "schema_version": 1,
        "surface": surface,
        "verdict": verdict,
        "symbol": symbol or target_symbols[0],
        "symbols": [s for s in target_symbols if s],
        "artifact": identity,
        "metrics": binary_metrics,
        "checks": all_checks,
    }
    if len(per_symbol_metrics) > 1:
        out_report["per_symbol_metrics"] = per_symbol_metrics
    return out_report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--surface", choices=VALID_SURFACES, default="code")
    parser.add_argument("--expect-json", required=True, type=Path, help="JSON contract for surface-specific Tier-2 verification")
    parser.add_argument("--binary", type=Path, help="Optional compiled ELF binary / shared library")
    parser.add_argument("--asm-file", type=Path, help="Optional .s/.asm text file for offline codegen checks")
    parser.add_argument("--symbol", help="Primary target function symbol (for code/compiler surfaces)")
    parser.add_argument("--extra-symbol", action="append", default=[], help="Additional paired function symbol(s) to audit simultaneously")
    parser.add_argument("--baseline-binary", type=Path)
    parser.add_argument("--baseline-asm", type=Path)
    parser.add_argument("--opt-log", type=Path, help="Compiler optimization remark log")
    parser.add_argument("--build-log", type=Path, help="Build output log / compile_commands.json for compiler flag audit")
    parser.add_argument("--preload-env", help="Explicit LD_PRELOAD value for lib-swap preload audit")
    parser.add_argument("--allow-cmd-probes", action="store_true", help="Explicitly authorize executing shell commands from reviewed expect-json source=cmd / functional_probe entries")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)

    try:
        if not args.expect_json.is_file():
            raise FileNotFoundError(f"expect-json not found: {args.expect_json}")
        expect = json.loads(args.expect_json.read_text(encoding="utf-8"))
        report = run_tier2_audit(
            surface=args.surface,
            expect=expect,
            binary=args.binary,
            asm_file=args.asm_file,
            symbol=args.symbol,
            extra_symbols=args.extra_symbol,
            baseline_binary=args.baseline_binary,
            baseline_asm=args.baseline_asm,
            opt_log=args.opt_log,
            build_log=args.build_log,
            preload_env=args.preload_env,
            allow_cmd_probes=args.allow_cmd_probes,
        )
        payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(payload, encoding="utf-8")
        print(payload, end="")
        return 0 if report["verdict"] == "pass" else 2
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
