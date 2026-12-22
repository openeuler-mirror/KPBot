# KPBot 双环自进化性能优化结案报告 (`{{run_id}}`)

## 1. 任务与基线概览
- **运行模式**: `{{mode}}`
- **目标符号与项目**: `{{target_symbol}}` (`{{project_path}}`)
- **硬件环境指纹**: `{{kunpeng_model}}` (`cpu_part={{cpu_part}}`, `isa={{isa}}`)
- **初始父版 → 最终已验收父版**: `{{initial_parent_sha}}` → `{{accepted_parent_sha}}`
- **累计同机 AB/BA 配对净收益**: **`+{{cumulative_gain_pct}}%`**

## 2. 逐轮演化与门控轨迹
| 轮次 | 机制方向 | 裁决结果 | 同机配对净收益 | 已验收 SHA | 关联验证策略卡 |
|---:|---|---|---:|---|---|

## 3. 负结果与被拦截反例台账
- Tier-2 静态反汇编零成本拦截次数与根因摘要
- Tier-3 配对回退反例与触发 3 次失败熔断的方向列表

## 4. 外环策略卡自进化（RSI）交付物
- 通过 `public_only` 零泄漏 + Clean Student 独立复验晋升的策略卡清单
- 待用户确认的 MemoryHub 正反例导出路径
