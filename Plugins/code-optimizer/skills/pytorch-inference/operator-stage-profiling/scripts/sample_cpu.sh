#!/usr/bin/env bash
set -euo pipefail

usage() {
    echo 'Usage: bash sample_cpu.sh PID NEW_OUTPUT_DIR [SECONDS=10] [EVENT=cycles:u] [FREQUENCY=99]'
}
if [[ ${1:-} == -h || ${1:-} == --help ]]; then usage; exit 0; fi
if (( $# < 2 || $# > 5 )); then usage >&2; exit 2; fi
pid=$1
out=$2
duration=${3:-10}
event=${4:-cycles:u}
frequency=${5:-99}
if ! [[ $pid =~ ^[1-9][0-9]*$ && $duration =~ ^[1-9][0-9]*$ && $frequency =~ ^[1-9][0-9]*$ && $event =~ ^[A-Za-z0-9_.:/-]+$ && $event != -* ]]; then
    usage >&2; exit 2
fi
if ! command -v perf >/dev/null 2>&1; then
    echo "perf not found in PATH" >&2
    exit 1
fi
mkdir -- "$out"
perf record -e "$event" -F "$frequency" -o "$out/perf.data" -p "$pid" -- sleep "$duration" || {
    rc=$?
    if [[ ! -s "$out/perf.data" ]]; then
        rm -f -- "$out/perf.data"
        rmdir -- "$out" 2>/dev/null || true
    fi
    exit "$rc"
}
perf report --stdio -i "$out/perf.data" > "$out/hotspots.txt"
