---
name: zipnn-compression-optimization
description: >
  工作场景：在鲲鹏/ARM CPU（含 x86 跨架构复测）上优化 ZipNN 无损压缩库的 C 扩展热路径——
  `csrc/zipnn_core.c` 的 pthread 分块 worker、dtype 字节分组与位重排（BF16/FP16/FP32/FP8）、
  vendored FiniteStateEntropy 的 `HUF_compress`/`HUF_decompress` 调用边界，以及 Python 侧
  dtype 分派与 header 协议。核心能力：解压单点热点归因（HUF DTable 位级状态机）、TMA 访存
  分层（压缩偏 L3/直方图、解压偏 L1/DTable）、冗余拷贝与分配消除（恒等 split 惰性化、
  解码直写结果缓冲）、缓冲所有权不变量核对、FP8 单流路径特化、无损逐字节门禁。
  不适用：GPU 压缩路径、以压缩率为目标的格式或算法重设计、非 ZipNN 项目。
---

# ZipNN 无损压缩热路径优化

当目标是获得可合入 ZipNN、压缩率不变、往返逐字节一致且跨架构可复现的吞吐提升时，使用本 Skill。优化对象覆盖四层：Python 分派层（`zipnn/zipnn.py`）、C 扩展 worker 层（`csrc/zipnn_core.c`）、dtype 分组层（`csrc/data_manipulation_dtype{16,32}.c`）、vendored 熵内核边界（`include/FiniteStateEntropy/lib/huf_*.c`）。本 Skill 沉淀的是一轮真实优化（FP8 KV Cache 路径：压缩 +11~23%、解压 +7~21%，均对均值基线，压缩率与逐字节一致性不变）提炼的可迁移方法；所有收益数字、门限阈值、热点占比都必须在目标机器与目标数据分布上重新测量。

## When to use

满足以下任一条件时进入本 Skill 流程：

1. **解压吞吐是目标且 `HUF_decompress*` 占主导**：perf 采样显示位级 Huffman 解码单点占比 40% 以上，需要判断收益空间在表结构、双符号解码还是外层拷贝。
2. **dtype 分组/重组层出现非计算热点**：`split_bytearray_dtype*`、`combine_buffers_dtype*`、`revert_all_floats_dtype*` 占比可观，或存在恒等拷贝、多余 malloc。
3. **FP8（E4M3/E5M2）路径需要特化**：`numBuf == 1` 单字节流与 BF16/FP32 的多流路径成本结构不同，需要独立的杠杆与门禁。
4. **小载荷/低时延场景**：单次调用只有几 KB，端到端时延被 Python 层与 pthread 创建/join 的固定成本主导，内核优化无效。
5. **需要把已验证优化跨架构移植或复测**：aarch64 与 x86 的收益归属需要重新分层，或需要判断某项收益是否只是测量噪声。

不适用的情况：

- 只要求诊断或报告：保持只读，不自动修改源码。
- 目标是提升压缩率：那是 dtype 分组策略与熵 codec 选型问题（见 `references/history-lessons.md` 的分流负结果），不是本 Skill 的热路径调优。
- 热点落在 vendored 熵内核内部且不接受改第三方代码：先确认可合入边界，否则只能优化调用侧。
- 没有代表性数据或无损参考：先补齐（真实 dtype 分布的张量 + 逐字节 round-trip 门禁），不能凭合成随机数据宣称优化成功。

## Core findings

Core findings 只记录性能为什么变化、收益属于哪一层以及结论的适用边界。

1. **解压有单点热点，压缩没有——这决定了跨机敏感度。** 实测 BF16 解压 `HUF_decompress4X2_usingDTable_internal` 占 60.4% + `combine_buffers_dtype16` 20.3% + 内核页清零 9.4%；FP32 解压为 44.1% + `revert_all_floats_dtype32` 16.7% + `combine_buffers_dtype32` 14.3%；而压缩侧无单点（`HIST_count_parallel` 3.0%、`HUF_compress1X_usingCTable` 2.7%、Python 解释器 8.8%）。推论已被三机复测证实：解压带宽随 CPU 代际逐档上升，档差 +14%~+55%（BF16 +33%/+36%、FP32 +31%/+55%、FP8 E4M3 +27%/+35%、E5M2 +14%/+34%，均为 aarch64→Zen4→Zen5 相邻两档），而压缩带宽前两台几乎持平（574/577/874 MB/s）。**单点热点占比越高，微架构差异被放大越明显**；无单点热点的路径不要期待换硬件或指令级优化带来阶梯式收益。

2. **数据熵决定 HUF 占比与绝对带宽，同库同机可差 1.4 倍。** BF16 尾数流接近随机（≈8 bit/符号）→ 解码表大、位循环吞吐低、HUF 占 60%、解压 2.46 GB/s；FP32 的指数字节流低熵（码长短，部分 chunk 直接 `type=0` 跳过解码）→ HUF 降到 44%、解压 3.52 GB/s。优化前必须先测目标 dtype 的每流熵，否则会把"数据不可压"误判为"代码慢"。

3. **TMA 分层：压缩偏 L3，解压偏 L1，DRAM 恒为 0。** 鲲鹏 920G 单核实测（512MB BF16、`threads=1`、multi-catch 无计数器复用）：两场景均 Back-End Bound（压缩 54.6% / 解压 58.2%），Memory Bound 主导（59.1% / 64.6%），IPC 2.64 / 2.58，Retiring 仅 ~33%。压缩 L3 Bound 22.8% 且 **L2D miss rate 35.5%**（直方图多遍扫描 + CTable 大表）；解压 **L1 Bound 40.8%**（DTable 逐符号查表在依赖链上）。DRAM Bound = 0 说明工作集全被 L3 覆盖——分块换页、NUMA 绑定、预取到更远层级都无的放矢。

4. **L1 Bound 高而 L1D miss rate 低（3.07%）不矛盾，判据错了会做无用功。** 该项由 `memstall_anyload - memstall_L1miss` 得出，含义是 load 侧在 L1 内的等待与依赖，不是容量缺失。此时正确方向是缩短依赖链上的查表节点数（双符号解码、表项紧凑化），而不是加预取或扩大分块。同理 DTLB 0.09% 排除 TLB 问题。

5. **ILP 受限与访存延迟同源，不需要独立的 ILP 类优化。** 0 端口非串行化停顿 压缩 24.97% / 解压 20.82%，Rob_stall 解压 7.13% vs 压缩 2.36%，FDIV/DIV/FSU ≈ 0——全部指向"访存延迟沿依赖链放大"，与 Memory Bound 是同一问题的两个投影。

6. **小占比项在计数器复用采集下不可信，必须分组复采后才能作为方向依据。** 同一负载单趟采 90+ 事件时解压 Bad Speculation 报 2.82%（误预测 1.97%，约为压缩 3.7 倍），改为 16 组 × 6 事件 multi-catch 后降到 1.27%（误预测 0.86%）。一级指标两次差 <1.5pp，但 <3% 的小项方向被复用噪声改写。**任何"分支消除"类候选立项前，先用无复用采集复核该项占比。**

7. **`numBuf == 1`（FP8）路径存在纯冗余的恒等拷贝。** `split_bytearray_dtype8` 在 `bytes_mode == 10` 下做的是 `malloc(len)` + 逐字节原样复制，没有任何重排。消除方式是把 split 缓冲置 NULL、让 `HUF_compress` 直接从原始 bytearray 读取。实测 E4M3 压缩 407.2 → 492.2~501.7 MB/s（+21~23%）、E5M2 453.8 → 505.9~511.0 MB/s（+11~13%），压缩率不变。

8. **解压侧的对称杠杆是解码直写结果缓冲。** `numBuf == 1` 时 `HUF_decompress` 可直接写入 `resultBuf + origChunkSize * chunk`，省掉一次 malloc 与一次整块 memcpy 的 combine 步。实测 E4M3 解压 590.9(均) → 710.4~716.4 MB/s（+20~21%；对峰值基线 595.2 为 +19~20%）、E5M2 804.5(均) → 858.2~864.0 MB/s（+7%；对峰值基线 810.4 为 +6~7%）。

9. **缓冲所有权不变量是这类融合的真正门禁，破坏它的表现是随机崩溃而非编译错误。** 直写/惰性化改动必须同时处理三处：标记位（`freeDeCompressedDataPtr = 0`，防止 free 掉 Python 拥有的缓冲）、错误路径的 free 条件（仅在 malloc 过时 free）、以及"某类缓冲恒为 malloc 所有"的下游假设（`copy_compressed_data_interleaved` 会 free 每个 `compressedData`，因此惰性路径在 `type=0` 分支必须把原始数据 memcpy 进预分配缓冲）。代码骨架见 [verified-levers.md](references/verified-levers.md)。

10. **小载荷下线程机制成本主导，内核优化无效。** 4736B 原始 / 4134B 压缩流的解压热态 p50 = 27.7 µs，非重叠分解为 Python 层 5.2 + C 层固定成本 17.6（尺寸曲线截距，其中 pthread create+join 独立微基准 ≈13.1）+ C 层尺寸相关项 ≈5.7（斜率 1417 ns/KB × 4.04 KB，HUF 解码在其中）；三项和 28.5 与实测差约 3%，属单点测量与曲线拟合的口径差。注意 HUF 解码不是独立第四项，且 create+join 的墙钟包含子线程解码时间，`13.1 + 解码` 会重复计数。`threads=1` 也付满线程创建成本；input-cold +25 µs、all-cold +59 µs。固定成本占端到端 ≈64%，杠杆是去线程化/线程池/批量合并，不是指令削减。

11. **FP8 绝对带宽低于 BF16 是结构性的，不是实现缺陷。** `numBuf = 1` 只有单个 256 符号字节流、码长接近 8 bit、压缩率仅 1.17x(E4M3)/1.35x(E5M2)。E5M2 解压比 E4M3 快 22~36%（熵更低 → 码更短 → DTable 更小），而压缩侧差距小得多（+11%/+4%/+3%，由同表原始值 453.8/407.2、446.4/429.6、697.2/676.4 复算）——**解压对熵与表结构敏感，压缩不敏感**，两侧要分别定目标。

12. **无损门禁是四项，缺一不可。** 压缩率不变、往返逐字节一致、dtype 还原正确（FP8 需 `view(torch.float8_*)` 后比对）、全量测试通过且零新增告警。任何"数值等价但字节不同"都是格式变更，需按 header 版本演进单独处理，不得混入性能提交。

## Methodology

按以下 6 步执行，每步有明确产物；证据足以决定下一项修改即停止探索。

1. **冻结目标与门禁。** 确定 dtype、数据来源与每流熵/Top-k 统计、`threads` 与绑核口径、基线吞吐与压缩率、门禁四项。产物：工作负载清单与基线记录。
2. **审计测量口径。** `taskset -c <物理核>` 与 `threads=1` 必须同时约束（只绑核不改线程数会让 16 个 worker 挤在一个核上）；记录该机噪声带（实测 aarch64 单核历史波动可达 ±15%，x86 服务器 ±0.1~0.3%）；同批多轮取 min/median/max。产物：可信基线 + 噪声带 + 可判定收益下限。
3. **两层画像归因。** perf record 定单点热点占比（有无单点决定跨机敏感度与收益上界），TMA 定访存层级（L1/L2/L3/DRAM）；小占比项用无复用分组采集复核。产物：热点表 + 瓶颈层级判定 + 明确排除的方向。
4. **按层生成候选并排序。** 分组层：恒等拷贝消除、多余 malloc 消除；worker 层：解码直写结果缓冲、分配下沉/复用；熵内核层：表布局紧凑化、双符号解码、直方图分块归并（需先确认可合入边界）；Python-C 边界：小载荷去线程化。每个候选写明机制假设、启用门、预期观测变化。产物：候选排名与可证伪假设。
5. **最小实现与所有权门禁。** 每项特例快路径配启用门（`numBuf`/`bytes_mode`）与原路径回退；显式写出缓冲所有权与错误路径 free 条件；不改变输出位流与 header 布局。产物：补丁 + 门禁条件清单。
6. **验证、跨架构复测与分层归因。** 门禁四项全过 → 同轮交错 A/B（收益必须超噪声带，否则标为不可判定）→ 需要可移植性结论时在其他架构复测 → 分层归因（内核收益 / 框架收益 / 测量口径收益分开）。产物：对比数据、适用边界、剩余空间诚实评估。

## Hot-path checklist

### 解压热路径

1. 先确认 `HUF_decompress*` 占比：>40% 才有内核级优化空间；<20% 时收益在外层拷贝与重组。
2. `numBuf == 1` 优先做直写融合（省 malloc + 省整块 memcpy），`numBuf == 2/4` 的 `combine_buffers_dtype*` 是独立杠杆，需评估能否与解码交织。
3. L1 Bound 高 + L1D miss 低 → 缩短依赖链（X2 双符号解码、热表项紧凑进 64KB L1D），不要加预取。
4. 内核页清零占比可观（实测 BF16 解压 9.4%）时，检查输出缓冲是否每次新分配；复用或让 Python 侧持有可消除清零。
5. 错误路径与 `type=0`（未压缩 chunk）分支必须与快路径同样正确，`type=0` 直接指向压缩流、不得进入直写分支。

### 压缩热路径

1. 无单点热点是常态：先做整链开销盘点（直方图趟数、建表、拷贝、Python 边界），不要指望单函数指令优化。
2. L2D miss rate >30% 时优先直方图子块化（每 32~64KB 局部直方图再归并，局部表驻 L1）与 CTable 按符号热度重排。
3. `HUF_compress` 返回后的阈值判定决定 `type=1/0`；改动该判定会改变输出位流，属格式变更。
4. 惰性 split 后，`type=0` 分支必须保持"输出缓冲恒为 malloc 所有"，否则下游 free 会崩。

### dtype 分组 / 位重排层

1. 先读 `bytes_mode` 语义再动手：`10` 是恒等拷贝（可惰性化），`220` 等是真实字节分组（不可省）。
2. `reorder_all_floats_*` / `revert_all_floats_*` 是位重排对，改动一侧必须同步另一侧，否则 round-trip 失败。
3. FP8 chunk 上限为 `min(128KB, compression_chunk)`（Huffman 缓冲限制），任何分块假设不得超过该值。

### Python ↔ C 边界

1. 小载荷先测固定成本分解（Python 层 / C 固定 / 内核），pthread create+join 可达 13 µs 量级。
2. `PyMethodDef` 数组必须以 `{NULL, NULL, 0, NULL}` 结尾——缺失时在 aarch64 上表现为 import 段错误而 x86 可能侥幸不暴露，见 [capi-portability-pitfalls.md](references/capi-portability-pitfalls.md)。
3. 零拷贝返回（`PyBytes_FromStringAndSize(NULL, n)` / `PyByteArray_FromStringAndSize`）意味着 C 侧直接写 Python 缓冲，所有权归 Python，C 侧不得 free。

## Anti-patterns

| # | 反模式 | 为什么错 | 正确做法 |
|---|--------|---------|---------|
| 1 | 只绑核不改 `threads` | 16 个 worker 挤一个核，数据不可解释 | `taskset -c N` + `threads=1` 双约束 |
| 2 | 在压缩侧找单点热点 | 压缩开销摊在建表/统计/边界，实测无单点 | 整链盘点 + TMA 定层级 |
| 3 | 看到 L1 Bound 高就加预取 | L1D miss 仅 3%，是依赖链等待不是容量缺失 | 缩短查表依赖链 / 表紧凑化 |
| 4 | 用单趟复用采集的小占比项立方向 | Bad Speculation 实测被复用噪声从 0.86% 抬到 1.97% | 分组 multi-catch 复核后再立项 |
| 5 | DRAM Bound = 0 仍做分块/NUMA 绑定 | 工作集全在 L3 内，无远端访问可消 | 把预算投向 L1/L2 表结构 |
| 6 | 直写融合不改 free 标记 | free 掉 Python 拥有的缓冲 → 随机崩溃 | `freeDeCompressedDataPtr = 0` + 错误路径条件 free |
| 7 | 惰性 split 后 `type=0` 直接指向原始缓冲 | 破坏"输出恒 malloc 所有"的下游 free 假设 | memcpy 进预分配缓冲，保持所有权不变量 |
| 8 | 特例快路径不设启用门 | `bytes_mode != 10` 时静默丢数据 | 按 `numBuf`/`bytes_mode` 门控 + 原路径回退 |
| 9 | 用 BF16 的结论推 FP8 | 单流 vs 多流、熵与表大小都不同 | 每个 dtype 独立画像与基线 |
| 10 | 把 +6% 收益在 ±15% 噪声机上宣布成功 | 不可判定 | 同轮交错 A/B 或换低噪声机复测 |
| 11 | 把 harness/口径修复收益计入内核优化 | 归因错误，无法跨场景复现 | 分层归因，单独记录 |
| 12 | 改阈值判定或 header 布局来提升压缩率并混入性能提交 | 输出位流变化 = 格式变更 | 单列格式版本演进 |
| 13 | 照搬论文/其他数据集的分流方案 | 收益是数据分布的函数（KV cache 上实测负收益） | 目标分布实测后再选型 |
| 14 | 丢弃负结果记录 | 后续在死路上重复投入 | 负结果连同证据入档 |

## 与其他技能配合

- 基线冻结、绑核与噪声口径、多轮/多机复测、数据准备：使用 `zipnn-bench-protocol`（若已安装）；未安装时按本 Skill Methodology 第 1~2 步自行建立口径。
- TMA 采集与解释：`topdown-analysis-advisor`（app-tuner）；指令级时延与缓存层级：`arm-spe-analysis`。
- 完整流水线编排（gather → analyze → decide → apply → verify → review）：由 `kpbot-code-optimizer` / `kpbot-code-optimizer-workflow` 驱动，本 Skill 作为 ZipNN 领域知识源被其加载。
- 通用优化技术细节：`special-case-optimization`（快路径门控）、`operation-fusion`（解码与重组融合）、`memory-access-optimization`（表布局）、`allocation-path-optimization`（分配消除）、`hot-path-overhead-elimination`（边界机制开销）、`verify-optimization`（验证协议）、`adversarial-review`（对抗审核）。

### 路由现状（已知缺口）

本 Skill **尚未接入** `kpbot-code-optimizer` 的场景路由表，因此：

- **可达路径**：按 frontmatter description 直接发现并加载（`zipnn`、`zipnn_core`、FP8/BF16 压缩等词命中本 Skill 的「工作场景」），或由用户显式指定。这条路径工作正常。
- **不可达路径**：经统一入口的场景路由。路由表第 9 行把「压缩、huffman、fse、熵编码、熵解码、codec 内核、压缩内核」列为 `openzl-compression-tuning` 的输入关键词，而路由流程是「Step 1 关键词命中即成候选，Step 2 源码探测仅在无候选时执行」——所以「优化 ZipNN 的 FP8 KV Cache 压缩吞吐」这类请求会先命中第 9 行被接管到 OpenZL 专项 Skill；同时 ZipNN 的源码指纹（`csrc/zipnn_core.c`、`include/FiniteStateEntropy/`）不在表中。
- **规避办法（路由补齐前）**：请求里显式带上 `zipnn` 或 `csrc/zipnn_core.c`，或直接指名本 Skill；若已被路由到 OpenZL，其 description 的「不适用：非 OpenZL 项目」应促使其退回。
- **待补的改动**（按 `docs/STANDARDS.md` 的「领域分组」纪律，路由表属共享行，另开 PR 以免与并行 PR 冲突）：在 `skills/kpbot-code-optimizer/SKILL.md`、`skills/kpbot-code-optimizer-workflow/SKILL.md`、`opencode/kpbot-code-optimizer/SKILL.md`、`opencode/kpbot-code-optimizer-workflow/SKILL.md`、`dsh/kpbot-code-optimizer/SKILL.md` 五处路由表新增 ZipNN 场景行（关键词 `zipnn`、`zipnn_core`、FP8 KV Cache 压缩、BF16 分块压缩；源码指纹 `csrc/zipnn_core.c`、`csrc/data_manipulation_dtype*.c`、`include/FiniteStateEntropy/`），并把第 9 行 OpenZL 的关键词收窄为 openzl 专有词（`openzl`、`ZS_Huf`、`unitBench`、codec 内核），避免两套压缩专项互抢路由。

## References

- [architecture-map.md](references/architecture-map.md) — 四层代码路径速查、dtype → `num_buf`/`byte_reorder` 分派表、pthread 动态认领线程模型、vendored 熵内核与自有代码的边界。
- [hotspot-attribution.md](references/hotspot-attribution.md) — perf 单点热点表、鲲鹏 920G TMA 完整数值（两次采集口径对照）、判据链与明确排除的方向。
- [verified-levers.md](references/verified-levers.md) — 两个已验证杠杆的代码骨架、启用门、所有权不变量、错误路径处理与实测收益。
- [capi-portability-pitfalls.md](references/capi-portability-pitfalls.md) — CPython C-API 与跨架构可移植性陷阱：`PyMethodDef` 哨兵缺失的 aarch64 段错误、命名空间包遮蔽、小载荷固定成本分解方法。
- [history-lessons.md](references/history-lessons.md) — FP8 一轮优化的决策链与证据链、负结果清单（指数/尾数分流复现）、跨架构数据、剩余空间评估与可迁移检查单。
