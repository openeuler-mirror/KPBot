# 压缩编解码域

ZipNN、OpenZL、ISA-L、LZ4、FP8（领域范围见 [仓库结构与技能规范 §4](../../../docs/repo-structure.md)）。本域目录由各包目录中 `domain: compression-codec` 的技能迁入而成，其中 ISA-L 两个技能原先自成 `skills/isal/` 分组，该分组的边界与纪律作为子域说明保留在文末。技能一律按名引用，安装后与其他技能平铺同级。

## 成员

| Skill | 职责 | 取自技能 frontmatter 的 description 首句 |
|---|---|---|
| [`fp8-lossless-compression-selection`](fp8-lossless-compression-selection/SKILL.md) | 工作场景：为浮点张量（FP8 E4M3/E5M2、BF16、FP16、FP32）的无损压缩选择字节流分解方式 与 dtype 格式——整字节单流 Huffman、字节平面分流、指数/尾数字段分流、子字节位打包之间 的取舍 |
| [`kpbot-isa-l-crc32-optimization`](kpbot-isa-l-crc32-optimization/SKILL.md) | 面向 ISA-L CRC32（crc32_ieee / crc32_gzip_refl / crc32_iscsi 及 CRC32C）的性能优化能力，覆盖 x86_64 PCLMUL 与 AArch64 PMULL/CRC32/SVE2 多流折叠内核、运行时分派、逐长度选核、缓存冷热口径、基准矩阵与正确性门禁 |
| [`kpbot-isa-l-gzip-inflate-optimization`](kpbot-isa-l-gzip-inflate-optimization/SKILL.md) | 面向 ISA-L igzip inflate（gzip/zlib/raw deflate 解压）的性能优化能力，覆盖 isal_inflate / isal_inflate_stateless 状态机、Huffman 解码（C/AArch64/x86 汇编）、stored block、匹配拷贝、CRC32/Adler32 校验、流式缓冲与运行时分派 |
| [`lz4-hash-candidate-optimization`](lz4-hash-candidate-optimization/SKILL.md) | 优化 LZ4 压缩热点中的候选哈希定位 |
| [`openzl-bench-protocol`](openzl-bench-protocol/SKILL.md) | 工作场景：为 OpenZL 建立可复现的性能基线与调优证据——unitBench 构建与运行、自定义场景注册 （KV Cache / 新 codec / kernel 与 graph 两类）、熵模式切换、真实数据准备（torch .pt → raw .bin 附分布统计）、绑核与测量口径、多机部署复测、topdown TMA 采集 |
| [`openzl-compression-tuning`](openzl-compression-tuning/SKILL.md) | 工作场景：在鲲鹏/ARM CPU（含 x86 跨架构复测）上优化 OpenZL 压缩框架的 codec 内核与场景层吞吐—— 熵编码（Huffman/FSE）、位拆包、float deconstruct、直方图统计等 C 内核，以及 codec binding 与 benchmark wrapper 层 |
| [`uadk-accelerator-optimization`](uadk-accelerator-optimization/SKILL.md) | 针对热点函数中的密码学（AES/SM4/DES/SM3/SHAx/MD5/AEAD/HMAC/RSA/DH）与压缩（gzip/zlib）算法做 UADK 硬件加速卸载评估，输出硬件加速替换建议与配置或 UADK 不适用结论（内部子技能，父技能 `kpbot-app-tuner`） |
| [`zipnn-bench-protocol`](zipnn-bench-protocol/SKILL.md) | 工作场景：为 ZipNN 无损压缩库建立可复现的性能基线与调优证据——负载画像（dtype → 实际 Huffman 输入流 → 每流熵 → 压缩率估算）、单核吞吐与无损门禁、多轮波动与 ABBA 交错 A/B、整机每核绑定并发带宽、小载荷时延分解，以及跨架构多机复测口径 |
| [`zipnn-compression-optimization`](zipnn-compression-optimization/SKILL.md) | 工作场景：在鲲鹏/ARM CPU（含 x86 跨架构复测）上优化 ZipNN 无损压缩库的 C 扩展热路径—— `csrc/zipnn_core.c` 的 pthread 分块 worker、dtype 字节分组与位重排（BF16/FP16/FP32/FP8）、 vendored FiniteStateEntropy 的 `HUF_compress`/`HUF_decompress` 调用边界，以及 Python 侧 dtype 分派与 header 协议 |

## 目录约定

- 技能直接平铺为 `Plugins/domains/compression-codec/<skill>/SKILL.md`；本目录恒带 `DOMAIN.md`（安装器据此识别为分组）。
- 新增成员只在本文件登记，不修改全局路由表或插件 `README.md`；共享行会让并行 PR 必然冲突。
- 每个成员自带 `references/`；提供可执行脚本的成员另带 `scripts/`（当前为 `kpbot-isa-l-crc32-optimization`、`kpbot-isa-l-gzip-inflate-optimization`、`openzl-bench-protocol`、`zipnn-bench-protocol`），纯知识型成员不带 `scripts/`；成员级用例放在各自的 `cases/` 下，不参与安装。
- `skill.yaml` 以 `domain: compression-codec` 声明位置、以 `package` 声明所属发布包。

## 子域：ISA-L

Intel ISA-L（Intel Intelligent Storage Acceleration Library）及其衍生实现在鲲鹏/AArch64 与 x86_64 上的内核与流程性能优化。本域只对“ISA-L 库内这一层”负责：以 ISA-L 公共 API 语义不变为前提，优化其内核、分派与调用流程。换一个 ISA-L 版本或一台机器，结论必须重新测量，不得直接外推。

### ISA-L 域内边界

- CRC32 内核本身的优化（PCLMUL/PMULL/CRC 指令/多流折叠）归 `kpbot-isa-l-crc32-optimization`。
- igzip inflate 流程中的校验和调用点、stored block 与拷贝融合归 `kpbot-isa-l-gzip-inflate-optimization`；该 skill 不修改 CRC 内核。
- 两个成员互不依赖；上面两条边界在各自的 `SKILL.md` 中同样写明，修改时需同步。

### ISA-L 成员纪律

- 每个成员必须包含 `SKILL.md`。
- 描述只写“何时使用 + 作用”，实现细节放在正文与 `references/`。
- 域内成员之间不互相依赖。
- 修改成员的脚本或 `SKILL.md` 路由时，同步更新其 `cases/` 下用例的检查范围。

## Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/compression-codec/**`
