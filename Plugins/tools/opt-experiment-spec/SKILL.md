---
name: opt-experiment-spec
description: >
  性能实验的实验前文档模板：把一次优化实验写成 spec（假设、判据与测量协议）与 plan
  （可逐项勾选的实施计划）两份文档，给出可直接复制的骨架与逐节填写规则。
  适用：动手改热点代码前要固定"做不做、怎么判定成功"；同一瓶颈要连续多轮 cycle 迭代；
  或需要为已有基线立一条可复核的 RED 门禁。
  触发词：实验 spec、实验设计文档、实施计划、plan 文档、性能实验模板、实验记录、
  cycle 计划、失败处理、二阶段触发、RED/GREEN、guard benchmark。
  不适用反例：只需记录一条已测出的性能数字（那属于测量与归档）；实验已结束、要做
  accept/reject 判定（交给 opt-acceptance-gate，独立 PR 待合入；未合入时按门禁口径自行落三态并注明待复核）；要沉淀的是可复用方法而非一次性
  实验文档（那属于 skill 编写流程）。
---

# opt-experiment-spec — 性能实验 spec 与实施计划模板

## 简介

本 skill 只产出两份**实验前文档**，不写优化代码、不跑实验：

| 文档 | 回答的问题 | 写定后是否可变 |
|---|---|---|
| spec（设计文档） | 为什么做、边界在哪、凭什么判定成功或失败 | 判据只可收紧不可放宽；改判据要另起 cycle |
| plan（实施计划） | 按什么顺序做、每步用什么命令、看到什么才算过 | 步骤可增删；与 spec 冲突时以 spec 为准 |

两份文档都是一次性实验产物，只存在于实验分支；被接受的只有 production/test 改动能进
稳定线 `dev`（见 §产物与输出契约）。

## 何时使用

- 即将对热点函数做多轮实验，但"成功"尚未定义成一个可判定的数字。
- 上一轮实验被接受或拒绝后要开下一轮 cycle，且上一轮的结果要成为下一轮基线。
- 需要把"这次只改这一段、其余路径为什么不变"写成可评审的文字。
- 需要给 baseline 立 RED：让未修改的代码在"新门禁"下先失败一次。
- 有并发、回调、所有权或内存语义需要显式声明为不变量。

以上任一成立就用本模板；只记录数字、或只跑一次基准，不要用。

触发词：实验 spec、实验设计文档、实施计划、plan 文档、性能实验模板、实验记录、
cycle 计划、失败处理、二阶段触发、RED 门禁、guard benchmark。

## 不适用（分工边界）

| 相邻 skill / 流程 | 它负责 | 本 skill 负责 |
|---|---|---|
| `opt-acceptance-gate`（已合入，位于 `Plugins/tools/`） | 实验结束后按门禁做 accept/reject 判定 | 实验开始前写判据与测量协议，为 gate 提供输入 |
| `opt-candidate-falsification` / `opt-quantify-and-decide`（perf-engineering 域，位于 `skills/perf-engineering/`） | 候选排序与证伪、N 轮量化与决策固化 | 把选定的单个假设写成 spec/plan 骨架 |
| `docs/skills-development-guide` 的模板类示例（HTML 报告模板等） | 交付读者可见的报告模板 | 交付执行者用的 spec/plan，读者是 agent 与评审 |
| `opt-onboarding-and-baseline` / `opt-measurement-infra`（perf-engineering 域） | 建基线与采集基建 | 引用它们的产物作为 Evidence，不重复其方法 |

**与 skill 编写流程的边界**：模板本身是实验文档，产物是一次性 spec/plan。本 skill 是域内的横切模板 skill：
带 frontmatter 触发词、随包 `evals/`；它位于 `Plugins/tools/`（`domain: tools`），不进入 perf-engineering 域的 `DOMAIN.md` 成员表
（本批按“只新增/修改自己 skill 目录”的提交约束，不触碰域级共享文件）。

**不适用反例**（命中任一条就不要用本模板）：

1. 只想给一次已经跑完的基准留数字快照——写实验记录即可，不需要 plan。
2. 想用模板替代验收判定——文档里写了门禁不等于过了门禁，判定留在 `opt-acceptance-gate`（独立 PR 待合入；未合入时按门禁口径自行判定并注明待复核）。
3. 只有一个"试试看"的改动、没有可证伪假设——先补 Evidence 与候选证伪。
4. 要写的是能被别的任务重复调用的流程——那是 skill，不是实验文档。

## 输入

| 输入 | 必需 | 缺失时的处理 |
|---|---|---|
| 当前稳定基线（分支 + commit） | 是 | 阻塞：先锁定 commit，禁止在浮动分支上开实验 |
| 目标数字与比较方向（如 median < X ns/op） | 是 | 阻塞：判据未定不得开工 |
| 基线与候选的可复现构建方式 | 是 | 阻塞：记录构建脚本与配置后再写 Measurement |
| 基线 profile / 计数器证据 | 是 | 降级：假设只能标"待验证"，不得进入实现 |
| 目标机与固定 CPU/NUMA | 是 | 阻塞：测量协议必须写死绑核与机器 |
| 正确性测试集与 sanitizer 可用性 | 是 | 降级：写清缺失项与替代语义守卫 |

## 流程

1. **判型**：新假设需要完整 spec；同一假设的下一轮实现细节只需 plan + 继承 spec。
2. **写 spec**：按九节骨架填 Goal → Scope and invariants → Evidence → Branch and
   synchronization model → Measurement protocol → Correctness protocol → Optimization
   cycle → Failure handling → 二阶段触发条件。骨架与逐节判据见
   [references/spec-template.md](references/spec-template.md)。
3. **写 plan**：头部三行 + Global Constraints + Task/Step，每步"命令 + Expected"；
   骨架与写作规则见 [references/plan-template.md](references/plan-template.md)。
4. **过检查表**：逐条核对机械检查项，任一条不通过不得开工；见
   [references/fill-checklist-and-failure-paths.md](references/fill-checklist-and-failure-paths.md)。
5. **立 RED**：按 spec 选定的门禁实判——相对门禁下未修改代码增益 0% 即失败；绝对门禁下若基线已
   达标，则该门禁不能作为 RED（需重选目标/门禁），结果不可判时停止并重新立项。RED 必须早于任何
   生产代码改动。
6. **跑 cycle**：预筛（少样本）→ 正式（固定样本数与统计量）→ 性能门禁 → 正确性 →
   guard 工作负载；顺序与阈值以 spec 为准。
7. **收口**：接受则只把 production/test 改动集成进 `dev`；拒绝则 `dev` 不动、保留分支与
   artifacts，且不在失败分支上叠加第二个改动。

## 门禁 checklist（可机械检查）

- [ ] spec 九节齐全且顺序固定；缺节即不可开工
- [ ] Goal 含"数值 + 比较方向 + 样本数 + 统计量"四要素（如 `median < 32.17 ns/op`、
      至少七次运行、中位数为主判据）
- [ ] 每条证据数字都带条件（机器、配置、构建、轮次）；无条件数字视为无效
- [ ] 每条 Global Constraint 可被第三方按命令或文件核对，禁止"注意性能"类表述
- [ ] 每个 Step 都有 `- [ ]`、可复制命令、`Expected:` 行
- [ ] RED 步位于实现步之前，且写明期望的失败形态
- [ ] 拒绝/中止路径写清：噪声、正确性失败、性能未达标、同一架构三次失败
- [ ] 二阶段触发写成 AND 条件 + 必须重新采集 profile，禁止复用阶段一前热点比例
- [ ] "实验文档不得合入 `dev`"写成显式约束
- [ ] 全文 UTF-8 无 BOM、LF 行尾、无行尾空格

## 产物 / 输出契约

- `spec`：`<YYYY-MM-DD>-<主题>-design.md`，九节，不含实现代码（可含伪代码与判据）。
- `plan`：`<YYYY-MM-DD>-<主题>.md`，头部 Goal/Architecture/Tech Stack + Global
  Constraints + Task 列表，终止于集成或拒绝的收尾步骤。
- 两份文档都放实验分支的文档目录，不随 production/test 提交进 `dev`。
- 交付可只给骨架 + 填写示例；骨架要保证删掉示例后仍可直接执行。

## 证据边界与限制

- 标定案例（7 组 spec/plan，共 14 份历史文档）来自 libevent evbuffer 系列实验，
  机器为 Kunpeng 950/920G aarch64，对照机 AMD 9755；数字是**该项目的收益形态**，
  不是对其它系统的收益承诺。逐条条件与出处见
  [references/calibration-cases.md](references/calibration-cases.md)。
- 本模板不规定统计方法选型；只要求把选定的统计量、样本数、置信区间口径写死，
  且跨 cycle 不漂移。
- 二阶段触发的"因果验证符合预期"依赖 profile 证据；没有 profile 时只能写"待验证"，
  不能写成能力承诺。
- 历史 plan 中并非每步都写 Expected（仅 3 份历史 plan，含 1 份 chain plan，逐步写出）；
  模板把它升为硬门禁，这是对历史实践的有意收紧，不是历史共性。

## 参考

- [references/spec-template.md](references/spec-template.md)：九节 spec 骨架、逐节填写规则、二阶段触发写法
- [references/plan-template.md](references/plan-template.md)：plan 骨架、Task/Step 规则、研究节奏与禁合入 `dev` 约定
- [references/fill-checklist-and-failure-paths.md](references/fill-checklist-and-failure-paths.md)：机械检查表、拒绝/中止路径、坑与反例
- [references/calibration-cases.md](references/calibration-cases.md)：14 份历史文档章节结构、数字链与条件、口径漂移观察
