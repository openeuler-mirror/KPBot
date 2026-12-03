/* ISA-L CRC32 public-API microbenchmark.
 *
 * Build against one ISA-L header/library set, then run the same binary against
 * another ABI-compatible libisal.so via LD_LIBRARY_PATH. The benchmark calls
 * only public CRC32 APIs, so it is safe to use for A/B comparisons of branches
 * that keep the API unchanged.
 *
 * Output (stdout, CSV):
 *   func,size,mode,MBps
 *
 * Modes:
 *   warm : repeatedly CRC a buffer that stays in cache
 *   cold : scan a larger working set once per chunk
 */
#define _GNU_SOURCE
#include <errno.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>

#include "crc.h"

#ifndef CRC_BENCH_COLD_MIB
#define CRC_BENCH_COLD_MIB 1024
#endif

struct crc_fn {
        const char *name;
        uint32_t (*call)(uint32_t, const unsigned char *, uint64_t);
        uint64_t max_len;
};

static volatile unsigned long long sink;

static uint32_t
crc32_iscsi_wrap(uint32_t seed, const unsigned char *buf, uint64_t len)
{
        return crc32_iscsi((unsigned char *) buf, (int) len, seed);
}

static double
now_sec(void)
{
        struct timespec ts;
        if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) {
                perror("clock_gettime");
                exit(3);
        }
        return (double) ts.tv_sec + (double) ts.tv_nsec / 1e9;
}

static void
usage(void)
{
        fprintf(stderr,
                "Usage: crc_bench [options]\n"
                "  -d, --duration SEC     timed seconds per (func,size), default 2\n"
                "  -m, --modes LIST       warm,cold,both (default both)\n"
                "  -s, --sizes LIST       warm sizes, default 1K,4K,8K,64K,1M\n"
                "  -c, --cold-sizes LIST  cold sizes, default 64K,1M\n"
                "      --cold-mib N       cold working set MiB, default %d\n"
                "      --seed N           initial CRC seed, default 0\n"
                "  -f, --func NAME        only this function (repeatable not needed)\n"
                "  -h, --help             show this help\n"
                "\n"
                "Sizes accept K/M/G suffixes and are comma-separated.\n"
                "Functions: crc32_gzip_refl, crc32_ieee, crc32_iscsi\n",
                CRC_BENCH_COLD_MIB);
}

static size_t
parse_sizes(const char *text, size_t *out, size_t max, const char *what)
{
        size_t n = 0;
        char *copy = strdup(text);
        char *save = NULL;
        if (!copy) {
                perror("strdup");
                exit(3);
        }
        for (char *tok = strtok_r(copy, ",", &save); tok; tok = strtok_r(NULL, ",", &save)) {
                char *end = NULL;
                errno = 0;
                double value = strtod(tok, &end);
                if (errno || end == tok || value <= 0) {
                        fprintf(stderr, "invalid %s size: %s\n", what, tok);
                        exit(2);
                }
                if (*end == 'K' || *end == 'k')
                        value *= 1024.0;
                else if (*end == 'M' || *end == 'm')
                        value *= 1024.0 * 1024.0;
                else if (*end == 'G' || *end == 'g')
                        value *= 1024.0 * 1024.0 * 1024.0;
                else if (*end != '\0') {
                        fprintf(stderr, "invalid %s size suffix: %s\n", what, tok);
                        exit(2);
                }
                /* Check after the unit is applied: "0.5" is positive but
                 * converts to 0, and run_cold() divides by the length. NaN
                 * fails every comparison, so the lower bound is written as a
                 * failed ">= 1" test rather than as "< 1". */
                if (!(value >= 1.0) || value > (double) SIZE_MAX) {
                        fprintf(stderr, "%s size must be at least 1 byte after its unit: %s\n",
                                what, tok);
                        exit(2);
                }
                if (n >= max) {
                        fprintf(stderr, "too many %s sizes\n", what);
                        exit(2);
                }
                out[n++] = (size_t) value;
        }
        free(copy);
        if (n == 0) {
                fprintf(stderr, "no %s sizes given\n", what);
                exit(2);
        }
        return n;
}

static int
parse_modes(const char *text, int *warm, int *cold)
{
        *warm = 0;
        *cold = 0;
        char *copy = strdup(text);
        char *save = NULL;
        if (!copy) {
                perror("strdup");
                return 2;
        }
        for (char *tok = strtok_r(copy, ",", &save); tok; tok = strtok_r(NULL, ",", &save)) {
                if (strcmp(tok, "warm") == 0)
                        *warm = 1;
                else if (strcmp(tok, "cold") == 0)
                        *cold = 1;
                else if (strcmp(tok, "both") == 0) {
                        *warm = 1;
                        *cold = 1;
                } else {
                        fprintf(stderr, "invalid mode: %s\n", tok);
                        free(copy);
                        return 2;
                }
        }
        free(copy);
        if (!*warm && !*cold) {
                fprintf(stderr, "no modes selected\n");
                return 2;
        }
        return 0;
}

static void
run_warm(const struct crc_fn *fn, const unsigned char *buf, size_t len, double duration,
         uint32_t seed)
{
        double start = now_sec(), elapsed = 0.0;
        unsigned long long calls = 0;
        while (elapsed < duration) {
                for (int i = 0; i < 16; i++)
                        sink ^= fn->call(seed, buf, len);
                calls += 16;
                elapsed = now_sec() - start;
        }
        printf("%s,%zu,warm,%.2f\n", fn->name, len, (double) calls * len / elapsed / 1e6);
        fflush(stdout);
}

static void
run_cold(const struct crc_fn *fn, const unsigned char *buf, size_t len, size_t working_set,
         double duration, uint32_t seed)
{
        size_t chunks = working_set / len;
        if (chunks == 0) {
                fprintf(stderr, "cold size %zu exceeds working set %zu\n", len, working_set);
                exit(3);
        }
        double start = now_sec(), elapsed = 0.0;
        unsigned long long bytes = 0;
        while (elapsed < duration) {
                for (size_t i = 0; i < chunks; i++) {
                        sink ^= fn->call(seed, buf + i * len, len);
                        bytes += len;
                }
                elapsed = now_sec() - start;
        }
        printf("%s,%zu,cold,%.2f\n", fn->name, len, (double) bytes / elapsed / 1e6);
        fflush(stdout);
}

int
main(int argc, char **argv)
{
        double duration = 2.0;
        const char *modes = "both";
        const char *warm_sizes_text = "1K,4K,8K,64K,1M";
        const char *cold_sizes_text = "64K,1M";
        size_t cold_mib = CRC_BENCH_COLD_MIB;
        uint32_t seed = 0;
        const char *filter = NULL;

        for (int i = 1; i < argc; i++) {
                const char *arg = argv[i];
                if (strcmp(arg, "-h") == 0 || strcmp(arg, "--help") == 0) {
                        usage();
                        return 0;
                } else if ((strcmp(arg, "-d") == 0 || strcmp(arg, "--duration") == 0) && i + 1 < argc) {
                        duration = atof(argv[++i]);
                } else if ((strcmp(arg, "-m") == 0 || strcmp(arg, "--modes") == 0) && i + 1 < argc) {
                        modes = argv[++i];
                } else if ((strcmp(arg, "-s") == 0 || strcmp(arg, "--sizes") == 0) && i + 1 < argc) {
                        warm_sizes_text = argv[++i];
                } else if ((strcmp(arg, "-c") == 0 || strcmp(arg, "--cold-sizes") == 0) && i + 1 < argc) {
                        cold_sizes_text = argv[++i];
                } else if (strcmp(arg, "--cold-mib") == 0 && i + 1 < argc) {
                        cold_mib = strtoull(argv[++i], NULL, 10);
                } else if (strcmp(arg, "--seed") == 0 && i + 1 < argc) {
                        seed = (uint32_t) strtoul(argv[++i], NULL, 0);
                } else if ((strcmp(arg, "-f") == 0 || strcmp(arg, "--func") == 0) && i + 1 < argc) {
                        filter = argv[++i];
                } else {
                        fprintf(stderr, "unknown or incomplete option: %s\n", arg);
                        usage();
                        return 2;
                }
        }

        if (duration <= 0.0) {
                fprintf(stderr, "--duration must be > 0\n");
                return 2;
        }
        if (cold_mib == 0 || cold_mib > (size_t) (SIZE_MAX / (1024 * 1024))) {
                fprintf(stderr, "invalid --cold-mib\n");
                return 2;
        }

        int warm = 0, cold = 0;
        if (parse_modes(modes, &warm, &cold) != 0)
                return 2;

        struct crc_fn fns[] = {
                { "crc32_gzip_refl", crc32_gzip_refl, UINT64_MAX },
                { "crc32_ieee", crc32_ieee, UINT64_MAX },
                { "crc32_iscsi", crc32_iscsi_wrap, INT_MAX },
        };
        const size_t nfn = sizeof(fns) / sizeof(fns[0]);

        if (filter) {
                size_t i;
                for (i = 0; i < nfn; i++)
                        if (strcmp(fns[i].name, filter) == 0)
                                break;
                if (i == nfn) {
                        fprintf(stderr, "unknown function: %s\n", filter);
                        return 2;
                }
        }

        size_t warm_sizes[32], cold_sizes[32];
        size_t nwarm = parse_sizes(warm_sizes_text, warm_sizes, 32, "warm");
        size_t ncold = parse_sizes(cold_sizes_text, cold_sizes, 32, "cold");

        size_t max_size = 0;
        if (warm)
                for (size_t i = 0; i < nwarm; i++)
                        if (warm_sizes[i] > max_size)
                                max_size = warm_sizes[i];
        if (cold)
                for (size_t i = 0; i < ncold; i++)
                        if (cold_sizes[i] > max_size)
                                max_size = cold_sizes[i];
        if (max_size == 0) {
                fprintf(stderr, "no sizes selected\n");
                return 2;
        }
        /* The buffer is rounded up to a page and gets one page more. Both
         * must still fit in size_t: with SIZE_MAX - 4095 the rounded size
         * plus one page wraps to 0, and the CRC would read far past what
         * aligned_alloc() handed back for a zero-byte request. */
        if (max_size > SIZE_MAX - 2 * 4096) {
                fprintf(stderr, "largest size %zu is too large to allocate\n", max_size);
                return 2;
        }

        size_t alloc_size = ((max_size + 4095) / 4096) * 4096 + 4096;
        unsigned char *buf = aligned_alloc(4096, alloc_size);
        if (!buf) {
                perror("aligned_alloc");
                return 3;
        }
        for (size_t i = 0; i < alloc_size; i++)
                buf[i] = (unsigned char) (i * 131u + 7u);

        printf("func,size,mode,MBps\n");
        for (size_t fi = 0; fi < nfn; fi++) {
                if (filter && strcmp(fns[fi].name, filter) != 0)
                        continue;
                if (warm) {
                        for (size_t si = 0; si < nwarm; si++) {
                                if (warm_sizes[si] > fns[fi].max_len) {
                                        fprintf(stderr, "%s: size %zu exceeds API limit\n",
                                                fns[fi].name, warm_sizes[si]);
                                        free(buf);
                                        return 3;
                                }
                                run_warm(&fns[fi], buf, warm_sizes[si], duration, seed);
                        }
                }
                if (cold) {
                        size_t working_set = cold_mib * 1024u * 1024u;
                        unsigned char *big = mmap(NULL, working_set, PROT_READ | PROT_WRITE,
                                                  MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
                        if (big == MAP_FAILED) {
                                perror("mmap");
                                free(buf);
                                return 3;
                        }
                        for (size_t i = 0; i < working_set; i += 4096)
                                big[i] = (unsigned char) (i / 4096);
                        for (size_t si = 0; si < ncold; si++) {
                                if (cold_sizes[si] > fns[fi].max_len) {
                                        fprintf(stderr, "%s: size %zu exceeds API limit\n",
                                                fns[fi].name, cold_sizes[si]);
                                        munmap(big, working_set);
                                        free(buf);
                                        return 3;
                                }
                                run_cold(&fns[fi], big, cold_sizes[si], working_set, duration,
                                         seed);
                        }
                        munmap(big, working_set);
                }
        }

        fprintf(stderr, "sink=%llu\n", sink);
        free(buf);
        return 0;
}
