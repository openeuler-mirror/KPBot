# 列存、序列化与文本格式 SIMD 加速（simd-codegen 子领域）

覆盖列式存储编码（Lance Bit-Packing / RLE）、二进制序列化（Protobuf）及结构化文本/字符串（simdjson / UTF-8 校验）在鲲鹏 AArch64 上的 SIMD 热点优化。

- 发布插件：kpbot-simd-data-formats（Claude Code：`/plugin install kpbot-simd-data-formats@kpbot-marketplace`；install.sh：`--plugins kpbot-simd-data-formats`，自动安装硬依赖 kpbot-tools-ab-bench 与 kpbot-tools-microarch）
- 所属领域：[向量化与代码生成域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 组内协作

- Lance 列存解码：位打包（Bit-Packing）NEON 还原归 `lance-bp-neon-optimize`；游程编码（RLE）SVE 重复值展开归 `lance-rle-sve-optimize`。
- Protobuf 与捆绑 UTF-8 校验：C++ 服务中 Protobuf `TcParser` / `MapMergeFrom` 六步画像与 A/B 确证归 `protobuf-optimization`；Protobuf 等三方库捆绑 `utf8_range` 因 `__SSE4_1__` 独占门控退化到标量循环时，改路由复用 `range-neon.c` 归 `utf8-validation-neon`。
- JSON 解析：simdjson stage1 结构索引吞吐优化归 `simdjson-optimization`。

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`lance-bp-neon-optimize`](lance-bp-neon-optimize/SKILL.md) | `kpbot-simd-data-formats` | public | 在 AArch64 平台上分析并优化 Lance 的 BP 解码，通过 NEON 加速位打包数据还原 |
| [`lance-rle-sve-optimize`](lance-rle-sve-optimize/SKILL.md) | `kpbot-simd-data-formats` | public | 在 AArch64 平台上分析并优化 Lance 的 RLE 解码，通过 SVE 加速重复值展开 |
| [`protobuf-optimization`](protobuf-optimization/SKILL.md) | `kpbot-simd-data-formats` | public | C++ 服务中 protobuf 序列化库的性能优化 — 按"生产画像与路径分流 → 画像对齐微基 → 上游 diff 与形态前提核对 → 单变量 A/B → 生产外推封顶 → SPE 硬件确证"六步流程， 覆盖 parse（TcParse… |
| [`simdjson-optimization`](simdjson-optimization/SKILL.md) | `kpbot-simd-data-formats` | public | simdjson 解析器在 Kunpeng/AArch64 上的热点性能优化：定位并优化 stage1（结构索引）热点， 提升 parse 基准的 stage1 c/b 与 GB/s |
| [`utf8-validation-neon`](utf8-validation-neon/SKILL.md) | `kpbot-simd-data-formats` | public | 把捆绑 utf8_range.c 中仅以 __SSE4_1__ 门控的 SIMD 校验改路由到库内自带 NEON 实现——AArch64 上 utf8_range_Validate/IsValid 全部落到 naive 标量逐字节循环时，通… |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/simd-codegen/data-formats/**`
