#!/usr/bin/env python3
"""setup.py — the goal-driven thin dispatcher over the flink-velox family.

One command takes a machine from whatever it is to ready-for-the-goal:
--for performance-verify (run the native-side benchmark) or --for e2e-verify
(run the double-sided SQL verification). The diagnosis is never made here — the
first layer (flink-velox-env-check) runs as a subprocess (--goal native for the
benchmark, --goal build for the double run) and its group gaps are translated
into the install family's own commands: build_env / repos / java gaps become
flink-velox-build-env-prepare apply --yes, flink / nexmark gaps become
flink-velox-runtime-install apply --yes, a GlutenFlink set not confirmed in lib
(e2e-verify only) becomes flink-velox-stack-build apply --yes, and a lib that is
not the native build or a failing cluster group becomes flink-velox-cluster-switch
apply --yes --to native — repairs first, the switch last (a stack-build is
not scheduled when the backup beside lib already holds a set the switch can
restore, asked of the switch's own read-only plan). runtime-install's --prefix is
bound to the installation the diagnosis looked at (an explicit --flink-home, else
the home the flink check verified); a home the installer cannot represent is
blocked before anything runs, and every hand-off command names that same home.
This skill only orders
and delegates: every step runs as a subprocess in its own session (python3
<script> apply --yes --json, install timeout default 3600s), one that does not
finish in time is killed as a whole process group — the dnf / mvn / git / flink
grandchildren it spawned included, never left running behind a step reported
as timed out — and nothing is probed or reimplemented here.

plan (the default) prints the exact chain — every step with its interpreter and
absolute path — and executes nothing: zero writes outside the optional --out
file. apply --yes-chain delegates the chain one step at a time and re-diagnoses
after every step, so the chain follows the machine: a gap an earlier step
satisfied is skipped, a gap that stays after its own step ran is reported as no
progress instead of looping, and the first failing step stops the run with
steps / changes kept, the diagnosis re-taken after that step and next_step
pointing at the fix; Ctrl-C and SIGTERM kill the delegation in flight the same
way a timeout does (the step recorded as interrupted, exit 2, the full contract
shape). The e2e-verify goal ends
with the cluster switched to the native build (the double run starts there) and
the GlutenFlink set banked by that same switch into <lib>.gfv-backup — which the
check family cannot see, so the chain rebuilds the set whenever lib holds the
native build, and only a switch that ran marks it banked.

The consent gate: the sub-skills' own --yes flags are the user-consent records
of the install family; plan --out FILE records the chain for approval, and
apply needs --yes-chain together with --plan FILE naming that record: the chain
the record lists is the only chain that may run — apply re-diagnoses after every
step and skips what is already satisfied, but a step the record does not list
(the machine changed since the plan, or a step's effect exposed a new gap) is
never run; the run stops (exit 1) for a new plan and a new --yes-chain. A bare
--yes is not accepted (it is the sub-skills' flag, and not a prefix of
--yes-chain either); nothing is ever consented silently.

Usage:
  setup.py plan --for {performance-verify,e2e-verify} [--flink-home DIR] [--nexmark-home DIR]
                [--repos-dir DIR] [--timeout SEC] [--json] [--out FILE [--overwrite]]
  setup.py apply --yes-chain --plan FILE --for {performance-verify,e2e-verify} [the same options]

Exit codes: plan 0 the chain was produced (ready or not), 1 the diagnosis is not
verifiable or a needed install skill is not installed; apply 0 the goal is
reached (the final diagnosis is green and on the native side), 1 the run stopped
(failed step, a step outside the approved plan, no progress, not verifiable);
both 2 a refused --out, apply refused to start (no --yes-chain, no or unusable
--plan), an interrupted run, or a tool error (JSON in the full contract shape,
error_message "tool aborted: ...").

Test seam, used by the tier-A case only: SETUP_SKILLS_ROOT points at the skills
root to resolve every sibling skill from (authoritative — nothing else searched).
"""
import argparse
import datetime
import json
import os
import re
import shlex
import signal
import stat
import subprocess
import sys

KEY = 'flink_velox_setup_result'
SCRIPT = os.path.realpath(__file__)

# Install-family steps are long: package installs, clones, maven builds, restarts.
DEFAULT_TIMEOUT = 3600

# --for -> the first layer's own goal switch.
GOALS = {'performance-verify': 'native', 'e2e-verify': 'build'}

# (skill, script candidates relative to the skills root). The first candidate is
# the source-tree shape (the skill under its sub-family directory), the second
# the flat installed shape (<config>/skills/<skill>/) — the installer flattens
# every sub-family away, so a skill beside this skill in one layout is found in
# the other too. Downstream skills sit directly under the root in both.
SKILLS = {
    'flink-velox-env-check': ('flink-velox-env/flink-velox-env-check/scripts/env_check.py',
                              'flink-velox-env-check/scripts/env_check.py'),
    'flink-velox-build-env-prepare': ('flink-velox-install/flink-velox-build-env-prepare/scripts/build_env_prepare.py',
                                      'flink-velox-build-env-prepare/scripts/build_env_prepare.py'),
    'flink-velox-runtime-install': ('flink-velox-install/flink-velox-runtime-install/scripts/runtime_install.py',
                                     'flink-velox-runtime-install/scripts/runtime_install.py'),
    'flink-velox-stack-build': ('flink-velox-install/flink-velox-stack-build/scripts/stack_build.py',
                                'flink-velox-stack-build/scripts/stack_build.py'),
    'flink-velox-cluster-switch': ('flink-velox-install/flink-velox-cluster-switch/scripts/cluster_switch.py',
                                    'flink-velox-cluster-switch/scripts/cluster_switch.py'),
    'flink-velox-performance-verify': ('flink-nexmark/flink-velox-performance-verify/scripts/performance_verify.py',
                                       'flink-velox-performance-verify/scripts/performance_verify.py'),
    'flink-velox-e2e-verify': ('flink-native/flink-velox-e2e-verify/scripts/run-sql.sh',
                               'flink-velox-e2e-verify/scripts/run-sql.sh'),
    'changelog-diff': ('flink-native/flink-velox-e2e-verify/scripts/changelog_diff.py',
                       'flink-velox-e2e-verify/scripts/changelog_diff.py'),
}

# Which locator flags each delegated skill takes (its own CLI form); a locator a
# skill does not take is left to that skill's own discovery.
LOCATORS = {
    'flink-velox-env-check': ('flink-home', 'nexmark-home', 'repos-dir'),
    'flink-velox-build-env-prepare': ('repos-dir',),
    'flink-velox-runtime-install': ('nexmark-home', 'repos-dir'),
    'flink-velox-stack-build': ('flink-home', 'repos-dir'),
    'flink-velox-cluster-switch': ('flink-home',),
    'flink-velox-performance-verify': ('flink-home', 'nexmark-home'),
}

STATUS = {'ok': 'OK       ', 'warn': 'WARN     ', 'fail': 'FAIL     ',
          'disabled': 'DISABLED ', 'missing': 'MISSING  '}
STEP_MARKS = {'planned': 'PLANNED  ', 'done': 'DONE     ', 'failed': 'FAILED   '}


class ToolError(Exception):
    """The tool itself failed (a diagnosis that did not happen); never a machine state."""


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec='seconds')


def cut(text, limit=200):
    return ' '.join(str(text or '').split())[:limit]


def skills_roots():
    """SETUP_SKILLS_ROOT is authoritative (the tier-A stub family); otherwise search
    both the immediate parent directory (flat install <config>/skills/ or same
    subdomain) and the enclosing domain root (skills/domains/bigdata-stream/)."""
    explicit = os.environ.get('SETUP_SKILLS_ROOT')
    if explicit:
        return (explicit,)
    sub_or_flat = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return (sub_or_flat, os.path.dirname(sub_or_flat))


def skill_path(skill):
    for root in skills_roots():
        for rel in SKILLS[skill]:
            path = os.path.join(root, *rel.split('/'))
            if os.path.isfile(path):
                return os.path.realpath(path)
    return None


def missing_skill_note(skill):
    return 'install the missing skill %s (its script is not beside this skill)' % skill


def kill_group(proc):
    """Take a hung delegation down whole: it runs in its own session, and the
    group signal reaches the dnf / mvn / git / flink grandchildren it spawned —
    killing the direct child alone would leave them running on the machine."""
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        return
    except OSError:
        pass
    try:
        proc.kill()
    except OSError:
        pass


def raise_interrupt(signum, frame):
    """SIGTERM takes the path Ctrl-C takes: the delegation in flight is killed
    as a whole process group instead of outliving this tool."""
    raise KeyboardInterrupt()


def run_delegated(argv, timeout):
    """One delegated skill: a subprocess in its own session with stdout / stderr
    captured. One that does not finish within the timeout is killed as a whole
    process group first and subprocess.TimeoutExpired is raised after — so a
    step reported as timed out has really stopped changing the machine."""
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            start_new_session=True)
    try:
        out, err = proc.communicate(timeout=timeout)
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        kill_group(proc)  # Ctrl-C / SIGTERM do not reach a child in its own session: take it down here
        proc.communicate()  # reap; the group is dead, so the pipes close
        raise
    return subprocess.CompletedProcess(argv, proc.returncode, out, err)


# --- the diagnosis (first layer, delegated) ----------------------------------
def diagnose_argv(opts):
    argv = [sys.executable, skill_path('flink-velox-env-check'),
            '--goal', GOALS[opts['for_']]]
    for flag in LOCATORS['flink-velox-env-check']:
        value = opts['locators'].get(flag)
        if value is not None:
            argv += ['--' + flag, value]
    return argv + ['--json']


def diagnose(opts):
    """Run flink-velox-env-check as a subprocess and return its result dict.
    A diagnosis that crashes, times out, prints nothing usable or aborted itself
    is a tool error (exit 2): the orchestrator does not invent a diagnosis. A
    diagnosis that refused to start (env-check's own exit 2 for an explicit
    locator it will not fall back from, the reason on stderr) is reported with
    that reason verbatim."""
    path = skill_path('flink-velox-env-check')
    if path is None:
        return None
    try:
        proc = run_delegated(diagnose_argv(opts), opts['timeout'])
    except subprocess.TimeoutExpired:
        raise ToolError('flink-velox-env-check did not finish within %ss' % opts['timeout'])
    except KeyboardInterrupt:
        raise ToolError('flink-velox-env-check was interrupted — killed as a whole process group')
    except OSError as exc:
        raise ToolError('flink-velox-env-check did not run: %s' % (exc.strerror or exc))
    try:
        payload = json.loads(proc.stdout)
        r = payload[next(k for k in payload if k.endswith('_result'))]
        if not isinstance(r, dict):
            raise TypeError('not an object')
    except (ValueError, StopIteration, TypeError):
        reason = cut(proc.stderr.decode('utf-8', 'replace'), 300)
        raise ToolError('flink-velox-env-check produced no result (exit %s)%s'
                        % (proc.returncode, ': ' + reason if reason else ''))
    if str(r.get('error_message') or '').startswith('tool aborted'):
        raise ToolError('flink-velox-env-check aborted: %s' % r['error_message'])
    return r


def digest(result):
    """The summary of a diagnosis this tool reports and works from: the six
    groups with per-check name / skill / status / detail / next_step, the
    family-wide missing roll-up and the layer's own next_step, verbatim."""
    return {'goal': result.get('goal'),
            'success': bool(result.get('success')),
            'groups': [{'name': g.get('name'),
                        'checks': [{'name': c.get('name'), 'skill': c.get('skill'),
                                    'status': c.get('status'), 'detail': cut(c.get('detail'), 200),
                                    # next_step uncut: the flink-dist check's
                                    # 'ready: Flink <v> at <path>' is parsed for the
                                    # verified home, and a cut path is a wrong home
                                    'next_step': c.get('next_step'),
                                    'build': c.get('build')}
                                   for c in g.get('checks') or []]}
                       for g in result.get('groups') or []],
            'missing': list(result.get('missing') or []),
            'next_step': cut(result.get('next_step'), 400)}


def empty_digest(goal):
    return {'goal': goal, 'success': False, 'groups': [], 'missing': [], 'next_step': ''}


def group_checks(d, name):
    return next((g['checks'] for g in d['groups'] if g['name'] == name), [])


def check(d, name):
    return next((c for g in d['groups'] for c in g['checks'] if c['name'] == name), None)


def failed(checks):
    return [c for c in checks if c['status'] == 'fail']


def unverified(d):
    return [c for g in d['groups'] for c in g['checks'] if c['status'] == 'missing']


def lib_build(d):
    """What the lib group's own check says lib holds: the structured build it
    reports ('native' / 'gfv' / 'partial', passed through by env-check as the
    check's build field — present even when the check warns, duplicate jars
    say), else the build its contract texts name (an env-check older than that
    field). None = no verdict at all: the check failed, or warned its way out
    of the one the texts carry — read as unconfirmed, never as non-native."""
    c = check(d, 'lib-state')
    if c is None:
        return None
    if c.get('build') in ('native', 'gfv', 'partial'):
        return c['build']
    text = ' '.join([c.get('detail') or '', c.get('next_step') or ''])
    if 'holds the gfv build' in text:
        return 'gfv'
    if 'holds the native build' in text:
        return 'native'
    return None


def lib_unknown(d):
    """True when lib-state warned (duplicate jars, say) and no build verdict
    survived — an env-check without the build field. Nothing may be scheduled
    on it: a switch would restart a cluster that may well be native already,
    a rebuild would compile a whole stack for a gap that may not exist; the
    first layer's own work order for the warning is the honest next step."""
    c = check(d, 'lib-state')
    return bool(c) and c.get('status') == 'warn' and lib_build(d) is None


RUNTIME_INSTALL = 'flink-velox-runtime-install'


def flink_home_verified(d, opts):
    """The Flink installation the diagnosis verified — the one every hand-off
    and the install target are bound to. An explicit --flink-home is the sole
    target by the family rule; otherwise the flink-dist check's own contract
    text names it ('ready: Flink <version> at <path>'), which env-check passes
    through verbatim as that check's detail. None when neither is known (the
    flink check itself failing with no explicit home)."""
    explicit = opts['locators'].get('flink-home')
    if explicit is not None:
        return explicit
    c = check(d, 'flink-dist')
    if c is None or c['status'] not in ('ok', 'warn'):  # a warned check still verified its Flink
        return None
    # env-check rewrites a warned check's detail into 'warning: ...' and keeps the
    # check's own text in next_step: that is where 'ready: Flink <v> at <path>' lives
    for text in (c.get('next_step'), c.get('detail')):
        m = re.match(r'^ready: Flink \S+ at (.+?)(?: \(warnings above\))?$', text or '')
        if m:
            home = m.group(1)
            # only a Flink that is really there binds a target: a path the check
            # verified exists, so one without bin/flink is a misread (a cut or
            # mangled text), never an installation to install into
            return home if os.path.isfile(os.path.join(home, 'bin', 'flink')) else None
    return None


def install_prefix(home):
    """The --prefix flink-velox-runtime-install needs to install into <home>, or
    None when the installer cannot represent that home: it creates
    <prefix>/flink-<version>/ and the <prefix>/flink symlink, so the only home
    it can ever target is a directory literally named flink."""
    if not home:
        return None
    home = home.rstrip(os.sep) or os.sep
    return os.path.dirname(home) if os.path.basename(home) == 'flink' else None


def install_target_problem(home):
    """Why runtime-install cannot fix the installation the diagnosis looks at,
    or None — found before anything runs: a step that repaired another
    installation would leave the gap in place (no progress) and the other
    Flink changed."""
    if home and install_prefix(home) is None:
        return ('%s installs <prefix>/flink-<version>/ and the <prefix>/flink symlink; it '
                'cannot target the Flink home %s — point --flink-home at <prefix>/flink (what '
                'the installer creates), or install that directory by hand' % (RUNTIME_INSTALL, home))
    return None


BACKUP_DIRNAME = 'lib.gfv-backup'  # where flink-velox-cluster-switch banks the GlutenFlink set


def backup_state(opts, home):
    """('none' | 'restorable' | 'clash', note): what sits beside lib as
    <home>/lib.gfv-backup. No jar there is 'none' (a rebuild is free). A backup
    is judged by flink-velox-cluster-switch itself, read-only — its plan --to
    gfv applies the completeness rule stack-build deploys by (components plus
    runtime dependencies): 'restorable' when it would move the set back whole
    (the rebuild is unnecessary, and redeploying next to it would make the
    switch back to native refuse over same-named jars), 'clash' when it refuses
    (incomplete or at odds with lib — a rebuilt set would meet those jars on
    the switch back) with the switch's own words in the note."""
    try:
        entries = [n for n in os.listdir(os.path.join(home, BACKUP_DIRNAME)) if n.endswith('.jar')]
    except OSError:
        return 'none', ''
    if not entries:
        return 'none', ''
    path = skill_path('flink-velox-cluster-switch')
    if path is None:
        return 'none', ''
    argv = [sys.executable, path, 'plan', '--to', 'gfv', '--json', '--flink-home', home]
    try:
        proc = run_delegated(argv, opts['timeout'])
    except (subprocess.TimeoutExpired, OSError) as exc:
        return 'clash', 'the switch\'s plan did not answer (%s)' % (getattr(exc, 'strerror', None) or exc)
    try:
        payload = json.loads(proc.stdout)
        r = payload[next(k for k in payload if k.endswith('_result'))]
    except (ValueError, StopIteration):
        return 'clash', 'the switch\'s plan produced no result (exit %s)' % proc.returncode
    if not isinstance(r, dict) or not r.get('success'):
        return 'clash', r.get('error_message') or 'the switch found no Flink installation to plan for'
    # the switch's plan answers success=True even when it refuses a step: the
    # verdict is the steps' status — a blocked step is the refusal, its own
    # words the reason (an incomplete backup, same-named jars in lib)
    blocked = [st for st in (r.get('steps') or []) if isinstance(st, dict) and st.get('status') == 'blocked']
    if blocked:
        return 'clash', blocked[0].get('detail') or blocked[0].get('fix') or 'the switch refuses a step'
    return 'restorable', ''


def assess_backup(d, opts, home, gfv_banked):
    """Whether the GlutenFlink set counts as banked this round, and whether the
    backup beside lib is in the way: banked when a switch of this run moved the
    set into the backup, or when the backup already holds a restorable set (a
    previous run's, or this run's before an interrupt). opts['backup_clash']
    carries the switch's reason when the backup cannot be moved back — a
    rebuild scheduled on top of it is blocked by the caller. Only asked when a
    rebuild would otherwise be scheduled: lib not already the GlutenFlink build."""
    opts['backup_clash'] = None
    if gfv_banked or opts['for_'] != 'e2e-verify' or lib_build(d) == 'gfv' or not home:
        return gfv_banked
    state, note = backup_state(opts, home)
    if state == 'restorable':
        return True
    if state == 'clash':
        opts['backup_clash'] = note
    return gfv_banked


def backup_clash_problem(opts, home):
    if not opts.get('backup_clash'):
        return None
    return ('the GlutenFlink backup beside lib cannot be moved back as a complete set (%s), and a '
            'rebuilt set would clash with it on the switch back to native — complete or clean %s '
            'by hand, then rerun plan' % (opts['backup_clash'], os.path.join(home, BACKUP_DIRNAME)))


# --- the translation: diagnosis gaps -> the install family's own commands -----
def gap_list(d, opts, gfv_banked):
    """The pending gaps in chain order (repairs first, the switch last), each
    with its install-family step and the reason. An empty list is the goal
    state: the diagnosis green and on the native build. runtime-install's step
    says where it will install: bound to the diagnosed home when one is known
    (explicit --flink-home, or the one the flink check verified), the
    installer's default prefix otherwise — the flink check failing with no
    explicit home names no path env-check passes on."""
    gaps = []
    prep = [c for g in ('build_env', 'repos', 'java') for c in failed(group_checks(d, g))]
    if prep:
        gaps.append({'skill': 'flink-velox-build-env-prepare', 'extra': [],
                     'why': 'the build-preparation side reports gaps: ' + '; '.join(
                         cut('%s: %s' % (c['name'], c.get('detail')), 120) for c in prep[:3])})
    runtime = failed(group_checks(d, 'flink')) + \
        [c for c in group_checks(d, 'cluster') if c['name'] == 'nexmark' and c['status'] == 'fail']
    if runtime:
        why = 'the flink side reports gaps: ' + '; '.join(
            cut('%s: %s' % (c['name'], c.get('detail')), 120) for c in runtime[:3])
        if install_prefix(opts.get('home')) is None:
            why += ('; install target: the installer\'s default prefix (/opt) — no --flink-home was given '
                    'and the flink check named no verified home; pass --flink-home <prefix>/flink to bind '
                    'the install to that installation')
        else:
            why += '; install target: %s (the diagnosed Flink home)' % opts['home']
        gaps.append({'skill': RUNTIME_INSTALL, 'extra': [], 'why': why})
    stack_needed = (opts['for_'] == 'e2e-verify' and not gfv_banked
                    and lib_build(d) != 'gfv' and not lib_unknown(d))
    if stack_needed:
        lib = check(d, 'lib-state')
        gaps.append({'skill': 'flink-velox-stack-build', 'extra': [],
                     'why': 'the GlutenFlink set is not confirmed in lib (%s) — the double run '
                            'needs the GlutenFlink side built' %
                            ('lib-state: ' + cut(lib.get('detail'), 120) if lib else 'no lib verdict')})
    switch = []
    if stack_needed:
        switch.append('the stack-build deploy leaves lib holding the GlutenFlink build')
    elif lib_build(d) != 'native' and not lib_unknown(d):
        switch.append('lib is not the native build (%s)' % (lib_build(d) or 'unconfirmed'))
    switch += ['cluster: ' + cut(c.get('detail'), 120) for c in failed(group_checks(d, 'cluster'))
               if c['name'] != 'nexmark']
    if switch:
        gaps.append({'skill': 'flink-velox-cluster-switch', 'extra': ['--to', 'native'],
                     'why': ('the run starts on the native side: ' if opts['for_'] == 'e2e-verify' else
                             'the native side needs a lib without gluten/velox jar: ') + '; '.join(switch)})
    return gaps


def step_locator_args(skill, opts):
    """The locator flags a delegated skill takes, in its own CLI form: the ones
    the user passed, plus — for runtime-install only — the install target bound
    to the installation the diagnosis verified (--prefix <parent of the home>;
    an unrepresentable home is blocked before the step is built)."""
    args = []
    for flag in LOCATORS.get(skill, ()):
        value = opts['locators'].get(flag)
        if value is not None:
            args += ['--' + flag, value]
    if skill == RUNTIME_INSTALL and install_target_problem(opts.get('home')) is None:
        prefix = install_prefix(opts.get('home'))
        if prefix is not None:
            args += ['--prefix', prefix]
    return args


def step_argv(skill, extra, opts, path):
    return [sys.executable, path, 'apply', '--yes'] + list(extra) \
        + step_locator_args(skill, opts) + ['--json']


def step_command(skill, extra, opts, path):
    parts = ['python3', shlex.quote(path), 'apply', '--yes'] + list(extra)
    parts += [shlex.quote(a) for a in step_locator_args(skill, opts)]
    parts.append('--json')
    return ' '.join(parts)


def command_line(opts, command):
    """This tool's own rerun line, interpreter and absolute script path included."""
    parts = ['python3', shlex.quote(SCRIPT), command, '--for', opts['for_']]
    for flag in ('flink-home', 'nexmark-home', 'repos-dir'):
        value = opts['locators'].get(flag)
        if value is not None:
            parts += ['--' + flag, shlex.quote(value)]
    if opts['explicit_timeout'] is not None:
        parts += ['--timeout', str(opts['timeout'])]
    return ' '.join(parts)


PLAN_RECORD = 'setup-plan.json'


def plan_command(opts, overwrite=False):
    """The line that records a plan for approval: plan --out <record>."""
    return command_line(opts, 'plan') + ' --out %s%s' % (
        shlex.quote(opts['out'] or PLAN_RECORD), ' --overwrite' if overwrite else '')


def apply_command(opts):
    """The line that executes an approved plan: apply --yes-chain --plan <record>
    — the record apply was pointed at, else the one plan just wrote (--out),
    else the default name: never a name other than the record in hand."""
    return command_line(opts, 'apply --yes-chain --plan %s'
                        % shlex.quote(opts['plan'] or opts.get('out') or PLAN_RECORD))


# --- the terminal hand-off: the downstream skill's own command ---------------
def handoff(opts, home):
    """The command(s) the goal hands over to once the environment is ready, or a
    work order for the missing downstream skill. Every command names the Flink
    installation the diagnosis verified (home): run-sql.sh reads FLINK_HOME from
    the environment, so it travels as an env prefix; the mid-run switch and the
    benchmark take --flink-home. Without it the hand-off would lean on each
    skill's own discovery — which, from another shell or without the env var,
    is not the installation that was just verified."""
    if opts['for_'] == 'performance-verify':
        path = skill_path('flink-velox-performance-verify')
        if path is None:
            return ('goal performance-verify is ready; %s, then rerun plan'
                    % missing_skill_note('flink-velox-performance-verify'))
        parts = ['python3', shlex.quote(path), 'run', '--yes']
        for flag in LOCATORS['flink-velox-performance-verify']:
            value = opts['locators'].get(flag)
            if value is not None:
                parts += ['--' + flag, shlex.quote(value)]
        if home is not None and opts['locators'].get('flink-home') is None:
            parts += ['--flink-home', shlex.quote(home)]
        return 'goal performance-verify is ready: run the benchmark: ' + ' '.join(parts)
    missing = [s for s, p in (('flink-velox-e2e-verify', skill_path('flink-velox-e2e-verify')),
                               ('changelog-diff', skill_path('changelog-diff')),
                               ('flink-velox-cluster-switch', skill_path('flink-velox-cluster-switch')))
               if p is None]
    if missing:
        return ('goal e2e-verify is ready; install the missing skill(s) (%s), then rerun plan'
                % ', '.join(missing))
    run_sql = skill_path('flink-velox-e2e-verify')
    diff = skill_path('changelog-diff')
    switch = skill_path('flink-velox-cluster-switch')
    env = 'FLINK_HOME=%s ' % shlex.quote(home) if home is not None else ''
    cmd_native = env + 'bash %s native e2e/sql/NNN_intent.sql e2e/out/NNN_intent.native.out' % shlex.quote(run_sql)
    cmd_switch = 'python3 %s apply --yes --to gfv%s' % (
        shlex.quote(switch),
        (' --flink-home ' + shlex.quote(home)) if home is not None else '')
    cmd_gfv = env + 'bash %s gfv e2e/sql/NNN_intent.sql e2e/out/NNN_intent.gfv.out' % shlex.quote(run_sql)
    cmd_diff = 'python3 %s e2e/out/NNN_intent.native.out e2e/out/NNN_intent.gfv.out' % shlex.quote(diff)
    return ('goal e2e-verify is ready (the native side runs first): %s; after the native side '
            'completes, switch with the user consent: %s; then the gfv side: %s; finally compare the '
            'changelogs: %s (replace NNN_intent with your case id)'
            % (cmd_native, cmd_switch, cmd_gfv, cmd_diff))


def ready_state(d, opts, gfv_banked):
    """ready: the latest diagnosis is green and the machine is on the native
    build — and for the double run, the GlutenFlink set was banked by a switch
    of this run (the check family cannot see the backup directory)."""
    return bool(d['success']) and lib_build(d) == 'native' and \
        (opts['for_'] == 'performance-verify' or gfv_banked)


# --- result assembly ----------------------------------------------------------
def result(opts, command, success, d, steps, changes, next_step, error, ready):
    return {KEY: {'success': success, 'command': command, 'for': opts['for_'], 'ready': ready,
                  'diagnosis': d, 'steps': steps, 'changes': changes, 'next_step': next_step,
                  'error_message': error, 'checked_at': now()}}


def parse_sub(proc):
    """(success, changes, note) from a sub skill's first *_result, or None when
    nothing usable was printed."""
    try:
        payload = json.loads(proc.stdout)
        r = payload[next(k for k in payload if k.endswith('_result'))]
        if not isinstance(r, dict):
            raise TypeError('not an object')
    except (ValueError, StopIteration, TypeError):
        return None
    changes = r.get('changes') if isinstance(r.get('changes'), list) else []
    return {'success': bool(r.get('success')), 'changes': changes,
            'note': cut(r.get('next_step') or r.get('error_message') or 'ok')}


# --- plan ---------------------------------------------------------------------
def run_plan(opts):
    if skill_path('flink-velox-env-check') is None:
        return result(opts, 'plan', False, empty_digest(GOALS[opts['for_']]), [], [],
                      missing_skill_note('flink-velox-env-check'),
                      missing_skill_note('flink-velox-env-check'), False), 1
    d = digest(diagnose(opts))
    missing = unverified(d)
    if missing:
        return result(opts, 'plan', False, d, [], [],
                      'install the missing check skill(s) (%s), then rerun %s'
                      % (', '.join(c['skill'] for c in missing), plan_command(opts)),
                      'not verified: %d check skill(s) not installed: %s'
                      % (len(missing), ', '.join(c['skill'] for c in missing)), False), 1
    home = flink_home_verified(d, opts)
    opts['home'] = home  # the install target of a runtime-install step reads it off the options record
    banked = assess_backup(d, opts, home, False)
    steps, blocked = [], None
    for gap in gap_list(d, opts, banked):
        skill = gap['skill']
        if skill == 'flink-velox-stack-build' and backup_clash_problem(opts, home):
            blocked = backup_clash_problem(opts, home)  # a rebuild on top of a backup in the way
            break
        if skill == RUNTIME_INSTALL:
            blocked = install_target_problem(home)  # the installer cannot repair this home: say so
            if blocked:
                break
        path = skill_path(skill)
        if path is None:
            blocked = missing_skill_note(skill)
            break
        steps.append({'skill': skill, 'command': step_command(skill, gap['extra'], opts, path),
                      'why': gap['why'], 'status': 'planned', 'exit': None, 'summary': ''})
    if blocked:
        return result(opts, 'plan', False, d, steps, [],
                      '%s, then rerun %s' % (blocked, plan_command(opts)),
                      'incomplete chain: ' + blocked, False), 1
    ready = ready_state(d, opts, banked)
    if ready:
        next_step, error = handoff(opts, home), ''
    elif lib_unknown(d):
        # nothing was scheduled on a verdict the diagnosis could not deliver:
        # the warning's own work order (remove the stale jars, restart) is the fix
        lib = check(d, 'lib-state')
        next_step = ('the lib build could not be confirmed (%s) — nothing was scheduled on it; %s, '
                     'then rerun %s' % (cut(lib.get('detail'), 160),
                                        lib.get('next_step') or 'resolve the lib-state warning',
                                        plan_command(opts)))
        error = 'the lib build is unconfirmed: ' + cut(lib.get('detail'), 160)
    elif opts['out']:
        next_step = ('run %s to execute exactly the chain recorded above (--yes-chain consents to the '
                     'chain the plan record lists; apply never runs a step outside it); when the goal '
                     'is ready, the hand-off is: %s' % (apply_command(opts), handoff(opts, home)))
    else:
        next_step = ('run %s to record this chain for approval and show it to the user, then run %s '
                     '(--yes-chain consents to the chain the plan record lists; apply never runs a '
                     'step outside it); when the goal is ready, the hand-off is: %s'
                     % (plan_command(opts), apply_command(opts), handoff(opts, home)))
    if not ready and not lib_unknown(d):
        error = 'the goal is not ready: %d step(s) in the chain' % len(steps)
    return result(opts, 'plan', True, d, steps, [], next_step, error, ready), 0


def rediagnose(d, opts):
    """The diagnosis after a step that stopped the chain: what the machine looks
    like now that the step ran, timed out or died — the diagnosis from before the
    step is not the state the caller is left with. The one from before is kept
    when the re-diagnosis itself fails: the step's own failure is the primary fact."""
    try:
        return digest(diagnose(opts))
    except ToolError:
        return d


# --- apply --------------------------------------------------------------------
def run_apply(opts):
    if skill_path('flink-velox-env-check') is None:
        return result(opts, 'apply', False, empty_digest(GOALS[opts['for_']]), [], [],
                      missing_skill_note('flink-velox-env-check'),
                      missing_skill_note('flink-velox-env-check'), False), 1
    steps, changes = [], []
    d = empty_digest(GOALS[opts['for_']])
    gfv_banked = False
    banked = False
    approved = opts['approved']  # the approved plan's chain, command for command: the only steps that may run
    try:
        while True:
            d = digest(diagnose(opts))  # re-diagnosed after every step: the chain follows the machine
            missing = unverified(d)
            if missing:
                return result(opts, 'apply', False, d, steps, changes,
                              'install the missing check skill(s) (%s), then rerun %s'
                              % (', '.join(c['skill'] for c in missing), apply_command(opts)),
                              'not verified: %d check skill(s) not installed: %s'
                              % (len(missing), ', '.join(c['skill'] for c in missing)), False), 1
            home = flink_home_verified(d, opts)
            opts['home'] = home
            banked = assess_backup(d, opts, home, gfv_banked)
            gaps = gap_list(d, opts, banked)
            if not gaps:
                break
            gap = gaps[0]
            skill = gap['skill']
            if skill == 'flink-velox-stack-build' and backup_clash_problem(opts, home):
                return result(opts, 'apply', False, d, steps, changes,
                              '%s, then rerun %s' % (backup_clash_problem(opts, home), plan_command(opts, overwrite=True)),
                              'incomplete chain: ' + backup_clash_problem(opts, home), False), 1
            if skill == RUNTIME_INSTALL and install_target_problem(home):
                return result(opts, 'apply', False, d, steps, changes,
                              '%s, then rerun %s' % (install_target_problem(home), plan_command(opts, overwrite=True)),
                              'incomplete chain: ' + install_target_problem(home), False), 1
            if skill not in approved:
                return result(opts, 'apply', False, d, steps, changes,
                              'a step outside the approved plan is now needed: %s — the machine changed '
                              'since the plan; rerun %s to see the current chain, show it to the user, '
                              'then rerun %s' % (skill, plan_command(opts, overwrite=True), apply_command(opts)),
                              'stopped before %s: not in the approved plan' % skill, False), 1
            path = skill_path(skill)
            if path is None:
                return result(opts, 'apply', False, d, steps, changes,
                              '%s, then rerun %s' % (missing_skill_note(skill),
                                                     apply_command(opts)),
                              'incomplete chain: ' + missing_skill_note(skill), False), 1
            command = step_command(skill, gap['extra'], opts, path)
            if command != approved[skill]:
                # the consent is to a command, not to a skill: other locators on
                # apply, or a home the diagnosis now names elsewhere (and so
                # another --prefix), would run a step the user never saw
                return result(opts, 'apply', False, d, steps, changes,
                              'the %s step this run would execute differs from the one in the approved '
                              'plan — approved: %s; now: %s — rerun %s to see the current chain, show '
                              'it to the user, then rerun %s'
                              % (skill, approved[skill], command, plan_command(opts, overwrite=True),
                                 apply_command(opts)),
                              'stopped before %s: not the command in the approved plan' % skill, False), 1
            if any(s['command'] == command for s in steps):
                return result(opts, 'apply', False, d, steps, changes,
                              'the diagnosis did not advance after %s — fix the underlying gap (%s), '
                              'then rerun %s' % (command, d['next_step'], apply_command(opts)),
                              'no progress: %s ran but the gap it covers is still reported' % skill,
                              False), 1
            try:
                proc = run_delegated(step_argv(skill, gap['extra'], opts, path), opts['timeout'])
            except KeyboardInterrupt:
                steps.append({'skill': skill, 'command': command, 'why': gap['why'],
                              'status': 'failed', 'exit': None,
                              'summary': 'interrupted — killed as a whole process group'})
                raise
            except subprocess.TimeoutExpired:
                steps.append({'skill': skill, 'command': command, 'why': gap['why'],
                              'status': 'failed', 'exit': None,
                              'summary': '%s did not finish within %ss' % (skill, opts['timeout'])})
                return result(opts, 'apply', False, rediagnose(d, opts), steps, changes,
                              'see where it hangs: %s' % command,
                              'stopped at the %s step (timeout)' % skill, False), 1
            except OSError as exc:
                steps.append({'skill': skill, 'command': command, 'why': gap['why'],
                              'status': 'failed', 'exit': None,
                              'summary': '%s did not run: %s' % (skill, exc.strerror or exc)})
                return result(opts, 'apply', False, rediagnose(d, opts), steps, changes,
                              "see the skill's own error: %s" % command,
                              'stopped at the %s step (did not run)' % skill, False), 1
            parsed = parse_sub(proc)
            summary = (parsed['note'] if parsed else
                       'produced no result (exit %s): %s'
                       % (proc.returncode, cut(proc.stdout.decode('utf-8', 'replace'))))
            if parsed:
                for c in parsed['changes']:
                    if isinstance(c, dict):
                        changes.append({'skill': skill, 'step': c.get('step'), 'action': c.get('action'),
                                        'detail': cut(c.get('detail'), 200)})
            ok = proc.returncode == 0 and parsed is not None and parsed['success']
            steps.append({'skill': skill, 'command': command, 'why': gap['why'],
                          'status': 'done' if ok else 'failed', 'exit': proc.returncode,
                          'summary': summary})
            if not ok:
                fix = parsed['note'] if parsed else "see the skill's own error: %s" % command
                return result(opts, 'apply', False, rediagnose(d, opts), steps, changes,
                              '%s; after the fix, rerun %s — the chain resumes where it stopped'
                              % (fix, apply_command(opts)),
                              'stopped at the %s step (exit %s)' % (skill, proc.returncode), False), 1
            if skill == 'flink-velox-cluster-switch' and 'native' in gap['extra']:
                gfv_banked = True  # --to native banks every gluten/velox jar into <lib>.gfv-backup
    except ToolError as exc:
        # keeps what already ran: steps, changes and the last diagnosis before the
        # abort are facts — only a first-round abort (nothing has run yet) has them empty
        return result(opts, 'apply', False, d, steps, changes,
                      'fix the tool error first (see error_message), then rerun',
                      'tool aborted: %s' % exc, False), 2
    except KeyboardInterrupt:
        return result(opts, 'apply', False, d, steps, changes,
                      'interrupted; check what the last step left behind, then rerun %s — the chain '
                      'resumes where it stopped' % apply_command(opts),
                      'tool aborted: interrupted — the step running at that moment was killed as a '
                      'whole process group', False), 2
    ready = ready_state(d, opts, gfv_banked or banked)
    next_step = handoff(opts, opts.get('home')) if ready else \
        'the goal is still not ready (%s); fix it, then rerun %s' % (
            # the first layer's "ready: all checks pass" is no fix for a lib verdict
            # lost in a warning: that warning's own work order is
            (check(d, 'lib-state') or {}).get('next_step') if lib_unknown(d) else d['next_step'],
            apply_command(opts))
    error = '' if ready else 'the final diagnosis is not the goal state'
    return result(opts, 'apply', ready, d, steps, changes, next_step, error, ready), 0 if ready else 1


def refused(opts, message):
    """apply refused to start: the full contract shape, exit 2, zero subprocesses."""
    return result(opts, 'apply', False, empty_digest(GOALS[opts['for_']]), [], [],
                  message, 'refused: ' + message, False), 2


def load_plan(path, opts):
    """The approved chain from a plan record (plan --out FILE): its ordered
    (skill, command) steps. (None, reason) when the record cannot be read, is
    not a plan record, is for another goal or is not a complete plan — apply
    refuses to start on any of these; the chain it may run comes from the
    record the user saw, never from a diagnosis of its own."""
    try:
        with open(path, encoding='utf-8') as fh:
            payload = json.load(fh)
    except (OSError, ValueError) as exc:
        return None, 'cannot read the plan record %s: %s' % (path, getattr(exc, 'strerror', None) or exc)
    r = payload.get(KEY) if isinstance(payload, dict) else None
    if not isinstance(r, dict) or r.get('command') != 'plan' or not isinstance(r.get('steps'), list):
        return None, ('%s is not a plan record — record the chain for approval with: %s'
                      % (path, plan_command(opts, overwrite=True)))
    if r.get('for') != opts['for_']:
        return None, ('the plan record %s is for %s, not for %s — record the chain for approval '
                      'with: %s' % (path, r.get('for'), opts['for_'], plan_command(opts, overwrite=True)))
    if not r.get('success'):
        return None, ('the plan record %s is not a complete plan (%s) — fix that, then record the '
                      'chain for approval with: %s'
                      % (path, cut(r.get('error_message'), 120), plan_command(opts, overwrite=True)))
    chain = [(s['skill'], s.get('command') or '') for s in r['steps']
             if isinstance(s, dict) and s.get('skill') in SKILLS]
    return chain, None


def apply_gate(opts):
    """apply's gates before any diagnosis: the consent (--yes-chain), the plan
    record (--plan FILE) and the record's content decide what may run. A
    (result, code) when refused, None when the chain is approved and set."""
    if not opts['yes_chain']:
        return refused(opts, 'apply needs --yes-chain — show the user the plan first (%s); every step '
                              'of the chain carries its own --yes, and --yes-chain is the one explicit '
                              'consent that covers them, together with --plan FILE naming the plan '
                              'record the user approved: exactly the chain that record lists runs, '
                              'nothing outside it; nothing is consented silently' % plan_command(opts))
    if not opts['plan']:
        return refused(opts, 'apply needs --plan FILE — the plan record the user saw and approved '
                              '(%s); --yes-chain consents to exactly the chain that record lists, '
                              'nothing outside it' % plan_command(opts))
    chain, problem = load_plan(opts['plan'], opts)
    if problem:
        return refused(opts, problem)
    opts['approved'] = dict(chain)  # skill -> the exact command the user approved
    return None


def aborted(exc, opts):
    return result(opts, opts['command'], False, empty_digest(GOALS[opts['for_']]), [], [],
                  'fix the tool error first (see error_message), then rerun',
                  'tool aborted: %s' % (exc if str(exc) else repr(exc)), False), 2


# --- --out ---------------------------------------------------------------------
OUT_SCOPE = ('--out must be a regular path inside the project directory (the working directory), '
             'not a symlink or a path outside it')


def out_problem(path, overwrite):
    """Why --out cannot be written, or None. Checked before anything runs and
    again at the write. The path that is checked is the path that is written:
    every segment of the argument as given is inspected (a symbolic link
    anywhere — a directory reached through one, or link/.. — is refused, since
    the kernel resolves links before ..), and the fully resolved target must
    sit inside the resolved project directory."""
    probe = os.sep if os.path.isabs(path) else '.'
    for part in path.split(os.sep):
        if part in ('', '.'):
            continue
        probe = os.path.join(probe, part)
        if os.path.islink(probe):
            return '%s: %s (a symbolic link in the path)' % (OUT_SCOPE, path)
    real, root = os.path.realpath(path), os.path.realpath(os.getcwd())
    if real == root:
        return '%s: %s (it is the project directory itself)' % (OUT_SCOPE, path)
    if not real.startswith(root + os.sep):
        return '%s: %s' % (OUT_SCOPE, path)
    if os.path.lexists(real):
        if not overwrite:
            return '--out already exists, pass --overwrite to replace it: %s' % path
        if not stat.S_ISREG(os.lstat(real).st_mode):  # a fifo would block open() until a reader shows up
            return '--out exists and is not a regular file, refusing to overwrite it: %s' % path
    return None


def write_out(path, res, overwrite):
    problem = out_problem(path, overwrite)
    if problem:
        print('setup.py: %s' % problem, file=sys.stderr)
        return 2
    real = os.path.realpath(path)  # the resolved path that was checked, never the raw argument
    try:
        os.makedirs(os.path.dirname(real), exist_ok=True)
        flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | (os.O_TRUNC if overwrite else os.O_EXCL)
        with os.fdopen(os.open(real, flags, 0o600), 'w', encoding='utf-8') as fh:
            fh.write(json.dumps(res, ensure_ascii=False, indent=2) + '\n')
    except OSError as exc:
        print('setup.py: cannot write --out %s: %s' % (path, exc.strerror or exc), file=sys.stderr)
        return 2
    return 0


# --- rendering -----------------------------------------------------------------
def render(res):
    r = res[KEY]
    if r['error_message'].startswith('tool aborted'):
        return 'TOOL ERROR: %s\nnext: %s' % (r['error_message'], r['next_step'])
    lines = ['setup %s  (for %s; env-check goal %s)' % (r['command'], r['for'], r['diagnosis']['goal'])]
    if r['error_message'].startswith('refused'):
        lines.append('REFUSED: ' + r['error_message'][len('refused: '):])
        lines.append('next: %s' % r['next_step'])
        return '\n'.join(line.rstrip() for line in lines)
    lines.append('diagnosis (flink-velox-env-check):')
    for g in r['diagnosis']['groups']:
        lines.append('  %-10s %s' % (g['name'], ', '.join(
            '%s %s' % (STATUS.get(c['status'], '?').strip(), c['name']) for c in g['checks'])))
        for c in g['checks']:
            if c['status'] in ('fail', 'missing'):
                lines.append('             %s: %s' % (c['name'], cut(c['detail'], 140)))
    if r['command'] == 'plan':
        lines.append('chain (%d step(s)):' % len(r['steps']))
        for i, s in enumerate(r['steps'], 1):
            lines.append('  %d. %s' % (i, s['command']))
            lines.append('     why: %s' % s['why'])
    else:
        for i, s in enumerate(r['steps'], 1):
            lines.append('  %d. %s%s  (exit %s) — %s' % (i, STEP_MARKS[s['status']], s['command'],
                                                         s['exit'], s['summary']))
        if r['changes']:
            lines.append('changes:')
            for c in r['changes']:
                lines.append('  - %s/%s: %s — %s' % (c['skill'], c['step'], c['action'], c['detail']))
    if r['error_message'].startswith('not verified'):
        lines.append('NOT VERIFIED: ' + r['error_message'][len('not verified: '):])
    elif r['ready']:
        lines.append('READY: goal %s, the machine is on the native build' % r['for'])
    elif r['command'] == 'plan':
        lines.append('NOT READY: %d step(s) between here and the goal' % len(r['steps']))
    else:
        lines.append('STOPPED: %s' % r['error_message'])
    lines.append('next: %s' % r['next_step'])
    return '\n'.join(line.rstrip() for line in lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description='The goal-driven thin dispatcher over the flink-velox '
                                                 'family: diagnose once, translate the gaps into the '
                                                 'install chain, delegate it with --yes-chain.',
                                     allow_abbrev=False)  # --yes (a sub-skill's own flag) must never reach --yes-chain
    parser.add_argument('command', nargs='?', default='plan', choices=('plan', 'apply'),
                        help='plan (the default) prints the chain and executes nothing; apply delegates it')
    parser.add_argument('--for', dest='for_', required=True, choices=('performance-verify', 'e2e-verify'),
                        help='performance-verify: the native-side benchmark (env-check goal native); '
                             'e2e-verify: the double-sided SQL verification (env-check goal build)')
    parser.add_argument('--flink-home', help='the Flink installation the checks look at '
                                             '(passed through to the skills that take it)')
    parser.add_argument('--nexmark-home', help='the runnable nexmark tree (passed through)')
    parser.add_argument('--repos-dir', help='directory of the velox/ velox4j/ gluten/ checkouts '
                                           '(passed through)')
    parser.add_argument('--yes-chain', action='store_true',
                        help='apply: the one explicit consent that covers every step of the chain '
                             '(the chain the --plan record lists; a step outside it is never run)')
    parser.add_argument('--plan', help='apply: the plan record the user approved (written by '
                                       'plan --out FILE); apply runs exactly the chain it lists')
    parser.add_argument('--timeout', type=int, help='per-subprocess timeout in seconds (default %d)' % DEFAULT_TIMEOUT)
    parser.add_argument('--out', help='also write the JSON result to this file (inside the project '
                                      'directory; an existing file is kept unless --overwrite)')
    parser.add_argument('--overwrite', action='store_true', help='let --out replace an existing regular file')
    parser.add_argument('--json', action='store_true', help='print the JSON result only')
    args = parser.parse_args(argv)

    if args.timeout is not None and args.timeout <= 0:
        print('setup.py: --timeout must be a positive number of seconds', file=sys.stderr)
        return 2

    opts = {'for_': args.for_, 'command': args.command,
            'locators': {'flink-home': args.flink_home, 'nexmark-home': args.nexmark_home,
                         'repos-dir': args.repos_dir},
            'timeout': args.timeout or DEFAULT_TIMEOUT, 'explicit_timeout': args.timeout,
            'yes_chain': args.yes_chain, 'plan': args.plan, 'out': args.out, 'approved': {}}

    if args.out:  # before anything runs: a bad --out must not start the diagnosis
        problem = out_problem(args.out, args.overwrite)
        if problem:
            print('setup.py: %s' % problem, file=sys.stderr)
            return 2

    gate = apply_gate(opts) if args.command == 'apply' else None
    if gate:
        res, code = gate
    else:
        signal.signal(signal.SIGTERM, raise_interrupt)
        try:
            res, code = run_apply(opts) if args.command == 'apply' else run_plan(opts)
        except KeyboardInterrupt:
            res, code = aborted('interrupted — the delegation in flight was killed as a whole '
                                'process group', opts)
        except Exception as exc:  # a tool bug must never be reported as "ready"
            res, code = aborted(exc, opts)
    if args.out:
        code = max(code, write_out(args.out, res, args.overwrite))
    print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else render(res))
    return code


if __name__ == '__main__':
    sys.exit(main())
