# kpbot-app-tuner skill 使用指南

## 1. 安装与接入

以 Claude Code 为例（完整安装矩阵与离线打包方式见 [`INSTALL.md`](../../INSTALL.md)）：

```bash
# 1. 克隆仓库
git clone https://gitcode.com/openeuler/KPBot.git

# 2. 按发布包安装 app-tuner 全部 24 个技能及默认随装依赖 kpbot-tools-profiling（全局级或项目级）
bash KPBot/install.sh global claude --plugins app-tuner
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
8u32GB只读场景，部署组网选择远端压测，远端压测方法，请参考/home/s00527847/docs/ 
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

除整个大 skill 编排外，也可以针对单一优化方向直接调用每个 subskill。独立调用时，调用方需要提供该 subskill 所需的证据目录、基线数据和变更边界；subskill 不负责跨阶段编排、全局停止判断和最终案例归档。

```
用 cpu-affinity-optimization 帮我看下当前 MySQL 的绑核配置是否合理
```

可用的子 skill：

| 子 skill | 适用场景 |
|----------|---------|
| `cpu-affinity-optimization` | 绑核、NUMA 配置优化 |
| `os-optimization` | THP、irqbalance、Kernel 参数调整 |
| `bios-optimization` | Power Profile、SMT、C-State、NUMA BIOS 配置建议 |
| `network-optimization` | 网卡、中断、协议栈调优 |
| `application-config-optimization` | 线程、连接池、缓存参数调整 |
| `compiler-optimization` | 编译选项、LTO、PGO 评估 |
| `performance-library-selection` | malloc、memcpy 等性能库替换 |
| `accelerator-optimization` | HPRE/KAE 密码加速卡卸载分析（GPU/NPU 通用计算卡由 vllm-ascend-profiling / hardware-upgrade-analysis 承接） |
| `hardware-upgrade-analysis` | 更高规格硬件建议和容量边界判断 |
| `other-optimization` | 既有 skill 无法覆盖的专项分析 |

## 3. 输出

优化完成后，`output/` 目录下获得：

- `final-report.md` — 结构化优化报告
- `candidate_pool.json` — 候选动作池
- `optimization_summary.json` — 收益汇总
