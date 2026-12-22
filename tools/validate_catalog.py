#!/usr/bin/env python3
"""Validate catalog/*.json against the skill tree and the rules in
docs/governance/skill-manifest-schema.md section 4.

    python3 tools/validate_catalog.py           # report all problems, exit 1 if any
    python3 tools/validate_catalog.py --strict  # also fail on "report-only" rules

Rules marked "report -> block" in the spec (R4, R5, R6, R7, R8) are
warnings by default and errors under --strict, so the catalog can land before
every skill has a skill.yaml while --strict remains the end-state gate.
R9 (regeneration is byte-identical) is enforced by tools/build_catalog.py
--check and by tests/governance/test_catalog.py, not by this validator.
R10-R11 and R14 cover domains split into subdomain plugins (domain.yaml
present) and cross-domain tool plugins (tools.yaml present); R12 enforces
explicit cross-plugin skill declarations across all packages; R13 checks the
acyclic plugin dependency graph; R15 warns when any non-bundle plugin exceeds
the ~4k-token description budget.
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_catalog import (  # noqa: E402  (same tools/ directory)
    PLATFORM_IDS as _BUILD_PLATFORM_IDS,
    as_list,
    domain_registries,
    frontmatter_description,
    tools_registry,
    top_level_yaml,
)

REPO = Path(__file__).resolve().parents[1]
PLUGINS = REPO / "skills"
CATALOG = REPO / "catalog"
PLATFORM_IDS = set(_BUILD_PLATFORM_IDS)
SKILL_ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
# 15 domains (docs/governance/repo-structure.md section 4) plus the two top-level locations that are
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
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    skills_path = CATALOG / "skills.json"
    packages_path = CATALOG / "packages.json"
    if (
        not skills_path.is_file()
        and not packages_path.is_file()
        and os.environ.get("KPBOT_NO_AUTOBUILD_CATALOG") != "1"
        and (REPO / "skills").is_dir()
    ):
        import build_catalog as bc
        return bc.build(repo=REPO)[name]
    raise SystemExit(f"missing {path}; run tools/build_catalog.py")


# Directories a subdomain may not hold: catalog_select treats a DOMAIN.md
# directory as the fallback-resource "package_dir" of its members, so a shared
# resource directory here would be copied into every member at install time.
GROUP_RESOURCE_DIRS = ("references", "scripts", "subskills", "agents")
# Files allowed directly in a split domain's root besides its subdomain directories.
SPLIT_DOMAIN_ROOT_FILES = {"domain.yaml", "DOMAIN.md"}
# How a skill names another skill in its documents: `id`, skill://id, ../id/
REF_PATTERNS = (
    re.compile(r"`([a-z0-9]+(?:-[a-z0-9]+)+)`"),
    re.compile(r"skill://([a-z0-9]+(?:-[a-z0-9]+)*)"),
    re.compile(r"(?<![A-Za-z0-9_.-])\.\./([a-z0-9]+(?:-[a-z0-9]+)+)/"),
)
# Test and evaluation assets are not runtime documents.
REF_SKIP_DIRS = {"evals", "cases", "node_modules", "__pycache__"}


def skill_documents(src):
    """Runtime documents of a skill: SKILL.md, references/**.md, agents/*.md."""
    docs = [src / "SKILL.md"]
    for sub in ("references", "agents"):
        root = src / sub
        if root.is_dir():
            docs.extend(p for p in sorted(root.rglob("*.md")) if not REF_SKIP_DIRS & set(p.parts))
    return [p for p in docs if p.is_file()]


def referenced_skills(src, known):
    found = set()
    for doc in skill_documents(src):
        text = doc.read_text(encoding="utf-8", errors="replace")
        for pattern in REF_PATTERNS:
            found.update(m for m in pattern.findall(text) if m in known)
    return found


def _str_set(values):
    return {v for v in values if isinstance(v, str)} if isinstance(values, list) else set()


def check_split_domains(rep, skills, packages, repo=REPO):
    """R10-R12: domains split into subdomain plugins (skills/domains/<d>/domain.yaml).

    R10 layout: the registry, the directories and the skill.yaml `subdomain`
        field agree; a split domain's root holds only domain.yaml, DOMAIN.md and
        registered subdomain directories; a subdomain directory holds DOMAIN.md
        and .claude-plugin/plugin.json and no shared resource directory.
    R11 package: a subdomain skill ships in its subdomain's plugin, except an
        internal skill with a parent, which ships with its parent's package so
        the workflow that dispatches it always has it.
    R12 references: every skill another plugin owns that a subdomain skill names
        in its runtime documents is declared in requires (installed with it) or
        suggests (runtime hint), so no dependency is implicit.
    """
    by_id = {s.get("id"): s for s in skills if isinstance(s.get("id"), str)}
    registries = {}
    plugin_owner = {}
    repo = Path(repo)
    for domain_dir, data in domain_registries(repo):
        domain = domain_dir.name
        rel_dir = domain_dir.relative_to(repo).as_posix()
        if data.get("domain") != domain:
            rep.error("R10", f"{rel_dir}/domain.yaml: domain is {data.get('domain')!r}, directory is {domain!r}")
        subdomains = data.get("subdomains") or {}
        if not isinstance(subdomains, dict) or not subdomains:
            rep.error("R10", f"{rel_dir}/domain.yaml: subdomains must be a non-empty mapping")
            subdomains = {}
        registries[domain] = subdomains
        for sub, meta in subdomains.items():
            meta = meta or {}
            sub_dir = domain_dir / sub
            where = f"{rel_dir}/{sub}"
            if not SKILL_ID.match(str(sub)):
                rep.error("R10", f"{where}: subdomain id must be kebab-case")
            if not (sub_dir / "DOMAIN.md").is_file():
                rep.error("R10", f"{where}: registered subdomain needs a directory with DOMAIN.md")
            plugin = meta.get("plugin")
            if not plugin:
                rep.error("R10", f"{where}: domain.yaml must name the subdomain's plugin")
            else:
                if plugin in plugin_owner:
                    rep.error("R10", f"{where}: plugin {plugin!r} is already used by {plugin_owner[plugin]}")
                plugin_owner[plugin] = where
                manifest = sub_dir / ".claude-plugin" / "plugin.json"
                try:
                    name = json.loads(manifest.read_text(encoding="utf-8")).get("name")
                except (OSError, ValueError):
                    name = None
                if name != plugin:
                    rep.error("R10", f"{where}: .claude-plugin/plugin.json must exist and be named {plugin!r}")
                elif plugin not in packages:
                    rep.error("R10", f"{where}: plugin {plugin!r} is missing from catalog/packages.json; rerun tools/build_catalog.py")
            for res in GROUP_RESOURCE_DIRS:
                if (sub_dir / res).exists():
                    rep.error("R10", f"{where}: a subdomain directory may not hold a shared {res}/ (it would be copied into every member)")
        bundle = (data.get("bundle") or {}).get("plugin")
        if bundle and bundle in plugin_owner:
            rep.error("R10", f"{rel_dir}/domain.yaml: bundle {bundle!r} reuses a subdomain plugin name")
        for child in sorted(domain_dir.iterdir(), key=lambda p: p.name):
            if child.name.startswith(".") or child.name == "__pycache__":
                continue
            if child.is_dir() and child.name in subdomains:
                continue
            if child.is_file() and child.name in SPLIT_DOMAIN_ROOT_FILES:
                continue
            rep.error("R10", f"{rel_dir}/{child.name}: a split domain's root holds only domain.yaml, DOMAIN.md "
                             "and the subdomain directories registered in domain.yaml")

    known = set(by_id)
    for s in skills:
        sid = s.get("id", "?")
        domain = s.get("domain")
        sub = s.get("subdomain")
        source = s.get("source", "")
        if not isinstance(domain, str):
            continue
        if domain not in registries:
            if sub is not None:
                rep.error("R10", f"{sid}: subdomain {sub!r} declared but skills/domains/{domain}/domain.yaml does not exist")
            continue
        subdomains = registries[domain]
        if sub is None:
            rep.error("R10", f"{sid}: domain {domain} is split into subdomains; skill.yaml must declare subdomain")
            continue
        if not isinstance(sub, str) or sub not in subdomains:
            rep.error("R10", f"{sid}: subdomain {sub!r} is not registered in skills/domains/{domain}/domain.yaml")
            continue
        expected = f"skills/domains/{domain}/{sub}/{sid}/"
        if source != expected:
            rep.error("R10", f"{sid}: subdomain {sub!r} means the skill lives at {expected}, found {source}")
        # R11 package ownership
        plugin = (subdomains[sub] or {}).get("plugin")
        parent = s.get("parent")
        if s.get("visibility") == "internal" and isinstance(parent, str) and parent:
            parent_pkg = (by_id.get(parent) or {}).get("package")
            if parent_pkg and s.get("package") != parent_pkg:
                rep.error("R11", f"{sid}: internal skill ships with its parent {parent} (package {parent_pkg!r}), "
                                 f"found {s.get('package')!r}")
        elif plugin and s.get("package") != plugin:
            rep.error("R11", f"{sid}: subdomain {sub!r} ships as plugin {plugin!r}; skill.yaml says package {s.get('package')!r}")
        # R12 references to other plugins are declared (internal skills shipping in a
        # core parent package honour that core package's plugin.json dependency closure).
        pkg = s.get("package")
        if not isinstance(pkg, str) or not isinstance(source, str):
            continue
        allowed_pkgs = {pkg} if pkg in plugin_owner else _package_dependency_closure(packages, pkg)
        declared = _str_set(s.get("requires")) | _str_set(s.get("suggests")) | ({parent} if isinstance(parent, str) and parent else set())
        for ref in sorted(referenced_skills(repo / source, known) - {sid}):
            ref_pkg = by_id[ref].get("package")
            if (isinstance(ref_pkg, str) and ref_pkg in allowed_pkgs) or ref in declared:
                continue
            rep.error("R12", f"{sid}: names {ref} (plugin {ref_pkg}) but declares it in neither "
                             "requires (installed with it) nor suggests (runtime hint)")


# Files allowed directly in skills/tools/ besides flat skill directories.
TOOLS_ROOT_FILES = {"tools.yaml", "README.md"}


def check_tools_registry(rep, skills, packages, repo=REPO):
    """R14 (+ R12): cross-domain tool plugins registered in skills/tools/tools.yaml.

    skills/tools/ stays flat (each child directory is a skill with SKILL.md),
    while its skills ship in small shared plugins under skills/packages/<plugin>/
    so domain plugins can require individual tool families without pulling core
    monoliths. Skills kept in common or core workflow packages must be listed
    explicitly under `exempt` in tools.yaml.
    """
    repo = Path(repo)
    reg = tools_registry(repo)
    if reg is None:
        return
    tools_dir, data = reg
    rel_dir = tools_dir.relative_to(repo).as_posix()
    if data.get("location") != "tools":
        rep.error("R14", f"{rel_dir}/tools.yaml: location must be 'tools', found {data.get('location')!r}")
    tool_plugins = data.get("plugins") or {}
    if not isinstance(tool_plugins, dict) or not tool_plugins:
        rep.error("R14", f"{rel_dir}/tools.yaml: plugins must be a non-empty mapping")
        tool_plugins = {}
    for plugin, meta in tool_plugins.items():
        if not SKILL_ID.match(str(plugin)):
            rep.error("R14", f"{rel_dir}/tools.yaml: plugin name {plugin!r} must be kebab-case")
        manifest = repo / "skills" / "packages" / str(plugin) / ".claude-plugin" / "plugin.json"
        try:
            name = json.loads(manifest.read_text(encoding="utf-8")).get("name")
        except (OSError, ValueError):
            name = None
        if name != plugin:
            rep.error("R14", f"{rel_dir}/tools.yaml: skills/packages/{plugin}/.claude-plugin/plugin.json must exist and be named {plugin!r}")
        elif plugin not in packages:
            rep.error("R14", f"{rel_dir}/tools.yaml: plugin {plugin!r} is missing from catalog/packages.json; rerun tools/build_catalog.py")
    bundle = (data.get("bundle") or {}).get("plugin")
    if bundle and bundle in tool_plugins:
        rep.error("R14", f"{rel_dir}/tools.yaml: bundle {bundle!r} reuses a tool plugin name")

    for child in sorted(tools_dir.iterdir(), key=lambda p: p.name):
        if child.name.startswith(".") or child.name == "__pycache__":
            continue
        if child.is_dir() and (child / "SKILL.md").is_file():
            continue
        if child.is_file() and child.name in TOOLS_ROOT_FILES:
            continue
        rep.error("R14", f"{rel_dir}/{child.name}: skills/tools/ stays flat and holds only tools.yaml, README.md "
                         "and skill directories containing SKILL.md")

    exempt_cfg = data.get("exempt") or {}
    exempt_owner = {}
    for pkg_name, sids in exempt_cfg.items():
        for sid in sids or []:
            if sid in exempt_owner:
                rep.error("R14", f"{rel_dir}/tools.yaml: {sid} is listed under multiple exempt packages")
            exempt_owner[sid] = pkg_name

    by_id = {s.get("id"): s for s in skills if isinstance(s.get("id"), str)}
    known = set(by_id)
    seen_under_tools = set()
    for s in skills:
        sid = s.get("id", "?")
        source = s.get("source", "")
        pkg = s.get("package")
        if not isinstance(source, str):
            continue
        if source.startswith("skills/tools/"):
            if isinstance(sid, str):
                seen_under_tools.add(sid)
            if s.get("domain") != "tools":
                rep.error("R14", f"{sid}: skill under skills/tools/ must declare domain: tools, found {s.get('domain')!r}")
            if s.get("subdomain") is not None:
                rep.error("R14", f"{sid}: skills/tools/ is flat and does not use subdomain (found {s.get('subdomain')!r})")
            parent = s.get("parent")
            if s.get("visibility") == "internal" and isinstance(parent, str) and parent:
                parent_pkg = (by_id.get(parent) or {}).get("package")
                if parent_pkg and pkg != parent_pkg:
                    rep.error("R14", f"{sid}: internal tool skill ships with its parent {parent} (package {parent_pkg!r}), found {pkg!r}")
            if isinstance(sid, str) and sid in exempt_owner:
                if pkg != exempt_owner[sid]:
                    rep.error("R14", f"{sid}: tools.yaml exempts it under package {exempt_owner[sid]!r}, skill.yaml says {pkg!r}")
            elif not isinstance(pkg, str) or pkg not in tool_plugins:
                rep.error("R14", f"{sid}: package {pkg!r} is neither a registered plugin in tools.yaml nor listed in tools.yaml exempt")
        if isinstance(pkg, str) and pkg in tool_plugins:
            parent = s.get("parent")
            declared = _str_set(s.get("requires")) | _str_set(s.get("suggests")) | ({parent} if isinstance(parent, str) and parent else set())
            for ref in sorted(referenced_skills(repo / source, known) - {sid}):
                if by_id[ref].get("package") == pkg or ref in declared:
                    continue
                rep.error("R12", f"{sid}: names {ref} (plugin {by_id[ref].get('package')}) but declares it in neither "
                                 "requires (installed with it) nor suggests (runtime hint)")

    for sid in sorted(set(exempt_owner) - seen_under_tools):
        rep.error("R14", f"{rel_dir}/tools.yaml: exempt skill {sid!r} does not live under skills/tools/")


def _package_dependency_closure(packages, start_pkg):
    closure = set()
    stack = [start_pkg] if start_pkg else []
    while stack:
        cur = stack.pop()
        if cur in closure:
            continue
        closure.add(cur)
        for dep in ((packages or {}).get(cur) or {}).get("dependencies") or []:
            if dep not in closure:
                stack.append(dep)
    return closure


def check_cross_plugin_references(rep, skills, packages, repo=REPO):
    """R12 for core, exempt-tool, unsplit-domain and standalone public skills.

    Split-domain skills and tools.yaml tool-plugin skills are checked directly
    in check_split_domains and check_tools_registry. This function closes the
    remaining packages (code-optimizer, app-tuner, common, public/*), honouring
    package-level `dependencies` in plugin.json for default companion plugins
    (e.g. kpbot-simd-loop-vec or kpbot-tools-profiling) while requiring explicit
    `requires` or `suggests` for any referenced skill outside that closure.
    """
    repo = Path(repo)
    by_id = {s.get("id"): s for s in skills if isinstance(s.get("id"), str)}
    known = set(by_id)

    split_domains = {domain_dir.name for domain_dir, _data in domain_registries(repo)}
    tool_plugins = set()
    reg = tools_registry(repo)
    if reg is not None:
        _tools_dir, data = reg
        tool_plugins.update((data.get("plugins") or {}).keys())

    closures = {name: _package_dependency_closure(packages, name) for name in (packages or {})}

    for s in skills:
        sid = s.get("id", "?")
        domain = s.get("domain")
        pkg = s.get("package")
        source = s.get("source", "")
        if (isinstance(domain, str) and domain in split_domains) or (isinstance(pkg, str) and pkg in tool_plugins):
            continue
        if not isinstance(pkg, str) or not isinstance(source, str):
            continue
        parent = s.get("parent")
        declared = _str_set(s.get("requires")) | _str_set(s.get("suggests")) | ({parent} if isinstance(parent, str) and parent else set())
        allowed_pkgs = closures.get(pkg, {pkg})
        for ref in sorted(referenced_skills(repo / source, known) - {sid}):
            ref_pkg = (by_id.get(ref) or {}).get("package")
            if (isinstance(ref_pkg, str) and ref_pkg in allowed_pkgs) or ref in declared:
                continue
            rep.error("R12", f"{sid}: names {ref} (plugin {ref_pkg}) but declares it in neither "
                             "requires (installed with it) nor suggests (runtime hint)")


# Advisory description budget for split-domain and shared-tool plugins:
# ~4,000 tokens (~6,000 frontmatter description chars at ~1.5 chars/token).
PLUGIN_BUDGET_CHARS = 6000


def frontmatter_description_chars(skill_md):
    """Whitespace-collapsed character length of SKILL.md frontmatter description."""
    return len(frontmatter_description(skill_md))


def check_plugin_token_budgets(rep, skills, repo=REPO, packages=None):
    """R15 (advisory warning): all non-bundle plugins stay within ~4k tokens.

    Warns (never blocks, even under --strict) when any non-bundle plugin's
    public descriptions exceed PLUGIN_BUDGET_CHARS (~4k tokens) or when a
    split-domain subdomain holds <= 1 skill, unless `size_exception` is set in
    centralized domain.yaml / tools.yaml registries (core and standalone
    packages cannot self-exempt in plugin.json; oversized core packages must
    extract subdomain plugins instead).
    """
    repo = Path(repo)
    if packages is None:
        pkg_file = repo / "catalog" / "packages.json"
        if pkg_file.is_file():
            packages = json.loads(pkg_file.read_text(encoding="utf-8")).get("packages", {})
        else:
            try:
                import catalog_select
                _, packages = catalog_select.read_catalog(repo)
            except Exception:
                packages = {}

    public_chars_by_pkg = {}
    subdomain_counts = {}
    for s in skills:
        pkg = s.get("package")
        source = s.get("source", "")
        if isinstance(pkg, str) and isinstance(source, str) and s.get("visibility") != "internal":
            skill_md = repo / source / "SKILL.md"
            public_chars_by_pkg[pkg] = public_chars_by_pkg.get(pkg, 0) + frontmatter_description_chars(skill_md)
        domain = s.get("domain")
        sub = s.get("subdomain")
        if isinstance(domain, str) and isinstance(sub, str) and sub:
            key = (domain, sub)
            subdomain_counts[key] = subdomain_counts.get(key, 0) + 1

    checked_plugins = set()
    for domain_dir, data in domain_registries(repo):
        domain = domain_dir.name
        reg_rel = (domain_dir / "domain.yaml").relative_to(repo).as_posix()
        for sub, meta in (data.get("subdomains") or {}).items():
            meta = meta or {}
            plugin = meta.get("plugin")
            if plugin:
                checked_plugins.add(plugin)
            if meta.get("size_exception"):
                continue
            chars = public_chars_by_pkg.get(plugin, 0)
            if chars > PLUGIN_BUDGET_CHARS:
                rep.warn("R15", f"{plugin}: public descriptions total {chars} chars (~{chars * 2 // 3} tokens), "
                                f"exceeding ~4k-token budget; split further or document size_exception in {reg_rel}")
            count = subdomain_counts.get((domain, sub), 0)
            if count <= 1:
                rep.warn("R15", f"{plugin}: subdomain {domain}/{sub} holds {count} skill(s) without size_exception in {reg_rel}")

    reg = tools_registry(repo)
    if reg is not None:
        tools_dir, data = reg
        reg_rel = (tools_dir / "tools.yaml").relative_to(repo).as_posix()
        for plugin, meta in (data.get("plugins") or {}).items():
            checked_plugins.add(plugin)
            meta = meta or {}
            if meta.get("size_exception"):
                continue
            chars = public_chars_by_pkg.get(plugin, 0)
            if chars > PLUGIN_BUDGET_CHARS:
                rep.warn("R15", f"{plugin}: public descriptions total {chars} chars (~{chars * 2 // 3} tokens), "
                                f"exceeding ~4k-token budget; split further or document size_exception in {reg_rel}")

    for pkg_name, pkg in sorted((packages or {}).items()):
        pkg = pkg or {}
        if pkg_name in checked_plugins or pkg.get("kind") == "bundle":
            continue
        chars = public_chars_by_pkg.get(pkg_name, 0)
        if chars > PLUGIN_BUDGET_CHARS:
            rep.warn("R15", f"{pkg_name}: public descriptions total {chars} chars (~{chars * 2 // 3} tokens), "
                            "exceeding ~4k-token budget; extract domain skills into subdomain plugins")


def check_plugin_dependencies(rep, packages):
    """R13: plugin dependencies name defined packages and form no cycle."""
    for name, pkg in packages.items():
        for dep in pkg.get("dependencies") or []:
            if dep not in packages:
                rep.error("R13", f"{name}: depends on undefined plugin {dep!r}")
            elif dep == name:
                rep.error("R13", f"{name}: depends on itself")
    state = {}

    def visit(name, path):
        if state.get(name) == "done":
            return
        if state.get(name) == "active":
            cycle = path[path.index(name):] + [name]
            rep.error("R13", "plugin dependency cycle: " + " -> ".join(cycle))
            return
        state[name] = "active"
        for dep in (packages.get(name) or {}).get("dependencies") or []:
            if dep in packages and dep != name:
                visit(dep, path + [name])
        state[name] = "done"

    for name in sorted(packages):
        visit(name, [])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--strict", action="store_true", help="treat report-only rules as errors")
    args = parser.parse_args(argv)
    rep = Report()
    skills_doc = load("skills")
    packages_doc = load("packages")
    skills = skills_doc.get("skills", [])
    packages = packages_doc.get("packages", {})

    # R1 unique ids
    seen = {}
    for s in skills:
        sid = s.get("id")
        if not isinstance(sid, str):
            continue
        if sid in seen:
            rep.error("R1", f"duplicate skill id {sid}: {seen[sid]} and {s.get('source')}")
        seen[sid] = s.get("source")

    for s in skills:
        sid = s.get("id", "?")
        source = s.get("source", "")
        # R2 id shape and R3 frontmatter
        if not isinstance(sid, str) or not SKILL_ID.match(sid):
            rep.error("R2", f"{sid}: id must be kebab-case")
        if not isinstance(source, str):
            rep.error("R6", f"{sid}: source must be a path string: {source!r}")
            continue
        src = REPO / source
        skill_md = src / "SKILL.md"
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
            pkg_name = s.get("package")
            pkg_source = (packages.get(pkg_name) or {}).get("source", "").strip("/") if isinstance(pkg_name, str) else ""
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
            for field in ("id", "type", "domain", "subdomain", "layer", "visibility", "parent"):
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
            if sorted(s.get("requires") or []) != sorted(as_list(manifest.get("requires"))):
                (rep.error if args.strict else rep.warn)("R6", f"{sid}: catalog requires differs from skill.yaml")
            if sorted(s.get("suggests") or []) != sorted(as_list(manifest.get("suggests"))):
                (rep.error if args.strict else rep.warn)("R6", f"{sid}: catalog suggests differs from skill.yaml")
            manifest_id = manifest.get("id")
            if not isinstance(manifest_id, str) or not manifest_id:
                (rep.error if args.strict else rep.warn)("R5", f"{sid}: id missing in skill.yaml")
            elif manifest_id != src.name:
                (rep.error if args.strict else rep.warn)(
                    "R5", f"{sid}: skill.yaml id={manifest_id!r} does not match directory {src.name!r}"
                )
            if not isinstance(s.get("type"), str) or s.get("type") not in TYPES:
                (rep.error if args.strict else rep.warn)("R5", f"{sid}: type missing or invalid")
            if not isinstance(s.get("domain"), str) or s.get("domain") not in DOMAINS:
                (rep.error if args.strict else rep.warn)("R5", f"{sid}: domain missing or invalid: {s.get('domain')}")
            if not isinstance(s.get("layer"), str) or s.get("layer") not in LAYERS:
                (rep.error if args.strict else rep.warn)("R5", f"{sid}: layer missing or invalid")
            if not isinstance(s.get("visibility"), str) or s.get("visibility") not in VISIBILITIES:
                (rep.error if args.strict else rep.warn)("R5", f"{sid}: visibility missing or invalid")
            ep = manifest.get("entrypoint")
            if isinstance(ep, str) and ep and not (src / ep).exists():
                (rep.error if args.strict else rep.warn)("R6", f"{sid}: skill.yaml entrypoint missing: {ep}")
            res = manifest.get("resources")
            if isinstance(res, list):
                for item in res:
                    if isinstance(item, str) and item and not (src / item).exists():
                        (rep.error if args.strict else rep.warn)("R6", f"{sid}: skill.yaml resource missing: {item}")
        if not isinstance(s.get("package"), str) or s.get("package") not in packages:
            rep.error("R5", f"{sid}: package {s.get('package')!r} is not defined in packages.json")
        skill_platforms = s.get("platforms")
        if (
            not isinstance(skill_platforms, list)
            or not skill_platforms
            or any(not isinstance(p, str) or p not in PLATFORM_IDS for p in skill_platforms)
        ):
            rep.error("R5", f"{sid}: invalid platforms {skill_platforms}")
        if s.get("visibility") == "internal" and not s.get("parent"):
            (rep.error if args.strict else rep.warn)("R5", f"{sid}: visibility is internal but parent is missing")
        # R8 references
        reqs = s.get("requires") or []
        req_strs = _str_set(reqs)
        for req in (reqs if isinstance(reqs, list) else []):
            if not isinstance(req, str) or req not in seen:
                (rep.error if args.strict else rep.warn)("R8", f"{sid}: requires unknown skill {req}")
        sugs = s.get("suggests") or []
        for sug in (sugs if isinstance(sugs, list) else []):
            if not isinstance(sug, str) or sug not in seen:
                (rep.error if args.strict else rep.warn)("R8", f"{sid}: suggests unknown skill {sug}")
            elif sug in req_strs:
                (rep.error if args.strict else rep.warn)("R8", f"{sid}: {sug} is listed in both requires and suggests")
        parent = s.get("parent")
        if parent is not None and (not isinstance(parent, str) or parent not in seen):
            (rep.error if args.strict else rep.warn)("R8", f"{sid}: parent {parent} is not a skill")

    # R7 overlays: an opencode overlay is always a tool-name rewrite of a main source that
    # should have been converged. A dsh overlay is exempt: the one that remains
    # (adapters/dsh/overlays/kpbot-code-optimizer) is the DSH native protocol, not a rewrite
    # (docs/platforms/platform-adapters.md section 2.4).
    for overlay in PLUGINS.rglob("SKILL.md"):
        parts = overlay.relative_to(PLUGINS).parts
        if "opencode" in parts:
            (rep.error if args.strict else rep.warn)("R7", f"overlay still present: {overlay.relative_to(REPO).as_posix()}")

    # packages: declared platforms are valid; exclude lists reference valid platforms and real skills
    for pname, p in packages.items():
        pkg_platforms = p.get("platforms")
        if (
            not isinstance(pkg_platforms, list)
            or not pkg_platforms
            or any(not isinstance(pid, str) or pid not in PLATFORM_IDS for pid in pkg_platforms)
        ):
            rep.error("P1", f"{pname}: invalid package platforms {pkg_platforms!r}")
        for pid, excl in (p.get("skills", {}).get("exclude") or {}).items():
            if pid not in PLATFORM_IDS:
                rep.error("P1", f"{pname}: exclude for unknown platform {pid}")
            for name in excl:
                if name not in seen and not any(PLUGINS.rglob(name + "/SKILL.md")):
                    rep.error("P2", f"{pname}: {pid}.exclude names unknown skill {name!r}")

    check_split_domains(rep, skills, packages)
    check_tools_registry(rep, skills, packages)
    check_cross_plugin_references(rep, skills, packages)
    check_plugin_dependencies(rep, packages)
    check_plugin_token_budgets(rep, skills, packages=packages)

    for line in rep.errors:
        print("ERROR " + line)
    for line in rep.warnings:
        print("WARN  " + line)
    print(f"{len(rep.errors)} error(s), {len(rep.warnings)} warning(s)")
    return 1 if rep.errors else 0


if __name__ == "__main__":
    sys.exit(main())
