# igzip inflate 案例证据与适用边界

本文件记录一个 ISA-L igzip AArch64 inflate 优化历史案例，用来说明哪些结构性问题真实出现过。案例来自提交者此前的内部项目，本仓库不含其代码、提交与设计文档；文中所有数字都是无法在此复现的 `[unverified]` 历史证据，绑定当时的版本、机器、压缩输入和口径，不是通用规律，换版本/机器/语料必须重新测量。

> 证据级别：§1 的身份信息与 §2–§4 的全部数字、机制细节均为 `[unverified]` 历史证据，只用于提出假设和设计验证；§5、§6 的边界与规律是由该案例归纳的 `[inference]`。

## 1. 案例身份

- 来源：提交者此前内部项目的 ISA-L igzip inflate 优化分支。
- 设计文档：该分支内的补丁设计文档（未随本 Skill 迁入）。
- 提交链：4 个串行提交，下文按第 1–4 步称呼。
- 改动范围：`igzip/aarch64/igzip_decode_huffman_code_block_aarch64.S`（单文件，约 +225/−103）。
- 基线：该内部项目 master 当时的状态（ISA-L 侧已含一轮既有优化，非 vanilla）；另与 vanilla ISA-L 2.32.1 做量级对照。
- 机器：某鲲鹏 AArch64 服务器，192 逻辑核，2.3 GHz，NEON；背景负载约 7~11%。
- 语料：8 类 57 文件（artificial、calgary、canterbury、large、miscellaneous、neuro、silesia、snappy）。
- 口径：`igzip_perf -l 1 -t -d 0 -i 2 <file>`（ISA-L level-1 压缩 + ISA-L stateless inflate）；ABBA 交替、每档 3 轮、中位数、跨文件几何平均；单线程单流、`taskset` 绑核、同核前后对比；比率为准，绝对 MB/s 跨会话仅作参照。

## 2. 四个提交的机制

| # | 优化 | 机理 |
|---|---|---|
| 1 | 长度分档单发拷贝 1..256B + 打包字面量批量写 | 非重叠匹配一次向量 store 过写；`sym_count` 2/3 纯字面量用 16/32 位一次写 |
| 2 | 热路径落穿布局（11 处冷块移线外） | 冷块（未停驻加载、长码、refill、溢出钳制）集中到函数尾部，热路径直线落穿，减少 taken 分支 |
| 3 | dist 解码 ALU 化（去表加载） | `dist_start/extra-bit count` 纯 ALU 计算，去掉关键链上的 L1 加载；30 个 RFC 1951 距离符号穷举验证 |
| 4 | refill 与 dist ALU 指令数削减 | refill 4→3 条、dist ALU 15→13 条（链深不变） |

这些改动的共同点：不是换算法，而是减少分支、固定开销、关键链访存和指令数。

## 3. 报告结果（以下数字均为 `[unverified]` 历史证据）

- 相对该基线（已含既有优化的 master）：57 文件几何平均 **1.213x**（+21.3%）。
- 相对 vanilla ISA-L 2.32.1：同一语料/方法下 **1.733x**（+73.3%），仅作量级参考。
- 单步累计：1.051 × 1.085 × 1.023 × 1.041 ≈ 1.214x，与总收益 1.213x 一致。
- 分语料：
  - calgary 1.290x、snappy 1.242x、miscellaneous 1.238x、canterbury 1.212x、silesia 1.178x、large 1.165x、neuro 1.109x、artificial 0.984x（被 `aaa.txt` 拖累）。
- 代表文件：
  - `cp.html` 1.529x、`html` 1.462x、`nci` 1.274x、`xml` 1.269x、`pic` 1.232x、`urls.10K` 1.231x、`dickens` 1.176x、`E.coli` 1.090x、`kennedy.xls` 1.063x。
  - `aaa.txt`（10 万字节全 'a'）0.777x，是唯一明显回退；相对 vanilla 仍是 8x+ 正收益。
- 微架构证据（`perf stat`，同核）：
  - `cp.html` branch-misses 93.9M → 6.6M（-93%），前端停顿 13.7% → 2.1%，IPC 3.63 → 4.92。
  - `dickens` IPC 2.94 → 3.30；`nci` IPC 2.91 → 3.43。
  - 字面量型主要是分支消除收益；匹配型主要是访存延迟下降、IPC 上升。
- 多流补充（3 文件 × N=1/2/4/8/16，每流绑独立物理核）：聚合几何平均 1.272x，扩展效率约 98.6%~100%；说明单流收益在多流下基本保持。但样本只有 3 文件，不是全 57 文件多流结论，不能替代完整多流矩阵。

## 4. 正确性门禁（案例实际执行）

- `igzip_rand_test`：随机往返、有状态 FULL/Change flush、大输入、标准 inflate 向量，全过。
- `igzip_perf -t`：计时前解压并与原文件逐字节 `memcmp`；5 个合法配置（`-l 0/1/2/3`、`-z 1`）× 57 文件，0 错误。
- 校验时 inflate 的计时窗须 `-i >= 1`；原因见 `inflate-benchmark-and-validation.md` §3.1。
- 边界覆盖：各长度档、重叠/非重叠、流末尾、输出溢出、非法符号、全部 30 个距离符号与 0~13 额外位。

## 5. 适用边界与风险

- **数据形态依赖强**：字面量 + 短匹配 + 短距离越多，收益越大（HTML 1.46~1.53x）；长码/长匹配为主收益趋小（E.coli 1.09x、kennedy 1.06x）。
- **极端重复数据会回退**：`aaa.txt` 0.777x，因为距离表恒在 L1，dist ALU 的固定指令开销占优。真实文本/二进制通常不受影响，但必须在目标语料上验证。
- **只证明 AArch64 汇编解码器**：x86、其他架构、C base 路径没有同等结论；不要外推。
- **只证明 stateless、level-1 压缩输入**：stateful/streaming、其他压缩级别、其他 wrapper 需要单独测。
- **多流只做了 3 文件补充**：未做全语料多流矩阵；对外吞吐承诺仍需补测。
- **基线是已含既有优化的状态**：1.213x 不是相对 vanilla 的总收益；1.733x 只是跨仓库量级参照。
- **工具口径**：`igzip_perf -t` 的 `memcmp` 是冒烟；正式验收仍应独立覆盖所有模式/分块/错误路径。
- **性能口径**：比率为准；绝对 MB/s 受机器、背景负载、频率影响，跨会话不可直接比较。

## 6. 从案例提炼的通用规律

1. **先判断数据形态**：字面量型、匹配型、长匹配、stored block 的热点不同；单一总平均会掩盖回退。
2. **分支和前端停顿可以是主因**：热路径落穿、冷块移线外能显著降低 branch-misses 和前端停顿。
3. **短匹配拷贝值得分档**：非重叠时一次宽 store 比逐字节/多分支更有效；重叠时保持语义。
4. **关键链上的表加载很贵**：能用 ALU 穷举验证的 distance 基址/额外位计算，可去掉 L1 加载。
5. **refill 和指令数要按不变量削减**：位缓冲边界必须逐值验证，不能为了少一条指令改变语义。
6. **极端数据要单独报告**：全 'a'、全零、不可压缩数据可能回退；不能隐藏。
7. **feature gate/ISA 门控是底线**：SVE2/向量拷贝必须 HWCAP + VL 门控并保留 fallback。

## 7. 其他本地实验（未纳入本案例结论）

某些检出/分支还包含 SVE2 Huffman 解码变体、stored block 拷贝+CRC32 融合等本地实验（例如 `igzip_decode_huffman_code_block_sve.S`、`inflate_copy_crc32` 之类）。这些改动未进入上述 4 提交案例的收益与正确性结论，使用前必须按本 Skill 的基准/正确性协议独立验收，并确认：

- 构建开关和分派条件（`--enable-igzip-sve`、`ISAL_IGZIP_HAVE_SVE_DECODER` 等）是否真实生效。
- HWCAP_SVE/HWCAP2_SVE2 与 VL 门控；VL≠32B 平台的行为。
- 融合路径与“拷贝 + 独立 CRC”的逐字节/逐 CRC 对拍。
- stateful/stateless、所有 block 类型、错误路径是否覆盖。

不要把本地实验的微基准数字当成已验收收益。
