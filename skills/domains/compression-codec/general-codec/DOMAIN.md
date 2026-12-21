# 通用压缩、校验与硬件卸载（compression-codec 子领域）

覆盖通用存储与流式数据链路中的 ISA-L CRC32/CRC32C 校验内核、ISA-L igzip inflate 解压热路径、LZ4 候选哈希定位优化，以及归属本子领域目录、随父技能 `kpbot-app-tuner`（app-tuner 包）发布的 UADK 压缩/密码硬件卸载评估内部子技能。

- 发布插件：kpbot-codec-general（Claude Code：`/plugin install kpbot-codec-general@kpbot-marketplace`；install.sh：`--plugins kpbot-codec-general`）
- 所属领域：[压缩编解码域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 子域：ISA-L 边界与纪律

Intel ISA-L（Intel Intelligent Storage Acceleration Library）及其衍生实现在鲲鹏/AArch64 与 x86_64 上的内核与流程性能优化。只对“ISA-L 库内这一层”负责：以 ISA-L 公共 API 语义不变为前提，优化其内核、分派与调用流程；换一个 ISA-L 版本或一台机器，结论必须重新测量，不得直接外推。

- CRC32 内核本身的优化（PCLMUL/PMULL/CRC 指令/SVE2 多流折叠、逐长度选核）归 `kpbot-isa-l-crc32-optimization`。
- igzip inflate 流程中的校验和调用点、Huffman 解码、stored block 与拷贝融合归 `kpbot-isa-l-gzip-inflate-optimization`；该 skill 不修改 CRC 内核。
- 两个 ISA-L 成员互不依赖；上面两条边界在各自的 `SKILL.md` 中同样写明，修改成员脚本或路由时需同步更新各自 `cases/script-contract/` 用例。

## 其他成员边界

- LZ4 候选哈希定位：`lz4-hash-candidate-optimization` 仅调整压缩器候选哈希查找并要求真实四向编解码兼容矩阵验收，不修改 LZ4 格式，也不重写 SQL Shuffle 侧的字符串拷贝/重建（可选联动 `sql-shuffle-string-codec` 等技能）。
- UADK 硬件卸载评估：`uadk-accelerator-optimization` 为 `kpbot-app-tuner` 的内部子技能（`visibility: internal`），按 R11 保持 `package: app-tuner`，在检测到密码学或 gzip/zlib 热点 ≥0.5% 时由主流程条件路由。

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`kpbot-isa-l-crc32-optimization`](kpbot-isa-l-crc32-optimization/SKILL.md) | `kpbot-codec-general` | public | 面向 ISA-L CRC32（crc32_ieee / crc32_gzip_refl / crc32_iscsi 及 CRC32C）的性能优化能力，覆盖 x86_64 PCLMUL 与 AArch64 PMULL/CRC32/SVE2 多… |
| [`kpbot-isa-l-gzip-inflate-optimization`](kpbot-isa-l-gzip-inflate-optimization/SKILL.md) | `kpbot-codec-general` | public | 面向 ISA-L igzip inflate（gzip/zlib/raw deflate 解压）的性能优化能力，覆盖 isal_inflate / isal_inflate_stateless 状态机、Huffman 解码（C/AArch6… |
| [`lz4-hash-candidate-optimization`](lz4-hash-candidate-optimization/SKILL.md) | `kpbot-codec-general` | public | 优化 LZ4 压缩热点中的候选哈希定位 |
| [`uadk-accelerator-optimization`](uadk-accelerator-optimization/SKILL.md) | `app-tuner` | internal（随父技能 `kpbot-app-tuner` 所在的 `app-tuner` 发布） | 针对热点函数中的密码学（AES/SM4/DES/SM3/SHAx/MD5/AEAD/HMAC/RSA/DH）与压缩（gzip/zlib）算法做 UADK 硬件加速卸载评估，输出硬件加速替换建议与配置或 UADK 不适用结论 |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/compression-codec/general-codec/**`
