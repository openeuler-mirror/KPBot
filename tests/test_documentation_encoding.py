"""Publication documentation must remain readable after cross-shell edits."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]


class DocumentationEncodingTests(unittest.TestCase):
    def test_readme_and_docs_are_utf8_without_replacement_artifacts(self):
        paths = [ROOT / 'README.md', ROOT / 'INSTALL.md', *sorted((ROOT / 'docs').rglob('*.md'))]
        for path in paths:
            with self.subTest(path=path.relative_to(ROOT)):
                content = path.read_text(encoding='utf-8')
                self.assertNotIn('\ufffd', content, 'Unicode replacement character in documentation')
                self.assertIsNone(re.search(r'\?{2,}', content), 'Repeated literal question marks may indicate lost text')

    def test_installation_docs_preserve_chinese_meaning_and_readme_delegation(self):
        readme = (ROOT / 'README.md').read_text(encoding='utf-8')
        self.assertIn('(INSTALL.md)', readme)
        self.assertIn('Codex 指南', readme)
        install_md = (ROOT / 'INSTALL.md').read_text(encoding='utf-8')
        for fragment in ('Codex 指南', 'DSH 指南',
                         'Windows PowerShell 5.1 或 PowerShell 7',
                         '~/.config/opencode/skills/',
                         '.opencode/kpbot-manifest.json',
                         '${DSH_HOME:-~/.dsh}/skills/',
                         '声明式集合替换'):
            self.assertIn(fragment, install_md)


if __name__ == '__main__':
    unittest.main()
