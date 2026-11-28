---
name: kunpeng-pmu-event-remap
description: >
  查询鲲鹏各型号 cache miss 等 PMU 事件的修正映射：当标准 perf 事件名（如 cache-misses、
  LLC-load-misses）在特定鲲鹏型号上统计不准时，按型号返回修正后的 PMU 事件名称/原始编码
  与修正后的指标计算公式。用户在鲲鹏平台采集 cache miss 指标、发现标准 PMU 计数与预期
  不符、或需要核对事件口径时使用。SPE 采样分析、DevKit Top-down 报告质量审核分别交给
  arm-spe-analysis、topdown-quality-diagnosis。
metadata:
  skill_type: knowledge
  category: profiling
  domain: platform_knowledge
  version: "0.1.0"
  compatibility: Linux aarch64（鲲鹏）；查询脚本仅需 Python 3 标准库，可离线运行。
---

# kunpeng-pmu-event-remap — 鲲鹏 PMU 事件修正映射

回答三个问题：这个型号的标准 PMU 事件可信吗？不可信时换什么事件/编码？换完之后指标怎么算？

本技能是知识库类技能：被动调用、只读、每条映射附可定位出处。
不代替调用方执行采集，不修改系统配置，不对未收录型号编造映射。

当前收录：

| 型号 | 事件 | 修正口径 |
|---|---|---|
| Kunpeng-920B（鲲鹏 920B） | `L1-icache-load-misses` | L1i cache miss 率 = `(R0001 - R102F) / R0014`，用 `perf stat -e '{r0001,r102f,r0014}'` 成组采集三个原始事件 |

## 适用与边界

| 场景 | 是否使用本技能 |
|---|---|
| 鲲鹏某型号上 `perf stat -e cache-misses` 等标准事件计数明显偏离预期，需要修正事件名/编码 | 使用 |
| 需要修正后的 cache miss 率等指标计算公式 | 使用 |
| 需要确认某型号某事件"是否有已收录的修正记录" | 使用（无记录时返回 `no_mapping`，不是编造映射） |
| ARM SPE 采样路径（l1_miss/llc_miss 事件类型模型、指令级延迟） | 不用，转 `arm-spe-analysis` |
| DevKit Top-down 报告的采集范围、时间窗口、异常数值审核 | 先走 `topdown-quality-diagnosis`；确认属于事件口径问题后再回本技能查表 |
| 鲲鹏微架构/ISA 能力查询 | 转 `kunpeng_microarch` |

## 工作流程

### 1. 识别型号并留证

先确认目标机器的 CPU 型号，保存原始输出作为证据，不凭印象判断：

```bash
lscpu
grep -E "CPU implementer|CPU part" /proc/cpuinfo | sort -u
```

识别路径限制（如实声明）：

- 当前仅支持 **lscpu Model name / 型号别名匹配**：将 `lscpu` 的 Model name 原样传给
  `--model`，脚本做带完整型号边界的规范化匹配（大小写不敏感、忽略空格与连字符差异），
  例如 `Kunpeng 920B`、`kunpeng-920b` 及带厂商前缀/描述后缀的 lscpu 输出均可命中
  `Kunpeng-920B` 条目；`Kunpeng-920B2`、`Kunpeng-920BX` 等相邻字母数字后缀不命中。
- `--cpu-part` 仅在条目填有 `match.cpu_part` 实值时可用；已收录条目该字段为
  `null`（编码待确认）时，按 CPU part 查询会返回 `unknown_model`，属预期行为，
  待编码确认回填后该路径自动生效。
- **不得仅凭 `CPU implementer` 判定型号**：`0x48` 覆盖全部海思 SoC，无型号区分度。
- 型号名也无法确认时按未知型号处理，不凭相近型号外推。

### 2. 查询修正映射

在本技能目录执行：

```bash
python3 scripts/query_pmu_event.py --model "<型号>" --event cache-misses
# 或按 CPU part 查询
python3 scripts/query_pmu_event.py --cpu-part "<0xCPU_PART>" --event cache-misses
# 机器可读输出
python3 scripts/query_pmu_event.py --model "<型号>" --event cache-misses --json
```

### 3. 按返回结果采集

- `ok`（有修正映射）：优先执行返回的 `perf_command`；`perf_event` / `raw_encoding` 用于核对事件组，并采用返回的 `formula` 计算指标。多事件必须保留 perf group 花括号，不拆成独立 `-e`。整组出现 `<not counted>`、`<not supported>` 或分母为零时，证据不足，不输出经 `<scaled>` 换算的指标；先消除计数器复用再重新采集。
- `ok`（`status=reliable`）：该型号此事件标准口径可信，无需修正，按常规方式采集。
- `no_mapping`：型号已收录但该事件无修正记录。只能说明"无已收录修正"，不能断言"标准事件可信"；按第 4 步降级。
- `unknown_model`：型号未收录。不编造映射，按第 4 步降级。

### 4. 降级路径

无映射或未知型号时，保留结论强度并给出替代方案：

1. 声明当前事件口径未经验证，报告数值时附带限制说明；
2. 可在适用口径内补充独立证据；`arm-spe-analysis` 的 SPE `l1_miss` 是 L1 数据缓存口径，不能用来验证 L1i 指令侧公式；
3. 将新实测修正记录按下方"数据填写规范"回填映射表，形成增量贡献。

### 5. 记录出处与验证

使用任何修正映射时，在分析记录中同时保存：型号识别证据、事件映射条目、`source` 出处、以及验证方式。
只有映射没有验证记录时，结论标记为"待验证"。

## 数据填写规范

映射表 `references/event-map.json` 每条事件记录必须包含：

| 字段 | 含义 | 填写要求 |
|---|---|---|
| `status` | `unreliable`（标准事件不可信需修正）/ `reliable`（标准事件可信） | 二选一，不允许缺省 |
| `issue` | 标准事件在该型号上的偏差表现 | 简述可观察现象，不写推测性根因 |
| `remap.perf_event` | 修正后的 perf 事件串 | `status=unreliable` 时必填；多事件用 `{event1,event2,...}` 显式成组 |
| `remap.perf_command` | 可直接复核的采集命令 | `status=unreliable` 时必填；与事件组一致，多事件使用单个 `-e '{...}'` |
| `remap.raw_encoding` | 修正后的原始事件编码 | 有则填写，无则填 `null` |
| `formula` | 修正后的指标计算公式 | 明确分子、分母事件及运算关系；不得只给"替换事件名"而沿用旧公式 |
| `source` | 可定位出处 | 以下形式至少其一：勘误文档编号 / 官方事件表条目 / 实测记录描述（工具＋日期＋方法，如"xx 采集输出（真机，YYYY-MM-DD A/B 对拍）"）/ 仓内文档路径（如 `references/...`）/ 仓库@commit＋路径；未公开资料不写涉密细节 |
| `verification` | 真机验证记录 | 修正前后对照方法与结论；未验证填 `pending` |

占位符约定：草稿阶段以 `TODO` 标记待填项；提 PR 前必须通过发布门禁检查（见下节），不允许残留 `TODO`。

## 验证

```bash
# tier-A 契约用例：合成映射表驱动查询逻辑，不触真机
python3 cases/unit-event-map/test_event_map.py

# 提 PR 前加开发布门禁：随包映射表不允许残留 TODO 占位
KPBOT_RELEASE_GATE=1 python3 cases/unit-event-map/test_event_map.py
```

## 与其他技能的分工

- `arm-spe-analysis`：SPE 采样与 PMU 计数器口径不得互相外推；其 `l1_miss` 是 L1 数据缓存未命中样本占比，不能作为本技能 L1i 公式的独立验证证据。
- `topdown-quality-diagnosis`：采集质量审核在前；其异常手册中"缺少公式时不自创归一化修正"的场景，由本技能提供有据可查的事件与公式来源。
- `kunpeng_microarch`：微架构与 ISA 能力知识；本技能只维护 PMU 事件口径映射，不重复其内容。
