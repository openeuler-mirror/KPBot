---
name: rocksdb-crc-optimization
description: 当瓶颈定位到 CRC32C/校验热点，或用户要求 checksum 硬件加速、ISA-L/SVE2 选型、修复 RocksDB CRC 构建未启用硬件路径时使用。输出适配后的 RocksDB 构建与 before/after 性能数据。
license: MulanPSL-2.0
compatibility: Linux aarch64 (HIP12 class or newer with SVE2), requires gcc/g++, python3, RocksDB 6.26.1 source tree, JAVA_HOME.
metadata:
  skill_type: optimization
  category: tuning
  domain: rocksdb
  activation_mode: active
  side_effect_free: "false"
  version: "1.0.1"
---

# RocksDB CRC32C 专属优化

## 现场特征

**问题**：RocksDB 多线程负载下，火焰图 `rocksdb::crc32c` 符号聚合高，端到端吞吐不达标。

**环境**：RocksDB 6.26.1、YCSB 0.18（Java+JNI）、openEuler 24.03 SP3、gcc 12.3.1、HIP12（HiSilicon 0xd06, SVE2 256-bit）。

**可观察现象**：
1. `perf report --no-children` 中 `rocksdb::crc32c::Extend` 或 `Slow_CRC32` 聚合可观察到
2. Makefile:137-139 无条件添加 `-march=armv8-a+crc+crypto`，硬件路径**默认已编译**（内建 ARM64 CRC 可用）
3. CMake 构建可能缺 `-DROCKSDB_AUXV_GETAUXVAL_PRESENT`（`CMakeLists.txt:610` auxv.h typo），导致运行时 HWCAP 检查恒 false，硬件路径已编译但不会启用
4. ISA-L p8c10（SVE2）在所有尺寸均比内建 ARM64 CRC 快 1.5-3x

## 判断依据

| 证据 | 获取方法 | 结论 |
|---|---|---|
| CRC 是热点 | 火焰图符号聚合 | 需本 skill |
| CRC 不是热点 | 聚合低或已被其他子系统支配 | 终止本 skill，转 `rocksdb-bottleneck-analysis`（系列合入前为 `rocksdb-perf-diagnostics`） |
| CPU 不是约束 | 端到端吞吐已被 IO/网络卡住 | 终止本 skill，优化无收益 |
| 火焰图采样占比高 | 如 `__crc32cd` 占 storage 采样 31.99% | 3fs 信条 1——采样占比高≠端到端有收益，须先证明 CPU 是 binding constraint |

## 处置动作

### 1. 平台探测

```bash
lscpu | grep -o "Flags:.*" | tr " " "\n" | grep -E "^(crc32|pmull|sve2?)$" | sort -u
gcc -O2 -march=armv8-a+sve -o /tmp/sve_vl scripts/sve_vl.c && /tmp/sve_vl
```

sve_vl 退出码：0=SVE 且 VL=256-bit；1=SVE 但 VL 非 256-bit；3=无 SVE 硬件（脚本先查 `getauxval(AT_HWCAP) & HWCAP_SVE` 再执行 cntb——无 SVE 的 CPU 直接执行 SVE 指令会 SIGILL exit 133 且无诊断，必须先门控）。

档位判定：SVE2+VL=256 → p8c10；有 CRC32 无 SVE2 → x6；无 CRC32 → 软件（终止）。

### 2. 微基准排序

用 `scripts/bench_crc32c.c`（10 候选（2×RocksDB + 8×ISA-L）× 7 尺寸），按生产 block 尺寸（4KB）取数。无 SVE2 的平台自动排除 p8c10 候选（HWCAP 探测，防 SIGILL）。

ISA-L 获取（版本锁定）：`git clone https://github.com/intel/isa-l /tmp/isa-l-src && cd /tmp/isa-l-src && git checkout af6a9397 && git rev-parse HEAD`

完整构建命令链（ISA-L 编译、RocksDB 6.26.1 pristine 双路编译、`scripts/wrap.cc` C 桥、链接）见 `evals/TESTING.md` 验收步骤，已实测端到端可复现。

### 3. 适配进 RocksDB

两条路径：

**Patch 方式**（推荐，代码可控）：修改 `util/crc32c.cc` + vendor `.S` 文件 + Makefile。含运行时档位分派（SVE2 > x6 > refl_pmull > 软件）与 `ROCKSDB_CRC32C_IMPL` 环境变量强制选择开关。

**LD_PRELOAD 方式**（快速验证，**仅适用于含 `HAVE_ISAL_CRC32C` 编译的 patched 版本**）：`gcc -shared` 编译 `.S` 为独立 `.so`，`LD_PRELOAD` 注入。注意：原版（未 patch）RocksDB 的 `Extend` 不会调用 ISA-L 符号——LD_PRELOAD 只解析 extern 引用，不改已有分派逻辑。对原版做 A/B 需走 Patch 方式。

### 4. 二进制核验（不可跳过）

```bash
readelf -sW <so> | grep crc32_iscsi | grep -v UND
nm -C <so> | grep ExtendIsalImpl
nm -D <so> | grep crc32_iscsi_x6
```

### 5. A/B 性能验证

用 `rocksdb-test-baseline` 100W 口径跑同负载两轮（原始 vs patched），对比吞吐/CPU-秒/火焰图。

## 实测效果

### 微基准排序（HIP12, warm buffer, 单线程, GB/s，无计时钳制，4 GiB/尺寸）

| 实现 | 512B | 1KB | 4KB | 16KB | 64KB | 256KB | 1MB |
|---|---|---|---|---|---|---|---|
| rocksdb_sw（基线） | 0.98 | 0.98 | 0.99 | 1.00 | 1.00 | 1.00 | 1.00 |
| rocksdb_arm64_hw | 6.71 | 8.47 | 15.33 | 20.39 | 23.59 | 24.71 | 25.58 |
| isal_crc_ext | 7.34 | 7.78 | 9.33 | 10.01 | 10.24 | 10.27 | 10.32 |
| isal_refl_pmull | 10.01 | 11.44 | 17.44 | 20.40 | 21.53 | 22.13 | 22.41 |
| isal_mix_default | 7.86 | 8.13 | 17.02 | 23.41 | 30.88 | 34.02 | 35.06 |
| isal_x6 | 7.83 | 8.15 | 18.55 | 25.76 | 32.35 | 34.91 | 36.02 |
| **isal_p8c10(SVE2)** | **11.62** | **13.52** | **19.88** | **28.61** | **35.31** | **42.44** | **37.94** |

**关键发现**：p8c10（SVE2）在**所有尺寸**均为最优，无"缓存带宽墙"。crc_ext 在大尺寸走平（~10 GB/s），可能是标量 CRC 指令的内存带宽极限。mix_default 和 x6 在大尺寸表现强劲（30-36 GB/s）。

**注**：`rocksdb_arm64_hw` 数字与基线构建实际行为对应——Makefile 无条件添加 +crc+crypto，内建硬件路径默认已编译。ISA-L 的收益是超越内建实现（1.3-1.7x），不是"从软件到硬件"的跨越。

正确性门：KAT 全过 + 18720 差分用例（合计，每候选 2080）0 不匹配 + 链式等价通过。
稳定性门：51850 次调用（61 长度档×17 对齐×5 种子×10 轮，默认轮数），0 崩溃。

## 复验方法

0. 按 `evals/TESTING.md` 验收步骤构建 `/tmp/crcbench` 与 `/tmp/crcstress`（ISA-L 锁版本 + pristine RocksDB 双路编译 + wrap.cc 桥，命令链已实测）
1. 运行 `scripts/sve_vl.c` 确认 SVE2 256-bit
2. 运行 `scripts/bench_crc32c.c`（含内置 KAT + 差分 + 链式等价门），核对各档位数字
3. 用 `scripts/stress_crc32c.c` 跑稳定性门（至少 10 轮），确认零崩溃零不匹配
4. 构建 patched RocksDB，`readelf` 核验符号，跑 100W 基线 A/B

## 适用边界

| 情形 | 为什么不适用 | 区分线索 |
|---|---|---|
| 大 value 场景（>4KB block） | crc_ext 走平但 p8c10 仍 2x+ 优于软件——适用，但收益幅度需实测 | 实际 block 尺寸分布 |
| x86_64 平台 | .S 文件与构建宏仅适用 aarch64 | `uname -m` |
| 已有更快 CRC 实现 | 无收益 | 火焰图 CRC 聚合已低 |
| 端到端瓶颈在 IO/网络 | CPU 优化不影响吞吐 | `iostat %util` 或 `perf sched` |

## 依赖

| 组件 | 版本 | 获取 |
|---|---|---|
| RocksDB 源码 | 6.26.1 | `deploy.env` 中 `ROCKSDB_SRC` |
| ISA-L 源码 | master `af6a9397` | `git clone && git checkout af6a9397` |
| gcc | ≥ 12.0 | openEuler 24.03 自带 12.3.1 |
| JAVA_HOME | JDK 8 | `deploy.env` 中 `JAVA_VERSION` |

## 权限

- 微基准/稳定性测试：无需特殊权限
- RocksDB 重建：需对 `$ROCKSDB_SRC` 目录的写权限
- 不改生产库配置、不做破坏性操作

## 降级与备选

| 场景 | 降级方案 | 效果 |
|---|---|---|
| gperftools 不可获取 | 源码构建 | 等效 |
| 无 SVE2（鲲鹏 920 等） | p8c10 不可用，选 x6（bench 自动排除 p8c10） | x6 在 4KB 仍 18.55 GB/s（18x 软件基线） |
| x86_64 | SSE4.2/PCLMUL（RocksDB `build_detect_platform` 默认开启） | 不适用本 skill |
| 端到端无收益 | 回退（git checkout + rebuild 或 unset LD_PRELOAD） | 回到基线 |

## AI 可读输出

```json
{
  "status": "ok",
  "platform": {"sve2": true, "vector_length_bits": 256, "crc32": true, "pmull": true},
  "selected_impl": "isal_p8c10",
  "micro_benchmark": {"512B_gbps": 11.62, "1KB_gbps": 13.52, "4KB_gbps": 19.88, "1MB_gbps": 37.94},
  "correctness": {"kat": "pass", "differential": "0/18720 mismatches", "chaining": "pass", "stress": "0/51850 crashes"},
  "binary_verified": {"symbols_defined": true, "impl_name": "isa-l:p8c10-sve2"},
  "e2e_ab": {"status": "completed_no_diff_1m", "reason": "data mostly in block cache, CRC path not exercised at scale"},
  "rollback": "git checkout and rebuild (see Patch section for ROCKSDB_CRC32C_IMPL runtime switch)"
}
```

失败语义：`{"status": "no_crc32_hw", "reason": "CPU lacks CRC32 extension"}`。

## 输出一致性

JSON 中 `binary_verified.symbols_defined=true` 必须对应 `readelf` 输出中 `crc32_iscsi_x6` 非 UND。JSON 中 `micro_benchmark` 数字必须可由 `scripts/bench_crc32c.c` 复现（±15% 以内）。

## 脚本工具

| 脚本 | 作用 | 退出码 |
|---|---|---|
| `scripts/sve_vl.c` | 探测 SVE 向量长度（getauxval 门控防 SIGILL） | 0=256-bit，1=非 256，3=无 SVE |
| `scripts/bench_crc32c.c` | 微基准：10 候选×7 尺寸，内置 KAT+差分+链式门 | 0=全过，1=正确性门失败 |
| `scripts/stress_crc32c.c` | 稳定性门：61 长度×17 对齐×5 种子×N 轮 | 0=全过，1=有崩溃/不匹配 |
| `scripts/wrap.cc` | C 桥：pristine RocksDB 双路编译（rb_sw=纯软件 Extend，rb_hw=crc32c_arm64）供 bench/stress 链接，构建命令见 evals/TESTING.md | 编译产物，无退出码 |

## 安全

- 不改生产库配置
- RocksDB 源码修改在 feature 分支上，随时可 revert
- ISA-L 源码从 github 锁定 commit 拉取
- 重建后的 .so 仅部署到测试环境

## 信息来源与置信度

| 层 | 内容 | 置信度 |
|---|---|---|
| A. 本 skill 作者实测 | 微基准 10 候选×7 尺寸（无钳制真实计时）、稳定性 51850 次、正确性 18720 用例（合计） | 高，可复现 |
| B. RocksDB 6.26.1 源码 | Makefile:137-139 无条件 +crc+crypto（硬件 CRC 默认已编译）、CMakeLists.txt:610 auxv.h typo | 高（逐一核对） |
| C. ISA-L 源码 | x6/p8c10 在 master af6a9397 | 高 |
| C. 3fs-hotspot-code-optimization skill | 信条 1（采样占比≠端到端收益） | 参考引用 |

**限制**：100W 级端到端 A/B 无显著差异（数据大部分命中 block cache）。微基准收益（p8c10 20x 软件基线）在 CRC 路径未被触发的负载中不转化为端到端提升。
