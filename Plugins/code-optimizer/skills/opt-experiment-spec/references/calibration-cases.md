# 标定案例：14 份历史 spec/plan 的结构与数字链

本文件回答两个问题：历史实验文档长什么样（结构共性），以及它们的数字在什么条件下成立
（数字链）。模板的通用性来自提取共性，而数字只在各自条件下可引用。

## 1. 素材构成

标定项目素材 下有 7 组配对的实验文档，共 14 份：`-design.md` 是 spec
（设计与判据），无后缀的是 plan（实施计划）。日期分布为 2026-07-10 三组、2026-07-13 四组。
文档规模：spec 15–92 行，plan 46–476 行。

另有两份独立证据：标定项目实验计划《2026-07-14-evbuffer-drain-aarch64-compact-reference-chain.md》
（322 行，最完整的 plan，含代码级步骤）与 标定项目的性能研究记录（41 行，性能研究记录，
展示"差异点收敛 → 热点分布 → 机制细化 → 潜在方案"的研究节奏）。

## 2. 14 份文档的章节骨架（行数为原文总行数）

| # | 文档 | 类型 | 行数 | 章节骨架 |
|---|---|---|---|---|
| 1 | `2026-07-10-evbuffer-add-performance-design.md` | spec | 92 | Goal / Scope and invariants / Branch and synchronization model / Measurement protocol / Correctness protocol / Optimization cycle / Failure handling |
| 2 | `2026-07-10-evbuffer-add-empty-callback-design.md` | spec | 58 | Goal / Evidence / Considered Approaches / Counter Invariant / Testing |
| 3 | `2026-07-10-evbuffer-add-hot-width-copy-design.md` | spec | 59 | Goal / Evidence / Considered Approaches / Implementation Boundary / Validation |
| 4 | `2026-07-13-evbuffer-add-aarch64-leaf-design.md` | spec | 62 | Goal / Evidence / Design / Boundaries / Validation |
| 5 | `2026-07-13-evbuffer-add-len5-leaf-cache-design.md` | spec | 33 | Goal / Evidence / Design / Validation |
| 6 | `2026-07-13-evbuffer-add-short-metadata-cache-design.md` | spec | 32 | Goal / Evidence and choice / Semantic boundary / Acceptance |
| 7 | `2026-07-13-evbuffer-drain-empty-callback-design.md` | spec | 15 | Goal and success criteria / Design / Validation |
| 8 | `2026-07-10-evbuffer-add-small-copy.md` | plan | 476 | 头部三行 / Global Constraints / Task 1–6（RED、正确性覆盖、实现、目标机正确性、A/B 验收、accept/reject） |
| 9 | `2026-07-10-evbuffer-add-empty-callback.md` | plan | 65 | 头部三行 / Global Constraints / Task 1–3 |
| 10 | `2026-07-10-evbuffer-add-hot-width-copy.md` | plan | 65 | 头部三行 / Global Constraints / Task 1–3 |
| 11 | `2026-07-13-evbuffer-add-aarch64-leaf.md` | plan | 162 | 头部三行 / Global Constraints / Task 1–2（实现、目标机 rapid gate） |
| 12 | `2026-07-13-evbuffer-add-len5-leaf-cache.md` | plan | 55 | 头部三行 / Global Constraints / Task 1–4（RED、实现、目标机、集成） |
| 13 | `2026-07-13-evbuffer-add-short-metadata-cache.md` | plan | 54 | 头部三行 / Global Constraints / Task 1–4 |
| 14 | `2026-07-13-evbuffer-drain-empty-callback.md` | plan | 46 | 头部三行 / Global Constraints / Task 1（五步） |

## 3. 结构共性

- **spec 开头稳定**：7/7 以 Goal（或 Goal and success criteria）开头；5/7 紧接 Evidence，
  #1 接 Scope and invariants、#7 直接进 Design。说明"目标 + 先验证据"是常见起点但不强制同序。
- **spec 收尾稳定**：6/7 以 Validation / Testing / Acceptance 类末节收尾（#1 例外，以
  Failure handling 收尾），把"怎么算过"放在最后。
- **没有一份是九节全量**：#1 覆盖 7 节（Goal/Scope/Branch/Measurement/Correctness/
  Optimization cycle/Failure handling），是唯一写了 Branch 与 Measurement 的 spec；但它没有
  独立 Evidence 节与二阶段触发节（它把重心放在协议与流程，未列 profile 数字）。其余 6 份是
  3–5 节的精简版。九节模板是两类文件的合题，并有意收紧：精简版可删节，但 Evidence 不可省——
  唯一的长版 #1 也没有单列 Evidence。
- **plan 的五要素 8/8 一致**：blockquote 执行指令 + Goal/Architecture/Tech Stack 三行 +
  Global Constraints + Task（8/8 带 Files，6/8 带 Interfaces）+ `- [ ]` 步骤。
- **plan 粒度差异大**：Task 数 1–6，复选步骤 5–22；`Interfaces` 只在 6/8 份出现（len5 与
  metadata 未写）；显式 `Expected:` 行只在 #8（15 处）、#11（2 处）与 chain plan（6 处）出现，
  其余 plan 用 "expect PASS" 之类行内措辞。模板把 Files/Interfaces/Expected 全部升为硬要求，
  属于有意的收紧。
- **禁合入约定 6/8 显式**：6 份 plan 明写"文档只留实验分支 / 不进 dev"或"Exclude experiment
  documents"；hot-width 与 drain-empty-callback 两份只靠"只提交 production/test 文件"隐含。
  集成时只 cherry-pick production/test 提交（见 #8 的 Task 6 与 #11–13 的集成 Task）。

## 4. 三个代表案例

### 案例 A：覆盖节数最多的长版 spec（#1 performance-design，92 行）

七节正文覆盖：目标（≥5% 提升 + 其它基准回退 ≤2%）、范围与不变量、分支与同步模型
（`dev` 为稳定线，一个可证伪假设一支，本地编译后推 `bench` 远端，目标机
`/home/<user>/libevent` 检出）、测量协议（基线与候选分树构建、绑同一物理 CPU、预热后
交替、11 个主样本与 7 个 guard 样本、median+MAD+bootstrap CI）、正确性协议、八步优化循环、
失败处理。要点：**分支同步模型与测量协议写在同一份文档里**，长周期实验才可复现。

### 案例 B：因果链最完整的 spec（drain design，140 行）

结构为 目标 / 非目标 / 已验证的因果链 / 方案 / 正确性与多线程约束 / 验证方案 / 第二阶段触发。
它示范了两件事：①因果链可用"双配置对照 + brk 量化 + perf 调用链 + 分配策略机制"四段拼成；
②预测必须标注"待实验验证的预测，不作为已成立结论"。其数字链见 §5。

### 案例 C：目标机验证独立成 Task 的 plan（#11 aarch64-leaf，162 行）

Task 1 是 AArch64 leaf 实现（含代码、编译与 focused 回归、commit），Task 2 是目标机验证：
建隔离 worktree → `build.sh` → 反汇编确认 → **5 对 CPU-0 预筛**（不过门禁立即 reject）→
**11 对正式均值**（候选均值须 < dev 均值 × 0.98）→ 等操作 perf 证据 → 性能门禁通过后才跑
54 项 CTest、ASan/UBSan 与四条 guard → 决定集成。要点：预筛先于正式、正确性后置，
是节省目标机时间的主要手段。

## 5. 数字链（数字 / 条件 / 出处行）

| 数字 | 条件 | 出处 |
|---|---|---|
| 32.17 ns/op | AMD 9755 已知最好结果（对照目标） | `docs/2026-07-14-evbuffer-drain-aarch64-compact-reference-chain-design.md` L14 |
| ~77.1 ns/op | Kunpeng 950 默认构建，drain 基准 `-n 4096000` | 同上 L40 |
| ~27.3 ns/op | 同机、`MALLOC_TRIM_THRESHOLD_=-1` | 同上 L41 |
| ~0x505000（≈5.02 MiB） | 单 batch 最后一次 `brk` 收缩量，`-n 4096` | 同上 L42 |
| ~231 us（≈56.4 ns/op） | 上述收缩耗时折算 | 同上 L43 |
| 5119 个 chain / 4096 次 batch | 每 12 次 drain 创建 15 个 reference chain | 同上 L28 |
| 48 B + 16 B = 64 B | chain 与 reference 结构体大小 | 同上 L31–34 |
| 1024 B | 通用分配对不足 1024 B 请求提升到 `MIN_BUFFER_SIZE` | 同上 L36 |
| ~5.08 MiB → ~0.39 MiB（约 13 倍） | **预测，待验证**；AArch64 glibc 把 64 B 请求放进约 80 B chunk | 同上 L80 |
| 6.97% | 目标 profile 中 pair store 的样本占比 | `experiment-docs/2026-07-10-evbuffer-add-empty-callback-design.md` L12 |
| 26.45% | 基线采样周期花在 Kunpeng libc `memcpy` | `experiment-docs/2026-07-10-evbuffer-add-hot-width-copy-design.md` L11 |
| 1.43% | 第一个实验（编译器开关）的均值提升 | 同上 L12 |
| IPC 5.45 → 5.19，均值回退 0.34% | 第二个实验（跳转表+逐字节复制） | 同上 L15–17 |
| 7.4218 / 7.2734 ns/op | `dev` 均值 / 候选须低于的上限（×0.98） | 同上 L48 |
| 76.9714 ns/op | drain 空回调实验的 RED 基线均值 | `experiment-docs/2026-07-13-evbuffer-drain-empty-callback-design.md` L15 |
| 35.596e9 指令 / 6.688e9 周期 | 400M 次调用，目标 commit `f6e2c3c8` | `experiment-docs/2026-07-13-evbuffer-add-aarch64-leaf-design.md` L12–13 |
| 5.34% / 2.09% / 0.16% | frontend stall / backend stall / L1D miss | 同上 L13–14 |
| 90% | 长度 2/4/5/6 占调用比例 | 同上 L19 |
| 50% | 五字节 add 占基准比例 | `experiment-docs/2026-07-13-evbuffer-add-len5-leaf-cache-design.md` L11、`experiment-docs/2026-07-10-evbuffer-add-hot-width-copy-design.md` L13–14 |
| 67.91% / 17.29% | 被接受 cycle-5 profile 中短 leaf 的周期占比 / 复制后依赖 load 的 leaf 样本占比 | `experiment-docs/2026-07-13-evbuffer-add-len5-leaf-cache-design.md` L10–13 |
| 12.77% | cycle-7 基线中重载 `chain->off` 的 leaf 样本占比 | `experiment-docs/2026-07-13-evbuffer-add-short-metadata-cache-design.md` L10 |
| 54 项 | CTest 全量用例数 | `experiment-docs/2026-07-10-evbuffer-add-empty-callback.md` L64、`experiment-docs/2026-07-13-evbuffer-add-aarch64-leaf.md` L158 |
| 350 vs 180 ns/op | tokenize 接口在 950 与 9755 上 | `docs/标定项目记录` L22 |
| 18% vs 4% | malloc+free 热点占比，950 vs 9755 | 同上 L36 |
| 65% | perf 中 free 阻塞指令 lsr/ldr 占比 | 同上 L39 |
| 644832 vs 402063 | perf stat cache-misses，950 vs 9755 | 同上 L40 |

## 6. 引用纪律

- 上表数字**只在所列条件下成立**；跨机器、跨构建、跨 benchmark 参数不得直接比较。
- 两处口径差异要显式记住：早期实验用 median + bootstrap 95% CI + 5% 门槛
  （small-copy L16–17、L353–394），后期实验用 arithmetic mean + 2% 门槛
  （drain-empty-callback design L5；aarch64-leaf design L7）。历史数字可作"该项目的收益形态"
  引用，不能当作新实验的门槛依据。
- 精简版 spec（3–5 节）缺 Branch/Measurement/Failure 节，说明它们的风险由 plan 的
  Global Constraints 暂时代偿；模板要求两者都写，正是为了避免这种代偿失效。
