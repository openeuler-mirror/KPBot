"""A skill that cannot run without a sibling must declare it in requires.

Several cubesandbox skills resolve a shared executor through a relative path
(`$SKILL_DIR/../cubesandbox-lifecycle-bench`) and exit when it is missing. The
installers copy skills one directory at a time, so a user who installs only the
dependent skill gets a script that fails. `requires` is how a manifest states the
dependency; this test finds the relative lookups that have no matching entry.

The check is deliberately narrow: it looks for a path that resolves to a sibling
skill directory (`../<skill-id>`, `"$(cd "${SKILL_DIR}/.." && pwd)"/<skill-id>` or
`Path(__file__).resolve().parent.parent / "<skill-id>"`) in a shell or Python entry
point together with a failure exit nearby. Prose that mentions
another skill, and orchestration where one skill calls others it can run without,
do not count.
"""

import json
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
import sys
if str(REPO / "tools") not in sys.path:
    sys.path.insert(0, str(REPO / "tools"))
import catalog_select
# Three ways an entry point names a sibling skill directory. All of them resolve to
# "<skills root>/<name>". Matching only the literal "../<name>" spelling is what let
# four skills that resolve a sibling go unseen.
LOOKUPS = (
    # ../<name>
    re.compile(r"\.\./([a-z][a-z0-9-]+)"),
    # "$(cd "${SKILL_DIR}/.." && pwd)"/<name>, with or without the closing quote
    re.compile(r"pwd\)\W{0,3}([a-z][a-z0-9-]+)"),
    # Path(__file__).resolve().parent.parent[.parent] / "<name>[/<sub path>]"
    re.compile(r"parent(?:\.parent)+\s*/\s*[\x22']([a-z][a-z0-9-]+)(?:/[^\s\x22']*)?[\x22']"),  # \x22 is a double quote
)
FAILING = re.compile(r"exit [1-9]|sys\.exit\([1-9]|raise \w+|BenchError", re.M)


def skills():
    return catalog_select.read_catalog(REPO, use_cache=True)[0]


def hard_lookups(skill_dir, known=()):
    """Skill ids that a run-time entry point resolves as a sibling and fails without.

    Only scripts/ and the skill's own entry points count. cases/ and tests/ are
    contract suites that read sibling SKILL.md files to check them, which is a
    test-time coupling and not something a user who installs this skill needs.
    A path counts only when it resolves to the name of an existing skill, so a
    shared library directory that is not a skill is not mistaken for one.
    """
    found = set()
    excluded = {"cases", "tests", "references", "evals", "__pycache__"}
    for path in list(skill_dir.rglob("*.sh")) + list(skill_dir.rglob("*.py")):
        if excluded & set(path.relative_to(skill_dir).parts):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for pattern in LOOKUPS:
            for match in pattern.finditer(text):
                name = match.group(1)
                if known and name not in known:
                    continue
                # The lookup is usually an assignment near the top of the script; the check that
                # exits when the sibling is missing comes up to a kilobyte later.
                window = text[max(0, match.start() - 200): match.end() + 1000]
                if FAILING.search(window):
                    found.add(name)
    return found

class RequiresMatchRuntimeLookups(unittest.TestCase):
    def test_every_hard_sibling_lookup_is_declared(self):
        by_id = {s["id"]: s for s in skills()}
        problems = []
        for skill in skills():
            if not skill["id"].startswith("cubesandbox-"):
                continue
            declared = set(skill.get("requires") or [])
            for other in hard_lookups(REPO / skill["source"], by_id):
                if other in by_id and other not in declared:
                    problems.append(f"{skill['id']} resolves sibling {other} but declares no requires")
        self.assertEqual(problems, [])

    def test_declared_requires_exist(self):
        ids = {s["id"] for s in skills()}
        dangling = [(s["id"], r) for s in skills() for r in (s.get("requires") or []) if r not in ids]
        self.assertEqual(dangling, [])

    def test_requires_graph_is_acyclic(self):
        # a consumer that resolves dependencies by topological order must not loop
        by_id = {s["id"]: s.get("requires") or [] for s in skills()}
        state = {}

        def visit(node, trail):
            if state.get(node) == 1:
                raise AssertionError("requires cycle: " + " -> ".join(trail + [node]))
            if state.get(node) == 2:
                return
            state[node] = 1
            for dep in by_id.get(node, []):
                visit(dep, trail + [node])
            state[node] = 2

        for skill in by_id:
            visit(skill, [])

    def test_the_two_shared_executors_are_declared(self):
        by_id = {s["id"]: s for s in skills()}
        self.assertIn("cubesandbox-lifecycle-bench", by_id["cubesandbox-clone-bench"].get("requires") or [])
        self.assertIn("cubesandbox-bench-protocol", by_id["cubesandbox-lifecycle-bench"].get("requires") or [])
        self.assertIn("cubesandbox-deployment", by_id["cubesandbox-deployment-verify"].get("requires") or [])


if __name__ == "__main__":
    unittest.main()
