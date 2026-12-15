---
name: opt-acceptance-gate
description: >
  工作场景：性能优化实验的预注册、接受/拒绝门禁与拒绝台账——把"改完看着快了"变成可机械复检的放行决定。
  适用于：优化分支已实现、要在合入 dev 前判定接受还是拒绝；测量开始前要写死 RED 与阈值；
  要确认改动在反汇编/计数器上真的生效；要留被拒实验的台账并执行"同一方向 3 次失败即停"。
  覆盖：一分支一假设、固定核与负载、5 对交替预筛、11 对主测、算术均值/中位数 + bootstrap 95% CI、
  主指标 >2% 且各 guard ≤1%、CTest + sanitizer 全量、机制核对、分支模型与 squash 合入。
  不适用：实现前用便宜证据证伪候选（属 opt-candidate-falsification）；只做交替执行与健康度判定
  （属 alternating-ab-protocol）；mem0/milvus 专用统计设计（属 benchmark-statistical-design）；
  连候选二进制都还没有（此时没有验收对象）。
---

# opt-acceptance-gate — 实验预注册与接受/拒绝门禁

性能实验的**预注册、接受/拒绝门禁与拒绝台账**。本 skill 只回答一个问题：这个候选该不该进
`dev`，依据是什么，失败的那一版留下了什么。

## 核心原则

1. **预注册先于测量。** 阈值、guard 集合、采样对数、统计口径必须在看到候选数字之前落盘；否则
   "挑一个好看的指标"就是默认行为。
2. **门禁是 AND，没有补偿。** 主指标超额不能抵 guard 回归，性能不能抵正确性，正确性不能抵机制。
3. **机制先于收益。** 反汇编/计数器没看到预期变化，再漂亮的提速也只是无法归因的数字。
4. **拒绝与接受同等重要。** 负结果进台账；同一方向连续失败达到阈值就停方向，不靠沉没成本续命。
5. **"不结论"是合法结论。** 噪声区、样本缺失、健康度不过的轮次判 `inconclusive`，不当成小赢。

## 何时使用（触发词）

- 候选分支已实现并构建出候选二进制，要给出 `accept` / `reject` 判定。
- 新实验开工前要先写预注册单（RED 基线、门禁阈值、guard 清单、采样规模）。
- 有人追问"这个 2% 是真的吗"，需要用统计口径 + 机制证据回答。
- 要核对改动是否真的进入生成代码（反汇编/计数器），而不是被编译器折叠或走回原路径。
- 要补拒绝台账、执行"同一方向 3 次失败即停"，或回答"这个方向还值得做吗"。
- 触发词：验收、放行门禁、预注册、RED、接受/拒绝、负结果台账、guard 回归、cycle 判定。

## 不适用

- **实现前**想先排除不成立的假设 → `opt-candidate-falsification`：那边用便宜证据阶梯证伪，本 skill
  面对的是已实现、有候选二进制的实验，两者是"实现前/实现后"的分工。
- 只需要交替执行与健康度判定 → `alternating-ab-protocol`：它是测量层（交替、CV、单调漂移、方向一致性），
  本 skill 只消费它的输出，不重写协议。
- mem0/milvus LOCOMO 场景的组内/组间 CV 统计设计 → `benchmark-statistical-design`。
- 要回答"哪条指令/哪次缓存未命中贡献了收益" → `opt-instruction-attribution`（独立 PR 待合入；未合入时按下方兜底规则处理）：本 skill 只做门禁所需的最小
  机制核对（预期变化在不在），不做完整指令级归因。
- 反例：只跑一次冒烟就要下结论；改的是功能行为而非性能；候选还没构建出来；用本 skill 替代正确的
  基准测量（没有交替执行的单侧数字不能进本门禁）。

## 输入

1. `dev` 基线二进制与候选二进制：独立源码/构建树、同一份 `build.sh` Release 配置。
2. 预注册单（本轮新写或已有草稿）：单假设、RED、阈值、guard 集合、采样对数、统计口径。
3. 环境记录：固定 CPU 编号与 NUMA、`taskset` 命令、warmup 次数、负载参数（如 `-d 3`）。
4. 身份记录：基线 commit、候选 commit、实验分支名、`bench` remote、目标机 worktree 路径。
5. 上一轮台账（同方向已失败次数）与本次 cycle 的 design/plan 文档（只留在实验分支）。

## 流程

### 1. 预注册（测量前必须完成）

写死八项：单假设（一分支一假设）、RED 基线数字、主门禁、guard 门禁、guard 全集合（列表由本轮预注册冻结，门禁/checklist/台账共同引用）、固定核与负载、
采样规模（5 对预筛 + 11 对主测；guard 7 或 11 对，接近阈值加测 15）、统计口径（算术均值或中位数 +
bootstrap 95% CI，二选一写死）。RED 的写法：未改代码时改善为 0%，本身就不达门禁；或由基线派生出
candidate ceiling。**模板与逐项判据见 `references/preregistration-and-gates.md`。**

### 2. 机制预检

用反汇编确认预期变化出现（如长度 5 路径只过一次比较、无 indirect branch、无 post-copy reload），
用同口径计数器确认移动方向。没看到预期变化 → `reject`，不进入统计。判据与反例见
`references/mechanism-and-correctness.md`；需要完整归因时转 `opt-instruction-attribution`（独立 PR 待合入）。
**依赖缺失兜底**：该 skill 未合入时不得伪造其结论，按 `references/mechanism-and-correctness.md` §4 做最小归因，
台账标 `inconclusive` + 待补证据清单，补齐后再落最终判定。

### 3. 执行交替 A/B

交替执行与健康度判定交给 `alternating-ab-protocol`（本 skill 不重复实现，只消费其输出）：先 5 对
预筛，收益不 promising 就停在预筛并留记录；再 11 对主测。健康度不过 → 本轮 `inconclusive`，
加样本或换安静 CPU 重测，**不能把噪声当赢**。

### 4. 统计与判定

按预注册口径计算：算术均值/中位数、bootstrap 95% CI、逐轮方向一致性；主指标 >2% 且 bootstrap 95% CI 下界 >0
（CI 为硬门禁，跨零即 inconclusive），每个 guard 回归 ≤1%。历史案例里 cycle 1 用过"中位数 ≥5% 且 CI 不含 0、guard ≤2%"的更严口径——**以本轮预注册为准**，
不要把两套口径混用。先完成统计计算，再在 §5 正确性全量通过后落最终三态判定：`accept` / `reject` / `inconclusive`。

### 5. 正确性全量

Release `CTest` 全量 + focused 用例 + ASan/UBSan 构建；正确性全量在最终判定前执行，任一失败即 `reject`，先回实验分支查根因。
不接受通过删除断言、跳过用例或修改失败标签让套件变绿。协议与构建参数见
`references/mechanism-and-correctness.md`。

### 6. 合入与分支模型

`dev` 只前进经验证的生产提交：cherry-pick 或 squash 成单个 commit；design/plan 文档留在实验分支，
不随生产提交进 `dev`。拒绝时 `dev` 原地不动，分支与服务器 artifacts 保留记录后清理；不把新猜测叠在
失败分支上。分支与提交操作规程见 `references/ledger-and-case-chain.md`。

### 7. 台账

接受、拒绝、不结论都记一行；写清阈值、实测、判定、原因、下一瓶颈、该方向失败计数。同一方向累计
3 次失败即停止该方向，要求新的 profile 驱动假设。台账字段见 `references/ledger-and-case-chain.md`。

## 放行门禁 checklist（逐条可机械检查）

- [ ] 预注册单在**任何候选测量之前**落盘，含 RED 数字、阈值、guard 全集合、采样对数、统计口径
- [ ] 本轮只有一个假设；diff 只服务该假设，未混入顺手改动
- [ ] 基线与候选来自独立源码/构建树，且用同一份 `build.sh` Release 配置；两个 commit 有记录
- [ ] `taskset` 固定同一物理 CPU，CPU 号与 NUMA 归属有记录；warmup 次数固定且不计入样本
- [ ] 5 对预筛有原始记录；判"不 promising"时留下停止依据，不静默跳到 11 对
- [ ] 11 对主测样本完整；采样失败或缺失不补零计入（按 `alternating-ab-protocol` 的 fail-closed
      契约处理），本轮记 `inconclusive` 并写明原因
- [ ] 统计口径与预注册一致（均值或中位数 + bootstrap 95% CI），没有事后换口径
- [ ] 主指标 >2% 且 bootstrap 95% CI 下界 >0（按预注册口径）；CI 跨 0 判 inconclusive，不得 accept，也不得直接 reject
- [ ] 预注册冻结的每个 guard 均 ≤1%（列表以预注册单为准），且没有用主指标超额去补偿任一 guard
- [ ] 健康度与方向一致性通过（判据见 `alternating-ab-protocol`）；混向或漂移即 `inconclusive`
- [ ] 反汇编/计数器出现预期变化；"更快但机制没生效"不得放行
- [ ] Release `CTest` 全量 PASS；ASan/UBSan 无报告；无删断言/跳过用例/改失败标签
- [ ] 合入只含生产提交（squash），design/plan 文档未进 `dev`
- [ ] 台账已写：判定、阈值、实测、原因、下一瓶颈、该方向失败计数

## 产物/输出契约

- `prereg-<cycle>.md`：测量前落盘的预注册单（字段见 references）。
- `acceptance-record-<cycle>.md`：环境与身份、统计结果、机制证据、正确性证据、判定与理由。
- `ledger.md`：一行一个 cycle；字段固定，拒绝条目不得删除或改写为"未实施"。
- `evidence/`：原始 TSV、统计脚本输出、反汇编摘要、`CTest` 与 sanitizer 日志路径。
- 判定必须三态；禁止只写"效果不错""基本达标"这类不可复核措辞。

## 证据边界与限制

- 标定案例是 libevent `evbuffer` 微基准（Kunpeng AArch64、CPU 0 固定、`-d 3`）；其中的收益百分比与
  profile 占比只在该条件下成立，不是对其他系统的收益承诺，也不是阈值本身的来源。
- 门禁阈值在本案例里变过（cycle 1：主指标 ≥5%、guard ≤2%；后续 cycle：>2%、≤1%）。本 skill 默认
  `>2%` / `≤1%`，历史更严口径仅作参考，实际以本轮预注册为准。
- 5 对预筛的"promising"在素材中没有量化阈值；不得由本 skill 编一个默认值，必须在预注册单里写死。
- 统计口径两套（中位数 + bootstrap、算术均值）在案例中都出现过；默认算术均值并同时报 CI，中位数
  口径须由预注册指定，禁止按结果挑口径。
- 目标机噪声、温度、邻居负载不在本 skill 内建模；健康度判定外包给 `alternating-ab-protocol`。
- 台账中的"3 次失败"只约束同一方向下的实现尝试，不替代重新 profile；素材未给出跨方向累计规则。
- "拒绝分支记录后删除"的清理时机素材只写到"保留供审计"；删除是台账闭环后的动作，见 references。

## 参考

- `references/preregistration-and-gates.md` — 预注册八项、RED 写法、5/11 对采样、统计口径与门禁表。
- `references/mechanism-and-correctness.md` — 反汇编/计数器判据、`opt-instruction-attribution`（独立 PR 待合入）交接、
  `CTest` + sanitizer 协议与禁令。
- `references/ledger-and-case-chain.md` — 台账字段、标定案例数字链（含两次拒绝）、分支模型与反例。
- 相邻 skill：`opt-candidate-falsification`、`alternating-ab-protocol`、`benchmark-statistical-design`；
  `opt-instruction-attribution`（独立 PR 待合入）。

