# 平台适配表

> 定义 KPBot 技能在六个宿主工具上的安装位置、注入的 frontmatter、工具与机制映射、路径占位符，以及各平台的能力缺口。
>
> 📖 配套：[仓库结构与技能规范](repo-structure.md) · [技能清单 schema](skill-manifest-schema.md)

本文中的平台事实均来自各平台官方文档（链接见各节）。标注"待验证"的项尚未在官方文档或实测中确认，接入前需先核实。

---

## 1. 总览

| 平台 | 项目级技能目录 | 全局技能目录 | 技能 ID 来源 | frontmatter 注入 | 子代理机制 | 工具白名单 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Claude Code | `.claude/skills/<id>/` | `~/.claude/skills/<id>/` | 目录名（待验证） | `allowed-tools`（按需） | `agents/*.md`，frontmatter 支持标量 `tools` | 支持 |
| OpenCode | `.opencode/skills/<id>/`（兼容 `.claude/skills`、`.agents/skills`） | `~/.config/opencode/skills/<id>/`（兼容 `~/.claude/skills`、`~/.agents/skills`） | **路径**；`name` 仅作显示名 | `metadata.opencode/autoinvoke: false` | agents frontmatter **不能**用标量 `tools`（会导致整个会话启动失败） | 不支持 |
| Codex | `.agents/skills/<id>/` | `~/.agents/skills/<id>/` | frontmatter `name`（重名报错） | — | `agents/*.md` 仅作角色参考，不自动注册 | — |
| DSH | `.dsh/skills/<id>/` | `$DSH_HOME/skills/<id>/` 或 `~/.dsh/skills/<id>/` | frontmatter `name`（必须是 kebab-case）；目录名原样保留 | `disable-model-invocation` / `user-invocable` / `model-invocable` | 待验证 | 待验证 |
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

- 安装位置：项目级 `.opencode/skills/`；同时兼容 `.claude/skills` 与 `.agents/skills`，从当前目录向上逐级查找。
- 发现规则：**含 `SKILL.md` 的目录即一个技能，不再向内搜索**；`SKILL.md` 可嵌在分组目录中（如 `skills/teams/release/SKILL.md`）；隐藏目录与 `node_modules` 跳过；向下最多六层。
- 技能 ID：由文件路径决定；`name` 只是显示名。推荐 ID 符合 `^[a-z0-9]+(-[a-z0-9]+)*$`，与目录名对齐。
- frontmatter：`name`、`description`、`metadata.opencode/autoinvoke`（`false` 时对模型隐藏但仍可按 ID 显式加载）、`disable-model-invocation`；`license` / `compatibility` 可接受但不解释。
- 工具映射：`TaskCreate` / `TaskUpdate` → `todowrite`；`Read` / `Edit` / `Bash` → `read` / `edit` / `bash`。
- agents frontmatter 不能含标量 `tools`（OpenCode 在配置加载时报 "Expected object | undefined"，整个会话无法启动）；本仓库 `tests/test_agent_frontmatter_compat.py` 对此有断言。
- 其他：支持 `opencode.json` 的 `skills` 数组添加本地目录或 HTTP catalog（`index.json`），后续可只发布 `dist` 或 catalog。

### 2.3 Codex

- 安装位置：项目级 `.agents/skills/`，全局 `~/.agents/skills/`（参考 <https://developers.openai.com/codex/skills/>）。
- 发现规则（`adapters/codex/install.py:194-198`）：只识别 `skills/<包>/SKILL.md`、`skills/<包>/*/SKILL.md`、`skills/<包>/skills/*/SKILL.md` 三种入口。
- 技能 ID：frontmatter `name`；重名直接报错（`install.py:207`）。
- 子代理：`agents/*.md` 保留为角色参考，不自动注册为 Codex 子代理。
- 安装器不写入 `AGENTS.md`、`.codex/config.toml`。

### 2.4 DSH

- 安装位置：项目级 `.dsh/skills/`，全局 `$DSH_HOME/skills/` 或 `~/.dsh/skills/`。
- 技能 ID（`adapters/dsh/catalog.mjs:7-14, 64`）：目录名原样保留，但 frontmatter `name` 必须符合 `^[a-z0-9]+(?:-[a-z0-9]+)*$`。
- 支持的 frontmatter：`disable-model-invocation`、`user-invocable`、`model-invocable`（须为布尔）。
- 现状：`Plugins/code-optimizer/dsh/kpbot-code-optimizer/SKILL.md` 是一份 159 行的重写版（主源 1123 行），见 [覆盖层收敛清单](overlay-convergence.md)。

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

## 3. `Plugins/platform/<platform>.yaml` 的结构

构建期渲染器读取以下声明，把平台中立的主源渲染为 `dist/<platform>/`。

```yaml
# Plugins/platform/opencode.yaml
id: opencode
install:
  project: .opencode/skills
  global: ~/.config/opencode/skills
frontmatter:
  inject:
    internal_visibility: {metadata.opencode/autoinvoke: false}   # visibility: internal 时注入
  strip: [allowed-tools]                                          # 平台不识别的字段
tools:                              # 键为主源中的中性工具名，值为平台工具名
  read_file: read
  edit_file: edit
  write_file: write
  run_shell: bash
  task_list: todowrite
  task_update: todowrite
  ask_user: question
  web_search: websearch
  web_fetch: webfetch
  spawn_subagent: null               # 平台不支持时显式写 null
paths:
  SKILL_DIR: ""                     # OpenCode 以相对路径解析，无需占位符
agents:
  strip_frontmatter: [tools]        # agents/*.md 的 frontmatter 中需移除的字段
  subagent_dir: agents
capabilities:
  skill_tool_whitelist: false
  subagents: false
  dynamic_workflows: true
```

以上示例省略了 `display_name`、`docs`、`skill_id_source` 与 `frontmatter.passthrough`，完整字段见 `Plugins/platform/opencode.yaml`；结构校验由 `tools/validate_platform_adapters.py` 执行。

| 键 | 含义 |
| --- | --- |
| `install.project` / `install.global` | 该平台的技能安装位置 |
| `frontmatter.inject` | 按条件注入到 SKILL.md frontmatter 的字段；键为触发条件（如 `internal_visibility`） |
| `frontmatter.strip` | 渲染时从 frontmatter 移除的字段 |
| `tools` | 主源中的中性工具名 → 平台工具名 |
| `paths.SKILL_DIR` | 主源中 `${SKILL_DIR}` 的替换值；空字符串表示该平台按相对路径解析 |
| `agents.strip_frontmatter` | agents 定义中该平台不兼容的字段 |

---

## 4. 主源正文中立写法

| 中性写法 | Claude Code | OpenCode | 备注 |
| --- | --- | --- | --- |
| `${SKILL_DIR}/scripts/x.sh` | `${CLAUDE_SKILL_DIR}/scripts/x.sh` | `scripts/x.sh` | 相对 SKILL.md 所在目录 |
| `read_file` / `edit_file` / `run_shell` | `Read` / `Edit` / `Bash` | `read` / `edit` / `bash` | Trae / Codex / DSH 保持中性写法 |
| `task_list` | `TaskCreate` / `TaskUpdate` | `todowrite` | 其余平台退化为正文中的检查清单 |
| `spawn_subagent(<role>)` | 调用 `agents/<role>.md` | 不支持 | Trae 仅 SOLO 模式；WorkBuddy 用 `context: fork` + `agent` |

---

## 5. 能力缺口与处理

| 缺口 | 影响的平台 | 处理方式 |
| --- | --- | --- |
| 无技能级工具白名单 | OpenCode、Trae | `allowed-tools` 只注入支持的平台；其余平台依靠正文约定 |
| agents frontmatter 不支持标量 `tools` | OpenCode | 渲染时从 agents 定义中移除 `tools` |
| 子代理仅在特定模式可用 | Trae（SOLO 模式） | 工作流在无子代理时改为串行执行，并在状态中记录降级 |
| 技能内嵌套子技能不被发现 | OpenCode；Claude Code / OpenCode 安装器视为内部资源 | 拉平为同级技能，用 `parent` 关联，`visibility: internal` 隐藏 |
| 安装器之间的嵌套处理不一致 | `install.ps1` 会把 `<技能>/skills/<内层>` 提升为顶层技能，`install.sh` 不会 | 由 catalog 统一声明技能集合，安装器不再自行推导 |
