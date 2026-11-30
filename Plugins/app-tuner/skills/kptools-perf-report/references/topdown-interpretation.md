# Topdown 判定树与阈值

> 方法论参考 `kptools-devkit/references/topdown-guide.md`（鲲鹏 DevKit top-down 指南），
> 本文件是 `kptools-perf-report` 自带的判定规则，不依赖 devkit 运行时。
> 阈值是经验起点，不是硬性结论；报告中必须同时给出原始指标与数据来源。

## 指标来源

从 `kptools-perf-collect` 的 `topdown/` 目录中解析 DevKit top-down 文本树，例如：

```
  Top-down Metrics                        Bound(%)
  Backend Bound                              68.84
  ├── Core Bound                             33.76
  └── Memory Bound                           35.08
      ├── L1 Bound                           21.30
      ├── L2 Bound                            4.99
      ├── L3 Bound                            7.67
      └── Mem Bound                           1.10
```

解析规则：

- 清理树形前缀（`├──`、`└──`、`│` 等）后，按 `名称 + 数值` 提取。
- 只接受已知指标名，避免把普通日志行误判为指标。
- 同时保留 `IPC`、`Cycles`、`Instructions` 作为上下文。
- 每个指标记录 `文件:行号` 证据。

## 判定规则（按优先级）

| 优先级 | 条件 | 判定 | 建议方向 |
|---|---|---|---|
| 1 | `Backend Bound > 60%` | 后端受限 | 继续区分 Memory/Core Bound |
| 2 | `Memory Bound > 30%` | 访存瓶颈 | 缓存局部性、随机访问、预取、数据布局 |
| 3 | `Core Bound > 30%` | 执行单元瓶颈 | 降低指令依赖、提升 ILP、向量化/算法简化 |
| 4 | `Frontend Bound > 15%` | 前端/取指瓶颈 | 缩减代码体积、冷热分离、关注 L1I |
| 5 | `Bad Speculation > 5%` | 分支预测失败 | 分支友好写法、减少不可预测分支 |
| 6 | `Retiring < 20%` | 有效工作比例低 | 先定位停顿来源，再谈算法优化 |
| 7 | `L1 Bound > 20%` | L1 压力 | 减少数据足迹、改善访问模式 |
| 8 | `L3 Bound > 10%` | L3/跨核访问压力 | 检查共享数据、NUMA 亲和 |
| 9 | `Mem Bound > 5%` | 内存带宽/延迟 | 减少内存流量、检查 NUMA |

> 多个条件同时命中时，按上表顺序取第一条作为主要结论，其余作为并列发现。
> `Backend Bound` 与 `Memory/Core Bound` 同时高时，优先给出更具体的子类结论。

## 与其他数据的关系

- topdown 说明“CPU 流水线为什么慢”，不直接说明业务热点；必须结合 `hotspot` 的
  self 占比与 `threads` 的热点线程一起解读。
- topdown 与线程迁移/绑核结论可能互相印证：例如 Memory Bound 高 + 跨 NUMA 迁移多，
  应优先检查 NUMA 亲和。
- 未采集 topdown 或无法解析时，报告章节标 `missing/unparsed`，不得用其他数据代替。

## 置信度

| 情况 | 置信度 |
|---|---|
| manifest 完整，且 topdown/hotspot/线程/磁盘/网络等全部章节均 `ok` | high |
| 任一关键采集项或章节 `failed/skipped/missing/unparsed` | medium |
| manifest 缺失，或 topdown 与 hotspot 都无法解析 | low |
