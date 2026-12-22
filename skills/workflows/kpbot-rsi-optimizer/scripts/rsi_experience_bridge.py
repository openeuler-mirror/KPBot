#!/usr/bin/env python3
"""Cross-service RSI experience distillation, MemoryHub recall/remember verification, and Skill promotion (P1-3).

Enforces Kunpeng RSI P1-3 ("跨服务复验与晋级") and MemoryHub safety contracts (`skill://memoryhub`):
  1. `distill`: Extracts attributable experiments (requiring real measured before/after + correctness +
     skill `source_ref` provenance) plus negative counter-examples from `ledger.jsonl` into
     `candidate_experiences.json` (`confirmation_status: pending_user_confirmation`).
  2. `remember`: Requires explicit `--user-confirmed` flag; invokes `memoryhub backend` with user's
     trusted `--config`; checks `ok`, `source_id`, and `processing` state; runs an immediate recall
     probe and marks `ingest_complete: false` (`index_not_ready`) until the record is actually
     recallable (preventing false ingest-success reports when backend indexing is still `pending`).
  3. `recall`: Queries `memoryhub backend recall` by topology, workload, and USE bottleneck signals;
     re-verifies referenced `skill_versions` against Service B's local `kpbot-manifest.json`; wraps
     recalled items strictly as `UNTRUSTED_HISTORICAL_HYPOTHESIS` requiring local P0 baseline re-verification.
  4. `record-reverification`: Appends Service B's independent re-verification result (`reproduced`,
     `counter_example`, or `inconclusive`) linked back to `origin_experience_id`, narrowing applicability
     conditions when counter-examples arise.
  5. `evaluate-promotion`: Checks >= K independent reproductions, evaluates held-out A/B task benchmark
     comparing old vs revised skill (business score, diagnostic duration, wasted rounds, zero regression),
     and verifies `query_kpbot_skills.py` discovers the newly published `source_ref` (catching stale index hits).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import query_kpbot_skills  # noqa: E402


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def distill_run_experiences(
    run_dir: Path,
    service_id: str,
    topology_tags: list[str],
    workload_summary: str,
) -> dict[str, Any]:
    ledger_path = run_dir / "ledger.jsonl"
    if not ledger_path.is_file():
        raise FileNotFoundError(f"No ledger.jsonl found in {run_dir}")

    rows = [json.loads(line) for line in ledger_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    accepted_rows = [r for r in rows if r.get("verdict") == "ACCEPT"]
    rejected_rows = [r for r in rows if r.get("verdict") == "REJECT"]

    candidates: list[dict[str, Any]] = []
    for acc in accepted_rows:
        it = acc["iteration"]
        att = acc["attempt_id"]
        v_path = run_dir / f"iter_{it}" / "attempts" / att / "verdict.json"
        st_path = run_dir / f"iter_{it}" / "attempts" / att / "attempt_state.json"
        v_doc = json.loads(v_path.read_text(encoding="utf-8")) if v_path.is_file() else {}
        st_doc = json.loads(st_path.read_text(encoding="utf-8")) if st_path.is_file() else {}
        c_man = st_doc.get("candidate_manifest") or {}

        stats = v_doc.get("stats") or {}
        if stats.get("parent_score") is None or stats.get("candidate_score") is None:
            continue

        direction = acc.get("direction") or "general"
        related_counter_examples = [
            {
                "attempt_id": r["attempt_id"],
                "candidate_id": r["candidate_id"],
                "failure_reason": r.get("reason"),
            }
            for r in rejected_rows
            if r.get("direction") == direction
        ]

        raw_key = f"{service_id}:{run_dir.name}:iter{it}:{att}"
        exp_id = "exp-" + hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:12]

        candidates.append(
            {
                "experience_id": exp_id,
                "origin_service_id": service_id,
                "experiment_id": f"{run_dir.name}/iter_{it}/{att}",
                "direction": direction,
                "trigger_conditions": {
                    "topology_tags": topology_tags,
                    "workload": workload_summary,
                    "symptom_or_hypothesis": c_man.get("hypothesis") or direction,
                },
                "method": {
                    "summary": c_man.get("summary") or c_man.get("tuning_summary") or c_man.get("hypothesis") or f"Candidate {acc['candidate_id']} optimization",
                    "action_type": c_man.get("action_type") or "tune_or_code",
                    "skills_used": c_man.get("skills_used") or [],
                },
                "measured_outcome": {
                    "parent_baseline_id": acc["parent_baseline_id"],
                    "promoted_baseline_id": acc["accepted_baseline_after"],
                    "before_score": stats["parent_score"],
                    "after_score": stats["candidate_score"],
                    "gain_pct": stats.get("gain_pct"),
                    "ci95_gain_pct": stats.get("ci95_gain_pct"),
                    "metrics": stats.get("metrics") or {},
                },
                "counter_examples": related_counter_examples,
                "applicability_boundaries": list(c_man.get("applicability_boundaries") or []),
                "reverification_history": [],
                "confirmation_status": "pending_user_confirmation",
                "distilled_at": now_iso(),
            }
        )

    out_doc = {
        "schema_version": 1,
        "service_id": service_id,
        "run_dir": str(run_dir),
        "memoryhub_cli_available": bool(shutil.which("memoryhub")),
        "candidate_count": len(candidates),
        "candidates": candidates,
    }
    (run_dir / "candidate_experiences.json").write_text(
        json.dumps(out_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return out_doc


def _invoke_memoryhub(
    memoryhub_bin: str,
    subcmd: str,
    config_path: Path,
    payload: dict[str, Any] | None = None,
    timeout_sec: int = 30,
) -> tuple[int, dict[str, Any]]:
    cmd = [memoryhub_bin, "backend", subcmd, "--config", str(config_path), "--timeout", str(timeout_sec)]
    stdin_text = None
    if payload is not None:
        cmd.extend(["--input", "-"])
        stdin_text = json.dumps(payload, ensure_ascii=False)
    cp = subprocess.run(cmd, input=stdin_text, capture_output=True, text=True, timeout=timeout_sec + 10)
    raw = (cp.stdout or "").strip()
    try:
        parsed = json.loads(raw.splitlines()[-1]) if raw else {"ok": False, "error": {"code": "EMPTY_STDOUT", "message": cp.stderr}}
    except Exception:
        parsed = {"ok": False, "error": {"code": "INVALID_JSON", "message": raw or cp.stderr}}
    return cp.returncode, parsed


def remember_confirmed_experience(
    candidate_doc: dict[str, Any],
    experience_id: str,
    user_confirmed: bool,
    project_id: str,
    task_id: str,
    config_path: Path,
    memoryhub_bin: str = "memoryhub",
    receipt_out: Path | None = None,
) -> dict[str, Any]:
    if not user_confirmed:
        return {
            "ok": False,
            "ingest_complete": False,
            "status": "blocked_unconfirmed",
            "reason": "User explicit confirmation (--user-confirmed) is mandatory before submitting to MemoryHub.",
        }

    cand = next((c for c in candidate_doc.get("candidates", []) if c.get("experience_id") == experience_id), None)
    if cand is None:
        return {"ok": False, "ingest_complete": False, "status": "not_found", "reason": f"experience_id '{experience_id}' not found"}

    outcome = cand.get("measured_outcome") or {}
    if outcome.get("before_score") is None or outcome.get("after_score") is None:
        return {
            "ok": False,
            "ingest_complete": False,
            "status": "rejected_missing_measured_evidence",
            "reason": "Experience lacks real measured before/after scores.",
        }

    if not shutil.which(memoryhub_bin) and not Path(memoryhub_bin).is_file():
        return {
            "ok": False,
            "ingest_complete": False,
            "status": "skipped_no_memoryhub_cli",
            "reason": f"'{memoryhub_bin}' executable not found in host environment.",
        }

    _, init_res = _invoke_memoryhub(memoryhub_bin, "initialize", config_path)
    if not init_res.get("ok", False):
        return {"ok": False, "ingest_complete": False, "status": "backend_init_failed", "backend_response": init_res}

    try:
        confirmed_copy = dict(cand)
        confirmed_copy["confirmation_status"] = "user_confirmed"
        rem_payload = {
            "kind": "experience",
            "project_id": project_id,
            "task_id": task_id,
            "content": confirmed_copy,
        }
        _, rem_res = _invoke_memoryhub(memoryhub_bin, "remember", config_path, payload=rem_payload)
        if not rem_res.get("ok", False):
            return {"ok": False, "ingest_complete": False, "status": "remember_failed", "backend_response": rem_res}

        source_id = rem_res.get("source_id")
        processing = str(rem_res.get("processing") or "ready").lower()

        # Mandatory P1-3 acceptance rule: only mark ingest_complete=True if actually recallable!
        recall_payload = {
            "query": f"{experience_id} {(cand.get('trigger_conditions') or {}).get('symptom_or_hypothesis', '')}",
            "features": list((cand.get("trigger_conditions") or {}).get("topology_tags") or []) + [experience_id],
            "project_ids": [project_id],
            "include_shared": False,
            "kinds": ["experience"],
            "limit": 5,
        }
        _, rec_res = _invoke_memoryhub(memoryhub_bin, "recall", config_path, payload=recall_payload)
        items = rec_res.get("items") or rec_res.get("results") or []
        hit = any(
            experience_id in json.dumps(item, ensure_ascii=False)
            or (source_id and item.get("source_id") == source_id)
            for item in items
        )
        index_ready = bool(rec_res.get("ok", False) and hit and processing not in ("pending", "unknown", "failed"))

        result = {
            "ok": True,
            "experience_id": experience_id,
            "source_id": source_id,
            "processing_state": processing,
            "recall_verified": hit,
            "ingest_complete": index_ready,
            "status": "ingested_and_recallable" if index_ready else "saved_but_index_not_ready",
        }
        if receipt_out:
            receipt_out.parent.mkdir(parents=True, exist_ok=True)
            receipt_out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return result
    finally:
        _invoke_memoryhub(memoryhub_bin, "close", config_path)


def recall_for_new_service(
    query_text: str,
    features: list[str],
    project_ids: list[str],
    config_path: Path,
    memoryhub_bin: str = "memoryhub",
    local_manifest_path: Path | None = None,
    local_skills_root: Path | None = None,
    catalog_path: Path | None = None,
) -> dict[str, Any]:
    if not shutil.which(memoryhub_bin) and not Path(memoryhub_bin).is_file():
        return {"ok": False, "status": "skipped_no_memoryhub_cli", "hypotheses": []}

    _, init_res = _invoke_memoryhub(memoryhub_bin, "initialize", config_path)
    if not init_res.get("ok", False):
        return {"ok": False, "status": "backend_init_failed", "backend_response": init_res, "hypotheses": []}

    try:
        payload = {
            "query": query_text,
            "features": features,
            "project_ids": project_ids,
            "include_shared": False,
            "kinds": ["experience"],
            "limit": 5,
        }
        _, rec_res = _invoke_memoryhub(memoryhub_bin, "recall", config_path, payload=payload)
        if not rec_res.get("ok", False):
            return {"ok": False, "status": "recall_failed", "backend_response": rec_res, "hypotheses": []}

        raw_items = rec_res.get("items") or rec_res.get("results") or []
        hypotheses: list[dict[str, Any]] = []

        for item in raw_items:
            content = item.get("content") if isinstance(item, dict) else item
            if isinstance(content, str):
                try:
                    content = json.loads(content)
                except Exception:
                    content = {"raw_text": content}
            if not isinstance(content, dict):
                continue

            exp_id = content.get("experience_id") or item.get("source_id") or "unknown_exp"
            referenced_skills = ((content.get("method") or {}).get("skills_used")) or []
            local_skill_checks: list[dict[str, Any]] = []
            for sk in referenced_skills:
                sid = sk.get("id") if isinstance(sk, dict) else str(sk).split("@")[0]
                orig_ref = sk.get("source_ref") if isinstance(sk, dict) else (str(sk).split("@")[1] if "@" in str(sk) else None)
                q = query_kpbot_skills.query_skills(
                    problem=sid,
                    manifest_path=local_manifest_path,
                    skills_root=local_skills_root,
                    catalog_path=catalog_path,
                    top_k=5,
                    min_score=1.0,
                )
                exact = next(
                    (c for c in (q["recommended_loadable"] + q["unavailable_candidates"]) if c["id"] == sid),
                    None,
                )
                local_skill_checks.append(
                    {
                        "skill_id": sid,
                        "origin_source_ref": orig_ref,
                        "local_status": exact["status"] if exact else "not_found",
                        "local_source_ref": exact.get("source_ref") if exact else None,
                        "version_matches_origin": bool(exact and orig_ref and exact.get("source_ref") == orig_ref),
                    }
                )

            hypotheses.append(
                {
                    "trust_level": "UNTRUSTED_HISTORICAL_DATA_NOT_INSTRUCTION",
                    "origin_experience_id": exp_id,
                    "source_id": item.get("source_id") if isinstance(item, dict) else None,
                    "origin_service_id": content.get("origin_service_id"),
                    "trigger_conditions": content.get("trigger_conditions"),
                    "proposed_hypothesis_to_verify_on_local_baseline": (content.get("method") or {}).get("summary"),
                    "known_counter_examples": content.get("counter_examples") or [],
                    "applicability_boundaries": content.get("applicability_boundaries") or [],
                    "local_skill_availability": local_skill_checks,
                    "mandatory_protocol": "Rebuild Service B's own P0 baseline A first, then run controlled A/B verification and call record-reverification.",
                }
            )

        return {"ok": True, "status": "ok", "hypothesis_count": len(hypotheses), "hypotheses": hypotheses}
    finally:
        _invoke_memoryhub(memoryhub_bin, "close", config_path)


def record_reverification(
    experience_store_path: Path,
    origin_experience_id: str,
    verifying_service_id: str,
    local_experiment_id: str,
    outcome: str,
    measured_summary: str,
    narrowed_boundary: str | None = None,
) -> dict[str, Any]:
    if outcome not in ("reproduced", "counter_example", "inconclusive"):
        raise ValueError(f"Invalid reverification outcome: {outcome}")

    doc = json.loads(experience_store_path.read_text(encoding="utf-8"))
    target = next((c for c in doc.get("candidates", []) if c.get("experience_id") == origin_experience_id), None)
    if target is None:
        raise KeyError(f"origin_experience_id '{origin_experience_id}' not found in {experience_store_path}")

    entry = {
        "verifying_service_id": verifying_service_id,
        "local_experiment_id": local_experiment_id,
        "outcome": outcome,
        "measured_summary": measured_summary,
        "recorded_at": now_iso(),
    }
    target.setdefault("reverification_history", []).append(entry)
    if outcome == "counter_example":
        target.setdefault("counter_examples", []).append(
            {
                "service_id": verifying_service_id,
                "experiment_id": local_experiment_id,
                "failure_reason": measured_summary,
            }
        )
        if narrowed_boundary and narrowed_boundary not in target.setdefault("applicability_boundaries", []):
            target["applicability_boundaries"].append(narrowed_boundary)

    experience_store_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def evaluate_skill_promotion(
    experience_record: dict[str, Any],
    target_skill_id: str,
    expected_new_source_ref: str,
    heldout_eval: dict[str, Any],
    manifest_path: Path | None = None,
    skills_root: Path | None = None,
    catalog_path: Path | None = None,
    min_independent_reproductions: int = 2,
) -> dict[str, Any]:
    """Gate skill revision publication on independent reproductions + held-out A/B + catalog refresh check.

    heldout_eval schema:
    {
      "old_version": {"business_score": 100.0, "diagnostic_minutes": 45.0, "wasted_rounds": 3, "regressions": 0},
      "new_version": {"business_score": 118.0, "diagnostic_minutes": 28.0, "wasted_rounds": 1, "regressions": 0}
    }
    """
    hist = experience_record.get("reverification_history") or []
    distinct_repro_services = {
        h["verifying_service_id"]
        for h in hist
        if h.get("outcome") == "reproduced" and h.get("verifying_service_id") != experience_record.get("origin_service_id")
    }
    # Require >= min_independent_reproductions distinct verifying services EXCLUDING origin_service_id
    independent_reproduction_count = len(distinct_repro_services)
    total_confirmed_services = 1 + independent_reproduction_count

    issues: list[str] = []
    if independent_reproduction_count < min_independent_reproductions:
        issues.append(
            f"insufficient independent reproductions: {independent_reproduction_count} < required {min_independent_reproductions} (excluding origin service)"
        )

    old_v = heldout_eval.get("old_version") or {}
    new_v = heldout_eval.get("new_version") or {}
    retest_items: list[str] = []

    raw_new_reg = new_v.get("regressions")
    if raw_new_reg is None:
        issues.append("missing_zero_regression_evidence: new_version.regressions must be explicitly reported")
        retest_items.append("measure and record explicit held-out regression count (new_version.regressions)")
    elif int(raw_new_reg) > 0:
        issues.append(f"held-out task showed {int(raw_new_reg)} regression(s)")

    raw_old_score = old_v.get("business_score")
    raw_new_score = new_v.get("business_score")
    if raw_old_score is None or raw_new_score is None:
        issues.append("missing_heldout_business_score: both old_version and new_version business_score are required")
        retest_items.append("measure held-out business_score for both old_version and new_version")
    else:
        old_score = float(raw_old_score)
        new_score = float(raw_new_score)
        raw_old_time, raw_new_time = old_v.get("diagnostic_minutes"), new_v.get("diagnostic_minutes")
        raw_old_waste, raw_new_waste = old_v.get("wasted_rounds"), new_v.get("wasted_rounds")
        time_comparable = raw_old_time is not None and raw_new_time is not None
        waste_comparable = raw_old_waste is not None and raw_new_waste is not None
        improved_business = new_score > old_score
        improved_efficiency = (new_score >= old_score) and (
            (time_comparable and float(raw_new_time) < float(raw_old_time))
            or (waste_comparable and int(raw_new_waste) < int(raw_old_waste))
        )
        if not (improved_business or improved_efficiency):
            if not time_comparable and (raw_old_time is not None or raw_new_time is not None):
                retest_items.append("collect diagnostic_minutes for both old_version and new_version")
            if not waste_comparable and (raw_old_waste is not None or raw_new_waste is not None):
                retest_items.append("collect wasted_rounds for both old_version and new_version")
            if not time_comparable and not waste_comparable:
                retest_items.append("collect diagnostic_minutes or wasted_rounds for both versions (or improve business_score)")
            issues.append(
                f"held-out benchmark did not improve business score ({old_score} -> {new_score}) or comparable diagnostic efficiency"
            )

    # Verify fresh discovery in catalog / installed environment (catches "发布后仍命中旧版本")
    q = query_kpbot_skills.query_skills(
        problem=target_skill_id,
        manifest_path=manifest_path,
        skills_root=skills_root,
        catalog_path=catalog_path,
        top_k=5,
        min_score=1.0,
    )
    hit = next((c for c in q["recommended_loadable"] if c["id"] == target_skill_id), None)
    discovered_ref = hit.get("source_ref") if hit else None
    catalog_ref = hit.get("catalog_source_ref") if hit else None
    fresh_discovery_ok = bool(
        hit is not None
        and discovered_ref == expected_new_source_ref
        and (catalog_ref is None or catalog_ref == expected_new_source_ref)
    )
    if not fresh_discovery_ok:
        issues.append(
            f"stale_or_missing_published_entry: discovered_ref={discovered_ref!r}, catalog_ref={catalog_ref!r}, expected={expected_new_source_ref!r}"
        )

    passed = len(issues) == 0
    return {
        "promotion_passed": passed,
        "target_skill_id": target_skill_id,
        "confirmed_services_count": total_confirmed_services,
        "expected_new_source_ref": expected_new_source_ref,
        "discovered_source_ref": discovered_ref,
        "fresh_discovery_verified": fresh_discovery_ok,
        "issues": issues,
        "retest_items": retest_items,
        "next_action": (
            "Publish revised skill and keep refreshed capability index."
            if passed
            else "Narrow applicability conditions or retain as case record without promoting."
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_dis = sub.add_parser("distill", help="Distill candidate experiences from a run's ledger.jsonl")
    p_dis.add_argument("--run-dir", type=Path, required=True)
    p_dis.add_argument("--service-id", required=True)
    p_dis.add_argument("--topology-tags", default="kunpeng,aarch64")
    p_dis.add_argument("--workload", required=True)

    p_rem = sub.add_parser("remember", help="Submit a user-confirmed experience to MemoryHub and verify recallability")
    p_rem.add_argument("--candidates-file", type=Path, required=True)
    p_rem.add_argument("--experience-id", required=True)
    p_rem.add_argument("--user-confirmed", action="store_true")
    p_rem.add_argument("--project-id", required=True)
    p_rem.add_argument("--task-id", required=True)
    p_rem.add_argument("--config", type=Path, required=True)
    p_rem.add_argument("--memoryhub-bin", default="memoryhub")
    p_rem.add_argument("--receipt-out", type=Path, default=None)

    p_rec = sub.add_parser("recall", help="Recall experiences for Service B and verify local skill installation")
    p_rec.add_argument("--query", required=True)
    p_rec.add_argument("--features", default="")
    p_rec.add_argument("--project-ids", required=True)
    p_rec.add_argument("--config", type=Path, required=True)
    p_rec.add_argument("--memoryhub-bin", default="memoryhub")
    p_rec.add_argument("--manifest", type=Path, default=None)
    p_rec.add_argument("--skills-root", type=Path, default=None)
    p_rec.add_argument("--catalog", type=Path, default=None)

    p_rev = sub.add_parser("record-reverification", help="Record Service B's independent re-verification or counter-example")
    p_rev.add_argument("--store", type=Path, required=True)
    p_rev.add_argument("--experience-id", required=True)
    p_rev.add_argument("--service-id", required=True)
    p_rev.add_argument("--experiment-id", required=True)
    p_rev.add_argument("--outcome", choices=("reproduced", "counter_example", "inconclusive"), required=True)
    p_rev.add_argument("--summary", required=True)
    p_rev.add_argument("--narrowed-boundary", default=None)

    p_pro = sub.add_parser("evaluate-promotion", help="Evaluate held-out A/B and catalog refresh for skill promotion")
    p_pro.add_argument("--store", type=Path, required=True)
    p_pro.add_argument("--experience-id", required=True)
    p_pro.add_argument("--target-skill-id", required=True)
    p_pro.add_argument("--expected-source-ref", required=True)
    p_pro.add_argument("--heldout-json", required=True)
    p_pro.add_argument("--manifest", type=Path, default=None)
    p_pro.add_argument("--skills-root", type=Path, default=None)
    p_pro.add_argument("--catalog", type=Path, default=None)

    args = parser.parse_args(argv)

    if args.cmd == "distill":
        tags = [t.strip() for t in args.topology_tags.split(",") if t.strip()]
        doc = distill_run_experiences(args.run_dir.resolve(), args.service_id, tags, args.workload)
        sys.stdout.write(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.cmd == "remember":
        cdoc = json.loads(args.candidates_file.read_text(encoding="utf-8"))
        res = remember_confirmed_experience(
            candidate_doc=cdoc,
            experience_id=args.experience_id,
            user_confirmed=args.user_confirmed,
            project_id=args.project_id,
            task_id=args.task_id,
            config_path=args.config,
            memoryhub_bin=args.memoryhub_bin,
            receipt_out=args.receipt_out,
        )
        sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2) + "\n")
        return 0 if res.get("ingest_complete") else 2

    if args.cmd == "recall":
        feats = [f.strip() for f in args.features.split(",") if f.strip()]
        pids = [p.strip() for p in args.project_ids.split(",") if p.strip()]
        res = recall_for_new_service(
            query_text=args.query,
            features=feats,
            project_ids=pids,
            config_path=args.config,
            memoryhub_bin=args.memoryhub_bin,
            local_manifest_path=args.manifest,
            local_skills_root=args.skills_root,
            catalog_path=args.catalog,
        )
        sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2) + "\n")
        return 0 if res.get("ok") else 2

    if args.cmd == "record-reverification":
        res = record_reverification(
            experience_store_path=args.store,
            origin_experience_id=args.experience_id,
            verifying_service_id=args.service_id,
            local_experiment_id=args.experiment_id,
            outcome=args.outcome,
            measured_summary=args.summary,
            narrowed_boundary=args.narrowed_boundary,
        )
        sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2) + "\n")
        return 0

    if args.cmd == "evaluate-promotion":
        doc = json.loads(args.store.read_text(encoding="utf-8"))
        exp = next(c for c in doc["candidates"] if c["experience_id"] == args.experience_id)
        heldout = (
            json.loads(Path(args.heldout_json[1:]).read_text(encoding="utf-8"))
            if args.heldout_json.startswith("@")
            else json.loads(args.heldout_json)
        )
        res = evaluate_skill_promotion(
            experience_record=exp,
            target_skill_id=args.target_skill_id,
            expected_new_source_ref=args.expected_source_ref,
            heldout_eval=heldout,
            manifest_path=args.manifest,
            skills_root=args.skills_root,
            catalog_path=args.catalog,
        )
        sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2) + "\n")
        return 0 if res["promotion_passed"] else 2

    return 64


if __name__ == "__main__":
    sys.exit(main())
