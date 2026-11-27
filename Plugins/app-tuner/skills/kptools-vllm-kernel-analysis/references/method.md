# 分析方法与口径

## 输入

- `perf.data`：`perf record -g`（必须带调用栈），通常是按核采集（`-C <cpu>`）或按进程采集。
- 可选 `--meta <file>`：JSON/文本，提供 `mode`、`phase`、`args`、`cmdline`。
- 可选 `--mode eager|graph`、`--phase prefill|decode|mixed`：覆盖自动推断。
- 自动读取 perf.data 同目录的 `run.txt`、`cmdline`、`cmdline.txt`、`meta.json`、
  `run_meta.json`、`manifest.json` 作为模式/阶段线索。
- `--meta` 提供 JSON 时，合法枚举 `mode`/`phase` 优先于文本关键词推断。

## 线程发现与过滤

1. `perf script -i perf.data -F comm,pid,tid` 得到 comm→TID（逐行流式解析；perf 的
   输出布局是 comm 在前、pid/tid 合并为 `pid/tid` 单 token）。
2. 按 `--threads` 归一化匹配（大小写、`::`、`_`、`-` 等价；`*` 前缀通配）。
3. 对每个 TID 执行 `perf script -i perf.data --tid <tid> -F comm,tid,ip,sym,dso`。
4. 只统计该 TID 的样本；同核 `swapper`/其他线程不进入该线程的内核占比。
5. 旧版 perf 不支持 `--tid` 时，回退为读取全部样本，并按每块头部中的 TID 字段过滤
   （TID 按独立 token 匹配，不假设它是最后一个字段）。
6. 显式 `--tid` 以“是否有样本”为准：全部 TID 都没有样本时退出码 3。

## 样本解析

一个样本块：

真实 `perf script -F comm,tid,ip,sym,dso` 的样本块形如：

```text
<comm> <tid> <ip> <symbol> (<dso>)
    <ip> <symbol> (<dso>)
    <ip> <symbol> (<dso>)       # caller
    ...
```

第一行是样本头（TID 是其中一个字段，不保证在末尾）；后续行是调用链帧。
若 perf 输出缺少 dso 字段，无法可靠区分内核/用户态，报告会写 degradation 并降置信度。

- 第一帧是叶子；`dso` 含 `kernel.kallsyms` 判为内核样本。
- 内核叶子计数 → 内核函数 Top。
- 从叶子向下直到第一个非内核帧：内核调用链；第一个有意义的用户帧（优先 runtime/算子库，而不是 libc wrapper）作为用户态来源。
- 保留 Top 3 完整栈，供人工核对。

## 指标

| 指标 | 定义 |
|---|---|
| `total_samples` | 目标线程全部样本 |
| `kernel_samples` | 叶子为内核的样本 |
| `kernel_pct` | `kernel_samples / total_samples` |
| `pct_thread`（叶子/类别） | `count / total_samples`，回答“总开销里占多少” |
| `pct_kernel`（叶子/类别） | `count / kernel_samples`，回答“内核时间里谁最大” |
| `callchain_ratio` | 带调用链的内核样本 / 内核样本 |

## 归因优先级

1. 叶子函数 → 类别（`references/kernel-functions.md`）。
2. 内核调用链 → 具体路径（如 `__pi_clear_page ← ... ← do_mm_populate ← mmap`）。
3. 用户帧 → 触发者（`dm_mem_alloc`、`Nnopbase...`、`eventfd_write`、`read/write` 等）。
4. 模式/阶段 → 解释权重：eager 更可能放大 syscall/分配；graph 稳态应更少。

## 阈值

- `--kernel-threshold`（默认 20%）：线程内核占比超过则给 finding。
- `--category-threshold`（默认 10%）：类别占线程样本超过则给 finding。
- Top N 默认 10。

阈值只是起点；报告必须附原始计数、占比、来源与栈。

## 降级

降级矩阵以 [SKILL.md](../SKILL.md) 的「降级路径」表为唯一权威来源，本节不再重复维护。

## 边界

- 只分析已有 perf.data，不采集、不改配置、不做优化动作。
- 不把内核等待直接等同于 CPU 计算：`scheduler`/`eventfd`/`futex` 高可能是等待/同步。
- 不跨线程合并内核占比；需要整体画像时分别看每个线程。
- 结论必须带栈/文件证据；无法归因时明确标 `other`/`unknown`。
