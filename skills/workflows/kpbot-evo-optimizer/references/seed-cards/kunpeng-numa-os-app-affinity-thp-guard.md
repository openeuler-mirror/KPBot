---
schema_version: 1
id: kunpeng-numa-os-app-affinity-thp-guard
kind: strategy-card
domain: os-param
topics: [numa-locality, thread-affinity, thp-madvise, cross-die-traffic]
aliases: [鲲鹏多NUMA绑核访存亲和与透明大页策略, numa_affinity_thp_tuning]
scope:
  arch: aarch64
  surface: ["os-param", "app-config", "hw-param"]
  cpu_part: ["0xd01", "0xd03", "0xd06"]
polarity_assertions:
  must_recommend: ["将工作线程集与内存分配共同收敛在同一 NUMA 节点内", "对尾延迟敏感的随机小块分配服务将透明大页设为 madvise"]
  must_forbid: ["在跨 Die 共享实例上开启全局 THP always 或将工作线程数超配至绑核物理核数之上"]
evidence:
  status: verified
  verified_runs: 3
  counterexample_runs: 2
  source_sha256: "15ba0830da2010eb2f2b926f9a432da95a649d53cd0c3af8897c99319be473b4"
---

## When to use
- **Match**: 鲲鹏多 NUMA 节点（4/8 NUMA Die）上的数据库、缓存、RPC 或并行推理服务，无需修改业务源码，但 `numastat` / PMU 显示跨 Die 远端访存占比高（`numa_foreign` / 跨片流量显著）或尾延迟受内核内存规整抖动影响。
- **Check**: 读取 `/sys/devices/system/node/node*/cpulist` 与目标进程 `/proc/<pid>/status`（`Cpus_allowed_list` / `Mems_allowed_list`），确认实例工作集内存可容纳于单 NUMA 节点（`<= 85%` 节点空闲内存）。
- **Skip / Counterexample**: 严禁在跨 Die 共享实例上开启全局 THP always 或将工作线程数超配至绑核物理核数之上——① 对碎片化随机分配服务（如 Redis/KV 存储）开启 `THP=always` 会触发同步直接内存规整，P99 尾延迟恶化 `2x~5x`；② 绑核 16 核却保留默认 64 工作线程会引发运行队列争用与上下文切换风暴。单实例内存需求超过单 NUMA 容量时，应改为分片多实例而非强绑单节点 `--membind`（否则触发节点内 OOM）。

## Why it works
- **微架构不变量**: 鲲鹏多 Die 架构下跨 NUMA/跨片互连访存延迟约为本地 DDR 的 `1.6x~2.2x`；将工作线程集与内存分配共同收敛在同一 NUMA 节点内可消除跨 Die 一致性嗅探与远端带宽争用；对尾延迟敏感的随机小块分配服务将透明大页设为 madvise，仅让显式申请大页的顺序缓冲区受益而避免后台规整卡顿。
- **同单位代价对比**: 本地 NUMA 访存约 `~90-110 ns` vs 跨片远端 NUMA 访存 `~170-230 ns`。

## Before and after
```bash
# Before: OS 默认全核漂移 + 全局 THP=always + 应用默认全机核数线程池
# /sys/kernel/mm/transparent_hugepage/enabled -> [always] madvise never
# worker_threads = 128 (drifts across node0..node3)

# After: 事务快照备份后，收敛至单 NUMA 节点 + 线程数对齐绑核数 + THP=madvise
echo madvise > /sys/kernel/mm/transparent_hugepage/enabled
# app.conf: worker_threads = 32  (aligned with node0 physical cores 0-31)
numactl --cpunodebind=0 --membind=0 ./service_bin --config app.conf
```

## How to verify
- **Tier-2 Effective-State Check (`audit_tier2_gate.py --surface os-param`)**: 回读 `transparent_hugepage/enabled` 活动项为 `madvise`、`cpulist` 严格落在单一 NUMA 节点内、`thread_count <= 绑核数`、`memory_budget <= 85%` 节点内存。
- **Tier-3 Stateful `A→B→A` Check (`verify_binding.py --stateful-aba`)**: 健康检查通过，`A1 → B → A2` 往返压测中回滚后基线漂移 `<= 3%` 且 `B` 相对 `A1/A2` 正反双向净收益达标。
