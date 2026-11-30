#!/bin/bash
# check_tcmalloc.sh - installation check + micro-benchmark + target verification
# Exit codes: 0=verified loaded, 1=not installed, 2=load failed (maps miss), 3=installed only (no TARGET_PID), 4=speedup insufficient, 5=gcc unavailable (benchmark skipped), 6=TARGET_PID not running

set -euo pipefail

TCMALLOC_LIB="${TCMALLOC_LIB:-}"

# Fallback: check distro lib, then source-build path
if [ -z "$TCMALLOC_LIB" ]; then
  for candidate in /usr/lib64/libtcmalloc_and_profiler.so.4 \
                    /usr/lib64/libtcmalloc.so.4 \
                    /opt/gperftools-2.9.1/lib/libtcmalloc.so; do
    if [ -r "$candidate" ]; then
      TCMALLOC_LIB="$candidate"
      break
    fi
  done
fi

# 1. Installation check
if [ -z "$TCMALLOC_LIB" ] || [ ! -r "$TCMALLOC_LIB" ]; then
  echo "STATUS=NOT_INSTALLED"
  echo "install: dnf install -y gperftools-libs"
  exit 1
fi
echo "TCMALLOC_LIB=$TCMALLOC_LIB"
echo "size: $(stat -c%s "$TCMALLOC_LIB")"

# 2. Micro-benchmark (mktemp for concurrency safety)
TMPDIR=$(mktemp -d /tmp/tcmalloc_check.XXXXXX)
trap "rm -rf $TMPDIR" EXIT

cat > "$TMPDIR/malloc_bench.c" << 'EOF'
#include <stdio.h>
#include <stdlib.h>
#include <pthread.h>
#include <time.h>
#define N_THREADS 8
#define N_ALLOC 1000000
#define ALLOC_SIZE 128
static double now_sec(void) {
  struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts);
  return ts.tv_sec + ts.tv_nsec / 1e9;
}
void* worker(void* arg) {
  void* ptrs[100];
  for (int i = 0; i < N_ALLOC; i++) {
    ptrs[i % 100] = malloc(ALLOC_SIZE);
    if (i % 100 == 99) { for (int j = 0; j < 100; j++) free(ptrs[j]); }
  }
  return NULL;
}
int main(void) {
  pthread_t threads[N_THREADS];
  double t0 = now_sec();
  for (int i = 0; i < N_THREADS; i++) pthread_create(&threads[i], NULL, worker, NULL);
  for (int i = 0; i < N_THREADS; i++) pthread_join(threads[i], NULL);
  double dt = now_sec() - t0;
  printf("%.6f\n", dt);
  return 0;
}
EOF

command -v gcc >/dev/null 2>&1 || { echo 'WARNING: gcc not available, skipping micro-benchmark'; exit 5; }
gcc -O2 -pthread -o "$TMPDIR/malloc_bench" "$TMPDIR/malloc_bench.c"

# glibc baseline: explicitly clear LD_PRELOAD to avoid outer pollution
GLIBC_TIME=$(env -u LD_PRELOAD "$TMPDIR/malloc_bench")
TCMALLOC_TIME=$(LD_PRELOAD="$TCMALLOC_LIB" "$TMPDIR/malloc_bench")

echo "glibc:    ${GLIBC_TIME}s"
echo "tcmalloc: ${TCMALLOC_TIME}s"

# Speedup check (awk, no bc dependency)
SPEEDUP=$(awk "BEGIN{printf \"%.1f\", $GLIBC_TIME / $TCMALLOC_TIME}")
echo "speedup:  ${SPEEDUP}x"

# Exit 4 if speedup < 2x (not applicable ? likely single-thread or large allocs)
if awk "BEGIN{exit !($SPEEDUP < 2.0)}"; then
  echo "WARNING: speedup < 2x ? tcmalloc not beneficial for this workload"
  exit 4
fi

# 3. Target process verification
if [ -n "${TARGET_PID:-}" ]; then
  # Verify PID is alive and belongs to the target process
  if ! kill -0 "$TARGET_PID" 2>/dev/null; then
    echo "ERROR: TARGET_PID=$TARGET_PID is not running"
    exit 6
  fi
  MAPS_COUNT=$(grep -c tcmalloc "/proc/${TARGET_PID}/maps" 2>/dev/null || true)
  MAPS_COUNT=${MAPS_COUNT:-0}
  MAPS_COUNT=$(echo "$MAPS_COUNT" | tr -d '[:space:]')
  echo "TARGET_PID=$TARGET_PID, maps_count=$MAPS_COUNT"
  if [ "$MAPS_COUNT" -ge 1 ] 2>/dev/null; then
    echo "STATUS=VERIFIED_LOADED"
    exit 0
  else
    echo "STATUS=NOT_LOADED"
    exit 2
  fi
else
  echo "TARGET_PID not set ? library installed but target not verified"
  echo "export TARGET_PID=<pid> to verify"
  echo "STATUS=LIB_INSTALLED"
  exit 3
fi
