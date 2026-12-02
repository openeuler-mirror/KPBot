#!/usr/bin/env bash
# Multi-stream aggregate benchmark for ISA-L igzip inflate.
#
# Runs N independent igzip_perf processes, each pinned to a distinct physical
# core, and reports aggregate MB/s, per-stream throughput, scaling efficiency
# against 1 stream and the candidate/baseline ratio. Each process compresses
# its input internally with -l/-f/-z, then inflates it. Use --cores to list
# physical cores (avoid SMT siblings); use --streams to list concurrency levels.
#
# Output: <out>/{env.txt,raw.log,summary.tsv,summary.txt}. env.txt records the
# current frequency of every core used when cpufreq is available.
#
# --igzip-args must select exactly one inflate mode (-t/-s/-u) and at most one
# compression level: one inflate rate line per run and stream is expected.
# -c, -i and -o are refused (-c prints cycles/byte instead of MB/s; the script
# sets -i itself and -o to keep each worker's compressed stream).
#
# Every worker is waited for individually and its exit status recorded; a
# worker that printed a rate and then crashed makes the round unusable.
#
# Each worker times its own window. A worker exits right after its timed
# section, and its own subshell stamps the time when it exits; that stamp is
# taken as the end of its window, which is taken to last the reported number
# of seconds. The workers are concurrent only where all of these windows
# intersect: throughput is the sum of the rates inside that common window, and
# a round counts as an N-stream measurement only if the common window covers at
# least 80% of every worker's timed window (no intersection -> no aggregate).
# Simply adding the rates would count windows that never overlapped.
#
# Each arm is checked with ldd: it must load the libisal under the directory it
# was given, and the two arms must not load the same library. Only a run whose
# --baseline and --candidate name the same build tree counts as the documented
# self-check; two build trees whose .libs both link to one shared directory
# are refused like any other pair that loads one library.
#
# igzip_perf compresses the input itself, so the two arms could inflate
# different bytes. Every worker keeps the stream it compressed (-o); the hash
# goes into the raw.log, and if the arms produced different bytes for one
# input, or a stream could not be hashed, the round is not accepted and the
# script exits 4 instead of reporting a ratio.
#
# --cores must list distinct physical cores inside this process's affinity
# mask: a CPU listed twice, or two SMT siblings of one core, is refused.
#
# Exit codes: 0 ok; 2 usage error; 3 set-up failed (missing tools, --duration
# not a whole number of seconds > 0, a bad --cores list, -c/-i/-o or several
# modes in --igzip-args, an arm loading the wrong or the same libisal); 4 a run failed
# (a worker, its stream, or too little overlap between the timed windows), or the
# two arms inflated different bytes (raw.log is kept); 1 the summary rejected the
# log (unpaired reps, or a version without a valid sample).
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: bench_inflate_multistream.sh --baseline DIR --candidate DIR \
         --cores "0 2 4 6" [options] FILE...

Required:
  --baseline DIR       ISA-L build/install tree for A (igzip_perf + libisal.so)
  --candidate DIR      ISA-L build/install tree for B (same layout)
  --cores LIST         physical cores for streams, e.g. "86 88 90 92 94". Each
                       must exist, be listed once, lie inside this process's
                       affinity mask, and no two may be SMT siblings of one
                       physical core
  FILE...              input data files (igzip_perf compresses internally)

  igzip_perf must support -o <file> (upstream 2.32.1 does): every worker keeps
  the stream it compressed, so that both arms can be shown to inflate the
  same bytes.

Options:
  --streams LIST       concurrency levels (default "1 2 4 8")
  --out DIR            output directory (default: ./inflate-ms-<timestamp>)
  --reps N             ABBA repetitions (default 3)
  --duration SEC       igzip_perf inflate window, a whole number of seconds > 0
                       (default 2; igzip_perf parses -i with atoi, so 0.5 or
                       1.9 would not do what they say)
  --igzip-args STRING  igzip_perf args without -i (default "-l 1 -t -d 0")
  --file-list FILE     read input files from FILE (one per line; # comments)
  --label NAME         label written to env.txt
  --allow-unpaired     only warn when reps are not paired across versions
  -h, --help           show this help

Examples:
  ./bench_inflate_multistream.sh --baseline /path/base --candidate /path/opt \
    --cores "86 88 90 92 94" --streams "1 2 4 8" --reps 3 --duration 2 \
    /data/silesia/dickens /data/silesia/nci /data/snappy/html
EOF
}

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Shared helpers: die, need_value, find_igzip_perf, find_lib, libisal_loaded,
# check_arm, check_igzip_args, hash_stream, check_compressed_stream,
# cpu_in_list, check_cores.
. "$SCRIPT_DIR/bench_common.sh"
BASELINE=""
CANDIDATE=""
OUT=""
CORES_STR=""
STREAMS_STR="1 2 4 8"
REPS=3
DURATION=2
IGZIP_ARGS_STR="-l 1 -t -d 0"
FILE_LIST=""
LABEL=""
FILES=()
ALLOW_UNPAIRED=""

while [ "$#" -gt 0 ]; do
  case "$1" in
    --baseline) need_value "$@"; BASELINE="$2"; shift 2 ;;
    --candidate) need_value "$@"; CANDIDATE="$2"; shift 2 ;;
    --out) need_value "$@"; OUT="$2"; shift 2 ;;
    --cores) need_value "$@"; CORES_STR="$2"; shift 2 ;;
    --streams) need_value "$@"; STREAMS_STR="$2"; shift 2 ;;
    --reps) need_value "$@"; REPS="$2"; shift 2 ;;
    --duration) need_value "$@"; DURATION="$2"; shift 2 ;;
    --igzip-args) need_value "$@"; IGZIP_ARGS_STR="$2"; shift 2 ;;
    --file-list) need_value "$@"; FILE_LIST="$2"; shift 2 ;;
    --label) need_value "$@"; LABEL="$2"; shift 2 ;;
    --allow-unpaired) ALLOW_UNPAIRED="--allow-unpaired" ;;
    -h|--help) usage; exit 0 ;;
    --) shift; while [ "$#" -gt 0 ]; do FILES+=("$1"); shift; done ;;
    -*) echo "ERROR: unknown argument: $1" >&2; usage >&2; exit 2 ;;
    *) FILES+=("$1"); shift ;;
  esac
done

[ -n "$BASELINE" ] || { usage >&2; die "--baseline is required"; }
[ -n "$CANDIDATE" ] || { usage >&2; die "--candidate is required"; }
[ -n "$CORES_STR" ] || { usage >&2; die "--cores is required (physical cores, e.g. \"86 88 90 92\")"; }
[ -d "$BASELINE" ] || die "baseline directory not found: $BASELINE"
[ -d "$CANDIDATE" ] || die "candidate directory not found: $CANDIDATE"
case "$REPS" in ''|*[!0-9]*) die "--reps must be a positive integer" ;; esac
[ "$REPS" -gt 0 ] || die "--reps must be > 0"
# With -i 0 igzip_perf skips inflate altogether (the reference's own pitfall
# list names it), and -i is parsed with atoi, so only whole seconds are safe.
check_duration "$DURATION"

if [ -n "$FILE_LIST" ]; then
  [ -f "$FILE_LIST" ] || die "file list not found: $FILE_LIST"
  while IFS= read -r line; do
    line="${line%$'\r'}"
    case "$line" in ''|'#'*) continue ;; esac
    FILES+=("$line")
  done < "$FILE_LIST"
fi
[ "${#FILES[@]}" -gt 0 ] || { usage >&2; die "at least one input file is required"; }

CORES_STR="${CORES_STR//,/ }"
STREAMS_STR="${STREAMS_STR//,/ }"
read -r -a CORES <<< "$CORES_STR"
read -r -a STREAMS <<< "$STREAMS_STR"
command -v taskset >/dev/null 2>&1 || die "taskset not found (util-linux)"
# Distinct physical cores only: a CPU listed twice, or two SMT siblings of one
# core, would quietly turn "N streams" into fewer cores. Validate before the
# cores are counted against --streams.
check_cores "${CORES[@]}"
for n in "${STREAMS[@]}"; do
  case "$n" in ''|*[!0-9]*) die "--streams contains non-integer: $n" ;; esac
  [ "$n" -gt 0 ] || die "--streams must be > 0"
  [ "$n" -le "${#CORES[@]}" ] || die "streams=$n exceeds cores=${#CORES[@]}"
done

read -r -a IGZIP_ARGS <<< "$IGZIP_ARGS_STR"
check_igzip_args "${IGZIP_ARGS[@]}"

BASE_BIN="$(find_igzip_perf "$BASELINE")" || die "cannot find igzip_perf under $BASELINE"
CAND_BIN="$(find_igzip_perf "$CANDIDATE")" || die "cannot find igzip_perf under $CANDIDATE"
BASE_LIB="$(find_lib "$BASELINE")" || die "cannot find libisal.so* under $BASELINE"
CAND_LIB="$(find_lib "$CANDIDATE")" || die "cannot find libisal.so* under $CANDIDATE"

# Which libisal does each arm really load? A DT_RPATH entry, or a lib tree
# shared by both builds, would silently make the A/B compare one library with
# itself and every ratio would be ~1.0.
BASE_LOADED="$(libisal_loaded "$BASE_BIN" "$BASE_LIB")"
CAND_LOADED="$(libisal_loaded "$CAND_BIN" "$CAND_LIB")"
check_arm "baseline" "$BASE_LIB" "$BASE_LOADED"
check_arm "candidate" "$CAND_LIB" "$CAND_LOADED"
if ! is_self_check "$BASELINE" "$CANDIDATE" && [ "$BASE_LOADED" = "$CAND_LOADED" ]; then
  die "both arms load the same libisal ($BASE_LOADED); the A/B would compare the library with itself (DT_RPATH, or a lib tree shared by both builds?)"
fi

if [ -z "$OUT" ]; then
  OUT="$(pwd)/inflate-ms-$(date +%Y%m%d_%H%M%S)"
fi
mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd)"
TMP="$OUT/.tmp.$$"
mkdir -p "$TMP"
trap 'rm -rf "$TMP"' EXIT
[ -n "$LABEL" ] || LABEL="$(basename "$OUT")"

{
  echo "# inflate multistream: $LABEL"
  echo "# date: $(date -Is)"
  echo "# baseline: $BASELINE ($BASE_BIN)"
  echo "# candidate: $CANDIDATE ($CAND_BIN)"
  echo "# baseline lib: $BASE_LIB (loaded: $BASE_LOADED)"
  echo "# candidate lib: $CAND_LIB (loaded: $CAND_LOADED)"
  echo "# cores: $CORES_STR"
  echo "# streams: $STREAMS_STR"
  echo "# reps: $REPS duration: ${DURATION}s igzip_args: $IGZIP_ARGS_STR"
  echo "# cpu: $(lscpu 2>/dev/null | awk -F: '/Model name/{print $2; exit}' | sed 's/^ *//')"
  for c in "${CORES[@]}"; do
    echo "# cpu$c siblings: $(cat "/sys/devices/system/cpu/cpu${c}/topology/thread_siblings_list" 2>/dev/null || echo NA) cur_freq_khz: $(cat "/sys/devices/system/cpu/cpu${c}/cpufreq/scaling_cur_freq" 2>/dev/null || echo NA) max_freq_khz: $(cat "/sys/devices/system/cpu/cpu${c}/cpufreq/cpuinfo_max_freq" 2>/dev/null || echo NA)"
  done
  for f in "${FILES[@]}"; do
    [ -f "$f" ] || { echo "# MISSING: $f"; continue; }
    # The input's hash is evidence, not part of the comparison: if it cannot be
    # computed, record NA and say so instead of aborting the whole run.
    if hash="$(hash_stream "$f")" && [ -n "$hash" ]; then
      :
    else
      hash="NA"
      echo "WARN: cannot hash input file $f; its identity is not recorded in env.txt" >&2
    fi
    echo "# file: $f size=$(stat -c %s "$f" 2>/dev/null || echo NA) sha256=$hash"
  done
} | tee "$OUT/env.txt"

for f in "${FILES[@]}"; do
  [ -f "$f" ] || die "input file not found: $f"
done

: > "$OUT/raw.log"
FAIL=0
for f in "${FILES[@]}"; do
  # Bring the input into the page cache once, so that the workers of a round
  # do not diverge on who pays for the disk read.
  cat "$f" > /dev/null 2>&1 || true
  for r in $(seq 1 "$REPS"); do
    if [ $((r % 2)) -eq 1 ]; then
      VLIST=("baseline" "candidate"); SLIST=("${STREAMS[@]}")
    else
      VLIST=("candidate" "baseline")
      SLIST=()
      for ((i=${#STREAMS[@]}-1; i>=0; i--)); do SLIST+=("${STREAMS[$i]}"); done
    fi
    for n in "${SLIST[@]}"; do
      for ver in "${VLIST[@]}"; do
        if [ "$ver" = "baseline" ]; then bin="$BASE_BIN"; lib="$BASE_LIB"; else bin="$CAND_BIN"; lib="$CAND_LIB"; fi
        tmpd="$(mktemp -d "$TMP/$ver.${n}.XXXXXX")"
        pids=()
        i=0
        for core in "${CORES[@]}"; do
          [ "$i" -ge "$n" ] && break
          # -o keeps the bytes this worker compressed, so that both arms can be
          # shown to have inflated the same stream.
          #
          # The end of a worker's timed window is stamped inside the worker's
          # own subshell, right after igzip_perf exits (it leaves right after
          # its timed section). It must not be stamped after wait(): wait is
          # serial, so a worker that finished before an earlier-started one
          # would get that other worker's exit time, and windows that do not
          # overlap would look as if they did.
          (
            rc=0
            LD_LIBRARY_PATH="$lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" taskset -c "$core" \
              "$bin" "${IGZIP_ARGS[@]}" -i "$DURATION" -o "$tmpd/$i.bin" "$f" > "$tmpd/$i.out" 2>&1 || rc=$?
            date +%s.%N > "$tmpd/$i.end"
            exit "$rc"
          ) &
          pids+=("$!")
          i=$((i + 1))
        done
        # A `wait` with no argument does not report the children's statuses.
        # Wait for every worker only to collect its exit status: one that
        # printed a rate and then crashed must not count as a success.
        failed_workers=0
        for pid in "${pids[@]}"; do
          if wait "$pid"; then
            :
          else
            failed_workers=$((failed_workers + 1))
          fi
        done
        # All workers of a round compress the same file with the same build, so
        # their streams must be identical. A missing stream, or one that cannot
        # be hashed, leaves the round without proof and makes it fail.
        nostream=0
        nohash=0
        mixed=0
        chash="NA"
        for k in $(seq 0 $((n - 1))); do
          if [ -s "$tmpd/$k.bin" ]; then
            if h="$(hash_stream "$tmpd/$k.bin")" && [ -n "$h" ]; then
              :
            else
              h="NA"
              nohash=$((nohash + 1))
            fi
          else
            h="NA"
            nostream=$((nostream + 1))
          fi
          if [ "$h" = "NA" ]; then
            continue
          fi
          if [ "$chash" = "NA" ]; then
            chash="$h"
          elif [ "$h" != "$chash" ]; then
            mixed=$((mixed + 1))
          fi
        done
        # tr -d '\r': a python that writes CRLF to a pipe would leave a CR at the
        # end of the last field and make every round look failed.
        read -r agg mn mx er win ovl < <(python3 - "$tmpd" "$n" \
          "$((failed_workers + nostream + nohash + mixed))" <<'PY' | tr -d '\r'
import os
import re
import sys

directory, n = sys.argv[1], int(sys.argv[2])
errors = int(sys.argv[3])  # workers that failed, wrote no stream, wrote a different one, or could not be hashed
# One inflate rate line per worker, printed by igzip_perf's perf_print():
#   "... inflate-> runtime = N usecs, bandwidth W MB in T sec = R MB/s"
RATE_RE = re.compile(r"inflate->.*?bandwidth \d+ MB in ([0-9.]+) sec = ([0-9.]+) MB/s")
rates = []   # each worker's own MB/s
starts = []  # start of a worker's timed window, taken as its end minus T
ends = []    # end of a worker's timed window, stamped by the worker's own subshell when it exited
for k in range(n):
    try:
        with open(os.path.join(directory, "%d.out" % k), errors="replace") as fh:
            text = fh.read()
    except OSError:
        text = ""
    if re.search(r"Error", text):
        errors += 1
    matches = RATE_RE.findall(text)
    if len(matches) != 1:
        errors += 1
    if not matches:
        continue
    secs, rate = float(matches[-1][0]), float(matches[-1][1])
    rates.append(rate)
    try:
        with open(os.path.join(directory, "%d.end" % k)) as fh:
            end = float(fh.read().strip())
    except (OSError, ValueError):
        errors += 1
        continue
    ends.append(end)
    starts.append(end - secs)
if len(rates) != n:
    errors += 1
agg = win = ovl = "NA"
if rates:
    mn, mx = "%.2f" % min(rates), "%.2f" % max(rates)
    longest = max(e - s for s, e in zip(starts, ends)) if ends else 0.0
    # The workers are concurrent only where all of their timed windows
    # intersect: [max(starts), min(ends)]. Throughput is counted inside that
    # common window (every worker runs at its own rate there, so it is the sum
    # of the rates), and the round counts as an N-stream measurement only if
    # the common window covers most of every worker's timed window. A span
    # from the earliest start to the latest end would not do: it counts bytes
    # decompressed while other workers were not running, turning start skew
    # into a throughput difference, and it can look well overlapped even when
    # the windows do not intersect at all.
    common = min(ends) - max(starts) if len(ends) == len(rates) and ends else 0.0
    if common > 0:
        bytes_common = sum(rate * common * 1e6 for rate in rates)  # rate is MB/s
        agg = "%.2f" % (bytes_common / common / 1e6)
        win = "%.3f" % common
        # four decimals, so that the column does not round a failing 0.795
        # and a passing 0.804 to the same 0.80; the gate itself is decided
        # on the unrounded value
        ovl = "%.4f" % (common / longest) if longest > 0 else "0.0000"
        if longest <= 0 or common / longest < 0.8:
            errors += 1  # the workers were not concurrent for most of their windows
    else:
        win, ovl = "0.000", "0.0000"
        errors += 1  # the timed windows do not intersect: no aggregate at all
else:
    mn = mx = "NA"
print("%s %s %s %d %s %s" % (agg, mn, mx, errors, win, ovl))
PY
)
        printf '%s\t%s\t%s\trep%s\t%s\t%s\t%s\terr%s\t%s\t%s\t%s\n' \
          "$f" "$ver" "$n" "$r" "$agg" "$mn" "$mx" "$er" "$chash" "$win" "$ovl" >> "$OUT/raw.log"
        if [ "$er" != "0" ]; then
          echo "WARN: $ver streams=$n rep=$r file=$f err=$er" >&2
          FAIL=1
        fi
        rm -rf "$tmpd"
      done
    done
  done
done

# The arms must have inflated the same bytes, otherwise the ratio mixes up
# compression-side differences with inflate.
check_compressed_stream "$OUT/raw.log" 1 9 8

# The summarizer exits non-zero on unpaired reps; keep its verdict instead of
# letting `set -e` abort the script before the final message.
set +e
python3 - "$OUT/raw.log" "$OUT/summary.tsv" $ALLOW_UNPAIRED <<'PY'
import math
import statistics
import sys
from collections import defaultdict

raw, out = sys.argv[1], sys.argv[2]
allow_unpaired = len(sys.argv) > 3 and sys.argv[3] == "--allow-unpaired"
runs = defaultdict(dict)  # (file, streams, rep) -> {version: aggregate MBps}
seen = set()  # every version named by a data row, valid or not
bad_rows = 0  # rows whose run reported an error; never a sample
for line in open(raw, errors="replace"):
    if line.startswith("#"):
        continue
    parts = line.rstrip("\n").split("\t")
    if len(parts) < 5:
        continue
    f, version, streams, rep, agg = parts[:5]
    err = parts[7] if len(parts) > 7 else "0"
    err = err[3:] if err.startswith("err") else err
    if agg != "NA" and err in ("0", ""):
        try:
            float(agg)
        except ValueError:
            continue  # header or unparsable line: not a data row
    seen.add(version)
    if err not in ("0", ""):
        # some stream failed, so the aggregate understates the run: not a sample
        bad_rows += 1
        continue
    if agg == "NA":
        continue
    try:
        value = float(agg)
    except ValueError:
        continue
    rep = rep[3:] if rep.startswith("rep") else rep
    runs[(f, streams, rep)][version] = value

versions = sorted({v for values in runs.values() for v in values})
if "baseline" not in versions:
    print("ERROR: baseline not found", file=sys.stderr)
    sys.exit(1)
no_sample = sorted(seen - set(versions))
if no_sample:
    print("ERROR: version(s) %s appear in the log but have no valid sample" % no_sample,
          file=sys.stderr)
    sys.exit(1)
others = [v for v in versions if v != "baseline"]
files = sorted({k[0] for k in runs})
streams = sorted({int(k[1]) for k in runs})

def geomean(values):
    values = [v for v in values if v > 0 and math.isfinite(v)]
    if not values:
        return float("nan")
    return math.exp(sum(math.log(v) for v in values) / len(values))

def fmt_ratio(value):
    return "NA" if not math.isfinite(value) else f"{value:.3f}x"

def fmt_eff(per_stream_now, single):
    # scaling efficiency: per-stream throughput at N streams relative to 1 stream
    if single is None or single <= 0:
        return "NA"
    return f"{100.0 * per_stream_now / single:.1f}%"

per_stream = {}  # (file, version, streams) -> per-stream median MB/s
lines = []
header = ["file", "streams", "baseline_agg_MBps", "baseline_per_stream", "baseline_eff"]
for v in others:
    header += [f"{v}_agg_MBps", f"{v}_ratio", f"{v}_per_stream", f"{v}_eff"]
lines.append("\t".join(header))
all_ratios = defaultdict(list)
for f in files:
    for n in streams:
        keys = [k for k in runs if k[0] == f and int(k[1]) == n]
        base_values = [runs[k]["baseline"] for k in keys if "baseline" in runs[k]]
        if not base_values:
            continue
        base_med = statistics.median(base_values)
        per_stream[(f, "baseline", n)] = base_med / n
        row = [f, str(n), f"{base_med:.2f}", f"{base_med / n:.2f}",
               fmt_eff(base_med / n, per_stream.get((f, "baseline", 1)))]
        for v in others:
            values = [runs[k][v] for k in keys if v in runs[k]]
            if not values:
                row += ["NA", "NA", "NA", "NA"]
                continue
            median_value = statistics.median(values)
            ratios = []
            for k in keys:
                if v in runs[k] and "baseline" in runs[k] and runs[k]["baseline"] > 0:
                    ratios.append(runs[k][v] / runs[k]["baseline"])
            ratio = statistics.median(ratios) if ratios else float("nan")
            per_stream[(f, v, n)] = median_value / n
            row += [f"{median_value:.2f}", fmt_ratio(ratio), f"{median_value / n:.2f}",
                    fmt_eff(median_value / n, per_stream.get((f, v, 1)))]
            if math.isfinite(ratio):
                all_ratios[v].append(ratio)
        lines.append("\t".join(row))
line = ["GEOMEAN", "ALL", "-", "-", "-"]
for v in others:
    line += ["-", fmt_ratio(geomean(all_ratios[v])), "-", "-"]
lines.append("\t".join(line))
text = "\n".join(lines) + "\n"
open(out, "w").write(text)
sys.stdout.write(text)
if bad_rows:
    print("WARNING: %d row(s) with err != 0 are excluded from the statistics" % bad_rows,
          file=sys.stderr)

# Pairing: every version must have the same reps for a (file, streams) cell.
reps = defaultdict(lambda: defaultdict(set))
for (pf, pn, prep), pvals in runs.items():
    for pv in pvals:
        reps[(pf, pn)][pv].add(prep)
unpaired = {}
for cell, by_version in reps.items():
    paired = set.intersection(*(by_version.get(pv, set()) for pv in versions))
    extra = {}
    for pv in versions:
        if pv not in by_version:
            extra[pv] = "absent"
        elif by_version[pv] - paired:
            extra[pv] = len(by_version[pv] - paired)
    if extra:
        unpaired[cell] = extra
if unpaired:
    for (pf, pn), extra in sorted(unpaired.items())[:20]:
        detail = ", ".join("%s: %s" % (pv, "absent" if isinstance(cnt, str) else "+%d rep(s)" % cnt)
                           for pv, cnt in extra.items())
        print("WARNING: %s/streams=%s: not paired across versions (%s)" % (pf, pn, detail),
              file=sys.stderr)
    if not allow_unpaired:
        print("ERROR: %d cell(s) are not paired across versions; ABBA needs the same reps "
              "for every version (pass --allow-unpaired to report only)" % len(unpaired),
              file=sys.stderr)
        sys.exit(1)
PY
SUM_RC=$?
set -e
if [ -s "$OUT/summary.tsv" ]; then
  cat "$OUT/summary.tsv" > "$OUT/summary.txt"
fi
echo "== done: $OUT =="
if [ "$FAIL" -ne 0 ]; then
  echo "ERROR: one or more multistream runs failed; inspect $OUT/raw.log" >&2
  exit 4
fi
if [ "$SUM_RC" -ne 0 ]; then
  echo "ERROR: summary reported a problem (exit $SUM_RC); see the messages above and $OUT/raw.log" >&2
  exit "$SUM_RC"
fi
