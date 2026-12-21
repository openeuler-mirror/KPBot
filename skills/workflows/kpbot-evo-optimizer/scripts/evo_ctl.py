#!/usr/bin/env python3
"""Transactional state machine controller for KPBot's dual-loop self-evolving optimizer (`kpbot-evo-optimizer`).

Manages immutable ledger persistence (`evo-ledger.json`), live Markdown dashboard (`evo-state.md`),
3-failure same-direction circuit breaking, 3-round <1% stagnation auto-convergence, outer-loop RSI
strategy-card promotion gates, and MemoryHub / final patch export.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any

from audit_public_only import audit_card_public_only
from card_compiler import validate_strategy_card
from lease_manager import detect_machine_fingerprint, resolve_run_dir


SCHEMA_VERSION = 1
VALID_MODES = ("evolve-code", "evolve-tune", "evolve-rsi")
VALID_SURFACES = ("code", "compiler", "lib-swap", "app-config", "os-param", "hw-param", "hybrid")
STATEFUL_SURFACES = ("app-config", "os-param", "hw-param")
VALID_STATES = (
    "INIT_BASELINE",
    "DIAGNOSE_AND_RETRIEVE",
    "CANDIDATE_ROLLOUTS",
    "LEASE_PAIRED_EVAL",
    "RSI_CARD_SYNTHESIS",
    "STUDENT_CLEAN_REVERIFY",
    "CARD_REPAIR_OR_SPLIT",
    "AUTO_CLOSEOUT",
    "COMPLETED",
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def load_ledger(run_dir: Path | str) -> dict[str, Any]:
    resolved = resolve_run_dir(run_dir)
    path = resolved / "evo-ledger.json"
    if not path.is_file():
        raise FileNotFoundError(f"evo-ledger.json not found in {resolved}")
    return json.loads(path.read_text(encoding="utf-8"))


def render_state_markdown(ledger: dict[str, Any]) -> str:
    c = ledger["contract"]
    b = ledger["budgets"]
    base = ledger.get("baseline") or {}
    lines = [
        f"# KPBot Self-Evolving Run State (`{ledger['run_id']}`)",
        "",
        f"- **Mode**: `{ledger['mode']}` | **Surface**: `{c.get('surface', 'code')}` (`isolation={c.get('isolation_mode', 'worktree')}`) | **State**: `{ledger['state']}` | **Updated**: `{ledger['updated_at']}`",
        f"- **Target**: `{c['target_symbol']}` in `{c['project_path']}`",
        f"- **Machine**: `{ledger['machine'].get('kunpeng_model')}` (`cpu_part={ledger['machine'].get('cpu_part')}`, `isa={ledger['machine'].get('isa')}`)",
        f"- **Initial Parent SHA**: `{ledger['initial_parent_sha']}`",
        f"- **Accepted Parent SHA**: `{ledger['accepted_parent_sha']}` (Cumulative Gain: `{ledger['cumulative_gain_pct']:.2f}%`)",
        f"- **Baseline Metric**: `{base.get('metric')}` (`direction={c['direction']}`, `cv={base.get('cv_pct')}%`)",
        f"- **Progress & Circuit Breakers**: Round `{ledger['current_round']}/{b['max_rounds']}` | "
        f"Consecutive `<1%` Rounds: `{ledger['consecutive_low_gain_rounds']}/{b['stagnation_limit']}` | "
        f"Frozen Directions: `{ledger['frozen_directions']}`",
        "",
        "## Round History",
        "",
        "| Round | Direction | Best Verdict | Stage Gain % | Accepted Parent | Active Strategy Card |",
        "|---:|---|---|---:|---|---|",
    ]
    for r in ledger.get("rounds") or []:
        lines.append(
            f"| {r['round']} | `{r['direction']}` | `{r.get('verdict', 'in_progress')}` | "
            f"{r.get('gain_pct', 0.0):.2f}% | `{str(r.get('accepted_sha') or '-')[:10]}` | `{r.get('card_id') or '-'}` |"
        )
    if ledger.get("verified_cards"):
        lines.extend(["", "## Verified Strategy Cards (`public_only` + Clean Student Re-verified)", ""])
        for card in ledger["verified_cards"]:
            lines.append(
                f"- **`{card['card_id']}`** (`sha256={card['sha256'][:12]}`): student paired gain `+{card['student_gain_pct']:.2f}%` -> `{card['installed_path']}`"
            )
    return "\n".join(lines) + "\n"


def save_ledger(run_dir: Path | str, ledger: dict[str, Any]) -> None:
    resolved = resolve_run_dir(run_dir)
    ledger["updated_at"] = _utc_now()
    _atomic_write_json(resolved / "evo-ledger.json", ledger)
    (resolved / "evo-state.md").write_text(render_state_markdown(ledger), encoding="utf-8")


def _compute_dir_config_digest(project: Path) -> str:
    import hashlib

    project = project.resolve()
    h = hashlib.sha256()
    files = sorted(
        p
        for p in project.rglob("*")
        if p.is_file()
        and not any(part.startswith(".") or part == "optimization_reports" for part in p.relative_to(project).parts)
    )[:200]
    for f in files:
        h.update(str(f.relative_to(project)).encode("utf-8", errors="replace"))
        try:
            h.update(f.read_bytes()[:65536])
        except OSError:
            continue
    return "snapshot:" + h.hexdigest()[:28]


def _persist_winning_git_patch(
    run_dir: Path,
    ledger: dict[str, Any],
    winner: dict[str, Any] | None = None,
    round_num: int | None = None,
    round_parent_sha: str | None = None,
) -> tuple[str | None, str | None]:
    """Export BOTH single-round patch (`artifacts/round<k>_<slot>.patch`) AND cumulative `best_accepted.patch`."""
    run_dir = Path(run_dir).resolve()
    dest_cum = run_dir / "best_accepted.patch"
    art_dir = run_dir / "artifacts"
    art_dir.mkdir(parents=True, exist_ok=True)

    init_sha = str(ledger.get("initial_parent_sha") or "")
    acc_sha = str(ledger.get("accepted_parent_sha") or "")
    slot_dir_s = (winner or {}).get("slot_dir")
    sd = Path(str(slot_dir_s)) if (slot_dir_s and Path(str(slot_dir_s)).is_dir()) else None
    proj = Path(ledger["contract"]["project_path"])

    # 1. Persist single-round incremental patch so per-round changes are never overwritten
    round_patch_path: str | None = None
    step_base = str(round_parent_sha or (winner or {}).get("parent_sha") or init_sha or "HEAD")
    r_tag = f"round{round_num or ledger.get('current_round', 0)}_{(winner or {}).get('slot_id', 'best')}.patch"
    dest_round = art_dir / r_tag

    if winner and winner.get("patch_path") and Path(str(winner["patch_path"])).is_file():
        src_p = Path(str(winner["patch_path"]))
        if src_p.resolve() != dest_round.resolve():
            shutil.copy2(src_p, dest_round)
        round_patch_path = str(dest_round)
    elif not init_sha.startswith("snapshot:"):
        step_diff = ""
        if sd is not None:
            res_s = subprocess.run(["git", "-C", str(sd), "diff", step_base], capture_output=True, text=True, check=False)
            if res_s.returncode == 0 and res_s.stdout.strip():
                step_diff = res_s.stdout
        if not step_diff and acc_sha and step_base and acc_sha != step_base and proj.is_dir():
            res_p = subprocess.run(
                ["git", "-C", str(proj), "diff", step_base, acc_sha], capture_output=True, text=True, check=False
            )
            if res_p.returncode == 0 and res_p.stdout.strip():
                step_diff = res_p.stdout
        if step_diff:
            dest_round.write_text(step_diff, encoding="utf-8")
            round_patch_path = str(dest_round)

    if init_sha.startswith("snapshot:"):
        return ledger.get("best_patch_path") or round_patch_path, round_patch_path

    # 2. Always compute true cumulative diff (`initial_parent_sha` -> current winning tree / `accepted_parent_sha`)
    cum_diff = ""
    if sd is not None and init_sha:
        res_c = subprocess.run(["git", "-C", str(sd), "diff", init_sha], capture_output=True, text=True, check=False)
        if res_c.returncode == 0 and res_c.stdout.strip():
            cum_diff = res_c.stdout
            (sd / ".evo_teacher.patch").write_text(cum_diff, encoding="utf-8")

    if not cum_diff and init_sha and acc_sha and init_sha != acc_sha and proj.is_dir():
        res_cp = subprocess.run(
            ["git", "-C", str(proj), "diff", init_sha, acc_sha], capture_output=True, text=True, check=False
        )
        if res_cp.returncode == 0 and res_cp.stdout.strip():
            cum_diff = res_cp.stdout

    if cum_diff:
        dest_cum.write_text(cum_diff, encoding="utf-8")
        return str(dest_cum), round_patch_path

    if round_patch_path and (not step_base or step_base == init_sha):
        shutil.copy2(round_patch_path, dest_cum)
        if sd is not None:
            shutil.copy2(dest_cum, sd / ".evo_teacher.patch")
        return str(dest_cum), round_patch_path

    return ledger.get("best_patch_path"), round_patch_path


def cmd_init(args: argparse.Namespace) -> dict[str, Any]:
    project = args.project.resolve()
    surface = getattr(args, "surface", "code") or "code"
    is_git = False
    head_sha = ""
    if (project / ".git").exists():
        is_git = True
    else:
        res_top = subprocess.run(
            ["git", "-C", str(project), "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False
        )
        is_git = res_top.returncode == 0

    if is_git:
        head_res = subprocess.run(
            ["git", "-C", str(project), "rev-parse", "HEAD"], capture_output=True, text=True, check=False
        )
        if head_res.returncode == 0 and head_res.stdout.strip():
            head_sha = head_res.stdout.strip()
        elif surface == "code":
            raise ValueError("git repository has no HEAD commit; commit initial baseline before starting code evolution")

    if not head_sha:
        if surface == "code":
            raise ValueError(f"target project is not inside a git repository (required for --surface code): {project}")
        project.mkdir(parents=True, exist_ok=True)
        head_sha = _compute_dir_config_digest(project)

    isolation_mode = "snapshot" if (surface in ("os-param", "hw-param") or not is_git) else "worktree"
    if getattr(args, "isolation_mode", None):
        isolation_mode = args.isolation_mode

    run_id = args.run_id or datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = (args.run_dir or (project / ".kpbot" / "evo-runs" / f"evo_{run_id}")).resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    latest_ptr = project / ".kpbot" / "evo-runs" / "latest.json"
    _atomic_write_json(latest_ptr, {"run_id": run_id, "run_dir": str(run_dir), "updated_at": _utc_now()})

    now_ts = time.time()
    ledger: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "run_dir": str(run_dir),
        "mode": args.mode,
        "state": "INIT_BASELINE",
        "created_at": _utc_now(),
        "updated_at": _utc_now(),
        "deadline_epoch": now_ts + args.max_hours * 3600.0,
        "machine": detect_machine_fingerprint(),
        "initial_parent_sha": head_sha,
        "accepted_parent_sha": head_sha,
        "initial_base_dir": str(project),
        "accepted_base_dir": str(project),
        "initial_snapshot_path": None,
        "accepted_snapshot_path": None,
        "best_patch_path": None,
        "cumulative_gain_pct": 0.0,
        "contract": {
            "project_path": str(project),
            "surface": surface,
            "isolation_mode": isolation_mode,
            "target_symbol": args.target_symbol,
            "build_cmd": args.build_cmd or "",
            "test_cmd": args.test_cmd,
            "bench_cmd": args.bench_cmd,
            "direction": args.direction,
            "min_gain_pct": args.min_gain_pct,
        },
        "budgets": {
            "max_rounds": args.max_rounds,
            "max_cards": args.max_cards,
            "max_hours": args.max_hours,
            "stagnation_limit": 3,
            "same_direction_fail_limit": 3,
            "max_card_revisions": 2,
        },
        "baseline": None,
        "current_round": 0,
        "consecutive_low_gain_rounds": 0,
        "direction_failures": {},
        "frozen_directions": [],
        "rounds": [],
        "attempts": [],
        "active_rsi_card": None,
        "verified_cards": [],
        "unverified_cards": [],
    }
    save_ledger(run_dir, ledger)
    return ledger


def _resolve_full_git_sha(
    repo_or_slot: Path | None,
    sha: str | None,
    fallback_sha: str | None = None,
) -> str | None:
    """Normalize a short or omitted git commit SHA to its full 40-char hex hash when possible."""
    raw = (sha or "").strip()
    fb = (fallback_sha or "").strip()
    if not raw:
        return fb or None
    if raw.startswith("snapshot:"):
        return raw
    if fb and len(fb) == 40 and fb.startswith(raw):
        return fb
    if len(raw) < 40 and repo_or_slot is not None and repo_or_slot.is_dir():
        res = subprocess.run(
            ["git", "-C", str(repo_or_slot), "rev-parse", "--verify", f"{raw}^{{commit}}"],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    return raw


def cmd_update_contract(args: argparse.Namespace) -> dict[str, Any]:
    """Update contract parameters strictly before any round or attempt has been recorded."""
    run_dir = resolve_run_dir(args.run_dir)
    ledger = load_ledger(run_dir)
    if ledger.get("rounds") or ledger.get("attempts"):
        raise ValueError(
            "cannot update-contract after rounds or attempts have been recorded; start a new run to preserve auditability"
        )
    before = dict(ledger["contract"])
    changed: dict[str, Any] = {}
    for attr, key in (
        ("direction", "direction"),
        ("min_gain_pct", "min_gain_pct"),
        ("build_cmd", "build_cmd"),
        ("test_cmd", "test_cmd"),
        ("bench_cmd", "bench_cmd"),
    ):
        val = getattr(args, attr, None)
        if val is not None and ledger["contract"].get(key) != val:
            ledger["contract"][key] = val
            changed[key] = {"before": before.get(key), "after": val}
    if not changed:
        raise ValueError("update-contract requires at least one modified contract field")
    ledger.setdefault("contract_updates", []).append(
        {
            "updated_at": _utc_now(),
            "reason": args.reason,
            "changes": changed,
        }
    )
    save_ledger(run_dir, ledger)
    return {"contract": ledger["contract"], "changes": changed, "reason": args.reason}


def cmd_register_baseline(args: argparse.Namespace) -> dict[str, Any]:
    ledger = load_ledger(args.run_dir)
    if args.cv_pct > 5.0:
        raise ValueError(f"baseline CV {args.cv_pct:.2f}% exceeds 5.0% noise gate; stabilize environment or core pinning first")
    if args.metric <= 0:
        raise ValueError("baseline metric must be positive")
    ledger["baseline"] = {
        "metric": args.metric,
        "cv_pct": args.cv_pct,
        "cores": args.cores,
        "snapshot_path": str(args.snapshot_path.resolve()) if getattr(args, "snapshot_path", None) else None,
        "registered_at": _utc_now(),
    }
    if getattr(args, "snapshot_path", None) and args.snapshot_path.is_file():
        snap_doc = json.loads(args.snapshot_path.read_text(encoding="utf-8"))
        snap_ref = f"snapshot:{snap_doc.get('snapshot_sha256', '')[:28]}"
        ledger["initial_snapshot_path"] = str(args.snapshot_path.resolve())
        ledger["accepted_snapshot_path"] = str(args.snapshot_path.resolve())
        if str(ledger["initial_parent_sha"]).startswith("snapshot:"):
            ledger["initial_parent_sha"] = snap_ref
            ledger["accepted_parent_sha"] = snap_ref
    ledger["state"] = "DIAGNOSE_AND_RETRIEVE"
    save_ledger(args.run_dir, ledger)
    return ledger


def cmd_plan_round(args: argparse.Namespace) -> dict[str, Any]:
    ledger = load_ledger(args.run_dir)
    if ledger["state"] not in ("DIAGNOSE_AND_RETRIEVE",):
        raise ValueError(f"cannot plan-round from state {ledger['state']} (expected DIAGNOSE_AND_RETRIEVE)")
    if ledger["current_round"] >= ledger["budgets"]["max_rounds"]:
        ledger["state"] = "AUTO_CLOSEOUT"
        save_ledger(args.run_dir, ledger)
        raise ValueError("max_rounds reached; run `evo_ctl.py finish`")
    if time.time() >= ledger["deadline_epoch"]:
        ledger["state"] = "AUTO_CLOSEOUT"
        save_ledger(args.run_dir, ledger)
        raise ValueError("deadline reached; run `evo_ctl.py finish`")

    direction = args.direction.strip().lower()
    if direction in ledger["frozen_directions"]:
        raise ValueError(
            f"direction {direction!r} is frozen after {ledger['budgets']['same_direction_fail_limit']} consecutive failures; choose a different bottleneck mechanism"
        )

    ledger["current_round"] += 1
    round_entry = {
        "round": ledger["current_round"],
        "direction": direction,
        "hypothesis": args.hypothesis,
        "parent_sha": ledger["accepted_parent_sha"],
        "started_at": _utc_now(),
        "verdict": "in_progress",
        "gain_pct": 0.0,
        "winning_slot": None,
        "accepted_sha": None,
        "card_id": args.card_id,
    }
    ledger["rounds"].append(round_entry)
    ledger["state"] = "CANDIDATE_ROLLOUTS"
    run_dir_res = resolve_run_dir(args.run_dir)
    delta_path = run_dir_res / ".evo_expected_delta.json"
    if delta_path.is_file():
        try:
            delta_doc = json.loads(delta_path.read_text(encoding="utf-8"))
            if isinstance(delta_doc, dict):
                delta_doc["round"] = round_entry["round"]
                delta_doc["direction"] = round_entry["direction"]
                delta_doc["parent_sha"] = round_entry["parent_sha"]
                _atomic_write_json(delta_path, delta_doc)
        except (OSError, json.JSONDecodeError):
            pass
    save_ledger(args.run_dir, ledger)
    return round_entry


def _evaluate_tier3_evidence(t3: dict[str, Any] | None) -> tuple[str | None, bool, bool, bool, float]:
    if not t3:
        return None, False, False, False, 0.0
    verdict = t3.get("verdict")
    corr_ok = bool((t3.get("correctness") or {}).get("passed") is True)
    fair_dict = t3.get("patch_fairness")
    fair_ok = True if fair_dict is None else bool(fair_dict.get("fair") is True and not fair_dict.get("harness_modified"))
    pb = t3.get("paired_benchmark") if isinstance(t3.get("paired_benchmark"), dict) else {}
    gain_pct = float(pb.get("gain_pct") or 0.0)
    health = pb.get("health") if isinstance(pb.get("health"), dict) else {}
    health_ok = bool(
        pb
        and health.get("cv_within_5pct", True)
        and not health.get("monotonic_drift_suspected", False)
        and health.get("dual_order_consistent", True)
        and health.get("directional_majority", True)
    )
    return verdict, corr_ok, fair_ok, health_ok, gain_pct


def cmd_record_attempt(args: argparse.Namespace) -> dict[str, Any]:
    ledger = load_ledger(args.run_dir)
    if args.tier2_json is not None and not args.tier2_json.is_file():
        raise FileNotFoundError(f"tier2-json not found: {args.tier2_json}")
    if args.tier3_json is not None and not args.tier3_json.is_file():
        raise FileNotFoundError(f"tier3-json not found: {args.tier3_json}")
    if args.patch_path is not None and not args.patch_path.is_file():
        raise FileNotFoundError(f"patch-path not found: {args.patch_path}")

    t2 = json.loads(args.tier2_json.read_text(encoding="utf-8")) if args.tier2_json else None
    t3 = json.loads(args.tier3_json.read_text(encoding="utf-8")) if args.tier3_json else None

    if args.outcome == "accepted" and (t2 is None or t3 is None):
        raise ValueError("record-attempt --outcome accepted requires both --tier2-json and --tier3-json")

    t3_verdict, t3_corr_ok, t3_fair_ok, t3_health_ok, gain_pct = _evaluate_tier3_evidence(t3)
    t2_verdict = t2.get("verdict") if t2 else None
    git_bind = ((t3 or {}).get("result_binding") or {}).get("git") or {}
    slot_dir_resolved = (
        str(args.slot_dir.resolve())
        if getattr(args, "slot_dir", None)
        else (str(git_bind["worktree"]) if git_bind.get("worktree") else None)
    )
    sha_repo = Path(slot_dir_resolved) if slot_dir_resolved else Path(ledger["contract"]["project_path"])
    resolved_cand_sha = _resolve_full_git_sha(sha_repo, args.candidate_sha, fallback_sha=git_bind.get("head_sha"))

    effective_outcome = args.outcome
    cur_parent_sha = str(ledger.get("accepted_parent_sha") or "")
    dirty_wt = bool(git_bind.get("dirty_worktree"))
    if args.outcome == "accepted":
        if t2_verdict != "pass":
            effective_outcome = "tier2_rejected"
        elif not t3_fair_ok or t3_verdict == "invalid":
            effective_outcome = "invalid"
        elif not t3_corr_ok or t3_verdict == "correctness_failed":
            effective_outcome = "correctness_failed"
        elif t3_verdict != "accepted" or not t3_health_ok:
            effective_outcome = (
                t3_verdict if t3_verdict in ("regressed", "below_threshold") else "below_threshold"
            )
        elif (
            args.role == "inner_explore"
            and ledger["contract"].get("isolation_mode") == "worktree"
            and git_bind.get("is_git")
            and (
                dirty_wt
                or (
                    resolved_cand_sha
                    and cur_parent_sha
                    and not cur_parent_sha.startswith("snapshot:")
                    and resolved_cand_sha == cur_parent_sha
                    and bool(git_bind.get("modified_files"))
                )
            )
        ):
            effective_outcome = "invalid"

    attempt = {
        "round": ledger["current_round"],
        "slot_id": args.slot_id,
        "role": args.role,
        "surface": (t2.get("surface") if t2 and t2.get("surface") else ledger["contract"].get("surface", "code")),
        "requested_outcome": args.outcome,
        "stage_outcome": effective_outcome,
        "gain_pct": gain_pct,
        "slot_dir": slot_dir_resolved,
        "parent_sha": git_bind.get("parent_sha"),
        "dirty_worktree": dirty_wt,
        "contaminated_by_accepted_parent": bool(git_bind.get("contaminated_by_accepted_parent")),
        "patch_path": str(args.patch_path.resolve()) if args.patch_path else None,
        "snapshot_path": str(args.snapshot_path.resolve()) if getattr(args, "snapshot_path", None) else None,
        "candidate_sha": resolved_cand_sha,
        "tier2_verdict": t2_verdict,
        "tier3_verdict": t3_verdict,
        "tier3_correctness_ok": t3_corr_ok,
        "tier3_fairness_ok": t3_fair_ok,
        "tier3_health_ok": t3_health_ok,
        "notes": args.notes or "",
        "recorded_at": _utc_now(),
    }
    ledger["attempts"].append(attempt)
    save_ledger(args.run_dir, ledger)
    return attempt


def cmd_decide_round(args: argparse.Namespace) -> dict[str, Any]:
    ledger = load_ledger(args.run_dir)
    if not ledger["rounds"]:
        raise ValueError("no active round to decide")
    cur_round = ledger["rounds"][-1]
    r_num = cur_round["round"]
    direction = cur_round["direction"]
    min_gain = float(ledger["contract"]["min_gain_pct"])

    round_attempts = [a for a in ledger["attempts"] if a["round"] == r_num and a["role"] == "inner_explore"]
    accepted = [
        a
        for a in round_attempts
        if a["stage_outcome"] == "accepted"
        and not a.get("dirty_worktree")
        and a.get("tier2_verdict") == "pass"
        and a.get("tier3_verdict") == "accepted"
        and a.get("tier3_correctness_ok") is True
        and a.get("tier3_fairness_ok") is True
        and a.get("tier3_health_ok") is True
        and a["gain_pct"] >= min_gain
    ]

    if accepted:
        run_dir_res = resolve_run_dir(args.run_dir)
        winner = max(accepted, key=lambda a: a["gain_pct"])
        cur_round["verdict"] = "accepted"
        cur_round["gain_pct"] = winner["gain_pct"]
        cur_round["winning_slot"] = winner["slot_id"]
        cur_round["winning_slot_dir"] = winner.get("slot_dir")
        if winner.get("candidate_sha"):
            sd_for_sha = Path(str(winner["slot_dir"])) if winner.get("slot_dir") else Path(ledger["contract"]["project_path"])
            full_winner_sha = _resolve_full_git_sha(sd_for_sha, str(winner["candidate_sha"])) or str(winner["candidate_sha"])
            winner["candidate_sha"] = full_winner_sha
            ledger["accepted_parent_sha"] = full_winner_sha
            cur_round["accepted_sha"] = full_winner_sha
            # Promote already-built clean winning worktree as default baseline for Round k+1 (zero rebuild!)
            if winner.get("slot_dir") and Path(str(winner["slot_dir"])).is_dir():
                sd = Path(str(winner["slot_dir"]))
                rev_r = subprocess.run(["git", "-C", str(sd), "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
                clean_r = subprocess.run(["git", "-C", str(sd), "diff", "--quiet"], capture_output=True, check=False)
                if rev_r.returncode == 0 and rev_r.stdout.strip() == full_winner_sha and clean_r.returncode == 0:
                    ledger["accepted_base_dir"] = str(sd.resolve())
        if winner.get("snapshot_path"):
            ledger["accepted_snapshot_path"] = winner["snapshot_path"]
        persisted_cum, persisted_round = _persist_winning_git_patch(
            run_dir_res,
            ledger,
            winner=winner,
            round_num=r_num,
            round_parent_sha=cur_round.get("parent_sha"),
        )
        if persisted_round:
            cur_round["round_patch_path"] = persisted_round
        if persisted_cum:
            ledger["best_patch_path"] = persisted_cum
        # Compound cumulative gain multiplicatively
        prev_mult = 1.0 + ledger["cumulative_gain_pct"] / 100.0
        new_mult = prev_mult * (1.0 + winner["gain_pct"] / 100.0)
        ledger["cumulative_gain_pct"] = round((new_mult - 1.0) * 100.0, 3)
        ledger["consecutive_low_gain_rounds"] = 0
        ledger["direction_failures"][direction] = 0

        if ledger["mode"] == "evolve-rsi" and len(ledger["verified_cards"]) < ledger["budgets"]["max_cards"]:
            ledger["state"] = "RSI_CARD_SYNTHESIS"
        elif r_num >= ledger["budgets"]["max_rounds"] or time.time() >= ledger["deadline_epoch"]:
            ledger["state"] = "AUTO_CLOSEOUT"
        else:
            ledger["state"] = "DIAGNOSE_AND_RETRIEVE"
    else:
        best_gain = max((a["gain_pct"] for a in round_attempts), default=0.0)
        cur_round["verdict"] = "rejected"
        cur_round["gain_pct"] = best_gain

        fails = int(ledger["direction_failures"].get(direction, 0)) + 1
        ledger["direction_failures"][direction] = fails
        if fails >= ledger["budgets"]["same_direction_fail_limit"] and direction not in ledger["frozen_directions"]:
            ledger["frozen_directions"].append(direction)

        # Count valid paired evaluation rounds with <1% gain toward auto-convergence
        had_valid_paired_run = any(a.get("tier3_verdict") in ("below_threshold", "regressed") for a in round_attempts)
        if had_valid_paired_run and best_gain < 1.0:
            ledger["consecutive_low_gain_rounds"] += 1

        if (
            ledger["consecutive_low_gain_rounds"] >= ledger["budgets"]["stagnation_limit"]
            or r_num >= ledger["budgets"]["max_rounds"]
            or time.time() >= ledger["deadline_epoch"]
        ):
            ledger["state"] = "AUTO_CLOSEOUT"
        else:
            ledger["state"] = "DIAGNOSE_AND_RETRIEVE"

    save_ledger(args.run_dir, ledger)
    return {
        "state": ledger["state"],
        "next_state": ledger["state"],
        "current_round": r_num,
        "accepted_parent_sha": ledger["accepted_parent_sha"],
        "accepted_base_dir": ledger.get("accepted_base_dir"),
        "best_patch_path": ledger.get("best_patch_path"),
        "round_decision": cur_round,
    }


def cmd_issue_card(args: argparse.Namespace) -> dict[str, Any]:
    """Validate Strategy Card schema + polarity + public_only zero-leakage gate before student re-verification."""
    ledger = load_ledger(args.run_dir)
    if ledger["state"] not in ("RSI_CARD_SYNTHESIS", "CARD_REPAIR_OR_SPLIT"):
        raise ValueError(f"cannot issue-card from state {ledger['state']}")

    card_text = args.card.read_text(encoding="utf-8")
    schema_check = validate_strategy_card(card_text)
    if not schema_check["valid"]:
        raise ValueError(f"strategy card failed schema/polarity check: {schema_check['errors']}")

    target_repo = Path(ledger["contract"]["project_path"])
    teacher_diff = Path(ledger["best_patch_path"]) if ledger.get("best_patch_path") else None
    leak_check = audit_card_public_only(
        card_text=card_text,
        target_repo=target_repo,
        teacher_diff=teacher_diff,
        forbidden_terms=[ledger["contract"]["target_symbol"]],
    )
    if not leak_check["public_only_verified"]:
        raise ValueError(f"strategy card failed public_only zero-leakage gate: {leak_check['leaks'][:3]}")

    prev = ledger.get("active_rsi_card") or {}
    card_id = str(schema_check["meta"]["id"])
    revision = (int(prev.get("revision", 0)) + 1) if prev.get("card_id") == card_id else 1
    if revision > ledger["budgets"]["max_card_revisions"] + 1:
        raise ValueError(f"card {card_id} exceeded max_card_revisions ({ledger['budgets']['max_card_revisions']})")

    frozen_dir = resolve_run_dir(args.run_dir) / "rsi" / "frozen_cards"
    frozen_dir.mkdir(parents=True, exist_ok=True)
    frozen_path = frozen_dir / f"{card_id}.r{revision}.md"
    card_bytes = card_text.encode("utf-8")
    frozen_path.write_bytes(card_bytes)

    active = {
        "card_id": card_id,
        "revision": revision,
        "frozen_path": str(frozen_path),
        "sha256": schema_check["body_sha256"],
        "file_sha256": hashlib.sha256(card_bytes).hexdigest(),
        "public_only_verified": True,
        "issued_at": _utc_now(),
    }
    ledger["active_rsi_card"] = active
    ledger["state"] = "STUDENT_CLEAN_REVERIFY"
    save_ledger(args.run_dir, ledger)
    return active


def cmd_verify_card(args: argparse.Namespace) -> dict[str, Any]:
    """Assess Clean Student independent re-verification results; promote card or route to repair/split."""
    ledger = load_ledger(args.run_dir)
    if ledger["state"] != "STUDENT_CLEAN_REVERIFY" or not ledger.get("active_rsi_card"):
        raise ValueError("no active frozen card awaiting STUDENT_CLEAN_REVERIFY")

    active = ledger["active_rsi_card"]
    min_gain = float(ledger["contract"]["min_gain_pct"])
    for p_eval in args.student_evals:
        if not p_eval.is_file():
            raise FileNotFoundError(f"student eval JSON not found: {p_eval}")
    eval_docs = [json.loads(p.read_text(encoding="utf-8")) for p in args.student_evals]

    t2_docs: list[dict[str, Any] | None] = [None] * len(eval_docs)
    if getattr(args, "student_tier2", None):
        for p_t2 in args.student_tier2:
            if not p_t2.is_file():
                raise FileNotFoundError(f"student Tier-2 JSON not found: {p_t2}")
        loaded_t2 = [json.loads(p.read_text(encoding="utf-8")) for p in args.student_tier2]
        if len(loaded_t2) == 1 and len(eval_docs) > 1:
            t2_docs = loaded_t2 * len(eval_docs)
        elif len(loaded_t2) == len(eval_docs):
            t2_docs = loaded_t2
        else:
            raise ValueError(
                f"--student-tier2 count ({len(loaded_t2)}) must match --student-evals count ({len(eval_docs)}) or be 1"
            )

    recorded_student_t2_ok = any(
        a.get("round") == ledger["current_round"]
        and a.get("role") == "clean_student"
        and a.get("tier2_verdict") == "pass"
        for a in ledger.get("attempts") or []
    )
    init_sha = str(ledger.get("initial_parent_sha") or "")
    acc_sha = str(ledger.get("accepted_parent_sha") or "")
    cur_round = ledger["rounds"][-1] if ledger.get("rounds") else {}
    expected_stu_parent = str(cur_round.get("parent_sha") or init_sha)
    forbidden_stu_sha = str(cur_round.get("accepted_sha") or acc_sha)

    passing: list[dict[str, Any]] = []
    for d, t2_doc in zip(eval_docs, t2_docs):
        t3_verdict, t3_corr_ok, t3_fair_ok, t3_health_ok, gain = _evaluate_tier3_evidence(d)
        if t3_verdict != "accepted" or not t3_corr_ok or not t3_fair_ok or not t3_health_ok or gain < min_gain:
            continue

        binding = d.get("result_binding") or {}
        # Enforce clean_student role + current round & active card revision binding (reject inner_explore reuse)
        if binding.get("role") != "clean_student":
            continue
        if binding.get("round") is not None and binding.get("round") != ledger.get("current_round"):
            continue
        if binding.get("card_id") is not None and binding.get("card_id") != active.get("card_id"):
            continue
        if binding.get("card_revision") is not None and binding.get("card_revision") != active.get("revision"):
            continue

        # Require unmodified contract test_cmd & bench_cmd on Clean Student runs
        cmd_bind = binding.get("commands_used") or {}
        if cmd_bind.get("matches_ledger_contract") is not True:
            continue

        # Require Clean Student Tier-2 verification (via --student-tier2, embedded tier2_binding, or recorded clean_student attempt)
        embedded_t2 = (binding.get("tier2_binding") or {}).get("verdict")
        t2_passed = (
            (t2_doc is not None and t2_doc.get("verdict") == "pass")
            or embedded_t2 == "pass"
            or (t2_doc is None and embedded_t2 is None and recorded_student_t2_ok)
        )
        if not t2_passed:
            continue

        # Enforce Clean Student baseline anchored at this round's unoptimized parent_sha (git) or initial snapshot (stateful)
        git_bind = binding.get("git") or {}
        if git_bind.get("contaminated_by_accepted_parent"):
            continue
        if git_bind.get("is_git") and expected_stu_parent and not expected_stu_parent.startswith("snapshot:"):
            stu_parent = git_bind.get("parent_sha")
            stu_head = git_bind.get("head_sha")
            if stu_parent and stu_parent != expected_stu_parent:
                continue
            if forbidden_stu_sha and forbidden_stu_sha != expected_stu_parent and stu_head == forbidden_stu_sha:
                continue
        elif expected_stu_parent.startswith("snapshot:") or ledger.get("initial_snapshot_path"):
            snap_bind = binding.get("baseline_snapshot") or {}
            rb_ver = d.get("rollback_verification")
            if rb_ver is not None and not rb_ver.get("drift_free"):
                continue
            init_snap_path = ledger.get("initial_snapshot_path")
            if init_snap_path and Path(init_snap_path).is_file():
                exp_snap_sha = json.loads(Path(init_snap_path).read_text(encoding="utf-8")).get("snapshot_sha256")
                if exp_snap_sha and snap_bind.get("snapshot_sha256") != exp_snap_sha:
                    continue

        passing.append(d)

    if passing:
        frozen_p = Path(active["frozen_path"])
        if not frozen_p.is_file():
            raise FileNotFoundError(f"frozen strategy card missing: {frozen_p}")
        frozen_bytes = frozen_p.read_bytes()
        expected_file_sha = active.get("file_sha256")
        if expected_file_sha and hashlib.sha256(frozen_bytes).hexdigest() != expected_file_sha:
            raise ValueError(
                f"frozen strategy card {frozen_p} was modified after issuance; re-audit via issue-card and re-verify"
            )
        best_gain = max(float(d["paired_benchmark"]["gain_pct"]) for d in passing)
        pack_dir = (
            args.install_pack_dir.resolve()
            if args.install_pack_dir
            else (Path(ledger["contract"]["project_path"]) / ".kpbot" / "strategy-pack")
        )
        pack_dir.mkdir(parents=True, exist_ok=True)
        dest = pack_dir / f"{active['card_id']}.md"
        dest.write_bytes(frozen_bytes)

        promoted = {
            "card_id": active["card_id"],
            "revision": active["revision"],
            "sha256": active["sha256"],
            "file_sha256": hashlib.sha256(frozen_bytes).hexdigest(),
            "student_gain_pct": best_gain,
            "installed_path": str(dest),
            "promoted_at": _utc_now(),
        }
        ledger["verified_cards"].append(promoted)
        if ledger["rounds"]:
            ledger["rounds"][-1]["card_id"] = active["card_id"]
        ledger["active_rsi_card"] = None
        if ledger["current_round"] >= ledger["budgets"]["max_rounds"] or len(ledger["verified_cards"]) >= ledger["budgets"]["max_cards"]:
            ledger["state"] = "AUTO_CLOSEOUT"
        else:
            ledger["state"] = "DIAGNOSE_AND_RETRIEVE"
        save_ledger(args.run_dir, ledger)
        return {"card_verdict": "promoted", "promoted": promoted, "next_state": ledger["state"]}

    # Student failed to reproduce gain independently
    if active["revision"] <= ledger["budgets"]["max_card_revisions"]:
        ledger["state"] = "CARD_REPAIR_OR_SPLIT"
        save_ledger(args.run_dir, ledger)
        return {
            "card_verdict": "needs_repair_or_split",
            "revision": active["revision"],
            "next_state": ledger["state"],
        }

    # Revision budget exhausted -> mark unverified without polluting strategy pack
    ledger["unverified_cards"].append({**active, "closed_at": _utc_now(), "reason": "student_reverify_exhausted"})
    ledger["active_rsi_card"] = None
    ledger["state"] = (
        "AUTO_CLOSEOUT" if ledger["current_round"] >= ledger["budgets"]["max_rounds"] else "DIAGNOSE_AND_RETRIEVE"
    )
    save_ledger(args.run_dir, ledger)
    return {"card_verdict": "unverified_discarded", "next_state": ledger["state"]}


def cmd_promote_student(args: argparse.Namespace) -> dict[str, Any]:
    """Directly promote a Clean Student variant that beat the current accepted parent under Tier-2 + Tier-3."""
    run_dir = resolve_run_dir(args.run_dir)
    ledger = load_ledger(run_dir)
    if ledger["state"] not in ("DIAGNOSE_AND_RETRIEVE", "AUTO_CLOSEOUT"):
        raise ValueError(
            f"cannot promote-student from state {ledger['state']} (expected DIAGNOSE_AND_RETRIEVE or AUTO_CLOSEOUT)"
        )
    if not args.tier2_json.is_file():
        raise FileNotFoundError(f"tier2-json not found: {args.tier2_json}")
    if not args.tier3_json.is_file():
        raise FileNotFoundError(f"tier3-json not found: {args.tier3_json}")

    t2 = json.loads(args.tier2_json.read_text(encoding="utf-8"))
    t3 = json.loads(args.tier3_json.read_text(encoding="utf-8"))
    t2_verdict = t2.get("verdict")
    t3_verdict, t3_corr_ok, t3_fair_ok, t3_health_ok, gain_pct = _evaluate_tier3_evidence(t3)
    min_gain = float(ledger["contract"]["min_gain_pct"])
    if (
        t2_verdict != "pass"
        or t3_verdict != "accepted"
        or not t3_corr_ok
        or not t3_fair_ok
        or not t3_health_ok
        or gain_pct < min_gain
    ):
        raise ValueError(
            f"student promotion gate failed (t2={t2_verdict}, t3={t3_verdict}, corr={t3_corr_ok}, "
            f"fair={t3_fair_ok}, health={t3_health_ok}, gain_pct={gain_pct:.2f}% < {min_gain:.2f}%)"
        )

    binding = t3.get("result_binding") or {}
    cmd_bind = binding.get("commands_used") or {}
    if cmd_bind.get("matches_ledger_contract") is not True:
        raise ValueError(
            "promote-student requires Tier-3 evidence evaluated with unmodified ledger contract test_cmd/bench_cmd"
        )

    prev_parent = str(ledger.get("accepted_parent_sha") or "")
    git_bind = binding.get("git") or {}
    if prev_parent.startswith("snapshot:") or ledger["contract"].get("isolation_mode") == "snapshot":
        snap_bind = binding.get("baseline_snapshot") or {}
        rb_ver = t3.get("rollback_verification") or {}
        if not rb_ver.get("drift_free"):
            raise ValueError("promote-student in snapshot mode requires drift_free rollback verification")
        acc_snap_path = ledger.get("accepted_snapshot_path") or ledger.get("initial_snapshot_path")
        if not acc_snap_path or not Path(acc_snap_path).is_file():
            raise ValueError("promote-student in snapshot mode requires an existing accepted baseline snapshot")
        exp_snap_sha = json.loads(Path(acc_snap_path).read_text(encoding="utf-8")).get("snapshot_sha256")
        if not exp_snap_sha or snap_bind.get("snapshot_sha256") != exp_snap_sha:
            raise ValueError(
                f"promote-student Tier-3 baseline_snapshot mismatch (got {snap_bind.get('snapshot_sha256')!r}, expected {exp_snap_sha!r})"
            )
    else:
        if not git_bind.get("is_git"):
            raise ValueError("promote-student in git mode requires result_binding.git.is_git=true")
        if git_bind.get("parent_sha") != prev_parent:
            raise ValueError(
                f"promote-student Tier-3 parent_sha ({git_bind.get('parent_sha')!r}) must match current accepted_parent_sha ({prev_parent!r})"
            )
        if git_bind.get("dirty_worktree"):
            raise ValueError("promote-student refuses uncommitted worktree edits; commit changes before Tier-3")

    slot_dir_resolved = (
        str(args.slot_dir.resolve())
        if getattr(args, "slot_dir", None)
        else (str(git_bind["worktree"]) if git_bind.get("worktree") else None)
    )
    sha_repo = Path(slot_dir_resolved) if slot_dir_resolved else Path(ledger["contract"]["project_path"])
    full_sha = _resolve_full_git_sha(sha_repo, args.candidate_sha, fallback_sha=git_bind.get("head_sha"))
    if not full_sha:
        raise ValueError("promote-student requires a resolvable git commit SHA (via --candidate-sha or tier3 result_binding)")
    if not prev_parent.startswith("snapshot:") and full_sha == prev_parent:
        raise ValueError("promote-student candidate_sha equals current accepted_parent_sha; commit student changes first")

    r_num = ledger["current_round"]
    slot_id = args.slot_id or f"r{r_num}_student_promoted"
    attempt = {
        "round": r_num,
        "slot_id": slot_id,
        "role": "student_promoted",
        "surface": (t2.get("surface") or ledger["contract"].get("surface", "code")),
        "requested_outcome": "accepted",
        "stage_outcome": "accepted",
        "gain_pct": gain_pct,
        "slot_dir": slot_dir_resolved,
        "parent_sha": prev_parent,
        "contaminated_by_accepted_parent": False,
        "patch_path": None,
        "snapshot_path": None,
        "candidate_sha": full_sha,
        "tier2_verdict": t2_verdict,
        "tier3_verdict": t3_verdict,
        "tier3_correctness_ok": t3_corr_ok,
        "tier3_fairness_ok": t3_fair_ok,
        "tier3_health_ok": t3_health_ok,
        "notes": args.notes or f"Direct promotion of superior Clean Student variant ({args.card_id or 'verified-card'})",
        "recorded_at": _utc_now(),
    }
    ledger["attempts"].append(attempt)
    ledger["accepted_parent_sha"] = full_sha

    if slot_dir_resolved and Path(slot_dir_resolved).is_dir():
        sd = Path(slot_dir_resolved)
        rev_r = subprocess.run(["git", "-C", str(sd), "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
        clean_r = subprocess.run(["git", "-C", str(sd), "diff", "--quiet"], capture_output=True, check=False)
        if rev_r.returncode == 0 and rev_r.stdout.strip() == full_sha and clean_r.returncode == 0:
            ledger["accepted_base_dir"] = str(sd.resolve())

    persisted_cum, persisted_round = _persist_winning_git_patch(
        run_dir,
        ledger,
        winner=attempt,
        round_num=r_num,
        round_parent_sha=prev_parent,
    )
    if persisted_cum:
        ledger["best_patch_path"] = persisted_cum
    if persisted_round:
        attempt["patch_path"] = persisted_round

    prev_factor = 1.0 + (float(ledger["cumulative_gain_pct"]) / 100.0)
    ledger["cumulative_gain_pct"] = round((prev_factor * (1.0 + gain_pct / 100.0) - 1.0) * 100.0, 4)
    ledger["consecutive_low_gain_rounds"] = 0
    ledger.setdefault("student_promotions", []).append(
        {
            "round": r_num,
            "slot_id": slot_id,
            "card_id": args.card_id,
            "from_parent_sha": prev_parent,
            "promoted_sha": full_sha,
            "gain_pct": gain_pct,
            "promoted_at": _utc_now(),
        }
    )
    save_ledger(run_dir, ledger)
    return {
        "promoted": True,
        "state": ledger["state"],
        "accepted_parent_sha": ledger["accepted_parent_sha"],
        "accepted_base_dir": ledger.get("accepted_base_dir"),
        "best_patch_path": ledger.get("best_patch_path"),
        "gain_pct": gain_pct,
        "cumulative_gain_pct": ledger["cumulative_gain_pct"],
    }


def cmd_finish(args: argparse.Namespace) -> dict[str, Any]:
    run_dir = resolve_run_dir(args.run_dir)
    ledger = load_ledger(run_dir)
    ledger["state"] = "COMPLETED"
    ledger["completed_at"] = _utc_now()

    # Export paired positive + negative candidates for user-confirmed MemoryHub ingestion
    positives = [
        a
        for a in ledger["attempts"]
        if a["stage_outcome"] == "accepted"
        and a.get("tier2_verdict") == "pass"
        and a.get("tier3_verdict") == "accepted"
    ]
    promotable_positives = [a for a in positives if a.get("role") in ("inner_explore", "student_promoted")]
    if promotable_positives:
        acc_sha = ledger.get("accepted_parent_sha")
        matching = [a for a in promotable_positives if acc_sha and a.get("candidate_sha") == acc_sha]
        best_winner = matching[-1] if matching else promotable_positives[-1]
        existing_best = ledger.get("best_patch_path")
        if not (existing_best and Path(str(existing_best)).is_file() and matching):
            persisted_cum, _ = _persist_winning_git_patch(
                run_dir,
                ledger,
                winner=best_winner,
                round_num=best_winner.get("round"),
            )
            if persisted_cum:
                ledger["best_patch_path"] = persisted_cum
    negatives = [
        a
        for a in ledger["attempts"]
        if a["stage_outcome"]
        in ("tier2_rejected", "static_refuted", "regressed", "correctness_failed", "below_threshold", "invalid")
    ]
    total_mem_candidates = len(positives) + len(negatives) + len(ledger["verified_cards"])
    memory_candidates = {
        "schema_version": 1,
        "run_id": ledger["run_id"],
        "requires_user_confirmation": True,
        "summary": {
            "total_candidates": total_mem_candidates,
            "positive_experiences_count": len(positives),
            "negative_counterexamples_count": len(negatives),
            "verified_strategy_cards_count": len(ledger["verified_cards"]),
        },
        "target_machine": ledger["machine"],
        "positive_experiences": positives,
        "negative_counterexamples": negatives,
        "verified_strategy_cards": ledger["verified_cards"],
    }
    mem_path = run_dir / "memoryhub_candidates.json"
    _atomic_write_json(mem_path, memory_candidates)

    report_lines = [
        f"# KPBot 双环自进化性能优化结案报告 (`{ledger['run_id']}`)",
        "",
        "## 1. 任务与基线概览",
        f"- **运行模式**: `{ledger['mode']}` | **优化表面**: `{ledger['contract'].get('surface', 'code')}` (`isolation={ledger['contract'].get('isolation_mode', 'worktree')}`)",
        f"- **目标对象与项目**: `{ledger['contract']['target_symbol']}` (`{ledger['contract']['project_path']}`)",
        f"- **硬件环境指纹**: `{ledger['machine'].get('kunpeng_model')}` (`cpu_part={ledger['machine'].get('cpu_part')}`, `isa={ledger['machine'].get('isa')}`)",
        f"- **初始父版 → 最终已验收父版**: `{ledger['initial_parent_sha']}` → `{ledger['accepted_parent_sha']}`",
        f"- **累计同机 AB/BA 配对净收益**: **`+{ledger['cumulative_gain_pct']:.2f}%`**",
        "",
        "## 2. 逐轮演化与门控轨迹",
        "",
        "| 轮次 | 机制方向 | 裁决结果 | 同机配对净收益 | 已验收 SHA | 关联验证策略卡 |",
        "|---:|---|---|---:|---|---|",
    ]
    for r in ledger["rounds"]:
        report_lines.append(
            f"| {r['round']} | `{r['direction']}` | `{r['verdict']}` | `{r['gain_pct']:+.2f}%` | "
            f"`{str(r.get('accepted_sha') or '-')[:12]}` | `{r.get('card_id') or '-'}` |"
        )

    report_lines.extend(
        [
            "",
            "## 3. 负结果与被拦截反例台账（Tier-2 静态证伪 & Tier-3 配对回退）",
            f"- 累计记录尝试席位数：`{len(ledger['attempts'])}`（正向验收 `{len(positives)}`，拦截/回退反例 `{len(negatives)}`）",
            f"- 触发 3 次失败自动熔断方向：`{ledger['frozen_directions'] or '无'}`",
            "",
            "## 4. 外环策略卡自进化（RSI）交付物",
            f"- 通过 `public_only` + Clean Student 独立复验晋升策略卡数：`{len(ledger['verified_cards'])}`",
            f"- 未通过独立复验被拦截草稿数：`{len(ledger['unverified_cards'])}`",
            f"- 待用户确认的 MemoryHub 成对经验导出文件：`{mem_path}`（共 `{total_mem_candidates}` 条：正例 `{len(positives)}` / 反例 `{len(negatives)}` / 验证策略卡 `{len(ledger['verified_cards'])}`）",
        ]
    )
    report_path = run_dir / "EVO_REPORT.md"
    report_path.write_text("\n".join(report_lines) + "\n", encoding="utf-8")
    save_ledger(run_dir, ledger)
    return {
        "state": ledger["state"],
        "accepted_parent_sha": ledger["accepted_parent_sha"],
        "accepted_base_dir": ledger.get("accepted_base_dir"),
        "best_patch_path": ledger.get("best_patch_path"),
        "cumulative_gain_pct": ledger["cumulative_gain_pct"],
        "verified_cards_count": len(ledger["verified_cards"]),
        "positive_experiences_count": len(positives),
        "negative_counterexamples_count": len(negatives),
        "memoryhub_total_candidates": total_mem_candidates,
        "report_path": str(report_path),
        "memoryhub_candidates_path": str(mem_path),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="subcmd", required=True)

    p_init = sub.add_parser("init", help="Initialize a new self-evolving optimization ledger")
    p_init.add_argument("--project", required=True, type=Path)
    p_init.add_argument("--run-dir", type=Path)
    p_init.add_argument("--run-id")
    p_init.add_argument("--mode", choices=VALID_MODES, default="evolve-code")
    p_init.add_argument("--surface", choices=VALID_SURFACES, default="code", help="Optimization surface: code, compiler, lib-swap, app-config, os-param, hw-param, or hybrid")
    p_init.add_argument("--isolation-mode", choices=("worktree", "snapshot"), help="Override slot isolation backend")
    p_init.add_argument("--target-symbol", required=True, help="Target function symbol, service name, or config parameter group")
    p_init.add_argument("--build-cmd", default="", help="Build command (optional for runtime config/OS/HW surfaces)")
    p_init.add_argument("--test-cmd", required=True)
    p_init.add_argument("--bench-cmd", required=True)
    p_init.add_argument("--direction", choices=("lower", "higher"), required=True, help="Optimization direction: 'lower' (latency/time) or 'higher' (throughput/QPS/MB/s)")
    p_init.add_argument("--min-gain-pct", type=float, default=1.0)
    p_init.add_argument("--max-rounds", type=int, default=6)
    p_init.add_argument("--max-cards", type=int, default=10)
    p_init.add_argument("--max-hours", type=float, default=12.0)

    p_upd = sub.add_parser("update-contract", help="Fix contract fields strictly before any round/attempt is recorded")
    p_upd.add_argument("--run-dir", required=True, help="Run directory path or 'auto'")
    p_upd.add_argument("--direction", choices=("lower", "higher"))
    p_upd.add_argument("--min-gain-pct", type=float)
    p_upd.add_argument("--build-cmd")
    p_upd.add_argument("--test-cmd")
    p_upd.add_argument("--bench-cmd")
    p_upd.add_argument("--reason", required=True, help="Audit reason for updating the contract")

    p_base = sub.add_parser("register-baseline", help="Freeze verified baseline measurement")
    p_base.add_argument("--run-dir", required=True, help="Run directory path or 'auto'")
    p_base.add_argument("--metric", required=True, type=float)
    p_base.add_argument("--cv-pct", required=True, type=float)
    p_base.add_argument("--cores", default="0")
    p_base.add_argument("--snapshot-path", type=Path, help="Optional initial state snapshot JSON for stateful surfaces")

    p_plan = sub.add_parser("plan-round", help="Start a round on an active non-frozen optimization direction")
    p_plan.add_argument("--run-dir", required=True, help="Run directory path or 'auto'")
    p_plan.add_argument("--direction", required=True)
    p_plan.add_argument("--hypothesis", required=True)
    p_plan.add_argument("--card-id")

    p_att = sub.add_parser("record-attempt", help="Record a slot's Tier-2 / Tier-3 evaluation attempt or static refutation")
    p_att.add_argument("--run-dir", required=True, help="Run directory path or 'auto'")
    p_att.add_argument("--slot-id", required=True)
    p_att.add_argument("--role", choices=("inner_explore", "clean_student"), default="inner_explore")
    p_att.add_argument(
        "--outcome",
        required=True,
        choices=(
            "tier2_rejected",
            "static_refuted",
            "correctness_failed",
            "regressed",
            "below_threshold",
            "accepted",
            "invalid",
        ),
    )
    p_att.add_argument("--tier2-json", type=Path)
    p_att.add_argument("--tier3-json", type=Path)
    p_att.add_argument("--slot-dir", type=Path, help="Optional slot worktree/directory path for auto patch export")
    p_att.add_argument("--patch-path", type=Path)
    p_att.add_argument("--snapshot-path", type=Path)
    p_att.add_argument("--candidate-sha")
    p_att.add_argument("--notes")

    p_dec = sub.add_parser("decide-round", help="Close current inner-loop round and update accepted parent / circuit breakers")
    p_dec.add_argument("--run-dir", required=True, help="Run directory path or 'auto'")

    p_iss = sub.add_parser("issue-card", help="Audit and freeze a Strategy Card for Clean Student re-verification")
    p_iss.add_argument("--run-dir", required=True, help="Run directory path or 'auto'")
    p_iss.add_argument("--card", required=True, type=Path)

    p_ver = sub.add_parser("verify-card", help="Evaluate Clean Student paired runs and promote or repair active card")
    p_ver.add_argument("--run-dir", required=True, help="Run directory path or 'auto'")
    p_ver.add_argument("--student-evals", nargs="+", required=True, type=Path)
    p_ver.add_argument("--student-tier2", nargs="+", type=Path, help="Clean Student Tier-2 audit JSON file(s) verifying mechanism materialized")
    p_ver.add_argument("--install-pack-dir", type=Path)

    p_prom = sub.add_parser(
        "promote-student",
        help="Directly promote a Clean Student variant that beat accepted_parent_sha under Tier-2 + Tier-3",
    )
    p_prom.add_argument("--run-dir", required=True, help="Run directory path or 'auto'")
    p_prom.add_argument("--slot-dir", type=Path, help="Clean Student worktree directory")
    p_prom.add_argument("--slot-id", help="Optional slot identifier for ledger recording")
    p_prom.add_argument("--card-id", help="Optional verified strategy card ID")
    p_prom.add_argument("--candidate-sha", help="Optional commit SHA (auto-resolved from tier3 result_binding)")
    p_prom.add_argument("--tier2-json", required=True, type=Path)
    p_prom.add_argument("--tier3-json", required=True, type=Path)
    p_prom.add_argument("--notes")

    p_state = sub.add_parser("state", help="Inspect current ledger state")
    p_state.add_argument("--run-dir", required=True, help="Run directory path or 'auto'")

    p_fin = sub.add_parser("finish", help="Close out run and export EVO_REPORT.md + MemoryHub candidates")
    p_fin.add_argument("--run-dir", required=True, help="Run directory path or 'auto'")

    args = parser.parse_args(argv)
    try:
        dispatch = {
            "init": cmd_init,
            "update-contract": cmd_update_contract,
            "register-baseline": cmd_register_baseline,
            "plan-round": cmd_plan_round,
            "record-attempt": cmd_record_attempt,
            "decide-round": cmd_decide_round,
            "issue-card": cmd_issue_card,
            "verify-card": cmd_verify_card,
            "promote-student": cmd_promote_student,
            "state": lambda a: load_ledger(a.run_dir),
            "finish": cmd_finish,
        }
        out = dispatch[args.subcmd](args)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
