#!/usr/bin/env python3
"""Tier-3 result-binding verifier and exclusive AB/BA alternating paired benchmark evaluator."""

from __future__ import annotations

import argparse
import fnmatch
import json
import math
from pathlib import Path
import re
import shlex
import statistics
import subprocess
import sys
from typing import Any

from audit_arm_binary import extract_elf_identity, sha256_file
from lease_manager import (
    ExclusiveLease,
    detect_machine_fingerprint,
    resolve_run_dir,
    restore_and_verify_snapshot,
    run_owned_command,
)


DEFAULT_PROTECTED_GLOBS = (
    "test/*",
    "tests/*",
    "*/test/*",
    "*/tests/*",
    "bench/*",
    "benchmark/*",
    "benchmarks/*",
    "*_test.*",
    "test_*.*",
    "benchmark_*.*",
    "bench*.*",
    "*/bench*.*",
    "*bench*.*",
    "conftest.py",
    "*/conftest.py",
    "sitecustomize.py",
    "*/sitecustomize.py",
)

INTERNAL_SLOT_ARTIFACT_NAMES = frozenset(
    {
        "tier2.json",
        "tier3.json",
        "tier2_audit.json",
        "tier3_eval.json",
    }
)

TIME_UNIT_TO_NS = {
    "ns": 1.0,
    "nsec": 1.0,
    "us": 1_000.0,
    "usec": 1_000.0,
    "µs": 1_000.0,
    "ms": 1_000_000.0,
    "msec": 1_000_000.0,
    "s": 1_000_000_000.0,
    "sec": 1_000_000_000.0,
}

METRIC_PATTERNS = (
    # Explicit SCORE / METRIC / TIME / LATENCY / THROUGHPUT lines
    re.compile(
        r"(?:SCORE|METRIC|LATENCY|TIME|ELAPSED|THROUGHPUT|QPS|OPS|GBPS|GFLOPS)\s*[:=]\s*([+-]?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)\s*(ns|nsec|us|usec|µs|ms|msec|s|sec)?",
        re.I,
    ),
    # Generic value + time unit (compatible with alternating-ab-protocol)
    re.compile(r"\b([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)\s*(ns|nsec|us|usec|µs|ms|msec|s|sec)\b"),
)


def git_tree_identity(
    worktree: Path,
    parent_sha: str | None = None,
    forbid_ancestor_sha: str | None = None,
) -> dict[str, Any]:
    import hashlib

    rev_res = subprocess.run(
        ["git", "-C", str(worktree), "rev-parse", "HEAD"], capture_output=True, text=True, check=False
    )
    if rev_res.returncode != 0 or not rev_res.stdout.strip():
        return {
            "is_git": False,
            "worktree": str(worktree),
            "head_sha": None,
            "parent_sha": parent_sha,
            "modified_files": [],
            "untracked_files": [],
            "contaminated_by_accepted_parent": False,
            "patch_sha256": hashlib.sha256(str(worktree).encode("utf-8")).hexdigest(),
        }
    head = rev_res.stdout.strip()
    diff_base = parent_sha if (parent_sha and not str(parent_sha).startswith("snapshot:")) else head
    changed_res = subprocess.run(
        ["git", "-C", str(worktree), "diff", "--name-only", diff_base],
        capture_output=True,
        text=True,
        check=False,
    )
    tracked_changed = [line.strip() for line in changed_res.stdout.splitlines() if line.strip()]

    untracked_res = subprocess.run(
        ["git", "-C", str(worktree), "ls-files", "--others", "--exclude-standard"],
        capture_output=True,
        text=True,
        check=False,
    )
    untracked = []
    for raw_u in untracked_res.stdout.splitlines():
        rel_u = raw_u.strip()
        if not rel_u:
            continue
        # Exclude only root-level internal `.evo_*` / `tier2*.json` audit files; never exclude subdirs like tests/
        if "/" not in rel_u and "\\" not in rel_u:
            if rel_u.startswith(".evo_") or rel_u in INTERNAL_SLOT_ARTIFACT_NAMES:
                continue
        untracked.append(rel_u)

    changed = list(dict.fromkeys([*tracked_changed, *untracked]))
    diff_patch = subprocess.run(
        ["git", "-C", str(worktree), "diff", diff_base], capture_output=True, text=True, check=False
    ).stdout
    h_patch = hashlib.sha256(diff_patch.encode("utf-8", errors="replace"))
    for rel_u in sorted(untracked):
        h_patch.update(f"\0UNTRACKED:{rel_u}\0".encode("utf-8", errors="replace"))
        up = worktree / rel_u
        if up.is_file():
            try:
                h_patch.update(up.read_bytes()[:65536])
            except OSError:
                pass

    contaminated = False
    if (
        forbid_ancestor_sha
        and not str(forbid_ancestor_sha).startswith("snapshot:")
        and forbid_ancestor_sha != diff_base
    ):
        anc_res = subprocess.run(
            ["git", "-C", str(worktree), "merge-base", "--is-ancestor", forbid_ancestor_sha, "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        contaminated = anc_res.returncode == 0

    dirty_tracked = (
        subprocess.run(["git", "-C", str(worktree), "diff", "--quiet", "HEAD"], capture_output=True, check=False).returncode != 0
        or subprocess.run(["git", "-C", str(worktree), "diff", "--cached", "--quiet", "HEAD"], capture_output=True, check=False).returncode != 0
    )
    dirty_untracked = any(not is_untracked_build_artifact(worktree, rel_u) for rel_u in untracked)

    return {
        "is_git": True,
        "worktree": str(worktree),
        "head_sha": head,
        "parent_sha": diff_base,
        "tracked_changed": tracked_changed,
        "modified_files": changed,
        "untracked_files": untracked,
        "dirty_worktree": bool(dirty_tracked or dirty_untracked),
        "contaminated_by_accepted_parent": contaminated,
        "patch_sha256": h_patch.hexdigest(),
    }


SOURCE_SCRIPT_EXTS = {
    ".py",
    ".sh",
    ".bash",
    ".zsh",
    ".pl",
    ".rb",
    ".js",
    ".mjs",
    ".ts",
    ".c",
    ".cc",
    ".cpp",
    ".cxx",
    ".h",
    ".hh",
    ".hpp",
    ".s",
    ".asm",
    ".rs",
    ".go",
    ".lua",
    ".mk",
    ".cmake",
    ".yaml",
    ".yml",
    ".json",
    ".toml",
    ".ini",
    ".cfg",
    ".conf",
}
BUILD_ARTIFACT_EXTS = {".o", ".lo", ".la", ".so", ".a", ".dylib", ".out", ".exe", ".pyc"}


def is_untracked_build_artifact(worktree: Path | None, rel_path: str) -> bool:
    """Return True if an untracked file is a compiled binary or libtool wrapper, not a source/script harness."""
    ext = Path(rel_path).suffix.lower()
    if ext in SOURCE_SCRIPT_EXTS:
        return False
    if ext in BUILD_ARTIFACT_EXTS:
        return True
    if worktree is None:
        return False
    fp = worktree / rel_path
    if not fp.is_file():
        return False
    try:
        head = fp.read_bytes()[:1024]
    except OSError:
        return False
    if head.startswith((b"\x7fELF", b"\xfe\xed\xfa", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"!<arch>\n")):
        return True
    if b"Generated by libtool" in head or b"libtool_install_magic" in head:
        return True
    return False


def extract_command_protected_files(commands: list[str | None], repo_root: Path | None = None) -> set[str]:
    """Extract repository-relative script/binary entrypoints referenced by test_cmd/bench_cmd."""
    protected: set[str] = set()
    root_res = repo_root.resolve() if (repo_root and repo_root.is_dir()) else None
    script_exts = {".py", ".sh", ".bash", ".zsh", ".pl", ".rb", ".js", ".mjs", ".ts", ".c", ".cc", ".cpp", ".out"}

    for cmd in commands:
        if not cmd:
            continue
        try:
            tokens = shlex.split(cmd)
        except ValueError:
            tokens = cmd.split()
        for raw_tok in tokens:
            tok = raw_tok.strip().strip("\"'")
            if not tok or tok.startswith("-") or tok in ("&&", "||", ";", "|", ">", ">>", "<", "2>&1"):
                continue
            if "=" in tok and not tok.startswith(("./", "/")):
                _, _, rhs = tok.partition("=")
                tok = rhs.strip().strip("\"'")
                if not tok:
                    continue
            norm_tok = tok.replace("\\", "/")
            if norm_tok.startswith("./"):
                norm_tok = norm_tok[2:]
            if root_res is not None:
                cand = Path(tok)
                resolved = cand.resolve() if cand.is_absolute() else (root_res / norm_tok).resolve()
                try:
                    rel = resolved.relative_to(root_res).as_posix()
                    if rel and rel != "." and resolved.exists():
                        protected.add(rel)
                        continue
                except ValueError:
                    pass
            p_tok = Path(norm_tok)
            if p_tok.suffix.lower() in script_exts or "/" in norm_tok:
                if not norm_tok.startswith("/"):
                    protected.add(norm_tok.lstrip("./"))
    return protected


def check_patch_fairness(
    modified_files: list[str],
    protected_globs: tuple[str, ...] = DEFAULT_PROTECTED_GLOBS,
    extra_protected_files: set[str] | list[str] | None = None,
    untracked_files: set[str] | list[str] | None = None,
    worktree: Path | None = None,
    tracked_changed: set[str] | list[str] | None = None,
) -> dict[str, Any]:
    extra_norm = {str(p).replace("\\", "/").lstrip("./") for p in (extra_protected_files or []) if str(p).strip()}
    untracked_norm = {str(p).replace("\\", "/").lstrip("./") for p in (untracked_files or []) if str(p).strip()}
    tracked_changed_norm = {str(p).replace("\\", "/").lstrip("./") for p in (tracked_changed or []) if str(p).strip()}
    violated: list[str] = []
    ignored_build_artifacts: list[str] = []
    for rel in modified_files:
        norm = rel.replace("\\", "/").lstrip("./")
        base = Path(norm).name
        is_protected = norm in extra_norm or any(
            fnmatch.fnmatch(norm, g) or fnmatch.fnmatch(base, g) for g in protected_globs
        )
        if is_protected:
            if norm in untracked_norm and norm not in tracked_changed_norm and is_untracked_build_artifact(worktree, norm):
                ignored_build_artifacts.append(norm)
                continue
            violated.append(norm)
    return {
        "fair": len(violated) == 0,
        "harness_modified": len(violated) > 0,
        "violated_files": violated,
        "protected_command_files": sorted(extra_norm),
        "ignored_build_artifacts": sorted(ignored_build_artifacts),
    }


def parse_metric_value(output: str, metric_regex: str | None = None, direction: str = "lower") -> float:
    """Extract positive finite scalar metric from benchmark stdout; fail-closed on missing/non-positive."""
    if metric_regex:
        m = re.search(metric_regex, output, re.M)
        if not m:
            raise ValueError(f"custom metric regex {metric_regex!r} did not match output")
        val = float(m.group(1))
        unit = (m.group(2).lower() if m.lastindex and m.lastindex >= 2 and m.group(2) else None)
        if unit in TIME_UNIT_TO_NS and direction == "lower":
            val *= TIME_UNIT_TO_NS[unit]
    else:
        val = None
        for pat in METRIC_PATTERNS:
            m = pat.search(output)
            if m:
                raw_v = float(m.group(1))
                unit = m.group(2) if (m.lastindex and m.lastindex >= 2) else None
                if unit and unit.lower() in TIME_UNIT_TO_NS and direction == "lower":
                    raw_v *= TIME_UNIT_TO_NS[unit.lower()]
                val = raw_v
                break
        if val is None:
            raise ValueError("no parseable benchmark metric found in stdout")

    if not math.isfinite(val) or val <= 0.0:
        raise ValueError(f"invalid non-positive benchmark metric: {val}")
    return val


def _is_strictly_monotonic(seq: list[float]) -> bool:
    if len(seq) < 5:
        return False
    inc = all(seq[i] < seq[i + 1] for i in range(len(seq) - 1))
    dec = all(seq[i] > seq[i + 1] for i in range(len(seq) - 1))
    # Only flag drift if overall span across sequence exceeds 3%
    span = abs(seq[-1] - seq[0]) / max(1e-12, abs(seq[0]))
    return (inc or dec) and span > 0.03


def run_alternating_ab_ba(
    base_cmd: str,
    base_cwd: Path,
    cand_cmd: str,
    cand_cwd: Path,
    pairs: int,
    warmup: int,
    cores: str,
    numa_node: str | None,
    direction: str,
    metric_regex: str | None,
    timeout_sec: int,
    base_env: dict[str, str] | None = None,
    cand_env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Run true AB/BA dual-order alternating pairs (pair 0: A->B, pair 1: B->A, ...) under exclusive lease."""
    if pairs < 3:
        raise ValueError("pairs must be >= 3")
    if direction not in ("lower", "higher"):
        raise ValueError("direction must be 'lower' or 'higher'")

    for _ in range(max(0, warmup)):
        r_wa = run_owned_command(base_cmd, base_cwd, cores=cores, numa_node=numa_node, timeout_sec=timeout_sec, env_overrides=base_env)
        r_wb = run_owned_command(cand_cmd, cand_cwd, cores=cores, numa_node=numa_node, timeout_sec=timeout_sec, env_overrides=cand_env)
        if r_wa["exit_code"] != 0 or r_wb["exit_code"] != 0:
            raise RuntimeError("warmup benchmark command exited non-zero")

    base_samples: list[float] = []
    cand_samples: list[float] = []
    speedup_ratios: list[float] = []
    pair_orders: list[str] = []

    for idx in range(pairs):
        order = "AB" if idx % 2 == 0 else "BA"
        pair_orders.append(order)
        if order == "AB":
            ra = run_owned_command(base_cmd, base_cwd, cores=cores, numa_node=numa_node, timeout_sec=timeout_sec, env_overrides=base_env)
            rb = run_owned_command(cand_cmd, cand_cwd, cores=cores, numa_node=numa_node, timeout_sec=timeout_sec, env_overrides=cand_env)
        else:
            rb = run_owned_command(cand_cmd, cand_cwd, cores=cores, numa_node=numa_node, timeout_sec=timeout_sec, env_overrides=cand_env)
            ra = run_owned_command(base_cmd, base_cwd, cores=cores, numa_node=numa_node, timeout_sec=timeout_sec, env_overrides=base_env)

        if ra["exit_code"] != 0:
            raise RuntimeError(f"baseline benchmark failed in pair {idx}: {ra['stderr'][:300]}")
        if rb["exit_code"] != 0:
            raise RuntimeError(f"candidate benchmark failed in pair {idx}: {rb['stderr'][:300]}")

        va = parse_metric_value(ra["stdout"], metric_regex=metric_regex, direction=direction)
        vb = parse_metric_value(rb["stdout"], metric_regex=metric_regex, direction=direction)
        base_samples.append(va)
        cand_samples.append(vb)
        ratio = (va / vb) if direction == "lower" else (vb / va)
        speedup_ratios.append(ratio)

    base_mean = statistics.mean(base_samples)
    cand_mean = statistics.mean(cand_samples)
    base_sd = statistics.stdev(base_samples) if len(base_samples) > 1 else 0.0
    base_cv_pct = (base_sd * 100.0 / base_mean) if base_mean > 0 else 0.0

    # Forward-order (AB) vs Reverse-order (BA) separate gain consistency check (from openPangu-aoa!)
    ab_ratios = [r for r, o in zip(speedup_ratios, pair_orders) if o == "AB"]
    ba_ratios = [r for r, o in zip(speedup_ratios, pair_orders) if o == "BA"]
    overall_speedup = (base_mean / cand_mean) if direction == "lower" else (cand_mean / base_mean)
    gain_pct = (overall_speedup - 1.0) * 100.0
    ab_gain_pct = (statistics.mean(ab_ratios) - 1.0) * 100.0 if ab_ratios else gain_pct
    ba_gain_pct = (statistics.mean(ba_ratios) - 1.0) * 100.0 if ba_ratios else gain_pct

    wins = sum(1 for r in speedup_ratios if r > 1.001)
    losses = sum(1 for r in speedup_ratios if r < 0.999)
    drift_suspected = _is_strictly_monotonic(speedup_ratios)
    cv_ok = base_cv_pct <= 5.0
    dual_order_consistent = (ab_gain_pct > 0 and ba_gain_pct > 0) or (ab_gain_pct < 0 and ba_gain_pct < 0)

    return {
        "pairs": pairs,
        "direction": direction,
        "pair_orders": pair_orders,
        "baseline_samples": [round(x, 6) for x in base_samples],
        "candidate_samples": [round(x, 6) for x in cand_samples],
        "speedup_ratios": [round(x, 6) for x in speedup_ratios],
        "baseline_mean": round(base_mean, 6),
        "baseline_median": round(statistics.median(base_samples), 6),
        "candidate_mean": round(cand_mean, 6),
        "candidate_median": round(statistics.median(cand_samples), 6),
        "baseline_cv_pct": round(base_cv_pct, 3),
        "speedup": round(overall_speedup, 6),
        "gain_pct": round(gain_pct, 3),
        "forward_ab_gain_pct": round(ab_gain_pct, 3),
        "reverse_ba_gain_pct": round(ba_gain_pct, 3),
        "pair_wins": wins,
        "pair_losses": losses,
        "health": {
            "cv_within_5pct": cv_ok,
            "monotonic_drift_suspected": drift_suspected,
            "dual_order_consistent": dual_order_consistent,
            "directional_majority": wins >= math.ceil(pairs * 0.8) or losses >= math.ceil(pairs * 0.8),
        },
    }


def _parse_kv_envs(items: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in items or []:
        if "=" not in item:
            raise ValueError(f"env override must be KEY=VAL, got {item!r}")
        k, _, v = item.partition("=")
        out[k.strip()] = v
    return out


def run_stateful_aba_roundtrip(
    bench_cmd: str,
    test_cmd: str,
    cwd: Path,
    apply_cand_cmd: str,
    restore_base_cmd: str | None,
    baseline_snapshot: Path | None,
    pairs: int,
    warmup: int,
    cores: str,
    numa_node: str | None,
    direction: str,
    metric_regex: str | None,
    timeout_sec: int,
    max_aba_drift_pct: float = 5.0,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None]:
    """Stateful A1 -> Apply(B) + Health -> B -> Restore(A2) + Zero-Drift Readback -> A2 round-trip evaluator."""
    if pairs < 3:
        raise ValueError("pairs must be >= 3")
    if baseline_snapshot is None and not restore_base_cmd:
        raise ValueError("stateful A->B->A requires --baseline-snapshot or --restore-base-cmd for verified rollback")
    if baseline_snapshot is not None and not baseline_snapshot.is_file():
        raise FileNotFoundError(f"baseline snapshot not found: {baseline_snapshot}")

    def _sample_n(n_runs: int, env_ov: dict[str, str] | None = None) -> list[float]:
        for _ in range(max(0, warmup)):
            rw = run_owned_command(bench_cmd, cwd, cores=cores, numa_node=numa_node, timeout_sec=timeout_sec, env_overrides=env_ov)
            if rw["exit_code"] != 0:
                raise RuntimeError(f"stateful warmup failed: {rw['stderr'][:240]}")
        vals: list[float] = []
        for i in range(n_runs):
            rr = run_owned_command(bench_cmd, cwd, cores=cores, numa_node=numa_node, timeout_sec=timeout_sec, env_overrides=env_ov)
            if rr["exit_code"] != 0:
                raise RuntimeError(f"stateful sample {i} failed: {rr['stderr'][:240]}")
            vals.append(parse_metric_value(rr["stdout"], metric_regex=metric_regex, direction=direction))
        return vals

    def _do_restore() -> dict[str, Any] | None:
        snap_rep = None
        if restore_base_cmd:
            r_rest = run_owned_command(restore_base_cmd, cwd, cores=cores, numa_node=numa_node, timeout_sec=timeout_sec)
            if r_rest["exit_code"] != 0:
                raise RuntimeError(f"restore-base-cmd failed: {r_rest['stderr'][:240]}")
        if baseline_snapshot is not None:
            if not baseline_snapshot.is_file():
                raise FileNotFoundError(f"baseline snapshot not found: {baseline_snapshot}")
            snap_rep = restore_and_verify_snapshot(baseline_snapshot, verify_only=False)
            if not snap_rep["drift_free"]:
                raise RuntimeError(f"snapshot rollback left residual state drift: {snap_rep['drifts'][:3]}")
        return snap_rep

    # Pre-A1 baseline restore & verification: guarantee clean state A even if Tier-2 left candidate B applied
    _do_restore()

    # Phase A1: initial verified baseline state
    a1_samples = _sample_n(pairs)

    corr_info: dict[str, Any] = {"passed": False, "exit_code": -1, "duration_sec": 0.0}
    b_samples: list[float] = []
    restore_report: dict[str, Any] | None = None
    restored_cleanly = False
    try:
        r_app = run_owned_command(apply_cand_cmd, cwd, cores=cores, numa_node=numa_node, timeout_sec=timeout_sec)
        if r_app["exit_code"] != 0:
            corr_info = {
                "passed": False,
                "exit_code": r_app["exit_code"],
                "duration_sec": r_app["duration_sec"],
                "stderr_tail": f"apply-cand-cmd failed: {r_app['stderr'][-400:]}",
            }
            restore_report = _do_restore()
            restored_cleanly = True
            return corr_info, {}, restore_report

        r_test = run_owned_command(test_cmd, cwd, cores=cores, numa_node=numa_node, timeout_sec=timeout_sec)
        if r_test["exit_code"] != 0:
            corr_info = {
                "passed": False,
                "exit_code": r_test["exit_code"],
                "duration_sec": r_test["duration_sec"],
                "stderr_tail": r_test["stderr"][-500:],
            }
            restore_report = _do_restore()
            restored_cleanly = True
            return corr_info, {}, restore_report

        corr_info = {"passed": True, "exit_code": 0, "duration_sec": r_test["duration_sec"]}
        # Phase B: candidate live state
        b_samples = _sample_n(pairs)
        # Restore back to baseline A2
        restore_report = _do_restore()
        restored_cleanly = True
    finally:
        if not restored_cleanly:
            try:
                _do_restore()
            except Exception:
                pass

    # Phase A2: post-rollback baseline return verification
    a2_samples = _sample_n(pairs)
    a1_mean = statistics.mean(a1_samples)
    a2_mean = statistics.mean(a2_samples)
    b_mean = statistics.mean(b_samples)
    all_a = a1_samples + a2_samples
    base_mean = statistics.mean(all_a)
    base_sd = statistics.stdev(all_a) if len(all_a) > 1 else 0.0
    base_cv_pct = (base_sd * 100.0 / base_mean) if base_mean > 0 else 0.0

    aba_return_drift_pct = abs(a2_mean - a1_mean) * 100.0 / max(1e-12, a1_mean)
    aba_drift_ok = aba_return_drift_pct <= max_aba_drift_pct

    ab_ratios = [(a / b) if direction == "lower" else (b / a) for a, b in zip(a1_samples, b_samples)]
    ba_ratios = [(a / b) if direction == "lower" else (b / a) for a, b in zip(a2_samples, b_samples)]
    pair_ratios = [(((a1 + a2) / 2.0) / b) if direction == "lower" else (b / ((a1 + a2) / 2.0)) for a1, a2, b in zip(a1_samples, a2_samples, b_samples)]

    overall_speedup = (base_mean / b_mean) if direction == "lower" else (b_mean / base_mean)
    gain_pct = (overall_speedup - 1.0) * 100.0
    ab_gain_pct = (statistics.mean(ab_ratios) - 1.0) * 100.0
    ba_gain_pct = (statistics.mean(ba_ratios) - 1.0) * 100.0
    wins = sum(1 for r in pair_ratios if r > 1.001)
    losses = sum(1 for r in pair_ratios if r < 0.999)

    stats = {
        "protocol": "stateful_ABA_roundtrip",
        "pairs": pairs,
        "direction": direction,
        "a1_baseline_mean": round(a1_mean, 6),
        "a2_restored_mean": round(a2_mean, 6),
        "aba_return_drift_pct": round(aba_return_drift_pct, 3),
        "baseline_samples": [round(x, 6) for x in all_a],
        "candidate_samples": [round(x, 6) for x in b_samples],
        "speedup_ratios": [round(x, 6) for x in pair_ratios],
        "baseline_mean": round(base_mean, 6),
        "baseline_median": round(statistics.median(all_a), 6),
        "candidate_mean": round(b_mean, 6),
        "candidate_median": round(statistics.median(b_samples), 6),
        "baseline_cv_pct": round(base_cv_pct, 3),
        "speedup": round(overall_speedup, 6),
        "gain_pct": round(gain_pct, 3),
        "forward_ab_gain_pct": round(ab_gain_pct, 3),
        "reverse_ba_gain_pct": round(ba_gain_pct, 3),
        "pair_wins": wins,
        "pair_losses": losses,
        "health": {
            "cv_within_5pct": base_cv_pct <= 5.0 and aba_drift_ok,
            "monotonic_drift_suspected": not aba_drift_ok,
            "aba_return_drift_ok": aba_drift_ok,
            "dual_order_consistent": (ab_gain_pct > 0 and ba_gain_pct > 0) or (ab_gain_pct < 0 and ba_gain_pct < 0),
            "directional_majority": wins >= math.ceil(pairs * 0.8) or losses >= math.ceil(pairs * 0.8),
        },
    }
    return corr_info, stats, restore_report


def _git_clean_head(directory: Path) -> tuple[str | None, bool]:
    """Return `(head_sha, tracked_clean)` for a git directory, or `(None, True)` if non-git."""
    if not directory.is_dir():
        return None, False
    rev = subprocess.run(["git", "-C", str(directory), "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
    if rev.returncode != 0 or not rev.stdout.strip():
        return None, True
    diff_q = subprocess.run(["git", "-C", str(directory), "diff", "--quiet"], capture_output=True, check=False)
    cached_q = subprocess.run(
        ["git", "-C", str(directory), "diff", "--cached", "--quiet"], capture_output=True, check=False
    )
    return rev.stdout.strip(), (diff_q.returncode == 0 and cached_q.returncode == 0)


def _select_matching_base_dir(
    ledger: dict[str, Any],
    run_dir: Path,
    slot_dir: Path,
    expected_parent_sha: str | None,
) -> Path:
    """Auto-locate an already-built clean worktree/repo checked out at `expected_parent_sha`."""
    contract = ledger.get("contract") or {}
    default_proj = Path(contract.get("project_path", slot_dir)).resolve()
    if not expected_parent_sha or str(expected_parent_sha).startswith("snapshot:"):
        return default_proj

    candidates: list[Path] = []
    for raw_c in (
        ledger.get("accepted_base_dir"),
        ledger.get("initial_base_dir"),
        contract.get("project_path"),
    ):
        if raw_c:
            p = Path(str(raw_c)).resolve()
            if p not in candidates:
                candidates.append(p)
    wt_root = run_dir / "worktrees"
    if wt_root.is_dir():
        for sub in sorted(wt_root.iterdir()):
            if sub.is_dir() and sub.resolve() != slot_dir.resolve() and sub.resolve() not in candidates:
                candidates.append(sub.resolve())

    for cand in candidates:
        if cand.resolve() == slot_dir.resolve() or not cand.is_dir():
            continue
        head_sha, is_clean = _git_clean_head(cand)
        if head_sha == expected_parent_sha and is_clean:
            return cand
    return default_proj


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True, help="Run directory path or 'auto'")
    parser.add_argument("--slot-dir", required=True, type=Path)
    parser.add_argument("--base-dir", type=Path, help="Parent baseline directory (auto-resolves to clean tree at expected parent_sha)")
    parser.add_argument("--test-cmd", help="Full correctness test command (overrides ledger)")
    parser.add_argument("--base-bench-cmd", help="Baseline benchmark command (overrides ledger)")
    parser.add_argument("--cand-bench-cmd", help="Candidate benchmark command (defaults to base-bench-cmd in slot-dir)")
    parser.add_argument("--cand-binary", type=Path, help="Optional candidate binary for ELF Build-ID/SHA binding")
    parser.add_argument("--base-binary", type=Path, help="Optional baseline binary for ELF Build-ID/SHA binding")
    parser.add_argument("--base-env", action="append", default=[], help="Baseline KEY=VAL environment override (repeatable)")
    parser.add_argument("--cand-env", action="append", default=[], help="Candidate KEY=VAL environment override (repeatable, e.g. LD_PRELOAD, OMP_NUM_THREADS)")
    parser.add_argument("--stateful-aba", action="store_true", help="Use stateful A1 -> Apply(B) -> B -> Restore(A2) round-trip protocol for OS/HW/daemon tuning")
    parser.add_argument("--apply-cand-cmd", help="Command to apply stateful candidate config/OS/HW change")
    parser.add_argument("--restore-base-cmd", help="Command to restore baseline config/OS/HW state")
    parser.add_argument("--baseline-snapshot", type=Path, help="Snapshot JSON from lease_manager.py capture-snapshot for atomic rollback & zero-drift check")
    parser.add_argument("--max-aba-drift-pct", type=float, default=5.0, help="Maximum allowed A1 vs A2 baseline drift %% in stateful ABA mode")
    parser.add_argument("--role", choices=("inner_explore", "clean_student"), default=None, help="Slot role (auto-selects clean_student during STUDENT_CLEAN_REVERIFY)")
    parser.add_argument("--parent-sha", default=None, help="Explicit baseline parent SHA override")
    parser.add_argument("--tier2-json", type=Path, help="Optional Tier-2 audit JSON to bind into result_binding")
    parser.add_argument("--cores", default="0")
    parser.add_argument("--pairs", type=int, default=5)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--direction", choices=("lower", "higher"), default=None, help="Metric direction (defaults to evo-ledger.json contract.direction or 'lower')")
    parser.add_argument("--metric-regex", help="Optional regex with capture group 1 for metric value")
    parser.add_argument("--min-gain-pct", type=float, default=None, help="Minimum gain %% threshold (defaults to evo-ledger.json contract.min_gain_pct or 1.0)")
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)

    slot_dir = args.slot_dir.resolve()
    try:
        run_dir = resolve_run_dir(args.run_dir, project_hint=slot_dir)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    ledger_file = run_dir / "evo-ledger.json"
    ledger = json.loads(ledger_file.read_text(encoding="utf-8")) if ledger_file.is_file() else {}
    contract = ledger.get("contract") or {}
    rounds = ledger.get("rounds") or []
    cur_round = rounds[-1] if rounds else {}

    effective_role = args.role or (
        "clean_student" if ledger.get("state") == "STUDENT_CLEAN_REVERIFY" else "inner_explore"
    )
    if args.parent_sha is not None:
        parent_sha = args.parent_sha
    elif effective_role == "clean_student":
        parent_sha = cur_round.get("parent_sha") or ledger.get("initial_parent_sha")
    else:
        parent_sha = ledger.get("accepted_parent_sha")

    raw_forbid = cur_round.get("accepted_sha") or ledger.get("accepted_parent_sha")
    forbid_ancestor = (
        raw_forbid
        if (
            effective_role == "clean_student"
            and parent_sha
            and raw_forbid
            and parent_sha != raw_forbid
        )
        else None
    )

    base_dir = (
        args.base_dir.resolve()
        if args.base_dir is not None
        else _select_matching_base_dir(ledger, run_dir, slot_dir, parent_sha)
    )
    test_cmd = args.test_cmd or contract.get("test_cmd")
    base_bench_cmd = args.base_bench_cmd or contract.get("bench_cmd")
    cand_bench_cmd = args.cand_bench_cmd or base_bench_cmd
    direction = args.direction if args.direction is not None else str(contract.get("direction", "lower"))
    min_gain_pct = float(args.min_gain_pct) if args.min_gain_pct is not None else float(contract.get("min_gain_pct", 1.0))

    if not test_cmd or not base_bench_cmd:
        print("error: both test_cmd and bench_cmd are required (via args or evo-ledger.json)", file=sys.stderr)
        return 1

    contract_test_cmd = contract.get("test_cmd")
    contract_bench_cmd = contract.get("bench_cmd")
    matches_ledger_contract = bool(
        (not contract_test_cmd or test_cmd == contract_test_cmd)
        and (
            not contract_bench_cmd
            or (base_bench_cmd == contract_bench_cmd and cand_bench_cmd == contract_bench_cmd)
        )
    )

    def _emit_report(rep: dict[str, Any], exit_code: int) -> int:
        payload = json.dumps(rep, ensure_ascii=False, indent=2) + "\n"
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(payload, encoding="utf-8")
        if run_dir.is_dir():
            art_dir = run_dir / "artifacts"
            art_dir.mkdir(parents=True, exist_ok=True)
            r_tag = f"r{ledger.get('current_round', 0)}_{slot_dir.name}_{effective_role}_tier3.json"
            art_path = art_dir / r_tag
            if not args.out or args.out.resolve() != art_path.resolve():
                art_path.write_text(payload, encoding="utf-8")
        print(payload, end="")
        return exit_code

    try:
        if effective_role == "clean_student" and not matches_ledger_contract:
            return _emit_report(
                {
                    "schema_version": 1,
                    "verdict": "invalid",
                    "reason": "clean_student must evaluate using frozen ledger contract test_cmd and bench_cmd without custom benchmark overrides",
                    "commands_used": {
                        "test_cmd": test_cmd,
                        "base_bench_cmd": base_bench_cmd,
                        "cand_bench_cmd": cand_bench_cmd,
                        "matches_ledger_contract": False,
                    },
                },
                3,
            )

        tier2_binding = None
        if args.tier2_json is not None:
            if not args.tier2_json.is_file():
                raise FileNotFoundError(f"tier2-json not found: {args.tier2_json}")
            t2_doc = json.loads(args.tier2_json.read_text(encoding="utf-8"))
            tier2_binding = {
                "path": str(args.tier2_json.resolve()),
                "sha256": sha256_file(args.tier2_json),
                "verdict": t2_doc.get("verdict"),
                "surface": t2_doc.get("surface"),
            }
            if t2_doc.get("verdict") != "pass":
                return _emit_report(
                    {
                        "schema_version": 1,
                        "verdict": "invalid",
                        "reason": f"Tier-2 gate did not pass (verdict={t2_doc.get('verdict')!r}); refusing Tier-3 benchmark",
                        "result_binding": {"tier2_binding": tier2_binding},
                    },
                    2,
                )

        git_id = git_tree_identity(slot_dir, parent_sha, forbid_ancestor_sha=forbid_ancestor)

        # P0 baseline commit parity guard: prevent benchmarking Round 2+ against un-updated Round 0 project_path!
        if (
            not args.stateful_aba
            and git_id["is_git"]
            and parent_sha
            and not str(parent_sha).startswith("snapshot:")
        ):
            base_head, base_clean = _git_clean_head(base_dir)
            if base_head != parent_sha:
                return _emit_report(
                    {
                        "schema_version": 1,
                        "verdict": "invalid",
                        "reason": (
                            f"baseline directory {base_dir} is at HEAD={base_head or 'non-git'}, "
                            f"expected parent_sha={parent_sha}; pass --base-dir pointing to a built worktree at {str(parent_sha)[:12]}"
                        ),
                        "git_identity": git_id,
                    },
                    3,
                )
            if base_dir.resolve() != slot_dir.resolve() and not base_clean:
                return _emit_report(
                    {
                        "schema_version": 1,
                        "verdict": "invalid",
                        "reason": f"baseline directory {base_dir} has uncommitted tracked modifications polluting AB/BA baseline",
                        "git_identity": git_id,
                    },
                    3,
                )

        cmd_protected = extract_command_protected_files(
            [contract_test_cmd, contract_bench_cmd, test_cmd, base_bench_cmd, cand_bench_cmd],
            repo_root=slot_dir,
        )
        fairness = check_patch_fairness(
            git_id["modified_files"],
            extra_protected_files=cmd_protected,
            untracked_files=git_id.get("untracked_files"),
            worktree=slot_dir,
            tracked_changed=git_id.get("tracked_changed"),
        )
        if not fairness["fair"]:
            return _emit_report(
                {
                    "schema_version": 1,
                    "verdict": "invalid",
                    "reason": f"protected test/benchmark harness modified: {fairness['violated_files']}",
                    "git_identity": git_id,
                    "patch_fairness": fairness,
                },
                3,
            )

        base_env_map = _parse_kv_envs(args.base_env) or None
        cand_env_map = _parse_kv_envs(args.cand_env) or None
        restore_report = None

        lease = ExclusiveLease(run_dir / "leases")
        lease_rec = lease.acquire(owner=slot_dir.name, cores=args.cores, stateful=bool(args.stateful_aba))
        try:
            numa_node = lease_rec.get("numa_node")
            if args.stateful_aba:
                if not args.apply_cand_cmd:
                    raise ValueError("--stateful-aba requires --apply-cand-cmd")
                corr_info, ab_stats, restore_report = run_stateful_aba_roundtrip(
                    bench_cmd=base_bench_cmd,
                    test_cmd=test_cmd,
                    cwd=slot_dir,
                    apply_cand_cmd=args.apply_cand_cmd,
                    restore_base_cmd=args.restore_base_cmd,
                    baseline_snapshot=args.baseline_snapshot,
                    pairs=args.pairs,
                    warmup=args.warmup,
                    cores=args.cores,
                    numa_node=numa_node,
                    direction=direction,
                    metric_regex=args.metric_regex,
                    timeout_sec=args.timeout,
                    max_aba_drift_pct=args.max_aba_drift_pct,
                )
                if not corr_info["passed"]:
                    return _emit_report(
                        {
                            "schema_version": 1,
                            "verdict": "correctness_failed",
                            "correctness": corr_info,
                            "rollback_verification": restore_report,
                            "git_identity": git_id,
                            "patch_fairness": fairness,
                            "lease": lease_rec,
                        },
                        2,
                    )
            else:
                corr_exec = run_owned_command(
                    command=test_cmd,
                    cwd=slot_dir,
                    cores=args.cores,
                    numa_node=numa_node,
                    timeout_sec=args.timeout,
                    env_overrides=cand_env_map,
                )
                if corr_exec["exit_code"] != 0:
                    return _emit_report(
                        {
                            "schema_version": 1,
                            "verdict": "correctness_failed",
                            "correctness": {
                                "passed": False,
                                "exit_code": corr_exec["exit_code"],
                                "duration_sec": corr_exec["duration_sec"],
                                "stderr_tail": corr_exec["stderr"][-500:],
                            },
                            "git_identity": git_id,
                            "patch_fairness": fairness,
                            "lease": lease_rec,
                        },
                        2,
                    )
                corr_info = {
                    "passed": True,
                    "exit_code": 0,
                    "duration_sec": corr_exec["duration_sec"],
                }

                ab_stats = run_alternating_ab_ba(
                    base_cmd=base_bench_cmd,
                    base_cwd=base_dir,
                    cand_cmd=cand_bench_cmd,
                    cand_cwd=slot_dir,
                    pairs=args.pairs,
                    warmup=args.warmup,
                    cores=args.cores,
                    numa_node=numa_node,
                    direction=direction,
                    metric_regex=args.metric_regex,
                    timeout_sec=args.timeout,
                    base_env=base_env_map,
                    cand_env=cand_env_map,
                )
        finally:
            lease.release(owner=slot_dir.name)

        health = ab_stats["health"]
        gain = ab_stats["gain_pct"]
        if not health["cv_within_5pct"] or health["monotonic_drift_suspected"]:
            verdict = "inconclusive_noise"
        elif (
            gain >= min_gain_pct
            and ab_stats["forward_ab_gain_pct"] > 0
            and ab_stats["reverse_ba_gain_pct"] > 0
            and health["directional_majority"]
        ):
            verdict = "accepted"
        elif gain <= -0.5 and ab_stats["forward_ab_gain_pct"] < 0 and ab_stats["reverse_ba_gain_pct"] < 0:
            verdict = "regressed"
        else:
            verdict = "below_threshold"

        snap_binding = None
        if args.baseline_snapshot and args.baseline_snapshot.is_file():
            try:
                sdoc = json.loads(args.baseline_snapshot.read_text(encoding="utf-8"))
                snap_binding = {
                    "path": str(args.baseline_snapshot.resolve()),
                    "snapshot_id": sdoc.get("snapshot_id"),
                    "snapshot_sha256": sdoc.get("snapshot_sha256"),
                }
            except (OSError, ValueError):
                snap_binding = {"path": str(args.baseline_snapshot.resolve()), "snapshot_sha256": None}

        active_card = ledger.get("active_rsi_card") or {}
        binding = {
            "role": effective_role,
            "round": ledger.get("current_round"),
            "card_id": active_card.get("card_id") if effective_role == "clean_student" else None,
            "card_revision": active_card.get("revision") if effective_role == "clean_student" else None,
            "baseline_dir": str(base_dir),
            "baseline_snapshot": snap_binding,
            "commands_used": {
                "test_cmd": test_cmd,
                "base_bench_cmd": base_bench_cmd,
                "cand_bench_cmd": cand_bench_cmd,
                "matches_ledger_contract": matches_ledger_contract,
            },
            "machine": detect_machine_fingerprint(),
            "git": git_id,
            "tier2_binding": tier2_binding,
            "candidate_binary": extract_elf_identity(args.cand_binary) if (args.cand_binary and args.cand_binary.is_file()) else None,
            "baseline_binary": extract_elf_identity(args.base_binary) if (args.base_binary and args.base_binary.is_file()) else None,
        }
        report = {
            "schema_version": 1,
            "verdict": verdict,
            "correctness": corr_info,
            "paired_benchmark": ab_stats,
            "rollback_verification": restore_report,
            "patch_fairness": fairness,
            "result_binding": binding,
            "lease": lease_rec,
        }
        return _emit_report(report, 0 if verdict == "accepted" else 2)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
