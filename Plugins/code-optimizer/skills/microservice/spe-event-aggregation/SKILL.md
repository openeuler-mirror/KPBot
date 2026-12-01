---
name: spe-event-aggregation
description: >
  工作场景：ARM SPE（Statistical Profiling Extension）采样后的离线事件聚合
  分析——把 perf script 输出的事件流按类型统计、按函数聚合 miss 样本计数。
  适用于：l1d-miss/llc-miss/tlb-miss/branch-miss 定位、微架构瓶颈确认、
  优化后 miss 样本分布前后对照。覆盖：事件类型全集统计、按函数聚合 TopN、
  用户态过滤（排除内核采样）、进程自动探测。不适用：SPE 采集本身（用
  perf record -e arm_spe）；时间分布分析（SPE 按操作量加权 ≠ 时间占比，
  需 cycles 采样交叉验证）；微架构阈值分级（由 arm-spe-analysis skill 承载）。
---

# spe-event-aggregation — ARM SPE 采样事件聚合

SPE 采样后的事件流是按操作量加权的（不是时间占比）——逐字节循环的
样本数虚高数十倍，但时间占比可能接近零。本 skill 做的是**聚合**，
时间结论必须用 cycles 采样交叉验证。

## 工作流程

```
perf record -e arm_spe/period=65536/ -- <bench>
  → perf script > spe.txt
  → bash scripts/spe_aggr.sh spe.txt [进程名] [topN]
  → 输出：事件类型统计 + 按函数 miss 样本计数 TopN + 全事件 Top 函数
```

## 可执行入口

```bash
# 基本用法（自动探测样本最多的 comm）
bash scripts/spe_aggr.sh spe.txt

# 指定进程名 + Top 20
bash scripts/spe_aggr.sh spe.txt mybench 20

# 只指定 topN（进程自动探测）
bash scripts/spe_aggr.sh spe.txt 15
```

## 输出契约

- **stdout**：
  1. 事件类型全集统计（tlb-access/memory/l1d-access/l1d-miss/llc-access/
     llc-miss/branch-miss/tlb-miss 等，token 沿用 perf script 事件列的连字符
     形态如 branch-miss；`arm-spe-analysis` 内部变量用下划线形如
     branch_mispred，两者指同一事件）
  2. l1d-miss / llc-miss / tlb-miss / branch-miss 按函数样本计数 TopN
     （用户态，过滤 [kernel.kallsyms]；样本计数按 SPE 操作量加权，不是比率）
  3. 全事件类型下样本最多的用户态函数 TopN
- **退出码**：`0` 成功；`1` 无有效样本（目标进程零样本行/无可解析事件
  token）；`2` 参数错误（缺参数/输入文件不存在/topN 非正整数）

## 成功、失败与 blocked

- 成功 = 至少解析出目标进程的事件统计
- 失败（exit 1）= 无有效样本：目标进程零样本行（comm 精确匹配）/ 样本行无
  可解析事件 token
- 参数错误（exit 2）= 缺参数 / 输入文件不存在 / topN 非正整数
- blocked = 无外部依赖（纯 bash + awk）

## 约束

- 只读操作：不修改输入文件
- **SPE 按操作量加权 ≠ 时间占比**——逐字节循环的样本虚高数十倍，时间
  分布必须用 cycles 采样交叉验证
- 采样间隔必须设 period（`arm_spe/period=65536/`）——默认间隔 20s 产出
  ~14GB 数据
- 阈值分级不在本 skill——交给 `arm-spe-analysis` 的 canonical 体系
  （l1_miss >30%/10%/5% => SEVERE/MODERATE/MILD）

## 和同类 skill 的分界

- **arm-spe-analysis**：SPE 采集与分级判定的完整工作流——本 skill 是
  采样后的**聚合工具层**，分级判定不在本 skill 范围
- 交替 A/B 对照（`alternating-ab-protocol`）：回答"优化有没有效果"；
  本 skill 回答"miss 集中在哪个函数"

## 错误处理

| 现象 | 原因与处理 |
|------|-----------|
| exit 2 | 参数错误：路径错误/缺参数/topN 非正整数 |
| exit 1 + "无属于进程的样本行" | 进程名与 comm 字段不匹配（精确匹配，不做前缀）——确认 -p 进程名 |
| exit 1 + "无可解析的事件 token" | 输入不是 `perf script` 输出（如误用 `perf report`）或事件列缺失 |
| 函数名显示 [kernel.kallsyms] | 内核态采样——本 skill 自动过滤，输出仅用户态 |

## 参考资料

- [aggregation-guide.md](references/aggregation-guide.md) — SPE 采样的
  操作量加权陷阱、period 参数选择、与 arm-spe-analysis 的分工
- [scripts/README.md](scripts/README.md) — 脚本用法与退出码契约
