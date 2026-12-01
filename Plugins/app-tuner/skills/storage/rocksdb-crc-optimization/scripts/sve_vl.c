/* SVE vector-length probe for tier gating.
 * Exit codes: 0 = SVE with VL=256-bit (p8c10 tier)
 *             1 = SVE present but VL != 256-bit
 *             3 = no SVE hardware (HWCAP_SVE unset) - do NOT execute cntb
 * The getauxval gate must run before the SVE asm: executing cntb on a
 * non-SVE CPU raises SIGILL (exit 133) with no diagnostic.
 */
#include <stdio.h>
#include <sys/auxv.h>

#ifndef HWCAP_SVE
#define HWCAP_SVE (1UL << 22)
#endif

int main(void) {
  unsigned long hwcap = getauxval(AT_HWCAP);
  if (!(hwcap & HWCAP_SVE)) {
    printf("SVE not available (HWCAP_SVE unset), exit 3\n");
    return 3;
  }
  unsigned long vl_bytes = 0;
  __asm__ volatile(
      ".arch_extension sve\n"
      "cntb %0\n"
      : "=r"(vl_bytes));
  printf("sve_default_vector_length = %lu bytes (%lu-bit)\n", vl_bytes,
         vl_bytes * 8);
  return vl_bytes == 32 ? 0 : 1;
}
