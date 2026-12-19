# CloudWeGo Kitex RPC 框架调优与诊断（microservice 子领域）

CloudWeGo/Kitex Go RPC 框架组件专属能力：证据采集、症状分诊、传输与连接形态调优、Thrift 编解码与传输协议选型、请求路径高频分配削减、版本升级审计与框架热路径静态分析。

- 发布插件：`kpbot-ms-kitex`（Claude Code：`/plugin install kpbot-ms-kitex@kpbot-marketplace`；install.sh：`--plugins kpbot-ms-kitex`）
- 所属领域：[微服务与数据面域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/repo-structure.md)）

## 推荐入口与源码树资产

- 从零做一次组件级分析与诊断：先读源码树文档 [`docs/kitex/WORKFLOW.md`](../../../../docs/kitex/WORKFLOW.md)（未随包安装），按"识别 → 基线 → 证据 → 分诊 → 单变量调优 → 验证/移交"执行；最小 echo demo 见 [`docs/kitex/assets/`](../../../../docs/kitex/assets/README.md)。
- 单点问题（选编解码、选传输协议、调事件循环）：直接调用对应技能，无需走完整流程。
- 共享参考 `references/kitex-demo-and-benchmark.md` 由 `kitex-allocation-hotspot-tuning`、`kitex-thrift-codec-selection`、`kitex-troubleshooting`、`kitex-version-upgrade-audit` 四个成员各带一份相同副本，修改时四处同步。

## 组内与跨插件路由

- 只有现象没有方向 → `kitex-troubleshooting`
- 不知道该采什么证据或火焰图看不懂 Kitex 帧 → `kitex-profiling`
- 加核不涨、系统调用占比高、连接数/fd 异常、复用连接后长尾变差 → `kitex-transport-tuning`
- 每请求分配高、GC 频繁且堆增长快 → 先 `kitex-allocation-hotspot-tuning`，Go 运行时参数层再去 [`golang/`](../golang/DOMAIN.md) 的 `go-runtime-tuning`
- 判断 Thrift 编解码选型 → `kitex-thrift-codec-selection`；判断传输协议与元信息开销 → `kitex-transport-protocol-selection`
- 计划升级或升级后性能回归 → `kitex-version-upgrade-audit`
- 配置层见顶、评估是否值得改框架结构 → `kitex-hot-path-analysis`
- 缓存行争用识别 → `go-cacheline-optimization`（`kpbot-tools-profiling`）；单变量 A/B 验证 → `microservice-ab-testing`（`kpbot-tools-ab-bench`）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`kitex-allocation-hotspot-tuning`](kitex-allocation-hotspot-tuning/SKILL.md) | `kpbot-ms-kitex` | public | 当 Kitex 服务每请求分配偏高、堆增长快或 GC 压力大时使用 |
| [`kitex-hot-path-analysis`](kitex-hot-path-analysis/SKILL.md) | `kpbot-ms-kitex` | public | 当配置层调优见顶、需要判断是否值得改 Kitex 框架结构时使用 |
| [`kitex-profiling`](kitex-profiling/SKILL.md) | `kpbot-ms-kitex` | public | 当 Kitex 服务只有现象没有方向、需要判断瓶颈类别时使用 |
| [`kitex-thrift-codec-selection`](kitex-thrift-codec-selection/SKILL.md) | `kpbot-ms-kitex` | public | 当需要判断 Kitex 是否该启用 frugal、或编解码在火焰图中占比偏高时使用 |
| [`kitex-transport-protocol-selection`](kitex-transport-protocol-selection/SKILL.md) | `kpbot-ms-kitex` | public | 当需要在 Framed、TTHeader、gRPC 之间选型，或评估透传与 ARM64 泛化调用成本时使用 |
| [`kitex-transport-tuning`](kitex-transport-tuning/SKILL.md) | `kpbot-ms-kitex` | public | 当 Kitex 服务出现加核不涨、连接数或 fd 异常增长，或启用复用连接后长尾变差时使用 |
| [`kitex-troubleshooting`](kitex-troubleshooting/SKILL.md) | `kpbot-ms-kitex` | public | 当 Kitex 服务出现慢、抖动、连接异常或内存上涨但原因不明时使用 |
| [`kitex-version-upgrade-audit`](kitex-version-upgrade-audit/SKILL.md) | `kpbot-ms-kitex` | public | 当计划升级 Kitex 或升级后出现行为、性能回归时使用 |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/microservice/kitex/**`
