# `kpbot-adaptive-optimizer`

鲲鹏资产感知动态工作流合成与性能优化探索编排器（Adaptive Skill Composer）。

- **详细架构与设计文档**：[DESIGN.md](DESIGN.md)
- **工作流主入口 Skill**：[SKILL.md](../../skills/workflows/kpbot-adaptive-optimizer/SKILL.md)
- **场景路由与人工摆渡契约**：[scenarios-and-relay-spec.md](../../skills/workflows/kpbot-adaptive-optimizer/references/scenarios-and-relay-spec.md)
- **核心编排 CLI**：[adaptive_ctl.py](../../skills/workflows/kpbot-adaptive-optimizer/scripts/adaptive_ctl.py)

## 适用场景

当性能调优面临**部分信息缺失**或**环境物理隔离**时，自动盘点 6 维资产（源码 / 编译 / 二进制 / 运行环境 / 观测数据 / 压测基准）的**三态可达性**（`direct` / `manual_relay` / `absent`），从 KPBot 能力索引中动态组合可执行 skills，生成专属工作流 DAG：

1. **S1（离线火焰图 + Top-Down）**：纯离线微架构/热点归因 + 调优清单 + 最小补采单。
2. **S2（只有源码，无运行环境）**：静态白盒分析 + 补丁生成 + 反汇编/对抗评审验证。
3. **S3（有运行环境，无源码）**：黑盒实时采集 + 二进制取证 + 系统/配置调优闭环。
4. **S4（有源码 + 运行环境，无编译环境）**：白盒诊断 + **A 轨当场调参闭环 / B 轨待编译源码补丁包**双轨交付。
5. **S5（三者齐全但物理隔离）**：按环境边界自动切段 + 标准化人工摆渡包（`handoff/` ↔ `inbox/`）+ 跨会话断点续传。

## 安装

> 完整跨平台安装方式（含 AI Install-Agent、Windows、离线 `.tgz` 与存量插件合并）见仓库根 [`INSTALL.md`](../../INSTALL.md)。`kpbot-adaptive-optimizer` 支持 `claude` / `opencode` / `codex` / `dsh`，安装时会自动随装其核心工具依赖闭包（`kpbot-tools-ab-bench`、`kpbot-tools-microarch`、`kpbot-tools-opt-discipline`、`kpbot-tools-profiling`、`kpbot-tools-sysperf`）。

```bash
# 方式一：本地源码脚本按需安装到目标项目（可替换为 opencode / codex / dsh，按需叠加业务子领域插件）
bash /path/to/KPBot/install.sh project claude /path/to/your-project --plugins kpbot-adaptive-optimizer

# 方式二：通过 kpbot CLI 安装
kpbot install project claude /path/to/your-project --plugins kpbot-adaptive-optimizer

# 方式三：Claude Code 原生 Marketplace 安装
claude plugins marketplace add https://gitcode.com/openeuler/KPBot.git
claude plugins install kpbot-adaptive-optimizer@kpbot-marketplace
```

## 典型用法：已知业务热点但不知道根因时如何启动 Agent

当你**已经知道业务中的某个模块/接口/函数存在热点，但不清楚导致热点的真正原因**时，完全可以直接启动 `kpbot-adaptive-optimizer`——你已经帮 Agent 把范围收敛到了具体热点，Agent 不会盲改代码，而是按 **「先实证归因 → 提出可证伪假设 → 改动验证 → 证伪即回退换方向」** 的纪律推进。

### 1. 不同资产条件下的能力边界

| 当前可提供的条件 | Agent 能做到什么 | 自动匹配路径 |
|---|---|---|
| **已知热点 + 有运行环境/压测（+ 源码）** | **全自动查根因 + 动手优化 + 实测验收**：用 `perf`/Top-Down/火焰图/ARM SPE 将热点归因到具体微架构或代码根因（访存/NUMA/伪共享/锁竞争/小对象分配/未向量化/分支误预测等），再改码或调参并做 AB/BA 验收，无效改动自动回退换方向 | 全直连走 `S0`（或委托 `kpbot-code-optimizer`）；环境隔离走 `S5` 人工摆渡 |
| **已知热点 + 有运行环境 + 有源码，但无编译环境** | **白盒查清根因 + 双轨交付**：实机采集映射到源码行定位真实根因；**A 轨**当场调整运行时/系统/配置参数并实测验证，**B 轨**输出待外部编译的精准源码补丁包 | `S4` 双轨模式 |
| **已知热点 + 只有离线火焰图/Top-Down 报告** | **纯离线热点与微架构归因**：自动过滤火焰图根栈噪声、解析 Top-Down 瓶颈象限、输出分层优化清单与 1~2 条最小补采命令单 | `S1` 离线分析 |
| **已知热点 + 只有源码（无实机/无压测）** | **静态归因 + 补丁草案 + 最小补采单**：基于控制流、数据结构、锁竞争与编译选项排查性能反模式，并强制挂载 `adversarial-review` 反方质询；所有未实测结论标为 `L3_INFERRED`，并反推最小采集命令 | `S2` 仅源码模式 |
| **已知热点 + 只有运行环境（无源码）** | **黑盒采集 + 二进制/运行库取证 + 系统调优**：识别动态库版本差距、CPU/NUMA/调度与运行时参数瓶颈，在运行机闭环验证 | `S3` 黑盒调优 |

> **关键原则**：如果完全没有运行环境和数据，Agent 只能从代码机理收敛出 Top 2~3 个最可能假设，**无法保证一定命中真实的硬件瓶颈**；只要能提供哪怕一次只读采集（如一条 `perf stat -d` / 火焰图，或允许走 `S5` 人工摆渡），Agent 就能靠实证数据快速排除错误假设，并将结论置信度从 `L3_INFERRED` 提升到 `L1_MEASURED`。

### 2. 启动时只需提供的 3 项最小输入

你**不需要**事先猜出根因，只需在首条提示词里交代清楚以下 3 件事：

1. **热点锚点**：出问题的业务接口、模块路径、热函数名，或一段可观测现象（例如“下单接口 `ParseOrder` CPU 占比高 / P99 延迟抖动”）。
2. **手头有什么、缺什么**：源码、编译环境、运行环境、离线报告、压测命令各自是**直连（`direct`）**、**隔离需摆渡（`manual_relay`）**还是**缺失（`absent`）**。
3. **正确性与指标红线**：怎么确认没改错（单测/回归校验方式），以及关注什么核心指标（延迟 / 吞吐 / CPU 占用）。

### 3. 直接可复制的启动提示词模板

```text
请用 kpbot-adaptive-optimizer 帮我定位并优化 <业务模块/接口/热函数名> 的性能热点。
目前我只知道这里存在热点，不清楚具体根因，请你先做归因分析再给出/实施优化方案。

当前条件：
- 热点锚点与现象：<例如：ParseOrder CPU 占比高 / P99 抖动，或附上火焰图路径>
- 源码：<本地路径 / 隔离区 / 无>
- 运行环境：<本机 / SSH 地址 / 隔离区需摆渡 / 无>
- 编译环境：<本机 / 隔离区需摆渡 / 无>
- 已有观测数据：<火焰图 SVG、folded、perf stat/Top-Down CSV 路径 / 暂无>
- 复现与验证红线：<压测命令、单测命令及关注指标 / 暂无>
- 交互模式：先用 interactive（查清原因后和我确认方案，再决定是否切 guided-pipeline 自动推进）
```

## 其他常见场景提示词示例

- **S1（仅有离线火焰图与 Top-Down）**：
  ```text
  请用 kpbot-adaptive-optimizer（guided-pipeline 模式）分析 ./flamegraph.svg、./perf_stat.txt 和 ./topdown.csv。
  当前无源码、无运行环境、无编译环境，请输出热点与微架构瓶颈归因、按优先级排序的调优建议，以及下一步最小补采命令单。
  ```
- **S4（有源码 + 运行环境，无编译环境）**：
  ```text
  请用 kpbot-adaptive-optimizer（interactive 模式）排查 ./src 中的热路径问题。
  本机可直接运行压测 `./bench.sh` 并执行 `perf`，但没有编译环境（build=absent）。
  请走 S4 双轨：A 轨验证运行参数与系统调优收益，B 轨输出可交给 CI 编译的源码补丁与验证说明。
  ```
- **S5（源码、编译机、运行机物理隔离）**：
  ```text
  请用 kpbot-adaptive-optimizer（guided-pipeline 模式）推进跨区优化：
  源码在本机（direct），编译机在 build_zone（manual_relay），压测运行机在 runtime_zone（manual_relay）。
  请按环境边界生成人工摆渡包（handoff/），我执行完把产物放回 inbox/ 后你再验真并继续下游分析。
  ```

## 双交互模式与运行期动态调整

- **`interactive`**：每个 Phase 结束后暂停，汇报黑板证据、置信度与假设，由用户确认或微调方向后再继续（推荐在**根因不明**的初期探索阶段使用）。
- **`guided-pipeline`**：开局确认一次动态 DAG 后连续自动推进所有 `direct` 节点，仅在人工摆渡点（`RELAY_WAIT`）或重大发现重规划点（`REPLAN_GATE`）暂停。
- **中途切换与增量重规划**：探索过程中如果已明确方向，可随时要求 Agent 执行 `switch-mode` 从 `interactive` 切到 `guided-pipeline`；如果中途新拿到了源码、补采了火焰图或发现了特定领域瓶颈（如 RocksDB / Protobuf / DPDK），执行 `replan` 即可在保留已有黑板证据的前提下动态扩展 DAG。
- **跨会话断点续传**：所有会话状态、动态 DAG、证据黑板与摆渡校验台账均持久化在 `.kpbot/adaptive/<run_id>/`，跨天或跨区摆渡后新开会话只需告知 `<run_dir>` 即可无损续跑。

## 命令行快速参考

编排器底层通过 [`adaptive_ctl.py`](../../skills/workflows/kpbot-adaptive-optimizer/scripts/adaptive_ctl.py) 维护确定性状态机与账本（通常由 Agent 自动调用，也可人工直接查看或触发）：

```bash
CTL="skills/workflows/kpbot-adaptive-optimizer/scripts/adaptive_ctl.py"

# 1. 初始化资产画像与会话（可叠加 --offline-files）
python3 "$CTL" init --workdir . --mode interactive --problem "定位并优化 ParseOrder 热点" \
  --source direct --build absent --binary direct --runtime direct --telemetry direct --benchmark direct

# 2. 合成动态工作流 DAG、生成交互式拓扑图并确认启动
python3 "$CTL" plan --run-dir .kpbot/adaptive/<run_id>
python3 "$CTL" render-html --run-dir .kpbot/adaptive/<run_id>
python3 "$CTL" confirm --run-dir .kpbot/adaptive/<run_id>

# 3. 推进执行 / 离线解析 / 跨区摆渡 / 中途重规划 / 收口交付
python3 "$CTL" next --run-dir .kpbot/adaptive/<run_id>
python3 "$CTL" analyze-offline --run-dir .kpbot/adaptive/<run_id> --update-manifest   # 仅 S1/含离线报告时
python3 "$CTL" relay-pack --run-dir .kpbot/adaptive/<run_id> --checkpoint-id <cp_id> # 仅含 manual_relay 时
python3 "$CTL" relay-ingest --run-dir .kpbot/adaptive/<run_id> --checkpoint-id <cp_id>
python3 "$CTL" switch-mode --run-dir .kpbot/adaptive/<run_id> --mode guided-pipeline
python3 "$CTL" replan --run-dir .kpbot/adaptive/<run_id> --set-asset build=direct
python3 "$CTL" deliver --run-dir .kpbot/adaptive/<run_id>
```

