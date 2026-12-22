#!/usr/bin/env python3
"""Cross-platform Kunpeng RSI (Evolving Agent Teams) outer-loop Harness & CLI controller.

Replaces EAT's Linux/Claude-only Bash scripts (`launch_stateless.sh`, `launch_team.sh`, `verify_iter.py`)
with a unified, multi-platform Python 3.9+ engine tailored to KPBot:

  - Pluggable Agent Runners (`--runner claude | opencode | codex | custom`):
      * Preserves enterprise gateway auth (`ANTHROPIC_API_KEY` / `ANTHROPIC_BASE_URL`) by default
        (`--auth-mode inherit`), while supporting `--auth-mode oauth` when requested.
  - Persistent & Stateless Supervisor sessions with automatic session-refresh handover notes.
  - Supervisor Read-Only Enforcement: tool blacklisting on supported CLIs PLUS git status digest
    verification before/after Supervisor turns.
  - 4-Dimensional Budget Guardrails: `budget_usd`, `budget_tokens`, `max_iters`, `max_wall_minutes`.
  - Phase-by-Phase Parallel Team Execution (`concurrent.futures.ThreadPoolExecutor`) with OS process-group
    timeout enforcement (`start_new_session=True` + `os.killpg`), bounded final-report resume on timeout,
    and inter-phase P1-1 `verify_handoff` checks.
  - Independent P0-3 4-State Adjudication (`rsi_adjudicate.py`): never commits degraded code or leaves
    live targets unverified; completes started experiments cleanly even on final iteration or budget exhaustion.
  - Operational lifecycle subcommands: `init`, `run`, `status`, `pause`, `unpause`, `note`, `verify-iter`.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import parse_team_config  # noqa: E402
import query_kpbot_skills  # noqa: E402
import rsi_adjudicate  # noqa: E402
import rsi_collect_coordinator  # noqa: E402
import rsi_resource_guard  # noqa: E402


PLACEHOLDER_EVAL_MARKER = "Replace the placeholder commands below during Gate 0 setup"


def is_placeholder_eval_script(eval_sh: Path) -> bool:
    if not eval_sh.is_file():
        return True
    txt = eval_sh.read_text(encoding="utf-8", errors="replace")
    return PLACEHOLDER_EVAL_MARKER in txt and 'echo "SCORE: 1.0"' in txt


def _safe_which(binary: str) -> str | None:
    try:
        return shutil.which(binary)
    except OSError:
        return None


def detect_runner_environment(project_dir: Path) -> dict[str, Any]:
    """Auto-detect installed headless Agent CLIs and current host affinity."""
    clis: dict[str, str] = {}
    for name in ("claude", "opencode", "codex"):
        found = _safe_which(name)
        if found:
            clis[name] = found
    tmux_path = _safe_which("tmux")

    env = os.environ
    host_hint: str | None = None
    if env.get("CLAUDECODE") or env.get("CLAUDE_CODE_ENTRYPOINT"):
        host_hint = "claude"
    elif env.get("OPENCODE") or env.get("OPENCODE_BIN"):
        host_hint = "opencode"
    elif env.get("CODEX_CI") or env.get("CODEX_THREAD_ID") or env.get("CODEX_SANDBOX"):
        host_hint = "codex"
    elif (project_dir / ".claude" / "kpbot-manifest.json").is_file():
        host_hint = "claude"
    elif (project_dir / ".opencode" / "kpbot-manifest.json").is_file():
        host_hint = "opencode"
    elif (project_dir / ".agents" / "kpbot-manifest.json").is_file():
        host_hint = "codex"

    recommended: str | None = None
    if host_hint and host_hint in clis:
        recommended = host_hint
    else:
        for candidate in ("claude", "opencode", "codex"):
            if candidate in clis:
                recommended = candidate
                break

    return {
        "available_clis": clis,
        "tmux_path": tmux_path,
        "host_hint": host_hint,
        "recommended_runner": recommended,
        "supports_headless_cli": recommended is not None,
    }


def resolve_runner_kind(runner_kind: str, project_dir: Path) -> str:
    if runner_kind != "auto":
        return runner_kind
    det = detect_runner_environment(project_dir)
    rec = det.get("recommended_runner")
    if not rec:
        raise RuntimeError(
            "No headless Agent CLI ('claude', 'opencode', or 'codex') found on PATH for --runner=auto. "
            "Run in-session subagent orchestration (Mode B) or specify --runner custom --custom-runner-cmd '<cmd>'."
        )
    return str(rec)


SOURCE_CODE_EXTENSIONS = {
    ".c", ".cc", ".cpp", ".cxx", ".h", ".hpp", ".hh",
    ".rs", ".py", ".go", ".java", ".kt", ".scala",
    ".js", ".ts", ".jsx", ".tsx",
    ".s", ".asm", ".cu", ".cl", ".f", ".f90", ".zig", ".swift", ".rb", ".php",
}


def _resolve_run_file(project_dir: Path, run_dir: Path | None, filename: str) -> Path:
    """Prefer per-run isolated config/eval file (<run_dir>/<filename>), falling back to legacy .kpbot/rsi/<filename>."""
    if run_dir is not None and (run_dir / filename).is_file():
        return run_dir / filename
    return project_dir / ".kpbot" / "rsi" / filename


def _current_git_branch(project_dir: Path) -> str | None:
    if not (project_dir / ".git").exists():
        return None
    try:
        cp = subprocess.run(
            ["git", "symbolic-ref", "--short", "HEAD"],
            cwd=str(project_dir),
            capture_output=True,
            text=True,
            timeout=5,
        )
        if cp.returncode == 0 and cp.stdout.strip():
            return cp.stdout.strip()
        return "HEAD"
    except Exception:
        return None


def list_rsi_runs(project_dir: Path) -> list[dict[str, Any]]:
    """List all optimization cases/runs under .kpbot/rsi/runs/ sorted newest-first."""
    project_dir = project_dir.resolve()
    rsi_root = project_dir / ".kpbot" / "rsi"
    runs_root = rsi_root / "runs"
    cur_run_id = (rsi_root / "current_run.txt").read_text(encoding="utf-8").strip() if (rsi_root / "current_run.txt").is_file() else None
    if not runs_root.is_dir():
        return []

    rows: list[dict[str, Any]] = []
    for rdir in sorted((p for p in runs_root.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True):
        rid = rdir.name
        acc_path = rdir / "accepted_baseline.json"
        acc = json.loads(acc_path.read_text(encoding="utf-8")) if acc_path.is_file() else None
        spec_path = _resolve_run_file(project_dir, rdir, "eval_spec.yaml")
        spec = rsi_adjudicate.load_eval_spec(spec_path) if spec_path.is_file() else {}
        br_path = rdir / "git_branch_state.json"
        br_doc = json.loads(br_path.read_text(encoding="utf-8")) if br_path.is_file() else {}
        ledger_path = rdir / "ledger.jsonl"
        iters_done = 0
        if ledger_path.is_file():
            iters_done = sum(1 for ln in ledger_path.read_text(encoding="utf-8").splitlines() if ln.strip())
        rows.append(
            {
                "run_id": rid,
                "run_dir": str(rdir),
                "is_current": rid == cur_run_id,
                "task": spec.get("task") or rid,
                "primary_metric": spec.get("primary_metric") or "throughput_score",
                "has_frozen_baseline": acc is not None,
                "baseline_id": (acc or {}).get("baseline_id"),
                "score": (acc or {}).get("score"),
                "iterations_completed": iters_done,
                "git_branch": br_doc.get("rsi_branch") or ((acc or {}).get("checkpoint") or {}).get("git_branch"),
                "origin_branch": br_doc.get("origin_branch"),
                "has_active_attempt": (rdir / "active_attempt.json").is_file(),
                "has_own_eval_sh": (rdir / "eval.sh").is_file(),
            }
        )
    return rows


def select_rsi_run(project_dir: Path, run_id: str) -> dict[str, Any]:
    """Switch active optimization run (.kpbot/rsi/current_run.txt), checkout its dedicated git branch if recorded, and restore its active eval/spec pointers."""
    project_dir = project_dir.resolve()
    rsi_root = project_dir / ".kpbot" / "rsi"
    run_dir = rsi_root / "runs" / run_id
    if not run_dir.is_dir():
        raise FileNotFoundError(f"Run '{run_id}' does not exist under {rsi_root / 'runs'}")

    switched_branch: str | None = None
    if (project_dir / ".git").exists():
        target_branch: str | None = None
        br_state_file = run_dir / "git_branch_state.json"
        if br_state_file.is_file():
            try:
                target_branch = str(json.loads(br_state_file.read_text(encoding="utf-8")).get("rsi_branch") or "").strip() or None
            except Exception:
                target_branch = None
        if not target_branch and (run_dir / "accepted_baseline.json").is_file():
            try:
                acc_doc = json.loads((run_dir / "accepted_baseline.json").read_text(encoding="utf-8"))
                target_branch = str(
                    ((acc_doc.get("checkpoint") or {}).get("git_branch"))
                    or ((acc_doc.get("worktree_snapshot") or {}).get("git_branch"))
                    or ""
                ).strip() or None
            except Exception:
                target_branch = None
        cur_branch = _current_git_branch(project_dir)
        if target_branch and target_branch != "HEAD" and cur_branch != target_branch:
            # Refuse branch switch when working tree has uncommitted changes (tracked or non-excluded untracked)
            git_id = rsi_adjudicate.default_git_identity(project_dir)
            if git_id.get("worktree_dirty_digest") not in (None, "clean", "no_git"):
                raise RuntimeError(
                    f"Cannot switch to run '{run_id}' branch '{target_branch}': working tree has uncommitted changes "
                    "(commit, stash, or discard them before running select-run)."
                )
            cp_ref = subprocess.run(
                ["git", "show-ref", "--verify", "--quiet", f"refs/heads/{target_branch}"],
                cwd=str(project_dir),
                capture_output=True,
                text=True,
                timeout=10,
            )
            if cp_ref.returncode != 0:
                raise RuntimeError(f"Recorded branch '{target_branch}' for run '{run_id}' does not exist locally.")
            cp_co = subprocess.run(
                ["git", "checkout", target_branch],
                cwd=str(project_dir),
                capture_output=True,
                text=True,
                timeout=20,
            )
            if cp_co.returncode != 0:
                raise RuntimeError(f"Failed to checkout branch '{target_branch}' for run '{run_id}': {(cp_co.stderr or cp_co.stdout).strip()}")
            switched_branch = target_branch

    (rsi_root / "current_run.txt").write_text(run_id + "\n", encoding="utf-8")
    for fname in ("task.md", "eval.sh", "eval_spec.yaml"):
        src = run_dir / fname
        if src.is_file():
            dst = rsi_root / fname
            shutil.copy2(src, dst)
            if fname == "eval.sh":
                dst.chmod(0o755)
    audit = rsi_adjudicate.audit_status(project_dir, run_dir, refresh_live=False)
    runs = list_rsi_runs(project_dir)
    selected = next((r for r in runs if r["run_id"] == run_id), {"run_id": run_id, "run_dir": str(run_dir)})
    return {
        "selected": selected,
        "switched_branch": switched_branch,
        "audit_status": audit,
        "current_git_branch": _current_git_branch(project_dir),
    }


def preflight_workspace(project_dir: Path) -> dict[str, Any]:
    """Zero-CLI Gate 0 auto-discovery: hardware, build/bench clues, installed KPBot plugins, and CLI runners."""
    project_dir = project_dir.resolve()
    hw = rsi_resource_guard.inspect_host(project_dir)
    runners = detect_runner_environment(project_dir)

    build_markers = [
        "Makefile",
        "Makefile.unx",
        "GNUmakefile",
        "configure.ac",
        "CMakeLists.txt",
        "meson.build",
        "Cargo.toml",
        "pyproject.toml",
        "setup.py",
        "package.json",
        "go.mod",
        "pom.xml",
        "build.gradle",
        "SConstruct",
        "BUILD.bazel",
    ]
    found_builds = [m for m in build_markers if (project_dir / m).is_file()]

    makefile_targets: list[str] = []
    for mk_name in ("Makefile", "Makefile.unx", "GNUmakefile"):
        mk_path = project_dir / mk_name
        if mk_path.is_file():
            for line in mk_path.read_text(encoding="utf-8", errors="replace").splitlines():
                m = re.match(r"^([A-Za-z0-9_.-]+)\s*:(?!=)", line)
                if m and not m.group(1).startswith("."):
                    t = m.group(1)
                    if t not in makefile_targets:
                        makefile_targets.append(t)

    bench_candidates: list[str] = []
    for fixed in (".kpbot/rsi/eval.sh", "eat/eval.sh"):
        if (project_dir / fixed).is_file():
            bench_candidates.append(fixed)

    ext_counts: dict[str, int] = {}
    module_stats: dict[str, dict[str, Any]] = {}
    bench_by_group: dict[str, list[str]] = {}
    skip_dirs = {
        ".git", ".kpbot", ".work", ".claude", ".opencode", ".agents",
        "node_modules", "target", "build", "dist", "__pycache__", ".venv", "venv",
    }
    max_scan_depth = 3
    max_root_files = 200
    max_top_modules = 128

    def _record_file(entry: Path, top_mod: str) -> None:
        ext = entry.suffix.lower()
        if ext in SOURCE_CODE_EXTENSIONS:
            ext_counts[ext] = ext_counts.get(ext, 0) + 1
            if top_mod != ".":
                ms = module_stats.setdefault(top_mod, {"module": top_mod, "source_files": 0, "benchmarks": []})
                ms["source_files"] += 1
        low = entry.name.lower()
        if any(k in low for k in ("bench", "perf", "eval", "loadtest", "stress")):
            rel = str(entry.relative_to(project_dir))
            grp = bench_by_group.setdefault(top_mod, [])
            if rel not in grp:
                grp.append(rel)
            if top_mod != ".":
                ms = module_stats.setdefault(top_mod, {"module": top_mod, "source_files": 0, "benchmarks": []})
                if len(ms["benchmarks"]) < 5 and rel not in ms["benchmarks"]:
                    ms["benchmarks"].append(rel)

    top_dirs: list[Path] = []
    root_files = 0
    try:
        root_entries = sorted(project_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        root_entries = []
    for entry in root_entries:
        if entry.name in skip_dirs or entry.is_symlink():
            continue
        if entry.is_file():
            if root_files < max_root_files:
                root_files += 1
                _record_file(entry, ".")
        elif entry.is_dir():
            top_dirs.append(entry)

    # Allocate an independent per-module BFS scan budget so an early module with thousands of files
    # (e.g. crc/) cannot starve later top-level modules (e.g. igzip/, raid/).
    chosen_top_dirs = top_dirs[:max_top_modules]
    per_module_cap = max(60, min(300, 2400 // max(1, len(chosen_top_dirs))))
    for mod_dir in chosen_top_dirs:
        top_mod = mod_dir.name
        mod_scanned = 0
        queue: deque[tuple[Path, int]] = deque([(mod_dir, 1)])
        while queue and mod_scanned < per_module_cap:
            cur_dir, depth = queue.popleft()
            if depth > max_scan_depth:
                continue
            try:
                entries = sorted(cur_dir.iterdir(), key=lambda p: p.name)
            except OSError:
                continue
            subdirs: list[Path] = []
            for entry in entries:
                if mod_scanned >= per_module_cap:
                    break
                if entry.name in skip_dirs or entry.is_symlink():
                    continue
                if entry.is_file():
                    mod_scanned += 1
                    _record_file(entry, top_mod)
                elif entry.is_dir() and depth < max_scan_depth:
                    subdirs.append(entry)
            for sd in subdirs:
                queue.append((sd, depth + 1))

    # Round-robin across top-level modules so one alphabetically early directory (e.g. crc/) cannot crowd out others (e.g. igzip/, raid/)
    group_keys = sorted(bench_by_group.keys())
    max_bench_out = 30
    idx_pos = 0
    while len(bench_candidates) < max_bench_out and group_keys:
        progressed = False
        for gk in group_keys:
            lst = bench_by_group[gk]
            if idx_pos < len(lst):
                cand = lst[idx_pos]
                if cand not in bench_candidates:
                    bench_candidates.append(cand)
                    if len(bench_candidates) >= max_bench_out:
                        break
                progressed = True
        if not progressed:
            break
        idx_pos += 1
    repo_modules = sorted(module_stats.values(), key=lambda m: (-len(m["benchmarks"]), -m["source_files"], m["module"]))[:20]

    ext_to_lang = {
        ".c": "c", ".h": "c",
        ".cc": "cpp", ".cpp": "cpp", ".cxx": "cpp", ".hpp": "cpp", ".hh": "cpp",
        ".s": "asm", ".asm": "asm",
        ".rs": "rust",
        ".go": "go",
        ".py": "python",
        ".java": "java", ".kt": "java", ".scala": "java",
        ".js": "js", ".ts": "js", ".jsx": "js", ".tsx": "js",
    }
    detected_languages = sorted({ext_to_lang[e] for e in ext_counts if e in ext_to_lang})

    manifest_path, skills_root, manifest_data = query_kpbot_skills.discover_environment(project_dir, None, None, None)
    installed_plugins: list[str] = []
    installed_skills_count = 0
    if isinstance(manifest_data, dict):
        raw_p = manifest_data.get("installed_plugins") or manifest_data.get("plugins") or []
        if isinstance(raw_p, list):
            installed_plugins = [str(x) for x in raw_p]
        raw_s = manifest_data.get("installed_skills") or []
        if isinstance(raw_s, list):
            installed_skills_count = len(raw_s)
    elif skills_root and query_kpbot_skills._safe_is_dir(skills_root):
        try:
            installed_skills_count = sum(1 for d in skills_root.iterdir() if (d / "SKILL.md").is_file())
        except OSError:
            pass

    suggested_plugins: list[str] = []
    if any(ext in ext_counts for ext in (".c", ".cc", ".cpp", ".cxx", ".h", ".hpp", ".rs", ".s", ".asm")):
        for pkg in ("kpbot-simd-loop-vec", "code-optimizer"):
            if pkg not in installed_plugins:
                suggested_plugins.append(pkg)

    rsi_root = project_dir / ".kpbot" / "rsi"
    cur_run_id = (rsi_root / "current_run.txt").read_text(encoding="utf-8").strip() if (rsi_root / "current_run.txt").is_file() else None
    cur_run_dir = (rsi_root / "runs" / cur_run_id) if cur_run_id else None
    has_baseline = bool(cur_run_dir and (cur_run_dir / "accepted_baseline.json").is_file())
    eval_sh = _resolve_run_file(project_dir, cur_run_dir, "eval.sh")
    existing_runs = list_rsi_runs(project_dir)
    cur_branch = _current_git_branch(project_dir)

    has_local_code = bool(found_builds or ext_counts)
    rec_policy = "repo_isolated_opt" if has_local_code else "readonly_diagnose"

    return {
        "inspected_at": now_iso(),
        "project_dir": str(project_dir),
        "hardware": hw,
        "repo_profile": {
            "is_git_repo": (project_dir / ".git").exists(),
            "current_git_branch": cur_branch,
            "build_files": found_builds,
            "makefile_targets": makefile_targets[:20],
            "repo_modules": repo_modules,
            "benchmark_candidates": bench_candidates[:30],
            "source_extension_counts": ext_counts,
            "detected_languages": detected_languages,
            "existing_run_id": cur_run_id,
            "existing_runs": existing_runs,
            "has_existing_runs": bool(existing_runs),
            "requires_continue_or_new_choice": bool(existing_runs),
            "has_frozen_baseline": has_baseline,
            "has_eval_sh": eval_sh.is_file(),
            "is_placeholder_eval": is_placeholder_eval_script(eval_sh),
        },
        "kpbot_environment": {
            "manifest_path": str(manifest_path) if manifest_path else None,
            "skills_root": str(skills_root) if skills_root else None,
            "installed_plugins": installed_plugins,
            "installed_skills_count": installed_skills_count,
            "suggested_optional_plugins": suggested_plugins,
            "memoryhub_cli_available": bool(_safe_which("memoryhub")),
        },
        "runners": runners,
        "recommended_gate0_defaults": {
            "primary_metric": "throughput_score",
            "min_gain_pct": 2.0,
            "repeats": 3,
            "max_error_rate": None,
            "error_rate_guardrail_note": "Set --max-error-rate 0.0 when eval.sh emits error_rate in $RSI_METRICS_OUT; any explicitly reported error_rate > 0 is always rejected.",
            "action_policy": rec_policy,
            "interactive_iters": 3,
            "autonomous_daemon_iters": 15,
            "max_team_size": 3,
            "execution_mode_hint": (
                "<=5 iterations: run directly in-session or foreground; "
                ">5 iterations: auto-launch background daemon via `rsi_harness.py start-daemon --runner auto`"
                if runners["supports_headless_cli"]
                else "No external CLI found on PATH; run directly in-session via native spawn_subagent (Mode B)"
            ),
        },
    }


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure_gitignore_entries(project_dir: Path, entries: list[str]) -> Path:
    """Write RSI runtime ignores to .git/info/exclude (keeping tracked .gitignore & baseline A0 clean); fallback to .gitignore if non-git."""
    target = project_dir / ".gitignore"
    if (project_dir / ".git").exists():
        cp = subprocess.run(
            ["git", "rev-parse", "--git-path", "info/exclude"],
            cwd=str(project_dir),
            capture_output=True,
            text=True,
            timeout=5,
        )
        if cp.returncode == 0 and cp.stdout.strip():
            raw = Path(cp.stdout.strip())
            target = raw if raw.is_absolute() else (project_dir / raw)
            target.parent.mkdir(parents=True, exist_ok=True)
    existing = target.read_text(encoding="utf-8").splitlines() if target.is_file() else []
    missing = [e for e in entries if e not in existing]
    if missing:
        prefix = "\n" if existing and existing[-1].strip() else ""
        target.write_text("\n".join(existing) + prefix + "\n".join(missing) + "\n", encoding="utf-8")
    return target


def init_rsi_workspace(
    project_dir: Path,
    task_name: str | None = None,
    run_id: str | None = None,
    primary_metric: str = "throughput_score",
    min_gain_pct: float = 2.0,
    max_p99_ms: float | None = None,
    p99_stat_mode: str = "per_repeat",
    max_error_rate: float | None = None,
    guardrails: list[dict[str, Any]] | None = None,
    optimization_scope: str = "core_code_and_build",
    commit_on_accept: str = "auto",
    rsi_branch: str | None = None,
    max_team_size: int = 3,
    repeats: int = 1,
    eval_body_cmd: str | None = None,
    skip_baseline_eval: bool = False,
    overwrite_eval: bool = False,
    new_case: bool = False,
) -> dict[str, Any]:
    project_dir = project_dir.resolve()
    rsi_root = project_dir / ".kpbot" / "rsi"
    rsi_root.mkdir(parents=True, exist_ok=True)
    task = task_name or project_dir.name
    if run_id:
        rid = run_id
    elif new_case:
        slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", task).strip("_")[:28] or "case"
        rid = f"run_{slug}_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}"
        if (rsi_root / "runs" / rid).exists():
            rid = f"{rid}_{int(time.time() * 1000) % 1000}"
    else:
        rid = datetime.now(timezone.utc).strftime("run_%Y%m%d_%H%M%S")
    run_dir = rsi_root / "runs" / rid
    run_dir.mkdir(parents=True, exist_ok=True)

    tmpl_dir = SKILL_ROOT / "templates"
    run_task_md = run_dir / "task.md"
    top_task_md = rsi_root / "task.md"
    eval_rel_cmd = f"bash .kpbot/rsi/runs/{rid}/eval.sh" if new_case else "bash .kpbot/rsi/eval.sh"

    scope_note_map = {
        "core_code_and_build": "Core engine/library source, compiler flags, and allocators ONLY; do NOT edit benchmark client defaults (e.g. tools/db_bench*, bench/*) to inflate scores.",
        "config_tuning_only": "Runtime/deployment configuration and system tuning ONLY (record forward_cmds/reverse_cmds/tuning_params); do NOT edit source or benchmark defaults.",
        "code_and_bench_defaults": "Core source, build flags, and explicitly user-authorized non-contract benchmark default flags (frozen contract flags remain immutable).",
    }
    scope_desc = scope_note_map.get(optimization_scope, scope_note_map["core_code_and_build"])

    if new_case:
        if (tmpl_dir / "task.md.tmpl").is_file():
            raw = (tmpl_dir / "task.md.tmpl").read_text(encoding="utf-8")
            run_task_md.write_text(
                raw.replace("{{TASK_NAME}}", task)
                .replace("{{PROJECT_DIR}}", str(project_dir))
                .replace("{{OPT_SCOPE}}", f"`{optimization_scope}` — {scope_desc}"),
                encoding="utf-8",
            )
        else:
            run_task_md.write_text(
                f"## Hard Requirements (MUST be in every agent's prompt)\n"
                f"- Task: {task} (Project: {project_dir})\n"
                f"- Optimization Scope: `{optimization_scope}` — {scope_desc}\n"
                f"- Official eval: `{eval_rel_cmd}` (do NOT modify eval.sh, eval_spec.yaml, or skill referee scripts).\n"
                f"- Never push to any git remote; record reversible `reverse_cmds` (string array) in `<iter_dir>/candidate_manifest.json` before any live target config change.\n",
                encoding="utf-8",
            )
        shutil.copy2(run_task_md, top_task_md)
        task_md = run_task_md
    else:
        task_md = top_task_md
        if not task_md.is_file():
            if (project_dir / "eat" / "task.md").is_file():
                shutil.copy2(project_dir / "eat" / "task.md", task_md)
            elif (tmpl_dir / "task.md.tmpl").is_file():
                raw = (tmpl_dir / "task.md.tmpl").read_text(encoding="utf-8")
                task_md.write_text(
                    raw.replace("{{TASK_NAME}}", task)
                    .replace("{{PROJECT_DIR}}", str(project_dir))
                    .replace("{{OPT_SCOPE}}", f"`{optimization_scope}` — {scope_desc}"),
                    encoding="utf-8",
                )
            else:
                task_md.write_text(
                    f"## Hard Requirements (MUST be in every agent's prompt)\n"
                    f"- Task: {task} (Project: {project_dir})\n"
                    f"- Optimization Scope: `{optimization_scope}` — {scope_desc}\n"
                    f"- Official eval: `bash .kpbot/rsi/eval.sh` (do NOT modify `.kpbot/rsi/eval.sh`, `.kpbot/rsi/eval_spec.yaml`, or skill referee scripts).\n"
                    f"- Never push to any git remote; record reversible `reverse_cmds` (string array) in `<iter_dir>/candidate_manifest.json` before any live target config change.\n",
                    encoding="utf-8",
                )
        shutil.copy2(task_md, run_task_md)

    run_eval_sh = run_dir / "eval.sh"
    top_eval_sh = rsi_root / "eval.sh"
    if new_case:
        if eval_body_cmd:
            run_eval_sh.write_text(f"#!/usr/bin/env bash\nset -euo pipefail\n{eval_body_cmd}\n", encoding="utf-8")
        elif run_eval_sh.is_file() and not is_placeholder_eval_script(run_eval_sh):
            pass
        elif top_eval_sh.is_file() and not is_placeholder_eval_script(top_eval_sh):
            # Preserve & migrate a real pre-written .kpbot/rsi/eval.sh instead of clobbering it with the placeholder template
            shutil.copy2(top_eval_sh, run_eval_sh)
        elif (tmpl_dir / "eval.sh.tmpl").is_file():
            shutil.copy2(tmpl_dir / "eval.sh.tmpl", run_eval_sh)
        else:
            run_eval_sh.write_text("#!/usr/bin/env bash\nset -euo pipefail\necho 'SCORE: 1.0'\n", encoding="utf-8")
        run_eval_sh.chmod(0o755)
        shutil.copy2(run_eval_sh, top_eval_sh)
        top_eval_sh.chmod(0o755)
        eval_sh = run_eval_sh
    else:
        eval_sh = top_eval_sh
        # Preserve an existing real (non-placeholder) eval.sh unless the caller explicitly provides eval_body_cmd.
        should_write_eval = (
            (not eval_sh.is_file())
            or (bool(eval_body_cmd) and (overwrite_eval or is_placeholder_eval_script(eval_sh)))
        )
        if should_write_eval:
            if eval_body_cmd:
                eval_sh.write_text(f"#!/usr/bin/env bash\nset -euo pipefail\n{eval_body_cmd}\n", encoding="utf-8")
            elif (project_dir / "eat" / "eval.sh").is_file():
                shutil.copy2(project_dir / "eat" / "eval.sh", eval_sh)
            elif (tmpl_dir / "eval.sh.tmpl").is_file():
                shutil.copy2(tmpl_dir / "eval.sh.tmpl", eval_sh)
            else:
                eval_sh.write_text("#!/usr/bin/env bash\nset -euo pipefail\necho 'SCORE: 1.0'\n", encoding="utf-8")
        eval_sh.chmod(0o755)
        shutil.copy2(eval_sh, run_eval_sh)
        run_eval_sh.chmod(0o755)

    run_spec_path = run_dir / "eval_spec.yaml"
    top_spec_path = rsi_root / "eval_spec.yaml"
    spec_doc = {
        "task": task,
        "primary_metric": primary_metric,
        "eval_cmd": eval_rel_cmd,
        "repeats": repeats,
        "stat_mode": "median",
        "min_gain_pct": min_gain_pct,
        "max_p99_ms": max_p99_ms,
        "p99_stat_mode": p99_stat_mode,
        "max_error_rate": max_error_rate,
        "guardrails": guardrails or [],
        "optimization_scope": optimization_scope,
        "commit_on_accept": commit_on_accept,
        "rsi_branch": rsi_branch,
        "max_team_size": max(int(max_team_size), 1),
        "max_cv": 0.10,
        "eval_timeout_seconds": 600,
        "restore_cmd": "true",
        "health_check_cmd": "true",
    }
    if new_case:
        run_spec_path.write_text(json.dumps(spec_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        shutil.copy2(run_spec_path, top_spec_path)
        spec_path = run_spec_path
    else:
        spec_path = top_spec_path
        if not spec_path.is_file() or overwrite_eval:
            spec_path.write_text(json.dumps(spec_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        shutil.copy2(spec_path, run_spec_path)

    ignore_file = ensure_gitignore_entries(project_dir, [".kpbot/", ".work/", "eat/log/.supervisor_*"])
    (rsi_root / "current_run.txt").write_text(rid + "\n", encoding="utf-8")

    placeholder_eval = is_placeholder_eval_script(eval_sh)
    baseline_doc = None
    if not skip_baseline_eval:
        baseline_doc = rsi_adjudicate.init_baseline(
            project_dir=project_dir,
            run_dir=run_dir,
            eval_spec_path=spec_path,
        )

    return {
        "project_dir": str(project_dir),
        "rsi_root": str(rsi_root),
        "run_id": rid,
        "run_dir": str(run_dir),
        "task_md": str(task_md),
        "eval_spec": str(spec_path),
        "eval_sh": str(eval_sh),
        "ignore_file": str(ignore_file),
        "is_placeholder_eval": placeholder_eval,
        "baseline": baseline_doc,
    }


class AgentRunner:
    """Multi-platform CLI adapter for launching Supervisor and TeamAgent sessions."""

    def __init__(
        self,
        runner_kind: str = "auto",
        auth_mode: str = "inherit",
        disallowed_tools: str = "",
        custom_cmd_template: str | None = None,
        project_dir: Path | None = None,
        action_policy: str = "full_service_opt",
        allow_dangerously_skip_permissions: bool = False,
    ) -> None:
        self.runner_kind = resolve_runner_kind(runner_kind, project_dir or Path.cwd())
        self.auth_mode = auth_mode
        self.disallowed_tools = disallowed_tools
        self.custom_cmd_template = custom_cmd_template
        self.action_policy = action_policy
        self.allow_dangerously_skip_permissions = allow_dangerously_skip_permissions
        self._codex_help_cache: str | None = None
        self._opencode_help_cache: str | None = None

    def _codex_help(self) -> str:
        if self._codex_help_cache is None:
            try:
                cp = subprocess.run(["codex", "exec", "-h"], capture_output=True, text=True, timeout=5)
                self._codex_help_cache = (cp.stdout or "") + "\n" + (cp.stderr or "")
            except Exception:
                self._codex_help_cache = ""
        return self._codex_help_cache

    def _opencode_help(self) -> str:
        if self._opencode_help_cache is None:
            try:
                cp = subprocess.run(["opencode", "run", "--help"], capture_output=True, text=True, timeout=5)
                self._opencode_help_cache = (cp.stdout or "") + "\n" + (cp.stderr or "")
            except Exception:
                self._opencode_help_cache = ""
        return self._opencode_help_cache

    def _build_env(self, tag: str) -> dict[str, str]:
        env = os.environ.copy()
        env["EAT_AGENT_TAG"] = tag
        if self.auth_mode == "oauth":
            env.pop("ANTHROPIC_API_KEY", None)
        return env

    def build_command(
        self,
        session_id: str | None = None,
        resume: bool = False,
        model: str | None = None,
        is_supervisor: bool = False,
        max_turns: int | None = None,
        action_policy: str | None = None,
        codex_out_file: Path | None = None,
    ) -> tuple[list[str], dict[str, str]]:
        """Build runner CLI command and extra env enforcing action_policy and read-only guardrails."""
        eff_policy = action_policy or self.action_policy
        effective_readonly = is_supervisor or (eff_policy == "readonly_diagnose")
        extra_env: dict[str, str] = {
            "RSI_ACTION_POLICY": eff_policy,
            "RSI_READONLY": "1" if effective_readonly else "0",
        }
        deny: list[str] = []
        if is_supervisor:
            # Supervisor receives pre-queried skill catalog in prompt; block Bash as well as write/agent tools.
            deny.extend(["Agent", "Write", "Edit", "NotebookEdit", "Bash"])
        elif eff_policy == "readonly_diagnose":
            deny.extend(["Write", "Edit", "NotebookEdit", "Agent"])
        if self.disallowed_tools:
            deny.extend([x.strip() for x in self.disallowed_tools.split(",") if x.strip()])
        dedup_deny = list(dict.fromkeys(deny))
        if dedup_deny:
            extra_env["RSI_DISALLOWED_TOOLS"] = ",".join(dedup_deny)

        if self.runner_kind == "custom":
            if not self.custom_cmd_template:
                raise ValueError("--custom-runner-cmd is required when --runner=custom")
            extra_env["RSI_IS_SUPERVISOR"] = "1" if is_supervisor else "0"
            extra_env["RSI_SESSION_ID"] = session_id or ""
            extra_env["RSI_RESUME"] = "1" if resume else "0"
            extra_env["RSI_MODEL"] = model or ""
            return ["bash", "-c", self.custom_cmd_template], extra_env

        if self.runner_kind == "claude":
            cmd = ["claude", "--print", "--output-format", "json"]
            if effective_readonly:
                # Never bypass permissions in Supervisor or readonly_diagnose turns.
                cmd.extend(["--permission-mode", "plan"])
            elif self.allow_dangerously_skip_permissions:
                cmd.append("--dangerously-skip-permissions")
            else:
                cmd.extend(["--permission-mode", "acceptEdits"])
            if model:
                cmd.extend(["--model", model])
            if max_turns:
                cmd.extend(["--max-turns", str(max_turns)])
            if dedup_deny:
                cmd.extend(["--disallowedTools", ",".join(dedup_deny)])
            if session_id:
                cmd.extend(["--resume" if resume else "--session-id", session_id])
            return cmd, extra_env

        if self.runner_kind == "opencode":
            ohelp = self._opencode_help()
            cmd = ["opencode", "run", "--format", "json"]
            if not effective_readonly:
                if "--auto" in ohelp or not ohelp:
                    cmd.append("--auto")
                elif "--dangerously-skip-permissions" in ohelp and self.allow_dangerously_skip_permissions:
                    cmd.append("--dangerously-skip-permissions")
            if model:
                cmd.extend(["--model", model])
            # Always bind --session on first turn AND resume turns ("continue, or create if it does not exist")
            if session_id:
                cmd.extend(["--session", session_id])
            return cmd, extra_env

        if self.runner_kind == "codex":
            chelp = self._codex_help()
            cmd = ["codex", "exec", "--json"]
            if "--skip-git-repo-check" in chelp or not chelp:
                cmd.append("--skip-git-repo-check")
            if effective_readonly:
                cmd.extend(["-s", "read-only"])
            elif "--approve-for-me" in chelp:
                cmd.extend(["-s", "workspace-write", "--approve-for-me"])
            elif "--full-auto" in chelp:
                cmd.append("--full-auto")
            else:
                cmd.extend(["-s", "workspace-write"])
            if codex_out_file is not None and ("--output-last-message" in chelp or not chelp):
                cmd.extend(["-o", str(codex_out_file)])
            if model:
                cmd.extend(["-m", model])
            return cmd, extra_env

        raise ValueError(f"Unsupported runner_kind: {self.runner_kind}")

    def invoke(
        self,
        prompt: str,
        cwd: Path,
        session_id: str | None = None,
        resume: bool = False,
        model: str | None = None,
        is_supervisor: bool = False,
        timeout_seconds: float | None = None,
        tag: str = "rsi_agent",
        max_turns: int | None = None,
        action_policy: str | None = None,
    ) -> dict[str, Any]:
        t0 = time.monotonic()
        env = self._build_env(tag)
        codex_out_file: Path | None = None
        if self.runner_kind == "codex":
            fd, tmp_name = tempfile.mkstemp(prefix="rsi_codex_last_", suffix=".txt")
            os.close(fd)
            codex_out_file = Path(tmp_name)

        cmd, extra_env = self.build_command(
            session_id=session_id,
            resume=resume,
            model=model,
            is_supervisor=is_supervisor,
            max_turns=max_turns,
            action_policy=action_policy,
            codex_out_file=codex_out_file,
        )
        env.update(extra_env)

        timed_out = False
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        try:
            stdout, stderr = proc.communicate(input=prompt, timeout=timeout_seconds)
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                time.sleep(1.0)
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            stdout, stderr = proc.communicate()
            rc = 124
        finally:
            # Ensure no background child spawned in the agent's process group survives
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:
                pass

        last_msg_override: str | None = None
        if codex_out_file is not None:
            try:
                if codex_out_file.is_file():
                    content = codex_out_file.read_text(encoding="utf-8", errors="replace").strip()
                    if content:
                        last_msg_override = content
            finally:
                codex_out_file.unlink(missing_ok=True)

        dur_s = round(time.monotonic() - t0, 2)
        parsed = self._parse_output(stdout)
        if last_msg_override:
            parsed["text"] = last_msg_override
        return {
            "exit_code": rc,
            "timed_out": timed_out,
            "duration_seconds": dur_s,
            "text": parsed["text"],
            "cost_usd": parsed["cost_usd"],
            "tokens": parsed["tokens"],
            "raw_stdout": stdout,
            "raw_stderr": stderr,
        }

    def _parse_output(self, stdout: str) -> dict[str, Any]:
        cost = 0.0
        tokens = 0
        texts: list[str] = []
        for line in stdout.splitlines():
            s = line.strip()
            if not s or not s.startswith("{"):
                continue
            try:
                d = json.loads(s)
            except Exception:
                continue
            if isinstance(d, dict):
                if "total_cost_usd" in d:
                    cost = max(cost, float(d.get("total_cost_usd") or 0.0))
                usage = d.get("usage")
                if isinstance(usage, dict):
                    tokens += int(usage.get("input_tokens") or 0) + int(usage.get("output_tokens") or 0)
                if isinstance(d.get("result"), str):
                    texts.append(d["result"])
                elif isinstance(d.get("text"), str):
                    texts.append(d["text"])
                elif isinstance(d.get("item"), dict) and isinstance(d["item"].get("text"), str):
                    texts.append(d["item"]["text"])
        text = "\n".join(texts).strip() if texts else stdout.strip()
        return {"text": text, "cost_usd": round(cost, 6), "tokens": tokens}


def build_supervisor_prompts(
    project_dir: Path,
    run_dir: Path,
    task: str,
    iteration: int,
    max_team_size: int,
    budget_state: dict[str, Any],
    action_policy: str,
    handover: bool = False,
) -> tuple[str, str]:
    sup_guide_path = SKILL_ROOT / "references" / "supervisor-prompt.md"
    sup_guide = (
        sup_guide_path.read_text(encoding="utf-8")
        if sup_guide_path.is_file()
        else "Reflect on plateaus, evolve roles & Phase DAG, never touch solution code directly."
    )
    task_md = _resolve_run_file(project_dir, run_dir, "task.md").read_text(encoding="utf-8")
    team_out_path = run_dir / "TEAM_OUTPUT.md"
    last_team_output = (
        team_out_path.read_text(encoding="utf-8")
        if team_out_path.is_file()
        else f"# Team Output — Iteration 0 (Bootstrap)\nTask: {task}\nNo prior team has run yet. Start with USE diagnosis and baseline evidence verification."
    )

    # Query environment-verified KPBot skills automatically for Supervisor context
    skill_rec = query_kpbot_skills.query_skills(
        problem=f"{task} {last_team_output[-1200:]}",
        allowed_actions_spec=action_policy,
        project_dir=project_dir,
        top_k=6,
    )
    skill_block = query_kpbot_skills.format_for_role_prompt(skill_rec)

    # Check exhausted directions (>= 3 consecutive failures)
    exhausted_dirs: list[str] = []
    ledger_path = run_dir / "ledger.jsonl"
    if ledger_path.is_file():
        counts: dict[str, int] = {}
        for line in ledger_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            d = str(row.get("direction") or "general")
            counts[d] = 0 if row.get("verdict") == "ACCEPT" else counts.get(d, 0) + 1
        exhausted_dirs = [d for d, c in counts.items() if c >= 3]

    sys_prompt = (
        f"You are the RSI Supervisor of an evolving agent team optimizing task '{task}' (repo: {project_dir}).\n"
        f"CRITICAL: Your final output MUST end with a `---BEGIN TEAM_CONFIG---` ... `---END TEAM_CONFIG---` block. "
        f"You MUST NOT edit task files or mutate target configurations yourself.\n\n"
        f"{sup_guide}\n\n"
        f"## Task Rules\n{task_md}\n\n"
        f"## Constraints\n- Maximum team size: {max_team_size} roles.\n- Action policy: `{action_policy}`.\n"
    )
    if handover and iteration > 1:
        sys_prompt += (
            f"\n## Handover\nYou are taking over at iteration {iteration}. Review the score trajectory and "
            f"begin your response with a `## Reflection` assessing prior team structure before emitting TEAM_CONFIG.\n"
        )

    exhausted_note = (
        f"\n> **Exhausted Directions (>=3 consecutive failures — STOP repeating without new profiling evidence)**: {exhausted_dirs}\n"
        if exhausted_dirs
        else ""
    )

    iter_prompt = (
        f"## Iteration {iteration}\n"
        f"Budget spent: USD {budget_state['spent_usd']:.4f} / {budget_state['max_usd']:.2f} | "
        f"Tokens: {budget_state['spent_tokens']} / {budget_state['max_tokens'] or 'unlimited'}\n"
        f"{exhausted_note}\n"
        f"{skill_block}\n"
        f"## Previous Team Output & Official Harness Verdict\n{last_team_output}\n\n"
        f"## Output Format (EXACT)\n"
        f"---BEGIN TEAM_CONFIG---\n"
        f"# Team Configuration — Iteration {iteration}\n"
        f"## Task\n{task}\n"
        f"## Direction\n<short_hypothesis_direction_tag>\n\n"
        f"## Roles\n"
        f"### Role: <role_name>\n"
        f"**Produces:** <comma-separated artifacts or none>\n"
        f"**Consumes:** <comma-separated upstream artifacts or none>\n"
        f"**Target Lock:** <none|shared_read|exclusive>\n"
        f"**Recommended Skills:** <comma-separated verified skill IDs or none>\n"
        f"**Prompt:**\n<full self-contained prompt including verbatim Hard Requirements, verified skill entrypoints, handoff paths, and rollback commands>\n"
        f"**Working Directory:** {project_dir}\n"
        f"**Timeout:** <minutes>\n\n"
        f"## Workflow\n"
        f"- Phase 1: <role_a>\n"
        f"- Phase 2: <role_b>\n\n"
        f"## Success Criteria\n<falsifiable mechanism + business SLA target>\n"
        f"---END TEAM_CONFIG---\n"
    )
    return sys_prompt, iter_prompt


def extract_direction_from_config(cfg_text: str) -> str:
    m = re.search(r"^##\s*Direction\s*$\s*([^\n#]+)", cfg_text, re.M | re.I)
    if m:
        return re.sub(r"[^A-Za-z0-9_.-]+", "_", m.group(1).strip())[:48] or "general"
    return "general"


def run_rsi_loop(
    project_dir: Path,
    run_dir: Path,
    runner: AgentRunner,
    mode: str = "persistent",
    max_iters: int = 10,
    max_team_size: int | None = None,
    budget_usd: float = 200.0,
    budget_tokens: int = 0,
    max_wall_minutes: float = 0.0,
    start_iter: int = 1,
    resume_session_id: str | None = None,
    supervisor_model: str | None = None,
    agent_models: set[str] | None = None,
    supervisor_refresh_cost: float = 0.0,
    enforce_timeout: bool = True,
    action_policy: str = "full_service_opt",
) -> dict[str, Any]:
    project_dir = project_dir.resolve()
    run_dir = run_dir.resolve()

    eval_sh_path = _resolve_run_file(project_dir, run_dir, "eval.sh")
    if is_placeholder_eval_script(eval_sh_path) and not os.environ.get("RSI_ALLOW_PLACEHOLDER_EVAL"):
        return {
            "ok": False,
            "stopped_reason": f"placeholder_eval_sh_detected (synthesize real {eval_sh_path} before running)",
            "status": rsi_adjudicate.audit_status(project_dir, run_dir),
        }

    # Step 0: Always run idempotent crash recovery & verify target readiness before dispatching work
    rec = rsi_adjudicate.recover_run(project_dir, run_dir)
    st = rec.get("status") or rsi_adjudicate.audit_status(project_dir, run_dir)
    if not st.get("can_start_next_iter", False):
        return {"ok": False, "stopped_reason": st.get("blocker_reason"), "status": st}

    spec = rsi_adjudicate.load_eval_spec(_resolve_run_file(project_dir, run_dir, "eval_spec.yaml"))
    eff_max_team_size = max(int(max_team_size if max_team_size is not None else (spec.get("max_team_size") or 3)), 1)
    max_team_size = eff_max_team_size
    task = str(spec.get("task") or project_dir.name)
    pause_file = Path(os.environ.get("EAT_PAUSE_FILE") or str(project_dir / ".kpbot" / "rsi" / "PAUSE"))

    budget_log = run_dir / "BUDGET.md"
    if not budget_log.is_file():
        budget_log.write_text(
            f"# RSI Budget & Score Ledger (Max USD {budget_usd:.2f})\n"
            f"| Iter | Component | Cost (USD) | Cumul (USD) | Tokens | Verdict | Accepted Score |\n"
            f"|---|---|---|---|---|---|---|\n",
            encoding="utf-8",
        )

    booked_path = run_dir / ".supervisor_booked.json"
    booked: dict[str, float] = json.loads(booked_path.read_text(encoding="utf-8")) if booked_path.is_file() else {}
    budget_state = {"spent_usd": 0.0, "max_usd": budget_usd, "spent_tokens": 0, "max_tokens": budget_tokens}
    t_loop_start = time.monotonic()

    def budget_exhausted() -> str | None:
        if budget_usd > 0 and budget_state["spent_usd"] >= budget_usd:
            return f"budget_usd_exhausted ({budget_state['spent_usd']:.4f} >= {budget_usd:.2f})"
        if budget_tokens > 0 and budget_state["spent_tokens"] >= budget_tokens:
            return f"budget_tokens_exhausted ({budget_state['spent_tokens']} >= {budget_tokens})"
        if max_wall_minutes > 0 and (time.monotonic() - t_loop_start) / 60.0 >= max_wall_minutes:
            return f"wall_clock_exhausted (>={max_wall_minutes}m)"
        return None

    session_id = resume_session_id or str(uuid.uuid4())
    refresh_next = False
    completed_iters = 0
    stop_reason = "max_iters_reached"

    for it in range(start_iter, max_iters + 1):
        while pause_file.is_file():
            time.sleep(2.0)

        pre_status = rsi_adjudicate.audit_status(project_dir, run_dir)
        if not pre_status["can_start_next_iter"]:
            stop_reason = str(pre_status["blocker_reason"])
            break

        iter_dir = run_dir / f"iter_{it}"
        iter_dir.mkdir(parents=True, exist_ok=True)

        # ---- 1. SUPERVISOR TURN (strictly read-only) ----
        fresh = (mode != "persistent") or (it == start_iter and not resume_session_id) or refresh_next
        if refresh_next:
            session_id = str(uuid.uuid4())
            refresh_next = False

        sys_p, iter_p = build_supervisor_prompts(
            project_dir=project_dir,
            run_dir=run_dir,
            task=task,
            iteration=it,
            max_team_size=max_team_size,
            budget_state=budget_state,
            action_policy=action_policy,
            handover=(fresh and it > 1),
        )
        full_sup_prompt = f"{sys_p}\n\n{iter_p}" if fresh else iter_p
        pre_git_snap = rsi_adjudicate.default_git_identity(project_dir)

        sup_res = runner.invoke(
            prompt=full_sup_prompt,
            cwd=project_dir,
            session_id=session_id if mode == "persistent" else None,
            resume=(mode == "persistent" and not fresh),
            model=supervisor_model,
            is_supervisor=True,
            tag=f"iter{it}.supervisor",
            action_policy=action_policy,
        )
        post_git_snap = rsi_adjudicate.default_git_identity(project_dir)
        if pre_git_snap != post_git_snap:
            # Never silently discard working-tree edits (could be concurrent user edits); halt and report diff instead.
            stop_reason = (
                f"supervisor_worktree_drift_detected: working tree changed during read-only Supervisor turn "
                f"(before={pre_git_snap}, after={post_git_snap}); halted without modifying user files"
            )
            return {
                "ok": False,
                "completed_iterations": completed_iters,
                "stopped_reason": stop_reason,
                "budget": budget_state,
                "supervisor_session_id": session_id,
                "status": rsi_adjudicate.audit_status(project_dir, run_dir),
            }

        raw_cost = sup_res["cost_usd"]
        if mode == "persistent":
            prev_c = booked.get(session_id, 0.0)
            sup_cost = max(raw_cost - prev_c, 0.0)
            booked[session_id] = max(prev_c, raw_cost)
            booked_path.write_text(json.dumps(booked), encoding="utf-8")
        else:
            sup_cost = raw_cost

        budget_state["spent_usd"] += sup_cost
        budget_state["spent_tokens"] += sup_res["tokens"]
        with budget_log.open("a", encoding="utf-8") as fh:
            fh.write(f"| {it} | supervisor | {sup_cost:.4f} | {budget_state['spent_usd']:.4f} | {sup_res['tokens']} | - | - |\n")

        cfg_text = sup_res["text"]
        for retry in range(1, 6):
            if re.search(r"^###\s*Role:\s*\S", cfg_text, re.M):
                break
            retry_prompt = (
                f"Your output lacked `### Role: <name>` sections. Reformat ONLY into `---BEGIN TEAM_CONFIG---` ... `---END TEAM_CONFIG---`:\n{cfg_text}"
            )
            r_res = runner.invoke(
                prompt=retry_prompt,
                cwd=project_dir,
                session_id=session_id if mode == "persistent" else None,
                resume=(mode == "persistent"),
                model=supervisor_model,
                is_supervisor=True,
                tag=f"iter{it}.supervisor_retry{retry}",
                action_policy=action_policy,
            )
            cfg_text = r_res["text"]

        plan = parse_team_config.parse_team_config_text(cfg_text, task, max_team_size)
        for dep_retry in range(1, 3):
            if not plan.get("dependency_errors"):
                break
            dep_fix_prompt = (
                "Your TEAM_CONFIG has Phase dependency errors (Consumes scheduled before/with Produces):\n"
                + "\n".join(f"- {e}" for e in plan["dependency_errors"])
                + "\nFix the Phase ordering and re-emit ONLY the corrected `---BEGIN TEAM_CONFIG---` ... `---END TEAM_CONFIG---` block."
            )
            d_res = runner.invoke(
                prompt=dep_fix_prompt,
                cwd=project_dir,
                session_id=session_id if mode == "persistent" else None,
                resume=(mode == "persistent"),
                model=supervisor_model,
                is_supervisor=True,
                tag=f"iter{it}.supervisor_depfix{dep_retry}",
                action_policy=action_policy,
            )
            if d_res["text"]:
                cfg_text = d_res["text"]
                plan = parse_team_config.parse_team_config_text(cfg_text, task, max_team_size)

        team_cfg_path = iter_dir / "team_config.md"
        team_cfg_path.write_text(cfg_text + "\n", encoding="utf-8")
        shutil.copy2(team_cfg_path, run_dir / "TEAM_CONFIG.md")

        if plan.get("dependency_errors"):
            dep_err_msg = "; ".join(plan["dependency_errors"])
            dep_out = (
                f"# Team Output — Iteration {it}\n"
                f"Task: {task} | Date: {now_iso()}\n\n"
                f"## Harness Dispatch Blocked (`dependency_errors`)\n"
                f"No TeamAgent was dispatched because TEAM_CONFIG violated Phase Consumes/Produces ordering:\n"
                + "\n".join(f"- {e}" for e in plan["dependency_errors"])
                + "\n"
            )
            (iter_dir / "TEAM_OUTPUT.md").write_text(dep_out, encoding="utf-8")
            (run_dir / "TEAM_OUTPUT.md").write_text(dep_out, encoding="utf-8")
            with (run_dir / "EVOLUTION_HISTORY.md").open("a", encoding="utf-8") as fh:
                fh.write(
                    f"## Iteration {it} ({now_iso()})\n"
                    f"- Verdict: **DISPATCH_BLOCKED** — dependency_errors: {dep_err_msg}\n\n"
                )
            completed_iters += 1
            b_stop = budget_exhausted()
            if b_stop:
                stop_reason = b_stop
                break
            continue

        parse_team_config.materialize_plan(plan, iter_dir)
        direction = extract_direction_from_config(cfg_text)

        # ---- 2. BEGIN CANDIDATE ATTEMPT BEFORE TEAM MUTATES TARGET ----
        attempt_id = f"att_{it}_1"
        is_ro = action_policy == "readonly_diagnose"
        accepted_before = json.loads((run_dir / "accepted_baseline.json").read_text(encoding="utf-8"))
        cand_manifest_path = iter_dir / "candidate_manifest.json"
        default_cand_manifest: dict[str, Any] = {
            "candidate_id": f"cand_iter{it}",
            "direction": direction,
            "recommended_skills": [s for r in plan["roles"] for s in r.get("recommended_skills", [])],
        }
        rsi_adjudicate.begin_attempt(
            run_dir=run_dir,
            iteration=it,
            attempt_id=attempt_id,
            candidate_manifest=default_cand_manifest,
            direction=direction,
            is_readonly_round=is_ro,
        )

        # ---- 3. LAUNCH TEAM PHASE BY PHASE ----
        role_map = {r["name"]: r for r in plan["roles"]}
        role_outputs: dict[str, dict[str, Any]] = {}
        team_cost = 0.0
        team_tokens = 0
        handoff_aborted_roles: list[str] = []
        pre_team_git_snap = rsi_adjudicate.default_git_identity(project_dir)

        for p_idx, phase_roles in enumerate(plan["phases"], start=1):
            runnable_roles: list[str] = []
            for rname in phase_roles:
                rinfo = role_map[rname]
                if is_ro and rinfo.get("target_lock") == "exclusive":
                    handoff_aborted_roles.append(rname)
                    role_outputs[rname] = {
                        "text": f"[harness] Blocked role '{rname}': Target Lock 'exclusive' is disallowed under action_policy=readonly_diagnose.",
                        "cost_usd": 0.0,
                        "tokens": 0,
                        "duration_seconds": 0.0,
                        "exit_code": 2,
                    }
                    continue
                if rinfo.get("consumes"):
                    hoff_path = iter_dir / "handoff_index.json"
                    if not hoff_path.is_file():
                        handoff_aborted_roles.append(rname)
                        role_outputs[rname] = {
                            "text": f"[harness] Skipped role '{rname}': declares Consumes {rinfo['consumes']} but {hoff_path} is missing.",
                            "cost_usd": 0.0,
                            "tokens": 0,
                            "duration_seconds": 0.0,
                            "exit_code": 2,
                        }
                        continue
                    vh = rsi_collect_coordinator.verify_handoff(hoff_path)
                    h_stat = vh["handoff_status"]
                    if h_stat == "failed":
                        handoff_aborted_roles.append(rname)
                        role_outputs[rname] = {
                            "text": f"[harness] Skipped role '{rname}': upstream handoff_index.json verification FAILED ({vh['issues']}).",
                            "cost_usd": 0.0,
                            "tokens": 0,
                            "duration_seconds": 0.0,
                            "exit_code": 2,
                        }
                        continue
                    if h_stat == "partial":
                        can_run_readonly_partial = (
                            rinfo.get("target_lock") in ("shared_read", "none")
                            and is_ro
                            and bool(vh.get("usable_scope"))
                        )
                        if not can_run_readonly_partial:
                            handoff_aborted_roles.append(rname)
                            role_outputs[rname] = {
                                "text": (
                                    f"[harness] Skipped role '{rname}': upstream handoff_index.json is PARTIAL "
                                    f"(missing={vh.get('missing_targets_or_signals')}, issues={vh.get('issues')}); "
                                    "only independent read-only analysis within usable_scope is allowed."
                                ),
                                "cost_usd": 0.0,
                                "tokens": 0,
                                "duration_seconds": 0.0,
                                "exit_code": 2,
                            }
                            continue
                runnable_roles.append(rname)

            def _exec_role(rname: str) -> tuple[str, dict[str, Any]]:
                rinfo = role_map[rname]
                rmodel = rinfo.get("model")
                if rmodel and agent_models and rmodel not in agent_models:
                    rmodel = None
                t_lim = float(rinfo["timeout_minutes"]) * 60.0 if (enforce_timeout and rinfo.get("timeout_minutes")) else None
                rsid = str(uuid.uuid4())
                res = runner.invoke(
                    prompt=rinfo["prompt"],
                    cwd=project_dir,
                    session_id=rsid,
                    resume=False,
                    model=rmodel,
                    is_supervisor=False,
                    timeout_seconds=t_lim,
                    tag=f"iter{it}.{rname}",
                    action_policy=action_policy,
                )
                if res["timed_out"]:
                    harvest = runner.invoke(
                        prompt="Your time limit was reached. Do NOT run new commands or edits. Reply immediately with your final report, measured run IDs, and artifact paths.",
                        cwd=project_dir,
                        session_id=rsid,
                        resume=True,
                        model=rmodel,
                        is_supervisor=False,
                        timeout_seconds=300.0,
                        tag=f"iter{it}.{rname}.final_report",
                        max_turns=4,
                        action_policy="readonly_diagnose",
                    )
                    if harvest["text"]:
                        res["text"] = harvest["text"]
                        res["cost_usd"] = max(res["cost_usd"], harvest["cost_usd"])
                (iter_dir / f"{rname}_output.json").write_text(
                    json.dumps(res, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
                return rname, res

            if runnable_roles:
                with concurrent.futures.ThreadPoolExecutor(max_workers=len(runnable_roles)) as pool:
                    futs = [pool.submit(_exec_role, rn) for rn in runnable_roles]
                    for fut in concurrent.futures.as_completed(futs):
                        rn, rres = fut.result()
                        role_outputs[rn] = rres
                        team_cost += rres["cost_usd"]
                        team_tokens += rres["tokens"]

        if is_ro:
            post_team_git_snap = rsi_adjudicate.default_git_identity(project_dir)
            if pre_team_git_snap != post_team_git_snap:
                rsi_adjudicate.restore_worktree_snapshot(project_dir, accepted_before.get("worktree_snapshot"))

        # Allow deployment role to enrich candidate_manifest.json (expected_identity, reverse_cmds, skills_used)
        att_st_path = iter_dir / "attempts" / attempt_id / "attempt_state.json"
        att_st = json.loads(att_st_path.read_text(encoding="utf-8"))
        if cand_manifest_path.is_file():
            try:
                updated_cm = json.loads(cand_manifest_path.read_text(encoding="utf-8"))
                att_st["candidate_manifest"].update(updated_cm)
                if updated_cm.get("candidate_id"):
                    att_st["candidate_id"] = str(updated_cm["candidate_id"])
            except Exception:
                pass
        # For pure local git repos (no custom identity_cmd), pin the post-team mutated git identity if changed from A.
        # For remote/custom identity_cmd targets, deployment role MUST explicitly write expected_identity into candidate_manifest.json.
        if (not is_ro) and (not att_st["candidate_manifest"].get("expected_identity")) and (not accepted_before.get("identity_cmd")):
            live_git_after = rsi_adjudicate.default_git_identity(project_dir)
            if live_git_after != accepted_before.get("target_identity"):
                att_st["candidate_manifest"]["expected_identity"] = live_git_after
        rsi_adjudicate.atomic_write_json(att_st_path, att_st)

        # ---- 4. OFFICIAL HARNESS ADJUDICATION (always completes even if budget just ran out!) ----
        verdict_doc = rsi_adjudicate.adjudicate_attempt(
            project_dir=project_dir,
            run_dir=run_dir,
            iteration=it,
            attempt_id=attempt_id,
        )
        accepted_now = json.loads((run_dir / "accepted_baseline.json").read_text(encoding="utf-8"))

        budget_state["spent_usd"] += team_cost
        budget_state["spent_tokens"] += team_tokens
        with budget_log.open("a", encoding="utf-8") as fh:
            fh.write(
                f"| {it} | team | {team_cost:.4f} | {budget_state['spent_usd']:.4f} | {team_tokens} | "
                f"{verdict_doc['verdict']} | {accepted_now['score']} |\n"
            )

        # ---- 5. ASSEMBLE TEAM_OUTPUT.md FOR NEXT SUPERVISOR REFLECTION ----
        op_notes = (run_dir / "OPERATOR_NOTES.md").read_text(encoding="utf-8") if (run_dir / "OPERATOR_NOTES.md").is_file() else ""
        eval_tail = (iter_dir / "official_eval.txt").read_text(encoding="utf-8")[-1500:] if (iter_dir / "official_eval.txt").is_file() else "(no eval stdout)"
        out_sections = [
            f"# Team Output — Iteration {it}",
            f"Task: {task} | Direction: `{direction}` | Date: {now_iso()}",
            f"Roles: {', '.join(r['name'] for r in plan['roles'])}",
            f"\n## Official Harness Verdict (`{verdict_doc['verdict']}`)",
            f"- Reason: {verdict_doc['reason']}",
            f"- Accepted Baseline: `{accepted_now['baseline_id']}` (score={accepted_now['score']})",
            f"- Recovery / Live Target Status: `{verdict_doc['recovery_status']}`",
            f"- Direction Consecutive Failures (`{direction}`): {verdict_doc['direction_consecutive_failures']}",
            f"\n## Official Eval Output Tail\n```\n{eval_tail}\n```",
        ]
        if op_notes:
            out_sections.append(f"\n## Operator Notes\n{op_notes}")
        for r in plan["roles"]:
            rn = r["name"]
            ro = role_outputs.get(rn) or {}
            tail = "\n".join(str(ro.get("text") or "(no output)").splitlines()[-60:])
            out_sections.append(f"\n## Agent: {rn} (duration={ro.get('duration_seconds', 0)}s)\n{tail}")

        team_output_text = "\n".join(out_sections) + "\n"
        (iter_dir / "TEAM_OUTPUT.md").write_text(team_output_text, encoding="utf-8")
        (run_dir / "TEAM_OUTPUT.md").write_text(team_output_text, encoding="utf-8")

        with (run_dir / "EVOLUTION_HISTORY.md").open("a", encoding="utf-8") as fh:
            fh.write(
                f"## Iteration {it} ({now_iso()})\n"
                f"- Roles: `{[r['name'] for r in plan['roles']]}` | Phases: `{plan['phases']}`\n"
                f"- Direction: `{direction}` | Verdict: **{verdict_doc['verdict']}** — {verdict_doc['reason']}\n"
                f"- Accepted Baseline: `{accepted_now['baseline_id']}` (score={accepted_now['score']})\n\n"
            )

        if mode == "persistent" and 0 < supervisor_refresh_cost < sup_cost:
            refresh_next = True

        completed_iters += 1

        if not verdict_doc.get("can_start_next_iter", True):
            stop_reason = f"target_recovery_failed ({verdict_doc.get('recovery_error') or verdict_doc['reason']})"
            break

        b_stop = budget_exhausted()
        if b_stop:
            stop_reason = b_stop
            break

    final_status = rsi_adjudicate.audit_status(project_dir, run_dir)
    return {
        "ok": final_status["can_start_next_iter"],
        "completed_iterations": completed_iters,
        "stopped_reason": stop_reason,
        "budget": budget_state,
        "supervisor_session_id": session_id,
        "status": final_status,
    }


def verify_committed_or_accepted_state(
    project_dir: Path,
    run_dir: Path,
    repeats: int = 3,
    min_retention_ratio: float = 0.90,
) -> dict[str, Any]:
    """Independent 3x re-verification confirming live identity, SLA guardrails, and accepted baseline score."""
    import statistics as _stats

    project_dir = project_dir.resolve()
    run_dir = run_dir.resolve()
    accepted = json.loads((run_dir / "accepted_baseline.json").read_text(encoding="utf-8"))
    spec = rsi_adjudicate.load_eval_spec(Path(accepted["eval_spec_path"]))
    eval_cmd = str(spec.get("eval_cmd") or "bash .kpbot/rsi/eval.sh")
    identity_cmd = accepted.get("identity_cmd")
    expected_id = accepted.get("target_identity")

    issues: list[str] = []
    contract_ok, contract_reason = rsi_adjudicate.verify_frozen_contract(project_dir, accepted)
    if not contract_ok:
        issues.append(f"frozen_contract_tampered: {contract_reason}")
    pre_obs = rsi_adjudicate.read_live_target_identity(project_dir, run_dir, identity_cmd)
    pre_ok, pre_reason = rsi_adjudicate.identities_match(pre_obs, expected_id, require_expected=True)
    if not pre_ok:
        issues.append(f"pre_verify_identity_mismatch: {pre_reason}")

    reads: list[float] = []
    max_p99 = spec.get("max_p99_ms")
    p99_stat_mode = str(spec.get("p99_stat_mode") or "per_repeat").strip().lower()
    default_g_stat_mode = str(spec.get("guardrail_stat_mode") or "per_repeat").strip().lower()
    guardrails = spec.get("guardrails") if isinstance(spec.get("guardrails"), list) else []
    baseline_metrics = accepted.get("metrics") or {}
    observed_p99s: list[float] = []
    guardrail_observed: dict[str, list[float]] = {}
    median_guardrails: list[dict[str, Any]] = []
    max_err = spec.get("max_error_rate")
    metrics_path = run_dir / "verify_metrics.json"
    ok = pre_ok and contract_ok
    if pre_ok and contract_ok:
        for i in range(repeats):
            if metrics_path.is_file():
                metrics_path.unlink()
            rc, out, err = rsi_adjudicate.run_shell_capture(
                eval_cmd,
                project_dir,
                timeout_sec=float(spec.get("eval_timeout_seconds") or 600),
                env_extra={"RSI_METRICS_OUT": str(metrics_path), "RSI_EVAL_REPEAT": str(i + 1)},
            )
            parsed = rsi_adjudicate.parse_single_eval_output(rc, out, err, metrics_path)
            sc = parsed["score"]
            m = parsed.get("metrics") or {}
            if m.get("correctness_passed") is False:
                ok = False
                issues.append(f"repeat {i + 1}: correctness_passed=false")
            elif rc != 0 or sc is None or sc <= 0:
                ok = False
                issues.append(f"repeat {i + 1}: eval failed (rc={rc}, score={sc})")
            else:
                if max_p99 is not None:
                    if m.get("p99_ms") is None:
                        ok = False
                        issues.append(f"repeat {i + 1}: missing required SLA metric p99_ms (max_p99_ms={max_p99})")
                    else:
                        p99_val = float(m["p99_ms"])
                        observed_p99s.append(p99_val)
                        if p99_stat_mode != "median" and p99_val > float(max_p99):
                            ok = False
                            issues.append(f"repeat {i + 1}: p99_ms={p99_val} > max_p99_ms={max_p99}")
                if max_err is not None:
                    if m.get("error_rate") is None:
                        ok = False
                        issues.append(f"repeat {i + 1}: missing required SLA metric error_rate (max_error_rate={max_err})")
                    elif float(m["error_rate"]) > float(max_err):
                        ok = False
                        issues.append(f"repeat {i + 1}: error_rate={m['error_rate']} > max_error_rate={max_err}")
                elif m.get("error_rate") is not None and float(m["error_rate"]) > 0.0:
                    ok = False
                    issues.append(f"repeat {i + 1}: error_rate={m['error_rate']} > default max_error_rate=0.0")
                for g in guardrails:
                    if not isinstance(g, dict):
                        continue
                    g_metric = str(g.get("metric") or "").strip()
                    g_op = str(g.get("op") or "").strip()
                    if not g_metric or not g_op or g.get("value") is None:
                        continue
                    g_req = bool(g.get("required", True))
                    g_stat_mode = str(g.get("stat_mode") or default_g_stat_mode).strip().lower()
                    raw_v = m.get(g_metric)
                    if raw_v is None:
                        if g_req:
                            ok = False
                            issues.append(f"repeat {i + 1}: missing required guardrail metric '{g_metric}'")
                        continue
                    obs_v = float(raw_v)
                    guardrail_observed.setdefault(g_metric, []).append(obs_v)
                    if g_stat_mode == "median":
                        if i == 0:
                            median_guardrails.append(g)
                    else:
                        g_err = rsi_adjudicate._evaluate_guardrail_value(g, obs_v, baseline_metrics, f"repeat {i + 1}")
                        if g_err is not None:
                            ok = False
                            issues.append(g_err[1])
                reads.append(float(sc))

    if max_p99 is not None and p99_stat_mode == "median" and observed_p99s:
        med_p99 = round(_stats.median(observed_p99s), 6)
        if med_p99 > float(max_p99):
            ok = False
            issues.append(f"p99_stat_mode=median: median_p99_ms={med_p99} > max_p99_ms={max_p99} (observed={observed_p99s})")
    for g in median_guardrails:
        gm = str(g["metric"]).strip()
        vals = guardrail_observed.get(gm) or []
        if vals:
            g_err = rsi_adjudicate._evaluate_guardrail_value(g, round(_stats.median(vals), 6), baseline_metrics, "median")
            if g_err is not None:
                ok = False
                issues.append(g_err[1])

    post_obs = rsi_adjudicate.read_live_target_identity(project_dir, run_dir, identity_cmd)
    post_ok, post_reason = rsi_adjudicate.identities_match(post_obs, expected_id, require_expected=True)
    if not post_ok:
        ok = False
        issues.append(f"post_verify_identity_mismatch: {post_reason}")

    kept = [r for r in reads if r >= 0.98 * max(reads)] if reads else []
    accepted_score = float(accepted.get("score") or 0.0)
    verified_median = round(_stats.median(reads), 6) if reads else None
    score_consistent = True
    if accepted_score > 0 and verified_median is not None:
        if verified_median < accepted_score * min_retention_ratio:
            score_consistent = False
            ok = False
            issues.append(
                f"verified_score_regression: median={verified_median} < {min_retention_ratio:.2f} * accepted_score={accepted_score}"
            )

    res = {
        "verified_at": now_iso(),
        "baseline_id": accepted["baseline_id"],
        "accepted_score": accepted_score,
        "verified_median_score": verified_median,
        "identity_verified": pre_ok and post_ok,
        "score_consistent": score_consistent,
        "verified": bool(ok and len(kept) > 0 and pre_ok and post_ok and score_consistent),
        "reads": reads,
        "kept_co_tenant_filtered": kept,
        "issues": issues,
    }
    (run_dir / "verified_auto.json").write_text(json.dumps(res, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return res


def _resolve_run_dir(project_dir: Path, run_dir: Path | None) -> Path:
    if run_dir is not None:
        return run_dir.resolve()
    cur_ptr = project_dir / ".kpbot" / "rsi" / "current_run.txt"
    if not cur_ptr.is_file():
        raise FileNotFoundError(f"No current_run.txt at {cur_ptr}; run `init` first or pass --run-dir")
    rid = cur_ptr.read_text(encoding="utf-8").strip()
    return (project_dir / ".kpbot" / "rsi" / "runs" / rid).resolve()


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        waited_pid, _ = os.waitpid(pid, os.WNOHANG)
        if waited_pid == pid:
            return False
    except ChildProcessError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        cp = subprocess.run(["ps", "-o", "state=", "-p", str(pid)], capture_output=True, text=True, timeout=2)
        if cp.returncode == 0 and cp.stdout.strip().startswith("Z"):
            return False
    except Exception:
        pass
    return True


def _read_process_identity(pid: int) -> dict[str, Any] | None:
    if not _is_pid_alive(pid):
        return None
    try:
        cp_pg = subprocess.run(["ps", "-o", "pgid=", "-p", str(pid)], capture_output=True, text=True, timeout=2)
        cp_ls = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, timeout=2)
        cp_cmd = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, timeout=2)
        if cp_pg.returncode != 0 or cp_cmd.returncode != 0:
            return None
        pgid_str = cp_pg.stdout.strip()
        return {
            "pid": pid,
            "pgid": int(pgid_str) if pgid_str.isdigit() else None,
            "lstart": cp_ls.stdout.strip(),
            "cmdline": cp_cmd.stdout.strip(),
        }
    except Exception:
        return None


def _matches_daemon_identity(pid: int, daemon_doc: dict[str, Any] | None) -> tuple[bool, str, dict[str, Any] | None]:
    """Verify PID still belongs to THIS RSI daemon process group (prevents PID-reuse mis-kills)."""
    live = _read_process_identity(pid)
    if live is None:
        return False, "process_not_alive", None
    if live.get("pgid") != pid:
        return False, f"pgid_mismatch (pgid={live.get('pgid')} != pid={pid})", live
    cmdline = str(live.get("cmdline") or "")
    if "rsi_harness.py" not in cmdline:
        return False, f"cmdline_not_rsi_harness ({cmdline[:80]})", live
    rec_lstart = (daemon_doc or {}).get("process_lstart")
    if rec_lstart and live.get("lstart") and live["lstart"] != rec_lstart:
        return False, f"lstart_mismatch ({live['lstart']} != {rec_lstart})", live
    rec_run_dir = (daemon_doc or {}).get("run_dir")
    if rec_run_dir and str(rec_run_dir) not in cmdline:
        return False, "run_dir_not_in_cmdline", live
    return True, "matched", live


def _cleanup_daemon_meta_if_self(run_dir: Path) -> None:
    daemon_meta_path = run_dir / "daemon.json"
    if not daemon_meta_path.is_file():
        return
    try:
        doc = json.loads(daemon_meta_path.read_text(encoding="utf-8"))
        if int(doc.get("pid") or 0) == os.getpid():
            daemon_meta_path.unlink(missing_ok=True)
    except Exception:
        pass


def start_daemon(
    project_dir: Path,
    run_dir: Path,
    run_args: list[str],
    resolved_runner: str,
) -> dict[str, Any]:
    """Launch `rsi_harness.py run` as an independent background daemon managed by the Skill."""
    project_dir = project_dir.resolve()
    run_dir = run_dir.resolve()
    daemon_meta_path = run_dir / "daemon.json"
    if daemon_meta_path.is_file():
        prev = json.loads(daemon_meta_path.read_text(encoding="utf-8"))
        prev_pid = int(prev.get("pid") or 0)
        ok_match, _, _ = _matches_daemon_identity(prev_pid, prev)
        if ok_match:
            return {
                "started": False,
                "already_running": True,
                "pid": prev_pid,
                "run_dir": str(run_dir),
                "daemon": prev,
            }
        # Clean up stale or PID-reused daemon.json before starting a fresh daemon
        daemon_meta_path.unlink(missing_ok=True)

    eval_sh = _resolve_run_file(project_dir, run_dir, "eval.sh")
    if is_placeholder_eval_script(eval_sh):
        raise RuntimeError(
            f"{eval_sh} still contains the template placeholder ('SCORE: 1.0'). "
            "Synthesize a real project evaluation script via `init --overwrite-eval --eval-cmd-body ...` before starting."
        )

    log_path = run_dir / "harness.log"
    cmd = [sys.executable, str(Path(__file__).resolve()), "run", "--project-dir", str(project_dir), "--run-dir", str(run_dir)] + run_args
    with log_path.open("a", encoding="utf-8") as log_fh:
        proc = subprocess.Popen(
            cmd,
            cwd=str(project_dir),
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    proc_id = _read_process_identity(proc.pid) or {}
    doc = {
        "started_at": now_iso(),
        "pid": proc.pid,
        "pgid": proc_id.get("pgid", proc.pid),
        "process_lstart": proc_id.get("lstart", ""),
        "process_cmdline": proc_id.get("cmdline", " ".join(cmd)),
        "runner": resolved_runner,
        "log_path": str(log_path),
        "run_dir": str(run_dir),
        "command": cmd,
    }
    daemon_meta_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"started": True, "already_running": False, **doc}


def daemon_status(project_dir: Path, run_dir: Path) -> dict[str, Any]:
    """Unified natural-language progress query helper: verified daemon liveness + 4-question status + budget + log."""
    project_dir = project_dir.resolve()
    run_dir = run_dir.resolve()
    daemon_meta_path = run_dir / "daemon.json"
    daemon_doc = json.loads(daemon_meta_path.read_text(encoding="utf-8")) if daemon_meta_path.is_file() else None
    pid = int((daemon_doc or {}).get("pid") or 0)
    alive, id_reason, _ = _matches_daemon_identity(pid, daemon_doc) if daemon_doc else (False, "no_daemon_file", None)
    if daemon_doc and not alive:
        daemon_meta_path.unlink(missing_ok=True)
    pause_file = project_dir / ".kpbot" / "rsi" / "PAUSE"
    audit = rsi_adjudicate.audit_status(project_dir, run_dir, refresh_live=True)

    budget_tail: list[str] = []
    if (run_dir / "BUDGET.md").is_file():
        budget_tail = (run_dir / "BUDGET.md").read_text(encoding="utf-8", errors="replace").splitlines()[-10:]

    log_tail: list[str] = []
    if (run_dir / "harness.log").is_file():
        log_tail = (run_dir / "harness.log").read_text(encoding="utf-8", errors="replace").splitlines()[-20:]

    return {
        "checked_at": now_iso(),
        "run_dir": str(run_dir),
        "daemon_running": alive,
        "daemon_pid": pid if alive else None,
        "daemon_identity_check": id_reason,
        "paused_between_iters": pause_file.is_file(),
        "runner": (daemon_doc or {}).get("runner"),
        "audit_status": audit,
        "budget_recent_rows": budget_tail,
        "log_tail": log_tail,
    }


def set_pause_state(project_dir: Path, paused: bool) -> dict[str, Any]:
    pause_file = project_dir.resolve() / ".kpbot" / "rsi" / "PAUSE"
    pause_file.parent.mkdir(parents=True, exist_ok=True)
    if paused:
        pause_file.write_text(f"Paused at {now_iso()}\n", encoding="utf-8")
    else:
        pause_file.unlink(missing_ok=True)
    return {"paused": pause_file.is_file(), "pause_file": str(pause_file), "updated_at": now_iso()}


def stop_daemon(project_dir: Path, run_dir: Path, force: bool = False) -> dict[str, Any]:
    project_dir = project_dir.resolve()
    run_dir = run_dir.resolve()
    pause_info = set_pause_state(project_dir, True)
    daemon_meta_path = run_dir / "daemon.json"
    daemon_doc = json.loads(daemon_meta_path.read_text(encoding="utf-8")) if daemon_meta_path.is_file() else None
    pid = int((daemon_doc or {}).get("pid") or 0)
    matched, match_reason, _ = _matches_daemon_identity(pid, daemon_doc) if daemon_doc else (False, "no_daemon_file", None)

    killed = False
    recovered = None
    stopped_mode = "graceful_pause_after_current_iter"
    if force:
        if matched:
            try:
                os.killpg(pid, signal.SIGTERM)
                time.sleep(0.5)
                still_matched, _, _ = _matches_daemon_identity(pid, daemon_doc)
                if still_matched:
                    os.killpg(pid, signal.SIGKILL)
                killed = True
                stopped_mode = "force_killed_and_recovered"
            except ProcessLookupError:
                pass
            daemon_meta_path.unlink(missing_ok=True)
            pause_info = set_pause_state(project_dir, False)
            recovered = rsi_adjudicate.recover_run(project_dir, run_dir)
        else:
            if daemon_meta_path.is_file():
                daemon_meta_path.unlink(missing_ok=True)
            pause_info = set_pause_state(project_dir, False)
            stopped_mode = f"skipped_identity_mismatch ({match_reason})"

    still_running = bool(_matches_daemon_identity(pid, daemon_doc)[0]) if daemon_doc and not killed else False
    return {
        "stopped_mode": stopped_mode,
        "daemon_pid": pid if pid > 0 else None,
        "daemon_identity_check": match_reason,
        "daemon_still_running": still_running,
        "pause": pause_info,
        "recovery": recovered,
    }


def _add_loop_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--project-dir", type=Path, default=Path.cwd())
    p.add_argument("--run-dir", type=Path, default=None)
    p.add_argument("--mode", choices=("persistent", "stateless"), default="persistent")
    p.add_argument("--runner", choices=("auto", "claude", "opencode", "codex", "custom"), default="auto")
    p.add_argument("--custom-runner-cmd", default=None)
    p.add_argument("--auth-mode", choices=("inherit", "oauth"), default="inherit")
    p.add_argument("--disallowed-tools", default="")
    p.add_argument(
        "--allow-dangerously-skip-permissions",
        action="store_true",
        help="Explicitly opt-in to non-interactive permission bypass for non-readonly TeamAgent turns (never applied to Supervisor or readonly_diagnose)",
    )
    p.add_argument("--max-iters", type=int, default=10)
    p.add_argument("--max-team-size", type=int, default=None, help="Max TeamAgent roles per iteration (defaults to eval_spec.yaml max_team_size or 3)")
    p.add_argument("--budget-usd", type=float, default=200.0)
    p.add_argument("--budget-tokens", type=int, default=0)
    p.add_argument("--max-wall-minutes", type=float, default=0.0)
    p.add_argument("--start-iter", type=int, default=1)
    p.add_argument("--resume-session-id", default=None)
    p.add_argument("--supervisor-model", default=None)
    p.add_argument("--agent-models", default="")
    p.add_argument("--supervisor-refresh-cost", type=float, default=0.0)
    p.add_argument("--action-policy", default="full_service_opt")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_pre = sub.add_parser("preflight", help="Auto-discover hardware, build/bench clues, installed skills, and available CLI runners")
    p_pre.add_argument("--project-dir", type=Path, default=Path.cwd())

    p_init = sub.add_parser("init", help="Initialize .kpbot/rsi/ workspace and freeze Baseline A")
    p_init.add_argument("--project-dir", type=Path, default=Path.cwd())
    p_init.add_argument("--task", default=None)
    p_init.add_argument("--run-id", default=None)
    p_init.add_argument("--primary-metric", default="throughput_score")
    p_init.add_argument("--min-gain-pct", type=float, default=2.0)
    p_init.add_argument("--max-p99-ms", type=float, default=None)
    p_init.add_argument(
        "--p99-stat-mode",
        choices=("per_repeat", "median"),
        default="per_repeat",
        help="How max_p99_ms is enforced across repeats: per_repeat (strict default) or median",
    )
    p_init.add_argument("--max-error-rate", type=float, default=None)
    p_init.add_argument("--guardrails-json", default=None, help="JSON list of {metric, op, value, required?, lower_is_better?, stat_mode?}")
    p_init.add_argument(
        "--opt-scope",
        choices=("core_code_and_build", "config_tuning_only", "code_and_bench_defaults"),
        default="core_code_and_build",
        help="Explicit optimization scope boundary recorded in eval_spec.yaml and task.md",
    )
    p_init.add_argument(
        "--commit-on-accept",
        choices=("auto", "always", "patch_only", "never"),
        default="auto",
        help="Per-ACCEPT persistence policy: auto (dedicated-branch local git commit + patch + record when code changed), always, patch_only, or never",
    )
    p_init.add_argument(
        "--rsi-branch",
        default=None,
        help="Dedicated local git branch name for accepted RSI commits (defaults to kpbot/rsi/<run_id>; never commits directly to master/main)",
    )
    p_init.add_argument("--max-team-size", type=int, default=3, help="Max TeamAgent roles per iteration (persisted in eval_spec.yaml; default 3)")
    p_init.add_argument("--repeats", type=int, default=3)
    p_init.add_argument("--eval-cmd-body", default=None)
    p_init.add_argument("--overwrite-eval", action="store_true")
    p_init.add_argument("--skip-baseline-eval", action="store_true")
    p_init.add_argument(
        "--new-case",
        action="store_true",
        help="Start a brand-new isolated optimization case/workload in this repo without overwriting previous runs' eval.sh/eval_spec.yaml/task.md",
    )

    p_lruns = sub.add_parser("list-runs", help="List all optimization cases/runs recorded in this workspace")
    p_lruns.add_argument("--project-dir", type=Path, default=Path.cwd())

    p_srun = sub.add_parser("select-run", help="Switch active optimization run (.kpbot/rsi/current_run.txt) to an existing run_id")
    p_srun.add_argument("--project-dir", type=Path, default=Path.cwd())
    p_srun.add_argument("--run-id", required=True)

    p_run = sub.add_parser("run", help="Run outer RSI Supervisor -> Team -> Official Adjudication loop")
    _add_loop_args(p_run)

    p_daemon = sub.add_parser("start-daemon", help="Auto-launch background Mode A RSI daemon without human terminal commands")
    _add_loop_args(p_daemon)

    p_dstat = sub.add_parser("daemon-status", help="Inspect background daemon liveness, 4-question status, budget, and log tail")
    p_dstat.add_argument("--project-dir", type=Path, default=Path.cwd())
    p_dstat.add_argument("--run-dir", type=Path, default=None)

    p_pause = sub.add_parser("pause", help="Safely pause between iterations via .kpbot/rsi/PAUSE")
    p_pause.add_argument("--project-dir", type=Path, default=Path.cwd())

    p_resume = sub.add_parser("resume", help="Clear .kpbot/rsi/PAUSE to resume background iterations")
    p_resume.add_argument("--project-dir", type=Path, default=Path.cwd())

    p_stop = sub.add_parser("stop-daemon", help="Gracefully pause or force-stop background daemon and verify target recovery")
    p_stop.add_argument("--project-dir", type=Path, default=Path.cwd())
    p_stop.add_argument("--run-dir", type=Path, default=None)
    p_stop.add_argument("--force", action="store_true")

    p_note = sub.add_parser("note", help="Append factual non-hint information to OPERATOR_NOTES.md")
    p_note.add_argument("--project-dir", type=Path, default=Path.cwd())
    p_note.add_argument("--run-dir", type=Path, default=None)
    p_note.add_argument("--message", required=True)

    p_ver = sub.add_parser("verify", help="Run 3x independent verification of accepted baseline")
    p_ver.add_argument("--project-dir", type=Path, default=Path.cwd())
    p_ver.add_argument("--run-dir", type=Path, default=None)
    p_ver.add_argument("--repeats", type=int, default=3)

    args = parser.parse_args(argv)

    if args.cmd == "preflight":
        sys.stdout.write(json.dumps(preflight_workspace(args.project_dir), ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.cmd == "list-runs":
        sys.stdout.write(json.dumps({"project_dir": str(args.project_dir.resolve()), "runs": list_rsi_runs(args.project_dir)}, ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.cmd == "select-run":
        sys.stdout.write(json.dumps(select_rsi_run(args.project_dir, args.run_id), ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.cmd == "init":
        guardrails_list = json.loads(args.guardrails_json) if args.guardrails_json else None
        res = init_rsi_workspace(
            project_dir=args.project_dir,
            task_name=args.task,
            run_id=args.run_id,
            primary_metric=args.primary_metric,
            min_gain_pct=args.min_gain_pct,
            max_p99_ms=args.max_p99_ms,
            p99_stat_mode=args.p99_stat_mode,
            max_error_rate=args.max_error_rate,
            guardrails=guardrails_list,
            optimization_scope=args.opt_scope,
            commit_on_accept=args.commit_on_accept,
            rsi_branch=args.rsi_branch,
            max_team_size=args.max_team_size,
            repeats=args.repeats,
            eval_body_cmd=args.eval_cmd_body,
            skip_baseline_eval=args.skip_baseline_eval,
            overwrite_eval=args.overwrite_eval,
            new_case=args.new_case,
        )
        sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.cmd == "run":
        proj = args.project_dir.resolve()
        rdir = _resolve_run_dir(proj, args.run_dir)
        runner = AgentRunner(
            runner_kind=args.runner,
            auth_mode=args.auth_mode,
            disallowed_tools=args.disallowed_tools,
            custom_cmd_template=args.custom_runner_cmd,
            project_dir=proj,
            action_policy=args.action_policy,
            allow_dangerously_skip_permissions=args.allow_dangerously_skip_permissions,
        )
        models_set = {m.strip() for m in args.agent_models.split(",") if m.strip()} or None
        try:
            res = run_rsi_loop(
                project_dir=proj,
                run_dir=rdir,
                runner=runner,
                mode=args.mode,
                max_iters=args.max_iters,
                max_team_size=args.max_team_size,
                budget_usd=args.budget_usd,
                budget_tokens=args.budget_tokens,
                max_wall_minutes=args.max_wall_minutes,
                start_iter=args.start_iter,
                resume_session_id=args.resume_session_id,
                supervisor_model=args.supervisor_model,
                agent_models=models_set,
                supervisor_refresh_cost=args.supervisor_refresh_cost,
                action_policy=args.action_policy,
            )
        finally:
            _cleanup_daemon_meta_if_self(rdir)
        sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2) + "\n")
        return 0 if res.get("ok") else 3

    if args.cmd == "start-daemon":
        proj = args.project_dir.resolve()
        rdir = _resolve_run_dir(proj, args.run_dir)
        resolved = resolve_runner_kind(args.runner, proj)
        fwd: list[str] = [
            "--mode", args.mode,
            "--runner", resolved,
            "--auth-mode", args.auth_mode,
            "--max-iters", str(args.max_iters),
            "--budget-usd", str(args.budget_usd),
            "--budget-tokens", str(args.budget_tokens),
            "--max-wall-minutes", str(args.max_wall_minutes),
            "--start-iter", str(args.start_iter),
            "--supervisor-refresh-cost", str(args.supervisor_refresh_cost),
            "--action-policy", args.action_policy,
        ]
        if args.max_team_size is not None:
            fwd.extend(["--max-team-size", str(args.max_team_size)])
        if args.allow_dangerously_skip_permissions:
            fwd.append("--allow-dangerously-skip-permissions")
        if args.custom_runner_cmd:
            fwd.extend(["--custom-runner-cmd", args.custom_runner_cmd])
        if args.disallowed_tools:
            fwd.extend(["--disallowed-tools", args.disallowed_tools])
        if args.resume_session_id:
            fwd.extend(["--resume-session-id", args.resume_session_id])
        if args.supervisor_model:
            fwd.extend(["--supervisor-model", args.supervisor_model])
        if args.agent_models:
            fwd.extend(["--agent-models", args.agent_models])
        res = start_daemon(proj, rdir, fwd, resolved)
        sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.cmd == "daemon-status":
        proj = args.project_dir.resolve()
        rdir = _resolve_run_dir(proj, args.run_dir)
        sys.stdout.write(json.dumps(daemon_status(proj, rdir), ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.cmd == "pause":
        sys.stdout.write(json.dumps(set_pause_state(args.project_dir, True), ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.cmd == "resume":
        sys.stdout.write(json.dumps(set_pause_state(args.project_dir, False), ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.cmd == "stop-daemon":
        proj = args.project_dir.resolve()
        rdir = _resolve_run_dir(proj, args.run_dir)
        sys.stdout.write(json.dumps(stop_daemon(proj, rdir, force=args.force), ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.cmd == "note":
        proj = args.project_dir.resolve()
        rdir = _resolve_run_dir(proj, args.run_dir)
        np = rdir / "OPERATOR_NOTES.md"
        np.parent.mkdir(parents=True, exist_ok=True)
        with np.open("a", encoding="utf-8") as fh:
            fh.write(f"- [{now_iso()}] {args.message}\n")
        sys.stdout.write(json.dumps({"ok": True, "notes_path": str(np)}, ensure_ascii=False) + "\n")
        return 0

    if args.cmd == "verify":
        proj = args.project_dir.resolve()
        rdir = _resolve_run_dir(proj, args.run_dir)
        res = verify_committed_or_accepted_state(proj, rdir, args.repeats)
        sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2) + "\n")
        return 0 if res["verified"] else 2

    return 64


if __name__ == "__main__":
    sys.exit(main())
