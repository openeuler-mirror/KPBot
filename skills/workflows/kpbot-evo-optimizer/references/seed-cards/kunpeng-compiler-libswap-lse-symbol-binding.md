---
schema_version: 1
id: kunpeng-compiler-libswap-lse-symbol-binding
kind: strategy-card
domain: lib-swap
topics: [lse-atomics, mcpu-tsv110, dynamic-library-swap, ld-preload, kml-jemalloc]
aliases: [鲲鹏编译参数LSE使能与高性能库符号绑定替换, compiler_libswap_lse_kml]
scope:
  arch: aarch64
  surface: ["compiler", "lib-swap"]
  cpu_part: ["0xd01", "0xd03", "0xd06"]
  isa: ["neon", "sve", "lse"]
  compiler: ["gcc>=10", "clang>=15", "bisheng>=3.0"]
polarity_assertions:
  must_recommend: ["显式开启 LSE 原子指令与目标鲲鹏微架构调度参数并核验动态符号真实绑定到替换性能库"]
  must_forbid: ["仅追加链接标志却不核验 DT_NEEDED 与导出符号导致被链接器 --as-needed 静默丢弃"]
evidence:
  status: verified
  verified_runs: 2
  counterexample_runs: 2
  source_sha256: "fa6b27534f332c6b747fea1943397a49d1c1159f14cef93036aa7e87e1f5c034"
---

## When to use
- **Match**: 不允许修改核心业务源码，但可通过构建参数（`CFLAGS`/`CXXFLAGS`）或替换鲲鹏加速库（如 `jemalloc`/`mimalloc` 内存分配器、KML 数学/BLAS 库、KAE/ISA-L 压缩校验库）消除高并发锁争用、`glibc malloc` 锁瓶颈或通用标量库开销。
- **Check**: 检查当前 ELF 二进制是否仍编译为通用 `armv8-a`（含大量 `ldxr/stxr` LL/SC 循环或 `__aarch64_ldadd*` 外联调用）以及 `perf` 热点是否集中在 `libc`/`libm`/通用参考库符号。
- **Skip / Counterexample**: 严禁仅追加链接标志却不核验 DT_NEEDED 与导出符号导致被链接器 --as-needed 静默丢弃——实测在开启 `-Wl,--as-needed` 或子目录 CMake 覆盖 `CMAKE_C_FLAGS` 的工程中，外部传入的参数常被静默吞掉，或因符号签名不匹配退化回 `glibc` 默认实现，产生“零生效假实验”。

## Why it works
- **微架构不变量**: 鲲鹏多核高并发下传统的 `ldxr/stxr` 独占监视器在跨核争用时频繁失败重试，显式开启 LSE 原子指令与目标鲲鹏微架构调度参数并核验动态符号真实绑定到替换性能库，可在不改一行源码的前提下将原子争用卸载至硬件远端原子单元（`ldadd`/`cas`）并启用针对鲲鹏流水线调优的分配器/算子内核。
- **同单位代价对比**: 32 核以上高争用原子计数下 LSE `ldaddal` 吞吐较 LL/SC 循环提升 `2x~6x`；多线程小对象分配下 `jemalloc` 线程本地缓存消除全局 `arena` 锁排队。

## Before and after
```bash
# Before: 默认 armv8-a 编译 + glibc 默认分配器 / 通用参考库
# CFLAGS="-O2"  (emits ldxr/stxr retry loops; links default libc malloc / libblas)

# After (编译参数 + 高性能库绑定，零业务源码修改):
CFLAGS="-O3 -march=armv8.2-a+lse -mcpu=tsv110"
# 方式 A (构建期链接): LDFLAGS="-Wl,--no-as-needed -ljemalloc"
# 方式 B (运行期注入): LD_PRELOAD="/usr/lib64/libjemalloc.so.2" ./app_bench
```

## How to verify
- **Tier-2 Effective-State Check (`audit_tier2_gate.py --surface compiler|lib-swap`)**: ① 编译调优核验构建日志/ELF `.comment` 含目标 Flag 且 `lse_atomics > 0`；② 库替换核验 `readelf -d`（`DT_NEEDED`）或 `LD_PRELOAD` 命中目标 `.so`，且 `nm -D` 确认热点符号确实由替换库导出。
- **Tier-3 Paired Check (`verify_binding.py --cand-env LD_PRELOAD=...`)**: 独占核正反序 `AB/BA` 配对测速双向收益一致且正确性测试 100% 通过。
