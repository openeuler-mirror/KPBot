#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <sys/auxv.h>

#include "crc.h"

uint32_t crc32_iscsi_crc_ext(uint8_t*, int, uint32_t);
uint32_t crc32_iscsi_3crc_fold(uint8_t*, int, uint32_t);
uint32_t crc32_iscsi_refl_pmull(uint8_t*, int, uint32_t);
uint32_t crc32c_mix_default(uint8_t*, int, uint32_t);
uint32_t crc32c_mix_neoverse_n1(uint8_t*, int, uint32_t);
uint32_t crc32_iscsi_x6(uint8_t*, int, uint32_t);
uint32_t crc32_iscsi_fusion_p8_c10_asm(uint8_t*, int, uint32_t);

typedef uint32_t (*crc_fn)(uint32_t, const char*, size_t);

static uint32_t isal_wrap(uint32_t (*f)(uint8_t*, int, uint32_t),
                          uint32_t crc, const char* b, size_t n) {
  return ~f((uint8_t*)b, (int)n, ~crc);
}

static uint32_t f_isal_crc_ext(uint32_t crc, const char* b, size_t n) {
  return isal_wrap(crc32_iscsi_crc_ext, crc, b, n);
}
static uint32_t f_isal_3crc(uint32_t crc, const char* b, size_t n) {
  return isal_wrap(crc32_iscsi_3crc_fold, crc, b, n);
}
static uint32_t f_isal_pmull(uint32_t crc, const char* b, size_t n) {
  return isal_wrap(crc32_iscsi_refl_pmull, crc, b, n);
}
static uint32_t f_isal_mix_default(uint32_t crc, const char* b, size_t n) {
  return isal_wrap(crc32c_mix_default, crc, b, n);
}
static uint32_t f_isal_mix_n1(uint32_t crc, const char* b, size_t n) {
  return isal_wrap(crc32c_mix_neoverse_n1, crc, b, n);
}
static uint32_t f_isal_dispatch(uint32_t crc, const char* b, size_t n) {
  return isal_wrap(crc32_iscsi, crc, b, n);
}
static uint32_t f_x6(uint32_t crc, const char* b, size_t n) {
  return isal_wrap(crc32_iscsi_x6, crc, b, n);
}
static uint32_t f_p8c10(uint32_t crc, const char* b, size_t n) {
  return isal_wrap(crc32_iscsi_fusion_p8_c10_asm, crc, b, n);
}

extern uint32_t rb_sw(uint32_t, const char*, size_t);
extern uint32_t rb_hw(uint32_t, const char*, size_t);

static double now_sec(void) {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return ts.tv_sec + ts.tv_nsec / 1e9;
}

static uint32_t lcg_state = 0x12345678u;
static uint32_t lcg(void) {
  lcg_state = lcg_state * 1664525u + 1013904223u;
  return lcg_state;
}

int main(void) {
  struct cand {
    const char* name;
    crc_fn f;
  } cands[] = {
      {"rocksdb_sw(base)", rb_sw},
      {"rocksdb_arm64_hw", rb_hw},
      {"isal_crc_ext", f_isal_crc_ext},
      {"isal_3crc_fold", f_isal_3crc},
      {"isal_refl_pmull", f_isal_pmull},
      {"isal_mix_default", f_isal_mix_default},
      {"isal_mix_n1", f_isal_mix_n1},
      {"isal_x6(master)", f_x6},
      {"isal_p8c10(SVE2)", f_p8c10},
      {"isal_dispatch", f_isal_dispatch},
  };
  int nc = (int)(sizeof(cands) / sizeof(cands[0]));

  /* HWCAP gate: skip p8c10 on platforms without SVE2 (SIGILL prevention) */
  unsigned long hwcap = getauxval(AT_HWCAP);
  unsigned long hwcap2 = getauxval(AT_HWCAP2);
  int has_sve2 = (hwcap & (1UL << 22)) != 0 && (hwcap2 & (1UL << 1)) != 0;
  if (!has_sve2) {
    for (int i = 0; i < nc; i++) {
      if (cands[i].f == f_p8c10) {
        for (int j = i; j < nc - 1; j++) cands[j] = cands[j + 1];
        nc--;
        printf("NOTE: SVE2 not detected, p8c10 candidate excluded\n");
        break;
      }
    }
  }

  const size_t BUFSZ = 16u << 20;
  char* buf = (char*)malloc(BUFSZ);
  for (size_t i = 0; i < BUFSZ; i += 4) {
    uint32_t r = lcg();
    memcpy(buf + i, &r, 4);
  }

  int failures = 0;

  /* gate 1: KAT */
  const char* kat = "123456789";
  const uint32_t KAT = 0xE3069283u;
  for (int c = 0; c < nc; c++) {
    uint32_t v = cands[c].f(0, kat, 9);
    if (v != KAT) {
      printf("KAT FAIL %-20s got 0x%08X expect 0x%08X\n", cands[c].name, v, KAT);
      failures++;
    }
  }
  printf("KAT: %s\n", failures ? "FAIL" : "all pass");

  /* gate 2: differential vs rocksdb_sw over lengths x offsets x seeds */
  {
    static const size_t lens[] = {0, 1, 2, 3, 4, 7, 8, 15, 16, 31, 63, 64, 255,
        256, 1023, 1024, 1025, 1026, 4095, 4096, 4097, 16384, 65535, 65536,
        1048576, 1048583};
    static const uint32_t seeds[] = {0x00000000u, 0xFFFFFFFFu, 0xDEADBEEFu,
        0x01020304u, 0x58E3FA20u};
    int nl = (int)(sizeof(lens) / sizeof(lens[0]));
    int ns = (int)(sizeof(seeds) / sizeof(seeds[0]));
    long total = 0;
    for (int c = 1; c < nc; c++) {
      long bad = 0;
      for (int li = 0; li < nl; li++) {
        size_t len = lens[li];
        for (int off = 0; off < 16; off++) {
          if (off + len > BUFSZ) continue;
          for (int si = 0; si < ns; si++) {
            total++;
            uint32_t ref = rb_sw(seeds[si], buf + off, len);
            uint32_t got = cands[c].f(seeds[si], buf + off, len);
            if (ref != got) bad++;
          }
        }
      }
      printf("DIFF %-20s mismatches=%ld\n", cands[c].name, bad);
      if (bad) failures++;
    }
    printf("differential cases: %ld per candidate\n", total);
  }

  /* gate 3: incremental chaining equivalence */
  {
    for (int c = 0; c < nc; c++) {
      uint32_t a = cands[c].f(0, buf + 64, 4096);
      uint32_t ab = cands[c].f(a, buf + 64 + 4096, 4096);
      uint32_t whole = cands[c].f(0, buf + 64, 8192);
      if (ab != whole) {
        printf("CHAIN FAIL %s\n", cands[c].name);
        failures++;
      }
    }
    printf("chaining: %s\n", "checked");
  }

  if (failures) {
    printf("=== CORRECTNESS GATE FAILED (%d) — no benchmarking ===\n", failures);
    return 1;
  }
  printf("=== CORRECTNESS GATE PASSED ===\n\n");

  /* benchmark: RocksDB production block sizes, warm buffer, single thread */
  static const size_t sizes[] = {512, 1024, 4096, 16384, 65536, 262144,
      1048576};
  printf("%-22s", "impl");
  for (size_t i = 0; i < sizeof(sizes) / sizeof(sizes[0]); i++)
    printf("%10zu", sizes[i]);
  printf("\n");
  for (int c = 0; c < nc; c++) {
    printf("%-22s", cands[c].name);
    for (size_t i = 0; i < sizeof(sizes) / sizeof(sizes[0]); i++) {
      size_t sz = sizes[i];
      double target_bytes = 4.0 * (double)(1u << 30);
      long iters = (long)(target_bytes / (double)sz);
      if (iters < 10) iters = 10;
      if (iters > 50000000) iters = 50000000;
      uint32_t acc = 0;
      double t0 = now_sec();
      for (long k = 0; k < iters; k++) {
        size_t off = (size_t)((lcg() << 17) % (BUFSZ - sz));
        acc ^= cands[c].f(k & 0xFu, buf + off, sz);
      }
      double dt = now_sec() - t0;
      
      double gbps = (double)iters * (double)sz / dt / 1e9;
      printf("%10.2f", gbps);
      fprintf(stderr, ".");
    }
    printf("\n");
  }
  (void)buf;
  return 0;
}
