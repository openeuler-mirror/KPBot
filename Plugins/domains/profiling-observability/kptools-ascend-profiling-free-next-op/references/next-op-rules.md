# Free 后序 Computing 算子判定规则（T5-2）

本文冻结 T5-2 的口径，供实现、测试与后续跨 skill 合并引用。

## 1. 算子集合

- **Computing**：`Overlap Analysis:Computing` 或 `OVERLAP_ANALYSIS(COMPUTE)` 区间内的设备
  kernel。优先用 `kernel_details.csv` 提供名称/shape/stream/step；没有时用 trace 设备任务。
- **非 Computing**：memcpy/memset、HCCL/通信、`EVENT_*`/`NOTIFY_*`/`MEM_*` 等同步任务一律
  不进入候选，也不出现在输出里。
- 没有 Overlap Analysis 时，退化为 `Task Type ∈ {AI_CORE, AI_VECTOR_CORE, MIX_AIC, MIX_AIV}`
  或 `kernel_details.csv` 名称规则推断，`data_quality.degraded` 记录，置信度最高 `low`。

## 2. 下一个算子

```
candidates = 全部 Computing 算子，按 (start_ns, end_ns, name, stream) 升序
index      = 第一个 start_ns >= window.end_ns - match_tol_ns 的算子
```

- 只按时间向后搜索：中间是否隔着 Communication/Memcpy/其他窗口不参与判断。
- 不要求候选与窗口相邻，也不要求在窗口内。
- `match_tol_us` 默认 2µs，仅吸收 µs→ns 的舍入误差；命中时 `gap` 记为 0。
- 找不到候选（capture 尾部、无 Computing 数据）→ `next_op=null`，
  `next_reason=no_computing_after_window`。

## 3. gap

```
next_gap_ns = max(0, next_op.start_ns - window.end_ns)
```

- gap 包含中间所有其他窗口（通信、拷贝、其他 Free 等），不拆分、不归因。
- `*_us` 仅用于展示；内部一律整数纳秒。

## 4. 依赖一跳（dep_source_op）

目标：在**不猜测**的前提下，回答“这个 Computing 算子是不是在等另一个 Computing 算子”。

步骤：

1. 取 next_op 同 stream 上 `end <= next_op.start + tol` 的最后一个设备任务；
   要求它是同步前驱（`EVENT_WAIT` / `MEM_WAIT_VALUE` / `NOTIFY_WAIT`），且
   `end ≈ next_op.start`、`start <= window.end + tol`。
2. 该前驱必须有 `connection_id`，且该 id 在整个设备任务集合中只出现 **2 次**
   （wait + record）。出现次数 >2 视为 model 级共享 id → `unknown`。
3. 取同 `connection_id`、`end <= wait.end + tol` 的 record；再取 record 同 stream 上
   `end <= record.start + tol` 的前驱任务。
4. 该前驱必须能按 `(stream, start ± tol)` 唯一匹配到一个 Computing 算子，才输出
   `dependency.type=computing_wait` 与 `dep_source_op`。

失败时的 `dependency.reason`：

| reason | 含义 |
|---|---|
| `no_dependency_signal` | 没有同步前驱（普通 Computing 序列） |
| `wait_without_connection_id` | 同步前驱无 `connection_id` |
| `ambiguous_connection_id` | `connection_id` 被多个任务共用（model 级 id） |
| `unpaired_wait` | 有 `connection_id` 但找不到对应 record |
| `recorder_without_source_op` | record 同 stream 上没有前驱任务 |
| `recorder_not_computing` | record 前驱不是 Computing（如通信/同步任务） |
| `next_op_unmatched` | next_op 无 stream/名称，无法配对 |

**禁止**：把共享 id 的最近 record、跨多跳的 record、或时间上相邻的通信任务当作 Computing
依赖源。依赖解析率低是可接受结果，报告里如实标注。

## 5. 置信度

`dependency.confidence`：`computing_wait=high`；`none=medium`（未发现同步信号，不等于无依赖）；
`unknown=low`。


| 级别 | 条件 |
|---|---|
| `high` | Computing 来自 OA/db；next_op 匹配到 kernel_details；step 已知 |
| `medium` | 窗口来自 busy 补集，或依赖为 `unknown`，或 step 缺失 |
| `low` | 无 OA（Task Type/名称推断）、无 step、或无 Computing 数据 |

整个 capture 的 `data_quality.confidence` 取窗口与算子置信度的下界；出现降级即压到 `medium`。

## 6. 确定性与并列裁决

- Computing 算子排序键：`(start_ns, end_ns, name, stream)`。
- 同一窗口若同一时刻多个 stream 都有 Computing，取排序最前者，结果可复现。
- 不引入随机数；相同输入重复运行输出一致（时间戳类字段除外）。

## 7. 非目标

- 不解释 gap 的构成（通信等待、下发空档、拷贝占用）→ T5-4/T5-8/T5-9/T5-10。
- 不构建跨窗口、跨 rank 的因果链与关键路径 → T5-13。
- 不判断 Free 窗口本身是否空白/采样缺口 → T5-6。
