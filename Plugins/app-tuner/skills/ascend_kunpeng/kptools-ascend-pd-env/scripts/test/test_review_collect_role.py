"""Test fixed endpoint, archive-like names, and split outcomes with a Docker stub."""
import json
import os
import pathlib
import shutil
import socket
import subprocess
import tempfile
import unittest

SKILL = pathlib.Path(__file__).resolve().parents[2]
# Since PR14 collect-environment is a sibling of this skill. The source file is
# read from the source tree; the temp layout mirrors the install tree, where both
# skills are siblings under one root, so CHILD is relative to that root.
CHILD_SRC = SKILL.parent / 'collect-environment' / 'scripts' / 'collect_role.sh'
CHILD = pathlib.Path('collect-environment/scripts/collect_role.sh')
CONTAINER_ID = 'a' * 64
SECOND_ID = 'b' * 64


class CollectRole(unittest.TestCase):
    def test_one_verified_endpoint_and_partial_results(self):
        with tempfile.TemporaryDirectory(prefix='pdenv-collect-') as tmp:
            root = pathlib.Path(tmp)
            wrapper = root / CHILD
            wrapper.parent.mkdir(parents=True)
            shutil.copyfile(str(CHILD_SRC), str(wrapper))
            scripts = root / 'kptools-ascend-pd-env' / 'scripts'
            scripts.mkdir(parents=True)
            (root / 'docker').write_text(
                '#!/bin/bash\nset -eu\n'
                'test -z "${DOCKER_CONTEXT+x}"\n'
                'test "$DOCKER_HOST" = "$EXPECTED_ENDPOINT"\n'
                'printf "%s\\n" "$*" >> "$LOG"\n'
                'case "$1" in\n'
                'info) printf "%s\\n" "$MOCK_NODE" ;;\n'
                'container) name="${@: -1}"; [ "$name" != missing ] || exit 42; '
                'printf "%s /%s\\n" "$MOCK_ID" "${MOCK_NAME:-$name}" ;;\n'
                'version) printf "test\\n" ;;\n'
                '*) exit 1 ;;\n'
                'esac\n', encoding='utf-8')
            (root / 'docker').chmod(0o700)
            (scripts / 'discover.sh').write_text('docker version\n', encoding='utf-8')
            (scripts / 'collect.sh').write_text(
                'set -eu\n'
                'test "$1" = "$MOCK_ID"\n'
                'test "$DOCKER_HOST" = "$EXPECTED_ENDPOINT"\n'
                'mkdir -p "$5/采集"\n'
                'printf "%s\\n" "$3" > "$5/采集/SUMMARY.txt"\n'
                'if [ "$3" = D ]; then touch leftover; exit 130; fi\n'
                'touch "$5/采集.tar.gz"\n', encoding='utf-8')
            endpoint, log = root / 'd.sock', root / 'calls'
            env = dict(os.environ, PATH=str(root) + ':' + os.environ['PATH'], TMPDIR=str(root),
                       DOCKER_HOST='tcp://unrelated:2375', DOCKER_CONTEXT='remote',
                       EXPECTED_ENDPOINT='unix://' + str(endpoint), LOG=str(log))
            with socket.socket(socket.AF_UNIX) as server, socket.socket(socket.AF_UNIX) as other:
                server.bind(str(endpoint))
                second = root / 'p.sock'
                other.bind(str(second))
                def run(node, name, role, out, sock=endpoint, mock_node='node-fixture',
                        ident=CONTAINER_ID, inspected_name=''):
                    test_env = dict(env, EXPECTED_ENDPOINT='unix://' + str(sock),
                                    MOCK_NODE=mock_node, MOCK_ID=ident, MOCK_NAME=inspected_name)
                    return subprocess.run(['bash', str(wrapper), str(sock), node, name, role, out],
                                          cwd=str(root), env=test_env, stdout=subprocess.PIPE,
                                          stderr=subprocess.PIPE, encoding='utf-8')
                rejected = run('wrong-node', 'other', 'P', 'no-out')
                self.assertEqual(rejected.returncode, 2)
                self.assertEqual(log.read_text().splitlines(), ["info --format {{.Name}}"])
                p = run('node-fixture', 'vllm-p.tgz', 'P', 'p-out')
                d = run('node-fixture', 'vllm-d', 'D', 'd-out')
                first = run('node-fixture', 'engine.tar.gz', 'P', 'first')
                second_result = run('node-two', 'engine.tar.gz', 'P', 'second',
                                    second, 'node-two', SECOND_ID)
                missing = run('node-fixture', 'missing', 'P', 'missing-out')
                wrong = run('node-fixture', CONTAINER_ID[:12], 'P', 'wrong-out',
                            inspected_name='another-container')
                hex_name = run('node-fixture', CONTAINER_ID[:12], 'P', 'hex-out')
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn('vllm-p.tgz (' + CONTAINER_ID + ')', p.stdout)
            self.assertEqual(d.returncode, 130, d.stderr)
            self.assertNotIn('rmdir', d.stderr)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertIn('engine.tar.gz (' + CONTAINER_ID + ')', first.stdout)
            self.assertEqual(second_result.returncode, 0, second_result.stderr)
            self.assertIn('engine.tar.gz (' + SECOND_ID + ')', second_result.stdout)
            self.assertEqual(missing.returncode, 1, missing.stderr)
            self.assertFalse((root / 'missing-out').exists())
            self.assertEqual(wrong.returncode, 1, wrong.stderr)
            self.assertIn('Container name mismatch:', wrong.stderr)
            self.assertFalse((root / 'wrong-out').exists())
            self.assertEqual(hex_name.returncode, 0, hex_name.stderr)
            self.assertTrue((root / 'hex-out/采集.tar.gz').exists())
            self.assertTrue((root / 'p-out/采集.tar.gz').exists())
            self.assertTrue((root / 'd-out/采集/SUMMARY.txt').exists())
            self.assertFalse((root / 'd-out/采集.tar.gz').exists())
            fixture = CHILD_SRC.parent.parent / 'evals/fixtures/partial-collection.json'
            with fixture.open(encoding='utf-8') as stream:
                outcomes = json.load(stream)
            self.assertEqual((outcomes['P']['exit_code'], outcomes['D']['exit_code']), (0, 130))
            self.assertTrue(outcomes['D']['never_started'])


if __name__ == '__main__':
    unittest.main()
