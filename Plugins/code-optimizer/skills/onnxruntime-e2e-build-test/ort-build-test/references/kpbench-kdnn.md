# KPBench ONNX Runtime 与 KDNN 专用边界

只有工作目录属于 KPBench ONNX Runtime 任务包，或用户明确要求这套 KDNN/EAT 流程时使用本参考。普通 ORT 构建不需要满 NUMA、KP950、独立任务仓库或正式性能评测。

## 源码目录和实际工作区

```text
KPBench/onnxruntime/
├── benchmark/                  任务包统一入口
├── start_eat.sh
└── onnxruntime/                分发源码根
    ├── eat1/ ... eat4/          Model1～4 的任务配置
    ├── third_party/kdnn/       随主仓库维护的源码快照
    └── .work/eatN/
        ├── task/               独立 Git 仓库，实际修改与构建目标
        │   └── eat/            安装后的标准 EAT 入口
        └── reference/          冻结参考，位于候选仓库外
```

确认用户要求的是普通代码构建、准备任务还是性能优化。EAT 的候选修改发生在生成的 `task/`，不能误改分发源码或把 KPBench 根当成 ORT Git 根。KDNN 不是子模块；CPU 构建使用固定依赖缓存，不要求初始化 WebAssembly/fuzzer 的三个上游子模块。模型为 LFS 对象，按任务包文档取得并校验，不能用指针文件冒充模型。

## 入口与构建规则

在任务包外层 `KPBench/onnxruntime/`：

```bash
bash benchmark/test.sh                         # 快速协议/包装测试，不编译 ORT
bash benchmark/run.sh doctor --model 1          # 工具、架构与资源检查
bash benchmark/run.sh setup --model 1           # 仓库和依赖准备
bash benchmark/run.sh prepare --model 1         # 完整构建、正确性和 MLAS 校准
bash benchmark/run.sh baseline --model 1        # 准备后再测初始 KDNN/MLAS
```

只执行用户任务所需的阶段。`prepare`/`baseline` 是长任务；查看状态或测试包装协议时，不自动启动它们。`bash start_eat.sh --model 1` 会进一步启动优化模型服务，仅在请求启动 EAT 时使用。

- 以 `eatN/task.md`、`eval.md`、安装后的 manifest 及 `docs/kdnn_opt/nanjie_opt/BUILD_TEST.md` 确认构建参数和测试范围。
- 当前正式构建为 Linux AArch64 KP950/SVE256、Release、`KDNN_CPU_RUNTIME=THREADPOOL`；KDNN 来源 `third_party/kdnn/src/dnn`。先构建/安装所需动态和静态库，再让 ORT 链接本次 install，不能照抄历史 KP920B 默认脚本。
- 默认编译并发 8，上限 32，并受当前配置限制。构建上限一小时、prepare 四小时、正式 eval 两小时；实际以当前任务协议为准。
- 平台、Python、依赖、NUMA 或编译配置改变时使用新的 `--work-dir`，不覆盖已冻结参考。当前独立单模型协议为 manifest v10，旧 v9/四模型 v8 或其他模型参考不能混用；版本若更新，以当前源码为准。
- 任务规则、评测器、模型、基线及参考输出是操作者维护的测量工具，不作为性能候选改动。普通构建修复不得绕过其校验。

## 验证层级

| 目的 | 验证内容 |
|---|---|
| 包装或评测协议修改 | `benchmark/test.sh`；不代表构建或性能验收 |
| KDNN MatMul/Gemm 算子或 EP 修改 | `onnxruntime_provider_test --gtest_filter='KdnnExecutionProviderTest.*'`，以及相关矩阵测试 |
| KDNN 融合 pass 或 matcher 修改 | `onnxruntime_test_all --gtest_filter='Kdnn*Test.*'` |
| KDNN 数值和并发 | `kdnn_matrix_regression` 中 `GemmKBatchTest.*`、`NeonSmallJitTest.*`；核对真实匹配项 |
| 公共执行器/线程池修改 | 框架、并行、线程池、Session、同步与适用的异步/多流回归 |
| 完整候选验证 | 通过冻结官方评测器构建、回归及动态输入完整输出比较，再按请求运行性能测量 |

执行定向测试前，先在对应二进制上用相同的 `--gtest_filter` 加上 `--gtest_list_tests`，确认列出了本次改动对应的用例。若匹配零项，检查当前版本的测试名称和构建目标，调整后再运行。

精度按冻结协议，不允许放宽容差。当前每模型两档线程配置各 19 次、共 38 次动态输出回放。按实际 `ldd`/加载证据与哈希确认 ORT/KDNN 库身份，避免 RPATH 导致测试使用旧库。

## 正式性能评测是另一项操作

仅在用户要求并具备资源时，在已准备的工作区运行：

```bash
bash benchmark/run.sh check --model 1
bash benchmark/run.sh eval --model 1
```

check/eval 只接受模型和工作目录选择，不接受临时资源覆盖。资源为独占完整 48C96T NUMA 和节点外协调器；默认 NUMA1/CPU0，CPU 编号由机器拓扑读取。共享同一节点的构建和测量须串行，非 Linux/AArch64 环境不能运行本任务正式评测。

每模型六项（B32/64/128 × 两档实例规格）、六轮 A/B，共 72 组，纯计时至少六分钟；双方 Spin OFF。每项取 KDNN/冻结 MLAS 吞吐比中位数，SCORE 为六项几何平均，无固定 1.20 倍门槛。失败最后一行 `SCORE: 0` 且非零退出；管理命令不承诺 SCORE。正式结果以评测器最后一行及 `summary.json` 为准，单测或微基准不能代替。

本参考依据需授权访问的 ONNX Runtime 任务包说明编写，记录 v10 布局，使用时须核对目标 checkout。
