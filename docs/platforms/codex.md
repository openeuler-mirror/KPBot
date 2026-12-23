# Codex

KPBot 提供 Codex 项目级和全局技能安装。需要 Python 3.8 或更新版本；通过 `kpbot` 命令安装还需要 Bash。

```bash
kpbot install project codex "/path/to/project"
kpbot install global codex
```

项目级技能复制到 `<project>/.agents/skills/`，全局技能复制到 `~/.agents/skills/`。省略安装路径时，项目级使用当前目录，全局使用用户主目录；全局命令也可指定另一用户主目录作为最后一个参数。

从源码安装：

```bash
bash install.sh project codex "/path/to/project"
bash install.sh global codex
```

Windows 上也可直接使用 Python，无需 Bash：

```powershell
python adapters/codex/install.py install project codex "C:\my project"
python adapters/codex/install.py uninstall project codex "C:\my project"
```

也可以通过 `--plugins` 按需只安装指定子领域或共享工具插件及其传递依赖闭包（通过 `--list-plugins` 查看可用插件、技能数与依赖关系）：

```bash
kpbot list-plugins codex
kpbot install project codex "/path/to/project" --plugins kpbot-db-redis
bash install.sh project codex "/path/to/project" --plugins kpbot-ai-vllm-serving,kpbot-tools-sysperf
python adapters/codex/install.py install project codex "/path/to/project" --plugins kpbot-db-redis
python adapters/codex/install.py install project codex --list-plugins
```

`--plugins` 列表作为完整目标安装集替换当前 KPBot 托管的 Codex 安装集：未列出的已托管插件技能会被移除，非 KPBot 托管的用户自定义技能仍保留。不传 `--plugins` 时默认安装全部支持 Codex 的插件。受管清单 `.agents/kpbot-codex-manifest.json` 会同时记录 `requested_plugins`（全量安装为 `["*"]`）与 `installed_plugins`（实际落盘生效的非 Bundle 插件闭包）；在已有环境中增量追加新插件时，可先读取原 `requested_plugins` 并取并集传入，或直接使用 [`INSTALL.md`](../../INSTALL.md) 中的 `KPBot Install-Agent` 协议自动完成存量合并。

安装后启动或重新打开 Codex 会话，查看技能列表，并通过 `$kpbot-code-optimizer` 或自然语言启动优化流程。技能脚本各自需要的 Bash、编译器、性能分析工具和目标机器环境仍需按场景准备。

## 适配范围

- 选择规则由派生清单 `catalog/skills.json` 与 `catalog/packages.json`（见 [`catalog/README.md`](../../catalog/README.md)）唯一驱动（`adapters/codex/install.py` 直接调用 `tools/catalog_select.py`，干净源码检出时自动内存推导，不回退扫描未受控目录树）：只有所属包与技能自身的 `platforms` 均包含 `codex`，且未被包的 `codex.exclude` 排除的技能才会参与安装（例如核心包、`common`、各子领域与 `kpbot-tools-*` 插件，以及独立插件 `kpbot-pr-maintainer`）。安装后可通过 `$kpbot-cannlab-webide` 操作已授权的 CANNLab WebIDE。
- `common` 包中的绘图技能 `$kpbot-excalidraw-diagrams` 与 Host 验证技能 `$kpbot-ai-host-insight` 随 Codex 适配器发布（要验证一项具体的 CPU 推理或 Host 开销变化时使用 `$kpbot-ai-host-insight`）；定期跟踪训推社区变化时可使用 `app-tuner` 包中的 `$kpbot-training-inference-host-insights`。
- 各插件的 `.claude-plugin/plugin.json`（位于子领域目录、`skills/packages/<package>/` 或 `skills/public/<plugin>/`）与技能级 `skill.yaml` 由 `tools/build_catalog.py` 确定性汇总进派生清单（干净源码树中自动内存推导，npm 发布包中由 `prepublishOnly` 预构建随包分发）；若发布包缺少 catalog 文件、磁盘文件损坏/半缺失或条目过期（技能源目录不存在），安装器直接中止并报错。
- 平台与排除过滤分两层生效（均由 `tools/catalog_select.py` 执行）：首先按包与技能自身的 `platforms` 过滤未声明 `codex` 的条目（例如 `kunpeng-knowledge` 的包与技能 `platforms` 均为 `["opencode"]`，因 OpenCode 账户授权流程尚未适配而在平台声明层直接不参与 Codex 安装）；其次在声明支持 `codex` 的包内，按包的 `codex.exclude`（在 `catalog/packages.json` 中编译为 `skills.exclude.codex`）跳过依赖其他宿主工作流的技能（如 `code-optimizer` 排除 `drive-claude-optimize-pipeline`、`batch-drive-optimize-pipeline`、`kpbot-code-optimizer-workflow`，`kpbot-ai-tensorflow` 排除声明在 `claude`/`opencode`/`trae`/`workbuddy` 四平台的 `tf-*` 执行系列）。
- 在安装副本中加入 Codex 工具映射说明，将 Claude/OpenCode 的技能目录改为 `.agents/skills/`；源技能保持原样。
- 工作流默认在当前会话执行。`agents/*.md` 保留为角色参考，不自动注册为 Codex 子代理；只有授权且当前环境提供子代理能力时才使用。
- 保留完整脚本、参考资料和嵌套技能资源，并补齐被引用的公共脚本（`skills/shared/core/`）。安装器（`adapters/codex/install.py`）支持插件通过 `<plugin-root>/codex/<source-skill-directory>/` 提供安装副本覆盖层，并在覆盖后校验入口 `name` 不变（当前仓内默认无现存 `codex/` 覆盖目录）。
- 对自带 `package-lock.json` 的技能，安装器保留锁文件，跳过技能根目录下的本地依赖 `node_modules/` 和测试输出 `test-output/`。安装或更新绘图技能后，按其 `SKILL.md` 在安装目录执行 `npm ci` 准备依赖。
- Codex 递归发现嵌套 `SKILL.md`；含入口的技能包保持原目录结构，不额外安装同名副本。
- 安装器不写入 `AGENTS.md`、`.codex/config.toml`，也不修改模型、权限或 MCP 配置。

## 更新与卸载

重复运行安装命令即可更新。安装清单为 `.agents/kpbot-codex-manifest.json`，每个安装技能带有 KPBot 所有权标记。遇到同名但不属于 KPBot 的技能时，安装会报错并保留用户文件；更新会移除清单中已不再发布的技能。

```bash
kpbot uninstall project codex "/path/to/project"
kpbot uninstall global codex
```

卸载仅处理清单记录且所有权匹配的 KPBot 技能，保留其他技能和用户配置。

发布前会再次核对安装清单、技能所有权及目录冲突；如果准备期间清单发生变化、所有权标记失效或目标位置出现新目录，会停止发布并保留现场文件。卸载遇到删除错误时保留清单，处理错误后可重新运行卸载命令。

未排除的技能目录必须包含 `SKILL.md` 或受支持的分组子技能入口；入口文件意外缺失时会报错，保留现有安装。停用技能应通过 `codex.exclude` 排除，或从发布包中完整移除该技能目录。

安装目录不能位于仓库 `skills/` 内部，也不能包含 `skills/`。保护范围包括公共脚本 `skills/shared/core/`、未声明 Codex 的插件及未来新增资源目录。安装器会在创建目录和复制资源前拒绝此类重叠，防止递归复制或修改来源；正常在工程根目录安装到 `.agents/` 不受影响。

更新失败时，安装器会恢复原有技能和清单。如果恢复过程中也遇到文件系统错误，会保留 `.agents/.kpbot-codex-*/` 中的恢复文件，并在错误信息中给出路径；其中 `old/` 保存尚未恢复的原有技能。处理错误后应先恢复备份，再重新安装。

## 验证

技能计数区分三个口径，不能将清单条目数等同于递归可见的技能文档数。
以主干 `635987e0` 为基线，将两个版本分别安装到空项目。安装清单中唯一新增的技能是 `rust-compiler-tuning`。

| 口径 | 主干 `635987e0` | 加入 rust 编译调优技能（`Plugins` 树 `3ac5ce1f`） |
| --- | ---: | ---: |
| 安装清单 `installed_skills`（安装器管理的技能根） | 397 | 398 |
| 安装树递归 `SKILL.md`（包含嵌套技能文档） | 444 | 445 |
| 声明 Codex 的插件 `skills/` 源树递归 `SKILL.md`（排除前） | 513 | 514 |

`ascend_kunpeng/layerwise` 在本 PR 新增 5 个 `SKILL.md` 后，按同一口径实测为：安装清单 370、安装树递归 416、源树递归 484。

kvc-crosscheck-analyzer PR 在合并上游 `2359dde7`（mysql-optimize 十件套、`benchmark-gaia/paperqa/swebench/vitabench-protocol`、`flink-velox-quick-verify`、`sandbox-bench-topdown`、`ascend_kunpeng/layerwise` 等批次技能）后的候选合并树上重新安装核对：当前快照实测为 `manifest_skills=388` / `installed_skill_documents=434` / `source_skill_documents_before_exclusions=503`（上游批次 + `kptools-kvc-crosscheck-analyzer`；注：上游 `2359dde7` 自身的 fixture 仍停在 layerwise 批次的 370/416/484，未含其后合入的 mysql/benchmark/flink 批次——后合入的 PR 按文末协议以候选合并树实测为准）。本批 kvc 技能 PR（!493/!495/!498/!499）同基线各 +1 技能，fixture 与本文按各 PR 的候选合并树逐个重测维护；同批 PR 无论先后，最后合入的 PR 应按文末协议在新的目标基线上重新安装、核对三个计数。

lustre-deployment PR 在合并上游 `29f19a49`（较上表基线 `635987e0` 新增 8 个技能根）后的候选合并树上重新安装核对：主干 `29f19a49` 实测 `manifest_skills=405` / `installed_skill_documents=452` / `source_skill_documents_before_exclusions=521`，加入 `lustre-deployment` 后为 `406` / `453` / `522`（历史快照绑定的 `Plugins` 树为 `f0f419bc`；原静态快照文件已退役，见下文动态不变量门禁说明）。

kptools-numa-lmbench-bandwidth PR 基于上游 `835c1d6a50d83fa5fb9060bfc167541c94f9a54a` 重新执行 catalog 驱动的项目级 Codex 安装：上游基线为 `584` / `584` / `595`，加入该平铺 app-tuner 工具后实测为 `585` / `585` / `596`；安装清单中唯一新增项为 `kptools-numa-lmbench-bandwidth`，快照绑定的候选 `Plugins` 树为 `720768dfe2350c841889dc827156ec2d236d2241`，安装副本的 33 项离线契约全部通过。

kptools-memory-dimm-inventory PR 在 !601 合入后的上游 `fcde85df699c933a66ec9e971f113231bbb5d8fa` 上重新执行 catalog 驱动的项目级 Codex 安装：该基线为 `585` / `585` / `596`，加入本平铺 app-tuner 工具后为 `586` / `586` / `597`；安装清单相较该基线唯一新增项为 `kptools-memory-dimm-inventory`，快照绑定的候选 `Plugins` 树为 `afd40e06c1965e9f24c56da31daa055f9a8e77a9`。安装副本中的 17 项内存盘点契约也已通过。

`kptools-htop-all-cpu-meters` PR 在 !590 合入后的上游 `d3c041320076b367df8372c97edc8894b43c2f67` 上做真实项目级安装：基线为 `586` / `586` / `597`，加入该平铺技能后为 `manifest_skills=587` / `installed_skill_documents=587` / `source_skill_documents_before_exclusions=598`；计数快照已按候选 `Plugins` 树 `b788f07a3bc0ccfa0f5fdda81af75b0e03c5527e` 同步，安装副本的 43 项离线契约全部通过。

`go-compiler-level-optimization` 从 `Plugins/skill-rsi/staging/` 正式迁入 `Plugins/domains/microservice/`（`code-optimizer` 包）后，在上游 `f09f5c388dc11dceeea355d7058d225157d8a8fd` 基线上做真实项目级 Codex 安装核对：基线为 `587` / `587` / `598`，加入该平铺技能后为 `manifest_skills=588` / `installed_skill_documents=588` / `source_skill_documents_before_exclusions=599`；快照绑定的候选 `Plugins` 树为 `ad0e0e8396cc7d772bf7240f5971398e7f43c1ef`，`tests/platforms/test_codex_install.py` 与 `tests/platforms/test_codex_catalog_counts.py` 全部通过。

顶层目录 `Plugins/` 更名为 `skills/` 后，在上游 `06b450c56e69145394a19238775d2671de40a171`（含 `!673`–`!677`）基线上重新执行真实项目级 Codex 安装核对：技能集合未增减，实测保持 `manifest_skills=588` / `installed_skill_documents=588` / `source_skill_documents_before_exclusions=599`；快照绑定的候选 `skills` 树为 `9f872e21af4c5c9dfcc9648766461fac0a959eca`，`tests/platforms/test_codex_install.py` 与 `tests/platforms/test_codex_catalog_counts.py` 全部通过。

新增 `kpbot-rsi-optimizer`（`skills/workflows/kpbot-rsi-optimizer/`，归属 `rsi-optimizer` 核心工作流包并支持 `codex`）后，在上游 `b81343b2102574d110c1b8ca4e1aad2951c7c4ee` 基线上重新核对 Codex 安装集合：安装清单唯一新增 `kpbot-rsi-optimizer`，实测更新为 `manifest_skills=589` / `installed_skill_documents=589` / `source_skill_documents_before_exclusions=600`，快照绑定的候选 `skills` 树为 `35f9c9e8b47349c991fa8f436ab2b1f5d5accfdf`。

`kpbot-adaptive-optimizer` PR 在合并上游 `457c5a131b1afbc269b5bc0a0dd71a90719296b5`（含 `!720` `rsi-optimizer`、`!721` `kpbot-evo-optimizer` 与 `!723`）基线上重新执行真实项目级 Codex 安装核对：上游基线为 `592` / `592` / `603`，加入平铺工作流技能 `skills/workflows/kpbot-adaptive-optimizer/`（包 `kpbot-adaptive-optimizer`，平台含 `codex`）后实测为 `manifest_skills=593` / `installed_skill_documents=593` / `source_skill_documents_before_exclusions=604`（对应候选 `skills` 树 `948e35831dab783a473cbbd17e29e2836c587e1b`），`tests/platforms/test_codex_install.py` 与 `tests/platforms/test_codex_catalog_counts.py` 全部通过。

递归文档数只证明文件已安装，不代表真实 Codex CLI
已逐个成功加载；真实加载验证须另运行下述可选 app-server 测试。此前 PR 描述中的“139 个技能”
未绑定可复现的树状态，不应用作当前版本的验证结论。
为消除每个新增技能 PR 修改全局静态计数快照导致的合并冲突，历史静态快照 `tests/fixtures/codex-skill-counts.json` 已退役，改为由 `tests/platforms/test_codex_catalog_counts.py` 与 `tests/platforms/test_codex_install.py` 执行**动态结构不变量门禁**：实时校验安装清单数、落盘 `SKILL.md` 数与 `catalog_select.load("codex")` 完全一致，并确保每个未安装的源目录技能都由平台声明或 `codex.exclude` 显式解释（不再需要随新技能 PR 手工刷新静态计数快照）。可在仓库根目录直接运行：

```bash
python3 -m unittest discover -s tests/platforms -p test_codex_catalog_counts.py
python3 -m unittest discover -s tests/platforms -p test_codex_install.py
```

测试覆盖安装、更新、卸载、元数据校验、目录冲突、插件包边界、来源及目标目录的链接检查、发布失败与回滚失败，以及命令行路径和编码。Windows 来源链接测试使用真实目录联接，验证插件目录、元数据目录、分组容器、覆盖层和公共脚本的父目录均不能借助联接绕过检查。

Windows 的 Bash 入口会转换适配器脚本路径，Python 安装器同时识别 MSYS 和 Cygwin 盘符路径；回归测试包含源码和目标目录中的中文、空格与单引号，避免依赖 Git Bash 的隐式参数转换。

如需同时验证真实 Codex 技能发现，可将环境变量 `KPBOT_CODEX_TEST_EXECUTABLE` 设置为本机 Codex 可执行文件的完整路径后运行相同命令。该测试创建隔离的项目、用户目录和 `CODEX_HOME`，通过 `app-server` 的 `skills/list` 检查全部安装技能、加载错误和重复名称，不发送模型请求；未设置该变量时跳过该项。

目录约定参考 OpenAI 官方 Codex Skills 文档：`https://developers.openai.com/codex/skills/`。
