"""Links from one SKILL.md to another skill's SKILL.md must use skill://<id>.

Covered: every main-source SKILL.md, in the three forms a relative link takes:
../<skill>/SKILL.md, subskills/<skill>/SKILL.md and a bare <skill>/SKILL.md.
Not covered, on purpose:

- Paths to a script or reference file inside another skill's directory
  (../<parent>/scripts/x.sh). Those are file paths, not skill references.
- Repo-relative editor targets (skills/<skill>/SKILL.md, and the bare
  analyze-hotspot/SKILL.md in evolve-skill). Maintainers use them as paths
  to edit, so they are not runtime references.
- Other Markdown inside a skill directory (references/, README.md).
- Overlays under Plugins/<plugin>/opencode and Plugins/<plugin>/dsh. They are
  copies scheduled for removal by the overlay convergence plan.

Relative links break whenever a skill is moved between plugins or domains,
and they encode the source-tree layout into the installed skill. The
restructuring spec (docs/repo-structure.md section 2.3 and hard rule 4a)
requires skills to refer to each other by ID.
"""

import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PLUGINS = REPO / "Plugins"
sys.path.insert(0, str(REPO / "tools"))

import catalog_select  # noqa: E402

CROSS_SKILL_MD = "[A-Za-z0-9][A-Za-z0-9-]*/SKILL[.]md"
# ../<id>/SKILL.md, subskills/<id>/SKILL.md, or a bare <id>/SKILL.md (not skills/<id>/SKILL.md)
RELATIVE_REF = re.compile(
    "(?:[.][.]/|subskills/)" + CROSS_SKILL_MD + "|(?<![A-Za-z0-9_./-])" + CROSS_SKILL_MD
)
SKILL_REF = re.compile("skill://([A-Za-z0-9_.-]+)")
ANCHORED_REF = re.compile("skill://([A-Za-z0-9_.-]+)#([^ )]+)")
TOOLS = ("claude", "opencode", "codex", "dsh")


def is_overlay(path):
    parts = path.relative_to(REPO).parts
    return "opencode" in parts or "dsh" in parts


def main_source_skill_docs():
    return sorted(
        p for p in PLUGINS.rglob("SKILL.md")
        if not is_overlay(p) and "node_modules" not in p.parts
    )


def skill_ids():
    """Every skill directory name, including nested ones."""
    return {p.parent.name for p in PLUGINS.rglob("SKILL.md") if "node_modules" not in p.parts}


def installable_skill_ids():
    """Skills the installers place at <tool>/skills/<id>/.

    Taken from tools/catalog_select.py, the one selection all four installers
    use, instead of re-deriving the layout rules here.
    """
    ids = set()
    for tool in TOOLS:
        ids.update(row[0] for row in catalog_select.load(tool, REPO))
    return ids



def skill_doc(skill_id):
    """The main-source SKILL.md the installers install under <skill_id>/."""
    for tool in TOOLS:
        for row in catalog_select.load(tool, REPO):
            if row[0] == skill_id:
                return row[1] / "SKILL.md"
    return None


def heading_texts(text):
    """Heading texts, and their anchor form: lower case, spaces to hyphens,
    punctuation dropped (letters, digits, CJK and hyphens kept)."""
    texts = set()
    for line in text.splitlines():
        if line.startswith("#"):
            title = line.lstrip("#").strip()
            texts.add(title)
            slug = "".join(c for c in title.lower() if c.isalnum() or c in " -_")
            texts.add(slug.replace(" ", "-"))
    return texts


def is_editor_target(path, match):
    """evolve-skill names analyze-hotspot/SKILL.md as a file for maintainers to edit."""
    bare = not match.group(0).startswith(("../", "subskills/"))
    return bare and path.parent.name == "evolve-skill"


def refs_in(path, pattern):
    text = path.read_text(encoding="utf-8")
    for match in pattern.finditer(text):
        line = text.count("\n", 0, match.start()) + 1
        yield match, line


class SkillReferenceTests(unittest.TestCase):
    def test_skill_ids_are_discovered(self):
        self.assertGreater(len(skill_ids()), 500, "expected the repo's skill IDs; glob broken?")

    def test_installable_skill_ids_come_from_the_catalog(self):
        installable = installable_skill_ids()
        self.assertGreater(len(installable), 500, "catalog selection returned too few skills")
        # Plugins/public/<x>/skills/<x>/ layouts that a "skills at depth 1" rule would drop
        for skill_id in ("kpbot-pr-maintainer", "memoryhub", "openwiki-sync"):
            self.assertIn(skill_id, installable)

    def test_no_relative_cross_skill_paths_in_main_source(self):
        offenders = []
        for path in main_source_skill_docs():
            for match, line in refs_in(path, RELATIVE_REF):
                if is_editor_target(path, match):
                    continue
                offenders.append(f"{path.relative_to(REPO).as_posix()}:{line}: {match.group(0)}")
        self.assertEqual(offenders, [], "\n".join(offenders))

    def test_every_skill_ref_targets_a_known_skill(self):
        ids = skill_ids()
        unresolved = []
        for path in main_source_skill_docs():
            for match, line in refs_in(path, SKILL_REF):
                if match.group(1) not in ids:
                    unresolved.append(f"{path.relative_to(REPO).as_posix()}:{line}: skill://{match.group(1)}")
        self.assertEqual(unresolved, [], "\n".join(unresolved))

    def test_every_skill_ref_targets_an_installable_skill(self):
        """skill://<id> resolves to the sibling installed directory <id>/, so the
        target must be a skill the installers place at the top level."""
        installable = installable_skill_ids()
        pending = []
        for path in main_source_skill_docs():
            for match, _ in refs_in(path, SKILL_REF):
                if match.group(1) not in installable:
                    pending.append(f"{path.parent.name} -> skill://{match.group(1)}")
        self.assertEqual(
            pending, [],
            "skill:// references to skills that are not installed at the top level:\n"
            + "\n".join(sorted(pending)),
        )



    def test_every_anchor_targets_an_existing_heading(self):
        broken = []
        for path in main_source_skill_docs():
            text = path.read_text(encoding="utf-8")
            for match in ANCHORED_REF.finditer(text):
                skill_id, anchor = match.group(1), match.group(2).rstrip("`），。；")
                doc = skill_doc(skill_id)
                if doc is None or anchor not in heading_texts(doc.read_text(encoding="utf-8")):
                    broken.append(f"{path.relative_to(REPO).as_posix()}: skill://{skill_id}#{anchor}")
        self.assertEqual(broken, [], "skill:// anchors without a matching heading:" + chr(10) + chr(10).join(broken))


if __name__ == "__main__":
    unittest.main()
