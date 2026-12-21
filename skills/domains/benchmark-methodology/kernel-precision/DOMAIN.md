# 算子业务收益验证、标准符合性测试与跨架构精度（benchmark-methodology 子领域）

覆盖算子微基准向真实业务查询收益的闭环核验、官方标准条款驱动的双槽 ABI 符合性测试、跨架构（x86 ↔ ARM/鲲鹏）四层浮点精度一致性调优、自动调优器退化搜索轴修复及程序已有 L1/L2 软件预取策略只读调查。

- 发布插件：kpbot-bench-kernel-precision（Claude Code：`/plugin install kpbot-bench-kernel-precision@kpbot-marketplace`；install.sh：`--plugins kpbot-bench-kernel-precision`）
- 所属领域：[基准方法论域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 组内协作与相邻边界

- 算子优化业务收益核验：微基准提速后在数据库查询或服务请求中按四模式比较阶段耗时与统计开关开销走 `kernel-business-performance-validation`。
- 标准/ABI 符合性测试框架：围绕官方标准条款搭建 slotA 参照库 vs DUT 被测库双槽对照与变异测试走 `gemm-abi-std-testing`。
- 跨架构浮点数值一致性：x86 与鲲鹏计算结果不一致的四层误差栈（代码未定义行为/编译变换/数学库/并行归约顺序）排查与 L0–L3 验收走只读知识库 `kunpeng-precision-optimization`（模型推理准确率回归题对比另走 `model-precision-analysis`）。
- 自动调优器与预取策略诊断：搜索维度在特定形状退化时补最小台阶走 `tuner-degenerate-axis`；只读调查已有 L1/L2 软件预取策略与跨架构差异走 `analyze-prefetch-policy`（插入或改写预取指令另走 `prefetch-optimization`）。

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`analyze-prefetch-policy`](analyze-prefetch-policy/SKILL.md) | `kpbot-bench-kernel-precision` | public | 当需要读取 C/C++、Rust 或汇编程序的 L1/L2 软件预取策略，或比较该预取策略的 x86-64 与 AArch64 实现时使用 |
| [`gemm-abi-std-testing`](gemm-abi-std-testing/SKILL.md) | `kpbot-bench-kernel-precision` | public | 标准符合性测试框架搭建方法论：官方标准条款驱动判定 + 双槽对照（slotA 参照库 / DUT 被测库）+ 确定性 seed 派生 + 多通道判定 + 变异测试度量套件完整性 + 多平台一键 CI 与基线 CSV 回归判定 |
| [`kernel-business-performance-validation`](kernel-business-performance-validation/SKILL.md) | `kpbot-bench-kernel-precision` | public | 在数据库查询或服务请求中，验证编解码等计算算子（kernel）优化的实际业务性能收益 |
| [`kunpeng-precision-optimization`](kunpeng-precision-optimization/SKILL.md) | `kpbot-bench-kernel-precision` | public | 跨架构（x86 ↔ ARM/鲲鹏）计算结果不一致的定位与精度调优（只读知识库）： 四层误差栈（应用代码未定义行为 / 编译器变换 / 数学库实现 / 并行归约顺序）的判定与排查顺序， 精度优先编译选项集与 -ffp-compatibilit… |
| [`tuner-degenerate-axis`](tuner-degenerate-axis/SKILL.md) | `kpbot-bench-kernel-precision` | public | 工作场景：参数化自动调优器的某个搜索维度在特定形状上退化时，识别退化形态、 判断是否有害，并通过补最小台阶恢复可达搜索空间 |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/benchmark-methodology/kernel-precision/**`
