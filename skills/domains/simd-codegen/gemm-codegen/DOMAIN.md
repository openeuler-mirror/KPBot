# GEMM/SME 微内核与配置驱动算子代码生成（simd-codegen 子领域）

聚焦鲲鹏/ARM 矩阵乘微内核（BRGEMM / SME）与配置驱动算子代码生成器的架构设计、语义路径切分及多线程运行时接入。

- 发布插件：kpbot-simd-gemm-codegen（Claude Code：`/plugin install kpbot-simd-gemm-codegen@kpbot-marketplace`；install.sh：`--plugins kpbot-simd-gemm-codegen`）
- 所属领域：[向量化与代码生成域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 组内协作

- 矩阵乘内核与框架集成：oneDNN / ORT 等场景下的 BRGEMM PackB/PrePack、blocked layout、parallel-K 与 JIT 缓存归 `brgemm-optimization`；鲲鹏 SME 小 M 场景下用空闲 ZA 切片整窗加载替代跨行 gather 归 `sme-small-m-fused-read`。
- 配置驱动算子代码生成器：决定算子语义分支（如 beta=0 vs 累加）落在生成期还是运行期归 `codegen-semantic-path-split`；新增或贯通运行期语义参数归 `codegen-interface-threading`；单线程微内核接入 OpenMP 并排查并行异常归 `codegen-openmp-integration`。

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`brgemm-optimization`](brgemm-optimization/SKILL.md) | `kpbot-simd-gemm-codegen` | public | 工作场景：鲲鹏/ARM 上 BRGEMM MatMul/Gemm 的性能调查、PackB/PrePack 与 blocked layout、 scratch、parallel-K、blocking、JIT 缓存和推理框架集成优化 |
| [`codegen-interface-threading`](codegen-interface-threading/SKILL.md) | `kpbot-simd-gemm-codegen` | public | 工作场景：为配置驱动的代码生成器新增一个算子语义参数，或把已有语义从编译期 固定改为运行期可传入 |
| [`codegen-openmp-integration`](codegen-openmp-integration/SKILL.md) | `kpbot-simd-gemm-codegen` | public | 工作场景：为已调优的单线程内核接入多线程运行时，或排查多线程版本的性能与 正确性异常 |
| [`codegen-semantic-path-split`](codegen-semantic-path-split/SKILL.md) | `kpbot-simd-gemm-codegen` | public | 工作场景：配置驱动的代码生成器需要决定某个语义分支落在生成期还是运行期， 典型情形是纯 GEMM 与累加 GEMM 的区分 |
| [`sme-small-m-fused-read`](sme-small-m-fused-read/SKILL.md) | `kpbot-simd-gemm-codegen` | public | 工作场景：在鲲鹏 SME 上优化小 M 的 GEMM 算子，判断算力瓶颈是否落在操作数读取， 并用“整窗载入空闲 ZA 切片 + 按列提取”替代跨行 gather |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/simd-codegen/gemm-codegen/**`
