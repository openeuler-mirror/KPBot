"""A skill that cannot run without a sibling must declare it in requires.

Several cubesandbox skills resolve a shared executor through a relative path
(`$SKILL_DIR/../cubesandbox-lifecycle-bench`) and exit when it is missing. The
installers copy skills one directory at a time, so a user who installs only the
dependent skill gets a script that fails. `requires` is how a manifest states the
dependency; this test finds the relative lookups that have no matching entry.

The check is deliberately narrow: it looks for a `../<skill-id>` path in a shell
or Python entry point together with a failure exit nearby. Prose that mentions
another skill, and orchestration where one skill calls others it can run without,
do not count.
"""

import json
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LOOKUP = re.compile(r"\.\./([a-z][a-z0-9-]+)")
FAILING = re.compile(r"exit [1-9]|sys\.exit\([1-9]|raise \w+|BenchError", re.M)


def skills():
    return json.loads((REPO / "catalog" / "skills.json").read_text(encoding="utf-8"))["skills"]


def hard_lookups(skill_dir):
    """Skill ids that an entry point resolves through ../<id> and fails without."""
    found = set()
    for path in list(skill_dir.rglob("*.sh")) + list(skill_dir.rglob("*.py")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for match in LOOKUP.finditer(text):
            window = text[max(0, match.start() - 200): match.end() + 500]
            if FAILING.search(window):
                found.add(match.group(1))
    return found


class RequiresMatchRuntimeLookups(unittest.TestCase):
    def test_every_hard_sibling_lookup_is_declared(self):
        by_id = {s["id"]: s for s in skills()}
        problems = []
        for skill in skills():
            if not skill["id"].startswith("cubesandbox-"):
                continue
            declared = set(skill.get("requires") or [])
            for other in hard_lookups(REPO / skill["source"]):
                if other in by_id and other not in declared:
                    problems.append(f"{skill['id']} resolves ../{other} but declares no requires")
        self.assertEqual(problems, [])

    def test_declared_requires_exist(self):
        ids = {s["id"] for s in skills()}
        dangling = [(s["id"], r) for s in skills() for r in (s.get("requires") or []) if r not in ids]
        self.assertEqual(dangling, [])

    def test_the_two_shared_executors_are_declared(self):
        by_id = {s["id"]: s for s in skills()}
        self.assertIn("cubesandbox-lifecycle-bench", by_id["cubesandbox-clone-bench"].get("requires") or [])
        self.assertIn("cubesandbox-bench-protocol", by_id["cubesandbox-lifecycle-bench"].get("requires") or [])
        self.assertIn("cubesandbox-deployment", by_id["cubesandbox-deployment-verify"].get("requires") or [])


if __name__ == "__main__":
    unittest.main()
