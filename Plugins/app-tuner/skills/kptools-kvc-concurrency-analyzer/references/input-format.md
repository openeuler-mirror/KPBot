# 输入格式 v0 契约（kptools-kvc-concurrency-analyzer）

> **v0 = 推断格式**：目录/行布局由分析需求反推定义；上游收集链
> （kptools-kvc-engine-log-collect → 本 skill）定稿后以其产物为准对齐
> （对齐方式见 §4）。分析器 `analyze_concurrency.py` 以本契约为准。

## 1. 目录结构

```
ROOT/                     # 一轮扫参的采集根目录（唯一输入参数）
├── conc4/
│   ├── m_store_get.log   # 传输器（m_store）get 打点 —— 主口径
│   └── load_kv.log       # 上层 load_kv 打点 —— 对照口径
├── conc8/
│   ├── m_store_get.log
│   └── load_kv.log
└── ...
```

- 并发档子目录名：`conc<N>`（容忍 `c<N>` / `conc-<N>` / `conc_<N>`，不区分大小写），
  `<N>` = 客户端并发。档内无 `.log` 的目录被忽略。
- 每档一份 m_store_get + 一份 load_kv；load_kv 缺失时该档跳过双口径分析
  （若 m_store_get 也缺、只有 load_kv，则 load_kv 升级为主口径并在报告注明）。
- 文件定位：优先按文件名前缀（`m_store_get*` / `load_kv*`）；否则读文件头 200 行，
  按行内 marker `[KVC][M_STORE_GET]` / `[KVC][LOAD_KV]` 判别。

## 2. 行格式

key=value 键值对，字段顺序无关，解析器按 `(?:\w+)=(?:-?\d+(?:\.\d+)?)` 提取：

```
[KVC][M_STORE_GET] ts=12.345678 rank=3 keys=49 size_mb=597.21 cost_ms=49.685
[KVC][LOAD_KV]     ts=12.345678 rank=3 keys=49 size_mb=597.21 cost_ms=54.654
```

| 字段 | 单位 | 必填 | 语义 |
| --- | --- | --- | --- |
| `ts` | 秒 | 是 | 该条 get 的打点时刻（完成时刻）。同档内用于 load 窗口：窗口 = 末条 ts − 首条 ts |
| `size_mb` | MB | 是 | 该条 get 传输量（MB，二进制，1024 MB = 1 GB） |
| `cost_ms` | ms | 是 | 该条 get 耗时 |
| `keys` | 个 | 建议 | 该条 get 的 key 数。缺 → 每键斜率/两工作区分界/双口径条目对账不可用 |
| `rank` | 编号 | 建议 | 产生该条 get 的 rank。缺 → rank 利用率/活跃 rank 数不可用（结构上限佐证缺一层） |

缺 `ts` / `size_mb` / `cost_ms` 任一项的行被跳过。双口径条目应一一对应
（同 ts/同条目数），条目数比 ≠ 1 会在报告 §5 显示。

## 3. 口径选择

- **主口径 = m_store_get**（传输器视角）：仿射拟合、不劣化检验、聚合吞吐、在传流数
  全部以它计算——它测的是传输本体。
- **对照口径 = load_kv**（上层视角）：只用于双口径自洽——按 (ts, rank) 配对的
  load_kv ÷ m_store_get 耗时比（仅可比样本，两批 Σ 直接相除会因单侧漏收误读
  为"负调度开销"）。
  锚例恒 1.10 ≈ 调度开销 10%；比值漂移本身是发现（上层调度随并发变化）。

## 4. 与上游收集链对齐（kptools-kvc-engine-log-collect 产物 → v0 布局）

上游 kptools-kvc-engine-log-collect 每轮压测收一个包
`kvc_<场景>_<机器标识>.tar.gz`，解包为 `log/<轮次>/{prefill,decode,master,offload,diskstats}/`
+ `manifest_<轮次>.json`；其中 P 侧 `prefill.filtered.log` 含引擎打点的
`TTFT_DEBUG m_store_get/nkeys` 过滤行（打点部署归 kptools-tpsplit-log-trace）。
多并发档扫参 = 每档各收一轮包（或一轮包内多轮次）。到本 skill 的转换：

1. 每档包解包后，取该档的 m_store_get 打点行（含传输量/耗时/key 数/时间戳字段），
   映射为 `conc<N>/m_store_get.log`；上层 load_kv 打点行映射为 `conc<N>/load_kv.log`；
   `<N>` 用该档客户端并发（记录在压测轮次参数或 manifest 里，向用户核对）。
2. 行级字段名/单位若与 §2 不同（如 ts/size/cost 的实际键名），写一次性转换脚本
   归一到 §2 键值（差异只影响**解析层**与转换脚本，分析逻辑不动；不要在分析器里
   堆变体）。
3. 用真实产物跑一遍 `analyze_concurrency.py`，人工核对 §1 拟合表量级合理后，
   把差异表与决定（转换 vs 改解析层）回填到本文件并升版本号到 v1。

## 5. 单位换算备忘

容量按 1024 换算（GB = 1024 MB，与采集口径一致），时间 1 s = 1000 ms：

- 拟合带宽：cost_ms ~ a × size_mb + b，a 单位 ms/MB，1/a = MB/ms =
  **(1/a) × 1000 ÷ 1024 GB/s**（1 MiB/ms = 1000/1024 GiB/s，不是 1 GB/s）。
- 单条带宽：size_mb / cost_ms = MB/ms，同上换算 GB/s。
- 聚合吞吐：Σ size_mb ÷ 1024 ÷ 窗口秒 = GB/s。
- 在传流数 = 聚合吞吐(GB/s) ÷ 单条 p50 带宽(GB/s)——两侧必须同为 GB/s
  （此前把 1 MB/ms 直接记作 1 GB/s，相除得到的在传流数系统性偏低 ~2.34%）。
- 分界 MB：分界 keys × 中位(size_mb / keys)。
