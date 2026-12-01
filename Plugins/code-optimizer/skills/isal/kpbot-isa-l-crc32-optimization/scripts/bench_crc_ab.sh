#!/usr/bin/env bash
# A/B benchmark for ISA-L CRC32 public APIs.
#
# Build a single crc_bench binary against the baseline headers/library, then run
# it against baseline and candidate libisal.so via LD_LIBRARY_PATH. This assumes
# the two builds keep the public CRC32 ABI unchanged (the normal case).
#
# Each arm is checked with ldd: it must load the libisal under the directory it
# was given, and the two arms must not load the same library. Only a run whose
# --baseline and --candidate name the same build tree counts as the documented
# self-check; two build trees whose .libs both link to one shared directory
# are refused like any other pair that loads one library.
#
# Exit codes: 0 ok; 2 usage error; 3 set-up or build failed (including a
# --duration <= 0); 4 a run failed (its stderr is kept as failed-*.err); 1 the
# summary rejected the log.
#
# Output: <out>/{env.txt,raw.log,summary.tsv,summary.txt,crc_bench}
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: bench_crc_ab.sh --baseline DIR --candidate DIR [options]

Required:
  --baseline DIR       ISA-L build/install tree for A (contains include/crc.h
                       or include/isa-l/crc.h, and .libs/ or lib/ libisal.so*)
  --candidate DIR      ISA-L build/install tree for B (same layout)

Options:
  --out DIR            output directory (default: ./crc-ab-<timestamp>)
  --reps N             ABBA repetitions (default 3)
  --duration SEC       timed seconds per (func,size) (default 2)
  --core N             pin to CPU N with taskset (recommended for stable runs)
  --modes LIST         warm,cold,both (default both)
  --sizes LIST         warm sizes (default 1K,4K,8K,64K,1M)
  --cold-sizes LIST    cold sizes (default 64K,1M)
  --cold-mib N         cold working set MiB (default 1024)
  --seed N             initial CRC seed (default 0)
  --func NAME          only crc32_gzip_refl | crc32_ieee | crc32_iscsi
  --cc PATH            C compiler (default $CC or gcc)
  --allow-unpaired     only warn when reps are not paired across versions
  -h, --help           show this help

Examples:
  ./bench_crc_ab.sh --baseline /path/isa-l-base --candidate /path/isa-l-opt \
    --core 90 --reps 3 --duration 2 --sizes 1K,4K,8K,64K,1M --modes both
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
REPS=3
DURATION=2
CORE=""
MODES="both"
SIZES="1K,4K,8K,64K,1M"
COLD_SIZES="64K,1M"
COLD_MIB=1024
SEED=0
FUNC=""
CC="${CC:-gcc}"
ALLOW_UNPAIRED=""

while [ "$#" -gt 0 ]; do
  case "$1" in
    --baseline) need_value "$@"; BASELINE="$2"; shift 2 ;;
    --candidate) need_value "$@"; CANDIDATE="$2"; shift 2 ;;
    --out) need_value "$@"; OUT="$2"; shift 2 ;;
    --reps) need_value "$@"; REPS="$2"; shift 2 ;;
    --duration) need_value "$@"; DURATION="$2"; shift 2 ;;
    --core) need_value "$@"; CORE="$2"; shift 2 ;;
    --modes) need_value "$@"; MODES="$2"; shift 2 ;;
    --sizes) need_value "$@"; SIZES="$2"; shift 2 ;;
    --cold-sizes) need_value "$@"; COLD_SIZES="$2"; shift 2 ;;
    --cold-mib) need_value "$@"; COLD_MIB="$2"; shift 2 ;;
    --seed) need_value "$@"; SEED="$2"; shift 2 ;;
    --func) need_value "$@"; FUNC="$2"; shift 2 ;;
    --cc) need_value "$@"; CC="$2"; shift 2 ;;
    --allow-unpaired) ALLOW_UNPAIRED="--allow-unpaired" ;;
    -h|--help) usage; exit 0 ;;
    *) echo "ERROR: unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

[ -n "$BASELINE" ] || { usage >&2; die "--baseline is required"; }
[ -n "$CANDIDATE" ] || { usage >&2; die "--candidate is required"; }
[ -d "$BASELINE" ] || die "baseline directory not found: $BASELINE"
[ -d "$CANDIDATE" ] || die "candidate directory not found: $CANDIDATE"
case "$REPS" in ''|*[!0-9]*) die "--reps must be a positive integer" ;; esac
case "$COLD_MIB" in ''|*[!0-9]*) die "--cold-mib must be a positive integer" ;; esac
[ "$REPS" -gt 0 ] || die "--reps must be > 0"
[ "$COLD_MIB" -gt 0 ] || die "--cold-mib must be > 0"
# crc_bench rejects a non-positive duration itself; say so before building.
printf '%s\n' "$DURATION" | awk '!/^[0-9]+([.][0-9]+)?$/ || $0 + 0 <= 0 { bad = 1 } END { exit bad }' \
  || die "--duration must be a number of seconds > 0"

find_include() {
  local d="$1"
  local c
  for c in "$d/include" "$d/include/isa-l" "$d"; do
    [ -f "$c/crc.h" ] && { printf '%s\n' "$c"; return 0; }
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

libisal_loaded() {
  # Print the canonical path of the libisal that $1 loads with LD_LIBRARY_PATH=$2,
  # or nothing when ldd cannot tell.
  local p
  p="$(LD_LIBRARY_PATH="$2${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" ldd "$1" 2>/dev/null | awk '/libisal/{print $3; exit}')"
  if [ -n "$p" ] && [ "$p" != "not found" ] && [ -e "$p" ]; then
    readlink -f "$p"
  fi
  return 0
}

check_arm() {
  # check_arm NAME LIBDIR LOADED: the arm must load the library that LIBDIR
  # provides. A DT_RPATH entry can override LD_LIBRARY_PATH and send an arm to
  # some other build; that would make the A/B test the wrong code.
  if [ -z "$3" ]; then
    die "cannot tell which libisal the $1 arm loads (ldd printed no libisal line for crc_bench)"
  fi
  case "$3" in
    "$(readlink -f "$2")"/*) ;;
    *) die "$1 arm would load $3, which is not under $2 (DT_RPATH/RUNPATH or a stale link?)" ;;
  esac
}

BASE_INC="$(find_include "$BASELINE")" || die "cannot find crc.h under $BASELINE"
BASE_LIB="$(find_lib "$BASELINE")" || die "cannot find libisal.so* under $BASELINE"
CAND_LIB="$(find_lib "$CANDIDATE")" || die "cannot find libisal.so* under $CANDIDATE"

command -v "$CC" >/dev/null 2>&1 || die "compiler not found: $CC"
if [ -n "$CORE" ]; then
  command -v taskset >/dev/null 2>&1 || die "taskset not found; omit --core or install util-linux"
fi

if [ -z "$OUT" ]; then
  OUT="$(pwd)/crc-ab-$(date +%Y%m%d_%H%M%S)"
fi
mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd)"
TMP="$OUT/.tmp.$$"
mkdir -p "$TMP"
trap 'rm -rf "$TMP"' EXIT

echo "building crc_bench against $BASE_INC / $BASE_LIB"
"$CC" -O2 -std=c11 -I"$BASE_INC" "$SCRIPT_DIR/crc_bench.c" \
  -L"$BASE_LIB" -lisal -lrt -o "$OUT/crc_bench" || die "build failed"

# Which libisal does each arm really load? Both arms share this one binary and
# differ only by LD_LIBRARY_PATH, so a DT_RPATH entry would silently make the
# A/B compare one library with itself and every ratio would be ~1.0.
BASE_LOADED="$(libisal_loaded "$OUT/crc_bench" "$BASE_LIB")"
CAND_LOADED="$(libisal_loaded "$OUT/crc_bench" "$CAND_LIB")"
check_arm "baseline" "$BASE_LIB" "$BASE_LOADED"
check_arm "candidate" "$CAND_LIB" "$CAND_LOADED"
# The self-check exception is decided by the build roots the user passed, not
# by the library directories: two build trees whose .libs both link to one
# shared directory must not pass as a self-check.
if [ "$(readlink -f "$BASELINE")" != "$(readlink -f "$CANDIDATE")" ] && [ "$BASE_LOADED" = "$CAND_LOADED" ]; then
  die "both arms load the same libisal ($BASE_LOADED); the A/B would compare the library with itself (DT_RPATH, or a lib tree shared by both builds?)"
fi

RUNNER=()
[ -n "$CORE" ] && RUNNER=(taskset -c "$CORE")
EXTRA=()
[ -n "$FUNC" ] && EXTRA=(--func "$FUNC")

{
  echo "# crc A/B: $OUT"
  echo "# date: $(date -Is)"
  echo "# baseline: $BASELINE"
  echo "# candidate: $CANDIDATE"
  echo "# baseline include: $BASE_INC"
  echo "# baseline lib: $BASE_LIB"
  echo "# candidate lib: $CAND_LIB"
  echo "# core: ${CORE:-unbound}"
  echo "# reps: $REPS duration: ${DURATION}s modes: $MODES sizes: $SIZES cold_sizes: $COLD_SIZES cold_mib: $COLD_MIB seed: $SEED func: ${FUNC:-all}"
  echo "# compiler: $("$CC" --version 2>/dev/null | head -1)"
  echo "# cpu: $(lscpu 2>/dev/null | awk -F: '/Model name/{print $2; exit}' | sed 's/^ *//')"
  echo "# baseline libisal -> $BASE_LOADED"
  echo "# candidate libisal -> $CAND_LOADED"
  echo "# rpath/runpath: $(readelf -d "$OUT/crc_bench" 2>/dev/null | grep -E 'RPATH|RUNPATH' || echo none)"
} | tee "$OUT/env.txt"

: > "$OUT/raw.log"
for r in $(seq 1 "$REPS"); do
  if [ $((r % 2)) -eq 1 ]; then
    ORDER=("baseline" "candidate")
  else
    ORDER=("candidate" "baseline")
  fi
  for ver in "${ORDER[@]}"; do
    if [ "$ver" = "baseline" ]; then lib="$BASE_LIB"; else lib="$CAND_LIB"; fi
    csv="$TMP/$ver.$r.csv"
    set +e
    LD_LIBRARY_PATH="$lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" "${RUNNER[@]}" \
      "$OUT/crc_bench" --duration "$DURATION" --modes "$MODES" --sizes "$SIZES" \
      --cold-sizes "$COLD_SIZES" --cold-mib "$COLD_MIB" --seed "$SEED" "${EXTRA[@]}" \
      > "$csv" 2> "$TMP/$ver.$r.err"
    rc=$?
    set -e
    if [ "$rc" -ne 0 ]; then
      # $TMP is deleted by the EXIT trap, so keep the stderr under $OUT
      cp "$TMP/$ver.$r.err" "$OUT/failed-$ver.rep$r.err"
      echo "ERROR: $ver rep $r failed (exit $rc); see $OUT/failed-$ver.rep$r.err" >&2
      echo "       rows collected so far: $OUT/raw.log" >&2
      cat "$TMP/$ver.$r.err" >&2
      exit 4
    fi
    awk -F, -v v="$ver" -v r="$r" 'NR > 1 && NF == 4 { print v "\t" r "\t" $1 "\t" $2 "\t" $3 "\t" $4 }' \
      "$csv" >> "$OUT/raw.log"
  done
done

[ -s "$OUT/raw.log" ] || die "no benchmark rows produced"
# The summarizer exits non-zero on unpaired reps; keep its verdict instead of
# letting `set -o pipefail` abort the script before the message is printed.
set +e
python3 "$SCRIPT_DIR/summarize_crc.py" "$OUT/raw.log" --baseline baseline --out "$OUT/summary.tsv" \
  $ALLOW_UNPAIRED | tee "$OUT/summary.txt"
SUM_RC=${PIPESTATUS[0]}
set -e
if [ "$SUM_RC" -ne 0 ]; then
  echo "ERROR: summary reported a problem (exit $SUM_RC); see the messages above and $OUT/raw.log" >&2
  exit "$SUM_RC"
fi
echo "== done: $OUT =="
