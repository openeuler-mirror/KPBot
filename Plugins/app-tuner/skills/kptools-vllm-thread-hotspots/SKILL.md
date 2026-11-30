---
name: kptools-vllm-thread-hotspots
description: |
  从带调用栈的 perf.data 中提取 vLLM 关键线程的热点，输出两份扁平 txt 报告：
  热点函数（--sort symbol）和热点库（--sort dso），均使用 -g none --no-children，
  并按目标线程过滤、重新计算占比；可选生成不过滤线程的火焰图。
  默认关注 vllm、vllm_enginecor、vllm_dpcoordin、vllm_dpengine、vllm_worker、
  acl_thread、release_thread、rt_recycle 线程，支持 --threads 自定义。
  当用户要求“看 vLLM 某个线程的热点、只保留 acl_thread/release_thread/EngineCore、
  按线程拆分 perf 热点、重新计算过滤后的热点占比”时使用。
  进程级热点/火焰图走 kptools-perf-collect（同批 PR 交付，合入前暂用 kptools-devkit 承接）；
  线程资源快照走 ps_threads；已有 profiling 的通用分析走 kptools-ascend-profiling-analysis。
license: GPL-3.0
compatibility: Linux (aarch64/x86_64)；需要 perf；火焰图可选 FlameGraph
metadata:
  skill_type: tool_assisted
  category: profiling
  domain: vllm_thread_hotspot
  version: "1.0.0"
---

> **采集契约（只读）**：分析已有 perf.data 时不修改任何数据；`collect.sh` 只写输出目录。
> 报告过滤的是**线程样本**，不改变原始 perf.data。

# kptools-vllm-thread-hotspots — vLLM 线程热点拆分

## 为什么需要这个 skill

`perf record -g`（尤其是 `-a` 或按 CPU 采集）会把同一核上其他线程的样本也抓进来。
直接看 `perf report` 时，目标线程的热点会被无关线程稀释。本 skill：

1. 发现目标线程的 TID；
2. 只保留这些 TID 的样本；
3. 用 `-g none --no-children` 去掉调用栈；
4. 用 `--percentage relative` **只按过滤后的样本重算占比**；
5. 输出两份 txt：热点函数、热点库；
6. 火焰图按整份 perf.data 生成，不按线程过滤。

## 默认线程

```text
vllm                VLLM::EngineCor      VLLM::DPCoordin
VLLM::Worker_DP     VLLM::Worker_TP      acl_thread
release_thread      RT_RECYCLE_<n>
```

匹配规则：大小写/`::`/`_`/`-` 归一化；`*` 表示前缀通配。详见
[references/thread-roles.md](references/thread-roles.md)。

## 工作流

### A. 已有 perf.data（推荐）

```bash
python3 scripts/thread_hotspots.py ./perf.data -o ./thread-hotspots

# 指定线程
python3 scripts/thread_hotspots.py ./perf.data -o ./thread-hotspots \
  --threads "vllm_enginecor,acl_thread,release_thread,rt_recycle*"

# 直接指定 TID
python3 scripts/thread_hotspots.py ./perf.data -o ./thread-hotspots --tid 101,105,106

# 生成不过滤线程的火焰图
python3 scripts/thread_hotspots.py ./perf.data -o ./thread-hotspots \
  --flamegraph-dir /opt/FlameGraph
```

### B. 先采集再分析

```bash
# 按进程采集
bash scripts/collect.sh -p <PID> -d 30 -o ./run1

# 系统级采集（同核其他线程也会被抓到，后续按线程过滤）
bash scripts/collect.sh -a -d 30 -o ./run1

# 自定义线程 + 火焰图
bash scripts/collect.sh -n vllm -d 30 -o ./run1 \
  --threads "vllm_enginecor,acl_thread,my_worker*" \
  --flamegraph-dir /opt/FlameGraph
```

`collect.sh` 固定用 `perf record -g` 采集调用栈，然后调用分析脚本。

## 输出

```text
<out-dir>/
├── hotspot_functions.txt   # perf report --sort symbol -g none --no-children --percentage relative
├── hotspot_libs.txt        # perf report --sort dso    -g none --no-children --percentage relative
├── flamegraph.svg          # 可选；整份 perf.data，不过滤线程
└── manifest.json           # 目标线程、匹配 TID、命令、产物、降级
```

`manifest.json` 关键字段：

```json
{
  "schema_version": 1,
  "skill": "kptools-vllm-thread-hotspots",
  "status": "ok | partial | failed",
  "requested_threads": ["vllm", "vllm_enginecor", "..."],
  "matched": {"vllm_enginecor": {"tids": [101], "comms": ["VLLM::EngineCor"]}},
  "unmatched_threads": [],
  "tids": [100, 101, 105],
  "discovered_comms": {"VLLM::EngineCor": [101], "python3": [108]},
  "outputs": {"functions": "...", "libs": "...", "flamegraph": "..."},
  "commands": {"functions": "perf report ...", "libs": "perf report ..."},
  "degradations": []
}
```

## 降级路径

| 情况 | 行为 |
|---|---|
| perf.data 不存在 | 退出码 2，不产报告 |
| perf 未安装 | 退出码 2 |
| 没有任何目标线程匹配 | 退出码 3，打印现场发现的 `comm: tids`，不生成空报告 |
| 部分线程 pattern 未匹配 | 继续生成匹配线程的报告，`unmatched_threads` + `degradations` 记录 |
| perf 明确报不支持 `--percentage relative`（unknown/invalid option） | 回退默认占比，manifest 记录降级与原始错误 |
| FlameGraph 未指定或缺少脚本 | 跳过火焰图，`degradations` 记录；两份 txt 不受影响 |
| `perf report` 单项失败 | 另一份继续；`status=partial`，退出码 1 |

## 口径与限制

- 报告只覆盖**有样本**的线程；线程无样本时不会出现在发现列表，也就不会进报告。
- 默认把所有匹配到的目标线程**合并为一份**过滤报告（占比按合并后的样本重算）；
  需要单线程报告时用 `--tid <tid>` 单独运行。
- `--tid` 过滤是样本级过滤；TID 必须存在于 perf.data 样本，全部不存在时退出码 3（不会生成空报告）。同一 TID 在录制期间对应多个 comm（TID 复用或线程改名）时无法区分，样本按合并处理并在 `degradations` 标明可能混合；需要严格区分时应按线程生命周期拆分录制。
- 火焰图按整份 perf.data 生成，包含同核其他线程，不用于本 skill 的线程级占比结论。
- 默认 `vllm` 是精确匹配，不会吞掉 `VLLM::EngineCor` 等线程；worker 用 `vllm_worker*`
  前缀匹配以兼容 `VLLM::Worker_DP/TP`；`*` 仅支持作为 pattern 后缀。
- 本 skill 不做采集配置调优、不做优化建议、不替代通用 profiling 分析。
- 输出确定性：同一 perf.data、同一线程列表重复运行结果一致（manifest 中路径除外）。

- `collect.sh -n` 默认用 `pgrep -x` 精确匹配 comm，排除采集器自身及祖先/子 shell；需要匹配完整命令行时显式加 `--pgrep-full`（可能命中无关进程）。`-p` 只接受数字 PID，`-p`/`-n`/`-a` 互斥。
- 输出目录为符号链接或已存在非目录时拒绝写入（`collect.sh` 与直接调用 `thread_hotspots.py` 两处入口均校验）。

## 依赖

- `perf`（record/report/script）；FlameGraph 可选。
- 仅 python3 标准库；不 import 其他 skill 的脚本。
- 与 `kptools-vllm-src-analysis` 无代码依赖；如需其线程清单，用 `--threads` 传入。

## 开发校验

```bash
python3 -m unittest tests.test_thread_hotspots -v
```

合成 / mock perf 覆盖：默认 vLLM 线程匹配、大小写与分隔符归一化、`rt_recycle*` 前缀、
自定义线程、显式 `--tid`、未匹配返回 3、`--percentage relative` 与 `-g none
--no-children` 参数、两份报告产物、火焰图跳过与生成、manifest 字段。
