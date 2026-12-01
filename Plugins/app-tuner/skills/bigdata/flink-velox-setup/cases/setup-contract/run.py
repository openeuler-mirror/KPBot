#!/usr/bin/env python3
"""setup-contract — tier-A case for flink-velox-setup.

Drives scripts/setup.py as a child process against a stub skill tree laid out
in a scratch directory (SETUP_SKILLS_ROOT carries it): a stub flink-velox-env-check
prints the layer-1 contract with per-round switches (all green / any check or
group failing / a check skill missing / lib holding the native, GlutenFlink or
an incomplete set / plain garbage), four stub install skills and the two stub
downstream skills record the argv and the locator env they were invoked with and
exit as configured — nothing from the real machine is in play, and every stub is
a child of the child. One test reads the real source tree only (paths, nothing
executed).

Pins: plan translates the diagnosis gaps into the exact chain — repairs first
(build-env-prepare for the build-side groups, runtime-install for the flink group
and the nexmark check), stack-build for a GlutenFlink set not confirmed in lib
(e2e-verify only), the cluster switch to native last (a lib that is not the
native build, or a failing cluster check), every step carrying python3 + an
absolute path + apply --yes; all green on the native build is a zero-step chain
with ready and the downstream hand-off; plan executes nothing and writes nothing
(the install stubs never run, the project directory is untouched); apply without
--yes-chain is refused with zero subprocesses; apply --yes-chain executes in
order and re-diagnoses after every step (a stub round-2 all-green makes the
remaining gaps skip — the idempotent resume), and a step that does not advance
the diagnosis stops instead of looping; a failing step stops the run with
steps / changes kept and next_step pointing at the fix; the e2e-verify chain
rebuilds the GlutenFlink set and ends with the switch to native, and its
terminal hand-off carries both run-sql.sh sides plus changelog_diff; a missing
check skill is NOT VERIFIED (nothing guessed, nothing run); the --out guards
(outside the project / symlink / existing without --overwrite / a fifo even
with --overwrite, validated before anything runs); the constant key set of the
result, the diagnosis summary, the step entries and the aborted shape; the
locator pass-through (--flink-home / --nexmark-home / --repos-dir to the skills
that take them, nothing injected anywhere); and the hand-off commands running
exactly as printed (bash -c from another directory against the stub downstream).

Writes results/result.json; exit 0 iff all tests pass.
"""
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import textwrap
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True  # keep __pycache__ out of the case dir

CASE_DIR = Path(__file__).resolve().parent
ROOT = CASE_DIR.parents[1]  # skill root
SCRIPT = ROOT / 'scripts' / 'setup.py'
RESULTS = CASE_DIR / 'results'
SCRATCH = RESULTS / 'scratch'
BIGDATA = CASE_DIR.parents[2]  # the source-tree bigdata/ directory

KEY = 'flink_velox_setup_result'

RESULT_KEYS = {'success', 'command', 'for', 'ready', 'diagnosis', 'steps', 'changes',
               'next_step', 'error_message', 'checked_at'}
DIAGNOSIS_KEYS = {'goal', 'success', 'groups', 'missing', 'next_step'}
STEP_KEYS = {'skill', 'command', 'why', 'status', 'exit', 'summary'}

FAMILY_CHECKS = (
    ('build_env', 'toolchain', 'flink-velox-toolchain-check'),
    ('build_env', 'build-tools', 'flink-velox-build-tools-check'),
    ('build_env', 'cpp-deps', 'flink-velox-cpp-deps-check'),
    ('repos', 'source-repos', 'flink-velox-source-repos-check'),
    ('java', 'jdk', 'flink-velox-jdk-check'),
    ('flink', 'flink-dist', 'flink-velox-flink-dist-check'),
    ('lib', 'lib-state', 'flink-velox-lib-state-check'),
    ('cluster', 'cluster', 'flink-velox-cluster-check'),
    ('cluster', 'nexmark', 'flink-velox-nexmark-check'),
)

ENV_CHECK_STUB = textwrap.dedent('''\
    #!/usr/bin/env python3
    # tier-A stub for flink-velox-env-check: prints the layer-1 contract with
    # per-round switches; the round is this stub's own invocation count.
    import json
    import os
    import subprocess
    import sys
    import time

    CHECKS = CHECKS_PLACEHOLDER
    GROUPS = ('build_env', 'repos', 'java', 'flink', 'lib', 'cluster')

    log = os.environ.get('SETUP_STUB_LOG')
    round_no = 1
    if log and os.path.exists(log):
        with open(log, encoding='utf-8') as fh:
            round_no = sum(1 for ln in fh if ln.strip() and json.loads(ln)['stub'] == 'env-check') + 1
    if log:
        with open(log, 'a', encoding='utf-8') as fh:
            fh.write(json.dumps({'stub': 'env-check', 'argv': sys.argv[1:],
                                 'FLINK_HOME': os.environ.get('FLINK_HOME'),
                                 'NEXMARK_HOME': os.environ.get('NEXMARK_HOME'),
                                 'GFV_REPOS_DIR': os.environ.get('GFV_REPOS_DIR')}) + '\\n')

    goal = 'native'
    args = sys.argv[1:]
    if '--goal' in args:
        goal = args[args.index('--goal') + 1]

    spec = os.environ.get('SETUP_STUB_ROUND%d' % round_no) or os.environ.get('SETUP_STUB_ROUND1', 'all-green')
    tokens = [t.strip() for t in spec.split(',') if t.strip()]
    if 'garbage' in tokens:
        sys.stdout.write('stub env-check: not json at all\\n')
        sys.exit(3)
    if 'refuse' in tokens:
        sys.stderr.write('env_check.py: --flink-home /fh has no bin/flink — an explicit home is '
                         'the only target, fix the path or leave the checks to its own discovery\\n')
        sys.exit(2)
    if 'hang-grandchild' in tokens:
        grandchild = subprocess.Popen(['sleep', '999'])
        if log:
            with open(log, 'a', encoding='utf-8') as fh:
                fh.write(json.dumps({'stub': 'env-check-grandchild', 'pid': grandchild.pid}) + '\\n')
        time.sleep(999)
    lib_token = next((t[4:] for t in tokens if t.startswith('lib=')), 'native')
    missing_skills = {t[len('missing:'):] for t in tokens if t.startswith('missing:')}
    fail_names = {t[5:] for t in tokens if t.startswith('fail:')}
    fail_groups = {t[len('fail-group:'):] for t in tokens if t.startswith('fail-group:')}

    groups = []
    for g in GROUPS:
        checks = []
        for group, name, skill in CHECKS:
            if group != g:
                continue
            if goal == 'native' and group in ('build_env', 'repos'):
                status, detail, nxt = 'disabled', 'goal=native does not need it', ''
            else:
                status, detail, nxt = 'ok', '%s ok (stub)' % name, 'ready: %s (stub)' % name
                if name == 'flink-dist' and os.environ.get('SETUP_STUB_FLINK_DIST_DETAIL'):
                    detail = nxt = os.environ['SETUP_STUB_FLINK_DIST_DETAIL']
                # the real checks' warn shapes: lib-state with duplicate jars (its build
                # verdict still reported as the structured build field unless the
                # legacy switch is on — an env-check older than that field), flink-dist
                # without a conf file (detail rewritten to 'warning: ...' by env-check,
                # the check's own 'ready: Flink <v> at <path>' kept in next_step)
                if name == 'flink-dist' and 'warn:flink-dist' in tokens:
                    status, detail, nxt = 'warn', ('warning: conf: neither conf/config.yaml nor '
                                                   'conf/flink-conf.yaml exists'), \
                        'ready: Flink 1.19.2 at %s (warnings above)' % os.environ.get('SETUP_STUB_FLINK_HOME', '/opt/flink')
                if skill in missing_skills:
                    status = 'missing'
                    detail = '%s is not installed next to this skill' % skill
                    nxt = 'install the missing check skill(s) (%s), then rerun' % skill
                elif name in fail_names or group in fail_groups:
                    status = 'fail'
                    detail = '%s: stub gap' % name
                    nxt = '%s stub work order' % name
                if name == 'lib-state':
                    if lib_token == 'gfv':
                        status, detail = 'ok', 'ready: lib holds the gfv build'
                        nxt = detail
                    elif lib_token == 'native':
                        status, detail = 'ok', 'ready: lib holds the native build'
                        nxt = detail
                    elif lib_token == 'partial':
                        status, detail = 'fail', 'an incomplete GlutenFlink set is in lib (stub)'
                        nxt = 'deploy the complete GlutenFlink build into lib (stub work order)'
            if name == 'lib-state' and 'warn:lib-state' in tokens:
                # duplicate jars: the check warns, and (unless the legacy switch is on)
                # still reports the build it judged as the structured field
                status, detail, nxt = 'warn', ('warning: duplicates: several versions of guava in lib: '
                                               'guava-31.1-jre.jar, guava-33.4.0-jre.jar — remove the stale '
                                               'ones and restart the cluster'), \
                    'remove the stale duplicate jars (guava) and restart the cluster (a restart needs ' \
                    'the user consent), then rerun'
            build = None  # the structured verdict only lib-state reports, as the real check does
            if name == 'lib-state' and not os.environ.get('SETUP_STUB_LEGACY_NO_BUILD'):
                build = ('native' if lib_token == 'native' else 'gfv' if lib_token == 'gfv'
                         else 'partial' if lib_token == 'partial' else None)
            checks.append({'name': name, 'skill': skill, 'status': status,
                           'success': None if status == 'disabled' else status not in ('fail', 'missing'),
                           'detail': detail, 'missing': [], 'next_step': nxt, 'build': build})
        groups.append({'name': g, 'checks': checks})

    flat = [c for g in groups for c in g['checks']]
    fails = [c for c in flat if c['status'] == 'fail']
    miss = [c for c in flat if c['status'] == 'missing']
    result = {'success': not fails and not miss,
              'checked_at': '2026-11-26T00:00:00+08:00',
              'command': 'plan', 'goal': goal,
              'flink_home': None, 'nexmark_home': None, 'repos_dir': None, 'timeout': 120,
              'groups': groups,
              'missing': ['%s: %s' % (c['name'], c['detail']) for c in fails],
              'next_step': ('install the missing check skill(s) (%s), then rerun'
                            % ', '.join(c['skill'] for c in miss)) if miss else
                           (fails[0]['next_step'] if fails else
                            'goal %s is ready: all checks pass' % goal),
              'error_message': ('%d check(s) failing' % len(fails)) if fails else ''}
    print(json.dumps({'flink_velox_env_check_result': result}))
    sys.exit(1 if fails or miss else 0)
    ''').replace('CHECKS_PLACEHOLDER', repr(FAMILY_CHECKS))

INSTALL_STUB = '''\
#!/usr/bin/env python3
# tier-A stub for {skill}: records argv and the locator env it saw, prints a
# canned apply result, exits as configured — or, in hang-grandchild mode, spawns
# a sleep 999 first, records its pid and hangs (the timeout must take the whole
# process group down, grandchild included).
import json
import os
import subprocess
import sys
import time

SKILL = {skill!r}
TAG = {tag!r}

if TAG == 'switch' and sys.argv[1] == 'plan' and '--to' in sys.argv and sys.argv[sys.argv.index('--to') + 1] == 'gfv':
    # the backup probe setup asks before scheduling a rebuild: read-only, logged
    # under its own tag so it never counts as the switch step having run
    log = os.environ.get('SETUP_STUB_LOG')
    ok = os.environ.get('SETUP_STUB_SWITCH_BACKUP_OK') == '1'
    if log:
        with open(log, 'a', encoding='utf-8') as fh:
            fh.write(json.dumps({{'stub': 'switch-backup-probe', 'argv': sys.argv[1:]}}) + '\\n')
    # the real plan contract: success is True even when a step is refused — the
    # verdict is steps[].status, the reason that step's detail / fix
    jars = ({{'name': 'jars', 'status': 'todo', 'detail': 'move 18 jar(s) back from the backup into lib'}}
            if ok else {{'name': 'jars', 'status': 'blocked',
                        'detail': 'moving the backup back would still leave the GlutenFlink set incomplete '
                                  '(missing: gluten-flink-runtime; runtime dependencies: guava)',
                        'fix': 'deploy the complete GlutenFlink build into lib, or remove every gluten/velox '
                               'jar, then restart the cluster'}})
    print(json.dumps({{'flink_velox_cluster_switch_result': {{
        'success': True, 'command': 'plan', 'to': 'gfv', 'steps': [jars],
        'changes': [], 'next_step': ('stub: the backup restores the set' if ok else jars['fix']),
        'error_message': ''}}}}))
    sys.exit(0)
log = os.environ.get('SETUP_STUB_LOG')
if log:
    with open(log, 'a', encoding='utf-8') as fh:
        fh.write(json.dumps({{'stub': TAG, 'argv': sys.argv[1:],
                             'FLINK_HOME': os.environ.get('FLINK_HOME'),
                             'NEXMARK_HOME': os.environ.get('NEXMARK_HOME'),
                             'GFV_REPOS_DIR': os.environ.get('GFV_REPOS_DIR')}}) + '\\n')
if os.environ.get('SETUP_STUB_%s_MODE' % TAG.upper()) == 'hang-grandchild':
    grandchild = subprocess.Popen(['sleep', '999'])
    if log:
        with open(log, 'a', encoding='utf-8') as fh:
            fh.write(json.dumps({{'stub': TAG + '-grandchild', 'pid': grandchild.pid}}) + '\\n')
    time.sleep(999)
exit_code = int(os.environ.get('SETUP_STUB_%s_EXIT' % TAG.upper(), '0'))
ok = exit_code == 0
result = {{'success': ok, 'checked_at': '2026-11-26T00:00:00+08:00', 'command': 'apply',
          'steps': [{{'name': TAG + '-step', 'status': 'done' if ok else 'failed', 'detail': 'stub'}}],
          'changes': [{{'step': TAG + '-step', 'action': 'installed', 'detail': SKILL + ' stub change'}}],
          'next_step': os.environ.get('SETUP_STUB_%s_NEXT' % TAG.upper()) or
                       (SKILL + ' apply done (stub)' if ok else 'fix the stub failure, then rerun'),
          'error_message': '' if ok else 'stub failure (exit %d)' % exit_code}}
print(json.dumps({{'flink_velox_{key}_result': result}}))
sys.exit(exit_code)
'''

RUN_SQL_STUB = textwrap.dedent('''\
    #!/usr/bin/env bash
    # tier-A stub for flink-velox-e2e-verify's run-sql.sh: records argv and the
    # locator env it saw, prints the side-complete line, exits as configured.
    python3 - "$@" <<'PYEOF'
    import json, os, sys
    log = os.environ.get('SETUP_STUB_LOG')
    if log:
        with open(log, 'a', encoding='utf-8') as fh:
            fh.write(json.dumps({'stub': 'run-sql', 'argv': sys.argv[1:],
                                 'FLINK_HOME': os.environ.get('FLINK_HOME'),
                                 'NEXMARK_HOME': os.environ.get('NEXMARK_HOME'),
                                 'GFV_REPOS_DIR': os.environ.get('GFV_REPOS_DIR')}) + '\\n')
    PYEOF
    echo "side complete (stub)"
    exit "${SETUP_STUB_RUNSQL_EXIT:-0}"
    ''')

INSTALL_SKILLS = (
    ('flink-velox-build-env-prepare', 'flink-velox-install/flink-velox-build-env-prepare/scripts/build_env_prepare.py',
     'build_env_prepare', 'build-env'),
    ('flink-velox-runtime-install', 'flink-velox-install/flink-velox-runtime-install/scripts/runtime_install.py',
     'runtime_install', 'runtime'),
    ('flink-velox-stack-build', 'flink-velox-install/flink-velox-stack-build/scripts/stack_build.py',
     'stack_build', 'stack'),
    ('flink-velox-cluster-switch', 'flink-velox-install/flink-velox-cluster-switch/scripts/cluster_switch.py',
     'cluster_switch', 'switch'),
)


def proc_state(pid):
    """The /proc state letter of a pid, or None once it is gone (reaped)."""
    try:
        with open('/proc/%d/stat' % pid, encoding='utf-8') as fh:
            data = fh.read()
    except OSError:
        return None
    tail = data.rsplit(')', 1)[1].split()
    return tail[0] if tail else '?'


def kill_if_alive(pid):
    """A stub grandchild must never outlive the test, even when a fix regresses."""
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass


class SetupContractCase(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        shutil.rmtree(SCRATCH, ignore_errors=True)
        SCRATCH.mkdir(parents=True, exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        if RESULTS.exists():
            (RESULTS / 'result.json').write_text(
                json.dumps({'success': True, 'case': 'setup-contract'}, indent=2),
                encoding='utf-8')

    def setUp(self):
        self.base = SCRATCH / self.id().split('.')[-1]
        self.project = self.base / 'project'
        self.skills = self.base / 'skills'
        self.capture = self.base / 'argv.log'
        self.project.mkdir(parents=True, exist_ok=True)

    # --- the stub skill tree and the tool -------------------------------------
    def build_tree(self, drop=()):
        """The stub skills root: the source-tree shape the real bigdata/ has."""
        shutil.rmtree(self.skills, ignore_errors=True)  # a rebuild starts clean, drop included
        (self.skills / 'flink-velox-env' / 'flink-velox-env-check' / 'scripts').mkdir(parents=True)
        path = self.skills / 'flink-velox-env' / 'flink-velox-env-check' / 'scripts' / 'env_check.py'
        path.write_text(ENV_CHECK_STUB, encoding='utf-8')
        for skill, rel, key, tag in INSTALL_SKILLS:
            if skill in drop:
                continue
            target = self.skills.joinpath(*rel.split('/'))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(INSTALL_STUB.format(skill=skill, tag=tag, key=key), encoding='utf-8')
        for rel, key, tag in (('flink-velox-performance-verify/scripts/performance_verify.py',
                              'performance_verify', 'perf'),):
            target = self.skills.joinpath(*rel.split('/'))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(INSTALL_STUB.format(skill='flink-velox-performance-verify', tag=tag, key=key),
                              encoding='utf-8')
        for rel in ('flink-velox-e2e-verify/scripts/run-sql.sh',
                    'flink-velox-e2e-verify/scripts/changelog_diff.py'):
            target = self.skills.joinpath(*rel.split('/'))
            target.parent.mkdir(parents=True, exist_ok=True)
        run_sql = self.skills / 'flink-velox-e2e-verify' / 'scripts' / 'run-sql.sh'
        run_sql.write_text(RUN_SQL_STUB, encoding='utf-8')
        run_sql.chmod(0o755)
        (self.skills / 'flink-velox-e2e-verify' / 'scripts' / 'changelog_diff.py').write_text(
            INSTALL_STUB.format(skill='changelog-diff', tag='diff', key='changelog_diff'),
            encoding='utf-8')
        return self.skills

    def env(self, switches=None):
        e = {k: v for k, v in os.environ.items()
             if k not in ('FLINK_HOME', 'NEXMARK_HOME', 'GFV_REPOS_DIR',
                          'SETUP_SKILLS_ROOT') and not k.startswith('SETUP_STUB')}
        e['SETUP_SKILLS_ROOT'] = str(self.skills)
        e['SETUP_STUB_LOG'] = str(self.capture)
        e.update(switches or {})
        return e

    def run_tool(self, args, switches=None, cwd=None, as_json=True, timeout=120):
        call = [sys.executable, str(SCRIPT)] + (['--json'] if as_json else []) + args
        proc = subprocess.run(call, cwd=str(cwd or self.project), env=self.env(switches),
                              capture_output=True, text=True, timeout=timeout)
        payload = None
        if as_json:
            try:
                payload = json.loads(proc.stdout)
            except ValueError:
                pass
        return proc, payload

    PLAN = 'setup-plan.json'

    def approve(self, args, switches=None):
        """plan --out <record> with the stub in the given state, as the user runs it
        before apply; the stub round counter is reset after it, so apply's own
        diagnoses start from the state the plan saw (the machine did not change
        in between). Returns the plan record."""
        self.remove(self.project / self.PLAN)
        proc, payload = self.run_tool(['plan'] + list(args) + ['--out', self.PLAN], switches=switches)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        if self.capture.exists():
            self.capture.unlink()
        return payload[KEY]

    def remove(self, path):
        if path.exists() or path.is_symlink():
            path.unlink()

    def run_apply(self, args, switches=None, **kw):
        """approve(), then apply --yes-chain --plan <record> with the same arguments."""
        self.approve(args, switches)
        return self.run_tool(['apply', '--yes-chain', '--plan', self.PLAN] + list(args),
                             switches=switches, **kw)

    def calls(self, stub=None):
        if not self.capture.exists():
            return []
        entries = [json.loads(line) for line in
                   self.capture.read_text(encoding='utf-8').splitlines() if line.strip()]
        return [c for c in entries if stub is None or c['stub'] == stub]

    def status_of(self, r, name):
        return next(c['status'] for g in r['diagnosis']['groups'] for c in g['checks']
                    if c['name'] == name)

    def assert_gone(self, stub):
        """The grandchild a hung stub left behind is gone from /proc, or a
        zombie waiting to be reaped — the group kill took the whole session
        down; killing the direct child alone would have left it running."""
        gcpid = self.calls(stub)[0]['pid']
        self.addCleanup(kill_if_alive, gcpid)
        deadline = time.time() + 10
        state = proc_state(gcpid)
        while state not in (None, 'Z'):
            self.assertLess(time.time(), deadline,
                            'grandchild %d still alive (%s) after the group kill' % (gcpid, state))
            time.sleep(0.2)
            state = proc_state(gcpid)

    def stub_path(self, rel):
        return str((self.skills / rel).resolve())

    # --- 1: all green on the native build: zero-step chain, ready, hand-off ----
    def test_plan_performance_verify_all_green_is_zero_step_chain(self):
        self.build_tree()
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify'])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        r = payload[KEY]
        self.assertTrue(r['success'])
        self.assertTrue(r['ready'])
        self.assertEqual(r['command'], 'plan')
        self.assertEqual(r['for'], 'performance-verify')
        self.assertEqual(r['steps'], [])  # nothing between here and the goal
        self.assertEqual(r['error_message'], '')
        # the diagnosis is the layer's own view, summarized
        self.assertEqual(r['diagnosis']['goal'], 'native')
        self.assertTrue(r['diagnosis']['success'])
        self.assertEqual([g['name'] for g in r['diagnosis']['groups']],
                         ['build_env', 'repos', 'java', 'flink', 'lib', 'cluster'])
        # the hand-off: the downstream skill's own command, interpreter + absolute path
        perf = self.stub_path('flink-velox-performance-verify/scripts/performance_verify.py')
        self.assertEqual(r['next_step'],
                         'goal performance-verify is ready: run the benchmark: python3 %s run --yes' % perf)
        # only the diagnosis ran — no install skill, no downstream skill
        self.assertEqual([c['stub'] for c in self.calls()], ['env-check'])
        # the human report says READY and carries the same hand-off
        human, _ = self.run_tool(['plan', '--for', 'performance-verify'], as_json=False)
        self.assertEqual(human.returncode, 0)
        self.assertIn('READY: goal performance-verify', human.stdout)
        self.assertIn('next: goal performance-verify is ready', human.stdout)

    # --- 2: lib holds the GlutenFlink build -> the chain switches to native ----
    def test_plan_lib_gfv_switches_to_native(self):
        self.build_tree()
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify'],
                                      switches={'SETUP_STUB_ROUND1': 'all-green,lib=gfv'})
        self.assertEqual(proc.returncode, 0)
        r = payload[KEY]
        self.assertFalse(r['ready'])  # the native side cannot run on the GlutenFlink build
        self.assertEqual(len(r['steps']), 1)
        switch = r['steps'][0]
        switch_path = self.stub_path('flink-velox-install/flink-velox-cluster-switch/scripts/cluster_switch.py')
        self.assertEqual(switch['skill'], 'flink-velox-cluster-switch')
        self.assertEqual(switch['command'], 'python3 %s apply --yes --to native --json' % switch_path)
        self.assertEqual(switch['status'], 'planned')
        self.assertIn('native', switch['why'])

    # --- 3: several groups at once -> repairs first, switch last --------------
    def test_plan_multi_gap_chain_order_and_command_shape(self):
        self.build_tree()
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify'], switches={
            'SETUP_STUB_ROUND1': 'fail:jdk,fail:flink-dist,fail:cluster,lib=gfv'})
        self.assertEqual(proc.returncode, 0)
        r = payload[KEY]
        self.assertFalse(r['ready'])
        self.assertEqual([s['skill'] for s in r['steps']],
                         ['flink-velox-build-env-prepare', 'flink-velox-runtime-install',
                          'flink-velox-cluster-switch'])  # repairs first, the switch last
        for s in r['steps']:
            self.assertTrue(s['command'].startswith('python3 /'), s['command'])
            self.assertIn(' apply --yes', s['command'])
            self.assertIn(str(self.skills), s['command'])
            self.assertTrue(s['why'])
        self.assertIn('jdk', r['steps'][0]['why'])
        self.assertIn('flink-dist', r['steps'][1]['why'])

    # --- 4: apply without --yes-chain: refused, zero subprocesses -------------
    def test_apply_without_yes_chain_is_refused(self):
        self.build_tree()
        proc, payload = self.run_tool(['apply', '--for', 'performance-verify'],
                                      switches={'SETUP_STUB_ROUND1': 'fail:jdk'})
        self.assertEqual(proc.returncode, 2)
        r = payload[KEY]
        self.assertFalse(r['success'])
        self.assertTrue(r['error_message'].startswith('refused:'))
        self.assertIn('--yes-chain', r['error_message'])
        self.assertIn('nothing is consented silently', r['error_message'])
        self.assertEqual(r['steps'], [])
        self.assertEqual(r['changes'], [])
        self.assertEqual(self.calls(), [])  # not even the diagnosis ran
        human, _ = self.run_tool(['apply', '--for', 'performance-verify'], as_json=False,
                                 switches={'SETUP_STUB_ROUND1': 'fail:jdk'})
        self.assertEqual(human.returncode, 2)
        self.assertIn('REFUSED:', human.stdout)
        self.assertIn('apply needs --yes-chain', human.stdout)

    def test_a_bare_yes_is_not_the_chain_consent(self):
        # --yes is the sub-skills' own flag; argparse would abbreviate it (and --y)
        # to the only --yes-* option, so the consent must never come by prefix
        self.build_tree()
        for bare in ('--yes', '--y'):
            proc, payload = self.run_tool(['apply', '--for', 'e2e-verify', bare],
                                          switches={'SETUP_STUB_ROUND1': 'fail:jdk'})
            self.assertEqual(proc.returncode, 2, bare)
            self.assertIsNone(payload, bare)
            self.assertIn('unrecognized arguments: %s' % bare, proc.stderr)
        self.assertEqual(self.calls(), [])  # the chain (cluster restart included) never started

    # --- 5: apply executes in order and re-diagnoses after every step ---------
    def test_apply_yes_chain_rediagnoses_and_skips_satisfied_gaps(self):
        self.build_tree()
        proc, payload = self.run_apply(['--for', 'performance-verify'], switches={
            'SETUP_STUB_ROUND1': 'fail:jdk,fail:flink-dist',
            'SETUP_STUB_ROUND2': 'all-green'})  # the round-2 machine has nothing left
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        r = payload[KEY]
        self.assertTrue(r['success'])
        self.assertTrue(r['ready'])
        # the first gap (java) ran; the flink gap round 2 reports satisfied — skipped
        self.assertEqual([s['skill'] for s in r['steps']], ['flink-velox-build-env-prepare'])
        self.assertEqual(r['steps'][0]['status'], 'done')
        self.assertEqual(r['steps'][0]['exit'], 0)
        self.assertIn('build-env', r['steps'][0]['summary'])
        # the diagnosis ran before the step and again after it: the chain follows the machine
        self.assertEqual(len(self.calls('env-check')), 2)
        self.assertEqual(len(self.calls('build-env')), 1)
        self.assertEqual(self.calls('runtime'), [])  # never needed by the round-2 diagnosis
        build_env = self.calls('build-env')[0]
        self.assertEqual(build_env['argv'], ['apply', '--yes', '--json'])
        self.assertIsNone(build_env['FLINK_HOME'])
        # the sub skill's changes are aggregated with their skill named
        self.assertEqual(r['changes'],
                         [{'skill': 'flink-velox-build-env-prepare', 'step': 'build-env-step',
                           'action': 'installed', 'detail': 'flink-velox-build-env-prepare stub change'}])
        perf = self.stub_path('flink-velox-performance-verify/scripts/performance_verify.py')
        self.assertEqual(r['next_step'],
                         'goal performance-verify is ready: run the benchmark: python3 %s run --yes' % perf)

    # --- 6: a failing step stops the run, steps and changes are kept ----------
    def test_apply_step_failure_stops_and_keeps_state(self):
        self.build_tree()
        proc, payload = self.run_apply(['--for', 'performance-verify'], switches={
            'SETUP_STUB_ROUND1': 'fail:flink-dist',
            'SETUP_STUB_RUNTIME_EXIT': '1',
            'SETUP_STUB_RUNTIME_NEXT': 'fix the packages step (stub), then rerun'})
        self.assertEqual(proc.returncode, 1)
        r = payload[KEY]
        self.assertFalse(r['success'])
        self.assertFalse(r['ready'])
        self.assertEqual(len(r['steps']), 1)
        step = r['steps'][0]
        self.assertEqual(step['skill'], 'flink-velox-runtime-install')
        self.assertEqual(step['status'], 'failed')
        self.assertEqual(step['exit'], 1)
        self.assertIn('fix the packages step (stub), then rerun', step['summary'])
        # what the failed step already did is kept
        self.assertEqual(r['changes'],
                         [{'skill': 'flink-velox-runtime-install', 'step': 'runtime-step',
                           'action': 'installed', 'detail': 'flink-velox-runtime-install stub change'}])
        # next_step points at the fix and says the chain resumes
        self.assertIn('fix the packages step (stub), then rerun', r['next_step'])
        self.assertIn('apply --yes-chain', r['next_step'])
        self.assertIn('resumes where it stopped', r['next_step'])
        # the run stopped: one step, nothing else, and the diagnosis re-taken after it
        self.assertEqual(len(r['steps']), 1)
        self.assertEqual(len(self.calls('runtime')), 1)
        self.assertEqual([c['stub'] for c in self.calls()],
                         ['env-check', 'runtime', 'env-check'])
        human, _ = self.run_apply(['--for', 'performance-verify'], as_json=False, switches={
            'SETUP_STUB_ROUND1': 'fail:flink-dist', 'SETUP_STUB_RUNTIME_EXIT': '1'})
        self.assertIn('STOPPED:', human.stdout)

    def test_the_diagnosis_of_a_stopped_run_is_taken_after_the_failed_step(self):
        # the step changed the machine before it failed: the reported diagnosis
        # is the machine as the failed step left it, not as it was before the step
        self.build_tree()
        proc, payload = self.run_apply(['--for', 'performance-verify'], switches={
            'SETUP_STUB_ROUND1': 'fail:flink-dist', 'SETUP_STUB_ROUND2': 'fail:jdk',
            'SETUP_STUB_RUNTIME_EXIT': '1'})
        self.assertEqual(proc.returncode, 1)
        r = payload[KEY]
        self.assertEqual(self.status_of(r, 'flink-dist'), 'ok')
        self.assertEqual(self.status_of(r, 'jdk'), 'fail')
        self.assertIn('jdk', r['diagnosis']['next_step'])
        self.assertEqual([s['skill'] for s in r['steps']], ['flink-velox-runtime-install'])
        self.assertEqual(len(self.calls('env-check')), 2)

    def test_a_stopped_run_keeps_the_earlier_diagnosis_when_the_retake_itself_fails(self):
        self.build_tree()
        proc, payload = self.run_apply(['--for', 'performance-verify'], switches={
            'SETUP_STUB_ROUND1': 'fail:flink-dist', 'SETUP_STUB_ROUND2': 'garbage',
            'SETUP_STUB_RUNTIME_EXIT': '1'})
        self.assertEqual(proc.returncode, 1)
        r = payload[KEY]
        self.assertEqual(r['error_message'], 'stopped at the flink-velox-runtime-install step (exit 1)')
        self.assertEqual(self.status_of(r, 'flink-dist'), 'fail')

    def test_apply_stops_before_a_step_outside_the_approved_plan(self):
        # the approved plan lists build-env-prepare only; after it runs the
        # re-diagnosis asks for the cluster switch — a step the user never saw or
        # approved: it is not run, the run stops for a new plan
        self.build_tree()
        self.approve(['--for', 'performance-verify'], {'SETUP_STUB_ROUND1': 'fail:jdk'})
        proc, payload = self.run_tool(['apply', '--yes-chain', '--plan', self.PLAN,
                                       '--for', 'performance-verify'], switches={
            'SETUP_STUB_ROUND1': 'fail:jdk', 'SETUP_STUB_ROUND2': 'lib=gfv'})
        self.assertEqual(proc.returncode, 1)
        r = payload[KEY]
        self.assertEqual([(s['skill'], s['status']) for s in r['steps']],
                         [('flink-velox-build-env-prepare', 'done')])
        self.assertEqual(r['error_message'],
                         'stopped before flink-velox-cluster-switch: not in the approved plan')
        self.assertIn('a step outside the approved plan is now needed: flink-velox-cluster-switch', r['next_step'])
        self.assertIn('the machine changed since the plan', r['next_step'])
        self.assertIn('plan --for performance-verify --out setup-plan.json --overwrite', r['next_step'])
        self.assertIn('apply --yes-chain --plan setup-plan.json --for performance-verify', r['next_step'])
        self.assertEqual(self.calls('switch'), [])  # the cluster restart never ran
        self.assertEqual(len(self.calls('env-check')), 2)  # before the step and after it, no more
        self.assertEqual(set(r), RESULT_KEYS)
        self.assertFalse(r['ready'])

    def test_apply_runs_nothing_the_user_did_not_see_when_the_machine_moved_before_apply(self):
        # plan at T1: jdk fail only. By T2 the cluster went down too, so apply's
        # very first diagnosis wants the switch as well — the restart is not in
        # the approved plan: the approved step runs, the switch never does
        self.build_tree()
        record = self.approve(['--for', 'performance-verify'], {'SETUP_STUB_ROUND1': 'fail:jdk'})
        self.assertEqual([s['skill'] for s in record['steps']], ['flink-velox-build-env-prepare'])
        proc, payload = self.run_tool(['apply', '--yes-chain', '--plan', self.PLAN,
                                       '--for', 'performance-verify'], switches={
            'SETUP_STUB_ROUND1': 'fail:jdk,fail:cluster',
            'SETUP_STUB_ROUND2': 'fail:cluster'})  # the approved step fixed jdk; the cluster is still down
        self.assertEqual(proc.returncode, 1)
        r = payload[KEY]
        self.assertEqual([(s['skill'], s['status']) for s in r['steps']],
                         [('flink-velox-build-env-prepare', 'done')])
        self.assertEqual(r['error_message'],
                         'stopped before flink-velox-cluster-switch: not in the approved plan')
        self.assertEqual(self.calls('switch'), [])
        self.assertEqual(len(self.calls('build-env')), 1)

    def test_apply_without_a_plan_record_is_refused(self):
        self.build_tree()
        proc, payload = self.run_tool(['apply', '--yes-chain', '--for', 'performance-verify'],
                                      switches={'SETUP_STUB_ROUND1': 'fail:jdk'})
        self.assertEqual(proc.returncode, 2)
        r = payload[KEY]
        self.assertTrue(r['error_message'].startswith('refused:'))
        self.assertIn('apply needs --plan FILE', r['error_message'])
        self.assertIn('plan --for performance-verify --out setup-plan.json', r['error_message'])
        self.assertEqual(set(r), RESULT_KEYS)
        self.assertEqual(self.calls(), [])  # not even the diagnosis ran

    def test_apply_refuses_an_unusable_plan_record(self):
        self.build_tree()
        args = ['apply', '--yes-chain', '--plan', 'record.json', '--for', 'performance-verify']
        self.run_tool(['plan', '--for', 'performance-verify', '--out', 'record.json'],
                      switches={'SETUP_STUB_ROUND1': 'fail:jdk'})
        record = self.project / 'record.json'
        good = json.loads(record.read_text(encoding='utf-8'))
        cases = {
            'missing file': None,
            'not json': '{not json',
            'not a plan record': json.dumps({'something': 'else'}),
            'for another goal': json.dumps({KEY: dict(good[KEY], **{'for': 'e2e-verify'})}),
            'an incomplete plan': json.dumps({KEY: dict(good[KEY], success=False,
                                                        error_message='not verified: 1 check skill(s) not installed')}),
        }
        for why, content in cases.items():
            with self.subTest(why=why):
                if content is None:
                    self.remove(record)
                else:
                    record.write_text(content, encoding='utf-8')
                if self.capture.exists():
                    self.capture.unlink()
                proc, payload = self.run_tool(args, switches={'SETUP_STUB_ROUND1': 'fail:jdk'})
                self.assertEqual(proc.returncode, 2, why)
                r = payload[KEY]
                self.assertTrue(r['error_message'].startswith('refused:'), why)
                self.assertEqual(set(r), RESULT_KEYS, why)
                self.assertEqual(self.calls(), [], why)  # nothing ran
        self.remove(record)

    def test_a_mid_chain_abort_keeps_what_ran(self):
        # the re-diagnosis after a done step crashes: steps, changes and the last
        # diagnosis before the abort are facts and stay (only a first-round abort
        # has them empty)
        self.build_tree()
        proc, payload = self.run_apply(['--for', 'performance-verify'], switches={
            'SETUP_STUB_ROUND1': 'fail:jdk', 'SETUP_STUB_ROUND2': 'garbage'})
        self.assertEqual(proc.returncode, 2)
        r = payload[KEY]
        self.assertTrue(r['error_message'].startswith('tool aborted:'))
        self.assertIn('produced no result', r['error_message'])
        self.assertEqual([(s['skill'], s['status']) for s in r['steps']],
                         [('flink-velox-build-env-prepare', 'done')])
        self.assertEqual(len(r['changes']), 1)
        self.assertEqual(len(r['diagnosis']['groups']), 6)  # the diagnosis from before the abort
        self.assertEqual(self.status_of(r, 'jdk'), 'fail')
        self.assertEqual(set(r), RESULT_KEYS)

    # --- 7: e2e-verify: the set is missing -> stack-build + switch, both sides handed off
    def test_plan_e2e_gfv_missing_builds_and_switches(self):
        self.build_tree()
        proc, payload = self.run_tool(['plan', '--for', 'e2e-verify'],
                                      switches={'SETUP_STUB_ROUND1': 'all-green'})
        self.assertEqual(proc.returncode, 0)
        r = payload[KEY]
        self.assertEqual(r['diagnosis']['goal'], 'build')
        self.assertFalse(r['ready'])  # a cold diagnosis never sees the banked set
        self.assertEqual([s['skill'] for s in r['steps']],
                         ['flink-velox-stack-build', 'flink-velox-cluster-switch'])
        self.assertIn('GlutenFlink set', r['steps'][0]['why'])
        self.assertIn('--to native', r['steps'][1]['command'])
        # the hand-off preview carries both sides plus the diff, every command runnable
        run_sql = self.stub_path('flink-velox-e2e-verify/scripts/run-sql.sh')
        diff = self.stub_path('flink-velox-e2e-verify/scripts/changelog_diff.py')
        switch = self.stub_path('flink-velox-install/flink-velox-cluster-switch/scripts/cluster_switch.py')
        self.assertIn('bash %s native e2e/sql/NNN_intent.sql' % run_sql, r['next_step'])
        self.assertIn('bash %s gfv e2e/sql/NNN_intent.sql' % run_sql, r['next_step'])
        self.assertIn('python3 %s apply --yes --to gfv' % switch, r['next_step'])
        self.assertIn('python3 %s e2e/out/NNN_intent.native.out' % diff, r['next_step'])
        self.assertIn('apply --yes-chain', r['next_step'])

    # --- 8: plan executes nothing and writes nothing ---------------------------
    def test_plan_executes_nothing_and_writes_nothing(self):
        self.build_tree()
        (self.project / 'keep.txt').write_text('precious\n', encoding='utf-8')
        before = sorted((str(p.relative_to(self.project)), p.stat().st_mtime)
                       for p in self.project.rglob('*'))
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify'], switches={
            'SETUP_STUB_ROUND1': 'fail:jdk,fail:flink-dist,lib=gfv'})
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(len(payload[KEY]['steps']), 3)
        # only the diagnosis ran: no install skill, no downstream skill
        self.assertEqual([c['stub'] for c in self.calls()], ['env-check'])
        after = sorted((str(p.relative_to(self.project)), p.stat().st_mtime)
                       for p in self.project.rglob('*'))
        self.assertEqual(after, before)  # zero writes outside --out (which was not given)
        self.assertEqual((self.project / 'keep.txt').read_text(encoding='utf-8'), 'precious\n')

    # --- 9: the --out guards, before anything runs -----------------------------
    def test_out_guards(self):
        self.build_tree()
        outside = self.base / 'outside.json'
        outside.write_text('precious\n', encoding='utf-8')
        for out_args in (['--out', str(outside)],                   # outside the project
                         ['--out', str(outside), '--overwrite']):   # still outside
            proc, payload = self.run_tool(['plan', '--for', 'performance-verify'] + out_args)
            self.assertEqual(proc.returncode, 2, out_args)
            self.assertIn('must be a regular path inside the project directory', proc.stderr)
            self.assertEqual(proc.stdout, '')
            self.assertEqual(self.calls(), [])  # nothing was diagnosed either
        self.assertEqual(outside.read_text(encoding='utf-8'), 'precious\n')
        # a symlink inside the project is never written through
        target = self.base / 'victim.json'
        target.write_text('precious\n', encoding='utf-8')
        link = self.project / 'link.json'
        link.symlink_to(target)
        proc, _ = self.run_tool(['plan', '--for', 'performance-verify', '--out', 'link.json'])
        self.assertEqual(proc.returncode, 2)
        self.assertTrue(os.path.islink(str(link)))
        self.assertEqual(target.read_text(encoding='utf-8'), 'precious\n')
        # an existing file is kept without --overwrite
        kept = self.project / 'kept.json'
        kept.write_text('keep me\n', encoding='utf-8')
        proc, _ = self.run_tool(['plan', '--for', 'performance-verify', '--out', 'kept.json'])
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(kept.read_text(encoding='utf-8'), 'keep me\n')
        # a fifo is never opened even with --overwrite
        fifo = self.project / 'fifo.json'
        os.mkfifo(str(fifo))
        proc, _ = self.run_tool(['plan', '--for', 'performance-verify', '--out', 'fifo.json', '--overwrite'])
        self.assertEqual(proc.returncode, 2)
        self.assertTrue(stat.S_ISFIFO(os.stat(str(fifo)).st_mode))
        # a fresh regular path is written with the same contract
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify', '--out', 'result.json'])
        self.assertEqual(proc.returncode, 0)
        written = json.loads((self.project / 'result.json').read_text(encoding='utf-8'))
        self.assertEqual(set(written[KEY]), RESULT_KEYS)
        self.assertTrue(written[KEY]['success'])

    def test_out_cannot_escape_through_a_symlinked_directory(self):
        # --out link/../x.json with link -> a directory: a lexical check folds the
        # .. first and sees <project>/x.json, the kernel resolves the link first
        # and writes <link's parent>/x.json — so the segments as given are checked
        self.build_tree()
        outside = self.base / 'outside'
        outside.mkdir()
        (self.project / 'link').symlink_to(outside)
        escaped = self.base / 'escaped.json'
        escaped.write_text('precious\n', encoding='utf-8')
        for extra in ([], ['--overwrite']):
            proc, payload = self.run_tool(['plan', '--for', 'performance-verify',
                                           '--out', os.path.join('link', '..', 'escaped.json')] + extra,
                                          switches={'SETUP_STUB_ROUND1': 'fail:jdk'})
            self.assertEqual(proc.returncode, 2, extra)
            self.assertIn('must be a regular path inside the project directory', proc.stderr)
            self.assertIn('symbolic link in the path', proc.stderr)
            self.assertEqual(self.calls(), [])  # refused before anything ran
        self.assertEqual(escaped.read_text(encoding='utf-8'), 'precious\n')
        # a directory reached through a link is refused the same way
        proc, _ = self.run_tool(['plan', '--for', 'performance-verify',
                                 '--out', os.path.join('link', 'nested.json')])
        self.assertEqual(proc.returncode, 2)
        self.assertFalse((outside / 'nested.json').exists())
        # .. through a real directory stays inside and lands where it resolves
        (self.project / 'sub').mkdir()
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify',
                                       '--out', os.path.join('sub', '..', 'inside.json')])
        self.assertEqual(proc.returncode, 0)
        self.assertTrue((self.project / 'inside.json').is_file())

    # --- 9b: the chain and the hand-off are bound to the installation the diagnosis verified
    def test_runtime_install_targets_the_verified_installation(self):
        # --prefix is derived from the home the diagnosis looked at, explicit or
        # not: an installer repairing another installation would leave the gap
        # in place (no progress) and change a Flink nobody asked about
        self.build_tree()
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify', '--flink-home', '/data/flink'],
                                      switches={'SETUP_STUB_ROUND1': 'fail:flink-dist'})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        cmd = payload[KEY]['steps'][0]['command']
        self.assertIn('--prefix /data ', cmd)
        self.assertNotIn('--flink-home', cmd)
        self.assertIn('install target: /data/flink (the diagnosed Flink home)', payload[KEY]['steps'][0]['why'])
        # no explicit home, the nexmark gap: the one the flink-dist check verified
        # (its contract text, passed through by env-check) still binds the target —
        # a fake home under the scratch dir, no real system path in play
        found = self.base / 'found' / 'flink'
        (found / 'bin').mkdir(parents=True)
        (found / 'bin' / 'flink').write_text('#!/bin/sh\n', encoding='utf-8')
        self.remove(self.capture)
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify', '--nexmark-home', '/opt/nexmark'], switches={
            'SETUP_STUB_ROUND1': 'fail:nexmark',
            'SETUP_STUB_FLINK_DIST_DETAIL': 'ready: Flink 1.19.2 at %s' % found})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(payload[KEY]['steps'][0]['skill'], 'flink-velox-runtime-install')
        self.assertIn('--prefix %s' % (self.base / 'found'), payload[KEY]['steps'][0]['command'])
        # the flink check failing with no explicit home names no path: the
        # installer's default it is, and the step says so
        self.remove(self.capture)
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify'], switches={'SETUP_STUB_ROUND1': 'fail:flink-dist'})
        self.assertNotIn('--prefix', payload[KEY]['steps'][0]['command'])
        self.assertIn("install target: the installer's default prefix (/opt)", payload[KEY]['steps'][0]['why'])

    def test_an_unrepresentable_flink_home_blocks_before_runtime_install(self):
        # the installer creates <prefix>/flink-<version>/ + <prefix>/flink and can
        # target nothing else: a home of another shape is blocked before the step
        # is even listed, and apply runs nothing on the way to it
        self.build_tree()
        record = self.approve(['--for', 'performance-verify', '--flink-home', '/data/flink-1.19.2'],
                              {'SETUP_STUB_ROUND1': 'fail:jdk'})
        self.assertEqual([x['skill'] for x in record['steps']], ['flink-velox-build-env-prepare'])
        self.remove(self.capture)
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify', '--flink-home', '/data/flink-1.19.2'],
                                      switches={'SETUP_STUB_ROUND1': 'fail:flink-dist'})
        self.assertEqual(proc.returncode, 1)
        r = payload[KEY]
        self.assertEqual(r['steps'], [])
        self.assertIn('runtime-install installs <prefix>/flink-<version>/ and the <prefix>/flink symlink', r['error_message'])
        self.assertIn('cannot target the Flink home /data/flink-1.19.2', r['error_message'])
        self.assertIn('point --flink-home at <prefix>/flink', r['next_step'])
        # the machine moved on a plan that listed only build-env-prepare: the
        # flink gap appeared, and the home cannot be repaired by the installer
        self.remove(self.capture)
        proc, payload = self.run_tool(['apply', '--yes-chain', '--plan', self.PLAN,
                                       '--for', 'performance-verify', '--flink-home', '/data/flink-1.19.2'],
                                      switches={'SETUP_STUB_ROUND1': 'fail:flink-dist'})
        self.assertEqual(proc.returncode, 1)
        self.assertIn('incomplete chain: flink-velox-runtime-install installs', payload[KEY]['error_message'])
        self.assertEqual([c['stub'] for c in self.calls()], ['env-check'])  # nothing ran

    def test_an_existing_restorable_backup_skips_the_rebuild(self):
        # after a first e2e setup the set sits in <lib>.gfv-backup: rebuilding
        # would redeploy same-named jars next to it and the switch back to
        # native would refuse — the backup is asked first, read-only, through
        # the switch's own plan, and reused when it can restore a complete set
        home = self.base / 'flink-home'
        (home / 'bin').mkdir(parents=True)
        (home / 'bin' / 'flink').write_text('#!/bin/sh\n', encoding='utf-8')
        backup = home / 'lib.gfv-backup'
        detail = {'SETUP_STUB_FLINK_DIST_DETAIL': 'ready: Flink 1.19.2 at %s' % home}
        # no backup at all (the first run): rebuild, and no probe spent
        self.build_tree()
        proc, payload = self.run_tool(['plan', '--for', 'e2e-verify'], switches={'SETUP_STUB_ROUND1': 'all-green,lib=native', **detail})
        self.assertEqual([x['skill'] for x in payload[KEY]['steps']],
                         ['flink-velox-stack-build', 'flink-velox-cluster-switch'])
        self.assertEqual(self.calls('switch-backup-probe'), [])
        self.assertFalse(payload[KEY]['ready'])
        # a restorable backup: no stack-build, no switch (lib is native), ready
        backup.mkdir()
        (backup / 'gluten-flink-runtime-1.19.2.jar').write_text('jar', encoding='utf-8')
        self.remove(self.capture)
        switches = {'SETUP_STUB_ROUND1': 'all-green,lib=native', 'SETUP_STUB_SWITCH_BACKUP_OK': '1', **detail}
        proc, payload = self.run_tool(['plan', '--for', 'e2e-verify'], switches=switches)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        r = payload[KEY]
        self.assertEqual(r['steps'], [])
        self.assertTrue(r['ready'])
        probe = self.calls('switch-backup-probe')
        self.assertEqual(len(probe), 1)
        self.assertEqual(probe[0]['argv'], ['plan', '--to', 'gfv', '--json', '--flink-home', str(home)])
        self.assertEqual(self.calls('stack'), [])
        self.assertEqual(self.calls('switch'), [])  # the probe is not the switch step
        # a backup the switch cannot move back whole: a rebuild on top of it
        # would clash on the switch back — blocked before it is even listed,
        # with the switch's own words
        self.remove(self.capture)
        proc, payload = self.run_tool(['plan', '--for', 'e2e-verify'], switches={
            'SETUP_STUB_ROUND1': 'all-green,lib=native', 'SETUP_STUB_SWITCH_BACKUP_OK': '0', **detail})
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(payload[KEY]['steps'], [])
        # the switch's plan says success=True even as it refuses: the verdict is the
        # blocked step, and that step's own words are the reason
        self.assertIn('backup beside lib cannot be moved back as a complete set (moving the backup back would '
                      'still leave the GlutenFlink set incomplete', payload[KEY]['error_message'])
        self.assertIn('complete or clean %s by hand' % backup, payload[KEY]['next_step'])
        self.assertEqual(self.calls('stack'), [])
        # apply stops the same way, before the rebuild, with an approved record
        # that listed one (the backup appeared after the plan was approved)
        shutil.rmtree(backup)
        self.remove(self.capture)
        record = self.approve(['--for', 'e2e-verify'], {'SETUP_STUB_ROUND1': 'all-green,lib=native', **detail})
        self.assertEqual([x['skill'] for x in record['steps']], ['flink-velox-stack-build', 'flink-velox-cluster-switch'])
        backup.mkdir()
        (backup / 'gluten-flink-runtime-1.19.2.jar').write_text('jar', encoding='utf-8')
        proc, payload = self.run_tool(['apply', '--yes-chain', '--plan', self.PLAN, '--for', 'e2e-verify'], switches={
            'SETUP_STUB_ROUND1': 'all-green,lib=native', 'SETUP_STUB_SWITCH_BACKUP_OK': '0', **detail})
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(payload[KEY]['steps'], [])
        self.assertIn('incomplete chain: the GlutenFlink backup beside lib cannot be moved back', payload[KEY]['error_message'])
        self.assertEqual(self.calls('stack'), [])
        # lib already holds the GlutenFlink set: nothing to rebuild, no probe asked
        self.remove(self.capture)
        proc, payload = self.run_tool(['plan', '--for', 'e2e-verify'], switches={
            'SETUP_STUB_ROUND1': 'all-green,lib=gfv', 'SETUP_STUB_SWITCH_BACKUP_OK': '1', **detail})
        self.assertEqual(self.calls('switch-backup-probe'), [])
        self.assertEqual([x['skill'] for x in payload[KEY]['steps']], ['flink-velox-cluster-switch'])
        # and the probe is bound to an explicit --flink-home
        self.remove(self.capture)
        proc, payload = self.run_tool(['plan', '--for', 'e2e-verify', '--flink-home', '/p/flink'],
                                      switches={'SETUP_STUB_ROUND1': 'all-green,lib=native',
                                                'SETUP_STUB_SWITCH_BACKUP_OK': '1', **detail})
        self.assertEqual(self.calls('switch-backup-probe'), [])  # /p/flink has no backup dir: not asked

    def test_handoff_carries_the_flink_home_the_diagnosis_verified(self):
        # without --flink-home the checks still found a Flink; the hand-off must
        # name that very installation, or run-sql.sh / the switch / the
        # benchmark fall back on their own discovery from another shell
        home = self.base / 'flink-home'
        (home / 'bin').mkdir(parents=True)
        (home / 'bin' / 'flink').write_text('#!/bin/sh\n', encoding='utf-8')
        (home / 'lib.gfv-backup').mkdir()
        (home / 'lib.gfv-backup' / 'gluten-flink-runtime-1.19.2.jar').write_text('jar', encoding='utf-8')
        detail = {'SETUP_STUB_FLINK_DIST_DETAIL': 'ready: Flink 1.19.2 at %s' % home}
        self.build_tree()
        proc, payload = self.run_tool(['plan', '--for', 'e2e-verify'], switches={'SETUP_STUB_ROUND1': 'all-green,lib=native',
                                                                                 'SETUP_STUB_SWITCH_BACKUP_OK': '1', **detail})
        self.assertTrue(payload[KEY]['ready'], proc.stdout + proc.stderr)
        nxt = payload[KEY]['next_step']
        self.assertIn('FLINK_HOME=%s bash' % home, nxt)
        self.assertEqual(nxt.count('FLINK_HOME=%s bash' % home), 2)  # both run-sql sides
        self.assertIn('apply --yes --to gfv --flink-home %s' % home, nxt)
        self.capture.unlink()
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify'], switches={'SETUP_STUB_ROUND1': 'all-green', **detail})
        self.assertTrue(payload[KEY]['ready'])
        self.assertIn('performance_verify.py run --yes --flink-home %s' % home, payload[KEY]['next_step'])
        # an explicit --flink-home is still the one named (the sole target rule)
        self.capture.unlink()
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify', '--flink-home', '/p/flink'],
                                      switches={'SETUP_STUB_ROUND1': 'all-green', **detail})
        self.assertIn('run --yes --flink-home /p/flink', payload[KEY]['next_step'])
        self.assertNotIn(str(home), payload[KEY]['next_step'])

    # --- 9c: verdicts that survive a warning -------------------------------------
    def test_a_warned_flink_dist_check_still_names_the_verified_home(self):
        # the check warns (no conf file) and env-check rewrites its detail into
        # 'warning: ...'; the check's own 'ready: Flink <v> at <path>' lives on in
        # next_step — the home is still verified and still binds every target
        home = self.base / 'p' / 'flink'  # <prefix>/flink: the shape the installer can target
        (home / 'bin').mkdir(parents=True)
        (home / 'bin' / 'flink').write_text('#!/bin/sh\n', encoding='utf-8')
        switches = {'SETUP_STUB_ROUND1': 'fail:nexmark,warn:flink-dist',  # a nexmark gap, a warned Flink
                    'SETUP_STUB_FLINK_HOME': str(home)}
        self.build_tree()
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify'], switches=switches)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(payload[KEY]['steps'][0]['skill'], 'flink-velox-runtime-install')
        self.assertIn('--prefix %s' % self.base, payload[KEY]['steps'][0]['command'])
        self.assertIn('install target: %s (the diagnosed Flink home)' % home, payload[KEY]['steps'][0]['why'])
        # and a warned check on an otherwise green machine still hands off with the home
        self.remove(self.capture)
        (home / 'lib.gfv-backup').mkdir()
        (home / 'lib.gfv-backup' / 'gluten-flink-runtime-1.19.2.jar').write_text('jar', encoding='utf-8')
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify'], switches={
            'SETUP_STUB_ROUND1': 'all-green,warn:flink-dist', 'SETUP_STUB_FLINK_HOME': str(home)})
        self.assertTrue(payload[KEY]['ready'], proc.stdout + proc.stderr)
        self.assertIn('performance_verify.py run --yes --flink-home %s' % home, payload[KEY]['next_step'])

    def test_a_long_home_path_is_not_cut_in_the_verdict_text(self):
        # the digest keeps the check's next_step whole: a home path long enough to
        # run past any summary cut is still read whole — a cut path would be a
        # wrong home (and, no longer ending in flink, an unrepresentable one)
        deep = self.base
        for part in ('a-very-long-directory-name-' * 2, 'another-long-one-' * 3, 'p'):
            deep = deep / part
        home = deep / 'flink'
        (home / 'bin').mkdir(parents=True)
        (home / 'bin' / 'flink').write_text('#!/bin/sh\n', encoding='utf-8')
        self.build_tree()
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify', '--nexmark-home', '/opt/nexmark'], switches={
            'SETUP_STUB_ROUND1': 'fail:nexmark',
            'SETUP_STUB_FLINK_DIST_DETAIL': 'ready: Flink 1.19.2 at %s' % home})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn('--prefix %s' % deep, payload[KEY]['steps'][0]['command'])
        self.assertGreater(len(str(home)), 200)  # the path the old 200-char cut would have broken
        # a path the text names but that is not a Flink on disk (a misread, a
        # mangled text) binds nothing: the installer keeps its default and says so
        self.remove(self.capture)
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify', '--nexmark-home', '/opt/nexmark'], switches={
            'SETUP_STUB_ROUND1': 'fail:nexmark',
            'SETUP_STUB_FLINK_DIST_DETAIL': 'ready: Flink 1.19.2 at %s' % (self.base / 'nowhere' / 'flink')})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn('--prefix', payload[KEY]['steps'][0]['command'])
        self.assertIn("install target: the installer's default prefix (/opt)", payload[KEY]['steps'][0]['why'])

    def test_a_warned_lib_state_check_keeps_its_build_verdict(self):
        # duplicate jars make lib-state warn; the build it judged is still
        # reported as the structured field and env-check passes it on — a native
        # lib with a warning is native: no cluster restart, READY, not a
        # no-progress loop after a needless switch
        home = self.base / 'flink-home'
        home.mkdir()
        switches = {'SETUP_STUB_ROUND1': 'all-green,lib=native,warn:lib-state'}
        self.build_tree()
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify'], switches=switches)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(payload[KEY]['ready'], proc.stdout + proc.stderr)
        self.assertEqual(payload[KEY]['steps'], [])
        self.assertEqual(payload[KEY]['diagnosis']['groups'][4]['checks'][0]['build'], 'native')
        self.assertEqual(payload[KEY]['diagnosis']['groups'][4]['checks'][0]['status'], 'warn')
        # e2e: a warned native lib is native — only the set question remains
        self.remove(self.capture)
        proc, payload = self.run_tool(['plan', '--for', 'e2e-verify'], switches={
            'SETUP_STUB_ROUND1': 'all-green,lib=native,warn:lib-state',
            'SETUP_STUB_FLINK_DIST_DETAIL': 'ready: Flink 1.19.2 at %s' % home})
        self.assertEqual([x['skill'] for x in payload[KEY]['steps']],
                         ['flink-velox-stack-build', 'flink-velox-cluster-switch'])
        # a warned gfv lib is gfv: switch to native, no rebuild
        self.remove(self.capture)
        proc, payload = self.run_tool(['plan', '--for', 'e2e-verify'], switches={
            'SETUP_STUB_ROUND1': 'all-green,lib=gfv,warn:lib-state'})
        self.assertEqual([x['skill'] for x in payload[KEY]['steps']], ['flink-velox-cluster-switch'])

    def test_an_env_check_without_the_build_field_never_schedules_on_a_warned_lib(self):
        # the fallback: an older env-check carries no build field and a warned
        # lib-state names no build in its texts either — the verdict is unknown,
        # and unknown is not non-native: no switch (a needless restart), no
        # rebuild (a whole stack compiled for a gap that may not exist); the
        # first layer's own work order for the warning is the next step
        self.build_tree()
        legacy = {'SETUP_STUB_LEGACY_NO_BUILD': '1'}
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify'],
                                      switches={'SETUP_STUB_ROUND1': 'all-green,lib=native,warn:lib-state', **legacy})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        r = payload[KEY]
        self.assertEqual(r['steps'], [])
        self.assertFalse(r['ready'])
        self.assertIn('the lib build is unconfirmed: warning: duplicates: several versions of guava in lib', r['error_message'])
        self.assertIn('nothing was scheduled on it; remove the stale duplicate jars (guava) and restart the cluster', r['next_step'])
        self.assertIsNone(r['diagnosis']['groups'][4]['checks'][0]['build'])
        self.remove(self.capture)
        proc, payload = self.run_tool(['plan', '--for', 'e2e-verify'],
                                      switches={'SETUP_STUB_ROUND1': 'all-green,lib=native,warn:lib-state', **legacy})
        self.assertEqual(payload[KEY]['steps'], [])  # no stack-build either
        self.assertFalse(payload[KEY]['ready'])
        # the texts still naming a build (an older env-check, a clean warn) keep working
        self.remove(self.capture)
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify'],
                                      switches={'SETUP_STUB_ROUND1': 'all-green,lib=gfv', **legacy})
        self.assertEqual([x['skill'] for x in payload[KEY]['steps']], ['flink-velox-cluster-switch'])

    # --- 9d: the consent is to a command, not to a skill -------------------------
    def test_apply_with_other_locators_than_the_approved_plan_stops_before_the_step(self):
        # the record lists cluster-switch with --flink-home /p/flink; apply is
        # given /q/flink: the switch would move jars and restart a cluster the
        # user never approved — the built command is compared with the recorded
        # one, and a difference stops the run before anything executes
        self.build_tree()
        self.approve(['--for', 'performance-verify', '--flink-home', '/p/flink'], {'SETUP_STUB_ROUND1': 'lib=gfv'})
        self.remove(self.capture)
        proc, payload = self.run_tool(['apply', '--yes-chain', '--plan', self.PLAN,
                                       '--for', 'performance-verify', '--flink-home', '/q/flink'],
                                      switches={'SETUP_STUB_ROUND1': 'lib=gfv'})
        self.assertEqual(proc.returncode, 1)
        r = payload[KEY]
        self.assertEqual(r['steps'], [])
        self.assertEqual(r['error_message'],
                         'stopped before flink-velox-cluster-switch: not the command in the approved plan')
        self.assertIn('approved: python3 ', r['next_step'])
        self.assertIn('--to native --flink-home /p/flink --json', r['next_step'])
        self.assertIn('now: python3 ', r['next_step'])
        self.assertIn('--to native --flink-home /q/flink --json', r['next_step'])
        self.assertEqual([c['stub'] for c in self.calls()], ['env-check'])  # nothing ran
        # the very locators of the record: the step runs
        self.remove(self.capture)
        proc, payload = self.run_tool(['apply', '--yes-chain', '--plan', self.PLAN,
                                       '--for', 'performance-verify', '--flink-home', '/p/flink'],
                                      switches={'SETUP_STUB_ROUND1': 'lib=gfv', 'SETUP_STUB_ROUND2': 'all-green'})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(len(self.calls('switch')), 1)

    def test_a_drifted_install_prefix_stops_before_the_step(self):
        # the record's runtime-install step carries --prefix <base>/a; by apply
        # the diagnosis names a Flink under <base>/b — a different --prefix is a
        # different install target than the one the user saw
        home_a, home_b = self.base / 'a' / 'flink', self.base / 'b' / 'flink'
        for home in (home_a, home_b):
            (home / 'bin').mkdir(parents=True)
            (home / 'bin' / 'flink').write_text('#!/bin/sh\n', encoding='utf-8')
        self.build_tree()
        record = self.approve(['--for', 'performance-verify', '--nexmark-home', '/opt/nexmark'], {
            'SETUP_STUB_ROUND1': 'fail:nexmark', 'SETUP_STUB_FLINK_DIST_DETAIL': 'ready: Flink 1.19.2 at %s' % home_a})
        self.assertIn('--prefix %s' % (self.base / 'a'), record['steps'][0]['command'])
        self.remove(self.capture)
        proc, payload = self.run_tool(['apply', '--yes-chain', '--plan', self.PLAN,
                                       '--for', 'performance-verify', '--nexmark-home', '/opt/nexmark'], switches={
            'SETUP_STUB_ROUND1': 'fail:nexmark', 'SETUP_STUB_FLINK_DIST_DETAIL': 'ready: Flink 1.19.2 at %s' % home_b})
        self.assertEqual(proc.returncode, 1)
        self.assertIn('stopped before flink-velox-runtime-install: not the command in the approved plan',
                      payload[KEY]['error_message'])
        self.assertIn('--prefix %s' % (self.base / 'a'), payload[KEY]['next_step'])
        self.assertIn('--prefix %s' % (self.base / 'b'), payload[KEY]['next_step'])
        self.assertEqual(self.calls('runtime'), [])

    def test_plan_out_names_its_own_record_in_the_apply_command(self):
        # the apply line plan prints points at the record it just wrote, never
        # at the default name (where a stale record of another chain might sit)
        self.build_tree()
        (self.project / 'setup-plan.json').write_text('a stale record of another chain', encoding='utf-8')
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify', '--out', 'my-plan.json'],
                                      switches={'SETUP_STUB_ROUND1': 'fail:jdk'})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn('--plan my-plan.json', payload[KEY]['next_step'])
        self.assertNotIn('--plan setup-plan.json', payload[KEY]['next_step'])
        # without --out the default name is suggested
        self.remove(self.capture)
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify'], switches={'SETUP_STUB_ROUND1': 'fail:jdk'})
        self.assertIn('--plan setup-plan.json', payload[KEY]['next_step'])

    # --- 10: the key set is constant, the aborted shape included --------------
    def test_key_set_constant_including_refused_and_abort(self):
        self.build_tree()
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify'])
        self.assertEqual(set(payload[KEY]), RESULT_KEYS)
        self.assertEqual(set(payload[KEY]['diagnosis']), DIAGNOSIS_KEYS)
        for group in payload[KEY]['diagnosis']['groups']:
            self.assertEqual(set(group), {'name', 'checks'})
            for c in group['checks']:
                self.assertEqual(set(c), {'name', 'skill', 'status', 'detail', 'next_step', 'build'}, c)
        # a multi-step plan: the step entries carry the same key set
        proc, payload = self.run_tool(['plan', '--for', 'e2e-verify'],
                                      switches={'SETUP_STUB_ROUND1': 'fail:jdk,lib=gfv'})
        for s in payload[KEY]['steps']:
            self.assertEqual(set(s), STEP_KEYS, s)
        # refused: the same keys with empty observation slots
        proc, payload = self.run_tool(['apply', '--for', 'e2e-verify'])
        self.assertEqual(set(payload[KEY]), RESULT_KEYS)
        self.assertEqual(payload[KEY]['steps'], [])
        self.assertEqual(payload[KEY]['diagnosis']['groups'], [])
        # aborted: the diagnosis crashed, the tool says so with the same keys
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify'],
                                      switches={'SETUP_STUB_ROUND1': 'garbage'})
        self.assertEqual(proc.returncode, 2)
        r = payload[KEY]
        self.assertTrue(r['error_message'].startswith('tool aborted:'))
        self.assertIn('flink-velox-env-check produced no result', r['error_message'])
        self.assertEqual(set(r), RESULT_KEYS)
        self.assertEqual(r['diagnosis']['groups'], [])
        self.assertFalse(r['success'])
        human, _ = self.run_tool(['plan', '--for', 'performance-verify'], as_json=False,
                                 switches={'SETUP_STUB_ROUND1': 'garbage'})
        self.assertIn('TOOL ERROR: tool aborted:', human.stdout)

    def test_a_refused_locator_is_reported_with_env_check_s_reason(self):
        self.build_tree()
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify',
                                       '--flink-home', '/fh'],
                                      switches={'SETUP_STUB_ROUND1': 'refuse'})
        self.assertEqual(proc.returncode, 2)
        r = payload[KEY]
        self.assertTrue(r['error_message'].startswith('tool aborted:'))
        self.assertIn('flink-velox-env-check produced no result (exit 2): env_check.py: '
                      '--flink-home /fh has no bin/flink', r['error_message'])
        self.assertIn('fix the path or leave the checks to its own discovery', r['error_message'])
        self.assertEqual(set(r), RESULT_KEYS)
        self.assertEqual(r['diagnosis']['groups'], [])
        self.assertEqual(r['steps'], [])
        human, _ = self.run_tool(['plan', '--for', 'performance-verify', '--flink-home', '/fh'],
                                 as_json=False, switches={'SETUP_STUB_ROUND1': 'refuse'})
        self.assertEqual(human.returncode, 2)
        self.assertIn('TOOL ERROR: tool aborted:', human.stdout)
        self.assertIn('has no bin/flink', human.stdout)

    def test_diagnosis_timeout_kills_the_whole_process_group(self):
        self.build_tree()
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify', '--timeout', '1'],
                                      switches={'SETUP_STUB_ROUND1': 'hang-grandchild'}, timeout=60)
        self.assertEqual(proc.returncode, 2)
        r = payload[KEY]
        self.assertTrue(r['error_message'].startswith('tool aborted:'))
        self.assertIn('flink-velox-env-check did not finish within 1s', r['error_message'])
        self.assertEqual(set(r), RESULT_KEYS)
        self.assertEqual(r['diagnosis']['groups'], [])
        self.assert_gone('env-check-grandchild')

    def test_step_timeout_kills_the_whole_process_group(self):
        self.build_tree()
        proc, payload = self.run_apply(['--for', 'performance-verify', '--timeout', '1'],
                                      switches={'SETUP_STUB_ROUND1': 'fail:jdk',
                                                'SETUP_STUB_BUILD-ENV_MODE': 'hang-grandchild'},
                                      timeout=60)
        self.assertEqual(proc.returncode, 1)
        r = payload[KEY]
        self.assertEqual([(s['skill'], s['status']) for s in r['steps']],
                         [('flink-velox-build-env-prepare', 'failed')])
        step = r['steps'][0]
        self.assertIsNone(step['exit'])
        self.assertEqual(step['summary'], 'flink-velox-build-env-prepare did not finish within 1s')
        self.assertTrue(r['next_step'].startswith('see where it hangs: python3 '))
        self.assertEqual(r['error_message'],
                         'stopped at the flink-velox-build-env-prepare step (timeout)')
        self.assertEqual(self.calls('build-env')[0]['argv'][:2], ['apply', '--yes'])
        self.assert_gone('build-env-grandchild')

    def test_ctrl_c_and_sigterm_kill_the_whole_process_group_and_report_the_contract(self):
        # a child in its own session never sees the terminal's Ctrl-C: the tool
        # must take the group down itself and still answer in the contract shape
        for sig in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(sig=sig):
                self.build_tree()
                if self.capture.exists():
                    self.capture.unlink()
                self.approve(['--for', 'performance-verify'], {'SETUP_STUB_ROUND1': 'fail:jdk'})
                call = [sys.executable, str(SCRIPT), '--json', 'apply', '--yes-chain',
                        '--plan', self.PLAN, '--for', 'performance-verify', '--timeout', '60']
                proc = subprocess.Popen(call, cwd=str(self.project), env=self.env({
                    'SETUP_STUB_ROUND1': 'fail:jdk',
                    'SETUP_STUB_BUILD-ENV_MODE': 'hang-grandchild'}),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                deadline = time.time() + 30
                while not self.calls('build-env-grandchild') and proc.poll() is None:
                    self.assertLess(time.time(), deadline, 'the stub never hung behind its grandchild')
                    time.sleep(0.1)
                self.addCleanup(kill_if_alive, self.calls('build-env-grandchild')[0]['pid'])
                proc.send_signal(sig)
                out, err = proc.communicate(timeout=30)
                self.assertEqual(proc.returncode, 2, err)
                r = json.loads(out)[KEY]
                self.assertEqual(set(r), RESULT_KEYS)
                self.assertTrue(r['error_message'].startswith('tool aborted: interrupted'), r['error_message'])
                self.assertIn('killed as a whole process group', r['error_message'])
                self.assertEqual([(s['skill'], s['status']) for s in r['steps']],
                                 [('flink-velox-build-env-prepare', 'failed')])
                self.assertIn('interrupted', r['steps'][0]['summary'])
                self.assertIn('resumes where it stopped', r['next_step'])
                self.assertNotIn('Traceback', err)
                self.assert_gone('build-env-grandchild')

    # --- 11: the locator pass-through ------------------------------------------
    def test_locator_passthrough(self):
        self.build_tree()
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify', '--flink-home', '/p/flink',
                                       '--nexmark-home', '/nh', '--repos-dir', '/rd'], switches={
            'SETUP_STUB_ROUND1': 'fail:jdk,fail:flink-dist,lib=gfv'})
        self.assertEqual(proc.returncode, 0)
        # the diagnosis got all three locators in its own CLI form
        self.assertEqual(self.calls('env-check')[0]['argv'],
                         ['--goal', 'native', '--flink-home', '/p/flink', '--nexmark-home', '/nh',
                          '--repos-dir', '/rd', '--json'])
        # each install step got exactly the locators its own CLI takes
        cmds = {s['skill']: s['command'] for s in payload[KEY]['steps']}
        self.assertIn('--repos-dir /rd', cmds['flink-velox-build-env-prepare'])
        self.assertNotIn('--flink-home', cmds['flink-velox-build-env-prepare'])
        self.assertNotIn('--nexmark-home', cmds['flink-velox-build-env-prepare'])
        self.assertIn('--nexmark-home /nh', cmds['flink-velox-runtime-install'])
        self.assertIn('--repos-dir /rd', cmds['flink-velox-runtime-install'])
        self.assertNotIn('--flink-home', cmds['flink-velox-runtime-install'])
        self.assertIn('--prefix /p', cmds['flink-velox-runtime-install'])  # bound to the diagnosed installation
        self.assertIn('--flink-home /p/flink', cmds['flink-velox-cluster-switch'])
        self.assertNotIn('--repos-dir', cmds['flink-velox-cluster-switch'])
        # the e2e goal: stack-build takes flink-home and repos-dir
        self.capture.unlink()  # a fresh log: the round switches below count from one
        proc, payload = self.run_tool(['plan', '--for', 'e2e-verify', '--flink-home', '/p/flink',
                                       '--nexmark-home', '/nh', '--repos-dir', '/rd'])
        cmds = {s['skill']: s['command'] for s in payload[KEY]['steps']}
        self.assertIn('--flink-home /p/flink', cmds['flink-velox-stack-build'])
        self.assertIn('--repos-dir /rd', cmds['flink-velox-stack-build'])
        self.assertNotIn('--nexmark-home', cmds['flink-velox-stack-build'])
        # apply passes them through to the executed subprocess, as CLI only
        self.capture.unlink()
        proc, payload = self.run_apply(['--for', 'performance-verify',
                                       '--flink-home', '/p/flink', '--nexmark-home', '/nh',
                                       '--repos-dir', '/rd'], switches={
            'SETUP_STUB_ROUND1': 'fail:jdk', 'SETUP_STUB_ROUND2': 'all-green'})
        self.assertEqual(proc.returncode, 0)
        saw = self.calls('build-env')[0]
        self.assertEqual(saw['argv'], ['apply', '--yes', '--repos-dir', '/rd', '--json'])
        self.assertIsNone(saw['FLINK_HOME'])  # nothing is injected as an environment variable
        self.assertIsNone(saw['NEXMARK_HOME'])
        self.assertIsNone(saw['GFV_REPOS_DIR'])
        # left to discovery: no locator anywhere, the ambient env untouched
        self.capture.unlink()
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify'])
        self.assertEqual(self.calls('env-check')[0]['argv'], ['--goal', 'native', '--json'])
        self.assertIsNone(self.calls('env-check')[0]['FLINK_HOME'])
        # the e2e hand-off carries a pinned FLINK_HOME as the env prefix run-sql.sh reads
        self.capture.unlink()
        proc, payload = self.run_apply(['--for', 'e2e-verify', '--flink-home', '/p/flink'], switches={
            'SETUP_STUB_ROUND1': 'all-green,lib=gfv', 'SETUP_STUB_ROUND2': 'all-green'})
        self.assertEqual(proc.returncode, 0)
        self.assertIn('FLINK_HOME=/p/flink bash', payload[KEY]['next_step'])

    # --- 12: the hand-off commands run exactly as printed ----------------------
    def test_handoff_commands_run_as_printed(self):
        self.build_tree()
        # performance-verify: ready, the hand-off is one concrete command
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify'])
        cmd = re.search(r'run the benchmark: (python3 .+)$', payload[KEY]['next_step'])
        self.assertIsNotNone(cmd, payload[KEY]['next_step'])
        self.capture.unlink()
        rerun = subprocess.run(['bash', '-c', cmd.group(1)], cwd=str(self.base),
                               env=self.env(), capture_output=True, text=True, timeout=60)
        self.assertEqual(rerun.returncode, 0, rerun.stdout + rerun.stderr)
        self.assertEqual(self.calls('perf')[0]['argv'], ['run', '--yes'])
        # e2e-verify: the chain (switch banks the set) ends ready with both sides handed off
        self.capture.unlink()  # the apply's own diagnosis is round 1 again
        proc, payload = self.run_apply(['--for', 'e2e-verify'], switches={
            'SETUP_STUB_ROUND1': 'all-green,lib=gfv', 'SETUP_STUB_ROUND2': 'all-green'})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        r = payload[KEY]
        self.assertTrue(r['ready'])
        self.assertEqual([s['skill'] for s in r['steps']], ['flink-velox-cluster-switch'])
        self.assertEqual(self.calls('switch')[0]['argv'], ['apply', '--yes', '--to', 'native', '--json'])
        nxt = r['next_step']
        native = re.search(r'runs first\): (.+?); after the native', nxt)
        switch = re.search(r'user consent: (.+?); then the gfv', nxt)
        gfv = re.search(r'the gfv side: (.+?); finally', nxt)
        diff = re.search(r'the changelogs: (.+?) \(replace', nxt)
        for found in (native, switch, gfv, diff):
            self.assertIsNotNone(found, nxt)
        for cmd_text in (native.group(1), switch.group(1), gfv.group(1), diff.group(1)):
            ran = subprocess.run(['bash', '-c', cmd_text], cwd=str(self.base),
                                 env=self.env(), capture_output=True, text=True, timeout=60)
            self.assertEqual(ran.returncode, 0, cmd_text + ' -> ' + ran.stdout + ran.stderr)
        self.assertEqual(self.calls('run-sql')[0]['argv'][:1], ['native'])
        self.assertEqual(self.calls('run-sql')[1]['argv'][:1], ['gfv'])
        self.assertEqual(self.calls('diff')[0]['argv'],
                         ['e2e/out/NNN_intent.native.out', 'e2e/out/NNN_intent.gfv.out'])

    # --- 13: a missing check skill is NOT VERIFIED, nothing guessed ------------
    def test_missing_check_skill_is_not_verified(self):
        self.build_tree()
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify'], switches={
            'SETUP_STUB_ROUND1': 'missing:flink-velox-jdk-check'})
        self.assertEqual(proc.returncode, 1)
        r = payload[KEY]
        self.assertFalse(r['success'])
        self.assertFalse(r['ready'])
        self.assertEqual(r['steps'], [])  # no chain from a diagnosis that did not run
        self.assertIn('flink-velox-jdk-check', r['error_message'])
        self.assertIn('install the missing check skill(s) (flink-velox-jdk-check)', r['next_step'])
        # apply stops the same way, before executing anything
        self.approve(['--for', 'performance-verify'], {'SETUP_STUB_ROUND1': 'fail:jdk'})
        proc, payload = self.run_tool(['apply', '--yes-chain', '--plan', self.PLAN,
                                       '--for', 'performance-verify'], switches={
            'SETUP_STUB_ROUND1': 'missing:flink-velox-jdk-check'})
        self.assertEqual(proc.returncode, 1)
        self.assertEqual([c['stub'] for c in self.calls()], ['env-check'])
        # a missing install skill blocks the chain where its step would be
        self.build_tree(drop=('flink-velox-cluster-switch',))
        proc, payload = self.run_tool(['plan', '--for', 'performance-verify'],
                                      switches={'SETUP_STUB_ROUND1': 'all-green,lib=gfv'})
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(payload[KEY]['steps'], [])  # the switch step cannot be listed unrunnable
        self.assertIn('install the missing skill flink-velox-cluster-switch', payload[KEY]['next_step'])

    # --- 14: a step whose gap stays: no progress, no loop ----------------------
    def test_apply_stops_when_the_diagnosis_does_not_advance(self):
        self.build_tree()
        proc, payload = self.run_apply(['--for', 'performance-verify'], switches={
            'SETUP_STUB_ROUND1': 'fail:flink-dist',
            'SETUP_STUB_ROUND2': 'fail:flink-dist'})  # the step ran, the gap stayed
        self.assertEqual(proc.returncode, 1)
        r = payload[KEY]
        self.assertFalse(r['success'])
        self.assertIn('no progress', r['error_message'])
        self.assertIn('the diagnosis did not advance', r['next_step'])
        self.assertIn('flink-dist stub work order', r['next_step'])  # the layer's own order, verbatim
        self.assertEqual(len(self.calls('runtime')), 1)  # the step ran exactly once, no loop
        self.assertEqual(len(self.calls('env-check')), 2)

    # --- 15: the real tree holds the family this dispatches over --------------
    def test_real_family_integrity(self):
        # reads the real source tree only — no stubs, nothing executed
        expected = {
            'flink-velox-env/flink-velox-env-check/scripts/env_check.py',
            'flink-velox-install/flink-velox-build-env-prepare/scripts/build_env_prepare.py',
            'flink-velox-install/flink-velox-runtime-install/scripts/runtime_install.py',
            'flink-velox-install/flink-velox-stack-build/scripts/stack_build.py',
            'flink-velox-install/flink-velox-cluster-switch/scripts/cluster_switch.py',
            'flink-velox-performance-verify/scripts/performance_verify.py',
            'flink-velox-e2e-verify/scripts/run-sql.sh',
            'flink-velox-e2e-verify/scripts/changelog_diff.py',
        }
        for rel in expected:
            path = BIGDATA.joinpath(*rel.split('/'))
            self.assertTrue(path.is_file(), rel)
        skill_md = BIGDATA / 'flink-velox-setup' / 'SKILL.md'
        self.assertTrue(skill_md.is_file())
        text = skill_md.read_text(encoding='utf-8')
        m = re.search(r'^name:\s*(\S+)', text, re.M)
        self.assertTrue(m)
        self.assertEqual(m.group(1), 'flink-velox-setup')


if __name__ == '__main__':
    unittest.main()
