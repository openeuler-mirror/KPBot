"""No overlay may exist for a skill the platform does not install.

An overlay under ``<plugin>/opencode/<skill>/`` for a skill listed in that
package's ``opencode.exclude`` is never merged: install.sh and install.ps1 skip
excluded skills entirely, so the file is dead code that silently drifts from the
main source. Such overlays are deleted rather than maintained
(docs/overlay-convergence.md, dead-code rows).
"""

import json
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def opencode_excluded():
    """[(plugin source dir, skill id)] for every skill opencode does not install."""
    packages = json.loads((REPO / "catalog" / "packages.json").read_text(encoding="utf-8"))["packages"]
    out = []
    for package in packages.values():
        excluded = ((package.get("skills") or {}).get("exclude") or {}).get("opencode") or []
        for skill_id in excluded:
            out.append((package["source"].strip("/"), skill_id))
    return sorted(out)


class OverlayDeadCode(unittest.TestCase):
    def test_excluded_skills_are_listed(self):
        # guards the fixture below: an empty or reshaped exclude list must not pass silently
        ids = {skill_id for _, skill_id in opencode_excluded()}
        self.assertLessEqual({"drive-claude-optimize-pipeline", "batch-drive-optimize-pipeline",
                              "multimedia-code-optimizer"}, ids)

    def test_no_overlay_for_skills_opencode_excludes(self):
        left = [f"{plugin}/opencode/{skill_id}" for plugin, skill_id in opencode_excluded()
                if (REPO / plugin / "opencode" / skill_id).exists()]
        self.assertEqual(left, [])

    def test_the_two_pipeline_overlays_are_gone(self):
        for skill_id in ("batch-drive-optimize-pipeline", "drive-claude-optimize-pipeline"):
            overlay = REPO / "Plugins" / "code-optimizer" / "opencode" / skill_id
            self.assertFalse(overlay.exists(), skill_id)


if __name__ == "__main__":
    unittest.main()
