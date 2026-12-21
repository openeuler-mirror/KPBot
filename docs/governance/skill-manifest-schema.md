# 技能清单 schema

> 定义 `skill.yaml`、`catalog/skills.json`、`catalog/packages.json` 的字段、取值与校验规则。
>
> 📖 配套：[仓库结构与技能规范](repo-structure.md) · [平台适配表](../platforms/platform-adapters.md)

---

## 1. `skill.yaml`

每个技能目录一份。承载 SKILL.md frontmatter 之外的全部治理信息。

### 1.1 完整示例

```yaml
id: kptools-ascend-profiling-free-windows   # = 目录名 = frontmatter name
type: tool                                   # tool | workflow | knowledge | method
domain: profiling-observability              # repo-structure.md §4 的 15 个领域之一，或 workflows / tools
subdomain: ascend-free-window                # 仅已拆分的领域（有 domain.yaml）填写，见 repo-structure.md §1.2
layer: tune                                  # tune | optimize | both
visibility: public                           # public | internal
parent: null                                 # internal 时指回父技能
requires: []                                 # 硬依赖：依赖的其他技能 ID（跨包时安装器一并安装其所在插件）
suggests: []                                 # 软依赖：按名提到、但不随本技能安装的其他技能 ID
platforms: [claude, opencode, codex, trae, workbuddy]
package: kpbot-prof-ascend-free              # 所属发布包（packages.json 的键）
# version: 1.0.0                             # 可选试点字段
# entrypoint: scripts/free_windows.py        # 可选试点字段（相对技能目录）
resources:                                   # 随包分发的资源
  - SKILL.md
  - references
  - scripts
  - evals
  - assets
```

### 1.2 字段说明

| 字段 | 必填 | 取值 | 说明 |
| --- | --- | --- | --- |
| `id` | 是 | kebab-case，`^[a-z0-9]+(-[a-z0-9]+)*$` | 必须等于目录名与 frontmatter `name` |
| `type` | 是 | `tool` / `workflow` / `knowledge` / `method` | 文档约定，不做 CI 强校验 |
| `domain` | 是 | 15 个领域 ID 之一，或 `workflows` / `tools` | 与目录所在的 `domains/<domain>/`、`workflows/` 或 `tools/` 一致；迁移期可先于搬迁填写。`workflows` 是优化流水线及其内部阶段，`tools` 是跨领域通用工具，两者不是领域 |
| `layer` | 是 | `tune` / `optimize` / `both` | 不改源码的调优 / 改源码的优化 / 两者皆有 |
| `visibility` | 是 | `public` / `internal` | `internal` 表示供工作流或其他技能调用、不直接面向用户；构建期注入各平台的隐藏字段（见 [平台适配表](../platforms/platform-adapters.md)） |
| `parent` | `visibility: internal` 时必填 | 技能 ID | 指回父技能或所属工作流 |
| `requires` | 否 | 技能 ID 列表 | 硬依赖。被工作流用于生成候选列表；跨包时由 `tools/build_catalog.py` 汇总为插件级 `dependencies`，`--plugins` 安装与 Claude Code marketplace 据此一并安装依赖插件 |
| `suggests` | 否 | 技能 ID 列表 | 软依赖：正文按名提到、但不随本技能安装的技能（移交、路由、出处）。不产生插件依赖；技能在运行时文档中提到不属于当前包（或核心包默认依赖闭包）的其他插件技能时，必须在 `requires` 或 `suggests` 中声明（R12） |
| `subdomain` | 已拆分领域必填 | `domain.yaml` 中登记的子领域 ID | 与技能所在的 `domains/<domain>/<subdomain>/` 一致，决定技能随哪个子领域插件发布（R10、R11） |
| `platforms` | 是 | 平台 ID 列表 | 该技能支持的平台；是 `packages.json` 中平台过滤的输入 |
| `package` | 是 | `packages.json` 的键 | 所属发布包 |
| `version` | 否 | 语义化版本 | 沿用现有试点字段 |
| `description` | 否 | 字符串 | 沿用现有试点字段；与 frontmatter `description` 一致 |
| `entrypoint` | 否 | 相对路径 | 沿用现有试点字段 |
| `resources` | 否 | 相对路径列表 | 沿用现有试点字段 |
| `supervisor` / `capabilities` / `steps` / `outputs` | 否 | 见现有试点 | 最早的试点清单（`rocksdb-*`、`benchmark-update/*`）与 3 个 `workflow.yaml` 已在使用的契约字段，原样保留，本 schema 不改其语义 |

### 1.3 与现有试点的关系

每个技能目录有一份 `skill.yaml`（602 个），另有 3 个 `workflow.yaml`。最早的试点清单（`rocksdb-*`、`benchmark-update/*` 等）先定义了 `id` / `name` / `version` / `entrypoint` / `resources` / `supervisor` / `capabilities` / `steps`；本 schema 在此基础上**新增** `type` / `domain` / `layer` / `visibility` / `parent` / `requires` / `platforms` / `package` 八个治理字段，不替换、不重命名任何已有字段。全部 602 份清单均已补齐 `type`、`domain`、`layer`、`visibility`、`platforms` 与 `package` 字段，`tools/validate_catalog.py --strict` 零错误零告警通过。

`workflow.yaml` 继续用于声明 `steps`；工作流类型的技能同时持有 `skill.yaml`（治理字段）与 `workflow.yaml`（步骤编排）。

---

## 2. `catalog/skills.json`

全部技能的注册表。迁移期由脚本从目录树生成，之后人工补齐治理字段；**不手写整文件**。

```json
{
  "schema_version": 1,
  "generated_from": "skills/",
  "skills": [
    {
      "id": "kptools-ascend-profiling-free-windows",
      "source": "skills/domains/profiling-observability/ascend-free-window/kptools-ascend-profiling-free-windows/",
      "package": "kpbot-prof-ascend-free",
      "platforms": ["claude", "opencode", "codex", "trae", "workbuddy"],
      "type": "tool",
      "domain": "profiling-observability",
      "subdomain": "ascend-free-window",
      "layer": "tune",
      "visibility": "public",
      "requires": [],
      "frontmatter_name": "kptools-ascend-profiling-free-windows"
    }
  ]
}
```

`source` 是相对仓库根的目录路径。每个条目的字段必须与该目录下 `skill.yaml` 的同名字段一致；不一致时以 `skill.yaml` 为准并重新生成。

---

## 3. `catalog/packages.json`

发布包定义（由 `tools/build_catalog.py` 从各包的 `.claude-plugin/plugin.json`、`skills/domains/<domain>/domain.yaml` 与 `skills/tools/tools.yaml` 自动生成，当前共 87 个包：8 个核心/独立单技能包、10 个共享工具插件 + `kpbot-tools` bundle、56 个子领域插件 + 12 个整域 bundle；其中 `.claude-plugin/marketplace.json` 由 `tools/build_claude_plugins.py` 过滤生成全部 85 个支持 `claude` 平台的包，不含 Codex 专属 `common` 与 OpenCode 专属 `kunpeng-knowledge`）。

```json
{
  "schema_version": 1,
  "packages": {
    "app-tuner": {
      "source": "skills/packages/app-tuner/",
      "platforms": ["claude", "opencode", "codex", "trae", "workbuddy"],
      "skills": {"include": ["package:app-tuner"], "exclude": {}},
      "dependencies": ["kpbot-tools-profiling"]
    },
    "code-optimizer": {
      "source": "skills/packages/code-optimizer/",
      "platforms": ["claude", "opencode", "codex", "dsh", "trae", "workbuddy"],
      "skills": {
        "include": ["package:code-optimizer"],
        "exclude": {
          "codex": ["drive-claude-optimize-pipeline", "batch-drive-optimize-pipeline", "kpbot-code-optimizer-workflow"],
          "dsh":   ["drive-claude-optimize-pipeline", "batch-drive-optimize-pipeline", "kpbot-code-optimizer-workflow"],
          "opencode": ["drive-claude-optimize-pipeline", "batch-drive-optimize-pipeline"],
          "trae": ["drive-claude-optimize-pipeline", "batch-drive-optimize-pipeline"]
        }
      },
      "dependencies": ["kpbot-simd-loop-vec", "kpbot-tools-async", "kpbot-tools-microarch", "kpbot-tools-profiling"]
    },
    "common": {"source": "skills/packages/common/", "platforms": ["codex"], "skills": {"include": ["package:common"], "exclude": {}}},
    "kunpeng-knowledge": {"source": "skills/public/kunpeng-knowledge/", "platforms": ["opencode"], "skills": {"include": ["package:kunpeng-knowledge"], "exclude": {}}},
    "openwiki-sync": {"source": "skills/public/openwiki-sync/", "platforms": ["claude", "opencode", "codex"], "skills": {"include": ["package:openwiki-sync"], "exclude": {}}},
    "memoryhub": {"source": "skills/public/memoryhub/", "platforms": ["claude", "opencode"], "skills": {"include": ["package:memoryhub"], "exclude": {}}},
    "kpbot-skill-quality-review": {"source": "skills/public/kpbot-skill-quality-review/", "platforms": ["claude", "opencode"], "skills": {"include": ["package:kpbot-skill-quality-review"], "exclude": {}}},
    "kpbot-pr-maintainer": {"source": "skills/public/kpbot-pr-maintainer/", "platforms": ["claude", "opencode", "codex", "dsh"], "skills": {"include": ["package:kpbot-pr-maintainer"], "exclude": {}}}
  }
}
```

`skills.include` 支持两种选择器：`package:<name>`（`skill.yaml` 的 `package` 等于该值的全部技能）和直接列出技能 ID。`exclude` 按平台列出排除项，取代各 `plugin.json` 中的 `codex.exclude` / `dsh.exclude` / `opencode.exclude`。

两个生成字段支撑按插件安装（[仓库结构 §1.2](repo-structure.md)）：

- `dependencies`：该包依赖的其他包，由跨包的 `requires` 推导，并合并该包 `plugin.json` 里声明的 `dependencies`（仅用于技能迁入共享小插件后，原大包保持原有成员），只在非空时出现；
- `kind: "bundle"`：整域 bundle（来自 `domain.yaml` 的 `bundle`），不含技能，`dependencies` 是该领域的全部子领域插件，`platforms` 是它们的并集。

```json
"kpbot-db-redis": {
  "source": "skills/domains/database-storage/redis/",
  "platforms": ["claude", "opencode", "codex", "dsh", "trae", "workbuddy"],
  "skills": {"include": ["package:kpbot-db-redis"], "exclude": {}},
  "dependencies": ["kpbot-tools-async", "kpbot-tools-profiling"]
},
"kpbot-database-storage": {
  "kind": "bundle",
  "source": "skills/domains/database-storage/",
  "description": "…",
  "platforms": ["claude", "opencode", "codex", "dsh", "trae", "workbuddy"],
  "skills": {"include": [], "exclude": {}},
  "dependencies": ["kpbot-db-mariadb", "kpbot-db-mysql", "…"]
}
```

---

## 4. 校验规则

校验脚本 `tools/validate_catalog.py --strict` 在 CI 与本地开发门禁中以**阻断模式**执行（R1–R14 违规均阻断，R15 为描述预算告警并可配合 `tools/plugin_governance.py --budget --strict-budget` 阻断）。

| # | 规则 | 级别 |
| --- | --- | --- |
| 1 | 技能 ID 唯一 | 阻断 |
| 2 | ID = 目录名 = frontmatter `name`，且符合 `^[a-z0-9]+(-[a-z0-9]+)*$` | 阻断 |
| 3 | frontmatter 至少含 `name` 与 `description` | 阻断 |
| 4 | 技能目录内（不含自身）没有第二个 `SKILL.md` | 阻断 |
| 5 | `skill.yaml` 的必填字段齐全，`domain` / `package` / `platforms` / `layer` / `visibility` 取值合法 | 阻断 |
| 6 | `catalog/skills.json` 的条目与 `skill.yaml` 一致；`source` 指向的目录存在 | 阻断 |
| 7 | `skills/<插件>/opencode/` 下不再有整文件 `SKILL.md`（覆盖层已全部收敛）；保留的 DSH 原生执行协议覆盖层已迁至 `adapters/dsh/overlays/kpbot-code-optimizer/SKILL.md`，不在此规则内 | 阻断 |
| 8 | `requires`、`suggests` 与 `parent` 引用的技能 ID 存在；同一 ID 不同时出现在 `requires` 与 `suggests` | 阻断 |
| 9 | 生成器重跑后 `catalog/*.json` 无差异（幂等） | 阻断 |
| 10 | 已拆分领域：`domain.yaml`、子领域目录、`skill.yaml` 的 `subdomain` 三者一致；领域根目录只有 `domain.yaml`、`DOMAIN.md` 与已登记的子领域目录；子领域目录带 `DOMAIN.md` 与同名 `.claude-plugin/plugin.json`，不放共享资源目录 | 阻断 |
| 11 | 子领域技能的 `package` 等于子领域插件；有 `parent` 的内部技能随父技能的包发布 | 阻断 |
| 12 | 全仓技能在运行时文档（`SKILL.md`、`references/`、`agents/`）中按名提到的其他插件技能，必须出现在 `requires` 或 `suggests` 中（核心与独立发布包在 `plugin.json` `dependencies` 声明的随装插件闭包内成员除外） | 阻断 |
| 13 | 插件 `dependencies` 指向已定义的包且无环 | 阻断 |
| 14 | `skills/tools/tools.yaml`：保持平铺布局（只含 `tools.yaml`、`README.md` 与含 `SKILL.md` 的技能目录）；登记的每个工具插件在 `skills/packages/<插件>/.claude-plugin/plugin.json` 有同名清单；`skills/tools/` 下所有技能归入已登记工具插件或在 `exempt` 中显式豁免（有 `parent` 的内部技能随父技能的包发布） | 阻断 |
| 15 | 全部非 bundle 发布包（含子领域插件、`tools.yaml` 工具插件、`code-optimizer` / `app-tuner` / `common` 核心包及 `public/*` 独立插件）的公开技能 description 总量建议不超过约 4k tokens（6,000 字符），且子领域技能数不少于 2 个；子领域与共享工具插件超出且未在集中注册表 `domain.yaml` / `tools.yaml` 登记 `size_exception` 时，或核心包 / `public/*` 独立插件超出 6,000 字符（核心包不设 `plugin.json` 自豁免，超限须拆分子领域插件）时输出提示告警（`--strict` 下仍为告警不阻断） | 告警 |

R10–R11 与 R14 作用于已拆分的领域与 `skills/tools/`，R12–R13 作用于全仓技能与发布包，从引入起即为阻断；R15 为全仓非 bundle 发布包的规模提示告警。生成的成员表与插件索引由 `tools/build_domain_docs.py --check` 保证与 catalog 一致；CODEOWNERS、全仓预算报表与按变更路径识别受影响插件/用例由 `tools/plugin_governance.py` 提供。

---

## 5. `catalog/capabilities.json`（规划中，当前未生成）

预留能力索引设计（当前 `tools/build_catalog.py` 仅生成 `catalog/skills.json` 与 `catalog/packages.json`，尚未生成本文件）。规划用途为从各 `skill.yaml` 的可选 `capabilities` 字段自动汇总能力 ID（如 `rocksdb.baseline.deploy`）到提供该能力的技能与契约版本映射。
