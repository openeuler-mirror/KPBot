"""Agent frontmatter must stay loadable on both claude and opencode platforms.

Background: claude accepts a comma-separated scalar ``tools`` whitelist in
agent frontmatter, but opencode rejects it at config load time ("Expected
object | undefined") and the whole session fails to start. The repo-wide
policy is therefore: agents may carry a claude-side ``tools`` whitelist only
because the install-time renderer drops the keys listed in
``skills/platform/opencode.yaml`` (``agents.strip_frontmatter``) from every
installed agent definition. The former alternative, an opencode overlay with its
own copy of the agent file, no longer exists: every overlay was removed and the
sources are neutral.
"""

import json
import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "tools") not in sys.path:
    sys.path.insert(0, str(REPO / "tools"))
import catalog_select


def surface_agents():
    """(skill_md, agent_file) pairs on the installers' registration surface.

    install.sh / install.ps1 register ``<skill>/agents/*.md`` for every
    cataloged skill, i.e. the immediate ``agents/`` directory of each
    skill listed in ``catalog/skills.json``. Nested fixtures (e.g.
    ``cases/**/.opencode/agents/``) are skill-internal and out of scope.
    """
    catalog = catalog_select.read_catalog_doc("skills", REPO)
    out = []
    for entry in catalog["skills"]:
        skill_dir = REPO / entry["source"]
        skill_md = skill_dir / "SKILL.md"
        agents_dir = skill_dir / "agents"
        if agents_dir.is_dir():
            for agent in agents_dir.glob("*.md"):
                out.append((skill_md, agent))
    return sorted(set(out))


def opencode_agent_strip():
    sys.path.insert(0, str(REPO / "tools"))
    import platform_yaml
    data = platform_yaml.load(REPO / "skills" / "platform" / "opencode.yaml")
    return (data.get("agents") or {}).get("strip_frontmatter") or []


def rendered_agent(path):
    sys.path.insert(0, str(REPO / "tools"))
    import render_skills
    platform = render_skills.load_platforms(["opencode"])["opencode"]
    with path.open(encoding="utf-8") as stream:
        return render_skills.render_agent_md(stream.read(), platform)


def frontmatter(path):
    return frontmatter_of(path.read_text(encoding="utf-8"))


def frontmatter_of(text):
    match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    if not match:
        return {}
    data = {}
    for line in match.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep:
            data[key.strip()] = value.strip()
    return data


def rel(path):
    return path.relative_to(REPO).as_posix()


class AgentFrontmatterCompatTests(unittest.TestCase):
    def test_agents_are_discovered(self):
        found = surface_agents()
        self.assertGreaterEqual(
            len(found),
            15,
            "expected to find the repo's agent files; glob pattern broken?",
        )

    def test_surface_agents_have_required_fields(self):
        problems = []
        for skill_md, path in surface_agents():
            meta = frontmatter(path)
            if not meta:
                problems.append(f"{rel(path)}: no YAML frontmatter")
                continue
            if not meta.get("name"):
                problems.append(f"{rel(path)}: missing name")
            if not meta.get("description"):
                problems.append(f"{rel(path)}: missing description")
        self.assertEqual(problems, [])

    def test_tools_whitelist_is_removed_for_opencode(self):
        problems = []
        strip = set(opencode_agent_strip())
        for skill_md, path in surface_agents():
            if "tools" not in frontmatter(path):
                continue
            if "tools" not in strip:
                problems.append(f"{rel(path)}: claude-only tools whitelist needs 'tools' in opencode.yaml agents.strip_frontmatter")
            elif "tools" in frontmatter_of(rendered_agent(path)):
                problems.append(f"{rel(path)}: renderer keeps the tools key for opencode")
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
