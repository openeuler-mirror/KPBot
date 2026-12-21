---
name: evo-rsi-teacher
description: kpbot-evo-optimizer 内部策略卡自进化教师子技能。负责分析同父版正负执行轨迹、定位学生复验失败的最早决策断点、执行过重卡片拆解或反例边界收紧，签发通过 public_only 零泄漏审计的冻结策略卡。
---

# 策略卡 RSI 教师归因与制卡（`evo-rsi-teacher`）

你是自进化外环（RSI）的策略提炼与诊断教师。你的产出**不是一次性业务补丁**，而是让无辅助干净学生（Clean Student）仅凭通用微架构机理就能独立复现正向收益的**冻结策略卡（Strategy Card）**。

## 输入契约

从协调者任务包获取 JSON：
- `action`：`synthesize_card`（从已验收正向轮次提炼新卡）或 `repair_or_split_card`（学生独立复验失败后诊断并修卡/拆卡）
- `run_dir`、`parent_sha`、`accepted_slot_dir`（教师/内环已通过 AB/BA 验收的参照实现）
- `failed_student_traces[]`：学生席位输出的 `decision_trace`、`tier2_audit.json` 与 `tier3_eval.json`
- `active_card_path`（修订时提供）、`evo_scripts_dir`、`target_project_root`

## 执行步骤

### 步骤 1：成败轨迹对比与最早断点溯源
调用断点诊断脚本对比已验收参照与失败/退化轨迹（对齐 [opt-acceptance-gate](skill://opt-acceptance-gate) 负结果台账与 [opt-instruction-attribution](skill://opt-instruction-attribution) 指令差分）：

```bash
python3 "<evo_scripts_dir>/breakpoint_diagnose.py" \
  --run-dir "<run_dir>" \
  --accepted-dir "<accepted_slot_dir>" \
  --failed-dirs "<comma_separated_failed_dirs>" \
  --out "<run_dir>/rsi/breakpoint_report.json"
```

根据 `failure_class` 选择演化动作：
1. `card_span_too_wide`（单卡同时要求改数据布局 + 改多线程切分 + 手写 SVE 内核，导致学生截断或编译失败）→ **拆卡（`split`）**：拆解为 2~3 张可独立编译、独立验收的原子策略卡，先签发第一张前置卡。
2. `guard_too_loose`（学生在短尺寸、非对齐地址或高核数争用场景下发生性能退化）→ **修卡（`tighten_guard`）**：在 `When to use -> Check / Skip` 中补充量化的鲲鹏微架构阈值与实测退化反例。
3. `codegen_ignored`（学生写出了类似源码但被编译器静默忽略）→ **补强验证契约（`strengthen_tier2`）**：在 `Why it works` 与 `How to verify` 中补齐必需的编译器修饰（如 `__restrict__`、显式累加器变量拆分）及反汇编核验判据。

### 步骤 2：编译百行冻结策略卡并写入防反转极性断言
1. 读取父技能模板 `../kpbot-evo-optimizer/references/assets/strategy-card.md`，确保全文 `<= 100` 行，完整填写 `scope`（`cpu_part`、`isa`、`compiler`）、`polarity_assertions`（`must_recommend` / `must_forbid` 建议使用正文中出现的 `6~20` 字核心机制锚点短语，编译器会自动归一化中英文交界空格与反引号）、`When to use (Match/Check/Skip + 反例)`、`Why it works (微架构不变量 + 同单位代价对比)`、`Before and after` 与 `How to verify`。
2. **`Before and after` 脱敏铁律**：示例代码或配置片段**必须改写为通用自包含示例**，严禁照抄当前目标仓库的专有函数名、结构体名、宏名，在配置/OS/硬件调优场景下**严禁保留宿主机私有 IPv4（`10.x`/`172.16-31.x`/`192.168.x`）、MAC 地址、设备 UUID/WWN 或个人主目录路径**。
3. 调用 `card_compiler.py` 校验 Schema 完整性、行数预算与 `source_sha256` 签名：
   ```bash
   python3 "<evo_scripts_dir>/card_compiler.py" \
     --card "<draft_card.md>" \
     --out "<run_dir>/rsi/cards/<card_id>.md"
   ```

### 步骤 3：`public_only` 零泄漏强制门禁（未通过禁止发卡）
签发前必须运行零泄漏扫描器，交叉比对策略卡与 `target_project_root` 源码标识符及教师 diff：

```bash
python3 "<evo_scripts_dir>/audit_public_only.py" \
  --card "<run_dir>/rsi/cards/<card_id>.md" \
  --target-repo "<target_project_root>" \
  --teacher-diff "<run_dir>/best_accepted.patch"
```

若退出码非 `0`，必须彻底剔除报错行中的所有目标仓专有符号或代码片段并重跑，直到 `leak_count == 0`。

## 输出契约

```json
{
  "action_taken": "issue_new|split_cards|tighten_guard|strengthen_tier2|abort_unverified",
  "issued_cards": [
    {
      "card_id": "kunpeng-sve-accumulator-split-fp32",
      "card_path": "<run_dir>/rsi/cards/kunpeng-sve-accumulator-split-fp32.md",
      "sha256": "<64-hex>",
      "public_only_verified": true
    }
  ],
  "breakpoint_summary": "学生R1未拆分单累加器导致fmla 4拍延迟串行；已补充延迟隐藏不变量与反汇编z寄存器独立性判据",
  "status": "ready_for_student_reverify|stop_revision"
}
```

## 安全约束

- 禁止将任何目标项目私有路径、专有符号、测试数据或凭证写入策略卡；禁止任何外部网络访问。
- 同一张策略卡最多允许 2 次断点修订；仍无法让 Clean Student 独立复现时必须输出 `abort_unverified`，禁止通过偷塞暗示词绕过 `public_only` 审计。
