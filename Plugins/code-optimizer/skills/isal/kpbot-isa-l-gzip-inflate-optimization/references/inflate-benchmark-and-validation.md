# ISA-L igzip inflate 基准与正确性协议

本文件描述如何冻结 inflate 基线、构建工具、设计语料/模式矩阵，以及如何判定优化候选是否可接受。数字只对当次版本、机器、构建和压缩输入有效。

> 证据级别：本文件是测量与验收协议（方法约定），不是实验结论。§2、§3 的构建目标、工具选项与行为针对上游 2.32.1，属 `[source]`，以目标版本源码为最终依据；§4 提到的历史案例语料与 `inflate-case-evidence.md` 中的数字为 `[unverified]`。

## 1. 冻结字段

正式对比前记录：

- ISA-L 版本、commit、分支、工作区状态、补丁/feature gate。
- 架构/CPU、HWCAP/CPUID、CRC32/PMULL/SVE/SVE2 能力、SVE VL。
- 编译器/汇编器版本、优化级别、configure/CMake 选项（含 `--enable-igzip-sve` 等）。
- 压缩输入身份：文件路径、SHA-256、压缩工具与版本、压缩级别、wrapper（gzip/zlib/raw）、压缩后大小。
- 解压参考：原始文件或解压后 SHA-256、解压后大小。
- 解压模式：stateless/stateful、输入分块大小与顺序、输出缓冲大小、字典、校验和开关。
- 线程/绑核/NUMA、频率策略、后台负载、warm/cold、预热、轮次、统计量。
- 原始日志、构建产物、diff、perf 数据和结果汇总路径。

同一 A/B 对比必须使用**同一批压缩字节**；不要用不同压缩级别或不同压缩工具生成“同一文件”的输入。`igzip_perf` 的 `<infile>` 是原始数据文件，不是预压缩文件：它用 `-l/-f/-z` 现场压缩再解压。因此要固定原始文件 SHA-256、工具版本和压缩参数，确保两边生成同一压缩流；若要测外部预压缩流，不要用 `igzip_perf` 或 `igzip_inflate_test` 的文件参数：两者的文件参数都是原始数据，`igzip_inflate_test` 会先用 zlib `compress2` 把它压缩再解压，传入 `.gz` 只会验证被再次压缩后的流。上游 2.32.1 没有直接消费预压缩文件的现成测试程序，需要用 `isal_inflate*` API 自写入口：读入压缩字节后解压，并与解压参考逐字节对拍。本 Skill 的两个 A/B 驱动用 `-o` 保留每次运行实际生成的压缩流，哈希记在 `raw.log` 里，但位置不同：单流驱动在第 7 列（末列），多流驱动在第 9 列（其后还有 `window_sec`、`overlap` 两列，不是末列）；两臂对同一输入生成的压缩字节不一致时驱动退出 4，不会给出比值。

## 2. 构建与测试入口

```sh
./autogen.sh
./configure [目标选项]
make -j"$(nproc)"
make igzip/igzip_perf igzip/igzip_rand_test igzip/igzip_inflate_test
LD_LIBRARY_PATH=.libs ./igzip/igzip_rand_test
make check
```

说明：

- `igzip_perf`、`igzip_inflate_test` 需要 zlib（`-lz`）；缺失时构建会失败或跳过。
- `make check` 包含 `igzip_rand_test`、`igzip_wrapper_hdr_test`、`checksum32_funcs_test` 等；以目标版本 `igzip/Makefile.am` 为准。
- 本地运行需 `LD_LIBRARY_PATH=.libs` 或安装到可控 prefix。
- 新增 `.S`/`.asm` 必须同时登记 autotools 与 CMake，并确认分派表包含新符号。

## 3. 性能工具

### 3.1 `igzip_perf`

核心选项（以目标版本 `igzip/igzip_perf.c` 为准）：

| 选项 | 含义 |
|---|---|
| `-l <level>` | ISA-L stateless deflate 级别（用于生成压缩输入/压缩基准；通常 0..3，非法级别会报 Unsupported，具体以目标版本为准） |
| `-f <level>` | ISA-L stateful deflate 级别 |
| `-z <level>` | zlib deflate 级别 |
| `-d <time>` | deflate 基准秒数；0 表示只压缩一次、不做计时（仍会输出 deflate 行，压缩流照常生成） |
| `-i <time>` | inflate 基准秒数，0 表示跳过；做 inflate 基准时至少给 1 |
| `-s` | ISA-L stateful inflate |
| `-t` | ISA-L stateless inflate |
| `-u` | zlib inflate（仅作对照，不能与 ISA-L 混为一个实现） |
| `-D <file>` | 预设字典 |
| `-o <file>` | 保存压缩数据 |
| `-b <size>` | 输入分块大小（用于 stateful 模式） |
| `-y <type>` | flush 类型：0 无、1 sync、2 full |
| `-w <size>` | 历史窗口 log2，范围以工具为准 |
| `-c` | 输出 cycles/byte（x86） |

典型 stateless 解压测量：

```sh
LD_LIBRARY_PATH=.libs taskset -c <idle-core> \
  igzip_perf -l 1 -t -d 0 -i 2 <input-file>
```

注意：

- `-i 0` 会跳过 inflate；校验必须 `-i >= 1`。
- `-t` 是 ISA-L stateless inflate；`-s` 是 ISA-L stateful inflate；`-u` 是 zlib inflate。三者不能混比。
- 工具在计时前会做一次解压并 `memcmp` 校验；这只能作为冒烟，正式正确性仍要独立逐字节对拍所有模式。
- `igzip_perf` 在 inflate 出错时只打印 `Error in ...` 并以退出码 0 结束，不能靠退出码判断成功；本 Skill 的 `scripts/bench_inflate_ab.sh` 把“输出含 `Error`”或“没有速率行”的运行一律记为失败（`NA`）并以非零退出。
- 压缩侧 `-l/-f/-z` 只用于生成/对照；不要用“压缩更快的配置”改变输入字节后再比较解压。

### 3.2 `igzip_rand_test`

- 随机可压缩数据生成、随机分块、随机 flush、状态重置、大输入、标准 inflate 向量。
- 选项：`-l` 关闭大输入测试，`-r <iter>` 随机轮数，`-s <seed>` 种子，`-v` 详细日志。
- 适合作为每次改动的第一道正确性门禁和随机分块回归。

### 3.3 `igzip_inflate_test`

- 用 zlib 生成/对照压缩流，并做多趟、随机输入/输出分块的解压对拍。
- 接受文件参数；不同版本用法可能变化，先读 `igzip/igzip_inflate_test.c` 的 `main`/usage。
- 适合暴露流式状态保存/恢复、部分输入/输出和 `tmp_out_buffer` 续做问题。

### 3.4 其他

- `igzip/igzip_wrapper_hdr_test`：gzip/zlib header 解析与可选字段。
- `igzip/checksum32_funcs_test`：CRC32/Adler32 校验和。
- `tools/test_fuzz.sh -e checked`：libFuzzer/AFL 驱动的 inflate 模糊测试；改汇编或状态机后优先跑。
- `igzip_file_perf`：主要用于压缩侧文件基准；不要把它当作 inflate 指标工具。

### 3.5 本 Skill 自带脚本：退出码与汇编表布局

| 脚本 | 退出码 |
|---|---|
| `scripts/bench_inflate_ab.sh`、`scripts/bench_inflate_multistream.sh` | 0 = 全部运行成功且汇总通过；2 = 用法错误；3 = 前置检查失败（找不到 `igzip_perf` 或 `libisal.so`、`--duration` 不是正整数秒或超出 `int` 范围、`--igzip-args` 的模式或级别不合法或含 `-c`/`-i`/`-o`、多流的 `--cores` 含不存在、重复、亲和性范围外的 CPU 或同一物理核的 SMT 兄弟、无法确定某臂加载的 `libisal`、某臂加载的不是其目录下的库、两臂会加载同一个库）；4 = 有运行失败、输出含 `Error`、压缩流缺失或算不出哈希、多流各 worker 的计时窗重叠不足，或两臂对同一输入生成的压缩字节不一致（`raw.log` 保留）；1 = 汇总器判定轮次不配对或某版本没有有效样本 |
| `scripts/summarize_inflate.py` | 0 = 正常；1 = 无数据行、缺少 baseline、某版本没有有效样本或轮次不配对（`--allow-unpaired` 时只告警）；2 = 参数错误 |
| `scripts/verify_dist_formula.py` | 0 = 全部通过；1 = 公式或汇编表与 RFC 1951 逐项比对不一致；2 = 比对无法执行（`--asm` 文件不可读、文件中没有 `dist_scalar_lookup` 标签——`--allow-missing-table` 可降级为跳过——标签只出现在条件编译之内，或该标签下不是可识别的表布局），或命令行参数错误 |

`igzip_perf` 每个“压缩级别 × inflate 模式”组合各打印一行速率，而两个驱动每次运行只记录一行。因此 `--igzip-args` 只能含一个 inflate 模式（`-t`/`-s`/`-u`）和至多一个压缩级别（`-l`/`-f`/`-z`），否则驱动在前置检查阶段退出 3；运行中若一次运行的输出里出现多于一行速率，该次运行记为失败，不会只取最后一行。

`-c`、`-i`、`-o` 以及不是正整数秒、或超过 2147483647 的 `--duration`（上游用 `int` 接收）同样在前置检查阶段被拒绝：`-c` 让 `igzip_perf` 输出 cycles/byte 而不是 `MB/s`，驱动读不到速率；`-i`、`-o` 由驱动自己设置；`-i 0` 会让 `igzip_perf` 跳过整个 inflate 循环，而 `-i` 是用 `atoi` 解析的：`0.5` 等于 0，`1.9` 实际只跑 1 秒而日志里仍写 1.9。

两个驱动每次运行都用 `-o` 保留该臂实际压缩出的字节流（`igzip_perf` 需支持 `-o`，上游 2.32.1 支持）。汇总前比较同一输入在两臂、各轮次下的哈希；不一致说明两臂解压的不是同一份数据，比值里混入了压缩侧差异，驱动退出 4。多流驱动还要求同一轮各 worker 的压缩流相同。压缩流写不出来或算不出哈希时，该次运行同样记为失败，不会因为记成 `NA` 而被跳过。

只有 `--baseline` 与 `--candidate` 指向同一个构建根目录才算文档所说的自检。两个不同的构建目录即使 `.libs` 都链接到同一个共享目录（`ldd` 解析出同一个 `libisal`），也会按“两臂加载同一个库”拒绝（退出 3），不会当成自检放行。

多流驱动保存每个 worker 的 PID 并逐个 `wait`；任一 worker 异常退出、没有写出压缩流、压缩流算不出哈希，或写出的压缩流与本轮其他 worker 不同，这一轮都记为失败。

多流聚合不能无条件把各 worker 的 `MB/s` 相加：每个 worker 各自计时，计时窗错开时直接相加会把它们当成并发，扩展效率随之被高估。worker 在计时结束后立即退出，它的子 shell 在其退出后立即打时间戳（不能等 `wait` 返回再打：`wait` 是串行的，先退出的 worker 会拿到别人的退出时刻），驱动以该时刻作为其计时窗终点、以终点减去它报告的秒数作为起点，N 个 worker 只有在各自计时窗的交集（共同窗口）内才是并发的：吞吐按共同窗口内解压的字节计算，等于各 worker 速率之和。`raw.log` 的 `window_sec`、`overlap` 两列记录共同窗口时长，以及它相对最长单个计时窗的覆盖比例（`overlap` 保留四位小数；通过与否按未舍入的值判定，这样 0.795 记为 0.7950 且判失败，0.804 记为 0.8040 且通过）。共同窗口必须覆盖每个 worker 计时窗的至少 80%（`overlap` ≥ 0.8），否则这一轮记为失败；窗口完全不相交时没有聚合，同样判失败。不能改用“最早开始到最晚结束”的跨度作分母：它会把启动抖动折算成吞吐差异，而且两个窗口完全错开时也可能得到看似合格的重叠度。输入文件在每轮开始前先读入页缓存，避免各 worker 因谁先付磁盘读取的代价而错开。

多流驱动只接受这样的 `--cores`：每个 CPU 存在、只出现一次、位于当前进程的亲和性掩码内（`taskset -pc $$`），且任意两个不是同一物理核（`physical_package_id` + `core_id`）的 SMT 兄弟。

`verify_dist_formula.py --asm <file.S>`（文件也可以直接写成位置参数）只识别下面这一种表布局。注释里的内容不算：查找标签前会先抹掉块注释，注释里引用的示例表不会被当成被检查的表。条件编译之内的标签也不用：标签只出现在 `#if`/`#ifdef` 里（例如 `#if 0`）时退出 2，请传入按目标构建配置预处理过的汇编（`gcc -E` / `clang -E` 的输出），这样被检查的就是实际参与构建的那张表；表的内部出现 `#if`/`#else`/`#endif` 同样退出 2。布局如下：

```asm
dist_scalar_lookup:
        .byte   0x01, 0x00, 0x00, 0x00     /* start_lo, start_hi, extra_bits, pad */
        .byte   0x02, 0x00, 0x00, 0x00
        /* ... 共 30 项，对应距离符号 0..29 */
```

约定：标签 `dist_scalar_lookup:` 之下只出现 `.byte`（每行几个都行，十六进制或十进制），按顺序每 4 个字节为一项——起始距离的低字节 `start_lo`、高字节 `start_hi`（小端 16 位）、extra-bit 位数、一个被忽略的填充字节；共 30 项；遇到 `.size` 或下一个标签即结束。用 `.hword`/`.word`/`.quad`、别的字段顺序，或夹着其他指令写的表不会被识别：脚本退出 2 并明确提示未执行比对，不会把一张布局不同的正确表判成 FAIL。此时应先把表转成上述布局再核对，或直接对照 RFC 1951 逐项人工检查。

两个驱动会用 `ldd` 确认每一臂实际加载的 `libisal`：加载路径必须位于该臂给定的库目录下，且两臂不同，否则退出 3。基线与候选指向同一目录的自检（ratio 应约为 1.0）不受此限制。

## 4. 语料与数据形态

inflate 吞吐与数据形态强相关，单一文件没有代表性。至少覆盖：

| 形态 | 例子/构造 | 关注点 |
|---|---|---|
| 字面量 + 短匹配 | HTML、XML、源码、日志 | Huffman 解码、字面量批量写、短匹配拷贝 |
| 匹配密集 | 文本小说、字典、URL 列表 | 匹配长度/距离解码、拷贝 |
| 长匹配 | 二进制、图片、重复结构 | 长拷贝、lookback、`memcpy` 路径 |
| 短距离重复 | 人工重复串、表格 | 重叠拷贝、SVE2/向量拷贝 |
| 高压缩/极端重复 | 全 'a'、全零 | 易出现回退；单独报告 |
| 不可压缩/随机 | 随机字节、已压缩数据 | stored block、低压缩比、边界 |
| stored block 为主 | level 0 或构造 type 0 | 拷贝 + 校验双遍 |
| 小文件/空文件 | 0B、1B、几字节 | 固定开销、header/trailer |
| gzip 可选头 | FEXTRA/FNAME/FCOMMENT/FHCRC | header 解析、HCRC 校验 |
| 多成员 | 拼接多个 gzip member | API 语义、是否支持/如何报告 |
| 字典 | 预设字典 | 字典安装、边界 |

历史案例（见 `inflate-case-evidence.md`）使用 8 类 57 文件语料：artificial、calgary、canterbury、large、miscellaneous、neuro、silesia、snappy。可以复用该分类，但要记录文件哈希和压缩配置；不要只报总几何平均，按类别和代表文件同时报告。

## 5. 模式与边界矩阵

| 维度 | 取值 |
|---|---|
| wrapper | gzip、zlib、raw deflate |
| 压缩输入生成 | ISA-L `-l/-f` 通常 0..3；zlib `-z` 1..9。至少覆盖 level 1 和最高可用级别；level 0 用于 stored block。不要给 `-l` 传 6/9（工具不支持）。 |
| API | stateless、stateful |
| 输入分块 | 1、7、64、1K、4K、64K、整块；随机分块 |
| 输出缓冲 | 1、16、1K、4K、64K、整块；随机大小 |
| 校验和 | gzip CRC 开/关、zlib Adler32 开/关（用 `crc_flag` 控制，不改压缩流） |
| 字典 | 无/有 |
| 数据大小 | 0、1、几十字节、4K、1M、64M、1G |
| 匹配 | 长度 3..258、距离 1..32768、重叠/非重叠、重复模式 |

stateless 和 stateful 必须分开报告；stateful 的输出缓冲/输入分块会显著影响 `tmp_out_buffer` 拷贝和状态保存成本。

## 6. 测量方法

- ABBA 交替：A(基线) → B(候选) → B → A，至少 3 轮，每轮取中位数；报告离散度。
- 绑核、避开 SMT 兄弟核和后台负载；记录频率策略。跨会话绝对 MB/s 只作参考，优先同会话比值。
- 先 warmup；warm/cold 分开。大文件/小文件、字面量型/匹配型分开报告。
- 指标：解压后 MB/s、cycles/byte（可用 `igzip_perf -c` 或 perf）、压缩比、IPC、branch-misses、front-end stalls、cache misses。
- 分层测量：先关闭校验和测 decode，再开启校验和测总时间；stored block 场景单独测拷贝+校验。这样能判断收益来自解码、拷贝还是校验。
- 用 perf record 映射到具体符号（`decode_huffman_code_block_stateless_*`、`decode_literal_block`、`crc32_gzip_refl` 等），用 objdump 确认实际指令和分派路径。
- 对每个语料计算几何平均（等权文件或等权字节要说明），同时报告代表文件的绝对值；不要用算术平均掩盖长尾。
- `igzip_perf -t` 的计时路径通常把 `crc_flag` 设为 `ISAL_DEFLATE`（不做 CRC32），因此它更接近“纯解码”口径；要评估含 gzip CRC 的端到端成本，需另用带校验的 `isal_inflate` 或真实 gzip 文件测一版，并分开报告。

### 6.1 单流与多流

- 单核单流适合评估解码器本身；同会话 ABBA 比值是主结论。
- 服务器/对外吞吐需要补多流：N 个进程各绑到不同**物理核**（先看 `thread_siblings_list`，避开 SMT 兄弟；驱动拒绝重复 CPU、同一物理核的 SMT 兄弟和当前进程亲和性范围外的 CPU），N 取 1/2/4/8/16；聚合吞吐按计时窗交集（共同窗口）计算；报告聚合 MB/s、每流 MB/s、扩展效率和实际频率。
- 多流下 LLC/内存带宽/降频会改变绝对值，比值可能保持也可能变化；不得把单流收益直接外推到多流。
- 单流与多流分开报告，不合并成一个加速比。

### 6.2 常见坑

| 坑 | 现象 | 规避 |
|---|---|---|
| `igzip_perf -i 0` | 只测了压缩，误以为 inflate 通过 | 校验/性能都用 `-i >= 1`，并确认输出含 `inflate->` |
| `-z 1 -t` 名字误导 | 以为在测 zlib inflate | `-z` 只用 zlib 生成流；`-t` 仍是 ISA-L stateless inflate。zlib inflate 用 `-u` |
| 非法压缩级别 | `-l 6` 报 Unsupported | ISA-L `-l/-f` 通常 0..3；zlib 级别用 `-z` 1..9 |
| RPATH/旧库/旧二进制 | 改了代码或切换提交后结果不变 | 用 `ldd`/`readelf -d` 核对实际加载的 libisal；切换提交后重新 `make`，检查时间戳 |
| SMT 兄弟忙 | 绝对值下降、波动大 | 记录 `thread_siblings_list` 和忙闲；同一物理核的两个兄弟都尽量空闲再测 |
| 跨会话比绝对值 | 同版本两次差 2~5% | 只比同会话内比值；绝对值仅作参考 |
| perf 热点指令 skid | 归因到无关指令 | 热点只用于提假设；结论以 A/B 实测为准 |
| 语料版本/换行差异 | Silesia 等语料 CRLF/LF 不同导致偏差 | 固定同一份语料并记录 SHA-256；排除 1 字节等无意义文件 |
| `-t` 内置 memcmp | 只校验一次，误以为覆盖所有模式 | 它是冒烟；正式验收仍需独立覆盖所有 block/分块/错误路径 |
| `-t` 不含 CRC32 | 把纯解码时间当成 gzip 端到端 | 另测带校验的 `isal_inflate`/真实 gzip，并分开报告 |

## 7. 正确性门禁

### 7.1 必须通过

- 解压输出与原始文件逐字节一致；解压后 SHA-256 一致。
- gzip CRC32、zlib Adler32 验证通过；`state.total_out` 等于原始大小。
- 所有 block 类型：stored、static Huffman、dynamic Huffman、混合。
- 所有匹配长度 3..258、所有距离 1..32768、重叠/非重叠、短距离重复。
- stateless 与 stateful 的每种分块/输出缓冲组合；随机分块；状态重置后再次解压。
- 输出溢出、输入截断、非法 block、非法符号、非法 lookback 的返回码与状态符合预期。
- gzip 可选头（extra/name/comment/HCRC）、zlib 字典、预设字典。
- 多成员 gzip 的 API 语义（若版本支持）或明确的错误行为。
- ASAN/UBSAN/Valgrind 至少一轮；汇编路径也通过 C harness 覆盖。
- `igzip_rand_test` 多 seed、多轮；`igzip_inflate_test`；wrapper/checksum 测试；改状态机/汇编后跑 fuzz。

### 7.2 反例与边界

- 空输入、空输出、1 字节输入/输出。
- 输出缓冲比解压结果小 1 字节；输入在 header/trailer/block 中间截断。
- 非法 distance 指向窗口之前；重复长度导致输出溢出。
- 极端重复数据（全 'a'）和不可压缩数据。
- 未对齐输入/输出缓冲区、跨页缓冲区。
- 无目标 ISA 的 CPU 或强制 fallback；SVE VL 变化。

## 8. 接受标准

- 逐字节输出、校验和、`total_out` 全部正确；错误路径无变化。
- 目标语料类别有稳定收益；没有类别出现超过噪声的显著回退。
- 字面量型、匹配型、长匹配、极端重复分别报告，不能只报总平均。
- 收益在 ABBA、多轮、同一压缩输入、同一构建下可复现；原始数据完整。
- 代码有 feature gate、构建系统登记、ISA 门控和 fallback。

若只在单一语料/单一文件上有收益，标记 inconclusive；若其他类别明显回退，标记 rejected，除非能给出明确的数据形态边界和调用方过滤条件。

## 9. 产物清单

- 冻结基线/候选配置、压缩文件哈希、解压参考哈希。
- 原始 perf 日志、CSV、每轮中位数、汇总脚本。
- 正确性日志：block 类型、分块/输出组合、错误路径、fuzz 结果。
- 源码 diff、feature gate、实际执行解码器/拷贝路径的证据（符号/反汇编/断点）。
- verdict、适用范围、数据形态边界；未复测项标 `[unverified]`。
