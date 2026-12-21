#!/usr/bin/env python3
"""Select the skills an installer should install for one target tool.

This is the single place that turns catalog/skills.json + catalog/packages.json
into an install set. All four installers call it (install.sh and
adapters/codex directly; install.ps1 and adapters/dsh reproduce the same three
rules from the same two files) so the per-platform discovery rules cannot
diverge again.

    python3 tools/catalog_select.py <tool>            # one "<id>\t<source>\t<package_dir>\t<package>\t<plugin_root>" per line
    python3 tools/catalog_select.py <tool> --check    # exit 0 if the catalog is usable, 3 otherwise
    python3 tools/catalog_select.py <tool> --plugins kpbot-db-mysql[,<plugin>...]
                                                      # only these plugins and their dependency closure
    python3 tools/catalog_select.py <tool> --list-plugins
                                                      # "<plugin>\t<kind>\t<skills>\t<dependencies>" per line

Rules, in order:
  1. the skill's package must declare <tool> in packages.json platforms;
  2. the skill id must not be in that package's <tool>.exclude list;
  3. the skill's own platforms (from skill.yaml, else the package's) must contain <tool>.
Without --plugins every package is selected, which is the historical "install
everything" behaviour. With --plugins the named plugins are expanded with the
"dependencies" lists of catalog/packages.json (generated from skill.yaml
`requires` and from bundle definitions in skills/domains/<domain>/domain.yaml,
see docs/governance/repo-structure.md section 1.2) and only skills of that closure pass;
the three rules still apply to every skill of the closure.
Exit code 3 (with --check) means "catalog missing, unreadable or stale"; the
installers stop with that error, they have no directory walk to fall back to.
Exit code 2 means the command line named an unknown plugin.
"""

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


class UnknownPluginError(ValueError):
    """A --plugins name that catalog/packages.json does not define."""


def read_catalog(repo=REPO):
    skills_path = repo / "catalog" / "skills.json"
    packages_path = repo / "catalog" / "packages.json"
    if not skills_path.is_file() or not packages_path.is_file():
        raise FileNotFoundError("catalog/*.json not found")
    skills = json.loads(skills_path.read_text(encoding="utf-8"))["skills"]
    packages = json.loads(packages_path.read_text(encoding="utf-8"))["packages"]
    return skills, packages


def resolve_plugins(packages, names):
    """Return the set of package names reachable from names through "dependencies".

    A bundle (kind: bundle) is a package without skills whose dependencies are
    its member plugins; it is resolved like any other package. Unknown names
    raise UnknownPluginError so a typo cannot silently install nothing.
    """
    wanted = [n.strip() for n in names if n and n.strip()]
    if not wanted:
        raise UnknownPluginError("no plugin named")
    closure = set()
    stack = list(wanted)
    while stack:
        name = stack.pop()
        if name in closure:
            continue
        pkg = packages.get(name)
        if pkg is None:
            raise UnknownPluginError(
                "unknown plugin " + repr(name) + "; known plugins: " + ", ".join(sorted(packages)))
        closure.add(name)
        stack.extend(pkg.get("dependencies") or [])
    return closure


def split_plugin_args(values):
    """--plugins accepts comma-separated lists and may be repeated."""
    names = []
    for value in values or []:
        names.extend(part for part in value.split(",") if part.strip())
    return names


def _select(tool, skills, packages, repo=REPO, plugins=None):
    allowed = None if plugins is None else resolve_plugins(packages, plugins)
    selected = []
    for skill in skills:
        pkg_name = skill.get("package")
        pkg = packages.get(pkg_name)
        if pkg is None:
            continue
        if allowed is not None and pkg_name not in allowed:
            continue
        if tool not in pkg.get("platforms", []):
            continue
        if skill["id"] in (pkg.get("skills", {}).get("exclude", {}) or {}).get(tool, []):
            continue
        if tool not in skill.get("platforms", []):
            continue
        source = repo / skill["source"]
        if not (source / "SKILL.md").is_file():
            # A listed skill whose source is gone means the catalog is stale;
            # skipping it would silently retire an installed skill.
            raise ValueError("catalog is stale, rerun tools/build_catalog.py: " + skill["source"])
        # package_dir keeps the legacy meaning of prepare_skill's "package": the
        # directory whose references/scripts/subskills/agents are copied as fallback
        # resources when a skill lacks them. Only DOMAIN.md groups use it. A skill
        # with skill.yaml `parent: P` does NOT: after the flattening its parent is
        # a sibling at install time and the skill reaches the parent's files through
        # ../<parent>/ references, so copying the parent's whole resource dirs would
        # duplicate them (the parent's agents/ once per child) for no benefit.
        # The group is recognised by its DOMAIN.md rather than by the position of
        # "skills" in the path, so a domains/<domain>/<skill> source (the new
        # layout) and a <plugin>/skills/<group>/<skill> source behave alike. A
        # subdomain directory (domains/<domain>/<subdomain>/) is such a group too;
        # validate_catalog R10 keeps resource directories out of it.
        package_dir = source.parent if (source.parent / "DOMAIN.md").is_file() else source
        selected.append((skill["id"], source, package_dir, pkg_name, repo / pkg["source"]))
    # stable order: by id, and duplicates must not exist (validator R1)
    selected.sort(key=lambda row: row[0])
    return selected


def load(tool, repo=REPO, plugins=None):
    """Return the list of (id, source_dir, package_dir, package_name, plugin_root) for tool.

    plugins=None selects every package; otherwise only the dependency closure
    of the named plugins (see resolve_plugins).
    """
    skills, packages = read_catalog(repo)
    return _select(tool, skills, packages, repo=repo, plugins=plugins)


def list_plugins(tool, repo=REPO):
    """Return [(name, kind, skill_count_for_tool, dependencies)] for the plugins usable on tool."""
    skills, packages = read_catalog(repo)
    counts = {}
    for _sid, _source, _pkg_dir, pkg_name, _root in _select(tool, skills, packages, repo=repo):
        counts[pkg_name] = counts.get(pkg_name, 0) + 1
    rows = []
    for name, pkg in sorted(packages.items()):
        if tool not in pkg.get("platforms", []):
            continue
        kind = pkg.get("kind", "plugin")
        if kind != "bundle" and not counts.get(name):
            continue
        rows.append((name, kind, counts.get(name, 0), list(pkg.get("dependencies") or [])))
    return rows


def _write(text, stream=None):
    # UTF-8 regardless of the locale: install.sh consumes the rows as paths.
    (stream or sys.stdout).buffer.write(text.encode("utf-8"))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    tool = argv[0]
    rest = argv[1:]
    check = False
    listing = False
    plugin_values = []
    i = 0
    while i < len(rest):
        arg = rest[i]
        if arg == "--check":
            check = True
        elif arg == "--list-plugins":
            listing = True
        elif arg == "--plugins":
            if i + 1 >= len(rest):
                _write("--plugins needs a value\n", sys.stderr)
                return 2
            plugin_values.append(rest[i + 1])
            i += 1
        elif arg.startswith("--plugins="):
            plugin_values.append(arg.split("=", 1)[1])
        else:
            _write("unknown argument: " + arg + "\n", sys.stderr)
            return 2
        i += 1
    plugins = split_plugin_args(plugin_values) if plugin_values else None
    if plugin_values and not plugins:
        _write("--plugins needs at least one plugin name\n", sys.stderr)
        return 2
    try:
        if listing:
            for name, kind, count, deps in list_plugins(tool):
                _write(f"{name}\t{kind}\t{count}\t{','.join(deps)}\n")
            return 0
        rows = load(tool, plugins=plugins)
    except UnknownPluginError as error:
        _write("catalog_select: " + str(error) + "\n", sys.stderr)
        return 2
    except (OSError, ValueError, KeyError) as error:
        if check:
            return 3
        _write("catalog unusable: " + str(error) + "\n", sys.stderr)
        return 3
    if check:
        return 0 if rows else 3
    for sid, source, package_dir, pkg, plugin in rows:
        _write(f"{sid}\t{source.as_posix()}\t{package_dir.as_posix()}\t{pkg}\t{plugin.as_posix()}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
