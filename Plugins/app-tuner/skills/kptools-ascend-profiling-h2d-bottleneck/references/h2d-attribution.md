# H2D/D2H 归因口径（T5-9）

## 1. 拷贝集合与去重

- 设备拷贝：`Memcpy`（link/transport/size）、`MEMCPY_ASYNC`（PCIE_DMA_SQE）。
- host 拷贝 API：`acl_memcpy_host_to_device`、`acl_memcpy_device_to_host`、
  `aclnnInplaceCopy`（D2D）；`aten::copy_` 是派发层，不作为 canonical 拷贝。
- `SDMA_SQE` / `PCIE_DMA_SQE` 描述符事件不计，避免同一拷贝与本体重复。
- host API 通过 CANN `connection_id` 匹配到设备拷贝；**只有设备拷贝实际使用该映射时**，
  对应 host API 才视为已匹配、不重复计入。仅有 host API + CANN 提交而缺设备拷贝时保留为
  host-only 记录。
- `operator_details.csv` 无时间戳，只作全局 host API 名称/时长交叉参考；逐窗口时间用 trace。
  匹配不到的 host API 作为 host-only 拷贝（无 device 时长/bytes/queue wait）。
- `--h2d-json` sidecar：同方向同起始（≤1µs）优先合并；同起点唯一 `unknown` 拷贝可回填
  方向与来源；可匹配多个 unknown 时标记歧义并降级，不静默合并。

## 2. 方向

```
显式 args(kind/direction)
→ host API 名称（host_to_device/device_to_host/inplacecopy）
→ host API 最近的 CANN aclrtMemcpyAsync → connection_id → 设备 MEMCPY_ASYNC
→ link/transport：ON_CHIP/SIO/SDMA → d2d
→ unknown
```

- `unknown` 永不默认 H2D；`memset` 也不默认 H2D。
- `direction_source` 记录来源：args/name/cann-connection/onchip-sdma/host-api/sidecar。
- D2D 作为上下文输出，不进入 H2D/D2H 指标。

## 3. bytes / bandwidth

- 优先设备 `size(Byte)`；host API/sidecar 有 size 才用；否则 `bytes=null`。
- 每笔带宽：`bytes×8 / duration_ns`（Gbps）。
- 方向带宽：known bytes×8 / known copies 的 busy 并集；同时给
  `bytes_known_count/pct`。无 known bytes → null，不用次数估字节。

## 4. sync / async / pageable / pinned

- `async`：API/CANN 名称含 `Async` → true；含 `sync` 且不含 `Async` → false；否则 unknown。
- `sync_pct`：copy busy ∩ host `synchronize`/`sync_stream` / copy busy。
- pageable/pinned：args/sidecar 有字段才填，否则 `memory_type=unknown`；本类 capture 无该字段。

## 5. 重叠与争用

- compute busy：AI_CORE/AI_VECTOR_CORE/MIX_AIC/MIX_AIV/AI_CPU/DSA_SQE 并集；
  `compute_overlap_pct = copy busy ∩ compute busy / copy busy`。分母与交集都使用**同方向
  已合并的 busy 区间**，并发拷贝不重复累计（上限 100%）。
- Free 窗口：`free_share_pct = copy busy ∩ window / window`。
- 窗口内时间指标（busy/sync/compute/free）使用**裁剪到窗口的拷贝区间**；
  `top_copies` 的证据与 bytes 保留整笔拷贝。
- `queue_wait_us = device_start − max(host API end, CANN end)`；无 host 匹配 null；
  host-only/sidecar 记录不写 0。
- `contention_ratio = sum(copy duration) / union(copy busy)`（同方向），>1 表示并发/排队；
  `max_concurrent` 用扫描线；`streams` 给每 stream count/busy。

## 6. 真实数据观察（Qwen3-30B with-stack nomal）

- `Communication/Memcpy` 1952 个，全部 ON_CHIP/SIO、SDMA → **D2D**，bytes 44,547,584，
  busy ~1.26ms；不计 H2D。
- `Ascend Hardware/MEMCPY_ASYNC` 260 个：通过 host API→CANN connection→device 映射得到
  **H2D 40（103.36µs）、D2H 4（10.66µs）、unknown 216（0.525ms）**。
- host API：H2D 40、D2H 4、InplaceCopy 44；CANN `aclrtMemcpyAsync` 64。
- H2D/D2H **100% 落在 Free 窗口**；H2D sync 0%、queue p90 ~5.2µs；
  D2H sync 100%、queue p90 ~8.5ms（下发/调度延迟，需复核）；D2D compute overlap ~90%。
- 方向 async：H2D/D2H 通过 CANN `aclrtMemcpyAsync` 关联为 async；pageable/pinned 无字段，
  `memory_type=unknown`。
- H2D/D2H 无 `size(Byte)` → bytes/bandwidth null；整体 bytes known ~88%（D2D 贡献）。
- 方向 unknown 9.7%，全部为无 connection 证据的 `MEMCPY_ASYNC`；不默认 H2D。
- 无 `H2D_D2H_ANALYSIS` 侧车；`--h2d-json` 可补 bytes。

## 7. 下游

- T5-4 可用 `copy_free_share_pct`/方向 busy 辅助归类；T5-9 不写 `free_class`。
- 两份 trace 的对比仍走 compare-h2d-d2h；本 skill 只做单 capture 窗口级定位。
