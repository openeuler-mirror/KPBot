# ONNX Runtime 端到端构建测试域

负责 ONNX Runtime 的构建、测试、代码检查及框架接入验证。与搜推业务 DAG、向量检索和应用运行参数调优分别归档。

## 成员

| Skill | 职责 |
|---|---|
| [`ort-build-test`](ort-build-test/SKILL.md) | ONNX Runtime 源码配置与增量构建、C++/Python 定向测试、lint；附 KPBench/KDNN 分支的验证边界 |

## 域内路由

- 请求编译 ORT、配置 EP、生成 wheel、运行或排查测试、检查格式时，使用 `ort-build-test`。
- 请求设计或实现 attention 融合、布局或算子优化时，使用已安装的 `ort-kdnn-attention-opt`；本域技能负责相应构建和测试，不替代优化设计。
- 原有推理相关 skill 尚在其他目录，本次不移动或复制它们。安装器按 `DOMAIN.md` 发现本域，将技能展开到目标工具的 `skills/ort-build-test/`。

## Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/code-optimizer/skills/onnxruntime-e2e-build-test/**`。
- 新成员在本文件登记，不改插件 README 的总表或全局路由表。
