# 测量陷阱清单（含实证）

> 每一条都曾在真实 ZipNN 优化流程中造成过错误归因或假结果。按"最容易踩"排序。

## 1. `compress()` 会原地修改输入张量（BF16 / FP16 / FP32）

### 现象

```python
t = torch.randn(1 << 20).to(torch.bfloat16)
pristine = t.clone()
z = ZipNN(method="huffman", input_format="torch", threads=1)
c = z.compress(t)
torch.equal(t, pristine)      # False —— 输入被改了
d = z.decompress(c)
torch.equal(d, pristine)      # True  —— 往返仍然无损
torch.equal(d, t)             # False —— 但和"当前的 t"不相等
```

位级证据（BF16，高字节被改、低字节保留）。方向已用 `prepare_data.reorder16` 逐值回放核对：`F(原始) = compress 后`。

| 原始 uint16 | compress 后的同一位置 | 回放校验 |
|---|---|---|
| `0xbde5` | `0x7be5` | `reorder16(0xbde5) == 0x7be5` |
| `0xbefe` | `0x7dfe` | `reorder16(0xbefe) == 0x7dfe` |
| `0x3e27` | `0x7c27` | `reorder16(0x3e27) == 0x7c27` |

高字节 `0xbd → 0x7b`（符号位被移走、指数左移一位），低字节 `0xe5` 不变——但注意低字节的 bit7 语义变了：重排后它装的是原符号位，重排前装的是指数的最低位，只是这三个样本恰好 `sign == exp 的 LSB` 才看起来"保留"。另一次实机运行的样本是 `0xbf52 → 0x7ed2`（`reorder16(0xbf52) == 0x7ed2`），低字节 `0x52 → 0xd2` 明显变化，可作为对照。

> 这张表曾被写反（两列互换），且因为"低字节保留"的叙述在反向下也恰好成立而没被发现。因此 `cases/script-contract/test_scripts.py` 里有一条回放断言，把表中每个样本过一遍 `reorder16` 校验方向，防止再次翻转。

### 机制

C 侧的位重排**直接作用于调用方的缓冲区**：

- `csrc/data_manipulation_dtype16.c:68` —— `bits_mode == 1` 时 `reorder_all_floats_dtype16(src, len)`，`src` 是张量的 `Py_buffer`；
- `csrc/data_manipulation_dtype32.c:224` —— FP32 同理 `reorder_all_floats_dtype32(src, len)`；
- FP8 路径（`split_bytearray_dtype8`，`bytes_mode == 10`）是纯拷贝，**不改输入**——这也是 FP8 恒等拷贝惰性化杠杆安全的前提。

### 后果与纪律

1. **无损参照必须在 `compress()` 之前克隆**。否则比较的是"被重排过的输入"与"正确还原的原始数据"，得到假的"数据不一致"，进而误判优化引入了 bug。
2. **同一张量对象不得二次压缩**。实测：第一次 `len(c) = 1,388,492`，对已被重排的对象再压一次得 `len(c2) = 1,423,182`（+2.5%），且 `decompress(c2)` 与原始数据、与当前 `t` **都不相等**——即静默数据损坏，不只是压缩率漂移。
3. **压缩率对比必须每次用新克隆的相同数据**。否则"优化后压缩率变了"可能只是重复压缩的假象。
4. `bench_zipnn.py` 已内建检测：compress 后比对输入与参照，若被改动则在 JSON 里记 `input_mutated_inplace: true` 并 WARN。自定义 harness 需要自己实现同样的克隆纪律。

## 2. 命名空间包遮蔽：测的到底是哪份代码

在仓库根目录运行脚本时，cwd 下的 `zipnn/` 源码目录会遮蔽已安装的 `zipnn` 包；而 C 扩展 `zipnn_core` 只存在于编译产物中。两种典型故障：

- `import zipnn` 拿到源码目录，但 `zipnn_core` 找不到或拿到旧 `.so`；
- 改了 C 代码、重编了，但基准跑的是另一份产物，收益"测不出来"。

纪律：

```bash
python3 -c "import zipnn, zipnn_core; print(zipnn.__file__); print(zipnn_core.__file__)"
```

**每次基线与每轮 A/B 之前都核对这两条路径**并记进测量记录。`loop_bench.sh` 的 A/B 模式已内建这项校验：每轮打印实际加载路径，不在目标 variant 树下就 WARN 并以非零退出。

## 3. 构建产物新鲜度：假 bug 的头号来源

- `.so` 的 mtime 必须晚于所有 `csrc/*.c`；
- `pip install -e .` 中断后旧产物可能仍在原位并可正常 import；
- checkout / 清理脚本 / 环境还原可能把已修复的源文件回退到上游形态（本仓库真实发生过：`PyMethodDef` 哨兵修复被还原后，解压报"流内容 16 字节错位"的假象，重新应用修复并重编后现象消失）；
- 跨机复测不要传输 `.so`（与架构绑定），在目标机重编。

判据：任何"无法用代码解释"的现象，先做产物新鲜度与加载路径核对，再做代码归因。

## 4. 绑核与线程数是两个独立约束

`taskset -c 0` 只限制进程能跑在哪些核上，**不会减少 ZipNN 内部线程数**。默认 `threads=16` 时绑单核 = 16 个 worker 挤在一个核上，得到的是"上下文切换 + 缓存争用"的数字，不是单核吞吐。

- 单核口径：`taskset -c N` **且** `threads=1`；
- 并发口径：放开 affinity **且** 每 worker 绑一个核（`parallel_bandwidth.py` 的做法），或 `threads=N` 不绑核（但无法排除迁移与 NUMA 效应）；
- `bench_zipnn.py` 在"只允许 1 个 CPU 但 threads≠1"时 WARN，在"threads=1 但未绑核"时也 WARN（调度迁移引入波动）。

选物理核要先探测 SMT 拓扑（不同机器兄弟核编号规律不同，有相邻编号与间隔编号两种）：

```bash
lscpu | grep -E "Architecture|CPU\(s\)|Model name|Thread|Core|Socket|NUMA"
cat /sys/devices/system/cpu/cpu0/topology/thread_siblings_list   # 例：0,192 → 间隔编号
```

## 5. 单位口径：MB/s 实为 MiB/s

既有基线记录的 "MB/s" 按 `bytes / 1024²` 计算（MiB/s），而压缩率按十进制字节比。混用会引入 ~4.9% 的系统偏差——正好是"小幅收益"的量级，足以制造假结论。

纪律：脚本保持与既有记录一致的口径（`bench_zipnn.py` 内部 `MB = 1024*1024`），换口径必须整体重测并在记录里标注。

## 6. 冷启动与预热

首次解压包含页错误、DTable 重建、代码路径首次取指。`bench_zipnn.py` 固定"压缩 1 次 → 预热 1 次解压（丢弃）→ N 次计时"。不预热时首轮可比稳态慢数倍，若迭代次数少（N=3）会把均值显著拉低。

## 7. 内核页清零混进"解压成本"

perf 采样中 BF16 解压有 9.4% 落在内核页清零——输出缓冲每次新分配时，内核必须清零页面。这部分不是 zipnn 的代码成本，但会计入端到端时延。

判别方法：对比"每次新分配输出"与"复用输出缓冲"两种 harness 的时延差；或在 perf 里看 `clear_page`/`zeroing` 类符号占比。归因时单列为"分配/内核"层，不要计入内核优化收益。

## 8. `type=0` 回退块对吞吐的影响

zipnn 对**每条流的每个 chunk** 独立判定压缩是否有收益（`compSize < uncompSize * compression_threshold`，默认 0.95），判据落在 `compChunksType[b][current_chunk]`；无收益的「流 × 块」以原始形式存储（`type=0`），解压时直接指向压缩流、**不走 Huffman 解码**。

后果：

- 高熵数据（如 FP8 E4M3 的尾数-dominated 流）会有较高回退率，解压"变快"是因为跳过了解码，不是代码变快；
- **回退粒度是「流 × 块」，不是「块」**。多流 dtype 下按整块合计估算会漏报：BF16 一条流接近随机、另一条高度可压时，两条流的合计可能通过阈值，而随机流实际会单独回退。实测合成 BF16 16MB：近随机的 `byte0` 流 **64/64 块全部回退**、低熵 `byte1` 流 0 块回退，而按整块合计的口径报"0 块回退"。`prepare_data.py` 按「流 × 块」统计（`type0_fallback_stream_blocks` 与 `chunks_with_any_fallback` 分开报），回退流的成本按原始大小计入估算；
- 因此吞吐必须与压缩率、回退率一起解读（`--threshold` 可调）；
- 改动 `compression_threshold` 会同时改变压缩率与输出位流 —— 属格式/配置变更，不得混入性能提交。

## 9. 合成数据的两个陷阱

1. **分布陷阱**：`torch.randn` 转 BF16/FP8 后的熵远高于真实 KV Cache/权重，压缩率与解码吞吐都不可比。合成数据只能验证链路是否跑通（脚本会 WARN），不能下结论。
2. **种子陷阱**：不固定种子时，多轮之间负载本身就变了。实测未固定种子的两轮合成 BF16 压缩率为 1.5105x 与 1.5106x —— 差异极小但足以触发"压缩率不一致"告警，掩盖真实的非确定性问题。`bench_zipnn.py --synthetic` 固定 `torch.manual_seed(1234)`。

## 10. 并发带宽测试的内存与争用

- **内存预算要按副本数算，不是按 worker 数算**：父进程持有 1 份负载，每个子进程 spawn 反序列化得 1 份、`compress` 前还要克隆 1 份（因为 `compress` 会原地重排输入，见 §1），即 `1 + 2×workers` 份。只按 1 份/worker 估算会把峰值低估约 2~3 倍：192 核 × 64MB 估 12GB 而实际 24GB；`--per-worker-mb 256` 时估 48GB 放行、实际 147GB → 必然 OOM，而"预估过大就拒绝执行"正是该脚本唯一的防线。`parallel_bandwidth.py` 按副本系数估算，超 `--mem-budget-gb` 时拒绝并给出可用的 `--per-worker-mb` 上限；worker 内也通过复用参照与 `compress` 后立即 `del` 克隆把每 worker 从 3 份压到 2 份。
- **张量切片按元素不按字节**：`tensor[:n]` 的 `n` 是元素数。要切到 X 字节必须除以 `element_size()`，否则实际驻留是预期的 2~4 倍（该 bug 会让内存预算与 MB/s 同时错）。
- **聚合带宽必须来自同步窗口**：各 worker 独立启动、独立预热、各自取最快一轮，再把结果相加——即使两个 worker 的测量窗口完全错开也会报告"两核总带宽"，系统性高估。正确做法是用 Barrier 让所有 worker 同时进入计时段，聚合带宽 = 窗口内总字节 / 公共窗口墙钟（各 worker 墙钟的最大值）；每核峰值另列，**不可相加当聚合值**。压缩发生在 barrier 之前，其"总和"只能标注为非同步的量级参考。
- **`all-physical` 选核必须与 affinity 掩码取交集**：兄弟核组来自 sysfs，可能包含掩码外的 CPU。鲲鹏机器兄弟核是间隔编号（`cpu0` 的兄弟是 `cpu192`），在 `taskset -c 192` 下 `min(group)=0` 就不可绑定 → worker 绑核失败。
- **绑核失败不能让父进程挂死**：`os.sched_setaffinity` 抛 `OSError` 时若发生在 `try` 之外，子进程直接死亡且不投递结果，父进程会在无超时的 `q.get()` 上永久阻塞（内存也不释放，只能手工 kill）。worker 内绑核必须在 `try` 内、失败时上报并 `barrier.abort()` 释放其他 worker；父进程用带超时的 `q.get()` 收集，并对未返回的 worker 检查 `exitcode`/`is_alive()`。
- **SMT 兄弟核**：同时占用一个物理核的两个线程时，单 worker 带宽会被压低，聚合带宽不代表物理核能力。用 `--cpus all-physical`。
- **不均衡判读**：`dec_imbalance = max/min` 明显 >1，或 median 远低于单核基线 → 存在争用（SMT / NUMA 跨节点 / 内存带宽饱和）。先排除争用，再谈扩展性。

## 11. 小载荷场景用吞吐基准定优先级

数百 MB 的循环基准会把每次调用的固定成本（线程创建/join、调用边界、分配）摊薄到不可见。4KB 级调用下固定成本可占端到端 ~47%（鲲鹏 920G 实测 pthread create+join ≈13.1 µs / 27.7 µs）。

纪律：先跑 `lat_breakdown.py` 的 `sizes` 步骤拿到 `fixed` 与 `slope`，再决定优化预算投向机制层还是内核层。

## 12. A/B 对比的三个假阳性来源

1. **只校验包装层，不校验 C 扩展**：两棵源码树若都加载同一个已安装的 `zipnn_core`，`import zipnn` 的路径检查照样通过，而 A/B 比的是同一份 C 扩展——被测对象根本没变。必须在**计时进程内**同时记录并校验 `zipnn.__file__` 与 `zipnn_core.__file__`（`bench_zipnn.py` 写进 JSON 的 `env`，`loop_bench.sh` 校验两者都落在 variant 树下，不符即 WARN 并非零退出）。在另一个进程里 `python3 -c "import zipnn"` 检查不算数。
2. **复用输出目录读入陈旧轮次**：汇总用通配符扫目录时，先跑 5 轮再跑 2 轮会把旧的 round3~5 一起算进中位数；单配置汇总还会匹配到旧的 A/B 文件。`loop_bench.sh` 把本次写出的 tag 记在 `<out>/.this_run_tags`，汇总只读该清单。
3. **无损校验失败不进退出码**：`bench_zipnn.py` 在无损失败时是"先写 JSON 再 `die(1)`"，所以"JSON 存在"不等于"该轮成功"。必须透出子进程退出码（管道会吞掉，用 `PIPESTATUS`），并让汇总在发现任何一轮 `lossless=False` 时非零退出、且**把这些轮次排除出 min/median/max 与配对比值**。另外要区分 `False`（校验失败）与 `None`（`--no-verify` 或仅压缩场景，未校验）——把 `None` 当通过是另一种假阳性。

## 13. 无损门禁必须位精确，不是数值相等

对浮点张量直接用 `torch.equal` 有两个方向的错误：

- **放过位变化**：`+0.0` 与 `−0.0` 数值相等但位模式不同，无损压缩必须位精确，这类变化应当判失败；
- **误判正确往返**：`NaN != NaN`，位模式完全相同的 NaN 往返会被判为失败。

正确做法：取连续 `uint8` 视图后逐字节比较（`bench_zipnn.verify_lossless` 即如此），长度不等直接判失败。输入原地修改检测（§1）也要用同一口径，否则"输入是否被改"本身就会给出错误答案。

## 14. 静态自比对测不出运行时拒绝

脚本的 dtype 别名表、分派表可以与被测库的实际支持范围脱节，而静态检查（"表里有没有这个 key"）永远通过。实例：ZipNN v0.5.4 的 `compress_torch_numpy_byte`（`zipnn/zipnn.py:816-835`）对非浮点 dtype 一律 `raise ValueError`（唯一有分支的 uint32+numpy 自身也先 `raise`），因此 `uint8`/`int8` 是**运行时死路径**；而脚本与文档全链都宣称支持，实测 `--dtype uint8` 是未捕获崩溃（退出码 1）而不是干净的参数错误（退出码 2）。

纪律：

1. 声称支持的每个取值都要**真跑一次**，不能只做静态自比对；
2. 不支持的取值在参数归一化层就以退出码 2 明确拒绝，并说明是哪一版库的哪一处限制，不要让它跑到库里才崩；
3. 文档、CLI help、分派表、用例四处同步收口，避免其中一处继续宣称支持。
