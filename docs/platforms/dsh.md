# DSH 接入

## 适配范围

关联 [issue #11](https://gitcode.com/openeuler/KPBot/issues/11)。DSH 适配器支持项目级/用户级技能安装以及 DSH 原生 Skill Provider bundle。具体声明支持 `dsh` 的功能插件与整域/工具 bundle 清单以派生包清单 `catalog/packages.json`（见 [`catalog/README.md`](../../catalog/README.md)）中 `platforms` 含 `dsh` 的条目实时统计为准（可通过 `kpbot list-plugins dsh` 或 `bash install.sh project dsh --list-plugins` 查询），涵盖 `code-optimizer` 核心流水线、7 个声明支持 DSH 的 `kpbot-tools-*` 共享工具插件（`kpbot-tools` bundle 在 DSH 下自动过滤未声明 `dsh` 的 `kpbot-tools-ebpf`、`kpbot-tools-repo-view`、`kpbot-tools-runtime-profilers`）、`kpbot-simd-*`、`kpbot-vectordb-*`、`kpbot-db-redis`、`kpbot-ms-golang`、`kpbot-ms-dpdk`、`kpbot-ai-tensorflow`（通用 `tf-inference-opt` 方法技能）、社区贡献插件 `kpbot-pr-maintainer` 等。`app-tuner` 核心编排包、其他尚未声明 `dsh` 的子领域插件（如 `kpbot-db-rocksdb`），以及依赖 Claude/OpenCode 专有批量驱动或旧接口的技能（如 Claude 批量驱动、`kpbot-code-optimizer-workflow`、`multimedia-code-optimizer` 和 OpenCode 专属 TF 推理执行系列）通过包平台声明或 `dsh.exclude` 排除。硬件专项能力仍受实际机器、工具链和数据约束，安装成功不等于完成专项性能验收。

验证目标版本：DSH 0.2.2-rc.3；需要 `skill`、`subagent`、`ask_user_question`、`todo_write` 和文件/命令工具。不同预设缺少必要工具时明确停止，不以主代理代做隔离阶段或跳过审批。

## 安装

以下 npm 命令适用于已包含 DSH 适配的发布版本；验证当前开发分支时请使用下方源码安装。

```bash
npm install -g @kunpengbot/kpbot
kpbot install project dsh /path/to/project
# 用户级安装遵循 DSH_HOME；未设置时使用 ~/.dsh
kpbot install global dsh
kpbot uninstall project dsh /path/to/project
```

开发者从源码目录安装：

```bash
npm ci --ignore-scripts
bash install.sh project dsh /path/to/project
# 按需只安装指定插件及其依赖闭包（可用 --list-plugins 查看可用插件；
# 与 install.sh 其他平台一致，--plugins 列表会替换当前 KPBot 安装集，未列出的已托管插件技能会被移除）
bash install.sh project dsh /path/to/project --plugins kpbot-tools-microarch
bash install.sh project dsh --list-plugins
```

项目级技能位于 `.dsh/skills/`，用户级位于 `${DSH_HOME:-$HOME/.dsh}/skills/`。DSH 项目根是最近的 `.git` 祖先：请将项目级技能安装在该根目录，未使用 Git 时安装到启动 DSH 的目录。受管清单 `.dsh/kpbot-manifest.json`（或用户级 `${DSH_HOME:-$HOME/.dsh}/kpbot-manifest.json`）会记录 `requested_plugins`、`installed_plugins` 与 `installed_skills`，增量追加插件或交由 AI 自动安装的操作协议见 [`INSTALL.md`](../../INSTALL.md)。同名非 KPBot 管理技能会阻止安装；安装清单只管理本次安装的技能，不修改用户的 AGENTS.md、预设或权限配置。

启动 DSH 后加载 `kpbot-code-optimizer`，说明项目、目标平台、待优化函数或测试用例、构建/正确性/基准命令和资源限制。Skill 加载只返回指令，由代理按指令执行。普通子代理返回启动名称，完成结果通过通知收集，不能把启动回执当作阶段结果。

更新先在 `.dsh/.kpbot-dsh-stage-*/new/` 构建完整结果，再将原有技能备份到同一临时目录的 `old/`，最后发布技能和清单。发布前重新检查安装状态和目录冲突；复制、备份或发布失败时保留原清单并恢复旧技能。若恢复本身失败，错误信息会给出保留的恢复目录路径，`old/` 中尚未恢复的技能应先人工恢复。卸载过程中出错时保留清单，排除文件系统错误后可重试。

## 原生 bundle

也可以在 DSH 插件管理器中添加 npm 包 `@kunpengbot/kpbot` 或本仓库目录。bundle 通过独立的 `kpbot-dsh` Skill Provider 提供技能，不把源文件复制进用户目录；禁用/卸载 bundle 后该 Provider 注销。不要同时安装 bundle 与同名项目技能，DSH 的项目级技能优先，可能遮蔽 bundle 版本。

Provider 按需读取指令正文，包目录内的资源使用原始技能资源根。新增、移动技能或修改名称/描述后，重新加载 bundle；修改正文在下一次加载技能时生效。首版未实现文件监听。插件使用 DSH 默认图标，避免为 KPBot 新造品牌图形；图形界面外观验收另行说明。

## 解耦边界

采用派生构建产物 `catalog/*.json`（见 [`catalog/README.md`](../../catalog/README.md)）与受控单文件指令覆盖，不引入第二套领域索引。DSH 适配器位于 `adapters/dsh/`。

发现器（`adapters/dsh/catalog.mjs`）读取 `catalog/skills.json` 与 `catalog/packages.json`（npm 打包/发布由 `prepack` / `prepublishOnly` 预构建；干净源码检出中若两者均尚未落盘且存在 `tools/build_catalog.py`，会自动按 `KPBOT_PYTHON` → `python3` → `python` 查找 Python 3 并通过 `tools/build_catalog.py --json-stdout` 内存推导，不在源码树留下过期文件；若源码树中已存在落盘文件则会校验其与 `skills/` 一致性），与 `tools/catalog_select.py` 共用相同的三条选择规则：所属包的 `platforms` 包含 `dsh`、技能不在该包的 `skills.exclude.dsh`（源自 `.claude-plugin/plugin.json` 的 `dsh.exclude`）中、且技能自身的 `platforms` 包含 `dsh`；传入 `--plugins` 时自动按 `dependencies` 解析传递依赖闭包。若发布包缺失 catalog、文件半缺失/损坏或与源码目录失步，发现器会直接报错并提示运行 `tools/build_catalog.py`。

```json
{
  "name": "example-domain",
  "platforms": ["claude", "opencode", "dsh"],
  "dsh": { "exclude": ["platform-specific-driver"] }
}
```

指令覆盖层仅支持同名技能的单个 `SKILL.md` 文件（额外资源文件或符号链接会明确报错，确保原生 Provider 与复制安装行为一致；脚本、提示词和 `references/` 均直接复用主源技能目录）。发现器优先查找 `adapters/dsh/overlays/<skill-dir>/SKILL.md`（当前全仓仅保留 `adapters/dsh/overlays/kpbot-code-optimizer/SKILL.md` 一份覆盖层，用于在规则 R7 豁免下承载 DSH 原生编排协议），同时兼容包级 `<plugin-root>/dsh/<skill-dir>/SKILL.md` 回退路径以支持独立包夹具测试。技能通过 frontmatter 的稳定 kebab-case `name` 标识，目录名与包内资源相对关系原样保留；重复名称、重复目录名、无效元数据和越界路径一律报错，不静默选择某份实现。

DSH 工具协议集中在 `adapters/dsh/runtime.md`，原生加载和复制安装共同注入该说明；主协调入口用 `adapters/dsh/overlays/kpbot-code-optimizer/SKILL.md` 表达业务编排。原有模板中的业务 JSON、预算、reservation、候选隔离及正确性/性能/系统验收门控继续复用。领域算法或业务流程的后续修改仍需对应更新技能。

## 回归

复制安装要求至少发现一个可安装的 DSH 技能。插件目录缺失、全部插件未声明 DSH 或所有技能均被排除时，安装会报错并保留旧技能和清单；如需清空安装，请使用卸载命令。

安装目录与仓库 `skills/` 不能互相包含；公共脚本 `skills/shared/core/`、未声明 DSH 的插件及新增资源目录也受保护。此类路径在创建目录和复制资源前即被拒绝，避免将安装结果写回源码。安装在工程根目录的 `.dsh/` 不受影响。

```bash
npm ci --ignore-scripts
npm run test:dsh
npm run test:install
python3 -m unittest discover -s tests/platforms -p test_install_cli.py
npm pack --dry-run
```

测试使用 Node.js 内置 test runner、Python unittest 和临时目录，不默认调用模型、修改系统设置或访问硬件服务。覆盖原生 Provider 加载/注销、包移动与拆分、分组技能、冲突及资源路径、项目/用户安装、重装与卸载。Windows 测试使用无需管理员权限的目录联接验证链接拒绝行为，并优先使用已安装的 Git Bash。旧版 Claude/OpenCode 安装回归另行覆盖 UTF-8 元数据、CRLF、含中文和单引号的路径、Python 回退以及用户技能保留。设置 `DSH_INSTALL_DIR` 时额外运行两项独立 Cordis 容器中的真实 DSH Registry/Filesystem 测试，未设置时明确跳过；C 夹具检查需要 GCC，缺失时明确跳过。可复用的最小优化目标和固定正确性/基准工具位于 `tests/fixtures/dsh-optimizer/`，包含错误实现反例检查。真实代理优化验收须另提供实际执行记录，不能用离线安装测试替代。本次真实模型的覆盖范围、阻塞结果与未验证项见 [首版验证记录](dsh-validation.md)。
