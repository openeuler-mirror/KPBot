# ISA-L CRC32 源码地图与语义

本文件以 ISA-L 2.32.1 的目录结构为锚点。不同版本可能增删文件或改变分派，行号也会漂移；在目标检出上先用文件、函数和宏定位，再刷新到当前行号。

> 证据级别：第 1–6 节中关于上游 2.32.1 的文件、符号、签名与分派条件的陈述属 `[source]`，可在目标检出上逐条核实；凡写明“优化分支可能…”的内容属于未迁入的分支扩展，为 `[unverified]`。

## 1. 三条 CRC32 语义

| API | 多项式 | 反射 | 初值/最终处理 | 典型用途 |
|---|---|---|---|---|
| `crc32_ieee(init, buf, len)` | 0x04C11DB7（normal） | 否 | base 实现内部 `crc = ~init`，返回 `~crc` | 非反射 IEEE CRC32 |
| `crc32_gzip_refl(init, buf, len)` | 0xEDB88320（reflected） | 是 | base 实现内部 `crc = ~init`，返回 `~crc`；gzip 语义 init=0 | gzip/RFC 1952、zlib 兼容校验 |
| `crc32_iscsi(buf, int len, init)` | 0x82F63B78（reflected CRC32C） | 是 | base 实现 `crc = init` 并直接返回，不做额外取反 | iSCSI/CRC32C；调用方自行约定初值与最终异或 |

关键差异：

- `crc32_ieee` 与 `crc32_gzip_refl` 不是同一个校验和，不能互换或互相比较。
- `crc32_iscsi` 的参数顺序是 `(buffer, len, init_crc)`，且长度为 `int`；超过 2 GiB 需要调用方分段。不要把它的签名套到另外两个 API。
- `_base` 函数与对应公开 API 语义一致；`crc/crc_ref.h` 提供逐位参考实现，适合做最终对拍。

## 2. 公共 API 与基础实现

| 角色 | 文件 | 说明 |
|---|---|---|
| 公共声明 | `include/crc.h` | 三个 CRC32 公开 API、`_base` 声明和注释中的多项式/反射说明 |
| 基础实现 | `crc/crc_base.c` | 单字节查表；`crc32_ieee_base`、`crc32_gzip_refl_base`、`crc32_iscsi_base` |
| 参考实现 | `crc/crc_ref.h` | 逐位/查表参考，用于正确性对拍 |
| 别名/兼容 | `crc/crc_base_aliases.c` | base 符号与兼容入口 |
| CRC64 公共声明 | `include/crc64.h` | 不属于本 Skill 的结论范围 |

## 3. x86_64 分派与内核

| 角色 | 文件/符号 | 说明 |
|---|---|---|
| 分派表 | `crc/crc_multibinary.asm` | 用 `mbin_interface` / `mbin_dispatch_init_clmul` 为每个 API 建立分派，按 CPUID 能力选择 base、SSE4.2/`_01`、by8、AVX2、by16_10 等实现 |
| IEEE 内核 | `crc/crc32_ieee_01.asm`、`crc32_ieee_avx2.asm`、`crc32_ieee_by16_10.asm` | PCLMUL/折叠实现 |
| gzip 反射内核 | `crc/crc32_gzip_refl_by8.asm`、`crc32_gzip_refl_avx2.asm`、`crc32_gzip_refl_by16_10.asm` | 反射 IEEE 的 PCLMUL/折叠实现 |
| iSCSI/CRC32C 内核 | `crc/crc32_iscsi_01.asm`、`crc32_iscsi_by8_02.asm`、`crc32_iscsi_avx2.asm`、`crc32_iscsi_by16_10.asm` | SSE4.2 CRC32 指令与 PCLMUL 组合 |
| 常量 | `crc/crc_const.asm`、`crc/crc_const_extern.asm` | 折叠/归约常量 |
| 分派宏 | `include/multibinary.asm` | `mbin_dispatch_init_clmul` 等宏定义 |

注意：x86 上 `crc32_iscsi` 有 SSE4.2 `crc32` 指令路径；`crc32_ieee`/`crc32_gzip_refl` 通常走 PCLMUL/VPCLMUL 折叠，不要假设所有 CRC32 都能用同一条硬件指令。

## 4. AArch64 分派与内核

分派入口是 `crc/aarch64/crc_aarch64_dispatcher.c`，接口符号由 `crc/aarch64/crc_multibinary_arm.S` 和 `include/aarch64_multibinary.h` 组织。分派核心逻辑：

- `crc32_ieee`：有 `HWCAP_PMULL` 时选 `crc32_ieee_norm_pmull`，否则 `crc32_ieee_base`。
- `crc32_iscsi`：
  - 有 `HWCAP_CRC32` 且微架构为 N1/A57/A72 等时，选 `crc32_iscsi_crc_ext`；
  - 同时有 `HWCAP_CRC32 | HWCAP_PMULL` 时，选 `crc32_iscsi_3crc_fold`；
  - 仅有 `HWCAP_PMULL` 时，选 `crc32_iscsi_refl_pmull`；
  - 否则 `crc32_iscsi_base`。
- `crc32_gzip_refl`：与 `crc32_iscsi` 结构相同，选 `crc32_gzip_refl_crc_ext`、`crc32_gzip_refl_3crc_fold`、`crc32_gzip_refl_pmull` 或 base。
- `crc16_t10dif`、`crc16_t10dif_copy`、CRC64 系列主要按 `HWCAP_PMULL` 选 PMULL 内核。

实现文件：

| 角色 | 文件/宏 | 说明 |
|---|---|---|
| PMULL 反射折叠 | `crc/aarch64/crc32_refl_common_pmull.h`、`crc32_gzip_refl_pmull.S`、`crc32_iscsi_refl_pmull.S` | `pmull`/`eor` 折叠 + Barrett 归约；小长度回退到查表 |
| PMULL 非反射折叠 | `crc/aarch64/crc32_norm_common_pmull.h`、`crc32_ieee_norm_pmull.S` | normal IEEE |
| CRC 指令路径 | `crc/aarch64/crc32_aarch64_common.h` 的 `crc32_hw_common`、`crc32_gzip_refl_crc_ext.S`、`crc32_iscsi_crc_ext.S` | `crc32x/w/h/b` 指令链 |
| 三流折叠 | `crc/aarch64/crc32_aarch64_common.h` 的 `crc32_3crc_fold`、`crc32_gzip_refl_3crc_fold.S`、`crc32_iscsi_3crc_fold.S` | 三条独立流 + PMULL 合并；常用于中等/大块 |
| 混合路径 | `crc/aarch64/crc32_mix_default.S`、`crc32c_mix_default.S`、`crc32_mix_neoverse_n1.S`、`crc32c_mix_neoverse_n1.S`、`crc32_common_mix_neoverse_n1.S`、`crc32_common_crc_ext_cortex_a72.S` | 指令与 PMULL 的微架构相关组合 |

优化分支可能额外提供 `crc32_gzip_refl_p8c4/p8c6/p8c8/p8c10`、`crc32_iscsi_p8c*`、`crc32_*_sve2.S`、`crc32_iscsi_x6.S`、逐长度分发表等。它们不是 2.32.1 的通用事实；遇到时先确认 `configure.ac`、`crc/aarch64/Makefile.am` 和分派器是否真的启用。

## 5. 构建与源文件登记

- Autotools：`./autogen.sh && ./configure [options] && make -j`；`crc/Makefile.am` 登记 CRC 源文件、check/perf 目标和测试；AArch64 源文件在 `crc/aarch64/Makefile.am`。
- CMake：`cmake/crc.cmake` 与 `cmake/ISALConfig.cmake.in`。新增 `.S`/`.asm` 文件时，autotools 和 CMake 必须同步，否则会出现“源码里有、构建没编进去”的假象。
- 可选开关以目标版本的 `configure.ac` 为准，例如某些优化分支提供 `--enable-crc32c-dispatcher=cache_hit|cache_miss`；不要假设上游 2.32.1 存在该开关。
- AArch64 需要 gas 与支持目标 `.arch` 的编译器；SVE/SVE2 文件还要确认汇编器和工具链支持。

## 6. 与 igzip 的连接点

- `igzip/igzip_inflate.c` 的 `update_checksum` 对 gzip 模式调用 `crc32_gzip_refl`，对 zlib 模式调用 Adler32。
- `check_gzip_checksum` 把计算出的 CRC 与 gzip trailer 比较；CRC 内核优化会直接进入解压总时间。
- stored block（type 0）的 `decode_literal_block` 是“拷贝 + 校验”双遍的典型位置；是否融合属于 `kpbot-isa-l-gzip-inflate-optimization` 的流程决策，但 CRC 内核语义和分派仍由本 Skill 负责。
- 反向依赖不成立：不要为了 igzip 的某一种数据形态改坏独立 CRC API 的通用路径。

## 7. 版本锚点速查

| 版本/分支 | 需要额外确认的内容 |
|---|---|
| 上游 2.32.1 | 只有 base、x86 PCLMUL、AArch64 PMULL/CRC ext/3crc fold 等基础实现 |
| 优化分支 | 可能增加 p8c4/c6/c8/c10、SVE2、逐长度表、cache_hit/cache_miss 开关；先读 `configure.ac` 与分派器 |
| 非 x86/AArch64 | 只保证 base；不要把 x86/AArch64 的 ISA 结论外推 |
