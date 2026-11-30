# 跨架构多机复测协议

> 用途：可移植性结论（某项优化是否跨架构生效）、收益归因分层（内核 / 框架 / 微架构）、
> 与文献或历史数据对比。单机能回答"快了多少"，多机才能回答"为什么快、在哪儿快"。
>
> 本协议的实测数据来自 aarch64 鲲鹏 920G 与 x86 Zen4/Zen5 三机、ZipNN v0.5.4 的一轮完整复测。

## 1. 机器档案（每台机必填，缺项则结论标注受限）

| 字段 | 为什么必须记 |
|---|---|
| arch / CPU model / implementer + part | 收益归因到微架构；鲲鹏需区分 916/920/930/950（part 0xd01/0xd03/0xd06） |
| 物理核数 / SMT / socket / NUMA 节点数 | 决定物理核编号规律与并发口径 |
| OS 与内核版本 | 页清零、调度器、THP 行为差异会混进结果 |
| 编译器版本 + 编译选项 | C 扩展由 `setup.py` 现场编译（`-O3 -Wall -Wextra`），编译器不同则代码生成不同 |
| Python / torch / numpy 版本 | Python 层成本与张量语义会变 |
| **该机噪声带**（同配置 N 轮的 spread） | 决定可判定收益下限；不标定就无法判断小收益真假 |
| 是否共享机器 / 同机负载 | 邻居负载会污染 p50/p90 |

本轮三机档案（可作模板）：

| 项 | aarch64 鲲鹏 | Zen4 | Zen5 |
|---|---|---|---|
| CPU | 192 物理核 × 2 SMT = 384 逻辑，4 NUMA | EPYC 9654 @2.4GHz，2×96 核 | EPYC 9755 @2.7GHz，2×128 核 |
| 工具链 | GCC 12.3.1（openEuler）、Python 3.11.6、torch 2.13.0+cpu | openEuler 24.03 | openEuler 24.03 |
| 单核噪声带 | **±15%**（BF16 CLI 口径） | ±0.1% | ±0.1~0.3% |

## 2. 拓扑探测与物理核选择（每台机独立做，不得复用编号规律）

```bash
lscpu | grep -E "Architecture|CPU\(s\)|Model name|Thread|Core|Socket|NUMA"
cat /sys/devices/system/cpu/cpu0/topology/thread_siblings_list
cat /sys/devices/system/cpu/cpu1/topology/thread_siblings_list
numactl --hardware 2>/dev/null | head -5
```

兄弟核编号有两种常见规律：**相邻**（`0,1`）与**间隔**（`0,192`）。本轮 aarch64 机器为间隔编号（`cpu0` 的兄弟是 `cpu192`），Zen4 为 `0,192` 同型；若误按相邻规律选核，"两个独立单核测试"实际会挤在同一个物理核上，聚合带宽与单核数字同时失真。

选核纪律：

1. 单核基准固定同一个物理核（记录核号），并避开 NUMA 边界与中断密集核；
2. 并发基准用 `parallel_bandwidth.py --cpus all-physical`，由脚本按 `thread_siblings_list` 自动每物理核取一个线程；
3. 所有机器用**同一相对位置**的核（如都用 cpu0 或都用第 12 号物理核），并在记录里写明。

## 3. 代码与数据分发

```bash
rsync -a --delete \
  --exclude '.git' --exclude 'build' --exclude '*.so' --exclude '*.o' \
  --exclude '__pycache__' --exclude '*.egg-info' --exclude 'loop_results' \
  ./zipnn/ remote:zipnn/
```

- **必须排除编译产物**（`*.so` / `*.o` / `build/`）：产物与架构绑定，传过去会被误用（且可能因同名文件遮蔽新编译结果）；
- 排除 `.git` 可显著减小传输量，但会丢失版本信息 —— 改为在目标机记录源树的 `git rev-parse HEAD`（或打包前记录并写入测量记录）；
- **数据文件单独传并校验哈希**：`sha256sum` 两端比对。数据不一致会让"跨架构差异"变成"跨数据差异"；
- 数据放在各机相同的相对位置，脚本里用参数传入，不要硬编码绝对路径。

## 4. 远端构建与验证

```bash
# 依赖：C 扩展需要 Python 开发头文件
dnf install -y python3-devel            # 缺 Python.h 时编译失败
# torch 只需 CPU 版，避免引入 GPU 依赖
pip3 install torch --index-url https://download.pytorch.org/whl/cpu
pip3 install numpy safetensors zstandard

cd zipnn && pip3 install -e .
python3 -c "import zipnn, zipnn_core; print(zipnn.__file__); print(zipnn_core.__file__)"
ls -l --time-style=+%F_%T zipnn_core*.so csrc/*.c
python3 -m unittest discover -s tests/ -p test_suit.py
```

四项必查（任一不过则该机数据作废）：

1. `import zipnn_core` 不崩溃（aarch64 上曾因 `PyMethodDef` 缺哨兵而段错误，x86 侥幸不暴露 —— 见 `zipnn-compression-optimization` 的 `capi-portability-pitfalls.md`）；
2. 两条 `__file__` 路径都指向目标树（包遮蔽核对）；
3. `.so` mtime 晚于全部 `csrc/*.c`（产物新鲜度）；
4. 功能测试通过 + 一次小数据往返无损。

基准脚本的运行目录要注意：在仓库根运行时 cwd 的 `zipnn/` 会遮蔽已安装包，必要时在包目录内运行或显式设置 `PYTHONPATH`。

## 5. 统一测量口径（三机逐字相同的命令）

```bash
# 单核吞吐（同一核号、同一线程数、同一迭代数、同一数据）
taskset -c 0 python3 scripts/bench_zipnn.py --data <kv.pt> --threads 1 -n 5 --json <host>.json

# 多轮波动
bash scripts/loop_bench.sh -r 5 -o <host>_rounds -- --data <kv.pt> --cpu 0 --threads 1

# 小载荷时延（同一核、同一 size）
python3 scripts/lat_breakdown.py --data <kv.pt> --size 4736 --cpu 12 --json <host>_lat.json

# 整机并发（同一 worker 数与每 worker 切片）
python3 scripts/parallel_bandwidth.py --cpus all-physical --data <kv.pt> --per-worker-mb 32
```

纪律：命令逐字相同、只允许主机名与输出路径不同；任何口径差异（迭代数、size、核号、threads）都要在结果表里标注。

## 6. 结果回收与横向对比（模板）

| 指标 | aarch64 | Zen4 | Zen5 | Zen5 vs Zen4 | Zen5 vs aarch64 |
|---|---|---|---|---|---|
| 压缩率（应三机一致） | | | | — | — |
| 压缩吞吐 MB/s | | | | | |
| 解压吞吐 MB/s（avg / peak） | | | | | |
| 多轮 spread % | | | | — | — |
| 小载荷 hot p50 µs | | | | | |
| 并发聚合 GB/s（同 worker 数） | | | | | |

本轮实测（单物理核，`threads=1`）：

| 指标 | aarch64 | Zen4 | Zen5 |
|---|---|---|---|
| BF16 1GB 压缩 / 解压 | 574.4 / 1355.0 | 576.8 / 1807.8 | **874.3 / 2464.9** |
| FP32 1GB 压缩 / 解压 | 394.4 / 1734.0 | 447.0 / 2264.8 | **675.9 / 3515.6** |
| FP8 E4M3 256MB 压缩 / 解压(均) | 407.2 / 590.9 | 429.6 / 749.6 | **676.4 / 1010.9** |
| FP8 E5M2 256MB 压缩 / 解压(均) | 453.8 / 804.5 | 446.4 / 918.2 | **697.2 / 1231.0** |
| 压缩率 BF16 / FP32 / E4M3 / E5M2 | 1.51 / 1.20 / 1.17 / 1.35x | 完全一致 | 完全一致 |

## 7. 已验证的跨架构结论（可作预期，但需在自己的负载上复核）

1. **压缩率三机完全一致**——无损库的压缩率是确定性函数，与 CPU 无关。这使它成为最强的跨机实现等价校验：某台机器压缩率不同，先查实现或数据，不要解释为"硬件差异"。
2. **解压有单点热点 → 跨机阶梯干净（+35~55%/档）；压缩无单点 → 前两台几乎持平**（BF16 压缩 574/577/874）。换硬件的收益预期应按热点结构推断，不是按"CPU 更快"。
3. **FP32 解压受 CPU 代际影响最大**（Zen5 单核 3.5 GB/s ≈ aarch64 的 2 倍）：四流重组路径对 IPC 与内存子系统更敏感。
4. **噪声带决定可判定性**：aarch64 单核 ±15%（BF16 CLI 口径）意味着 ≤7% 的收益在该机上不可判定，必须在 x86（±0.1~0.3%）或用同轮交错 A/B 复核。
5. **与外部数据对比先核对出处与口径**：Zen5 **单核** BF16 解压 2.46 GB/s 高于 zipnn 仓库 README 的 Results 表中 v0.2.0 的 1660MB/sec（压缩 1120MB/sec、压缩率 1.51/66.3%）——该表脚注明确标注 single-threaded、chunk 256KB，所以这是**同口径**（单核 vs 单线程）比较，结论成立。但这组数字**不在 ZipNN 论文（arXiv:2411.05239）里**，也不是 16 线程；论文自己的多线程口径是 10GB 载荷解压 >45 GB/s。把单线程基准标成 16 线程会把 ZipNN 的多线程能力低估约一个数量级——而这正是本条要防的错误。
6. **架构守卫会改变收益归属**：`#if defined(__aarch64__)` 守卫内的优化在 x86 不编译，跨架构 A/B 时"另一架构无收益"可能是守卫所致而非机制失效。本轮两项杠杆是纯 C、无守卫，三机均生效——报告收益必须注明守卫状态。

## 8. 检查单

- [ ] 每台机档案齐全（含噪声带标定）
- [ ] 每台机独立探测 SMT 拓扑，物理核选择规则一致
- [ ] rsync 排除 `*.so`/`*.o`/`build`/`__pycache__`；数据哈希两端一致
- [ ] 远端构建四项必查全过（import 不崩 / 加载路径 / 产物新鲜度 / 功能测试）
- [ ] 三机命令逐字相同，口径差异已标注
- [ ] 压缩率三机一致（不一致先查实现）
- [ ] 每机多轮 spread 记录，收益与噪声带比较后才下结论
- [ ] A/B 用 ABBA 交错 + 配对比值中位数 + 实际加载校验
- [ ] 与文献/历史数据对比时核对线程数、版本、数据分布
- [ ] 结论注明生效平台与架构守卫状态
