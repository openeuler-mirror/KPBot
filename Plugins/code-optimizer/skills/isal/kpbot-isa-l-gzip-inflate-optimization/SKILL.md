---
name: kpbot-isa-l-gzip-inflate-optimization
description: 面向 ISA-L igzip inflate（gzip/zlib/raw deflate 解压）的性能优化能力，覆盖 isal_inflate / isal_inflate_stateless 状态机、Huffman 解码（C/AArch64/x86 汇编）、stored block、匹配拷贝、CRC32/Adler32 校验、流式缓冲与运行时分派；包含基准语料矩阵、ABBA 口径和逐字节正确性门禁。用于分析解压热点、设计/实现/验收 inflate 优化候选、解释 MB/s 与 cycles/byte 差异；不负责 deflate 压缩优化、CRC32 独立内核优化（转 kpbot-isa-l-crc32-optimization）、gzip 文件工具或非 ISA-L 解压库。
---

# ISA-L gzip inflate 性能优化

ISA-L 的 igzip 解压由 C 状态机加架构相关 Huffman 解码汇编组成，支持 gzip、zlib 和 raw deflate。性能高度依赖数据形态：字面量/短匹配、长匹配、短距离重复、stored block、校验和开关和流式缓冲都会改变热点。本 Skill 固化 inflate 流程的通用优化方法，不把某一个语料、某一台机器或某一个分支的收益当成通用结论。

通用实验公平性、ABBA 和统计口径见 `references/inflate-benchmark-and-validation.md`；功能/边界/并发/回退测试设计见同文件的正确性门禁一节。CRC32 内核本身的优化（PCLMUL/PMULL/CRC 指令/多流折叠）归 `kpbot-isa-l-crc32-optimization`；本 Skill 只负责 inflate 中的调用点、拷贝/校验融合和端到端影响。

## 触发场景

- 分析 `isal_inflate`、`isal_inflate_stateless`、`read_header`、`decode_literal_block`、`decode_huffman_code_block_stateless` 的调用链和状态机。
- 优化 AArch64/x86 Huffman 解码、匹配拷贝、stored block、bit reservoir、流式缓冲和运行时分派。
- 解释不同语料（文本/HTML/XML、二进制、图片、高压缩/不可压缩、长匹配/短匹配）下的 MB/s、IPC、branch miss 和前端停顿差异。
- 建立或复核 igzip inflate 冻结基线，运行 `igzip_perf`、`igzip_rand_test`、`igzip_inflate_test`、fuzz。
- 设计 SVE/NEON/AVX2 inflate 内核或拷贝+校验融合，并验证 feature gate、VL 和 fallback。
- 验收一个 inflate 优化是否保持逐字节输出和 gzip/zlib 校验和不变。

## 不负责

- deflate/压缩侧优化（`isal_deflate`、igzip 压缩、压缩级别/策略）。
- 独立 CRC32 内核优化；转 `kpbot-isa-l-crc32-optimization`。Adler32 独立内核优化不在本 Skill 范围，需要时按相同方法单独建立基线。
- gzip 命令行工具、容器格式转换、归档工具或非 ISA-L 解压库（zlib/miniz/硬件解压）的选型。
- 通过改变压缩输入、压缩级别、wrapper、校验和开关或错误处理来换取性能。
- 通用磁盘/网络 I/O 调优；这些不是 inflate 内核收益。

## 资源路由

- 公共 API、inflate 状态机、Huffman/拷贝/校验源码地图、AArch64/x86 分派与构建开关 → `references/inflate-architecture-and-source.md`
- 冻结字段、语料矩阵、构建/工具/ABBA/正确性门禁、产物规范 → `references/inflate-benchmark-and-validation.md`
- 候选目录、数据形态依赖、风险、负向方向 → `references/inflate-optimization-candidates.md`
- igzip inflate AArch64 历史优化案例及适用边界（来源仓库未随本 Skill 迁入，属 `[unverified]` 历史证据，不可直接外推）→ `references/inflate-case-evidence.md`
- 两版本单流 A/B（编译检查、ABBA、逐文件原始日志与汇总；输出含 `Error` 或无速率行的运行记为失败并以非零退出；每次运行保留实际压缩出的字节流，两臂压缩流不一致即退出 4）→ `scripts/bench_inflate_ab.sh`
- 对单流 raw 日志计算中位数、配对比值、按语料/总体几何平均（`err≠0` 的行不计入统计；默认要求各版本轮次完全配对，否则非零退出，`--allow-unpaired` 仅告警）→ `scripts/summarize_inflate.py`
- 多流聚合吞吐（N 进程绑不同物理核，CPU 列表须存在、不重复、在亲和性范围内且不含同一物理核的 SMT 兄弟；逐个 `wait` 每个 worker 并记录退出码，聚合吞吐按计时窗交集（共同窗口）计算、共同窗口覆盖不足 80% 即判失败；汇总含聚合、每流、相对单流的扩展效率，`env.txt` 记录各核当前频率；两臂压缩流不一致即退出 4）→ `scripts/bench_inflate_multistream.sh`
- 两个 inflate 驱动共用的前置检查（定位 `igzip_perf`/`libisal.so`、校验两臂加载的库不同、校验 `--igzip-args` 只含一个模式且不含 `-c`/`-i`/`-o`、压缩流哈希与一致性检查、CPU 列表校验；由驱动 `source`，不单独运行）→ `scripts/bench_common.sh`
- RFC 1951 距离 base/extra-bit 公式与可选汇编表对拍（只识别 `dist_scalar_lookup:` 下每项 4 字节 `.byte`、共 30 项的布局；文件不可读、无该标签或布局无法识别时退出 2，不算通过；布局与退出码见 `references/inflate-benchmark-and-validation.md` §3.5）→ `scripts/verify_dist_formula.py`
- 需要跨项目公平比较、ABBA 或统计口径时 → `references/inflate-benchmark-and-validation.md` 的测量方法一节
- 需要功能/边界/并发/回退测试设计时 → `references/inflate-benchmark-and-validation.md` 的正确性门禁一节

脚本使用先看帮助：

```bash
bash scripts/bench_inflate_ab.sh --help
bash scripts/bench_inflate_multistream.sh --help
python3 scripts/summarize_inflate.py --help
python3 scripts/verify_dist_formula.py --help

# 最小样例：同构建 A/B 自检，ratio 应在 1.0 附近（受噪声影响）
bash scripts/bench_inflate_ab.sh --baseline <isa-l-build> --candidate <isa-l-build> \
  --reps 1 --duration 1 --core <idle-cpu> <input-file>
python3 scripts/verify_dist_formula.py
```

## 执行流程

1. **冻结输入与构建**：记录 ISA-L 版本/commit、编译器/选项、架构与 ISA（CRC32/PMULL/SVE/SVE2 及 VL）、压缩文件哈希、压缩工具与级别、解压后参考哈希、wrapper（gzip/zlib/raw）、stateless/stateful、输出缓冲和分块调度。
2. **读源码地图**：确认走的是 C base 还是架构汇编解码器、stateless 还是 streaming、当前 block 类型（stored/static/dynamic）、校验和是否开启。不要只看 `isal_inflate` 入口就假设热点在 Huffman 解码。
3. **先建正确性基线**：未修改版本必须逐字节解压正确、校验和通过、`total_out` 正确；记录参考输出和错误路径行为。正确性未通过前不做正式性能结论。
4. **分层 profile**：用 perf stat/record 区分 header、Huffman 解码、匹配拷贝、stored block 拷贝、校验和、流式 buffer 拷贝和分派；用符号/反汇编确认实际执行的解码器与拷贝路径。
5. **一次一个候选**：用编译开关或 feature macro 隔离，保留旧路径；不同时改解码表、拷贝策略、校验融合和分派。优先做数据形态上收益面最大的结构性问题（热路径布局、拷贝、refill、校验双遍）。
6. **过正确性门禁**：覆盖所有 block 类型、重叠/非重叠匹配、短距离、输出溢出、输入截断、非法符号、状态重置、字典、gzip 可选头、流式随机分块；逐字节对拍并校验 gzip/zlib 校验和。
7. **跑冻结语料矩阵**：同一批压缩文件、同一构建、ABBA、多轮中位数；按语料类别报告几何平均，同时报告字面量型、匹配型、长匹配、极端重复数据。不得只报总平均或最好文件。
8. **形成 verdict**：只有“逐字节正确、校验和正确、无类别显著回退、整体收益可复现、fallback 可用、证据完整”才标记 accepted；否则 rejected 或 inconclusive。

## 硬门禁

- 解压输出必须逐字节一致，gzip CRC32/zlib Adler32 必须验证通过，`total_out` 必须正确；不得跳过或弱化校验。
- 不得改变压缩输入、压缩级别、wrapper、stateless/stateful 语义、错误码或缓冲区所有权约定。
- stored block、匹配拷贝和融合路径不得写出 `avail_out` 之外；lookback 距离、重叠拷贝和输出溢出必须保持原语义。
- 任何 ISA 扩展必须 HWCAP/CPUID 门控并保留 base/旧路径；SVE 候选必须校验 VL，不能假设固定向量长度。
- 一次实验只验证一个主要变量；候选必须有可关闭开关，并与同一构建下的冻结基线对比。
- 不得把 zlib inflate 与 ISA-L inflate 的数字混为一个实现；不得把 stateless 与 stateful、warm 与 cold、不同压缩级别或不同语料合并成单一加速比。
- 没有逐字节正确性和 ABBA 原始数据，不得宣称收益；单个语料或单个文件的提升不能外推。
- 数据形态依赖必须如实报告；允许在明确边界内出现个别回退，但不能隐藏。

## 输出契约

输出至少包含：

1. **身份**：ISA-L 版本/commit、架构/ISA/VL、编译器与选项、压缩文件哈希/级别/工具、wrapper、模式（stateless/stateful）、缓冲区与分块。
2. **改动**：文件/函数级 diff 摘要、feature gate、分派条件、回退路径、实际执行内核证据。
3. **正确性**：逐字节对拍、校验和、`total_out`、block 类型、边界/错误/随机分块/字典/fuzz 结果。
4. **性能**：按语料类别的基线/候选/比值，字面量型/匹配型/长匹配/极端数据分开；几何平均、轮次、噪声和原始产物路径；必要时附 IPC/branch/front-end 指标。
5. **判决**：accepted/rejected/inconclusive 及理由；适用范围、数据形态边界和后续实验建议。
6. **证据标记**：源码结论标 `[source]`，实验结论标 `[experiment]`，推断标 `[inference]`，未复测标 `[unverified]`。

## 停止条件

- 解压输出或校验和不一致，或只验证了部分 block 类型/分块方式。
- 无法确认实际执行的解码器/拷贝路径，或目标 CPU 上 ISA 扩展未门控/无 fallback。
- 候选只在单一语料或单一文件上有收益，其他类别明显回退。
- 候选依赖跳过校验、改变压缩输入、越界写或改变错误语义。
- 缺少原始日志、压缩文件身份或可复现命令。
