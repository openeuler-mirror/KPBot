# 填写检查表与失败路径

这份文件把"文档写完"变成"可以开工"。检查表分 spec 与 plan 两张，每条给可执行的查法；
失败路径表规定实验期间出现坏结果时，文档与稳定线各处于什么状态。

## A. spec 检查表（12 条）

| # | 检查项 | 查法 | 不通过 |
|---|---|---|---|
| A1 | 九节齐全且顺序固定 | `grep -c '^## ' spec.md` 与节名清单逐一对齐 | 补齐后重审 |
| A2 | Goal 含数值+方向+样本数+统计量 | `grep -A2 '^## Goal' spec.md` 能看到数字与 `<`/`>`/`%` | 退回重写 Goal |
| A3 | 无不可判定措辞 | `grep -nE '尽量|合理|适当|明显|注意.{0,4}性能|谨慎|避免影响|不要影响' spec.md` 无输出（覆盖 plan-template 反例三条） | 逐条改成可核对句 |
| A4 | 每条数字带条件 | 逐个 `grep -nE '[0-9]'` 复核数字后有机器/构建/轮次括号 | 补条件或删数字 |
| A5 | 不变量 ≥3 条且可对应路径 | 对照代码/测试逐条点名 | 补测试或删不变量 |
| A6 | 非目标写明禁止手段 | `grep -A6 'Scope' spec.md` 含"非目标/不" | 补非目标 |
| A7 | 已排除候选有理由 | Evidence 段有"已排除/拒绝方案" | 补候选证伪 |
| A8 | 预测标注"待验证" | `grep -n '待验证' spec.md` 覆盖每个预测 | 标注或删结论 |
| A9 | 测量协议有样本数与统计量 | 数字 + median/mean + CI 口径 | 写死后再开工 |
| A10 | 正确性判定是"任一失败即 reject" | `grep -n 'reject' spec.md` | 补失败判定 |
| A11 | 二阶段触发为 AND 条件 + 重采 profile | `grep -A8 '二阶段' spec.md` 含"且"与"重新采集" | 重写触发条件 |
| A12 | 文本卫生 | `grep -nE ' +$' spec.md`、`grep -nP '\t' spec.md`、BOM 检查均无输出 | 清理后提交 |

## B. plan 检查表（12 条）

> 命令里的 `$PLAN` 指代待检 plan 文件：先 `PLAN=<文件名>`，表中命令据此展开。

| # | 检查项 | 查法 | 不通过 |
|---|---|---|---|
| B1 | 头部三行齐全 | `grep -nE '^\*\*(Goal|Architecture|Tech Stack):\*\*' "$PLAN"` 三行都在 | 补齐 |
| B2 | Global Constraints ≥5 条且可核对 | 逐条问"第三方能用命令/文件验证吗" | 改写或删除 |
| B3 | 每条约束不是空话 | 同 A3 的措辞检查（同一 grep 模式作用于 `$PLAN`） | 改写 |
| B4 | Task 均有 Files 与 Interfaces | `grep -c '^### Task'` 与 `grep -c '\*\*Files:\*\*'`、`grep -c '\*\*Interfaces:\*\*'` 三者相等 | 补边界 |
| B5 | 每步有复选框 | `grep -c '^- \[ \]' "$PLAN"` ≥3 | 改写成步骤 |
| B6 | 每步有 Expected | 用下方 awk 单行检查，无输出 | 补 Expected |
| B7 | RED 步在实现步之前 | 按行号比较 RED 步与第一个 Modify 步 | 调整顺序 |
| B8 | 拒绝路径存在 | `grep -nE 'reject|unchanged|不叠加' "$PLAN"` | 补拒绝分支 |
| B9 | 集成步只带 production/test | `grep -n 'cherry-pick' "$PLAN"` 并确认排除 docs | 重写集成步 |
| B10 | 实验文档禁合入写在约束里 | `grep -nE 'docs/|experimental documentation' "$PLAN"` | 移到 Global Constraints |
| B11 | artifacts 按 cycle 分目录 | `grep -nE 'cycle[0-9]+' "$PLAN"` | 统一路径 |
| B12 | 链接与文本卫生 | references 内链接 `test -f` 通过；行尾空格/制表符/BOM 无输出 | 清理 |

每步 Expected 的机械检查（`$PLAN` 为实际 plan 文件；只认代码围栏外、独立且非空的 `Expected:` 行）：

```bash
awk '
/^```/{fence=!fence; next}
!fence && /^- \[ \]/{if (step && !got) print "缺失 Expected: 第 " step " 行"; step=NR; got=0}
!fence && /^[[:space:]]*Expected:/{got=1}
END{if (step && !got) print "缺失 Expected: 第 " step " 行"}' "$PLAN"
```

## C. 失败路径（文档必须预先写清）

| 现象 | 判定 | 动作 | 稳定线状态 |
|---|---|---|---|
| 噪声区 / 混向 / 离散度大 | 不可判，不是胜利 | 加样本、换安静 CPU 或换时间窗 | 不动 |
| 正确性测试失败 | reject | 停止性能验证，转根因分析 | 不动 |
| 阶段一性能未达门禁 | 触发阶段二（非最终 reject） | 功能与因果验证通过才可进入阶段二，并按二阶段清单重采 profile；阶段二后仍未达标或验证失败才 reject | 不动 |
| 同一架构三次实现失败 | 关闭该方向 | 停止尝试，要求新 profile 驱动的新假设 | 不动 |
| RED 未观察到 | 流程违规 | 先补 RED，不得进入实现 | 不动 |
| 构建/二进制身份不一致 | 数据无效 | 重建、核对 build ID 后重测 | 不动 |
| 实验文档误入提交 | 流程违规 | 从提交中剔除，只留 production/test | 恢复为原 commit |

三条硬规则（每条都要能在文档里指到具体句子）：

1. 失败实验**从不**进入稳定线；失败本身有价值——它关闭一个方向并留下证据。
2. 失败分支上**不得**再叠加第二个实验；下一轮从最新稳定线重新开分支。
3. 噪声结果只能得出"不可判"，不得解释成小幅收益或小幅回退。

## D. 二阶段触发检查

- [ ] 三个条件是 AND：功能全过 **且** 因果验证符合预期 **且** 主指标仍未达标
- [ ] "因果验证符合预期"给了具体判据（计数器、调用链、分配大小），不是"效果好"
- [ ] 明确要求重新采集阶段一之后的 profile
- [ ] 明确禁止用阶段一之前的热点比例推导阶段二方案
- [ ] 写明阶段二必须保留的 fallback 与需要重新验证的语义（cleanup、多线程、回调等）
- [ ] 阶段二不修改阶段一已通过的判据；若必须改，另起 spec 并重跑 RED

## E. 坑与反例

1. **口径漂移。** 同一项目的两套实验分别用"median + bootstrap 95% CI + 5% 门槛"与
   "arithmetic mean + 2% 门槛"：前者见 标定项目实验文档《2026-07-10-evbuffer-add-small-copy.md》
   L16–17、L353–394，后者见 标定项目实验文档《2026-07-13-evbuffer-drain-empty-callback-design.md》
   L5（RED 基线均值 76.9714 ns/op 见同名 plan L30）。各自内部自洽，但把两轮数字直接相减会失真；
   正确做法是 spec 写死口径并跨 cycle 固定，换口径等于换门禁，必须重立 RED 并注明。
2. **拿百分比当结论。** 优化后某函数 self 占比反而升高，可能只是分母变小。
   标定项目实验计划《2026-07-14-evbuffer-drain-aarch64-compact-reference-chain.md》 L316–318
   明确要求同时报告绝对采样时间/周期，并说明"内核工作消失后 `evbuffer_drain` 百分比升高
   本身不是回归"。
3. **测试钩子污染热路径。** 当空回调 dispatcher 的调用在公共行为上不可观测时，加测试钩子会
   扰动被测路径；此时用现有 drain/callback/pinned/freeze 用例作语义守卫
   （标定项目实验文档《2026-07-13-evbuffer-drain-empty-callback-design.md》 L15）。
4. **构建身份不核对。** 比较两个二进制前要核对 build ID 与 commit；perf.data 与二进制不匹配
   时数据不可用（chain plan L318）。
5. **旧热点当新依据。** 阶段一已改变各成本项相对比例，阶段二必须用新 profile；用旧火焰图
   设计阶段二会把已消失的热点当目标（drain design L136–140）。
6. **阈值逼近不加样本。** guard 观察到接近阈值时应升样本再判定：guard 观察到接近 2% 时升到
   15 个样本（add-performance design L46），观察到超过 1.5% 时升到 15（small-copy L418）。
7. **把预测写成已成立。** drain 设计里"堆占用约 5.08 MiB → 约 0.39 MiB（约 13 倍）"被明确标注
   为待验证预测（drain design L80、L88）；预测混入结论会导致后续门禁被当成已验证事实。
8. **在失败分支叠加改动。** 标定项目实验文档《2026-07-10-evbuffer-add-performance-design.md》
   L87–90 规定：性能未达标回到最新 `dev`，不叠加新的投机改动；同一架构想法三次实现失败即停止。
