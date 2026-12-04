#!/usr/bin/env python3
"""Validate catalog/*.json against the skill tree and the rules in
docs/skill-manifest-schema.md section 4.

    python3 tools/validate_catalog.py           # report all problems, exit 1 if any
    python3 tools/validate_catalog.py --strict  # also fail on "report-only" rules

Rules marked "report -> block" in the spec are warnings unless --strict is
given, so the catalog can land before every skill has a skill.yaml.
"""

import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PLUGINS = REPO / "Plugins"
CATALOG = REPO / "catalog"
PLATFORM_IDS = {"claude", "opencode", "codex", "dsh", "trae", "workbuddy"}
SKILL_ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
DOMAINS = {
    "profiling-observability", "os-system-tuning", "arm-isa-microarch", "simd-codegen",
    "compiler-toolchain", "ai-runtime", "database-storage", "bigdata-stream",
    "vectordb-ann", "agent-memory", "agentic-infra", "benchmark-methodology",
    "compression-codec", "concurrency-runtime", "microservice", "knowledge-meta",
}
TYPES = {"tool", "workflow", "knowledge", "method"}
LAYERS = {"tune", "optimize", "both"}
VISIBILITIES = {"public", "internal"}


class Report:
    def __init__(self):
        self.errors = []
        self.warnings = []

    def error(self, rule, msg):
        self.errors.append(f"[{rule}] {msg}")

    def warn(self, rule, msg):
        self.warnings.append(f"[{rule}] {msg}")


def load(name):
    path = CATALOG / (name + ".json")
    if not path.is_file():
        raise SystemExit(f"missing {path}; run tools/build_catalog.py")
    return json.loads(path.read_text(encoding="utf-8"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--strict", action="store_true", help="treat report-only rules as errors")
    args = parser.parse_args(argv)
    rep = Report()
    skills_doc = load("skills")
    packages_doc = load("packages")
    skills = skills_doc.get("skills", [])
    packages = packages_doc.get("packages", {})
    ids = [s.get("id") for s in skills]

    # R1 unique ids
    seen = {}
    for s in skills:
        sid = s.get("id")
        if sid in seen:
            rep.error("R1", f"duplicate skill id {sid}: {seen[sid]} and {s.get('source')}")
        seen[sid] = s.get("source")

    for s in skills:
        sid = s.get("id", "?")
        src = REPO / s.get("source", "")
        skill_md = src / "SKILL.md"
        # R2 id shape and R3 frontmatter
        if not SKILL_ID.match(sid):
            rep.error("R2", f"{sid}: id must be kebab-case")
        if not skill_md.is_file():
            rep.error("R6", f"{sid}: source has no SKILL.md: {s.get('source')}")
            continue
        text = skill_md.read_text(encoding="utf-8", errors="replace")
        if not text.startswith("---"):
            rep.error("R3", f"{sid}: missing frontmatter")
        else:
            end = text.find("\n---", 3)
            head = text[3:end] if end != -1 else ""
            name = re.search(r"^name:\s*(\S.*?)\s*$", head, re.M)
            desc = re.search(r"^description:\s*(\S)", head, re.M)
            if not name or not desc:
                rep.error("R3", f"{sid}: frontmatter needs name and description")
            elif name.group(1).strip("\"'") != sid:
                rep.error("R2", f"{sid}: frontmatter name is {name.group(1)!r}, directory is {sid!r}")
        # R4 no nested SKILL.md inside a skill
        for nested in src.rglob("SKILL.md"):
            if nested != skill_md and "node_modules" not in nested.parts:
                rep.warn("R4", f"{sid}: contains a nested skill document {nested.relative_to(REPO).as_posix()}")
        # R5 skill.yaml governance fields
        manifest_path = src / "skill.yaml"
        if not manifest_path.is_file():
            (rep.error if args.strict else rep.warn)("R5", f"{sid}: no skill.yaml")
        else:
            if s.get("type") not in TYPES:
                (rep.error if args.strict else rep.warn)("R5", f"{sid}: type missing or invalid")
            if s.get("domain") not in DOMAINS:
                (rep.error if args.strict else rep.warn)("R5", f"{sid}: domain missing or invalid: {s.get('domain')}")
            if s.get("layer") not in LAYERS:
                (rep.error if args.strict else rep.warn)("R5", f"{sid}: layer missing or invalid")
            if s.get("visibility") not in VISIBILITIES:
                (rep.error if args.strict else rep.warn)("R5", f"{sid}: visibility missing or invalid")
        if s.get("package") not in packages:
            rep.error("R5", f"{sid}: package {s.get('package')!r} is not defined in packages.json")
        bad_platforms = [p for p in s.get("platforms", []) if p not in PLATFORM_IDS]
        if bad_platforms or not s.get("platforms"):
            rep.error("R5", f"{sid}: invalid platforms {s.get('platforms')}")
        # R8 references
        for req in s.get("requires", []) or []:
            if req not in seen:
                (rep.error if args.strict else rep.warn)("R8", f"{sid}: requires unknown skill {req}")
        if s.get("parent") and s["parent"] not in seen:
            (rep.error if args.strict else rep.warn)("R8", f"{sid}: parent {s['parent']} is not a skill")

    # R7 overlays
    for overlay in PLUGINS.rglob("SKILL.md"):
        parts = overlay.relative_to(PLUGINS).parts
        if "opencode" in parts or "dsh" in parts:
            rep.warn("R7", f"overlay still present: {overlay.relative_to(REPO).as_posix()}")

    # packages: every skill package exists; exclude lists reference real skills or directories
    for pname, p in packages.items():
        for pid, excl in (p.get("skills", {}).get("exclude") or {}).items():
            if pid not in PLATFORM_IDS:
                rep.error("P1", f"{pname}: exclude for unknown platform {pid}")
            for name in excl:
                if name not in seen and not any(PLUGINS.rglob(name + "/SKILL.md")):
                    rep.error("P2", f"{pname}: {pid}.exclude names unknown skill {name!r}")

    for line in rep.errors:
        print("ERROR " + line)
    for line in rep.warnings:
        print("WARN  " + line)
    print(f"{len(rep.errors)} error(s), {len(rep.warnings)} warning(s)")
    return 1 if rep.errors else 0


if __name__ == "__main__":
    sys.exit(main())
