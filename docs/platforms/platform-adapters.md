# 平台适配表

> 定义 KPBot 技能在六个宿主工具上的安装位置、注入的 frontmatter、工具与机制映射、路径占位符，以及各平台的能力缺口。
>
> 📖 配套：[仓库结构与技能规范](../governance/repo-structure.md) · [技能清单 schema](../governance/skill-manifest-schema.md) · [Codex 接入指南](codex.md) · [DSH 接入指南](dsh.md) · [安装指南](../../INSTALL.md)

本文中的平台事实均来自各平台官方文档（链接见各节）。标注"待验证"的项尚未在官方文档或实测中确认，接入前需先核实。

---

## 1. 总览

| 平台 | 项目级技能目录 | 全局技能目录 | 技能 ID 来源 | frontmatter 注入 | 子代理机制 | 工具白名单 |
| --- | --- | --- | --- | --- | --- | --- |
| Claude Code | `.claude/skills/<id>/` | `~/.claude/skills/<id>/` | 目录名（待验证） | `allowed-tools`（按需） | `agents/*.md`，frontmatter 支持标量 `tools` | 支持 |
| OpenCode | `.opencode/skills/<id>/`（兼容 `.claude/skills`、`.agents/skills`） | `${XDG_CONFIG_HOME:-~/.config}/opencode/skills/<id>/`（未设置 `XDG_CONFIG_HOME` 时为 `~/.config/opencode/skills/<id>/`；兼容 `~/.claude/skills`、`~/.agents/skills`） | **路径**；`name` 仅作显示名 | `metadata.opencode/autoinvoke: false` | subagent 工具调用子代理（按 agent ID，后台运行；内置 General / Explore，自定义角色写在 `opencode.jsonc` 的 `agents` 键下或 `.opencode/agents/<name>.md`）；agents frontmatter **不能**用标量 `tools`（会导致整个会话启动失败） | 不支持 |
| Codex | `.agents/skills/<id>/` | `~/.agents/skills/<id>/` | frontmatter `name`（重名报错） | — | `agents/*.md` 仅作角色参考，不自动注册 | — |
| DSH | `.dsh/skills/<id>/` | `$DSH_HOME/skills/<id>/` 或 `~/.dsh/skills/<id>/` | frontmatter `name`（必须是 kebab-case）；目录名原样保留 | `disable-model-invocation` / `user-invocable` / `model-invocable` | 运行时支持异步 `subagent`（`dsh.yaml` 保守标 `false`，待公开规范） | 待验证 |
| Trae | `.trae/skills/<id>/`（需目录可信） | `~/.trae-cn/skills/<id>/`（Windows：`%userprofile%/.trae-cn/skills/<id>/`） | 待验证 | 仅 `name` + `description` | `.trae/agents/<name>.md`（`name` / `description` / `model` / `tools` / `disallowedTools` / `mcpServers`）；**仅 SOLO 模式可用** | 技能级不支持 |
| WorkBuddy Code CLI | `.codebuddy/skills/<id>/` | `~/.codebuddy/skills/<id>/` | 待验证 | `allowed-tools` / `disable-model-invocation` / `user-invocable` / `context: fork` / `agent` / `model` / `hooks` | `context: fork` + `agent` | 支持（`allowed-tools`） |

**关键结论**：六端并不等价。OpenCode 没有技能级工具白名单，Trae 没有技能级工具白名单且子代理只在 SOLO 模式可用。主源正文里的"工具约束"与"子代理编排"在这两个平台上必须退化为正文约定，能力矩阵需如实标注，不能假装六端一致。

---

## 2. 逐平台说明

### 2.1 Claude Code

- 安装位置：项目级 `.claude/skills/`，全局 `~/.claude/skills/`。
- 子代理：`<skill>/agents/*.md`，frontmatter 可用标量 `tools` 白名单。
- 路径占位符：`${CLAUDE_SKILL_DIR}`。
- 技能 ID 的派生规则（目录名还是 frontmatter）本仓库尚未查证，标注为待验证。

### 2.2 OpenCode

来源：<https://opencode.ai/docs/skills>（官方）。

- 安装位置：项目级 `.opencode/skills/`，全局 `${XDG_CONFIG_HOME:-~/.config}/opencode/skills/`（默认 `~/.config/opencode/skills/`）；同时兼容 `.claude/skills` 与 `.agents/skills`，从当前目录向上逐级查找。
- 发现规则：**含 `SKILL.md` 的目录即一个技能，不再向内搜索**；`SKILL.md` 可嵌在分组目录中（如 `skills/teams/release/SKILL.md`）；隐藏目录与 `node_modules` 跳过；向下最多六层。
- 技能 ID：由文件路径决定；`name` 只是显示名。推荐 ID 符合 `^[a-z0-9]+(-[a-z0-9]+)*$`，与目录名对齐。
- frontmatter：`name`、`description`、`metadata.opencode/autoinvoke`（`false` 时对模型隐藏但仍可按 ID 显式加载）、`disable-model-invocation`；`license` / `compatibility` 可接受但不解释。
- 工具映射（V2 工具名，见 <https://opencode.ai/docs/tools/>）：`TaskCreate` / `TaskUpdate` → `todowrite`；`Read` / `Edit` / `Bash` → `read` / `edit` / `shell`（V1 的 `bash` 已改名 `shell`，见 <https://opencode.ai/docs/migrate-v1/>）。
- 子代理：`subagent` 工具启动子会话，入参为 agent ID、`description` 与完整 `prompt`；子代理始终在后台运行，调用立即返回 `sessionID`，父会话在子代理空闲时收到 `<subagent>` 消息。内置 General 与 Explore；自定义角色定义在 `opencode.jsonc` 的 `agents` 键下，或 `.opencode/agents/<name>.md`（frontmatter `mode: subagent`）（来源 <https://opencode.ai/docs/agents/>、<https://opencode.ai/docs/tools/>）。
- 技能加载：原生 `skill` 工具，模型按技能 ID 调用 `skill({ id })`，OpenCode 把技能正文（不含 frontmatter）加入会话（来源 <https://opencode.ai/docs/skills/>）。主源用中性写法 `load_skill(<技能名>)`，渲染器不映射；技能名与 ID 对齐（见上）。
- agents frontmatter 不能含标量 `tools`（OpenCode 在配置加载时报 "Expected object | undefined"，整个会话无法启动）；本仓库 `tests/governance/test_agent_frontmatter_compat.py` 对此有断言。
- 其他：支持 `opencode.json` 的 `skills` 数组添加本地目录或 HTTP catalog（`index.json`），后续可只发布 `dist` 或 catalog。

### 2.3 Codex

详见 [Codex 接入指南](codex.md)。

- 安装位置：项目级 `.agents/skills/`，全局 `~/.agents/skills/`（参考 <https://developers.openai.com/codex/skills/>）。
- 选择规则（`adapters/codex/install.py:170-211`）：直接调用 `tools/catalog_select.py` 读取 `catalog/skills.json` 与 `catalog/packages.json`（支持 `--plugins` 解析传递依赖闭包），不回退目录遍历。
- 技能 ID：frontmatter `name`；重名直接报错（`adapters/codex/install.py:207`）。
- 子代理：`agents/*.md` 保留为角色参考，不自动注册为 Codex 子代理。
- 安装器不写入 `AGENTS.md`、`.codex/config.toml`。

### 2.4 DSH

详见 [DSH 接入指南](dsh.md)。

- 安装位置：项目级 `.dsh/skills/`，全局 `$DSH_HOME/skills/` 或 `~/.dsh/skills/`；同时支持通过 `kpbot-dsh` 原生 Skill Provider bundle 免复制加载。
- 技能 ID（`adapters/dsh/catalog.mjs:7-14, 64`）：目录名原样保留，但 frontmatter `name` 必须符合 `^[a-z0-9]+(?:-[a-z0-9]+)*$`。
- 支持的 frontmatter：`disable-model-invocation`、`user-invocable`、`model-invocable`（须为布尔）。
- 渲染声明与适配器现状：因尚无公开厂商文档链接，`skills/platform/dsh.yaml` 将 `tools` 保持中性、`capabilities` 保守置为 `false`；运行时统一由 `adapters/dsh/` 注入 `adapters/dsh/runtime.md` 工具协议。当前支持 `dsh` 的具体功能插件与整域/工具 bundle 清单以派生包清单 `catalog/packages.json`（见 [`catalog/README.md`](../../catalog/README.md)）中 `platforms` 含 `dsh` 的条目实时统计为准（也可通过 `kpbot list-plugins dsh` 查询）。`adapters/dsh/overlays/kpbot-code-optimizer/SKILL.md` 是仓内唯一保留的平台覆盖层（159 行重写版，对应主源 1009 行），承载 DSH 原生执行协议（`resourceBase` 解析、`subagent` 异步返回启动名称、`ask_user_question` 无自动同意计时器），在规则 R7 中显式豁免。

### 2.5 Trae

来源：<http://docs.trae.cn/ide_skills>、<https://docs.trae.cn/ide_subagents>（官方）。

- 安装位置：项目级 `<workspace>/.trae/skills/<id>/`（只加载可信目录中的项目技能）；全局 `~/.trae-cn/skills/<id>/`，Windows 为 `%userprofile%/.trae-cn/skills/<id>/`。远程开发时技能必须装在远端。
- 技能结构：必须含 `SKILL.md`，可选 `examples/`、`templates/`、`resources/`。
- frontmatter：官方文档只列出 `name` 与 `description`；**没有技能级工具白名单**。
- 子代理：定义在 `.trae/agents/<name>.md`（项目级）或 `~/.trae-cn/agents/<name>.md`（用户级），frontmatter 含 `name`（必填）、`description`（必填）、`model`、`tools`、`disallowedTools`、`mcpServers`。**仅 SOLO 模式的 SOLO Agent 可调用**；项目级同名覆盖用户级。
- 技能 ID 来源与子代理在技能目录内的注册方式待验证。

### 2.6 WorkBuddy Code CLI

来源：<https://www.codebuddy.cn/docs/cli/skills>（官方）。

- 安装位置：项目级 `.codebuddy/skills/<id>/`，用户级 `~/.codebuddy/skills/<id>/`。
- frontmatter：`name`（缺省用目录名）、`description`、`allowed-tools`（逗号分隔）、`disable-model-invocation`、`user-invocable`、`context`（`fork` 时在独立子代理上下文执行）、`agent`（配合 `context: fork`）、`model`、`hooks`。
- 占位符：`${CODEBUDDY_SKILL_DIR}`（当前 SKILL.md 所在目录）、`${CODEBUDDY_PLUGIN_ROOT}`；为兼容 Claude Code，`${CLAUDE_PLUGIN_ROOT}`、`${CLAUDE_SKILL_DIR}`、`${CLAUDE_SESSION_ID}` 也被识别为等价别名。未设置的环境变量占位符原样保留。
- 技能 ID 来源待验证。

---

## 3. `skills/platform/<platform>.yaml` 的结构

构建期渲染器 `tools/render_skills.py` 读取以下声明，把平台中立的主源渲染为 `dist/<平台>/<id>/`。`install.sh` 与 `install.ps1` 在 OpenCode 安装时调用 `python3 tools/render_skills.py --installed-root <skills 目录> --platform opencode --skill <id> [--skill <id> …]`，只对点名的技能就地渲染（`SKILL.md` 与 `agents/*.md`）。安装器先把本次安装的技能复制到配置目录下的暂存目录，再以 `--installed-root <暂存目录> --skill <id>…` 在暂存副本上渲染，成功后才替换已安装的目录，所以用户自建技能不会被触碰。手工对已有目录调用该模式时：必须逐个点名技能，符号链接目录会被跳过并报告，任一技能失败则退出码为 1。`install.sh` 与 `install.ps1` 不再合并覆盖层（仓库内已无 `opencode/` 目录，相关代码已删除）；OpenCode 的安装结果完全由渲染得到。`dist/` 不入库，由 `python3 tools/render_skills.py` 按需生成：默认渲染试点技能（`apply-optimization`、`arm-instructions-query`、`compiler-flag-tuning`）与全部平台；`--skill <id>` 指定技能（在所有平台渲染）；`--all` 对每个平台只渲染 catalog 为该平台选中的技能（即该平台安装器实际安装的集合；trae、workbuddy 已登记进 catalog，但尚无安装器）；`--platform <id>` 指定平台。渲染器只做四类白名单替换：

1. `tools` 中的中性工具名 → 平台工具名。映射为 `null` 的保持中性写法；只在正文行替换，带语言标记的代码块（python、bash 等）内不替换。
2. `${SKILL_DIR}` → `paths.SKILL_DIR`，对所有行生效（包括代码块内）。`${SKILL_DIR}/x` 在值为 `X` 时变为 `X/x`，值为空时变为 `x`；单独出现的 `${SKILL_DIR}` 变为该值，值为空时为 `.`（占位符的含义就是技能目录自身）。
3. `paths.rewrite` 中的字面替换（如 codex 把 `.claude/skills/` 改写为 `.agents/skills/`），在占位符替换之后按表顺序执行。
4. frontmatter：按 `strip` 删除字段，技能 `visibility: internal` 时按 `inject.internal_visibility` 追加字段；`agents/*.md` 按 `agents.strip_frontmatter` 删除。

```yaml
# skills/platform/opencode.yaml
id: opencode
install:
  project: .opencode/skills
  global: ~/.config/opencode/skills   # 设置 XDG_CONFIG_HOME 时安装器落到 $XDG_CONFIG_HOME/opencode/skills
frontmatter:
  inject:
    internal_visibility: {metadata: {opencode/autoinvoke: false}}   # visibility: internal 时注入；嵌套映射按 YAML 嵌套输出
  strip: [allowed-tools]                                          # 平台不识别的字段
tools:                              # 键为主源中的中性工具名，值为平台工具名
  read_file: read
  edit_file: edit
  write_file: write
  run_shell: shell
  task_list: todowrite
  task_update: todowrite
  ask_user: question
  web_search: websearch
  web_fetch: webfetch
  spawn_subagent: null               # OpenCode 支持子代理（subagent 工具）；调用形状不同，渲染器保留中性字面量
paths:
  SKILL_DIR: ""                     # OpenCode 以相对路径解析，无需占位符
agents:
  strip_frontmatter: [tools]        # agents/*.md 的 frontmatter 中需移除的字段
  subagent_dir: agents
capabilities:
  skill_tool_whitelist: false
  subagents: true                    # subagent tool; custom roles under `agents` in opencode.jsonc or .opencode/agents/<name>.md
  dynamic_workflows: true
```

以上示例省略了 `display_name`、`docs`、`skill_id_source` 与 `frontmatter.passthrough`，完整字段见 `skills/platform/opencode.yaml`；结构校验由 `tools/validate_platform_adapters.py` 执行。

| 键 | 含义 |
| --- | --- |
| `install.project` / `install.global` | 该平台的技能安装位置 |
| `frontmatter.inject` | 按条件注入到 SKILL.md frontmatter 的字段；键为触发条件（如 `internal_visibility`） |
| `frontmatter.strip` | 渲染时从 frontmatter 移除的字段 |
| `tools` | 主源中的中性工具名 → 平台工具名 |
| `paths.SKILL_DIR` | 主源中 `${SKILL_DIR}` 的替换值；空字符串表示该平台按相对路径解析 |
| `agents.strip_frontmatter` | agents 定义中该平台不兼容的字段 |

`python3 tools/render_skills.py --check` 在临时目录重新渲染并核对：(a) 正文的每处差异都逐 token 归因到上述第 1–3 类替换，否则失败；(b) frontmatter 的差异只能是 `strip` 列表内的键被删除与 `inject` 期望的行被追加，其余行必须逐行相同，否则失败；(c) 若 `dist/<平台>/<id>/` 已存在，其整个目录（`SKILL.md`、`agents/` 及其余文件）必须与新渲染结果一致，多出或缺少的文件同样报错。`--audit` 列出主源正文中仍在使用的平台专有工具名与安装路径，这些主源尚未改为中性写法；仓库内原有的 OpenCode 整文件覆盖层已全部收敛删除。

---

## 4. 主源正文中立写法

| 中性写法 | Claude Code | OpenCode | 备注 |
| --- | --- | --- | --- |
| `${SKILL_DIR}/scripts/x.sh` | `${CLAUDE_SKILL_DIR}/scripts/x.sh` | `scripts/x.sh` | 相对 SKILL.md 所在目录 |
| `read_file` / `edit_file` / `run_shell` | `Read` / `Edit` / `Bash` | `read` / `edit` / `shell` | Trae / Codex / DSH 保持中性写法 |
| `task_list` | `TaskCreate` | `todowrite` | 渲染器做 1:1 的字面替换，不按上下文展开；`task_update` 同样 1:1 映射为 `TaskUpdate` / `todowrite`。其余平台保留 `task_list` 字面量，由正文约定如何跟踪 |
| `spawn_subagent(<role>)` | 渲染为 `Task(<role>)`，由模型按 `Task` 的参数形式调用，角色名放入 `subagent_type`，加载技能目录下的 `agents/<role>.md` | 渲染器不改写，仍为 `spawn_subagent(<role>)` 字面量 | DSH 保留字面量，由运行时注入的 `adapters/dsh/runtime.md` 协议映射为原生异步 `subagent`；不支持子代理的 Codex 与仅在 SOLO 模式支持的 Trae 保留字面量，由正文约定串行执行；OpenCode 支持子代理（`subagent` 工具），但调用形状与中性写法不同，同样保留字面量；WorkBuddy 同样保留字面量 |
| `load_skill(<技能名>)` | `Skill` 工具，由模型按其签名调用 | `skill` 工具，签名为 `skill({ id })`，按技能 ID 加载 | 渲染器不映射：`skill` 与 `task` 是常见英文词，映射后 `--audit` 会把主源里的普通用词判为平台专有写法（实测 592 条命中、433/598 个技能）；主源用位置参数写法，由模型按各平台工具签名适配 |

---

## 5. 能力缺口与处理

| 缺口 | 影响的平台 | 处理方式 |
| --- | --- | --- |
| 无技能级工具白名单 | OpenCode、Trae | `allowed-tools` 只注入支持的平台；其余平台依靠正文约定 |
| agents frontmatter 不支持标量 `tools` | OpenCode | 渲染时从 agents 定义中移除 `tools` |
| 子代理仅在特定模式可用 | Trae（SOLO 模式） | 工作流在无子代理时改为串行执行，并在状态中记录降级 |
| 技能内嵌套子技能不被发现 | OpenCode；Claude Code / OpenCode 安装器视为内部资源 | 拉平为同级技能，用 `parent` 关联，`visibility: internal` 隐藏 |
| 安装器之间的嵌套处理不一致 | `install.ps1` 会把 `<技能>/skills/<内层>` 提升为顶层技能，`install.sh` 不会 | 由 catalog 统一声明技能集合，安装器不再自行推导 |
