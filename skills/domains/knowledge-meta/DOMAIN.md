# 知识与元数据域

鲲鹏知识库、ARM 指令集与鲲鹏微架构参考数据（`arm-instructions-query`、`kunpeng-microarch`、`kunpeng-pmu-event-remap`）、OpenWiki、MemoryHub、社区洞察（领域范围见 [仓库结构与技能规范 §4](../../../docs/governance/repo-structure.md)）。本域目录由各包目录中 `domain: knowledge-meta` 的技能迁入而成；`kunpeng-knowledge`、`memoryhub`、`openwiki-sync` 各自是独立插件的唯一技能，仍留在各自的插件目录（`skills/public/<插件>/skills/`），以插件整体分发。技能一律按名引用，安装后与其他技能平铺同级。

## 成员

| Skill | 所属包 | 取自技能 frontmatter 的 description 首句 |
|---|---|---|---|
| [`arm-instructions-query`](arm-instructions-query/SKILL.md) | code-optimizer | 查询 ARM NEON/SVE/SME 指令集详细信息及 ACLE（Arm C Language Extensions）内联函数 |
| [`kpbot-ai-host-insight`](kpbot-ai-host-insight/SKILL.md) | common | 针对一个已指定的 CPU 推理或加速器 Host 机制，核对源码并编写带对照变量、测点和判定条件的中文验证单 |
| [`kpbot-training-inference-host-insights`](kpbot-training-inference-host-insights/SKILL.md) | app-tuner | Research incremental training/inference community developments and DeepSeek, GLM, and Kimi Agent ecosystems; turn primary-source evidence into prioritized Host/CPU, memory, cache, storage, and network opportunities with Chinese Markdown and offline HTML reports. Use for recurring reports and scoped community, vendor, or model opportunity surveys, not ordinary model Q&A or live server tuning. In Codex with the common plugin installed, route source-level A/B verification of one named CPU inference or Host mechanism to kpbot-ai-host-insight. |
| [`kunpeng-microarch`](kunpeng-microarch/SKILL.md) | code-optimizer | Kunpeng-0xd01/0xd03/0xd06 微架构知识库 — 提供流水线结构、缓存层级、指令延迟/吞吐、 功能单元分布、分支预测、SIMD 执行宽度等参考数据 |
| [`kunpeng-pmu-event-remap`](kunpeng-pmu-event-remap/SKILL.md) | code-optimizer | 查询鲲鹏各型号 cache miss 等 PMU 事件的修正映射：当标准 perf 事件名（如 cache-misses、 LLC-load-misses）在特定鲲鹏型号上统计不准时，按型号返回修正后的 PMU 事件名称/原始编码 与修正后的指标计算公式 |

尚未迁入：`kunpeng-knowledge`、`memoryhub`、`openwiki-sync`（独立插件的唯一技能）。

## 目录约定

- 技能直接平铺为 `skills/domains/knowledge-meta/<skill>/SKILL.md`；本目录恒带 `DOMAIN.md`（安装器据此识别为分组）。目录内不放置共享的 `references/` 或 `scripts/`。
- 其他技能在运行期通过安装后同级路径 `../kunpeng-microarch/scripts/…` 或 `skills/kunpeng-microarch/scripts/…` 调用本域技能的脚本，不依赖源码树位置；需要按源码树定位 `kunpeng-microarch` 的脚本（如 `apply-vectorization/scripts/detect_isa_features.sh`）同时覆盖安装布局与本目录。
- 新增成员只在本文件登记；`skill.yaml` 以 `domain: knowledge-meta` 声明位置、以 `package` 声明所属发布包。

## Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`skills/domains/knowledge-meta/**`
