#include <setjmp.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

typedef uint32_t (*crc_fn)(uint32_t, const char*, size_t);

static uint32_t isal_wrap(uint32_t (*f)(uint8_t*, int, uint32_t),
                          uint32_t crc, const char* b, size_t n) {
  return ~f((uint8_t*)b, (int)n, ~crc);
}

uint32_t crc32_iscsi_refl_pmull(uint8_t*, int, uint32_t);
uint32_t crc32_iscsi_x6(uint8_t*, int, uint32_t);
uint32_t crc32_iscsi_fusion_p8_c10_asm(uint8_t*, int, uint32_t);

extern uint32_t rb_sw(uint32_t, const char*, size_t);
extern uint32_t rb_hw(uint32_t, const char*, size_t);

static uint32_t f_pmull(uint32_t c, const char* b, size_t n) {
  return isal_wrap(crc32_iscsi_refl_pmull, c, b, n);
}
static uint32_t f_x6(uint32_t c, const char* b, size_t n) {
  return isal_wrap(crc32_iscsi_x6, c, b, n);
}
static uint32_t f_p8c10(uint32_t c, const char* b, size_t n) {
  return isal_wrap(crc32_iscsi_fusion_p8_c10_asm, c, b, n);
}

static volatile long crash_count = 0;
long g_total_crashes = 0, g_total_mismatches = 0;
static volatile long mismatch_count = 0;
static volatile long call_count = 0;
static sigjmp_buf recover;
static volatile size_t cur_len;
static volatile size_t cur_off;
static volatile uint32_t cur_seed;
static volatile int in_test;

static void handler(int sig) {
  if (!in_test) {
    _exit(2);
  }
  if (crash_count < 20) {
    printf("CRASH sig=%d len=%zu off=%zu seed=0x%08X\n", sig, cur_len,
           cur_off, cur_seed);
    fflush(stdout);
  }
  crash_count++;
  in_test = 0;
  siglongjmp(recover, 1);
}

static const size_t lens[] = {
    1, 2, 3, 4, 5, 7, 8, 9, 15, 16, 17, 31, 32, 33, 63, 64, 65, 127, 128,
    129, 255, 256, 257, 511, 512, 513, 1023, 1024, 1025, 1026, 2047, 2048,
    2049, 4095, 4096, 4097, 8191, 8192, 8193, 16384, 32767, 32768, 32769,
    65535, 65536, 65537, 131072, 262143, 262144, 262145, 524287, 524288,
    524289, 786432, 1048576, 1048583, 1572864, 2097152, 4194304, 8388608,
    12582912};
static const uint32_t seeds[] = {0x00000000u, 0xFFFFFFFFu, 0xDEADBEEFu,
                                0x01020304u, 0x58E3FA20u};

int main(int argc, char** argv) {
  int rounds = (argc > 1) ? atoi(argv[1]) : 10;
  if (rounds <= 0) {
    fprintf(stderr, "ERROR: rounds must be a positive integer, got %d\n", rounds);
    return 1;
  }
  const size_t BUFSZ = 16u << 20; /* >= max len 12MB + max off 16 */
  char* buf = (char*)malloc(BUFSZ + 64);
  uint32_t st = 0x12345678u;
  for (size_t i = 0; i < BUFSZ + 64; i += 4) {
    st = st * 1664525u + 1013904223u;
    uint32_t v = st;
    memcpy(buf + i, &v, 4);
  }

  struct cand {
    const char* name;
    crc_fn f;
  } cands[] = {
      {"isal_p8c10(SVE2)", f_p8c10},
      {"isal_x6(master)", f_x6},
      {"isal_refl_pmull", f_pmull},
      {"rocksdb_arm64_hw", rb_hw},
  };

  /* HWCAP gate: skip p8c10 on platforms without SVE2 (same as bench) */
  #include <sys/auxv.h>
  unsigned long hwcap = getauxval(AT_HWCAP);
  unsigned long hwcap2 = getauxval(AT_HWCAP2);
  int has_sve2 = (hwcap & (1UL << 22)) != 0 && (hwcap2 & (1UL << 1)) != 0;
  int nc = (int)(sizeof(cands) / sizeof(cands[0]));
  if (!has_sve2) {
    for (int i = 0; i < nc; i++) {
      if (cands[i].f == f_p8c10) {
        for (int j = i; j < nc - 1; j++) cands[j] = cands[j + 1];
        nc--;
        printf("NOTE: SVE2 not detected, p8c10 candidate excluded from stress test\n");
        break;
      }
    }
  }

  struct sigaction sa;
  memset(&sa, 0, sizeof(sa));
  sa.sa_handler = handler;
  sa.sa_flags = SA_NODEFER;
  sigaction(SIGSEGV, &sa, NULL);
  sigaction(SIGILL, &sa, NULL);
  sigaction(SIGBUS, &sa, NULL);
  sigaction(SIGFPE, &sa, NULL);

  int nl = (int)(sizeof(lens) / sizeof(lens[0]));
  int ns = (int)(sizeof(seeds) / sizeof(seeds[0]));
  /* nc already declared in HWCAP gate above */

  for (int c = 0; c < nc; c++) {
    crash_count = 0;
    mismatch_count = 0;
    call_count = 0;
    for (int r = 0; r < rounds; r++) {
      for (int li = 0; li < nl; li++) {
        for (int off = 0; off <= 16; off++) {
          for (int si = 0; si < ns; si++) {
            cur_len = lens[li];
            cur_off = (size_t)off;
            cur_seed = seeds[si];
            uint32_t ref = rb_sw(seeds[si], buf + off, lens[li]);
            in_test = 1;
            if (sigsetjmp(recover, 1) == 0) {
              uint32_t got = cands[c].f(seeds[si], buf + off, lens[li]);
              if (got != ref && mismatch_count < 20) {
                printf("MISMATCH len=%zu off=%zu seed=0x%08X got=0x%08X "
                       "ref=0x%08X\n",
                       lens[li], (size_t)off, seeds[si], got, ref);
              }
              if (got != ref) mismatch_count++;
              call_count++;
            }
            in_test = 0;
          }
        }
      }
    }
    printf("%-18s rounds=%d calls=%ld crashes=%ld mismatches=%ld -> %s\n",
           cands[c].name, rounds, call_count, crash_count, mismatch_count,
           (crash_count == 0 && mismatch_count == 0) ? "PASS" : "FAIL");
    g_total_crashes += crash_count;
    g_total_mismatches += mismatch_count;
    fflush(stdout);
  }
  printf("matrix: %d lengths x 17 alignments x %d seeds, buffer+64B guard\n",
         nl, ns);
  if (g_total_crashes > 0 || g_total_mismatches > 0) {
    fprintf(stderr, "FAILED: total_crashes=%ld total_mismatches=%ld\n",
            g_total_crashes, g_total_mismatches);
    return 1;
  }
  return 0;
}
