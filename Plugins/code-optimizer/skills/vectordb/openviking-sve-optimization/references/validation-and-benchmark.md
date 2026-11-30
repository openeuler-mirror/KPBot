# 正确性、微基准与系统基准验证

## 1. 正确性矩阵

距离内核必须先在函数级通过，再进入系统基准。建议用一个小型 C++ 驱动直接包含 `src/index/detail/vector/common/` 下的头文件，通过 `L2Space`/`InnerProductSpace`/`InnerProductSpaceInt8`/`L2SpaceInt8` 取得 `MetricFunc`，同时与标量参考函数对比。

### 1.1 维度

至少覆盖：

```text
1, 2, 3, 4, 5, 7, 8, 9, 15, 16, 17, 31, 32, 33,
63, 64, 65, 127, 128, 129, 255, 256, 257,
511, 512, 513, 1023, 1024, 1025, 1536, 2048,
65534, 65535, 65536
```

这些维度覆盖 128/256/512 位 VL 的整倍数、整倍数 ±1、KRL 上限及其两侧（65534/65535/65536）以及真实 1024 维。启用 SVE 的构建里 SVE 分支优先，不受 65535 限制；仅 NEON/KRL 的构建里 65534/65535 走 KRL，65536 起 KRL 拒绝，必须回退标量。测试需分别在 SVE 构建与非 SVE 构建上记录这三个维度的实际分派结果。int8 额外覆盖 `dim % 4 != 0`（点积分组尾部）、`dim < 一个 SVE 向量` 的情况，以及“无 SVE”时同一矩阵走标量分支的结果。

### 1.2 数值

| 类型 | 输入 | 检查 |
| --- | --- | --- |
| float | 均匀随机 `[-1,1]` | 相对误差 `<= 1e-5 * max(1, |ref|)`，并记录最大 ULP |
| float | 大幅值 `1e±20`、小幅值 `1e-30` | 与标量同量级的相对误差；无意外 Inf/NaN |
| float | 全零、全相等、交替正负、含 `-0.0` | 结果符号/数值符合预期 |
| float | NaN/Inf（若 API 允许） | 与标量行为一致或明确拒绝；不能静默改变 |
| int8 | `-128, -127, -1, 0, 1, 127` 组合 | SVE int8 内核与 `inner_product_int8_scalar` **逐位一致** |
| int8 | 非 4 倍数维度、非向量长度倍数 | 尾部 byte 清零，无越界读 |
| int8 | 最大允许维度 | 证明 int32 累加不溢出（`svaddv_s32` 先以 `int64_t` 接收），或记录新的契约 |
| int8 | `HWCAP_SVE` 为假（或无 SVE 的构建） | 必须走 `inner_product_int8_scalar`，结果与基线一致 |

float 的 SVE 归约使用 `svaddv`，FMA 也与标量不同，不能要求 bit-exact；但必须保证：

- 误差在声明的容差内；
- 在真实数据上 top-k 标签不因距离噪声改变（或变化在召回验收允许范围内）；
- 如果调用方要求严格顺序/bit-exact，停止使用 SVE 版本。

### 1.3 回退

- 非 SVE 构建（不定义 `__ARM_FEATURE_SVE`）下运行同一矩阵，确认走 NEON/标量且结果正确。
- 方案 B 的通用构建在非 SVE 机器上运行完整测试，确认没有 SIGILL；若没有非 SVE ARM 环境，至少验证 `ov_sve_available()` 返回 false 时的函数指针选择，并用不启用 SVE 的二进制跑一遍。
- int8 回退：不启用 SVE 的构建与 `ov_sve_available() == false` 的路径都要跑 int8 矩阵，确认没有 `SDOT` 执行且结果与标量一致。
- 可选 SVE2 量化回退：`ov_sve2_available() == false` 或未编译 `OV_HAVE_SVE2_RUNTIME` 时，确认量化路径不执行 `sqxtnb` 等 SVE2-only 指令且结果与标量一致。
- NEON/KRL 路径的 `dim > 65535` 行为与 SVE 路径不同，测试矩阵不要假设两者有相同维度约束；65536 维度在非 SVE 构建上必须验证回退不报错。

## 2. 函数级微基准

目的：隔离内核本身的吞吐/延迟，指导累加器数量和阈值；不能替代系统基准。

### 2.1 方法

- 固定 CPU 绑核：`taskset -c 3`（避开系统噪声）；关闭其他重负载。
- 数据：`N = 100000..200000` 条基向量，`dim = 1024`（另测 128/256/512/2048），`Q = 64..100` 个查询。
- 每个配置至少 7 次重复，取中位数；先 warmup 2 次。
- 对照：同一驱动分别链接标量、NEON/KRL、SVE 版本；SVE 与 NEON 用 ABBA 交替，降低热漂移。
- 指标：
  - `ns / (query, base)`；
  - `GB/s = Q * N * dim * sizeof(T) / elapsed / 1e9`（计时覆盖 Q 次查询、每次扫描 N 条向量）；
  - `GFLOP/s = 2 * Q * N * dim / elapsed / 1e9`（float L2/IP 近似按 2 次运算/元素，查询数口径与 GB/s 一致）。
- 记录实际 VL：`svcntw()`（float）和 `svcntb()`（int8），并记录 int8 是否真的走 SVE（`ov_sve_available()` 与 objdump/perf 证据）。

### 2.2 驱动骨架

```cpp
#include <chrono>
#include <cstdio>
#include <vector>
#include "index/detail/vector/common/space_l2.h"

int main() {
  const size_t dim = 1024;
  const size_t n = 100000;
  const size_t q = 64;
  std::vector<float> base(n * dim), query(q * dim);
  // 用确定性 RNG 填充 base/query

  vectordb::L2Space space(dim);
  auto dist = space.get_metric_function();
  void* params = space.get_metric_params();

  volatile float sink = 0.0f;
  auto t0 = std::chrono::steady_clock::now();
  for (size_t qi = 0; qi < q; ++qi) {
    for (size_t i = 0; i < n; ++i) {
      sink = sink + dist(query.data() + qi * dim, base.data() + i * dim, params);
    }
  }
  auto t1 = std::chrono::steady_clock::now();
  double sec = std::chrono::duration<double>(t1 - t0).count();
  std::printf("dim=%zu ns/pair=%.2f GB/s=%.1f sink=%f\n", dim,
              sec * 1e9 / (double)(n * q),
              (double)n * q * dim * sizeof(float) / sec / 1e9,
              (double)sink);
}
```

注意：

- `volatile sink` 会引入额外存储开销；如果它明显影响结果，改为普通累加并在最后打印，防止编译器消除循环。
- 若想直接比较 `l2_sqr_sve` 与 `l2_sqr_ref`，在 SVE 编译单元中包含头文件并直接调用；通过 `L2Space` 则测的是实际分派路径。
- 微基准中的 `dist` 是函数指针，调用开销与真实 `search_knn` 一致；但真实路径还包含堆操作和访存模式，不能直接外推 QPS。

## 3. 系统基准（vectordb_perf）

### 3.1 冻结基线

在改动前记录：

- 构建：commit、编译器版本、完整 flags（尤其 `-march`/`-O*`）、是否启用 SVE；
- 数据：workload、dataset、rows、queries、dim、distance；
- 检索参数：top-k、concurrency、batch size；
- 环境：CPU 型号/Part ID、SVE VL、内存、绑核/线程设置；
- 结果：`summary_zh.md`、`run_summary.json`、`phase_summary.csv`、`environment.json`。

### 3.2 快速验证（synthetic）

```bash
cd "$OV_ROOT"
.venv/bin/python -m benchmark.vectordb_perf.run \
  --config ./ov.conf \
  --workload synthetic \
  --profile standard \
  --distance ip \
  --run-id ov_sve_syn_ip \
  --mode read-write
```

L2 将 `--distance ip` 换成 `--distance l2`；小规模先跑 `--profile smoke` 检查流程和召回。

### 3.3 真实数据与读写分离

先建库（固定 `--run-id`），再对每个构建反复只读测试：

```bash
# 只写一次；数据集需按 benchmark/vectordb_perf/README.md 准备
.venv/bin/python -m benchmark.vectordb_perf.run \
  --config ./ov.conf \
  --workload dir-vector \
  --dataset wiki \
  --dataset-root ./benchmark/data/dir-vector-dataset-files \
  --dir-vector-query-scope derived_gt_lca_v1 \
  --profile standard \
  --distance l2 \
  --run-id ov_sve_wiki_l2 \
  --mode write-only

# 基线构建与 SVE 构建分别执行；参数、run-id、config 必须一致
.venv/bin/python -m benchmark.vectordb_perf.run \
  --config ./ov.conf \
  --workload dir-vector \
  --dataset wiki \
  --dataset-root ./benchmark/data/dir-vector-dataset-files \
  --dir-vector-query-scope derived_gt_lca_v1 \
  --profile standard \
  --distance l2 \
  --run-id ov_sve_wiki_l2 \
  --mode read-only \
  --output-dir benchmark/results/vectordb_perf/ov_sve_wiki_l2_sve
```

- `read-only` 不允许 `--drop-at-end`；不要在两次对照之间删除 collection。
- Wiki/arXiv 全量为 1024 维，适合观察真实检索路径；`derived_gt_lca_v1` 是诊断口径，不要把它表述为官方 Directory recall。
- 如需全量，按 README 加 `--full`；先用 `standard` 确认方向，再做全量验收。

### 3.4 对比与验收

读取 `summary_zh.md` 的“召回与 QPS”表，以及 `run_summary.json` 的 `phase_summary`：

| 指标 | 要求 |
| --- | --- |
| `gt_recall@K` | 不下降；理想情况与基线完全一致 |
| QPS | 候选构建相对基线的提升超过运行噪声 |
| avg / P95 延迟 | 不劣化；若有改善，记录幅度 |
| 错误率 | 不增加；功能测试全部通过 |
| 回退 | 非 SVE 构建/非 SVE 机器无误 |

噪声处理：

- 基线至少跑 3 次，记录 QPS 的中位数与波动范围；候选同样跑 3 次。
- 有条件时按“基线 → 候选 → 候选 → 基线”交替执行，避免机器热状态只偏向一方。
- 只有候选中位数超过基线中位数且超出两者波动范围时，才认定性能收益；微基准提升但系统 QPS 不动的，不接受为交付收益。

### 3.5 证据模板

```markdown
## SVE 距离内核验证记录

- CPU / Part ID / SVE VL：
- HWCAP_SVE / HWCAP2_SVE2：
- 编译器与完整 flags（SVE 距离内核单元与可选 SVE2 量化单元分别列出）：
- 候选内核：l2_sqr_sve / inner_product_sve / inner_product_int8_sve
- 源码改动：
- objdump 关键指令（`sdot` 应出现在 SVE 距离产物；`sqxtnb` 只应出现在可选 SVE2 量化产物）：
- perf 执行证据（符号/占比）：
- 维度/数值矩阵：通过/失败（最大误差或 ULP）：
- int8 逐位一致性与无 SVE 回退：通过/失败：
- 微基准（baseline / NEON / SVE / 可选 SVE2 量化，ns per pair）：
- vectordb_perf（QPS、avg、P95、recall@K，基线/候选）：
- 非 SVE 回退：
- 结论与残余风险：
```

## 4. 失败与回滚条件

出现以下任一情况，回滚该候选并记录原因：

- 维度/尾块/NaN 测试失败，或 int8 非逐位一致；
- SVE 内核在无 SVE 机器上被执行（SIGILL），或分派检查了错误的能力位；可选 SVE2 量化内核在无 `HWCAP2_SVE2` 时被执行；
- 真实数据 top-k 标签出现无法解释的变化，或 `gt_recall@K` 下降；
- 系统 QPS/延迟没有超过噪声，或 P95 明显劣化；
- 非 SVE 机器 SIGILL，或通用构建无法回退；
- 只看到 SVE 指令但 perf 显示未命中该路径；
- 需要改变索引格式、分数语义或公开 API 才能获得收益（超出本 skill 范围）。
