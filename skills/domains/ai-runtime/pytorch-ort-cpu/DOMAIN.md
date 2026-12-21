# PyTorch、ONNX Runtime、llama.cpp 与 KML CPU 推理（ai-runtime 子领域）

鲲鹏/ARM CPU 上的 PyTorch 算子 KDNN 接入与 torch.compile 分析、并行 unique 自定义算子、ONNX Runtime 构建测试与 KDNN Attention 融合、推理算子实例缓存/阶段归因、llama.cpp Embedding 调优与 KML_FFT 数学库调优。

- 发布插件：`kpbot-ai-pytorch-ort`（Claude Code：`/plugin install kpbot-ai-pytorch-ort@kpbot-marketplace`；install.sh：`--plugins kpbot-ai-pytorch-ort`）
- 所属领域：[AI 运行时域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`kml-fft-tuning`](kml-fft-tuning/SKILL.md) | `kpbot-ai-pytorch-ort` | public | KML_FFT 使用与调优：plan/flags、线程数、MPI 本地尺寸、3D 扩展、FFTW 迁移 |
| [`kunpeng-llama-cpp-tuning`](kunpeng-llama-cpp-tuning/SKILL.md) | `kpbot-ai-pytorch-ort` | public | 工作场景：在 Kunpeng/Linux AArch64 CPU 上优化 llama.cpp 本地 Embedding 性能，通过接入新的 CPU 算子库、优化 ggml 后端接入/路由层，或优化 llama.cpp/ggml 的 C/C+… |
| [`operator-cache-prepack`](operator-cache-prepack/SKILL.md) | `kpbot-ai-pytorch-ort` | public | 为推理算子减少执行对象构造和重复权重打包，设计实例缓存、权重身份与版本失效、线程内独占使用及有界内存 |
| [`operator-stage-profiling`](operator-stage-profiling/SKILL.md) | `kpbot-ai-pytorch-ort` | public | 对 CPU 推理算子进行热点采样与内部阶段归因，区分构造、分配清零、布局转换、权重打包、计算和线程调度成本 |
| [`ort-build-test`](ort-build-test/SKILL.md) | `kpbot-ai-pytorch-ort` | public | 构建、编译和测试 ONNX Runtime 源码，选择配置与增量构建目标，定位 C++/Python 测试失败，并检查或修复代码格式 |
| [`ort-kdnn-attention-opt`](ort-kdnn-attention-opt/SKILL.md) | `kpbot-ai-pytorch-ort` | public | Optimize ONNX Runtime CPU attention and surrounding subgraphs through bottleneck analysis, aggressive fusion, custom ker… |
| [`parallel-unique-pytorch`](parallel-unique-pytorch/SKILL.md) | `kpbot-ai-pytorch-ort` | public | 工作场景：优化 embedding lookup 流水线（host 侧 raw_id → unique → hashmap → gather）中 CPU 侧的 unique/sort 瓶颈，用 __gnu_parallel::sort +… |
| [`pytorch-compile-analysis`](pytorch-compile-analysis/SKILL.md) | `kpbot-ai-pytorch-ort` | public | 分析 PyTorch torch.compile 的图捕获、graph break、重编译、算子分解融合、布局转换和生成代码，关联实际运行后端 |
| [`pytorch-kdnn-compile`](pytorch-kdnn-compile/SKILL.md) | `kpbot-ai-pytorch-ort` | public | 将 PyTorch FX 图中的受支持算子接入 KDNN 严格入口，设计 Fake/Meta 推导、Inductor 外部调用和布局约束 |
| [`pytorch-kdnn-dispatch`](pytorch-kdnn-dispatch/SKILL.md) | `kpbot-ai-pytorch-ort` | public | 为 PyTorch CPU 推理算子接入 KDNN，处理已有 ATen 算子的 Dispatcher 替换、原生入口保存、透明回退与严格调用 |
| [`pytorch-operator-accuracy`](pytorch-operator-accuracy/SKILL.md) | `kpbot-ai-pytorch-ort` | public | 为 PyTorch CPU 后端算子建立独立参考精度测试，覆盖布局、广播、参数边界、多输出和特殊值，并区分严格后端执行与 eager 原生回退 |
<!-- END GENERATED:members -->

## 子域说明：PyTorch 推理（原 `code-optimizer` 侧 `pytorch-inference/` 分组文档）

> 以下为迁入前分组文档正文；成员与发布插件以上方生成的成员表为准。

面向 PyTorch CPU 推理场景的算子后端接入、编译集成、执行复用、数值验证与性能归因。技能根据使用者目标环境的接口、版本与支持范围实施，可独立用于算子后端开发和验证；其中 `operator-cache-prepack` 与 `operator-stage-profiling` 同样可复用于其他 C++ CPU 推理后端。

### 成员

- `pytorch-kdnn-dispatch` —— 替换 ATen CPU 算子，设计原生回退和严格 KDNN 入口
- `pytorch-kdnn-compile` —— FX 图选择、Fake/Meta 和 Inductor 外部调用接入
- `operator-cache-prepack` —— 复用后端执行实例和权重打包数据（不限于 PyTorch）
- `pytorch-operator-accuracy` —— 独立参考、边界输入和严格路径的算子精度验证
- `pytorch-compile-analysis` —— 编译图、布局转换、生成代码与实际后端调用分析
- `operator-stage-profiling` —— CPU 算子热点采样、阶段耗时与并行成本归因（不限于 PyTorch）

每个技能可独立使用。开发接入时按当前问题选取技能，不强制运行全部流程。已有 `parallel-unique-pytorch` 面向并行 unique 和新增自定义算子；本域的 dispatch 技能面向已有 ATen 算子的后端替换。

## 子域说明：ONNX Runtime 端到端构建测试（原 `code-optimizer` 侧 `onnxruntime-e2e-build-test/` 分组文档）

负责 ONNX Runtime 的构建、测试、代码检查及框架接入验证。与搜推业务 DAG、向量检索和应用运行参数调优分别归档。

### 成员

| Skill | 职责 |
|---|---|
| [`ort-build-test`](ort-build-test/SKILL.md) | ONNX Runtime 源码配置与增量构建、C++/Python 定向测试、lint；附 KPBench/KDNN 分支的验证边界 |

### 域内路由

- 请求编译 ORT、配置 EP、生成 wheel、运行或排查测试、检查格式时，使用 `ort-build-test`。
- 请求设计或实现 attention 融合、布局或算子优化时，使用同子领域的 `ort-kdnn-attention-opt`；`ort-build-test` 负责相应构建和测试，不替代优化设计。

## 子域说明：MathLib（原 `mathlib/` 分组文档）

鲲鹏数学库 KML（HPCKit / BoostKit 数学库）各个子库的**接口用法、配置与调优判定**：FFT、BLAS、SPARSE、SVML 等。只回答「这个库怎么用、参数怎么定、为什么慢」，不判断跨架构结果一致性。

### 边界判据

- **属于本域**：结论只涉及某个 KML 子库自身的接口语义、参数约束、线程/MPI 配置与性能口径（例：`plan_with_nthreads` 必须在建 plan 之前调、R2C 的 out 按半复数尺寸开）。
- **不属于本域**：
  - 跨架构（x86 ↔ ARM）浮点结果是否一致、误差分层与验收 → [基准方法论域（precision）](../../benchmark-methodology/DOMAIN.md)。
  - 只在昇腾 NPU 侧成立的算子/CANN 数值话题 → 昇腾采集/算子侧。
  - 应用层热点定位与代码改写 → `code-optimizer` 各阶段技能。
  - 第三方库（FFTW / OpenBLAS / cuFFT）自身的选型与调优：不入本域，本域只写「迁移到 KML 要改什么」。

### 成员

| Skill | 职责 |
|---|---|
| [`kml-fft-tuning`](kml-fft-tuning/SKILL.md) | KML_FFT 的使用与调优：plan 建立/destroy 与 rank、n 约束，flags 只有 ESTIMATE/PATIENT 两档（无 MEASURE、本版无 wisdom 序列化），线程数在建 plan 时快照（init_threads → plan_with_nthreads → 建 plan → cleanup_threads），guru/guru_split/guru64/many 的 dims·stride·embed 语义，MPI local_size 家族与 SCRAMBLED/TRANSPOSED 标志，分布式转置，3D 扩展接口的 SCALFFT_* 环境变量，以及 FFTW→KML 迁移的五处必改 |

### 域内路由

```
KML_FFT 的 plan/flags/约束怎么用        → kml-fft-tuning（references/02）
线程数设了不生效 / 多线程               → kml-fft-tuning（references/05）
MPI 下本地缓冲、转置、scrambled         → kml-fft-tuning（references/06）
3D FFT 不满速，要调进程排布/转置算法    → kml-fft-tuning（references/07 + 08）
FFTW 代码要迁到 KML                     → kml-fft-tuning（references/09）
两边结果对不上、要判精度                → 不属本域：交基准方法论域 precision（跨架构一致性判定）
```

### Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/ai-runtime/pytorch-ort-cpu/**`
