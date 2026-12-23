"""SKILL.md frontmatter carries no domain.

The domain of a skill is declared in its skill.yaml (docs/governance/repo-structure.md
section 2.2). An earlier layout also wrote it under metadata in the frontmatter,
with one of the pre-restructure group names (relational_database, bigdata,
cubesandbox, ...), so a skill could name two different domains. Those copies
were removed; hard rule 5 keeps every other existing metadata field as is.
"""

import json
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
import sys
if str(REPO / "tools") not in sys.path:
    sys.path.insert(0, str(REPO / "tools"))
import catalog_select


def frontmatter(path):
    text = path.read_bytes().decode("utf-8", "replace")
    if not text.lstrip().startswith("---"):
        return ""
    end = text.find(chr(10) + "---", 3)
    return text if end < 0 else text[:end]


class NoFrontmatterDomain(unittest.TestCase):
    def test_no_skill_declares_a_domain_in_its_frontmatter(self):
        skills = catalog_select.read_catalog(REPO, use_cache=True)[0]
        offenders = []
        for skill in skills:
            for number, line in enumerate(frontmatter(REPO / skill["source"] / "SKILL.md").splitlines(), 1):
                stripped = line.lstrip()
                if stripped.startswith("domain:") and stripped != "domain:" + " ":
                    offenders.append(f"{skill['id']}:{number}: {stripped[:60]}")
        self.assertEqual(offenders, [])

    def test_every_skill_still_declares_a_domain_in_skill_yaml(self):
        # removing the copy must not leave a skill without a domain anywhere
        skills = catalog_select.read_catalog(REPO, use_cache=True)[0]
        missing = [s["id"] for s in skills if not s.get("domain")]
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
