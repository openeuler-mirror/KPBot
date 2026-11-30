# PyTorch CPU 推理优化域

面向 PyTorch CPU 推理场景的算子后端接入、编译集成、执行复用、数值验证与性能归因。技能根据使用者目标环境的接口、版本与支持范围实施，可独立用于算子后端开发和验证；其中 `operator-cache-prepack` 与 `operator-stage-profiling` 同样可复用于其他 C++ CPU 推理后端。

## 成员

> **占位 · 随独立 MR 逐个迁入**。为避免并行 MR 冲突与死链，本域 `DOMAIN.md` 基座仅登记一次，成员 MR 不重复修改本文件；成员合入后再统一转为带链接的成员表（或由域维护者登记）。

| Skill | 使用场景 |
|---|---|
| _（待迁入）_ | — |

### 本域计划迁入（逐个独立 MR，均只动各自的 `skills/pytorch-inference/<skill>/**`）

- `pytorch-kdnn-dispatch` —— 替换 ATen CPU 算子，设计原生回退和严格 KDNN 入口
- `pytorch-kdnn-compile` —— FX 图选择、Fake/Meta 和 Inductor 外部调用接入
- `operator-cache-prepack` —— 复用后端执行实例和权重打包数据（不限于 PyTorch）
- `pytorch-operator-accuracy` —— 独立参考、边界输入和严格路径的算子精度验证
- `pytorch-compile-analysis` —— 编译图、布局转换、生成代码与实际后端调用分析
- `operator-stage-profiling` —— CPU 算子热点采样、阶段耗时与并行成本归因（不限于 PyTorch）

每个技能可独立使用。开发接入时按当前问题选取技能，不强制运行全部流程。已有 `parallel-unique-pytorch` 面向并行 unique 和新增自定义算子；本域的 dispatch 技能面向已有 ATen 算子的后端替换。

## Review

- owners: []（待指派）
- 评审范围：`Plugins/code-optimizer/skills/pytorch-inference/**`
- 成员登记在本文件；安装时技能展开为平铺目录，不依赖分组之间的相对引用。
