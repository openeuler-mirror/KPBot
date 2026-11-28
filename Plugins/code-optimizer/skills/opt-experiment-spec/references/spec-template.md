# spec 模板：性能实验的设计与判据文档

spec 回答三个问题：为什么做（Evidence）、允许动哪里（Scope and invariants）、凭什么算成功
（Goal / Measurement / Correctness / Failure handling）。plan 只负责"怎么做"。同一实验跨多轮
cycle 时，spec 的判据是唯一事实源：命令可以改，判据改动必须显式记录并重跑 RED。

## 1. 可直接复制的九节骨架

```markdown
# <主题> 设计
日期：<YYYY-MM-DD>
基线：<稳定分支 + commit>
（对照基线：<机器/项目/历史最好结果>，如适用）

## Goal
<主指标 + 比较方向 + 门槛 + 样本量/统计量 + guard 阈值，一行可判定>

## Scope and invariants
- 允许改的：<文件/函数/编译条件>
- 不变量（必须保留）：<API/ABI/锁/回调/所有权/错误路径>
- 非目标（明确不做）：<禁止的手段与禁止改动的文件>

## Evidence
- <数字>（条件：机器 + 构建 + 命令 + 轮次）
- 因果链：现象 → 量化 → 调用链/计数器 → 机制 → 预测（预测必须标"待验证"）
- 已排除候选：<方案 → 排除理由>

## Branch and synchronization model
- 稳定线：<dev>；实验分支：一个可证伪假设一支
- 同步方式：<本地 commit → push → 目标机 fetch/checkout>
- 进入 <dev> 的充要条件：<全部门禁的 AND>

## Measurement protocol
- 构建：基线与候选分树构建、同一构建脚本
- 取数：绑核、预热次数、样本数、交替顺序
- 统计：主统计量 <median/mean>、辅统计量 <MAD/CI>、置信区间口径
- 计数：<perf stat 计数器清单>；profiling：<perf record/report/annotate>
- guard：<工作负载清单 + 允许回退阈值 + 升级样本的条件>

## Correctness protocol
- 全量：<测试命令>
- 聚焦：<新增或复用的用例名>
- 内存安全：<ASan/UBSan 构建参数>
- 判定：任一失败即 reject，且性能验证在失败后停止

## Optimization cycle
1. 锁最新稳定线并记录基线分布
2. profile 基线，定位主导剩余成本
3. 提出一个假设与预期计数器变化
4. 把现有基准当失败测试（RED）
5. 最小改动实现
6. 本地编译 → 同步 → 目标机测试
7. 同一 A/B 协议重测并重采 profile
8. 按固定门禁 accept/reject，记录原始结果、统计结果、计数器变化、正确性状态、下一瓶颈

## Failure handling
- 噪声/不可判：不当作胜利，加样本或换安静 CPU
- 正确性失败：停止性能验证，转根因分析
- 性能未达标：回到最新稳定线，不叠加第二个改动
- 同一架构三次实现失败：停止该方向，要求新 profile 驱动的新假设

## 二阶段触发条件
<条件 1 且 条件 2 且 条件 3：必须重新采集 profile + 禁止复用旧热点比例>
```

## 2. 逐节填写规则

| 节 | 必须写 | 机械判据 |
|---|---|---|
| Goal | 主指标、比较方向、门槛、样本量、统计量、guard 阈值 | 含数字与 `<`/`>`/`%`；无"尽量/合理/明显" |
| Scope and invariants | 允许改的表面、不变量清单、非目标 | 不变量 ≥3 条，每条能对应测试或代码路径 |
| Evidence | 数字 + 条件 + 因果链；已排除的候选 | 每条证据可回到一条命令或一个文件；预测单独标注 |
| Branch and sync | 稳定线、分支命名规则、同步方式、进 dev 条件 | 分支与 commit 可核对；进 dev 条件与 Goal 一致 |
| Measurement | 构建隔离、绑核、预热、样本数、统计量、CI、计数器 | 样本数与统计量是数字；guard 阈值是百分比 |
| Correctness | 全量测试命令、聚焦用例、sanitizer、失败判定 | 有具体命令或用例名，不写"跑一下测试" |
| Optimization cycle | 固定八步序列 | 每步都能映射到 plan 的 Task |
| Failure handling | 现象 → 动作，至少覆盖 noise/correctness/miss/三次失败 | 每条都有明确动作，不写"视情况" |
| 二阶段触发 | AND 条件、重采 profile 的强制要求、阶段二不变量 | 条件含"且"；含"禁止复用"字样 |

## 3. Goal 的两种口径（必须选一种并写死）

**绝对目标（与外部最好结果比）**

> 在 Kunpeng 950 默认环境（不加 malloc 环境变量）下，`bench_kvrocks_evbuffer_drain -n 4096000`
> 至少 7 次运行的中位数低于 AMD 9755 已知最好结果 32.17 ns/op；单次最好值不作为成功依据。

条件：Kunpeng 950 / 默认 allocator / 固定 benchmark 参数 / ≥7 次运行 / 中位数为主判据。
（出处：标定项目记录《2026-07-14-evbuffer-drain-aarch64-compact-reference-chain-design.md》 L11–14、L134。）

**相对目标（与上一基线比）**

> 目标机 Kunpeng 920G AArch64、仓库 `build.sh` 的 Release 配置下，`evbuffer_add` 的 median
> `ns_per_op` 相对最新稳定 `dev` 提升 ≥5%，四项 guard 基准回退 ≤2%；主指标取 11 个有效
> 样本、median 为主判据、保留 MAD 与原始样本、bootstrap 95% CI 需排除 0。

条件：同一构建脚本 / 绑同一物理 CPU / 交替执行 / 11 样本 / bootstrap CI。
（出处：`experiment-docs/2026-07-10-evbuffer-add-performance-design.md` L5–7、L35–50；
`experiment-docs/2026-07-10-evbuffer-add-small-copy.md` L16–17。）

同一项目内两次实验分别用了 median+CI 与 arithmetic mean 两种口径——两种都能用，但**同一实验
的判据、跨 cycle 的判据不得静默切换**；换口径等于换门禁，必须重立 RED。

## 4. Evidence 的因果链写法（示范）

一条合格的证据链要能从"现象"推到"机制"，并把预测与已成立结论分开。以下结构来自 drain 案例
（标定项目记录《2026-07-14-evbuffer-drain-aarch64-compact-reference-chain-design.md》 L26–88），条件为 Kunpeng 950 默认构建：

1. **现象**：默认约 77.1 ns/op，`MALLOC_TRIM_THRESHOLD_=-1` 约 27.3 ns/op——差异指向 trim。
2. **量化**：单 batch 最后一次 `brk` 收缩约 `0x505000`（≈5.02 MiB），耗时约 231 us，
   折算约 56.4 ns/op。
3. **调用链**：perf 显示 `evbuffer_drain → free → systrim → brk → unmap/zap/page/memcg/free`。
4. **机制**：每个 reference chain 只需 64 B（chain 48 B + reference 16 B），但通用分配把
   不足 1024 B 的请求提升到 `MIN_BUFFER_SIZE`，于是每个 64 B 对象实际申请 1024 B。
5. **预测（待验证）**：每 batch 堆占用约 5.08 MiB → 约 0.39 MiB（约 13 倍），并减少 trim、
   页表与 memcg 工作。原文明确标注"这些是待实验验证的预测，不作为已成立结论"。

写法要求：数字后紧跟条件括号；预测单独一段并标注"待验证"；不得把预测混进 Evidence 结论。
反例：只写"发现 free 很慢，可能是分配器问题"——没有量化、没有调用链、没有预测标注。

## 5. 二阶段触发条件写法

阶段二不是"再优化一轮"，而是有前置事实的受控分支。模板：

```markdown
## 二阶段触发条件

以下条件同时满足（条件 1 且 条件 2 且 条件 3）才启动阶段二：
1. 第一阶段功能测试全部通过；
2. 第一阶段的因果验证符合预期（<列出具体计数器/调用链判据>）；
3. 默认环境下主指标仍未达到门禁。

启动前置：必须重新采集阶段一之后的 profile，禁止复用阶段一之前的热点比例推导阶段二方案，
因为第一阶段会改变各成本项的相对比例。
阶段二必须保留 <通用 fallback / 语义不变量>，并重新验证 <cleanup、多线程、回调> 语义。
```

（出处：标定项目记录《2026-07-14-evbuffer-drain-aarch64-compact-reference-chain-design.md》 L136–140。）

## 6. 常见误填

1. 把 Goal 写成"提升性能""优化热点"——无法判定，直接退回。
2. Scope 只写"改哪个函数"，不写不变量——实现阶段会顺手改到锁或回调路径。
3. Evidence 拿百分比当结论：某函数 self 占比上升不等于回归，先看绝对时间与调用链。
4. Measurement 不写样本量与统计量，只在 plan 里写"多跑几次"。
5. 二阶段触发只写"如果没达标就继续"，没写必须重采 profile——等于允许用过期热点。
6. 判据在 cycle 中途放宽（如把主指标门槛从 2% 改成 1%）——会让失败实验被解释成成功。
