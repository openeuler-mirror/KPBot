# KPBot 仓库结构与技能规范

> 定义仓库的顶层布局、技能的唯一结构、清单（catalog）的职责，以及技能 ID 的命名规则。
>
> 📖 配套：[技能清单 schema](skill-manifest-schema.md) · [平台适配表](../platforms/platform-adapters.md) · [Skills 开发规范](STANDARDS.md) · [Skills 开发指南](skills-development-guide.md)

---

## 规范速查

| 类别 | 核心规则 |
| --- | --- |
| 技能单元 | 一个技能 = 一个目录 + 一个 `SKILL.md`；目录内不得再出现 `SKILL.md` |
| 技能 ID | 目录名 = frontmatter `name` = 技能 ID；kebab-case；全局唯一 |
| 分组 | 分组成员由 `catalog/skills.json` 声明；生成器与选择器以父目录的 `DOMAIN.md` 识别分组并补齐包级资源（§6），无 `DOMAIN.md` 的目录不被视为分组 |
| 归属 | 类型、领域、可见性、依赖只写在 `skill.yaml`，不写进 `SKILL.md` 正文，不靠目录位置表达 |
| 平台差异 | 只出现在 `skills/platform/*.yaml` 与构建产物中；主源正文保持平台中立 |
| 历史内容 | 已有的 `metadata`、`compatibility`、`license` 等字段原样保留（`metadata.domain` 除外，见硬规则 5），`evals/` 与 `cases/` 并存 |

---

## 1. 顶层布局

```text
KPBot/
├─ .claude-plugin/
│  └─ marketplace.json     # Claude Code 原生插件市场注册表（收录 88 个支持 claude 的插件包，由 build_claude_plugins.py 生成）
├─ catalog/                # 派生清单产物目录（见 catalog/README.md；JSON 产物不入 Git，源码运行自动推导，npm 发布时由 prepublishOnly 生成）
│  ├─ README.md            # 派生清单说明与本地物化命令（npm run build:catalog）
│  ├─ skills.json          # [gitignored 派生] 全部技能的注册表
│  ├─ packages.json        # [gitignored 派生] 发布包 → 技能集合 + 平台可用性 + 依赖图
│  └─ capabilities.json    # [gitignored 派生] 技能能力、执行特性与三态资产索引（含 adaptive 元数据）
├─ skills/                 # 主源根
│  ├─ workflows/           # 优化工作流：入口与其内部阶段（本身也是技能）
│  │  ├─ kpbot-adaptive-optimizer/
│  │  ├─ kpbot-app-tuner/
│  │  ├─ kpbot-code-optimizer/
│  │  ├─ kpbot-rsi-optimizer/
│  │  └─ ...               # apply-optimization、gather-context 等阶段技能
│  ├─ domains/             # 按领域归类的技能（15 个领域）
│  │  ├─ <domain>/
│  │  │  ├─ DOMAIN.md      # 领域范围、成员表、域内路由、边界、准入判据
│  │  │  ├─ domain.yaml    # 仅拆分为子领域插件的领域才有（见 §1.2）
│  │  │  ├─ <subdomain>/   # 子领域 = 插件 = 负责人目录，下面再放 <skill-id>/（§1.2）
│  │  │  └─ <skill-id>/    # 未拆分领域：一个技能一个目录；与领域强绑定的工具也放在这里
│  │  └─ ...
│  ├─ tools/               # 跨领域通用工具（平铺，不建子目录；含 tools.yaml 插件注册表与生成的 README.md，见 §1.2）
│  ├─ packages/            # 只有发布元数据的共享插件与核心包（plugin.json），成员由 skill.yaml 的 package 归入（§1.2）
│  ├─ public/              # 独立单技能发布插件（openwiki-sync、kunpeng-knowledge、memoryhub 等）
│  ├─ shared/              # 跨领域公共资源
│  │  └─ core/             # 被多个技能引用的公共脚本（如 print_logo.sh）
│  └─ platform/            # 平台适配声明（不是 SKILL.md 副本）
│     ├─ claude.yaml
│     ├─ opencode.yaml
│     ├─ codex.yaml
│     ├─ dsh.yaml
│     ├─ trae.yaml
│     └─ workbuddy.yaml
├─ adapters/               # 各平台安装适配器（读 catalog/*.json，从 skills/ 主源安装并按平台改写路径或叠加覆盖层）
│  ├─ codex/
│  ├─ dsh/
│  └─ windows/
├─ tools/                  # catalog 构建与严格校验、DOMAIN.md/marketplace 生成、平台渲染与插件预算治理工具链
├─ dist/                   # 可选离线构建产物（python3 tools/render_skills.py 生成，按平台分目录；不入库）
├─ bin/                    # kpbot 统一安装/查询/卸载 CLI
├─ docs/                   # 规范、平台适配与核心包文档（governance/、platforms/、code-optimizer/、app-tuner/、rsi-optimizer/）
├─ examples/               # 面向用户的标准输出与环境采集脱敏示例（如 examples/app-tuner/）
├─ tests/                  # 回归测试套件（按 governance/、platforms/、workflows/、tool_skills/、domains/、fixtures/ 分层组织）
├─ install.sh / install.ps1 # Linux / macOS 与 Windows 安装入口脚本
└─ README.md / INSTALL.md / package.json
```

### 1.1 三条边界

1. **`skills/` 是主源，平台差异在安装/构建期生成。** 平台专有内容（frontmatter 注入、工具名映射、路径占位符替换）通过 `skills/platform/*.yaml` 在安装暂存目录或 `dist/<platform>/` 中渲染生成，仓库内不再新增整文件 `SKILL.md` 覆盖层（唯一保留例外为承载 DSH 原生执行协议的 `adapters/dsh/overlays/kpbot-code-optimizer/SKILL.md`）。
2. **主源元数据是唯一输入，`catalog/` 是确定性派生清单层。** 技能的 `skill.yaml`、`SKILL.md` frontmatter 以及各包的 `.claude-plugin/plugin.json`、`domain.yaml`、`tools.yaml` 是唯一手写事实源；`catalog/{skills,packages,capabilities}.json` 是纯派生构建产物，**不提交入 Git**（`.gitignore` 忽略）以彻底消除新增技能 PR 的全局文件冲突。干净源码检出下，安装器与工具链（`tools/catalog_select.py`、`adapters/dsh/catalog.mjs`、`install.ps1`）自动推导 catalog；npm 发布前由 `prepublishOnly`（`npm run build:catalog`）物化并随包分发。目录结构只承担主源存放职责，安装选择严格以 catalog 规则为准。
3. **发布包与主源物理目录解耦。** `catalog/packages.json` 统一定义全部 90 个可安装包（77 个功能插件 + 13 个整域/整套 bundle）到主源技能的映射、平台支持矩阵与插件级依赖闭包；`.claude-plugin/marketplace.json` 由生成器从中导出全部 88 个支持 Claude Code 的插件索引（`common` 仅面向 Codex，`kunpeng-knowledge` 仅面向 OpenCode）。

### 1.2 子领域插件与跨领域共享工具插件

技能多、description 总量大的领域拆成若干**子领域**，每个子领域就是一个可单独安装的插件，同时也是一个负责人目录（便于定位归属、按路径做 CI 管控）。拆分按领域通过 `domain.yaml` 声明：当前 15 个领域中，12 个业务与专项领域已拆分为 **56 个子领域插件**（配 12 个整域 bundle），其余 3 个体量精简的通用底座领域（`os-system-tuning`、`compiler-toolchain`、`knowledge-meta`）保持平铺留在核心包中（完整清单见 §6）。

跨领域通用工具 `skills/tools/` 同样按职责拆为 10 个轻量共享插件（`kpbot-tools-profiling`、`kpbot-tools-ebpf`、`kpbot-tools-sysperf`、`kpbot-tools-ab-bench`、`kpbot-tools-opt-discipline`、`kpbot-tools-microarch`、`kpbot-tools-repo-view`、`kpbot-tools-opt-patterns`、`kpbot-tools-runtime-profilers`、`kpbot-tools-async`）及整套 bundle `kpbot-tools`，登记在 `skills/tools/tools.yaml` 中：与领域拆分不同，`skills/tools/` 保持**物理平铺**（不建子目录），成员通过 `skill.yaml` 的 `package` 归入 `skills/packages/<插件>/.claude-plugin/plugin.json`，使各领域插件只需依赖实际用到的那一个小工具插件，不回拉 `app-tuner` / `code-optimizer`。

```text
skills/domains/<domain>/
├─ domain.yaml                 # 子领域注册表：子领域 → 插件名、范围、owners；可选整域 bundle
├─ DOMAIN.md                   # 领域范围与准入判据（手写）+ 子领域索引与成员表（生成）
└─ <subdomain>/
   ├─ .claude-plugin/plugin.json   # 子领域插件的发布元数据（name = domain.yaml 中的 plugin）
   ├─ DOMAIN.md                    # 子领域说明（手写）+ 成员表（生成）
   └─ <skill-id>/                  # 技能目录，skill.yaml 声明 subdomain
```

规则（由 `tools/validate_catalog.py` 的 R10–R14 阻断）：

1. **注册、目录、字段三者一致**：`skill.yaml` 的 `subdomain` 必须在 `domain.yaml` 中登记，且等于技能所在的子领域目录名；已拆分领域的每个技能都必须声明 `subdomain`；领域根目录只放 `domain.yaml`、`DOMAIN.md` 和已登记的子领域目录；子领域目录内不放共享的 `references/`、`scripts/`、`subskills/`、`agents/`（R10 阻断；仅受 `tests/governance/test_repo_hygiene.py` 显式登记的不随包安装源码树资源允许留驻，当前为 `microservice/dpdk/dpdk-tuning-runbook.md`、`microservice/kitex/{WORKFLOW.md,assets/}` 与 `benchmark-methodology/replay-harness/evals/`，不再新增未登记游离文件）。
2. **发布归属**：子领域技能的 `package` 等于该子领域的插件名；例外是 `visibility: internal` 且有 `parent` 的内部子技能，它们的目录仍归子领域负责人，但**随父技能所在的包发布**（例如 `ceph-optimization` 随 `kpbot-app-tuner` 所在的 `app-tuner` 发布），保证派发它的工作流总能找到它。
3. **依赖显式化**：子领域技能与 `tools.yaml` 中登记的 `kpbot-tools-*` 工具技能，在运行时文档（`SKILL.md`、`references/`、`agents/`）里按名提到的、属于其他插件的技能，必须写进 `requires`（硬依赖，安装时一并装上）或 `suggests`（软依赖，只在运行时提示）。默认用 `suggests`；只有"不装就无法完成本技能流程"的才用 `requires`。
4. **插件依赖由生成器推导**：`tools/build_catalog.py` 把跨包的 `requires` 汇总成 `catalog/packages.json` 中各包的 `dependencies`，不手写；依赖图必须无环。`domain.yaml` 与 `tools.yaml` 的 `bundle` 各自生成一个不含技能、依赖其全部成员插件的包（如 `kpbot-database-storage`、`kpbot-tools`），用于整域或整套工具安装。依赖按插件整包安装（Claude Code 只支持插件级依赖），所以被硬依赖的技能应放在小的共享插件里，而不是大包里：这类只有发布元数据、不含技能目录的插件根放在 `skills/packages/<插件>/.claude-plugin/plugin.json`（如 `kpbot-tools-*`），成员仍留在原目录、用 `skill.yaml` 的 `package` 归入。`skills/tools/` 下的技能须全部归入 `tools.yaml` 登记的 `kpbot-tools-*` 插件，或在 `tools.yaml` 的 `exempt` 中显式豁免（仅限 `common` 包、编排器内部子技能及与编排器强耦合的配套技能，由 R14 阻断）。技能从大包迁入共享插件且大包内仍有技能通过相对路径依赖它时，在依赖方技能的 `skill.yaml` 写明 `requires`（或在原大包的 `plugin.json` 里用 `dependencies` 声明）；生成器把两者合并。
5. **安装**：不带 `--plugins` 时安装器默认安装该平台支持的全部插件（行为不变）。可通过统一 CLI（`kpbot install [project|global] <claude|opencode|codex|dsh> [path] --plugins <插件>[,<插件>…]`、`kpbot list-plugins`）、`install.sh … --plugins <插件>[,<插件>…]`（Claude Code、OpenCode、Codex、DSH，其中 DSH 经 `adapters/dsh/install.mjs`）与 `install.ps1 … --plugins <插件>[,<插件>…]`（Windows 下 Claude Code、OpenCode、DSH；Windows Codex 通过 `python adapters/codex/install.py install … --plugins …`）只安装所列插件及其传递依赖闭包（列表声明式替换当前 KPBot 受管安装集，未列出的受管插件会被卸载），`--list-plugins` 列出可用插件；四端受管清单（`kpbot-manifest.json` / `kpbot-codex-manifest.json`）记录 `requested_plugins` 与 `installed_plugins`，供根目录 `INSTALL.md` 内置的 `KPBot Install-Agent` 在增量加装时读取并做既有插件并集保护。Claude Code 原生 Marketplace 中各插件的 `dependencies` 由 `tools/build_claude_plugins.py` 生成，`claude plugins install <插件>@kpbot-marketplace` 时自动安装依赖。
6. **运行时兜底**：`skills/workflows/kpbot-app-tuner/references/domain-plugins.md` 与 `skills/workflows/kpbot-code-optimizer/references/domain-plugins.md` 列出全部子领域插件与跨领域工具插件（由 `tools/build_domain_docs.py` 生成）。工作流确定目标系统后，若对应插件未安装，应提示用户安装，而不是静默跳过。
7. **规模与治理**：按 token 而不是按技能个数衡量，所有非 bundle 发布包（含子领域插件、共享工具插件、核心包 `code-optimizer` / `app-tuner` / `common` 与 `public/*` 独立插件）的公开技能 description 总量建议不超过约 4k tokens（6,000 字符，由 R15 与 `tools/plugin_governance.py --budget [--strict-budget]` 看护；豁免仅在集中注册表 `domain.yaml` / `tools.yaml` 登记 `size_exception`）；只要有独立的用户群和负责人，技能少的子领域也可以单独成插件（1 个技能的子领域在 `domain.yaml` 登记 `size_exception` 说明理由）。`tools/plugin_governance.py` 同时提供从 `domain.yaml` / `tools.yaml` 导出 `CODEOWNERS`（`--codeowners`）及按变更路径识别受影响插件、反向依赖与 `cases/` 目录（`--affected`）的能力。

生成物（`DOMAIN.md` 成员表、插件索引、Claude Code `marketplace.json`）及派生清单都有 `--check`，改动技能后依次运行（无需提交 `catalog/*.json`）：

```bash
python3 tools/build_domain_docs.py && python3 tools/build_claude_plugins.py
python3 tools/validate_catalog.py --strict
# 若需本地物化 catalog/*.json（如验证 npm pack 发布包）：npm run build:catalog
```

---

## 2. 技能的唯一结构

```text
<skill-id>/
├── SKILL.md          # 必填。新增技能 frontmatter 仅写 name + description（存量可选透传字段见硬规则 5）
├── skill.yaml        # 必填（R5 --strict 阻断）。类型、领域、子领域、发布包、可见性、依赖、平台、入口与资源清单
├── references/       # 按需加载的知识文档
├── scripts/          # 可执行脚本
├── cases/            # 用例（见 docs/governance/case-spec.md）
├── evals/            # 评估集（存量保留，新增评测优先使用 cases/）
├── tests/            # 技能本地离线单测（统一使用复数 tests/，不新增单数 test/）
├── assets/           # 静态资产（头文件、模板、图标等）
├── templates/        # 输出/报告模板
├── agents/           # 平台中立的角色定义
└── workflows/        # 复杂技能的内部阶段定义（不含嵌套 SKILL.md）
```

> 标准子目录集合（`references/`、`scripts/`、`assets/`、`templates/`、`agents/`、`cases/`、`evals/`、`tests/`、`workflows/`）由 `tests/governance/test_repo_hygiene.py` 门禁看护；禁止新增非标子目录或技能根目录散落文件。

### 2.1 硬规则

| # | 规则 | 依据 |
| --- | --- | --- |
| 1 | 一个技能目录内有且只有一个 `SKILL.md`。`subskills/`、嵌套的 `skills/` 等形式的内部技能一律拉平为同级技能，用 `skill.yaml` 的 `parent` 指回父技能 | OpenCode 官方文档："A directory containing `SKILL.md` is one skill. OpenCode does not search inside it for more skills."；本仓库 `tools/build_catalog.py` 同样把这类目录视为技能内部资源，不记为 catalog 条目 |
| 2 | 目录名 = frontmatter `name` = 技能 ID，符合 `^[a-z0-9]+(-[a-z0-9]+)*$`，全局唯一 | OpenCode 以路径作 ID、`name` 仅作显示名；Codex 以 `name` 作身份并对重名报错。两端必须同名同目录 |
| 3 | 分组只由 catalog 声明 | 现有规则"有 `DOMAIN.md` 才递归、否则整组静默跳过"曾导致 `oceanbase-optimize` 的 5 个技能在 Claude Code / OpenCode 中装不上 |
| 4 | `SKILL.md` 正文保持平台中立：使用 ${SKILL_DIR} 占位符与中性工具名（`read_file` / `edit_file` / `run_shell` / `task_list` / `spawn_subagent`），不出现 `.claude/skills`、`TaskCreate` 等平台专有写法 | 平台词渗透是 27 个 opencode 覆盖层存在的根本原因 |
| 4a | 技能正文引用另一个技能的 `SKILL.md`（路由、转交、"见某技能"）时只用 `skill://<id>`，不写 `../<id>/SKILL.md`、`subskills/<id>/SKILL.md` 等相对路径；指向另一个技能目录内脚本或参考资料的路径不在此规则内（见 §2.3） | 相对路径把源码树的层级写进了技能正文，技能一旦搬迁或拉平就会断链；见 §2.3 |
| 5 | 历史内容不动：已有的 `metadata`、`compatibility`、`license` 等字段原样保留，`domain` 除外——frontmatter 里的 `metadata.domain` 是重构前的旧分组名，已全部删除，领域只写在 `skill.yaml`；`evals/` 与 `cases/` 并存 | 重构只加清单，不改历史内容；`domain` 是例外，因为同一个技能的领域不能在两处写成不同的值 |

### 2.2 新增技能时的 frontmatter

```yaml
---
name: kptools-ascend-profiling-free-windows   # = 目录名 = 技能 ID
description: 分析 Ascend Profiling 中空闲窗口的技能。当用户需要……时使用。
---
```

类型、领域、可见性等信息写在 `skill.yaml`（见 [技能清单 schema](skill-manifest-schema.md)），不写进 frontmatter。早期版本的技能曾在 frontmatter 的 `metadata` 里写 `domain`，取值是旧的分组名（如 `relational_database`），与 `skill.yaml` 的领域不对应；这些副本已全部删除（见硬规则 5），`tests/governance/test_no_frontmatter_domain.py` 断言 frontmatter 不再含 `domain`。技能自带的契约测试如果检查领域归属，应断言 `skill.yaml` 的 `domain`。

### 2.3 技能之间的引用：`skill://<id>`

技能正文需要指向另一个技能时，统一写成 `skill://<id>`，其中 `<id>` 是目标技能的 ID（= 目录名 = 其 frontmatter `name`），可带 `#章节锚点`。

```markdown
- 工作量尚不可比时，先回到 [工作量识别](skill://benchmark-workload-variance)。
- 回放验收未通过时，见 [回放验收](skill://verify-tokenizer-replay#回放验收)。
```

**解析规则**：`skill://<id>` 指向同级已安装技能目录 `<id>/SKILL.md`；`#锚点` 指向该文件中同名的章节。所有技能安装后都平铺在 `<tool>/skills/<id>/` 下，因此"同级目录"在任何一个宿主工具上都成立，与技能在源码树中的位置无关。

**由谁解析**：`skill://` 不是宿主工具或安装脚本识别的协议。安装脚本原样拷贝 `SKILL.md`，不做改写；宿主工具不解析该 scheme。解析者是读取该 `SKILL.md` 的 agent：它把 `<id>` 当作技能 ID，到当前安装树的 `skills/` 下定位 `<id>/SKILL.md` 并读取。`tests/governance/test_skill_references.py` 校验 `<id>` 对应一个会被安装到顶层的技能，并校验 `#锚点` 对应目标 `SKILL.md` 中现有的章节标题。

**与相对路径的区别**：`../<id>/SKILL.md` 在安装后的平铺布局里恰好也能用，但它把"两个技能在源码树里相邻"这一布局假设写进了正文——一旦其中一个技能被拉平（`subskills/<id>` → 同级）或搬迁到另一个领域目录，链接就失效。`skill://<id>` 只依赖 ID，不依赖布局。

**资源引用不在此规则内**：指向另一个技能目录内脚本或参考资料的路径（如拉平后的内部技能用 `../<父技能>/scripts/x.sh` 访问父技能的资源）仍是文件路径，`skill://<id>` 不表达文件路径，这类引用保持相对写法；安装后相关技能同级，相对路径在安装树中可解析。`tests/governance/test_skill_references.py` 校验主源 `SKILL.md` 中指向其他 `SKILL.md` 的链接（`../<id>/`、`../<目录>/<id>/`、`subskills/<id>/` 与无前缀的 `<id>/SKILL.md` 四种写法；`evolve-skill` 中供维护者编辑的路径除外，另按仓库根/包根可解析校验）；技能目录内其它 Markdown 中的同类链接暂不校验。

**不适用的情况**：`skills/<id>/SKILL.md` 这种以包根为基准的仓库相对路径，当它出现在 `evolve-skill` 等技能中、用途是告诉维护者"去编辑这个文件"时，是真实的源码路径而不是运行时引用，仅在该技能仍位于 `<包>/skills/<id>/` 下（当前仅 `skills/public/<插件>/skills/<插件>/` 下的 5 个独立单技能插件采用此结构）时才能解析。位于 `skills/workflows/`、`skills/domains/`、`skills/tools/` 的技能必须写成 `skill://<id>` 或以仓库根为基准的实际源码路径（如 `skills/workflows/<id>/SKILL.md`、`skills/domains/<domain>/[<subdomain>/]<id>/SKILL.md`）。`tests/governance/test_skill_references.py` 对此有三项校验：`skills/<id>/…` 指向的技能若已不在任何 `skills/` 子目录下则报错；残留的 `../<目录>/<id>/SKILL.md` 必须从包根出发真实存在；`skills/<目录>/…/SKILL.md`（含 `prompts/`）形式的仓库根相对编辑目标必须从仓库根出发真实存在。

**内部子技能**：原来以 `subskills/<id>/` 随父技能安装的内部子技能（当前共 55 个，`skill.yaml` 标记 `visibility: internal` 并声明 `parent`）均已拉平为同级技能目录，安装后同样平铺在 `<tool>/skills/<id>/` 下，因此 `skill://<id>` 对它们同样可解析；父技能的路由表按 ID 引用它们，不再写相对路径。`tests/governance/test_skill_references.py` 校验主源 `SKILL.md` 中不残留 `../<id>/SKILL.md`、`subskills/<id>/SKILL.md` 形式，且每个 `skill://<id>` 都对应仓库中存在的技能。

---

## 3. 技能类型（`skill.yaml` `type`）

`skill.yaml` 的 `type` 字段从以下四个合法枚举中取值（由 `tools/validate_catalog.py` R5 校验，`--strict` 下阻断），按调用方要拿到的主要交付物划分：

| 类型 | 定位 | 正文应说明 | 现有参考 |
| --- | --- | --- | --- |
| `tool` | 可执行采集器、脚本工具或部署/诊断器，产出文件、图表或结构化数据 | 依赖、安装、权限、用法、降级与备选、人读输出、AI 可读输出、输出一致性 | [开发指南 §1.1–§1.2](skills-development-guide.md) |
| `method` | 面向特定瓶颈或场景的单点调优方法、代码变换策略或验证规程 | 适用前提与反例、根因判据、实施步骤、验证口径与回退边界 | [开发指南 §1.4、§1.7](skills-development-guide.md) |
| `workflow` | 编排多个技能或阶段完成端到端诊断与优化流程 | 门控、状态、输入输出契约、候选路由、回退 | [开发指南 §1.5](skills-development-guide.md) |
| `knowledge` | 被动只读的指令集、微架构或领域参考知识库 | 来源可追溯、结构化输出、查询方式与安全边界 | [开发指南 §1.3](skills-development-guide.md) · [STANDARDS](STANDARDS.md) |

---

## 4. 15 个领域、workflows 与 tools

| 领域 | 范围 |
| --- | --- |
| `profiling-observability` | 昇腾 NPU profiling 采集与 trace 解析、优化前后专项 diff、设备空闲（Free）窗口归因与瓶颈定位、宿主机线程热点/指令混合与集群遥测采集（跨领域通用 eBPF/环境采集归 `tools`，记忆框架客户端 top-down 归 `agent-memory`） |
| `os-system-tuning` | BIOS / OS / 网络 / CPU 亲和性 / 编译参数 / 加速器配置等不改动业务源码的调优 |
| `simd-codegen` | 向量化、循环变换、操作融合、分支消除、预取、访存布局、汇编优化 |
| `compiler-toolchain` | 编译选项、PGO / BOLT、Rust 编译器、覆盖率、源码变换 |
| `ai-runtime` | vLLM、TensorFlow、ONNX Runtime、PyTorch、llama.cpp、Ray、KV cache |
| `database-storage` | MySQL / MariaDB / PostgreSQL 系 / Nebula / OceanBase、RocksDB、ClickHouse、Doris；Ceph / Lustre / 3FS 等分布式与块存储、KV 服务（Redis、Kvrocks）及存储栈补丁 |
| `bigdata-stream` | Spark / Flink、SQL 执行算子、搜推 DAG |
| `vectordb-ann` | Faiss、DiskANN、Milvus、VSAG、pgvector、OpenViking |
| `agent-memory` | Agent 记忆系统、图数据库读路径、mem0、LOCOMO 基准 |
| `agentic-infra` | AgentENV、CubeSandbox、microVM 沙箱与 Agent 会话轨迹回放压测 |
| `benchmark-methodology` | 基准协议、统计设计、性能工程方法 |
| `compression-codec` | ZipNN、OpenZL、ISA-L、LZ4、FP8 及 UADK 压缩/密码卸载评估 |
| `concurrency-runtime` | libco、folly、跨线程交接、异步化 |
| `microservice` | Kitex、Nginx、Go / Sonic、DPDK 等服务进程与数据面性能 |
| `knowledge-meta` | 鲲鹏知识库、ARM 指令集与鲲鹏微架构参考数据（`arm-instructions-query`、`kunpeng-microarch`、`kunpeng-pmu-event-remap`）、OpenWiki、MemoryHub、社区洞察 |

同一领域内不区分"调优型 / 改源码型"，由 `skill.yaml` 的 `layer` 字段（`tune` / `optimize` / `both`）表达。

原第 16 个领域 `arm-isa-microarch` 已拆分：指令集与微架构参考数据进入 `knowledge-meta`；llvm-mca、SPE、寄存器压力等汇编级分析工具进入 `tools/`；余下的优化方法按手段归入 `simd-codegen` 与 `benchmark-methodology`。

`workflows/` 与 `tools/` 是顶层位置而不是领域，`skill.yaml` 的 `domain` 字段取同名值：

| 位置 | 收什么 | 判据 |
| --- | --- | --- |
| `workflows/` | 优化流水线的入口与其内部阶段（`kpbot-code-optimizer`、`apply-optimization`、`gather-context` 等） | 只在流水线语境下被调用 |
| `tools/` | 跨领域通用工具：采集器（`kptools-py-spy`）、分析方法（`topdown-analysis-advisor`）、实验纪律（`opt-*`）、仓库工具（`repo-analysis-*`） | 不绑定任何领域对象，任何场景都可单独调用 |

与领域强绑定的工具（`kptools-ascend-profiling-*` 绑定昇腾、`mysql-deploy` 绑定 MySQL、prompt 采集分析绑定 vLLM proxy）**留在对应领域**，不进 `tools/`。

---

## 5. 工作流

三个核心通用工作流（`kpbot-app-tuner`、`kpbot-code-optimizer`、`kpbot-rsi-optimizer`）本身仍是技能，遵循 §2 的全部规则，此外：

- 不内嵌子技能目录；候选技能通过 catalog 的引用列表或能力索引（`catalog/capabilities.json`）表达。
- 自身的 `scripts/`、状态契约、`cases/` 保留在工作流目录内。
- `prompts/` 中的阶段提示词归主源，不再只存在于某一平台的覆盖层中。

它们的 `skill.yaml` 以 `domain: workflows` 声明位置，并以 `package` 声明所属发布包；目录位于 `skills/workflows/kpbot-app-tuner/`、`skills/workflows/kpbot-code-optimizer/` 与 `skills/workflows/kpbot-rsi-optimizer/`。其他技能对它们的引用仍是安装期的相对写法（`../kpbot-app-tuner/…`，安装后平铺为同级目录），不受源位置影响。

---

## 6. 稳态布局总览与长期维护约束

顶层目录迁入、旧包壳退役、内部子技能拉平及子领域/工具插件化拆分已全部收口，仓库处于单一稳态布局（不再存在旧布局 `skills/<插件>/skills/<分组>/<技能>` 目录）：

- **派生清单消费契约**：所有安装器（`install.sh`、`install.ps1`、`adapters/codex/`、`adapters/dsh/`、`bin/kpbot`）均通过统一的 catalog 规则解析技能源路径与插件依赖闭包（其中 `install.sh`、`adapters/codex/` 与 `bin/kpbot` 复用 `tools/catalog_select.py`，`install.ps1` 与 `adapters/dsh/` 按同一组三条规则各自实现）。干净源码检出下若 `catalog/*.json` 尚未落盘，由 `tools/build_catalog.py` 自动内存推导或按需生成；若已安装的发布包缺少 `catalog/*.json`、文件半缺失/损坏或条目失效，则直接报错退出，不回退到目录遍历。`catalog_select.py` 以父目录是否含 `DOMAIN.md` 识别分组并补齐包级共享资源。
- **旧包壳退役**：原 `Plugins/app-tuner/` 与 `Plugins/code-optimizer/` 已整体退役，两者的 `.claude-plugin/plugin.json` 位于 `skills/packages/{app-tuner,code-optimizer}/`，DSH 原生执行协议覆盖层位于 `adapters/dsh/overlays/kpbot-code-optimizer/SKILL.md`，包级文档、示例与测试分别位于 `docs/{app-tuner,code-optimizer}/`、`examples/app-tuner/` 与 `tests/`。两个核心包自身的公开技能 description 均已收敛至 4k tokens 预算以内（`code-optimizer` 约 3.7k tokens，`app-tuner` 约 1.2k tokens）。

### 6.1 15 个领域、`workflows`、`tools` 与 `public` 稳态清单

| 位置 | 组织形态 | 整域 / 整套 Bundle | 子领域 / 发布包构成 |
| --- | --- | --- | --- |
| `domains/ai-runtime/` | 8 个子领域插件 | `kpbot-ai-runtime` | `kpbot-ai-vllm-serving`、`kpbot-ai-vllm-tpsplit`、`kpbot-ai-ascend-pd`、`kpbot-ai-kv-cache`、`kpbot-ai-ascend-training`、`kpbot-ai-pytorch-ort`、`kpbot-ai-tensorflow`、`kpbot-ai-ray-data`（父技能在外部包的 2 个内部子技能按 §1.2 规则 2 随父包 `app-tuner` / `kpbot-prof-ascend-core` 发布） |
| `domains/database-storage/` | 11 个子领域插件 | `kpbot-database-storage` | `kpbot-db-mysql`、`kpbot-db-mariadb`、`kpbot-db-oceanbase`、`kpbot-db-postgresql`、`kpbot-db-pggraph`、`kpbot-db-nebula`、`kpbot-db-rocksdb`、`kpbot-db-redis`、`kpbot-storage-ceph`、`kpbot-storage-parallel-fs`、`kpbot-db-olap`（2 个 `kpbot-app-tuner` 内部子技能随 `app-tuner` 发布） |
| `domains/bigdata-stream/` | 7 个子领域插件 | `kpbot-bigdata-stream` | `kpbot-bigdata-flink-velox-env`、`kpbot-bigdata-flink-velox-install`、`kpbot-bigdata-flink-nexmark`、`kpbot-bigdata-flink-native`、`kpbot-bigdata-columnar-sql`、`kpbot-bigdata-kafka`、`kpbot-bigdata-sra` |
| `domains/profiling-observability/` | 5 个子领域插件 | `kpbot-profiling-observability` | `kpbot-prof-ascend-core`、`kpbot-prof-ascend-compare`、`kpbot-prof-ascend-free`、`kpbot-prof-ascend-bottleneck`、`kpbot-prof-host-observability`（3 个 `kpbot-app-tuner` 内部子技能随 `app-tuner` 发布） |
| `domains/vectordb-ann/` | 5 个子领域插件 | `kpbot-vectordb-ann` | `kpbot-vectordb-common`、`kpbot-vectordb-faiss`、`kpbot-vectordb-diskann`、`kpbot-vectordb-milvus`、`kpbot-vectordb-engines` |
| `domains/microservice/` | 4 个子领域插件 | `kpbot-microservice` | `kpbot-ms-kitex`、`kpbot-ms-nginx`、`kpbot-ms-golang`、`kpbot-ms-dpdk` |
| `domains/simd-codegen/` | 4 个子领域插件 | `kpbot-simd-codegen` | `kpbot-simd-loop-vec`（作为 `code-optimizer` 默认依赖随装）、`kpbot-simd-gemm-codegen`、`kpbot-simd-data-formats`、`kpbot-simd-media-containers` |
| `domains/agentic-infra/` | 3 个子领域插件 | `kpbot-agentic-infra` | `kpbot-agentic-agentenv`、`kpbot-agentic-agbench`、`kpbot-agentic-cubesandbox` |
| `domains/benchmark-methodology/` | 3 个子领域插件 | `kpbot-benchmark-methodology` | `kpbot-bench-replay-harness`、`kpbot-bench-variance-attribution`、`kpbot-bench-kernel-precision` |
| `domains/agent-memory/` | 2 个子领域插件 | `kpbot-agent-memory` | `kpbot-memory-graph`、`kpbot-memory-mem0` |
| `domains/compression-codec/` | 2 个子领域插件 | `kpbot-compression-codec` | `kpbot-codec-model-entropy`、`kpbot-codec-general`（内部子技能 `uadk-accelerator-optimization` 随 `app-tuner` 发布） |
| `domains/concurrency-runtime/` | 2 个子领域插件 | `kpbot-concurrency-runtime` | `kpbot-concurrency-libco`、`kpbot-concurrency-folly` |
| `domains/os-system-tuning/` | 平铺核心底座域 | — | 全部归属 `app-tuner`（含 `kpbot-app-tuner` 的内部子技能与公开系统调优技能） |
| `domains/compiler-toolchain/` | 平铺核心底座域 | — | 归属 `code-optimizer` 与 `app-tuner`（编译选项、PGO、覆盖率、Rust 编译器调优） |
| `domains/knowledge-meta/` | 平铺核心底座域 | — | 领域目录下 5 个通用知识底座归属 `code-optimizer`、`app-tuner`、`common`；独立单技能插件见 `skills/public/` |
| `tools/` | 平铺 + `tools.yaml` 10 个共享插件 | `kpbot-tools` | `kpbot-tools-ab-bench`、`kpbot-tools-opt-discipline`、`kpbot-tools-sysperf`、`kpbot-tools-repo-view`、`kpbot-tools-ebpf`、`kpbot-tools-microarch`、`kpbot-tools-opt-patterns`、`kpbot-tools-runtime-profilers`、`kpbot-tools-profiling`、`kpbot-tools-async`（另 10 个编排强耦合或 `common` 技能在 `tools.yaml` `exempt` 中显式登记） |
| `workflows/` | 平铺工作流入口与阶段 | — | 归属 `code-optimizer`（`kpbot-code-optimizer` 及阶段/流水线技能）、`app-tuner`（`kpbot-app-tuner`、`other-optimization`、`performance-library-selection`）、`rsi-optimizer`（`kpbot-rsi-optimizer` 自治进化全栈工作流）、`kpbot-evo-optimizer`（`kpbot-evo-optimizer`、`evo-candidate-worker`、`evo-rsi-teacher`）与 `kpbot-adaptive-optimizer`（`kpbot-adaptive-optimizer` 资产感知动态编排器） |
| `public/*` | 独立单技能插件 | — | `openwiki-sync`、`kunpeng-knowledge`、`memoryhub`、`kpbot-pr-maintainer`、`kpbot-skill-quality-review` |

### 6.2 长期维护硬约束

1. 新增技能一律放入对应 `skills/domains/<领域>/<子领域>/`（未拆分核心底座域放入 `skills/domains/<领域>/`）、`skills/tools/`、`skills/workflows/` 或 `skills/public/`，并完整编写 `skill.yaml`（显式声明 `package`、`platforms`、`domain`、`subdomain`、`requires`/`suggests` 等字段），随后运行 §1.2 生成与 `--strict` 校验命令。
2. 不再新增整文件覆盖层（既有的 `adapters/dsh/overlays/kpbot-code-optimizer/SKILL.md` 原生协议覆盖层除外）；平台差异统一写入 `skills/platform/<平台>.yaml` 并在安装/构建期渲染。
3. 不再新增内部嵌套技能；所有内部子技能均为同级目录，以 `visibility: internal` + `parent` 关联父技能。
4. 新增或修改技能正文时，引用另一个技能的 `SKILL.md` 一律使用 `skill://<id>`（§2.3，指向另一技能目录内脚本或参考资料的路径保持相对写法）；`tests/governance/test_skill_references.py` 对此进行阻断校验。
5. 单个非 bundle 发布包的公开技能 description 总量保持在约 4k tokens（6,000 字符）预算以内；若领域或子领域随演进超出预算，应按 §1.2 继续拆分为更细粒度的子领域插件。

---

## 7. 相关文档

| 文档 | 内容 |
| --- | --- |
| [skill-manifest-schema.md](skill-manifest-schema.md) | `skill.yaml` 与 `catalog/*.json` 的字段定义与校验规则 |
| [platform-adapters.md](../platforms/platform-adapters.md) | 六个平台的安装位置、注入字段、工具映射、能力缺口与保留的 DSH 原生协议覆盖层 |
| [STANDARDS.md](STANDARDS.md) | Skills 分类体系、命名、信息来源 |
| [skills-development-guide.md](skills-development-guide.md) | 按类型的内容清单与开发流程 |
| [case-spec.md](case-spec.md) | 用例框架规范 |
| [agent-case-security-notes.md](agent-case-security-notes.md) | 容器化 Agent A/B 用例的凭证保护与隔离安全规范 |
| [INSTALL.md](../../INSTALL.md) | 客户安装手册与 `KPBot Install-Agent` 按需安装协议 |
