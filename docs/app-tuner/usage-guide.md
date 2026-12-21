# kpbot-app-tuner skill 使用指南

> 📖 配套：[app-tuner 概览](README.md) · [4+1 架构设计](architecture-4plus1.md) · [报告模板](report-template.md) · [安装指南](../../INSTALL.md)

## 1. 安装与接入

以 Claude Code 为例（完整安装矩阵、AI Install-Agent 自动安装协议与离线打包方式见 [`INSTALL.md`](../../INSTALL.md)）：

```bash
# 1. 克隆仓库（或通过 npm install -g @kunpengbot/kpbot 使用 kpbot CLI）
git clone https://gitcode.com/openeuler/KPBot.git

# 2. 按发布包安装 app-tuner 全部 24 个技能及默认随装依赖 kpbot-tools-profiling（全局级或项目级）
bash KPBot/install.sh global claude --plugins app-tuner
# 等价 CLI 命令：kpbot install global claude --plugins app-tuner
# 若同时针对特定业务负载（如 MySQL），可一并指定对应子领域插件：
# bash KPBot/install.sh project claude /path/to/your-project --plugins app-tuner,kpbot-db-mysql
```

Claude Code 启动时自动发现 `~/.claude/skills/`（或项目 `.claude/skills/`）下的 skill，也可通过 Claude Code Marketplace 执行 `claude plugins install app-tuner@kpbot-marketplace` 安装。

其他编程 Agent：

- Codex：`bash KPBot/install.sh project codex /path/to/your-project --plugins app-tuner`（落到 `.agents/skills/`）。
- OpenCode：`bash KPBot/install.sh project opencode /path/to/your-project --plugins app-tuner`（安装期自动渲染平台差异并落到 `.opencode/skills/`）。
- Cursor / 其他支持目录式 `SKILL.md` 的 Agent：先通过 `install.sh` 导出完整 `app-tuner` 技能集目录，再将该 `skills/` 目录加入对应 Agent 的技能搜寻路径。

## 2. 使用

### 整体编排调用

```shell
╭─── Claude Code v2.1.12 ──────────────────────────────────────────────────────╮
│                                 │ Tips for getting started                   │
│          Welcome back!          │ Run /init to create a CLAUDE.md file with… │
│                                 │ ────────────────────────────────────────── │
│             ▐▛███▜▌             │ Recent activity                            │
│            ▝▜█████▛▘            │ No recent activity                         │
│              ▘▘ ▝▝              │                                            │
│                                 │                                            │
│   glm-5.1 · API Usage Billing   │                                            │
│       ~/Desktop/code/test       │                                            │
╰──────────────────────────────────────────────────────────────────────────────╯

  /model to try Opus 4.5

❯ /kpbot-app-tuner 使用该skill帮忙优化mysql                      
8u32GB只读场景，部署组网选择远端压测，远端压测方法，请参考/workspace/docs/ 
mysql/mysql_sysbench_test.md，不确定的先找我确认 
```
在对话中描述优化意图即可触发全流程：

```
帮我优化这台服务器上 MySQL 8.0 的 CPU 性能，当前 QPS 偏低。
压测脚本是 sysbench oltp_read_only，部署路径 /data/mysql。
```

主编排 skill 自动完成：启动输入询问 → 测试场景确认 → 环境诊断与备份 → 环境诊断结果确认 → 基线确认 → 瓶颈识别 → 性能信息采集 → 候选优化 skill 列表生成 → 迭代验证 → 报告、review、环境还原和案例归档。

启动时 Agent 会先确认三件事：用户是否已提供应用场景和环境信息、当前是先建立基线还是基于已运行应用开始、环境备份前是否采集 BIOS 配置。如需采集 BIOS 配置，需要提供 BMC/IPMI/Redfish 账号和密码/token；不采集也可以继续，BIOS 设置证据会按降级处理。

### 子 skill 独立调用

除整个大 skill 编排外，也可以针对单一优化方向显式指定技能 ID 调用每个内部 subskill（这些阶段子技能在 `skill.yaml` 中声明 `visibility: internal`、`parent: kpbot-app-tuner`：在 Claude Code、OpenCode、WorkBuddy、DSH 中按对应 `skills/platform/<platform>.yaml` 注入隐藏 frontmatter 默认不在顶层菜单展示以节省上下文预算，按名称显式点名即可加载；Codex 与 Trae 无对应隐藏字段，内部子技能仍直接可见）。独立调用时，调用方需要提供该 subskill 所需的证据目录、基线数据和变更边界；subskill 不负责跨阶段编排、全局停止判断和最终案例归档。

```
用 cpu-affinity-optimization 帮我看下当前 MySQL 的绑核配置是否合理
```

随 `app-tuner` 一并安装的专项分析与内部采集子 skill：

| 子 skill | 适用场景 |
|----------|---------|
| `io-optimization` | 磁盘、内存、CPU 等非网络/系统级瓶颈预筛与统一分类 |
| `cpu-affinity-optimization` | 绑核、NUMA、内存绑定、线程均衡与中断冲突优化 |
| `os-optimization` | THP、HugePages、irqbalance、Kernel/sysctl 参数调整 |
| `bios-optimization` | Power Profile、SMT、C-State、NUMA BIOS 配置建议 |
| `network-optimization` | 网卡队列、中断亲和、协议栈调优 |
| `application-config-optimization` | 线程、连接池、缓存参数及大数据/数据库型应用配置调整 |
| `database-workload-analysis` | MySQL/InnoDB 内部状态、锁等待与 AHI 专项诊断（供应用配置按需引用） |
| `ceph-optimization` | Ceph 分布式存储集群配置与瓶颈诊断 |
| `compiler-optimization` | 编译选项、LTO、PGO、AutoFDO 与 AArch64 LSE 评估 |
| `performance-library-selection` | malloc、memcpy、压缩、加密等 AArch64 性能库选型替换 |
| `accelerator-optimization` / `uadk-accelerator-optimization` | HPRE/KAE/UADK 密码与压缩硬件加速卡卸载评估 |
| `vllm-ascend-profiling` | vLLM + 昇腾 NPU 场景 Profiling 采集与报告分析 |
| `hardware-upgrade-analysis` | 更高规格硬件建议和容量边界判断（配套内部盘点工具：`kptools-memory-dimm-inventory`、`kptools-numa-lmbench-bandwidth`、`kptools-htop-all-cpu-meters`） |
| `other-optimization` | 既有 skill 无法覆盖的专项只读分析 |

## 3. 输出

优化完成后，输出目录（如 `output/<scenario-name>/`）下生成完整证据链与交付物（报告字段规范见 [报告模板](report-template.md)，脱敏实测样例可参考 [`examples/app-tuner/mysql-test/`](../../examples/app-tuner/mysql-test/)）：

- `environment-backup/`（`backup_environment.sh` 默认目录名，也可由参数指定，内含 `environment-backup-report.html`）— 环境诊断快照、硬件/BIOS/内核配置备份与还原基线清单
- `final-report.md` — 符合 `report-schema.md` 自检要求的最终结构化优化报告（内含 `restore_result` 环境还原结果等必填字段）
- `candidate_pool.json` / `candidate-skill-summary.md` — 合并后的候选动作池、执行顺序与候选 skill 分析及收益汇总
- `rounds/round_N_summary.json` — 分轮次执行验证记录、原始归档路径与阶段/累计收益数据
- `review-result.json` / `case_archive.json` — 独立 review 结论与可复用案例归档索引（`case_archive.json` 内一并记录 `restore_result` 环境还原核验结果）
