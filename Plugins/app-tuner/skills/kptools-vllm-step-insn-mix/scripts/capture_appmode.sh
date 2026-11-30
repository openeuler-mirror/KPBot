#!/usr/bin/env bash
# capture_appmode.sh — APP-mode one-step instruction-mix capture (generic).
#
# Runs the app BARE (never under drrun!), waits for the engine core to write
# ROICLASS_END into the dump, archives it, prints the instruction mix and
# retries on failure.  All vllm / vllm_ascend paths are supplied by env or
# discovered at runtime — none are hardcoded here.
#
# ---- required env ----
#   APP_CMD          full launch command (quoted string), e.g.
#                    'python -m vllm.entrypoints.openai.api_server --model ...'
#   START_STOP_LIB   path to libstart_stop.so
#   CLASSIFY_LIB     path to libroi_classify.so
#   DR_ROOT          DynamoRIO build root (for build/lib64/release on LD path)
# ---- optional env ----
#   PY              interpreter for preflight/analyze (default: python3)
#   CANN_ENV        path to CANN set_env.sh (sourced if set)
#   DRIVER_LIBS     extra dir for LD_LIBRARY_PATH (driver lib64 etc.)
#   PYTHONPATH_EXTRA prefix for PYTHONPATH (e.g. your patched backup tree)
#   CAPTURE_AFTER   capture step #N  (default 99 -> capture step 100)
#   DUMP_FILE       default /tmp/roiclass_dump.txt
#   APP_LOG         default /tmp/dr_capture_app.log
#   LOG_FILE        script log, default /tmp/dr_capture.log
#   RES_DIR         results dir, default ./dr_capture_results
#   SCENARIO        label used in archived filenames (default: default)
#   BIND_CMD        optional bind prefix, e.g. 'numactl -C <cpus> -m <node>'
#   PRE_CMD         optional command run before each attempt
#   MAX_WAIT        seconds to wait for ROICLASS_END (default 2700)
#   ATTEMPTS        retry count (default 3)
#   BASELINE        optional baseline JSON for analyze_dump.py
#   BASELINE_GROUP  baseline group name (default self-case-stub)
#
# Stop:  kill -TERM <detached pid>（EXIT/INT/TERM trap 会清理自身 PID 树；勿 pkill -f）
set -u

SDIR="$(cd "$(dirname "$0")" && pwd)"
PY="${PY:-python3}"
CAPTURE_AFTER="${CAPTURE_AFTER:-99}"
RES_DIR="${RES_DIR:-./dr_capture_results}"
# 每次运行独立目录/标识：复用 APP_CMD 的多个实例互不清理、互不覆盖证据文件。
RUN_ID="${RUN_ID:-$$-$(date +%s)-${RANDOM}}"
RUN_DIR="${RUN_DIR:-$RES_DIR/run_$RUN_ID}"
mkdir -p "$RUN_DIR"
DUMP_FILE="${DUMP_FILE:-$RUN_DIR/roiclass_dump.txt}"
APP_LOG="${APP_LOG:-$RUN_DIR/dr_capture_app.log}"
LOG_FILE="${LOG_FILE:-$RUN_DIR/dr_capture.log}"
SCENARIO="${SCENARIO:-default}"
MAX_WAIT="${MAX_WAIT:-2700}"
ATTEMPTS="${ATTEMPTS:-3}"
export RUN_ID RUN_DIR RES_DIR DUMP_FILE APP_LOG LOG_FILE
export VLLM_DR_RUN_ID="$RUN_ID"

# ---- detach from terminal (idempotent) ----
if [ "${DR_CAPTURE_DETACHED:-0}" != "1" ] && command -v setsid >/dev/null 2>&1; then
  export DR_CAPTURE_DETACHED=1
  setsid nohup bash "$0" "$@" </dev/null >>"$LOG_FILE" 2>&1 &
  echo "detached (pid $!); tail $LOG_FILE"
  exit 0
fi
exec >>"$LOG_FILE" 2>&1

fail() { echo "[capture] ERROR: $*" >&2; exit 2; }
[ -n "${APP_CMD:-}" ]       || fail "APP_CMD is required"
[ -n "${START_STOP_LIB:-}" ] || fail "START_STOP_LIB is required"
[ -n "${CLASSIFY_LIB:-}" ]   || fail "CLASSIFY_LIB is required"
[ -e "$START_STOP_LIB" ]     || fail "START_STOP_LIB not found: $START_STOP_LIB"
[ -e "$CLASSIFY_LIB" ]       || fail "CLASSIFY_LIB not found: $CLASSIFY_LIB"

# ---- environment assembly (per-scenario via env) ----
[ -n "${CANN_ENV:-}" ] && { echo "[capture] source $CANN_ENV"; . "$CANN_ENV"; }

LDP=""
[ -n "${DR_ROOT:-}" ] && LDP="$DR_ROOT/build/lib64/release:$DR_ROOT/build/ext/lib64/release"
[ -n "${DRIVER_LIBS:-}" ] && LDP="${LDP:+$LDP:}$DRIVER_LIBS"
LDP="${LDP:+$LDP:}${LD_LIBRARY_PATH:-}"
export LD_LIBRARY_PATH="$LDP"
[ -n "${PYTHONPATH_EXTRA:-}" ] && export PYTHONPATH="$PYTHONPATH_EXTRA${PYTHONPATH:+:$PYTHONPATH}"

export VLLM_DR_MODE=app
export VLLM_DR_CAPTURE_AFTER="$CAPTURE_AFTER"
export START_STOP_LIB
export DYNAMORIO_OPTIONS="-code_api -client_lib ${CLASSIFY_LIB};0;${DUMP_FILE} -unsafe_ignore_takeover_timeout -takeover_timeout_ms 10000 -sleep_between_takeovers"

echo "[capture] scenario=$SCENARIO capture_after=$CAPTURE_AFTER dump=$DUMP_FILE"
echo "[capture] DR=${DR_ROOT:-<unset>} mode=app (BARE run, NO drrun)"

# ---- preflight: vllm must import from the intended tree; hook must load ----
"$PY" - <<'EOF' || fail "preflight failed (vllm/dr_capture_hook not importable)"
import os
import vllm
print("PREFLIGHT vllm:", vllm.__file__)
import dr_capture_hook
print("PREFLIGHT hook:", dr_capture_hook.__file__)
want = os.environ.get("PYTHONPATH_EXTRA")
if want and want not in os.path.dirname(vllm.__file__):
    print("PREFLIGHT WARN: vllm not shadowed by PYTHONPATH_EXTRA=", want)
EOF
echo "[capture] PREFLIGHT_OK"

# ---- safe cleanup: only OUR processes (PID tree + env fingerprint) ----
kill_tree() { local p="$1" c sig="${2:-TERM}"; for c in $(pgrep -P "$p" 2>/dev/null); do kill_tree "$c" "$sig"; done; kill -"$sig" "$p" 2>/dev/null; }
is_ours() { tr '\0' '\n' < "/proc/$1/environ" 2>/dev/null | grep -qF "VLLM_DR_RUN_ID=$RUN_ID"; }
cleanup_all() {
  [ -n "${APP:-}" ] && kill_tree "$APP" TERM
  local p
  for p in $(pgrep -f "$APP_CMD" 2>/dev/null); do
    [ "$p" = "$$" ] && continue
    is_ours "$p" && kill -TERM "$p" 2>/dev/null
  done
  sleep 1
  [ -n "${APP:-}" ] && kill_tree "$APP" KILL
  for p in $(pgrep -f "$APP_CMD" 2>/dev/null); do
    [ "$p" = "$$" ] && continue
    is_ours "$p" && kill -KILL "$p" 2>/dev/null
  done
  APP=""
}

mkdir -p "$RES_DIR"
trap cleanup_all EXIT
trap 'exit 143' INT TERM

for attempt in $(seq 1 "$ATTEMPTS"); do
  echo "[capture] ===== attempt $attempt/$ATTEMPTS ====="
  cleanup_all; sleep 3
  [ -n "${PRE_CMD:-}" ] && { echo "[capture] pre: $PRE_CMD"; eval "$PRE_CMD"; }
  rm -f "$DUMP_FILE" "$APP_LOG"

  LAUNCH="$APP_CMD"
  [ -n "${BIND_CMD:-}" ] && LAUNCH="$BIND_CMD $APP_CMD"
  echo "[capture] launch: $LAUNCH"
  # shellcheck disable=SC2086
  nohup bash -c "$LAUNCH" >"$APP_LOG" 2>&1 &
  APP=$!

  ok=0; why=""
  for i in $(seq 1 "$MAX_WAIT"); do
    if grep -q 'ROICLASS_END' "$DUMP_FILE" 2>/dev/null; then ok=1; break; fi
    if ! kill -0 "$APP" 2>/dev/null; then
      sleep 3
      if grep -q 'ROICLASS_END' "$DUMP_FILE" 2>/dev/null; then ok=1; else why="APP_EXITED"; fi
      break
    fi
    [ $((i % 60)) -eq 0 ] && echo "[capture] waiting... ${i}s"
    sleep 1
  done

  ts=$(date +%m%d_%H%M)
  if [ "$ok" -eq 1 ]; then
    cp "$DUMP_FILE" "$RES_DIR/roiclass_dump_appmode_${SCENARIO}_$ts.txt"
    cp "$APP_LOG"   "$RES_DIR/app_log_appmode_${SCENARIO}_$ts.log"
    echo "[capture] SUCCESS end"
    cat "$DUMP_FILE"
    analysis=(--json-out "$RES_DIR/pct_appmode_${SCENARIO}_$ts.json")
    if [ -n "${BASELINE:-}" ]; then
      analysis+=(--baseline "$BASELINE" --group "${BASELINE_GROUP:-self-case-stub}")
    fi
    "$PY" "$SDIR/analyze_dump.py" "$DUMP_FILE" "${analysis[@]}" \
      | tee "$RES_DIR/pct_appmode_${SCENARIO}_$ts.txt"
    cleanup_all; exit 0
  fi
  echo "[capture] attempt $attempt failed (reason=${why:-TIMEOUT})"
  cleanup_all; sleep 3
done

echo "[capture] GIVEUP end"
exit 2
