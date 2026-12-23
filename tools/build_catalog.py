#!/usr/bin/env python3
"""Generate catalog/skills.json and catalog/packages.json from the skill tree.

The catalog is the single source of truth for which skills exist, where their
main source lives and which package/platform they belong to (see
docs/governance/skill-manifest-schema.md). It is GENERATED from skills/ and must not be
hand-edited: rerun this script after adding, moving or removing a skill.

    python3 tools/build_catalog.py            # rewrite catalog/*.json
    python3 tools/build_catalog.py --check    # exit 1 if the files are stale

Discovery is the only enumeration of the tree: the installers read
catalog/*.json and never walk skills/ themselves. A directory holding SKILL.md
is a skill; a directory holding DOMAIN.md is a group that is searched
recursively (<= 4 levels); anything else is internal to a skill and is not a
catalog entry (a half-written skill without SKILL.md is therefore not installed;
the installer stops when a listed entry's directory is gone, i.e. when this
generator has not been rerun after a move).
Platform overlay directories named opencode/ or dsh/ (e.g. in fixture trees;
production opencode overlays have been converged and are rejected by R7) are
not catalog entries either.

The same rules also cover the layout of docs/governance/repo-structure.md §1: skills/domains
(holding DOMAIN.md groups), skills/workflows and skills/tools are scanned for
skills. A skill there is not inside a package directory, so no plugin.json is
available to fall back on: its skill.yaml must declare package and platforms, and
the generator stops when either is missing rather than guessing.

Only a DOMAIN.md group is searched, never a legacy group that has member skills
but no DOMAIN.md: such a group is exactly the case that made the
oceanbase-optimize skills uninstallable (!578). A member that should be
installed therefore needs either a DOMAIN.md in its parent or its own entry at
a skills/ or layout root.

A domain split into subdomains (docs/governance/repo-structure.md section 1.2) keeps its
subdomain directories one level below the domain, each with a DOMAIN.md (so the
walk descends into it) and a .claude-plugin/plugin.json (so it is a package of
its own); skills/domains/<domain>/domain.yaml registers them and may define a
skill-less bundle package that depends on all of them. Package "dependencies"
are derived from skill.yaml `requires` across packages, never hand-written.

Per-skill governance fields (type, domain, subdomain, layer, visibility, parent,
requires, suggests, platforms, package) come from the skill's own skill.yaml when
present; otherwise platform and package are derived from the plugin.json of
the enclosing package and the rest are left null. That keeps the catalog
useful before every skill has a skill.yaml, and the validator reports what is
still missing.
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PLUGINS = REPO / "skills"
CATALOG = REPO / "catalog"

PLATFORM_IDS = ("claude", "opencode", "codex", "dsh", "trae", "workbuddy")
SKILL_ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
FRONTMATTER_NAME = re.compile(r"^name:\s*(.+?)\s*$", re.M)
GROUP_MAX_DEPTH = 4
# Skill roots outside the package layout (docs/governance/repo-structure.md §1). domains/ holds
# DOMAIN.md groups searched like the groups under <plugin>/skills/; workflows/ and
# tools/ hold skill directories directly. A skill there has no enclosing plugin.json,
# so its skill.yaml must declare package and platforms itself.
LAYOUT_ROOTS = ("domains", "workflows", "tools")


def is_overlay_dir(path, plugins_root=None):
    base = PLUGINS if plugins_root is None else plugins_root
    parts = path.relative_to(base).parts
    return "opencode" in parts or "dsh" in parts


def skill_id_from_frontmatter(skill_md):
    text = skill_md.read_text(encoding="utf-8", errors="replace")
    match = FRONTMATTER_NAME.match(text) if text.startswith("---") else None
    if not match:
        # name: may not be the first frontmatter line
        end = text.find("\n---", 3)
        if text.startswith("---") and end != -1:
            match = FRONTMATTER_NAME.search(text[3:end])
    if not match:
        return None
    return match.group(1).strip().strip("\"'")


_NESTED = object()  # marks a key whose value is a nested mapping we do not parse


def _scalar(text):
    """Strip quotes; map YAML null spellings to None."""
    value = text.strip().strip("\"'")
    return None if value.lower() in ("null", "~", "") else value


def top_level_yaml(skill_yaml):
    """Return the top-level fields of a small YAML file.

    Handles the three forms the skill manifest uses: ``key: value``,
    ``key: [a, b]`` and block lists::

        requires:
          - kptools-env-collect
          - kptools-env-analyze

    Deeper nested mappings (supervisor.inputs, workflow steps) are skipped;
    the catalog does not need them. Scalars are returned as str, lists as list.
    """
    data = {}
    if not skill_yaml.is_file():
        return data
    current_key = None
    for raw in skill_yaml.read_text(encoding="utf-8").splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        if indent == 0:
            current_key = None
            if ":" not in stripped:
                continue
            key, _, value = stripped.partition(":")
            value = value.strip()
            key = key.strip()
            if not value:
                # Could open a block list, a nested mapping, or be an explicit
                # empty value. Use a sentinel so an explicit null survives the
                # final cleanup while a nested mapping's placeholder is removed.
                data[key] = _NESTED
                current_key = key
                continue
            if value.startswith("[") and value.endswith("]"):
                data[key] = [_scalar(v) for v in value[1:-1].split(",") if v.strip()]
            else:
                data[key] = _scalar(value)
            continue
        # indented line: only a block-list item belongs to a top-level key we track
        if current_key is not None and stripped.startswith("- "):
            if data[current_key] is _NESTED:
                data[current_key] = []
            if isinstance(data[current_key], list):
                data[current_key].append(_scalar(stripped[2:]))
        else:
            # a nested mapping under this key: drop the placeholder
            if current_key is not None and data[current_key] is _NESTED:
                del data[current_key]
                current_key = None
    return {k: v for k, v in data.items() if v is not _NESTED}


def plugin_manifests(plugins_root=None):
    """Package roots: directories holding .claude-plugin/plugin.json (stop there)."""
    root = PLUGINS if plugins_root is None else Path(plugins_root)
    found = []
    if not root.is_dir():
        return found
    for dirpath, dirnames, filenames in os.walk(root):
        if ".claude-plugin" in dirnames and (Path(dirpath) / ".claude-plugin" / "plugin.json").is_file():
            found.append(Path(dirpath))
            dirnames[:] = []  # a manifest marks a package boundary
    return sorted(found)


def read_plugin_json(plugin_root):
    path = plugin_root / ".claude-plugin" / "plugin.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    platforms = data.get("platforms")
    if not isinstance(platforms, list) or not platforms:
        # Never guess: a package without an explicit platform list would otherwise
        # be advertised on platforms whose installers do not exist yet.
        raise SystemExit(f"{path}: plugin.json must declare a non-empty platforms list")
    excludes = {}
    for pid in PLATFORM_IDS:
        cfg = data.get(pid) or {}
        if isinstance(cfg, dict) and cfg.get("exclude"):
            excludes[pid] = list(cfg["exclude"])
    return data.get("name", plugin_root.name), platforms, excludes


def walk_skills(root, depth=1, plugins_root=None):
    """Yield skill directories the way the installers enumerate them."""
    if not root.is_dir():
        return
    for child in sorted(root.iterdir(), key=lambda p: p.name):
        if not child.is_dir() or is_overlay_dir(child, plugins_root=plugins_root):
            continue
        if (child / "SKILL.md").is_file():
            yield child
        elif (child / "DOMAIN.md").is_file() and depth < GROUP_MAX_DEPTH:
            yield from walk_skills(child, depth + 1, plugins_root=plugins_root)


def build(repo=None):
    repo_root = REPO if repo is None else Path(repo)
    plugins_root = PLUGINS if repo is None else (repo_root / "skills")
    skills = []
    packages = {}
    for plugin_root in plugin_manifests(plugins_root=plugins_root):
        pkg_name, platforms, excludes = read_plugin_json(plugin_root)
        skills_root = plugin_root / "skills"
        # A package whose skills have all moved to the new layout no longer has a
        # skills/ directory; the package itself still ships (plugin.json, platforms,
        # excludes) and its skills declare package: <name>, so it stays registered.
        for skill_dir in walk_skills(skills_root, plugins_root=plugins_root):
            skills.append(entry_for(skill_dir, pkg_name, platforms, repo=repo_root))
        packages[pkg_name] = {
            "source": plugin_root.relative_to(repo_root).as_posix() + "/",
            "platforms": platforms,
            "skills": {"include": ["package:" + pkg_name], "exclude": excludes},
        }
        declared = declared_dependencies(plugin_root)
        if declared:
            packages[pkg_name]["dependencies"] = declared
    for name in LAYOUT_ROOTS:
        for skill_dir in walk_skills(plugins_root / name, plugins_root=plugins_root):
            skills.append(entry_for(skill_dir, None, None, repo=repo_root))
    skills.sort(key=lambda e: e["id"])
    for e in skills:
        # keep key order stable
        for k in ("type", "domain", "subdomain", "layer", "visibility", "parent"):
            if e[k] is None:
                del e[k]
        # suggests is new and optional: only skills that declare it carry the key
        if not e.get("suggests"):
            e.pop("suggests", None)
    add_plugin_dependencies(skills, packages)
    add_domain_bundles(packages, repo=repo_root)
    return {
        "skills": {"schema_version": 1, "generated_from": "skills/", "skills": skills},
        "packages": {"schema_version": 1, "packages": dict(sorted(packages.items()))},
    }


def declared_dependencies(plugin_root):
    """Plugin names listed in plugin.json `dependencies` (the Claude Code field).

    Only needed where skill-level `requires` cannot express the link: a package
    whose former members moved to a smaller shared plugin (kpbot-tools-*)
    declares that plugin so its users keep receiving those skills. Only bare
    plugin names are accepted; versions and other marketplaces are not used here.
    """
    path = plugin_root / ".claude-plugin" / "plugin.json"
    deps = json.loads(path.read_text(encoding="utf-8")).get("dependencies") or []
    if not isinstance(deps, list) or not all(isinstance(d, str) and SKILL_ID.match(d) for d in deps):
        raise SystemExit(f"{path}: dependencies must be a list of plugin names")
    return sorted(set(deps))


def add_plugin_dependencies(skills, packages):
    """Derive plugin-level dependencies from skill-level `requires`.

    A plugin depends on every other plugin that owns a skill one of its skills
    requires. The list is generated, never hand-written, so it cannot drift from
    the skill manifests; installers resolve it transitively (catalog_select
    --plugins) and build_claude_plugins.py copies it into marketplace.json.
    `suggests` is deliberately ignored: a soft reference is a runtime hint, not
    an install-time dependency. Dependencies a package declares in its
    plugin.json (declared_dependencies) are kept and merged.
    """
    owner = {s["id"]: s.get("package") for s in skills}
    deps = {}
    for s in skills:
        for req in s.get("requires") or []:
            target = owner.get(req)
            if target and target != s.get("package"):
                deps.setdefault(s.get("package"), set()).add(target)
    for name, pkg in packages.items():
        merged = set(pkg.get("dependencies") or []) | deps.get(name, set())
        if merged:
            pkg["dependencies"] = sorted(merged)


def frontmatter_description(skill_md):
    """Whitespace-collapsed SKILL.md frontmatter description text (empty if absent)."""
    skill_md = Path(skill_md)
    if not skill_md.is_file():
        return ""
    text = skill_md.read_text(encoding="utf-8", errors="replace")
    if not text.startswith("---"):
        return ""
    end = text.find("\n---", 3)
    lines = text[3:end].splitlines() if end != -1 else []
    parts = []
    for index, line in enumerate(lines):
        if not line.startswith("description:"):
            continue
        head = line[len("description:"):].strip()
        if head in (">", "|", ">-", "|-", ">+", "|+"):
            for nxt in lines[index + 1:]:
                if nxt and not nxt.startswith((" ", "\t")):
                    break
                parts.append(nxt.strip())
        else:
            parts.append(head.strip("\"'"))
        break
    return re.sub(r"\s+", " ", " ".join(parts)).strip()


def _import_platform_yaml():
    """Import sibling tools/platform_yaml.py whether run as a script or via tools package."""
    tools_dir = str(Path(__file__).resolve().parent)
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import platform_yaml  # stdlib-only YAML subset parser shared with the platform adapters

    return platform_yaml


def domain_registries(repo=REPO):
    """Return [(domain_dir, data)] for every skills/domains/<domain>/domain.yaml.

    domain.yaml registers the subdomains of a domain that is split into
    plugin-sized subdomain directories (docs/governance/repo-structure.md section 1.2).
    """
    found = []
    root = Path(repo) / "skills" / "domains"
    paths = sorted(root.glob("*/domain.yaml")) if root.is_dir() else []
    if not paths:
        # keep the generator self-contained (no sibling import) for trees without split domains
        return found
    platform_yaml = _import_platform_yaml()

    for path in paths:
        data = platform_yaml.parse(path.read_text(encoding="utf-8")) or {}
        found.append((path.parent, data))
    return found


def tools_registry(repo=REPO):
    """Return (tools_dir, data) when skills/tools/tools.yaml exists, else None.

    skills/tools/ stays flat (no subdirectories, docs/governance/repo-structure.md section 1),
    so its skills ship in packaging-only plugins under skills/packages/<plugin>/
    registered in skills/tools/tools.yaml.
    """
    path = Path(repo) / "skills" / "tools" / "tools.yaml"
    if not path.is_file():
        return None
    platform_yaml = _import_platform_yaml()

    return path.parent, (platform_yaml.parse(path.read_text(encoding="utf-8")) or {})


def _register_bundle(packages, source_dir, bundle, members, repo=None):
    repo_root = REPO if repo is None else Path(repo)
    name = (bundle or {}).get("plugin")
    if not name:
        return
    platforms = []
    for member in members:
        for pid in (packages.get(member) or {}).get("platforms", []):
            if pid not in platforms:
                platforms.append(pid)
    packages[name] = {
        "kind": "bundle",
        "source": source_dir.relative_to(repo_root).as_posix() + "/",
        "description": (bundle or {}).get("description") or "",
        "platforms": [p for p in PLATFORM_IDS if p in platforms],
        "skills": {"include": [], "exclude": {}},
        "dependencies": members,
    }


def add_domain_bundles(packages, repo=None):
    """Register each domain/tools bundle as a skill-less package.

    A bundle installs a whole split domain (domain.yaml `bundle`) or the full
    cross-domain toolset (tools.yaml `bundle`): its dependencies are the member
    plugins, and its platforms are the union of theirs.
    """
    repo_root = REPO if repo is None else Path(repo)
    for domain_dir, data in domain_registries(repo_root):
        members = sorted({(sub or {}).get("plugin") for sub in (data.get("subdomains") or {}).values()} - {None})
        _register_bundle(packages, domain_dir, data.get("bundle"), members, repo=repo_root)
    reg = tools_registry(repo_root)
    if reg is not None:
        tools_dir, data = reg
        members = sorted(k for k in (data.get("plugins") or {}).keys() if k)
        _register_bundle(packages, tools_dir, data.get("bundle"), members, repo=repo_root)


def as_list(value):
    """skill.yaml list fields accept [a, b], a block list or a comma string."""
    if isinstance(value, list):
        return [v for v in value if v]
    if isinstance(value, str):
        return [s.strip() for s in value.split(",") if s.strip()]
    return []


def entry_for(skill_dir, default_package, default_platforms, repo=None):
    """One catalog entry; package and platforms come from skill.yaml, or from the
    enclosing plugin.json when the skill sits inside a package directory."""
    repo_root = REPO if repo is None else Path(repo)
    rel = skill_dir.relative_to(repo_root).as_posix()
    manifest = top_level_yaml(skill_dir / "skill.yaml")
    sid = skill_dir.name
    fm_name = skill_id_from_frontmatter(skill_dir / "SKILL.md")
    skill_platforms = manifest.get("platforms")
    if isinstance(skill_platforms, list):
        pass
    elif isinstance(skill_platforms, str):
        skill_platforms = [p.strip() for p in skill_platforms.split(",") if p.strip()]
    elif default_platforms is None:
        # Never guess: nothing in the directory tree says which platforms this
        # skill supports, so the manifest has to.
        raise SystemExit(f"{skill_dir / 'skill.yaml'}: a skill outside a package directory must declare platforms")
    else:
        skill_platforms = list(default_platforms)
    if manifest.get("package") is None and default_package is None:
        raise SystemExit(f"{skill_dir / 'skill.yaml'}: a skill outside a package directory must declare package")
    entry = {
        "id": sid,
        "source": rel + "/",
        "package": manifest.get("package", default_package),
        "platforms": skill_platforms,
        "type": manifest.get("type"),
        "domain": manifest.get("domain"),
        "subdomain": manifest.get("subdomain"),
        "layer": manifest.get("layer"),
        "visibility": manifest.get("visibility"),
        "parent": manifest.get("parent"),
        "requires": as_list(manifest.get("requires")),
        "suggests": as_list(manifest.get("suggests")),
    }
    if fm_name is not None:
        entry["frontmatter_name"] = fm_name
    return entry


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true", help="exit 1 if existing catalog files are stale")
    parser.add_argument(
        "--require-files",
        action="store_true",
        help="with --check, also fail if catalog/*.json files are missing on disk",
    )
    parser.add_argument(
        "--json-stdout",
        action="store_true",
        help="emit derived {skills, packages} JSON to stdout without writing catalog/*.json",
    )
    args = parser.parse_args(argv)
    result = build()
    if args.json_stdout:
        sys.stdout.buffer.write((json.dumps(result, ensure_ascii=True) + "\n").encode("utf-8"))
        return 0
    skills_target = CATALOG / "skills.json"
    packages_target = CATALOG / "packages.json"
    if args.check and not args.require_files and not skills_target.is_file() and not packages_target.is_file():
        print("derived catalog not materialized on disk; in-memory build clean")
        return 0
    if not args.check:
        CATALOG.mkdir(exist_ok=True)
    stale = []
    for name in ("skills", "packages"):
        target = CATALOG / (name + ".json")
        new = dump(result[name])
        old = target.read_text(encoding="utf-8") if target.is_file() else None
        if old == new:
            print("up to date: " + target.relative_to(REPO).as_posix())
            continue
        if args.check:
            stale.append(target.relative_to(REPO).as_posix())
            continue
        # Path.write_text(newline=) needs Python 3.10; the repo supports 3.8.
        with open(target, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(new)
        print("wrote: " + target.relative_to(REPO).as_posix())
    if stale:
        print("stale (rerun tools/build_catalog.py): " + ", ".join(stale), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
