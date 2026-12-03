---
name: kpbot-isa-l-crc32-optimization
description: 面向 ISA-L CRC32（crc32_ieee / crc32_gzip_refl / crc32_iscsi 及 CRC32C）的性能优化能力，覆盖 x86_64 PCLMUL 与 AArch64 PMULL/CRC32/SVE2 多流折叠内核、运行时分派、逐长度选核、缓存冷热口径、基准矩阵与正确性门禁。用于分析 CRC32 源码与热点、设计/实现/验收 CRC32 优化候选、解释 GB/s 与 cycles/byte 差异；不负责 igzip inflate/deflate 流程优化、CRC16/CRC64 专属结论、磁盘/网络 I/O 调优或非 ISA-L CRC 实现。
---

# ISA-L CRC32 性能优化

ISA-L 的 CRC32 不是单一函数，而是一组语义不同、按 CPU 能力运行时分派的实现：`crc32_ieee`、`crc32_gzip_refl`（RFC 1952 / gzip 使用的反射 IEEE CRC32）和 `crc32_iscsi`（CRC32C / Castagnoli）。本 Skill 固化 CRC32 内核与分派层的通用优化方法，不把某一台机器、某一个 ISA-L 版本或某一个补丁的收益当成通用结论。

通用的实验公平性、ABBA 与统计口径见 `references/crc32-benchmark-and-validation.md`；功能/边界/并发/回退测试设计见同文件的正确性门禁一节。igzip 解压流程中的校验和调用点、stored block 与拷贝融合属于 `kpbot-isa-l-gzip-inflate-optimization`，但 CRC 内核本身仍归本 Skill。

## 触发场景

- 分析 `crc32_ieee`、`crc32_gzip_refl`、`crc32_iscsi` 的源码、调用链、分派和实际内核选择。
- 设计或实现 PCLMUL/PMULL 折叠、ARM CRC32/CRC32C 指令、SVE2/NEON/AVX2 多流 CRC 内核。
- 解释 CRC32 在不同长度、对齐、缓存冷热、并发流数下的 GB/s 与 cycles/byte 差异。
- 建立或复核 CRC32 冻结基线，运行 perf/正确性测试，判断候选是否值得继续。
- 规划逐长度选核、长度阈值、小包快路径、大块降流、分派缓存和 feature gate。
- 验收一个 CRC32 优化是否保持位级等价，并能与冻结基线复现对比。

## 不负责

- igzip inflate/deflate 的解压/压缩流程优化；转 `kpbot-isa-l-gzip-inflate-optimization`。
- CRC16/T10DIF、CRC64 的专属结论；方法可复用，但不得把 CRC32 证据直接外推。
- 磁盘 I/O、网络协议栈、存储栈或业务层吞吐调优。
- 非 ISA-L 的 CRC 实现（zlib、内核 crypto、语言运行时等）的选型或优化。
- 通过改变多项式、反射方向、初值/最终异或、校验和开关或 API 语义来换取性能。

## 资源路由

- API 语义、源码地图、x86/AArch64 分派、实现文件与构建开关 → `references/crc32-source-map.md`
- 冻结基线字段、构建/测试/性能工具、长度与缓存矩阵、正确性门禁、产物规范 → `references/crc32-benchmark-and-validation.md`
- 候选目录、适用条件、风险、验证方法和负向方向 → `references/crc32-optimization-candidates.md`
- CRC/igzip 历史优化案例及其适用边界（来源仓库未随本 Skill 迁入，属 `[unverified]` 历史证据，不可直接外推）→ `references/crc32-case-evidence.md`
- 两版本 CRC32 A/B（编译、ABBA、warm/cold、原始日志与汇总；用 `ldd` 确认两臂加载的 `libisal` 不同，否则报错）→ `scripts/bench_crc_ab.sh`
- 公共 API 微基准 C 源码，由 `scripts/bench_crc_ab.sh` 编译，也可单独构建 → `scripts/crc_bench.c`
- 对 raw 日志计算中位数、配对比值和几何平均（默认要求各版本轮次完全配对，否则非零退出；`--allow-unpaired` 仅告警）→ `scripts/summarize_crc.py`
- 需要跨项目公平比较、ABBA 或统计口径时 → `references/crc32-benchmark-and-validation.md` 的测量方法一节
- 需要功能/边界/并发/回退测试设计时 → `references/crc32-benchmark-and-validation.md` 的正确性门禁一节

脚本使用先看帮助：

```bash
bash scripts/bench_crc_ab.sh --help
python3 scripts/summarize_crc.py --help

# 最小样例：同构建 A/B 自检，ratio 应在 1.0 附近（受噪声影响）
bash scripts/bench_crc_ab.sh --baseline <isa-l-build> --candidate <isa-l-build> \
  --reps 1 --duration 1 --modes warm --sizes 4K --core <idle-cpu>
```

## 执行流程

1. **冻结身份与目标**：记录 ISA-L 版本/commit、目标架构、CPU 型号与 HWCAP/CPUID、编译器与 configure 选项、目标 API、调用长度分布、缓存冷热和并发模型。源码定位以文件、函数、宏为锚点；行号在目标检出上重新确认。
2. **读源码地图**：先确认目标 API 的语义和当前分派链，确认要改的是 base、PCLMUL/PMULL、CRC 指令、折叠内核还是分派层。不得把 `crc32_ieee` 与 `crc32_gzip_refl` 当成同一个校验和。
3. **先建正确性基线**：构建未修改版本，运行 CRC 单测和参考实现对拍；记录 `crc32_*_base`、参考实现和优化实现三者一致。正确性未通过前不做正式性能结论。
4. **先 profile 再改**：用 perf stat/record、cycles/byte、IPC、branch/cache 指标区分固定开销、主循环、尾部/对齐损失和分派开销；用符号或反汇编确认实际选中的内核，不能只看源码里的函数名。
5. **一次一个候选**：用编译开关或 feature macro 隔离，保留 base/旧路径可回退；不同时改多项式语义、分派和内核。优先验证收益上限最高的结构性问题（固定开销、依赖链、尾部、选核），再做指令级微调。
6. **过正确性门禁**：覆盖全长度、全对齐、多种 seed、分段链式调用、零长度和边界长度；对比 base、reference、zlib 等外部实现；验证无 feature CPU 的 fallback 和未定义指令风险。
7. **跑冻结基准矩阵**：对每个长度类别做 ABBA 配对、多轮取中位数，分别报告 warm/cold、短包/网络帧/存储页/大块；使用几何平均而不是只报峰值。原始日志、CSV、构建配置和 diff 一并保留。
8. **形成 verdict**：只有同时满足“位级正确、无类别回退、整体收益可复现、fallback 可用、证据完整”才标记 accepted；否则 rejected 或 inconclusive，并写明缺失证据。

## 硬门禁

- 不得改变多项式、反射方向、初值/最终异或约定、参数顺序或返回语义；`crc32_gzip_refl` 必须保持 RFC 1952 兼容。
- 不得通过关闭校验、降低数据覆盖、改变调用长度分布或混用 warm/cold 来制造收益。
- 任何 ISA 扩展都必须运行时分派并保留 base fallback；SVE 候选必须校验 VL，不能假设固定向量长度。
- 不得越界读写、依赖调用方缓冲区之外的 overread，或假设输入天然对齐；零长度、非对齐、跨页、最大长度都要覆盖。
- 一次实验只验证一个主要变量；候选必须有可关闭开关，并与同一构建下的冻结基线对比。
- 没有逐长度正确性和 ABBA 原始数据，不得宣称收益；微基准提升不能直接等同于业务收益。
- 不得把不同 CRC 语义、不同 ISA-L 版本、不同编译选项或不同机器的数字直接合并成一个加速比。

## 输出契约

输出至少包含：

1. **身份**：ISA-L 版本/commit、架构/CPU/ISA、编译器与构建选项、目标 API、数据分布与缓存口径。
2. **改动**：文件/函数级 diff 摘要、feature gate、分派条件、回退路径。
3. **正确性**：全长度/对齐/seed/分段/边界对拍结果，base/reference/外部实现一致性，fallback 验证。
4. **性能**：每个长度类别的基线/候选/比值，warm 与 cold 分开；几何平均、轮次、噪声和原始产物路径。
5. **判决**：accepted/rejected/inconclusive 及理由；风险、适用范围和后续实验建议。
6. **证据标记**：源码结论标 `[source]`，实验结论标 `[experiment]`，推断标 `[inference]`，未复测标 `[unverified]`。

## 停止条件

- 目标 API 的多项式/反射/初值语义不明确，或与调用方约定不一致。
- 正确性对拍失败，或只覆盖了部分长度/对齐/seed。
- 无法确认实际执行的是预期内核，或分派在目标 CPU 上不可用/无 fallback。
- 候选只在单一长度或单一数据集上有收益，其他类别明显回退。
- 缺少原始日志、构建身份或可复现命令。
- 候选依赖未门控的 ISA 扩展、越界访问或改变校验语义。
