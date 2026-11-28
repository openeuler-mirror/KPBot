# 函数行为 / layer 映射规则（T5-5）

本文件冻结 T5-5 的 taxonomy、layer 推断与边界。

## 1. 与相邻 skill 的边界

| Skill | 负责 | 不负责 |
|---|---|---|
| T5-3 free-host-stack | 栈 self/覆盖度/线程/类别 | 函数语义、layer |
| T5-4 free-classify | Free 归类（host_busy/sync_wait/...） | 具体函数/层 |
| **T5-5 free-function-behavior** | host 函数 → 行为/模块；窗口 → next-op layer/op/shape | 完整模型结构图、因果 |
| T5-16 layer-shape-map | 完整模型结构/layer/shape 总表 | 窗口级 host 行为 |
| kptools-vllm-src-analysis | 源码/版本锚点 | trace 本体分析 |

T5-5 的 layer 推断方法来自 `kptools-ascend-profiling-analysis` 的“算子计数印证层结构”
（P2：`all_reduce×2/层`、`add_rms_norm_bias×2/层`、`swiglu×1/层`、gemm 总数），此处按
通用计数周期实现，不复制其报告结构。

## 2. 函数行为 taxonomy

`attention / moe / mlp / norm / rope / kv_cache / sampling / embedding / lm_head /
linear / comm / sync / graph / lock / memory / dispatch / logging / io / framework / other`

规则按优先级裁决（高 → 低）：

1. comm：hccl/allreduce/allgather/reducescatter/broadcast/ProcessGroup/torch.distributed
2. sync：`_npu_synchronize`/synchronize/`Event::synchronize`/wait_event/stream.wait/event.wait
3. graph：`graphs.py`/graph_task/acl_graph/replay
4. lock：lock/acquire/release/threading.py/queue./condition/semaphore/futex/notify/`: wait`
5. attention：attention/infer_attention/flash_attn/paged_attention/mla/split_qkv/qkv_proj/o_proj
6. rope：rotary/rope_kernel/apply_rope/cos_sin（**不匹配 `property` 里的 rope**）
7. kv_cache：reshape_and_cache/kv_cache/cache_engine/block_table/slot_mapping
8. moe：moe/expert/gating/routing
9. mlp：mlp/swiglu/silu/gelu/down_proj/up_proj/gate_up
10. norm：rmsnorm/layernorm/layer_norm
11. sampling：sampl/apply_top_k/apply_top_p/topk_topp/logits/argmax
12. linear：matmul/matmulv2/gemm/linear
13. embedding：embedding/embed_tokens/GatherV2
14. lm_head：lm_head/logits_processor
15. memory：malloc/alloc/empty_cache/caching_allocator/mem_pool/memcpy/copy_/_to_copy
16. dispatch：`_ops.py`/dispatcher/call_impl/pybind/record_function/aten::/c10::
17. logging：logging/logger/tqdm/print
18. io：socket/epoll/select.select/poll(/os.read/os.write/ioctl/nanosleep/S_ISREG
19. framework：torch/torch_npu/vllm/transformers/model_runner/forward/aclrt/privateuse1/
    `__import__`/`_abc_`/`_getframe`

未命中只归 `other`；函数 `raw` 保留原始名作为证据。

## 3. 设备 op → 模块

- 先按 op 名：comm/sync/attention/kv_cache/moe/mlp/norm/embedding/memcpy/overhead；
- `MatMul` 单独归 `linear`，用 config + shape 判子模块：
  - `out == vocab` → `lm_head`
  - `out == hidden + 2*kv_heads*head_dim` → `qkv`
  - `out == intermediate` → `up/gate`
  - `in == intermediate` → `down`
  - `out == hidden` → `o_proj`
  - 否则子模块 null（不猜）。
- `GroupedMatmul` → moe/experts；`MoeGatingTopK` → moe/gating；`MoeInitRouting*` → moe/routing；
  `MoeTokenUnpermute` → moe/combine；`split_qkv*` → attention/qkv；`reshape_and_cache` →
  kv_cache；`GatherV2` 大词表 → embedding。
- shape 解析容错：`N/A`、空串、引号、空格、分号；无 shape 只给 module/op。

## 4. layer 推断

1. 优先级：`--num-layers` > config `num_hidden_layers` > 序列计数推断。
2. 序列计数：每个 step 统计每个 op 名的次数；候选 L（2..256）要求
   - ≥2 个 op 名在所有 step 的次数都恰好等于 L；
   - ≥3 个 op 名在所有 step 的次数都能被 L 整除；
   取 `(exact, L)` 最大者；否则 `num_layers=null`。
3. 赋值：`count % L == 0` 时 `layer = occurrence_index // (count/L)`（0-based）；
   不可整除（如本样本 MatMul 145/48）→ `layer=null`。
4. 证据：`layer_source=sequence_periodicity|config|cli|none`，`layer_confidence`；
   config/CLI 与推断不一致写 `degraded`。

## 5. 窗口 layer 上下文

- Free 窗口内没有设备计算/通信；取同一 step 内 `start >= window.end` 的最近设备算子。
- 最近算子 `layer=null` 时，最多向后跳 5 个算子且 `gap <= 200µs` 找第一个有 layer 的算子，
  标 `relation=next_layered_op`、`immediate_op`、`skipped_ops`；否则保留最近算子、layer=null。
- `gap_us = row.start - window.end`（窗口结束后到下一算子的间隔），另给
  `offset_from_start_us = row.start - window.start`；回落路径 confidence=medium。
- 无 next op → `layer_context=null`，`layer_context_reason` 说明。
- 这是“host 正在准备哪个算子”的语义上下文，不是因果；依赖边归 T5-2。

## 6. host op

- 逐窗口：trace `cpu_op`（无则 `enqueue`）与窗口求交；按名称映射到
  attention/memcpy/dispatch/sync/comm/linear/norm/sampling/framework/other。
- 全局：`operator_details.csv` 的 `Name + Host Self/Total Duration`（无时间戳）聚合；
  与逐窗口结果交叉参考，不混用时间。
- `Event::record`/`record_event` → dispatch；`aten::` → dispatch；`acl_memcpy*`/`InplaceCopy` →
  memcpy；`FusedInferAttention*` → attention。

## 7. 真实数据观察（Qwen3-30B with-stack nomal）

- `kernel_details.csv`：975 ops/step × 4 step；type 计数稳定：
  attention 48、AddRmsNormBias 96、MatMul 145、GroupedMatmul 96、MoeGatingTopK/SwiGlu/
  MoeTokenUnpermute 48 → `num_layers=48`，`layer_source=sequence_periodicity`，confidence high。
- `layer_map`：每 step 48 层 + 1 个 `layer=null` 不可整除桶，共 196 行；layer 0 含
  moe/attention/norm/kv_cache/mlp 等，符合一层前向结构。
- `shape_coverage_pct=70.05`（部分算子 `N/A`）。
- 窗口：3447 个；3443 个有 next-op 上下文（其中 953 个 `next_layered_op`、2,490 个
  `next_op`、4 个 step 末尾无 next op）。
- 行为：lock 46.75%、framework 17.60%、other 14.49%、sync 6.38%、graph 5.29%、attention 3.36%；
  `unmapped_pct=14.33`，`self_overlap_pct=0`。
- 窗口内 host op：attention/memcpy/dispatch 为主；`operator_details.csv` 全局 attention op
  host self 6.79ms（192 次）。
- 无栈 capture 时函数行为置空，但 `layer_map` 与 next-op 上下文仍可用。
- 同线程 self 重叠（trace 记录伪影）会在 `data_quality.self_overlap_pct` 与 `self_overlap` finding
  中提示；T5-3 也做同一检测，二者口径一致。
- 消费 T5-3 JSON 时，`function_map` 只由每窗口 top 函数汇总（非全量栈），data_quality 的
  `stack_source=t5_3_json` 标明该限制。

## 8. 下游

- T5-4 可消费 `function_behavior.top_behaviors` 与 `host_ops` 辅助归类；
- T5-16 可复用/扩展 `layer_map` 做完整模型结构；
- 合并按 `window.id` 对齐；不得改写 T5-0 窗口边界与 T5-3 栈统计口径。
