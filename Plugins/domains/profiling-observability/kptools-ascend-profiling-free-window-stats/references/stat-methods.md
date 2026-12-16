# Free 窗口统计方法（T5-12）

## 1. 输入与分组

- 窗口优先来自 `--free-windows-json`（T5-4 输出含 `free_class`，或 T5-0 窗口）。
- 五分类：`dispatch/comm/h2d/aicpu/else`；兼容中文标签（下发/通信/H2D/AICPU/else）。
- 缺 `free_class` → `unlabeled`，不推断、不计入五分类结论。

## 2. 分位数与描述统计

```
p(q) = 线性插值：pos=(n-1)*q, lo=floor(pos), hi=ceil(pos)
CV = std / mean
```

输出 p25/p50/p75/p90/p95/p99/max/min/mean/std/CV；空集全 0。

## 3. 直方图

- 默认 log10 等距分箱，`bins=12`；
- `min==max` 时退化为单箱；
- 每箱输出 `lo_us/hi_us/count/pct`，count 总和 = n。

## 4. Pareto 与 Gini

```
Top-K 占比 = 前 K 个最大 duration 之和 / 总时长
Gini = 2*Σ(i*x_i)/(n*Σx) - (n+1)/n   (x 升序, i 从 1 开始)
```

## 5. 周期（ACF）

- 对每个 `(free_class, step)` 的 duration 序列（按 start 排序）做去均值 ACF：
  `r(k)=Σ(x_i-μ)(x_{i+k}-μ)/(n·σ²)`；
- `lag ≤ min(--max-lag, n/2)`；**不跨 step 拼接**，因此 step 边界不会被误报为周期；
- 显著性阈值 `max(0.2, 2/sqrt(n))`；输出 Top-3 lag/acf 及 significant 标记；
- n < 8 的序列跳过。

## 6. 聚类

- 对 log10(duration) 做确定性 1D k-means：
  - `k = min(--clusters, 不同取值数)`；
  - 初始中心取排序后的 (i+0.5)/k 分位；迭代至中心变化 <1e-9 或 50 次；
  - 输出每簇 count/pct/min/max/mean/center_log10，按中心升序。

## 7. 空/单窗口

- 0 窗口：`statistics` 空、high finding；
- 1 窗口：分位=原值，周期跳过，聚类单簇，low finding。

## 8. 真实数据（Qwen3-30B，T5-4 标签）

- 3447 窗口，24.505ms；p50/p95/p99 = 0.70/3.26/109.33µs；max 2371.92µs。
- Top-10 占 48.36%、Top-50 占 83.27%，Gini 0.9376。
- 五分类：下发 75.12%、通信 1.49%、AICPU 7.89%、else 15.51%。
- 3 簇：0.02–0.05µs（35.5%）、0.37–0.98µs（61.9%）、长尾（2.6%）。
- dispatch 类在 step 内出现 lag≈11 的 ACF 峰（0.25–0.28），可作为周期性参考；
  comm/AICPU 无明显峰。

## 9. 非目标

- 不做五类归因/占比解释（T5-4）。
- 不做空白 Free 细分（T5-6）、通信/H2D/下发/AICPU 专项。
- 不做两份 trace 对比（compare-hub）。
