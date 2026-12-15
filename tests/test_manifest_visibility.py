"""Every skill.yaml states whether the skill is user-facing or internal.

`visibility` decides whether the renderer injects each platform's hiding
fields, so a manifest without it is treated as public without saying so. The
renderer has always treated every skill that is not marked `internal` as
public; the manifests now record that instead of leaving it implied, and this
test keeps a new skill from shipping with the field missing.

The value is not inferred from the skill body: a skill is `internal` only when
it was deliberately marked so (the flattened sub-skills), and `public`
otherwise.
"""

import unittest
from pathlib import Path

import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
from build_catalog import top_level_yaml  # noqa: E402

VISIBILITIES = {"public", "internal"}


def manifests():
    return sorted(p for p in REPO.glob("Plugins/**/skill.yaml") if "node_modules" not in p.parts)


class ManifestVisibility(unittest.TestCase):
    def test_every_manifest_declares_visibility(self):
        missing = [p.parent.name for p in manifests() if top_level_yaml(p).get("visibility") not in VISIBILITIES]
        self.assertEqual(missing, [])

    def test_internal_skills_point_to_a_parent(self):
        orphans = [p.parent.name for p in manifests()
                   if top_level_yaml(p).get("visibility") == "internal" and not top_level_yaml(p).get("parent")]
        self.assertEqual(orphans, [])


if __name__ == "__main__":
    unittest.main()
