---
name: kptools-ascend-profiling-h2d-bottleneck
description: |
  T5-9：在 Free 窗口与全局定位 Ascend/torch_npu profiling 的 H2D/D2H 拷贝瓶颈——
  方向、bytes/带宽、同步占比、与计算/Free 重叠、queue wait、copy engine 争用。
  当用户问“空闲时是不是在等 H2D/D2H / 拷贝带宽多少 / 拷贝是否同步 / 拷贝和计算重叠吗 /
  拷贝引擎排队严重吗”时使用。
  Free 窗口走 kptools-ascend-profiling-free-windows（T5-0）；Free 归类走
  kptools-ascend-profiling-compare-free（T5-4）；两份 trace 的拷贝对比走
  kptools-ascend-profiling-compare-h2d-d2h；host 函数行为走 T5-3/T5-5。
---

# H2D/D2H 拷贝瓶颈（T5-9）

## 适用范围

- 每个 Free 窗口 + 全局：H2D/D2H 拷贝数量、busy、bytes、带宽、sync 占比、
  与计算/Free 重叠、queue wait、同向 copy engine 争用、Top-N 拷贝。
- D2D 作为上下文输出（判断“看起来像 H2D 其实是 D2D”），但不计入 H2D/D2H 指标。
- 不做：Free 归类（T5-4）、因果链（T5-13）、两份 trace 对比（compare-h2d-d2h）。

## 输入

- capture / `ASCEND_PROFILER_OUTPUT` / 裸 `trace_view.json`。
- 设备拷贝：`Memcpy`（link/transport/size）、`MEMCPY_ASYNC`（PCIE_DMA_SQE）。
- host 拷贝 API：`acl_memcpy_host_to_device` / `acl_memcpy_device_to_host` /
  `aclnnInplaceCopy`；CANN `AscendCL@aclrtMemcpyAsync` 的 connection_id 用于方向闭环。
- compute busy：trace 的 AI Core/Vector/Mix/AICPU；缺 trace 时 `kernel_details.csv`。
- `operator_details.csv`：全局 host copy API 名称/时长，仅作存在性与交叉参考；逐窗口指标用 trace。
- sync：host `synchronize` / `sync_stream` 事件。
- `--free-windows-json`：T5-0 输出（可选）；读不到按 T5-0 口径从 OA/设备 busy 推导。
- `--h2d-json`：可选 sidecar，`{"copies":[{"start_us","duration_us","direction","bytes"}]}`，
  用于补 bytes/方向；与 trace 同方向同起始的拷贝合并，不重复计数。同起点唯一 `unknown`
  拷贝按 sidecar 回填方向与来源；可匹配多个 unknown 时标记歧义并降级，不静默合并。

## 依赖与权限

- Python 3 标准库；只读 capture；不访问设备；输出仅写 `--json`/`--out-html`（建议 `output/`）。

## 工作流

```bash
python3 scripts/h2d_bottleneck.py <capture> \
  [--free-windows-json fw.json] [--h2d-json sidecar.json] \
  --json h2d.json --out-html h2d.html \
  [--rank N] [--pair-window-us 2000] [--top 10] [--min-bytes 0]
```

## 口径（冻结）

1. **拷贝识别**：设备 `Memcpy` / `MEMCPY_ASYNC`；host `acl_memcpy*` / `aclnnInplaceCopy`；
   `SDMA_SQE`/`PCIE_DMA_SQE` 描述符事件不计，避免同一拷贝重复计数。
2. **方向**：显式 args → host API 名称 → host API 最近的 CANN `aclrtMemcpyAsync` →
   connection_id → 设备拷贝 → `link/transport`：`ON_CHIP`/`SIO`/`SDMA` → `d2d` → `unknown`。
   **unknown 永不默认 H2D**；`aclnnInplaceCopy`/`aten::copy_` 不作为 H2D。
3. **bytes/带宽**：优先 `size(Byte)`；无 size → `bytes=null`，不伪造带宽；
   带宽 = known bytes×8 / known copies busy（Gbps），并输出 `bytes_known_pct`。
4. **sync**：copy busy ∩ host `synchronize` / `sync_stream` / copy busy；无 sync 事件 → null。
   分母与交集都使用**同方向已合并的 busy 区间**，并发拷贝不重复累计。
5. **重叠**：compute busy 与 copy busy 的交集比；Free 窗口内的 copy busy 占比；
   `directions.*.free_share_pct` 按方向。窗口内时间指标（busy/sync/compute/free）一律用
   **裁剪到窗口的拷贝区间**，证据与 bytes 仍保留整笔拷贝。
6. **queue wait**：device start − host API end（有 CANN 时取 host/CANN 较晚者）；
   无 host 匹配 → null（host-only/sidecar 记录不写 0）。分方向给 p50/p90。
7. **copy engine 争用**：同方向 `sum(duration)/union(busy)`（contention_ratio）、
   `max_concurrent`、`streams` 分布。
8. **D2D 误标**：`Memcpy` 的 ON_CHIP/SDMA 记 `d2d`；没有方向证据的 `MEMCPY_ASYNC` 记
   `unknown`，只进入上下文，不计 H2D/D2H。

## 输出

- JSON（7.5 子集）：`skill/schema_version/inputs/steps/free_windows/copy_summary/top_copies/
  findings/summary/data_quality`。
- 每窗口 `h2d_bottleneck`：`directions.{h2d,d2h,d2d,unknown}`（count/busy/bytes/
  bandwidth/sync_pct/compute_overlap_pct/queue_wait/free_share_pct/streams/contention）、
  `copy_busy_us`、`copy_free_share_pct`、`direction_unknown_pct`、`top_copies`。
- 全局 `copy_summary` 同结构；`top_copies` 给方向/start/dur/bytes/bandwidth/stream/source。
- `data_quality`：`direction_unknown_pct`、`bytes_known_pct`、`sync_available`、
  `compute_overlap_available`、`pair_window_us`、counters、degraded、confidence。
- 每笔拷贝带 `direction_source`（args/name/cann-connection/onchip-sdma/host-api/sidecar）
  和 `evidence`。

## 降级路径（始终产出报告）

| 情况 | 行为 |
|---|---|
| 无设备拷贝、仅 host API | host-only 拷贝（无 device 时长/bytes/queue wait），confidence medium/low |
| 无 size/bytes | bytes/bandwidth=null，`bytes_known_pct` 标注，不伪造 |
| 无方向证据 | `unknown`，不计入 H2D/D2H，单独计数/告警 |
| 无 sync 事件 | `sync_pct=null` |
| 无 compute 任务 | `compute_overlap_pct=null` |
| 无 Free 窗口 | 只输出全局 `copy_summary`，不失败 |
| 无任何拷贝 | 空结果 + `no_copy` finding，退出码 0 |
| trace/侧车/外部窗口含非对象条目 | 跳过并降级说明，其余照常产出报告 |
| `--rank` 与所选 capture 不一致 / 多 rank 目录无请求 rank | 错误信息 + 退出码 3 |
| 输入不可读 | 退出码 3；其余降级退出码 0 |

## 限制

- `MEMCPY_ASYNC` 的方向依赖 host API/CANN connection 关联；关联不到就 unknown，不猜。
- bytes 在本类 capture 常缺失（H2D/D2H 无 size），此时带宽为空；不要据“次数”估字节。
- queue wait 包含调度抖动；同引擎并发用 contention_ratio/max_concurrent 表达。
- pageable/pinned 只在输入有字段时填，否则 `memory_type=unknown`；不推断。
- D2D 只作上下文，不代表 H2D/D2H 瓶颈。

## 与其他 T5 skill 的关系

- T5-0 窗口可选；T5-4 负责 Free 归类；T5-3/T5-5 解释 host 行为。
- 不 import 未合入 skill；共享窗口推导复制并注明来源。

## 开发校验

```bash
python3 -m unittest tests.test_h2d_bottleneck -v
```
