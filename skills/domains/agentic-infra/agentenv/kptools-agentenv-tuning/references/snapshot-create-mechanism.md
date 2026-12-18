# 原理与实施：LSMT 封层写缓冲批量化（agentenv-snapshot-create-optimize）

参考补丁：[optim-snapcrea-01.patch](optim-snapcrea-01.patch)（包内 `references/` 下，
路径为 `../kptools-agentenv-tuning/references/optim-snapcrea-01.patch`），基线
AgentENV @ eb9d335，仅改 `src/overlaybd/compact.rs` 一处行为。

保留这份参考补丁是为了固定已验证基线、补丁字节身份和 A/B 自变量，避免每次动态
生成不同实现而失去可比性。其他源码版本可以按 E 节迁移并生成新补丁，但必须单独
审查、校验和重跑基准，不覆盖本参考补丁，也不沿用历史收益。

## A. 瓶颈定位（为什么是这里）

`sandbox.pause()` 的 CPU 几乎全部消耗在"远程读 VM 内存 + 写本地 LSMT 文件"的
内存搬运流水线上（火焰图严格调用树，重定根到 `FirecrackerSandbox::pause` 帧）：

| 函数 | 1gmem 耗时/次 | 占比 |
|---|---:|---:|
| `lsmt::compact_to`（读+写流水线） | 429.4 ms | 99.9% |
| └ 读侧 `read_exact_remote`（process_vm_readv） | 210.1 ms | 48.9% |
| └ 写侧 `write_at_sync`（LocalFile pwrite） | 192.0 ms | 44.7% |

单次 32 KiB pwrite 成本 5.86 µs，其中数据拷贝仅 1.31 µs（22%），其余为
页缓存记账（0.41 µs/页对象 × 8 页）与系统调用入口/锁（1.30 µs/次）。1 GiB
内存层对应 ~32,768 次 pwrite 与 262,144 个 4 KiB 页对象，非数据开销合计约
149 ms，占 pause 三分之一。这是**访问粒度问题**：拷贝已接近硬件上限
（24.9 GB/s，落在 L3 级拷贝基线附近），页缓存管理与调用次数才是被 32 KiB
粒度放大的两项。

读侧对照：process_vm_readv 随调用次数变化的部分仅 ~3%（入口底价），页表
遍历逐页固定（pin）与数据拷贝按字节计费均与批量无关——同样的 32 KiB 批量
在写侧放大为 78% 管理开销、在读侧几乎没有影响。**因此瓶颈定位在写路径。**

数据搬运的物理位置：guest 内存由 host 共享内存背书（DDR），pwrite 为缓冲写
（写入页缓存即返回），该路径 finalize 不做 fsync、仅 rename——pause 计时窗
口内是 DDR→DDR 流水线，瓶颈不是磁盘速度，也不是文件系统档位
（档位问题见同包 `agentenv-snapshot-fs`）。

## B. 补丁解读（改了什么）

```diff
+/// Buffer size for raw compact output. Batches the ~49 MiB sandbox memory
+/// layer into ~50 1 MiB pwrites instead of ~1574 32 KiB pwrites.
+const RAW_COMPACT_BUFFER_BYTES: usize = 1024 * 1024;
+
     let mut args = match mode {
-        OverlaybdCompactOutput::Raw => CommitArgs::new(output),
+        OverlaybdCompactOutput::Raw => CommitArgs::from_writer(Arc::new(
+            VirtualFileWriter::with_buffer_size(output, RAW_COMPACT_BUFFER_BYTES),
+        )),
```

- 32 KiB 写粒度不是 LSMT 磁盘格式约束，而是 `CommitArgs::new` 内置
  `VirtualFileWriter` 的历史默认缓冲（源码注释原话 "the historical default"）。
- compact_to 以 CompactWriter 缓冲为单位组织搬运：读入缓冲、整块写出。该缓冲
  **同时决定读分块与写落盘批量**，升到 1 MiB 后两侧批量同时 ×32。
- 调用次数变化两侧不对等：**pwrite 调用次数严格降为原来的 1/32**（恒等于缓冲块数）；
  process_vm_readv 次数取决于脏区间布局——连续脏区间随缓冲升至 1 MiB
  （dd 顺序置脏属此类），离散脏区间仍逐区间读取、次数不降。

| 变体 | 内存层大小 | 32 KiB 分块写 | 1 MiB 分块写 |
|---|---|---:|---:|
| plain / 1gdisk | ~49 MiB | ~1,574 次 | ~50 次 |
| 1gmem | ~1 GiB | ~32,768 次 | ~1,024 次 |

## C. 效果与机理（实测锚点）

同口径 A/B（基线/补丁，node3 绑定）：

- **墙钟**：1gmem 326.5→128.5 ms（-60.7%，人工两轮 -59.7%/-60.7%）；1gdisk
  -49.2%~-52.1%；plain -53.7%~-53.9%。
- **CPU 口径**（火焰图）：1gmem 429.9→218.1 ms（-49.3%），与同会话墙钟
  -48.3% 互证。
- **strace 直接验证**：pwrite64 调用次数比（before/after）为 31.8（99.99%
  32 KiB → 99.5% 1 MiB）；process_vm_readv 调用次数比为 28.2（连续脏区间）。
- **结构塌缩**：写侧 192→63 ms（3.0×，有效带宽 24.9→26.1 GB/s 持平——批量化
  未让单字节成本变差）；页面记账 80→9 ms（8.9×，与内核大页对象解释相容但
  未经直接观测）；读侧 -32%（其中直接摊薄上限约 1/5，其余为未能分离的
  争用/缓存效应）；无恶化型新热点。
- **非目标路径**：`snapshot_resume` +1.8%（噪声内）；吞吐类
  `concurrent_pause/capture_throughput` 提升 3.0 倍、批时延 150→50 ms。
- **收益分解**（1gmem，总节省 211.8 ms/次）：写路径 -128.9 ms（61%），
  读路径 -66.8 ms（32%），调度等 -16.1 ms（7%）。

两点线性模型 `T = 次数 × (F + B × 块大小)` 拟合：F ≈ 4.06 µs（与逐帧
"按次 + 按页对象"成分闭合），B 对应带宽持平。微基准（安静环境）只测出 19%
收益下限，真实负载放大约 4 倍——四层互洽：微基准（下限）→ 逐帧缩放（机理）→
火焰图（实测）→ 基准墙钟（终验）。

## D. 代价与风险

- **内存**：每个写出口额外 1 MiB 缓冲。
- **拷贝次数不变**：读操作直接写入搬运缓冲再整块写出，火焰图实测 libc 拷贝类
  工作基本不变；写侧拷贝源从 L1/L2 驻留变为 ~L2 容量，带宽实测不受影响。
- **锁持有变长未物化**：i_rwsem 单次持有 ~1.3 µs→~40 µs，理论上放大并发写者
  排队；实测写出口单线程（compact 写天然串行化），无竞争对象。若未来 compact
  改为多写者并发写同一 LSMT 文件，需重新评估批次大小与锁的关系。
- **语义不变**：同一份数据、同一文件格式、相同的缓冲写 + finalize-改名语义，
  恢复路径基准回归通过。

## E. 迁移边界

1. 目标源码 `src/overlaybd/compact.rs` 的 `create_commit_args` 若仍是
   `CommitArgs::new(output)`（Raw 分支），补丁可直接 `git apply --check`。
2. 结构已变（函数改名/移动、模式拆分）时，按语义合成等义 diff：Raw 分支构造
   `VirtualFileWriter::with_buffer_size(output, 1 MiB)` 并以
   `CommitArgs::from_writer(Arc::new(...))` 传入；ZFile 分支不动。
3. 依赖项：`overlaybd::virtual_file` 需导出 `VirtualFileWriter` 与
   `with_buffer_size`；缺失时先核对目标 overlaybd 版本 API，不引入新依赖。
4. 常量与注释保持一一对应（注释说明批量化数值来源），便于后续审查。
5. 基线非 eb9d335 时重跑 A/B，不沿用本文件历史百分比。

## F. 局限与后续方向

- **离散脏区间**：读调用数不随缓冲下降（仍有 EINTR/短读重试可能），读侧收益
  相应缩小；写侧收益不受影响。
- **1 MiB 之后收益递减但"平台"未证**：两点拟合不能外推；确认需
  512 KiB / 2 / 4 / 8 MiB 中间点实验。LSMT `Segment::MAX_LENGTH` 约 8 MiB 是
  缓冲收益的另一个天然边界。此粒度下纯按次残值仅 ~0.2 ms/GiB，加大缓冲主要赌
  内核大 folio 行为，代价是缓冲内存与持锁时长。
- **下一优化候选是读路径**（优化后 `process_vm_readv` 143 ms，占 65.7%）：
  更大预读块、减少 `follow_page_pte` 页表遍历（11.7%）、或与写侧进一步
  流水化。本专项不实施，仅在报告"后续方向"中记录。
- **plain 变体无火焰图数据**（采样期 VM 被调出 node3，numactl 绑定未生效）：
  plain 结论依赖墙钟两轮一致 + 机制推算。复现时注意核对 bench 进程 affinity。
- **与 `agentenv-snapshot-fs` 的关系**：正交且互补——本专项提高应用写入批量
  （32 KiB→1 MiB），fs 专项决定文件系统按什么页对象粒度记账（buffer_head 慢
  路径下仅提高应用粒度收益有限，见该专项判据 3）。两者可叠加，收益分别归因。
