---
name: kptools-ascend-profiling-free-function-behavior
description: |
  T5-5：分析 Free 窗口内 host 函数在做什么（attention / MoE / MLP / norm / kv-cache /
  sync / lock / 前端开销…），并把窗口/算子关联到 layer、模块、op 类型和 shape。
  当用户问“这段空闲时 host 在跑哪个模块 / 是不是 attention 或 MoE / 对应第几层 /
  这些函数属于什么行为”时使用。
  host 栈耗时/覆盖度走 kptools-ascend-profiling-free-host-stack（T5-3）；
  Free 归类走 kptools-ascend-profiling-compare-free（T5-4）；完整模型结构/layer-shape 总表
  走 kptools-ascend-profiling-layer-shape-map（T5-16，同批交付）；
  vLLM 源码锚点/版本走 kptools-vllm-src-analysis。
---

# Free 窗口函数行为与 layer 映射（T5-5）

## 适用范围

- 每个 Free 窗口：host 函数 → 行为/模块；窗口内 host op → 行为；窗口 → 下一设备算子的
  layer / 模块 / op 类型 / shape 上下文。
- layer 只从**设备算子计数周期**、显式 `--num-layers` 或 model config 推断；
  **不把 op 名字里的 layer 编号当层**。
- 不做：Free 归类（T5-4）、prev/next 算子（T5-1/T5-2）、因果链（T5-13）、完整模型结构图（T5-16）。

## 输入

- capture 目录、`ASCEND_PROFILER_OUTPUT` 或裸 `trace_view.json`。
- `--free-windows-json`：T5-0 输出（可选，推荐）；读不到/不匹配时本地推导。
- `--host-stack-json`：T5-3 输出（可选，推荐）；读不到时自行解析 `python_function`
  （复制 T5-3 的区间树/self/折叠口径）。
- `--model-config`：HF `config.json`（可选）；提供 `num_hidden_layers / hidden_size /
  num_attention_heads / num_key_value_heads / intermediate_size / vocab_size` 时用于
  layer 交叉校验与 MatMul 子模块判定。
- `kernel_details.csv`：Step Id / Start / Name / Input Shapes 等，layer 与 op/shape 的主来源。
- `operator_details.csv`：host op 名称与 host/device 时长（无时间戳），用于全局 host op 汇总；
  逐窗口 host op 用 trace 的 `cpu_op`（无则 `enqueue`）。

## 依赖与权限

- 依赖：Python 3 标准库；无第三方包；`--host-stack-json`/`--model-config` 为可选输入。
- 权限：只读 capture 文件；不访问设备、不采集、不修改输入。
- 写入：仅写 `--json` / `--out-html` 指定路径（建议写到被 `.gitignore` 忽略的 `output/`）。

## 工作流

```bash
python3 scripts/function_behavior.py <capture> \
  [--free-windows-json fw.json] [--host-stack-json host_stack.json] \
  [--model-config config.json] [--num-layers N] \
  --json behavior.json --out-html behavior.html [--rank N] [--top 10]
```

脚本直接打印 Markdown 摘要；`--json` / `--out-html` 可选，至少保留其一。

## 口径（冻结）

1. **函数行为**：按原始路径/函数名规则映射到
   `attention / moe / mlp / norm / rope / kv_cache / sampling / embedding / lm_head /
   linear / comm / sync / graph / lock / memory / dispatch / logging / io / framework / other`；
   未命中只归 `other`，不猜测。
2. **host op 行为**：窗口内 `cpu_op`（无则 `enqueue`）按名称映射；`FusedInferAttention`→attention、
   `memcpy/copy_`→memcpy、`fill/empty/as_strided/slice`→dispatch、`allreduce/hccl`→comm、
   `synchronize/wait_event`→sync；与 `operator_details.csv` 的全局汇总交叉参考。
3. **layer 推断**：每个 step 统计各 op type 次数；候选 L 取“恰好等于该次数的 type 数最多”的值
   （要求 ≥2 个 type 每层恰好一次、≥3 个可整除、跨 step 一致）；`--num-layers`/config 优先；
   推断失败则 `num_layers=null`，所有 layer 置空。方法参考
   `kptools-ascend-profiling-analysis` 的“算子计数印证层结构”口径。
4. **layer 赋值**：`per_step_count % L == 0` 时按出现序号 `occ // (count/L)` 赋 0-based layer；
   不可整除（如 MatMul 145/48）→ `layer=null`，只给 module/op/shape，不硬猜。
5. **窗口 layer 上下文**：Free 窗口内没有设备计算/通信，取同一 step 内窗口之后最近的设备算子；
   若最近算子无 layer，最多向后跳过 5 个算子且不超过 200µs 找第一个有 layer 的算子
   （`relation=next_layered_op`），否则保留最近算子、`layer=null`。`gap_us` 从窗口 end 起算，
   另给 `offset_from_start_us`。这是“host 正在为谁准备”的上下文，不替代 T5-2 的依赖分析。
6. **shape**：`kernel_details.csv` 的 Input/Output Shapes 容错解析（`N/A`、空串、引号、分号）；
   无 shape 时 module/op 仍可给，子模块与 shape 置空。
7. **不做**：不从 op 名字猜 layer；不把 Free 窗口内的 host 函数时间当作设备层耗时。

## 输出

- JSON（7.5 子集）：`skill/schema_version/inputs/steps/free_windows/function_map/behaviors/
  layer_map/host_op_map/findings/summary/data_quality`。
- 消费 T5-3 JSON 时，`function_map` 只汇总每窗口 top 函数（非全量栈），以 `stack_source=t5_3_json` 标注。
  `function_map` 为 top-N（默认 5×top），不是全量函数表。
- 每窗口新增 `function_behavior`：
  - `top_behaviors`、`top_functions`（behavior/module），
  - `host_ops`（窗口内 host op 的 behavior/module/耗时），
  - `layer_context`（下一算子：op/module/submodule/layer/shape/gap/relation/evidence），
  - `layer_context_reason`、`stack_present`、`unmapped_pct`。
- `layer_map`：按 step/layer 聚合模块耗时、算子数、top op/shape；`layer=None` 表示不可整除的
  算子，不伪造层号。
- `data_quality`：`stack_source/stack_present/layer_source/num_layers/layer_confidence/
  shape_coverage_pct/host_op_source/unmapped_pct/self_overlap_pct/counters/degraded/confidence`。
  `self_overlap_pct > 0` 表示同线程栈 self 重叠，函数耗时可能偏高（报告给 finding）。

## 降级路径（始终产出报告）

| 情况 | 行为 |
|---|---|
| 无 `--free-windows-json` | 本地按 T5-0 口径推导窗口 |
| JSON 与 capture 不匹配 | 忽略 JSON、`degraded`、本地重推 |
| 无 T5-3 JSON / python_function | `stack_source=none`，函数行为置空；op/layer 映射照常 |
| 无 shape | module/op 仍给，子模块/shape 置空，`shape_coverage_pct` 标注 |
| 层数推断失败/跨 step 不一致 | `num_layers=null`、layer 全空、confidence low；建议给 `--model-config/--num-layers` |
| 无下一算子 | `layer_context=null + reason` |
| 配置与推断不一致 | `degraded` 说明，按显式 config/`--num-layers` |
| 输入不可读 | 退出码 3；其余降级退出码 0 |

## 与其他 T5 skill 的关系

- T5-3 提供栈耗时/覆盖度；本 skill 只做语义映射，不重复栈统计。
- T5-4 负责 Free 归类；T5-16 负责完整模型结构/layer-shape 总表；本 skill 的 `layer_map`
  是窗口分析副产品，不替代 T5-16。
- `kptools-vllm-src-analysis` 负责源码/版本锚点；本 skill 不复制源码知识。
- 不 import 未合入 skill；共享逻辑复制并注明来源。

## 开发校验

```bash
python3 -m unittest tests.test_free_function_behavior -v
```
