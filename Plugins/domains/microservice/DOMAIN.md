# 微服务域

Kitex、Nginx、Go / Sonic 等服务进程性能（领域范围见 [仓库结构与技能规范 §4](../../../docs/repo-structure.md)）。本域目录由 `app-tuner` 与 `code-optimizer` 两个包中 `domain: microservice` 的技能迁入而成；原先的 `microservice/`（含 `kitex/`、`nginx/`、`go/`、`sonic-go/`）分组各有领域文档，其正文作为子域说明按原文保留在文末。技能一律按名引用，安装后与其他技能平铺同级。

## 成员

| Skill | 职责 | 取自技能 frontmatter 的 description 首句 |
|---|---|---|
| [`dpdk-optimization`](dpdk-optimization/SKILL.md) | DPDK 数据面业务代码性能优化标准流程 — 按"口径确认与线速预算 → 基线冻结 → 热点定位与 瓶颈建模 → 杠杆实施 → A/B 验证与记账"五阶段优化 DPDK 应用转发/收发包热路径代码， 基于 worker 核 PMU（top-down/SPE/cycles per packet）判定计算、访存延迟、带宽、同步与 系统开销四类瓶颈，查 DPDK 代码杠杆知识库（热路径纪律、批处理与双循环预取、per-lcore 化 与 cache line 对齐、查表结构与解析去重、协议分支热冷分离、NEON 向量化、无锁统计与 SP/SC 环、mbuf 复用与零拷贝）实施并交错 A/B 验证，无收益回滚记账 |
| [`go-cacheline-optimization`](go-cacheline-optimization/SKILL.md) | 当 Go 服务出现 cache miss、跨核缓存行迁移或怀疑伪共享/真共享时使用 |
| [`go-compiler-level-optimization`](go-compiler-level-optimization/SKILL.md) | 诊断并优化 Go 编译器级热点（内联预算、逃逸分析、bounds check 消除与 PGO），以编译器诊断输出和配对 benchmark 证据驱动可验证的源码级改动 |
| [`go-gc-bottleneck-diagnosis`](go-gc-bottleneck-diagnosis/SKILL.md) | 用 gctrace + GOMEMLIMIT 诊断 Go GC 是不是瓶颈：注入 `GODEBUG=gctrace=1` 后核对堆 live 峰值、next-GC goal、 GOGC 是否被 gc_tuner 钉死、STW 停顿，判断 GOMEMLIMIT 是否真正触发 |
| [`go-pprof-analysis`](go-pprof-analysis/SKILL.md) | Go 语言 pprof 性能分析 |
| [`go-protobuf-fixed-slice-bulk-copy`](go-protobuf-fixed-slice-bulk-copy/SKILL.md) | 把 Go 代码（尤其 protobuf-go internal/impl 生成式 codec）中小端机器上 fixed32/fixed64 家族 repeated 字段的逐元素编解码循环（protowire.AppendFixed32/ConsumeFixed32 + math.Float32bits/frombits 逐个转换）替换为一次性内存视图批量拷贝（unsafe.SliceData/unsafe.Slice 重解释 + append/copy），实测序列化 ~12x、反序列化 1.3~3.4x |
| [`go-runtime-patch-build`](go-runtime-patch-build/SKILL.md) | 当需要给 Go runtime 打私有补丁、在隔离构建根目录构建工具链、重编译 Go 服务、做二进制等价门控和回退时使用 |
| [`go-runtime-tuning`](go-runtime-tuning/SKILL.md) | 当 Go 服务在容器内并行度与配额不一致、GC 频率偏高或需要权衡内存与延迟时使用 |
| [`go-syncpool-optimization`](go-syncpool-optimization/SKILL.md) | 当 Go 服务 sync.Pool 创建/回收频繁、GC 后池被清空、堆内存颠簸，需要评估 GODEBUG=poolretain 与 poolprealloc 时使用 |
| [`kitex-allocation-hotspot-tuning`](kitex-allocation-hotspot-tuning/SKILL.md) | 当 Kitex 服务每请求分配偏高、堆增长快或 GC 压力大时使用 |
| [`kitex-hot-path-analysis`](kitex-hot-path-analysis/SKILL.md) | 当配置层调优见顶、需要判断是否值得改 Kitex 框架结构时使用 |
| [`kitex-profiling`](kitex-profiling/SKILL.md) | 当 Kitex 服务只有现象没有方向、需要判断瓶颈类别时使用 |
| [`kitex-thrift-codec-selection`](kitex-thrift-codec-selection/SKILL.md) | 当需要判断 Kitex 是否该启用 frugal、或编解码在火焰图中占比偏高时使用 |
| [`kitex-transport-protocol-selection`](kitex-transport-protocol-selection/SKILL.md) | 当需要在 Framed、TTHeader、gRPC 之间选型，或评估透传与 ARM64 泛化调用成本时使用 |
| [`kitex-transport-tuning`](kitex-transport-tuning/SKILL.md) | 当 Kitex 服务出现加核不涨、连接数或 fd 异常增长，或启用复用连接后长尾变差时使用 |
| [`kitex-troubleshooting`](kitex-troubleshooting/SKILL.md) | 当 Kitex 服务出现慢、抖动、连接异常或内存上涨但原因不明时使用 |
| [`kitex-version-upgrade-audit`](kitex-version-upgrade-audit/SKILL.md) | 当计划升级 Kitex 或升级后出现行为、性能回归时使用 |
| [`nginx-baseline-setup`](nginx-baseline-setup/SKILL.md) | Nginx 调优链入口（部署基线） |
| [`nginx-bottleneck-analysis`](nginx-bottleneck-analysis/SKILL.md) | Nginx 瓶颈分析技能（调优链第二环） |
| [`nginx-conf-tuning`](nginx-conf-tuning/SKILL.md) | Nginx 性能优化·配置级（调优链第三环之一，通常为分级优化的首选级别） |
| [`nginx-env-tuning`](nginx-env-tuning/SKILL.md) | Nginx 性能优化·环境级（调优链第三环之一） |
| [`nginx-kunpeng-tuning`](nginx-kunpeng-tuning/SKILL.md) | Nginx 性能优化·加速级（调优链第三环之一，最高收益也是最高风险级别） |
| [`sonic-go-pool-optimization`](sonic-go-pool-optimization/SKILL.md) | 当 Go 微服务使用 Sonic 进行高频 JSON encode/decode、临时 buffer/encoder/decoder 对象在 GC 后被清空、堆内存颠簸时使用 |

## 目录约定

- 技能直接平铺为 `Plugins/domains/microservice/<skill>/SKILL.md`；本目录恒带 `DOMAIN.md`（安装器据此识别为分组）。目录内不放置共享的 `references/` 或 `scripts/`（安装器会把它们回退复制给本域每个缺少该目录的技能）。
- Kitex 专题的两个源码树资源放在 `docs/kitex/`：完整流程 `WORKFLOW.md` 与最小 demo `assets/`。它们不在安装器的回退列表里，从未随包安装，搬迁前后都只在源码树可读；正文中指向它们的路径注明了这一点。
- Kitex 专题的共享参考 `kitex-demo-and-benchmark.md` 由 `kitex-allocation-hotspot-tuning`、`kitex-thrift-codec-selection`、`kitex-troubleshooting`、`kitex-version-upgrade-audit` 各带一份相同副本（此前由安装器从分组目录回退复制给这四个成员，安装产物不变）；修改时四处同步。
- 用例镜像的构建上下文取 `Plugins/`，路径以 `domains/microservice/<skill>/` 为前缀。
- 新增成员只在本文件登记；`skill.yaml` 以 `domain: microservice` 声明位置、以 `package` 声明所属发布包。

## Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/microservice/**`

## 子域：微服务域总览（原 microservice/ 分组文档）


线上服务进程的性能优化，本侧负责**改配置、改 OS 参数、换加速库、改运行时参数**这一类不碰业务代码的动作。

本域不再使用 `subskills/`。通用能力直接平铺在 `microservice/` 下；语言/runtime 和组件专属能力放到各自的专题目录，专题目录下再平铺 skill。

与 `code-optimizer` 侧的同名域分工：那边负责**改实现**的热路径优化（pprof 定位后的代码改写、DPDK 数据面代码），本侧负责**分层调优配置**（L1 环境 / L2 配置 / L3 加速库）。两侧 `DOMAIN.md` 互相指路。

### 成员

| Skill / 专题 | 职责 |
|---|---|
| [`microservice-ab-testing`](../../tools/microservice-ab-testing/SKILL.md) | 跨语言微服务单变量 A/B 方法：固定负载、预热、指标、正确性、判定和回退 |
| Go 语言/runtime 专题（见下文`子域：Go 专题`一节） | `go-runtime-patch-build`、`go-syncpool-optimization` |
| Sonic JSON 编解码组件专题（见下文`子域：Sonic Go 组件专题`一节） | `sonic-go-pool-optimization` |
| [`nginx-baseline-setup`](nginx-baseline-setup/SKILL.md) | Nginx 调优链入口（部署基线）：场景四要素判定、标准化部署检查、压测基线建立（httpress/wrk/ab）与调优循环纪律（单变量、逐层归因） |
| [`nginx-bottleneck-analysis`](nginx-bottleneck-analysis/SKILL.md) | Nginx 瓶颈分析：7 类瓶颈判定树、SSL 握手排查优先级、perf 火焰图/PMU 证据采集、参数精调搜索空间，输出分级路由建议 |
| [`nginx-env-tuning`](nginx-env-tuning/SKILL.md) | Nginx 优化·环境级：干扰服务（存档/恢复）、文件句柄、网卡多队列/RSS、IRQ 逐队列绑核、worker×IRQ 布局 |
| [`nginx-conf-tuning`](nginx-conf-tuning/SKILL.md) | Nginx 优化·配置级：四场景 nginx.conf 决策表（worker/keepalive/ssl session/reuseport）、TLS 证书协议决策、模板与生效纪律 |
| [`nginx-kunpeng-tuning`](nginx-kunpeng-tuning/SKILL.md) | Nginx 优化·加速级：KAL OpenSSL（运行期注入）、KAE/UADK、tcmalloc、xcall，前置快照与 Safety Gates（A/B 验证后才保留） |

本域后续迁入（逐个独立 PR）：

- `kptools-dpdk-tuning`（DPDK 应用诊断 + 顾问双模式：配置与运行参数侧调优）

### 域内路由

- 任意组件需要通用 A/B 验证 → `microservice-ab-testing`
- Go 服务 `sync.Pool`/GC 颠簸 → `go-syncpool-optimization`；需要打补丁、重编译工具链/服务 → `go-runtime-patch-build`
- Sonic JSON encode/decode 池与 buffer 复用 → `sonic-go-pool-optimization`
- 数据面转发路径要改代码 → `code-optimizer` 侧 `dpdk-optimization`
- nginx 场景 → 先由本侧 `nginx-baseline-setup` 建立 L0 基线与循环纪律，再进入 `nginx-bottleneck-analysis` 与分级优化 skill
- 转发/Web 服务只调配置与系统参数 → 本侧 nginx 调优链（`nginx-baseline-setup` → `nginx-bottleneck-analysis` → 环境级/配置级/加速级） / `kptools-dpdk-tuning`
- 需要改业务代码/算法 → `code-optimizer` 侧 `microservice/`

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/microservice/**`

## 子域：Kitex 专题（原 kitex/ 分组文档）


CloudWeGo/Kitex 是 Go 微服务 RPC 框架。本专题只放 **Kitex 组件专属** 能力：传输与连接、编解码与协议、证据解读、分诊、版本治理、框架静态分析。

通用能力不放这里：

- 单变量 A/B 的测量与判定口径 → `microservice-ab-testing`
- GOMAXPROCS、容器配额、GC 参数 → `go-runtime-tuning`
- 通用 Go profiling 方法 → `code-optimizer` 侧 `microservice/go-pprof-analysis`
- 通用运行时补丁与重编译 → `go-runtime-patch-build`
- Go 缓存行争用识别（cache miss、跨核迁移、伪共享/真共享）→ `go-cacheline-optimization`
- 绑核、IRQ 亲和、内核参数 → 由 app-tuner 主流程的 `cpu-affinity-optimization`、`network-optimization`、`os-optimization` 承接

### 推荐入口

- 需要从零做一次组件级分析与诊断 → 先读 [`WORKFLOW.md`](docs/kitex/WORKFLOW.md)，按"识别 → 基线 → 证据 → 分诊 → 单变量调优 → 验证/移交"执行。
- 只是单点问题（选 codec、选协议、要不要调事件循环）→ 直接调用对应 skill，不必走完整流程。
- WORKFLOW 是可选编排，不改变各 skill 的独立调用方式、门控与回退。

### 成员

| Skill | 职责 |
|---|---|
| [`kitex-transport-tuning`](kitex-transport-tuning/SKILL.md) | 事件循环线程数、连接形态（独占/复用）、连接池参数、与网卡中断的 NUMA 对齐 |
| [`kitex-allocation-hotspot-tuning`](kitex-allocation-hotspot-tuning/SKILL.md) | 请求路径高频分配（字符串解码、上下文链、透传元信息、请求/响应结构）的定位与削减 |
| [`kitex-thrift-codec-selection`](kitex-thrift-codec-selection/SKILL.md) | fastcodec / frugal / Apache Thrift 选型与 IDL 形态影响 |
| [`kitex-transport-protocol-selection`](kitex-transport-protocol-selection/SKILL.md) | Framed / TTHeader / gRPC 选型、元信息开销、ARM64 泛化调用可用性 |
| [`kitex-profiling`](kitex-profiling/SKILL.md) | Kitex 证据采集、特征帧解读与证据充分性判定 |
| [`kitex-troubleshooting`](kitex-troubleshooting/SKILL.md) | 症状驱动的分诊路径与最小补采建议 |
| [`kitex-version-upgrade-audit`](kitex-version-upgrade-audit/SKILL.md) | 版本默认值变更、依赖耦合、ARM64 缺口与升级对照 |
| [`kitex-hot-path-analysis`](kitex-hot-path-analysis/SKILL.md) | 框架静态热路径分析与改造候选，只输出分析不改代码 |

### 共享资产

- [`assets/`](docs/kitex/assets/README.md)：最小 echo demo（IDL、回环 handler、server/bench 模板、一键运行器），供本专题各 skill 复用。
- [`references/kitex-demo-and-benchmark.md`](kitex-allocation-hotspot-tuning/references/kitex-demo-and-benchmark.md)：demo 搭建与 Kitex 专属测量注意事项。

验证资产按需放置：`evals/eval_queries.json` 只覆盖近名易混对（transport / protocol / codec、allocation / runtime），其余 skill 以 SKILL.md 内的「命中验证与越界验证」作为验收，不强行补齐。

### 域内路由

- 加核不涨、系统调用占比高、连接数/fd 异常、复用连接后长尾变差 → `kitex-transport-tuning`
- 每请求分配高、GC 频繁且堆增长快 → 先 `kitex-allocation-hotspot-tuning`，参数层再去 `go-runtime-tuning`
- cache miss 高、跨核缓存行迁移或怀疑伪共享/真共享 → `go-cacheline-optimization`（先识别优化点，再决定改代码或打补丁）
- 判断该用哪种编解码 → `kitex-thrift-codec-selection`；判断该用哪种传输协议/是否付元信息成本 → `kitex-transport-protocol-selection`
- 不知道该采什么证据、或火焰图看不懂 Kitex 帧 → `kitex-profiling`
- 只有现象没有方向 → `kitex-troubleshooting`
- 计划升级或升级后回归 → `kitex-version-upgrade-audit`
- 配置层已到瓶颈、想评估是否值得改框架 → `kitex-hot-path-analysis`（产出候选清单，落地由 code-optimizer 承接）
- 需要验证收益 → 统一走 `microservice-ab-testing`

### 依赖方向

```text
kitex-troubleshooting
  ├── kitex-profiling
  ├── kitex-transport-tuning
  ├── kitex-allocation-hotspot-tuning
  ├── kitex-thrift-codec-selection
  └── kitex-transport-protocol-selection
        └── 统一验证：microservice-ab-testing
参数层：go-runtime-tuning
缓存行识别：go-cacheline-optimization
候选落地：code-optimizer（由 kitex-hot-path-analysis 输出候选）
```

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/microservice/**`

## 子域：Nginx 调优链（原 nginx/ 分组文档）


本子域承载 nginx 调优链。`install.sh` 只在含 `DOMAIN.md` 的目录递归安装；本文件使
`Plugins/domains/microservice/<skill>/` 下的 skill 对 claude / opencode 两条安装链可见。
成员按系列 PR 合入；未合入成员的登记行为规划信息，目录在对应 PR 合入后出现。

### 成员

| Skill | 职责 |
|---|---|
| `nginx-baseline-setup` | 调优链入口：场景四要素、部署检查、L0 基线与调优循环纪律 |
| `nginx-bottleneck-analysis` | 瓶颈判定树、perf/PMU/网卡/TCP 证据采集与分级路由 |
| `nginx-env-tuning` | 环境级：干扰服务、句柄、网卡多队列/RSS、IRQ 绑核 |
| `nginx-conf-tuning` | 配置级：四场景 nginx.conf 决策、TLS/session/reuseport 模板 |
| `nginx-kunpeng-tuning` | 加速级：KAL/KAE/tcmalloc/xcall 与回退纪律 |

### 组内路由

默认从 `nginx-baseline-setup` 建立 L0 基线，再按瓶颈结论进入环境级 / 配置级 / 加速级；每级变更后回基线复测。路由以各 SKILL.md 与 `microservice/DOMAIN.md` 为准。

## 子域：Go 专题（原 go/ 分组文档）


Go 语言和 runtime 层面的通用优化能力。专题内不放 `subskills/`，每个 skill 直接平铺在 `go/` 下。

### 成员

| Skill | 职责 |
|---|---|
| [`go-runtime-patch-build`](go-runtime-patch-build/SKILL.md) | Go runtime 补丁、隔离构建根目录、工具链构建、服务重编译、二进制等价门控和回退 |
| [`go-syncpool-optimization`](go-syncpool-optimization/SKILL.md) | `sync.Pool` 的 `poolretain`/`poolprealloc` 参数决策、内存风险和拒绝条件 |
| [`go-cacheline-optimization`](go-cacheline-optimization/SKILL.md) | 缓存行争用的证据采集、差分诊断、字段归属、假设验证与优化点卡片；只识别优化点，不设计具体修复方案 |

### 域内路由

- 需要评估 `sync.Pool` 参数 → `go-syncpool-optimization`
- 需要判断 Go 服务是否存在缓存行争用、定位热点字段或评估优化价值 → `go-cacheline-optimization`
- 需要应用补丁、构建 Go 工具链、重编译服务或回退 → `go-runtime-patch-build`
- 需要 pprof 证据 → `code-optimizer` 侧 `microservice/go-pprof-analysis`
- 需要通用 A/B 方法 → `microservice-ab-testing`

### 依赖方向

```text
go-syncpool-optimization
  ├── go-runtime-patch-build
  ├── microservice-ab-testing
  └── go-pprof-analysis（按需）

go-cacheline-optimization
  ├── go-pprof-analysis
  ├── microservice-ab-testing（验证阶段按需）
  └── go-runtime-patch-build（执行阶段按需）
```

依赖只写 skill 名，不写跨目录相对路径；安装后按顶层 skill 查找。

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/microservice/**`

## 子域：Sonic Go 组件专题（原 sonic-go/ 分组文档）


`github.com/bytedance/sonic` JSON 编解码组件专属的微服务优化能力。专题内不放 `subskills/`，skill 直接平铺在 `sonic-go/` 下。

### 成员

| Skill | 职责 |
|---|---|
| [`sonic-go-pool-optimization`](sonic-go-pool-optimization/SKILL.md) | Sonic encode/decode 池清单、热点定位、buffer 复用和通用池参数落地 |

### 域内路由

- Sonic JSON 编解码池/热点 → `sonic-go-pool-optimization`
- 通用 `sync.Pool` 参数 → `go-syncpool-optimization`（按技能名引用，安装后同级）
- pprof 证据 → `code-optimizer` 侧 `microservice/go-pprof-analysis`
- 通用 A/B 方法 → `microservice-ab-testing`

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/microservice/**`

## 子域：微服务域（code-optimizer 侧，原 code-optimizer 侧 microservice/ 分组文档）


线上服务进程的性能优化。本域按"改代码 / 改配置"分层：**改实现**的热路径优化属于本域；
**改配置/改 OS 参数/换库**的应用调优属于 app-tuner 侧的同名域（另一个 PR 迁入）。

### 成员

| Skill | 职责 |
|---|---|
| [`go-pprof-analysis`](go-pprof-analysis/SKILL.md) | Go 服务 pprof 分析：CPU / heap / goroutine / block / mutex 五类 profile，goroutine 泄漏、`go tool trace`、服务侧瓶颈定位 |

成员（原“后续迁入”清单，均已随本领域迁入）：

- code-optimizer 侧：`go-gc-bottleneck-diagnosis`（Go GC 瓶颈诊断：gctrace + GOMEMLIMIT 证伪，堆峰值/next-GC goal/GOGC/STW 四判据，注入生效验证与透传坑）、`dpdk-optimization`（数据面转发热路径代码的五阶段优化）
- app-tuner 侧：nginx 调优链（`nginx-baseline-setup` 部署基线 → `nginx-bottleneck-analysis` 瓶颈分析 → `nginx-env-tuning` 环境级 / `nginx-conf-tuning` 配置级 / `nginx-kunpeng-tuning` 加速级）、
  `kptools-dpdk-tuning`（DPDK 应用诊断 + 顾问双模式）

### Review

- owners: []（待指派，填写 GitCode 用户名）
- 评审范围：`Plugins/domains/microservice/**`
