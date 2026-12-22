#!/usr/bin/env python3
"""Harness official evaluator, candidate identity verifier, and 4-state baseline state machine (P0-3 & P1-2).

Enforces Kunpeng RSI P0-3 ("正式评测后怎样确定下一轮基线") and P1-2 ("软件候选交付"):
  - Strictly separates `accepted_baseline.json` (State A: only writable by this Harness)
    from `observed_target_state.json` (what was last read back live from the target machine).
  - Pre-eval & Post-eval live target identity verification: prevents misattributing results when
    deployment silently left A running on a remote node or crashed mid-run.
  - Frozen business SLA evaluation: checks exit code (even if `SCORE: <x>` was printed, non-zero
    exit enters `INCONCLUSIVE`, fixing raw EAT's `|| true` blind-score bug), correctness, P99 /
    error-rate hard guardrails, repeat noise / 95% bootstrap CI, and minimum meaningful gain.
  - 4-State Adjudication & Target Recovery:
      1. `ACCEPT`: B verified, correctness & guardrails pass, gain >= threshold -> CAS-promote A -> B.
      2. `REJECT`: correctness failure, guardrail violation, or no meaningful gain -> rollback to A & verify A.
      3. `INCONCLUSIVE`: identity mismatch, non-zero eval exit, missing score/logs, or excessive noise ->
         archive B, keep baseline at A, restore & verify A when target was mutated.
      4. `RECOVERY_FAILED`: restore script fails or post-restore live identity/health != A ->
         preserve accepted_baseline A, record live diff, and hard-block dependent next iterations.
  - Crash-Restart Idempotency (`recover`): persists attempt phase & eval records before/after eval so
    restarts complete missing adjudication or target verification without duplicate baseline promotion.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import shlex
import statistics
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import rsi_resource_guard  # noqa: E402
from rsi_resource_guard import TargetLease  # noqa: E402

SCORE_RE = re.compile(r"^SCORE:\s*([-\d.]+)", re.M)


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def append_jsonl(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def load_eval_spec(spec_path: Path) -> dict[str, Any]:
    """Load JSON or simple YAML eval_spec."""
    text = spec_path.read_text(encoding="utf-8")
    try:
        return json.loads(text)
    except Exception:
        pass
    try:
        import yaml  # type: ignore

        loaded = yaml.safe_load(text)
        if isinstance(loaded, dict):
            return loaded
    except Exception:
        pass

    out: dict[str, Any] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        k, _, v = line.partition(":")
        k = k.strip()
        v = v.split("#", 1)[0].strip().strip("\"'")
        if v.lower() in ("true", "false"):
            out[k] = v.lower() == "true"
        elif v.lower() in ("null", "~", ""):
            out[k] = None
        else:
            try:
                out[k] = int(v) if re.match(r"^-?\d+$", v) else float(v)
            except ValueError:
                out[k] = v
    return out


def run_shell_capture(cmd: str, cwd: Path, timeout_sec: float = 600.0, env_extra: dict[str, str] | None = None) -> tuple[int, str, str]:
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    try:
        cp = subprocess.run(
            ["bash", "-c", cmd],
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
        )
        return cp.returncode, cp.stdout or "", cp.stderr or ""
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or ""))
        err = (exc.stderr.decode() if isinstance(exc.stderr, bytes) else (exc.stderr or ""))
        return 124, out, err + f"\n[harness] command timed out after {timeout_sec}s"


SNAPSHOT_EXCLUDED_PREFIXES = (
    ".kpbot/",
    ".claude/",
    ".opencode/",
    ".agents/",
    ".dsh/",
    ".trae/",
    ".codebuddy/",
    ".work/",
    "build/",
    "__pycache__/",
)


SNAPSHOT_EXCLUDED_FILES = (".gitignore",)


def _is_excluded_untracked(rel_path: str) -> bool:
    norm = rel_path.strip()
    while norm.startswith("./"):
        norm = norm[2:]
    if norm in SNAPSHOT_EXCLUDED_FILES or norm.endswith((".pyc", ".pyo")) or "/__pycache__/" in f"/{norm}":
        return True
    return any(norm == p.rstrip("/") or norm.startswith(p) for p in SNAPSHOT_EXCLUDED_PREFIXES)


def _resolve_eval_script_path(project_dir: Path, eval_cmd: str) -> Path | None:
    """Resolve the script file invoked by eval_cmd (e.g. `bash .kpbot/rsi/eval.sh`) for contract integrity hashing."""
    try:
        tokens = shlex.split(eval_cmd)
    except ValueError:
        tokens = eval_cmd.split()
    if not tokens:
        return None
    interpreters = {"bash", "sh", "zsh", "python", "python3", "env"}
    for tok in tokens:
        if tok in interpreters or tok.startswith("-") or "=" in tok:
            continue
        cand = Path(tok)
        if not cand.is_absolute():
            cand = project_dir / cand
        if cand.is_file():
            return cand.resolve()
        break
    return None


def compute_frozen_contract_digests(
    project_dir: Path,
    eval_spec_path: Path,
    spec: dict[str, Any],
) -> dict[str, Any]:
    """Compute SHA-256 digests of frozen eval_spec.yaml and the eval script invoked by eval_cmd."""
    resolved_spec = eval_spec_path.resolve()
    eval_cmd = str(spec.get("eval_cmd") or "bash .kpbot/rsi/eval.sh")
    script_path = _resolve_eval_script_path(project_dir, eval_cmd)
    return {
        "eval_spec_path": str(resolved_spec),
        "eval_spec_sha256": hashlib.sha256(resolved_spec.read_bytes()).hexdigest() if resolved_spec.is_file() else None,
        "eval_cmd": eval_cmd,
        "eval_script_path": str(script_path) if script_path else None,
        "eval_script_sha256": hashlib.sha256(script_path.read_bytes()).hexdigest() if (script_path and script_path.is_file()) else None,
    }


def verify_frozen_contract(project_dir: Path, accepted_baseline: dict[str, Any]) -> tuple[bool, str]:
    """Verify frozen eval_spec.yaml and eval script have not been modified since Gate 0 baseline lock."""
    frozen = accepted_baseline.get("frozen_contract_digests")
    if not isinstance(frozen, dict):
        return True, "no_frozen_contract_digests"
    spec_p_str = frozen.get("eval_spec_path") or accepted_baseline.get("eval_spec_path")
    exp_spec_sha = frozen.get("eval_spec_sha256")
    if spec_p_str and exp_spec_sha:
        sp = Path(str(spec_p_str))
        if not sp.is_file():
            return False, f"eval_spec_missing: {sp}"
        cur_spec_sha = hashlib.sha256(sp.read_bytes()).hexdigest()
        if cur_spec_sha != exp_spec_sha:
            return False, f"eval_spec_tampered: {sp} sha256 {cur_spec_sha[:12]} != frozen {exp_spec_sha[:12]}"
    script_p_str = frozen.get("eval_script_path")
    exp_script_sha = frozen.get("eval_script_sha256")
    if script_p_str and exp_script_sha:
        ep = Path(str(script_p_str))
        if not ep.is_file():
            return False, f"eval_script_missing: {ep}"
        cur_script_sha = hashlib.sha256(ep.read_bytes()).hexdigest()
        if cur_script_sha != exp_script_sha:
            return False, f"eval_script_tampered: {ep} sha256 {cur_script_sha[:12]} != frozen {exp_script_sha[:12]}"
    return True, "contract_verified"


def default_git_identity(project_dir: Path) -> dict[str, Any]:
    rc_head, head_out, _ = run_shell_capture("git rev-parse HEAD 2>/dev/null || echo none", project_dir, timeout_sec=10)
    head_val = head_out.strip() if rc_head == 0 else "none"
    if head_val != "none":
        _, diff_out, _ = run_shell_capture("git diff --binary HEAD 2>/dev/null || true", project_dir, timeout_sec=15)
        _, untracked_out, _ = run_shell_capture(
            "git ls-files --others --exclude-standard 2>/dev/null || true", project_dir, timeout_sec=10
        )
        kept_untracked = [
            x.strip() for x in untracked_out.splitlines() if x.strip() and not _is_excluded_untracked(x.strip())
        ]
        h = hashlib.sha256()
        if diff_out:
            h.update(b"DIFF\0")
            h.update(diff_out.encode("utf-8", errors="surrogateescape"))
        for rel in sorted(kept_untracked):
            fp = project_dir / rel
            if fp.is_file():
                h.update(f"\0FILE:{rel}\0".encode("utf-8"))
                h.update(fp.read_bytes())
        dirty_hash = h.hexdigest()[:16] if (diff_out or kept_untracked) else "clean"
    else:
        dirty_hash = "no_git"
    return {
        "git_head": head_val,
        "worktree_dirty_digest": dirty_hash,
    }


def save_worktree_snapshot(project_dir: Path, run_dir: Path, baseline_id: str) -> dict[str, Any] | None:
    """Save git HEAD + tracked binary diff + untracked source files so default repo mode can auto-rollback."""
    rc_git, inside, _ = run_shell_capture("git rev-parse --is-inside-work-tree 2>/dev/null || echo false", project_dir, timeout_sec=10)
    if rc_git != 0 or inside.strip() != "true":
        return None
    snap_dir = run_dir / "baselines" / re.sub(r"[^A-Za-z0-9_.-]+", "_", baseline_id)
    if snap_dir.exists():
        import shutil as _shutil
        _shutil.rmtree(snap_dir)
    snap_dir.mkdir(parents=True, exist_ok=True)

    _, head_out, _ = run_shell_capture("git rev-parse HEAD", project_dir, timeout_sec=10)
    git_head = head_out.strip()
    rc_br, br_out, _ = run_shell_capture("git symbolic-ref --short HEAD 2>/dev/null || echo HEAD", project_dir, timeout_sec=10)
    git_branch = br_out.strip() if rc_br == 0 and br_out.strip() else "HEAD"
    _, diff_out, _ = run_shell_capture("git diff --binary HEAD", project_dir, timeout_sec=20)
    patch_file = snap_dir / "tracked.patch"
    patch_file.write_text(diff_out, encoding="utf-8", errors="surrogateescape")

    _, untracked_out, _ = run_shell_capture("git ls-files --others --exclude-standard", project_dir, timeout_sec=10)
    untracked_files: list[str] = []
    untracked_file_hashes: dict[str, str] = {}
    files_root = snap_dir / "untracked"
    for rel in sorted(x.strip() for x in untracked_out.splitlines() if x.strip()):
        if _is_excluded_untracked(rel):
            continue
        src = project_dir / rel
        if src.is_file():
            raw_bytes = src.read_bytes()
            dst = files_root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(raw_bytes)
            untracked_files.append(rel)
            untracked_file_hashes[rel] = hashlib.sha256(raw_bytes).hexdigest()

    meta = {
        "baseline_id": baseline_id,
        "git_head": git_head,
        "git_branch": git_branch,
        "has_patch": bool(diff_out.strip()),
        "untracked_files": untracked_files,
        "untracked_file_hashes": untracked_file_hashes,
    }
    atomic_write_json(snap_dir / "snapshot_meta.json", meta)
    return {"snapshot_dir": str(snap_dir), **meta}


def restore_worktree_snapshot(project_dir: Path, snapshot_info: dict[str, Any] | None) -> tuple[bool, str]:
    if not snapshot_info or not snapshot_info.get("snapshot_dir"):
        return True, "no_git_snapshot"
    snap_dir = Path(snapshot_info["snapshot_dir"])
    meta_path = snap_dir / "snapshot_meta.json"
    if not meta_path.is_file():
        return False, f"snapshot metadata missing at {meta_path}"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    git_head = meta["git_head"]
    snap_branch = str(meta.get("git_branch") or "").strip()

    _, cur_head_out, _ = run_shell_capture("git rev-parse HEAD", project_dir, timeout_sec=10)
    cur_head = cur_head_out.strip()
    rc_cb, cur_br_out, _ = run_shell_capture("git symbolic-ref --short HEAD 2>/dev/null || echo HEAD", project_dir, timeout_sec=10)
    cur_branch = cur_br_out.strip() if rc_cb == 0 and cur_br_out.strip() else "HEAD"

    excl_items = [p.rstrip("/") for p in SNAPSHOT_EXCLUDED_PREFIXES] + list(SNAPSHOT_EXCLUDED_FILES) + ["*.pyc", "*.pyo"]
    excl_flags = " ".join(f"-e '{e}'" for e in excl_items)
    if cur_head == git_head:
        restore_git_cmd = f"git reset --hard HEAD && git clean -fd {excl_flags}"
    else:
        snap_branch_matches_head = False
        if snap_branch and snap_branch != "HEAD":
            rc_sb, sb_sha, _ = run_shell_capture(f"git rev-parse --verify 'refs/heads/{snap_branch}' 2>/dev/null", project_dir, timeout_sec=10)
            snap_branch_matches_head = rc_sb == 0 and sb_sha.strip() == git_head
        if snap_branch_matches_head and cur_branch != snap_branch:
            # Safely switch back to the snapshot's own branch without touching master/main or current branch pointer
            restore_git_cmd = f"git checkout -f '{snap_branch}' && git clean -fd {excl_flags}"
        elif snap_branch and snap_branch != "HEAD" and cur_branch == snap_branch and cur_branch.lower() not in PROTECTED_GIT_BRANCHES:
            restore_git_cmd = f"git reset --hard {git_head} && git clean -fd {excl_flags}"
        else:
            # Never move an unrelated or protected branch (e.g. master/main) with reset --hard; detach safely instead
            restore_git_cmd = f"git checkout -f --detach {git_head} && git clean -fd {excl_flags}"

    rc_co, _, err_co = run_shell_capture(restore_git_cmd, project_dir, timeout_sec=30)
    if rc_co != 0:
        return False, f"git checkout/clean failed: {err_co.strip()}"

    patch_file = snap_dir / "tracked.patch"
    if meta.get("has_patch") and patch_file.is_file() and patch_file.stat().st_size > 0:
        rc_ap, _, err_ap = run_shell_capture(f"git apply --binary '{patch_file}'", project_dir, timeout_sec=30)
        if rc_ap != 0:
            return False, f"git apply baseline patch failed: {err_ap.strip()}"

    files_root = snap_dir / "untracked"
    for rel in meta.get("untracked_files") or []:
        src = files_root / rel
        dst = project_dir / rel
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(src.read_bytes())
    return True, "restored_from_worktree_snapshot"


def read_live_target_identity(
    project_dir: Path,
    run_dir: Path,
    identity_cmd: str | None,
) -> dict[str, Any]:
    if identity_cmd:
        rc, out, err = run_shell_capture(identity_cmd, project_dir, timeout_sec=60)
        if rc != 0:
            obs = {
                "ok": False,
                "observed_at": now_iso(),
                "error": f"identity_cmd exited {rc}: {err.strip() or out.strip()}",
                "identity": None,
            }
        else:
            raw_str = out.strip()
            try:
                parsed = json.loads(raw_str)
                ident = parsed if isinstance(parsed, dict) else {"value": parsed}
            except Exception:
                ident = {"identity_id": raw_str}
            obs = {"ok": True, "observed_at": now_iso(), "identity": ident}
    else:
        obs = {"ok": True, "observed_at": now_iso(), "identity": default_git_identity(project_dir)}

    atomic_write_json(run_dir / "observed_target_state.json", obs)
    return obs


def identities_match(
    observed: dict[str, Any] | None,
    expected: dict[str, Any] | None,
    require_expected: bool = False,
) -> tuple[bool, str]:
    if not observed or not observed.get("ok") or not isinstance(observed.get("identity"), dict):
        return False, f"target identity unreadable: {(observed or {}).get('error', 'missing')}"
    if not expected:
        if require_expected:
            return False, "missing expected_identity pin for non-readonly candidate"
        return True, "no expected identity pin"
    obs_id = observed["identity"]
    for k, v in expected.items():
        if obs_id.get(k) != v:
            return False, f"field '{k}' observed={obs_id.get(k)!r} != expected={v!r}"
    return True, "matched"


def bootstrap_ci_95_gain_pct(
    base_score: float,
    cand_scores: list[float],
    stat_mode: str = "mean",
    iters: int = 400,
) -> tuple[float, float]:
    if not cand_scores or base_score <= 0:
        return 0.0, 0.0
    if len(cand_scores) == 1:
        g = (cand_scores[0] - base_score) / base_score * 100.0
        return g, g
    rng = random.Random(42)
    n = len(cand_scores)
    gains: list[float] = []
    agg = statistics.median if stat_mode == "median" else statistics.mean
    for _ in range(iters):
        sample = [cand_scores[rng.randrange(n)] for _ in range(n)]
        val = agg(sample)
        gains.append((val - base_score) / base_score * 100.0)
    gains.sort()
    lo = gains[int(0.025 * len(gains))]
    hi = gains[int(0.975 * len(gains))]
    return round(lo, 4), round(hi, 4)


def parse_single_eval_output(
    rc: int,
    stdout: str,
    stderr: str,
    metrics_json_path: Path | None,
) -> dict[str, Any]:
    matches = SCORE_RE.findall(stdout)
    score: float | None = float(matches[-1]) if matches else None
    metrics: dict[str, Any] = {}
    if metrics_json_path and metrics_json_path.is_file():
        try:
            loaded = json.loads(metrics_json_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                metrics = loaded
        except Exception:
            pass
    if score is None and metrics.get("score") is not None:
        score = float(metrics["score"])

    return {
        "exit_code": rc,
        "score": score,
        "metrics": metrics,
        "stdout_tail": "\n".join(stdout.splitlines()[-40:]),
        "stderr_tail": "\n".join(stderr.splitlines()[-25:]),
    }


def init_baseline(
    project_dir: Path,
    run_dir: Path,
    eval_spec_path: Path,
    baseline_id: str = "baseline_A0",
    restore_cmd: str = "true",
    health_check_cmd: str = "true",
    identity_cmd: str | None = None,
    expected_identity: dict[str, Any] | None = None,
) -> dict[str, Any]:
    spec = load_eval_spec(eval_spec_path)
    eval_cmd = str(spec.get("eval_cmd") or "bash .kpbot/rsi/eval.sh")
    repeats = max(int(spec.get("repeats") or 1), 1)
    eff_identity_cmd = identity_cmd or spec.get("identity_cmd")
    eff_health_cmd = health_check_cmd if health_check_cmd != "true" else str(spec.get("health_check_cmd") or "true")
    eff_restore_cmd = restore_cmd if restore_cmd != "true" else str(spec.get("restore_cmd") or "true")

    lock_dir = run_dir / "locks"
    with TargetLease(lock_dir, target_id=str(spec.get("target_id") or "default_target"), owner="init_baseline"):
        obs = read_live_target_identity(project_dir, run_dir, eff_identity_cmd)
        if expected_identity:
            ok_id, reason_id = identities_match(obs, expected_identity)
            if not ok_id:
                raise RuntimeError(f"Initial baseline target identity mismatch: {reason_id}")

        rc_h, out_h, err_h = run_shell_capture(eff_health_cmd, project_dir, timeout_sec=60)
        if rc_h != 0:
            raise RuntimeError(f"Initial baseline health check failed ({rc_h}): {err_h or out_h}")

        scores: list[float] = []
        runs_raw: list[dict[str, Any]] = []
        metrics_path = run_dir / "iter_0" / "eval_metrics.json"
        (run_dir / "iter_0").mkdir(parents=True, exist_ok=True)
        for idx in range(repeats):
            if metrics_path.is_file():
                metrics_path.unlink()
            rc, out, err = run_shell_capture(
                eval_cmd,
                project_dir,
                timeout_sec=float(spec.get("eval_timeout_seconds") or 600),
                env_extra={"RSI_METRICS_OUT": str(metrics_path), "RSI_EVAL_REPEAT": str(idx + 1)},
            )
            (run_dir / "iter_0" / f"official_eval_{idx + 1}.txt").write_text(out + ("\n" + err if err else ""), encoding="utf-8")
            parsed = parse_single_eval_output(rc, out, err, metrics_path)
            runs_raw.append(parsed)
            if rc != 0 or parsed["score"] is None or parsed["score"] <= 0:
                raise RuntimeError(
                    f"Initial baseline eval repeat {idx + 1} failed (exit={rc}, score={parsed['score']}): {parsed['stderr_tail'] or parsed['stdout_tail']}"
                )
            scores.append(float(parsed["score"]))

    stat_mode = str(spec.get("stat_mode") or "median")
    agg_score = statistics.median(scores) if stat_mode == "median" else statistics.mean(scores)
    last_metrics = runs_raw[-1].get("metrics") or {}
    snap_info = save_worktree_snapshot(project_dir, run_dir, baseline_id)

    frozen_digests = compute_frozen_contract_digests(project_dir, eval_spec_path, spec)
    baseline_doc = {
        "schema_version": 1,
        "baseline_id": baseline_id,
        "parent_baseline_id": None,
        "accepted_at": now_iso(),
        "score": round(agg_score, 6),
        "raw_scores": scores,
        "stat_mode": stat_mode,
        "metrics": last_metrics,
        "target_identity": obs["identity"],
        "worktree_snapshot": snap_info,
        "restore_cmd": eff_restore_cmd,
        "health_check_cmd": eff_health_cmd,
        "identity_cmd": eff_identity_cmd,
        "eval_spec_path": str(eval_spec_path.resolve()),
        "frozen_contract_digests": frozen_digests,
    }
    atomic_write_json(run_dir / "accepted_baseline.json", baseline_doc)
    return baseline_doc


def _count_direction_failures(ledger_path: Path, direction: str | None) -> int:
    if not direction or not ledger_path.is_file():
        return 0
    streak = 0
    for line in ledger_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except Exception:
            continue
        if row.get("direction") != direction:
            continue
        if row.get("verdict") == "ACCEPT":
            streak = 0
        elif row.get("verdict") in ("REJECT", "INCONCLUSIVE"):
            streak += 1
    return streak


def _infer_direction_from_iter(
    run_dir: Path,
    iteration: int,
    explicit_direction: str | None,
    candidate_manifest: dict[str, Any] | None = None,
) -> str:
    """Resolve direction tag: explicit arg -> candidate_manifest -> <iter_dir>/team_config.md -> 'general'."""
    if explicit_direction and explicit_direction.strip() and explicit_direction.strip() != "general":
        return explicit_direction.strip()
    cm_dir = str((candidate_manifest or {}).get("direction") or "").strip()
    if cm_dir and cm_dir != "general":
        return cm_dir
    tc_path = run_dir / f"iter_{iteration}" / "team_config.md"
    if tc_path.is_file():
        m = re.search(r"^##\s*Direction\s*$\s*([^\n#]+)", tc_path.read_text(encoding="utf-8", errors="replace"), re.M | re.I)
        if m:
            cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", m.group(1).strip())[:48]
            if cleaned:
                return cleaned
    return "general"


def begin_attempt(
    run_dir: Path,
    iteration: int,
    attempt_id: str,
    candidate_manifest: dict[str, Any],
    direction: str = "general",
    is_readonly_round: bool = False,
) -> dict[str, Any]:
    blocker_path = run_dir / "recovery_blocker.json"
    if blocker_path.is_file():
        blocker = json.loads(blocker_path.read_text(encoding="utf-8"))
        raise RuntimeError(
            f"Cannot start attempt '{attempt_id}': target is in RECOVERY_FAILED state ({blocker.get('reason')}). Restore target first."
        )

    accepted = json.loads((run_dir / "accepted_baseline.json").read_text(encoding="utf-8"))
    attempt_dir = run_dir / f"iter_{iteration}" / "attempts" / attempt_id
    attempt_dir.mkdir(parents=True, exist_ok=True)
    eff_direction = _infer_direction_from_iter(run_dir, iteration, direction, candidate_manifest)

    state = {
        "schema_version": 1,
        "iteration": iteration,
        "attempt_id": attempt_id,
        "parent_baseline_id": accepted["baseline_id"],
        "parent_score": accepted["score"],
        "candidate_id": str(candidate_manifest.get("candidate_id") or f"cand_iter{iteration}_{attempt_id}"),
        "candidate_manifest": candidate_manifest,
        "direction": eff_direction,
        "is_readonly_round": is_readonly_round,
        "phase": "pre_eval",
        "eval_completed": False,
        "verdict_written": False,
        "target_verified_after_verdict": False,
        "started_at": now_iso(),
    }
    atomic_write_json(attempt_dir / "attempt_state.json", state)
    atomic_write_json(run_dir / "active_attempt.json", {"attempt_dir": str(attempt_dir), "attempt_id": attempt_id, "iteration": iteration})
    return state


def _evaluate_guardrail_value(
    g: dict[str, Any],
    obs_v: float,
    baseline_metrics: dict[str, Any],
    scope_label: str,
) -> tuple[str, str, dict[str, Any]] | None:
    """Evaluate one custom guardrail against an observed scalar (single repeat or median across repeats)."""
    g_metric = str(g.get("metric") or "").strip()
    g_op = str(g.get("op") or "").strip()
    g_val = float(g["value"])
    g_req = bool(g.get("required", True))
    detail_extra: dict[str, Any] = {
        "scope": scope_label,
        "metric": g_metric,
        "observed": obs_v,
        "op": g_op,
        "threshold": g_val,
    }
    violated = False
    if g_op == ">=":
        violated = obs_v < g_val
    elif g_op == ">":
        violated = obs_v <= g_val
    elif g_op == "<=":
        violated = obs_v > g_val
    elif g_op == "<":
        violated = obs_v >= g_val
    elif g_op == "max_regression_pct":
        base_raw = baseline_metrics.get(g_metric)
        if base_raw is None:
            if g_req:
                return (
                    "INCONCLUSIVE",
                    f"missing_baseline_guardrail_metric ({scope_label}): '{g_metric}' absent in accepted_baseline.metrics",
                    detail_extra,
                )
        else:
            base_f = float(base_raw)
            lower_is_better = bool(g.get("lower_is_better")) or str(g.get("direction") or "").lower() == "lower_is_better"
            if base_f <= 0.0:
                if g_req:
                    detail_extra["baseline"] = base_f
                    return (
                        "INCONCLUSIVE",
                        f"invalid_baseline_guardrail_value ({scope_label}): baseline '{g_metric}'={base_f} <= 0 (cannot evaluate max_regression_pct)",
                        detail_extra,
                    )
            else:
                reg_pct = ((obs_v - base_f) / base_f * 100.0) if lower_is_better else ((base_f - obs_v) / base_f * 100.0)
                detail_extra["baseline"] = base_f
                detail_extra["regression_pct"] = round(reg_pct, 4)
                violated = reg_pct > g_val
    if violated:
        return (
            "REJECT",
            f"custom_guardrail_violated ({scope_label}): {g_metric}={obs_v} failed '{g_op} {g_val}'",
            detail_extra,
        )
    return None


def _decide_from_eval_record(
    attempt_state: dict[str, Any],
    eval_record: dict[str, Any],
    accepted_baseline: dict[str, Any],
    spec: dict[str, Any],
) -> tuple[str, str, dict[str, Any]]:
    """Pure deterministic verdict calculation from persisted pre/post identities & eval outputs."""
    cc = eval_record.get("contract_check")
    if isinstance(cc, dict) and cc.get("ok") is False:
        return (
            "INCONCLUSIVE",
            f"frozen_contract_tampered: {cc.get('reason')}",
            {"contract_tampered": True, "reason": cc.get("reason")},
        )

    if attempt_state.get("is_readonly_round"):
        pre_ok, pre_reason = identities_match(eval_record.get("pre_identity"), accepted_baseline.get("target_identity"))
        if not pre_ok:
            return "INCONCLUSIVE", f"readonly round target identity drifted from accepted baseline: {pre_reason}", {}
        return "INCONCLUSIVE", "readonly_diagnostic_round (baseline pointer preserved at A)", {"readonly_round": True}

    cand_manifest = attempt_state.get("candidate_manifest") or {}
    if cand_manifest.get("no_change_round"):
        pre_ok, pre_reason = identities_match(eval_record.get("pre_identity"), accepted_baseline.get("target_identity"))
        note = str(cand_manifest.get("reason") or cand_manifest.get("hypothesis") or "hypothesis falsified before official eval").strip()
        if not pre_ok:
            return "INCONCLUSIVE", f"no_change_round_target_drifted: {pre_reason}", {"no_change_round": True}
        return "INCONCLUSIVE", f"falsified_no_change_round: {note}", {"no_change_round": True}

    expected_cand_id = cand_manifest.get("expected_identity")

    pre_ok, pre_reason = identities_match(eval_record.get("pre_identity"), expected_cand_id, require_expected=True)
    if not pre_ok:
        return "INCONCLUSIVE", f"pre_eval_identity_mismatch: {pre_reason}", {}

    post_ok, post_reason = identities_match(eval_record.get("post_identity"), expected_cand_id, require_expected=True)
    if not post_ok:
        return "INCONCLUSIVE", f"post_eval_identity_mismatch: {post_reason}", {}

    runs = eval_record.get("runs") or []
    if not runs:
        return "INCONCLUSIVE", "missing_eval_runs", {}

    # Check exit codes, explicit correctness failures, and business SLA / custom guardrails across ALL repeats
    cand_scores: list[float] = []
    max_p99 = spec.get("max_p99_ms")
    p99_stat_mode = str(spec.get("p99_stat_mode") or "per_repeat").strip().lower()
    default_g_stat_mode = str(spec.get("guardrail_stat_mode") or "per_repeat").strip().lower()
    max_err = spec.get("max_error_rate")
    guardrails = spec.get("guardrails") if isinstance(spec.get("guardrails"), list) else []
    baseline_metrics = accepted_baseline.get("metrics") or {}
    observed_p99s: list[float] = []
    observed_errs: list[float] = []
    guardrail_observed: dict[str, list[float]] = {}
    median_guardrails: list[dict[str, Any]] = []
    for idx, r in enumerate(runs):
        rc = r.get("exit_code")
        sc = r.get("score")
        m = r.get("metrics") or {}
        if m.get("correctness_passed") is False:
            return "REJECT", f"correctness_failed on repeat {idx + 1} (metrics.correctness_passed=false)", {"repeat": idx + 1}
        if rc != 0:
            return (
                "INCONCLUSIVE",
                f"eval_nonzero_exit on repeat {idx + 1} (exit_code={rc}, printed_score={sc})",
                {"repeat": idx + 1, "exit_code": rc, "printed_score": sc},
            )
        if sc is None:
            return "INCONCLUSIVE", f"missing_score_output on repeat {idx + 1}", {"repeat": idx + 1}
        if float(sc) <= 0.0:
            return "REJECT", f"correctness_or_zero_score on repeat {idx + 1} (SCORE={sc} <= 0)", {"repeat": idx + 1}
        if max_p99 is not None and m.get("p99_ms") is None:
            return (
                "INCONCLUSIVE",
                f"missing_sla_metric on repeat {idx + 1}: 'p99_ms' absent while max_p99_ms={max_p99} is configured",
                {"repeat": idx + 1, "metric": "p99_ms", "max_p99_ms": max_p99},
            )
        if m.get("p99_ms") is not None:
            p99_val = float(m["p99_ms"])
            observed_p99s.append(p99_val)
            if max_p99 is not None and p99_stat_mode != "median" and p99_val > float(max_p99):
                return (
                    "REJECT",
                    f"sla_guardrail_violated on repeat {idx + 1}: p99_ms={p99_val} > max_p99_ms={max_p99}",
                    {"repeat": idx + 1, "p99_ms": p99_val, "max_p99_ms": max_p99},
                )
        if max_err is not None and m.get("error_rate") is None:
            return (
                "INCONCLUSIVE",
                f"missing_sla_metric on repeat {idx + 1}: 'error_rate' absent while max_error_rate={max_err} is configured",
                {"repeat": idx + 1, "metric": "error_rate", "max_error_rate": max_err},
            )
        if m.get("error_rate") is not None:
            err_val = float(m["error_rate"])
            observed_errs.append(err_val)
            eff_max_err = float(max_err) if max_err is not None else 0.0
            if err_val > eff_max_err:
                return (
                    "REJECT",
                    f"sla_guardrail_violated on repeat {idx + 1}: error_rate={err_val} > max_error_rate={eff_max_err}",
                    {"repeat": idx + 1, "error_rate": err_val, "max_error_rate": eff_max_err},
                )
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
                    return (
                        "INCONCLUSIVE",
                        f"missing_guardrail_metric on repeat {idx + 1}: '{g_metric}' absent in eval metrics",
                        {"repeat": idx + 1, "metric": g_metric},
                    )
                continue
            obs_v = float(raw_v)
            guardrail_observed.setdefault(g_metric, []).append(obs_v)
            if g_stat_mode == "median":
                if idx == 0:
                    median_guardrails.append(g)
            else:
                g_err = _evaluate_guardrail_value(g, obs_v, baseline_metrics, f"repeat {idx + 1}")
                if g_err is not None:
                    return g_err
        cand_scores.append(float(sc))

    last_metrics = dict(runs[-1].get("metrics") or {})
    if observed_p99s:
        last_metrics["max_p99_ms_across_repeats"] = max(observed_p99s)
        med_p99 = round(statistics.median(observed_p99s), 6)
        last_metrics["median_p99_ms_across_repeats"] = med_p99
        if max_p99 is not None and p99_stat_mode == "median" and med_p99 > float(max_p99):
            return (
                "REJECT",
                f"sla_guardrail_violated (p99_stat_mode=median): median_p99_ms={med_p99} > max_p99_ms={max_p99}",
                {"median_p99_ms": med_p99, "max_p99_ms": max_p99, "observed_p99s_ms": observed_p99s},
            )
    if observed_errs:
        last_metrics["max_error_rate_across_repeats"] = max(observed_errs)
    for g in median_guardrails:
        gm = str(g["metric"]).strip()
        vals = guardrail_observed.get(gm) or []
        if vals:
            g_err = _evaluate_guardrail_value(g, round(statistics.median(vals), 6), baseline_metrics, "median")
            if g_err is not None:
                return g_err
    if guardrail_observed:
        last_metrics["guardrail_summary"] = {
            k: {"min": round(min(vs), 6), "max": round(max(vs), 6), "median": round(statistics.median(vs), 6)}
            for k, vs in guardrail_observed.items()
        }

    # Noise / CV check across repeated reads
    max_cv = float(spec.get("max_cv") or 0.10)
    if len(cand_scores) >= 2 and statistics.mean(cand_scores) > 0:
        cv = statistics.pstdev(cand_scores) / statistics.mean(cand_scores)
        if cv > max_cv:
            return (
                "INCONCLUSIVE",
                f"excessive_measurement_noise: cv={cv:.4f} > max_cv={max_cv}",
                {"cv": round(cv, 4), "raw_scores": cand_scores},
            )
    else:
        cv = 0.0

    stat_mode = str(spec.get("stat_mode") or accepted_baseline.get("stat_mode") or "median")
    agg_cand = statistics.median(cand_scores) if stat_mode == "median" else statistics.mean(cand_scores)
    base_score = float(attempt_state.get("parent_score") or accepted_baseline["score"])
    gain_pct = ((agg_cand - base_score) / base_score * 100.0) if base_score > 0 else 0.0
    ci_lo, ci_hi = bootstrap_ci_95_gain_pct(base_score, cand_scores, stat_mode=stat_mode)

    min_gain_pct = float(spec.get("min_gain_pct") or 1.0)
    stats_summary = {
        "stat_mode": stat_mode,
        "parent_score": base_score,
        "candidate_score": round(agg_cand, 6),
        "raw_scores": cand_scores,
        "gain_pct": round(gain_pct, 4),
        "ci95_gain_pct": [ci_lo, ci_hi],
        "cv": round(cv, 4),
        "min_gain_pct": min_gain_pct,
        "metrics": last_metrics,
    }

    if len(cand_scores) >= 2 and ci_lo <= 0.0 < ci_hi and gain_pct > 0:
        return "INCONCLUSIVE", f"ci95_crosses_zero: gain={gain_pct:.2f}%, 95% CI=[{ci_lo:.2f}%, {ci_hi:.2f}%]", stats_summary

    if gain_pct < min_gain_pct:
        return (
            "REJECT",
            f"insufficient_gain: gain={gain_pct:.2f}% < min_gain_pct={min_gain_pct:.2f}% (cand={agg_cand:.4f} vs base={base_score:.4f})",
            stats_summary,
        )

    # Optimistic parent baseline CAS check: reject/stale if accepted baseline moved ahead of parent_baseline_id
    if accepted_baseline["baseline_id"] != attempt_state["parent_baseline_id"]:
        return (
            "INCONCLUSIVE",
            f"stale_parent_baseline: attempt parent={attempt_state['parent_baseline_id']} != current accepted={accepted_baseline['baseline_id']}",
            stats_summary,
        )

    return "ACCEPT", f"accepted: score {base_score:.4f} -> {agg_cand:.4f} (+{gain_pct:.2f}%)", stats_summary


def _restore_and_verify_parent(
    project_dir: Path,
    run_dir: Path,
    accepted_baseline: dict[str, Any],
    candidate_manifest: dict[str, Any],
) -> tuple[bool, str, dict[str, Any]]:
    """Rollback live target to accepted baseline A (LIFO reverse_cmds + restore_cmd) and verify A's identity & health."""
    errors: list[str] = []
    reverse_cmds = list(candidate_manifest.get("reverse_cmds") or [])
    for rcmd in reversed(reverse_cmds):
        rc, out, err = run_shell_capture(str(rcmd), project_dir, timeout_sec=120)
        if rc != 0:
            errors.append(f"reverse_cmd '{rcmd}' exited {rc}: {err.strip() or out.strip()}")

    cand_restore = candidate_manifest.get("restore_cmd")
    base_restore = accepted_baseline.get("restore_cmd")
    ran_explicit_restore = False
    for label, cmd in (("candidate_restore_cmd", cand_restore), ("baseline_restore_cmd", base_restore)):
        if cmd and str(cmd).strip() not in ("", "true"):
            ran_explicit_restore = True
            rc, out, err = run_shell_capture(str(cmd), project_dir, timeout_sec=180)
            if rc != 0:
                errors.append(f"{label} exited {rc}: {err.strip() or out.strip()}")

    # When no custom restore_cmd was configured, automatically restore git working-tree snapshot of accepted baseline A
    if not ran_explicit_restore and accepted_baseline.get("worktree_snapshot"):
        ok_snap, snap_msg = restore_worktree_snapshot(project_dir, accepted_baseline.get("worktree_snapshot"))
        if not ok_snap:
            errors.append(snap_msg)

    obs = read_live_target_identity(project_dir, run_dir, accepted_baseline.get("identity_cmd"))
    id_ok, id_reason = identities_match(obs, accepted_baseline.get("target_identity"))
    if not id_ok:
        errors.append(f"post-restore identity != accepted baseline '{accepted_baseline['baseline_id']}': {id_reason}")

    h_cmd = accepted_baseline.get("health_check_cmd")
    if h_cmd and str(h_cmd).strip() not in ("", "true"):
        rc_h, out_h, err_h = run_shell_capture(str(h_cmd), project_dir, timeout_sec=60)
        if rc_h != 0:
            errors.append(f"post-restore health_check_cmd exited {rc_h}: {err_h.strip() or out_h.strip()}")

    if errors:
        blocker = {
            "status": "RECOVERY_FAILED",
            "recorded_at": now_iso(),
            "accepted_baseline_id": accepted_baseline["baseline_id"],
            "expected_baseline_identity": accepted_baseline.get("target_identity"),
            "last_observed_target_state": obs,
            "errors": errors,
            "reason": "; ".join(errors),
        }
        atomic_write_json(run_dir / "recovery_blocker.json", blocker)
        return False, blocker["reason"], obs

    # Clear any stale blocker if recovery succeeded
    (run_dir / "recovery_blocker.json").unlink(missing_ok=True)
    return True, "restored_and_verified_parent_A", obs


def _run_git_list(project_dir: Path, args: list[str], timeout_sec: float = 30.0) -> tuple[int, str, str]:
    try:
        cp = subprocess.run(
            ["git", *args],
            cwd=str(project_dir),
            capture_output=True,
            text=True,
            errors="surrogateescape",
            timeout=timeout_sec,
        )
        return cp.returncode, cp.stdout or "", cp.stderr or ""
    except Exception as exc:
        return 127, "", str(exc)


PROTECTED_GIT_BRANCHES = {"master", "main", "develop", "dev", "release", "trunk"}


def _ensure_rsi_optimization_branch(
    project_dir: Path,
    run_dir: Path,
    spec: dict[str, Any],
) -> tuple[bool, str | None, str | None, str | None]:
    """Ensure accepted RSI commits land on a dedicated optimization branch, never directly on master/main or the user's base branch."""
    rc_cur, cur_out, _ = _run_git_list(project_dir, ["symbolic-ref", "--short", "HEAD"], timeout_sec=10)
    current_branch = cur_out.strip() if rc_cur == 0 and cur_out.strip() else "HEAD"

    state_file = run_dir / "git_branch_state.json"
    saved_state: dict[str, Any] = {}
    if state_file.is_file():
        try:
            saved_state = json.loads(state_file.read_text(encoding="utf-8"))
        except Exception:
            saved_state = {}

    origin_branch = str(saved_state.get("origin_branch") or current_branch)
    existing_rsi_branch = saved_state.get("rsi_branch")

    if existing_rsi_branch and current_branch == str(existing_rsi_branch):
        return True, current_branch, origin_branch, None

    requested = str(spec.get("rsi_branch") or "").strip()
    if requested:
        if requested.lower() in PROTECTED_GIT_BRANCHES:
            return False, current_branch, origin_branch, f"refused_protected_rsi_branch:{requested}"
        base_target = requested
    else:
        safe_run = re.sub(r"[^A-Za-z0-9_.-]+", "-", run_dir.name).strip("-") or "run"
        base_target = f"kpbot/rsi/{safe_run}"

    if current_branch == base_target and current_branch.lower() not in PROTECTED_GIT_BRANCHES:
        atomic_write_json(
            state_file,
            {"origin_branch": origin_branch, "rsi_branch": current_branch, "recorded_at": now_iso()},
        )
        return True, current_branch, origin_branch, None

    chosen = base_target
    suffix = 2
    while True:
        rc_ref, _, _ = _run_git_list(project_dir, ["show-ref", "--verify", "--quiet", f"refs/heads/{chosen}"], timeout_sec=10)
        if rc_ref != 0:
            break
        chosen = f"{base_target}-{suffix}"
        suffix += 1

    rc_co, _, err_co = _run_git_list(project_dir, ["checkout", "-b", chosen], timeout_sec=20)
    if rc_co != 0:
        return False, current_branch, origin_branch, f"git checkout -b {chosen} failed: {err_co.strip()}"

    atomic_write_json(
        state_file,
        {"origin_branch": origin_branch, "rsi_branch": chosen, "created_at": now_iso()},
    )
    return True, chosen, origin_branch, None


def _persist_accepted_checkpoint(
    project_dir: Path,
    run_dir: Path,
    iter_dir: Path,
    attempt_state: dict[str, Any],
    accepted_prev: dict[str, Any],
    stats_summary: dict[str, Any],
    spec: dict[str, Any],
    post_identity: dict[str, Any] | None,
) -> dict[str, Any]:
    """Persist per-ACCEPT atomic deliverables: local git commit (if code changed), standalone patch, and OPTIMIZATION_RECORD.md."""
    it_num = int(attempt_state["iteration"])
    att_id = str(attempt_state["attempt_id"])
    cand_id = str(attempt_state["candidate_id"])
    direction = str(attempt_state.get("direction") or "general")
    cand_manifest = attempt_state.get("candidate_manifest") or {}
    task_name = str(spec.get("task") or project_dir.name)
    primary_metric = str(spec.get("primary_metric") or "score")
    eval_cmd = str(spec.get("eval_cmd") or "bash .kpbot/rsi/eval.sh")
    commit_policy = str(spec.get("commit_on_accept") or "auto").strip().lower()

    deliv_dir = iter_dir / "deliverables"
    deliv_dir.mkdir(parents=True, exist_ok=True)
    safe_cand = re.sub(r"[^A-Za-z0-9_.-]+", "_", cand_id).strip("_") or f"iter_{it_num}"
    patch_file = deliv_dir / f"iter_{it_num}_{safe_cand}.patch"
    record_file = deliv_dir / "OPTIMIZATION_RECORD.md"

    rc_in, inside_out, _ = _run_git_list(project_dir, ["rev-parse", "--is-inside-work-tree"], timeout_sec=10)
    is_git = rc_in == 0 and inside_out.strip() == "true"

    changed_tracked: list[str] = []
    untracked_kept: list[str] = []
    head_before: str | None = None
    if is_git:
        rc_h, h_out, _ = _run_git_list(project_dir, ["rev-parse", "HEAD"], timeout_sec=10)
        if rc_h == 0 and h_out.strip():
            head_before = h_out.strip()
        if head_before:
            _, tr_out, _ = _run_git_list(project_dir, ["diff", "--name-only", "HEAD"], timeout_sec=15)
            changed_tracked = [x.strip() for x in tr_out.splitlines() if x.strip()]
            _, ut_out, _ = _run_git_list(project_dir, ["ls-files", "--others", "--exclude-standard"], timeout_sec=15)
            untracked_kept = [
                x.strip() for x in ut_out.splitlines() if x.strip() and not _is_excluded_untracked(x.strip())
            ]

    parent_snap = accepted_prev.get("worktree_snapshot") or {}
    parent_untracked = set(parent_snap.get("untracked_files") or [])
    parent_untracked_hashes: dict[str, str] = dict(parent_snap.get("untracked_file_hashes") or {})
    if parent_untracked and parent_snap.get("snapshot_dir"):
        snap_untracked_root = Path(str(parent_snap["snapshot_dir"])) / "untracked"
        for rel in parent_untracked:
            if rel not in parent_untracked_hashes:
                snap_fp = snap_untracked_root / rel
                if snap_fp.is_file():
                    parent_untracked_hashes[rel] = hashlib.sha256(snap_fp.read_bytes()).hexdigest()
    parent_dirty_digest = (accepted_prev.get("target_identity") or {}).get("worktree_dirty_digest")
    parent_started_dirty = bool(
        parent_snap.get("has_patch")
        or parent_untracked
        or (parent_dirty_digest not in (None, "", "clean", "no_git"))
    )
    changed_or_new_untracked: list[str] = []
    for f in untracked_kept:
        if f not in parent_untracked:
            changed_or_new_untracked.append(f)
        else:
            fp = project_dir / f
            if fp.is_file():
                cur_hash = hashlib.sha256(fp.read_bytes()).hexdigest()
                prev_hash = parent_untracked_hashes.get(f)
                if prev_hash is None or cur_hash != prev_hash:
                    changed_or_new_untracked.append(f)
    has_code_changes = bool(changed_tracked or changed_or_new_untracked)

    base_score = float(stats_summary.get("parent_score") or accepted_prev.get("score") or 0.0)
    cand_score = float(stats_summary.get("candidate_score") or 0.0)
    gain_pct = float(stats_summary.get("gain_pct") or 0.0)
    ci95 = stats_summary.get("ci95_gain_pct") or [0.0, 0.0]
    cv_val = float(stats_summary.get("cv") or 0.0)
    hypothesis = str(cand_manifest.get("hypothesis") or "").strip()

    mode = "tuning_record_only"
    optimization_category = "config_or_system_tuning"
    git_commit: str | None = None
    git_branch: str | None = None
    origin_branch: str | None = None
    saved_patch_path: str | None = None
    skip_reason: str | None = None

    if is_git and head_before and has_code_changes:
        optimization_category = (
            "hybrid"
            if (cand_manifest.get("forward_cmds") or cand_manifest.get("tuning_params") or cand_manifest.get("reverse_cmds"))
            else "code_change"
        )
        can_commit = commit_policy in ("auto", "always")
        if can_commit and parent_started_dirty:
            can_commit = False
            skip_reason = "parent_baseline_had_uncommitted_changes"
        elif commit_policy in ("patch_only", "never"):
            skip_reason = f"commit_on_accept={commit_policy}"

        committed = False
        if can_commit:
            br_ok, chosen_branch, orig_branch, br_err = _ensure_rsi_optimization_branch(project_dir, run_dir, spec)
            origin_branch = orig_branch
            if not br_ok:
                can_commit = False
                skip_reason = br_err or "failed_to_switch_to_rsi_branch"
            else:
                git_branch = chosen_branch

        if can_commit:
            stage_ok = True
            if changed_tracked:
                rc_au, _, err_au = _run_git_list(project_dir, ["add", "-u"])
                if rc_au != 0:
                    stage_ok = False
                    skip_reason = f"git add -u failed: {err_au.strip()}"
            if stage_ok and changed_or_new_untracked:
                rc_af, _, err_af = _run_git_list(project_dir, ["add", "--", *changed_or_new_untracked])
                if rc_af != 0:
                    stage_ok = False
                    skip_reason = f"git add untracked failed: {err_af.strip()}"
            if stage_ok:
                rc_dc, _, _ = _run_git_list(project_dir, ["diff", "--cached", "--quiet"])
                if rc_dc == 1:
                    commit_cmd: list[str] = []
                    rc_un, un_out, _ = _run_git_list(project_dir, ["config", "--get", "user.name"])
                    rc_ue, ue_out, _ = _run_git_list(project_dir, ["config", "--get", "user.email"])
                    if rc_un != 0 or not un_out.strip():
                        commit_cmd.extend(["-c", "user.name=KPBot RSI"])
                    if rc_ue != 0 or not ue_out.strip():
                        commit_cmd.extend(["-c", "user.email=kpbot-rsi@local"])
                    try:
                        rel_rec = str(record_file.relative_to(project_dir))
                    except ValueError:
                        rel_rec = str(record_file)
                    msg_lines = [
                        f"perf(rsi): iter {it_num} {cand_id} (+{gain_pct:.2f}%)",
                        "",
                        f"- Task: {task_name} | Run: {run_dir.name} | Iter: {it_num} ({att_id})",
                        f"- Direction: {direction}",
                        f"- Metric ({primary_metric}): {base_score:.4f} -> {cand_score:.4f} (+{gain_pct:.2f}%, 95% CI [{ci95[0]:.2f}%, {ci95[1]:.2f}%], CV {cv_val:.4f})",
                    ]
                    if hypothesis:
                        msg_lines.append(f"- Hypothesis: {hypothesis}")
                    msg_lines.append(f"- Verify: {eval_cmd}")
                    msg_lines.append(f"- Record: {rel_rec}")
                    commit_cmd.extend(["commit", "-m", "\n".join(msg_lines)])
                    rc_cm, _, err_cm = _run_git_list(project_dir, commit_cmd)
                    if rc_cm == 0:
                        rc_nh, nh_out, _ = _run_git_list(project_dir, ["rev-parse", "HEAD"])
                        if rc_nh == 0 and nh_out.strip():
                            git_commit = nh_out.strip()
                            committed = True
                            mode = "git_commit"
                            rc_fp, fp_out, _ = _run_git_list(project_dir, ["format-patch", "-1", "--stdout", git_commit])
                            if rc_fp == 0 and fp_out:
                                patch_file.write_text(fp_out, encoding="utf-8", errors="surrogateescape")
                                saved_patch_path = str(patch_file)
                    else:
                        skip_reason = f"git commit failed: {err_cm.strip()}"
                        _run_git_list(project_dir, ["reset", "HEAD"])
                else:
                    skip_reason = "no_staged_changes_after_filter"

        if not committed:
            mode = "patch_only"
            added_intent = False
            try:
                if changed_or_new_untracked:
                    rc_in_add, _, _ = _run_git_list(project_dir, ["add", "-N", "--", *changed_or_new_untracked])
                    added_intent = rc_in_add == 0
                rc_df, df_out, _ = _run_git_list(project_dir, ["diff", "--binary", "HEAD"])
                if rc_df == 0 and df_out.strip():
                    patch_file.write_text(df_out, encoding="utf-8", errors="surrogateescape")
                    saved_patch_path = str(patch_file)
            finally:
                if added_intent and changed_or_new_untracked:
                    _run_git_list(project_dir, ["reset", "--", *changed_or_new_untracked])
    elif not is_git:
        skip_reason = "non_git_workspace"
    else:
        skip_reason = "no_git_code_diff"

    all_changed_files = sorted(set(changed_tracked) | set(changed_or_new_untracked))
    fwd_cmds = list(cand_manifest.get("forward_cmds") or [])
    rev_cmds = list(cand_manifest.get("reverse_cmds") or [])
    tuning_params = cand_manifest.get("tuning_params")
    tuning_summary = str(cand_manifest.get("tuning_summary") or "").strip()
    skills_used = list(cand_manifest.get("skills_used") or [])
    boundaries = list(cand_manifest.get("applicability_boundaries") or [])

    rec_lines: list[str] = [
        f"# Iteration {it_num} Optimization Record — `{cand_id}`",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Task / Run | `{task_name}` / `{run_dir.name}` |",
        f"| Iteration / Attempt | `iter_{it_num}` / `{att_id}` |",
        f"| Direction | `{direction}` |",
        f"| Category | `{optimization_category}` |",
        f"| Checkpoint Mode | `{mode}`" + (f" ({skip_reason})" if skip_reason else "") + " |",
        f"| Parent -> New Baseline | `{accepted_prev['baseline_id']}` -> `{cand_id}` |",
        f"| Official Score ({primary_metric}) | `{base_score:.4f}` -> `{cand_score:.4f}` (**+{gain_pct:.2f}%**, 95% CI `[{ci95[0]:.2f}%, {ci95[1]:.2f}%]`, CV `{cv_val:.4f}`) |",
        f"| Git Branch | `{git_branch}` (base: `{origin_branch}`) |" if git_branch else "| Git Branch | `N/A` |",
        f"| Git Commit | `{git_commit}` |" if git_commit else "| Git Commit | `N/A` |",
        f"| Patch Artifact | `{saved_patch_path}` |" if saved_patch_path else "| Patch Artifact | `N/A` |",
        "",
        "## 1. Optimization Hypothesis & Summary",
        "",
        hypothesis or "(No explicit hypothesis provided in candidate_manifest.json)",
        "",
    ]
    if tuning_summary:
        rec_lines.extend(["### Tuning Summary", "", tuning_summary, ""])

    if all_changed_files:
        rec_lines.extend(["## 2. Code Changes", ""])
        for fp in all_changed_files:
            rec_lines.append(f"- `{fp}`")
        rec_lines.append("")

    if fwd_cmds or tuning_params or rev_cmds or optimization_category != "code_change":
        rec_lines.extend(["## 3. Non-Code / System & Config Tuning Details", ""])
        if tuning_params:
            rec_lines.extend(["### Tuning Parameters", "```json", json.dumps(tuning_params, ensure_ascii=False, indent=2), "```", ""])
        if fwd_cmds:
            rec_lines.extend(["### Applied Commands (`forward_cmds`)", "```bash", *[str(c) for c in fwd_cmds], "```", ""])
        if rev_cmds:
            rec_lines.extend(["### Rollback Commands (`reverse_cmds`)", "```bash", *[str(c) for c in rev_cmds], "```", ""])
        if cand_manifest.get("restore_cmd"):
            rec_lines.append(f"- `restore_cmd`: `{cand_manifest['restore_cmd']}`")
        if cand_manifest.get("become_baseline_restore_cmd"):
            rec_lines.append(f"- `become_baseline_restore_cmd`: `{cand_manifest['become_baseline_restore_cmd']}`")
        rec_lines.extend(
            [
                "",
                "### Target Identity Delta",
                f"- **Before (`{accepted_prev['baseline_id']}`)**: `{json.dumps(accepted_prev.get('target_identity'), ensure_ascii=False)}`",
                f"- **After (`{cand_id}`)**: `{json.dumps(post_identity, ensure_ascii=False)}`",
                "",
            ]
        )

    rec_lines.extend(["## 4. Official Evaluation & Independent Verification", ""])
    rec_lines.append(f"- Raw Repeat Scores: `{stats_summary.get('raw_scores')}` (`stat_mode={stats_summary.get('stat_mode')}`)")
    gs = (stats_summary.get("metrics") or {}).get("guardrail_summary")
    if gs:
        rec_lines.append(f"- Guardrail Summary: `{json.dumps(gs, ensure_ascii=False)}`")
    rec_lines.append("")
    rec_lines.append("### How to Inspect & Verify This Single Round")
    rec_lines.append("```bash")
    if git_commit:
        rec_lines.append(f"git show {git_commit}")
        if git_branch and origin_branch and origin_branch != "HEAD" and origin_branch != git_branch:
            rec_lines.append(f"git log --oneline {origin_branch}..{git_branch}")
        rec_lines.append(eval_cmd)
    elif saved_patch_path:
        rec_lines.append(f"git apply --check {saved_patch_path}")
        rec_lines.append(eval_cmd)
    else:
        for c in fwd_cmds:
            rec_lines.append(str(c))
        rec_lines.append(eval_cmd)
    rec_lines.append("```")
    rec_lines.append("")

    if skills_used:
        rec_lines.extend(["## 5. Skills Used", ""])
        for sk in skills_used:
            rec_lines.append(f"- `{json.dumps(sk, ensure_ascii=False)}`")
        rec_lines.append("")
    if boundaries:
        rec_lines.extend(["## 6. Applicability Boundaries", ""])
        for b in boundaries:
            rec_lines.append(f"- {b}")
        rec_lines.append("")

    record_file.write_text("\n".join(rec_lines), encoding="utf-8")

    # Append to top-level run OPTIMIZATION_INDEX.md for 1-glance per-round changelog
    idx_file = run_dir / "OPTIMIZATION_INDEX.md"
    if not idx_file.is_file():
        idx_file.write_text(
            f"# Accepted Optimizations Index — `{task_name}` (`{run_dir.name}`)\n\n"
            "| Iter | Candidate | Category | Score & Gain | Commit / Patch | Record |\n"
            "|---|---|---|---|---|---|\n",
            encoding="utf-8",
        )
    ref_cell = (
        f"`{git_commit[:10]}`"
        if git_commit
        else (f"`{Path(saved_patch_path).name}`" if saved_patch_path else f"`{mode}`")
    )
    rel_record = f"iter_{it_num}/deliverables/OPTIMIZATION_RECORD.md"
    with idx_file.open("a", encoding="utf-8") as fh:
        fh.write(
            f"| iter_{it_num} | `{cand_id}` | `{optimization_category}` | "
            f"`{base_score:.4f} -> {cand_score:.4f}` (**+{gain_pct:.2f}%**) | {ref_cell} | `{rel_record}` |\n"
        )

    return {
        "mode": mode,
        "optimization_category": optimization_category,
        "git_branch": git_branch,
        "origin_branch": origin_branch,
        "git_commit": git_commit,
        "patch_path": saved_patch_path,
        "record_path": str(record_file),
        "index_path": str(idx_file),
        "changed_files": all_changed_files,
        "skip_reason": skip_reason,
    }


def render_evolution_history(run_dir: Path, task_name: str | None = None) -> Path:
    """Deterministically render a clean Markdown EVOLUTION_HISTORY.md from ledger.jsonl (never breaks table formatting)."""
    acc_path = run_dir / "accepted_baseline.json"
    acc = json.loads(acc_path.read_text(encoding="utf-8")) if acc_path.is_file() else {}
    ledger_path = run_dir / "ledger.jsonl"
    rows: list[dict[str, Any]] = []
    if ledger_path.is_file():
        for ln in ledger_path.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                try:
                    rows.append(json.loads(ln))
                except Exception:
                    continue

    lines = [
        f"# EVOLUTION_HISTORY — `{task_name or run_dir.name}` (`{run_dir.name}`)",
        "",
        "| Iter | Attempt | Direction | Candidate | Verdict | Score | Gain | Commit / Reason |",
        "|---|---|---|---|---|---|---|---|",
    ]
    dir_streaks: dict[str, int] = {}
    for r in rows:
        d = str(r.get("direction") or "general")
        v = str(r.get("verdict") or "")
        dir_streaks[d] = 0 if v == "ACCEPT" else dir_streaks.get(d, 0) + 1
        sc = f"`{r['score']:.4f}`" if r.get("score") is not None else "—"
        gn = f"**+{r['gain_pct']:.2f}%**" if r.get("gain_pct") is not None else "—"
        ref = f"`{str(r['git_commit'])[:10]}`" if r.get("git_commit") else str(r.get("reason") or "")[:90].replace("|", "/")
        lines.append(
            f"| {r.get('iteration')} | `{r.get('attempt_id')}` | `{d}` | `{r.get('candidate_id')}` | **{v}** | {sc} | {gn} | {ref} |"
        )

    lines.extend(["", "## Direction Ledger", ""])
    if dir_streaks:
        for d, streak in sorted(dir_streaks.items()):
            tag = " **EXHAUSTED (>=3)**" if streak >= 3 else ""
            lines.append(f"- `{d}`: consecutive_failures={streak}{tag}")
    else:
        lines.append("- (no attempts adjudicated yet)")
    if acc.get("baseline_id"):
        lines.append(f"\n**Current Accepted Baseline**: `{acc['baseline_id']}` (score=`{acc.get('score')}`)")

    out_path = run_dir / "EVOLUTION_HISTORY.md"
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path


def _finalize_verdict_and_post_actions(
    project_dir: Path,
    run_dir: Path,
    attempt_dir: Path,
    attempt_state: dict[str, Any],
    eval_record: dict[str, Any],
    spec: dict[str, Any],
) -> dict[str, Any]:
    """Idempotently write verdict.json (if not yet written) and complete target promotion or rollback."""
    verdict_path = attempt_dir / "verdict.json"
    iter_dir = attempt_dir.parent.parent
    iter_verdict_path = iter_dir / "verdict.json"
    accepted = json.loads((run_dir / "accepted_baseline.json").read_text(encoding="utf-8"))
    cand_manifest = attempt_state.get("candidate_manifest") or {}

    if verdict_path.is_file():
        verdict_doc = json.loads(verdict_path.read_text(encoding="utf-8"))
    else:
        verdict, reason, stats_summary = _decide_from_eval_record(attempt_state, eval_record, accepted, spec)
        promoted_baseline_id = accepted["baseline_id"]
        checkpoint_info: dict[str, Any] | None = None
        if verdict == "ACCEPT":
            new_bid = attempt_state["candidate_id"]
            post_ident = (eval_record.get("post_identity") or {}).get("identity")
            checkpoint_info = _persist_accepted_checkpoint(
                project_dir=project_dir,
                run_dir=run_dir,
                iter_dir=iter_dir,
                attempt_state=attempt_state,
                accepted_prev=accepted,
                stats_summary=stats_summary,
                spec=spec,
                post_identity=post_ident,
            )
            if checkpoint_info.get("mode") == "git_commit" and not accepted.get("identity_cmd"):
                post_ident = read_live_target_identity(project_dir, run_dir, None).get("identity")
            snap_info = save_worktree_snapshot(project_dir, run_dir, new_bid)
            new_baseline = {
                "schema_version": 1,
                "baseline_id": new_bid,
                "parent_baseline_id": accepted["baseline_id"],
                "accepted_at": now_iso(),
                "score": stats_summary["candidate_score"],
                "raw_scores": stats_summary["raw_scores"],
                "stat_mode": stats_summary["stat_mode"],
                "metrics": stats_summary.get("metrics") or {},
                "target_identity": post_ident,
                "worktree_snapshot": snap_info,
                "checkpoint": checkpoint_info,
                "restore_cmd": cand_manifest.get("become_baseline_restore_cmd") or accepted.get("restore_cmd"),
                "health_check_cmd": accepted.get("health_check_cmd"),
                "identity_cmd": accepted.get("identity_cmd"),
                "eval_spec_path": accepted.get("eval_spec_path"),
                "frozen_contract_digests": accepted.get("frozen_contract_digests"),
                "candidate_patch_or_artifact": checkpoint_info.get("patch_path") or cand_manifest.get("artifact_path") or cand_manifest.get("patch_path"),
            }
            atomic_write_json(run_dir / "accepted_baseline.json", new_baseline)
            accepted = new_baseline
            promoted_baseline_id = new_bid

        prev_fails = _count_direction_failures(run_dir / "ledger.jsonl", attempt_state.get("direction"))
        new_fails = 0 if verdict == "ACCEPT" or attempt_state.get("is_readonly_round") else (prev_fails + 1)

        verdict_doc = {
            "schema_version": 1,
            "adjudicated_at": now_iso(),
            "iteration": attempt_state["iteration"],
            "attempt_id": attempt_state["attempt_id"],
            "parent_baseline_id": attempt_state["parent_baseline_id"],
            "candidate_id": attempt_state["candidate_id"],
            "officially_evaluated_identity": (eval_record.get("pre_identity") or {}).get("identity"),
            "verdict": verdict,
            "reason": reason,
            "accepted_baseline_after": promoted_baseline_id,
            "direction": attempt_state.get("direction"),
            "direction_consecutive_failures": new_fails,
            "direction_exhausted": new_fails >= 3,
            "stats": stats_summary,
            "checkpoint": checkpoint_info,
            "recovery_status": "not_needed" if verdict == "ACCEPT" else "pending",
            "can_start_next_iter": True,
        }
        atomic_write_json(verdict_path, verdict_doc)
        atomic_write_json(iter_verdict_path, verdict_doc)
        append_jsonl(
            run_dir / "ledger.jsonl",
            {
                "timestamp": verdict_doc["adjudicated_at"],
                "iteration": verdict_doc["iteration"],
                "attempt_id": verdict_doc["attempt_id"],
                "candidate_id": verdict_doc["candidate_id"],
                "parent_baseline_id": verdict_doc["parent_baseline_id"],
                "verdict": verdict_doc["verdict"],
                "reason": verdict_doc["reason"],
                "accepted_baseline_after": verdict_doc["accepted_baseline_after"],
                "score": stats_summary.get("candidate_score"),
                "gain_pct": stats_summary.get("gain_pct"),
                "direction": verdict_doc["direction"],
                "direction_consecutive_failures": new_fails,
                "direction_exhausted": verdict_doc["direction_exhausted"],
                "git_branch": (checkpoint_info or {}).get("git_branch"),
                "git_commit": (checkpoint_info or {}).get("git_commit"),
                "patch_path": (checkpoint_info or {}).get("patch_path"),
                "record_path": (checkpoint_info or {}).get("record_path"),
            },
        )
        attempt_state["verdict_written"] = True
        attempt_state["phase"] = "post_verdict"
        atomic_write_json(attempt_dir / "attempt_state.json", attempt_state)
        render_evolution_history(run_dir, str(spec.get("task") or run_dir.name))

    # Complete target verification / rollback if not yet completed
    if not attempt_state.get("target_verified_after_verdict"):
        accepted_now = json.loads((run_dir / "accepted_baseline.json").read_text(encoding="utf-8"))
        if verdict_doc["verdict"] == "ACCEPT":
            obs = read_live_target_identity(project_dir, run_dir, accepted_now.get("identity_cmd"))
            ok_live, live_reason = identities_match(obs, accepted_now.get("target_identity"))
            verdict_doc["recovery_status"] = "verified_new_baseline" if ok_live else "RECOVERY_FAILED"
            verdict_doc["live_target_identity_after"] = obs.get("identity")
            verdict_doc["can_start_next_iter"] = ok_live
            if not ok_live:
                verdict_doc["verdict"] = "RECOVERY_FAILED"
                verdict_doc["reason"] += f" | post-promotion live check failed: {live_reason}"
                atomic_write_json(
                    run_dir / "recovery_blocker.json",
                    {"status": "RECOVERY_FAILED", "reason": live_reason, "recorded_at": now_iso()},
                )
        elif attempt_state.get("is_readonly_round"):
            obs = read_live_target_identity(project_dir, run_dir, accepted_now.get("identity_cmd"))
            ok_live, _ = identities_match(obs, accepted_now.get("target_identity"))
            verdict_doc["recovery_status"] = "readonly_verified_A" if ok_live else "RECOVERY_FAILED"
            verdict_doc["live_target_identity_after"] = obs.get("identity")
            verdict_doc["can_start_next_iter"] = ok_live
        else:
            # Check if live target already matches A (e.g., remote was still running A in pre_eval mismatch)
            obs_cur = read_live_target_identity(project_dir, run_dir, accepted_now.get("identity_cmd"))
            already_a, _ = identities_match(obs_cur, accepted_now.get("target_identity"))
            has_restore_actions = bool(cand_manifest.get("reverse_cmds") or cand_manifest.get("restore_cmd"))
            h_cmd_now = str(accepted_now.get("health_check_cmd") or "").strip()
            health_ok = True
            if already_a and not has_restore_actions and h_cmd_now not in ("", "true"):
                rc_hc, _, _ = run_shell_capture(h_cmd_now, project_dir, timeout_sec=60)
                health_ok = rc_hc == 0
            if already_a and not has_restore_actions and health_ok:
                ok_rest, rest_reason, obs_after = True, "target_already_running_A", obs_cur
            else:
                ok_rest, rest_reason, obs_after = _restore_and_verify_parent(
                    project_dir, run_dir, accepted_now, cand_manifest
                )
            verdict_doc["live_target_identity_after"] = obs_after.get("identity")
            if ok_rest:
                verdict_doc["recovery_status"] = "restored_and_verified_A"
                verdict_doc["can_start_next_iter"] = True
            else:
                verdict_doc["recovery_status"] = "RECOVERY_FAILED"
                verdict_doc["can_start_next_iter"] = False
                verdict_doc["recovery_error"] = rest_reason

        atomic_write_json(verdict_path, verdict_doc)
        atomic_write_json(iter_verdict_path, verdict_doc)
        attempt_state["target_verified_after_verdict"] = True
        attempt_state["phase"] = "completed"
        attempt_state["completed_at"] = now_iso()
        atomic_write_json(attempt_dir / "attempt_state.json", attempt_state)
        (run_dir / "active_attempt.json").unlink(missing_ok=True)

    return verdict_doc


def _merge_candidate_manifest_into_state(
    attempt_state: dict[str, Any],
    attempt_dir: Path,
    explicit_manifest_file: Path | None = None,
) -> bool:
    """Merge post-implementation candidate_manifest.json into attempt_state (Mode B parity with Mode A)."""
    if attempt_state.get("is_readonly_round"):
        return False
    iter_dir = attempt_dir.parent.parent
    src_path: Path | None = None
    if explicit_manifest_file is not None:
        if not explicit_manifest_file.is_file():
            raise FileNotFoundError(f"candidate_manifest_file not found: {explicit_manifest_file}")
        src_path = explicit_manifest_file
    elif (iter_dir / "candidate_manifest.json").is_file():
        src_path = iter_dir / "candidate_manifest.json"
    if src_path is None:
        return False

    try:
        disk_cm = json.loads(src_path.read_text(encoding="utf-8"))
    except Exception:
        return False
    if not isinstance(disk_cm, dict):
        return False

    disk_att_id = disk_cm.get("attempt_id")
    if explicit_manifest_file is None and disk_att_id is not None and str(disk_att_id) != str(attempt_state.get("attempt_id")):
        return False

    merged = dict(attempt_state.get("candidate_manifest") or {})
    changed = False
    for key in (
        "candidate_id",
        "direction",
        "hypothesis",
        "reason",
        "no_change_round",
        "expected_identity",
        "forward_cmds",
        "tuning_params",
        "tuning_summary",
        "reverse_cmds",
        "restore_cmd",
        "become_baseline_restore_cmd",
        "patch_path",
        "artifact_path",
        "skills_used",
        "applicability_boundaries",
    ):
        val = disk_cm.get(key)
        if val not in (None, "", [], {}):
            if merged.get(key) != val:
                merged[key] = val
                changed = True

    if changed:
        attempt_state["candidate_manifest"] = merged
        if merged.get("candidate_id"):
            attempt_state["candidate_id"] = str(merged["candidate_id"])
        if attempt_state.get("direction") in (None, "", "general"):
            inferred_d = _infer_direction_from_iter(iter_dir.parent, int(attempt_state["iteration"]), None, merged)
            if inferred_d != "general":
                attempt_state["direction"] = inferred_d
    return changed


def adjudicate_attempt(
    project_dir: Path,
    run_dir: Path,
    iteration: int,
    attempt_id: str,
    simulate_crash_after_eval: bool = False,
    candidate_manifest_file: Path | None = None,
) -> dict[str, Any]:
    attempt_dir = run_dir / f"iter_{iteration}" / "attempts" / attempt_id
    state_path = attempt_dir / "attempt_state.json"
    if not state_path.is_file():
        raise FileNotFoundError(f"attempt_state.json not found at {state_path}; call begin-attempt first")

    attempt_state = json.loads(state_path.read_text(encoding="utf-8"))
    accepted = json.loads((run_dir / "accepted_baseline.json").read_text(encoding="utf-8"))
    spec = load_eval_spec(Path(accepted["eval_spec_path"]))
    eval_cmd = str(spec.get("eval_cmd") or "bash .kpbot/rsi/eval.sh")
    repeats = max(int(spec.get("repeats") or 1), 1)
    identity_cmd = accepted.get("identity_cmd")

    lock_dir = rsi_resource_guard.resolve_shared_lock_dir(project_dir=project_dir, run_dir=run_dir)
    with TargetLease(
        lock_dir,
        target_id=str(spec.get("target_id") or "default_target"),
        owner=f"adjudicate_iter{iteration}_{attempt_id}",
    ):
        eval_rec_path = attempt_dir / "eval_record.json"
        if attempt_state.get("eval_completed") and eval_rec_path.is_file():
            eval_record = json.loads(eval_rec_path.read_text(encoding="utf-8"))
        else:
            if _merge_candidate_manifest_into_state(attempt_state, attempt_dir, candidate_manifest_file):
                atomic_write_json(state_path, attempt_state)
            attempt_state["phase"] = "evaluating"
            atomic_write_json(state_path, attempt_state)

            contract_ok, contract_reason = verify_frozen_contract(project_dir, accepted)
            pre_obs = read_live_target_identity(project_dir, run_dir, identity_cmd)
            cand_man_now = attempt_state.get("candidate_manifest") or {}
            cand_expected = cand_man_now.get("expected_identity")
            is_no_change = bool(cand_man_now.get("no_change_round"))
            skip_eval_loop = bool(attempt_state.get("is_readonly_round") or is_no_change or (not contract_ok))
            pre_ok, _ = (
                identities_match(pre_obs, accepted.get("target_identity"), require_expected=True)
                if skip_eval_loop
                else identities_match(pre_obs, cand_expected, require_expected=True)
            )

            runs_raw: list[dict[str, Any]] = []
            iter_dir = attempt_dir.parent.parent
            metrics_path = iter_dir / "eval_metrics.json"
            if pre_ok and not skip_eval_loop:
                for idx in range(repeats):
                    if metrics_path.is_file():
                        metrics_path.unlink()
                    rc, out, err = run_shell_capture(
                        eval_cmd,
                        project_dir,
                        timeout_sec=float(spec.get("eval_timeout_seconds") or 600),
                        env_extra={"RSI_METRICS_OUT": str(metrics_path), "RSI_EVAL_REPEAT": str(idx + 1)},
                    )
                    combined = out + ("\n" + err if err else "")
                    (attempt_dir / f"official_eval_{idx + 1}.txt").write_text(combined, encoding="utf-8")
                    if idx == repeats - 1:
                        (iter_dir / "official_eval.txt").write_text(combined, encoding="utf-8")
                    parsed = parse_single_eval_output(rc, out, err, metrics_path)
                    runs_raw.append(parsed)
                    if rc != 0:
                        break
            post_obs = read_live_target_identity(project_dir, run_dir, identity_cmd)

            eval_record = {
                "recorded_at": now_iso(),
                "contract_check": {"ok": contract_ok, "reason": contract_reason},
                "pre_identity": pre_obs,
                "post_identity": post_obs,
                "runs": runs_raw,
            }
            atomic_write_json(eval_rec_path, eval_record)
            attempt_state["eval_completed"] = True
            attempt_state["phase"] = "eval_persisted"
            atomic_write_json(state_path, attempt_state)

            if simulate_crash_after_eval:
                return {"simulated_crash": True, "phase": "eval_persisted", "verdict_written": False}

        return _finalize_verdict_and_post_actions(
            project_dir=project_dir,
            run_dir=run_dir,
            attempt_dir=attempt_dir,
            attempt_state=attempt_state,
            eval_record=eval_record,
            spec=spec,
        )


def recover_run(project_dir: Path, run_dir: Path) -> dict[str, Any]:
    """Idempotent crash recovery on Harness restart."""
    accepted_path = run_dir / "accepted_baseline.json"
    if not accepted_path.is_file():
        return {"recovered": False, "reason": "no_accepted_baseline_initialized"}
    accepted = json.loads(accepted_path.read_text(encoding="utf-8"))
    spec = load_eval_spec(Path(accepted["eval_spec_path"]))

    # Find active_attempt or any incomplete attempt_state.json
    candidate_attempt_dirs: list[Path] = []
    active_ptr = run_dir / "active_attempt.json"
    if active_ptr.is_file():
        ptr = json.loads(active_ptr.read_text(encoding="utf-8"))
        ap = Path(ptr["attempt_dir"])
        if ap.is_dir():
            candidate_attempt_dirs.append(ap)

    for st_file in sorted(run_dir.glob("iter_*/attempts/*/attempt_state.json")):
        if st_file.parent not in candidate_attempt_dirs:
            st = json.loads(st_file.read_text(encoding="utf-8"))
            if st.get("phase") != "completed" or not st.get("target_verified_after_verdict"):
                candidate_attempt_dirs.append(st_file.parent)

    actions_taken: list[dict[str, Any]] = []
    lock_dir = run_dir / "locks"
    with TargetLease(lock_dir, target_id=str(spec.get("target_id") or "default_target"), owner="harness_recover"):
        for adir in candidate_attempt_dirs:
            st_path = adir / "attempt_state.json"
            if not st_path.is_file():
                continue
            st = json.loads(st_path.read_text(encoding="utf-8"))
            eval_rec_path = adir / "eval_record.json"
            if st.get("eval_completed") and eval_rec_path.is_file():
                eval_rec = json.loads(eval_rec_path.read_text(encoding="utf-8"))
                vdoc = _finalize_verdict_and_post_actions(project_dir, run_dir, adir, st, eval_rec, spec)
                actions_taken.append(
                    {
                        "attempt_id": st["attempt_id"],
                        "action": "completed_adjudication_and_verification",
                        "verdict": vdoc["verdict"],
                        "recovery_status": vdoc["recovery_status"],
                    }
                )
            else:
                # Merge any reverse_cmds/restore_cmd persisted to candidate_manifest.json before the crash!
                if _merge_candidate_manifest_into_state(st, adir):
                    atomic_write_json(st_path, st)
                # Eval did not finish cleanly before crash -> mark INCONCLUSIVE (interrupted), restore A, require new attempt
                interrupted_rec = {
                    "recorded_at": now_iso(),
                    "pre_identity": read_live_target_identity(project_dir, run_dir, accepted.get("identity_cmd")),
                    "post_identity": None,
                    "runs": [],
                }
                atomic_write_json(eval_rec_path, interrupted_rec)
                st["eval_completed"] = True
                atomic_write_json(st_path, st)
                vdoc = _finalize_verdict_and_post_actions(project_dir, run_dir, adir, st, interrupted_rec, spec)
                actions_taken.append(
                    {
                        "attempt_id": st["attempt_id"],
                        "action": "aborted_incomplete_eval_and_restored_baseline",
                        "verdict": vdoc["verdict"],
                        "recovery_status": vdoc["recovery_status"],
                    }
                )

    status = audit_status(project_dir, run_dir, refresh_live=True)
    return {"recovered": True, "actions_taken": actions_taken, "status": status}


def audit_status(project_dir: Path, run_dir: Path, refresh_live: bool = False) -> dict[str, Any]:
    """Answer the 4 mandatory P0-3 audit questions deterministically."""
    accepted_path = run_dir / "accepted_baseline.json"
    accepted = json.loads(accepted_path.read_text(encoding="utf-8")) if accepted_path.is_file() else None

    if refresh_live and accepted:
        obs = read_live_target_identity(project_dir, run_dir, accepted.get("identity_cmd"))
    else:
        obs_path = run_dir / "observed_target_state.json"
        obs = json.loads(obs_path.read_text(encoding="utf-8")) if obs_path.is_file() else None

    last_verdict = None
    verdict_files = sorted(
        run_dir.glob("iter_*/attempts/*/verdict.json"),
        key=lambda p: p.stat().st_mtime,
    )
    if verdict_files:
        last_verdict = json.loads(verdict_files[-1].read_text(encoding="utf-8"))

    blocker_path = run_dir / "recovery_blocker.json"
    blocker = json.loads(blocker_path.read_text(encoding="utf-8")) if blocker_path.is_file() else None
    active_path = run_dir / "active_attempt.json"
    active = json.loads(active_path.read_text(encoding="utf-8")) if active_path.is_file() else None

    branch_mismatch_reason = None
    br_state_path = run_dir / "git_branch_state.json"
    if br_state_path.is_file() and (project_dir / ".git").exists():
        try:
            br_state = json.loads(br_state_path.read_text(encoding="utf-8"))
            exp_br = str(br_state.get("rsi_branch") or "").strip()
            if exp_br:
                rc_cb, cur_br_out, _ = _run_git_list(project_dir, ["symbolic-ref", "--short", "HEAD"], timeout_sec=10)
                cur_br = cur_br_out.strip() if rc_cb == 0 and cur_br_out.strip() else "HEAD"
                if cur_br != exp_br:
                    branch_mismatch_reason = (
                        f"branch_mismatch: run '{run_dir.name}' is pinned to '{exp_br}', currently on '{cur_br}' "
                        f"(run `rsi_harness.py select-run --run-id {run_dir.name}` first)"
                    )
        except Exception:
            pass

    can_next = accepted is not None and blocker is None and active is None and branch_mismatch_reason is None
    next_blocker_reason = None
    if accepted is None:
        next_blocker_reason = "baseline_not_initialized"
    elif blocker is not None:
        next_blocker_reason = f"target_recovery_failed: {blocker.get('reason')}"
    elif active is not None:
        next_blocker_reason = f"unfinished_active_attempt: {active.get('attempt_id')} (run recover first)"
    elif branch_mismatch_reason is not None:
        next_blocker_reason = branch_mismatch_reason

    return {
        "officially_evaluated": {
            "attempt_id": (last_verdict or {}).get("attempt_id"),
            "candidate_id": (last_verdict or {}).get("candidate_id"),
            "measured_identity": (last_verdict or {}).get("officially_evaluated_identity"),
            "verdict": (last_verdict or {}).get("verdict"),
            "reason": (last_verdict or {}).get("reason"),
        },
        "accepted_baseline": {
            "baseline_id": (accepted or {}).get("baseline_id"),
            "score": (accepted or {}).get("score"),
            "target_identity": (accepted or {}).get("target_identity"),
        },
        "live_observed_target": (obs or {}).get("identity"),
        "can_start_next_iter": can_next,
        "blocker_reason": next_blocker_reason,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init-baseline", help="Freeze Iteration 0 Baseline A and verify health/identity")
    p_init.add_argument("--project-dir", type=Path, default=Path.cwd())
    p_init.add_argument("--run-dir", type=Path, required=True)
    p_init.add_argument("--eval-spec", type=Path, required=True)
    p_init.add_argument("--baseline-id", default="baseline_A0")
    p_init.add_argument("--restore-cmd", default="true")
    p_init.add_argument("--health-check-cmd", default="true")
    p_init.add_argument("--identity-cmd", default=None)
    p_init.add_argument("--expected-identity-json", default=None)

    p_beg = sub.add_parser("begin-attempt", help="Persist candidate attempt manifest before deployment/eval")
    p_beg.add_argument("--run-dir", type=Path, required=True)
    p_beg.add_argument("--iter", type=int, required=True)
    p_beg.add_argument("--attempt-id", required=True)
    p_beg.add_argument("--candidate-json", required=True, help="JSON string or @file path")
    p_beg.add_argument("--direction", default="general")
    p_beg.add_argument("--readonly-round", action="store_true")

    p_adj = sub.add_parser("adjudicate", help="Run official eval with pre/post identity check and 4-state verdict")
    p_adj.add_argument("--project-dir", type=Path, default=Path.cwd())
    p_adj.add_argument("--run-dir", type=Path, required=True)
    p_adj.add_argument("--iter", type=int, required=True)
    p_adj.add_argument("--attempt-id", required=True)
    p_adj.add_argument("--candidate-manifest-file", type=Path, default=None, help="Optional candidate_manifest.json to merge before evaluation (auto-merges <iter_dir>/candidate_manifest.json if present)")
    p_adj.add_argument("--simulate-crash-after-eval", action="store_true")

    p_rec = sub.add_parser("recover", help="Idempotently recover unfinished adjudication or target rollback")
    p_rec.add_argument("--project-dir", type=Path, default=Path.cwd())
    p_rec.add_argument("--run-dir", type=Path, required=True)

    p_st = sub.add_parser("status", help="Report who was measured, who is accepted, who runs live, and next-iter gate")
    p_st.add_argument("--project-dir", type=Path, default=Path.cwd())
    p_st.add_argument("--run-dir", type=Path, required=True)
    p_st.add_argument("--refresh-live", action="store_true")

    args = parser.parse_args(argv)

    if args.cmd == "init-baseline":
        exp_id = json.loads(args.expected_identity_json) if args.expected_identity_json else None
        doc = init_baseline(
            project_dir=args.project_dir.resolve(),
            run_dir=args.run_dir.resolve(),
            eval_spec_path=args.eval_spec.resolve(),
            baseline_id=args.baseline_id,
            restore_cmd=args.restore_cmd,
            health_check_cmd=args.health_check_cmd,
            identity_cmd=args.identity_cmd,
            expected_identity=exp_id,
        )
        sys.stdout.write(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.cmd == "begin-attempt":
        raw_cand = (
            Path(args.candidate_json[1:]).read_text(encoding="utf-8")
            if args.candidate_json.startswith("@")
            else args.candidate_json
        )
        doc = begin_attempt(
            run_dir=args.run_dir.resolve(),
            iteration=args.iter,
            attempt_id=args.attempt_id,
            candidate_manifest=json.loads(raw_cand),
            direction=args.direction,
            is_readonly_round=args.readonly_round,
        )
        sys.stdout.write(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.cmd == "adjudicate":
        doc = adjudicate_attempt(
            project_dir=args.project_dir.resolve(),
            run_dir=args.run_dir.resolve(),
            iteration=args.iter,
            attempt_id=args.attempt_id,
            simulate_crash_after_eval=args.simulate_crash_after_eval,
            candidate_manifest_file=args.candidate_manifest_file.resolve() if args.candidate_manifest_file else None,
        )
        sys.stdout.write(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
        return 0 if doc.get("can_start_next_iter", True) else 3

    if args.cmd == "recover":
        doc = recover_run(args.project_dir.resolve(), args.run_dir.resolve())
        sys.stdout.write(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
        return 0 if doc.get("status", {}).get("can_start_next_iter", False) else 3

    if args.cmd == "status":
        doc = audit_status(args.project_dir.resolve(), args.run_dir.resolve(), refresh_live=args.refresh_live)
        sys.stdout.write(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
        return 0

    return 64


if __name__ == "__main__":
    sys.exit(main())
