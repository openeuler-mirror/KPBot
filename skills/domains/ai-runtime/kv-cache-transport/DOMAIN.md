# KV Cache 传输与 Mooncake 分析（ai-runtime 子领域）

Mooncake KV 传输层 C++ 源码打点编译与容器部署，以及 KV Cache 传输压测矩阵、RoCE 报文特征、速率剖面、并发弹性、应用层结构、四源总量对账与 HTML 报告构建。

- 发布插件：`kpbot-ai-kv-cache`（Claude Code：`/plugin install kpbot-ai-kv-cache@kpbot-marketplace`；install.sh：`--plugins kpbot-ai-kv-cache`）
- 所属领域：[AI 运行时域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`kptools-kvc-bench-matrix`](kptools-kvc-bench-matrix/SKILL.md) | `kpbot-ai-kv-cache` | public | 执行 KVC 传输特征压测矩阵（输入长度档 × 并发档 × 发送模式 × 场景开关），逐请求记录 t0/ttft epoch 与 usage 实测 token 数，与 RoCE 计数器采集窗口联动启停 |
| [`kptools-kvc-concurrency-analyzer`](kptools-kvc-concurrency-analyzer/SKILL.md) | `kpbot-ai-kv-cache` | public | KVC 传输并发弹性分析：在多并发档 get 打点序列上验证"单条耗时 = 传输量 ÷ 有效带宽 + 固定项"仿射两段式管道，由脚本拟合各档斜率带宽/固定项/每 key 斜率并检验跨档重合， 计算聚合吞吐曲线、隐含在传流数（= 聚合 ÷ 单… |
| [`kptools-kvc-crosscheck-analyzer`](kptools-kvc-crosscheck-analyzer/SKILL.md) | `kpbot-ai-kv-cache` | public | KVC 传输总量跨源对账：RoCE 实收 vs P/D offload 双写 vs mooncake master 记账 vs 池 ΔMem/ΔKeys 四源交叉，产出每传输段量级区间（下界/上界）、排除法判定、线上放大倍数及基数口径修正 |
| [`kptools-kvc-packet-size-analyzer`](kptools-kvc-packet-size-analyzer/SKILL.md) | `kpbot-ai-kv-cache` | public | 分析 RoCE chip 计数器差分得出 KVC 报文特征：每方向平均报文大小（Δbytes/Δpackets）、 MTU 净荷拟合、RX 满帧混合比、PFC 帧增量、错包校验、TX/RX 窗口总量对账，全部差分与 拟合计算由 script… |
| [`kptools-kvc-rate-profile-analyzer`](kptools-kvc-rate-profile-analyzer/SKILL.md) | `kpbot-ai-kv-cache` | public | 分析 KVC 传输速率时间线与带宽利用率：时间平均 vs 峰值样本双口径（峰值必标采样下界）、0.2s 桶速率剖面、突发窗口检测与 bench epoch 请求归属、链路利用率（口径必声明）、聚合封顶点定位与判别据 |
| [`kptools-kvc-report-builder`](kptools-kvc-report-builder/SKILL.md) | `kpbot-ai-kv-cache` | public | 生成并填充 KVC 特征测试 HTML 报告：骨架生成（结论卡片 card/kpi/src/note 样式系统 + nav + 修订记录区）与证据链规范化落卡（每个数字配原始数据路径或章节锚、口径注模板、交叉引用、修订记录同步），含每次改动… |
| [`kptools-kvc-structure-analyzer`](kptools-kvc-structure-analyzer/SKILL.md) | `kpbot-ai-kv-cache` | public | 从引擎打点还原 KV 传输应用层结构：get→key→token 层级、nkeys 分布与 get_token_len 全量性、 每 token 字节数与两栈口径、rank 等量对账（MLA 复制 vs TP 分片判定）、block 对账闭… |
| [`kptools-mooncake-instrumentation`](kptools-mooncake-instrumentation/SKILL.md) | `kpbot-ai-kv-cache` | public | 给 Mooncake KV 传输层（mooncake-store 客户端 C++ 源码）打点并在目标容器内编译成 .so： 探测容器现役版本 → 按版本拉取源码 → 应用 [MKT_TTF]/[MKT_FINE]（get 链）与 [MKT_… |
| [`kptools-mooncake-log-trace`](kptools-mooncake-log-trace/SKILL.md) | `kpbot-ai-kv-cache` | public | 把已编译好的带 MKT 打点 Mooncake .so 部署替换到远端 vLLM 容器并校验生效：产物预检 （MKT 串 + sha256 清单双重门禁）→ 定位容器内现役 .so → 备份 → docker cp 替换 → 回读校验 →… |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/ai-runtime/kv-cache-transport/**`
