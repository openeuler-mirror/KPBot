# ISA-L 域

Intel ISA-L（Intel Intelligent Storage Acceleration Library）及其衍生实现在鲲鹏/AArch64 与 x86_64 上的内核与流程性能优化。本域只对“ISA-L 库内这一层”负责：以 ISA-L 公共 API 语义不变为前提，优化其内核、分派与调用流程。换一个 ISA-L 版本或一台机器，结论必须重新测量，不得直接外推。

## 成员

| Skill | 职责 |
|---|---|
| [`kpbot-isa-l-crc32-optimization`](kpbot-isa-l-crc32-optimization/SKILL.md) | ISA-L CRC32（`crc32_ieee` / `crc32_gzip_refl` / `crc32_iscsi`）内核与分派优化：x86_64 PCLMUL 与 AArch64 PMULL/CRC32/SVE2 多流折叠内核、运行时分派、逐长度选核、缓存冷热口径、基准矩阵与位级正确性门禁 |
| [`kpbot-isa-l-gzip-inflate-optimization`](kpbot-isa-l-gzip-inflate-optimization/SKILL.md) | ISA-L igzip inflate（gzip/zlib/raw deflate 解压）流程优化：`isal_inflate` / `isal_inflate_stateless` 状态机、Huffman 解码、stored block、匹配拷贝、校验和调用点、流式缓冲与运行时分派；语料矩阵、ABBA 口径与逐字节正确性门禁 |

成员表随串行提交更新；未出现的 skill 尚未提交。

## 域内边界

- CRC32 内核本身的优化（PCLMUL/PMULL/CRC 指令/多流折叠）归 `kpbot-isa-l-crc32-optimization`。
- igzip inflate 流程中的校验和调用点、stored block 与拷贝融合归 `kpbot-isa-l-gzip-inflate-optimization`；该 skill 不修改 CRC 内核。
- 两个成员互不依赖；上面两条边界在各自的 `SKILL.md` 中同样写明，修改时需同步。

## 目录约定

- 本域只有一个顶层目录：`skills/isal/`。
- 成员直接平铺为 `skills/isal/<skill>/SKILL.md`，不再嵌套包级 `skills/`。
- 域目录必须带本 `DOMAIN.md`，安装器据此识别并安装域内成员。
- 新增成员只在本文件登记，不修改全局路由表或插件 `README.md`；共享行会让并行 PR 必然冲突。
- 每个成员自带 `references/` 与 `scripts/`，以保证安装后可读、可执行；成员级用例放在各自的 `cases/` 下，不参与安装。

## 成员登记纪律

- 每个成员必须包含 `SKILL.md`。
- 描述只写“何时使用 + 作用”，实现细节放在正文与 `references/`。
- 域内成员之间不互相依赖。
- 修改成员的脚本或 `SKILL.md` 路由时，同步更新其 `cases/` 下用例的检查范围。

## Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/code-optimizer/skills/isal/**`
