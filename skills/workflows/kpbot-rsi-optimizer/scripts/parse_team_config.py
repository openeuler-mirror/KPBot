#!/usr/bin/env python3
"""Parse a Supervisor TEAM_CONFIG into per-role prompt files, structured handoff contracts, and a phase DAG.

Adapted and extended from the EAT TEAM_CONFIG structural parser (Apache-2.0, see references/provenance.md)
with Kunpeng RSI extensions for P1-1 & P0-3:
  - Handles free-form markdown inside role prompts (which may themselves contain "## Workflow" / "Phase 1:").
  - Extracts optional RSI role fields:
      **Produces:** comma-separated artifact names/paths
      **Consumes:** comma-separated `<producer_role>:<artifact>` or `<artifact>` dependencies
      **Target Lock:** `none` | `shared_read` | `exclusive`
      **Recommended Skills:** comma-separated `<skill-id>` or `<skill-id>@<source_ref>`
  - Validates phase dependency ordering (downstream consumers cannot run in the same or earlier phase
    than their producer) and exclusive target lock contention within a parallel phase (auto-serializing
    conflicting exclusive roles with an explicit warning so shared targets are never concurrently mutated).
  - Writes `<iter_dir>/<role>_prompt.txt`, `<role>_timeout`, `<role>_model`, and `<iter_dir>/team_plan.json`.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROLE_FIELDS = (
    "Working Directory",
    "Timeout",
    "Isolation",
    "Model",
    "Produces",
    "Consumes",
    "Target Lock",
    "Recommended Skills",
)
FIELD_PATTERN = re.compile(r"^\s*\*\*(" + "|".join(re.escape(f) for f in ROLE_FIELDS) + r"):\*\*\s*(.*)$", re.I)


def clean_name(raw: str) -> str:
    name = re.sub(r"[`*]", "", raw).strip()
    name = re.split(r"\s+[\(\[—–-]\s*|\s*[\(\[]", name)[0].strip()
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", name) or "agent"


def split_csv_items(raw: str) -> list[str]:
    if not raw:
        return []
    out: list[str] = []
    for item in re.split(r"[,;]", raw):
        v = item.strip().strip("`")
        if v and v.lower() not in ("none", "n/a", "-"):
            out.append(v)
    return out


def parse_team_config_text(
    raw_text: str,
    task: str,
    max_team: int = 3,
) -> dict[str, Any]:
    warnings: list[str] = []
    text = raw_text
    if "---BEGIN TEAM_CONFIG---" in text and "---END TEAM_CONFIG---" in text:
        m_block = re.search(r"---BEGIN TEAM_CONFIG---(.*?)---END TEAM_CONFIG---", text, re.S)
        if m_block:
            text = m_block.group(1)
    text = text.replace("---BEGIN TEAM_CONFIG---", "").replace("---END TEAM_CONFIG---", "")
    lines = text.splitlines()

    role_starts = [i for i, line in enumerate(lines) if re.match(r"^###\s*Role:\s*\S", line)]
    fallback_prompt = (
        f"You are working on the {task} task. Read .kpbot/rsi/task.md (or eat/task.md) and follow all hard rules, "
        f"then improve the verified official evaluation score."
    )

    tail_start = len(lines)
    if role_starts:
        after_roles = range(role_starts[-1] + 1, len(lines))
        wf_heads = [i for i in after_roles if re.match(r"^##\s*Workflow\s*$", lines[i], re.I)]
        sc_heads = [i for i in after_roles if re.match(r"^##\s*Success Criteria\s*$", lines[i], re.I)]
        if wf_heads:
            tail_start = wf_heads[-1]
        elif sc_heads:
            tail_start = sc_heads[-1]

    roles: list[dict[str, Any]] = []
    seen_names: set[str] = set()

    for k, s in enumerate(role_starts):
        e = role_starts[k + 1] if k + 1 < len(role_starts) else tail_start
        name = clean_name(re.sub(r"^###\s*Role:\s*", "", lines[s]))
        if name in seen_names:
            name = f"{name}_{k + 1}"
        seen_names.add(name)

        body = lines[s + 1 : e]
        p0 = next((j for j, line in enumerate(body) if line.strip().startswith("**Prompt:**")), None)
        field_indices = [j for j, line in enumerate(body) if FIELD_PATTERN.match(line)]

        timeout: int | None = None
        model: str | None = None
        workdir: str | None = None
        produces: list[str] = []
        consumes: list[str] = []
        target_lock = "none"
        recommended_skills: list[str] = []

        for j in field_indices:
            fm = FIELD_PATTERN.match(body[j])
            if not fm:
                continue
            fkey, fval = fm.group(1).lower(), fm.group(2).strip()
            if fkey == "timeout":
                tm = re.match(r"(\d+)", fval)
                if tm:
                    timeout = int(tm.group(1))
            elif fkey == "model":
                mm = re.match(r"`?([A-Za-z0-9._:/-]+)", fval)
                if mm:
                    model = mm.group(1)
            elif fkey == "working directory":
                workdir = fval.strip("`")
            elif fkey == "produces":
                produces.extend(split_csv_items(fval))
            elif fkey == "consumes":
                consumes.extend(split_csv_items(fval))
            elif fkey == "target lock":
                tl = fval.strip("`").lower()
                if tl in ("none", "shared_read", "exclusive"):
                    target_lock = tl
            elif fkey == "recommended skills":
                recommended_skills.extend(split_csv_items(fval))

        if p0 is None:
            prompt = ""
        else:
            first = body[p0].split("**Prompt:**", 1)[1]
            after = [j for j in field_indices if j > p0]
            cut = len(body)
            for j in sorted(after, reverse=True):
                if all(
                    not line.strip() or FIELD_PATTERN.match(line) or line.strip() == "---"
                    for line in body[j:cut]
                ):
                    cut = j
            prompt = "\n".join([first] + body[p0 + 1 : cut]).strip()

        # Also harvest skill://<id> mentions inside prompt if Recommended Skills field wasn't explicitly set
        if not recommended_skills and prompt:
            for sm in re.finditer(r"skill://([a-z0-9]+(?:-[a-z0-9]+)*)", prompt):
                sid = sm.group(1)
                if sid not in recommended_skills:
                    recommended_skills.append(sid)

        roles.append(
            {
                "name": name,
                "prompt": prompt or fallback_prompt,
                "timeout_minutes": timeout,
                "model": model,
                "working_directory": workdir,
                "produces": produces,
                "consumes": consumes,
                "target_lock": target_lock,
                "recommended_skills": recommended_skills,
            }
        )

    if not roles:
        warnings.append("no '### Role:' headings found; falling back to single 'optimizer' role")
        roles = [
            {
                "name": "optimizer",
                "prompt": fallback_prompt,
                "timeout_minutes": None,
                "model": None,
                "working_directory": None,
                "produces": [],
                "consumes": [],
                "target_lock": "none",
                "recommended_skills": [],
            }
        ]

    if len(roles) > max_team:
        warnings.append(f"{len(roles)} roles exceed max_team_size={max_team}; truncating to first {max_team}")
        roles = roles[:max_team]

    role_by_name = {r["name"]: r for r in roles}
    lookup = {n.lower(): n for n in role_by_name}

    wf_tail = "\n".join(lines[tail_start:])
    m_wf = re.search(r"^##\s*Workflow\s*$(.*?)(?=^##\s|\Z)", wf_tail, re.S | re.M | re.I)
    m_sc = re.search(r"^##\s*Success Criteria\s*$(.*?)(?=^##\s|\Z)", wf_tail, re.S | re.M | re.I)
    success_criteria = m_sc.group(1).strip() if m_sc else ""

    raw_phases: list[list[str]] = []
    if m_wf:
        for pl in re.findall(r"^\s*[-*]\s*Phase\s*\d+\s*:\s*(.+)$", m_wf.group(1), re.M | re.I):
            ph: list[str] = []
            for r in re.split(r"[,;&]|\band\b", pl):
                key = clean_name(r).lower()
                if key in lookup and lookup[key] not in ph:
                    ph.append(lookup[key])
                elif key:
                    warnings.append(f"workflow phase references unknown role '{r.strip()}'")
            if ph:
                raw_phases.append(ph)

    scheduled = {n for ph in raw_phases for n in ph}
    missing = [r["name"] for r in roles if r["name"] not in scheduled]
    if not raw_phases:
        raw_phases = [[r["name"] for r in roles]]
    elif missing:
        warnings.append(f"roles not listed in any phase appended as final phase: {missing}")
        raw_phases.append(missing)

    # Split any phase where >1 parallel role declares Target Lock: exclusive
    phases: list[list[str]] = []
    for ph in raw_phases:
        exclusives = [n for n in ph if role_by_name[n]["target_lock"] == "exclusive"]
        if len(exclusives) <= 1:
            phases.append(ph)
        else:
            warnings.append(
                f"parallel phase {ph} contains multiple exclusive target-lock roles {exclusives}; auto-serializing exclusive roles"
            )
            non_excl = [n for n in ph if role_by_name[n]["target_lock"] != "exclusive"]
            first_group = non_excl + [exclusives[0]]
            phases.append(first_group)
            for extra_excl in exclusives[1:]:
                phases.append([extra_excl])

    # Validate producer -> consumer phase ordering
    artifact_producers: dict[str, str] = {}
    for r in roles:
        for art in r["produces"]:
            artifact_producers[art] = r["name"]
    role_phase_idx: dict[str, int] = {}
    for idx, ph in enumerate(phases):
        for n in ph:
            role_phase_idx.setdefault(n, idx)

    dependency_errors: list[str] = []
    for r in roles:
        c_name = r["name"]
        c_phase = role_phase_idx.get(c_name, 0)
        for dep in r["consumes"]:
            producer_role: str | None = None
            if ":" in dep:
                maybe_role, art = dep.split(":", 1)
                if clean_name(maybe_role).lower() in lookup:
                    producer_role = lookup[clean_name(maybe_role).lower()]
                elif art in artifact_producers:
                    producer_role = artifact_producers[art]
            elif dep in artifact_producers:
                producer_role = artifact_producers[dep]
            elif clean_name(dep).lower() in lookup:
                producer_role = lookup[clean_name(dep).lower()]

            if producer_role and producer_role in role_phase_idx:
                p_phase = role_phase_idx[producer_role]
                if p_phase >= c_phase:
                    msg = (
                        f"dependency hazard: role '{c_name}' (Phase {c_phase + 1}) consumes '{dep}' "
                        f"from '{producer_role}' (Phase {p_phase + 1})"
                    )
                    dependency_errors.append(msg)
                    warnings.append(msg)

    return {
        "task": task,
        "roles": roles,
        "phases": phases,
        "success_criteria": success_criteria,
        "warnings": warnings,
        "dependency_errors": dependency_errors,
    }


def materialize_plan(plan: dict[str, Any], iter_dir: Path) -> None:
    iter_dir.mkdir(parents=True, exist_ok=True)
    for r in plan["roles"]:
        name = r["name"]
        (iter_dir / f"{name}_prompt.txt").write_text(r["prompt"] + "\n", encoding="utf-8")
        if r.get("timeout_minutes"):
            (iter_dir / f"{name}_timeout").write_text(str(r["timeout_minutes"]), encoding="utf-8")
        if r.get("model"):
            (iter_dir / f"{name}_model").write_text(str(r["model"]), encoding="utf-8")
    (iter_dir / "team_plan.json").write_text(
        json.dumps(plan, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("team_config", type=Path, help="Path to TEAM_CONFIG.md")
    parser.add_argument("iter_dir", type=Path, help="Iteration output directory")
    parser.add_argument("task", help="Task identifier")
    parser.add_argument("max_team_size", nargs="?", type=int, default=3, help="Max roles per iteration")
    parser.add_argument("--json", action="store_true", help="Output full team_plan.json to stdout instead of phase CSV lines")
    parser.add_argument("--strict-deps", action="store_true", help="Exit 2 if phase dependency ordering has hazards")
    args = parser.parse_args(argv)

    raw_text = args.team_config.read_text(encoding="utf-8", errors="replace")
    plan = parse_team_config_text(raw_text, args.task, args.max_team_size)
    materialize_plan(plan, args.iter_dir)

    for w in plan["warnings"]:
        print(f"[parse] WARNING: {w}", file=sys.stderr)

    if args.strict_deps and plan["dependency_errors"]:
        return 2

    if args.json:
        sys.stdout.write(json.dumps(plan, ensure_ascii=False, indent=2) + "\n")
    else:
        for ph in plan["phases"]:
            print(",".join(ph))
    return 0


if __name__ == "__main__":
    sys.exit(main())
