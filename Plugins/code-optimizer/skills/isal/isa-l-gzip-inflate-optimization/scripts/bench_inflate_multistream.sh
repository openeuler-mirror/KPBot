#!/usr/bin/env bash
# Multi-stream aggregate benchmark for ISA-L igzip inflate.
#
# Runs N independent igzip_perf processes, each pinned to a distinct physical
# core, and reports aggregate MB/s plus per-stream min/max. Each process
# compresses its input internally with -l/-f/-z, then inflates it. Use --cores to list
# physical cores (avoid SMT siblings); use --streams to list concurrency levels.
#
# Output: <out>/{env.txt,raw.log,summary.tsv,summary.txt}
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: bench_inflate_multistream.sh --baseline DIR --candidate DIR \
         --cores "0 2 4 6" [options] FILE...

Required:
  --baseline DIR       ISA-L build/install tree for A (igzip_perf + libisal.so)
  --candidate DIR      ISA-L build/install tree for B (same layout)
  --cores LIST         physical cores for streams, e.g. "86 88 90 92 94"
  FILE...              input data files (igzip_perf compresses internally)

Options:
  --streams LIST       concurrency levels (default "1 2 4 8")
  --out DIR            output directory (default: ./inflate-ms-<timestamp>)
  --reps N             ABBA repetitions (default 3)
  --duration SEC       igzip_perf inflate window (default 2)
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

die() {
  echo "ERROR: $*" >&2
  exit 3
}

need_value() {
  if [ "$#" -lt 2 ]; then
    echo "ERROR: option $1 requires a value" >&2
    usage >&2
    exit 2
  fi
}

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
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
[ "${#CORES[@]}" -gt 0 ] || die "--cores is empty"
for n in "${STREAMS[@]}"; do
  case "$n" in ''|*[!0-9]*) die "--streams contains non-integer: $n" ;; esac
  [ "$n" -gt 0 ] || die "--streams must be > 0"
  [ "$n" -le "${#CORES[@]}" ] || die "streams=$n exceeds cores=${#CORES[@]}"
done

for c in "${CORES[@]}"; do
  case "$c" in ''|*[!0-9]*) die "--cores contains non-integer: $c" ;; esac
  [ -d "/sys/devices/system/cpu/cpu$c" ] || die "CPU $c not present"
done
command -v taskset >/dev/null 2>&1 || die "taskset not found (util-linux)"

read -r -a IGZIP_ARGS <<< "$IGZIP_ARGS_STR"
for arg in "${IGZIP_ARGS[@]}"; do
  if [ "$arg" = "-i" ]; then
    die "--igzip-args must not contain -i; the script sets -i <duration>"
  fi
done

find_igzip_perf() {
  local d="$1"
  local b
  for b in "$d/igzip/.libs/igzip_perf" "$d/igzip/igzip_perf" "$d/bin/igzip_perf" "$d/igzip_perf"; do
    [ -x "$b" ] && { printf '%s\n' "$b"; return 0; }
  done
  return 1
}

find_lib() {
  local d="$1"
  local c
  for c in "$d/.libs" "$d/lib" "$d/lib64" "$d"; do
    compgen -G "$c/libisal.so*" >/dev/null 2>&1 && { printf '%s\n' "$c"; return 0; }
  done
  return 1
}

BASE_BIN="$(find_igzip_perf "$BASELINE")" || die "cannot find igzip_perf under $BASELINE"
CAND_BIN="$(find_igzip_perf "$CANDIDATE")" || die "cannot find igzip_perf under $CANDIDATE"
BASE_LIB="$(find_lib "$BASELINE")" || die "cannot find libisal.so* under $BASELINE"
CAND_LIB="$(find_lib "$CANDIDATE")" || die "cannot find libisal.so* under $CANDIDATE"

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
  echo "# baseline lib: $BASE_LIB"
  echo "# candidate lib: $CAND_LIB"
  echo "# cores: $CORES_STR"
  echo "# streams: $STREAMS_STR"
  echo "# reps: $REPS duration: ${DURATION}s igzip_args: $IGZIP_ARGS_STR"
  echo "# cpu: $(lscpu 2>/dev/null | awk -F: '/Model name/{print $2; exit}' | sed 's/^ *//')"
  for c in "${CORES[@]}"; do
    echo "# cpu$c siblings: $(cat "/sys/devices/system/cpu/cpu${c}/topology/thread_siblings_list" 2>/dev/null || echo NA)"
  done
  for f in "${FILES[@]}"; do
    [ -f "$f" ] || { echo "# MISSING: $f"; continue; }
    if command -v sha256sum >/dev/null 2>&1; then
      hash="$(sha256sum "$f" | awk '{print $1}')"
    else
      hash="$(cksum "$f" | awk '{print $1"-"$2}')"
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
        i=0
        for core in "${CORES[@]}"; do
          [ "$i" -ge "$n" ] && break
          ( LD_LIBRARY_PATH="$lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" taskset -c "$core" \
              "$bin" "${IGZIP_ARGS[@]}" -i "$DURATION" "$f" > "$tmpd/$i.out" 2>&1 ) &
          i=$((i + 1))
        done
        wait || true
        read -r agg mn mx er < <(python3 - "$tmpd" "$n" <<'PY'
import glob
import re
import sys

directory, n = sys.argv[1], int(sys.argv[2])
rates = []
errors = 0
for name in sorted(glob.glob(directory + "/*.out")):
    text = open(name, errors="replace").read()
    if re.search(r"Error", text):
        errors += 1
    matches = re.findall(r"= *([0-9.]+) MB/s", text)
    if matches:
        rates.append(float(matches[-1]))
if len(rates) != n:
    errors += 1
if not rates:
    print("NA NA NA %d" % errors)
else:
    print("%.2f %.2f %.2f %d" % (sum(rates), min(rates), max(rates), errors))
PY
)
        printf '%s\t%s\t%s\trep%s\t%s\t%s\t%s\terr%s\n' \
          "$f" "$ver" "$n" "$r" "$agg" "$mn" "$mx" "$er" >> "$OUT/raw.log"
        if [ "$er" != "0" ]; then
          echo "WARN: $ver streams=$n rep=$r file=$f err=$er" >&2
          FAIL=1
        fi
        rm -rf "$tmpd"
      done
    done
  done
done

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

lines = []
header = ["file", "streams", "baseline_agg_MBps", "baseline_per_stream"]
for v in others:
    header += [f"{v}_agg_MBps", f"{v}_ratio", f"{v}_per_stream"]
lines.append("\t".join(header))
all_ratios = defaultdict(list)
for f in files:
    for n in streams:
        keys = [k for k in runs if k[0] == f and int(k[1]) == n]
        base_values = [runs[k]["baseline"] for k in keys if "baseline" in runs[k]]
        if not base_values:
            continue
        base_med = statistics.median(base_values)
        row = [f, str(n), f"{base_med:.2f}", f"{base_med / n:.2f}"]
        for v in others:
            values = [runs[k][v] for k in keys if v in runs[k]]
            if not values:
                row += ["NA", "NA", "NA"]
                continue
            median_value = statistics.median(values)
            ratios = []
            for k in keys:
                if v in runs[k] and "baseline" in runs[k] and runs[k]["baseline"] > 0:
                    ratios.append(runs[k][v] / runs[k]["baseline"])
            ratio = statistics.median(ratios) if ratios else float("nan")
            row += [f"{median_value:.2f}", fmt_ratio(ratio), f"{median_value / n:.2f}"]
            if math.isfinite(ratio):
                all_ratios[v].append(ratio)
        lines.append("\t".join(row))
line = ["GEOMEAN", "ALL", "-", "-"]
for v in others:
    line += ["-", fmt_ratio(geomean(all_ratios[v])), "-"]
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
