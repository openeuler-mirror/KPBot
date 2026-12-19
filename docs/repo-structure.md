# KPBot 仓库结构与技能规范

> 定义仓库的顶层布局、技能的唯一结构、清单（catalog）的职责，以及技能 ID 的命名规则。
>
> 📖 配套：[技能清单 schema](skill-manifest-schema.md) · [平台适配表](platform-adapters.md) · [覆盖层收敛清单](overlay-convergence.md) · [Skills 开发规范](STANDARDS.md) · [Skills 开发指南](skills-development-guide.md)

---

## 规范速查

| 类别 | 核心规则 |
| --- | --- |
| 技能单元 | 一个技能 = 一个目录 + 一个 `SKILL.md`；目录内不得再出现 `SKILL.md` |
| 技能 ID | 目录名 = frontmatter `name` = 技能 ID；kebab-case；全局唯一 |
| 分组 | 分组成员由 `catalog/skills.json` 声明；生成器与选择器以父目录的 `DOMAIN.md` 识别分组并补齐包级资源（§6 规则 1），无 `DOMAIN.md` 的目录不被视为分组 |
| 归属 | 类型、领域、可见性、依赖只写在 `skill.yaml`，不写进 `SKILL.md` 正文，不靠目录位置表达 |
| 平台差异 | 只出现在 `skills/platform/*.yaml` 与构建产物中；主源正文保持平台中立 |
| 历史内容 | 已有的 `metadata`、`compatibility`、`license` 等字段原样保留（`metadata.domain` 除外，见硬规则 5），`evals/` 与 `cases/` 并存 |

---

## 1. 顶层布局

```text
KPBot/
├─ catalog/                # 清单层（唯一事实源）
│  ├─ skills.json          # 全部技能的注册表
│  ├─ packages.json        # 发布包 → 技能集合 + 平台可用性
│  └─ capabilities.json    # 构建产物：能力索引（生成，不手改）
├─ skills/                # 主源根
│  ├─ workflows/           # 优化工作流：入口与其内部阶段（本身也是技能）
│  │  ├─ kpbot-app-tuner/
│  │  ├─ kpbot-code-optimizer/
│  │  └─ ...                # apply-optimization、gather-context 等阶段技能
│  ├─ domains/             # 按领域归类的技能（15 个领域）
│  │  ├─ <domain>/
│  │  │  ├─ DOMAIN.md      # 领域范围、成员表、域内路由、边界、准入判据
│  │  │  ├─ domain.yaml    # 仅拆分为子领域插件的领域才有（见 §1.2）
│  │  │  ├─ <subdomain>/   # 子领域 = 插件 = 负责人目录，下面再放 <skill-id>/（§1.2）
│  │  │  └─ <skill-id>/    # 未拆分领域：一个技能一个目录；与领域强绑定的工具也放在这里
│  │  └─ ...
│  ├─ tools/               # 跨领域通用工具（平铺，不建子目录；含 tools.yaml 插件注册表与生成的 README.md，见 §1.2）
│  ├─ packages/            # 只有发布元数据的共享小插件（plugin.json），成员由 skill.yaml 的 package 归入（§1.2）
│  ├─ shared/              # 跨领域公共资源
│  │  ├─ core/             # 被多个技能引用的公共脚本（如 print_logo.sh）
│  │  ├─ methods/          # 通用方法（如 USE 分析、A/B 协议）
│  │  ├─ tools/            # 可单装的独立工具
│  │  └─ templates/        # 报告、用例等模板
│  └─ platform/            # 平台适配声明（不是 SKILL.md 副本）
│     ├─ claude.yaml
│     ├─ opencode.yaml
│     ├─ codex.yaml
│     ├─ dsh.yaml
│     ├─ trae.yaml
│     └─ workbuddy.yaml
├─ adapters/               # 各平台的安装器（读 catalog，安装 dist）
│  ├─ codex/
│  ├─ dsh/
│  └─ windows/
├─ dist/                   # 构建产物，按平台分目录；不入库
├─ bin/                    # kpbot CLI
├─ docs/                   # 规范与指南
└─ tests/                  # 断言对象是 catalog 与 dist，不是源码路径
```

### 1.1 三条边界

1. **`skills/` 是主源，`dist/` 是产物。** 任何平台专有的内容（frontmatter 注入、工具名映射、路径占位符替换）只在 `dist/<platform>/` 中出现，仓库内不提交整文件的 SKILL.md 覆盖层。
2. **`catalog/` 是唯一事实源。** 安装器、测试、文档统计都读 catalog；目录结构只是主源的存放方式，不承担"发现"职责。
3. **发布包与主源解耦。** marketplace 的插件名（`app-tuner`、`code-optimizer`、`common`、`public/*`）由 `catalog/packages.json` 映射到新主源集合；`dist/<platform>/` 保持现有插件形态，用户无感。

### 1.2 子领域插件与跨领域共享工具插件

技能多、description 总量大的领域可以拆成若干**子领域**，每个子领域就是一个可单独安装的插件，同时也是一个负责人目录（便于定位归属、按路径做 CI 管控）。拆分是按领域选择加入的：领域根目录下有 `domain.yaml` 即表示已拆分，未拆分的领域不受影响。首个拆分的领域是 `database-storage`。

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

1. **注册、目录、字段三者一致**：`skill.yaml` 的 `subdomain` 必须在 `domain.yaml` 中登记，且等于技能所在的子领域目录名；已拆分领域的每个技能都必须声明 `subdomain`；领域根目录只放 `domain.yaml`、`DOMAIN.md` 和已登记的子领域目录；子领域目录内不放共享的 `references/`、`scripts/`、`subskills/`、`agents/`。
2. **发布归属**：子领域技能的 `package` 等于该子领域的插件名；例外是 `visibility: internal` 且有 `parent` 的内部子技能，它们的目录仍归子领域负责人，但**随父技能所在的包发布**（例如 `ceph-optimization` 随 `kpbot-app-tuner` 所在的 `app-tuner` 发布），保证派发它的工作流总能找到它。
3. **依赖显式化**：子领域技能与 `tools.yaml` 中登记的 `kpbot-tools-*` 工具技能，在运行时文档（`SKILL.md`、`references/`、`agents/`）里按名提到的、属于其他插件的技能，必须写进 `requires`（硬依赖，安装时一并装上）或 `suggests`（软依赖，只在运行时提示）。默认用 `suggests`；只有"不装就无法完成本技能流程"的才用 `requires`。
4. **插件依赖由生成器推导**：`tools/build_catalog.py` 把跨包的 `requires` 汇总成 `catalog/packages.json` 中各包的 `dependencies`，不手写；依赖图必须无环。`domain.yaml` 与 `tools.yaml` 的 `bundle` 各自生成一个不含技能、依赖其全部成员插件的包（如 `kpbot-database-storage`、`kpbot-tools`），用于整域或整套工具安装。依赖按插件整包安装（Claude Code 只支持插件级依赖），所以被硬依赖的技能应放在小的共享插件里，而不是大包里：这类只有发布元数据、不含技能目录的插件根放在 `skills/packages/<插件>/.claude-plugin/plugin.json`（如 `kpbot-tools-*`），成员仍留在原目录、用 `skill.yaml` 的 `package` 归入。`skills/tools/` 下的技能须全部归入 `tools.yaml` 登记的 `kpbot-tools-*` 插件，或在 `tools.yaml` 的 `exempt` 中显式豁免（仅限 `common` 包、编排器内部子技能及与编排器强耦合的配套技能，由 R14 阻断）。技能从大包迁入共享插件且大包内仍有技能通过相对路径依赖它时，在依赖方技能的 `skill.yaml` 写明 `requires`（或在原大包的 `plugin.json` 里用 `dependencies` 声明）；生成器把两者合并。
5. **安装**：不带参数时安装器仍安装全部插件（行为不变）。`install.sh … --plugins <插件>[,<插件>…]`（Claude Code、OpenCode、Codex、DSH，其中 DSH 经 `adapters/dsh/install.mjs`）与 `install.ps1 … --plugins <插件>[,<插件>…]`（Claude Code、OpenCode、DSH）只安装所列插件及其依赖闭包（列表替换当前 KPBot 安装集，未列出的插件会被卸载），`--list-plugins` 列出可用插件；Claude Code marketplace 中各插件的 `dependencies` 由 `tools/build_claude_plugins.py` 生成，`/plugin install` 时自动安装依赖。
6. **运行时兜底**：`skills/workflows/kpbot-app-tuner/references/domain-plugins.md` 列出全部子领域插件与跨领域工具插件（`tools/build_domain_docs.py` 生成）。工作流确定目标系统后，若对应插件未安装，应提示用户安装，而不是静默跳过。
7. **规模**：按 token 而不是按技能个数衡量，单个插件的 description 总量建议不超过约 4k tokens；只要有独立的用户群和负责人，技能少的子领域也可以单独成插件。

生成物（成员表、插件索引、catalog、marketplace）都有 `--check`，改动技能后依次运行：

```bash
python3 tools/build_catalog.py && python3 tools/build_domain_docs.py && python3 tools/build_claude_plugins.py
python3 tools/validate_catalog.py --strict
```

---

## 2. 技能的唯一结构

```text
<skill-id>/
├── SKILL.md          # 必填。只保留 name + description 两个 frontmatter 字段
├── skill.yaml        # 新增。类型、领域、可见性、依赖、平台、入口、资源清单
├── references/       # 按需加载的知识文档
├── scripts/          # 可执行脚本
├── cases/            # 用例（见 docs/case-spec.md）
├── evals/            # 评估集（与 cases/ 并存，不合并）
├── agents/           # 平台中立的角色定义
└── assets/           # 输出时使用的静态资源
```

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

类型、领域、可见性等信息写在 `skill.yaml`（见 [技能清单 schema](skill-manifest-schema.md)），不写进 frontmatter。早期版本的技能曾在 frontmatter 的 `metadata` 里写 `domain`，取值是旧的分组名（如 `relational_database`），与 `skill.yaml` 的领域不对应；这些副本已全部删除（见硬规则 5），`tests/test_no_frontmatter_domain.py` 断言 frontmatter 不再含 `domain`。技能自带的契约测试如果检查领域归属，应断言 `skill.yaml` 的 `domain`。

### 2.3 技能之间的引用：`skill://<id>`

技能正文需要指向另一个技能时，统一写成 `skill://<id>`，其中 `<id>` 是目标技能的 ID（= 目录名 = 其 frontmatter `name`），可带 `#章节锚点`。

```markdown
- 工作量尚不可比时，先回到 [工作量识别](skill://benchmark-workload-variance)。
- 回放验收未通过时，见 [回放验收](skill://verify-tokenizer-replay#回放验收)。
```

**解析规则**：`skill://<id>` 指向同级已安装技能目录 `<id>/SKILL.md`；`#锚点` 指向该文件中同名的章节。所有技能安装后都平铺在 `<tool>/skills/<id>/` 下，因此"同级目录"在任何一个宿主工具上都成立，与技能在源码树中的位置无关。

**由谁解析**：`skill://` 不是宿主工具或安装脚本识别的协议。安装脚本原样拷贝 `SKILL.md`，不做改写；宿主工具不解析该 scheme。解析者是读取该 `SKILL.md` 的 agent：它把 `<id>` 当作技能 ID，到当前安装树的 `skills/` 下定位 `<id>/SKILL.md` 并读取。`tests/test_skill_references.py` 校验 `<id>` 对应一个会被安装到顶层的技能，并校验 `#锚点` 对应目标 `SKILL.md` 中现有的章节标题。

**与相对路径的区别**：`../<id>/SKILL.md` 在安装后的平铺布局里恰好也能用，但它把"两个技能在源码树里相邻"这一布局假设写进了正文——一旦其中一个技能被拉平（`subskills/<id>` → 同级）或搬迁到另一个领域目录，链接就失效。`skill://<id>` 只依赖 ID，不依赖布局。

**资源引用不在此规则内**：指向另一个技能目录内脚本或参考资料的路径（如拉平后的内部技能用 `../<父技能>/scripts/x.sh` 访问父技能的资源）仍是文件路径，`skill://<id>` 不表达文件路径，这类引用保持相对写法；安装后相关技能同级，相对路径在安装树中可解析。`tests/test_skill_references.py` 校验主源 `SKILL.md` 中指向其他 `SKILL.md` 的链接（`../<id>/`、`../<目录>/<id>/`、`subskills/<id>/` 与无前缀的 `<id>/SKILL.md` 四种写法；`evolve-skill` 中供维护者编辑的路径除外，另按仓库根/包根可解析校验）；技能目录内其它 Markdown 中的同类链接暂不校验。

**不适用的情况**：`skills/<id>/SKILL.md` 这种以包根为基准的仓库相对路径，当它出现在 `evolve-skill` 等技能中、用途是告诉维护者"去编辑这个文件"时，是真实的源码路径而不是运行时引用，可以保持原样——前提是该技能仍在 `<包>/skills/<id>/` 下。目标技能一旦搬到 `skills/workflows/`、`domains/`、`tools/`，这类路径就不再能解析，必须改写为 `skill://<id>` 或以仓库根为基准的新位置路径（如 `skills/workflows/<id>/SKILL.md`、`skills/domains/<domain>/<id>/SKILL.md`）。`tests/test_skill_references.py` 对此有三项校验：`skills/<id>/…` 指向的技能若已不在任何 `skills/` 目录下则报错；残留的 `../<目录>/<id>/SKILL.md` 必须从包根出发真实存在；`skills/<目录>/…/SKILL.md`（含 `prompts/`）形式的仓库根相对编辑目标必须从仓库根出发真实存在。

**内部子技能**：原来以 `subskills/<id>/` 随父技能安装的 50 个内部子技能已拉平为父技能的同级目录（`skill.yaml` 标记 `visibility: internal`），安装后同样平铺在 `<tool>/skills/<id>/` 下，因此 `skill://<id>` 对它们同样可解析；父技能的路由表按 ID 引用它们，不再写相对路径。`tests/test_skill_references.py` 校验主源 `SKILL.md` 中不残留 `../<id>/SKILL.md`、`subskills/<id>/SKILL.md` 形式，且每个 `skill://<id>` 都对应仓库中存在的技能。

---

## 3. 技能类型（文档约定）

类型只作约定，不做 CI 强校验。按调用方要拿到的主要交付物划分：

| 类型 | 定位 | 正文应说明 | 现有参考 |
| --- | --- | --- | --- |
| `tool` | 产出文件、图表、结构化数据 | 依赖、安装、权限、用法、降级与备选、人读输出、AI 可读输出、输出一致性 | [开发指南 §1.1](skills-development-guide.md) |
| `workflow` | 编排多个技能完成端到端流程 | 门控、状态、输入输出契约、候选路由、回退 | [开发指南 §1.2](skills-development-guide.md) |
| `knowledge` | 被动只读的知识库 | 来源可追溯、结构化输出、安全边界 | [STANDARDS §一](STANDARDS.md) |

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

两个通用工作流（`kpbot-app-tuner`、`kpbot-code-optimizer`）本身仍是技能，遵循 §2 的全部规则，此外：

- 不内嵌子技能目录；候选技能通过 catalog 的引用列表表达。
- 自身的 `scripts/`、状态契约、`cases/` 保留在工作流目录内。
- `prompts/` 中的阶段提示词归主源，不再只存在于某一平台的覆盖层中。

它们的 `skill.yaml` 以 `domain: workflows` 声明位置，并以 `package` 声明所属发布包；目录已搬到 `skills/workflows/kpbot-app-tuner/` 与 `skills/workflows/kpbot-code-optimizer/`。其他技能对它们的引用仍是安装期的相对写法（`../kpbot-app-tuner/…`，安装后平铺为同级目录），不受源位置影响。

---

## 6. 迁移期间的双轨规则

重构按 [渐进双轨] 进行；十五个领域、`workflows` 与 `tools` 的目录迁入已全部到位，以下规则在两种布局并存期间持续生效：

1. 目录按新旧两种布局并存：旧布局为 `skills/<插件>/skills/<分组>/<技能>`，新布局为 `skills/domains/<领域>/<技能>`、`skills/workflows/<技能>` 与 `skills/tools/<技能>`。`build_catalog.py` 同时扫描两种布局；`catalog_select.py` 以父目录是否有 `DOMAIN.md` 判定分组，不看路径里有没有 `skills` 段；四个安装器只通过 catalog 取技能源目录（`tools/catalog_select.py` 的三条规则），因此不受源位置影响；catalog 缺失、不可读或条目指向的目录已不存在时，安装器报错退出并提示重新运行 `tools/build_catalog.py`，不再回退到目录遍历——两种布局只有 catalog 能完整描述。新布局下没有插件目录可依据，技能的 `skill.yaml` 必须自行声明 `package` 与 `platforms`，缺失时生成器报错而不是猜测。已按新布局存放的是 `skills/tools/` 下的 94 个技能（含自 `microservice` 归位的 `go-cacheline-optimization`，按 `skills/tools/tools.yaml` 拆为 10 个共享工具插件共 84 个：`kpbot-tools-ab-bench` 14 个、`kpbot-tools-opt-discipline` 14 个、`kpbot-tools-sysperf` 12 个、`kpbot-tools-repo-view` 10 个、`kpbot-tools-ebpf` 9 个、`kpbot-tools-microarch` 8 个、`kpbot-tools-opt-patterns` 7 个、`kpbot-tools-runtime-profilers` 4 个、`kpbot-tools-profiling` 4 个、`kpbot-tools-async` 2 个；另有 10 个豁免留在原包：`common` 包 3 个、`app-tuner` 包 3 个、`code-optimizer` 包 4 个；另 2 个 `domain: tools` 技能位于 `skills/public/` 下，随所属独立插件存放）、`skills/workflows/` 下 `domain: workflows` 的全部 21 个技能：18 个属 `code-optimizer` 包（工作流入口 `kpbot-code-optimizer`、阶段技能与流水线技能，分三次迁入），3 个属 `app-tuner` 包（`kpbot-app-tuner`、`other-optimization`、`performance-library-selection`），以及 `skills/domains/` 下的十五个领域：`agent-memory`（连同自 `database-storage` 迁入的 4 个图读路径杠杆、自 `profiling-observability` 归位的 `agent-memory-topdown-analysis` 以及自 `os-system-tuning`、`benchmark-methodology` 归位的 `agent-memory-runtime-config`、`agent-memory-bench-matrix` 共 21 个技能，按 §1.2 拆为 2 个子领域插件：`kpbot-memory-graph`、`kpbot-memory-mem0` 及整域 bundle `kpbot-agent-memory`）、`compiler-toolchain`（全部 5 个技能，4 个属 `code-optimizer` 包、1 个属 `app-tuner` 包）、`compression-codec`（全部 9 个技能按 §1.2 拆为 2 个子领域插件：`kpbot-codec-model-entropy`、`kpbot-codec-general` 及整域 bundle `kpbot-compression-codec`；父技能为 `kpbot-app-tuner` 的内部子技能 `uadk-accelerator-optimization` 归入 `general-codec/` 并继续随 `app-tuner` 发布；原 `skills/isal/` 分组的边界说明并入 `general-codec/DOMAIN.md`）`concurrency-runtime`（全部 10 个技能按 §1.2 拆为 2 个子领域插件：`kpbot-concurrency-libco`、`kpbot-concurrency-folly` 及整域 bundle `kpbot-concurrency-runtime`；原 `skills/libco/` 分组的约定并入 `libco/DOMAIN.md`，其契约用例归入 `libco-aarch64-context-switch/cases/skill-contract/`）`os-system-tuning`（原 11 个技能中 `kptools-dpdk-tuning` 与 `agent-memory-runtime-config` 分别归位至 `microservice/dpdk/` 与 `agent-memory/graph-memory/`，其余 9 个技能均属 `app-tuner` 包，其中 6 个是 `kpbot-app-tuner` 的内部子技能）`simd-codegen`（连同自 `bigdata-stream` 归位的 3 个算子代码生成技能共 25 个技能，按 §1.2 拆为 4 个子领域插件：`kpbot-simd-loop-vec`、`kpbot-simd-gemm-codegen`、`kpbot-simd-data-formats`、`kpbot-simd-media-containers` 及整域 bundle `kpbot-simd-codegen`，其中 `kpbot-simd-loop-vec` 作为 `code-optimizer` 的默认插件依赖保持通用循环优化主流水线开箱可用）与 `benchmark-methodology`（14 个技能：`code-optimizer` 包 10 个，含自 `agentic-infra` 归位的 `kpbot-eat-task-prepare`，原在本域的 `agent-memory-bench-matrix` 已归位至 `agent-memory/graph-memory/`；`app-tuner` 包 4 个；原归本域的 2 个内部汇总子技能及 4 个 vLLM TTFT / DPLB / Ray 专属报告与微基准技能已随所属技能族归位至 `ai-runtime` 对应子领域；原 `benchmark/`、`benchmark-update/`、`precision/`、`perf-engineering/` 四个分组的 `DOMAIN.md` 作为子域一节并入领域文档，`benchmark/` 的域级 `evals/` 随迁为领域目录下的 `evals/`）与 `microservice`（原 23 个技能中 `go-cacheline-optimization` 归位至 `skills/tools/`，并入自 `os-system-tuning` 归位的 `kptools-dpdk-tuning` 后共 23 个技能，按 §1.2 拆为 4 个子领域插件：`kpbot-ms-kitex`、`kpbot-ms-nginx`、`kpbot-ms-golang`、`kpbot-ms-dpdk` 及整域 bundle `kpbot-microservice`；原 `kitex/`、`nginx/`、`go/`、`sonic-go/` 分组文档并入各子领域的 `DOMAIN.md`，Kitex 专题的共享参考由四个成员各带一份副本，从未随包安装的 `WORKFLOW.md` 与 `assets/` 归位到根目录 `docs/kitex/`，安装产物不变）与 `knowledge-meta`（8 个技能：5 个在领域目录下，分属 `code-optimizer`、`common`、`app-tuner` 三个包；`kunpeng-knowledge`、`memoryhub`、`openwiki-sync` 各自是独立插件的唯一技能，位于 `skills/public/<插件>/skills/`，属于 §1.1 第 3 条所述 `public/*` 发布包）与 `vectordb-ann`（全部 37 个技能按 §1.2 拆为 5 个子领域插件：`kpbot-vectordb-common`、`kpbot-vectordb-faiss`、`kpbot-vectordb-diskann`、`kpbot-vectordb-milvus`、`kpbot-vectordb-engines` 及整域 bundle `kpbot-vectordb-ann`，原 `faiss/` 分组文档随之移入 `faiss/DOMAIN.md`）与 `profiling-observability`（原 42 个技能中 `agent-memory-topdown-analysis` 归位至 `agent-memory`，其余 41 个按 §1.2 拆为 5 个子领域插件：`kpbot-prof-ascend-core`、`kpbot-prof-ascend-compare`、`kpbot-prof-ascend-free`、`kpbot-prof-ascend-bottleneck`、`kpbot-prof-host-observability` 及整域 bundle `kpbot-profiling-observability`；父技能为 `kpbot-app-tuner` 的 3 个内部子技能仍随 `app-tuner` 发布）与 `bigdata-stream`（迁入时 49 个技能；其中 3 个算子代码生成技能迁回 `simd-codegen`，其余 46 个按 §1.2 拆为 7 个子领域插件：`kpbot-bigdata-flink-velox-env`、`kpbot-bigdata-flink-velox-install`、`kpbot-bigdata-flink-nexmark`、`kpbot-bigdata-flink-native`、`kpbot-bigdata-columnar-sql`、`kpbot-bigdata-kafka`、`kpbot-bigdata-sra` 及整域 bundle `kpbot-bigdata-stream`，原分组文档随之移入对应子领域的 `DOMAIN.md`）与 `agentic-infra`（原 64 个技能中 `kpbot-eat-task-prepare` 归位至 `benchmark-methodology`，其余 63 个按 §1.2 拆为 3 个子领域插件：`kpbot-agentic-agentenv`、`kpbot-agentic-agbench`、`kpbot-agentic-cubesandbox` 及整域 bundle `kpbot-agentic-infra`）与 `database-storage`（迁入时 76 个技能：`app-tuner` 包 70 个、`code-optimizer` 包 6 个；`storage/`、`mysql-optimize/` 等七个分组及 code-optimizer 侧占位的 `storage/` 文档作为子域或附录并入领域文档；之后 4 个图读路径杠杆迁往 `agent-memory`，其余 72 个按 §1.2 拆为 11 个子领域插件，分组文档随之移入各子领域的 `DOMAIN.md`）与 `ai-runtime`（连同自 `benchmark-methodology`、`profiling-observability` 归位的 8 个同族子技能/采集/报告/微基准技能共 102 个技能，按 §1.2 拆为 8 个子领域插件：`kpbot-ai-vllm-serving`、`kpbot-ai-vllm-tpsplit`、`kpbot-ai-ascend-pd`、`kpbot-ai-kv-cache`、`kpbot-ai-ascend-training`、`kpbot-ai-pytorch-ort`、`kpbot-ai-tensorflow`、`kpbot-ai-ray-data` 及整域 bundle `kpbot-ai-runtime`；父技能在外部包的 2 个内部子技能 `accelerator-optimization`、`ascend-vllm-src` 分别随父技能所在的 `app-tuner` 与 `kpbot-prof-ascend-core` 发布；原 `ascend_kunpeng/`、`ascend_kunpeng/layerwise/`、`mathlib/`、`pytorch-inference/`、`onnxruntime-e2e-build-test/` 五个分组的 `DOMAIN.md` 随之移入对应子领域的 `DOMAIN.md`）；`Plugins/app-tuner/` 与 `Plugins/code-optimizer/` 两个旧包壳目录也已整体退役：两者的发布包清单 `.claude-plugin/plugin.json` 迁入 `skills/packages/{app-tuner,code-optimizer}/`，DSH 原生入口覆盖层迁入 `adapters/dsh/overlays/kpbot-code-optimizer/SKILL.md`，包级文档、样例与测试分别归位到根目录 `docs/{app-tuner,code-optimizer}/`、`examples/app-tuner/` 与 `tests/`（及 `tests/feedback/`）；这十五个领域的目录都随技能迁入新建，`DOMAIN.md` 的范围取自 §4、成员职责取自各技能的 description；仍在 `skills/<插件>/skills/` 下的技能，其领域归属同样由 `skill.yaml` 的 `domain` 声明（§4）。
2. 新增技能一律按新规范编写（含 `skill.yaml`）；存量技能在搬迁到对应领域时补齐。
3. 不再新增整文件覆盖层；需要平台差异时写入 `skills/platform/<平台>.yaml`。
4. 不再新增内部嵌套技能；现有 50 个内部子技能已拉平为同级目录并标记 `visibility: internal`。
5. 新增或修改技能正文时，引用另一个技能的 `SKILL.md` 一律使用 `skill://<id>`（§2.3，范围与硬规则 4a 相同：指向另一技能目录内脚本或参考资料的路径保持相对写法）；`tests/test_skill_references.py` 对此进行校验。

---

## 7. 相关文档

| 文档 | 内容 |
| --- | --- |
| [skill-manifest-schema.md](skill-manifest-schema.md) | `skill.yaml` 与 `catalog/*.json` 的字段定义与校验规则 |
| [platform-adapters.md](platform-adapters.md) | 六个平台的安装位置、注入字段、工具映射、能力缺口 |
| [overlay-convergence.md](overlay-convergence.md) | opencode 覆盖层的收敛结果（27 个已全部删除）与保留的 DSH 覆盖层 |
| [STANDARDS.md](STANDARDS.md) | Skills 分类体系、命名、信息来源 |
| [skills-development-guide.md](skills-development-guide.md) | 按类型的内容清单与开发流程 |
| [case-spec.md](case-spec.md) | 用例框架规范 |
