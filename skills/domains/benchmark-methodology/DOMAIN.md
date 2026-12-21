# 基准方法论域

基准协议、统计设计、性能工程方法与跨架构精度一致性（领域范围见 [仓库结构与技能规范 §4](../../../docs/governance/repo-structure.md)）。

本域已按子领域拆分（[仓库结构 §1.2](../../../docs/governance/repo-structure.md)）：**每个子领域是一个目录、一个可单独安装的插件，也是一个负责人边界**。子领域在 [`domain.yaml`](domain.yaml) 中登记（插件名、范围、owners），各子领域目录下的 `DOMAIN.md` 记录其成员、域内路由与评审口径。跨领域通用的七阶段性能优化实验纪律（`opt-*`）位于 [`skills/tools/`](../../tools/README.md)（随 kpbot-tools-opt-discipline 发布）。技能一律按名引用，安装后与其他技能平铺同级。

## 子领域

<!-- BEGIN GENERATED:subdomains (tools/build_domain_docs.py) -->
| 子领域 | 目录 | 插件 | 技能数 | 范围 |
|---|---|---|---|---|
| [重放压测、相位隔离与评测任务基建](replay-harness/DOMAIN.md) | `replay-harness/` | `kpbot-bench-replay-harness` | 6 | mem0+Milvus LOCOMO 基准套件的多 runner NUMA 拓扑分片、ingestion/qa 相位隔离、Milvus 黄金卷 clone 复用、seed 期写放大与索引就绪稳定、组内/组间 CV 统计设计，以及现有评测接成 EAT 多轮优化任务入口 |
| [Benchmark 多轮波动归因](variance-attribution/DOMAIN.md) | `variance-attribution/` | `kpbot-bench-variance-attribution` | 3 | 基于 benchmark-comparison/v1 快慢样本只读归因工作量差异、CPU 执行效率（CPI/频率）变化与关键路径等待（调度/节流/锁/I/O） |
| [算子业务收益验证、标准符合性测试与跨架构精度](kernel-precision/DOMAIN.md) | `kernel-precision/` | `kpbot-bench-kernel-precision` | 5 | 计算算子在真实查询/请求中的端到端业务收益验证、官方标准条款驱动的双槽 ABI/标准符合性测试框架、跨架构（x86↔ARM/鲲鹏）四层浮点误差定位与精度验收、自动调优器退化轴修复及软件预取策略只读调查 |

整域安装用 bundle 插件 `kpbot-benchmark-methodology`（依赖上表全部插件，本身不含技能）。
<!-- END GENERATED:subdomains -->

## 安装

- 单个子领域：Claude Code 用 `/plugin install <插件>@kpbot-marketplace`；install.sh 用 `bash install.sh project <claude|opencode|codex|dsh> --plugins <插件>[,<插件>...]`。三个子领域插件均零外部插件依赖，可按需独立安装（注：`kpbot-bench-variance-attribution` 支持 `claude / opencode / codex / trae / workbuddy`，不含 `dsh` 平台；`dsh` 下请单独安装其余两个子领域插件或安装整域 bundle `kpbot-benchmark-methodology`）。
- 整个领域：安装 bundle 插件 kpbot-benchmark-methodology。
- 不带 `--plugins` 时，安装器仍安装全部插件（含本域全部子领域），行为与拆分前一致。

## 跨子领域路由

- 多 runner NUMA 拓扑分片、ingestion/qa 相位隔离、黄金卷 clone 复用、seed 期稳定性工程、组内/组间 CV 统计设计，或把既有 benchmark 封装成 EAT 自动优化任务 → [重放压测与评测基建子领域](replay-harness/DOMAIN.md)（kpbot-bench-replay-harness）
- Linux benchmark 多轮快慢样本波动归因（工作量差异 vs CPU 执行效率 vs 调度/锁/I/O 等待） → [Benchmark 波动归因子领域](variance-attribution/DOMAIN.md)（kpbot-bench-variance-attribution）
- 算子优化在数据库查询/服务请求中的业务端到端收益验证、双槽 ABI/标准符合性测试框架、跨架构（x86 ↔ 鲲鹏）浮点结果不一致排查与精度验收、自动调优器退化轴修复或软件预取策略只读调查 → [算子业务验证、符合性测试与跨架构精度子领域](kernel-precision/DOMAIN.md)（kpbot-bench-kernel-precision）
- 跨领域通用实验测量纪律（`opt-onboarding-and-baseline`、`opt-measurement-infra`、`opt-bottleneck-mining` 等） → kpbot-tools-opt-discipline（位于 [`skills/tools/`](../../tools/README.md)）

## 目录约定

- 领域根目录只放 `domain.yaml`、`DOMAIN.md` 与已登记的子领域目录；子领域目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json`、成员技能目录（以及不参与安装的子域级路由评估集 `evals/`），不放共享的 `references/`、`scripts/`（`tools/validate_catalog.py` R10）。
- 用例镜像的构建上下文取 `skills/`（从 `cases/<case>/` 起上溯六级 `../../../../../..`），`dockerfile` 与 `COPY` 路径以 `domains/benchmark-methodology/<subdomain>/<skill>/` 为前缀。
- 新增技能：放进对应子领域目录，`skill.yaml` 声明 `domain: benchmark-methodology`、`subdomain: <子领域>`、`package: <子领域插件>`（R11）；正文按名提到的其他插件技能写进 `requires` 或 `suggests`（R12）。
- 成员表与子领域索引由 `tools/build_domain_docs.py` 生成，不手改；手写内容放在生成区块之外。

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 子领域 | 发布插件 | description 首句 |
|---|---|---|---|
| [`analyze-prefetch-policy`](kernel-precision/analyze-prefetch-policy/SKILL.md) | 算子业务收益验证、标准符合性测试与跨架构精度 | `kpbot-bench-kernel-precision` | 当需要读取 C/C++、Rust 或汇编程序的 L1/L2 软件预取策略，或比较该预取策略的 x86-64 与 AArch64 实现时使用 |
| [`benchmark-cpu-efficiency-variance`](variance-attribution/benchmark-cpu-efficiency-variance/SKILL.md) | Benchmark 多轮波动归因 | `kpbot-bench-variance-attribution` | 当 Linux benchmark 的工作量和单位工作量指令数已可比，需要判断波动是否由同样工作在 CPU 上执行更久引起时使用 |
| [`benchmark-golden-volume-replay`](replay-harness/benchmark-golden-volume-replay/SKILL.md) | 重放压测、相位隔离与评测任务基建 | `kpbot-bench-replay-harness` | mem0/milvus LOCOMO benchmark harness 的黄金卷 + clone 复用轮：build 轮把 Milvus 底库 finalize （flush + compaction）后 seal 成黄金卷，复用轮 pr… |
| [`benchmark-multirunner-topology`](replay-harness/benchmark-multirunner-topology/SKILL.md) | 重放压测、相位隔离与评测任务基建 | `kpbot-bench-replay-harness` | mem0/milvus LOCOMO benchmark harness 的多 runner 分片 + NUMA 拓扑：MEM0/RUNNER 互为整数倍 （RUNNER>MEM0 共享全部 mem0 + user 均衡连续区间切分，MEM… |
| [`benchmark-phase-isolation`](replay-harness/benchmark-phase-isolation/SKILL.md) | 重放压测、相位隔离与评测任务基建 | `kpbot-bench-replay-harness` | mem0/milvus LOCOMO benchmark harness 的相位隔离：把"写与读混跑"的 trace-stress-replay 负载切成 干净的 ingestion / Milvus 索引就绪屏障 / qa 窗口，用 ba… |
| [`benchmark-seed-stability`](replay-harness/benchmark-seed-stability/SKILL.md) | 重放压测、相位隔离与评测任务基建 | `kpbot-bench-replay-harness` | mem0/milvus LOCOMO benchmark harness 的 seed 阶段稳定性工程：关闭 Milvus auto compaction 压住 seed 期写放大、 seed 资源 boost 在索引构建期临时提资源、放宽… |
| [`benchmark-statistical-design`](replay-harness/benchmark-statistical-design/SKILL.md) | 重放压测、相位隔离与评测任务基建 | `kpbot-bench-replay-harness` | mem0/milvus LOCOMO benchmark harness 的统计设计：数据池一致性优先的方案 C（每组 build+seal 存档轮不计分 + 若干黄金卷 clone 复用轮为数据点）、组内 CV 与组间 CV 分解（样本标… |
| [`benchmark-wait-variance`](variance-attribution/benchmark-wait-variance/SKILL.md) | Benchmark 多轮波动归因 | `kpbot-bench-variance-attribution` | 当 Linux benchmark 的工作量和 CPU 执行成本已可比，需要判断波动是否由调度延迟、cgroup 节流、锁、I/O、缺页、GC 停顿或下游等待引起时使用 |
| [`benchmark-workload-variance`](variance-attribution/benchmark-workload-variance/SKILL.md) | Benchmark 多轮波动归因 | `kpbot-bench-variance-attribution` | 当 Linux benchmark 的快慢样本已有同口径工作量和耗时记录，需要判断波动是否由实际工作量、输入混合、重试或执行路径变化引起时使用 |
| [`gemm-abi-std-testing`](kernel-precision/gemm-abi-std-testing/SKILL.md) | 算子业务收益验证、标准符合性测试与跨架构精度 | `kpbot-bench-kernel-precision` | 标准符合性测试框架搭建方法论：官方标准条款驱动判定 + 双槽对照（slotA 参照库 / DUT 被测库）+ 确定性 seed 派生 + 多通道判定 + 变异测试度量套件完整性 + 多平台一键 CI 与基线 CSV 回归判定 |
| [`kernel-business-performance-validation`](kernel-precision/kernel-business-performance-validation/SKILL.md) | 算子业务收益验证、标准符合性测试与跨架构精度 | `kpbot-bench-kernel-precision` | 在数据库查询或服务请求中，验证编解码等计算算子（kernel）优化的实际业务性能收益 |
| [`kpbot-eat-task-prepare`](replay-harness/kpbot-eat-task-prepare/SKILL.md) | 重放压测、相位隔离与评测任务基建 | `kpbot-bench-replay-harness` | 当用户已有 benchmark，想让 EAT 围绕它做多轮性能优化时使用 |
| [`kunpeng-precision-optimization`](kernel-precision/kunpeng-precision-optimization/SKILL.md) | 算子业务收益验证、标准符合性测试与跨架构精度 | `kpbot-bench-kernel-precision` | 跨架构（x86 ↔ ARM/鲲鹏）计算结果不一致的定位与精度调优（只读知识库）： 四层误差栈（应用代码未定义行为 / 编译器变换 / 数学库实现 / 并行归约顺序）的判定与排查顺序， 精度优先编译选项集与 -ffp-compatibilit… |
| [`tuner-degenerate-axis`](kernel-precision/tuner-degenerate-axis/SKILL.md) | 算子业务收益验证、标准符合性测试与跨架构精度 | `kpbot-bench-kernel-precision` | 工作场景：参数化自动调优器的某个搜索维度在特定形状上退化时，识别退化形态、 判断是否有害，并通过补最小台阶恢复可达搜索空间 |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`domain.yaml`](domain.yaml)
- 评审范围：`skills/domains/benchmark-methodology/**`
