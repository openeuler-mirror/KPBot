# 覆盖层收敛清单

> 逐个列出 `Plugins/<插件>/opencode/` 与 `Plugins/<插件>/dsh/` 下现有的整文件 SKILL.md 覆盖层，说明差异性质与处理方式。
>
> 📖 配套：[平台适配表](platform-adapters.md) · [仓库结构与技能规范](repo-structure.md)

---

## 1. 为什么要收敛

当前平台差异原先通过“整份复制 SKILL.md 再修改”实现：OpenCode 覆盖层 27 个、DSH 覆盖层 1 个，共 28 个文件。每一份都是需要手工同步的副本，并且已经出现语义漂移——例如 `apply-vectorization` 的 OpenCode 覆盖层删掉了主源里的目标平台能力矩阵与“以目标平台 `available` 为 ISA 许可”的判定规则（见 §2.3）；`kpbot-app-tuner` 的覆盖层则曾缺少“成本等级升级门控”一句（已在 !586 同步，现属冗余）。!588 收敛 5 个（§2.1 的 2 个冗余，加 §5 中的 arm-instructions-query / compiler-flag-tuning / apply-optimization）、本 PR 删除 2 个死代码覆盖层后，剩余 21 个（20 个 opencode + 1 个 dsh）。

目标：仓库内不再有整文件覆盖层。按差异性质分六类处理（逐个归类见 §2）：

| 差异类型 | 数量 | 处理方式 |
| --- | --- | --- |
| 冗余（与主源无差异） | 2 | 删除（已删除，见 §5） |
| 机械映射（仅工具名或安装路径） | 4 | `Plugins/platform/<平台>.yaml` 声明映射，构建期渲染；2 个已删除（见 §5），余 2 个需主源先改为中性写法（见 §2.2） |
| 结构改写（任务跟踪调用形状） | 10 | 覆盖层把 `TaskCreate` / `TaskUpdate` 调用改写成 `todowrite` 列表调用，1:1 工具名替换复现不了；需主源改写后逐个裁决（见 §2.2） |
| 语义漂移（覆盖层删除或改写了主源规则） | 7 | 统一为一份主源；有争议的逐个裁决保留哪一版。`apply-optimization` 的任务跟踪改写也归此类（见 §2.3、§5） |
| 内容新增（与平台无关的段落） | 3 | 回流主源或抽到 `shared/` |
| 死代码（所在技能已被该平台排除） | 2 | 删除（已删除，见 §5） |

合计 28 个。!588 收敛 5 个、本 PR 删除 2 个死代码覆盖层（§5 逐行标出各自所属 PR），剩余 21 个（20 个 opencode + 1 个 dsh）。`decide-optimization` 与 `verify-optimization` 以语义漂移为主、同时含任务跟踪的结构改写，归入语义漂移；`batch-drive-optimize-pipeline` 与 `drive-claude-optimize-pipeline` 所在技能在 `opencode.exclude` 中，覆盖层不会被安装，归入死代码。

---

## 2. 逐个清单

差异规模为 `git diff --no-index --numstat` 的结果（主源 → 覆盖层）。差异内容为逐个阅读 `git diff --no-index -U0` 后的归纳。

### 2.1 冗余（与主源无差异）—— 直接删除

| 覆盖层 | 差异 | 处理 |
| --- | --- | --- |
| `code-optimizer/opencode/multimedia-code-optimizer/SKILL.md` | 无差异 | 已删除（该技能在 `opencode.exclude` 中，覆盖层不会被安装，连同目录内的 2 个 agents 副本一并删除） |
| `app-tuner/opencode/kpbot-app-tuner/SKILL.md` | 无差异（!586 把缺失的成本门控一句同步进覆盖层后不再有差异） | 已删除 |

### 2.2 机械映射与任务跟踪结构改写 —— 主源改为中性写法后才能由构建期渲染接管

现状（实测）：渲染器的工具映射键是中性名（`read_file`、`edit_file`、`task_list`、`task_update`、`ask_user` …），而这些技能的主源正文仍写 Claude 工具名（`Read`、`Edit`、`TaskCreate`、`TaskUpdate`、`AskUserQuestion`）。`python3 tools/render_skills.py --audit --skill <id>` 会逐个报出，例如 `evolve-skill: claude writes 'Edit' for 'edit_file': 11 in the main source`。因此**现在删除覆盖层会让 OpenCode 产物退回 Claude 工具名**，必须先把主源改为中性写法（沿用 !588 对 `apply-optimization` 的做法）才能删覆盖层。

#### 2.2.1 仅工具名或安装路径替换（共 4 个，其中 2 个未收敛）

| 覆盖层 | 差异 | 差异内容 |
| --- | --- | --- |
| `code-optimizer/opencode/arm-instructions-query/SKILL.md` | +1 / −1 | 已删除：主源不再写平台安装目录（见 §5） |
| `code-optimizer/opencode/compiler-flag-tuning/SKILL.md` | +2 / −2 | 已删除：主源改为“读取”“请用户确认”的动作描述（见 §5） |
| `code-optimizer/opencode/adversarial-review/SKILL.md` | +1 / −1 | `Read` → `read`（1 处）；覆盖层与“主源按工具名逐 token 替换”的结果逐字节相同 |
| `code-optimizer/opencode/evolve-skill/SKILL.md` | +16 / −16 | `Edit` → `edit`（11）、`AskUserQuestion` → `question`（5）、`Write` → `write`（5）、`Read` → `read`（3）、`Bash` → `bash`（1）；覆盖层自己漏了 2 处（主源第 163 行的 `Bash`、第 248 行的 `Read` 未替换），连纯工具名替换都没做全 |

#### 2.2.2 任务跟踪调用形状改写（10 个未收敛）

覆盖层把主源的 `- x_task_id = TaskCreate({ subject: …, description: … })` 与 `TaskUpdate({ taskId: …, status: … })` 改写成 `todowrite({ todos: [{ content: …, status: …, priority: "high" }] })` 列表调用，并把“标记任务进行中”改成注释行。渲染器只做 1:1 字面替换（`task_list` 与 `task_update` 在 OpenCode 下都映射为 `todowrite`），复现不了这种调用形状；这 10 个技能与 `apply-optimization` 同类，!588 已把后者归入语义漂移。

| 覆盖层 | 差异 | 差异内容 |
| --- | --- | --- |
| `code-optimizer/opencode/analyze-caller-context/SKILL.md` | +10 / −6 | 任务跟踪改写（2 个任务初始化 + 3 处状态更新） |
| `code-optimizer/opencode/analyze-testcase/SKILL.md` | +10 / −6 | 同上 |
| `code-optimizer/opencode/decompose-tasks/SKILL.md` | +13 / −9 | 同上（3 个任务初始化 + 5 处状态更新） |
| `code-optimizer/opencode/parse-intent/SKILL.md` | +14 / −10 | 同上；另 `AskUserQuestion` → `question`（5 处） |
| `code-optimizer/opencode/analyze-hotspot/SKILL.md` | +14 / −10 | 同上；另 `~/.claude/skills` → `~/.config/opencode/skills`（1 处） |
| `code-optimizer/opencode/scalar-vector-hybrid/SKILL.md` | +17 / −13 | 同上；`TaskUpdate({` → `//` 注释行（4 处） |
| `code-optimizer/opencode/gather-context/SKILL.md` | +19 / −15 | 同上；另 `AskUserQuestion` → `question`（10 处） |
| `code-optimizer/opencode/fix-code/SKILL.md` | +22 / −16 | 同上；另 `Read` → `read`（5）、`Edit` → `edit`（4） |
| `code-optimizer/opencode/interactive-optimizer/SKILL.md` | +26 / −22 | 同上；`WebSearch` → `websearch_web_search_exa`（7 处，与 `Plugins/platform/opencode.yaml` 的 `web_search: websearch` 不一致——该文件注明 exa 变体是可选插件而非默认）、`WebFetch` → `webfetch`（3）、`AskUserQuestion` → `question`（9） |
| `code-optimizer/opencode/prepare-project/SKILL.md` | +30 / −26 | 同上（11 处状态更新）；另 `Read` → `read`（6） |

### 2.3 语义漂移 —— 统一为一份主源，需逐个裁决保留哪一版

覆盖层删除或改写了主源的规则，两端行为已经不一致。

| 覆盖层 | 差异 | 漂移内容 | 处理 |
| --- | --- | --- | --- |
| `code-optimizer/opencode/apply-optimization/SKILL.md` | +39 / −32 | 覆盖层含 9 处 `todowrite` 结构化任务调用，不只是工具名替换。已删除：主源的任务跟踪改为不点工具名的步骤描述，OpenCode 产物不再含结构化调用（维护者决定，见 §5） | 等价性由正文描述承担；行为未经真实模型用例验证 |
| `code-optimizer/opencode/apply-vectorization/SKILL.md` | +2 / −18 | 主源含 `target_platform` 参数、目标平台能力矩阵表与"以目标平台 `available` 为 ISA 许可"的判定规则；覆盖层删除了整段，退回"本机 ISA 不满足即拒绝" | 需裁决：目标平台能力矩阵是较新的功能，倾向保留主源版本 |
| `code-optimizer/opencode/decide-optimization/SKILL.md` | +13 / −15 | 主源含 `analyze-prefetch-policy` 的三条规则（只读诊断不构成优化点、缺证据时调用它补充证据、不在 `strategy` 取值中）；覆盖层全部删除 | 需裁决：倾向保留主源版本 |
| `code-optimizer/opencode/verify-optimization/SKILL.md` | +30 / −25 | 主源"`TaskOutput with block=false`"在覆盖层改为泛指"平台可用的后台任务状态/进程查询工具"；其余差异是把主源的 `TaskCreate` / `TaskUpdate` 调用改写成 12 处 `todowrite` 列表调用（任务跟踪结构改写，见 §2.2.2） | 主源改用中性写法，由适配层映射；任务跟踪部分按 §2.2.2 处理 |
| `code-optimizer/opencode/kpbot-code-optimizer/SKILL.md` | +107 / −191 | 主入口 1123 行，覆盖层重写了任务创建、子代理调用与阶段提示词加载 | 任务工具 / 子代理 / 阶段提示词加载改为中性写法 + 能力声明；覆盖层的 3 个 `prompts/stage.*.md`（analyze-hotspot / gather-context / parse-intent）与主源同名文件各差 +2 / −3，需把差异合并进主源 |
| `code-optimizer/opencode/kpbot-code-optimizer-workflow/SKILL.md` | +83 / −57 | 同上；覆盖层的 `prompts/perspective-algorithm.md` 与主源同名文件差 +15 / −15（`WebSearch` / `WebFetch` → `websearch_web_search_exa` / `webfetch`、`Read` → `read` 等工具名替换），需把差异合并进主源 | 同上 |
| `code-optimizer/dsh/kpbot-code-optimizer/SKILL.md` | +94 / −1058 | DSH 版是 159 行的重写（主源 1123 行） | 按统一后的主源重新渲染，不再维护独立版本 |

### 2.4 内容新增 —— 回流主源或公共资源

覆盖层新增了主源没有的段落，与平台无关。

| 覆盖层 | 差异 | 新增内容 | 处理 |
| --- | --- | --- | --- |
| `code-optimizer/opencode/operation-fusion/SKILL.md` | +9 / −0 | "安全约束"段：容器化 A/B 用例中的硬边界（禁读凭证与 `/workspace` 外文件、禁网络、产物只写 `opt/kernel_opt.rs`、禁执行 shell） | 三份完全相同，应抽到 `shared/` 由用例框架注入，不留在技能正文 |
| `code-optimizer/opencode/precision-transform/SKILL.md` | +9 / −0 | 同上 | 同上 |
| `code-optimizer/opencode/special-case-optimization/SKILL.md` | +9 / −0 | 同上 | 同上 |
| `code-optimizer/opencode/drive-claude-optimize-pipeline/SKILL.md` | +1 / −0 | frontmatter 新增 `platform: claude-only` | 该技能在 `opencode.exclude` 中，覆盖层不会被安装，属死代码；已删除（本 PR） |
| `code-optimizer/opencode/batch-drive-optimize-pipeline/SKILL.md` | +9 / −8 | 7 行 `.claude/skills/...` → `.opencode/skills/...` 路径替换；另删掉了主源中"`SESSION_COMPLETE` 等完成标记只有单独成行才被识别"这句限制；另有 1 行 `platform: claude-only` frontmatter | 该技能在 `opencode.exclude` 中，覆盖层不会被安装，属死代码；已删除（本 PR；被删的那句规则不随覆盖层生效，无需回流） |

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
| `tests/test_install_platform.sh` / `.ps1` | 断言覆盖层已应用 | 改为断言安装产物；`.ps1` 已增加渲染结果断言 |
| `tests/test_dsh_install.mjs` | 含 `dsh/<skill>/SKILL.md` 覆盖层行为的夹具 | 夹具保留（验证适配器行为），但主源不再提供 DSH 覆盖层 |
| `tests/test_overlay_dead_code.py` | 新增 | 断言 `catalog/packages.json` 中 `opencode.exclude` 列出的技能不再有 `opencode/` 覆盖层；`drive-claude-optimize-pipeline` 与 `batch-drive-optimize-pipeline` 两份已删除 |

---

## 5. 已收敛

| 覆盖层 | PR | 处理 | 主源改动 |
| --- | --- | --- | --- |
| `app-tuner/opencode/kpbot-app-tuner` | !588 | 删除 | 无：与主源逐字节相同 |
| `code-optimizer/opencode/multimedia-code-optimizer` | !588 | 删除 | agents 去掉 `model: inherit`（省略即继承父模型，两种宿主一致）；该技能本就在 `opencode.exclude` 中 |
| `code-optimizer/opencode/arm-instructions-query` | !588 | 删除 | 安装路径不再写平台目录名 |
| `code-optimizer/opencode/compiler-flag-tuning` | !588 | 删除 | `Read` / `AskUserQuestion` 改为动作描述 |
| `code-optimizer/opencode/apply-optimization` | !588 | 删除 | `Read` / `Edit` 改为动作描述；任务跟踪由 `TaskCreate` / `TaskUpdate` 调用改为“四项任务 + 用宿主任务工具跟踪，无任务工具时在回复中逐一说明”的步骤描述。这是行为变更：OpenCode 产物不再含 `todowrite` 结构化调用，依赖模型自行选择工具 |
| `code-optimizer/opencode/drive-claude-optimize-pipeline` | 本 PR | 删除 | 无：技能在 `opencode.exclude` 中，覆盖层从不被安装 |
| `code-optimizer/opencode/batch-drive-optimize-pipeline` | 本 PR | 删除 | 无：同上；覆盖层里被删掉的“完成标记必须单独成行”规则不随覆盖层生效，无需回流 |

安装期由 `install.sh` 与 `install.ps1` 调用 `tools/render_skills.py --installed-root … --platform opencode --skill <id>…`，只对本次安装的技能做平台替换；校验见 `tests/test_overlay_convergence.py`。
