# 覆盖层收敛清单

> 记录 `Plugins/<插件>/opencode/` 与 `Plugins/<插件>/dsh/` 下原有整文件 SKILL.md 覆盖层的收敛结果与处理方式。
>
> 📖 配套：[平台适配表](platform-adapters.md) · [仓库结构与技能规范](repo-structure.md)

---

## 1. 结果

OpenCode 覆盖层 27 个已全部删除，仓库内不再有 `Plugins/<插件>/opencode/` 目录。平台差异由 `tools/render_skills.py` 在安装期渲染（规则见 [平台适配表 §3](platform-adapters.md)）。

仍保留的唯一覆盖层是 `adapters/dsh/overlays/kpbot-code-optimizer/SKILL.md`：它是 DSH 的原生执行协议（`resourceBase` 解析、`subagent` 异步返回启动名称、`ask_user_question` 无自动同意计时器），不是工具名改写，见 §4。

收敛分四个 MR 完成：

| MR | 收敛的覆盖层 | 主源改动 |
| --- | --- | --- |
| !588 | `kpbot-app-tuner`、`multimedia-code-optimizer`、`arm-instructions-query`、`compiler-flag-tuning`、`apply-optimization` | 工具调用改为动作描述或中性名；`apply-optimization` 的任务跟踪改为散文 |
| !596 | `batch-drive-optimize-pipeline`、`drive-claude-optimize-pipeline` | 无：所在技能在 `opencode.exclude` 中，覆盖层从不被安装（死代码） |
| !599 | `kpbot-code-optimizer` | 工具调用改为中性名；任务跟踪改为散文；删除 Claude 专属段（sandbox 预检、会话层恢复、TF 平台检查）；14 份 `prompts/stage.*.md` 同步 |
| 本 MR | 其余 19 个（见 §2） | 见 §2 |

---

## 2. 本 MR 收敛的 19 个

主源统一按以下规则改写，覆盖层整目录删除：

1. **任务跟踪**：`TaskCreate` / `TaskUpdate` 调用改为散文（任务清单 + “将 … 标记为进行中 / 完成”）。OpenCode 的 `todowrite` 只接受一个 `todos` 列表，而 `task_list` 与 `task_update` 在 OpenCode 下都映射为 `todowrite`，1:1 改名会产出形状错误的调用。**这是 OpenCode 侧的行为变更**：产物不再含结构化任务调用。
2. **工具名**：`Read` / `Edit` / `Write` / `Bash` / `AskUserQuestion` / `WebSearch` / `WebFetch` 改为中性名 `read_file` / `edit_file` / `write_file` / `run_shell` / `ask_user` / `web_search` / `web_fetch`，渲染器按平台 1:1 映射。
3. **加载技能与派发子代理**：`Skill({ skill, args })` 改为 `load_skill("<技能名>")`，`Agent({...})` 改为 `spawn_subagent({...})`；渲染器不映射 `load_skill`，`spawn_subagent` 仅在 Claude Code 渲染为 `Task`。
4. **多选**：`multiSelect: false` 删除；`multiSelect: true` 改为中性字段 `multi_select: true`，由模型映射到宿主字段（Claude Code `multiSelect`、OpenCode `multiple`）。

| 覆盖层 | 原差异 | 处理 |
| --- | --- | --- |
| `adversarial-review` | +1 / −1，`Read` → `read` | 改为 `read_file` |
| `evolve-skill` | +16 / −16，工具名替换 | 改为中性名；覆盖层自己漏掉的 2 处一并修正 |
| `analyze-caller-context`、`analyze-testcase`、`decompose-tasks`、`parse-intent`、`analyze-hotspot`、`scalar-vector-hybrid`、`gather-context`、`fix-code`、`prepare-project` | 任务跟踪结构改写（+10/−6 到 +30/−26），部分含 `Read` / `Edit` / `AskUserQuestion` 改名 | 任务跟踪改散文 + 中性名 |
| `interactive-optimizer` | 任务跟踪改写；`WebSearch` → `websearch_web_search_exa`（与 `opencode.yaml` 的 `web_search: websearch` 不一致）；`multiSelect` | 任务跟踪改散文；`WebSearch` 按平台声明映射为 `websearch`；多选用中性字段 |
| `decide-optimization` | 任务跟踪改写；覆盖层删掉了 `analyze-prefetch-policy` 的三条规则 | 任务跟踪改散文；**以主源为准**，这三条规则在 OpenCode 侧恢复生效 |
| `apply-vectorization` | 覆盖层删掉了 `target_platform` 参数、目标平台能力矩阵与“以目标平台 `available` 为 ISA 许可”的判定规则 | **以主源为准**，这些规则在 OpenCode 侧恢复生效；`.claude/skills` 路径改由渲染器处理 |
| `verify-optimization` | 任务跟踪改写；`Read` / `Edit` 改名；`TaskOutput with block=false` 改为泛指 | 任务跟踪改散文；中性名；`TaskOutput with block=false` 改为“宿主提供的后台任务状态查询工具（不阻塞等待，如 Claude Code 的 `TaskOutput(block=false)`）” |
| `operation-fusion`、`precision-transform`、`special-case-optimization` | +9 / −0，“安全约束”段（容器化 A/B 用例的硬边界） | 三份相同，回流到各自主源末尾 |
| `kpbot-code-optimizer-workflow` | +83 / −57：`Skill` / `Agent` / `TaskCreate` / `Read` 改写；`prompts/perspective-algorithm.md` +15 / −15 | 与 !599 同样的改写；prompt 同步中性化 |

---

## 3. 收敛后的规则

1. `Plugins/<插件>/opencode/` 目录不再存在；`tests/test_overlays_converged.py` 断言这一点，`tools/validate_catalog.py` 的 R7 规则（`--strict` 下阻断）也只检查 `opencode/`。保留的 DSH 覆盖层（§4）显式豁免于 R7，见 [技能清单 schema §4](skill-manifest-schema.md) 第 7 条。
2. 平台差异只能通过以下方式表达：
   - `Plugins/platform/<平台>.yaml` 中的映射声明；
   - `skill.yaml` 的 `platforms` 与 `visibility`；
   - `catalog/packages.json` 的按平台排除项。
3. 主源正文中不出现平台专有写法（见 [平台适配表 §4](platform-adapters.md)）。`render_skills.py --audit` 仍会报出主源里的普通英文词（如 `*read*` 通配、`shell CFLAGS`、ask_user 的 `question=` 参数键），这些不是平台工具调用。
4. 任务跟踪一律用散文，不用结构化调用：Claude 的 `TaskCreate` / `TaskUpdate` 与 OpenCode 的 `todowrite` 调用形状不同，1:1 映射无法兼容。
5. `agents/*.md` 的平台差异由 `platform/<平台>.yaml` 的 `agents.strip_frontmatter` 处理。

---

## 4. 保留的 DSH 覆盖层

`adapters/dsh/overlays/kpbot-code-optimizer/SKILL.md`（159 行）是 DSH 的原生执行协议，与主源不是同一种东西：

- 用 `skill({name})` 输出的 `resourceBase` 解析共享资源目录；
- `subagent` 返回启动名称而不是阶段结果，完成通知另行交付；
- `ask_user_question` 没有自动同意计时器，空答复记为未确认；
- 不执行其他平台的 banner 路径回退链。

它由 `adapters/dsh/install.mjs` 与 `adapters/dsh/catalog.mjs` 直接读取（只支持 `SKILL.md` 形式的覆盖层）。把这份协议并回主源需要先设计 DSH 平台的渲染规则，不在本次范围内。

---

## 5. 对现有测试的影响

| 测试 | 现状 |
| --- | --- |
| `tests/test_overlays_converged.py` | 新增：无 opencode 覆盖层；20 个已收敛主源的散文里无 Claude 工具调用；每个主源在六个平台上渲染差异全部可归因；任务跟踪为散文；覆盖层删掉的规则已恢复；安全约束已回流；多选用中性字段 |
| `tests/test_install_platform.sh` / `.ps1` | 原断言“覆盖层替换了 `stage.parse-intent.md`”改为“安装的 prompt 与主源逐字节相同”（渲染器只改写 `SKILL.md` 与 `agents/*.md`） |
| `tests/test_agent_frontmatter_compat.py` | 删除了以 opencode 覆盖层为合规途径的两个测试与辅助函数；只保留“渲染器从 agents 定义中去掉 `tools` 键”这一条口径 |

改写后的指令没有用真实模型跑过行为用例，等价性目前是文本层面的。

---

## 6. 历史清单

收敛前的逐个分类与差异规模见 git 历史（本文件在 `20b95d19` 时的版本）。
