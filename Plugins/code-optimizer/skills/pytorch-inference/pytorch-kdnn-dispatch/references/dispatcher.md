# 如何验证原生入口和 CPU 路由

`torch.library.Library(ns, "DEF")` 定义 schema；`impl(name, fn, key)` 绑定实现。示例为自有算子先注册 `CompositeExplicitAutograd` 实现，再为同一 schema 注册优先级更高的 CPU 实现。两条路径故意返回相同的值，路由靠各自的调用计数验证。保持 `Library` 对象存活直到最后一次调用。

示例已持有原生函数，可以直接调用。覆盖已有 ATen CPU kernel 时，`torch.ops.aten.*` 只是算子句柄；保存该句柄后再调用，仍会经过当前 Dispatcher。需要在覆盖前取得可独立调用的原生实现，并验证原生内部嵌套调用与异常退出时的行为。C++ 捕获 computed kernel 的接口和 ABI 需按目标 LibTorch 构建核对。

用不支持的 dtype 检查**进入后端之前**的路由，再用后端内部抛错检查**进入之后**的路由。前者允许透明回退，后者要求错误向上传播且原生计数不增加。本用例只注册私有命名空间里的 CPU 算子，不验证 KDNN 二进制、训练或第三方覆盖。
