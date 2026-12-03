#!/usr/bin/env bash
# A/B benchmark for ISA-L igzip inflate on one or more input data files.
# igzip_perf compresses each input internally with -l/-f/-z, then inflates it.
#
# The baseline and candidate builds must each provide igzip_perf and libisal.so.
# The script alternates versions per repetition (ABBA), records raw samples, and
# calls summarize_inflate.py for medians, paired ratios and geometric means.
#
# Output: <out>/{env.txt,raw.log,summary.tsv,summary.txt}
#
# A run counts as failed when igzip_perf exits non-zero, prints no rate line, or
# prints "Error" anywhere: igzip_perf reports inflate errors on stdout and still
# exits 0. Failed runs are recorded with rate NA and make the script exit 4.
#
# --igzip-args must select exactly one inflate mode (-t/-s/-u) and at most one
# compression level: igzip_perf prints one rate line per combination and only
# one rate is recorded per run.
#
# Each arm is checked with ldd: it must load the libisal under the directory it
# was given, and the two arms must not load the same library. Only a run whose
# --baseline and --candidate name the same build tree counts as the documented
# self-check; two build trees whose .libs both link to one shared directory
# are refused like any other pair that loads one library.
#
# igzip_perf compresses the input itself, so the two arms could inflate
# different bytes. Every run keeps the stream it compressed (-o) and its hash
# goes into the last raw.log column; if the arms produced different bytes for
# one input, or a stream could not be hashed, the run is not accepted and the
# script exits 4 instead of reporting a ratio.
#
# Exit codes: 0 ok; 2 usage error; 3 set-up failed (missing tools, --duration
# not a whole number of seconds > 0, -c/-i/-o or several modes in
# --igzip-args, an arm loading the wrong or the same libisal); 4 a run failed
# or the two arms inflated different bytes (raw.log is kept); 1 the summary
# rejected the log (unpaired reps, or a version without a valid sample).
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: bench_inflate_ab.sh --baseline DIR --candidate DIR [options] FILE...

Required:
  --baseline DIR       ISA-L build/install tree for A (igzip_perf + libisal.so)
  --candidate DIR      ISA-L build/install tree for B (same layout)
  FILE...              one or more input data files; igzip_perf compresses
                       them internally with -l/-f/-z, then inflates. Each
                       file's parent directory name is the corpus label

  igzip_perf must support -o <file> (upstream 2.32.1 does): every run keeps
  the stream it compressed, so that both arms can be shown to inflate the
  same bytes.

Options:
  --out DIR            output directory (default: ./inflate-ab-<timestamp>)
  --reps N             ABBA repetitions (default 3)
  --duration SEC       igzip_perf inflate window, a whole number of seconds > 0
                       (default 2; igzip_perf parses -i with atoi, so 0.5 or
                       1.9 would not do what they say)
  --core N             pin to CPU N with taskset (recommended)
  --igzip-args STRING  igzip_perf args without -i (default "-l 1 -t -d 0")
                       -l/-f: ISA-L levels (usually 0..3); -z: zlib levels
                       -t: ISA-L stateless inflate; -s: ISA-L stateful;
                       -u: zlib inflate (comparison only)
  --file-list FILE     read input files from FILE (one per line; # comments)
  --label NAME         label written to env.txt (default: timestamp)
  --allow-unpaired     only warn when reps are not paired across versions
  -h, --help           show this help

Examples:
  ./bench_inflate_ab.sh --baseline /path/base --candidate /path/opt \
    --core 90 --reps 3 --duration 2 --igzip-args "-l 1 -t -d 0" \
    /data/silesia/* /data/canterbury/*
EOF
}

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Shared helpers: die, need_value, find_igzip_perf, find_lib, libisal_loaded,
# check_arm, check_igzip_args.
. "$SCRIPT_DIR/bench_common.sh"
BASELINE=""
CANDIDATE=""
OUT=""
REPS=3
DURATION=2
CORE=""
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
    --reps) need_value "$@"; REPS="$2"; shift 2 ;;
    --duration) need_value "$@"; DURATION="$2"; shift 2 ;;
    --core) need_value "$@"; CORE="$2"; shift 2 ;;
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

BASE_BIN="$(find_igzip_perf "$BASELINE")" || die "cannot find igzip_perf under $BASELINE"
CAND_BIN="$(find_igzip_perf "$CANDIDATE")" || die "cannot find igzip_perf under $CANDIDATE"
BASE_LIB="$(find_lib "$BASELINE")" || die "cannot find libisal.so* under $BASELINE"
CAND_LIB="$(find_lib "$CANDIDATE")" || die "cannot find libisal.so* under $CANDIDATE"

read -r -a IGZIP_ARGS <<< "$IGZIP_ARGS_STR"
check_igzip_args "${IGZIP_ARGS[@]}"
if [ -n "$CORE" ]; then
  command -v taskset >/dev/null 2>&1 || die "taskset not found; omit --core or install util-linux"
fi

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
  OUT="$(pwd)/inflate-ab-$(date +%Y%m%d_%H%M%S)"
fi
mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd)"
TMP="$OUT/.tmp.$$"
mkdir -p "$TMP"
trap 'rm -rf "$TMP"' EXIT
[ -n "$LABEL" ] || LABEL="$(basename "$OUT")"

RUNNER=()
[ -n "$CORE" ] && RUNNER=(taskset -c "$CORE")

{
  echo "# inflate A/B: $LABEL"
  echo "# date: $(date -Is)"
  echo "# baseline: $BASELINE ($BASE_BIN)"
  echo "# candidate: $CANDIDATE ($CAND_BIN)"
  echo "# baseline lib: $BASE_LIB"
  echo "# candidate lib: $CAND_LIB"
  echo "# core: ${CORE:-unbound}"
  echo "# siblings: $( [ -n "$CORE" ] && cat "/sys/devices/system/cpu/cpu${CORE}/topology/thread_siblings_list" 2>/dev/null || echo NA )"
  echo "# reps: $REPS duration: ${DURATION}s igzip_args: $IGZIP_ARGS_STR"
  echo "# cpu: $(lscpu 2>/dev/null | awk -F: '/Model name/{print $2; exit}' | sed 's/^ *//')"
  echo "# baseline libisal -> $BASE_LOADED"
  echo "# candidate libisal -> $CAND_LOADED"
  echo "# baseline rpath/runpath: $(readelf -d "$BASE_BIN" 2>/dev/null | grep -E 'RPATH|RUNPATH' || echo none)"
  echo "# candidate rpath/runpath: $(readelf -d "$CAND_BIN" 2>/dev/null | grep -E 'RPATH|RUNPATH' || echo none)"
  for f in "${FILES[@]}"; do
    if [ ! -f "$f" ]; then
      echo "# MISSING: $f"
      continue
    fi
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
  dir="$(dirname "$f")"
  corpus="$(basename "$dir")"
  [ "$corpus" = "." ] && corpus="root"
  for r in $(seq 1 "$REPS"); do
    if [ $((r % 2)) -eq 1 ]; then
      ORDER=("baseline" "candidate")
    else
      ORDER=("candidate" "baseline")
    fi
    for ver in "${ORDER[@]}"; do
      if [ "$ver" = "baseline" ]; then bin="$BASE_BIN"; lib="$BASE_LIB"; else bin="$CAND_BIN"; lib="$CAND_LIB"; fi
      # -o keeps the bytes this arm compressed, so that both arms can be shown
      # to have inflated the same stream.
      cstream="$TMP/compressed.bin"
      rm -f "$cstream"
      set +e
      out="$(LD_LIBRARY_PATH="$lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" "${RUNNER[@]}" \
        "$bin" "${IGZIP_ARGS[@]}" -i "$DURATION" -o "$cstream" "$f" 2>&1)"
      rc=$?
      set -e
      # Exactly one inflate rate line is expected per run. Taking the last of
      # several would silently drop the other (level, mode) combinations.
      rates="$(printf '%s\n' "$out" | awk '/inflate->/ && /MB\/s/{for(i=1;i<=NF;i++) if($i=="MB/s") print $(i-1)}')"
      n_rates="$(printf '%s\n' "$rates" | grep -c '[^[:space:]]' || true)"
      rate="$(printf '%s\n' "$rates" | tail -1)"
      err="$(printf '%s\n' "$out" | grep -c "Error" || true)"
      if [ "$rc" -ne 0 ] || [ "$n_rates" -ne 1 ]; then
        if [ "$n_rates" -gt 1 ]; then
          echo "       $n_rates inflate rate lines in one run; exactly one mode and one level are expected" >&2
        fi
        err=$((err + 1))
        rate="NA"
        FAIL=1
      elif [ "$err" -ne 0 ]; then
        # igzip_perf prints "Error in ..." and still exits 0. A run that reported
        # an error is not a valid sample even if another strategy printed a rate.
        rate="NA"
        FAIL=1
      fi
      if [ "$rc" -eq 0 ] && [ ! -s "$cstream" ]; then
        echo "       igzip_perf wrote no compressed stream with -o; both arms cannot be shown to inflate the same bytes" >&2
        err=$((err + 1))
        rate="NA"
        FAIL=1
      fi
      # A stream that cannot be hashed is as bad as no stream: the arms would
      # be compared without proof that they inflated the same bytes.
      chash="NA"
      if [ -s "$cstream" ]; then
        if chash="$(hash_stream "$cstream")" && [ -n "$chash" ]; then
          :
        else
          echo "       cannot hash the compressed stream; both arms cannot be shown to inflate the same bytes" >&2
          chash="NA"
          err=$((err + 1))
          rate="NA"
          FAIL=1
        fi
      fi
      printf '%s\t%s\t%s\trep%s\t%s\terr%s\t%s\n' "$corpus" "$f" "$ver" "$r" "$rate" "$err" "$chash" \
        >> "$OUT/raw.log"
      if [ "$err" -ne 0 ]; then
        echo "WARN: $ver rep $r file $f: err=$err rc=$rc" >&2
        printf '%s\n' "$out" | tail -5 >&2
      fi
    done
  done
done

# The arms must have inflated the same bytes, otherwise the ratio mixes up
# compression-side differences with inflate.
check_compressed_stream "$OUT/raw.log" 2 7 6

# The summarizer exits non-zero on unpaired reps; keep its verdict instead of
# letting `set -o pipefail` abort the script before the final message.
set +e
python3 "$SCRIPT_DIR/summarize_inflate.py" "$OUT/raw.log" --baseline baseline --out "$OUT/summary.tsv" \
  $ALLOW_UNPAIRED | tee "$OUT/summary.txt"
SUM_RC=${PIPESTATUS[0]}
set -e
echo "== done: $OUT =="
if [ "$FAIL" -ne 0 ]; then
  echo "ERROR: one or more inflate runs failed; inspect $OUT/raw.log" >&2
  exit 4
fi
if [ "$SUM_RC" -ne 0 ]; then
  echo "ERROR: summary reported a problem (exit $SUM_RC); see the messages above and $OUT/raw.log" >&2
  exit "$SUM_RC"
fi
