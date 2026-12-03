# ISA-L CRC32 基准与正确性协议

本文件描述如何冻结 CRC32 基线、构建测试工具、设计长度/缓存矩阵，以及如何判定一个优化候选是否可接受。具体数字只对当次实验的版本、机器和构建有效，不得外推。

> 证据级别：本文件是测量与验收协议（方法约定），不是实验结论。§2、§3 的构建目标与工具选项和 §6.3 的已知值针对上游 2.32.1，属 `[source]`，以目标版本源码与头文件为最终依据。

## 1. 冻结字段

正式对比前记录以下字段；缺一项就可能造成不可比：

- ISA-L 版本、commit、分支；工作区是否干净；补丁/feature gate。
- 架构（x86_64/AArch64/其他）、CPU 型号、微架构 ID、HWCAP/CPUID、SVE VL（如有）。
- 编译器与版本、优化级别、汇编器版本、configure/CMake 选项、是否启用 cache_hit/cache_miss 等分支开关。
- 目标 API（`crc32_ieee`/`crc32_gzip_refl`/`crc32_iscsi`）、初值、数据生成方式、seed。
- 长度分布（单点长度、混合分布、业务真实分布）、对齐、分段数、是否链式调用。
- 缓存口径：warm（缓冲区常驻）或 cold（大于 LLC/指定工作集）；两者不得混报。
- 线程数、绑核、NUMA、频率/调频策略、后台负载。
- 预热时间、正式轮次、每轮时长、统计量（中位数/几何平均/最小值）。
- 原始日志、CSV、构建产物和 diff 的保存路径。

## 2. 构建与测试入口

以 autotools 为例（在 ISA-L 源码根目录）：

```sh
./autogen.sh
./configure [目标选项]
make -j"$(nproc)"
make perfs        # 构建性能测试
make tests        # 构建需要额外依赖的单元/对比测试
make check        # 构建并运行 check 测试
```

常用单目标：

```sh
make crc/crc_funcs_perf
make crc/crc32_gzip_refl_perf
make crc/crc32_funcs_test
LD_LIBRARY_PATH=.libs ./crc/crc_funcs_perf --help
LD_LIBRARY_PATH=.libs ./crc/crc32_funcs_test
```

注意：

- 运行本地构建的二进制时通常需要 `LD_LIBRARY_PATH=.libs` 或安装到可控 prefix。
- `make check` 覆盖 CRC 单测。上游 2.32.1 的 raid 单测名为 `raid/xor_gen_test`、`raid/pq_gen_test`、`raid/xor_check_test`、`raid/pq_check_test`；某些分支另有 `raid/raid_test` 且可能有既有失败，需先确认与本改动无关。
- 新增 `.asm`/`.S` 文件时，autotools 与 CMake 都可能需要登记；只改一个构建系统会出现“源码存在但未编译”的假象。

## 3. 性能工具

| 工具 | 用途 | 关键点 |
|---|---|---|
| `crc/crc_funcs_perf` | CRC 全类型统一基准 | `-t/--type` 选类型（`gzip`、`ieee`、`iscsi`、`crc32_all` 等）；`-b/--base` 加入 base 版本；`-r/--range` 或 `-s/--sizes` 指定长度；`-c/--csv` 输出 CSV；`--cold` 使用冷缓存（t10dif_copy 不支持） |
| `crc/crc32_gzip_refl_perf` | gzip 反射 CRC 单点基准 | 默认 warm `8 KiB`；定义 `COLD_TEST` 时使用 `2 * GT_L3_CACHE`；同时测优化版和 base |
| `crc/crc32_ieee_perf` | IEEE CRC 单点基准 | 与上类似，适合快速看内核趋势 |
| `crc/crc32_iscsi_perf` | iSCSI/CRC32C 单点基准 | 注意其 API 参数顺序和长度类型 |
| `crc/crc32_funcs_test` | 优化版/base/参考实现对拍 | 默认 `MAX_BUF=4096`、`TEST_SIZE=32`、seed 0x1234；不是全长度覆盖，需补自定义对拍 |
| `crc/crc_simple_test` | 简单已知值/冒烟 | 适合构建后快速确认库可运行 |

`crc_funcs_perf` 的默认长度是 `8 KiB`（warm）。做长度敏感性分析时必须显式给 `--range`/`--sizes`，不要只跑默认值。

本 Skill 自带 `scripts/bench_crc_ab.sh`（驱动）和 `scripts/summarize_crc.py`（汇总）。退出码：驱动 0 = 成功；2 = 用法错误；3 = 前置检查失败（找不到 `crc.h`、`libisal.so` 或编译器，`--duration ≤ 0`，无法确定某臂加载的 `libisal`，某臂加载的不是其目录下的库，或两臂会加载同一个库）；4 = 某次运行失败，stderr 保留为输出目录下的 `failed-*.err`；1 = 汇总器判定轮次不配对或某版本没有有效样本。汇总脚本 0 = 正常；1 = 无数据行、缺少 baseline、某版本没有有效样本或轮次不配对（`--allow-unpaired` 时只告警）；2 = 参数错误。驱动用 `ldd` 确认每一臂实际加载的 `libisal` 位于其库目录下且两臂不同；只有 `--baseline` 与 `--candidate` 指向同一个构建根目录的自检不受此限制，两个不同的构建目录即使 `.libs` 都链接到同一个共享目录也会被拒绝。`crc_bench` 的长度参数在乘上单位后必须不小于 1 字节：`--cold-sizes 0.5` 这类换算后为 0 的值会被直接拒绝，不会走到按长度取商的地方。

## 4. 长度与数据矩阵

至少覆盖以下类别，并分别报告：

| 类别 | 建议长度 | 目的 |
|---|---|---|
| 极短包 | 1,2,3,4,7,8,15,16,31,32 | 固定开销、函数调用、分派开销 |
| 小包 | 63,64,65,127,128,255,256 | 小包快路径、尾部 |
| 网络帧 | 64~1500（含 319/320/321、383/384/385、767/768/769、1023/1024） | 逐长度选核、块边界 |
| 存储页/块 | 1K,1.5K,2K,3K,4K,8K,16K,64K | 主循环效率、cache |
| 大块 | 256K,768K,1M,2M,3M,4M,8M,16M,64M | L2/L3/DRAM 分界、并发流数 |
| 全 0..8192 | 逐字节扫描 | 若候选含逐长度表/阈值，必须全扫，不能只抽点 |

每个长度至少覆盖：

- 对齐：0,1,3,7,8,15,16,31,32,63,64；跨页/跨 cache line；源缓冲区不可写。
- seed：0、0x1234、0xFFFFFFFF、随机；gzip 业务通常 init=0。
- 分段：同一总长度拆成 1/2/4/16/64 段链式调用，验证 CRC 可链接性。
- 重复调用：同一 buffer 连续多次，区分首次冷加载与后续热路径。
- 并发：单线程基线为主；若业务多线程，另报每线程和总吞吐，不与单线程数字混比。

数据内容至少包括：全零、全 0xFF、递增字节、随机、真实语料片段。CRC 吞吐通常与内容无关，但分支/查表/预取可能受内容影响，随机化可暴露异常。

## 5. 测量方法

- 使用 ABBA 交替：A(基线) → B(候选) → B → A，至少 3 轮，取每轮中位数；报告中位数和离散度。
- 固定 CPU 绑核，避开 SMT 兄弟核和后台负载；记录频率/调频策略。跨会话绝对 MB/s 只作参考，优先看同会话比值。
- 先 warmup 再计时；warm 与 cold 分开跑，不得把 cold 的收益混入 warm 结论。
- 单点长度噪声较大时，使用该长度类别的几何平均；同时报告峰值和代表点，避免只挑最好看的点。
- 确认实际内核：用 gdb 断点、符号级 perf、日志或反汇编确认候选路径真的被执行，而不是分派仍落在 base/旧内核。
- 记录 cycles/byte（若工具/架构支持）与 GB/s；两者不能互相替代。x86 的 `crc_funcs_perf --csv` 在启用 RDTSC 时可输出 cycles 相关列。
- 汇总前确认各版本轮次完全配对：`scripts/summarize_crc.py` 默认在不配对时非零退出（`--allow-unpaired` 仅告警）；长度写成 `4K` 或 `4096` 都可以，按字节数排序。

## 6. 正确性门禁

### 6.1 对拍对象

每个优化版必须与以下至少两类对拍：

1. `crc32_*_base`：同版本的保守实现。
2. `crc/crc_ref.h` 的参考实现：逐位/独立算法。
3. 外部实现：zlib `crc32`（gzip 反射）、标准 CRC32C 实现（注意初值/最终异或约定）。

### 6.2 必测边界

- 长度 0、1、最大长度、`int` 长度边界（`crc32_iscsi`）。
- 所有对齐和跨页；非对齐读写不得触发 fault 或越界。
- 全长度扫描（至少 0..8192）＋大块抽样；逐长度表/阈值候选必须全扫。
- 多 seed、分段链式、重复调用、同一 buffer 连续调用。
- 无目标 ISA 的 CPU 或强制 fallback；base 路径仍可用。
- SVE 候选：VL=128/256/512 bit（可用 `prctl`/`PR_SVE_SET_VL` 或等价方式）和 VL 不匹配时的回退。

### 6.3 已知值锚点

在 ISA-L 2.32.1 上可用以下值做快速冒烟（仍应与 base/ref 对拍，不要只依赖记忆值）：

- `crc32_gzip_refl(0, "123456789", 9) == 0xCBF43926`（标准 CRC-32/ISO-HDLC 检查值）。
- `crc32_ieee(0, "123456789", 9) == 0xFC891918`（ISA-L 的 normal + 内部取反语义；不要用反射的 0xCBF43926 作为期望值）。
- iSCSI/CRC32C：ISA-L 的 `crc32_iscsi` 不做额外最终取反。标准 CRC32C 检查值 `0xE3069283` 对应 `crc32_iscsi(buf, len, 0xFFFFFFFF) ^ 0xFFFFFFFF`；直接比较时先确认调用方约定。

### 6.4 其他门禁

- 公共 API 签名、参数顺序、返回类型不变；`crc32_iscsi` 的 `int len` 不能被静默改成 64 位而破坏 ABI。
- 优化路径不得读写调用方缓冲区之外的内存；若使用宽加载，必须证明尾部在合法范围内或被掩码。
- ASAN/UBSAN/Valgrind 至少跑一轮；汇编内核也要通过 C harness 覆盖。
- 分派器在无扩展 CPU 上不能执行非法指令；SVE/SVE2 必须有 HWCAP 与 VL 门控。

## 7. 接受标准

一个候选只有同时满足以下条件才可标记 accepted：

- 逐长度/对齐/seed 对拍全部一致；base fallback 正常。
- 目标长度类别有稳定收益；没有类别出现超过噪声的显著回退。
- 短包/小包不因分派或固定开销回退；cold 口径不出现明显回退。
- 收益在 ABBA、多轮、同构建条件下可复现；原始数据完整。
- 代码有 feature gate、构建系统登记、注释说明适用条件和风险。

若只在单一长度或单一数据集上有收益，标记 inconclusive；若其他类别明显回退，标记 rejected，除非能给出明确的适用边界和调用方过滤条件。

## 8. 产物清单

- 冻结基线配置和候选配置（commit、configure、编译器、CPU、绑核）。
- 原始 perf 日志、CSV、每轮中位数、汇总脚本。
- 正确性对拍日志（长度、seed、对齐、分段、fallback）。
- 源码 diff、feature gate 说明、实际执行内核的证据（符号/反汇编/断点）。
- verdict 与适用范围；未复测项标 `[unverified]`。
