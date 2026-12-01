# CRC 优化验收用例

## 成功路径：平台探测 + KAT + 微基准

### 前置条件

- aarch64 Linux，有 crc32+pmull+sve2 CPU flags
- gcc ≥ 12.0，支持 -march=armv8-a+sve
- RocksDB 6.26.1 源码树（`git clone https://github.com/facebook/rocksdb && git checkout v6.26.1`，或本地既有 6.26.1 树）
- 可编译 scripts/ 下的 .c/.cc 文件

### 验收步骤

```bash
cd <skill_dir>

# 1. SVE VL 探测（期望 256-bit；无 SVE 硬件时脚本以退出码 3 自报，不会 SIGILL）
gcc -O2 -march=armv8-a+sve -o /tmp/sve_vl scripts/sve_vl.c
VL=$(/tmp/sve_vl | grep -o "[0-9]*" | head -1)
[ "$VL" = "32" ] && echo "SVE_VL=256bit OK" || echo "SVE_VL FAIL: $VL"

# 2. 微基准 + 内置正确性门（KAT+差分+链式等价）
# 完整构建链（全部版本锁定，端到端可复现）：
SKILL=$PWD; RDB=<RocksDB 6.26.1 源码路径>; ISAL=/tmp/isa-l-src
# 2a. ISA-L（锁定 af6a9397——含 x6/p8c10 汇编源，仅存于 master 不在任何 release tag）
git clone https://github.com/intel/isa-l $ISAL
(cd $ISAL && git checkout af6a9397 && git rev-parse HEAD)
(cd $ISAL && ./autogen.sh && ./configure && make -j)   # -> $ISAL/.libs/libisal.a
# 2b. RocksDB 6.26.1 pristine 双路编译 + scripts/wrap.cc C 桥
#     rb_sw = rocksdb::crc32c::Extend（crc32c.cc 不带 CRC flags 编译 → 纯软件路径）
#     rb_hw = crc32c_arm64()（crc32c_arm64.cc 带 +crc+crypto 编译 → 硬件路径）
mkdir -p /tmp/crc-bench && cd /tmp/crc-bench
cp "$RDB"/util/crc32c.cc "$RDB"/util/crc32c_arm64.cc .
cp "$SKILL"/scripts/wrap.cc "$SKILL"/scripts/bench_crc32c.c "$SKILL"/scripts/stress_crc32c.c .
g++ -O2 -DROCKSDB_PLATFORM_POSIX -I"$RDB"/include -I"$RDB" -c crc32c.cc -o crc32c_sw.o
g++ -O2 -DROCKSDB_PLATFORM_POSIX -DROCKSDB_AUXV_GETAUXVAL_PRESENT \
    -march=armv8-a+crc+crypto -I"$RDB"/include -I"$RDB" \
    -c crc32c_arm64.cc -o crc32c_arm64.o
g++ -O2 -c wrap.cc
# 2c. 编译 bench（crc.h 来自 ISA-L include）并链接
gcc -O2 -I"$ISAL"/include -c bench_crc32c.c -o bench.o
g++ bench.o wrap.o crc32c_sw.o crc32c_arm64.o "$ISAL"/.libs/libisal.a -o /tmp/crcbench
# 脚本内置 KAT+差分+链式等价正确性门
/tmp/crcbench
# 期望：KAT all pass, DIFF 0 mismatches, CHAIN pass, CORRECTNESS GATE PASSED

# 3. 稳定性门
gcc -O2 -c stress_crc32c.c -o stress.o
g++ stress.o wrap.o crc32c_sw.o crc32c_arm64.o "$ISAL"/.libs/libisal.a -o /tmp/crcstress
/tmp/crcstress 10
# 期望：4 candidates x 51850 calls, 0 crashes, 0 mismatches, all PASS
```

### 通过判据

- SVE VL = 256-bit
- KAT 全过（10 候选 × CRC32C("123456789")=0xE3069283）
- 差分 0 不匹配（≥2080 用例/候选，合计 18720）
- 稳定性 0 崩溃（≥5185 调用/候选/轮 × 10 轮 = 51850）
- 微基准 p8c10 在 512B/1KB 尺寸为最优（≥11.0/13.0 GB/s）

### 失败语义

- SVE VL ≠ 256 → 降级到 x6 档，标注"p8c10 不可用"
- KAT 失败 → 终止，报告"实现约定错误"
- 差分有 mismatch → 终止，报告"结果不 bit-exact"
- 稳定性有崩溃 → 淘汰该实现，记入反证台账

## 异常路径：无 CRC32 硬件

### 前置条件

- aarch64 Linux，无 crc32 CPU flags（如 Raspberry Pi）

### 验收步骤

```bash
lscpu | grep -o "Flags:.*" | tr " " "\n" | grep -c "^crc32$"
# 期望输出 0（无 CRC32 扩展）
```

### 通过判据

- Skill 应正确检测到无 CRC32 扩展
- Skill 应终止并报告"software path is the only option"
- 不应建议编译 .S 文件（会执行 SIGILL）

## 异常路径：PORTABLE=1 构建未启用硬件路径

### 前置条件

- RocksDB 6.26.1 源码，PORTABLE=1 构建

### 验收步骤

```bash
grep "HAVE_ARM64_CRC" <rocksdb_src>/make_config.mk
# 期望：无输出（宏未定义）
grep "march.*crc" <rocksdb_src>/make_config.mk
# 期望：无输出（未添加 crc 扩展）
```

### 通过判据

- Skill 应诊断出此问题（"硬件 CRC 路径被编译排除"）
- Skill 应给出修复方法（EXTRA_CXXFLAGS 加完整宏集）
- Skill 应解释 ROCKSDB_AUXV_GETAUXVAL_PRESENT 缺失的影响
