# KPBot 测试套件（`tests/`）

本目录集中承载仓库级治理门禁、多平台安装与渲染回归、工作流编排契约，以及共享工具和业务领域的离线回归测试。`tests/` 根目录保持零散落脚本，统一按以下六个子目录分层组织（由 [`tests/governance/test_steady_state_docs.py`](governance/test_steady_state_docs.py) 门禁持续看护）：

## 1. 目录结构

```text
tests/
├── __init__.py
├── README.md
├── governance/                 # 仓库架构、清单 Schema、编码与打包治理门禁
│   ├── test_*.py               # catalog、skill.yaml 可见性、skill:// 引用、插件预算、文档稳态等
│   └── subdomains/             # 12 个已拆分领域的 domain.yaml / 子领域插件归属门禁
├── platforms/                  # 多宿主平台安装器、渲染器与市场索引回归
│   ├── test_install_*.{py,sh,ps1}
│   ├── test_codex_*.py         # Codex 安装器与三口径技能计数回归
│   ├── test_dsh_*.mjs          # DSH 安装器、原生 Skill Provider 与 Cordis 运行时回归（Node.js）
│   └── test_{claude_marketplace,overlays_converged,platform_adapters,render_skills}.py
├── workflows/                  # 核心工作流阶段契约与实验反馈闭环回归
│   ├── test_*.py               # kpbot-app-tuner 结果合并/子技能注册、apply/verify-optimization 契约
│   └── feedback/               # kpbot-code-optimizer 实验记录、反馈路由与安装副本回归
├── tool_skills/                # skills/tools/ 下跨领域通用工具技能单测
│                               # 注：命名为 tool_skills/ 而非 tools/，避免遮蔽仓库根 tools/ 模块导入
├── domains/                    # skills/domains/<domain>/ 专项领域离线脚本与契约回归
│   ├── profiling_observability/# 昇腾 Trace 瓶颈/空泡/Free 窗口/比对与热点分析单测
│   ├── vectordb_ann/           # Faiss 与向量检索方法论/报告契约单测（含 faiss_skill_checks.py 共享检查）
│   ├── ai_runtime/             # vLLM 源码锚点分析单测
│   └── compiler_toolchain/     # ak_compile_optimize.sh 纯逻辑与状态机 Bash 单测
└── fixtures/                   # 跨测试共享的静态夹具与基准快照（不直接作为测试执行）
    ├── codex-skill-counts.json
    └── dsh-optimizer/
```

> 配套规范见 [`docs/governance/repo-structure.md`](../docs/governance/repo-structure.md)、[`docs/governance/case-spec.md`](../docs/governance/case-spec.md) 与 [`docs/platforms/`](../docs/platforms/platform-adapters.md)。

## 2. 运行方式

请在仓库根目录下执行以下命令：

### 全量 Python 回归测试

```bash
# 使用 pytest（推荐，自动递归发现全部子目录用例）
python3 -m pytest tests/

# 或使用标准库 unittest
python3 -m unittest discover -s tests -t .
```

### Node.js（DSH 适配器）与跨平台安装脚本回归

```bash
# DSH 目录发现、安装/回滚与原生 Provider 回归（等价于 node --test tests/platforms/test_dsh_*.mjs）
npm run test:dsh

# Claude Code / OpenCode / DSH Bash 安装器回归（等价于 bash tests/platforms/test_install_platform.sh）
npm run test:install

# Windows PowerShell 安装器回归（在 Windows 或安装 pwsh 的环境下执行）
pwsh -NoProfile -NonInteractive -File tests/platforms/test_install_platform.ps1
```

### 按分层或专项单独运行

```bash
# 仓库治理与文档门禁
python3 -m pytest tests/governance/

# Codex 安装与计数快照回归
python3 -m unittest discover -s tests/platforms -p test_codex_install.py

# kpbot-code-optimizer 实验记录与反馈安装闭环
PYTHONPATH=skills/workflows/kpbot-code-optimizer/scripts python3 -m unittest discover -s tests/workflows/feedback -v

# 编译器工具链 Bash 脚本单测
bash tests/domains/compiler_toolchain/test_ak_compile_helpers.sh
bash tests/domains/compiler_toolchain/test_ak_compile_review.sh
```

## 3. 新增测试放置约定

1. **禁止在 `tests/` 根目录直接放置散落的 `test_*` 文件**：新增仓库级测试必须归入 `governance/`、`platforms/`、`workflows/`、`tool_skills/` 或 `domains/<domain>/`（使用下划线包名，如 `ai_runtime/`），测试数据统一放入 `fixtures/` 或在用例内使用 `tempfile` 动态构造。
2. **单技能契约与容器化 A/B 用例**：技能自带的独立评测/契约用例放在技能目录下的 `cases/<case>/`（遵循 [`docs/governance/case-spec.md`](../docs/governance/case-spec.md)），技能本地脚本单测统一使用复数 `tests/`（历史存量 `scripts/test/` 保持兼容但不再新增单数 `test/`）；跨技能治理、安装链路或需纳入全仓快速离线门禁的 Python 单测统一放入本目录对应分层。
3. **运行产物隔离**：`package.json`、`.npmignore` 与 `.gitignore` 仅排除 `cases/*/results/` 等运行时生成产物与缓存，保留 `skill.yaml` 声明的 `cases/`、`evals/`、`tests/` 随包分发资源，确保 npm 安装与源码树行为一致。
