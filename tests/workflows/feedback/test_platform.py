"""Install into disposable projects and exercise installed diagnostic helpers."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[3]
if str(REPO / 'tools') not in sys.path:
    sys.path.insert(0, str(REPO / 'tools'))
import catalog_select
TESTS = Path(__file__).resolve().parent
REQUIRED = [
    'prompts/stage.design-experiment.md',
    'prompts/stage.validate-experiment.md',
    'references/experiment-contract.md',
    'scripts/experiment_record.py',
    'scripts/experiment_feedback.py',
    '../verify-optimization/references/repeated-measurement.md',
    '../verify-optimization/scripts/summarize_repeats.py',
    '../verify-optimization/cases/repeated-measurement-contract/run.py',
    '../verify-optimization/cases/repeated-measurement-contract/test_repeated_measurement.py',
]

# Explicit module list prevents recursively loading this installation test.
INSTALLED_RUNNER = r'''
import json
from pathlib import Path
import sys
import unittest
import experiment_record
import experiment_feedback
sys.path.insert(0, sys.argv[2])
import test_record
import test_feedback
expected = Path(sys.argv[1]).resolve()
origins = {}
for module, tests in ((experiment_record, test_record),
                      (experiment_feedback, test_feedback)):
    origin = Path(module.__file__).resolve()
    if origin != expected / (module.__name__ + '.py'):
        raise RuntimeError(f'installed runner origin guard failed: {origin}, expected {expected}')
    if tests.SCRIPT.resolve() != origin:
        raise RuntimeError(f'installed runner CLI guard failed: {tests.SCRIPT}, expected {origin}')
    origins[module.__name__] = str(origin)
print('Installed helper origins: ' + json.dumps(origins), flush=True)
suite = unittest.defaultTestLoader.loadTestsFromNames(['test_record', 'test_feedback'])
if suite.countTestCases() == 0:
    raise RuntimeError('installed runner empty guard failed: no tests discovered')
result = unittest.TextTestRunner(verbosity=2).run(suite)
sys.exit(not result.wasSuccessful())
'''


class PlatformTests(unittest.TestCase):
    def test_installed_runner_guards_with_pythonoptimize(self):
        for guard in ('origin', 'CLI', 'empty'):
            with self.subTest(guard=guard), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                for name in ('record', 'feedback'):
                    (root / f'experiment_{name}.py').write_text('', encoding='utf-8')
                    cli = root / (f'experiment_{name}.py' if guard != 'CLI' else 'wrong.py')
                    (root / f'test_{name}.py').write_text(
                        f'from pathlib import Path\nSCRIPT = Path({str(cli)!r})\n',
                        encoding='utf-8',
                    )
                expected = root / 'wrong' if guard == 'origin' else root
                result = subprocess.run(
                    [sys.executable, '-c', INSTALLED_RUNNER, str(expected), str(root)],
                    cwd=root,
                    env=dict(os.environ, PYTHONPATH=str(root), PYTHONOPTIMIZE='1',
                             PYTHONDONTWRITEBYTECODE='1'),
                    capture_output=True, text=True, check=False,
                )
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(f'installed runner {guard} guard failed', result.stderr)

    def test_installed_helpers(self):
        for tool in ('claude', 'opencode'):
            with self.subTest(tool=tool), tempfile.TemporaryDirectory(
                prefix=f'kpbot-feedback-{tool}-'
            ) as temporary:
                project = Path(temporary)
                installed = project / f'.{tool}' / 'skills' / 'kpbot-code-optimizer'
                subprocess.run(
                    ['bash', str(REPO / 'install.sh'), 'project', tool, str(project)],
                    check=True, capture_output=True, text=True,
                )
                for relative in REQUIRED:
                    self.assertTrue((installed / relative).is_file(), relative)
                case = installed.parent / 'verify-optimization/cases/repeated-measurement-contract'
                run = subprocess.run([sys.executable, '-B', '-S', str(case / 'run.py')],
                                     cwd=project, capture_output=True, text=True)
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                import json
                report = json.loads((case / 'results/result.json').read_text(encoding='utf-8'))
                self.assertTrue(report['success'])
                # The main source is wherever the catalog says: prepare-project,
                # verify-optimization and kpbot-code-optimizer live under skills/workflows/.
                # OpenCode overlays were converged into install-time rendering (tools/render_skills.py).
                catalog = catalog_select.read_catalog(REPO, use_cache=True)[0]
                main_source = {s['id']: REPO / s['source'] / 'SKILL.md' for s in catalog}
                if tool == 'opencode':
                    sys.path.insert(0, str(REPO / 'tools'))
                    import render_skills as rs
                    opencode_platform = rs.load_platforms(['opencode'])['opencode']
                for name in ('prepare-project', 'verify-optimization', 'kpbot-code-optimizer'):
                    source = main_source[name]
                    if tool == 'opencode':
                        text = source.read_bytes().decode('utf-8')
                        expected_bytes = rs.render_skill_md(text, opencode_platform, rs.is_internal(source.parent)).encode('utf-8')
                    else:
                        expected_bytes = source.read_bytes()
                    self.assertEqual((installed.parent / name / 'SKILL.md').read_bytes(), expected_bytes)
                scripts = installed / 'scripts' 
                env = dict(os.environ, PYTHONPATH=str(scripts), PYTHONDONTWRITEBYTECODE='1')
                try:
                    result = subprocess.run(
                        [sys.executable, '-c', INSTALLED_RUNNER, str(scripts), str(TESTS)],
                        cwd=project, env=env, check=True, capture_output=True, text=True,
                    )
                except subprocess.CalledProcessError as error:
                    self.fail(f'{tool} installed suite failed:\n{error.stdout}\n{error.stderr}')
                print(f'\n{tool}: {result.stdout.strip()}\n{result.stderr.strip()}', flush=True)


if __name__ == '__main__':
    unittest.main()
