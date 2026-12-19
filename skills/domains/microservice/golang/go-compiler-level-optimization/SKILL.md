---
name: go-compiler-level-optimization
description: 诊断并优化 Go 编译器级热点（内联预算、逃逸分析、bounds check 消除与 PGO），以编译器诊断输出和配对 benchmark 证据驱动可验证的源码级改动。
---

# Go compiler-level optimization

> 来源说明：最初由 Skill-RSI 从 Kunpeng gjson 轨迹提炼，已迁入 `microservice/golang` 子领域并随 kpbot-ms-golang 插件登记至 `catalog/skills.json`。

## 功能

当 Go 热循环的瓶颈不是算法或内存布局，而是编译器没有内联、发生逃逸或不必要的 bounds check 时，本技能用编译器和 benchmark 证据定位问题，给出可验证的源码级改动。

适用场景：

- Go 任务中 `analyze-hotspot` / `apply-optimization` 只覆盖 C 编译器标志、NEON 或 objdump，没有 Go 编译器证据；
- 热点函数很小但调用频繁，怀疑 inline budget 或函数调用开销；
- 参数/返回值发生逃逸，或 `interface{}` boxing 导致额外分配；
- 循环内重复索引或切片操作引入 bounds check；
- 需要判断 PGO 或源码形态调整是否值得做。

## 触发条件

- 任务语言是 Go，且已有 profile/benchmark 证据指向编译器行为；
- 现有技能无法解释 inline、escape、bounds check 或 PGO；
- 证据来自 target/historical 运行，而不是 fixture/estimate；
- 参考 gap：`G-d928fe8a7f79`，`go-inline-escape-bce`。

## 输入

- 目标包、函数、行号和当前源码；
- `go test -bench` / pprof / benchmark 原始数据；
- Go 版本、GOOS/GOARCH、编译参数；
- 允许修改的路径和正确性门禁。

## 诊断顺序

1. 用 `go test -bench ... -cpuprofile` 或现有 profile 确认热点函数。
2. 用 `go build -gcflags=-m`（必要时 `-m -m`）检查 inline 与 escape 决策，用 `go build -gcflags='-d=ssa/check_bce/debug=1'`（必要时 `-d=ssa/prove/debug=1`）检查 bounds check 决策。
3. 用 `benchstat` 对比修改前后的 `ns/op`、`B/op`、`allocs/op`，并检查 CV/MAD。
4. 只做能被编译器输出或 benchmark 证实的改动；没有证据时返回 `skipped`。

## 候选优化

- Inline：减小 wrapper、拆分过大函数、避免阻止内联的闭包/接口；必要时用 `//go:noinline` 做对照实验。
- Escape：返回具体类型、避免不必要的指针/接口、复用 scratch buffer、预分配。
- Bounds check：hoist 长度计算、使用切片范围、减少重复索引；用 `-gcflags='-d=ssa/check_bce/debug=1'` 确认消除。
- PGO：在工具链支持时用 `-pgo` 做 A/B，确认收益超过噪声。
- 不使用 C 编译器 `-O3`/`-march`、NEON intrinsic 或 objdump 作为 Go 主路径。

## 验证

- `go test ./...` 与任务要求的 workload 自检通过；
- benchmark 至少 6 轮配对，报告中位数、CV/MAD；
- 涉及 gjson 时，default/faststring1/faststring2/fastpath 四种差分逐字节一致；
- 单次小于 5% 的变化不得写成性能提升。

## 输出

```json
{
  "skill": "go-compiler-level-optimization",
  "status": "applied|skipped|failed",
  "evidence_refs": [],
  "diagnosis": {
    "inline": "observed|not_observed|unknown",
    "escape": "observed|not_observed|unknown",
    "bounds_check": "observed|not_observed|unknown"
  },
  "benchmark": {
    "rounds": 6,
    "median_delta": "estimate|measured|unknown",
    "cv": "estimate|measured|unknown"
  },
  "notes": ""
}
```

## 限制

- 没有 target/historical 实测证据时只能输出 estimate，不得写成已验证收益。
- 不改变公开 API 语义，不默认开启 FastPath/FastString，不特判 benchmark 输入。
