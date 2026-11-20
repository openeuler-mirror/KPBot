---
name: kpbot-go-compiler-level-optimi-go-inline-escape-
description: 处理 Go compiler-level optimization / go-inline-escape-bce 场景的候选技能；由 Skill-RSI 从重复出现的未覆盖问题生成，需人工评审后注册。
---

# Go compiler-level optimization / go-inline-escape-bce

> 这是 RSI 生成的脚手架草案，不是已注册技能。

## 触发条件

- 问题类别：`Go compiler-level optimization`
- 模式：`go-inline-escape-bce`
- 证据：support=1，distinct_runs=1，evidence_backed=1
- 现有技能覆盖：`none`

## 输入

- 目标源码/函数/行号
- 运行上下文与平台信息
- 相关 RUN 证据路径

## 执行步骤

1. 确认触发条件与排除条件。
2. 读取 `references/evidence.md` 中记录的日志证据。
3. 执行候选优化或诊断流程。
4. 输出结构化结果，并明确哪些结论是 estimate。

## 输出

```json
{
  "skill": "kpbot-go-compiler-level-optimi-go-inline-escape-",
  "status": "applied|skipped|failed",
  "evidence_refs": [],
  "notes": ""
}
```

## 限制

- 失败候选不得写成已验收成功。
- 没有 target/historical 证据时只能输出 estimate。
- 注册到路由或 marketplace 之前必须人工评审。
