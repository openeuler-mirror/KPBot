# 标定案例：libevent `evbuffer_add` 指令级归因

本文件是唯一的数字链：所有百分比都带条件（机器/构建/负载/轮次），跨来源的数字分开存放。
标定数据来自 AArch64 鲲鹏 950 上的 libevent 2.1 微基准；设计文档来自 2026-07-13 的两个 spec。
**不同来源的数字不可相加**，理由见各节。

## 1. 素材与条件

| 项 | 值 | 出处 |
|---|---|---|
| `perf.data` | `/home/<user>/libevent/perf.data`（采集机路径） | 三份 `.asm.txt` 头部第 1 行 |
| report 命令 | `perf report --stdio --no-children -g --percent-limit 10 -i perf.data --sort comm,dso,symbol` | 三份头部第 2 行 |
| 事件 | `cycles:P`（`percent: local period`） | 三份头部表格标题 |
| dso / symbol（1） | `libevent_core-2.1.so.7.0.1` / `evbuffer_add`，`overhead` 42.28%，2112 samples | `data/42.28pct__libevent_core-2.1.so.7.0.1__evbuffer_add.asm.txt` 第 3–7 行 |
| dso / symbol（2） | `bench_kvrocks_evbuffer_add` / `main`，`overhead` 26.95%，1345 samples | `data/26.95pct__bench_kvrocks_evbuffer_add__main.asm.txt` 第 3–7 行 |
| dso / symbol（3） | `libc.so.6` / `__memcpy_kunpeng950`，`overhead` 27.47%，1371 samples | `data/27.47pct__libc.so.6____memcpy_kunpeng950.asm.txt` 第 3–7 行 |

> 表中的 `.asm.txt` 与 spec 文件名取自本任务 标定项目素材 下的原始素材，仅作溯源锚点；
> 迁移为独立 skill 后这些文件不随包分发，引用只用于说明数字从哪来。

三份文件共用同一 `perf.data`，所以它们的 self `overhead` 可以相加做覆盖检查。
`--percent-limit 10` 意味着占比 <10% 的符号没被列出，这就是后面要显式写出的"未归因余量"。

## 2. 归因链 A：`evbuffer_add` 42.28%

符号内 Top 指令（原值，符号内口径）：

| 指令 | 符号内占比 | 位置（上下文） |
|---|---|---|
| `b20c ldr x3,[x23,#40]` | 26.44% | copy 主干：加载 memcpy 目标基址 |
| `af9c ldr x19,[x23,#8]` | 12.45% | 链结构字段加载（空间计算用） |
| `af8c ldr x0,[x20,#16]` | 8.44% | 链索引/指针链加载 |
| `b06c ldr x0,[x20,#120]` | 8.11% | copy 后回调检查 |
| `b0ac ldp x19,x20,[sp,#16]` | 7.98% | 函数出口恢复寄存器 |
| `af4c stp x23,x24,[sp,#48]` | 4.66% | 序言保存寄存器 |
| `af44 stp x21,x22,[sp,#32]` | 4.64% | 序言保存寄存器 |
| `afb4 b.ls b20c` | 3.14% | 空间足够 → 跳 copy 主干 |
| `af90 ldr x23,[x0]` | 3.00% | 链指针解引用 |
| `af3c stp x19,x20,[sp,#16]` | 2.97% | 序言保存寄存器 |

- **最大单条 26.44%** 是 copy 主干入口的基址加载，紧接 `b21c add`、`b220 bl memcpy@plt`
  （该 `bl` 自身 0.00%）。机制假设只能写成"memcpy 目标基址的加载链（可能含调用前等待）"，
  不能写成"这条 load 指令本身慢 26.44%"。
- **前四条加总约 55.44%**（26.44 + 12.45 + 8.44 + 8.11，逐项相加，符号内口径），
  说明这个符号的成本集中在"链遍历 + copy 基址 + copy 后回调"三段，而不是序言/出口。
  序言 `stp` 三条合计 12.27%（4.66+4.64+2.97），出口 `ldp` 7.98%，这类入口/出口高占比
  常见于调用点聚合与 skid，写机制前先排除。
- **同一源码字段多份指令**：回调检查字段 `[x20,#48]` 在 `af54`（0.28%）与 `b088`（2.86%）
  各加载一次（入口/出口），归因表要逐条列、再按机制合并。
- **copy 后元数据区**：`b224 ldr x0,[x23,#24]`、`b228 add`、`b22c str x0,[x23,#24]` 以及
  `b230 ldp x0,x19,[x20,#24]`（2.56%）——这正是设计文档所说的"copy 后重载 `chain->off`"
  指令区；在本份采样里它的占比很低（0.00%/2.56%），与下面设计文档的 17.29%、12.77%
  来自不同轮次，**不能互相印证**。

## 3. 归因链 B：`main` 26.95%（benchmark harness）

| 指令 | 符号内占比 | 位置 |
|---|---|---|
| `400dc0 cmp x0,#0x4` | 44.20% | 长度分发判断 |
| `400e28 mov x1,x25` | 18.61% | 五字节分支的调用前参数准备 |
| `400e18 add x0,x0,x0,lsl #2` | 12.43% | 长度取模/索引计算 |
| `400dd0 cmp x0,#0x7` | 5.07% | 长度分发判断 |
| `400dfc add x27,x27,#1` | 4.63% | 循环计数 |
| `400ed8 adrp x1,…` | 4.27% | 取字符串常量地址 |
| `400df0 mov x0,x19` | 3.75% | 调用前参数准备 |
| `400fc4 ldr x1,[sp,#104]` | 2.82% | 分支取 buffer 指针 |

- 这个符号是**微基准的 harness**，不是库代码。它在总样本里占 26.95%，说明"把 evbuffer_add
  放大到 42.28%"的同时，长度分发与调用准备的固定开销也被一起放大；写报告时要把
  harness 开销单列，不能算成库的优化空间。
- `400e34 bl evbuffer_add@plt` 自身 0.00%，而前一条 `400e28` 18.61%：典型 skid/调用点聚合，
  样本落在调用前一条指令上。这条现象是"不能把热点指令直接等同慢指令"的最好例证。

## 4. 归因链 C：`__memcpy_kunpeng950` 27.47%

| 指令 | 符号内占比 | 位置 |
|---|---|---|
| `99f24 ld1b {z1.b}, p1/z, [x1,#1,mul vl]` | 41.94% | 短拷贝（≤128B）SVE 第二向量加载 |
| `99f2c st1b {z1.b}, p1, [x0,#1,mul vl]` | 26.19% | 对应存储 |
| `99f18 whilelo p0.b, xzr, x2` | 15.07% | 谓词生成 |
| `99f64 stp q2,q3, [x5,#-32]` | 8.00% | 中长拷贝尾部存储 |
| `99f70 ret` | 1.66% | 返回 |

- 分支结构：`99f04 cmp x2,#0x80` + `99f08 b.hi 99f80` 决定 ≤128B 走 `99f0c`–`99f30` 的
  SVE 两向量路径。该路径三条指令合计约 83.20%（41.94 + 26.19 + 15.07，逐项相加），
  说明 memcpy 的热点在**短拷贝路径**，不在大块循环。
- 机制假设：短拷贝走 SVE 谓词路径，成本由两条向量访存 + 谓词生成构成；与归因链 A 的
  "copy 主干基址加载"呼应，copy 成本分布在调用者（42.28% 里的 26.44%）与被调 libc
  （27.47% 里的 83.20%）两侧。
- **符号视图不一致**：头部写 `# symbol: __memcpy_kunpeng950`，而 annotate 反汇编标签是
  `0000000000099f00 <__memcmpeq@@GLIBC_2.35+0x900>`。这是 ifunc/local 符号视图差异，
  归因表两套名字都记录；根因判定不在本 skill（见边界/待验证）。

## 5. 三段能否解释总时长

42.28 + 26.95 + 27.47 = **96.70%**（self 口径，逐项相加），余约 3.30% 为
`--percent-limit 10` 过滤掉的尾部。结论：在这份**微基准**里，evbuffer_add 及其 copy 路径
覆盖了绝大部分周期；但"覆盖"不等于"可优化"——该符号的样本里 26.44% 落在 copy 基址加载上
（可能含调用前等待），真正可动的候选面是短拷贝路径与 copy 后元数据重载。

## 6. 设计文档给的机制归因（不同轮次，单独成行）

| 来源 | 数字 | 含义 | 条件 |
|---|---|---|---|
| len5 spec L10 | 67.91% | cycle-5 profile 归到 short leaf 的周期占比 | cycle-5 构建 + 该微基准 |
| len5 spec L10–13 | 50% | 五字节调用占 benchmark 的比例 | 同一微基准 |
| len5 spec L13 | 17.29% | leaf 样本中 copy 后 `chain->off` 依赖加载的占比 | cycle-5，leaf 样本口径 |
| short-metadata spec L10 | 12.77% | cycle-7 baseline 中短拷贝后重载 `chain->off` 的 leaf 样本占比 | cycle-7，leaf 样本口径 |

这四个数字与第 2 节的 42.28%/26.44% 来自不同轮次/口径，只能各自成行；
任何把它们相加或互证的写法都是口径错误（详见坑表）。

## 7. 期望 codegen 差异清单（从设计文档转写）

| id | 改动 | 类 | 指令模式 | 判定 |
|---|---|---|---|---|
| D1 | 五字节直通路径（len5 spec） | 应出现 | five-byte-first AArch64 直通路径，先于多宽度路径出现 | 反汇编中能看到直接五字节路径，且功能路径可达 |
| D2 | 同上 | 应消失 | copy 后 `chain->off` 的依赖重载（设计文档归因为 17.29% leaf 样本） | 按符号 + 分支条件 + 基本块/数据依赖定位同一逻辑路径后不再出现该重载模式；不得按旧地址区间判定（指令增删会使模式移位） |
| D3 | 同上 | 应不变 | 其他短长度的既有实现；非 AArch64 代码 | 反汇编对照无差异 |
| D4 | 短元数据缓存（short-metadata spec） | 应消失 | 短拷贝后的两处 post-copy reload（`chain->off` 与 `buf->total_len`） | 两处重载都不再出现 |
| D5 | 同上 | 应出现 | copy 前取快照、copy 后从快照赋值（不再从内存重载） | 指令形态符合且数据依赖闭合 |
| D6 | 同上 | 应不变 | eligible lengths 2/4/6、guards、copy 先于元数据更新、rejected cases 仍 tail-call `evbuffer_add_general_`、五字节 helper、非 AArch64、ABI/allocation/callback | 逐条对照无差异，或差异可解释 |

验收阈值（属 `verify-optimization`）：两份 spec 都要求 11 组配对（11-pair）算术平均的
`evbuffer_add` 收益 > 2%，且 `readln`、`drain`、`readcb`、`writecb` 各自回归 ≤ 1%。
本 skill 只负责证明"指令确实变了"，不判这两个阈值。

## 8. 复验方法（可直接照做）

1. 用与基线相同的构建选项重编，记录新 build-id（与旧 `perf.data` 的 build-id 并列）。
2. 同机器、同负载命令、同采样事件重录（记录样本数，与 2112/1345/1371 对照量级）。
3. 导出新 annotate，按归因表 id 对账：D2/D4 的模式消失了吗？D1/D5 出现了吗？D3/D6 有无
   无法解释的差异？
4. 结论三态入库；性能阈值与全量功能测试交 `verify-optimization`。
5. 新旧两套 `.asm.txt` 与 `expected-codegen-diff.md` 同目录归档，禁止覆盖旧证据。

## 9. 口径对照：同一函数在不同负载下的占比（不可混用）

`docs/标定项目记录` 记录的是 ~2026-06-26 的 Redis 全链路分析，与本节微基准不是同一负载：

- 热点分布：`Redis::Request::tokenize`（核心操作 `evbuffer_readln`）5%，libevent
  `evbuffer_add` 3.5%，`rocksdb::DBImpl::GetSnapshotImpl & ReleaseSnapshot` 4%。
- `tokenize` 接口：350 ns/op vs 180 ns/op；malloc+free 热点占比 18% vs 4%（950 vs 9755 对比），
  `free` 阻塞指令 `lsr`/`ldr` 占比 65%；perf stat cache-misses 644832 vs 402063。
- 2026-07-09 记录的两个差异点：静态链接 vs 动态链接（950 有提升、9755 无明显变化）、
  evbuffer_add 的真实结构体布局/指针链（950 劣势明显、9755 不受影响），且原文明确
  "仍有其他点未识别"。

用途只有一个：说明函数级占比随负载/机器口径变化（3.5% ↔ 42.28%），所以归因表必须带
条件列、必须按负载分表。950 vs 9755 的两个差异点是**待验证假设**，不是已闭环归因。
