#!/usr/bin/env python3
"""Select the skills an installer should install for one target tool.

This is the single place that turns catalog/skills.json + catalog/packages.json
into an install set. All four installers call it (install.sh and
adapters/codex directly; install.ps1 and adapters/dsh reproduce the same three
rules from the same two files) so the per-platform discovery rules cannot
diverge again.

    python3 tools/catalog_select.py <tool>            # one "<id>\t<source>\t<package_dir>\t<package>\t<plugin_root>" per line
    python3 tools/catalog_select.py <tool> --check    # exit 0 if the catalog is usable, 3 otherwise

Rules, in order:
  1. the skill's package must declare <tool> in packages.json platforms;
  2. the skill id must not be in that package's <tool>.exclude list;
  3. the skill's own platforms (from skill.yaml, else the package's) must contain <tool>.
Exit code 3 (with --check) means "catalog missing, unreadable or stale"; the
installers stop with that error, they have no directory walk to fall back to.
"""

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CATALOG = REPO / "catalog"


def load(tool, repo=REPO):
    """Return the list of (id, source_dir, package_dir, package_name, plugin_root) for tool."""
    skills_path = repo / "catalog" / "skills.json"
    packages_path = repo / "catalog" / "packages.json"
    if not skills_path.is_file() or not packages_path.is_file():
        raise FileNotFoundError("catalog/*.json not found")
    skills = json.loads(skills_path.read_text(encoding="utf-8"))["skills"]
    packages = json.loads(packages_path.read_text(encoding="utf-8"))["packages"]
    selected = []
    for skill in skills:
        pkg_name = skill.get("package")
        pkg = packages.get(pkg_name)
        if pkg is None:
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
        # layout) and a <plugin>/skills/<group>/<skill> source behave alike.
        package_dir = source.parent if (source.parent / "DOMAIN.md").is_file() else source
        selected.append((skill["id"], source, package_dir, pkg_name, repo / pkg["source"]))
    # stable order: by id, and duplicates must not exist (validator R1)
    selected.sort(key=lambda row: row[0])
    return selected


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    tool = argv[0]
    if "--check" in argv:
        try:
            rows = load(tool)
        except (OSError, ValueError, KeyError):
            return 3
        return 0 if rows else 3
    try:
        rows = load(tool)
    except (OSError, ValueError, KeyError) as error:
        # UTF-8 regardless of the locale: install.sh consumes the rows as paths.
        sys.stderr.buffer.write(("catalog unusable: " + str(error) + "\n").encode("utf-8"))
        return 3
    for sid, source, package_dir, pkg, plugin in rows:
        sys.stdout.buffer.write((f"{sid}\t{source.as_posix()}\t{package_dir.as_posix()}\t{pkg}\t{plugin.as_posix()}\n").encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
