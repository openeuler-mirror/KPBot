"""Links from one SKILL.md to another skill's SKILL.md must use skill://<id>.

Covered: every main-source SKILL.md, in the three forms a relative link takes:
../<skill>/SKILL.md, subskills/<skill>/SKILL.md and a bare <skill>/SKILL.md.
Not covered, on purpose:

- Paths to a script or reference file inside another skill's directory
  (../<parent>/scripts/x.sh). Those are file paths, not skill references.
- Repo-relative editor targets in evolve-skill (skills/<skill>/SKILL.md,
  the bare analyze-hotspot/SKILL.md, ../<dir>/<skill>/SKILL.md, and
  skills/<dir>/.../<skill>/SKILL.md once a skill has left <package>/skills/).
  Maintainers use them as paths to edit, so they are not runtime references.
  They are checked to resolve from the package root or repository root (see
  test_editor_targets_still_resolve, test_package_relative_targets_resolve,
  and test_repo_relative_targets_resolve), which is exactly what stops
  holding when the named skill moves.
- Other Markdown inside a skill directory (references/, README.md).
- Overlays under skills/<plugin>/opencode and skills/<plugin>/dsh. They are
  copies scheduled for removal by the overlay convergence plan.

Relative links break whenever a skill is moved between plugins or domains,
and they encode the source-tree layout into the installed skill. The
restructuring spec (docs/governance/repo-structure.md section 2.3 and hard rule 4a)
requires skills to refer to each other by ID.
"""

import re
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PLUGINS = REPO / "skills"
sys.path.insert(0, str(REPO / "tools"))

import build_catalog  # noqa: E402
import catalog_select  # noqa: E402

CROSS_SKILL_MD = "[A-Za-z0-9][A-Za-z0-9-]*/SKILL[.]md"
# ../<id>/SKILL.md, subskills/<id>/SKILL.md, or a bare <id>/SKILL.md (not skills/<id>/SKILL.md)
# ../<skill>/SKILL.md or ../<dir>/<skill>/SKILL.md: the second form appears when a
# maintainer points at a skill that left <package>/skills/ for workflows/ or domains/
RELATIVE_REF = re.compile(
    "(?:[.][.]/|subskills/)(?:[A-Za-z0-9][A-Za-z0-9-]*/)*" + CROSS_SKILL_MD
    + "|(?<![A-Za-z0-9_./-])" + CROSS_SKILL_MD
)
SKILL_REF = re.compile("skill://([A-Za-z0-9_.-]+)")
# skills/<id>/<file>: an editor target written from the package root
EDITOR_TARGET = re.compile("(?<![A-Za-z0-9_./-])skills/([A-Za-z0-9][A-Za-z0-9-]*)/([A-Za-z0-9][A-Za-z0-9_./-]*)")
# ../<skill>/<resource>: a path into another skill's directory, resolved in the
# installed tree where every skill is a sibling (docs/governance/repo-structure.md §2.3,
# resource references). SKILL.md itself is excluded: that form is a cross-skill
# link and must use skill://<id>.
SIBLING_RESOURCE = re.compile(r"(?<![A-Za-z0-9_./-])\.\.\/([A-Za-z0-9][A-Za-z0-9-]*)\/(?!SKILL[.]md(?![A-Za-z0-9]))[A-Za-z0-9]")
# ../<dir>/<skill>/SKILL.md: an editor target for a skill outside <package>/skills/
PACKAGE_RELATIVE_TARGET = re.compile("(?<![A-Za-z0-9_./-])(?:[.][.]/)+(?:[A-Za-z0-9][A-Za-z0-9-]*/)+[A-Za-z0-9][A-Za-z0-9-]*/SKILL[.]md")
# skills/<dir>/.../(SKILL.md|prompts/<file>): repo-root relative editor target
REPO_RELATIVE_TARGET = re.compile(
    r"(?<![A-Za-z0-9_./-])skills/(?:workflows|domains|tools)/(?:[A-Za-z0-9][A-Za-z0-9-]*/)+(?:SKILL\.md|prompts/[A-Za-z0-9][A-Za-z0-9_.-]*)"
)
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
    """evolve-skill names skill documents as files for maintainers to edit: as a
    bare path, as skills/<id>/SKILL.md, or as ../<dir>/<id>/SKILL.md when the
    skill has left the package's skills/ directory. The paths are checked to
    resolve from the package root by the two editor-target tests."""
    return not match.group(0).startswith("subskills/") and path.parent.name == "evolve-skill"


def package_root(path):
    """The directory a skill's package-relative editor paths are written from.

    For a skill under skills/<package>/ that is the package directory. A skill
    that moved to tools/, workflows/ or domains/ keeps the package it ships in,
    so the root is the source of the package its catalog entry names."""
    parts = path.relative_to(PLUGINS).parts
    root = PLUGINS / parts[0]
    if (root / ".claude-plugin" / "plugin.json").is_file():
        return root
    import json
    catalog = json.loads((REPO / "catalog" / "skills.json").read_text(encoding="utf-8"))["skills"]
    packages = json.loads((REPO / "catalog" / "packages.json").read_text(encoding="utf-8"))["packages"]
    entry = next((s for s in catalog if s["id"] == path.parent.name), None)
    if entry and entry.get("package") in packages:
        return REPO / packages[entry["package"]]["source"]
    return None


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
        # skills/public/<x>/skills/<x>/ layouts that a "skills at depth 1" rule would drop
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

    def test_editor_targets_still_resolve(self):
        """skills/<id>/<file> is written from the package root and resolves only
        while the skill sits under <package>/skills/<id>/. A skill that moved to
        skills/workflows, domains or tools leaves every such pointer dangling
        (evolve-skill kept four after the stage skills moved, and three
        skills/kpbot-code-optimizer/prompts/ paths outlived !618); the pointer
        must then be rewritten as skill://<id> or as the new path."""
        import json
        catalog = json.loads((REPO / "catalog" / "skills.json").read_text(encoding="utf-8"))["skills"]
        sources = {s["id"]: s["source"] for s in catalog}
        dangling = []
        for path in main_source_skill_docs():
            for match, line in refs_in(path, EDITOR_TARGET):
                skill_id = match.group(1)
                # only a skill outside every skills/ directory (workflows/, domains/, tools/)
                # makes the pointer dangle; grouped skills under skills/<group>/<id>/
                # still resolve once installed and are left to the other rules
                # a skill naming its own installed directory (skills/<own id>/...)
                # describes the installed layout and is not an editor target
                if skill_id == path.parent.name:
                    continue
                # skills/<id>/<file> is written from the package root. It resolves
                # only while the skill sits under <package_root>/skills/, so a
                # target whose catalog source is outside every skills/ directory
                # (it moved to workflows/, domains/ or tools/) is dangling wherever
                # the referencing file lives. An installed-layout quote spells the
                # config root (<config>/skills/<id>/...) and does not match the pattern.
                if skill_id in sources and "/skills/" not in sources[skill_id]:
                    dangling.append(f"{path.relative_to(REPO).as_posix()}:{line}: {match.group(0)}"
                                    f" -> {skill_id} now lives at {sources[skill_id]}")
        self.assertEqual(dangling, [], "\n".join(dangling))

    def test_package_relative_targets_resolve(self):
        """../<dir>/<skill>/SKILL.md is an editor target for a skill that left
        <package>/skills/. It is written from the package root, so it resolves only
        while the directory it names still holds that file; the next move of the
        skill must rewrite it."""
        broken = []
        for path in main_source_skill_docs():
            root = package_root(path)
            if root is None:
                continue
            for match, line in refs_in(path, PACKAGE_RELATIVE_TARGET):
                target = root / match.group(0)
                if not target.is_file():
                    broken.append(f"{path.relative_to(REPO).as_posix()}:{line}: {match.group(0)}"
                                  f" does not exist under {root.relative_to(REPO).as_posix()}/")
        self.assertEqual(broken, [], "\n".join(broken))

    def test_repo_relative_targets_resolve(self):
        """skills/<dir>/.../(SKILL.md|prompts/<file>) is a repo-root relative
        editor target (used in evolve-skill after skills left <package>/skills/).
        Every such path must resolve to an existing file under the repository root."""
        matched = 0
        broken = []
        for path in main_source_skill_docs():
            for match, line in refs_in(path, REPO_RELATIVE_TARGET):
                matched += 1
                target = REPO / match.group(0)
                if not target.is_file():
                    broken.append(f"{path.relative_to(REPO).as_posix()}:{line}: {match.group(0)}"
                                  " does not exist under repository root")
        self.assertGreater(matched, 0, "expected repo-relative editor targets (e.g. in evolve-skill)")
        self.assertEqual(broken, [], "\n".join(broken))

    def test_sibling_resource_paths_target_installable_skills(self):
        """../<skill>/<resource> only resolves in the installed tree, where the
        installers place every skill at <config>/skills/<id>/. The named skill
        must therefore be one the installers install at the top level; a path
        that names the source layout instead (../tools/<id>/...) fails here."""
        installable = installable_skill_ids()
        known = skill_ids()
        broken = []
        for path in main_source_skill_docs():
            for match, line in refs_in(path, SIBLING_RESOURCE):
                name = match.group(1)
                if path.parent.name == "evolve-skill":
                    continue  # maintainer edit targets, checked from the package root
                if name in build_catalog.LAYOUT_ROOTS:
                    broken.append(f"{path.relative_to(REPO).as_posix()}:{line}: {match.group(0)}"
                                  f" names the source layout; use ../<skill-id>/..., which resolves once installed")
                elif name in known and name not in installable:
                    broken.append(f"{path.relative_to(REPO).as_posix()}:{line}: {match.group(0)}"
                                  f" -> {name} is not installed as a top-level skill")
        self.assertEqual(broken, [], "\n".join(broken))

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
