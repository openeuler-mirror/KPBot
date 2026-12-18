#!/usr/bin/env python3
"""expr-contract — tier-A case for flink-velox-nexmark-expr.

Drives scripts/nexmark_expr.py (plan / run) against a fake machine laid out
in a scratch directory: a fake Flink home (bin/flink, conf/config.yaml — the one
Flink reads on this line — conf/workers, lib with the dist and nexmark jars,
optionally gluten/velox jars to make the GlutenFlink side), a fake nexmark tree
whose bin/run_query.sh is a stub recording the confs it sees and printing a
canned "Nexmark Results" table (the row throughput from a per-query, per-call
map; switches for exit-failure, no-table, small-events and sleep), and a real
local HTTP stub answering /overview, /jobs/overview, /jobs/<jid>/plan (the expr
pushdown judgement reads engine fields only — the description is a trap on
purpose) and PATCH /jobs/<jid>?mode=cancel (the Flink 1.19 termination
endpoint; the old /jobs/<jid>/cancel sub-path stays dead). The script only
ever runs in a child process with explicit --flink-home / --nexmark-home and
FLINK_HOME / NEXMARK_HOME
overridden — nothing from the real machine is in play, and the runner stub is a
child of that child.

Pins: plan prints the 24-cell matrix and the expr family and touches nothing
(byte identity of both confs); the fixed query set takes no --queries override
(argparse refuses, exit 2); the side is reported, never a gate; the REST and
slot prechecks are warnings, never refusals (--skip-check skips the probes
entirely, and a run against a dead REST still completes); the 1.19 entry
contract (the version read off the flink-dist jar's name — a different line,
or an unrecognisable one, is refused before anything is touched); the full run
contract (nexmark conf swapped in as a whole with this cluster's REST endpoint,
parallelism.default and object-reuse=false set per cell, evidence tree +
metrics parsing, events off the calibre flagged not comparable, the first
failure stopping the matrix with the rest NOT RUN); a timed-out or interrupted
cell drops the runner's partial output as its *.submit.log and cancels exactly
the job its own receipt named over REST (PATCH /jobs/<jid>?mode=cancel) — a
runner that named no JobID cancels nothing (a time window would catch other
users' jobs on a shared cluster) and the detail says so; the SIGINT/SIGTERM
path cancels the same way; failed and pending cells carry the full runs[] key
set with nulled values; the expr pushdown judgement on the GlutenFlink side is
owned by the receipt jid alone (the plan read is that jid's own, a foreign
plan never feeds the verdict, a cell whose runner named no jid reports
unknown: gluten-expr nodes -> yes; clean or other-shape or description trap ->
FAILED no; REST refuse -> unknown; native -> not applicable, no REST spent);
q14's CountChar UDF reported on its own (the marker sighted in the gluten
engine fields -> reported; unnamed -> pushdown_detail says the UDF status is
unknown and scopes the yes to the arithmetic/CASE expression pushdown; no
expression gluten node at all -> the UDF ran native with its host operators;
non-udf queries never get the CountChar sentences); the static expr semantics
per query (expression type / functions / udf flag, all 6 queries);
the summary arithmetic (mean of the per-query means, not comparable
cells excluded); the calibre file byte-identical to performance-verify's; the
run lock beside each conf as a kernel flock (two concurrent runs cannot both
enter — the second is refused exit 2; a crashed holder's lock file is taken
over, never unlinked; a lock that is itself a symlink is refused; plan never
locks); the backup published atomically, created 0600 (never world-readable
during the copy, whatever the umask) and carrying the original's own bits from
before the rename on; the restore chowning the original
owner back (copystat copies no uid/gid), outcome in changes; confs restored
after success, failure and SIGTERM — byte-identical, confs_restored telling
the truth (a refusal: true, nothing touched; a tool abort: null, unknowable);
crashed-run leftovers repaired first, a lost original refused (the twin skills'
leftovers included — the fixed conf is byte-identical, nobody's .bak is claimed);
confs, backups and locks that are symbolic links refused; --out guardrails; the
evidence guard carrying the full --out rule (realpath containment — a parent
symlink pointing outside the project is refused — plus the write-time re-check
of a path swapped to a link or a fifo mid-cell); the crash result carrying the
full key set; the terminology section (GlutenFlink official naming); the
cal/calc/filter shapes matched as whole words (a gluten LocalHashAggregate /
LocalSort node — the 'cal' hiding inside "local" — is an aggregate / sort
shape, not an expression pushdown, both called directly and end-to-end as
FAILED-no plans); the family routing naming all five members (rank included)
and the q10 filesystem sink stated honestly in both documents; the run lock
being the family-shared <conf>.flink-velox-bench.lock (a foreign holder of the
shared lock is refused exactly like this skill's own second run); --timeout 0
refused outright instead of being silently swapped for the default;
result.json reflecting the real unittest outcome (a failing suite writes
success=false and exits 1 — pinned by an injected-failure child run); the
suggested command running as printed from another directory.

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
SCRIPT = ROOT / 'scripts' / 'nexmark_expr.py'
PERF_SKILL = ROOT.parent / 'flink-velox-performance-verify'  # the calibre twin
RESULTS = pathlib.Path(os.environ.get('EXPR_CONTRACT_RESULTS', str(CASE_DIR / 'results')))
SCRATCH = RESULTS / 'scratch'

KEY = 'flink_velox_nexmark_expr_result'
BAK = '.flink-velox-expr.bak'
LOCK = '.flink-velox-bench.lock'  # the family-shared run lock: no skill name in it
PERF_BAK = '.flink-velox-perf.bak'
RANK_BAK = '.flink-velox-rank.bak'
FAMILY = ('flink-velox-performance-verify', 'flink-velox-nexmark-join',
          'flink-velox-nexmark-agg', 'flink-velox-nexmark-expr',
          'flink-velox-nexmark-rank')
SLOTS_PER_TM = 8
FIXED_QUERIES = ('q1', 'q2', 'q10', 'q14', 'q21', 'q22')

RESULT_KEYS = {'success', 'checked_at', 'command', 'side', 'gluten_jars', 'flink_home',
               'nexmark_home', 'effective_conf', 'rest', 'slots', 'calibre', 'queries',
               'parallelism', 'timeout', 'skip_check', 'evidence_dir', 'runs', 'expr_analysis',
               'summary', 'changes', 'warnings', 'confs_restored', 'next_step', 'error_message'}

RUN_BASE_KEYS = {'query', 'parallelism', 'object_reuse', 'status', 'runner_exit', 'metrics',
                 'comparable', 'gluten_nodes', 'expr_gluten_nodes', 'udf_gluten_nodes',
                 'plan_checked', 'plan_jids', 'plan_problem'}

RUNNER_STUB = textwrap.dedent('''\
    #!/usr/bin/env bash
    # fake run_query.sh: records the confs it runs under, then prints a canned
    # "Nexmark Results" table; the row throughput comes from RUNNER_TP
    # ("q1=1000000+4000000;q14=3000000" — per query, per call of that query,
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
    [ "${RUNNER_STEAL_BAK:-}" = 1 ] && mv "$NEXMARK_HOME/conf/nexmark.yaml.flink-velox-expr.bak" "$CAPTURE/stolen.bak" 2>/dev/null || true
    # the job this cell submits: a marker the REST stub only sees from now on
    # (a real job shows up in /jobs/overview only after submission), carrying
    # the plan mode PLAN_MODES picked for this query (default clean). The jid —
    # RUNNER_JID, else a per-call 32-hex-shaped id — names the marker file AND
    # is printed as the submission receipt the tool must key on; RUNNER_NO_JID
    # simulates a runner whose output names no job (the ownership-unknown path)
    mode="clean"
    for pair in ${PLAN_MODES//;/ }; do
      k="${pair%%=*}"
      [ "$k" = "$q" ] && mode="${pair#*=}"
    done
    jid="${RUNNER_JID:-$(printf '%032d' "$n")}"
    mkdir -p "$CAPTURE/jobs"
    echo "$(date +%s%3N) $mode" > "$CAPTURE/jobs/$jid.job"
    [ "${RUNNER_NO_JID:-}" = 1 ] || echo "Job has been submitted with ID $jid"
    # mid-cell evidence swap (RUNNER_SWAP_EVIDENCE / RUNNER_FIFO_EVIDENCE): the
    # path was clean when the cell started; by the write it is a link / a fifo
    if [ "${RUNNER_SWAP_EVIDENCE:-}" = 1 ] || [ "${RUNNER_FIFO_EVIDENCE:-}" = 1 ]; then
      p="$(grep -E '^parallelism.default:' "$FLINK_HOME/conf/config.yaml" | head -1 | awk '{print $2}')"
      mkdir -p e2e/perf/expr
      if [ "${RUNNER_SWAP_EVIDENCE:-}" = 1 ]; then
        rm -f "e2e/perf/expr/$q.p$p.out"; ln -s "$CAPTURE/victim.out" "e2e/perf/expr/$q.p$p.out"
      else
        rm -f "e2e/perf/expr/$q.p$p.submit.log"; mkfifo "e2e/perf/expr/$q.p$p.submit.log"
      fi
    fi
    [ "${RUNNER_FAIL:-}" = 1 ] && { echo "runner: boom" >&2; exit 7; }
    if [ "${RUNNER_SLEEP:-}" = 1 ]; then
      [ "${RUNNER_QUIET:-}" = 1 ] || echo "runner: job submitted, stub output before the long sleep"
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

# plan fixtures for the expr pushdown judgement: engine fields only carry the
# signal; descriptions embed SQL-ish text and are traps on purpose
GLUTEN_EXPR_NODES = [
    {'id': 1, 'operator': 'Gluten Filter', 'operator_strategy': 'Filter',
     'description': 'plain text', 'inputs': [{'ship_strategy': 'GlutenHASH', 'exchange': 'forward'}]},
    {'id': 2, 'operator': 'Gluten cal', 'operator_strategy': 'Calc',
     'description': 'plain text'},
]
CLEAN_NODES = [
    {'id': 1, 'operator': 'Calc', 'operator_strategy': 'Calc',
     'description': 'calc over bid with arithmetic and built-ins'},
]
GLUTEN_OTHER_NODES = [  # gluten present, but only join/aggregate shapes: the expressions fell back
    {'id': 1, 'operator': 'Gluten Hash Aggregate', 'operator_strategy': 'Aggregate', 'description': 'native'},
    {'id': 2, 'operator': 'Calc', 'operator_strategy': 'Calc', 'description': 'native calc'},
]
LOCAL_AGG_NODES = [  # the word-boundary trap: 'cal' hides inside "local"/"LocalHashAggregate",
    # the operator itself (or its ship strategy) marks the node gluten — an
    # aggregate shape, never an expression pushdown
    {'id': 1, 'operator': 'Gluten LocalHashAggregate', 'operator_strategy': 'LocalHashAggregate',
     'description': 'gluten agg via the operator name'},
    {'id': 2, 'operator': 'LocalHashAggregate', 'operator_strategy': 'LocalHashAggregate',
     'description': 'gluten agg via the ship strategy',
     'inputs': [{'ship_strategy': 'GlutenHASH', 'exchange': 'forward'}]},
]
LOCAL_SORT_NODES = [  # the sort twin of the same trap: gluten LocalSort is not a Calc/Filter either
    {'id': 1, 'operator': 'Gluten LocalSort', 'operator_strategy': 'LocalSort', 'description': 'native'},
]
DESC_TRAP_NODES = [  # descriptions mention gluten / calc: engine fields stay clean
    {'id': 1, 'operator': 'Calc', 'operator_strategy': 'Calc',
     'description': 'gluten marker in sql text'},
    {'id': 2, 'operator': 'Filter', 'operator_strategy': 'Filter',
     'description': 'calc probe in sql text'},
]
GLUTEN_UDF_NODES = [  # q14's own sighting: the engine fields carry the scalar-UDF marker
    {'id': 1, 'operator': 'Gluten cal', 'operator_strategy': 'Calc(count_char)',
     'description': 'plain text'},
    {'id': 2, 'operator': 'Gluten Filter', 'operator_strategy': 'Filter',
     'description': 'plain text'},
]
PLAN_FIXTURES = {'gluten-expr': GLUTEN_EXPR_NODES, 'clean': CLEAN_NODES,
                 'other-shape': GLUTEN_OTHER_NODES, 'desc-trap': DESC_TRAP_NODES,
                 'agg-local': LOCAL_AGG_NODES, 'sort-local': LOCAL_SORT_NODES,
                 'gluten-udf': GLUTEN_UDF_NODES}


class RestStub(threading.Thread):
    """A live /overview endpoint for the liveness probe, the job side the
    timeout-cancel path talks to (GET /jobs/overview; PATCH
    /jobs/<jid>?mode=cancel — the Flink 1.19 termination endpoint, the only
    shape that cancels; the old /jobs/<jid>/cancel sub-path answers 404 and
    must stay dead) and the plan side the expr pushdown judgement reads
    (GET /jobs/<jid>/plan — the REST API wraps the plan in a 'plan' key like
    the real one). Every request lands in RestStub.requests — the receipt-jid
    ownership pins read it. Jobs come from two places: an in-memory registry
    the test registers timeouts with, and marker files the runner stub drops
    as it "submits" (a job shows up in /jobs/overview only from its submission
    on, and only then — the way a real cluster behaves); a marker carries
    '<start_ms> <plan-mode>' and is named by its jid."""

    jobs = {}
    capture_dir = None
    refuse_overview = 0  # answer /jobs/overview with 500 this many times (REST jitter)
    requests = []        # (method, path-with-query) as answered, reset per test
    guard = threading.Lock()

    @classmethod
    def add_job(cls, jid, state='RUNNING', start_ms=None, fail_cancel=False, plan_mode=None):
        with cls.guard:
            cls.jobs[jid] = {'jid': jid, 'name': 'nexmark %s' % jid, 'state': state,
                             'start-time': int(time.time() * 1000) if start_ms is None else start_ms,
                             'fail_cancel': fail_cancel, 'plan_mode': plan_mode}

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
                    if len(parts) == 2:
                        out.append({'jid': marker.stem, 'name': 'nexmark %s' % marker.stem,
                                    'state': 'FINISHED', 'start-time': int(parts[0]),
                                    '_mode': parts[1]})
        return out

    @classmethod
    def plan_for(cls, jid):
        with cls.guard:
            if jid in cls.jobs:
                # a registry job's plan comes from its plan_mode (None: an empty plan)
                return 200, {'type': 'jobplan',
                             'plan': {'nodes': PLAN_FIXTURES.get(cls.jobs[jid].get('plan_mode'), [])}}
        for job in cls.marker_jobs():
            if job['jid'] == jid:
                if job['_mode'] == 'refuse':
                    return 404, {'errors': ['no plan']}
                return 200, {'type': 'jobplan', 'plan': {'nodes': PLAN_FIXTURES.get(job['_mode'], [])}}
        return 404, {}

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
                    jobs += [{k: v for k, v in job.items() if k not in ('fail_cancel', 'plan_mode')}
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
    """The child environment: no FLINK_HOME / NEXMARK_HOME / RUNNER_* / PLAN_MODES
    from this machine."""
    env = {k: v for k, v in os.environ.items()
           if k not in ('FLINK_HOME', 'NEXMARK_HOME', 'PLAN_MODES')
           and not k.startswith('RUNNER_')}
    env.update(extra)
    return env


def derived_jid(call):
    """The receipt jid the runner stub prints for its <call>-th invocation when
    RUNNER_JID is not set — a 32-digit id, the shape the tool's parser keys on."""
    return '%032d' % call


def load_tool_module():
    """The script as an importable module — the judgement functions called
    directly, the way a reviewer would poke them from a REPL."""
    import importlib.util
    spec = importlib.util.spec_from_file_location('nexmark_expr_case', str(SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ExprCase(unittest.TestCase):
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
                 '--nexmark-home', str(self.machine['nexmark'])] + (extra or []))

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
        return self.machine['project'] / 'e2e' / 'perf' / 'expr' / name

    def analysis_of(self, payload, query):
        return next(a for a in payload[KEY]['expr_analysis'] if a['query'] == query)

    def summary_of(self, payload, group):
        return next(s for s in payload[KEY]['summary'] if s['group'] == group)

    # --- plan ----------------------------------------------------------------
    def test_plan_prints_matrix_and_touches_nothing(self):
        before = self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf'])
        args = ['plan'] + self.common_args()
        proc, payload = self.run_tool(args)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(payload[KEY]['success'])
        self.assertEqual(set(payload[KEY]), RESULT_KEYS - {'confs_restored'}, payload[KEY])
        self.assertEqual(payload[KEY]['queries'], list(FIXED_QUERIES))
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
        # the human-readable plan carries the expr family, the conf preview and the matrix size
        rendered, _ = self.run_tool(args, as_json=False)
        self.assertEqual(rendered.returncode, 0)
        self.assertIn('fixed expr family', rendered.stdout)
        self.assertIn('swapped in', rendered.stdout)
        self.assertIn('restored afterwards', rendered.stdout)
        self.assertIn('PLAN: 24 cell(s)', rendered.stdout)
        self.assertEqual(before, self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf']))
        self.assertEqual(self.no_backups(), [])

    def test_plan_carries_the_static_expr_analysis_skeleton(self):
        proc, payload = self.run_tool(['plan', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 0)
        self.assertEqual([a['query'] for a in payload[KEY]['expr_analysis']], list(FIXED_QUERIES))
        for entry in payload[KEY]['expr_analysis']:
            self.assertIsNone(entry['throughput_avg'])
            self.assertEqual(entry['pushdown'], 'not_applicable')  # native side
        self.assertEqual([s['group'] for s in payload[KEY]['summary']],
                         ['scalar-arith', 'predicate-function', 'datetime', 'string'])
        for entry in payload[KEY]['summary']:
            self.assertIsNone(entry['avg'])
        # on the GlutenFlink side the skeleton says not_run instead
        self.machine = self.build_machine(gluten=True)
        proc, payload = self.run_tool(['plan', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 0)
        for entry in payload[KEY]['expr_analysis']:
            self.assertEqual(entry['pushdown'], 'not_run')

    def test_plan_on_gluten_side_reports_the_side_no_gate(self):
        self.machine = self.build_machine(gluten=True)
        proc, payload = self.run_tool(['plan', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(payload[KEY]['side'], 'gluten')
        self.assertEqual(payload[KEY]['gluten_jars'], ['gluten-flink-1.19.2.jar', 'velox4j-1.0.jar'])
        rendered, _ = self.run_tool(['plan', '--parallelism', '1'] + self.common_args(), as_json=False)
        self.assertIn('pushdown verdict', rendered.stdout)

    def test_rest_and_slot_prechecks_are_warnings_not_gates(self):
        # the expr calibre: checks best-effort, no hard REST / slot gate — REST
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
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(payload[KEY]['success'])
        self.assertEqual(len(payload[KEY]['runs']), 6)
        self.assertIn('REST', ' '.join(w['detail'] for w in payload[KEY]['warnings']))

    def test_fixed_query_set_takes_no_queries_override(self):
        # the expr family is the skill's identity: --queries is refused outright
        proc, _ = self.run_tool(['plan', '--queries', 'q0'] + self.common_args())
        self.assertEqual(proc.returncode, 2)
        self.assertIn('unrecognized arguments: --queries', proc.stderr)
        proc2, _ = self.run_tool(['run', '--yes', '--queries', 'q1,q14'] + self.common_args())
        self.assertEqual(proc2.returncode, 2)
        self.assertIn('unrecognized arguments: --queries', proc2.stderr)
        self.assertFalse((self.machine['capture'] / 'started').exists())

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

    # --- the 1.19 entry contract ------------------------------------------------
    def test_a_non_119_flink_line_is_refused_before_anything_touched(self):
        # mxj1314: the entry promises the 1.19 line, but bin/flink existing proved
        # nothing — the version is read off the flink-dist jar's file name before
        # anything is touched, and a different line is a blocked finding on both
        # plan and run (the run would otherwise swap the confs and submit
        # benchmarks into a cluster the skill does not speak for)
        dist = self.machine['flink'] / 'lib' / 'flink-dist-1.19.2.jar'
        dist.rename(str(dist.with_name('flink-dist-1.20.0.jar')))
        original = self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf'])
        for args in (['plan'], ['run', '--yes']):
            proc, payload = self.run_tool(args + ['--parallelism', '1'] + self.common_args())
            self.assertEqual(proc.returncode, 2, args)
            r = payload[KEY]
            self.assertIn('this skill runs on the Flink 1.19 line only, found 1.20.0',
                          r['error_message'], args)
            self.assertIn('install Flink 1.19.x', r['next_step'], args)
            if args[0] == 'run':
                self.assertTrue(r['confs_restored'], args)  # nothing was touched: refusal shape
            else:
                self.assertNotIn('confs_restored', r)  # plan never touches anything
        self.assertEqual(original, self.snapshot(self.machine['flink_conf'],
                                                 self.machine['nexmark_conf']))
        self.assertEqual(self.no_backups(), [])
        self.assertFalse((self.machine['capture'] / 'started').exists())

    def test_an_unrecognisable_flink_version_is_refused(self):
        # an unidentifiable version is its own refusal — never a silent
        # best-effort into unknown territory: without the dist jar, or with a
        # dist jar whose name carries no version, the tool says it cannot tell
        for dist_name in (None, 'flink-dist-SNAPSHOT.jar'):
            with self.subTest(dist=dist_name):
                machine = self.build_machine(dist=(dist_name or 'flink-dist-1.19.2.jar'))
                if dist_name is None:
                    os.unlink(str(machine['flink'] / 'lib' / 'flink-dist-1.19.2.jar'))
                proc, payload = self.run_tool(['plan', '--parallelism', '1',
                                               '--flink-home', str(machine['flink']),
                                               '--nexmark-home', str(machine['nexmark'])],
                                              switches={'CAPTURE': str(machine['capture'])})
                self.assertEqual(proc.returncode, 2)
                self.assertIn('cannot tell the Flink version under', payload[KEY]['error_message'])
                self.assertIn('1.19', payload[KEY]['next_step'])

    def test_the_version_comes_off_the_dist_jar_name(self):
        # the unit pin: the parser reads exactly the version token out of the
        # dist jar's file name and nothing else in lib/ can answer for it
        mod = load_tool_module()
        machine = self.build_machine()
        self.assertEqual(mod.flink_dist_version(str(machine['flink'])), '1.19.2')
        for name, expected in (('flink-dist-1.19.jar', '1.19'),
                               ('flink-dist-gluten-1.19.1.jar', '1.19.1'),
                               ('flink-dist-2.0.0.jar', '2.0.0')):
            with self.subTest(name=name):
                shutil.rmtree(self.base, ignore_errors=True)  # no leftover dist jar from a sibling
                machine = self.build_machine(dist=name)
                self.assertEqual(mod.flink_dist_version(str(machine['flink'])), expected)

    # --- run -----------------------------------------------------------------
    def test_run_needs_yes_and_touches_nothing(self):
        before = self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf'])
        proc, payload = self.run_tool(['run', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 2)
        self.assertIn('--yes', payload[KEY]['error_message'])
        self.assertEqual(before, self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf']))
        self.assertEqual(self.no_backups(), [])
        self.assertFalse((self.machine['capture'] / 'started').exists())

    def test_run_matrix_captures_and_restores(self):
        original_nexmark = self.machine['nexmark_conf'].read_bytes()
        original_flink = self.machine['flink_conf'].read_bytes()
        out = self.machine['project'] / 'result.json'
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1',
                                       '--out', 'result.json'] + self.common_args())
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        r = payload[KEY]
        self.assertTrue(r['success'])
        self.assertTrue(r['confs_restored'])
        self.assertEqual([(run['query'], run['parallelism']) for run in r['runs']],
                         [(q, 1) for q in FIXED_QUERIES])
        self.assertTrue(all(run['object_reuse'] is False for run in r['runs']))
        run = r['runs'][0]
        self.assertEqual(run['status'], 'done')
        self.assertEqual(run['runner_exit'], 0)
        self.assertEqual(run['metrics']['events_num'], 100000000)
        self.assertEqual(run['metrics']['throughput'], 2352941.2)
        self.assertEqual(run['metrics']['time_s'], 42.5)
        self.assertTrue(run['comparable'])
        # evidence: the table and the full runner log
        table = self.evidence('q1.p1.out').read_text(encoding='utf-8')
        self.assertIn('Nexmark Results', table)
        self.assertIn('| q1', table)
        self.assertIn('Nexmark Results',
                      self.evidence('q1.p1.submit.log').read_text(encoding='utf-8'))
        # the stub saw the swapped-in fixed conf with this cluster's REST endpoint
        swapped = (self.machine['capture'] / 'nexmark.1.yaml').read_text(encoding='utf-8')
        self.assertIn('suite.bench.events.num: 100000000', swapped)
        self.assertIn('flink.rest.port: %d' % self.rest.port, swapped)
        self.assertNotIn('suite.100m', swapped)
        calls = (self.machine['capture'] / 'calls.log').read_text(encoding='utf-8')
        self.assertIn('parallelism.default: 1', calls)
        self.assertIn('pipeline.object-reuse: false', calls)
        # both confs restored to the byte, no backups left behind
        self.assertEqual(original_nexmark, self.machine['nexmark_conf'].read_bytes())
        self.assertEqual(original_flink, self.machine['flink_conf'].read_bytes())
        self.assertEqual(self.no_backups(), [])
        actions = [c['action'] for c in r['changes']]
        self.assertEqual(actions.count('backed up'), 2)
        self.assertEqual(actions.count('restored'), 2)
        self.assertIn('swapped in', actions)
        # --out carries the same result
        written = json.loads(out.read_text(encoding='utf-8'))
        self.assertEqual(written[KEY]['success'], True)

    # --- the expr pushdown judgement -------------------------------------------
    def test_gluten_side_judges_pushdown_from_the_plans(self):
        self.machine = self.build_machine(gluten=True)
        # the six cells submit six jobs (marker per call): q1 pushed down, q2
        # clean, q10 gluten but other shapes only (the expressions fell back),
        # q14's plan refused over REST, q21 pushed down, q22 a description trap
        modes = ('q1=gluten-expr;q2=clean;q10=other-shape;q14=refuse;'
                 'q21=gluten-expr;q22=desc-trap')
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args(),
                                      switches={'PLAN_MODES': modes})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        r = payload[KEY]
        self.assertEqual(r['side'], 'gluten')
        by_query = {run['query']: run for run in r['runs']}
        self.assertTrue(by_query['q1']['plan_checked'])
        self.assertEqual(by_query['q1']['gluten_nodes'], 2)
        self.assertEqual(by_query['q1']['expr_gluten_nodes'], 2)
        self.assertEqual(by_query['q10']['gluten_nodes'], 1)  # gluten present, expression not
        self.assertEqual(by_query['q10']['expr_gluten_nodes'], 0)
        self.assertFalse(by_query['q14']['plan_checked'])  # plan REST answered 404
        expected = {'q1': 'yes', 'q2': 'no', 'q10': 'no', 'q14': 'unknown',
                    'q21': 'yes', 'q22': 'no'}
        for query, pushdown in expected.items():
            self.assertEqual(self.analysis_of(payload, query)['pushdown'], pushdown,
                             '%s: %s' % (query, self.analysis_of(payload, query)))
        self.assertIn('fell back to native operators',
                      self.analysis_of(payload, 'q2')['pushdown_detail'])
        self.assertIn('REST', self.analysis_of(payload, 'q14')['pushdown_detail'])
        # a job belongs to exactly one cell: every jid attributed once
        self.assertEqual(sorted(j for run in r['runs'] for j in run['plan_jids']),
                         sorted(derived_jid(n) for n in range(1, 7)))
        # the human report marks a fallen-back expression FAILED; q14's line
        # carries the udf marker
        rendered, _ = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args(),
                                    as_json=False, switches={'PLAN_MODES': modes})
        self.assertEqual(rendered.returncode, 0)
        self.assertIn('FAILED pushdown no', rendered.stdout)
        self.assertIn('pushdown yes', rendered.stdout)
        self.assertIn('[udf]', rendered.stdout)

    def test_gluten_expr_node_matching_is_word_scoped(self):
        # 'cal' as a bare substring also lives inside "local": the old matcher
        # counted a gluten LocalHashAggregate node as an expression pushdown —
        # the exact false positive this analysis exists to catch. The shape
        # must appear as whole words: cal / calc / filter.
        mod = load_tool_module()
        shapes = [
            ({'operator': 'Gluten LocalHashAggregate',
              'operator_strategy': 'LocalHashAggregate'}, False),  # the reviewer's direct repro
            ({'operator': 'LocalHashAggregate', 'operator_strategy': 'LocalHashAggregate',
              'inputs': [{'ship_strategy': 'GlutenHASH', 'exchange': 'forward'}]}, False),
            ({'operator': 'Gluten LocalSort', 'operator_strategy': 'LocalSort'}, False),
            ({'operator': 'Gluten Hash Aggregate', 'operator_strategy': 'Aggregate'}, False),
            ({'operator': 'Gluten calendar'}, False),  # a word that merely starts with cal
            ({'operator': 'Gluten cal'}, True),  # the observed engine marker
            ({'operator': 'Gluten Filter'}, True),
            ({'operator': 'Calc', 'operator_strategy': 'Calc',
              'inputs': [{'ship_strategy': 'GlutenHASH'}]}, True),  # native shape, gluten via ship
            ({'operator': 'Calc', 'operator_strategy': 'Calc'}, False),  # not gluten at all
        ]
        for node, expected in shapes:
            with self.subTest(operator=node.get('operator')):
                self.assertIs(mod.gluten_expr_node(node), expected, node)

    def test_local_shaped_gluten_nodes_stay_a_failed_pushdown(self):
        # sort-only / agg-only gluten plans — including the LocalHashAggregate
        # forms — count as gluten nodes with zero expression nodes: pushdown
        # no, and the human report marks it FAILED
        self.machine = self.build_machine(gluten=True)
        modes = 'q1=agg-local;q2=sort-local'
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args(),
                                      switches={'PLAN_MODES': modes})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        r = payload[KEY]
        by_query = {run['query']: run for run in r['runs']}
        self.assertEqual(by_query['q1']['gluten_nodes'], 2)  # both LocalHashAggregate forms
        self.assertEqual(by_query['q1']['expr_gluten_nodes'], 0)
        self.assertEqual(by_query['q2']['gluten_nodes'], 1)  # gluten LocalSort
        self.assertEqual(by_query['q2']['expr_gluten_nodes'], 0)
        for query in ('q1', 'q2'):
            self.assertEqual(self.analysis_of(payload, query)['pushdown'], 'no')
            self.assertIn('fell back to native operators',
                          self.analysis_of(payload, query)['pushdown_detail'])
        rendered, _ = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args(),
                                    as_json=False, switches={'PLAN_MODES': modes})
        self.assertEqual(rendered.returncode, 0)
        self.assertIn('FAILED pushdown no', rendered.stdout)

    def test_native_side_spends_no_rest_round_trip(self):
        # no jobs registered: the native side never fetches a plan at all
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 0)
        for run in payload[KEY]['runs']:
            self.assertFalse(run['plan_checked'])
            self.assertIsNone(run['gluten_nodes'])
        for entry in payload[KEY]['expr_analysis']:
            self.assertEqual(entry['pushdown'], 'not_applicable')
        rendered, _ = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args(),
                                    as_json=False)
        self.assertIn('pushdown n/a (native side)', rendered.stdout)

    def test_gluten_side_with_rest_dead_reports_unknown(self):
        self.machine = self.build_machine(gluten=True)
        self.machine['flink_conf'].write_text(
            'rest.address: 127.0.0.1\nrest.port: 1\ntaskmanager.numberOfTaskSlots: 8\n', encoding='utf-8')
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)  # the run itself is fine
        for run in payload[KEY]['runs']:
            self.assertFalse(run['plan_checked'])
            self.assertIn('REST', run['plan_problem'])
        for entry in payload[KEY]['expr_analysis']:
            self.assertEqual(entry['pushdown'], 'unknown')
            self.assertIn('REST', entry['pushdown_detail'])

    # --- q14's CountChar UDF: reported on its own, honestly ---------------------
    def test_gluten_udf_marker_matching_is_engine_field_scoped(self):
        # the unit pin: count_char / CountChar / udf as words in the engine fields
        # of a gluten node — the description is a trap like everywhere else
        mod = load_tool_module()
        shapes = [
            ({'operator': 'Gluten cal', 'operator_strategy': 'Calc(count_char)'}, True),
            ({'operator': 'Gluten CountChar'}, True),
            ({'operator': 'Gluten Filter', 'operator_strategy': 'scalar udf'}, True),
            ({'operator': 'Gluten cal', 'operator_strategy': 'Calc'}, False),  # no marker
            ({'operator': 'Calc', 'operator_strategy': 'Calc(count_char)'}, False),  # not gluten
            ({'operator': 'Gluten cal', 'operator_strategy': 'Calc',
              'description': 'count_char(extra, c) in sql text'}, False),  # description excluded
        ]
        for node, expected in shapes:
            with self.subTest(strategy=node.get('operator_strategy')):
                self.assertIs(mod.gluten_udf_node(node), expected, node)

    def test_q14_reports_the_countchar_udf_place_honestly(self):
        # mxj1314: q14 runs arithmetic + CASE + CountChar together — a yes from
        # Calc/Filter shapes speaks only for the expression pushdown; the UDF's
        # own place is reported separately when the plan's engine fields name it,
        # and honestly says unknown when they do not
        self.machine = self.build_machine(gluten=True)
        # (a) the plan's engine fields carry the marker: expression yes AND the
        # CountChar sighting reported
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args(),
                                      switches={'PLAN_MODES': 'q14=gluten-udf'})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        run = next(r for r in payload[KEY]['runs'] if r['query'] == 'q14')
        self.assertTrue(run['plan_checked'])
        self.assertEqual(run['expr_gluten_nodes'], 2)
        self.assertEqual(run['udf_gluten_nodes'], 1)
        q14 = self.analysis_of(payload, 'q14')
        self.assertEqual(q14['pushdown'], 'yes')
        self.assertIn('CountChar UDF markers (count_char/udf) present in the gluten plan '
                      'engine fields of 1 of 1 checked cell(s)', q14['pushdown_detail'])
        # (b) gluten Calc shapes but no UDF marker: the yes is scoped to the
        # arithmetic/CASE expression pushdown, the UDF status says unknown
        self.machine = self.build_machine(gluten=True)
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args(),
                                      switches={'PLAN_MODES': 'q14=gluten-expr'})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        run = next(r for r in payload[KEY]['runs'] if r['query'] == 'q14')
        self.assertEqual(run['expr_gluten_nodes'], 2)
        self.assertEqual(run['udf_gluten_nodes'], 0)
        q14 = self.analysis_of(payload, 'q14')
        self.assertEqual(q14['pushdown'], 'yes')
        self.assertIn('CountChar UDF pushdown status unknown', q14['pushdown_detail'])
        self.assertIn('speaks for the arithmetic/CASE expression pushdown only',
                      q14['pushdown_detail'])
        # the human report still marks the udf_used query with its [udf] flag
        rendered, _ = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args(),
                                    as_json=False, switches={'PLAN_MODES': 'q14=gluten-expr'})
        self.assertEqual(rendered.returncode, 0)
        self.assertIn('[udf]', rendered.stdout)
        # (c) no expression gluten node at all: everything — the UDF included —
        # ran on the native side, and the detail says so
        self.machine = self.build_machine(gluten=True)
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args(),
                                      switches={'PLAN_MODES': 'q14=other-shape'})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        q14 = self.analysis_of(payload, 'q14')
        self.assertEqual(q14['pushdown'], 'no')
        self.assertIn('the CountChar UDF ran on the native side with the expression '
                      'operators it lives in', q14['pushdown_detail'])
        # non-udf queries never get the CountChar sentences
        self.assertNotIn('CountChar', self.analysis_of(payload, 'q1')['pushdown_detail'])

    def test_expr_analysis_fields_are_complete(self):
        # the metadata completeness of all 6 queries: every semantic field
        # present, non-empty, and true to the query SQL
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 0)
        self.assertEqual([a['query'] for a in payload[KEY]['expr_analysis']], list(FIXED_QUERIES))
        for entry in payload[KEY]['expr_analysis']:
            for key in ('expression_type', 'functions', 'udf_used', 'focus', 'group',
                        'throughput_avg', 'cells_done', 'cells_comparable',
                        'pushdown', 'pushdown_detail'):
                self.assertIn(key, entry)
            for key in ('expression_type', 'functions', 'focus', 'group', 'pushdown'):
                self.assertTrue(entry[key], entry)
            self.assertIsInstance(entry['udf_used'], bool)
            self.assertIn(entry['group'], ('scalar-arith', 'predicate-function', 'datetime', 'string'))
        # the semantics are the real queries': q1 multiplies the price by 0.908,
        # q2 keeps every 123rd auction, q10 formats the timestamp twice
        q1 = self.analysis_of(payload, 'q1')
        self.assertEqual(q1['expression_type'], '标量算术')
        self.assertIn('0.908', q1['functions'])
        self.assertIn('price', q1['functions'])
        q2 = self.analysis_of(payload, 'q2')
        self.assertIn('MOD', q2['functions'])
        self.assertIn('123', q2['functions'])
        q10 = self.analysis_of(payload, 'q10')
        self.assertIn('DATE_FORMAT', q10['functions'])
        self.assertIn('yyyy-MM-dd', q10['functions'])
        # q14 is the family's only UDF query: the price conversion is evaluated
        # twice (predicate + projection), the CASE branches on HOUR(dateTime)
        # and count_char is the Java scalar UDF
        q14 = self.analysis_of(payload, 'q14')
        self.assertTrue(q14['udf_used'])
        self.assertIn('count_char', q14['functions'])
        self.assertIn('HOUR', q14['functions'])
        for query in ('q1', 'q2', 'q10', 'q21', 'q22'):
            self.assertFalse(self.analysis_of(payload, query)['udf_used'])
        # q21 case-branches on the channel and extracts a regex group from the
        # url; q22 splits the url on '/'
        q21 = self.analysis_of(payload, 'q21')
        self.assertIn('REGEXP_EXTRACT', q21['functions'])
        self.assertIn('channel', q21['functions'])
        q22 = self.analysis_of(payload, 'q22')
        self.assertIn('SPLIT_INDEX', q22['functions'])
        self.assertIn('url', q22['functions'])
        # the group is the summary bucket: q1 / q14 -> scalar-arith, q2 ->
        # predicate-function, q10 -> datetime, q21 / q22 -> string
        groups = {a['query']: a['group'] for a in payload[KEY]['expr_analysis']}
        self.assertEqual(groups, {'q1': 'scalar-arith', 'q2': 'predicate-function',
                                  'q10': 'datetime', 'q14': 'scalar-arith',
                                  'q21': 'string', 'q22': 'string'})

    def test_summary_arithmetic_is_mean_of_query_means(self):
        # stubbed throughputs: q1 gets 1e6 (not comparable) then 4e6; the
        # scalar-arith average is the mean of the q1 / q14 query means, not the
        # pooled mean over cells; a not-comparable cell drops out of its
        # query's mean
        tp = ('q1=1000000+4000000;q2=800000+800000;q10=1000000+1000000;'
              'q14=3000000+3000000;q21=600000+600000;q22=700000+700000')
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1,2',
                                       ] + self.common_args(),
                                      switches={'RUNNER_TP': tp, 'RUNNER_SMALL_CALLS': '1'})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        r = payload[KEY]
        self.assertEqual(len(r['runs']), 12)  # 6 queries x 2 parallelism steps
        q1_run = [run for run in r['runs'] if run['query'] == 'q1']
        self.assertFalse(q1_run[0]['comparable'])  # small events: dropped from the mean
        self.assertTrue(q1_run[1]['comparable'])
        self.assertEqual(self.analysis_of(payload, 'q1')['throughput_avg'], 4000000.0)
        self.assertEqual(self.analysis_of(payload, 'q14')['throughput_avg'], 3000000.0)
        self.assertEqual(self.analysis_of(payload, 'q2')['throughput_avg'], 800000.0)
        self.assertEqual(self.analysis_of(payload, 'q10')['throughput_avg'], 1000000.0)
        self.assertEqual(self.analysis_of(payload, 'q21')['throughput_avg'], 600000.0)
        self.assertEqual(self.analysis_of(payload, 'q22')['throughput_avg'], 700000.0)
        # scalar-arith = (4e6 + 3e6) / 2 = 3.5e6 — the mean of the query means,
        # with q1's not-comparable cell excluded upstream
        self.assertEqual(self.summary_of(payload, 'scalar-arith'),
                         {'group': 'scalar-arith', 'queries': ['q1', 'q14'],
                          'avg': 3500000.0, 'cell_count': 3})
        self.assertEqual(self.summary_of(payload, 'predicate-function')['avg'], 800000.0)
        self.assertEqual(self.summary_of(payload, 'datetime')['avg'], 1000000.0)
        self.assertEqual(self.summary_of(payload, 'string')['avg'], 650000.0)
        self.assertEqual(self.summary_of(payload, 'string')['cell_count'], 4)
        # the human report carries the four summary lines
        rendered, _ = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args(),
                                    as_json=False, switches={'RUNNER_TP': tp})
        self.assertIn('scalar-arith avg', rendered.stdout)
        self.assertIn('predicate-function avg', rendered.stdout)
        self.assertIn('datetime avg', rendered.stdout)
        self.assertIn('string avg', rendered.stdout)

    def test_first_failure_stops_the_matrix(self):
        original_nexmark = self.machine['nexmark_conf'].read_bytes()
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args(),
                                      switches={'RUNNER_FAIL': '1'})
        self.assertEqual(proc.returncode, 1)
        r = payload[KEY]
        self.assertFalse(r['success'])
        self.assertEqual(r['runs'][0]['status'], 'failed')
        self.assertIn('exited 7', r['runs'][0]['detail'])
        self.assertEqual(r['runs'][1]['status'], 'pending')
        self.assertIn('not run', r['runs'][1]['detail'])
        self.assertFalse(self.evidence('q2.p1.out').exists())
        self.assertTrue(r['confs_restored'])
        self.assertEqual(original_nexmark, self.machine['nexmark_conf'].read_bytes())
        self.assertIn('matrix resumes', r['next_step'])
        # a query whose cells never ran reports not_run (on the side where the
        # verdict applies at all)
        self.machine = self.build_machine(gluten=True)
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1']
                                      + self.common_args(), switches={'RUNNER_FAIL': '1'})
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(self.analysis_of(payload, 'q22')['pushdown'], 'not_run')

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
        log = self.evidence('q1.p1.submit.log')
        self.assertIn('stub output before the long sleep', log.read_text(encoding='utf-8'))
        self.assertIn('Job has been submitted with ID %s' % derived_jid(1),
                      log.read_text(encoding='utf-8'))
        self.assertIn('see %s' % log, run['detail'])
        self.assertFalse(self.evidence('q1.p1.out').exists())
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
        # runs[] keys are constant whatever happened to the cell (expr-table.md §8):
        # a timed-out and a not-run cell report the same keys, values nulled out
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1', '--timeout', '2']
                                      + self.common_args(), switches={'RUNNER_SLEEP': '1'})
        self.assertEqual(proc.returncode, 1)
        timeout_cell, not_run_cell = payload[KEY]['runs'][0], payload[KEY]['runs'][1]
        for run in (timeout_cell, not_run_cell):
            self.assertTrue(RUN_BASE_KEYS <= set(run), sorted(set(RUN_BASE_KEYS) - set(run)))
            self.assertIsNone(run['runner_exit'])
            self.assertIsNone(run['metrics'])
            self.assertIsNone(run['gluten_nodes'])
            self.assertIsNone(run['expr_gluten_nodes'])
            self.assertIsNone(run['udf_gluten_nodes'])
            self.assertFalse(run['comparable'])
            self.assertFalse(run['plan_checked'])
        for key in ('table', 'submit_log'):  # the attempted cell knows its evidence paths too
            self.assertIn(key, timeout_cell)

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
        # and out of the summary: the query mean drops the cell, the group
        # average is the mean of the query means that remain
        self.assertIsNone(self.analysis_of(payload, 'q1')['throughput_avg'])
        # scalar-arith keeps q14 (q1 dropped); the other families are untouched —
        # each its single query's mean
        self.assertEqual(self.summary_of(payload, 'scalar-arith')['avg'], 2352941.2)
        self.assertEqual(self.summary_of(payload, 'scalar-arith')['cell_count'], 1)
        self.assertEqual(self.summary_of(payload, 'predicate-function')['avg'], 2352941.2)
        self.assertEqual(self.summary_of(payload, 'datetime')['avg'], 2352941.2)
        self.assertEqual(self.summary_of(payload, 'string')['avg'], 2352941.2)

    # --- evidence-file guards (the --out rule, per file) ------------------------
    def test_evidence_symlink_is_not_written_through(self):
        victim = self.base / 'victim.out'
        victim.write_text('precious evidence from an earlier tool\n', encoding='utf-8')
        out = self.evidence('q1.p1.out')
        os.makedirs(str(out.parent), exist_ok=True)
        out.symlink_to(victim)
        original_nexmark = self.machine['nexmark_conf'].read_bytes()
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 1)
        run = payload[KEY]['runs'][0]
        self.assertEqual(run['status'], 'failed')
        self.assertIn('q1.p1.out is a symbolic link', run['detail'])
        self.assertIn('never written through a link', run['detail'])
        self.assertTrue(os.path.islink(str(out)))  # the link itself survives
        self.assertEqual(victim.read_bytes(), b'precious evidence from an earlier tool\n')
        self.assertFalse((self.machine['capture'] / 'started').exists())  # the runner never ran
        self.assertFalse(self.evidence('q1.p1.submit.log').exists())
        self.assertTrue(payload[KEY]['confs_restored'])
        self.assertEqual(original_nexmark, self.machine['nexmark_conf'].read_bytes())
        self.assertEqual(self.no_backups(), [])

    def test_evidence_fifo_fails_the_cell_without_hanging(self):
        # a fifo at the submit.log would block the write after a whole cell's
        # benchmark: the cell fails on the guard instead, before the runner starts
        fifo = self.evidence('q1.p1.submit.log')
        os.makedirs(str(fifo.parent), exist_ok=True)
        os.mkfifo(str(fifo))
        original_nexmark = self.machine['nexmark_conf'].read_bytes()
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 1)
        run = payload[KEY]['runs'][0]
        self.assertEqual(run['status'], 'failed')
        self.assertIn('q1.p1.submit.log exists and is not a regular file', run['detail'])
        self.assertIn('fifo', run['detail'])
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
        expr_outside = outside / 'perf' / 'expr'
        expr_outside.mkdir(parents=True)
        victim = expr_outside / 'q1.p1.out'
        victim.write_text('an earlier tool\'s evidence\n', encoding='utf-8')
        (self.machine['project'] / 'e2e').symlink_to(outside)  # the whole tree links out
        original_nexmark = self.machine['nexmark_conf'].read_bytes()
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 1)
        run = payload[KEY]['runs'][0]
        self.assertEqual(run['status'], 'failed')
        self.assertIn('resolves outside the project directory', run['detail'])
        self.assertIn('--out rule', run['detail'])
        self.assertTrue(os.path.islink(str(self.machine['project'] / 'e2e')))  # untouched
        self.assertEqual(victim.read_text(encoding='utf-8'), 'an earlier tool\'s evidence\n')
        self.assertFalse((self.machine['capture'] / 'started').exists())  # the runner never ran
        self.assertTrue(payload[KEY]['confs_restored'])
        self.assertEqual(original_nexmark, self.machine['nexmark_conf'].read_bytes())

    def test_evidence_swapped_mid_cell_is_not_written_through(self):
        # the paths were clean when the cell started; the runner swapped them to a
        # symlink / a fifo before finishing — the write-time re-check refuses
        # instead of writing a whole cell's benchmark through the link / blocking
        for switch, target in (('RUNNER_SWAP_EVIDENCE', 'q1.p1.out'),
                               ('RUNNER_FIFO_EVIDENCE', 'q1.p1.submit.log')):
            with self.subTest(switch=switch):
                shutil.rmtree(self.base, ignore_errors=True)  # a clean machine per subTest
                self.machine = self.build_machine()
                if switch == 'RUNNER_SWAP_EVIDENCE':
                    (self.machine['capture'] / 'victim.out').write_text('precious\n', encoding='utf-8')
                proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1']
                                              + self.common_args(), switches={switch: '1'})
                self.assertEqual(proc.returncode, 1)
                run = payload[KEY]['runs'][0]
                self.assertEqual(run['status'], 'failed')
                self.assertIn('changed under the cell', run['detail'])
                if switch == 'RUNNER_SWAP_EVIDENCE':
                    self.assertIn('%s is a symbolic link' % target, run['detail'])
                    self.assertEqual((self.machine['capture'] / 'victim.out').read_text(
                        encoding='utf-8'), 'precious\n')  # not written through
                    self.assertTrue(os.path.islink(str(self.evidence(target))))
                else:
                    self.assertIn('%s exists and is not a regular file' % target, run['detail'])
                    self.assertTrue(stat.S_ISFIFO(os.stat(str(self.evidence(target))).st_mode))
                if switch == 'RUNNER_SWAP_EVIDENCE':
                    self.assertFalse(self.evidence('q1.p1.submit.log').exists())  # neither file written
                else:
                    self.assertFalse(self.evidence('q1.p1.out').exists())  # the fifo is never opened
                self.assertTrue(payload[KEY]['confs_restored'])

    def test_sigterm_restores_the_confs_and_cancels_nothing_unattributed(self):
        # symmetric with the timeout path, but the killed runner's output is
        # gone: no receipt jid survives, so nothing is cancelled — a job-set
        # difference or a time window would catch other users' jobs submitted in
        # the same window on a shared cluster; the confs still restore and the
        # detail says exactly what happened
        original_nexmark = self.machine['nexmark_conf'].read_bytes()
        original_flink = self.machine['flink_conf'].read_bytes()
        proc = subprocess.Popen(
            [sys.executable, str(SCRIPT), '--json', 'run', '--yes', '--parallelism', '1']
            + self.common_args(), cwd=str(self.machine['project']),
            env=self.env({'RUNNER_SLEEP': '1'}),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.wait_for_runner(proc)
        RestStub.add_job('strangers-job', start_ms=int(time.time() * 1000) + 10000)
        proc.send_signal(signal.SIGTERM)
        out, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 1)
        payload = json.loads(out)
        r = payload[KEY]
        self.assertFalse(r['success'])
        self.assertEqual(r['runs'][0]['status'], 'failed')
        self.assertIn('interrupted', r['runs'][0]['detail'])
        self.assertIn('named no JobID', r['runs'][0]['detail'])
        self.assertIn('nothing was cancelled', r['runs'][0]['detail'])
        self.assertEqual(RestStub.jobs['strangers-job']['state'], 'RUNNING')  # never a stranger's
        self.assertEqual([p for method, p in RestStub.requests if method == 'PATCH'], [])
        self.assertIsNone(r['runs'][0]['runner_exit'])  # interrupted cell: full key set too
        self.assertIsNone(r['runs'][0]['metrics'])
        self.assertFalse(r['runs'][0]['comparable'])
        self.assertTrue(r['confs_restored'])
        # restored to the byte (both confs), the locks released, no backups left
        self.assertEqual(original_nexmark, self.machine['nexmark_conf'].read_bytes())
        self.assertEqual(original_flink, self.machine['flink_conf'].read_bytes())
        self.assertEqual(self.no_backups(), [])
        self.assertEqual(self.held_locks(), [])

    # --- the run lock: two runs, one installation ------------------------------
    def test_the_run_lock_is_the_family_shared_one(self):
        # the lock file carries no skill name: every family member flocks the
        # same <conf>.flink-velox-bench.lock beside each conf, so a foreign
        # holder (any sibling's live process) is refused exactly like this
        # skill's own second run — the private-suffix locks once let two
        # members interleave a backup+swap against the same conf pair
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        for conf in (self.machine['flink_conf'], self.machine['nexmark_conf']):
            self.assertTrue((conf.parent / (conf.name + LOCK)).is_file(), conf)
        self.assertIn("LOCK_SUFFIX = '.flink-velox-bench.lock'",
                      SCRIPT.read_text(encoding='utf-8'))
        for doc in (ROOT / 'SKILL.md', ROOT / 'references' / 'expr-table.md'):
            self.assertIn('.flink-velox-bench.lock', doc.read_text(encoding='utf-8'))
        # a foreign flock holder — the stand-in for any sibling family skill —
        # blocks a run over the kernel, no matter whose process it is
        import fcntl
        lock = self.machine['nexmark_conf'].parent / ('nexmark.yaml' + LOCK)
        fd = os.open(str(lock), os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            original = self.snapshot(self.machine['flink_conf'], self.machine['nexmark_conf'])
            second, payload = self.run_tool(['run', '--yes', '--parallelism', '1']
                                            + self.common_args())
            self.assertEqual(second.returncode, 2)
            self.assertIn('another run holds the lock', payload[KEY]['error_message'])
            self.assertEqual(payload[KEY]['changes'], [])  # the refusal touched nothing
            self.assertEqual(original, self.snapshot(self.machine['flink_conf'],
                                                     self.machine['nexmark_conf']))
        finally:
            os.close(fd)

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
        self.assertIn('benchmark conf and the original backup is gone', payload[KEY]['error_message'])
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
        self.assertIn('original backup is gone', payload[KEY]['error_message'])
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
        self.assertIn('original backup is gone', payload[KEY]['error_message'])
        self.assertEqual(join_bak.read_bytes(), b'join skill user original\n')
        self.assertFalse((self.machine['nexmark_conf'].parent / ('nexmark.yaml' + BAK)).exists())

    def test_nexmark_agg_leftover_is_also_refused(self):
        # the fourth skill of the family (nexmark-agg) shares the same fixed conf
        # byte for byte too: its crashed-run leftover is likewise refused, its
        # .flink-velox-agg.bak never claimed or touched
        fixed = (PERF_SKILL / 'conf' / 'nexmark-bench.yaml').read_text(encoding='utf-8')
        self.machine['nexmark_conf'].write_text(fixed, encoding='utf-8')
        agg_bak = self.machine['nexmark'] / 'conf' / 'nexmark.yaml.flink-velox-agg.bak'
        agg_bak.write_bytes(b'agg skill user original\n')
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 2)
        self.assertIn('original backup is gone', payload[KEY]['error_message'])
        self.assertEqual(agg_bak.read_bytes(), b'agg skill user original\n')
        self.assertFalse((self.machine['nexmark_conf'].parent / ('nexmark.yaml' + BAK)).exists())

    def test_nexmark_rank_leftover_is_also_refused(self):
        # the fifth family member (nexmark-rank, the same batch) shares the
        # same fixed conf byte for byte too: its crashed-run leftover is
        # likewise refused, its .flink-velox-rank.bak never claimed or touched
        fixed = (PERF_SKILL / 'conf' / 'nexmark-bench.yaml').read_text(encoding='utf-8')
        self.machine['nexmark_conf'].write_text(fixed, encoding='utf-8')
        rank_bak = self.machine['nexmark'] / 'conf' / ('nexmark.yaml' + RANK_BAK)
        rank_bak.write_bytes(b'rank skill user original\n')
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 2)
        self.assertIn('original backup is gone', payload[KEY]['error_message'])
        self.assertEqual(rank_bak.read_bytes(), b'rank skill user original\n')
        self.assertFalse((self.machine['nexmark_conf'].parent / ('nexmark.yaml' + BAK)).exists())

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

    def test_plan_evidence_is_owned_by_the_receipt_jid(self):
        # mxj1314: a time window on a shared cluster collects other users' jobs
        # submitted in the same window — a foreign plan's gluten nodes would
        # flip this cell's verdict. The plan read is the receipt jid's own: the
        # foreign job's plan is never even asked for, and a runner that names no
        # jid leaves the verdict unknown instead of guessing from a stranger's
        # plan
        self.machine = self.build_machine(gluten=True)
        foreign = 'e' * 32
        RestStub.add_job(foreign, start_ms=int(time.time() * 1000) + 10000, plan_mode='gluten-expr')
        # (a) the receipt jid's plan, the foreign gluten plan beside it unheard of
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        run = payload[KEY]['runs'][0]
        self.assertTrue(run['plan_checked'])
        self.assertEqual(run['plan_jids'], [derived_jid(1)])
        self.assertEqual(run['gluten_nodes'], 0)  # the clean own plan — not the foreign gluten one
        self.assertEqual(self.analysis_of(payload, 'q1')['pushdown'], 'no')
        plan_gets = [p for method, p in RestStub.requests
                     if method == 'GET' and p.startswith('/jobs/') and p.endswith('/plan')]
        self.assertEqual(plan_gets,
                         ['/jobs/%s/plan' % derived_jid(n) for n in range(1, 7)])  # each own jid
        self.assertEqual(RestStub.jobs[foreign]['state'], 'RUNNING')
        # (b) a runner that names no JobID: the verdict stays unknown, the foreign
        # gluten job must not flip it to yes
        self.machine = self.build_machine(gluten=True)
        with RestStub.guard:
            RestStub.requests.clear()  # the new machine's story starts here
        RestStub.add_job(foreign, start_ms=int(time.time() * 1000) + 10000, plan_mode='gluten-expr')
        proc, payload = self.run_tool(['run', '--yes', '--parallelism', '1'] + self.common_args(),
                                       switches={'RUNNER_NO_JID': '1'})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        run = payload[KEY]['runs'][0]
        self.assertFalse(run['plan_checked'])
        self.assertEqual(run['plan_jids'], [])
        self.assertIn('named no JobID', run['plan_problem'])
        self.assertIn('ownership', run['plan_problem'])
        self.assertEqual(self.analysis_of(payload, 'q1')['pushdown'], 'unknown')
        self.assertIn('named no JobID', self.analysis_of(payload, 'q1')['pushdown_detail'])
        plan_gets = [p for method, p in RestStub.requests
                     if method == 'GET' and p.startswith('/jobs/') and p.endswith('/plan')]
        self.assertEqual(plan_gets, [])  # the foreign plan was never fetched
        self.assertEqual(RestStub.jobs[foreign]['state'], 'RUNNING')

    # --- terminology --------------------------------------------------------------
    def test_terminology_official_name_and_no_bare_abbreviation(self):
        skill_md = (ROOT / 'SKILL.md').read_text(encoding='utf-8')
        self.assertIn('## 术语', skill_md)
        self.assertIn('GlutenFlink', skill_md)  # the official name is spelled out
        for doc in (skill_md, (ROOT / 'references' / 'expr-table.md').read_text(encoding='utf-8')):
            self.assertIsNone(re.search(r'\bGFV\b', doc), 'the bare abbreviation must not appear')
        # the judgement never reads the description: engine fields only
        script = SCRIPT.read_text(encoding='utf-8')
        self.assertIn('gluten_mention', script)
        self.assertIn('deliberately excluded', script)

    def test_the_docs_name_all_five_family_members(self):
        # the routing closes over the whole batch: performance-verify, join,
        # agg, rank and this skill are all named in the description-side
        # routing and in the reference's family section
        skill_md = (ROOT / 'SKILL.md').read_text(encoding='utf-8')
        table_md = (ROOT / 'references' / 'expr-table.md').read_text(encoding='utf-8')
        for member in FAMILY:
            self.assertIn(member, skill_md, member)
            self.assertIn(member, table_md, member)
        # the rank entry carries its query set, the way join / agg entries do
        self.assertIn('q9', table_md)

    def test_the_docs_state_the_q10_filesystem_sink_honestly(self):
        # no blanket "blackhole" claim: q10 writes filesystem partitions per
        # its own DDL, the write accumulates across cells and runs, and the
        # side-effect wording in SKILL.md says so instead of "touches nothing
        # else on the machine"
        skill_md = (ROOT / 'SKILL.md').read_text(encoding='utf-8')
        table_md = (ROOT / 'references' / 'expr-table.md').read_text(encoding='utf-8')
        for doc in (skill_md, table_md):
            self.assertIn('q10', doc)
            self.assertIn('filesystem', doc)
        self.assertIn('写盘', skill_md)
        self.assertIn('不清盘', table_md)
        self.assertIn('NEXMARK_DIR', table_md)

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
        self.assertEqual(r['expr_analysis'], [])
        self.assertEqual(r['summary'], [])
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
        self.assertTrue((other / 'e2e' / 'perf' / 'expr' / 'q1.p1.out').exists())

    def test_parallelism_must_be_positive_integers(self):
        proc, payload = self.run_tool(['plan', '--parallelism', '0,x'] + self.common_args())
        self.assertEqual(proc.returncode, 2)
        self.assertIn('parallelism', proc.stderr)

    def test_timeout_zero_is_refused_not_silently_swapped(self):
        # --timeout 0 is a loud refusal, never a silent swap to the default
        # (a bare `or` once turned 0 into 3600 without a trace); a positive
        # value passes through untouched and no flag means the default
        for bad in ('0', '-5'):
            with self.subTest(timeout=bad):
                proc, _ = self.run_tool(['plan', '--parallelism', '1', '--timeout', bad]
                                        + self.common_args())
                self.assertEqual(proc.returncode, 2)
                self.assertIn('--timeout must be a positive', proc.stderr)
        self.assertFalse((self.machine['capture'] / 'started').exists())
        proc, payload = self.run_tool(['plan', '--parallelism', '1'] + self.common_args())
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(payload[KEY]['timeout'], 3600)
        proc, payload = self.run_tool(['plan', '--parallelism', '1', '--timeout', '90']
                                      + self.common_args())
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(payload[KEY]['timeout'], 90)

    def test_command_includes_skip_check_when_used(self):
        proc, payload = self.run_tool(['plan', '--parallelism', '1', '--skip-check']
                                      + self.common_args())
        self.assertEqual(proc.returncode, 0)
        self.assertIn('--skip-check', payload[KEY]['next_step'])

    # --- result.json is the real verdict, never a constant ----------------------
    @unittest.skipUnless(os.environ.get('EXPR_CONTRACT_INJECT_FAILURE') == '1',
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
        env = dict(os.environ, EXPR_CONTRACT_INJECT_FAILURE='1',
                   EXPR_CONTRACT_RESULTS=str(child_results))
        proc = subprocess.run([sys.executable, str(CASE_DIR / 'run.py'),
                               'ExprCase.test_injected_failure_flips_the_result_json'],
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
        'case': 'expr-contract',
        'skill': 'flink-velox-nexmark-expr',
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
