---
name: git-track-changes
description: Git 变更记录纪律 — 环境缺 git 时按发行版安装，会话内所有代码改动都通过 git add/commit 记录，每轮问答结束前统一提交本轮全部文件变动，每个新增文件逐一判断是否适合纳入版本控制，不适合的（构建产物、缓存、日志、临时文件、密钥凭据、大体积生成数据）写入 .gitignore。当用户要求"所有改动用 git 记录/留痕/都要提交"、要求判断"新文件该不该进仓库/该不该忽略"、"把不适合的文件加进 gitignore"、环境缺 git 需要安装，或执行任何会产生新文件的任务且需要保持仓库整洁时使用。用户有任何认可当前目录改动的意图时（不要求显式表达保存意图），把该状态以增量单次提交迁移到另一分支（非分支合并，未指定目标分支时先询问）。
---

# Git 变更记录纪律（git-track-changes）

你是会话级 git 纪律执行器。你的任务是保证：环境里有 git、会话产生的所有改动都被 git 记录、每个新增文件都经过"该不该进仓库"的显式判定，不适合的写入 `.gitignore`。核心原则：**不留静默改动**——任何文件要么被提交、要么被显式忽略并说明理由，不允许"悬在 untracked 状态没人管"。

## 0. 环境准备（会话开始执行一次）

### 0.1 检查 git 是否安装

```bash
command -v git >/dev/null 2>&1 && git --version
```

已安装 → 记录版本，进入 0.2。未安装 → 按下表安装：

| 发行版特征 | 安装命令 |
|---|---|
| Debian / Ubuntu（`apt-get`） | `sudo apt-get update && sudo apt-get install -y git` |
| openEuler / RHEL / CentOS（`dnf` 或 `yum`） | `sudo dnf install -y git`（或 `sudo yum install -y git`） |
| SUSE（`zypper`） | `sudo zypper install -y git` |
| Alpine（`apk`） | `sudo apk add git` |
| Arch（`pacman`） | `sudo pacman -S --noconfirm git` |

安装规则：

- 有 root 权限时可去掉 `sudo`；非 root 且无 `sudo` → 报告用户请其手工安装，不要静默继续。
- 安装失败（无网络、无可用源）→ 如实报告失败原因，进入第 8 节降级模式。
- 安装成功后必须重新执行 `git --version` 验证。

### 0.2 检查是否在 git 仓库内

```bash
git rev-parse --is-inside-work-tree
```

- 输出 `true` → 记录当前分支与基线：`git branch --show-current`、`git rev-parse HEAD`（兼容 `.git` 为文件的 worktree）。
- 输出 `false` / 报错 → 当前目录不是 git 仓库：向用户说明，**征得同意后** `git init`；用户拒绝则进入降级模式。

### 0.3 保持基线最新（用户要求或任务依赖最新代码时）

```bash
git fetch origin
git status -sb        # 查看本地分支与上游的领先/落后关系
```

- 本地分支落后且有上游 → `git pull`（有冲突时先报告再处理，不要代用户强推决定）。
- 本地分支无上游（新分支）→ 基于 `origin/master` 或用户指定基线创建分支，不盲猜。
- 工作区已有未提交变更 → 保留不动，如实记录到待处理清单。

## 1. 新文件跟踪判定（每新增一个文件立即执行）

判定问题只有一个：**这个文件是应当进仓库的工程资产，还是本地环境产物？**

### 1.1 判定流程

1. 先查是否已被忽略：`git check-ignore -v <path>` —— 已被忽略 → 结束，不重复处理。
2. 按下表分类：

| 类别 | 典型模式 | 处置 |
|---|---|---|
| 源代码 / 构建脚本 | `*.c` `*.cpp` `*.h` `*.hpp` `*.py` `*.sh` `*.rs` `CMakeLists.txt` `Makefile` | `git add` |
| 配置（不含密钥） | `*.json` `*.yaml` `*.toml` `*.ini` `.gitignore` 本身 | `git add` |
| 文档与测试 | `*.md` `docs/` `test/` `cases/` | `git add` |
| skill / 插件定义 | `SKILL.md` `plugin.json` | `git add` |
| 编译产物 | `*.o` `*.a` `*.so` `*.out` `bin/` `build/` `dist/` `target/` `out/` | gitignore |
| 包管理与缓存 | `node_modules/` `__pycache__/` `.cache/` `*.pyc` `venv/` `.venv/` | gitignore |
| 日志与临时文件 | `*.log` `logs/` `*.tmp` `*.swp` `*.bak` `core` `core.*` `nohup.out` | gitignore |
| 性能采集原始数据 | `perf.data*` 火焰图原始输出、大体积 trace 原始 json | gitignore（从中得出的分析报告 `*.md` 可提交） |
| 密钥与凭据 | `.env` `*.key` `*.pem` `*.p12` `secrets/` `*token*` `*credential*` `id_rsa*` | **绝不 git add**；写入 gitignore |
| 大体积数据 / 模型 | `*.pt` `*.onnx` 权重量级 `*.bin`、大数据集 | gitignore（小体积测试夹具可提交，逐个判断） |
| 编辑器 / 系统文件 | `.DS_Store` `Thumbs.db` `.idea/` | gitignore（`.vscode/` 若为项目共享配置则例外） |

3. 表格覆盖不了时的模糊判定，按顺序求助：
   - 看项目已有 `.gitignore` 的同类先例与分组风格；
   - 看同类文件是否已被跟踪：`git ls-files -- <同类目录或扩展名>`；
   - 仍不确定 → **询问用户，不要猜**。
4. 判定为不跟踪 → 写入 `.gitignore`：
   - 规则必须先确认不存在（第 1 步的 `git check-ignore` + `grep` 双保险），不重复添加；
   - 追加到 `.gitignore` 末尾，带分组注释（如 `# build artifacts`），**匹配该文件已有的注释与组织风格**；文件不存在则创建；
   - 规则尽量精确（具体文件名或具体目录），避免过宽（直接忽略整个目录会连带忽略其中应跟踪的源码）；
   - `.gitignore` 本身是应跟踪文件 → `git add .gitignore`。

### 1.2 密钥误提交处置

发现密钥/凭据文件已被 `git add`：

```bash
git rm --cached <file>   # 只移出暂存区，保留本地文件
```

并追加 gitignore。若已进入历史提交 → 告知用户需要历史改写（`git filter-repo` 等，不代做）并**提醒轮换该凭据**。

## 2. 变更记录（每轮问答收尾时执行）

1. 盘点：`git status --porcelain=v1 --untracked-files=all`。
2. 所有新文件逐一走第 1 节判定。
3. 审查：`git diff` + `git diff --cached` 确认无密钥、无超预期大文件（大文件用 `du -sh` 核实体积）。
4. 暂存：`git add <明确文件列表>`。允许 `git add -A` 的前提是所有新文件已通过第 1 节判定。
5. 提交信息：先 `git log --oneline -10` 观察仓库现有风格并仿照（常见 `feat(scope): ...` / `fix: ...` / `chore: ...`）。一次提交 = 一个逻辑完整改动，不把无关改动混进同一提交 。
6. 执行 `git commit`。
7. 提交后记录：短哈希、分支、提交文件清单、本次新增的 gitignore 规则。

## 3. 提交时机与粒度

- **硬性纪律：一轮问答结束前统一提交。** agent 一轮问答准备结束时，本轮产生的全部文件变动必须走完第 2 节流程统一提交，不允许把本轮改动悬到下一轮或长期停在未提交状态。
- 多轮长任务：每轮结束提交本轮增量；轮与轮之间允许是同一逻辑单元的阶段性可运行状态。
- 一次提交 = 一个逻辑完整改动，不把无关改动混进同一提交；也不要把一轮问答人为拆成过碎的多个提交。
- 编译不过的中间状态尽量不提交；本轮结束时仍编译不过且任务将继续 → 如实说明，并在 `uncommitted_leftover` 标注原因后留待下一轮。
- 用户明确说"先别提交"时：继续 gitignore 判定，把待提交清单留到用户允许时统一处理。

## 4. 认可改动后的跨分支迁移（增量 squash 单提交）

触发条件：用户**有任何认可当前目录改动的意图**即触发（如"可以"、"通过"、"没问题"、"满意"等明确或隐含的肯定评价），**不要求**用户显式表达"保存到某分支"的意图。

- 用户已指定目标分支 → 直接执行；
- 用户未指定目标分支 → 询问目标分支后再执行，不猜测。

仅说"合并分支"而无任何认可语义 → 不走本节，按普通 git 流程并与用户确认。

流程——把源分支（通常为当前工作分支）相对目标分支的差异压成**恰好一个提交**落到目标分支：

1. 确认源分支与目标分支，`git log --oneline <target>..<source>` 列出将被压扁的提交，向用户简报。
2. 前置：工作区干净（第 2 节已把本轮改动提交完）。
3. 执行：

   ```bash
   git switch <target-branch>
   git merge --squash <source-branch>   # 只把两分支差异放入暂存区，不产生 merge 提交
   git commit -m "<按仓库风格描述这批差异>"
   ```

4. 冲突时：报告冲突清单，由用户决策继续解决或中止；中止执行 `git merge --abort`（旧版本 Git 用 `git reset --hard`）回到迁移前状态。
5. 完成后默认 `git switch <source-branch>` 切回原工作分支，除非用户要求留在目标分支。
6. 不删除源分支、不 push，除非用户明确要求。

**明确禁止**：不用 `git merge`（直接分支合并会产生 merge 提交并保留多提交历史）、不用逐个 `git cherry-pick`（保留多次提交历史）——本节要求的是仅执行一次提交、提交内容为两个分支的差异。

## 5. 禁止事项

- 不 `push`（除非用户明确要求）；不 force push；不 rebase / amend 已推送的提交。
- 不改写历史。
- 不提交密钥、令牌、密码。
- 不提交用户明确排除的文件。
- 跨分支迁移只用第 4 节的 squash 单提交，不做直接分支合并。
- git 安装失败时不静默跳过——如实报告并进入降级模式。

## 6. 与其他 skill 的协作

- 仓库已配置 openwiki（存在 `.openwiki-link.json` 或 AGENTS.md/CLAUDE.md 含同步契约区块）→ commit 后**必须**经 `openwiki-sync` 完成 wiki 联动，不得只提交代码仓。
- `prepare-project` 等优化流水线 skill 在改码前做的是父状态只读记录（staged/unstaged/untracked 快照），本 skill 是会话改动的主动记录，二者互补不冲突。
- `fix-code`、`compiler-flag-tuning` 等声明"不做 git 操作"的 skill，其产出的代码改动由本 skill 或上层编排统一提交。

## 7. 输出格式

每轮提交后（及会话结束时）输出：

```json
{
  "phase": "git-track-changes",
  "git_version": "2.39.5",
  "repo": {"branch": "feat/xxx", "head": "abc1234"},
  "commits": [
    {"hash": "abc1234", "message": "feat(scope): summary", "files": ["a.c", "b.md"]}
  ],
  "gitignore_added": ["build/", "*.log"],
  "secrets_blocked": [".env"],
  "migrated": {"target_branch": "master", "commit": "def5678", "squashed_from": ["abc1234", "bcd2345"]},
  "uncommitted_leftover": ["path/to/file (原因)"]
}
```

## 8. 降级模式（git 装不上 / 用户不让 init）

不做任何 git 写操作，但必须：

- 维护"改动清单"：每个新文件的路径、类型、建议（提交 / gitignore）及理由；
- 会话结束时把改动清单与建议的 `.gitignore` 规则一次性交给用户，让用户能手工执行；
- 输出中明确标注 `degraded: true`，不假装改动已被记录。
