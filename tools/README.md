# KPBot 构建、渲染与治理工具链（`tools/`）

本目录提供零第三方依赖（仅 Python 3.8+ 标准库）的清单生成、多平台安装选择与渲染、文档同步及 CI 治理校验工具。

## 1. 模块清单与发布边界

### A. 运行期随 npm 发布的工具（列入 [`package.json`](../package.json) `files`）

| 模块 | 内部依赖 | 职责与主要调用方 |
| --- | --- | --- |
| [`platform_yaml.py`](platform_yaml.py) | 无 | 轻量 YAML 子集解析器，供读取 `skills/platform/*.yaml`、`domain.yaml`、`tools.yaml` 与 `skill.yaml` 片段 |
| [`catalog_select.py`](catalog_select.py) | `build_catalog`（源码模式按需） | 唯一技能选择引擎：优先读取已物化的 `catalog/{skills,packages}.json`，在干净源码检出中自动调用 `build_catalog.build()` 内存推导，按平台规则与 `--plugins` 展开传递依赖闭包；供 [`install.sh`](../install.sh)、[`adapters/codex/install.py`](../adapters/codex/install.py)、[`render_skills.py`](render_skills.py) 与 [`build_claude_plugins.py`](build_claude_plugins.py) 调用 |
| [`render_skills.py`](render_skills.py) | `catalog_select`, `platform_yaml` | 平台中立主源 → 平台产物四类白名单渲染器；`--installed-root` 供 [`install.sh`](../install.sh) / [`install.ps1`](../install.ps1) 在 OpenCode 安装期就地渲染，`--all` / `--check` / `--audit` 供构建与审计 |
| [`build_claude_plugins.py`](build_claude_plugins.py) | `catalog_select` | 同步 [`.claude-plugin/marketplace.json`](../.claude-plugin/marketplace.json)（`--check`），以及通过 `--bundle` 生成供 `claude --plugin-dir` 本地加载的自包含插件目录 |

### B. 仓内构建与 CI 治理工具（仅开发与门禁阶段使用，不打入 npm 包）

| 模块 | 内部依赖 | 职责与核心模式 |
| --- | --- | --- |
| [`build_catalog.py`](build_catalog.py) | `platform_yaml`（按需） | 扫描 `skills/`、`domain.yaml` 与 `tools.yaml` 确定性推导并可选写出派生清单 `catalog/skills.json` 与 `catalog/packages.json`（不入 Git；`--check` 在未物化时验证可推导、已物化时验证逐字节一致，`--check --require-files` 用于发布门禁）；同时导出共享的 `PLATFORM_IDS` 与 `frontmatter_description()` |
| [`build_capability_index.py`](build_capability_index.py) | `catalog_select` | 基于派生清单与 `skill.yaml` / `SKILL.md` 生成三态环境感知能力索引 `catalog/capabilities.json`（不入 Git；`--check` / `--check --require-files`） |
| [`build_domain_docs.py`](build_domain_docs.py) | `build_catalog` | 根据 catalog 与注册表生成/回填各 `DOMAIN.md`、`skills/tools/README.md` 成员表、工作流 `references/domain-plugins.md` 索引，以及 [`INSTALL.md`](../INSTALL.md) 第 6 节插件结构速查表（`--check`） |
| [`validate_catalog.py`](validate_catalog.py) | `build_catalog` | 核心清单与结构校验器，执行 [`docs/governance/skill-manifest-schema.md`](../docs/governance/skill-manifest-schema.md) 定义的 R1–R15 与 P1–P2 规则（`--strict`） |
| [`validate_platform_adapters.py`](validate_platform_adapters.py) | `build_catalog`, `platform_yaml` | 校验 `skills/platform/*.yaml` 的字段结构、枚举值与中性工具映射表完整性 |
| [`plugin_governance.py`](plugin_governance.py) | `build_catalog`, `validate_catalog` | 插件治理辅助工具：description 预算报表与强门禁（`--budget --strict-budget`）、`CODEOWNERS` 生成/检查（`--codeowners`）、按变更路径分析受影响插件与用例（`--affected`） |
| [`skill_integrity_checks.py`](skill_integrity_checks.py) | 无 | 共享 Tier-A 技能完整性校验模块（frontmatter、引用路径、触发约束与敏感信息扫描），供各技能 `cases/skill-integrity/checks.py` 薄入口与 `tests/governance/test_repo_hygiene.py` 复用 |

## 2. 模块依赖关系

```text
platform_yaml.py ──┬──▶ build_catalog.py ──┬──▶ build_domain_docs.py
                   │                       ├──▶ validate_catalog.py ──▶ plugin_governance.py
                   │                       └──▶ validate_platform_adapters.py
                   └──▶ render_skills.py ◀── catalog_select.py ──▶ build_claude_plugins.py
```

## 3. 标准构建与门禁顺序

在仓库根目录修改技能、`skill.yaml`、`domain.yaml`、`tools.yaml` 或平台适配声明后，按以下顺序生成产物并运行校验：

```bash
# 1. 同步需入库的派生文档与 Claude Code marketplace 索引（catalog/*.json 不入 Git，工具自动内存推导）
python3 tools/build_domain_docs.py
python3 tools/build_claude_plugins.py

# 2. 执行全套幂等与治理门禁检查
python3 tools/build_catalog.py --check
python3 tools/build_capability_index.py --check
python3 tools/build_domain_docs.py --check
python3 tools/build_claude_plugins.py --check
python3 tools/validate_catalog.py --strict
python3 tools/validate_platform_adapters.py
python3 tools/plugin_governance.py --budget --strict-budget
python3 tools/render_skills.py --all --check

# 3. 如需在本地物化 catalog/*.json 或验证 npm 发布包：
npm run build:catalog
python3 tools/build_catalog.py --check --require-files
python3 tools/build_capability_index.py --check --require-files
```

> 配套规范见 [`docs/governance/repo-structure.md`](../docs/governance/repo-structure.md)、[`docs/governance/skill-manifest-schema.md`](../docs/governance/skill-manifest-schema.md) 与 [`tests/README.md`](../tests/README.md)。
