"""Check the installed 4+1 skill's public invocation and report outline."""

import json
from pathlib import Path
import re
import sys
import unittest


SKILL = Path(__file__).resolve().parents[2]
NAME = "kpbot-4plus1-architecture"


class ReportContractTest(unittest.TestCase):
    def test_public_entrypoint(self):
        document = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        frontmatter = document.split("---\n", 2)[1]
        self.assertEqual(SKILL.name, NAME)
        self.assertIn("name: " + NAME, frontmatter.splitlines())
        metadata = (SKILL / "agents" / "openai.yaml").read_text(encoding="utf-8")
        prompt = next((line for line in metadata.splitlines()
                       if line.lstrip().startswith("default_prompt:")), "")
        invocations = re.findall(r"\$([A-Za-z0-9_-]+)", prompt)
        self.assertIn(NAME, invocations, "Default prompt must invoke $" + NAME)
        self.assertNotIn("4plus1-architecture", invocations, "Default prompt contains the old skill name")

    def test_numbered_views(self):
        document = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        headings = re.findall(r"^### (\d+)\. (.+)$", document, re.MULTILINE)
        views = ["Use cases and scenarios", "Logical view", "Process view",
                 "Development view", "Physical view"]
        self.assertEqual(len(headings), len(views))
        for index, (number, title) in enumerate(headings):
            self.assertEqual(number, str(index + 1))
            self.assertTrue(title.startswith(views[index]), title)


if __name__ == "__main__":
    success = unittest.main(exit=False).result.wasSuccessful()
    results = Path("results")
    results.mkdir(exist_ok=True)
    (results / "result.json").write_text(json.dumps({"success": success}) + "\n", encoding="utf-8")
    sys.exit(0 if success else 1)
