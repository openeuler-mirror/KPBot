---
name: kptools-vllm-kernel-analysis
description: |
  分析 vLLM 场景下指定线程的内核态占比为什么高：从带调用栈的 perf.data 中按 TID
  过滤目标线程（acl_thread、VLLM::EngineCor、DPCoordinator、Worker、release_thread、
  RT_RECYCLE 等），解析内核叶子函数与调用链，归因到来源（mmap/内存池、syscall、
  eventfd、调度、fd、锁、驱动等），并给出功能说明、高占比原因与下一步；同时结合
  eager/graph 模式与 prefill/decode 阶段解释。
  当用户要求“看内核态占比高的原因、分析 acl_thread/EngineCore 的内核函数、
  区分同核其他线程、按线程看内核热点、判断 eager/graph 下的内核开销”时使用。
  进程/线程用户态热点走 kptools-vllm-thread-hotspots / kptools-perf-collect（同批 PR 交付，
  合入前暂用 kptools-devkit / kptools-proc-collector 承接）；通用 trace 分析走
  kptools-ascend-profiling-analysis。
license: GPL-3.0
compatibility: Linux (aarch64/x86_64)；需要 perf，perf.data 必须用 -g 采集
metadata:
  skill_type: tool_assisted
  category: profiling
  domain: vllm_kernel_attribution
  version: "1.0.0"
---

> **采集契约（只读）**：只读取已有 perf.data，不修改目标进程/系统；输出只写报告目录。

# kptools-vllm-kernel-analysis — 线程级内核态归因

## 解决什么问题

在 vLLM 推理场景中，按核（`perf record -C <cpu> -g`）或按进程采集热点时，一个核上
可能同时出现目标线程、`swapper` 和其他线程。直接看整份报告会把无关线程的 kernel
时间混进来，也说不清“内核函数是谁触发的”。

本 skill 做四件事：

1. **按 TID 过滤**：只分析目标线程自己的样本；
2. **拆内核/用户**：给出每个线程的 kernel% 与 user%；
3. **内核归因**：内核叶子函数 → 类别/功能 → 内核调用链 → 用户态触发者；
4. **解释原因**：结合 eager/graph、prefill/decode 给出高占比假设与下一步。

## 默认线程

```text
vllm  VLLM::EngineCor  VLLM::DPCoordin  VLLM::Worker_DP/TP
acl_thread  release_thread  RT_RECYCLE_<n>
```

匹配做大小写/`::`/`_`/`-` 归一化；`*` 仅支持作为 pattern 后缀。可用 `--threads` 自定义，
或 `--tid` 精确指定（TID 必须存在于样本，否则退出码 3）。

## 工作流

```bash
# 分析一份已采集的 perf.data（默认关注 vLLM 线程）
python3 scripts/kernel_analysis.py ./perf.data -o ./kernel-analysis

# 只看 acl_thread / release_thread
python3 scripts/kernel_analysis.py ./perf.data \
  --threads "acl_thread,release_thread" -o ./kernel-analysis

# 指定 TID（同核抓到其他线程时最精确）
python3 scripts/kernel_analysis.py ./perf.data --tid 718669 -o ./kernel-analysis

# 明确模式/阶段（不传则从 run.txt/meta/header 自动推断）
python3 scripts/kernel_analysis.py ./perf.data \
  --mode graph --phase decode -o ./kernel-analysis

# 用 JSON 补充采集上下文
python3 scripts/kernel_analysis.py ./perf.data \
  --meta ./run-meta.json -o ./kernel-analysis
```

采集侧要求：

```bash
# 按核采集（会同时抓到其他线程，本 skill 后续按 TID 过滤）
perf record -C <cpu> -g -F 999 -o perf.data -- sleep 20
```

## 输出

```text
<out-dir>/
├── report.html
├── report.md
└── report.json
```

报告包含：

| 章节 | 内容 |
|---|---|
| 目标线程与内核占比 | 每线程 samples、kernel%、user%、top kernel、调用链完整度 |
| 主要发现 | kernel% 超阈值、类别超阈值、page-zeroing+workspace、eager/graph 专项 |
| 逐线程分析 | 内核类别表、内核叶子函数 Top、用户态来源、Top 3 调用栈 |
| 模式/阶段解读 | eager/graph、prefill/decode 对内核开销的解释 |
| 数据质量 | 事件、目标线程、未匹配线程、调用链缺失等降级 |

`report.json` 关键字段：

```json
{
  "threads": [
    {
      "comm": "acl_thread", "tid": 718669,
      "kernel_pct": 83.7, "user_pct": 16.3,
      "categories": [{"category": "page_zeroing", "pct_thread": 66.8}],
      "top_kernel": [{
        "symbol": "__pi_clear_page",
        "pct_thread": 66.8, "pct_kernel": 79.8,
        "category": "page_zeroing",
        "origins": [{"label": "runtime_workspace", "symbol": "dm_mem_alloc"}],
        "top_stacks": [{"count": 8152, "stack": ["[k] __pi_clear_page ...", "[u] __mmap ...", "[u] dm_mem_alloc ..."]}]
      }],
      "findings": [{"severity": "high", "metric": "page_zeroing_workspace"}]
    }
  ],
  "context": {"mode": "graph", "phase": "decode"}
}
```

## 典型结论示例

```text
acl_thread 内核态 83.7%（10229/12217）
  匿名大页/页清零 68.7%：__pi_clear_page 66.8%
  用户态来源：__mmap -> dm_mem_alloc -> halMemAlloc
  原因：runtime workspace 每次 alloc/free 都新建 mmap，MAP_POPULATE 触发 2MiB 大页清零
  建议：检查 dm_mem_alloc/dm_mem_free 复用、MAP_POPULATE 必要性、图模式 capture 外动态分配
```

## 降级路径

| 情况 | 行为 |
|---|---|
| perf.data 不存在 / perf 未安装 | 退出码 2 |
| 没有任何目标线程 / 显式 `--tid` 全部无样本 | 退出码 3，打印现场发现的 `comm:tid` |
| 输出路径指向 perf.data/meta（含硬链接）/同名/符号链接 | 退出码 2，拒绝覆盖 |
| perf 输出缺少 dso 字段 | degradation 记录，无法可靠区分内核/用户态，置信度 low |
| 只匹配到部分线程 | 继续分析匹配到的线程，`unmatched_threads`/`degraded` 记录 |
| 事件为 `:u` 或 `exclude_kernel=1` | 警告“事件不含内核样本”，内核占比会为 0/偏低 |
| 没有调用链（只采了叶子） | 解析样本头行的叶子帧并统计 kernel%，用户态来源标 `unknown`（不可判定），提示用 `-g` 重采 |
| 内核模块 DSO（如 `[nvidia]`） | 按内核态计入；DSO 为 `[unknown]`/缺失的样本单列，不计入占比 |
| 未知内核函数 | 归 `other`，展示栈，不编造功能 |
| 模式/阶段未知 | 仍出报告，`context_hypotheses` 提示用 `--mode/--phase` 明确 |

## 口径与限制

- 只分析目标线程的样本；同核 `swapper`/其他线程不会混入该线程的 kernel%。
- `pct_thread` 回答“总样本里占多少”，`pct_kernel` 回答“内核样本里占多少”，两者都看。
- `scheduler`/`eventfd`/`futex` 高可能是等待/同步，不等同于 CPU 计算；需结合线程状态与任务队列。
- 内核叶子函数无法识别时归 `other`，报告保留完整栈供人工判断。
- 不采集、不改配置、不做优化动作；用户态热点走 `kptools-vllm-thread-hotspots`
  （同批 PR 交付；合入前暂用 `kptools-devkit` / `kptools-proc-collector`）。
- 调用链完整度 < 80% 时置信度降为 medium（与 references/kernel-functions.md 一致）。
- x86_64 上已补充 `do_syscall_64`、`clear_page_(rep|orig|erms)`、`sysvec/apic` 等符号；
  其余架构无关类别（调度/锁/fd/分配/网络）两侧通用。
- 输出确定性：同一 perf.data、同一参数重复运行内容一致（路径除外）。

## 依赖

- `perf`（record/report/script）；仅 Python 3 标准库。
- 不 import 其他 skill 的脚本；`kptools-vllm-src-analysis` 的线程清单可作为 `--threads` 输入，
  但没有代码依赖。
- 知识库与判定规则见 [references/kernel-functions.md](references/kernel-functions.md)
  和 [references/method.md](references/method.md)。

## 开发校验

```bash
python3 -m unittest tests.test_kernel_analysis -v
```

mock perf 覆盖：默认 vLLM 线程匹配、同核其他线程过滤、自定义线程/显式 TID、`--pid`、
kernel/user 拆分、page-zeroing + workspace 来源、eventfd/调度类别、eager/graph 模式、
`--meta` 显式 mode/phase、`:u` 事件降级、无调用链（头行叶子）降级、内核模块 DSO、
`pct_thread`/`pct_kernel` 数值、调用链 60% 降级、x86 符号、非 UTF-8 comm、硬链接输出拒绝、
HTML/Markdown/JSON 产物与 report.json 结构断言。
