---
name: opt-instruction-attribution
description: >
  把性能热点或优化改动落到具体指令与源码行，形成"指令→源码行→机制"归因表，
  并用 build-id、objdump 与改动后重录交叉验证机制是否真的变化。
  适用：perf report 已定位到函数、需要下钻到指令；优化后要确认目标指令消失；
  perf annotate 行号漂移、符号缺失、build-id 与 perf.data 不匹配、同一指令多处来源。
  触发词：perf annotate、指令级归因、热点指令、asm 归因、归因表、期望 codegen 差异、指令消失验证。
  不适用反例：只需要函数级热点排序或优化点发现（用 analyze-hotspot）；
  只需要正确性/性能验收（用 verify-optimization）；只需要一份干净计时数字（用基线/量化类 skill）。
---

# 指令级归因：把热点与改动落到指令行

perf annotate 指令级归因：把热点或改动落到**指令与源码行**，给出机制假设与证据，并在改动后
用 codegen 差异**验证机制确实变化**。它回答"哪条指令在花周期、为什么"，不回答"能不能提速"
（后者是验收问题）。归因表每行都必须能追溯到一条原始证据（perf 报告行、annotate 指令行、
源码行、反汇编字节、设计文档），**追不到证据的机制只能写成 hypothesis**。

## 何时使用

- `perf report` 已把热点收敛到 1–3 个符号，需要知道该函数**具体哪条指令**在消耗周期。
- 已有一个机制假设（例如"copy 后重载 `chain->off` 造成依赖停顿"），需要指令级证据确认。
- 改动已落地，需要确认**目标指令消失、非目标指令没有意外变化**。
- annotate 结果看起来不可信：行号漂移、符号名对不上、占比与 `report` 对不上、样本太少。

## 不适用（误触发反例与分工边界）

- **只做函数级热点发现**：`analyze-hotspot` 负责流水线内"发现优化机会"的静态/动态分析
  （`perf stat` / `perf annotate` / SPE、优化点列表）；它对 annotate 的用法浅到"判断瓶颈类型
  + 记录源码行"，不做机制闭环与改动后复验。
- **只做正确性/性能验收**：`verify-optimization` 做编译、全量功能测试、N 轮性能对比与
  verdict；它按 `expected_instruction_delta` 做反汇编确认，本 skill 产出的**期望 codegen
  差异清单**是它的输入之一，但本 skill 不判验收。
- **只需要计时数字或采集基建**：干净基线属于基线/量化类 skill（如 `opt-quantify-and-decide`），
  相位采集属于 `opt-measurement-infra`；本 skill 只消费它们产出的 perf 证据。
- **误触发反例**：手上只有一份 `time` 或 benchmark 汇总数字、没有 perf 采样；或只想得到
  "这个函数热不热"的排序。这两种情况都不该用本 skill。

## 输入

| 输入 | 必需 | 用途 |
|---|---|---|
| `perf.data` + 采集命令/事件 | 是（新采集由步骤 1 生成；复用需已有文件） | 归因的唯一采样来源 |
| 目标 dso + symbol + `overhead` | 是 | 确定 annotate 对象与全局占比 |
| 构建身份（源码版本、编译选项、优化级别、有无 debuginfo） | 是 | 判断行号/符号能否可信；记录在案 |
| 负载身份（benchmark 命令、机器、轮次） | 是 | 占比的条件，缺了数字不可复用 |
| 源码树 / 设计文档（期望改动与验收条件） | 否 | 回填源码行、生成期望 codegen 差异清单 |

## 流程

### 步骤 0：校准身份与口径（门禁）

两条入口：**复用已有** `perf.data` → 直接执行本步身份校准；**新采集** → 先执行步骤 1 生成
`perf.data`，再回到本步校准。步骤 0 不能要求读取尚未生成的文件。

```bash
perf buildid-list -i perf.data | grep <dso>        # perf 记录的构建 ID
readelf -n <dso> | grep -i 'build id'             # 当前分析对象自身的构建 ID
```

两者必须一致；同时记录 dso 路径、机器、负载命令、采样事件与样本数。不匹配时**不得**用当前
二进制解释旧 `perf.data`，只能重录或重建（见 references 坑表）。

### 步骤 1：采集（新采集入口；复用已有 `perf.data` 则跳过并回到步骤 0）

```bash
perf record -e cycles:P -g -- <负载命令>
```

PMU 不可用时降级软件事件 `cpu-clock`（`analyze-hotspot` 已记录该降级，`perf annotate` 本身不依赖
硬件 PMU）。记录实际事件名与样本数，写进导出文件头。

### 步骤 2：排序热点符号

```bash
perf report --stdio --no-children -g --percent-limit 10 -i perf.data --sort comm,dso,symbol
```

- `--no-children`：self 口径，符号 `overhead` 可跨符号相加；`--children` 会重复计入子调用，不可相加。
- `-g`：看调用者，用于判断"这个符号为什么被调用"。
- `--percent-limit 10`：过滤尾部；要解释总时长时必须显式写出"未列出的余量"。

### 步骤 3：导出 annotate 证据

```bash
perf annotate --stdio -i perf.data -s <symbol> -d <dso> > <pct>pct__<dso>__<symbol>.asm.txt
```

导出文件头固定写六项：`perf.data` 路径、report 命令、dso、symbol、`overhead`、样本数（素材中的
三份 `.asm.txt` 即此格式）。路径项必须脱敏：只保留目录名与文件名，机器用户名/真实 home 路径
写成 `/home/<user>/...` 形式，不得把采集机个人目录写进归档产物。注意 annotate 表头 `percent: local period` 表示**百分比的分母是该符号
自身的样本**，不是整程序占比。

### 步骤 4：整理归因表

从 annotate 抓 Top 指令，逐条填十列（见"产物"）。三条硬规则：

1. **区分两种占比**：符号内占比 vs 全局折算占比；全局 ≈ 符号 `overhead` × 符号内占比
   （例：标定案例中 42.28% × 26.44% ≈ 11.18%，两个操作数均取自素材）。
2. **同一源码字段的多份指令逐条列**（入口/出口各一份、分支复制），再按机制合并成一行结论。
3. **先换算样本数再决定是否写机制**：2112 样本时 0.05% 不足 1.1 个样本，这类条目只记入表、不作为机制依据。

### 步骤 5：objdump 与源码行交叉验证

```bash
objdump -d --disassemble=<symbol> <binary> > <symbol>.objdump.txt   # 或 llvm-objdump -d
addr2line -e <与 perf.data 同 build-id 的带 debuginfo 二进制> -f -C <addr>
```

- annotate 的地址/字节/指令必须与 binary 反汇编一致；不一致先查 build-id 与 dso 路径。
- 符号视图不一致时两套名字都记录（标定案例中 libc 的 `__memcpy_kunpeng950` 与反汇编标签
  `__memcmpeq@@GLIBC_2.35+0x900` 就是两套视图）。
- 源码行缺失、为 0 或漂移时如实记 `null` + 构建信息，**不猜行号**。
- 每条机制至少配一条独立证据（源码行、DWARF、对照实验、设计文档），否则标 `hypothesis`。

### 步骤 6：列出"改动后应消失/应出现"的指令

对每个候选改动写三类可判定条件，不写"更快/更省"这类不可检的表述：

| 类别 | 内容 | 判定 |
|---|---|---|
| 应消失 | 具体指令模式（如 copy 后的 `ldr`/`str` 元数据重载） | 按符号 + 分支条件 + 基本块/数据依赖定位同一逻辑路径后比对，不再出现该模式；地址仅作辅助索引（指令增删会让仍存在的模式移位，不能按旧地址区间判消失） |
| 应出现 | 具体指令模式（如五字节直通路径） | 改动后出现且功能路径可达 |
| 应不变 | 非目标路径、非本架构代码 | 反汇编逐条比对无差异，或差异可解释 |

每条附核验命令与 pass 条件；验收阈值（性能、回归门限）引用设计文档，交给 `verify-optimization`。

### 步骤 7：改动后复验（机制验证的闭环）

同机器、同负载、同构建选项重新 record → annotate → 与旧归因表逐行对比：目标指令消失、
非目标指令无无法解释的变化、占比仍能解释总时长。结论只允许三态：`pass`（机制确证）/
`fail`（机制不成立或被推翻）/ `unverified`（证据不足）；`unverified` 只能写进"边界/待验证"。

## 判据（每项都可机械检查）

| # | 判据 | 机械检查 | 不满足时 |
|---|---|---|---|
| 1 | build-id 与 perf.data 匹配 | `buildid-list` 输出 == `readelf -n` 输出 | 重录/重建；禁止继续归因 |
| 2 | 百分比能解释总时长 | Top-N self `overhead` 加总 + 显式"未归因余量" | 放宽 `--percent-limit` 重查，或声明覆盖不足 |
| 3 | 改动后目标指令确实消失 | 新旧 annotate/objdump 按符号/分支定位同一逻辑路径后做指令模式匹配，地址仅辅助 | 判 `fail` 或 `unverified`，不写"已优化" |
| 4 | 非目标指令不意外变化 | 非目标路径前后反汇编对照 + 调用计数 | 记为 unexplained change，追查后再判 |
| 5 | 机制有独立证据 | 每条机制行挂源码行/对照/设计文档引用 | 降级为 `hypothesis` |
| 6 | 样本量足够支撑结论 | 表内每条已填样本数（占比 × annotate 头部样本总数），低于噪声线的条目只记录 | 不解释、不进机制列 |

## 门禁 checklist

- [ ] 已记录并核对：机器、负载命令、构建选项、采样事件、样本数、dso 路径、build-id，且 build-id 与 `perf.data` 匹配
- [ ] report 用 `--no-children`，并明确写出未归因余量
- [ ] 每条指令占比都标注口径（符号内 / 全局折算），未混用
- [ ] 同一源码字段的多份指令已逐条列出并按机制合并
- [ ] 每条机制行都有独立证据引用；无证据的已标 `hypothesis`
- [ ] 源码行由 `addr2line`/annotate 回填；缺失记 `null` 并附构建信息
- [ ] 期望 codegen 差异清单不含不可检表述，每条有核验命令
- [ ] 复验轮与基线轮同机器/同负载/同构建，记录样本数
- [ ] 结论三态明确；`unverified` 只出现在"边界/待验证"

## 产物（输出契约）

1. `attribution.md` —— 归因表十列：`id | dso/symbol | 指令地址+反汇编 | 符号内占比 | 全局折算 |
   样本数 | 源码位置 | 机制假设 | 证据 | 置信度`；置信度取 `confirmed`（有独立证据）/
   `hypothesis`（仅占比）/ `unverified`（样本不足）。
2. `<pct>pct__<dso>__<symbol>.asm.txt` —— annotate 原始导出，保持文件名可排序、可归档。
3. `expected-codegen-diff.md` —— "应消失 / 应出现 / 应不变"三类清单 + 核验命令 + pass 条件。
4. `reverify.md` —— 复验记录：新 build-id、同负载身份、前后指令对照结论、三态判定。
5. 身份块（可并入 `attribution.md` 头部）：机器、负载、构建、事件、样本数、build-id。

## 证据边界与限制

- **采样是概率性的、annotate 百分比是局部口径**：低占比不等于不重要，但也不能当机制证据；
  不同符号的注释百分比不可直接比较或相加；样本数要先换算再下结论。
- **skid 与调用点聚合**：采样可能落在调用前一条指令上；标定案例里 `bl memcpy@plt` 记 0.00%
  而紧邻指令占比不低，不能把"热点指令"直接等同于"慢指令"。
- **无 DWARF 只能到指令级**：素材三份 `.asm.txt` 都只有符号名与指令、没有源码行内联，
  源码行需用同 build-id 的 debuginfo 回填；这是本 skill 的已知缺口，不当作已闭环。
- **同一源码字段可编译成多份指令**：必须按指令行归因再按源码行合并，不能按源码行简单摊分。
- **数字必须带条件**：全链路 3.5% 与微基准 42.28% 是不同负载口径，17.29%（cycle-5）与
  12.77%（cycle-7）是不同轮次的设计文档归因，**不可相加、不可互相印证**。
- **待验证边界**：ifunc/local 符号视图不一致只能识别、不能据此判根因；历史构建不可还原时只能重录；
  行号漂移在不重建 debuginfo 时无法自证；占比到"硬件瓶颈类型"的映射需要 `perf stat`/SPE，
  属 `analyze-hotspot`/`verify-optimization`。
- **不承诺收益**：归因正确不等于改动有效，收益判定走验收 skill。

## 参考

- [attribution-mechanism.md](references/attribution-mechanism.md) —— perf 数据模型与口径、完整命令链、归因表规范、判据与门禁的展开说明。
- [case-evbuffer-add.md](references/case-evbuffer-add.md) —— libevent `evbuffer_add` 标定案例：
  42.28% / 26.95% / 27.47% 三条归因链、17.29% 与 12.77% 的 codegen 差异清单与复验方法。
- [pitfalls-and-false-signals.md](references/pitfalls-and-false-signals.md) —— 行号漂移、strip、
  版本错配、采样不足、同一指令多处来源等坑与反例。
- 相邻 skill：`analyze-hotspot`（`skills/analyze-hotspot/SKILL.md`，流水线内发现优化机会）、
  `verify-optimization`（`skills/verify-optimization/SKILL.md`，正确性/性能验收）。
