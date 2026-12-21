# Go 运行时、编译器与 Sonic 序列化优化（microservice 子领域）

Go 语言与运行时层面的通用性能分析、参数调优与源码/工具链优化能力，含 Sonic JSON 编解码池与 Protobuf 定长切片批量拷贝专项。

- 发布插件：`kpbot-ms-golang`（Claude Code：`/plugin install kpbot-ms-golang@kpbot-marketplace`；install.sh：`--plugins kpbot-ms-golang`）
- 所属领域：[微服务与数据面域](../DOMAIN.md)，子领域登记与负责人见 [`domain.yaml`](../domain.yaml)
- 本目录只放 `DOMAIN.md`、`.claude-plugin/plugin.json` 与成员技能目录，不放共享的 `references/`、`scripts/`（见 [仓库结构 §1.2](../../../../docs/governance/repo-structure.md)）

## 组内与跨插件路由

- Go 服务 CPU / heap / goroutine / block / mutex 五类画像采集与泄漏定位 → `go-pprof-analysis`
- 注入 gctrace 核对 GOMEMLIMIT / GOGC / STW 判断 GC 是否为真瓶颈 → `go-gc-bottleneck-diagnosis`
- 容器 CPU/内存配额对齐、GOMAXPROCS 与 GC 参数调优 → `go-runtime-tuning`
- 评估 `sync.Pool` 池保留与预分配参数 → `go-syncpool-optimization`；Sonic JSON encode/decode 池与 buffer 复用 → `sonic-go-pool-optimization`
- 给 Go runtime 打私有补丁、隔离构建工具链、重编译服务与二进制等价门控 → `go-runtime-patch-build`
- 编译器级内联预算、逃逸分析、边界检查消除（BCE）与 PGO 优化 → `go-compiler-level-optimization`
- Protobuf-go 小端定长数值切片逐元素循环改批量内存拷贝 → `go-protobuf-fixed-slice-bulk-copy`
- 缓存行争用（perf c2c / 伪共享识别）→ `go-cacheline-optimization`（`kpbot-tools-profiling`）；单变量 A/B 验证 → `microservice-ab-testing`（`kpbot-tools-ab-bench`）

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 发布插件 | 可见性 | description 首句 |
|---|---|---|---|
| [`go-compiler-level-optimization`](go-compiler-level-optimization/SKILL.md) | `kpbot-ms-golang` | public | 诊断并优化 Go 编译器级热点（内联预算、逃逸分析、bounds check 消除与 PGO），以编译器诊断输出和配对 benchmark 证据驱动可验证的源码级改动 |
| [`go-gc-bottleneck-diagnosis`](go-gc-bottleneck-diagnosis/SKILL.md) | `kpbot-ms-golang` | public | 用 gctrace + GOMEMLIMIT 诊断 Go GC 是不是瓶颈：注入 `GODEBUG=gctrace=1` 后核对堆 live 峰值、next-GC goal、 GOGC 是否被 gc_tuner 钉死、STW 停顿，判断 G… |
| [`go-pprof-analysis`](go-pprof-analysis/SKILL.md) | `kpbot-ms-golang` | public | Go 语言 pprof 性能分析 |
| [`go-protobuf-fixed-slice-bulk-copy`](go-protobuf-fixed-slice-bulk-copy/SKILL.md) | `kpbot-ms-golang` | public | 把 Go 代码（尤其 protobuf-go internal/impl 生成式 codec）中小端机器上 fixed32/fixed64 家族 repeated 字段的逐元素编解码循环（protowire.AppendFixed32/Co… |
| [`go-runtime-patch-build`](go-runtime-patch-build/SKILL.md) | `kpbot-ms-golang` | public | 当需要给 Go runtime 打私有补丁、在隔离构建根目录构建工具链、重编译 Go 服务、做二进制等价门控和回退时使用 |
| [`go-runtime-tuning`](go-runtime-tuning/SKILL.md) | `kpbot-ms-golang` | public | 当 Go 服务在容器内并行度与配额不一致、GC 频率偏高或需要权衡内存与延迟时使用 |
| [`go-syncpool-optimization`](go-syncpool-optimization/SKILL.md) | `kpbot-ms-golang` | public | 当 Go 服务 sync.Pool 创建/回收频繁、GC 后池被清空、堆内存颠簸，需要评估 GODEBUG=poolretain 与 poolprealloc 时使用 |
| [`sonic-go-pool-optimization`](sonic-go-pool-optimization/SKILL.md) | `kpbot-ms-golang` | public | 当 Go 微服务使用 Sonic 进行高频 JSON encode/decode、临时 buffer/encoder/decoder 对象在 GC 后被清空、堆内存颠簸时使用 |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`../domain.yaml`](../domain.yaml)
- 评审范围：`skills/domains/microservice/golang/**`
