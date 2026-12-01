# SPE 采样的操作量加权陷阱与聚合方法

## 核心陷阱：SPE ≠ 时间

SPE 按操作量加权——不是时间占比。逐字节循环（每字节 1 次 load）
SPE 样本占 28.7% 但 cycles 时间占比 ≈ 0。**SPE 只用于 miss/branch/TLB
事件定位，时间分布必须用 cycles 采样交叉验证。**

## period 参数选择

```bash
perf record -e arm_spe/period=65536/ -- <bench>
```

默认间隔采出 14GB 数据（20s 负载）——**必须设 period**。period=65536
实测合理（~170MB/20s）。

## 与 arm-spe-analysis 的分工

| 本 skill | arm-spe-analysis |
|---|---|
| 采样后**聚合**（事件统计/按函数 miss 样本计数） | 采集 + **分级判定** |
| 纯 bash 工具层 | 完整工作流 |
| 不做阈值判定 | l1_miss >30%/10%/5% => SEVERE/MODERATE/MILD |
| token 沿用 perf script 事件列（连字符形 branch-miss） | 定义 canonical（内部下划线形 branch_mispred，指同一事件） |

本 skill 的输出是 arm-spe-analysis 分级判定的**数据输入**。
