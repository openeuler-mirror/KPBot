---
name: pytorch-compile-analysis
description: 分析 PyTorch torch.compile 的图捕获、graph break、重编译、算子分解融合、布局转换和生成代码，关联实际运行后端。适用于 eager 与 compile 的性能或数值差异、算子未命中、布局变化及编译开销定位。
license: MulanPSL-2.0
compatibility: Linux CPU / AArch64; PyTorch >= 2.2 with torch.compile and CPU profiler (C++ compiler required for Inductor).
metadata:
  skill_type: diagnostics
  domain: pytorch-inference
---

# PyTorch 编译图与执行路径分析

沿模型入口、Dynamo 图、AOT 图、Inductor 生成代码和实际调用建立证据链。按症状选择需要观察的阶段，不默认导出所有产物。

## 采集示例

在安装 CPU PyTorch、可运行 `torch.compile`（使用默认 Inductor 后端时还需可用 C++ 编译器）的 Python 环境中，从本技能目录运行[采集脚本](scripts/capture_compile.py)。默认用一个小型线性层和 ReLU 演示完整流程：

```bash
python3 scripts/capture_compile.py --output demo-compile
```

对自己的模型，传 `--factory my_workload:make_case`。模块须能从当前目录或 `PYTHONPATH` 导入且仅传入受信任的本地负载模块；工厂可返回单组输入 `(model, args, kwargs)`（如 `(model.eval(), (input_tensor,), {})`），或返回有序多组调用 `(model, [(args1, kwargs1), (args2, kwargs2), ...])` 以复现变化输入（如 `batch=1` 后接 `batch=8`）触发的重编译。单组输入模式下脚本在关闭梯度的作用域内执行首次调用、预热和一次 CPU profiler 采集；多组序列模式下按序执行全部前置调用，并对最后一次调用采集 CPU profiler（在 `run.json` 中记录 `profiled_call_index` 与各次调用输入形状）。用 `--backend` 选择已注册的后端（仅排查图捕获或无 C++ 编译器时可用 `eager` 或 `aot_eager`）。

输出目录必须尚不存在。`compiler.log` 保存捕获图和编译日志；使用 Inductor 时，从 `debug/` 和 `cache/` 查看中间图和生成代码。`run.json` 记录输入输出的 shape/stride，`cpu-trace.json` 和 `operators.txt` 记录一次预热后的实际调用。仅在 trace 暴露相应事件时，才能据此判断具体库内核。原始编译产物可能带有被测模型的源码、符号和本机路径；对外分享前选取必要片段并脱敏。

沿 FX 节点、分解后的算子和生成代码定位第一个差异，再用相同输入的运行记录确认。有关断图、布局转换与实际调用的判断，见[编译证据解读](references/compile-evidence.md)。从技能目录运行 `python3 cases/capture/run.py` 可复验[编译采集用例](cases/capture/case.yaml)。

