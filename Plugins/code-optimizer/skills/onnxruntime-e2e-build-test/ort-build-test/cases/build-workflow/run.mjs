import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const skill = fileURLToPath(new URL('../../', import.meta.url));
const results = fileURLToPath(new URL('./results/', import.meta.url));
mkdirSync(results, { recursive: true });
const report = join(results, 'result.json');
writeFileSync(report, JSON.stringify({ success: false }) + '\n');

const source = readFileSync(join(skill, 'SKILL.md'), 'utf8').replaceAll('\r\n', '\n');
const frontmatter = source.match(/^---\n([\s\S]+?)\n---\n/)?.[1];
assert.match(frontmatter ?? '', /^name: ort-build-test$/m);
assert.match(frontmatter, /^description:\s*\S.+$/m);
for (const [, reference] of source.matchAll(/\]\((references\/[^)]+)\)/g)) {
  assert.ok(readFileSync(join(skill, reference), 'utf8').trim());
}
const workflow = [...source.matchAll(/```bash\n([\s\S]*?)\n```/g)]
  .map(([, snippet]) => snippet)
  .find((snippet) => snippet.includes('run_stage configure'));
assert.ok(workflow, 'missing phased build example');

const sandbox = mkdtempSync(join(results, 'workflow-'));
const stub = [
  'python() {',
  '  [[ "$1 $2 $3 $4 $5" == "tools/ci_build/build.py --config Release --build_dir .work/ort-build" ]] || return 99',
  '  printf "%s %s\\n" "$RUN" "$6"',
  '  if [[ "$RUN:$6" == "first:--build" ]]; then return 23; fi',
  '}',
].join('\n');
function run(attempt, expectedStatus) {
  const result = spawnSync(process.env.BASH_PATH ?? 'bash', [], {
    cwd: sandbox,
    env: { ...process.env, RUN: attempt },
    input: stub + '\n' + workflow + '\n',
    encoding: 'utf8',
  });
  if (result.error) throw result.error;
  assert.equal(result.status, expectedStatus, result.stderr);
}

const logs = join(sandbox, '.work', 'ort-logs');
const readLog = (attempt, file) => readFileSync(join(logs, attempt, file), 'utf8');
run('first', 23);
const [failed] = readdirSync(logs);
assert.deepEqual(readdirSync(join(logs, failed)).sort(), ['build.log', 'configure.log', 'status.txt']);
assert.equal(readLog(failed, 'status.txt'), 'configure 0\nbuild 23\n');
run('retry', 0);
const attempts = readdirSync(logs);
assert.equal(attempts.length, 2);
const retry = attempts.find((attempt) => attempt !== failed);
assert.equal(readLog(failed, 'build.log'), 'first --build\n');
assert.equal(readLog(failed, 'status.txt'), 'configure 0\nbuild 23\n');
assert.equal(readLog(retry, 'status.txt'), 'configure 0\nbuild 0\ntest 0\n');
assert.equal(readLog(retry, 'test.log'), 'retry --test\n');
writeFileSync(report, JSON.stringify({ success: true }) + '\n');
