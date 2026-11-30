# 编译图选择与运行验证

本例的 Dynamo backend 接收 `GraphModule` 和示例输入。在分解前匹配 `torch.mm`，从输入节点的 `meta["example_value"]` 读取收缩维度，只替换 K=4 的节点。另一个 K=3 的矩阵乘法依然保留。改写后运行 `graph.lint()`、`recompile()`，再委托 Inductor 编译。

严格算子通过 `torch.library` 分别注册 CPU 与 Meta 实现。Meta 按输入推导输出形状，不读数据、不计执行次数。CPU 替身使用 PyTorch 完成数值计算并记录调用。两次调用同一编译函数，应得到一张含一次替换、一次保留的图和两次严格 CPU 调用；只检查输出不能发现漏替换。

示例使用静态 CPU FP32 输入、`fullgraph=True` 和 `dynamic=False`。`torch._inductor.compile_fx` 属于内部接口，捕获阶段的 target 和节点元数据也可能随版本变化。移植时先看实际捕获图；动态维不能证明准入时保留原节点。换成真实 KDNN 时应替换 CPU 实现，另查库内调用证据；替身计数只证明到达外部算子。
