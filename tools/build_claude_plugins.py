#!/usr/bin/env python3
"""Synchronize .claude-plugin/marketplace.json and build native Claude Code plugin bundles.

After the domain refactor moved code-optimizer and app-tuner skills into
skills/domains/, skills/workflows/, and skills/tools/, those package
directories no longer hold a local skills/ subdirectory.

This tool keeps both native Claude Code plugin installation paths working from
the single source of truth (catalog/skills.json + catalog/packages.json):

  1. Marketplace install (`claude plugins marketplace add <repo>`):
     Packages whose skills live outside their own package directory are
     registered in `.claude-plugin/marketplace.json` with `"source": "./"`,
     `"strict": false`, and explicit `"skills"` / `"agents"` path arrays
     generated from catalog/*.json. Standalone plugins under `skills/public/`
     keep their package directory as `"source"`.

         python3 tools/build_claude_plugins.py          # update marketplace.json
         python3 tools/build_claude_plugins.py --check  # exit 1 if stale

  2. Local `--plugin-dir` session load (`claude --plugin-dir dist/claude/<pkg>`):
     Materialize self-contained plugin directories under `dist/claude/<pkg>/`
     (containing `.claude-plugin/plugin.json`, `skills/<id>/`, `agents/*.md`,
     and referenced shared scripts from `skills/shared/core/`):

         python3 tools/build_claude_plugins.py --bundle dist/claude
"""

import argparse
import json
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
MARKETPLACE = REPO / ".claude-plugin" / "marketplace.json"
COMMON_SCRIPTS = REPO / "skills" / "shared" / "core"

sys.path.insert(0, str(Path(__file__).resolve().parent))
import catalog_select  # noqa: E402


def claude_skills_by_package(repo=REPO):
    """Return {package_name: [(skill_id, source_dir, plugin_root), ...]} for Claude."""
    rows = catalog_select.load("claude", repo)
    grouped = {}
    for sid, source, _pkg_dir, pkg_name, plugin_root in rows:
        grouped.setdefault(pkg_name, []).append((sid, source, plugin_root))
    for entries in grouped.values():
        entries.sort(key=lambda item: item[0])
    return grouped


def skills_are_inside_plugin_root(entries):
    """True when every skill of a package lives inside <plugin_root>/skills/."""
    if not entries:
        return True
    for _sid, source, plugin_root in entries:
        skills_dir = (plugin_root / "skills").resolve()
        try:
            source.resolve().relative_to(skills_dir)
        except ValueError:
            return False
    return True


def collect_agent_paths(entries, repo=REPO):
    """Return sorted relative ./skills/.../agents/*.md paths for a package."""
    agents = []
    seen_names = set()
    for _sid, source, _plugin_root in entries:
        agents_dir = source / "agents"
        if not agents_dir.is_dir():
            continue
        for agent_md in sorted(agents_dir.glob("*.md"), key=lambda p: p.name):
            if agent_md.name in seen_names:
                continue
            seen_names.add(agent_md.name)
            agents.append("./" + agent_md.relative_to(repo).as_posix())
    return agents


def render_marketplace(repo=REPO):
    """Return updated marketplace dict synced with catalog/*.json."""
    marketplace_path = repo / ".claude-plugin" / "marketplace.json"
    data = json.loads(marketplace_path.read_text(encoding="utf-8"))
    by_pkg = claude_skills_by_package(repo)
    _skills, packages = catalog_select.read_catalog(repo)
    generated = generated_entries(repo, data, packages, by_pkg)

    updated_plugins = []
    for plugin in data.get("plugins", []):
        name = plugin.get("name")
        if name in generated:
            # entries for split-domain plugins are regenerated below, never hand-kept
            continue
        if is_generated_package(packages.get(name)):
            # the package is gone or no longer ships on Claude: drop its stale entry
            continue
        entry = dict(plugin)
        pkg_skills = by_pkg.get(name, [])
        if pkg_skills and not skills_are_inside_plugin_root(pkg_skills):
            entry["source"] = "./"
            entry["strict"] = False
            entry["skills"] = ["./" + src.relative_to(repo).as_posix() for _sid, src, _root in pkg_skills]
            agents = collect_agent_paths(pkg_skills, repo)
            if agents:
                entry["agents"] = agents
            else:
                entry.pop("agents", None)
        else:
            entry.pop("strict", None)
            entry.pop("skills", None)
            entry.pop("agents", None)
        deps = claude_dependencies(packages, name)
        if deps:
            entry["dependencies"] = deps
        else:
            entry.pop("dependencies", None)
        updated_plugins.append(entry)
    updated_plugins.extend(generated[name] for name in sorted(generated))

    data["plugins"] = updated_plugins
    return data


GENERATED_ROOTS = ("skills/domains/", "skills/packages/", "skills/tools/")


def is_generated_package(pkg):
    """Split-domain plugins, domain bundles (skills/domains/) and shared
    packaging-only plugins (skills/packages/, e.g. kpbot-tools-*) get generated
    marketplace entries; every other entry keeps its hand-written metadata."""
    return bool(pkg) and str(pkg.get("source", "")).startswith(GENERATED_ROOTS)


def claude_dependencies(packages, name):
    """Plugin dependencies from catalog/packages.json, limited to Claude plugins.

    Claude Code installs every entry of a plugin's `dependencies` together with it
    (https://code.claude.com/docs/en/plugins/dependencies.md); bare names resolve
    in this marketplace.
    """
    deps = []
    for dep in (packages.get(name) or {}).get("dependencies") or []:
        if "claude" in (packages.get(dep) or {}).get("platforms", []):
            deps.append(dep)
    return deps


def generated_entries(repo, data, packages, by_pkg):
    """Marketplace entries for split-domain plugins and bundles, keyed by name."""
    owner = data.get("owner") or {}
    version = data.get("version") or "1.0.0"
    out = {}
    for name, pkg in sorted(packages.items()):
        if not is_generated_package(pkg) or "claude" not in pkg.get("platforms", []):
            continue
        entry = {"name": name}
        if pkg.get("kind") == "bundle":
            entry.update({
                "description": pkg.get("description") or name,
                "author": dict(owner),
                "category": "performance",
                "source": "./",
                "strict": False,
                "version": version,
                "platforms": list(pkg.get("platforms", [])),
                "skills": [],
            })
        else:
            pkg_skills = by_pkg.get(name, [])
            if not pkg_skills:
                continue
            manifest = json.loads((repo / pkg["source"] / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
            entry.update({
                "description": manifest.get("description") or name,
                "author": manifest.get("author") or dict(owner),
                "category": manifest.get("category") or "performance",
                "source": "./",
                "strict": False,
                "version": manifest.get("version") or version,
                "platforms": list(pkg.get("platforms", [])),
            })
            if manifest.get("keywords"):
                entry["tags"] = list(manifest["keywords"])
            entry["skills"] = ["./" + src.relative_to(repo).as_posix() for _sid, src, _root in pkg_skills]
            agents = collect_agent_paths(pkg_skills, repo)
            if agents:
                entry["agents"] = agents
        deps = claude_dependencies(packages, name)
        if deps:
            entry["dependencies"] = deps
        out[name] = entry
    return out


def dump_json(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def build_bundles(out_root, repo=REPO, packages=None):
    """Materialize self-contained Claude Code plugin directories under out_root."""
    repo = Path(repo)
    by_pkg = claude_skills_by_package(repo)
    _skills, catalog_packages = catalog_select.read_catalog(repo)
    out_root = Path(out_root)
    out_root.mkdir(parents=True, exist_ok=True)
    common_scripts = repo / "skills" / "shared" / "core"
    shared_scripts = sorted(common_scripts.glob("*.sh")) if common_scripts.is_dir() else []
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", ".git")

    marketplace_path = repo / ".claude-plugin" / "marketplace.json"
    marketplace_meta = json.loads(marketplace_path.read_text(encoding="utf-8")) if marketplace_path.is_file() else {}
    bundle_version = marketplace_meta.get("version") or "1.0.0"
    bundle_author = dict(marketplace_meta.get("owner") or {"name": "Kunpeng Acceleration Team"})

    domain_bundles = sorted(n for n, p in catalog_packages.items()
                            if p.get("kind") == "bundle" and "claude" in p.get("platforms", []))
    target_pkgs = sorted(packages) if packages else sorted(set(by_pkg) | set(domain_bundles))
    built = []
    for pkg_name in target_pkgs:
        if pkg_name in domain_bundles:
            # a domain bundle has no skills: its manifest only lists the member plugins
            pkg_out = out_root / pkg_name
            if pkg_out.exists():
                shutil.rmtree(pkg_out)
            (pkg_out / ".claude-plugin").mkdir(parents=True)
            bundle = catalog_packages[pkg_name]
            manifest = {
                "name": pkg_name,
                "version": bundle_version,
                "description": bundle.get("description") or pkg_name,
                "author": bundle_author,
                "dependencies": claude_dependencies(catalog_packages, pkg_name),
            }
            with open(pkg_out / ".claude-plugin" / "plugin.json", "w", encoding="utf-8", newline="\n") as fh:
                fh.write(dump_json(manifest))
            built.append((pkg_name, 0, pkg_out))
            continue
        entries = by_pkg.get(pkg_name)
        if not entries:
            raise SystemExit(f"unknown or non-claude package: {pkg_name}")
        plugin_root = entries[0][2]
        pkg_out = out_root / pkg_name
        if pkg_out.exists():
            shutil.rmtree(pkg_out)
        (pkg_out / ".claude-plugin").mkdir(parents=True)
        skills_out = pkg_out / "skills"
        skills_out.mkdir()
        agents_out = pkg_out / "agents"
        bundled_agents = []

        for sid, source, _root in entries:
            dest = skills_out / sid
            shutil.copytree(source, dest, ignore=ignore)
            skill_md = (dest / "SKILL.md").read_text(encoding="utf-8", errors="replace")
            for shared in shared_scripts:
                if shared.name in skill_md:
                    target_script = dest / "scripts" / shared.name
                    if not target_script.exists():
                        target_script.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(shared, target_script)
            src_agents = dest / "agents"
            if src_agents.is_dir():
                for agent_md in sorted(src_agents.glob("*.md"), key=lambda p: p.name):
                    agents_out.mkdir(exist_ok=True)
                    dst_agent = agents_out / agent_md.name
                    if not dst_agent.exists():
                        shutil.copy2(agent_md, dst_agent)
                        bundled_agents.append("./agents/" + agent_md.name)

        src_manifest = plugin_root / ".claude-plugin" / "plugin.json"
        manifest = json.loads(src_manifest.read_text(encoding="utf-8"))
        manifest["skills"] = ["./skills"]
        if bundled_agents:
            manifest["agents"] = sorted(bundled_agents)
        else:
            manifest.pop("agents", None)
        deps = claude_dependencies(catalog_packages, pkg_name)
        if deps:
            manifest["dependencies"] = deps
        else:
            manifest.pop("dependencies", None)
        with open(pkg_out / ".claude-plugin" / "plugin.json", "w", encoding="utf-8", newline="\n") as fh:
            fh.write(dump_json(manifest))
        built.append((pkg_name, len(entries), pkg_out))
    return built


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 if .claude-plugin/marketplace.json is stale")
    parser.add_argument("--bundle", metavar="DIR", help="build self-contained Claude Code plugin directories into DIR")
    parser.add_argument("--package", action="append", help="restrict --bundle to specific package name(s)")
    args = parser.parse_args(argv)

    if args.bundle:
        built = build_bundles(args.bundle, REPO, args.package)
        for pkg_name, count, pkg_out in built:
            print(f"bundled: {pkg_name} ({count} skills) -> {pkg_out}")
        return 0

    new_text = dump_json(render_marketplace(REPO))
    old_text = MARKETPLACE.read_text(encoding="utf-8") if MARKETPLACE.is_file() else None
    if old_text == new_text:
        print("up to date: .claude-plugin/marketplace.json")
        return 0
    if args.check:
        print("stale (rerun tools/build_claude_plugins.py): .claude-plugin/marketplace.json", file=sys.stderr)
        return 1
    with open(MARKETPLACE, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(new_text)
    print("wrote: .claude-plugin/marketplace.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
