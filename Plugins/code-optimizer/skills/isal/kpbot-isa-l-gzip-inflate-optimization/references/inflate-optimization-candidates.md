# ISA-L igzip inflate 优化候选目录

先 profile 再选题。inflate 的瓶颈可能是 Huffman 解码、匹配拷贝、stored block 拷贝、校验和、流式 buffer 拷贝或 header 解析；不同语料的最优方向不同。

> 证据级别：候选目录是待验证的方向与风险清单，属 `[inference]`，不含任何已验收的收益数字；是否有效必须按 `inflate-benchmark-and-validation.md` 在目标版本上实测。

## 0. 先判断瓶颈类型

| 现象 | 优先怀疑 | 先做的证据 |
|---|---|---|
| 字面量/短匹配多时慢 | 分支、字面量逐字节写、短拷贝 | branch-misses、前端停顿、perf 符号 |
| 匹配密集时慢 | length/distance 解码、重叠拷贝、`memcpy` 阈值 | IPC、访存延迟、拷贝路径 |
| 长匹配为主时收益小 | 解码不是瓶颈，长拷贝/带宽占主导 | 分层计时、memcpy 占比 |
| stored block 多时慢 | 拷贝 + 校验双遍、输出溢出处理 | 关闭/开启校验对比 |
| 小 block/重复 header 多时慢 | Huffman 表构建、header 解析 | 表构建函数占比 |
| 流式模式比 stateless 慢 | `tmp_out_buffer` 额外拷贝、状态保存/恢复 | 两种模式同语料对比 |
| 实际解码器与预期不符 | 分派条件、编译开关、符号覆盖 | gdb/perf/反汇编 |

## 1. 热路径布局与分支消除

**机制**：把高频路径排成 fall-through，冷路径（refill 慢路径、长码、输出溢出、错误）移到函数尾部或独立块；减少 taken branch 和前端停顿。

**适用**：字面量/短匹配密集、分支预测压力大的解码器。

**风险**：

- 代码布局收益依赖编译器/汇编器和具体 CPU；换工具链要复测。
- 过度重排会增大 I-cache 占用，长 block/大代码可能受害。
- 不能为了布局改变控制流语义或错误处理顺序。

**验证**：branch-misses、front-end stalls、IPC；字面量型/匹配型分开；同一构建 ABBA。

## 2. bit reservoir refill

**机制**：一次加载 32/64 位而不是逐字节；根据 `read_in_length` 计算可消费字节数，维护位缓冲不变量；只在输入不足时走慢路径。

**适用**：所有 coded block；尤其是短码/短 block 多、refill 频繁的语料。

**风险**：

- 位计数边界（0/63/64）、负值、符号扩展和大小端必须严格验证。
- 尾部不足 8 字节时不能越界读；需要慢路径或安全加载。
- 改变 refill 可能影响后续表的索引位宽，必须全长度/全符号验证。

**验证**：所有 block 类型、输入截断、1..8 字节尾部、随机分块；对拍 base；反汇编确认加载宽度。

## 3. Huffman 解码与表

**机制**：

- 调整 short/long 查找位宽、表项打包和 duplicate symbol 表示，减少长码路径。
- 对 distance 的 base/extra-bit 用 ALU 计算替代关键链上的表加载（RFC 1951 的 30 个距离符号可穷举验证）。
- 复用预生成 static/dynamic header 表；缓存最近 header；减少小 block 的表构建。
- 在证据充分时考虑 NEON/SVE/AVX2 向量查表；不要仅因为“有向量指令”就上。

**适用**：Huffman 解码占比高的字面量/短匹配语料；小 block/重复 header 场景。

**风险**：

- 表项编码、符号计数、非法符号、长码溢出必须保持原语义。
- ALU 公式必须覆盖所有符号和额外位，错一个符号就是静默错误。
- 表构建缓存可能增加内存/状态，影响流式复用和线程安全。
- 向量查表可能因 gather/shuffle 成本、VL 和寄存器压力而不划算。

**验证**：所有 286/30 个符号、所有码长、非法码、全距离/长度组合；对拍 C base 和 zlib；小 block/大 block 分开测。

## 4. 匹配拷贝

**机制**：

- 非重叠匹配（`distance >= length`）可用一次 32/64/128/256B 宽 store（长度分档），减少分支和多次 store。
- 重叠匹配（`distance < length`）必须保持“边写边读”的语义；可按距离分档、用重复模式/向量 TBL、或安全的 `memcpy`/逐字节路径。
- 长匹配交给 `memcpy` 或宽拷贝；短匹配避免函数调用和分支。
- 保证不写超过 `avail_out`；输出不足时保存 `copy_overflow` 状态。

**适用**：匹配密集、短匹配、短距离重复；长匹配场景收益可能被带宽抵消。

**风险**：

- 重叠拷贝是正确性高发区；错误会产生“看似能解压但内容不同”。
- 宽 store 不能越过调用方输出缓冲；长度分档必须覆盖 1..258 和溢出边界。
- 极端重复数据（全 'a'）可能因分支/固定开销回退。
- SVE2/向量 TBL 需要 VL 门控和距离/长度边界处理。

**验证**：距离 1..32768 × 长度 3..258 的代表组合；重叠/非重叠；输出缓冲仅差 1 字节；全 'a'、周期串、随机串；逐字节对拍。

## 5. 字面量批量写

**机制**：当一次解码出多个纯字面量（例如 `sym_count` 为 2/3）时，打包成 16/32 位一次写入，减少逐字节分支和 store。

**适用**：字面量密集的文本/HTML/XML/源码。

**风险**：

- 输出空间不足时要正确回退到 `write_overflow` 状态。
- 打包顺序、字节序和 `sym_count` 编码必须与解码器一致。
- 寄存器压力可能影响 decode-ahead 状态。

**验证**：字面量密集/混合/输出溢出；对拍 base；perf 看分支和 store。

## 6. stored block 与拷贝+校验融合

**机制**：type 0 block 是纯拷贝；在 gzip CRC 模式下，可把拷贝和 CRC 计算融合为一次遍历，避免“先 memcpy 再 crc32”的双遍。ARM 可用 CRC32 指令 + PMULL 折叠；x86 可用 PCLMUL/SSE4.2 组合。

**适用**：stored block 多、gzip 校验开启、缓冲区较大且对齐/长度满足条件。

**风险**：

- 必须保证输出字节、CRC 值和 trailer 验证完全一致。
- 融合路径的阈值/对齐/尾部处理复杂；不满足条件必须回退。
- 不能改变 `avail_out`、溢出状态和错误码。
- CRC 内核本身的优化归 `kpbot-isa-l-crc32-optimization`；本 Skill 只负责 inflate 调用点和端到端验收。

**验证**：stored block 各种长度/对齐/输出缓冲；关闭/开启 CRC 对比；与“memcpy + 独立 CRC”逐字节/逐 CRC 对拍；错误路径。

## 7. 校验和集成

**机制**：

- 在输出推进时按块更新 CRC/Adler32，避免结束时一次大调用（或反之，按 cache/调用开销选择）。
- 避免重复遍历输出；fuse 到拷贝/解码写路径。
- 只在校验开启时付出成本；关闭时走纯解码。

**适用**：gzip/zlib 校验开启的端到端场景；大输出。

**风险**：

- `start_out` 到 `state->next_out` 的边界、流式续做、`total_out` 和 trailer 比较必须正确。
- 分段更新与一次性更新必须位级等价。
- 不能为了性能跳过校验。

**验证**：分段/一次性 CRC 对拍；gzip/zlib trailer；流式随机分块；错误校验和。

## 8. 流式缓冲与状态机

**机制**：

- 减少 `tmp_out_buffer` 的额外拷贝：在输出空间足够时直接解码到调用方缓冲；或调整 buffer 大小/拷贝粒度。
- 降低状态保存/恢复、`avail_out` 边界和 `tmp_out_processed` 管理的开销。
- 合理选择输入/输出分块，避免频繁进入慢路径。

**适用**：stateful/流式 API、网络/文件分块解压。

**风险**：

- 流式语义复杂：部分输入、部分输出、`ISAL_END_INPUT`/`ISAL_OUT_OVERFLOW`、重置、字典。
- 直接写调用方缓冲会改变溢出/续做路径，必须全组合验证。
- 缓冲区大小影响内存占用和 cache；不是越大越好。

**验证**：stateless vs stateful；1/7/64/1K/4K/64K/整块输入和输出；随机分块；输出仅差 1 字节；重置后复用。

## 9. header 解析与表复用

**机制**：预生成 static header 表；dynamic header 与预生成表匹配时直接复用；缓存最近 header；减少小 block 的表构建和 header 解析。

**适用**：大量小 block、重复 header、固定压缩器输出的场景。

**风险**：

- header 匹配必须完整（码长、符号、顺序），否则会解错。
- 缓存增加状态/内存，影响线程安全和流式复用。
- gzip 可选字段/HCRC 仍需正确解析。

**验证**：static/dynamic header、重复 header、可选字段、HCRC、随机 header；对拍 zlib；小 block 语料。

## 10. 分派与 ISA

**机制**：运行时分派只做一次；按 HWCAP/CPUID 选择 C/汇编/向量内核；SVE/SVE2 需要 HWCAP 和 VL 检查；保留 base fallback；减少 PLT/间接跳转。

**适用**：新增 AArch64/x86 内核；多微架构发布。

**风险**：

- 未门控的 ISA 指令会在旧 CPU 上崩溃；VL 假设会导致越界/错误。
- 只改 autotools 或 CMake 会导致内核未编译/未分派。
- 分派初始化多线程安全；符号可见性影响小包开销。

**验证**：无扩展 CPU/模拟；VL 变化；两种构建系统；符号/反汇编；并发首次调用。

## 11. 负向方向（不要作为推荐）

- 跳过或弱化 gzip/zlib 校验，改变 trailer 比较，或只验证部分输出。
- 改变压缩输入、压缩级别、wrapper、block 类型或分块方式来制造收益。
- 只测单个语料/单个文件，或只报总几何平均、隐藏回退类别。
- 把 zlib inflate 与 ISA-L inflate、stateless 与 stateful、warm 与 cold 混为一个数字。
- 无 HWCAP/VL 门控地执行 SVE2/NEON/AVX2；假设固定 VL。
- 宽 store 越过 `avail_out`；重叠拷贝用普通 `memcpy` 语义替代。
- 只优化解码而忽略 `tmp_out_buffer`/校验双遍；或只优化 stored block 却宣称通用 inflate 提升。
- 用微基准或单一 perf 指标替代逐字节正确性和端到端基准。

## 12. 选题顺序建议

1. 先分层测量：header、Huffman 解码、匹配拷贝、stored 拷贝、校验、流式 buffer。
2. 字面量型优先看分支布局、字面量批量写、Huffman 表/refill。
3. 匹配型优先看 length/distance 解码、短匹配拷贝、重叠拷贝。
4. stored 型优先看拷贝+CRC 融合；但必须单独报告，不要外推到 Huffman 语料。
5. 流式场景单独做，不要用 stateless 收益替代。
6. 每步只改一个变量，保留 base/feature-off；用同一套正确性和语料矩阵验收。
7. 数据形态依赖必须写进 verdict；极端重复数据的回退要如实报告。
