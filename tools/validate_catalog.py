#!/usr/bin/env python3
"""Validate catalog/*.json against the skill tree and the rules in
docs/skill-manifest-schema.md section 4.

    python3 tools/validate_catalog.py           # report all problems, exit 1 if any
    python3 tools/validate_catalog.py --strict  # also fail on "report-only" rules

Rules marked "report -> block" in the spec (R4, R5, R6, R7, R8) are
warnings by default and errors under --strict, so the catalog can land before
every skill has a skill.yaml while --strict remains the end-state gate.
R9 (regeneration is byte-identical) is enforced by tools/build_catalog.py
--check and by tests/test_catalog.py, not by this validator.
"""

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_catalog import top_level_yaml  # noqa: E402  (same tools/ directory)

REPO = Path(__file__).resolve().parents[1]
PLUGINS = REPO / "Plugins"
CATALOG = REPO / "catalog"
PLATFORM_IDS = {"claude", "opencode", "codex", "dsh", "trae", "workbuddy"}
SKILL_ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
# 15 domains (docs/repo-structure.md section 4) plus the two top-level locations that are
# not domains: workflows/ (optimisation pipelines and their stages) and tools/ (cross-domain tools).
DOMAINS = {
    "profiling-observability", "os-system-tuning", "simd-codegen",
    "compiler-toolchain", "ai-runtime", "database-storage", "bigdata-stream",
    "vectordb-ann", "agent-memory", "agentic-infra", "benchmark-methodology",
    "compression-codec", "concurrency-runtime", "microservice", "knowledge-meta",
    "workflows", "tools",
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
                (rep.error if args.strict else rep.warn)("R4", f"{sid}: contains a nested skill document {nested.relative_to(REPO).as_posix()}")
        # R5 skill.yaml governance fields
        manifest_path = src / "skill.yaml"
        if not manifest_path.is_file():
            (rep.error if args.strict else rep.warn)("R5", f"{sid}: no skill.yaml")
            # Without a skill.yaml the generator falls back to plugin.json for
            # package/platforms, so the catalog must still carry the enclosing
            # package's values; anything else is a hand edit.
            expected_pkg = s.get("source", "").split("/")[1] if s.get("source") else None
            pkg_source = (packages.get(s.get("package")) or {}).get("source", "").strip("/")
            if pkg_source and not s["source"].startswith(pkg_source + "/"):
                (rep.error if args.strict else rep.warn)(
                    "R6", f"{sid}: package={s.get('package')!r} but source {s['source']} is not under {pkg_source}/")
        else:
            # R6: the catalog entry must agree with skill.yaml field by field,
            # otherwise a hand-edited catalog can hide a missing governance field.
            manifest = top_level_yaml(manifest_path)
            # package and platforms fall back to the enclosing plugin.json when
            # skill.yaml does not declare them (see build_catalog docstring), so
            # "present in catalog but absent from skill.yaml" is expected for
            # those two and is not a drift signal. Their validity is R5's job.
            for field in ("type", "domain", "layer", "visibility", "parent"):
                in_manifest = field in manifest and manifest[field] is not None
                in_catalog = s.get(field) is not None
                if in_manifest != in_catalog:
                    # declared in one place only: a hand-edited catalog can add a
                    # field skill.yaml never set, or drop one it did set
                    (rep.error if args.strict else rep.warn)(
                        "R6", f"{sid}: {field} is {'set in catalog but not declared in skill.yaml' if in_catalog else 'declared in skill.yaml but missing from catalog'}")
                elif in_manifest and s.get(field) != manifest[field]:
                    (rep.error if args.strict else rep.warn)(
                        "R6", f"{sid}: catalog {field}={s.get(field)!r} but skill.yaml says {manifest[field]!r}")
            for field in ("package", "platforms"):
                # derived-with-fallback fields: compare only when skill.yaml declares them
                if manifest.get(field) is not None and s.get(field) != manifest[field]:
                    (rep.error if args.strict else rep.warn)(
                        "R6", f"{sid}: catalog {field}={s.get(field)!r} but skill.yaml says {manifest[field]!r}")
            if isinstance(manifest.get("requires"), list) and sorted(s.get("requires") or []) != sorted(manifest["requires"]):
                (rep.error if args.strict else rep.warn)("R6", f"{sid}: catalog requires differs from skill.yaml")
            if s.get("type") not in TYPES:
                (rep.error if args.strict else rep.warn)("R5", f"{sid}: type missing or invalid")
            if s.get("domain") not in DOMAINS:
                (rep.error if args.strict else rep.warn)("R5", f"{sid}: domain missing or invalid: {s.get('domain')}")
            if s.get("layer") not in LAYERS:
                (rep.error if args.strict else rep.warn)("R5", f"{sid}: layer missing or invalid")
            if s.get("visibility") not in VISIBILITIES:
                (rep.error if args.strict else rep.warn)("R5", f"{sid}: visibility missing or invalid")
            ep = manifest.get("entrypoint")
            if isinstance(ep, str) and ep and not (src / ep).exists():
                (rep.error if args.strict else rep.warn)("R6", f"{sid}: skill.yaml entrypoint missing: {ep}")
            res = manifest.get("resources")
            if isinstance(res, list):
                for item in res:
                    if isinstance(item, str) and item and not (src / item).exists():
                        (rep.error if args.strict else rep.warn)("R6", f"{sid}: skill.yaml resource missing: {item}")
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

    # R7 overlays: an opencode overlay is always a tool-name rewrite of a main source that
    # should have been converged. A dsh overlay is exempt: the one that remains
    # (code-optimizer/dsh/kpbot-code-optimizer) is the DSH native protocol, not a rewrite
    # (docs/overlay-convergence.md section 4).
    for overlay in PLUGINS.rglob("SKILL.md"):
        parts = overlay.relative_to(PLUGINS).parts
        if "opencode" in parts:
            (rep.error if args.strict else rep.warn)("R7", f"overlay still present: {overlay.relative_to(REPO).as_posix()}")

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
