#!/usr/bin/env python3
"""Target evidence collection coordinator & P0-1 / P1-1 handoff quality verifier.

Enforces Kunpeng RSI P0-1 ("在目标机取得可回查的证据") and P1-1 ("角色产物交接"):
  1. `init-plan`: Creates a unified `collection_plan.json` binding `experiment_id`, `attempt_id`,
     `state_label` (baseline A or candidate B), `hypothesis`, `driver_window`, and `targets`
     (e.g., Ceph client + primary OSD + slow/normal replica OSDs, or TF ingress + inference PID).
  2. `record-artifact`: Registers a raw evidence artifact into `handoff_index.json` ONLY after
     computing its SHA-256 digest, recording target identity, tool/skill version (`source_ref`),
     capture start/end epoch, clock offset, exit code, and setting `completed: true` atomically.
  3. `verify-handoff`: Downstream Analyzer / Harness check that catches:
     - Wrong node / wrong replica / wrong target identity (`wrong_target`)
     - Stale files from an older `experiment_id` or `attempt_id` (`stale_artifact`)
     - Half-written / truncated files, missing `completed` flag, or SHA-256 mismatch (`incomplete_artifact`)
     - Upstream collector timeout or non-zero exit (`upstream_failed`)
     - Non-overlapping time window vs load driver (`window_mismatch`)
     - Cross-node clock skew exceeding the phase duration being explained (`clock_skew_exceeded`
       -> scopes validity to intra-node conclusions only and emits a fresh `recollect_attempt_id`).
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return f"sha256:{h.hexdigest()}"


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


def init_collection_plan(
    out_dir: Path,
    experiment_id: str,
    attempt_id: str,
    state_label: str,
    hypothesis: str,
    expected_targets: list[dict[str, Any]],
    mode: str = "live",
    phase_duration_ms: float | None = None,
) -> dict[str, Any]:
    normalized_targets: list[dict[str, Any]] = []
    for t in expected_targets:
        if isinstance(t, dict):
            item = dict(t)
            if not item.get("required_signals") and isinstance(item.get("signals"), list):
                item["required_signals"] = list(item["signals"])
            normalized_targets.append(item)
    plan = {
        "schema_version": 1,
        "created_at": now_iso(),
        "experiment_id": experiment_id,
        "attempt_id": attempt_id,
        "state_label": state_label,
        "mode": mode,
        "hypothesis_to_distinguish": hypothesis,
        "phase_duration_ms": phase_duration_ms,
        "expected_targets": normalized_targets,
    }
    atomic_write_json(out_dir / "collection_plan.json", plan)
    handoff_path = out_dir / "handoff_index.json"
    if not handoff_path.is_file():
        atomic_write_json(
            handoff_path,
            {
                "schema_version": 1,
                "experiment_id": experiment_id,
                "attempt_id": attempt_id,
                "state_label": state_label,
                "status": "in_progress",
                "driver_window": None,
                "artifacts": [],
                "gaps": [],
            },
        )
    return plan


@contextmanager
def _handoff_file_lock(handoff_path: Path) -> Iterator[None]:
    """Serialize read-modify-write updates to handoff_index.json across parallel collectors."""
    lock_path = handoff_path.parent / f".{handoff_path.name}.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def record_driver_window(
    handoff_path: Path,
    start_epoch: float,
    end_epoch: float,
    warmup_end_epoch: float | None = None,
    requests_succeeded: int | None = None,
    throughput_rps: float | None = None,
    p99_ms: float | None = None,
    error_count: int = 0,
    request_ids: list[str] | None = None,
) -> dict[str, Any]:
    with _handoff_file_lock(handoff_path):
        doc = json.loads(handoff_path.read_text(encoding="utf-8"))
        meas_start = warmup_end_epoch if warmup_end_epoch is not None else start_epoch
        doc["driver_window"] = {
            "start_epoch": start_epoch,
            "measurement_start_epoch": meas_start,
            "end_epoch": end_epoch,
            "requests_succeeded": requests_succeeded,
            "throughput_rps": throughput_rps,
            "p99_ms": p99_ms,
            "error_count": error_count,
            "request_ids": request_ids or [],
            "recorded_at": now_iso(),
        }
        atomic_write_json(handoff_path, doc)
        return doc


def _auto_detect_target_identity(
    handoff_path: Path,
    target_id: str,
    project_dir: Path | None = None,
) -> dict[str, Any]:
    """Best-effort live target identity auto-fill when caller omits --target-identity-json.

    Reads live git state (or run_dir/observed_target_state.json) rather than copying
    expected_identity from collection_plan.json so real target mismatches remain detectable.
    """
    resolved_handoff = handoff_path.resolve()
    inferred_project = project_dir.resolve() if project_dir is not None else None

    # 1. Walk ancestors for observed_target_state.json and .kpbot project root
    obs_identity: dict[str, Any] = {}
    cur = resolved_handoff.parent
    for _ in range(7):
        obs_file = cur / "observed_target_state.json"
        if not obs_identity and obs_file.is_file():
            try:
                doc = json.loads(obs_file.read_text(encoding="utf-8"))
                if isinstance(doc.get("identity"), dict):
                    obs_identity = dict(doc["identity"])
            except Exception:
                pass
        if inferred_project is None and cur.name == ".kpbot" and cur.parent != cur:
            inferred_project = cur.parent
        if cur.parent == cur:
            break
        cur = cur.parent

    live_id: dict[str, Any] = dict(obs_identity)

    # 2. Prefer fresh local git HEAD/dirty state when inside a git repo
    if inferred_project is not None and (inferred_project / ".git").exists():
        try:
            scripts_dir = str(Path(__file__).resolve().parent)
            if scripts_dir not in sys.path:
                sys.path.insert(0, scripts_dir)
            import rsi_adjudicate  # type: ignore

            git_id = rsi_adjudicate.default_git_identity(inferred_project)
            if isinstance(git_id, dict):
                live_id.update(git_id)
        except Exception:
            cp = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=str(inferred_project),
                capture_output=True,
                text=True,
                timeout=5,
            )
            if cp.returncode == 0 and cp.stdout.strip():
                live_id["git_head"] = cp.stdout.strip()

    live_id.setdefault("hostname", platform.node())
    live_id["target_id"] = target_id
    return live_id


def record_artifact(
    handoff_path: Path,
    artifact_id: str,
    target_id: str,
    signal: str,
    file_path: Path,
    experiment_id: str,
    attempt_id: str,
    state_label: str,
    start_epoch: float,
    end_epoch: float,
    producer_role: str = "collector",
    tool_or_skill: str = "native",
    skill_source_ref: str | None = None,
    exit_code: int = 0,
    clock_offset_ms: float = 0.0,
    sample_interval_ms: float | None = None,
    dropped_samples: int = 0,
    unit: str = "raw",
    target_identity: dict[str, Any] | None = None,
    request_ids: list[str] | None = None,
    offline_provenance: str | None = None,
    project_dir: Path | None = None,
) -> dict[str, Any]:
    exists = file_path.is_file()
    size_bytes = file_path.stat().st_size if exists else 0
    digest = sha256_file(file_path) if exists and size_bytes > 0 else None
    completed = bool(exists and size_bytes > 0 and exit_code == 0 and digest is not None)

    has_meaningful_identity = isinstance(target_identity, dict) and any(
        k != "target_id" and v not in (None, "") for k, v in target_identity.items()
    )
    if has_meaningful_identity:
        resolved_identity = dict(target_identity or {})
        resolved_identity.setdefault("target_id", target_id)
    else:
        resolved_identity = _auto_detect_target_identity(handoff_path, target_id, project_dir=project_dir)

    entry = {
        "artifact_id": artifact_id,
        "producer_role": producer_role,
        "experiment_id": experiment_id,
        "attempt_id": attempt_id,
        "state_label": state_label,
        "target_id": target_id,
        "target_identity": resolved_identity,
        "signal": signal,
        "path": str(file_path.resolve()) if exists else str(file_path),
        "size_bytes": size_bytes,
        "sha256": digest,
        "tool_or_skill": tool_or_skill,
        "skill_source_ref": skill_source_ref,
        "exit_code": exit_code,
        "start_epoch": start_epoch,
        "end_epoch": end_epoch,
        "clock_offset_ms": clock_offset_ms,
        "sample_interval_ms": sample_interval_ms,
        "dropped_samples": dropped_samples,
        "unit": unit,
        "request_ids": request_ids or [],
        "offline_provenance": offline_provenance,
        "completed": completed,
        "recorded_at": now_iso(),
    }

    with _handoff_file_lock(handoff_path):
        doc = json.loads(handoff_path.read_text(encoding="utf-8"))
        artifacts = [a for a in doc.get("artifacts", []) if a.get("artifact_id") != artifact_id]
        artifacts.append(entry)
        doc["artifacts"] = artifacts
        atomic_write_json(handoff_path, doc)
    return entry


def finalize_handoff(handoff_path: Path, plan_path: Path | None = None) -> dict[str, Any]:
    with _handoff_file_lock(handoff_path):
        verification = verify_handoff(handoff_path, plan_path=plan_path)
        doc = json.loads(handoff_path.read_text(encoding="utf-8"))
        doc["status"] = verification["handoff_status"]
        doc["finalized_at"] = now_iso()
        doc["verification_summary"] = {
            "handoff_status": verification["handoff_status"],
            "valid_artifact_ids": verification["valid_artifact_ids"],
            "issues": verification["issues"],
        }
        atomic_write_json(handoff_path, doc)
    return verification


def verify_handoff(
    handoff_path: Path,
    plan_path: Path | None = None,
    expected_experiment_id: str | None = None,
    expected_attempt_id: str | None = None,
    expected_state_label: str | None = None,
    min_overlap_seconds: float = 0.5,
    expected_signals: list[str] | None = None,
    phase: int | None = None,
) -> dict[str, Any]:
    if not handoff_path.is_file():
        return {
            "handoff_status": "failed",
            "can_support_mutation_or_promotion": False,
            "issues": [{"type": "missing_handoff_index", "detail": f"{handoff_path} does not exist"}],
            "valid_artifact_ids": [],
            "rejected_artifact_ids": [],
            "missing_targets_or_signals": [],
            "usable_scope": [],
            "recollect_plan": None,
        }

    doc = json.loads(handoff_path.read_text(encoding="utf-8"))
    plan: dict[str, Any] = {}
    if plan_path and plan_path.is_file():
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
    elif (handoff_path.parent / "collection_plan.json").is_file():
        plan = json.loads((handoff_path.parent / "collection_plan.json").read_text(encoding="utf-8"))

    exp_id = expected_experiment_id or plan.get("experiment_id") or doc.get("experiment_id")
    att_id = expected_attempt_id or plan.get("attempt_id") or doc.get("attempt_id")
    st_label = expected_state_label or plan.get("state_label") or doc.get("state_label")
    phase_dur_ms = plan.get("phase_duration_ms")

    expected_targets_map: dict[str, dict[str, Any]] = {}
    for t in plan.get("expected_targets") or []:
        if isinstance(t, dict) and t.get("target_id"):
            expected_targets_map[str(t["target_id"])] = t

    driver_win = doc.get("driver_window")
    d_start = driver_win.get("measurement_start_epoch") if isinstance(driver_win, dict) else None
    d_end = driver_win.get("end_epoch") if isinstance(driver_win, dict) else None
    d_req_ids = set(driver_win.get("request_ids") or []) if isinstance(driver_win, dict) else set()

    issues: list[dict[str, Any]] = []
    valid_ids: list[str] = []
    rejected_ids: list[str] = []
    covered_signals: dict[str, set[str]] = {}
    usable_scope: list[dict[str, Any]] = []
    needs_clock_recollect: list[str] = []

    for art in doc.get("artifacts") or []:
        aid = str(art.get("artifact_id") or "unknown")
        tid = str(art.get("target_id") or "unknown")
        sig = str(art.get("signal") or "unknown")
        fpath = Path(str(art.get("path") or ""))

        art_issues: list[dict[str, str]] = []

        # 1. Experiment / attempt / baseline-candidate freshness check
        if exp_id and art.get("experiment_id") != exp_id:
            art_issues.append(
                {"type": "stale_artifact", "detail": f"artifact experiment_id={art.get('experiment_id')} != expected {exp_id}"}
            )
        if att_id and art.get("attempt_id") != att_id:
            art_issues.append(
                {"type": "stale_artifact", "detail": f"artifact attempt_id={art.get('attempt_id')} != expected {att_id}"}
            )
        if st_label and art.get("state_label") != st_label:
            art_issues.append(
                {"type": "state_mismatch", "detail": f"artifact state_label={art.get('state_label')} != expected {st_label}"}
            )

        # 2. Target identity verification (wrong node / wrong replica OSD / wrong PID)
        if expected_targets_map:
            if tid not in expected_targets_map:
                art_issues.append(
                    {"type": "wrong_target", "detail": f"target_id '{tid}' is not in planned targets {sorted(expected_targets_map)}"}
                )
            else:
                exp_ident = expected_targets_map[tid].get("expected_identity") or {}
                obs_ident = art.get("target_identity") or {}
                for ik, iv in exp_ident.items():
                    if obs_ident.get(ik) != iv:
                        art_issues.append(
                            {
                                "type": "wrong_target_identity",
                                "detail": f"target '{tid}' identity field '{ik}'={obs_ident.get(ik)!r} != expected {iv!r}",
                            }
                        )

        # 3. Upstream exit code / timeout & file integrity / atomic completion flag
        exit_code = art.get("exit_code")
        if exit_code != 0:
            art_issues.append(
                {"type": "upstream_failed", "detail": f"collector exited with code {exit_code} (timeout or tool error)"}
            )
        if not art.get("completed"):
            art_issues.append({"type": "incomplete_artifact", "detail": "completed flag is false (partial or interrupted write)"})
        if not fpath.is_file() or fpath.stat().st_size == 0:
            art_issues.append({"type": "missing_or_empty_file", "detail": f"raw file missing or empty at {fpath}"})
        else:
            actual_sha = sha256_file(fpath)
            if art.get("sha256") != actual_sha:
                art_issues.append(
                    {"type": "digest_mismatch", "detail": f"file digest {actual_sha} != recorded {art.get('sha256')}"}
                )

        # 4. Time-window & request-ID correlation check
        a_reqs = set(art.get("request_ids") or [])
        correlated_by_req = bool(d_req_ids and a_reqs and (d_req_ids & a_reqs))
        if d_start is not None and d_end is not None and not correlated_by_req:
            offset_sec = float(art.get("clock_offset_ms") or 0.0) / 1000.0
            a_start = float(art.get("start_epoch") or 0.0) - offset_sec
            a_end = float(art.get("end_epoch") or 0.0) - offset_sec
            overlap = min(d_end, a_end) - max(d_start, a_start)
            if overlap < min_overlap_seconds:
                art_issues.append(
                    {
                        "type": "window_mismatch",
                        "detail": f"aligned window [{a_start:.3f}, {a_end:.3f}] does not overlap driver [{d_start:.3f}, {d_end:.3f}] (overlap={overlap:.3f}s)",
                    }
                )

        if art_issues:
            rejected_ids.append(aid)
            for iss in art_issues:
                issues.append({"artifact_id": aid, "target_id": tid, "signal": sig, **iss})
            continue

        # 5. Cross-node clock skew check relative to phase duration
        skew_ms = abs(float(art.get("clock_offset_ms") or 0.0))
        scope_mode = "cross_node_and_intra_node"
        if phase_dur_ms is not None and skew_ms > float(phase_dur_ms) and not correlated_by_req:
            scope_mode = "intra_node_only"
            needs_clock_recollect.append(aid)
            issues.append(
                {
                    "artifact_id": aid,
                    "target_id": tid,
                    "signal": sig,
                    "type": "clock_skew_exceeded",
                    "detail": f"clock_offset_ms={skew_ms} exceeds phase_duration_ms={phase_dur_ms}; cross-node correlation disabled, keep intra-node conclusions only",
                }
            )

        valid_ids.append(aid)
        covered_signals.setdefault(tid, set()).add(sig)
        usable_scope.append(
            {
                "artifact_id": aid,
                "target_id": tid,
                "signal": sig,
                "correlation_mode": "request_id" if correlated_by_req else "time_window",
                "allowed_conclusion_scope": scope_mode,
            }
        )

    # 6. Check missing required targets / signals from collection_plan.json (supports --phase / --signals scoping)
    scoped_signals = {s.strip() for s in (expected_signals or []) if s and s.strip()}
    missing_items: list[dict[str, Any]] = []
    for tid, tspec in expected_targets_map.items():
        phase_map = tspec.get("phase_signals") if isinstance(tspec.get("phase_signals"), dict) else None
        if phase is not None and phase_map and str(phase) in phase_map:
            req_sigs = {str(s) for s in (phase_map.get(str(phase)) or [])}
        else:
            raw_reqs = tspec.get("required_signals") if tspec.get("required_signals") is not None else tspec.get("signals")
            req_sigs = {str(s) for s in (raw_reqs or [])}
        if scoped_signals:
            req_sigs = (req_sigs & scoped_signals) if req_sigs else set(scoped_signals)
        got_sigs = covered_signals.get(tid, set())
        missing_sigs = sorted(req_sigs - got_sigs)
        if missing_sigs:
            missing_items.append({"target_id": tid, "missing_signals": missing_sigs})
            issues.append(
                {
                    "artifact_id": None,
                    "target_id": tid,
                    "signal": ",".join(missing_sigs),
                    "type": "missing_required_signal",
                    "detail": f"target '{tid}' is missing required signal(s): {missing_sigs}",
                }
            )

    if not valid_ids:
        status = "failed"
    elif rejected_ids or missing_items or needs_clock_recollect:
        status = "partial"
    else:
        status = "ready"

    recollect_plan = None
    if status != "ready" and att_id:
        next_att = f"{att_id}_recollect"
        m_num = re.match(r"^(.*?)(\d+)$", str(att_id))
        if m_num:
            next_att = f"{m_num.group(1)}{int(m_num.group(2)) + 1}"
        recollect_plan = {
            "new_attempt_id": next_att,
            "missing_targets_or_signals": missing_items,
            "rejected_artifact_ids": rejected_ids,
            "clock_skew_limited_artifacts": needs_clock_recollect,
        }

    return {
        "handoff_status": status,
        "experiment_id": exp_id,
        "attempt_id": att_id,
        "state_label": st_label,
        "verification_scope": {
            "phase": phase,
            "signals": sorted(scoped_signals) if scoped_signals else None,
        },
        "can_support_mutation_or_promotion": status == "ready",
        "valid_artifact_ids": valid_ids,
        "rejected_artifact_ids": rejected_ids,
        "missing_targets_or_signals": missing_items,
        "usable_scope": usable_scope,
        "issues": issues,
        "recollect_plan": recollect_plan,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init-plan", help="Initialize collection_plan.json and handoff_index.json")
    p_init.add_argument("--out-dir", type=Path, required=True)
    p_init.add_argument("--experiment-id", required=True)
    p_init.add_argument("--attempt-id", required=True)
    p_init.add_argument("--state-label", required=True, help="e.g. baseline_A or candidate_B")
    p_init.add_argument("--hypothesis", required=True)
    p_init.add_argument("--targets-json", required=True, help="JSON list of {target_id, required_signals, expected_identity}")
    p_init.add_argument("--mode", choices=("live", "replay"), default="live")
    p_init.add_argument("--phase-duration-ms", type=float, default=None)

    p_drv = sub.add_parser("record-driver", help="Record load driver steady-state measurement window")
    p_drv.add_argument("--handoff", type=Path, required=True)
    p_drv.add_argument("--start-epoch", type=float, required=True)
    p_drv.add_argument("--end-epoch", type=float, required=True)
    p_drv.add_argument("--warmup-end-epoch", type=float, default=None)
    p_drv.add_argument("--requests", type=int, default=None)
    p_drv.add_argument("--throughput", type=float, default=None)
    p_drv.add_argument("--p99-ms", type=float, default=None)
    p_drv.add_argument("--errors", type=int, default=0)
    p_drv.add_argument("--request-ids", default="", help="Comma-separated correlated request IDs")

    p_rec = sub.add_parser("record-artifact", help="Register a collected raw artifact with SHA-256 verification")
    p_rec.add_argument("--handoff", type=Path, required=True)
    p_rec.add_argument("--artifact-id", required=True)
    p_rec.add_argument("--target-id", required=True)
    p_rec.add_argument("--signal", required=True)
    p_rec.add_argument("--file", type=Path, required=True)
    p_rec.add_argument("--experiment-id", required=True)
    p_rec.add_argument("--attempt-id", required=True)
    p_rec.add_argument("--state-label", required=True)
    p_rec.add_argument("--start-epoch", type=float, required=True)
    p_rec.add_argument("--end-epoch", type=float, required=True)
    p_rec.add_argument("--producer-role", default="collector")
    p_rec.add_argument("--tool-or-skill", default="native")
    p_rec.add_argument("--skill-source-ref", default=None)
    p_rec.add_argument("--exit-code", type=int, default=0)
    p_rec.add_argument("--clock-offset-ms", type=float, default=0.0)
    p_rec.add_argument("--unit", default="raw")
    p_rec.add_argument("--target-identity-json", default="{}", help="Optional JSON; auto-fills live git/observed identity when omitted")
    p_rec.add_argument("--project-dir", type=Path, default=None, help="Optional project root for live git identity auto-fill")
    p_rec.add_argument("--request-ids", default="")

    p_ver = sub.add_parser("verify-handoff", help="Verify handoff_index.json quality and alignment")
    p_ver.add_argument("--handoff", type=Path, required=True)
    p_ver.add_argument("--plan", type=Path, default=None)
    p_ver.add_argument("--experiment-id", default=None)
    p_ver.add_argument("--attempt-id", default=None)
    p_ver.add_argument("--state-label", default=None)
    p_ver.add_argument("--phase", type=int, default=None, help="Scope required_signals check to a specific phase in collection_plan.json")
    p_ver.add_argument("--signals", default="", help="Comma-separated signal names to scope Phase handoff verification")
    p_ver.add_argument("--require-ready", action="store_true", help="Exit 2 unless handoff_status == ready")

    args = parser.parse_args(argv)

    if args.cmd == "init-plan":
        plan = init_collection_plan(
            out_dir=args.out_dir,
            experiment_id=args.experiment_id,
            attempt_id=args.attempt_id,
            state_label=args.state_label,
            hypothesis=args.hypothesis,
            expected_targets=json.loads(args.targets_json),
            mode=args.mode,
            phase_duration_ms=args.phase_duration_ms,
        )
        sys.stdout.write(json.dumps(plan, ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.cmd == "record-driver":
        reqs = [r.strip() for r in args.request_ids.split(",") if r.strip()]
        doc = record_driver_window(
            handoff_path=args.handoff,
            start_epoch=args.start_epoch,
            end_epoch=args.end_epoch,
            warmup_end_epoch=args.warmup_end_epoch,
            requests_succeeded=args.requests,
            throughput_rps=args.throughput,
            p99_ms=args.p99_ms,
            error_count=args.errors,
            request_ids=reqs,
        )
        sys.stdout.write(json.dumps(doc["driver_window"], ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.cmd == "record-artifact":
        reqs = [r.strip() for r in args.request_ids.split(",") if r.strip()]
        entry = record_artifact(
            handoff_path=args.handoff,
            artifact_id=args.artifact_id,
            target_id=args.target_id,
            signal=args.signal,
            file_path=args.file,
            experiment_id=args.experiment_id,
            attempt_id=args.attempt_id,
            state_label=args.state_label,
            start_epoch=args.start_epoch,
            end_epoch=args.end_epoch,
            producer_role=args.producer_role,
            tool_or_skill=args.tool_or_skill,
            skill_source_ref=args.skill_source_ref,
            exit_code=args.exit_code,
            clock_offset_ms=args.clock_offset_ms,
            unit=args.unit,
            target_identity=json.loads(args.target_identity_json),
            request_ids=reqs,
            project_dir=args.project_dir,
        )
        sys.stdout.write(json.dumps(entry, ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.cmd == "verify-handoff":
        sig_list = [s.strip() for s in args.signals.split(",") if s.strip()] or None
        res = verify_handoff(
            handoff_path=args.handoff,
            plan_path=args.plan,
            expected_experiment_id=args.experiment_id,
            expected_attempt_id=args.attempt_id,
            expected_state_label=args.state_label,
            expected_signals=sig_list,
            phase=args.phase,
        )
        sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2) + "\n")
        if args.require_ready and res["handoff_status"] != "ready":
            return 2
        if res["handoff_status"] == "failed":
            return 1
        return 0

    return 64


if __name__ == "__main__":
    sys.exit(main())
