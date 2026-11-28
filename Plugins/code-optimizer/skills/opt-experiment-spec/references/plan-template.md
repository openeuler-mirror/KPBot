# plan 模板：可逐项勾选的实施计划

spec 定判据，plan 定顺序。plan 的唯一标准是**可执行**：每一步都能被另一台机器上的 agent
照着跑，并且能立刻判断"这步过了没有"。因此每步必须有三样东西：`- [ ]` 复选框、可复制命令、
`Expected:` 期望输出。

## 1. 可直接复制的骨架

````markdown
# <主题> 实施计划

> **For agentic workers:** 按 Task 顺序逐项执行；每步以 `- [ ]` 跟踪；命令直接复制，
> Expected 不符即停止并回报。

**Goal:** <一句话，与 spec 的 Goal 同义，含门槛数字与方向>
**Architecture:** <一段话：改动边界 + 保留哪些路径 + 平台/编译条件>
**Tech Stack:** <语言 / 构建脚本 / 测试框架 / 采样工具 / 目标机>

## Global Constraints

- <目标阈值：主指标门槛 + guard 回退上限 + 统计口径>
- <构建口径：本地与目标机用同一构建脚本，禁止改动构建配置>
- <不变量：API/ABI/锁/回调/所有权/错误路径必须保持>
- <禁改文件：benchmark 文件、他人未跟踪产物>
- <实验文档禁合入稳定线>
- <集成条件：只有全部门禁通过才允许一个 commit 进稳定线>

---

### Task 1: <动词开头的短语>

**Files:**
- Modify: `<path>`
- Test: `<path>`（existing `<case>`）
- Server artifact: `<绝对路径>/cycleN/<文件名>`

**Interfaces:**
- Consumes: <函数/宏/API/现有测试>
- Produces: <新符号/新用例/新产物>

- [ ] **Step 1: <动作>**

  ```bash
  <可复制命令>
  ```

  Expected: <可观察结果，例如 exit 0 / 用例 PASS / 输出含某字段>

- [ ] **Step 2: <动作>** …（同上结构）

---

### Task 2: <目标机验证>
（Files 常为"No source changes"，只列 artifact）

---

## Final result

- 结论：accept / reject / blocked（三选一）
- 证据清单：<原始样本、统计结果、perf 报告、测试输出、artifact 路径>
- 若 accept：进入稳定线的提交是 `<commit>`，只含 production/test 改动
- 若 reject：稳定线保持 `<commit>`，保留实验分支与 artifacts，不叠加第二个改动
- 下一轮入口：<新 profile 指出的下一个瓶颈，或"本方向关闭">
````

骨架里的 `## Final result` 是对历史做法的归并（历史表现为末个 accept/reject 或 integrate Task），模板把它固定为收尾节。

## 2. 头部三行

| 行 | 写什么 | 判据 |
|---|---|---|
| Goal | 与 spec 的 Goal 同义、含门槛数字 | 单行可判定；不得比 spec 更宽 |
| Architecture | 改动边界、保留路径、平台条件 | 能据此拒绝越界改动 |
| Tech Stack | 语言、构建、测试、采样、目标机 | 每项在 Task 里真的被用到 |

历史 8 份 plan（实验 plan 7 份 + chain plan 1 份）全部采用这三行
加 `Global Constraints` 的结构；Task 数在 1–6 之间（drain-empty-callback 1 个、aarch64-leaf
2 个、empty-callback 与 hot-width 各 3 个、chain plan 3 个、len5 与 metadata 各 4 个、
small-copy 6 个），复选步骤合计 5–22 个。可见粒度不是固定值，**以"一步一命令一期望"为准**。

## 3. Global Constraints 的六类写法

约束不是背景说明，是**可核对的门禁**。每类给一个可检查句式：

1. 目标阈值：`主指标 median 提升 ≥X%；guard 回退 ≤Y%；只有算术平均 / 中位数之一作为主判据。`
2. 构建口径：`本地与目标机都用未改动的 <build.sh>；基线与候选取 Release 配置。`
3. 不变量：`保留 <API/ABI/锁/回调/所有权/错误传播>；只改 <函数> 的 <分支>。`
4. 禁改文件：`不修改 <benchmark 文件>、目标机未跟踪的 perf 产物、构建脚本的 -j 改动。`
5. 文档隔离：`不把 docs/ 下的实验文档提交到稳定线。`（历史 plan 逐字要求：
   `Do not commit any files under docs/` / `Do not merge experimental documentation into dev`。）
6. 集成条件：`全部正确性与性能门禁通过后，稳定线只前进一个 production/test 提交。`

反例（不可检查，禁止出现）："注意不要影响性能""尽量保持代码风格""谨慎处理边界情况"。

## 4. Task / Step 规则

- **Task 顺序**：测试先行（characterization 或 RED 覆盖）→ 最小实现 → 目标机验证 →
  集成或拒绝。历史 plan 普遍遵循"先加用例并预期 PASS，再让 RED 观察失败"的顺序；
  chain plan 要求先看到 `Expected on baseline AArch64: FAIL` 这种具体失败形态（基线实际分配
  1024 B、预期 64 B），才允许改生产代码。
- **Files 三类**：`Modify`（生产代码）、`Test`（用例文件与用例名）、`Server artifact`
  （目标机产物路径）。交付物路径按 cycle 分目录，如 `/home/<user>/evbuffer-add-results/cycleN`。
- **Interfaces 两行**：`Consumes` 写依赖的符号/测试，`Produces` 写新增的函数、用例或产物。
  没有 Interfaces 的 Task 说明边界没想清楚。
- **Step 三件套**：`- [ ]` + 命令 + `Expected:`。缺任一件就是空步骤。
- **Expected 允许是失败**：RED 步的期望就是"不通过"，但要写清失败形态（数值、用例名、
  退出码），不能用"应该会红"糊过去。
- **一步只做一件事**：编译、跑用例、采 perf、算统计各自成步；这样 Expected 才可判定。

## 5. 研究节奏：多轮 cycle 怎么接

历史实验由 7 组 spec/plan 组成（`2026-07-10` 3 组、`2026-07-13` 4 组，共 14 份文档），
可看到的节奏是：

1. **每个 cycle 只验证一个可证伪假设**，且从"上一轮被接受后的稳定线"起步；被拒绝的实验
   分支不进入下一轮 baseline。
2. **先立 RED 再动手**：按 spec 选定的门禁实判——相对门禁下未修改代码增益 0% 即失败；绝对门禁
   下先确认基线未达标，基线已达标则该门禁不可作 RED（重选目标/门禁），结果不可判时停止并重新立项；
   把 0% 增益写成失败观测，是后续所有比较的锚点。
3. **先预筛后正式**：目标机先用 5 对交替样本预筛，不过门禁立刻 reject，不进入 11 对正式测量
   （aarch64-leaf 的 Task 2 明确要求五对预筛后再用官方 11 对确认）。
4. **门禁后置省时间**：性能门禁通过后才跑完整 CTest、ASan/UBSan 与四条 guard
   （readln / drain / readcb / writecb）；正确性失败则反转结论、停止性能验证。
5. **收口要留痕**：accept 只 cherry-pick production/test 提交；reject 保留实验分支与
   artifacts，稳定线不动。失败原因与下一瓶颈写入 Final result，成为下一轮 spec 的 Evidence。

样本口径示例（条件：Kunpeng aarch64 目标机，案例标注 920G / 950 两种、`build.sh` Release、
绑同一物理 CPU、交替执行）：主指标 11 个样本、2 次预热；guard 各 7 个样本，观察到接近阈值时
升到 15；正确性含 54 项 CTest。

## 6. 禁合入约定

实验文档（spec/plan 自身）**永远不进稳定线**。历史 8 份 plan 中 6 份把它显式写进
Global Constraints 或收尾 Task，2 份只在"只提交 production/test 文件"中隐含；模板要求显式。
落地方式固定为：

- 文档只提交到实验分支，或留在未跟踪目录；
- 接受时用 `git cherry-pick` 只带 production/test 那一个提交，文档提交留在分支上；
- 拒绝时文档与分支一起保留作审计，不做 squash、不做 rebase 进稳定线。

这条约束必须出现在 `Global Constraints` 里，而不是写在文末备注——否则执行者会默认"顺手带上"。

## 7. 常见误填

1. Plan 里出现 spec 没定义的判据（例如突然改成算术平均），两个文档打架。
2. 一个 Task 塞两个假设，失败时无法归因。
3. 只有命令没有 Expected，或 Expected 写"输出正常"。
4. 把"跑完整测试"写成一步，实际包含多条命令——Expected 无法判定。
5. 拒绝路径缺失：实验失败时文档没写稳定线该怎么处理。
6. 集成步骤写成 `git merge 实验分支`，把文档和一串中间提交一起带进稳定线。
