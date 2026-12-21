# 压缩编解码域

ZipNN、OpenZL、ISA-L、LZ4、FP8 及 UADK 压缩/密码卸载评估（领域范围见 [仓库结构与技能规范 §4](../../../docs/governance/repo-structure.md)）。

本域已按子领域拆分（[仓库结构 §1.2](../../../docs/governance/repo-structure.md)）：**每个子领域是一个目录、一个可单独安装的插件，也是一个负责人边界**。子领域在 [`domain.yaml`](domain.yaml) 中登记（插件名、范围、owners），各子领域目录下的 `DOMAIN.md` 记录其成员、域内路由与评审口径。父技能在外部包的内部子技能 `uadk-accelerator-optimization`（父技能 `kpbot-app-tuner`）按 R11 继续随 `app-tuner` 发布。技能一律按名引用，安装后与其他技能平铺同级。

## 子领域

<!-- BEGIN GENERATED:subdomains (tools/build_domain_docs.py) -->
| 子领域 | 目录 | 插件 | 技能数 | 范围 |
|---|---|---|---|---|
| [模型张量与熵编码压缩（OpenZL / ZipNN / FP8）](model-entropy/DOMAIN.md) | `model-entropy/` | `kpbot-codec-model-entropy` | 5 | OpenZL 熵编解码内核调优与 unitBench 基准协议、ZipNN 浮点张量无损压缩热路径优化与多机 ABBA 基准协议、FP8/BF16 无损压缩字节流分解选型 |
| [通用压缩、校验与硬件卸载（ISA-L / LZ4 / UADK）](general-codec/DOMAIN.md) | `general-codec/` | `kpbot-codec-general` | 4 | ISA-L CRC32/CRC32C 多流折叠内核优化、ISA-L igzip inflate 解压状态机与汇编优化、LZ4 压缩候选哈希定位与四向兼容验证，以及随 app-tuner 发布的 UADK 压缩/密码卸载评估内部子技能 |

整域安装用 bundle 插件 `kpbot-compression-codec`（依赖上表全部插件，本身不含技能）。
<!-- END GENERATED:subdomains -->

## 安装

- 单个子领域：Claude Code 用 `/plugin install <插件>@kpbot-marketplace`；install.sh 用 `bash install.sh project <claude|opencode|codex|dsh> --plugins <插件>[,<插件>...]`。
- 整个领域：安装 bundle 插件 kpbot-compression-codec。
- 不带 `--plugins` 时，安装器仍安装全部插件（含本域全部子领域），行为与拆分前一致。

## 跨子领域路由

- OpenZL 熵编解码（Huffman/FSE）内核调优或 `unitBench` 基准协议 → [模型张量与熵编码子领域](model-entropy/DOMAIN.md)（kpbot-codec-model-entropy）
- ZipNN 浮点张量无损压缩热路径调优或多机 ABBA 基准复测 → [模型张量与熵编码子领域](model-entropy/DOMAIN.md)（kpbot-codec-model-entropy）
- FP8（E4M3/E5M2）/ BF16 / FP16 / FP32 无损压缩字节流分解与 dtype 选型判据 → [模型张量与熵编码子领域](model-entropy/DOMAIN.md)（kpbot-codec-model-entropy）
- ISA-L CRC32/CRC32C 校验内核、ISA-L igzip inflate 解压状态机或 LZ4 候选哈希定位优化 → [通用压缩与校验子领域](general-codec/DOMAIN.md)（kpbot-codec-general）
- 应用级密码学或 gzip/zlib 热点 UADK 硬件卸载评估（内部子技能） → `uadk-accelerator-optimization`（随父技能 `kpbot-app-tuner` 所在的 app-tuner 发布）

## 目录约定

- 领域根目录只放 `domain.yaml`、`DOMAIN.md` 与已登记的子领域目录；子领域目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（`tools/validate_catalog.py` R10）。
- 新增技能：放进对应子领域目录，`skill.yaml` 声明 `domain: compression-codec`、`subdomain: <子领域>`、`package: <子领域插件>`（R11；父技能在外部包的内部子技能保持与父技能相同的 `package`）；正文按名提到的其他插件技能写进 `requires` 或 `suggests`（R12）。
- 成员表与子领域索引由 `tools/build_domain_docs.py` 生成，不手改；手写内容放在生成区块之外。

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 子领域 | 发布插件 | description 首句 |
|---|---|---|---|
| [`fp8-lossless-compression-selection`](model-entropy/fp8-lossless-compression-selection/SKILL.md) | 模型张量与熵编码压缩（OpenZL / ZipNN / FP8） | `kpbot-codec-model-entropy` | 工作场景：为浮点张量（FP8 E4M3/E5M2、BF16、FP16、FP32）的无损压缩选择字节流分解方式 与 dtype 格式——整字节单流 Huffman、字节平面分流、指数/尾数字段分流、子字节位打包之间 的取舍 |
| [`kpbot-isa-l-crc32-optimization`](general-codec/kpbot-isa-l-crc32-optimization/SKILL.md) | 通用压缩、校验与硬件卸载（ISA-L / LZ4 / UADK） | `kpbot-codec-general` | 面向 ISA-L CRC32（crc32_ieee / crc32_gzip_refl / crc32_iscsi 及 CRC32C）的性能优化能力，覆盖 x86_64 PCLMUL 与 AArch64 PMULL/CRC32/SVE2 多… |
| [`kpbot-isa-l-gzip-inflate-optimization`](general-codec/kpbot-isa-l-gzip-inflate-optimization/SKILL.md) | 通用压缩、校验与硬件卸载（ISA-L / LZ4 / UADK） | `kpbot-codec-general` | 面向 ISA-L igzip inflate（gzip/zlib/raw deflate 解压）的性能优化能力，覆盖 isal_inflate / isal_inflate_stateless 状态机、Huffman 解码（C/AArch6… |
| [`lz4-hash-candidate-optimization`](general-codec/lz4-hash-candidate-optimization/SKILL.md) | 通用压缩、校验与硬件卸载（ISA-L / LZ4 / UADK） | `kpbot-codec-general` | 优化 LZ4 压缩热点中的候选哈希定位 |
| [`openzl-bench-protocol`](model-entropy/openzl-bench-protocol/SKILL.md) | 模型张量与熵编码压缩（OpenZL / ZipNN / FP8） | `kpbot-codec-model-entropy` | 工作场景：为 OpenZL 建立可复现的性能基线与调优证据——unitBench 构建与运行、自定义场景注册 （KV Cache / 新 codec / kernel 与 graph 两类）、熵模式切换、真实数据准备（torch .pt →… |
| [`openzl-compression-tuning`](model-entropy/openzl-compression-tuning/SKILL.md) | 模型张量与熵编码压缩（OpenZL / ZipNN / FP8） | `kpbot-codec-model-entropy` | 工作场景：在鲲鹏/ARM CPU（含 x86 跨架构复测）上优化 OpenZL 压缩框架的 codec 内核与场景层吞吐—— 熵编码（Huffman/FSE）、位拆包、float deconstruct、直方图统计等 C 内核，以及 cod… |
| [`uadk-accelerator-optimization`](general-codec/uadk-accelerator-optimization/SKILL.md) | 通用压缩、校验与硬件卸载（ISA-L / LZ4 / UADK） | `app-tuner` | 针对热点函数中的密码学（AES/SM4/DES/SM3/SHAx/MD5/AEAD/HMAC/RSA/DH）与压缩（gzip/zlib）算法做 UADK 硬件加速卸载评估，输出硬件加速替换建议与配置或 UADK 不适用结论 |
| [`zipnn-bench-protocol`](model-entropy/zipnn-bench-protocol/SKILL.md) | 模型张量与熵编码压缩（OpenZL / ZipNN / FP8） | `kpbot-codec-model-entropy` | 工作场景：为 ZipNN 无损压缩库建立可复现的性能基线与调优证据——负载画像（dtype → 实际 Huffman 输入流 → 每流熵 → 压缩率估算）、单核吞吐与无损门禁、多轮波动与 ABBA 交错 A/B、整机每核绑定并发带宽、小载荷… |
| [`zipnn-compression-optimization`](model-entropy/zipnn-compression-optimization/SKILL.md) | 模型张量与熵编码压缩（OpenZL / ZipNN / FP8） | `kpbot-codec-model-entropy` | 工作场景：在鲲鹏/ARM CPU（含 x86 跨架构复测）上优化 ZipNN 无损压缩库的 C 扩展热路径—— `csrc/zipnn_core.c` 的 pthread 分块 worker、dtype 字节分组与位重排（BF16/FP16… |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`domain.yaml`](domain.yaml)
- 评审范围：`skills/domains/compression-codec/**`
