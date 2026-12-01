#!/usr/bin/env python3
"""bench-contract — tier-A case for flink-nexmark-bench (the benchmark engine).

Drives scripts/nexmark_bench.py (plan / run) against a fake machine laid out
in a scratch directory: a fake Flink home (bin/flink, conf/config.yaml — the one
Flink reads on this line — conf/workers, lib with the dist and nexmark jars,
optionally gluten/velox jars to make the GlutenFlink side), a fake nexmark tree
whose bin/run_query.sh is a stub recording the confs it sees and printing a
canned "Nexmark Results" table (the row throughput from a per-query, per-call
map; switches for exit-failure, no-table, small-events and sleep), and a real
local HTTP stub answering /overview, /jobs/overview, /jobs/<jid>/plan and PATCH
/jobs/<jid>?mode=cancel (the Flink 1.19 termination endpoint). The script only
ever runs in a child process with explicit --flink-home / --nexmark-home and
FLINK_HOME / NEXMARK_HOME overridden — nothing from the real machine is in
play, and the runner stub is a child of that child.

Pins the engine contract: plan prints the matrix and touches nothing (byte
identity of both confs); --queries selects the matrix (runnable set only — q6
and unknown names refused); --object-reuse adds an r1 cell after every r0; the
side is reported, never a gate; the REST and slot prechecks are warnings, never
refusals (--skip-check skips the probes entirely); the 1.19 entry contract (the
version read off the flink-dist jar's name); the full run contract (nexmark conf
swapped in as a whole with this cluster's REST endpoint, parallelism.default and
pipeline.object-reuse set per cell, evidence tree + metrics parsing, events off
the calibre flagged not comparable, the first failure stopping the matrix);
every cell records the receipt jid its runner named and the engine fetches no
plan on either side (the pushdown judgement belongs to the consumer); a
timed-out or interrupted cell has its whole process group killed, drops the
runner's partial output as its *.submit.log and cancels exactly the job its own
receipt named (a runner that named no JobID cancels nothing); --timeout 0 is
refused before anything runs; failed and pending cells carry the full runs[] key
set with nulled values; the backup published atomically, created 0600 and
carrying the original's own bits; the calibre file byte-identical to the five
family members; the run lock beside each conf as a kernel flock on the one
family-wide file name .flink-velox-bench.lock; the restore chowning the original
owner back; confs restored after success, failure and SIGTERM — byte-identical,
confs_restored telling the truth; crashed-run leftovers repaired first, a lost
original refused (every sibling's suffix named); confs, backups and locks that
are symbolic links refused; the path rule of --out and every evidence path (no
symbolic link in any segment, realpath containment, checked before anything
runs and again at each write); the crash result carrying the full key set;
result.json reflecting the real unittest outcome; the suggested command running
as printed from another directory.

Writes results/result.json; exit 0 iff all tests pass.
"""
import http.server
import json
import os
import pathlib
import re
import resource
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from unittest import mock

sys.dont_write_bytecode = True  # keep __pycache__ out of the case dir

CASE_DIR = pathlib.Path(__file__).resolve().parent
ROOT = CASE_DIR.parents[1]  # skill root
SCRIPT = ROOT / 'scripts' / 'nexmark_bench.py'
PERF_SKILL = ROOT.parent / 'flink-velox-performance-verify'  # the calibre twin
RESULTS = pathlib.Path(os.environ.get('BENCH_CONTRACT_RESULTS', str(CASE_DIR / 'results')))
SCRATCH = RESULTS / 'scratch'

KEY = 'flink_nexmark_bench_result'
BAK = '.flink-nexmark-bench.bak'
LOCK = '.flink-velox-bench.lock'  # the one family-wide lock (no skill name in it)
PERF_BAK = '.flink-velox-perf.bak'
SLOTS_PER_TM = 8
DEFAULT_QUERIES = ('q0',)

RESULT_KEYS = {'success', 'checked_at', 'command', 'side', 'gluten_jars', 'flink_home',
               'nexmark_home', 'effective_conf', 'rest', 'slots', 'calibre', 'queries',
               'parallelism', 'object_reuse', 'timeout', 'skip_check', 'evidence_dir', 'runs',
               'changes', 'warnings', 'confs_restored', 'next_step', 'error_message'}
# plan carries no confs_restored (nothing was swapped); run / refused / aborted always do
PLAN_KEYS = RESULT_KEYS - {'confs_restored'}

# the full runs[] key set, constant on every cell whatever happened to it — the
# four evidence / flink / duration keys are None until a cell actually reaches them
RUN_FULL_KEYS = {'query', 'parallelism', 'object_reuse', 'status', 'runner_exit', 'duration_s',
                  'metrics', 'comparable', 'jid', 'table', 'submit_log', 'flink', 'detail'}

RUNNER_STUB = textwrap.dedent('''\
    #!/usr/bin/env bash
    # fake run_query.sh: records the confs it runs under, then prints a canned
    # "Nexmark Results" table; the row throughput comes from RUNNER_TP
    # ("q4=1000000+4000000;q15=3000000" — per query, per call of that query,
    # later calls reuse the last value), switches (RUNNER_FAIL / RUNNER_SLEEP /
    # RUNNER_QUIET / RUNNER_NO_TABLE / RUNNER_STEAL_BAK / RUNNER_SMALL_CALLS /
    # RUNNER_WRONG_QUERY / RUNNER_JID / RUNNER_NO_JID / RUNNER_SWAP_EVIDENCE /
    # RUNNER_FIFO_EVIDENCE) come through the environment
    q="$2"
    n="$(cat "$CAPTURE/count" 2>/dev/null || echo 0)"; n=$((n + 1)); echo "$n" > "$CAPTURE/count"
    qn="$(cat "$CAPTURE/count.$q" 2>/dev/null || echo 0)"; qn=$((qn + 1)); echo "$qn" > "$CAPTURE/count.$q"
    cp "$NEXMARK_HOME/conf/nexmark.yaml" "$CAPTURE/nexmark.$n.yaml"
    cp "$FLINK_HOME/conf/config.yaml" "$CAPTURE/flinkconf.$n.yaml" 2>/dev/null || true
    {
      echo "--- call $n: category=$1 query=$q"
      grep -E '^(parallelism.default|pipeline.object-reuse):' "$FLINK_HOME/conf/config.yaml"
    } >> "$CAPTURE/calls.log"
    echo "$n" > "$CAPTURE/started"
    [ "${RUNNER_STEAL_BAK:-}" = 1 ] && mv "$NEXMARK_HOME/conf/nexmark.yaml.flink-nexmark-bench.bak" "$CAPTURE/stolen.bak" 2>/dev/null || true
    # the job this cell submits: a marker the REST stub only sees from now on
    # (a real job shows up in /jobs/overview only after submission). The jid —
    # RUNNER_JID, else a per-call 32-hex-shaped id — names the marker file AND
    # is printed as the submission receipt the tool must key on; RUNNER_NO_JID
    # simulates a runner whose output names no job (the ownership-unknown path)
    jid="${RUNNER_JID:-$(printf '%032d' "$n")}"
    mkdir -p "$CAPTURE/jobs"
    echo "$(date +%s%3N)" > "$CAPTURE/jobs/$jid.job"
    [ "${RUNNER_NO_JID:-}" = 1 ] || echo "Job has been submitted with ID $jid"
    # mid-cell evidence swap (RUNNER_SWAP_EVIDENCE / RUNNER_FIFO_EVIDENCE): the
    # path was clean when the cell started; by the write it is a link / a fifo
    if [ "${RUNNER_SWAP_EVIDENCE:-}" = 1 ] || [ "${RUNNER_FIFO_EVIDENCE:-}" = 1 ]; then
      p="$(grep -E '^parallelism.default:' "$FLINK_HOME/conf/config.yaml" | head -1 | awk '{print $2}')"
      mkdir -p e2e/perf/bench
      if [ "${RUNNER_SWAP_EVIDENCE:-}" = 1 ]; then
        rm -f "e2e/perf/bench/$q.p$p.r0.out"; ln -s "$CAPTURE/victim.out" "e2e/perf/bench/$q.p$p.r0.out"
      else
        rm -f "e2e/perf/bench/$q.p$p.r0.submit.log"; mkfifo "e2e/perf/bench/$q.p$p.r0.submit.log"
      fi
    fi
    [ "${RUNNER_FAIL:-}" = 1 ] && { echo "runner: boom" >&2; exit 7; }
    if [ "${RUNNER_SLEEP:-}" = 1 ]; then
      [ "${RUNNER_QUIET:-}" = 1 ] || echo "runner: job submitted, stub output before the long sleep"
      sleep 300 &
      echo $! > "$CAPTURE/grandchild.pid"
      sleep 300
    fi
    [ "${RUNNER_NO_TABLE:-}" = 1 ] && exit 0
    small=0
    for c in ${RUNNER_SMALL_CALLS//,/ }; do [ "$c" = "$n" ] && small=1; done
    if [ "$small" = 1 ]; then EV=1000; else EV=100000000; fi
    if [ "${RUNNER_WRONG_QUERY:-}" = 1 ]; then ROW="q99"; else ROW="$q"; fi
    TP=2352941.2
    if [ -n "${RUNNER_TP:-}" ]; then
      for pair in ${RUNNER_TP//;/ }; do
        k="${pair%%=*}"; vals="${pair#*=}"
        if [ "$k" = "$q" ]; then
          i=1
          for v in ${vals//+/ }; do
            [ "$i" = "$qn" ] && TP="$v"
            i=$((i + 1))
          done
          [ "$i" -le "$qn" ] && TP="${vals##*+}"
        fi
      done
    fi
    echo "-------------------------------- Nexmark Results --------------------------------"
    echo ""
    echo "+-------+------------+-------+---------+-----------------+------------+-------------------+"
    echo "| Query | Events Num | Cores | Time(s) | Cores * Time(s) | Throughput | Throughput/Cores |"
    echo "+-------+------------+-------+---------+-----------------+------------+-------------------+"
    printf "| %-5s | %-10d | %-5d | %-7s | %-15.3f | %-10s | %-17.1f |\\n" "$ROW" "$EV" 8 "42.500" 340.000 "$TP" 294117.6
    echo "+-------+------------+-------+---------+-----------------+------------+-------------------+"
    exit 0
    ''')

class RestStub(threading.Thread):
    """A live /overview endpoint for the liveness probe, the job side the
    timeout-cancel path talks to (GET /jobs/overview; PATCH
    /jobs/<jid>?mode=cancel — the Flink 1.19 termination endpoint, the only
    shape that cancels; the old /jobs/<jid>/cancel sub-path answers 404 and
    must stay dead) and GET /jobs/<jid>/plan (the REST API wraps the plan in
    a 'plan' key like the real one) — which the engine must never ask for: the
    pin reads the request log. Jobs come from two places: an in-memory registry
    the test registers timeouts with, and marker files the runner stub drops
    as it "submits" (a job shows up in /jobs/overview only from its submission
    on, and only then — the way a real cluster behaves); a marker carries
    '<start_ms>' and is named by its jid."""

    jobs = {}
    capture_dir = None
    refuse_overview = 0  # answer /jobs/overview with 500 this many times (REST jitter)
    requests = []        # (method, path-with-query) as answered, reset per test
    guard = threading.Lock()

    @classmethod
    def add_job(cls, jid, state='RUNNING', start_ms=None, fail_cancel=False):
        with cls.guard:
            cls.jobs[jid] = {'jid': jid, 'name': 'nexmark %s' % jid, 'state': state,
                             'start-time': int(time.time() * 1000) if start_ms is None else start_ms,
                             'fail_cancel': fail_cancel}

    @classmethod
    def reset(cls):
        with cls.guard:
            cls.jobs = {}
            cls.refuse_overview = 0
            cls.requests = []

    @classmethod
    def marker_jobs(cls):
        out = []
        if cls.capture_dir:
            folder = pathlib.Path(cls.capture_dir) / 'jobs'
            if folder.is_dir():
                for marker in sorted(folder.glob('*.job')):
                    parts = marker.read_text(encoding='utf-8').split()
                    if len(parts) == 1:
                        out.append({'jid': marker.stem, 'name': 'nexmark %s' % marker.stem,
                                    'state': 'FINISHED', 'start-time': int(parts[0])})
        return out

    @classmethod
    def plan_for(cls, jid):
        with cls.guard:
            known = jid in cls.jobs or any(job['jid'] == jid for job in cls.marker_jobs())
        return (200, {'type': 'jobplan', 'plan': {'nodes': []}}) if known else (404, {})

    def __init__(self):
        super().__init__(daemon=True)

        def reply(handler, code, body):
            handler.send_response(code)
            handler.send_header('Content-Type', 'application/json')
            handler.send_header('Content-Length', str(len(body)))
            handler.end_headers()
            handler.wfile.write(body)

        def do_get(handler):
            with RestStub.guard:
                RestStub.requests.append(('GET', handler.path))
            m = re.match(r'^/jobs/([^/]+)/plan$', handler.path)
            if m:
                status, body = RestStub.plan_for(m.group(1))
                reply(handler, status, json.dumps(body).encode('utf-8'))
                return
            if handler.path == '/jobs/overview':
                with RestStub.guard:
                    refuse = RestStub.refuse_overview > 0
                    if refuse:
                        RestStub.refuse_overview -= 1
                if refuse:
                    reply(handler, 500, b'{}')
                    return
                jobs = RestStub.marker_jobs()
                with RestStub.guard:
                    jobs += [{k: v for k, v in job.items() if k != 'fail_cancel'}
                             for job in RestStub.jobs.values()]
                reply(handler, 200, json.dumps({'jobs': jobs}).encode('utf-8'))
            else:  # /overview and anything else: alive and empty
                reply(handler, 200, b'{}')

        def do_patch(handler):
            # Flink 1.19 terminates a job with PATCH /jobs/<jid>?mode=cancel (the
            # only supported mode); every other shape — the old /jobs/<jid>/cancel
            # sub-path included — is not this endpoint and answers 404
            m = re.match(r'^/jobs/([^/?]+)(?:\?(.*))?$', handler.path)
            jid, query = (m.group(1), m.group(2) or '') if m else (None, '')
            with RestStub.guard:
                RestStub.requests.append(('PATCH', handler.path))
                job = RestStub.jobs.get(jid) if jid else None
                if jid is None or query != 'mode=cancel':
                    reply(handler, 404, b'{}')
                elif job is None:
                    reply(handler, 404, b'{}')
                elif job.get('fail_cancel'):
                    reply(handler, 500, b'{}')
                else:
                    job['state'] = 'CANCELED'
                    reply(handler, 202, b'{}')

        handler_class = type('ok', (http.server.BaseHTTPRequestHandler,),
                             {'do_GET': do_get, 'do_PATCH': do_patch,
                              'log_message': lambda self, *a: None})
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler_class)
        self.port = self.server.server_address[1]

    def run(self):
        self.server.serve_forever()


def tool_env(**extra):
    """The child environment: no FLINK_HOME / NEXMARK_HOME / RUNNER_* from
    this machine."""
    env = {k: v for k, v in os.environ.items()
           if k not in ('FLINK_HOME', 'NEXMARK_HOME') and not k.startswith('RUNNER_')}
    env.update(extra)
    return env


def load_tool_module():
    """The script as an importable module — the unit-level pins (backup_file,
    the judgement functions) called directly, the way a reviewer would poke
    them from a REPL."""
    import importlib.util
    spec = importlib.util.spec_from_file_location('nexmark_bench_case', str(SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def derived_jid(call):
    """The receipt jid the runner stub prints for its <call>-th invocation when
    RUNNER_JID is not set — a 32-digit id, the shape the tool's parser keys on."""
    return '%032d' % call


def proc_state(pid):
    """The /proc state letter of a pid, or None once it is gone (reaped)."""
    try:
        with open('/proc/%d/stat' % pid, encoding='utf-8') as fh:
            data = fh.read()
    except OSError:
        return None
    tail = data.rsplit(')', 1)[1].split()
    return tail[0] if tail else '?'


class BenchCase(unittest.TestCase):
    rest = None

    @classmethod
    def setUpClass(cls):
        cls.rest = RestStub()
        cls.rest.start()
        shutil.rmtree(SCRATCH, ignore_errors=True)
        SCRATCH.mkdir(parents=True, exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        if cls.rest:
            cls.rest.server.shutdown()
        # result.json is written by __main__ from the real unittest outcome —
        # tearDownClass only cleans up (a hardcoded success here would make the
        # case.yaml json_field assertion a tautology)

    def setUp(self):
        RestStub.reset()
        self.base = SCRATCH / self.id().split('.')[-1]
        self.machine = self.build_machine()

    # --- the fake machine ----------------------------------------------------
    def build_machine(self, slots=SLOTS_PER_TM, gluten=False, dist='flink-dist-1.19.2.jar'):
        m = self.base
        flink = m / 'flink'
        nexmark = m / 'nexmark'
        project = m / 'project'
        capture = m / 'capture'
        for d in (flink / 'bin', flink / 'conf', flink / 'lib',
                  nexmark / 'bin', nexmark / 'conf', project, capture):
            d.mkdir(parents=True, exist_ok=True)
        (flink / 'bin' / 'flink').write_text('#!/bin/sh\n', encoding='utf-8')
        os.chmod(str(flink / 'bin' / 'flink'), 0o755)
        (flink / 'conf' / 'config.yaml').write_text(
            'jobmanager.rpc.address: localhost\nrest.address: 127.0.0.1\nrest.port: %d\n'
            'taskmanager.numberOfTaskSlots: %d\nparallelism.default: 1\n'
            'pipeline.object-reuse: true\n' % (self.rest.port, slots), encoding='utf-8')
        (flink / 'conf' / 'workers').write_text('localhost\n', encoding='utf-8')
        jars = [dist, 'nexmark-flink-0.3-SNAPSHOT.jar']
        if gluten:
            jars += ['gluten-flink-1.19.2.jar', 'velox4j-1.0.jar']
        for jar in jars:
            (flink / 'lib' / jar).write_text('fake jar\n', encoding='utf-8')
        (nexmark / 'conf' / 'nexmark.yaml').write_text(
            'nexmark.workload.suite.100m.events.num: 10000\n'
            'nexmark.workload.suite.100m.tps: 2000\n'
            'nexmark.workload.suite.100m.queries: "q0,q1,q2"\n'
            'flink.rest.address: localhost\nflink.rest.port: 8188\n' , encoding='utf-8')
        runner = nexmark / 'bin' / 'run_query.sh'
        runner.write_text(RUNNER_STUB, encoding='utf-8')
        os.chmod(str(runner), 0o755)
        RestStub.capture_dir = str(capture)  # the runner's job markers live here
        return {'flink': flink, 'nexmark': nexmark, 'project': project,
                'capture': capture, 'flink_conf': flink / 'conf' / 'config.yaml',
                'nexmark_conf': nexmark / 'conf' / 'nexmark.yaml', 'gluten': gluten}

    def env(self, switches=None):
        e = tool_env(FLINK_HOME=str(self.machine['flink']),
                     NEXMARK_HOME=str(self.machine['nexmark']),
                     CAPTURE=str(self.machine['capture']),
                     CALL_LOG=str(self.machine['capture'] / 'calls.log'))
        e.update(switches or {})
        return e

    def run_tool(self, args, switches=None, cwd=None, timeout=180, as_json=True):
        call = [sys.executable, str(SCRIPT)] + (['--json'] if as_json else []) + args
        proc = subprocess.run(call, cwd=str(cwd or self.machine['project']),
                              env=self.env(switches), capture_output=True, text=True, timeout=timeout)
        payload = None
        if as_json:
            try:
                payload = json.loads(proc.stdout)
            except ValueError:
                pass
        return proc, payload

    def start_tool(self, args, switches=None):
        """The tool as a live child process — for registering cluster jobs while a
        cell is mid-run (a job this cell submits appears on the cluster only after
        the cell's baseline was taken; jobs registered before the start are
        somebody else's)."""
        return subprocess.Popen([sys.executable, str(SCRIPT), '--json'] + args,
                                cwd=str(self.machine['project']),
                                env=self.env(switches), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)

    def wait_for_runner(self, proc, deadline_s=30):
        """Block until the sleeping runner stub of a live tool process has started."""
        deadline = time.time() + deadline_s
        while not (self.machine['capture'] / 'started').exists() and time.time() < deadline:
            time.sleep(0.05)
        self.assertTrue((self.machine['capture'] / 'started').exists(),
                        'the runner stub was never invoked')

    def common_args(self, extra=None):
        return (['--flink-home', str(self.machine['flink']),
                 '--nexmark-home', str(self.machine['nexmark']), '--queries', 'q4'] + (extra or []))

    def snapshot(self, *paths):
        return {str(p): p.read_bytes() for p in paths}

    def no_backups(self):
        return [p for p in self.base.rglob('*' + BAK) if p.is_file()]

    def held_locks(self):
        """The lock files still flock-held by a live process — the lock is a kernel
        flock, so the FILE persists after a clean run (the next holder truncates
        and rewrites it); released means a probe flock succeeds."""
        import fcntl
        held = []
        for p in self.base.rglob('*' + LOCK):
            if not p.is_file() or p.is_symlink():
                continue
            try:
                fd = os.open(str(p), os.O_RDWR)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    held.append(p)
                finally:
                    os.close(fd)
            except OSError:
                continue
        return held

    def no_tmps(self):
        return [p for p in self.base.rglob('*.tmp-*')]

    def evidence(self, name):
        return self.machine['project'] / 'e2e' / 'perf' / 'bench' / name

    # --- plan ----------------------------------------------------------------
    def test_plan_prints_matrix_and_touches_nothing(self):
        before = self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf'])
        args = ['plan'] + self.common_args()
        proc, payload = self.run_tool(args)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(payload[KEY]['success'])
        self.assertEqual(set(payload[KEY]), PLAN_KEYS, payload[KEY])
        self.assertEqual(payload[KEY]['queries'], ['q4'])
        self.assertEqual(payload[KEY]['parallelism'], [1, 4, 8, 16])
        self.assertEqual(payload[KEY]['rest']['port'], self.rest.port)
        self.assertEqual(payload[KEY]['slots'], {'tms': 1, 'per_tm': SLOTS_PER_TM, 'total': SLOTS_PER_TM})
        self.assertEqual(payload[KEY]['side'], 'native')
        # the 16-step default on an 8-slot machine: a warning, never a refusal
        self.assertEqual(len(payload[KEY]['warnings']), 1)
        self.assertIn('less than the largest requested parallelism 16',
                      payload[KEY]['warnings'][0]['detail'])
        self.assertIn('run --yes', payload[KEY]['next_step'])
        self.assertIn(str(SCRIPT), payload[KEY]['next_step'])
        self.assertIn('--flink-home', payload[KEY]['next_step'])
        # the human-readable plan carries the queries, the conf preview and the matrix size
        rendered, _ = self.run_tool(args, as_json=False)
        self.assertEqual(rendered.returncode, 0)
        self.assertIn('queries: q4', rendered.stdout)
        self.assertIn('swapped in', rendered.stdout)
        self.assertIn('restored afterwards', rendered.stdout)
        self.assertIn('PLAN: 4 cell(s)', rendered.stdout)
        self.assertEqual(before, self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf']))
        self.assertEqual(self.no_backups(), [])
    def test_plan_on_gluten_side_reports_the_side_no_gate(self):
        self.machine = self.build_machine(gluten=True)
        proc, payload = self.run_tool(['plan', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(payload[KEY]['side'], 'gluten')
        self.assertEqual(payload[KEY]['gluten_jars'], ['gluten-flink-1.19.2.jar', 'velox4j-1.0.jar'])
        rendered, _ = self.run_tool(['plan', '--parallelism', '1'] + self.common_args(), as_json=False)
        self.assertIn('recorded, not gated', rendered.stdout)

    def test_rest_and_slot_prechecks_are_warnings_not_gates(self):
        # the engine's calibre: checks best-effort, no hard REST / slot gate — REST
        # jitter or a thin slot count must not block the matrix
        self.machine['flink_conf'].write_text(
            'rest.address: 127.0.0.1\nrest.port: 1\ntaskmanager.numberOfTaskSlots: 2\n', encoding='utf-8')
        proc, payload = self.run_tool(['plan', '--parallelism', '4'] + self.common_args())
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(payload[KEY]['success'])
        details = ' '.join(w['detail'] for w in payload[KEY]['warnings'])
        self.assertIn('REST', details)
        self.assertIn('2 slot(s)', details)
        self.assertEqual(len(payload[KEY]['warnings']), 2)
        rendered, _ = self.run_tool(['plan', '--parallelism', '4'] + self.common_args(), as_json=False)
        self.assertIn('WARN', rendered.stdout)

    def test_skip_check_skips_the_probes_entirely(self):
        self.machine['flink_conf'].write_text(
            'rest.address: 127.0.0.1\nrest.port: 1\ntaskmanager.numberOfTaskSlots: 2\n', encoding='utf-8')
        proc, payload = self.run_tool(['plan', '--parallelism', '4', '--skip-check'] + self.common_args())
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(payload[KEY]['success'])
        self.assertTrue(payload[KEY]['skip_check'])
        self.assertEqual(payload[KEY]['warnings'], [])
        self.assertEqual(payload[KEY]['rest']['port'], 1)  # still derived: the fixed conf needs it
        rendered, _ = self.run_tool(['plan', '--parallelism', '4', '--skip-check']
                                    + self.common_args(), as_json=False)
        self.assertIn('precheck skipped', rendered.stdout)

    def test_run_completes_with_rest_dead(self):
        # REST jitter must not block a run: the cells speak for themselves
        self.machine['flink_conf'].write_text(
            'rest.address: 127.0.0.1\nrest.port: 1\ntaskmanager.numberOfTaskSlots: 8\n', encoding='utf-8')
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1']
                                     + self.common_args(['--queries', 'q4,q5']))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(payload[KEY]['success'])
        self.assertEqual([(x['query'], x['status']) for x in payload[KEY]['runs']],
                         [('q4', 'done'), ('q5', 'done')])
        self.assertIn('REST', ' '.join(w['detail'] for w in payload[KEY]['warnings']))
    def test_calibre_file_is_byte_identical_to_performance_verify(self):
        # cross-skill comparability pinned: the conf is a byte copy of the twin's
        ours = (ROOT / 'conf' / 'nexmark-bench.yaml')
        theirs = (PERF_SKILL / 'conf' / 'nexmark-bench.yaml')
        self.assertTrue(theirs.is_file(), 'the performance-verify twin is not beside this skill')
        self.assertEqual(ours.read_bytes(), theirs.read_bytes())

    def test_refuses_missing_prerequisites(self):
        missing = self.base / 'nowhere'
        proc, payload = self.run_tool(['plan', '--flink-home', str(missing),
                                       '--nexmark-home', str(self.machine['nexmark'])])
        self.assertEqual(proc.returncode, 2)
        self.assertIn('Flink home not found', payload[KEY]['error_message'])
        os.unlink(str(self.machine['nexmark'] / 'bin' / 'run_query.sh'))
        proc, payload = self.run_tool(['plan'] + self.common_args())
        self.assertEqual(proc.returncode, 2)
        self.assertIn('nexmark runner', payload[KEY]['error_message'])
        self.assertIn('flink-velox-runtime-install', payload[KEY]['next_step'])

    def test_effective_conf_precedence(self):
        (self.machine['flink'] / 'conf' / 'flink-conf.yaml').write_text(
            'rest.address: 127.0.0.1\nrest.port: %d\ntaskmanager.numberOfTaskSlots: 4\n' % self.rest.port,
            encoding='utf-8')
        proc, payload = self.run_tool(['plan', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(payload[KEY]['rest']['port'], self.rest.port)
        self.assertTrue(payload[KEY]['effective_conf'].endswith('flink-conf.yaml'),
                        payload[KEY]['effective_conf'])
        self.assertEqual(payload[KEY]['slots']['total'], 4)  # config.yaml's 8 must not leak in
        # config.yaml-only machine: flink-conf.yaml's port 1 is the one that counts -> a warning
        other = self.build_machine()
        (other['flink'] / 'conf' / 'flink-conf.yaml').write_text(
            'rest.address: 127.0.0.1\nrest.port: 1\n', encoding='utf-8')
        proc2 = subprocess.run(
            [sys.executable, str(SCRIPT), '--json', 'plan', '--parallelism', '1',
             '--flink-home', str(other['flink']), '--nexmark-home', str(other['nexmark'])],
            cwd=str(other['project']), env=self.env(), capture_output=True, text=True, timeout=180)
        payload2 = json.loads(proc2.stdout)
        self.assertEqual(proc2.returncode, 0)  # REST dead is a warning, not a refusal
        self.assertIn('REST', ' '.join(w['detail'] for w in payload2[KEY]['warnings']))
    def test_first_failure_stops_the_matrix(self):
        original_nexmark = self.machine['nexmark_conf'].read_bytes()
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1']
                                      + self.common_args(['--queries', 'q4,q5']), switches={'RUNNER_FAIL': '1'})
        self.assertEqual(proc.returncode, 1)
        r = payload[KEY]
        self.assertFalse(r['success'])
        self.assertEqual(r['runs'][0]['status'], 'failed')
        self.assertIn('exited 7', r['runs'][0]['detail'])
        self.assertEqual(r['runs'][1]['status'], 'pending')
        self.assertIn('not run', r['runs'][1]['detail'])
        self.assertIsNone(r['runs'][1]['jid'])  # never reached: no receipt
        self.assertFalse(self.evidence('q5.p1.r0.out').exists())
        self.assertTrue(r['confs_restored'])
        self.assertEqual(original_nexmark, self.machine['nexmark_conf'].read_bytes())
        self.assertIn('the matrix runs again from the first cell', r['next_step'])

    def test_runner_timeout_fails_the_cell_and_cancels_over_rest(self):
        original_nexmark = self.machine['nexmark_conf'].read_bytes()
        # the job this cell submits appears only once the cell is mid-run (a real
        # cluster only knows a job from its submission on) — registered live
        # under the receipt jid the runner's own output names
        proc = self.start_tool(['run', '--yes', '--parallelism', '1', '--timeout', '2']
                               + self.common_args(), switches={'RUNNER_SLEEP': '1'})
        self.wait_for_runner(proc)
        RestStub.add_job(derived_jid(1), start_ms=int(time.time() * 1000) + 10000)
        out, _ = proc.communicate(timeout=120)
        payload = json.loads(out)
        self.assertEqual(proc.returncode, 1)
        run = payload[KEY]['runs'][0]
        self.assertEqual(run['status'], 'failed')
        self.assertIn('did not finish within 2s', run['detail'])
        self.assertIn('cancelled the job(s) this cell submitted over REST (jid parsed from '
                      'the runner output): %s (nexmark %s)' % (derived_jid(1), derived_jid(1)),
                      run['detail'])
        self.assertEqual(RestStub.jobs[derived_jid(1)]['state'], 'CANCELED')
        # the cancel call is the Flink 1.19 termination endpoint — the old
        # /jobs/<jid>/cancel sub-path answers 404 and never fires
        patches = [p for method, p in RestStub.requests if method == 'PATCH']
        self.assertEqual(patches, ['/jobs/%s?mode=cancel' % derived_jid(1)])
        # partial output lands as the cell's submit.log and the detail points at it
        log = self.evidence('q4.p1.r0.submit.log')
        self.assertIn('stub output before the long sleep', log.read_text(encoding='utf-8'))
        self.assertIn('Job has been submitted with ID %s' % derived_jid(1),
                      log.read_text(encoding='utf-8'))
        self.assertIn('the output before the timeout: %s' % log, run['detail'])
        self.assertFalse(self.evidence('q4.p1.r0.out').exists())
        self.assertTrue(payload[KEY]['confs_restored'])
        self.assertEqual(original_nexmark, self.machine['nexmark_conf'].read_bytes())
        self.assertEqual(self.no_backups(), [])
        self.assertEqual(self.held_locks(), [])

    def test_timeout_cancel_is_receipt_scoped(self):
        # mxj1314: on a shared cluster a time window or a job-set difference also
        # collects other users' jobs submitted in the same window — the cancel
        # touches the receipt jid and nobody else; a runner that named no JobID
        # cancels nothing at all
        future = lambda: int(time.time() * 1000) + 10000  # noqa: E731
        with self.subTest(how='the receipt jid exactly, decoys around it spared'):
            ours = derived_jid(1)
            RestStub.add_job('someone-elses-job', start_ms=future())
            RestStub.add_job('old-job', start_ms=int(time.time() * 1000) - 3600000)
            proc = self.start_tool(['run', '--yes', '--parallelism', '1', '--timeout', '2']
                                   + self.common_args(), switches={'RUNNER_SLEEP': '1'})
            self.wait_for_runner(proc)
            RestStub.add_job(ours, start_ms=future())
            RestStub.add_job('decoy-job', start_ms=future())
            out, _ = proc.communicate(timeout=120)
            run = json.loads(out)[KEY]['runs'][0]
            self.assertIn('cancelled the job(s) this cell submitted over REST', run['detail'])
            self.assertIn(ours, run['detail'])
            for not_ours in ('someone-elses-job', 'old-job', 'decoy-job'):
                self.assertNotIn(not_ours, run['detail'])
                self.assertEqual(RestStub.jobs[not_ours]['state'], 'RUNNING')
            self.assertEqual(RestStub.jobs[ours]['state'], 'CANCELED')
            patches = [p for method, p in RestStub.requests if method == 'PATCH']
            self.assertEqual(patches, ['/jobs/%s?mode=cancel' % ours])
        with self.subTest(how='no jid in the runner output: nothing is cancelled'):
            with RestStub.guard:
                RestStub.requests.clear()  # the previous subTest's calls are not this one's
            RestStub.add_job('someone-elses-job', start_ms=future())
            proc = self.start_tool(['run', '--yes', '--parallelism', '1', '--timeout', '2']
                                   + self.common_args(),
                                   switches={'RUNNER_SLEEP': '1', 'RUNNER_NO_JID': '1'})
            self.wait_for_runner(proc)
            RestStub.add_job('in-window-job', start_ms=future())
            out, _ = proc.communicate(timeout=120)
            run = json.loads(out)[KEY]['runs'][0]
            self.assertIn('named no JobID', run['detail'])
            self.assertIn('nothing was cancelled', run['detail'])
            self.assertIn('stopped by hand', run['detail'])
            for jid in ('someone-elses-job', 'in-window-job'):
                self.assertEqual(RestStub.jobs[jid]['state'], 'RUNNING')
            self.assertEqual([p for method, p in RestStub.requests if method == 'PATCH'], [])

    def test_timeout_cancel_refusals_and_old_jobs_left_alone(self):
        old_job = 'old-job'
        RestStub.add_job(old_job, start_ms=int(time.time() * 1000) - 3600000)
        proc = self.start_tool(['run', '--yes', '--parallelism', '1', '--timeout', '2']
                               + self.common_args(), switches={'RUNNER_SLEEP': '1'})
        self.wait_for_runner(proc)
        RestStub.add_job(derived_jid(1), start_ms=int(time.time() * 1000) + 10000, fail_cancel=True)
        out, _ = proc.communicate(timeout=120)
        payload = json.loads(out)
        self.assertEqual(proc.returncode, 1)
        run = payload[KEY]['runs'][0]
        self.assertEqual(run['status'], 'failed')
        self.assertIn('could not be cancelled over REST (REST answered 500 for %s)' % derived_jid(1),
                      run['detail'])
        self.assertIn('cancel it by hand', run['detail'])
        self.assertEqual(RestStub.jobs[old_job]['state'], 'RUNNING')
        self.assertEqual(RestStub.jobs[derived_jid(1)]['state'], 'RUNNING')

    def test_failed_and_pending_cells_keep_the_full_key_set(self):
        # runs[] keys are constant whatever happened to the cell: a timed-out and
        # a not-run cell report the same 13 keys, values nulled out
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1', '--timeout', '2']
                                      + self.common_args(['--queries', 'q4,q5']), switches={'RUNNER_SLEEP': '1'})
        self.assertEqual(proc.returncode, 1)
        timeout_cell, not_run_cell = payload[KEY]['runs'][0], payload[KEY]['runs'][1]
        for run in (timeout_cell, not_run_cell):
            self.assertEqual(set(run), RUN_FULL_KEYS, sorted(set(run) ^ RUN_FULL_KEYS))
            self.assertIsNone(run['runner_exit'])
            self.assertIsNone(run['metrics'])
            self.assertFalse(run['comparable'])
            self.assertEqual(set(run), RUN_FULL_KEYS)
        # the never-attempted cell keeps all four fill-in keys null too — a consumer
        # reading run['table'] / run['flink'] gets None, never a KeyError
        for key in ('duration_s', 'table', 'submit_log', 'flink'):
            self.assertIn(key, not_run_cell)
            self.assertIsNone(not_run_cell[key])
        # the attempted cell filled in what it reached: flink was set before the
        # runner, duration_s on the timeout, the evidence paths at the cell start
        self.assertEqual(timeout_cell['flink'],
                         {'parallelism.default': 1, 'pipeline.object-reuse': False})
        self.assertGreaterEqual(timeout_cell['duration_s'], 0.0)
        self.assertTrue(timeout_cell['table'].endswith('q4.p1.r0.out'))
        self.assertTrue(timeout_cell['submit_log'].endswith('q4.p1.r0.submit.log'))
        # the receipt: the timed-out cell's runner named its job before sleeping,
        # the never-attempted cell has none — a consumer fetches plans by jid only
        self.assertEqual(timeout_cell['jid'], derived_jid(1))
        self.assertIsNone(not_run_cell['jid'])

    def test_runner_success_without_table_is_failure(self):
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args(),
                                      switches={'RUNNER_NO_TABLE': '1'})
        self.assertEqual(proc.returncode, 1)
        self.assertIn('FINISHED', payload[KEY]['runs'][0]['detail'])

    def test_events_off_calibre_not_comparable(self):
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args(),
                                      switches={'RUNNER_SMALL_CALLS': '1'})
        self.assertEqual(proc.returncode, 0)
        run = payload[KEY]['runs'][0]
        self.assertEqual(run['status'], 'done')
        self.assertFalse(run['comparable'])
        self.assertIn('not comparable', run['detail'])

    # --- evidence-file guards (the --out rule, per file) ------------------------
    def test_evidence_symlink_is_not_written_through(self):
        victim = self.base / 'victim.out'
        victim.write_text('precious evidence from an earlier tool\n', encoding='utf-8')
        out = self.evidence('q4.p1.r0.out')
        os.makedirs(str(out.parent), exist_ok=True)
        out.symlink_to(victim)
        original_nexmark = self.machine['nexmark_conf'].read_bytes()
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 1)
        run = payload[KEY]['runs'][0]
        self.assertEqual(run['status'], 'failed')
        self.assertIn('q4.p1.r0.out', run['detail'])
        self.assertIn('a symbolic link in the path', run['detail'])
        self.assertTrue(os.path.islink(str(out)))  # the link itself survives
        self.assertEqual(victim.read_bytes(), b'precious evidence from an earlier tool\n')
        self.assertFalse((self.machine['capture'] / 'started').exists())  # the runner never ran
        self.assertFalse(self.evidence('q4.p1.r0.submit.log').exists())
        self.assertTrue(payload[KEY]['confs_restored'])
        self.assertEqual(original_nexmark, self.machine['nexmark_conf'].read_bytes())
        self.assertEqual(self.no_backups(), [])

    def test_evidence_fifo_fails_the_cell_without_hanging(self):
        # a fifo at the submit.log would block the write after a whole cell's
        # benchmark: the cell fails on the guard instead, before the runner starts
        fifo = self.evidence('q4.p1.r0.submit.log')
        os.makedirs(str(fifo.parent), exist_ok=True)
        os.mkfifo(str(fifo))
        original_nexmark = self.machine['nexmark_conf'].read_bytes()
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 1)
        run = payload[KEY]['runs'][0]
        self.assertEqual(run['status'], 'failed')
        self.assertIn('q4.p1.r0.submit.log exists and is not a regular file', run['detail'])
        self.assertIn('fifo', run['detail'])
        # an early-failed cell keeps the full key set too: it never reached the
        # flink keys or the clock, so those stay None — no KeyError either way
        self.assertEqual(set(run), RUN_FULL_KEYS, sorted(set(run) ^ RUN_FULL_KEYS))
        self.assertIsNone(run['runner_exit'])
        self.assertIsNone(run['flink'])
        self.assertIsNone(run['duration_s'])
        self.assertTrue(stat.S_ISFIFO(os.stat(str(fifo)).st_mode))  # the fifo survives
        self.assertFalse((self.machine['capture'] / 'started').exists())
        self.assertTrue(payload[KEY]['confs_restored'])
        self.assertEqual(original_nexmark, self.machine['nexmark_conf'].read_bytes())

    def test_evidence_parent_dir_linking_outside_the_project_is_refused(self):
        # the realpath rule, --out's own: e2e itself a symlink to a directory
        # outside the project makes every evidence path under it resolve outside
        # — the final component being clean changes nothing, and without the rule
        # the whole cell's table would land on the other side of the link
        outside = self.base / 'outside-evidence'
        bench_outside = outside / 'perf' / 'bench'
        bench_outside.mkdir(parents=True)
        victim = bench_outside / 'q4.p1.r0.out'
        victim.write_text('an earlier tool\'s evidence\n', encoding='utf-8')
        (self.machine['project'] / 'e2e').symlink_to(outside)  # the whole tree links out
        original_nexmark = self.machine['nexmark_conf'].read_bytes()
        original_flink = self.machine['flink_conf'].read_bytes()
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 2)  # the evidence dir rule runs before anything else
        self.assertIsNone(payload)  # a usage-level refusal: stderr, no contract JSON
        self.assertIn('evidence must be a regular path inside the project directory', proc.stderr)
        self.assertIn('a symbolic link in the path', proc.stderr)  # e2e itself is the link: named in the refusal
        self.assertTrue(os.path.islink(str(self.machine['project'] / 'e2e')))  # untouched
        self.assertEqual(victim.read_text(encoding='utf-8'), 'an earlier tool\'s evidence\n')
        self.assertFalse((self.machine['capture'] / 'started').exists())  # the runner never ran
        self.assertEqual(original_nexmark, self.machine['nexmark_conf'].read_bytes())
        self.assertEqual(original_flink, self.machine['flink_conf'].read_bytes())
        self.assertEqual(self.no_backups(), [])

    def test_evidence_swapped_mid_cell_is_not_written_through(self):
        # the paths were clean when the cell started; the runner swapped them to a
        # symlink / a fifo before finishing — the write-time re-check refuses
        # instead of writing a whole cell's benchmark through the link / blocking
        for switch, target in (('RUNNER_SWAP_EVIDENCE', 'q4.p1.r0.out'),
                               ('RUNNER_FIFO_EVIDENCE', 'q4.p1.r0.submit.log')):
            with self.subTest(switch=switch):
                shutil.rmtree(self.base, ignore_errors=True)  # a clean machine per subTest
                self.machine = self.build_machine()
                if switch == 'RUNNER_SWAP_EVIDENCE':
                    (self.machine['capture'] / 'victim.out').write_text('precious\n', encoding='utf-8')
                proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1']
                                              + self.common_args(), switches={switch: '1'})  # q4 via common_args
                self.assertEqual(proc.returncode, 1)
                run = payload[KEY]['runs'][0]
                self.assertEqual(run['status'], 'failed')
                self.assertIn('changed under the cell', run['detail'])
                if switch == 'RUNNER_SWAP_EVIDENCE':
                    self.assertIn(target, run['detail'])
                    self.assertIn('a symbolic link in the path', run['detail'])
                    self.assertEqual((self.machine['capture'] / 'victim.out').read_text(
                        encoding='utf-8'), 'precious\n')  # not written through
                    self.assertTrue(os.path.islink(str(self.evidence(target))))
                else:
                    self.assertIn('%s exists and is not a regular file' % target, run['detail'])
                    self.assertTrue(stat.S_ISFIFO(os.stat(str(self.evidence(target))).st_mode))
                if switch == 'RUNNER_SWAP_EVIDENCE':
                    self.assertFalse(self.evidence('q4.p1.r0.submit.log').exists())  # neither file written
                else:
                    self.assertFalse(self.evidence('q4.p1.r0.out').exists())  # the fifo is never opened
                self.assertTrue(payload[KEY]['confs_restored'])

    def test_sigterm_restores_the_confs_and_cancels_exactly_the_receipt_jid(self):
        # symmetric with the timeout path: what the runner printed before the
        # group was killed is filed as this cell's submit.log, the jid it named
        # is the one job cancelled — never a stranger's (a time window would
        # catch other users' jobs on a shared cluster); the confs still restore
        for no_receipt in (None, '1'):
            with self.subTest(no_receipt=no_receipt):
                shutil.rmtree(self.base, ignore_errors=True)  # a clean machine per subTest
                self.machine = self.build_machine()
                RestStub.reset()
                original_nexmark = self.machine['nexmark_conf'].read_bytes()
                original_flink = self.machine['flink_conf'].read_bytes()
                switches = {'RUNNER_SLEEP': '1'}
                if no_receipt:
                    switches['RUNNER_NO_JID'] = no_receipt
                proc = subprocess.Popen(
                    [sys.executable, str(SCRIPT), '--json', 'run', '--yes', '--parallelism', '1']
                    + self.common_args(), cwd=str(self.machine['project']),
                    env=self.env(switches), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                self.wait_for_runner(proc)
                if not no_receipt:
                    RestStub.add_job(derived_jid(1), start_ms=int(time.time() * 1000) + 10000)  # this cell's job, RUNNING
                RestStub.add_job('strangers-job', start_ms=int(time.time() * 1000) + 10000)
                proc.send_signal(signal.SIGTERM)
                out, err = proc.communicate(timeout=60)
                self.assertEqual(proc.returncode, 1)
                r = json.loads(out)[KEY]
                self.assertFalse(r['success'])
                cell = r['runs'][0]
                self.assertEqual(cell['status'], 'failed')
                self.assertIn('interrupted (SIGINT / SIGTERM)', cell['detail'])
                self.assertIsNone(cell['runner_exit'])  # interrupted cell: full key set too
                self.assertIsNone(cell['metrics'])
                self.assertFalse(cell['comparable'])
                self.assertTrue(r['confs_restored'])
                self.assertEqual(RestStub.jobs['strangers-job']['state'], 'RUNNING')  # never a stranger's
                patches = [p for method, p in RestStub.requests if method == 'PATCH']
                log = self.evidence('q4.p1.r0.submit.log')
                if no_receipt:
                    # a runner that named no job: nothing is cancelled, the detail says so
                    self.assertIsNone(cell['jid'])
                    self.assertEqual(patches, [])
                    self.assertIn('named no JobID', cell['detail'])
                    self.assertIn('nothing was cancelled', cell['detail'])
                    self.assertTrue(log.is_file())  # the stub's sleep line is still evidence
                else:
                    self.assertEqual(cell['jid'], derived_jid(1))
                    self.assertEqual(patches, ['/jobs/%s?mode=cancel' % derived_jid(1)])
                    self.assertIn('cancelled the job(s) this cell submitted over REST (jid parsed from '
                                  'the runner output): %s (nexmark %s)' % (derived_jid(1), derived_jid(1)),
                                  cell['detail'])
                    self.assertIn('the output before the interrupt: %s' % log, cell['detail'])
                    self.assertTrue(log.is_file())
                    self.assertIn('Job has been submitted with ID %s' % derived_jid(1),
                                  log.read_text(encoding='utf-8'))
                self.assertEqual(original_nexmark, self.machine['nexmark_conf'].read_bytes())
                self.assertEqual(original_flink, self.machine['flink_conf'].read_bytes())

    def test_a_live_flock_refuses_a_second_concurrent_run(self):
        # the lock is a kernel flock, not file content: two runs started at the same
        # moment cannot both pass (the check-then-unlink race is gone by design —
        # nobody ever unlinks the other's lock, the kernel arbitrates)
        first = self.start_tool(['run', '--yes', '--parallelism', '1', '--timeout', '8']
                                + self.common_args(), switches={'RUNNER_SLEEP': '1'})
        self.wait_for_runner(first)
        original = self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf'])
        second, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(second.returncode, 2)
        self.assertIn('another run holds the lock', payload[KEY]['error_message'])
        self.assertIn('wait for it to finish', payload[KEY]['next_step'])
        self.assertEqual(original, self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf']))
        self.assertEqual(payload[KEY]['changes'], [])  # the refusal did nothing at all
        # the first run is unaffected by the refused second one and finishes on its own
        out, _ = first.communicate(timeout=120)
        self.assertEqual(first.returncode, 1)  # its cell timed out — confs still restored
        first_payload = json.loads(out)
        self.assertTrue(first_payload[KEY]['confs_restored'])
        self.assertEqual(self.held_locks(), [])
        # plan is read-only: it neither locks nor cares about a held lock
        proc, payload = self.run_tool(['plan', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 0)

    def test_stale_lock_file_from_a_crashed_run_is_taken_over(self):
        # a crashed holder's flock evaporates with the process; the file it left
        # behind (any text in it, or none — a writer killed between create and
        # write) is simply truncated and rewritten by the next holder
        for content in ('4194304 2026-11-25T00:00:00\n', ''):  # dead pid, then an empty file
            with self.subTest(lock_content=repr(content)):
                self.machine = self.build_machine()
                lock = self.machine['flink_conf'].parent / ('config.yaml' + LOCK)
                lock.write_text(content, encoding='utf-8')
                proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1']
                                              + self.common_args())
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertTrue(payload[KEY]['confs_restored'])
                actions = ' '.join(c['action'] for c in payload[KEY]['changes'])
                self.assertIn('lock taken', actions)
                self.assertNotIn('stale lock replaced', actions)  # nothing is ever unlinked
                taken = ' '.join(c['detail'] for c in payload[KEY]['changes']
                                 if c['action'] == 'lock taken')
                self.assertRegex(taken, r'\(pid \d+, kernel flock held')
                self.assertTrue(lock.is_file())  # the file persists after release — by design
                self.assertNotIn('4194304', lock.read_text(encoding='utf-8'))
                self.assertEqual(self.held_locks(), [])  # released when the run ended

    def test_a_symlinked_lock_file_is_refused(self):
        victim = self.base / 'victim.lock'
        victim.write_text('precious\n', encoding='utf-8')
        lock = self.machine['flink_conf'].parent / ('config.yaml' + LOCK)
        lock.symlink_to(victim)
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 2)
        self.assertIn('run lock is never taken through a link', payload[KEY]['error_message'])
        self.assertTrue(os.path.islink(str(lock)))  # untouched, never written through
        self.assertEqual(victim.read_text(encoding='utf-8'), 'precious\n')
        self.assertEqual(self.no_backups(), [])
        self.assertFalse((self.machine['capture'] / 'started').exists())

    def test_the_run_lock_file_name_is_family_wide(self):
        # the lock file carries no skill name (.flink-velox-bench.lock) and is
        # the one every family member flocks: this engine and the five category
        # skills arbitrate on the same file — private lock names (or a create-only
        # lock the flock holders never see) would let two members interleave
        # their swap windows and silently overwrite the user's originals; the
        # sibling scripts are pinned to that name below; the backup suffix is
        # this skill's own
        script = SCRIPT.read_text(encoding='utf-8')
        self.assertIn("LOCK_SUFFIX = '.flink-velox-bench.lock'", script)
        self.assertNotIn('.flink-velox-agg.lock', script)
        self.assertIn("BACKUP_SUFFIX = '.flink-nexmark-bench.bak'", script)
        for doc in ((ROOT / 'SKILL.md').read_text(encoding='utf-8'),
                    (ROOT / 'references' / 'bench-table.md').read_text(encoding='utf-8')):
            self.assertIn('.flink-velox-bench.lock', doc)
            self.assertNotIn('.flink-velox-agg.lock', doc)
            self.assertNotIn('.flink-velox-perf.lock', doc)
            self.assertNotIn('.flink-velox-join.lock', doc)
        # and the tool takes exactly that lock file beside both confs
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        taken = ' '.join(c['detail'] for c in payload[KEY]['changes']
                         if c['action'] == 'lock taken')
        self.assertEqual(taken.count(LOCK), 2)  # one per conf, both the shared file
        for conf in (self.machine['flink_conf'], self.machine['nexmark_conf']):
            self.assertTrue((conf.parent / (conf.name + LOCK)).is_file())

    def test_the_lock_map_is_read_off_the_sibling_scripts(self):
        # the docs state that every member shares the lock name; this pins that
        # statement to the siblings' own LOCK_SUFFIX lines, so a sibling changing
        # its lock name turns this red and the docs follow
        siblings = {'flink-velox-performance-verify': ('performance_verify.py', '.flink-velox-bench.lock'),
                    'flink-velox-nexmark-join': ('nexmark_join.py', '.flink-velox-bench.lock'),
                    'flink-velox-nexmark-agg': ('nexmark_agg.py', '.flink-velox-bench.lock'),
                    'flink-velox-nexmark-expr': ('nexmark_expr.py', '.flink-velox-bench.lock'),
                    'flink-velox-nexmark-rank': ('nexmark_rank.py', '.flink-velox-bench.lock')}
        for skill, (script, suffix) in siblings.items():
            path = ROOT.parent / skill / 'scripts' / script
            if not path.is_file():
                continue  # a sibling not installed beside this skill: nothing to pin
            m = re.search(r"^LOCK_SUFFIX = '([^']+)'", path.read_text(encoding='utf-8'), re.M)
            self.assertIsNotNone(m, skill)
            self.assertEqual(m.group(1), suffix, skill)

    def test_a_sibling_sharing_the_lock_name_holding_it_refuses_this_engine(self):
        # the lock arbitrates across the whole family, not just two runs of this
        # skill: any member (performance-verify / nexmark-join / -agg / -expr /
        # -rank) holding the very same <conf>.flink-velox-bench.lock keeps this
        # engine off the conf pair; the flocks here stand for theirs
        import fcntl
        held = []
        for conf in (self.machine['flink_conf'], self.machine['nexmark_conf']):
            fd = os.open(str(conf.parent / (conf.name + LOCK)), os.O_CREAT | os.O_RDWR, 0o644)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            held.append(fd)
        try:
            original = self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf'])
            proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
            self.assertEqual(proc.returncode, 2)
            self.assertIn('another run holds the lock', payload[KEY]['error_message'])
            self.assertIn(LOCK, payload[KEY]['error_message'])
            self.assertEqual(original, self.snapshot(self.machine['flink_conf'],
                                                     self.machine['nexmark_conf']))
            self.assertEqual(payload[KEY]['changes'], [])  # refused before touching anything
            self.assertFalse((self.machine['capture'] / 'started').exists())
            # plan is read-only: it neither locks nor cares about a held lock
            proc, payload = self.run_tool(['plan', '--parallelism', '1'] + self.common_args())
            self.assertEqual(proc.returncode, 0)
        finally:
            for fd in held:
                os.close(fd)  # releases the kernel flock

    # --- leftovers and lost originals -----------------------------------------
    def test_leftover_backup_is_repaired_first(self):
        original = b'nexmark.workload.suite.user.events.num: 5\n'
        self.machine['nexmark_conf'].write_bytes(original)
        (self.machine['nexmark'] / 'conf' / ('nexmark.yaml' + BAK)).write_bytes(original)
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 0)
        self.assertIn('leftover from a crashed run',
                      ' '.join(c['detail'] for c in payload[KEY]['changes']))
        self.assertEqual(original, self.machine['nexmark_conf'].read_bytes())
        self.assertEqual(self.no_backups(), [])

    def test_lost_original_is_refused(self):
        fixed = (ROOT / 'conf' / 'nexmark-bench.yaml').read_text(encoding='utf-8')
        self.machine['nexmark_conf'].write_text(fixed, encoding='utf-8')
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 2)
        self.assertIn('holds a benchmark conf and no backup of the original is beside it', payload[KEY]['error_message'])
        self.assertIn('restore conf/nexmark.yaml by hand', payload[KEY]['next_step'])
        self.assertEqual(self.no_backups(), [])

    def test_performance_verify_leftover_is_also_refused(self):
        # the two skills share the fixed conf byte for byte: a crashed
        # performance-verify run leaves the same text — this skill refuses
        # instead of claiming it (it only ever restores its own .bak)
        fixed = (PERF_SKILL / 'conf' / 'nexmark-bench.yaml').read_text(encoding='utf-8')
        self.machine['nexmark_conf'].write_text(fixed, encoding='utf-8')
        (self.machine['nexmark'] / 'conf' / ('nexmark.yaml' + PERF_BAK)).write_bytes(b'user original\n')
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 2)
        self.assertIn('no backup of the original is beside it', payload[KEY]['error_message'])
        # the twin's backup is left exactly where it was, untouched
        self.assertEqual((self.machine['nexmark'] / 'conf' / ('nexmark.yaml' + PERF_BAK)).read_bytes(),
                         b'user original\n')
        self.assertFalse((self.machine['nexmark_conf'].parent / ('nexmark.yaml' + BAK)).exists())

    def test_nexmark_join_leftover_is_also_refused(self):
        # the third skill of the family (nexmark-join) shares the same fixed conf
        # byte for byte too: its crashed-run leftover is likewise refused, its
        # .flink-velox-join.bak never claimed or touched
        fixed = (PERF_SKILL / 'conf' / 'nexmark-bench.yaml').read_text(encoding='utf-8')
        self.machine['nexmark_conf'].write_text(fixed, encoding='utf-8')
        join_bak = self.machine['nexmark'] / 'conf' / 'nexmark.yaml.flink-velox-join.bak'
        join_bak.write_bytes(b'join skill user original\n')
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 2)
        self.assertIn('no backup of the original is beside it', payload[KEY]['error_message'])
        self.assertEqual(join_bak.read_bytes(), b'join skill user original\n')
        self.assertFalse((self.machine['nexmark_conf'].parent / ('nexmark.yaml' + BAK)).exists())

    def test_nexmark_expr_and_rank_leftovers_are_also_refused(self):
        # family members four and five (nexmark-expr / nexmark-rank, same fixed
        # conf byte for byte): their crashed-run leftovers are refused the same
        # way, their own .bak suffixes never claimed or touched
        fixed = (PERF_SKILL / 'conf' / 'nexmark-bench.yaml').read_text(encoding='utf-8')
        for suffix, sample in (('.flink-velox-expr.bak', b'expr skill user original\n'),
                               ('.flink-velox-rank.bak', b'rank skill user original\n')):
            with self.subTest(suffix=suffix):
                self.machine = self.build_machine()
                self.machine['nexmark_conf'].write_text(fixed, encoding='utf-8')
                sibling_bak = self.machine['nexmark'] / 'conf' / ('nexmark.yaml' + suffix)
                sibling_bak.write_bytes(sample)
                proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1']
                                              + self.common_args())
                self.assertEqual(proc.returncode, 2)
                self.assertIn('no backup of the original is beside it', payload[KEY]['error_message'])
                self.assertEqual(sibling_bak.read_bytes(), sample)  # never claimed
                self.assertFalse((self.machine['nexmark_conf'].parent
                                  / ('nexmark.yaml' + BAK)).exists())

    # --- confs_restored tells the truth ------------------------------------------
    def test_missing_backup_reports_confs_not_restored(self):
        # the runner hides the nexmark backup mid-cell (another consumer of the .bak):
        # the flink conf restores, the nexmark conf stays swapped and the receipt
        # says exactly that instead of a happy confs_restored=true
        original_flink = self.machine['flink_conf'].read_bytes()
        original_nexmark = self.machine['nexmark_conf'].read_bytes()
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args(),
                                      switches={'RUNNER_STEAL_BAK': '1'})
        self.assertEqual(proc.returncode, 1)
        r = payload[KEY]
        self.assertFalse(r['success'])
        self.assertFalse(r['confs_restored'])
        self.assertIn('confs NOT restored: %s' % self.machine['nexmark_conf'], r['error_message'])
        self.assertIn('restore the conf(s) named in the error', r['next_step'])
        self.assertEqual(original_flink, self.machine['flink_conf'].read_bytes())
        self.assertNotEqual(original_nexmark, self.machine['nexmark_conf'].read_bytes())
        self.assertIn('suite.bench.events.num: 100000000',
                      self.machine['nexmark_conf'].read_text(encoding='utf-8'))
        stolen = self.machine['capture'] / 'stolen.bak'  # moved, not deleted: recoverable
        self.assertEqual(stolen.read_bytes(), original_nexmark)
        self.assertEqual(self.no_backups(), [])
        self.assertEqual(self.held_locks(), [])

    # --- the restore gives the file its owner back -------------------------------
    def test_restore_chowns_the_original_owner_back(self):
        # copystat copies neither owner nor group: an admin-run would otherwise
        # leave the conf owned by the admin and the service account could lose
        # access. The uid/gid seen at backup time are chowned back after the
        # byte-verified restore, and the receipt says so.
        root = os.geteuid() == 0  # only root can hand a file to another uid
        if root:
            os.chown(str(self.machine['nexmark_conf']), 65534, 65534)  # nobody:nogroup
        original_nexmark = self.machine['nexmark_conf'].read_bytes()
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(original_nexmark, self.machine['nexmark_conf'].read_bytes())
        if root:
            info = os.stat(str(self.machine['nexmark_conf']))
            self.assertEqual((info.st_uid, info.st_gid), (65534, 65534))  # the owner came back
        owners = [c for c in payload[KEY]['changes'] if c['action'] == 'owner restored']
        self.assertEqual(len(owners), 2)  # both confs, and never a failure entry
        self.assertIn('uid', ' '.join(c['detail'] for c in owners))
        self.assertFalse([c for c in payload[KEY]['changes']
                          if c['action'] == 'owner NOT restored'])

    # --- backup atomicity --------------------------------------------------------
    def test_backup_is_atomic_when_the_write_fails(self):
        # RLIMIT_FSIZE breaks the backup copy mid-write (EFBIG): a half .bak must not
        # survive it — the next run would restore it over the good conf
        padded = self.machine['flink_conf'].read_text(encoding='utf-8') + '# ' + ('padding ' * 300) + '\n'
        self.machine['flink_conf'].write_text(padded, encoding='utf-8')
        original = self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf'])

        def cap():
            resource.setrlimit(resource.RLIMIT_FSIZE, (1024, 1024))
        proc = subprocess.run([sys.executable, str(SCRIPT), '--json', 'run', '--yes',
                               '--parallelism', '1'] + self.common_args(),
                              cwd=str(self.machine['project']), env=self.env(),
                              capture_output=True, text=True, timeout=180, preexec_fn=cap)
        payload = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, 2)
        self.assertTrue(payload[KEY]['error_message'].startswith('tool aborted'))
        # a crash cannot know the restore state: null, not a guess either way
        self.assertIsNone(payload[KEY]['confs_restored'])
        self.assertIn('aborted before the restore could be verified', payload[KEY]['next_step'])
        self.assertEqual(self.no_backups(), [])   # no .bak — complete or absent, never half
        self.assertEqual(self.no_tmps(), [])      # and no temporary left behind
        self.assertEqual(original, self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf']))
        self.assertEqual(self.held_locks(), [])
        self.assertFalse((self.machine['capture'] / 'started').exists())

    def test_backup_is_created_0600_and_carries_the_originals_mode(self):
        # mxj1314: a 0600 conf must not become a world-readable 0644 file for the
        # duration of the backup copy (umask 022 would do exactly that), and the
        # .bak must land with the original's own bits from the rename on. The
        # unit pin watches both windows directly: at fsync time (mid-copy, the
        # temporary already full) and at rename time.
        mod = load_tool_module()
        real_fsync, real_replace = os.fsync, os.replace
        for mode in (0o600, 0o644):
            with self.subTest(mode=oct(mode)):
                src = self.base / ('conf-%o.yaml' % mode)
                src.write_text('secret conf\n', encoding='utf-8')
                os.chmod(str(src), mode)
                bak = str(src) + BAK
                seen = {}

                def watch_fsync(fd):
                    seen['copy_window'] = stat.S_IMODE(os.fstat(fd).st_mode)
                    real_fsync(fd)

                def watch_replace(tmp, dst):
                    seen['at_rename'] = stat.S_IMODE(os.stat(tmp).st_mode)
                    real_replace(tmp, dst)

                old_umask = os.umask(0o022)  # the reviewer's exact scenario
                try:
                    with mock.patch.object(mod.os, 'fsync', side_effect=watch_fsync), \
                            mock.patch.object(mod.os, 'replace', side_effect=watch_replace):
                        mod.backup_file(str(src), bak)
                finally:
                    os.umask(old_umask)
                self.assertEqual(seen['copy_window'], 0o600)  # 0600 during the copy, always
                self.assertEqual(seen['at_rename'], mode)     # the original's own bits at the rename
                self.assertEqual(stat.S_IMODE(os.stat(bak).st_mode), mode)  # and after it

    def test_a_0600_conf_backup_stays_0600_and_the_restore_keeps_it(self):
        # the end-to-end pin: both confs held 0600 while a run is mid-flight —
        # the .bak files beside them read 0600, and the restore hands the
        # originals back with their own mode
        for conf in (self.machine['flink_conf'], self.machine['nexmark_conf']):
            os.chmod(str(conf), 0o600)
        original_nexmark = self.machine['nexmark_conf'].read_bytes()
        proc = self.start_tool(['run', '--yes', '--parallelism', '1', '--timeout', '2']
                               + self.common_args(),
                               switches={'RUNNER_SLEEP': '1'})
        self.wait_for_runner(proc)
        for conf in (self.machine['flink_conf'], self.machine['nexmark_conf']):
            bak = conf.parent / (conf.name + BAK)
            self.assertTrue(bak.is_file(), str(bak))
            self.assertEqual(stat.S_IMODE(os.stat(str(bak)).st_mode), 0o600, str(bak))
        out, _ = proc.communicate(timeout=120)
        self.assertEqual(proc.returncode, 1)  # the sleeping cell times out
        self.assertTrue(json.loads(out)[KEY]['confs_restored'])
        for conf in (self.machine['flink_conf'], self.machine['nexmark_conf']):
            self.assertEqual(stat.S_IMODE(os.stat(str(conf)).st_mode), 0o600, str(conf))
        self.assertEqual(original_nexmark, self.machine['nexmark_conf'].read_bytes())
        self.assertEqual(self.no_backups(), [])
        self.assertEqual(self.held_locks(), [])

    # --- symlink guards ----------------------------------------------------------
    def make_link(self, path, real_name):
        """Turn a regular conf into a symlink to a real file next to it (Kubernetes /
        shared-config shape); returns the real file's path."""
        real = path.parent / real_name
        os.rename(str(path), str(real))
        path.symlink_to(real)
        return real

    def assert_conf_untouched(self, conf, real, before):
        self.assertTrue(os.path.islink(str(conf)), 'the symlink itself must survive')
        self.assertEqual(before, real.read_bytes())
        self.assertEqual(self.no_backups(), [])

    def test_refuses_symlinked_confs(self):
        for conf_key in ('flink_conf', 'nexmark_conf'):
            machine = self.build_machine()
            real = self.make_link(machine[conf_key], 'real-%s.yaml' % conf_key)
            before = real.read_bytes()
            for args in (['plan'], ['run', '--yes']):
                proc, payload = self.run_tool(args + ['--parallelism', '1', '--flink-home',
                                                      str(machine['flink']), '--nexmark-home',
                                                      str(machine['nexmark'])],
                                              switches={'CAPTURE': str(machine['capture'])})
                self.assertEqual(proc.returncode, 2, (conf_key, args))
                self.assertIn('is a symbolic link', payload[KEY]['error_message'])
                self.assertIn('never through a link', payload[KEY]['error_message'])
                self.assertIn('regular file', payload[KEY]['next_step'])
            self.assertTrue(os.path.islink(str(machine[conf_key])))
            self.assertEqual(before, real.read_bytes())
            self.assertFalse((machine['capture'] / 'started').exists())

    def test_refuses_symlinked_backup_and_never_moves_it(self):
        victim = self.base / 'precious.yaml'
        victim.write_text('precious content\n', encoding='utf-8')
        bak = self.machine['nexmark'] / 'conf' / ('nexmark.yaml' + BAK)
        bak.symlink_to(victim)
        original = self.machine['nexmark_conf'].read_bytes()
        for args in (['plan'], ['run', '--yes']):
            proc, payload = self.run_tool(args + ['--parallelism', '1'] + self.common_args())
            self.assertEqual(proc.returncode, 2, args)
            self.assertIn(BAK + ' is a symbolic link', payload[KEY]['error_message'])
            self.assertIn('remove it', payload[KEY]['next_step'])
            self.assertTrue(os.path.islink(str(bak)))
            self.assertEqual(victim.read_bytes(), b'precious content\n')
            self.assertEqual(original, self.machine['nexmark_conf'].read_bytes())
            self.assertFalse((self.machine['capture'] / 'started').exists())

    # --- least-privilege fix hints ------------------------------------------------
    def test_unwritable_conf_fix_is_minimal_privilege(self):
        for conf in (self.machine['flink_conf'], self.machine['nexmark_conf']):
            os.chmod(str(conf), 0o444)
        argv = [sys.executable, str(SCRIPT), '--json', 'plan', '--parallelism', '1'] + self.common_args()
        if os.geteuid() == 0:  # root writes through 0444: run the child as nobody
            if not shutil.which('setpriv'):
                self.skipTest('setpriv unavailable to drop privileges as root')
            argv = ['setpriv', '--reuid=65534', '--regid=65534', '--clear-groups'] + argv
        proc = subprocess.run(argv, cwd=str(self.machine['project']), env=self.env(),
                              capture_output=True, text=True, timeout=180)
        payload = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, 2)
        self.assertIn('cannot write', payload[KEY]['error_message'])
        self.assertIn('installing owner', payload[KEY]['next_step'])
        self.assertIn('admin', payload[KEY]['next_step'])
        self.assertNotIn('sudo', payload[KEY]['next_step'])
        self.assertNotIn('--yes', payload[KEY]['next_step'])
        self.assertFalse((self.machine['capture'] / 'started').exists())

    def test_the_script_assembles_no_root_command(self):
        # the whole tool stays free of privilege escalation: no sudo anywhere, so no
        # fix hint can ever hand out a root rerun with --yes already in it
        self.assertNotIn('sudo', SCRIPT.read_text(encoding='utf-8'))
    # --- terminology --------------------------------------------------------------
    def test_terminology_official_name_and_no_bare_abbreviation(self):
        skill_md = (ROOT / 'SKILL.md').read_text(encoding='utf-8')
        self.assertIn('## 术语', skill_md)
        self.assertIn('GlutenFlink', skill_md)  # the official name is spelled out
        for doc in (skill_md, (ROOT / 'references' / 'bench-table.md').read_text(encoding='utf-8')):
            self.assertIsNone(re.search(r'\bGFV\b', doc), 'the bare abbreviation must not appear')
        # the engine names the side the same way and never abbreviates it
        script = SCRIPT.read_text(encoding='utf-8')
        self.assertIn('GlutenFlink', script)
        self.assertIsNone(re.search(r'\bGFV\b', script), 'the bare abbreviation must not appear')

    # --- second review round ------------------------------------------------------
    def test_out_cannot_be_a_conf_a_backup_or_a_lock(self):
        # --out is written after the restore is verified: pointed at one of the
        # files the run swaps, backs up or locks it would overwrite a conf with
        # JSON while the result said confs_restored: true — refused before
        # anything runs, with or without --overwrite. The scenario needs an
        # installation inside the project directory: the machine root is the
        # working directory here, so the confs sit "inside the project".
        root = self.machine['flink'].parent
        flink_conf, nexmark_conf = self.machine['flink_conf'], self.machine['nexmark_conf']
        texts = {flink_conf: flink_conf.read_text(encoding='utf-8'), nexmark_conf: nexmark_conf.read_bytes()}
        for target in (flink_conf, nexmark_conf, type(flink_conf)(str(flink_conf) + BAK),
                       type(flink_conf)(str(flink_conf) + LOCK)):
            for extra in ([], ['--overwrite']):
                with self.subTest(target=target.name, extra=extra):
                    proc, payload = self.run_tool(['plan', '--parallelism', '1', '--out', str(target)] + extra
                                                  + self.common_args(), cwd=root)
                    self.assertEqual(proc.returncode, 2, extra)
                    self.assertIn('--out must not be one of the files this run swaps, backs up or locks: %s is %s'
                                  % (target, target), proc.stderr)
                    self.assertFalse((self.machine['capture'] / 'started').exists())
        self.assertEqual(flink_conf.read_text(encoding='utf-8'), texts[flink_conf])
        self.assertEqual(nexmark_conf.read_bytes(), texts[nexmark_conf])
        # a path that resolves to a conf is refused as well: through a link the
        # per-segment rule catches it first, a hard link meets the resolved-path
        # comparison — either way the conf is not clobbered
        alias = root / 'alias.json'
        os.link(str(nexmark_conf), str(alias))  # same file, no symlink in the way
        try:
            proc, _ = self.run_tool(['plan', '--parallelism', '1', '--out', 'alias.json'] + self.common_args(), cwd=root)
            self.assertEqual(proc.returncode, 2)
            self.assertIn('must not be one of the files this run swaps, backs up or locks', proc.stderr)
            self.assertEqual(nexmark_conf.read_bytes(), texts[nexmark_conf])
        finally:
            alias.unlink()

    def test_a_lock_file_left_unwritable_is_still_lockable(self):
        # an admin-run leaves the family lock file behind 0644 root-owned; the
        # installing owner — who can write the confs — has read access only:
        # the flock is the lock and is taken on a read-only descriptor, the pid
        # text simply stays as it is, the run proceeds
        lock = self.machine['flink_conf'].parent / (self.machine['flink_conf'].name + LOCK)
        lock.write_text('999999 2026-11-30T00:00:00\n', encoding='utf-8')
        os.chmod(str(lock), 0o444)  # read-only for everyone: the O_RDWR open is refused
        try:
            if os.access(str(lock), os.W_OK):  # running as root: the permission model does not apply
                self.skipTest('root bypasses file permissions; the read-only fallback cannot be exercised')
            proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(len([c for c in payload[KEY]['changes'] if c['action'] == 'lock taken']), 2)
            self.assertEqual(lock.read_text(encoding='utf-8'), '999999 2026-11-30T00:00:00\n')  # not rewritten
            self.assertTrue(payload[KEY]['confs_restored'])
            self.assertEqual(self.held_locks(), [])
        finally:
            os.chmod(str(lock), 0o644)

    def test_the_read_only_lock_fallback_is_exercised_even_for_root(self):
        # the process-level case above is skipped under root (root bypasses the
        # permission bits); this pins the fallback itself: os.open refusing the
        # writable descriptor is answered with a read-only one, the flock is
        # taken on it, the pid text is left alone — never a refusal
        mod = load_tool_module()
        real_open = os.open
        opened = []

        def fake_open(path, flags, *mode):
            opened.append(flags)
            if flags & os.O_ACCMODE == os.O_RDWR:
                raise PermissionError(13, 'Permission denied', path)
            return real_open(path, flags, *mode)
        scratch = self.base / 'lock-scratch'
        scratch.mkdir()
        lock = scratch / ('nexmark.yaml' + LOCK)
        lock.write_text('4242 2026-11-30T00:00:00\n', encoding='utf-8')
        with mock.patch.object(mod.os, 'open', side_effect=fake_open):
            fd, refusal = mod.take_lock(str(scratch / 'nexmark.yaml'), [])
        self.assertIsNone(refusal, refusal)
        self.assertIsNotNone(fd)
        self.assertEqual(opened, [os.O_CREAT | os.O_RDWR, os.O_RDONLY])
        self.assertEqual(lock.read_text(encoding='utf-8'), '4242 2026-11-30T00:00:00\n')  # diagnostics not rewritten
        os.close(fd)  # releases the flock

    def test_a_failed_partial_log_write_does_not_skip_the_cancel(self):
        # the partial submit.log is evidence, the cancel is the job: when the
        # write fails (here the evidence path turns into a fifo mid-cell) the
        # cell detail says so and the receipt jid is still cancelled
        RestStub.add_job(derived_jid(1), state='RUNNING', start_ms=int(time.time() * 1000) + 10000)
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1', '--timeout', '2']
                                      + self.common_args(), switches={'RUNNER_SLEEP': '1', 'RUNNER_FIFO_EVIDENCE': '1'},
                                      timeout=120)
        self.assertEqual(proc.returncode, 1)
        cell = payload[KEY]['runs'][0]
        self.assertEqual(cell['status'], 'failed')
        self.assertIn('did not finish within 2s', cell['detail'])
        self.assertIn('the partial runner output was not written', cell['detail'])
        self.assertIn('cancelled the job(s) this cell submitted over REST', cell['detail'])
        self.assertEqual(cell['jid'], derived_jid(1))
        self.assertIn(('PATCH', '/jobs/%s?mode=cancel' % derived_jid(1)), RestStub.requests)

    def test_a_partial_log_write_that_raises_is_reported_not_raised(self):
        # the process-level case above has the path problem caught before the
        # write; a write that itself fails (disk full) is the one that used to
        # skip the cancel — drop_partial turns it into a sentence, never an
        # exception, so the cancel that follows still runs
        mod = load_tool_module()
        scratch = self.base / 'drop-scratch'
        scratch.mkdir()
        log = scratch / 'q4.p1.r0.submit.log'
        with mock.patch.object(mod, 'evidence_problem', return_value=None), \
                mock.patch.object(mod, 'write_file', side_effect=OSError(28, 'No space left on device')):
            sentence = mod.drop_partial(str(log), b'Job has been submitted with ID ' + b'0' * 32,
                                        'timeout')
        self.assertEqual(sentence, ' (the partial runner output could not be written: No space left on device)')
        self.assertFalse(log.exists())

    def test_an_evidence_dir_with_dotdot_keeps_its_symlink_visible_to_the_guard(self):
        # --evidence-dir link/../ev with link -> a directory: folding the ..
        # first (abspath) hides the symlink from the per-segment guard and the
        # evidence would land elsewhere; the dir is checked as given
        outside = self.base / 'outside'
        outside.mkdir()
        (self.machine['project'] / 'link').symlink_to(outside)
        before = self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf'])
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1', '--evidence-dir', 'link/../ev']
                                      + self.common_args())
        self.assertEqual(proc.returncode, 2)
        self.assertIsNone(payload)
        self.assertIn('a symbolic link in the path', proc.stderr)
        self.assertFalse((self.machine['capture'] / 'started').exists())
        self.assertFalse((outside / 'ev').exists())
        self.assertFalse((self.machine['project'] / 'ev').exists())
        self.assertEqual(before, self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf']))

    def test_a_config_in_flow_style_is_refused_in_plan(self):
        # Flink 1.19's config.yaml is standard YAML: a flow mapping is invisible
        # to the block-style reader, which would append a flat key next to it and
        # record the cell's parallelism as set — such a file is refused before
        # anything is touched; the block form of the same keys passes
        for line, why in (('parallelism: {default: 4}\n', 'flow mapping'),
                          ('pipeline: [object-reuse]\n', 'flow'),
                          ('rest: &r {address: localhost}\n', 'anchor'),
                          ('<<: *base\n', 'merge'),
                          ('- parallelism.default: 1\n', 'sequence item'),
                          ('"rest.port": 8081\n', 'quoted')):
            with self.subTest(line=line):
                self.machine['flink_conf'].write_text('rest.port: %d\n%s' % (self.rest.port, line), encoding='utf-8')
                proc, payload = self.run_tool(['plan', '--parallelism', '1'] + self.common_args())
                self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
                self.assertIn('cannot read or edit the Flink config reliably', payload[KEY]['error_message'])
                self.assertIn(why, payload[KEY]['error_message'])
                self.assertIn('rewrite that file in block style', payload[KEY]['next_step'])
        self.machine['flink_conf'].write_text(
            'rest.port: %d\nparallelism:\n  default: 1\n  maximum: 4\n' % self.rest.port, encoding='utf-8')
        proc, payload = self.run_tool(['plan', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_the_failure_hint_says_the_matrix_starts_over(self):
        # the rerun does not resume at the failed cell: it runs the matrix again
        # from the first cell — the hint says so, instead of "resumes"
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args(),
                                      switches={'RUNNER_FAIL': '1'})
        self.assertEqual(proc.returncode, 1)
        self.assertIn('the matrix runs again from the first cell', payload[KEY]['next_step'])
        self.assertNotIn('resumes', payload[KEY]['next_step'])

    # --- --out -----------------------------------------------------------------
    def test_out_guardrails(self):
        # --parallelism 1: the refusal under test must come from --out, not from a gate
        guarded = [
            (['run', '--yes', '--parallelism', '1', '--out', '../outside.json'] + self.common_args(),
             'project directory'),
            (['run', '--yes', '--parallelism', '1', '--out', 'taken.json'] + self.common_args(),
             'already exists'),
        ]
        (self.machine['project'] / 'taken.json').write_text('x', encoding='utf-8')
        for args, expected in guarded:
            proc, payload = self.run_tool(args)
            self.assertEqual(proc.returncode, 2, args)
            self.assertIn(expected, proc.stderr + proc.stdout)
        # a fifo is refused even with --overwrite
        fifo = self.machine['project'] / 'fifo.json'
        os.mkfifo(str(fifo))
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1', '--out', 'fifo.json',
                                       '--overwrite'] + self.common_args())
        self.assertEqual(proc.returncode, 2)
        self.assertIn('not a regular file', proc.stderr + proc.stdout)
        # a symlinked --out is refused
        link = self.machine['project'] / 'link.json'
        (self.machine['project'] / 'real.json').write_text('x', encoding='utf-8')
        link.symlink_to(self.machine['project'] / 'real.json')
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1', '--out', 'link.json',
                                       '--overwrite'] + self.common_args())
        self.assertEqual(proc.returncode, 2)
        # nothing ran while refusing
        self.assertFalse((self.machine['capture'] / 'started').exists())
        self.assertEqual(self.no_backups(), [])

    # --- crash shape -----------------------------------------------------------
    def test_tool_abort_result_has_the_full_key_set(self):
        # a directory at the flink-conf backup path makes the backup crash half-way in:
        # nothing has been swapped yet, and the result still carries every key
        original_nexmark = self.machine['nexmark_conf'].read_bytes()
        os.makedirs(str(self.machine['flink_conf']) + BAK)
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 2)
        r = payload[KEY]
        self.assertEqual(set(r), RESULT_KEYS, r)
        self.assertTrue(r['error_message'].startswith('tool aborted'))
        # the crash cannot tell whether the confs were restored: null (unknown),
        # never a guessed false — and the next_step says to check by hand
        self.assertIsNone(r['confs_restored'])
        self.assertIn('aborted before the restore could be verified', r['next_step'])
        self.assertEqual(r['runs'], [])
        self.assertEqual(original_nexmark, self.machine['nexmark_conf'].read_bytes())
        self.assertEqual(self.no_backups(), [])

    def test_refused_runs_carry_confs_restored_true(self):
        # the run contract holds on the refusal branches too: nothing was touched,
        # so the confs on disk are the originals — confs_restored true (present,
        # not missing); plan keeps omitting the key
        refusals = [
            ['run', '--parallelism', '1'] + self.common_args(),  # no --yes
            ['run', '--yes', '--flink-home', str(self.base / 'nowhere'),
             '--nexmark-home', str(self.machine['nexmark'])],  # missing prerequisite
        ]
        for args in refusals:
            proc, payload = self.run_tool(args)
            self.assertEqual(proc.returncode, 2, args)
            r = payload[KEY]
            self.assertIn('confs_restored', r, args)
            self.assertTrue(r['confs_restored'], args)
        # a live lock refusal: a second run while the first holds the flock
        first = self.start_tool(['run', '--yes', '--parallelism', '1', '--timeout', '8']
                                + self.common_args(), switches={'RUNNER_SLEEP': '1'})
        self.wait_for_runner(first)
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 2)
        self.assertIn('another run holds the lock', payload[KEY]['error_message'])
        self.assertTrue(payload[KEY]['confs_restored'])  # never touched: originals
        first.communicate(timeout=120)
        # and plan omits the key (it never touches the confs at all)
        proc, payload = self.run_tool(['plan', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 0)
        self.assertNotIn('confs_restored', payload[KEY])

    # --- the suggested command runs as printed ---------------------------------
    def test_the_suggested_command_runs_as_printed(self):
        proc, payload = self.run_tool(['plan', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 0)
        marker = 'then run '
        self.assertIn(marker, payload[KEY]['next_step'])
        command = payload[KEY]['next_step'].split(marker, 1)[1].strip()
        self.assertIn('--flink-home', command)
        other = self.base / 'project-b'
        other.mkdir(parents=True, exist_ok=True)
        done = subprocess.run(['bash', '-c', command], cwd=str(other), env=self.env(),
                              capture_output=True, text=True, timeout=180)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue((other / 'e2e' / 'perf' / 'bench' / 'q4.p1.r0.out').exists())

    def test_parallelism_must_be_positive_integers(self):
        proc, payload = self.run_tool(['plan', '--parallelism', '0,x'] + self.common_args())
        self.assertEqual(proc.returncode, 2)
        self.assertIn('parallelism', proc.stderr)

    def test_timeout_zero_is_refused_not_silently_swapped(self):
        # --timeout 0 is not "no limit" and must never fall through to the 3600
        # default either (a masked explicit value is undiscoverable in the
        # report): a non-positive value is refused before anything runs — no
        # conf touched, no runner invoked
        before = self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf'])
        for value in ('0', '-5'):
            proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1', '--timeout', value]
                                          + self.common_args(), switches={'RUNNER_SLEEP': '1'})
            self.assertEqual(proc.returncode, 2, value)
            self.assertIsNone(payload, value)
            self.assertIn('--timeout must be a positive number of seconds', proc.stderr)
        self.assertFalse((self.machine['capture'] / 'started').exists())
        self.assertEqual(before, self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf']))
        # a positive value passes through as given; the default applies without the flag
        proc, payload = self.run_tool(['plan', '--parallelism', '1', '--timeout', '7'] + self.common_args())
        self.assertEqual(payload[KEY]['timeout'], 7)
        proc, payload = self.run_tool(['plan', '--parallelism', '1'] + self.common_args())
        self.assertEqual(payload[KEY]['timeout'], 3600)

    # --- the engine's own surface ----------------------------------------------
    def test_queries_select_the_matrix(self):
        proc, payload = self.run_tool(['run', '--yes'] + self.common_args(['--queries', 'q7,q3', '--parallelism', '1,2']))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        runs = payload[KEY]['runs']
        self.assertEqual([(x['query'], x['parallelism']) for x in runs],
                         [('q7', 1), ('q7', 2), ('q3', 1), ('q3', 2)])
        self.assertEqual([x['jid'] for x in runs], [derived_jid(n) for n in (1, 2, 3, 4)])
        self.assertEqual([x['metrics']['query'] for x in runs], ['q7', 'q7', 'q3', 'q3'])
        self.assertEqual(payload[KEY]['queries'], ['q7', 'q3'])
        self.assertEqual(payload[KEY]['parallelism'], [1, 2])
        self.assertTrue(all(x['comparable'] for x in runs))

    def test_unknown_and_q6_queries_are_refused(self):
        before = self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf'])
        for spec in ('q6', 'q99', 'q0,q6'):
            proc, payload = self.run_tool(['plan'] + self.common_args(['--queries', spec]))
            self.assertEqual(proc.returncode, 2, spec)
            self.assertIsNone(payload, spec)
            self.assertIn('not runnable nexmark queries', proc.stderr)
            self.assertIn('q6' if 'q6' in spec else 'q99', proc.stderr)
        self.assertFalse((self.machine['capture'] / 'started').exists())
        self.assertEqual(before, self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf']))

    def test_object_reuse_adds_r1_cells_after_each_r0(self):
        proc, payload = self.run_tool(['run', '--yes', '--object-reuse']
                                      + self.common_args(['--parallelism', '1,2']))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        r = payload[KEY]
        self.assertTrue(r['object_reuse'])
        self.assertEqual([(x['parallelism'], x['object_reuse'], x['status']) for x in r['runs']],
                         [(1, False, 'done'), (1, True, 'done'), (2, False, 'done'), (2, True, 'done')])
        for call, par, reuse in ((1, 1, False), (2, 1, True), (3, 2, False), (4, 2, True)):
            conf = (self.machine['capture'] / ('flinkconf.%d.yaml' % call)).read_text(encoding='utf-8')
            self.assertIn('pipeline.object-reuse: %s' % ('true' if reuse else 'false'), conf)
            self.assertIn('parallelism.default: %d' % par, conf)
        for name in ('q4.p1.r0.out', 'q4.p1.r1.out', 'q4.p2.r0.out', 'q4.p2.r1.out'):
            self.assertTrue(self.evidence(name).is_file(), name)
        self.assertEqual([x['jid'] for x in r['runs']], [derived_jid(n) for n in (1, 2, 3, 4)])
        _, planned = self.run_tool(['plan', '--object-reuse'] + self.common_args(['--parallelism', '1,2']))
        self.assertTrue(planned[KEY]['object_reuse'])
        self.assertIn('--object-reuse', planned[KEY]['next_step'])

    def test_the_engine_never_fetches_a_plan_on_either_side(self):
        # the pushdown judgement is the consumer's: the engine hands over the
        # receipt jid and reads no plan itself, on the gluten side no less than
        # on the native one
        for gluten in (False, True):
            with self.subTest(gluten=gluten):
                shutil.rmtree(self.base, ignore_errors=True)  # a clean machine per subTest: the stub's call counter restarts
                self.machine = self.build_machine(gluten=gluten)
                RestStub.reset()
                proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertEqual(payload[KEY]['side'], 'gluten' if gluten else 'native')
                self.assertEqual(payload[KEY]['runs'][0]['jid'], derived_jid(1))
                self.assertEqual([rq for rq in RestStub.requests if '/plan' in rq[1]], [])
                self.assertNotIn('plan_checked', payload[KEY]['runs'][0])

    def test_out_cannot_escape_through_a_symlinked_directory(self):
        # --out link/../x.json with link -> a directory: a lexical check folds the
        # .. first and sees <project>/x.json, the kernel resolves the link first
        # and writes <link's parent>/x.json — every segment as given is checked
        outside = self.base / 'outside'
        outside.mkdir()
        (self.machine['project'] / 'link').symlink_to(outside)
        escaped = self.base / 'escaped.json'
        escaped.write_text('precious\n', encoding='utf-8')
        for extra in ([], ['--overwrite']):
            proc, payload = self.run_tool(['plan', '--out', 'link/../escaped.json'] + extra + self.common_args())
            self.assertEqual(proc.returncode, 2, extra)
            self.assertIn('--out must be a regular path inside the project directory', proc.stderr)
            self.assertIn('a symbolic link in the path', proc.stderr)
            self.assertFalse((self.machine['capture'] / 'started').exists())
        self.assertEqual(escaped.read_text(encoding='utf-8'), 'precious\n')
        proc, _ = self.run_tool(['plan', '--out', 'link/nested.json'] + self.common_args())
        self.assertEqual(proc.returncode, 2)
        self.assertFalse((outside / 'nested.json').exists())
        (self.machine['project'] / 'sub').mkdir()
        proc, _ = self.run_tool(['plan', '--out', 'sub/../inside.json'] + self.common_args())
        self.assertEqual(proc.returncode, 0)
        self.assertTrue((self.machine['project'] / 'inside.json').is_file())

    def test_evidence_dir_through_a_symlink_is_refused_before_anything(self):
        # a parent that is a link is refused even when it points inside the
        # project — and before anything runs: no conf touched, no runner invoked
        real = self.machine['project'] / 'real-evidence'
        real.mkdir()
        (self.machine['project'] / 'ev').symlink_to(real)
        before = self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf'])
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1', '--evidence-dir', 'ev']
                                      + self.common_args())
        self.assertEqual(proc.returncode, 2)
        self.assertIsNone(payload)
        self.assertIn('a symbolic link in the path', proc.stderr)
        self.assertFalse((self.machine['capture'] / 'started').exists())
        self.assertEqual(before, self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf']))
        self.assertEqual(self.no_backups(), [])

    def test_timed_out_runner_is_killed_as_a_whole_process_group(self):
        # the runner runs in its own session; the timeout takes the whole group
        # down — the sleep 300 the stub leaves behind goes with it instead of
        # lingering behind a cell reported as timed out
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1', '--timeout', '3']
                                      + self.common_args(), switches={'RUNNER_SLEEP': '1'})
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(payload[KEY]['runs'][0]['status'], 'failed')
        pid = int((self.machine['capture'] / 'grandchild.pid').read_text(encoding='utf-8').strip())
        deadline = time.time() + 10
        state = proc_state(pid)
        while state not in (None, 'Z') and time.time() < deadline:
            time.sleep(0.2)
            state = proc_state(pid)
        self.assertIn(state, (None, 'Z'), 'grandchild %d still alive (%s) after the group kill' % (pid, state))

    def test_bare_y_is_not_the_consent(self):
        # argparse would abbreviate --y (or --yes-chai) to the only --yes option:
        # the consent must come from the literal flag, never a prefix of it
        before = self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf'])
        for bare in ('--y', '--ye', '--yes-chai'):
            proc, payload = self.run_tool(['run', '--parallelism', '1', bare] + self.common_args())
            self.assertEqual(proc.returncode, 2, bare)
            self.assertIsNone(payload, bare)
            self.assertIn('unrecognized arguments', proc.stderr)
        self.assertFalse((self.machine['capture'] / 'started').exists())
        self.assertEqual(before, self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf']))

    def test_sibling_backup_suffixes_are_named_in_a_lost_original_refusal(self):
        # the fixed conf sits in nexmark.yaml and no backup under this engine's
        # suffix is beside it — but a category skill's .bak is: the refusal names
        # it, the original is most likely under it
        conf = self.machine['nexmark_conf']
        original = conf.read_bytes()
        mod = load_tool_module()
        conf.write_text(mod.fixed_conf_text('localhost', 8188), encoding='utf-8')
        (conf.parent / (conf.name + '.flink-velox-agg.bak')).write_bytes(original)
        proc, payload = self.run_tool(['plan', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 2)
        self.assertIn('no backup of the original is beside it', payload[KEY]['error_message'])
        self.assertIn('nexmark.yaml.flink-velox-agg.bak', payload[KEY]['error_message'])

    def test_command_includes_skip_check_when_used(self):
        proc, payload = self.run_tool(['plan', '--parallelism', '1', '--skip-check']
                                      + self.common_args())
        self.assertEqual(proc.returncode, 0)
        self.assertIn('--skip-check', payload[KEY]['next_step'])

    # --- result.json is the real verdict, never a constant ----------------------
    @unittest.skipUnless(os.environ.get('BENCH_CONTRACT_INJECT_FAILURE') == '1',
                         'failure injection: only the result.json wiring self-test runs this')
    def test_injected_failure_flips_the_result_json(self):
        self.fail('injected failure — this run must land success=false in result.json '
                  'and exit 1, never a hardcoded success')

    def test_result_json_reflects_the_real_outcome(self):
        # the judgment harness pins itself: with a failing test injected, the child
        # run's result.json must say success=false and exit 1 — the case.yaml
        # `json_field: success expect true` then guards the real wiring, not a
        # constant (the child writes its result.json in an isolated results dir)
        child_results = self.base / 'child-results'
        env = dict(os.environ, BENCH_CONTRACT_INJECT_FAILURE='1',
                   BENCH_CONTRACT_RESULTS=str(child_results))
        proc = subprocess.run([sys.executable, str(CASE_DIR / 'run.py'),
                               'BenchCase.test_injected_failure_flips_the_result_json'],
                              cwd=str(self.machine['project']), env=env,
                              capture_output=True, text=True, timeout=180)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        written = json.loads((child_results / 'result.json').read_text(encoding='utf-8'))
        self.assertIs(written['success'], False)
        self.assertEqual(written['failures'], 1)
        self.assertIn('injected failure', written['first_failure'])


def main():
    RESULTS.mkdir(parents=True, exist_ok=True)
    module = sys.modules[__name__]
    loader = unittest.defaultTestLoader
    names = sys.argv[1:]
    suite = (loader.loadTestsFromNames(names, module) if names
             else loader.loadTestsFromModule(module))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    first_failure = None
    if result.failures or result.errors:
        _, text = (result.failures + result.errors)[0]
        first_failure = str(text).strip().splitlines()[-1]
    report = {
        'case': 'bench-contract',
        'skill': 'flink-nexmark-bench',
        'success': result.wasSuccessful(),
        'tests': result.testsRun,
        'failures': len(result.failures),
        'errors': len(result.errors),
        'first_failure': first_failure,
    }
    (RESULTS / 'result.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    sys.exit(0 if result.wasSuccessful() else 1)


if __name__ == '__main__':
    main()
