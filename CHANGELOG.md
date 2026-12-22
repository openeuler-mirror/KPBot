# Changelog (npm Package)


本文件是 **npm 包（`@kunpengbot/kpbot`）的版本变更日志**，仅记录 npm 发布相关的变更：包版本号、CLI 命令、安装/卸载流程、分发方式等。

## [Unreleased]

### Added
- 按需子领域与共享工具插件安装：`kpbot install ... --plugins <p1,p2,...>` 与 `kpbot list-plugins [claude|opencode|codex|dsh]`（自动解析并安装传递依赖闭包，声明式替换受管安装集）
- 90 个可安装包注册表（派生构建产物 `catalog/packages.json`：77 个轻量功能插件 + 13 个整域/整套 Bundle，发布前由 `npm run build:catalog` 预构建）与人机双模安装手册 `INSTALL.md`（内置 `KPBot Install-Agent` 6 步交互式按需安装协议）
- 四端受管安装清单（`kpbot-manifest.json` / `kpbot-codex-manifest.json`）新增 `requested_plugins` 与 `installed_plugins` 字段，支持安全的增量追加与切换
- `codex`（`adapters/codex/install.py`）与 `dsh`（`adapters/dsh/install.mjs` 及原生 DSH bundle 导出）安装与卸载集成

### Changed
- Linux / macOS OpenCode 全局安装与卸载路径对齐 `XDG_CONFIG_HOME`（`${XDG_CONFIG_HOME:-~/.config}/opencode`），与 Windows `install.ps1` 一致
- `npm pack` 发布清单排除运行测试产生的 `__pycache__/*.pyc` 与 `skills/**/cases/*/results/` 临时产物


## [1.0.0] - 2026-09-03

### Added
- npm 包发布流程（`package.json` + `bin/kpbot` CLI）
- `kpbot install` / `uninstall` 子命令
- `.gitignore`、`LICENSE`（Mulan PSL v2）、`CHANGELOG.md`

### Changed
- 首个正式版本发布（从 0.1.0 开发版升级）
- README 新增 npm 安装方式（推荐），git clone 降级为开发者途径
- marketplace.json / plugin.json version 对齐至 1.0.0

## [0.1.0] - 2026-07-21

### Added
- 初始开发版本（git clone + install.sh 分发）
- 2 个插件：code-optimizer、app-tuner
