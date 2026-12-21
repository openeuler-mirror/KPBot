# Nginx 分级性能调优与鲲鹏加速（microservice 子领域）

Nginx 服务从部署基线建立、7 类瓶颈判定树与 PMU/火焰图归因，到环境级（网卡多队列/RSS/IRQ 绑核）、配置级（四场景 nginx.conf 与 TLS 模板）与鲲鹏加速级（KAL/KAE/tcmalloc/xcall）的闭环调优链。

- 发布插件：`kpbot-ms-nginx`（Claude Code：`/plugin install kpbot-ms-nginx@kpbot-marketplace`；install.sh：`--plugins kpbot-ms-nginx`）
- 所属领域：[微服务与数据面域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 组内路由

默认从 `nginx-baseline-setup` 建立 L0 部署基线与单变量循环纪律，再由 `nginx-bottleneck-analysis` 按火焰图/PMU/网卡/TCP 证据分级路由至 `nginx-conf-tuning`（配置级）、`nginx-env-tuning`（环境级）或 `nginx-kunpeng-tuning`（加速级，含 KAL/KAE/tcmalloc/xcall 前置快照与回退门禁）；每级变更后回到基线口径复测。

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`nginx-baseline-setup`](nginx-baseline-setup/SKILL.md) | `kpbot-ms-nginx` | public | Nginx 调优链入口（部署基线） |
| [`nginx-bottleneck-analysis`](nginx-bottleneck-analysis/SKILL.md) | `kpbot-ms-nginx` | public | Nginx 瓶颈分析技能（调优链第二环） |
| [`nginx-conf-tuning`](nginx-conf-tuning/SKILL.md) | `kpbot-ms-nginx` | public | Nginx 性能优化·配置级（调优链第三环之一，通常为分级优化的首选级别） |
| [`nginx-env-tuning`](nginx-env-tuning/SKILL.md) | `kpbot-ms-nginx` | public | Nginx 性能优化·环境级（调优链第三环之一） |
| [`nginx-kunpeng-tuning`](nginx-kunpeng-tuning/SKILL.md) | `kpbot-ms-nginx` | public | Nginx 性能优化·加速级（调优链第三环之一，最高收益也是最高风险级别） |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/microservice/nginx/**`
