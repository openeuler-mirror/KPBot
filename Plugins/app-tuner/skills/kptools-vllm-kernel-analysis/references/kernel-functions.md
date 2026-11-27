# 内核函数知识库与归因规则

> 目标：把 perf 内核叶子函数映射到“来源 / 功能 / 为什么高 / 下一步”，
> 并结合 vLLM 的 eager/graph 模式与 prefill/decode 阶段给出解释。
> 规则是经验起点；报告必须同时展示原始栈和占比。

## 1. 先看调用链

perf 记录的调用链方向是 **leaf → caller**。判断内核开销来源时，先找：

1. 内核叶子函数（真正花 CPU 的函数）；
2. 内核调用链（走了哪条内核路径）；
3. 第一段用户态帧（谁触发 syscall / mmap / 驱动调用）；
4. 再往下 2~3 个用户态帧（runtime、算子库、torch_npu）。

典型例子（fake_runtime ERRATA E46，`acl_thread` workspace 清零）：

```text
__pi_clear_page                         [k]  ← 叶子，清零大页
  ← __do_huge_pmd_anonymous_page        [k]
  ← do_huge_pmd_anonymous_page         [k]
  ← __handle_mm_fault                   [k]
  ← faultin_page / __get_user_pages     [k]
  ← do_mm_populate / __mm_populate      [k]  ← MAP_POPULATE
  ← ksys_mmap_pgoff / __arm64_sys_mmap  [k]
  ← invoke_syscall / el0_svc            [k]  ← mmap 系统调用
  ← __mmap                              [u]  libc
  ← dm_mem_alloc                        [u]  HAL 桩
  ← halMemAlloc                         [u]  CANN runtime 内存池
```

结论：不是“内核莫名其妙忙”，而是 runtime workspace **每次 alloc/free 都新建 mmap**，
`MAP_POPULATE` 触发 2 MiB 大页清零，成本全记在 `acl_thread`。

## 2. 类别表

| category | 常见内核叶子 | 功能 / 来源 | 为什么占比高 | 下一步 |
|---|---|---|---|---|
| `page_zeroing` | `__pi_clear_page`、`clear_page`、`clear_huge_page`、`prep_compound_page` | 新分配匿名页/大页清零 | 每次新 mmap/首次缺页都清零；alloc/free 不复用会持续发生 | 查 `dm_mem_alloc/dm_mem_free`、`halMemAlloc/halMemFree` 复用；评估 `MAP_POPULATE` |
| `mmap_populate` | `do_mm_populate`、`__mm_populate`、`__get_user_pages`、`faultin_page` | mmap 后主动 populate | `MAP_POPULATE` 把缺页成本前移到 mmap，但总成本不变 | 确认是否必须预触；复用内存池；减少每算子映射 |
| `page_fault` | `do_page_fault`、`handle_mm_fault`、`huge_pmd_anonymous_page` | 首次访问/大页映射缺页 | 大量小 buffer 或频繁新建映射时逐页缺页 | 复用 buffer、批量分配、减少每步新建张量/工作区 |
| `syscall_entry` | `el0_svc`、`invoke_syscall`、`do_el0_svc`、`el0t_64_sync` | 系统调用入口/返回 | 系统调用次数多或单次重（mmap/read/write/ioctl）；eager 更明显 | 按用户态来源定位具体 syscall；合并小 IO；减少每步 fd/mmap 操作 |
| `eventfd_ipc` | `eventfd_write`、`eventfd_read`、`eventfd_signal` | eventfd 通知/等待 | runtime/task queue 每步通知；线程可能在等或唤醒别人 | 结合线程状态判断是否空等；检查 task queue / async scheduling / 每步 eventfd 创建 |
| `futex_lock` | `futex_wait`、`futex_wake`、`do_futex` | 用户态锁的内核等待 | 多线程竞争同一锁；持锁线程被抢占 | 找用户态 pthread_mutex/rwlock 热点；缩小临界区 |
| `scheduler` | `finish_task_switch`、`__schedule`、`schedule`、`__cond_resched`、`rcu_all_qs`、`do_wait_intr_irq` | 调度/上下文切换/cond_resched | 频繁阻塞唤醒、绑核竞争、过提交、短等待 | 检查绑核、CPU 竞争、忙等/短睡；结合线程迁移 |
| `file_fd` | `vfs_read/write`、`ksys_read/write`、`fput`、`__fget_files`、`fd_install`、`close_fd` | VFS/fd 操作 | 每步创建/关闭 eventfd/queue/socket，或大量小读写 | 复用 fd；检查 eventfd/queue/socket 生命周期；减少日志/小 IO |
| `kernel_alloc` | `__kmalloc`、`kmem_cache_alloc`、`kfree`、`alloc_pages` | 内核 slab/page 分配 | 内核对象（skb/fd/page/buffer）频繁分配 | 定位触发点；复用对象、批量处理 |
| `copy_user` | `copy_from_user/to_user`、`__arch_copy_*` | 跨态拷贝 | 大块/高频 ioctl、read/write 参数传递 | 减少拷贝次数/大小；检查零拷贝/批量接口 |
| `kernel_lock` | `mutex_*`、`rwsem_*`、`spin_lock*`、`rt_mutex*` | 内核锁竞争 | 驱动/VFS 层并发访问同一资源 | 结合并发度与栈定位资源 |
| `network` | `tcp_*`、`udp_*`、`sock_*`、`skb_*`、`napi_*` | 网络协议栈 | 通信量大或小包多；HCCL/控制面 socket | 区分数据面/同步面；socket 复用、批量发送 |
| `interrupt` | `*irq*`、`*softirq*`、`handle_irq`、`gic_*` | 硬/软中断 | 网卡/设备中断密集 | 核对中断亲和与分布；区分中断上下文样本 |
| `driver_npu` | `*davinci*`、`*hisi*`、`*devmm*`、`*svm*`、`*dma_*`、`*iommu*`、`*smmu*` | 昇腾驱动/DMA/设备内存 | 设备内存映射、DMA、页表操作频繁 | 结合 runtime 栈确认是否重复映射/拷贝；核对驱动/CANN 版本 |
| `other` | 未匹配 | 未归类 | 需看完整栈和内核源码 | 补符号表；用 ftrace/perf probe 下钻 |

## 3. eager / graph 模式的影响

| 模式 | 预期内核特征 | 异常信号 |
|---|---|---|
| eager | 逐算子下发：syscall、mmap/清零、每算子分配、eventfd/锁都可能高 | 稳态 decode 仍持续 `__pi_clear_page`/`mmap` → 优先查 workspace 复用 |
| graph | 稳态 decode 以 replay 为主：下发次数少，内核应主要是 IPC/调度/少量驱动 | 仍出现大量清零/mmap → 开销在 capture 外动态路径；IPC/调度高 → 看 replay 同步与 task queue |
| prefill | 算子大、kernel 内计算多；host 侧分配/下发占比相对低 | 内核占比异常高时优先看大块内存分配/拷贝 |
| decode | 小算子密集；host 下发、IPC、调度、分配占比更敏感 | 小算子每步重复分配/通知会被放大 |

## 4. 线程过滤口径

- 一个核上可能同时采到目标线程、`swapper`、其他进程线程；必须用 `perf script --tid <tid>` 只取目标线程样本。
- 目标线程清单默认：`vllm`、`VLLM::EngineCor`、`VLLM::DPCoordin`、`VLLM::Worker_*`、`acl_thread`、`release_thread`、`RT_RECYCLE_*`。
- 每个线程单独统计，不把其他线程的 kernel 时间混进来。
- `kernel% = 目标线程内核叶子样本 / 目标线程全部叶子样本`。
- 叶子函数占比同时给 `%线程` 与 `%内核`：前者回答“总开销里多少”，后者回答“内核时间里谁最大”。

## 5. 置信度

| 条件 | 置信度 |
|---|---|
| 目标线程匹配，内核样本 > 0，≥80% 内核样本有调用链 | high |
| 有内核样本但调用链 < 80%，或部分线程无样本 | medium |
| 事件不含内核（`:u` / `exclude_kernel=1`）、无内核样本、无目标线程 | low |
