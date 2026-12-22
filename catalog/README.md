# KPBot 派生目录清单（`catalog/`）

本目录存放由源码树（`skills/**/skill.yaml`、`skills/domains/*/domain.yaml`、`skills/tools/tools.yaml` 与 `.claude-plugin/plugin.json`）确定性派生的运行清单，**不提交入 Git 主干**，以消除并行新增 Skill PR 在全局 JSON 文件上的合并冲突：

| 生成文件 | 生成命令 | 说明 |
| --- | --- | --- |
| `catalog/skills.json` | `python3 tools/build_catalog.py` | 全仓技能注册表（平台、包归属、领域、可见性与依赖） |
| `catalog/packages.json` | `python3 tools/build_catalog.py` | 发布包 / bundle 列表、平台可用性与传递依赖图 |
| `catalog/capabilities.json` | `python3 tools/build_capability_index.py` | 技能能力与触发词索引（供 `rsi-optimizer` / `adaptive-optimizer` 查询） |

## 使用方式

- **源码仓开发与测试**：无需手工先跑生成器；`tools/catalog_select.py`、`tools/validate_catalog.py`、`install.sh`、`install.ps1`、`adapters/codex/install.py` 与 `adapters/dsh/catalog.mjs` 在检测到 `catalog/*.json` 未物化时会自动从 `skills/` 内存推导（Windows/跨平台自动按 `KPBOT_PYTHON` → `python3` → `python` 回退，设置 `KPBOT_NO_AUTOBUILD_CATALOG=1` 可显式禁用）。若源码目录中已手工物化 `catalog/*.json`，随后增删改技能而未重新生成时，安装器与选择器会执行新鲜度校验并 fail-closed 报错，防止新增技能被静默漏装。
- **显式落盘生成**：执行 `npm run build:catalog`（自动查找 Python 3 依次运行 `tools/build_catalog.py` 与 `tools/build_capability_index.py`）。
- **npm 打包与发布**：`package.json` 的 `prepack`、`pack:inspect` 与 `prepublishOnly` 均会自动执行 `npm run build:catalog`，确保无论是 `npm pack`、`npm run pack:inspect` 还是 `npm publish`，生成的 `@kunpengbot/kpbot` 压缩包都自带最新三份 JSON，终端用户离线安装零 Python 构建开销。
