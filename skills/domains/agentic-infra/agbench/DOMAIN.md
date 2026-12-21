# Agent 负载会话轨迹回放压测协议（agbench）（agentic-infra 子领域）

CodeClash、GAIA、GenArtist、PaperQA、PinchBench、SWE-bench、TerminalBench、ToolBench、UniVA、VitaBench 与 WebArena 共 11 套 Agent 会话轨迹在 AgentENV / E2B / Docker 三后端上的 continuous 与 pause-resume 回放及内存超分压测协议。

- 发布插件：`kpbot-agentic-agbench`（Claude Code：`/plugin install kpbot-agentic-agbench@kpbot-marketplace`；install.sh：`--plugins kpbot-agentic-agbench`）
- 所属领域：[Agentic Infra 域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`benchmark-codeclash-protocol`](benchmark-codeclash-protocol/SKILL.md) | `kpbot-agentic-agbench` | public | CodeClash benchmark（agbench 5 case 会话轨迹）的 Agent 负载回放压测协议：准备 codeclash 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做… |
| [`benchmark-gaia-protocol`](benchmark-gaia-protocol/SKILL.md) | `kpbot-agentic-agbench` | public | GAIA benchmark（agbench 6 case 会话轨迹）的 Agent 负载回放压测协议：准备 gaia 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做 continuou… |
| [`benchmark-genartist-protocol`](benchmark-genartist-protocol/SKILL.md) | `kpbot-agentic-agbench` | public | GenArtist benchmark（agbench 13 case 会话轨迹）的 Agent 负载回放压测协议：准备 genartist 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上… |
| [`benchmark-paperqa-protocol`](benchmark-paperqa-protocol/SKILL.md) | `kpbot-agentic-agbench` | public | PaperQA benchmark（agbench 6 case 会话轨迹）的 Agent 负载回放压测协议：准备 paperqa 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做 con… |
| [`benchmark-pinchbench-protocol`](benchmark-pinchbench-protocol/SKILL.md) | `kpbot-agentic-agbench` | public | PinchBench benchmark（agbench 3 case 会话轨迹）的 Agent 负载回放压测协议：准备 pinchbench 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端… |
| [`benchmark-swebench-protocol`](benchmark-swebench-protocol/SKILL.md) | `kpbot-agentic-agbench` | public | SWE-bench benchmark（agbench 3 case 会话轨迹）的 Agent 负载回放压测协议：准备 swebench 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做… |
| [`benchmark-terminalbench-protocol`](benchmark-terminalbench-protocol/SKILL.md) | `kpbot-agentic-agbench` | public | TerminalBench benchmark（agbench 4 case 会话轨迹）的 Agent 负载回放压测协议：准备 terminalbench 轨迹子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docke… |
| [`benchmark-toolbench-protocol`](benchmark-toolbench-protocol/SKILL.md) | `kpbot-agentic-agbench` | public | ToolBench benchmark（agbench 3 case 会话轨迹）的 Agent 负载回放压测协议：准备 toolbench 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做… |
| [`benchmark-univa-protocol`](benchmark-univa-protocol/SKILL.md) | `kpbot-agentic-agbench` | public | UniVA benchmark（agbench 6 case 会话轨迹）的 Agent 负载回放压测协议：准备 univa 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做 continu… |
| [`benchmark-vitabench-protocol`](benchmark-vitabench-protocol/SKILL.md) | `kpbot-agentic-agbench` | public | VitaBench benchmark（agbench 4 case 会话轨迹）的 Agent 负载回放压测协议：准备 vitabench 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做… |
| [`benchmark-webarena-protocol`](benchmark-webarena-protocol/SKILL.md) | `kpbot-agentic-agbench` | public | WebArena benchmark（agbench 4 case 会话轨迹）的 Agent 负载回放压测协议：准备 webarena 轨迹 子集、构建逐 case 镜像、在 AgentENV/E2B 自托管栈/docker 三后端上做 c… |
<!-- END GENERATED:members -->

## 子领域说明

面向真实 Agent 会话轨迹的标准化回放压测协议集合：覆盖软件工程、网页操作、工具调用、科研问答与多模态创作等 11 套基准子集，在 AgentENV、E2B 自托管栈与 Docker 三类沙箱后端上统一定义轨迹导入、逐 case 镜像构建、continuous 与 pause-resume 回放、1:n 内存超分以及沙箱时延与宿主资源观测口径。

### Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/agentic-infra/agbench/**`
