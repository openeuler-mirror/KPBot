# vLLM TP 拆分与拓扑迁移（ai-runtime 子领域）

vLLM-Ascend 张量并行（TP）切分可行性测算、跨机到单机 TP+DP 拓扑迁移与去 Ray 化部署、TTFT 打点日志采集解析与 L4-L6 收益验证。

- 发布插件：`kpbot-ai-vllm-tpsplit`（Claude Code：`/plugin install kpbot-ai-vllm-tpsplit@kpbot-marketplace`；install.sh：`--plugins kpbot-ai-vllm-tpsplit`）
- 所属领域：[AI 运行时域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`kptools-tpsplit-check`](kptools-tpsplit-check/SKILL.md) | `kpbot-ai-vllm-tpsplit` | public | 根据线上 vLLM-Ascend 部署的实测显存数据，测算「当前 TP 能否在单卡显存约束下继续切分成更多 DP」，并生成可行性分析报告（Markdown） |
| [`kptools-tpsplit-log-analysis`](kptools-tpsplit-log-analysis/SKILL.md) | `kpbot-ai-vllm-tpsplit` | public | 解析本地 TTFT 打点日志（一次压测一套 4 份）生成 TTFT breakdown Excel（毫秒）+ 文字结论，并按 ttft_table.csv 契约导出供下游收益对比消费 |
| [`kptools-tpsplit-log-collector`](kptools-tpsplit-log-collector/SKILL.md) | `kpbot-ai-vllm-tpsplit` | public | 从远端 P/D/proxy/压测端宿主机定位、校验、暂存并回传 TTFT 打点日志（一次压测一套 4 份：P prefill.log（多 P 每台一份）/ D decode.log / proxy load_balance.log / 压测… |
| [`kptools-tpsplit-log-trace`](kptools-tpsplit-log-trace/SKILL.md) | `kpbot-ai-vllm-tpsplit` | public | 把 TTFT breakdown 打点 patch 部署到远端 vLLM Ascend 容器（PD 分离）并校验生效 |
| [`kptools-tpsplit-optimization`](kptools-tpsplit-optimization/SKILL.md) | `kpbot-ai-vllm-tpsplit` | public | TP 拆分、TP size 变更、张量并行度调整、单机 TP 闭环、去 Ray 化、显式 DP 组网（rpc-port 16600）、单机双实例 9000/9001 分流：连接远端把跨机 TP32+Ray Prefill 迁移为新 TP s… |
| [`kptools-tpsplit-optimization-verify`](kptools-tpsplit-optimization-verify/SKILL.md) | `kpbot-ai-vllm-tpsplit` | public | TP 拆分 / TP 拓扑迁移部署完成后的交付验证（L4-L6）：L4 功能测试（正确性 / max-model-len 边界 / 解析器）、L5 性能对比（Prefill 吞吐 / TTFT / KV 传输带宽，对比部署时停服前归档的旧基… |
| [`kptools-tpsplit-report`](kptools-tpsplit-report/SKILL.md) | `kpbot-ai-vllm-tpsplit` | public | 分析 TP 拆分（tpsplit）前后两套 TTFT 分阶段表格与打点日志，生成收益分析对比报告（Markdown + HTML），明确收益点并给出三级证据链（claim → 表格分位数 → 原始日志行） |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/ai-runtime/vllm-tpsplit/**`
