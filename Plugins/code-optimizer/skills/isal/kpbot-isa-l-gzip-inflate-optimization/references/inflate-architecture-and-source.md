# ISA-L igzip inflate 架构与源码地图

本文件以 ISA-L 2.32.1 为锚点。不同版本可能增删文件、改变分派或汇编实现；行号会漂移，在目标检出上先用文件、函数和宏定位，再刷新行号。

> 证据级别：第 1–6 节中关于上游 2.32.1 的文件、符号、返回码与分派的陈述属 `[source]`，可在目标检出上逐条核实；凡写明“某些分支/本地实验…”的内容为 `[unverified]`。

## 1. 公共 API 与状态

主要声明在 `include/igzip_lib.h`：

| API | 作用 |
|---|---|
| `isal_inflate_init(state)` | 初始化 `struct inflate_state`，设置默认状态 |
| `isal_inflate_reset(state)` | 重置解压状态，保留可复用字段 |
| `isal_inflate_stateless(state)` | 一次性解压：要求完整输入和足够输出，内部重置状态 |
| `isal_inflate(state)` | 流式解压：支持输入/输出分段、部分消费和状态保存 |
| `isal_read_gzip_header(state, hdr)` | 单独解析 gzip header |
| `isal_read_zlib_header(state, hdr)` | 单独解析 zlib header |
| `isal_inflate_set_dict(state, dict, len)` | 设置预设字典 |

`struct inflate_state` 的关键字段：

- 输入/输出：`next_in`、`avail_in`、`next_out`、`avail_out`、`total_out`。
- 位缓冲：`read_in`、`read_in_length`。
- Huffman 表：`lit_huff_code`、`dist_huff_code`。
- 状态机：`block_state`、`bfinal`、`wrapper_flag`、`hist_bits`。
- 校验：`crc_flag`、`crc`。
- 溢出/续做：`type0_block_len`、`write_overflow_lits`、`write_overflow_len`、`copy_overflow_length`、`copy_overflow_distance`。
- 流式临时区：`tmp_in_buffer`、`tmp_in_size`、`tmp_out_buffer`、`tmp_out_valid`、`tmp_out_processed`；`tmp_out_buffer` 大小约为 `2 * ISAL_DEF_HIST_SIZE + ISAL_LOOK_AHEAD`。

`crc_flag` 取值：`ISAL_DEFLATE`（0，不做校验）、`ISAL_GZIP`、`ISAL_GZIP_NO_HDR`、`ISAL_ZLIB`、`ISAL_ZLIB_NO_HDR`、`ISAL_ZLIB_NO_HDR_VER`、`ISAL_GZIP_NO_HDR_VER`。两种 `_NO_HDR` 模式都跳过 wrapper 头部解析，区别在尾部：`_NO_HDR` 只计算并保存输出的校验值（`state->crc`），不校验 trailer；`_NO_HDR_VER` 还会校验紧跟在 deflate 数据之后的 trailer（gzip 为 CRC32 与总长度，zlib 为 Adler32）。stateless 路径见 `isal_inflate_stateless` 末尾的 `switch (state->crc_flag)`；具体以目标版本头文件和源码为准。

常见返回码：

| 返回码 | 含义 |
|---|---|
| `ISAL_DECOMP_OK` (0) | 成功 |
| `ISAL_END_INPUT` (1) | 输入耗尽，尚未完成 |
| `ISAL_OUT_OVERFLOW` (2) | 输出空间不足 |
| `ISAL_NEED_DICT` (6) | 需要字典 |
| `ISAL_INVALID_BLOCK` (-1) | 非法 deflate block |
| `ISAL_INVALID_SYMBOL` (-2) | 非法 Huffman 符号 |
| `ISAL_INVALID_LOOKBACK` (-3) | 非法 lookback 距离 |
| `ISAL_INCORRECT_CHECKSUM` (-6) | gzip/zlib 校验和不匹配 |

## 2. 驱动状态机

核心驱动在 `igzip/igzip_inflate.c`：

| 函数 | 作用 |
|---|---|
| `isal_inflate_stateless` | 重置状态，按需读 gzip/zlib header，循环 block，最后校验并检查 trailer |
| `isal_inflate` | 流式解压本体（与 `isal_inflate_stateless` 并列的入口，上游没有单独的内部函数）；处理部分输入/输出、`tmp_out_buffer` 续做、header 状态和校验 |
| `read_header` | 解析 block header（stored/static/dynamic） |
| `read_header_stateful` | 流式 header 解析，支持分段输入 |
| `setup_static_header` | 安装 static Huffman 表 |
| `setup_dynamic_header` | 解析 dynamic header 并构建 Huffman 表 |
| `header_matches_pregen` / `setup_pregen_header` | 复用预生成 header/表 |
| `decode_next_lit_len` / `decode_next_dist` / `decode_next_header` | C 参考解码路径 |
| `make_inflate_huff_code_lit_len` / `make_inflate_huff_code_dist` / `make_inflate_huff_code_header` | 构建查找表 |
| `decode_literal_block` | type 0（stored）block 的拷贝与溢出处理 |
| `decode_huffman_code_block_stateless_base` | C 版 coded block 解码 |
| `update_checksum` | gzip 调 `crc32_gzip_refl`，zlib 调 Adler32 |
| `check_gzip_checksum` | 比较 gzip trailer 中的 CRC32 与 `total_out` |
| `check_zlib_checksum` | 比较 zlib Adler32 trailer |

`block_state` 的主要状态（`enum isal_block_state`）：`ISAL_BLOCK_NEW_HDR`、`ISAL_BLOCK_HDR`、`ISAL_BLOCK_TYPE0`、`ISAL_BLOCK_CODED`、`ISAL_BLOCK_INPUT_DONE`、`ISAL_BLOCK_FINISH`，以及 gzip header 分段状态（`ISAL_GZIP_EXTRA_LEN`、`ISAL_GZIP_NAME` 等）、`ISAL_ZLIB_DICT`、`ISAL_CHECKSUM_CHECK`。

### stateless 路径

1. 重置 `read_in`、`read_in_length`、`block_state`、`dict_length`、`bfinal`、`crc`、`total_out` 等。
2. 若 `crc_flag == ISAL_GZIP`，调用 `isal_read_gzip_header`；若 `ISAL_ZLIB`，调用 `isal_read_zlib_header` 并检查字典标志。
3. 循环：`ISAL_BLOCK_NEW_HDR` → `read_header`；`ISAL_BLOCK_TYPE0` → `decode_literal_block`；否则 → `decode_huffman_code_block_stateless`；直到 `ISAL_BLOCK_FINISH`。
4. 回退位缓冲中未消费的整字节，更新 checksum，验证 gzip/zlib trailer。

stateless 要求输出空间足够；输出不足会返回 `ISAL_OUT_OVERFLOW`，不是流式续做接口。

### 流式路径

1. `isal_inflate` 在状态机中处理分段输入/输出；coded block 先解码到 `tmp_out_buffer`，再按 `avail_out` 拷贝给调用方。
2. 记录 `tmp_out_valid`、`tmp_out_processed`；在输出不足/输入耗尽时保存状态，下次继续。
3. 结束时处理 `copy_overflow`、`write_overflow` 和 checksum；只有 `ISAL_BLOCK_INPUT_DONE` 且临时输出清空后才进入 `ISAL_BLOCK_FINISH` 并验证 trailer。
4. 流式路径多一次 `tmp_out_buffer` 拷贝，是独立于 Huffman 解码的热点；优化时要分开测量。

## 3. 解码实现与分派

### C base

- `decode_huffman_code_block_stateless_base`：C 参考解码器，处理 literal、length/distance、匹配拷贝、输出溢出和错误。
- `decode_literal_block`：type 0 stored block 的 `memcpy` 路径，处理 `type0_block_len`、输出不足和 block 状态。
- `byte_copy`：重叠匹配的逐字节拷贝；`look_back_dist > repeat_length` 时可用 `memcpy`。

### AArch64

| 角色 | 文件 |
|---|---|
| Huffman 解码汇编 | `igzip/aarch64/igzip_decode_huffman_code_block_aarch64.S` |
| 接口/多版本分派 | `igzip/aarch64/igzip_inflate_multibinary_arm64.S`、`igzip/aarch64/igzip_multibinary_aarch64_dispatcher.c` |
| 结构体偏移/常量 | `igzip/aarch64/data_struct_aarch64.h`、`lz0a_const_aarch64.h`、`huffman_aarch64.h`、`bitbuf2_aarch64.h`、`stdmac_aarch64.h` |
| 可选 SVE 变体 | 某些分支/本地实验会提供 `igzip_decode_huffman_code_block_sve.S` 或同源 SVE 宏；2.32.1 上游不一定存在 |

AArch64 分派逻辑通常检查 `HWCAP_CRC32` 选择汇编解码器，否则回退 base。若存在 SVE/SVE2 变体，额外要求 `HWCAP_SVE`、`HWCAP2_SVE2`，并最好校验 `PR_SVE_GET_VL`；不能假设固定 VL。可选构建开关可能是 `--enable-igzip-sve` / `ISAL_IGZIP_HAVE_SVE_DECODER`，以目标版本 `configure.ac` 为准。

### x86_64

| 角色 | 文件 |
|---|---|
| Huffman 解码汇编 | `igzip/igzip_decode_block_stateless.asm`、`igzip_decode_block_stateless_01.asm`、`igzip_decode_block_stateless_04.asm` |
| 多版本分派 | `igzip/igzip_inflate_multibinary.asm` |
| 结构体/宏 | `igzip/data_struct2.asm`、`huffman.asm`、`bitbuf2.asm`、`stdmac.asm` |

x86 分派按 CPUID 选择 SSE/AVX2 等版本；新增内核必须同步 multibinary 表和 Makefile/CMake。

## 4. Huffman 表

- 查找位宽：`ISAL_DECODE_LONG_BITS`（12）用于 literal/length，`ISAL_DECODE_SHORT_BITS`（10）用于 distance。
- `struct inflate_huff_code_large`：`short_code_lookup` 为 `1 << 12` 项，另有 `long_code_lookup`；`struct inflate_huff_code_small`：`short_code_lookup` 为 `1 << 10` 项。
- static header 使用预生成表：`igzip/static_inflate.h`、`igzip/hufftables_c.c`；dynamic header 由 `setup_dynamic_header` 和 `make_inflate_huff_code_*` 构建。
- header 复用：`header_matches_pregen`、`setup_pregen_header` 可避免重复构建相同表。
- 表构建成本在“很多小 block/重复 header”场景可能显著；长 block 场景主要成本在解码主循环。

## 5. 校验和连接点

- `update_checksum`：gzip 模式调用 `crc32_gzip_refl(state->crc, start_in, length)`；zlib 模式调用 Adler32。
- stateless 在循环结束后更新一次；streaming 在输出推进/结束时更新，范围是 `start_out` 到 `state->next_out`（`update_checksum(state, start_out, state->next_out - start_out)`）。
- `check_gzip_checksum`：gzip trailer 是 `crc | (total_out << 32)` 的 little-endian 8 字节；必须同时比较 CRC 和 `total_out`。
- `check_zlib_checksum`：比较 Adler32 trailer。
- stored block 的 `decode_literal_block` 同时发生拷贝和校验双遍，是融合候选；CRC 内核细节转 `kpbot-isa-l-crc32-optimization`。

## 6. 构建与源文件登记

- Autotools：`./autogen.sh && ./configure [options] && make -j`；`igzip/Makefile.am` 登记源文件、`check_tests`、`perf_tests`、`other_tests`。
- 常用测试目标：`igzip/igzip_rand_test`（`make check`）、`igzip/igzip_perf`、`igzip/igzip_inflate_test`、`igzip/igzip_file_perf`、`igzip/checksum32_funcs_test`、`igzip/igzip_wrapper_hdr_test`。
- `igzip_perf` 和 `igzip_inflate_test` 链接 zlib（`-lz`）；没有 zlib 时这些目标可能不可用。
- CMake：`cmake/igzip.cmake`；新增 `.S`/`.asm` 文件必须同步 autotools 与 CMake，否则会出现“源码存在但未编译/未分派”的假象。
- AArch64 需要 gas 和支持目标 `.arch` 的编译器；SVE/SVE2 文件还需工具链支持。

## 7. 版本锚点速查

| 版本/分支 | 需要额外确认的内容 |
|---|---|
| 上游 2.32.1 | C base + AArch64/x86 汇编解码器；SVE 变体不一定是上游内容 |
| 优化分支 | 可能改变热路径布局、拷贝策略、dist 解码、refill、SVE2 变体；先读 diff 和 `configure.ac` |
| 其他架构 | 可能只有 base；不要把 AArch64/x86 的汇编结论外推 |
