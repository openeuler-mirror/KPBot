---
name: pytorch-kdnn-dispatch
description: 为 PyTorch CPU 推理算子接入 KDNN，处理已有 ATen 算子的 Dispatcher 替换、原生入口保存、透明回退与严格调用。适用于新增后端适配、排查覆盖递归、禁用失效和回退掩盖错误；仅新增独立自定义算子时按需使用注册部分。
license: MulanPSL-2.0
compatibility: Linux CPU / AArch64; PyTorch / LibTorch C++ extension with KDNN backend.
metadata:
  skill_type: guideline
  domain: pytorch-inference
---

# PyTorch KDNN Dispatcher 接入

从技能目录运行 `python3 cases/cpu-routing/run.py` 可复验[四条 CPU 路由](cases/cpu-routing/case.yaml)。用例注册自有算子，以调用计数验证原生回退和执行异常传播。迁移到已有 ATen 算子时，见[原生入口与注册边界](references/dispatcher.md)。

把算子支持判断、后端执行和注册生命周期分开，保留 ATen 原有调用接口，并提供可直接验证 KDNN 的严格入口。

## 确认接入契约

从目标仓库确认编译工具链、Torch/KDNN 版本与接口头文件、完整算子名与 overload、schema、目标 dispatch key、推理模式和后端支持范围。区分新增 `torch.ops.<namespace>` 算子与覆盖现有 ATen 算子；注册一个新名称不会自动替换原生调用。

检查目标代码已有的注册与控制设施，优先扩展现有入口。没有统一注册入口时，将算子规格、注册句柄所有权和执行路由分别组织，避免每个算子重复维护初始化逻辑。

## 实施流程

### 1. 保存原生入口并管理注册所有权

在写入覆盖之前，核对完整 schema，包括返回结构、默认值和 alias 语义，并保存原生执行入口。需要回退的 key 可能通过 Composite 或 backend fallback 获得实现，不能只找直接注册的 CPU kernel。以 LibTorch 2.x 为例，最小调用链为：在注册覆盖前通过 `c10::Dispatcher::singleton().findSchemaOrThrow(name, overload)` 取得 `c10::OperatorHandle`，再用目标版本对应的内核查找接口（如 `findKernel` / `computed_table` 或项目封装的原生保存入口）提取待覆盖 key 对应的原生 `c10::KernelFunction`；**若无法取得有效的原生入口，必须在写入覆盖之前停止初始化并返回失败**，不得继续覆盖或用普通算子句柄替代。

宏注册与显式 `torch::Library` 都能进入 Dispatcher。沿用目标项目的生命周期：固定自定义算子可使用宏；需要运行时安装、失败撤销和持有注册句柄时使用受管理的 Library 对象。模板负责复用装配代码，不替代注册 API。

注册资源保持存活；初始化失败撤销本次已安装资源。初始化安排在模型工作线程启动前，不能把项目控制锁理解为整个 Dispatcher 的事务锁。

### 2. 分开透明与严格入口

| 条件 | 透明 eager | 严格入口 |
|---|---|---|
| eager 开关关闭 | 原生 | 按严格入口自身契约执行 |
| 推理条件不满足 | 原生 | 明确报错 |
| 元数据或后端能力不支持，尚未执行 | 原生 | 明确报告不支持 |
| 后端成功执行 | 返回结果 | 返回结果 |
| 构造、分配或执行抛异常 | 传播异常 | 传播异常 |

开关改变路由，不通过反复注销/注册实现 enable/disable。不要捕获所有异常再执行原生：这会隐藏后端故障，并可能重复有副作用的操作。

### 3. 分层适配输入与输出

按 schema 解包，先判断 dtype、device、shape 和算子参数，再验证真实 stride、storage offset、可访问存储及后端表示能力。不要用 shape 检查代替存储检查，也不要为了通过后端校验静默改变算子公式。

后端支持才执行，正常完成后发布结果。保持广播、alpha/beta、bias、tuple 返回及必要的 alias/version 行为。需要复制或变换布局时，把成本计入调用链。

Meta/Fake 仅推导元数据，不读取真实数据或调用 KDNN。CPU 推理接入不意味着已实现反向传播；AutogradCPU 等 key 的行为要与项目推理边界一致。

### 4. 正确调用原生实现

直接调用保存的原生入口，避免再次调用同名 ATen 算子递归进入覆盖。原生内核可能继续调用其他被覆盖算子，因此使用可嵌套、异常退出后能恢复的线程局部 bypass。

不要通过随意删除 CPU dispatch key 冒充原生回退。线程局部 bypass 不自动传播到线程池；按项目真实执行链验证。

### 5. 验证行为

覆盖支持输入命中、禁用走原生、不支持输入的 eager/strict 差异、原生嵌套调用和异常后的 bypass 恢复。通过可观测的后端调用或测试注入确认命中，不能只比较输出。

改动注册机制时补充初始化重复调用、部分安装失败和句柄释放测试；只增加算子时复用已有机制测试，重点检查新增 schema、返回结构与支持边界。

## 交付

提供接入代码、支持/回退条件、实际调用链和运行过的测试结果。目标 KDNN 环境不可用时，列明尚未执行的运行验证，不把静态检查视为后端验收。

## 限制

保存原生 kernel 不代表可任意卸载其动态库。Torch 注册内部接口及 KDNN API 可能随版本变化，移植时核对目标版本源码和头文件。这里不默认提供热卸载或训练支持。
