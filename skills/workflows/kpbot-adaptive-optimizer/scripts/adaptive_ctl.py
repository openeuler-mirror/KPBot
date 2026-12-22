#!/usr/bin/env python3
"""Unified CLI & state-machine controller for kpbot-adaptive-optimizer.

Manages persistent sessions under `<workdir>/.kpbot/adaptive/<run_id>/` (or `--run-dir`):
  - context_manifest.json   : 6-asset x 3-state reachability profile + tier
  - dynamic_workflow.json   : synthesized DAG with segments & relay checkpoints
  - dynamic_workflow.md     : human-readable plan summary
  - dynamic_workflow.html   : standalone interactive SVG topology viewer
  - session_state.json      : durable state machine (`INIT_PROBE` .. `DELIVER`)
  - evidence_ledger.json    : shared blackboard decoupling heterogeneous skills
  - handoff/<id>/           : outbound manual relay bundles
  - inbox/<id>/             : inbound verified relay outputs
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from asset_probe import (  # noqa: E402
    ASSET_KEYS,
    INTERACTION_MODES,
    build_context_manifest,
    classify_scenario_and_tier,
    parse_asset_spec,
)
from offline_analyzer import analyze_offline_files  # noqa: E402
from relay_bundle import ingest_inbox, pack_handoff, sha256_file  # noqa: E402
from report_builder import build_delivery_report  # noqa: E402
from workflow_composer import (  # noqa: E402
    classify_capabilities,
    compose_workflow,
    load_capabilities,
    render_workflow_html,
    render_workflow_markdown,
)

VALID_CONFIDENCE = ("L1_MEASURED", "L2_STATIC_PROVEN", "L3_INFERRED")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _make_run_id(problem: str) -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    digest = hashlib.sha256(f"{ts}:{problem}".encode("utf-8")).hexdigest()[:6]
    return f"{ts}-{digest}"


def _ready_nodes(workflow: dict[str, Any]) -> list[dict[str, Any]]:
    done = {n["id"] for n in workflow["nodes"] if n.get("status") == "completed"}
    ready: list[dict[str, Any]] = []
    for n in workflow["nodes"]:
        if n.get("status") == "completed":
            continue
        if all(dep in done for dep in n.get("depends_on") or []):
            ready.append(n)
    return ready


def cmd_init(args: argparse.Namespace) -> dict[str, Any]:
    workdir = Path(args.workdir).expanduser().resolve() if args.workdir else Path.cwd().resolve()
    if not workdir.is_dir():
        raise FileNotFoundError(
            f"Target workdir does not exist or is not a directory: {workdir}. "
            "Check --workdir spelling or create the directory before running init."
        )
    run_id = args.run_id or _make_run_id(args.problem or "")
    run_dir = Path(args.run_dir).expanduser().resolve() if args.run_dir else (workdir / ".kpbot" / "adaptive" / run_id)
    run_dir.mkdir(parents=True, exist_ok=True)

    offline_files = [x.strip() for x in (args.offline_files or "").split(",") if x.strip()]
    explicit_domains = [x.strip() for x in (args.domains or "").split(",") if x.strip()]
    overrides = {
        "source": args.source,
        "build": args.build,
        "binary": args.binary,
        "runtime": args.runtime,
        "telemetry": args.telemetry,
        "benchmark": args.benchmark,
    }

    manifest = build_context_manifest(
        run_id=run_id,
        workdir=workdir,
        interaction_mode=args.mode,
        problem=args.problem or "",
        asset_overrides=overrides,
        offline_files=offline_files,
        explicit_domains=explicit_domains,
    )
    state = {
        "schema_version": "1.0",
        "run_id": run_id,
        "run_dir": str(run_dir),
        "state": "INIT_PROBE",
        "interaction_mode": args.mode,
        "plan_version": 0,
        "active_relay_checkpoint": None,
        "pending_replan_triggers": [],
        "last_completed_phase": None,
        "updated_at": _now(),
        "history": [{"at": _now(), "event": "init", "state": "INIT_PROBE"}],
    }
    ledger = {
        "schema_version": "1.0",
        "run_id": run_id,
        "entries": [],
    }

    _write_json(run_dir / "context_manifest.json", manifest)
    _write_json(run_dir / "session_state.json", state)
    _write_json(run_dir / "evidence_ledger.json", ledger)

    return {
        "run_id": run_id,
        "run_dir": str(run_dir),
        "state": state["state"],
        "scenario_archetype": manifest["scenario_archetype"],
        "deliverable_tier": manifest["deliverable_tier"],
        "interaction_mode": manifest["interaction_mode"],
        "domain_hints": manifest["domain_hints"],
        "assets": manifest["assets"],
        "delegation_candidate": manifest["delegation_candidate"],
    }


def cmd_plan(args: argparse.Namespace) -> dict[str, Any]:
    run_dir = Path(args.run_dir).expanduser().resolve()
    manifest = _read_json(run_dir / "context_manifest.json")
    state = _read_json(run_dir / "session_state.json")
    caps = load_capabilities(Path(args.capabilities) if args.capabilities else None)

    workflow = compose_workflow(manifest, caps)
    state["plan_version"] = int(state.get("plan_version", 0)) + 1
    state["state"] = "USER_CONFIRM"
    state["updated_at"] = _now()
    state["history"].append({"at": _now(), "event": "plan", "plan_version": state["plan_version"], "state": "USER_CONFIRM"})

    _write_json(run_dir / "dynamic_workflow.json", workflow)
    (run_dir / "dynamic_workflow.md").write_text(render_workflow_markdown(workflow, manifest), encoding="utf-8")
    _write_json(run_dir / "session_state.json", state)

    return {
        "run_dir": str(run_dir),
        "state": state["state"],
        "plan_version": state["plan_version"],
        "scenario_archetype": workflow["scenario_archetype"],
        "deliverable_tier": workflow["deliverable_tier"],
        "capability_source": workflow.get("capability_source", "catalog"),
        "node_count": len(workflow["nodes"]),
        "segment_count": len(workflow["segments"]),
        "relay_checkpoints": [n["id"] for n in workflow["nodes"] if n["node_type"] == "relay_checkpoint"],
        "degradations": workflow["degradations"],
        "workflow_md": str(run_dir / "dynamic_workflow.md"),
    }


def cmd_confirm(args: argparse.Namespace) -> dict[str, Any]:
    run_dir = Path(args.run_dir).expanduser().resolve()
    state = _read_json(run_dir / "session_state.json")
    workflow = _read_json(run_dir / "dynamic_workflow.json")

    ready = _ready_nodes(workflow)
    if not ready:
        state["state"] = "DELIVER"
    elif ready[0]["node_type"] == "relay_checkpoint":
        state["state"] = "RELAY_WAIT"
        state["active_relay_checkpoint"] = ready[0]["id"]
    else:
        state["state"] = "EXEC_SEGMENT"
        state["active_relay_checkpoint"] = None
    state["updated_at"] = _now()
    state["history"].append({"at": _now(), "event": "confirm", "state": state["state"]})
    _write_json(run_dir / "session_state.json", state)

    return {
        "state": state["state"],
        "interaction_mode": state["interaction_mode"],
        "next_nodes": [{"id": n["id"], "skill_id": n["skill_id"], "execution_mode": n["execution_mode"], "zone": n["zone"]} for n in ready],
    }


def cmd_status(args: argparse.Namespace) -> dict[str, Any]:
    run_dir = Path(args.run_dir).expanduser().resolve()
    manifest = _read_json(run_dir / "context_manifest.json")
    state = _read_json(run_dir / "session_state.json")
    ledger = _read_json(run_dir / "evidence_ledger.json")
    wf_path = run_dir / "dynamic_workflow.json"
    workflow = _read_json(wf_path) if wf_path.is_file() else None

    completed = [n["id"] for n in workflow["nodes"] if n.get("status") == "completed"] if workflow else []
    pending = [n["id"] for n in workflow["nodes"] if n.get("status") != "completed"] if workflow else []
    ready = _ready_nodes(workflow) if workflow else []

    return {
        "run_id": manifest["run_id"],
        "run_dir": str(run_dir),
        "state": state["state"],
        "interaction_mode": state["interaction_mode"],
        "scenario_archetype": manifest["scenario_archetype"],
        "deliverable_tier": manifest["deliverable_tier"],
        "plan_version": state.get("plan_version", 0),
        "active_relay_checkpoint": state.get("active_relay_checkpoint"),
        "pending_replan_triggers": state.get("pending_replan_triggers", []),
        "progress": {
            "completed_count": len(completed),
            "pending_count": len(pending),
            "completed_nodes": completed,
            "ready_nodes": [n["id"] for n in ready],
        },
        "evidence_count": len(ledger.get("entries", [])),
    }


def cmd_next(args: argparse.Namespace) -> dict[str, Any]:
    run_dir = Path(args.run_dir).expanduser().resolve()
    state = _read_json(run_dir / "session_state.json")
    workflow = _read_json(run_dir / "dynamic_workflow.json")

    if state["state"] == "PHASE_PAUSE":
        if not args.resume_phase:
            return {
                "state": "PHASE_PAUSE",
                "action": "await_user_phase_confirmation",
                "message": "interactive 模式下当前阶段已结束；向用户汇报黑板证据后，传入 --resume-phase 继续。",
                "ready_nodes": [n["id"] for n in _ready_nodes(workflow)],
            }
        state["state"] = "EXEC_SEGMENT"
        state["updated_at"] = _now()
        state["history"].append({"at": _now(), "event": "resume_phase", "state": "EXEC_SEGMENT"})
        _write_json(run_dir / "session_state.json", state)

    if state["state"] in ("INIT_PROBE", "USER_CONFIRM", "RELAY_WAIT", "REPLAN_GATE", "DELIVER"):
        return {
            "state": state["state"],
            "active_relay_checkpoint": state.get("active_relay_checkpoint"),
            "pending_replan_triggers": state.get("pending_replan_triggers", []),
            "ready_nodes": [n["id"] for n in _ready_nodes(workflow)],
        }

    ready = _ready_nodes(workflow)
    if not ready:
        state["state"] = "DELIVER"
        state["updated_at"] = _now()
        _write_json(run_dir / "session_state.json", state)
        return {"state": "DELIVER", "ready_nodes": []}

    direct_ready = [n for n in ready if n["node_type"] != "relay_checkpoint"]
    relay_ready = [n for n in ready if n["node_type"] == "relay_checkpoint"]

    if direct_ready:
        return {
            "state": "EXEC_SEGMENT",
            "interaction_mode": state["interaction_mode"],
            "dispatch_nodes": direct_ready,
            "deferred_relays": [r["id"] for r in relay_ready],
        }

    # Only relay checkpoints remain ready -> transition to RELAY_WAIT
    cp = relay_ready[0]
    state["state"] = "RELAY_WAIT"
    state["active_relay_checkpoint"] = cp["id"]
    state["updated_at"] = _now()
    state["history"].append({"at": _now(), "event": "enter_relay_wait", "checkpoint_id": cp["id"]})
    _write_json(run_dir / "session_state.json", state)
    return {
        "state": "RELAY_WAIT",
        "action": "run_relay_pack",
        "checkpoint": cp,
    }


def cmd_record(args: argparse.Namespace) -> dict[str, Any]:
    run_dir = Path(args.run_dir).expanduser().resolve()
    if args.confidence not in VALID_CONFIDENCE:
        raise ValueError(f"Invalid confidence {args.confidence!r}; expected one of {VALID_CONFIDENCE}")

    state = _read_json(run_dir / "session_state.json")
    workflow = _read_json(run_dir / "dynamic_workflow.json")
    ledger = _read_json(run_dir / "evidence_ledger.json")

    if state.get("state") != "EXEC_SEGMENT":
        raise ValueError(
            f"Cannot record node in state {state.get('state')!r}; expected 'EXEC_SEGMENT'. "
            "Run confirm / next --resume-phase / relay-ingest / replan first."
        )

    node = next((n for n in workflow["nodes"] if n["id"] == args.node_id), None)
    if node is None:
        raise KeyError(f"Node {args.node_id!r} not found in dynamic_workflow.json")
    if node.get("node_type") == "relay_checkpoint":
        raise ValueError(
            f"Node {args.node_id!r} is a relay_checkpoint; complete it via `relay-pack` and `relay-ingest`."
        )
    if node.get("status") == "completed":
        raise ValueError(f"Node {args.node_id!r} is already completed.")

    ready_direct = [n["id"] for n in _ready_nodes(workflow) if n.get("node_type") != "relay_checkpoint"]
    if node["id"] not in ready_direct:
        done = {n["id"] for n in workflow["nodes"] if n.get("status") == "completed"}
        unsatisfied = [d for d in (node.get("depends_on") or []) if d not in done]
        raise ValueError(
            f"Node {node['id']!r} is not ready (unsatisfied depends_on: {unsatisfied}). "
            f"Currently recordable node(s): {ready_direct}"
        )

    artifacts_meta: list[dict[str, Any]] = []
    for raw_p in [x.strip() for x in (args.artifacts or "").split(",") if x.strip()]:
        p = Path(raw_p).expanduser()
        entry: dict[str, Any] = {"path": str(p)}
        if p.is_file():
            entry["sha256"] = sha256_file(p)
            entry["size_bytes"] = p.stat().st_size
        artifacts_meta.append(entry)

    hypotheses = [x.strip() for x in (args.hypotheses or "").split(",") if x.strip()]
    open_qs = [x.strip() for x in (args.open_questions or "").split(",") if x.strip()]
    triggers = [x.strip().lower() for x in (args.replan_triggers or "").split(",") if x.strip()]

    ev_id = f"ev-{len(ledger['entries']) + 1:03d}"
    ledger["entries"].append(
        {
            "entry_id": ev_id,
            "recorded_at": _now(),
            "node_id": node["id"],
            "skill_id": node["skill_id"],
            "phase": node["phase"],
            "track": node.get("track", "main"),
            "confidence": args.confidence,
            "summary": args.summary,
            "artifacts": artifacts_meta,
            "hypotheses": hypotheses,
            "open_questions": open_qs,
            "replan_triggers": triggers,
        }
    )

    node["status"] = "completed"
    node["completed_at"] = _now()
    node["recorded_confidence"] = args.confidence

    # Compute next state transition
    remaining_same_phase = [
        n for n in workflow["nodes"]
        if n["phase"] == node["phase"] and n.get("status") != "completed" and n["node_type"] != "relay_checkpoint"
    ]
    ready = _ready_nodes(workflow)

    if triggers:
        state["state"] = "REPLAN_GATE"
        state["pending_replan_triggers"] = sorted(set(state.get("pending_replan_triggers", [])) | set(triggers))
    elif not ready and all(n.get("status") == "completed" for n in workflow["nodes"]):
        state["state"] = "DELIVER"
    elif ready and all(n["node_type"] == "relay_checkpoint" for n in ready):
        state["state"] = "RELAY_WAIT"
        state["active_relay_checkpoint"] = ready[0]["id"]
    elif state["interaction_mode"] == "interactive" and not remaining_same_phase:
        state["state"] = "PHASE_PAUSE"
        state["last_completed_phase"] = node["phase"]
    else:
        state["state"] = "EXEC_SEGMENT"

    state["updated_at"] = _now()
    state["history"].append({"at": _now(), "event": "record", "node_id": node["id"], "entry_id": ev_id, "state": state["state"]})

    _write_json(run_dir / "dynamic_workflow.json", workflow)
    _write_json(run_dir / "evidence_ledger.json", ledger)
    _write_json(run_dir / "session_state.json", state)

    return {
        "entry_id": ev_id,
        "node_id": node["id"],
        "confidence": args.confidence,
        "state": state["state"],
        "active_relay_checkpoint": state.get("active_relay_checkpoint"),
        "pending_replan_triggers": state.get("pending_replan_triggers", []),
        "next_ready_nodes": [n["id"] for n in ready],
    }


def cmd_relay_pack(args: argparse.Namespace) -> dict[str, Any]:
    run_dir = Path(args.run_dir).expanduser().resolve()
    workflow = _read_json(run_dir / "dynamic_workflow.json")
    state = _read_json(run_dir / "session_state.json")

    cp = next((n for n in workflow["nodes"] if n["id"] == args.checkpoint_id and n["node_type"] == "relay_checkpoint"), None)
    if cp is None:
        raise KeyError(f"Relay checkpoint {args.checkpoint_id!r} not found in dynamic_workflow.json")

    patches = [x.strip() for x in (args.patches or "").split(",") if x.strip()]
    packed = pack_handoff(run_dir, cp, patch_files=patches)

    cp["status"] = "waiting_relay"
    state["state"] = "RELAY_WAIT"
    state["active_relay_checkpoint"] = cp["id"]
    state["updated_at"] = _now()
    state["history"].append({"at": _now(), "event": "relay_pack", "checkpoint_id": cp["id"]})

    _write_json(run_dir / "dynamic_workflow.json", workflow)
    _write_json(run_dir / "session_state.json", state)
    return packed


def cmd_relay_ingest(args: argparse.Namespace) -> dict[str, Any]:
    run_dir = Path(args.run_dir).expanduser().resolve()
    workflow = _read_json(run_dir / "dynamic_workflow.json")
    state = _read_json(run_dir / "session_state.json")
    ledger = _read_json(run_dir / "evidence_ledger.json")

    cp = next((n for n in workflow["nodes"] if n["id"] == args.checkpoint_id and n["node_type"] == "relay_checkpoint"), None)
    if cp is None:
        raise KeyError(f"Relay checkpoint {args.checkpoint_id!r} not found in dynamic_workflow.json")

    inbox_override = Path(args.inbox_dir).expanduser() if args.inbox_dir else None
    result = ingest_inbox(run_dir, cp["id"], inbox_override=inbox_override)

    if result["status"] != "verified":
        return {
            **result,
            "state": state["state"],
            "resumed": False,
        }

    ev_id = f"ev-{len(ledger['entries']) + 1:03d}"
    # Raw relay handoff ingestion only proves file integrity/SHA-256, not adjudicated L1_MEASURED gain;
    # keep confidence at L3_INFERRED + pending_adjudication=True until local adjudication/static audit completes.
    ledger["entries"].append(
        {
            "entry_id": ev_id,
            "recorded_at": _now(),
            "node_id": cp["id"],
            "skill_id": cp["skill_id"],
            "phase": cp["phase"],
            "track": cp.get("track", "main"),
            "confidence": "L3_INFERRED",
            "pending_adjudication": True,
            "summary": args.summary
            or (
                f"人工摆渡检查点 {cp['id']} ({cp['zone']}) 回传产物完整性与 SHA-256 校验通过"
                f" ({len(result['verified_files'])} 个必需文件；待本地核验/opt-acceptance-gate 正式裁决)"
            ),
            "artifacts": result["verified_files"],
            "extra_files": result.get("extra_files", []),
            "hypotheses": [],
            "open_questions": [],
            "replan_triggers": [],
        }
    )

    cp["status"] = "completed"
    cp["completed_at"] = _now()
    state["active_relay_checkpoint"] = None

    ready = _ready_nodes(workflow)
    if not ready and all(n.get("status") == "completed" for n in workflow["nodes"]):
        state["state"] = "DELIVER"
    elif ready and all(n["node_type"] == "relay_checkpoint" for n in ready):
        state["state"] = "RELAY_WAIT"
        state["active_relay_checkpoint"] = ready[0]["id"]
    else:
        state["state"] = "EXEC_SEGMENT"

    state["updated_at"] = _now()
    state["history"].append({"at": _now(), "event": "relay_ingest", "checkpoint_id": cp["id"], "entry_id": ev_id, "state": state["state"]})

    _write_json(run_dir / "dynamic_workflow.json", workflow)
    _write_json(run_dir / "evidence_ledger.json", ledger)
    _write_json(run_dir / "session_state.json", state)

    return {
        **result,
        "entry_id": ev_id,
        "state": state["state"],
        "resumed": True,
        "next_ready_nodes": [n["id"] for n in ready],
    }


def cmd_replan(args: argparse.Namespace) -> dict[str, Any]:
    run_dir = Path(args.run_dir).expanduser().resolve()
    manifest = _read_json(run_dir / "context_manifest.json")
    state = _read_json(run_dir / "session_state.json")
    old_wf = _read_json(run_dir / "dynamic_workflow.json")
    caps = load_capabilities(Path(args.capabilities) if args.capabilities else None)

    # Apply domain additions (including any pending replan triggers)
    add_domains = [x.strip().lower() for x in (args.add_domains or "").split(",") if x.strip()]
    merged_domains = sorted(set(manifest.get("domain_hints", [])) | set(add_domains) | set(state.get("pending_replan_triggers", [])))
    manifest["domain_hints"] = merged_domains

    # Apply asset upgrades/changes (`asset=state[:qual]`)
    for spec in args.set_asset or []:
        if "=" not in spec:
            raise ValueError(f"--set-asset must use format <asset>=<state[:qual]>, got {spec!r}")
        k, v = spec.split("=", 1)
        k = k.strip().lower()
        if k not in ASSET_KEYS:
            raise ValueError(f"Unknown asset key {k!r}; expected one of {ASSET_KEYS}")
        parsed = parse_asset_spec(v)
        assert parsed is not None
        manifest["assets"][k].update(parsed)
        if parsed["state"] == "absent":
            manifest["assets"][k].pop("zone", None)
            manifest["assets"][k]["access"] = "none"
        elif parsed["state"] == "manual_relay":
            manifest["assets"][k].setdefault("zone", f"{k}-zone")

    manifest.update(classify_scenario_and_tier(manifest["assets"]))
    preserved = {n["id"]: n for n in old_wf.get("nodes", [])}
    reason = args.reason or f"replan: domains={add_domains}, assets={args.set_asset or []}"
    new_wf = compose_workflow(manifest, caps, preserved_nodes=preserved, replan_reason=reason)

    state["plan_version"] = int(state.get("plan_version", 0)) + 1
    state["pending_replan_triggers"] = []
    state["state"] = "USER_CONFIRM"
    state["updated_at"] = _now()
    state["history"].append({"at": _now(), "event": "replan", "plan_version": state["plan_version"], "reason": reason})

    _write_json(run_dir / "context_manifest.json", manifest)
    _write_json(run_dir / "dynamic_workflow.json", new_wf)
    (run_dir / "dynamic_workflow.md").write_text(render_workflow_markdown(new_wf, manifest), encoding="utf-8")
    _write_json(run_dir / "session_state.json", state)

    return {
        "plan_version": state["plan_version"],
        "state": state["state"],
        "scenario_archetype": new_wf["scenario_archetype"],
        "deliverable_tier": new_wf["deliverable_tier"],
        "domain_hints": manifest["domain_hints"],
        "nodes": [{"id": n["id"], "skill_id": n["skill_id"], "status": n["status"]} for n in new_wf["nodes"]],
    }


def cmd_switch_mode(args: argparse.Namespace) -> dict[str, Any]:
    run_dir = Path(args.run_dir).expanduser().resolve()
    if args.mode not in INTERACTION_MODES:
        raise ValueError(f"Invalid mode {args.mode!r}; expected one of {INTERACTION_MODES}")
    manifest = _read_json(run_dir / "context_manifest.json")
    state = _read_json(run_dir / "session_state.json")
    old_mode = state["interaction_mode"]
    manifest["interaction_mode"] = args.mode
    state["interaction_mode"] = args.mode
    if state["state"] == "PHASE_PAUSE" and args.mode == "guided-pipeline":
        state["state"] = "EXEC_SEGMENT"
    state["updated_at"] = _now()
    state["history"].append({"at": _now(), "event": "switch_mode", "from": old_mode, "to": args.mode})

    _write_json(run_dir / "context_manifest.json", manifest)
    _write_json(run_dir / "session_state.json", state)

    wf_path = run_dir / "dynamic_workflow.json"
    if wf_path.is_file():
        wf = _read_json(wf_path)
        wf["interaction_mode"] = args.mode
        _write_json(wf_path, wf)

    return {"previous_mode": old_mode, "interaction_mode": args.mode, "state": state["state"]}


def cmd_render_html(args: argparse.Namespace) -> dict[str, Any]:
    run_dir = Path(args.run_dir).expanduser().resolve()
    manifest = _read_json(run_dir / "context_manifest.json")
    workflow = _read_json(run_dir / "dynamic_workflow.json")
    state = _read_json(run_dir / "session_state.json")
    out_path = Path(args.out).expanduser().resolve() if args.out else (run_dir / "dynamic_workflow.html")
    out_path.write_text(render_workflow_html(workflow, manifest, state), encoding="utf-8")
    return {"html_path": str(out_path)}


def cmd_query_skills(args: argparse.Namespace) -> dict[str, Any]:
    run_dir = Path(args.run_dir).expanduser().resolve()
    manifest = _read_json(run_dir / "context_manifest.json")
    caps = load_capabilities(Path(args.capabilities) if args.capabilities else None)
    classified = classify_capabilities(caps, manifest)

    installed_set: set[str] | None = None
    if args.manifest:
        mpath = Path(args.manifest).expanduser().resolve()
        if mpath.is_file():
            mdata = _read_json(mpath)
            installed_set = set(mdata.get("installed_skills") or [])

    limit = int(args.limit)
    out_buckets: dict[str, list[dict[str, Any]]] = {}
    for bucket_name, items in classified["buckets"].items():
        filtered = items
        if args.phase:
            filtered = [x for x in filtered if args.phase in (x.get("phase_roles") or [])]
        if installed_set is not None and bucket_name in ("runnable_direct", "runnable_relay"):
            for item in filtered:
                item = dict(item)
                item["installed"] = item["id"] in installed_set
        out_buckets[bucket_name] = [
            {
                "id": x["id"],
                "skill_uri": x["skill_uri"],
                "phase_roles": x["phase_roles"],
                "requires_assets": x["requires_assets"],
                "score": x["score"],
                "reason": x["reason"],
                **({"installed": x["id"] in installed_set} if installed_set is not None else {}),
            }
            for x in filtered[:limit]
        ]

    return {
        "scenario_archetype": manifest["scenario_archetype"],
        "deliverable_tier": manifest["deliverable_tier"],
        "summary": classified["summary"],
        "buckets": out_buckets,
    }


def cmd_analyze_offline(args: argparse.Namespace) -> dict[str, Any]:
    run_dir = Path(args.run_dir).expanduser().resolve()
    manifest = _read_json(run_dir / "context_manifest.json")
    raw_files = [x.strip() for x in (args.files or "").split(",") if x.strip()]
    if not raw_files:
        raw_files = list(manifest["assets"].get("telemetry", {}).get("paths") or [])
    paths = [Path(p).expanduser().resolve() for p in raw_files]

    analysis = analyze_offline_files(paths, top_k=int(args.top_k))
    _write_json(run_dir / "offline_analysis.json", analysis)

    if args.update_manifest and analysis["detected_domain_triggers"]:
        merged = sorted(set(manifest.get("domain_hints", [])) | set(analysis["detected_domain_triggers"]))
        manifest["domain_hints"] = merged
        _write_json(run_dir / "context_manifest.json", manifest)

    return {
        "analysis_path": str(run_dir / "offline_analysis.json"),
        **analysis,
    }


def cmd_deliver(args: argparse.Namespace) -> dict[str, Any]:
    run_dir = Path(args.run_dir).expanduser().resolve()
    manifest = _read_json(run_dir / "context_manifest.json")
    workflow = _read_json(run_dir / "dynamic_workflow.json")
    state = _read_json(run_dir / "session_state.json")
    ledger = _read_json(run_dir / "evidence_ledger.json")
    offline_path = run_dir / "offline_analysis.json"
    offline = _read_json(offline_path) if offline_path.is_file() else None

    report_md = build_delivery_report(manifest, workflow, state, ledger, offline_analysis=offline)
    out_path = Path(args.out).expanduser().resolve() if args.out else (run_dir / "DELIVERY_REPORT.md")
    out_path.write_text(report_md, encoding="utf-8")

    return {
        "report_path": str(out_path),
        "scenario_archetype": manifest["scenario_archetype"],
        "deliverable_tier": manifest["deliverable_tier"],
        "state": state["state"],
        "evidence_count": len(ledger.get("entries", [])),
    }


def cmd_export_template(args: argparse.Namespace) -> dict[str, Any]:
    run_dir = Path(args.run_dir).expanduser().resolve()
    manifest = _read_json(run_dir / "context_manifest.json")
    workflow = _read_json(run_dir / "dynamic_workflow.json")

    template_name = args.name or manifest["scenario_archetype"].lower()
    template_doc = {
        "schema_version": "1.0",
        "template_name": template_name,
        "scenario_archetype": workflow["scenario_archetype"],
        "deliverable_tier": workflow["deliverable_tier"],
        "asset_pattern": {k: manifest["assets"][k]["state"] for k in ASSET_KEYS},
        "domain_hints": manifest.get("domain_hints", []),
        "degradations": workflow.get("degradations", []),
        "nodes": [
            {
                "id": n["id"],
                "node_type": n["node_type"],
                "phase": n["phase"],
                "title": n["title"],
                "skill_id": n["skill_id"],
                "execution_mode": n["execution_mode"],
                "zone": n["zone"],
                "track": n["track"],
                "depends_on": n["depends_on"],
                "target_confidence": n["target_confidence"],
                "degraded_from": n.get("degraded_from"),
                **({"relay_kind": n["relay_kind"], "covered_skills": n.get("covered_skills", [])} if n["node_type"] == "relay_checkpoint" else {}),
            }
            for n in workflow["nodes"]
        ],
    }
    out_path = Path(args.out).expanduser().resolve() if args.out else (run_dir / f"template-{template_name}.json")
    _write_json(out_path, template_doc)
    return {"template_path": str(out_path), "template_name": template_name, "node_count": len(template_doc["nodes"])}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Probe assets and initialize adaptive session")
    p_init.add_argument("--workdir", default=".", help="Target workspace directory")
    p_init.add_argument("--run-dir", default=None, help="Explicit session state directory")
    p_init.add_argument("--run-id", default=None, help="Optional custom run_id")
    p_init.add_argument("--mode", choices=INTERACTION_MODES, default="interactive", help="Interaction mode")
    p_init.add_argument("--problem", default="", help="Performance problem statement")
    p_init.add_argument("--source", default=None, help="source reachability: direct|manual_relay|absent[:qual]")
    p_init.add_argument("--build", default=None, help="build reachability")
    p_init.add_argument("--binary", default=None, help="binary reachability")
    p_init.add_argument("--runtime", default=None, help="runtime reachability")
    p_init.add_argument("--telemetry", default=None, help="telemetry reachability")
    p_init.add_argument("--benchmark", default=None, help="benchmark reachability")
    p_init.add_argument("--offline-files", default="", help="Comma-separated offline profile files")
    p_init.add_argument("--domains", default="", help="Comma-separated explicit domain hints")
    p_init.set_defaults(func=cmd_init)

    p_plan = sub.add_parser("plan", help="Compose dynamic workflow DAG from context_manifest.json")
    p_plan.add_argument("--run-dir", required=True)
    p_plan.add_argument("--capabilities", default=None, help="Optional path to catalog/capabilities.json")
    p_plan.set_defaults(func=cmd_plan)

    p_confirm = sub.add_parser("confirm", help="Confirm workflow DAG and begin execution")
    p_confirm.add_argument("--run-dir", required=True)
    p_confirm.set_defaults(func=cmd_confirm)

    p_status = sub.add_parser("status", help="Inspect current session state and progress")
    p_status.add_argument("--run-dir", required=True)
    p_status.set_defaults(func=cmd_status)

    p_next = sub.add_parser("next", help="Get next executable node(s) or pause/relay checkpoint")
    p_next.add_argument("--run-dir", required=True)
    p_next.add_argument("--resume-phase", action="store_true", help="Resume after interactive PHASE_PAUSE")
    p_next.set_defaults(func=cmd_next)

    p_rec = sub.add_parser("record", help="Record completed node outcome into evidence_ledger.json")
    p_rec.add_argument("--run-dir", required=True)
    p_rec.add_argument("--node-id", required=True)
    p_rec.add_argument("--confidence", required=True, choices=VALID_CONFIDENCE)
    p_rec.add_argument("--summary", required=True)
    p_rec.add_argument("--artifacts", default="")
    p_rec.add_argument("--hypotheses", default="")
    p_rec.add_argument("--open-questions", default="")
    p_rec.add_argument("--replan-triggers", default="")
    p_rec.set_defaults(func=cmd_record)

    p_rp = sub.add_parser("relay-pack", help="Pack manual relay handoff bundle for an isolated checkpoint")
    p_rp.add_argument("--run-dir", required=True)
    p_rp.add_argument("--checkpoint-id", required=True)
    p_rp.add_argument("--patches", default="", help="Comma-separated patch files to bundle")
    p_rp.set_defaults(func=cmd_relay_pack)

    p_ri = sub.add_parser("relay-ingest", help="Validate returned inbox files and resume after relay")
    p_ri.add_argument("--run-dir", required=True)
    p_ri.add_argument("--checkpoint-id", required=True)
    p_ri.add_argument("--inbox-dir", default=None, help="Optional override path for returned files")
    p_ri.add_argument("--summary", default="", help="Optional summary override for evidence ledger")
    p_ri.set_defaults(func=cmd_relay_ingest)

    p_replan = sub.add_parser("replan", help="Update domains/assets and incrementally replan downstream DAG")
    p_replan.add_argument("--run-dir", required=True)
    p_replan.add_argument("--add-domains", default="", help="Comma-separated new domain hints")
    p_replan.add_argument("--set-asset", action="append", default=[], help="Asset update `<asset>=<state[:qual]>`")
    p_replan.add_argument("--reason", default="")
    p_replan.add_argument("--capabilities", default=None)
    p_replan.set_defaults(func=cmd_replan)

    p_sw = sub.add_parser("switch-mode", help="Switch interaction mode mid-session")
    p_sw.add_argument("--run-dir", required=True)
    p_sw.add_argument("--mode", required=True, choices=INTERACTION_MODES)
    p_sw.set_defaults(func=cmd_switch_mode)

    p_html = sub.add_parser("render-html", help="Export standalone interactive HTML DAG visualizer")
    p_html.add_argument("--run-dir", required=True)
    p_html.add_argument("--out", default=None)
    p_html.set_defaults(func=cmd_render_html)

    p_qs = sub.add_parser("query-skills", help="Query three-state filtered KPBot skills for current manifest")
    p_qs.add_argument("--run-dir", required=True)
    p_qs.add_argument("--phase", default=None, choices=("probe", "diagnose", "plan", "act", "verify"))
    p_qs.add_argument("--limit", type=int, default=15)
    p_qs.add_argument("--manifest", default=None, help="Optional kpbot-manifest.json to annotate installed skills")
    p_qs.add_argument("--capabilities", default=None)
    p_qs.set_defaults(func=cmd_query_skills)

    p_ao = sub.add_parser("analyze-offline", help="Parse offline flamegraphs/folded stacks/Top-Down CSVs (S1)")
    p_ao.add_argument("--run-dir", required=True)
    p_ao.add_argument("--files", default="", help="Comma-separated offline files (defaults to manifest telemetry paths)")
    p_ao.add_argument("--top-k", type=int, default=10)
    p_ao.add_argument("--update-manifest", action="store_true", help="Merge detected domain triggers into manifest")
    p_ao.set_defaults(func=cmd_analyze_offline)

    p_del = sub.add_parser("deliver", help="Compile confidence-tagged DELIVERY_REPORT.md from session ledger")
    p_del.add_argument("--run-dir", required=True)
    p_del.add_argument("--out", default=None)
    p_del.set_defaults(func=cmd_deliver)

    p_exp = sub.add_parser("export-template", help="Export proven dynamic DAG as a reusable scenario template JSON")
    p_exp.add_argument("--run-dir", required=True)
    p_exp.add_argument("--name", default=None)
    p_exp.add_argument("--out", default=None)
    p_exp.set_defaults(func=cmd_export_template)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    result = args.func(args)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
