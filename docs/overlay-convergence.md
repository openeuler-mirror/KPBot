# 覆盖层收敛清单

> 逐个列出 `Plugins/<插件>/opencode/` 与 `Plugins/<插件>/dsh/` 下现有的整文件 SKILL.md 覆盖层，说明差异性质与处理方式。
>
> 📖 配套：[平台适配表](platform-adapters.md) · [仓库结构与技能规范](repo-structure.md)

---

## 1. 为什么要收敛

当前平台差异通过"整份复制 SKILL.md 再修改"实现：OpenCode 覆盖层 27 个、DSH 覆盖层 1 个，共 28 个文件。每一份都是需要手工同步的副本，并且已经出现语义漂移——`kpbot-app-tuner` 的覆盖层与主源只差 1 行，但差的是"成本等级升级门控"这条策略，两端行为已经不一致。

目标：仓库内不再有整文件覆盖层。按差异性质分四类处理（逐个归类见 §2）：

| 差异类型 | 数量 | 处理方式 |
| --- | --- | --- |
| 冗余（与主源无差异） | 1 | 删除 |
| 机械映射（工具名、安装路径） | 16 | `Plugins/platform/<平台>.yaml` 声明映射，构建期渲染 |
| 语义漂移（覆盖层删除或改写了主源规则） | 7 | 统一为一份主源；有争议的逐个裁决保留哪一版 |
| 内容新增（与平台无关的段落） | 3 | 回流主源或抽到 `shared/` |
| 死代码（所在技能已被该平台排除） | 1 | 删除 |

合计 28 个。`decide-optimization` 与 `verify-optimization` 以语义漂移为主、同时含机械映射，归入语义漂移；`batch-drive-optimize-pipeline` 以机械映射为主（8 处路径替换），另含 1 行死代码 frontmatter，归入机械映射。

---

## 2. 逐个清单

差异规模为 `git diff --no-index --numstat` 的结果（主源 → 覆盖层）。差异内容为逐个阅读 `git diff --no-index -U0` 后的归纳。

### 2.1 冗余（与主源无差异）—— 直接删除

| 覆盖层 | 差异 | 处理 |
| --- | --- | --- |
| `code-optimizer/opencode/multimedia-code-optimizer/SKILL.md` | 无差异 | 删除 |

### 2.2 机械映射 —— 改为构建期渲染

差异仅为工具名或安装路径的替换，替换规则可写入 `platform/opencode.yaml`。

| 覆盖层 | 差异 | 差异内容 |
| --- | --- | --- |
| `code-optimizer/opencode/arm-instructions-query/SKILL.md` | +1 / −1 | `~/.claude/skills/...` → `~/.config/opencode/skills/...` |
| `code-optimizer/opencode/adversarial-review/SKILL.md` | +1 / −1 | `Read` → `read` |
| `code-optimizer/opencode/compiler-flag-tuning/SKILL.md` | +2 / −2 | `Read` → `read`；`AskUserQuestion` → `question` |
| `code-optimizer/opencode/analyze-caller-context/SKILL.md` | +10 / −6 | `TaskCreate` / `TaskUpdate` → `todowrite` |
| `code-optimizer/opencode/analyze-testcase/SKILL.md` | +10 / −6 | 同上 |
| `code-optimizer/opencode/decompose-tasks/SKILL.md` | +13 / −9 | 同上 |
| `code-optimizer/opencode/parse-intent/SKILL.md` | +14 / −10 | `TaskCreate` / `TaskUpdate` → `todowrite`；`AskUserQuestion` → `question` |
| `code-optimizer/opencode/analyze-hotspot/SKILL.md` | +14 / −10 | 同上，另含 `~/.claude/skills` → `~/.config/opencode/skills` |
| `code-optimizer/opencode/decide-optimization`（仅工具名部分） | 见 §2.3 | — |
| `code-optimizer/opencode/scalar-vector-hybrid/SKILL.md` | +17 / −13 | `TaskCreate` / `TaskUpdate` / `Read` → `todowrite` / `read` |
| `code-optimizer/opencode/gather-context/SKILL.md` | +19 / −15 | `TaskCreate` / `TaskUpdate` / `AskUserQuestion` → `todowrite` / `question` |
| `code-optimizer/opencode/fix-code/SKILL.md` | +22 / −16 | `TaskCreate` / `TaskUpdate` / `Read` / `Edit` → `todowrite` / `read` / `edit` |
| `code-optimizer/opencode/interactive-optimizer/SKILL.md` | +26 / −22 | `TaskCreate` / `AskUserQuestion` → `todowrite` / `question`；`WebSearch` → `websearch_web_search_exa`；`WebFetch` → `webfetch` |
| `code-optimizer/opencode/prepare-project/SKILL.md` | +30 / −26 | `TaskCreate` / `TaskUpdate` / `Read` → `todowrite` / `read` |
| `code-optimizer/opencode/apply-optimization/SKILL.md` | +39 / −32 | `TaskCreate` / `TaskUpdate` / `Read` / `Edit` → `todowrite` / `read` / `edit` |
| `code-optimizer/opencode/evolve-skill/SKILL.md` | +16 / −16 | `Read` / `Edit` / `Write` / `AskUserQuestion` → `read` / `edit` / `write` / `question` |
| `code-optimizer/opencode/verify-optimization/SKILL.md`（除 1 处外） | +30 / −25 | `TaskCreate` / `TaskUpdate` / `Read` / `Edit` → `todowrite` / `read` / `edit`；另 1 处见 §2.3 |
| `code-optimizer/opencode/batch-drive-optimize-pipeline/SKILL.md` | +9 / −8 | `.claude/skills/...` → `.opencode/skills/...`（6 处）；另新增 1 行 `platform: claude-only` frontmatter，该技能在 `opencode.exclude` 中，此行为死代码 |

### 2.3 语义漂移 —— 统一为一份主源，需逐个裁决保留哪一版

覆盖层删除或改写了主源的规则，两端行为已经不一致。

| 覆盖层 | 差异 | 漂移内容 | 处理 |
| --- | --- | --- | --- |
| `app-tuner/opencode/kpbot-app-tuner/SKILL.md` | +1 / −1 | 主源含"**成本等级升级**（正收益但实施成本高的候选必须生成成本-收益卡片交用户裁决）"门控；覆盖层没有 | 主源保留该门控 |
| `code-optimizer/opencode/apply-vectorization/SKILL.md` | +2 / −18 | 主源含 `target_platform` 参数、目标平台能力矩阵表与"以目标平台 `available` 为 ISA 许可"的判定规则；覆盖层删除了整段，退回"本机 ISA 不满足即拒绝" | 需裁决：目标平台能力矩阵是较新的功能，倾向保留主源版本 |
| `code-optimizer/opencode/decide-optimization/SKILL.md` | +13 / −15 | 主源含 `analyze-prefetch-policy` 的三条规则（只读诊断不构成优化点、缺证据时调用它补充证据、不在 `strategy` 取值中）；覆盖层全部删除 | 需裁决：倾向保留主源版本 |
| `code-optimizer/opencode/verify-optimization/SKILL.md` | （1 处） | 主源"`TaskOutput with block=false`"在覆盖层改为泛指"平台可用的后台任务状态/进程查询工具" | 主源改用中性写法，由适配层映射 |
| `code-optimizer/opencode/kpbot-code-optimizer/SKILL.md` | +107 / −191 | 主入口 1123 行，覆盖层重写了任务创建、子代理调用与阶段提示词加载 | 任务工具 / 子代理 / 阶段提示词加载改为中性写法 + 能力声明；`prompts/stage.*.md` 4 个文件归位主源 |
| `code-optimizer/opencode/kpbot-code-optimizer-workflow/SKILL.md` | +83 / −57 | 同上；`prompts/perspective-algorithm.md` 仅存在于覆盖层 | 同上 |
| `code-optimizer/dsh/kpbot-code-optimizer/SKILL.md` | +94 / −1058 | DSH 版是 159 行的重写（主源 1123 行） | 按统一后的主源重新渲染，不再维护独立版本 |

### 2.4 内容新增 —— 回流主源或公共资源

覆盖层新增了主源没有的段落，与平台无关。

| 覆盖层 | 差异 | 新增内容 | 处理 |
| --- | --- | --- | --- |
| `code-optimizer/opencode/operation-fusion/SKILL.md` | +9 / −0 | "安全约束"段：容器化 A/B 用例中的硬边界（禁读凭证与 `/workspace` 外文件、禁网络、产物只写 `opt/kernel_opt.rs`、禁执行 shell） | 三份完全相同，应抽到 `shared/` 由用例框架注入，不留在技能正文 |
| `code-optimizer/opencode/precision-transform/SKILL.md` | +9 / −0 | 同上 | 同上 |
| `code-optimizer/opencode/special-case-optimization/SKILL.md` | +9 / −0 | 同上 | 同上 |
| `code-optimizer/opencode/drive-claude-optimize-pipeline/SKILL.md` | +1 / −0 | frontmatter 新增 `platform: claude-only` | 该技能在 `opencode.exclude` 中，覆盖层不会被安装，属死代码；删除覆盖层 |

---

## 3. 收敛后的规则

1. `Plugins/<插件>/opencode/` 与 `Plugins/<插件>/dsh/` 下不再有 `SKILL.md`；校验规则见 [技能清单 schema §4](skill-manifest-schema.md) 第 7 条。
2. 平台差异只能通过以下方式表达：
   - `Plugins/platform/<平台>.yaml` 中的映射声明；
   - `skill.yaml` 的 `platforms` 与 `visibility`；
   - `catalog/packages.json` 的按平台排除项。
3. 主源正文中不出现平台专有写法（见 [平台适配表 §4](platform-adapters.md)）。
4. `agents/*.md` 的平台差异同样由 `platform/<平台>.yaml` 的 `agents.strip_frontmatter` 处理，不再用覆盖层目录。

---

## 4. 对现有测试的影响

| 测试 | 现状 | 收敛后 |
| --- | --- | --- |
| `tests/test_agent_frontmatter_compat.py` | 要求"agents 带标量 `tools` 时必须有 opencode 覆盖层"，且覆盖层目录必须含 `SKILL.md` | 改为断言渲染产物：OpenCode 产物中 agents 不含标量 `tools` |
| `tests/test_install_platform.sh` / `.ps1` | 断言覆盖层已应用 | 改为断言 `dist/opencode/` 的内容 |
| `tests/test_dsh_install.mjs` | 含 `dsh/<skill>/SKILL.md` 覆盖层行为的夹具 | 夹具保留（验证适配器行为），但主源不再提供 DSH 覆盖层 |
