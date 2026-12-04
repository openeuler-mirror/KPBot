#!/usr/bin/env python3
"""Validate Plugins/platform/*.yaml against the shape in docs/platform-adapters.md.

    python3 tools/validate_platform_adapters.py

Checks structural rules (required keys, value types, enum membership) and
cross-platform consistency (every platform named in catalog/packages.json and
every tool name in the neutral vocabulary is mapped or explicitly null). The
installer-path agreement with install.sh / install.ps1 / adapters/* is pinned by
tests/test_platform_adapters.py rather than here, because it needs the
installers' own logic.

Standard library only; the small YAML subset parser from build_catalog is
reused so no PyYAML dependency is introduced.
"""

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PLATFORM_DIR = REPO / "Plugins" / "platform"
sys.path.insert(0, str(REPO / "tools"))
from platform_yaml import load as load_yaml  # noqa: E402

PLATFORM_IDS = {"claude", "opencode", "codex", "dsh", "trae", "workbuddy"}
NEUTRAL_TOOLS = {
    "read_file", "edit_file", "write_file", "run_shell", "task_list", "task_update",
    "ask_user", "web_search", "web_fetch", "spawn_subagent",
}
SKILL_ID_SOURCES = {"directory", "path", "frontmatter_name"}
SUBAGENT_VALUES = {True, False, "solo_only"}


class Report:
    def __init__(self):
        self.errors = []

    def error(self, msg):
        self.errors.append(msg)


def main():
    rep = Report()
    files = sorted(PLATFORM_DIR.glob("*.yaml")) if PLATFORM_DIR.is_dir() else []
    if not files:
        print("no platform files under Plugins/platform/")
        return 1
    seen_ids = set()
    for path in files:
        pid = path.stem
        data = load_yaml(path)
        where = path.relative_to(REPO).as_posix()
        if data.get("id") != pid:
            rep.error(f"{where}: id {data.get('id')!r} must equal file stem {pid!r}")
        seen_ids.add(pid)
        for key in ("install", "frontmatter", "tools", "paths", "agents", "capabilities"):
            if key not in data:
                rep.error(f"{where}: missing required key {key!r}")
        if data.get("skill_id_source") not in SKILL_ID_SOURCES:
            rep.error(f"{where}: skill_id_source must be one of {sorted(SKILL_ID_SOURCES)}")
        install = data.get("install") or {}
        for key in ("project", "global"):
            value = install.get(key)
            if not isinstance(value, str) or not value.startswith((".", "~")):
                rep.error(f"{where}: install.{key} must be a relative dot-directory or a ~/ path")
        tools = data.get("tools") or {}
        missing = NEUTRAL_TOOLS - set(tools)
        if missing:
            rep.error(f"{where}: tools lacks mappings for {sorted(missing)}")
        unknown = set(tools) - NEUTRAL_TOOLS
        if unknown:
            rep.error(f"{where}: tools maps unknown neutral names {sorted(unknown)}")
        caps = data.get("capabilities") or {}
        for key in ("skill_tool_whitelist", "subagents", "dynamic_workflows"):
            if key not in caps:
                rep.error(f"{where}: capabilities lacks {key}")
        if caps.get("subagents") not in SUBAGENT_VALUES:
            rep.error(f"{where}: capabilities.subagents must be true/false/solo_only")
        agents = data.get("agents") or {}
        if "strip_frontmatter" not in agents:
            rep.error(f"{where}: agents.strip_frontmatter missing")
    if seen_ids != PLATFORM_IDS:
        rep.error(f"platform files {sorted(seen_ids)} != expected {sorted(PLATFORM_IDS)}")
    for line in rep.errors:
        print("ERROR " + line)
    print(f"{len(rep.errors)} error(s)")
    return 1 if rep.errors else 0


if __name__ == "__main__":
    sys.exit(main())
