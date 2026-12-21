---
name: zipnn-bench-protocol
description: >
  工作场景：为 ZipNN 无损压缩库建立可复现的性能基线与调优证据——负载画像（dtype →
  实际 Huffman 输入流 → 每流熵 → 压缩率估算）、单核吞吐与无损门禁、多轮波动与
  ABBA 交错 A/B、整机每核绑定并发带宽、小载荷时延分解，以及跨架构多机复测口径。
  配套脚本 prepare_data.py、bench_zipnn.py、loop_bench.sh、parallel_bandwidth.py、
  lat_breakdown.py。核心能力：把"数据本身不可压"与"代码慢"分开、把收益与噪声带分开、
  把内核成本与调用机制成本分开。不适用：非 ZipNN 项目的基准测试；只解释 benchmark
  代码不运行；以压缩率为目标的格式重设计。
---

# ZipNN 基准测试工程协议

为 ZipNN 性能工作提供可信的测量基础设施：同一数据、同一构建、同一绑核口径下的压缩率与吞吐，以及供归因用的时延分解与并发扩展证据。本 Skill 是 `zipnn-compression-optimization` 的测量底座，也独立用于基线建立与回归检测。

三条贯穿全协议的判据：

1. **压缩率是确定性的、机器无关的**——三机不一致即实现有非确定路径，先查实现再谈性能；
2. **收益必须超过该机噪声带才可判定**——否则记为"方向正确、量级待复核"；
3. **无损门禁未过的吞吐数字没有意义**——每轮都要校验，不是只在第一轮。

## 构建与产物核对（每次基线前）

```bash
pip3 install -e .                      # 编译 C 扩展（-O3 -Wall -Wextra）
python3 -c "import zipnn, zipnn_core; print(zipnn.__file__); print(zipnn_core.__file__)"
ls -l --time-style=+%F_%T zipnn_core*.so csrc/*.c     # .so 必须晚于全部 csrc/*.c
```

两条必查项（都曾造成过假 bug 与假收益）：

- **包遮蔽**：在仓库根运行时 cwd 的 `zipnn/` 目录会遮蔽已安装包，而 `zipnn_core` 只存在于编译产物中。上面第二条命令打印的两个路径必须都指向预期的树；A/B 时两棵树各自核对。
- **产物新鲜度**：`.so` 的 mtime 必须晚于所有 `csrc/*.c`。任何"无法用代码解释"的现象（数据错位、收益消失）先做这项核对，再做代码归因。

跨机复测**不要传输编译产物**（`.so` 与架构绑定），在目标机重新编译。

## 负载画像（scripts/prepare_data.py）

优化前必须回答：这份数据在 zipnn 的 dtype 分派下会被拆成几条流、每条流多少熵、理论上能压到多少。脚本严格复刻 C 侧分流规则（`csrc/data_manipulation_dtype16.c` / `dtype32.c` 的位重排 + 平面分流），因此估算对应 HUF 的**实际输入**：

```bash
python3 scripts/prepare_data.py kv_e4m3.pt --slice-mb 8 --json profile.json
python3 scripts/prepare_data.py kv_bf16.bin --dtype bf16 --no-slice
```

输出：zipnn 分派参数（`num_buf` / `byte_reorder` / `bit_reorder` / chunk 上限）、每流字节数与全局熵、top-k 符号覆盖率、**逐 chunk order-0 估算压缩率**、全局 order-0 参照、`type=0` 回退统计。

`type=0` 回退按 **「流 × 块」粒度**判定，与 C 侧 `compChunksType[b][current_chunk]` 一致——不能按整块合计：BF16 一条流接近随机、另一条高度可压时，合计可能通过阈值，而随机流实际会单独回退为原样存储。回退流的成本按原始大小计入估算（不是熵估算），否则压缩率被高估。实测示例（合成 BF16 16MB）：近随机的 `byte0` 流 **64/64 块全部回退**，低熵的 `byte1` 流 0 块回退，而按整块合计的旧口径会报"0 块回退"。

估算精度已用四组负载交叉校验（估算恒略乐观，因为真实 Huffman 是整数码长且每 chunk 带表/头开销），偏差稳定在 +0.5~1.0%：

| 负载 | 逐 chunk 估算 | 实测压缩率 | 偏差 | 全局 order-0 参照 |
|---|---|---|---|---|
| FP8 E4M3 KV Cache 256MB | 1.179x | 1.172x | +0.6% | 1.129x |
| FP8 E5M2 KV Cache 256MB | 1.361x | 1.348x | +1.0% | 1.294x |
| BF16 真实 KV 分布 8MB | 2.305x | 2.2812x | +1.0% | 1.753x |
| BF16 合成正态 16MB | 1.517x | 1.5105x | +0.5% | 1.521x |

合成 BF16 一行的估算已计入 `type=0` 回退：其近随机平面在 64/64 块上都压不动，回退流按原始大小计成本。若只做纯熵估算（不计回退）会得 1.5215x、偏差 +0.7%——计入回退后偏差收窄到 +0.5%，这也是「回退流成本必须按原始大小计」的实证。

判读（这是本脚本的主要价值）：

- **实测 ≈ 逐 chunk 估算** → 编码侧已接近该数据的 order-0 极限，继续优化编码无收益，杠杆在拷贝/建表/调用边界；
- **实测明显低于估算** → 编码路径有问题（码长分配、chunk 切分、`type=0` 回退过多）；
- **实测高于全局参照** → 数据非平稳，per-chunk 自适应表在起作用，**不要把"超过全局熵"误判为实现错误**（FP8 KV Cache 就是这种情况：实测 1.172x > 全局 1.129x）；
- **估算本身接近 1.0** → 数据接近不可压，"提升压缩率"要换 dtype 分组策略或换 codec，不是热路径优化；
- 每流熵直接解释带宽差异：E4M3 单流 7.09 bit（top16 覆盖 21.9%）vs E5M2 6.18 bit（top16 覆盖 38.8%）——熵越低码越短、DTable 越小、解压越快。

安全前置：`.pt` 是 pickle 格式，脚本固定 `torch.load(..., weights_only=True)`，torch < 2.6 直接报错退出；输入文件只能来自本机可信产出或已校验哈希的来源。

## 单核吞吐与无损门禁（scripts/bench_zipnn.py）

口径与 ZipNN 官方 `tests/test_decompress_throughput.py` 一致：**压缩 1 次 → 预热 1 次解压（不计入）→ N 次解压迭代（逐次计时）→ 无损校验**。

```bash
# 单物理核口径：绑核与线程数必须同时约束
python3 scripts/bench_zipnn.py --data kv_e4m3.pt --cpu 0 --threads 1 -n 5 \
        --tag baseline --json base.json
taskset -c 0 python3 scripts/bench_zipnn.py --data kv_e4m3.pt --threads 1 -n 5
```

输出 JSON 含 `ratio`、`compress_mb_s`、`decompress_mb_s_{avg,median,peak,min}`、`spread_pct`、`decidable`、`lossless`、`input_mutated_inplace`、`cpus_allowed`、`env`。

口径纪律：

| 项 | 规定 | 违反后果 |
|---|---|---|
| 绑核 + 线程数 | `--cpu N` 与 `--threads 1` 同时给（或外部 `taskset` + `--threads 1`） | N 个 worker 挤一个核，数字不可解释；脚本会 WARN |
| 吞吐单位 | 标记 MB/s，实际按 MiB（1024²）计算 | 与既有基线记录不可比；换口径需整体重测 |
| 压缩率 | 原始字节 / 压缩字节，与吞吐分开记录 | 压缩率与机器无关，混在一起会掩盖非确定性 |
| 无损参照 | 必须在 `compress()` **之前**克隆 | `compress()` 会原地重排 BF16/FP16/FP32 输入，参照被污染 → 假的"数据不一致" |
| 预热 | 首次解压不计入 | 冷启动压低均值 |
| 离散度 | 报 `spread_pct` 并与 `--noise-band` 比较 | 单次运行的小幅"收益"不可判定 |

参考运行（x86 Zen4 EPYC 9654，单核 cpu0，FP8 E4M3 256MB，`--threads 1 -n 3`，**源码树 = v0.5.4 + 两项已验证杠杆的优化分支**，harness = 本 skill 的 `bench_zipnn.py`）：`ratio=1.172x`、compress 467.7 MB/s、decompress avg 880.2 / peak 887.0 MB/s、spread 1.64%、lossless=True。

两个用法与一个陷阱：

- **压缩率可跨机跨树直接对比**：1.172x 与 `cross-arch-3machine.md` 表中 aarch64/Zen4/Zen5 的既有记录完全一致——压缩率是确定性函数，与 CPU 和编译产物无关，可用作实现等价校验。
- **吞吐不可跨树对比**：同机同负载的 Zen4 **基线**（上游 v0.5.4，见 `cross-arch-3machine.md`）是 compress 429.6 / decompress 749.6 MB/s，而本参考运行是 467.7 / 880.2，差 +8.9% / +17.4%——远超 Zen4 ±0.1~0.3% 的噪声带，因为它测的是**含两项杠杆的优化树**，不是基线。880.2/749.6 = 1.17 恰与杠杆 2 的收益量级（+20~21%）相当。
- **陷阱**：引用任何参考运行都必须同时标注源码树（上游基线 / 优化分支）与 harness，否则后续 A/B 的起点会错掉一整个收益档。

## 多轮波动与 ABBA 交错 A/B（scripts/loop_bench.sh）

```bash
# 单配置：N 轮重复，输出 min/median/max 与跨轮离散度
bash scripts/loop_bench.sh -r 5 -o results/base -- --data kv_e4m3.pt --cpu 0 --threads 1

# A/B：两棵源码树交错运行（ABBA 平衡顺序），输出配对比值中位数
bash scripts/loop_bench.sh -r 4 -o results/ab \
     --variant base:/path/to/zipnn-baseline \
     --variant opt:/path/to/zipnn-optimized \
     -- --data kv_e4m3.pt --cpu 0 --threads 1
```

内建纪律：

1. **ABBA 顺序**：奇数轮 A→B、偶数轮 B→A，平衡时间漂移与热态累积；
2. **在计时进程内校验模块来源**：`bench_zipnn.py` 把 `env.zipnn` 与 `env.zipnn_core` 两个 `__file__` 写进自己的 JSON，`loop_bench.sh` 校验**两者**都落在该 variant 树下。只检查 `zipnn` 包装层不够——两棵树共用同一个已安装的 `zipnn_core` 时路径检查照样通过，A/B 比的是同一份 C 扩展（最常见的 A/B 假阳性）。不符即 WARN 并以非零码退出；
3. **配对比值中位数**：收益口径是逐轮 `B/A` 的中位数，不是两侧 median 相除（后者混入轮次间漂移）；
4. **无损是硬门禁**：任一轮 `lossless=False` → 退出码 1，该轮排除出 min/median/max 与配对比值；`lossless` 为 null/缺失（`--no-verify` 或 `--scenario compress`）单独报"未校验"，**不等同于通过**。`bench_zipnn.py` 的退出码经 `PIPESTATUS` 透出（它在无损失败时是先写 JSON 再 `die(1)`，只看"JSON 是否存在"会把失败轮次当成功）；
5. **只汇总本次运行**：本次写出的 tag 记录在 `<out>/.this_run_tags`，汇总按该清单读取。复用 `-o` 目录时（先跑 5 轮再跑 2 轮）通配符会读入旧轮次并改变中位数；
6. **变体个数只接受 0 或 2**：传入 ≥3 个 `--variant` 直接 `exit 2`，不静默降级为单配置（那会让变体树从未被测量而退出码仍为 0）。

汇总还会检查跨轮压缩率是否一致：不一致即 WARN（无损库的压缩率应完全确定）。

## 整机并发带宽（scripts/parallel_bandwidth.py）

单核口径回答"一个核多快"，本脚本回答"整机能到多少"，并暴露扩展效率问题。

```bash
python3 scripts/parallel_bandwidth.py --cpus all-physical --data kv_e4m3.pt --per-worker-mb 32
python3 scripts/parallel_bandwidth.py --cpus 0-15 --data kv.pt --json agg.json
```

- `--cpus` 支持 `all` / `all-physical` / `0-15` / `0,2,4`。所有分支的返回值都保证落在当前 affinity 掩码内：`all-physical` 的兄弟核组来自 sysfs，可能包含掩码外的 CPU（鲲鹏机器兄弟核是间隔编号，`taskset -c 192` 下 `min(group)=0` 就不可用），因此先与掩码取交集再选代表核；
- 每 worker 绑定单核、`--threads 1`、持有**独立数据副本**；
- **聚合口径是同步窗口**：各 worker 独立启动、独立预热会让测量窗口互相错开，"把各自最快一轮相加"会高估聚合带宽。脚本用 `Barrier` 让所有 worker 同时进入计时段，聚合解压带宽 = 窗口内总字节 / 公共窗口墙钟（各 worker 墙钟的最大值）。每核峰值（`dec_mb_s_peak`）另列，**不可相加当聚合值**；压缩发生在 barrier 之前，其"总和"明确标注为 `total_comp_gb_s_unsynced`（非同步、仅供量级参考）；
- **内存前置按实际副本数估算**：父进程 1 份 + 每 worker 2 份（spawn 反序列化 + compress 前克隆，因为 compress 会原地重排输入），即 `1 + 2×workers` 份切片；默认切片 64MB/worker，预估超过 `--mem-budget-gb`（默认 64GB）直接拒绝执行并给出可用的 `--per-worker-mb` 上限。只按 1 份/worker 估算会把实际驻留低估约 3 倍，护栏形同虚设；
- 占用 SMT 兄弟核时 WARN（会压低单 worker 带宽，测物理核聚合用 `all-physical`）；
- 输出 `dec_imbalance`（每核峰值 max/min）：明显 >1 或 median 远低于单核基线 → 存在争用（SMT / NUMA 跨节点 / 内存带宽饱和），**先排除争用再谈扩展性**；
- **不会挂死**：worker 的 `sched_setaffinity` 在 try 内，绑核失败按 worker 失败上报并 `barrier.abort()` 释放其他 worker；父进程用带超时的 `q.get()` 收集，对未返回的 worker 检查 `exitcode`/`is_alive()` 后判失败——任何子进程异常退出（含 OOM killer）都不会让父进程永久阻塞。

参考运行（Zen4，4 worker 绑 cpu0/2/4/6，BF16 各 16MB，同步窗口）：聚合解压 10.87 GB/s（窗口 0.012s）、每核峰值 median 2803.5 MB/s、imbalance 1.008x、四 worker 压缩率完全一致。

## 小载荷时延分解（scripts/lat_breakdown.py）

吞吐基准会把固定成本摊薄到不可见。每次调用只有几 KB～几百 KB 时必须单独分解：

```bash
python3 scripts/lat_breakdown.py --data kv_e4m3.pt --size 4736 --cpu 12 --json lat.json
python3 scripts/lat_breakdown.py --data kv_e5m2.pt --steps hot,sizes --no-cold
```

四步：`hot`（端到端 p50/p90）→ `py_vs_c`（直调 `zipnn_core.combine_dtype` 绕过 Python 层，差值即上层成本）→ `sizes`（256B~384KB 扫描 + 线性拟合 `fixed + slope×压缩字节`）→ `cold`（热态 / 4MB 冲刷输入冷 / 64MB 冲刷全冷三档）。

**适用范围**：`py_vs_c` 与 `sizes` 只支持 `num_buf == 1`（FP8 E4M3/E5M2）——多流 dtype 的 header 布局不同，脚本直接报错而不是给出错误的分层数字；BF16/FP32 只用 `hot` 与 `cold`。

**整型 dtype 不可用**：ZipNN v0.5.4 的 `compress_torch_numpy_byte`（`zipnn/zipnn.py:816-835`）对非浮点 dtype 一律 `raise ValueError`（唯一有分支的 uint32+numpy 自身也先 raise），因此 `uint8`/`int8` 是**运行时死路径**。本 skill 的脚本在 `normalize_dtype` 层直接以退出码 2 拒绝，不会跑到 zipnn 才崩；静态自比对测不出这类拒绝，只有真跑一次才暴露。

参考运行（Zen4，cpu12，4736B 原始 → 4134B 压缩）：hot p50 30.0 µs、Python 层 4.3 µs（14.6%）、C 层拟合 fixed 22.4 µs + 936 ns/KB、输入冷 +46.1 µs、全冷 +122.0 µs。方法与结论（含鲲鹏 920G 上 pthread create+join ≈13.1 µs 占端到端 47% 的分解）真源在 `zipnn-compression-optimization` 的 `references/hotspot-attribution.md` §4，本 Skill 只提供可执行入口。

## 噪声带与可判定性

| 平台 | 单核实测波动 | 可判定收益下限（单次口径） |
|---|---|---|
| aarch64 鲲鹏（BF16 CLI 口径） | 可达 ±15% | 需多轮 + 交错 A/B，≤7% 记为待复核 |
| x86 服务器（Zen4 / Zen5） | ±0.1~0.3% | ~1% |

规则：

1. 先测噪声带（同配置重复 N 轮，看 `spread_pct`），再谈收益；
2. 收益 < 噪声带 → 不可判定，不得写进结论；
3. 跨机对比先核对**线程口径**（单核 vs 16 线程差一个数量级，与旧文献对比时尤其容易错）；
4. 多轮取 min/median/max 全部记录，只报均值会掩盖漂移。

## 无损门禁（四项，每轮都查）

1. 压缩率与基线完全一致；
2. 往返逐字节一致（`bench_zipnn.py` 内建，失败即非零退出）；
3. dtype 还原正确（FP8 需 `view(torch.float8_*)` 后比对）；
4. 全量测试通过 + `-Wall -Wextra` 零新增告警 + 泄漏检测无增长（`tests/test_memory_leak.py --iterations 200`）。

## 脚本清单

| 脚本 | 用途 | 关键输出 |
|---|---|---|
| `scripts/prepare_data.py` | 负载画像：dtype 分派、每流熵、逐 chunk 压缩率估算、按「流×块」的 `type=0` 回退统计、切片 | `ratio_est_chunked`、`streams[].global_entropy_bits`、`type0_fallback_stream_blocks` |
| `scripts/bench_zipnn.py` | 单核吞吐 + 压缩率 + 无损门禁（单次运行，逐字节比较） | `decompress_mb_s_median`、`spread_pct`、`lossless`、`env.zipnn_core` |
| `scripts/loop_bench.sh` | N 轮复测与 ABBA 交错 A/B（无损硬门禁、计时进程内校验模块来源、只汇总本次运行） | min/median/max、配对比值中位数 |
| `scripts/parallel_bandwidth.py` | 每核绑定并发聚合带宽（同步窗口）与争用诊断 | `total_dec_gb_s`、`window_s`、`dec_imbalance` |
| `scripts/lat_breakdown.py` | 小载荷时延四步分解 | `hot_p50_us`、`size_fit`、`cold` |

共享约定：所有脚本都接受 `--json` 输出结构化结果（供上层汇总与看护）；`.pt` 一律 `weights_only=True`；绑核用 `--cpu`（`sched_setaffinity`）或外部 `taskset`，两者等价但必须与 `--threads` 配套；合成负载（`--synthetic`）只用于链路自测，脚本会 WARN 且结论无效，元素数按 `itemsize` 换算并真正转换到目标 dtype；吞吐单位一律 MiB（标记 MB/s），跨脚本可直接对照。

**dtype 支持范围**：bf16 / fp16 / fp32 / e4m3 / e5m2。整型（uint8/int8）在 ZipNN v0.5.4 是运行时死路径（`zipnn.py:816-835` 对非浮点 dtype 一律 `raise ValueError`），脚本在 `normalize_dtype` 层以退出码 2 拒绝。

### 路由现状（已知缺口）

本 Skill 与 `zipnn-compression-optimization` 均**尚未接入** `kpbot-code-optimizer` 的场景路由表：按 frontmatter description 直接发现可用，但经统一入口的场景路由不可达，且「压缩 / huffman / fse / 熵编码」等通用关键词会先命中路由表第 9 行被接管到 `openzl-compression-tuning`。规避办法：请求里显式带上 `zipnn` 或 `csrc/zipnn_core.c`，或直接指名本 Skill。待补的路由行（5 个入口文件）与 OpenZL 关键词收窄方案记录在 `zipnn-compression-optimization` 的 SKILL.md「路由现状」一节；按 `docs/governance/STANDARDS.md:449`「路由表属共享行，改动会让并行 PR 必然冲突」，该改动另开 PR。

## Anti-patterns

| # | 反模式 | 正确做法 |
|---|--------|---------|
| 1 | 只绑核不改 `threads`（或反之） | 两个口径同时约束，脚本 WARN 时先修口径 |
| 2 | 拿合成随机数据下压缩率/吞吐结论 | 真实 dtype 分布负载；合成只用于链路自测 |
| 3 | 复用同一张量对象多次 compress | 每次重新克隆（compress 会原地重排输入） |
| 4 | 无损参照在 compress 之后取 | 之前克隆；否则参照已被原地重排污染 |
| 5 | 单次运行宣布小幅收益 | 多轮 + 噪声带 + 交错 A/B |
| 6 | 两侧 median 相除当收益 | 逐轮配对比值的中位数 |
| 7 | A/B 只核对 `zipnn` 包装层 | 在**计时进程内**同时校验 `zipnn` 与 `zipnn_core` 的 `__file__`，任一不在目标树即判 A/B 无效 |
| 8 | 跨机传输 `.so` 复用 | 目标机重新编译；核对产物新鲜度 |
| 9 | 用全局熵当压缩率上界 | 用逐 chunk 估算；实测超全局熵是正常的非平稳现象 |
| 10 | 压缩率与吞吐混在一张结论里 | 分开记录；压缩率应机器无关，不一致即查实现 |
| 11 | 并发带宽只按 1 份/worker 估内存 | 按副本系数 `1 + 2×workers` 估（父进程 + spawn 反序列化 + compress 前克隆），超限拒绝并给出可用切片上限 |
| 12 | SMT 兄弟核当独立核统计聚合带宽 | `--cpus all-physical`（且与 affinity 掩码取交集），或接受 WARN 并标注口径 |
| 13 | 小载荷场景用吞吐基准定优先级 | 先做时延分解，看固定成本占比 |
| 14 | 只报均值 | min/median/max + spread 全记录 |
| 15 | 各 worker 独立计时后把峰值相加当聚合带宽 | Barrier 同步窗口：总字节 / 公共窗口墙钟；每核峰值另列 |
| 16 | 复用输出目录后按通配符汇总 | 只汇总本次运行写出的 tag 清单，否则旧轮次会改变中位数 |
| 17 | 无损失败只打 WARN、退出码仍为 0 | 硬门禁：透出子进程退出码，失败轮次排除出汇总与配对比值；区分 `False`（失败）与 `None`（未校验） |
| 18 | 用 `torch.equal` 当无损门禁 | 取连续 `uint8` 视图逐字节比较；`torch.equal` 会放过 ±0.0 位差异、又会误判同位模式 NaN |
| 19 | 按整块统计 `type=0` 回退 | 按「流 × 块」统计（C 侧 `compChunksType[b][chunk]` 粒度），否则多流场景会漏报 |
| 20 | 只做静态自比对就宣称支持某 dtype | 每个取值真跑一次；不支持的在归一化层以退出码 2 拒绝（如 v0.5.4 的整型死路径） |
| 21 | ≥3 个对比变体丢给脚本自行处理 | 只接受 0 或 2 个变体，其余报错退出；静默降级会让变体从未被测量而退出码仍为 0 |

## References

- [cross-arch-3machine.md](references/cross-arch-3machine.md) — 跨架构多机复测协议：拓扑探测与物理核选择、代码与数据分发、远端构建验证、三机结果回收与横向对比、噪声带标定、与文献对比的线程口径核对。
- [measurement-pitfalls.md](references/measurement-pitfalls.md) — 14 类测量陷阱与实证：`compress()` 原地修改输入（含二次压缩静默损坏的证据）、包遮蔽、产物新鲜度、绑核与线程数双约束、单位口径、冷启动、内核页清零、`type=0` 回退（「流 × 块」粒度）、合成数据的分布与种子陷阱、并发带宽的内存副本系数/同步窗口/绑核失败挂死、小载荷定优先级、A/B 的三个假阳性来源、无损门禁必须位精确、静态自比对测不出运行时拒绝。
