# 微服务与数据面域

Kitex、Nginx、Go / Sonic、DPDK 等服务进程与数据面性能（领域范围见 [仓库结构与技能规范 §4](../../../docs/governance/repo-structure.md)）。

本域已按子领域拆分（[仓库结构 §1.2](../../../docs/governance/repo-structure.md)）：**每个子领域是一个目录、一个可单独安装的插件，也是一个负责人边界**。子领域在 [`domain.yaml`](domain.yaml) 中登记（插件名、范围、owners），各子领域目录下的 `DOMAIN.md` 记录其成员、域内路由与评审口径。跨领域通用的缓存行争用采样与归属技能 `go-cacheline-optimization` 已归位至 [`skills/tools/`](../../tools/README.md)（随 `kpbot-tools-profiling` 发布）；原位于 [os-system-tuning 域](../os-system-tuning/DOMAIN.md) 的 `kptools-dpdk-tuning` 已迁入本域 `dpdk/` 子领域，与 `dpdk-optimization` 合为完整的 DPDK 调优与代码优化插件。技能一律按名引用，安装后与其他技能平铺同级。

## 子领域

<!-- BEGIN GENERATED:subdomains (tools/build_domain_docs.py) -->
| 子领域 | 目录 | 插件 | 技能数 | 范围 |
|---|---|---|---|---|
| [CloudWeGo Kitex RPC 框架调优与诊断](kitex/DOMAIN.md) | `kitex/` | `kpbot-ms-kitex` | 8 | CloudWeGo/Kitex Go RPC 框架的证据采集、症状分诊、传输与连接形态调优、Thrift 编解码与传输协议选型、请求路径高频分配削减、版本升级审计与框架热路径静态分析 |
| [Nginx 分级性能调优与鲲鹏加速](nginx/DOMAIN.md) | `nginx/` | `kpbot-ms-nginx` | 5 | Nginx 服务从部署基线建立、7 类瓶颈判定树与 PMU/火焰图归因，到环境级（网卡多队列/RSS/IRQ 绑核）、配置级（四场景 nginx.conf 与 TLS 模板）与鲲鹏加速级（KAL/KAE/tcmalloc/xcall）的闭环调优链 |
| [Go 运行时、编译器与 Sonic 序列化优化](golang/DOMAIN.md) | `golang/` | `kpbot-ms-golang` | 8 | Go 服务的 pprof 五类画像、gctrace+GOMEMLIMIT GC 瓶颈诊断、容器配额与运行时参数调优、sync.Pool 与 Sonic JSON 编解码池复用、编译器级内联/逃逸/BCE/PGO 优化、Protobuf 定长切片批量拷贝与私有 runtime 补丁构建 |
| [DPDK 数据面调优与转发热路径优化](dpdk/DOMAIN.md) | `dpdk/` | `kpbot-ms-dpdk` | 2 | DPDK 应用的双模式配置诊断与分层调优（BIOS/内核/EAL/mbuf/PMD 网卡/低时延功耗）以及数据面转发热路径代码的五阶段 PMU 瓶颈建模与代码杠杆优化 |

整域安装用 bundle 插件 `kpbot-microservice`（依赖上表全部插件，本身不含技能）。
<!-- END GENERATED:subdomains -->

## 安装

- 单个子领域：Claude Code 用 `/plugin install <插件>@kpbot-marketplace`；install.sh 用 `bash install.sh project <claude|opencode|codex|dsh> --plugins <插件>[,<插件>...]`。插件声明的硬依赖（如跨语言微服务单变量 A/B 验证所在的 `kpbot-tools-ab-bench`）会一并安装；可选联动的缓存行争用采样（`go-cacheline-optimization`）仅作为 `suggests` 提示，需要时另行安装 `kpbot-tools-profiling`。
- 整个领域：安装 bundle 插件 `kpbot-microservice`。
- 不带 `--plugins` 时，安装器仍安装全部插件（含本域全部子领域），行为与拆分前一致。

## 跨子领域路由

- 任意组件需要单变量 A/B 压测与回归判定 → `microservice-ab-testing`（位于 `kpbot-tools-ab-bench`）
- CloudWeGo/Kitex RPC 服务调优、协议/编解码选型或症状分诊 → [Kitex 子领域](kitex/DOMAIN.md)（`kpbot-ms-kitex`）
- Nginx HTTP / HTTPS 反向代理与 Web 服务分级调优 → [Nginx 子领域](nginx/DOMAIN.md)（`kpbot-ms-nginx`）
- Go 语言通用 profiling、GC / 容器配额 / `sync.Pool` / Sonic JSON 池、编译器诊断、Protobuf 切片拷贝或私有 runtime 补丁 → [Go 子领域](golang/DOMAIN.md)（`kpbot-ms-golang`）
- Go 服务缓存行争用（perf c2c / 伪共享与真共享识别） → `go-cacheline-optimization`（位于 `kpbot-tools-profiling`）
- DPDK 应用环境/EAL/PMD 配置诊断调优或转发热路径 C 代码优化 → [DPDK 子领域](dpdk/DOMAIN.md)（`kpbot-ms-dpdk`）

## 目录约定

- 领域根目录只放 `domain.yaml`、`DOMAIN.md` 与已登记的子领域目录；子领域目录放 `DOMAIN.md`、`.claude-plugin/plugin.json`、成员技能目录及子领域源码树文档/演示资产，不放共享的 `references/`、`scripts/`（`tools/validate_catalog.py` R10）。
- Kitex 专题的两个源码树资源（完整编排流程 [`WORKFLOW.md`](kitex/WORKFLOW.md) 与最小回环 demo [`assets/`](kitex/assets/README.md)）归置在 [`kitex/`](kitex/DOMAIN.md) 子领域目录内，DPDK 实操手册 [`dpdk-tuning-runbook.md`](dpdk/dpdk-tuning-runbook.md) 归置在 [`dpdk/`](dpdk/DOMAIN.md) 子领域目录内，均不随包安装。
- 用例镜像的构建上下文取 `skills/`（从 `cases/<case>/` 起上溯六级），`dockerfile` 与 `COPY` 路径以 `domains/microservice/<subdomain>/<skill>/` 为前缀。
- 新增技能：放进对应子领域目录，`skill.yaml` 声明 `domain: microservice`、`subdomain: <子领域>`、`package: <子领域插件>`（R11）；正文按名提到的其他插件的技能写进 `requires`（硬依赖，安装时一并装上）或 `suggests`（软依赖，运行时提示）（R12）。
- 成员表与子领域索引由 `tools/build_domain_docs.py` 生成，不手改；手写内容放在生成区块之外。

## 成员

<!-- BEGIN GENERATED:members (tools/build_domain_docs.py) -->
| Skill | 子领域 | 发布插件 | description 首句 |
|---|---|---|---|
| [`dpdk-optimization`](dpdk/dpdk-optimization/SKILL.md) | DPDK 数据面调优与转发热路径优化 | `kpbot-ms-dpdk` | DPDK 数据面业务代码性能优化标准流程 — 按"口径确认与线速预算 → 基线冻结 → 热点定位与 瓶颈建模 → 杠杆实施 → A/B 验证与记账"五阶段优化 DPDK 应用转发/收发包热路径代码， 基于 worker 核 PMU（top-… |
| [`go-compiler-level-optimization`](golang/go-compiler-level-optimization/SKILL.md) | Go 运行时、编译器与 Sonic 序列化优化 | `kpbot-ms-golang` | 诊断并优化 Go 编译器级热点（内联预算、逃逸分析、bounds check 消除与 PGO），以编译器诊断输出和配对 benchmark 证据驱动可验证的源码级改动 |
| [`go-gc-bottleneck-diagnosis`](golang/go-gc-bottleneck-diagnosis/SKILL.md) | Go 运行时、编译器与 Sonic 序列化优化 | `kpbot-ms-golang` | 用 gctrace + GOMEMLIMIT 诊断 Go GC 是不是瓶颈：注入 `GODEBUG=gctrace=1` 后核对堆 live 峰值、next-GC goal、 GOGC 是否被 gc_tuner 钉死、STW 停顿，判断 G… |
| [`go-pprof-analysis`](golang/go-pprof-analysis/SKILL.md) | Go 运行时、编译器与 Sonic 序列化优化 | `kpbot-ms-golang` | Go 语言 pprof 性能分析 |
| [`go-protobuf-fixed-slice-bulk-copy`](golang/go-protobuf-fixed-slice-bulk-copy/SKILL.md) | Go 运行时、编译器与 Sonic 序列化优化 | `kpbot-ms-golang` | 把 Go 代码（尤其 protobuf-go internal/impl 生成式 codec）中小端机器上 fixed32/fixed64 家族 repeated 字段的逐元素编解码循环（protowire.AppendFixed32/Co… |
| [`go-runtime-patch-build`](golang/go-runtime-patch-build/SKILL.md) | Go 运行时、编译器与 Sonic 序列化优化 | `kpbot-ms-golang` | 当需要给 Go runtime 打私有补丁、在隔离构建根目录构建工具链、重编译 Go 服务、做二进制等价门控和回退时使用 |
| [`go-runtime-tuning`](golang/go-runtime-tuning/SKILL.md) | Go 运行时、编译器与 Sonic 序列化优化 | `kpbot-ms-golang` | 当 Go 服务在容器内并行度与配额不一致、GC 频率偏高或需要权衡内存与延迟时使用 |
| [`go-syncpool-optimization`](golang/go-syncpool-optimization/SKILL.md) | Go 运行时、编译器与 Sonic 序列化优化 | `kpbot-ms-golang` | 当 Go 服务 sync.Pool 创建/回收频繁、GC 后池被清空、堆内存颠簸，需要评估 GODEBUG=poolretain 与 poolprealloc 时使用 |
| [`kitex-allocation-hotspot-tuning`](kitex/kitex-allocation-hotspot-tuning/SKILL.md) | CloudWeGo Kitex RPC 框架调优与诊断 | `kpbot-ms-kitex` | 当 Kitex 服务每请求分配偏高、堆增长快或 GC 压力大时使用 |
| [`kitex-hot-path-analysis`](kitex/kitex-hot-path-analysis/SKILL.md) | CloudWeGo Kitex RPC 框架调优与诊断 | `kpbot-ms-kitex` | 当配置层调优见顶、需要判断是否值得改 Kitex 框架结构时使用 |
| [`kitex-profiling`](kitex/kitex-profiling/SKILL.md) | CloudWeGo Kitex RPC 框架调优与诊断 | `kpbot-ms-kitex` | 当 Kitex 服务只有现象没有方向、需要判断瓶颈类别时使用 |
| [`kitex-thrift-codec-selection`](kitex/kitex-thrift-codec-selection/SKILL.md) | CloudWeGo Kitex RPC 框架调优与诊断 | `kpbot-ms-kitex` | 当需要判断 Kitex 是否该启用 frugal、或编解码在火焰图中占比偏高时使用 |
| [`kitex-transport-protocol-selection`](kitex/kitex-transport-protocol-selection/SKILL.md) | CloudWeGo Kitex RPC 框架调优与诊断 | `kpbot-ms-kitex` | 当需要在 Framed、TTHeader、gRPC 之间选型，或评估透传与 ARM64 泛化调用成本时使用 |
| [`kitex-transport-tuning`](kitex/kitex-transport-tuning/SKILL.md) | CloudWeGo Kitex RPC 框架调优与诊断 | `kpbot-ms-kitex` | 当 Kitex 服务出现加核不涨、连接数或 fd 异常增长，或启用复用连接后长尾变差时使用 |
| [`kitex-troubleshooting`](kitex/kitex-troubleshooting/SKILL.md) | CloudWeGo Kitex RPC 框架调优与诊断 | `kpbot-ms-kitex` | 当 Kitex 服务出现慢、抖动、连接异常或内存上涨但原因不明时使用 |
| [`kitex-version-upgrade-audit`](kitex/kitex-version-upgrade-audit/SKILL.md) | CloudWeGo Kitex RPC 框架调优与诊断 | `kpbot-ms-kitex` | 当计划升级 Kitex 或升级后出现行为、性能回归时使用 |
| [`kptools-dpdk-tuning`](dpdk/kptools-dpdk-tuning/SKILL.md) | DPDK 数据面调优与转发热路径优化 | `kpbot-ms-dpdk` | DPDK 应用性能调优 Skill：双模式工作流 |
| [`nginx-baseline-setup`](nginx/nginx-baseline-setup/SKILL.md) | Nginx 分级性能调优与鲲鹏加速 | `kpbot-ms-nginx` | Nginx 调优链入口（部署基线） |
| [`nginx-bottleneck-analysis`](nginx/nginx-bottleneck-analysis/SKILL.md) | Nginx 分级性能调优与鲲鹏加速 | `kpbot-ms-nginx` | Nginx 瓶颈分析技能（调优链第二环） |
| [`nginx-conf-tuning`](nginx/nginx-conf-tuning/SKILL.md) | Nginx 分级性能调优与鲲鹏加速 | `kpbot-ms-nginx` | Nginx 性能优化·配置级（调优链第三环之一，通常为分级优化的首选级别） |
| [`nginx-env-tuning`](nginx/nginx-env-tuning/SKILL.md) | Nginx 分级性能调优与鲲鹏加速 | `kpbot-ms-nginx` | Nginx 性能优化·环境级（调优链第三环之一） |
| [`nginx-kunpeng-tuning`](nginx/nginx-kunpeng-tuning/SKILL.md) | Nginx 分级性能调优与鲲鹏加速 | `kpbot-ms-nginx` | Nginx 性能优化·加速级（调优链第三环之一，最高收益也是最高风险级别） |
| [`sonic-go-pool-optimization`](golang/sonic-go-pool-optimization/SKILL.md) | Go 运行时、编译器与 Sonic 序列化优化 | `kpbot-ms-golang` | 当 Go 微服务使用 Sonic 进行高频 JSON encode/decode、临时 buffer/encoder/decoder 对象在 GC 后被清空、堆内存颠簸时使用 |
<!-- END GENERATED:members -->

## Review

- owners: 见 [`domain.yaml`](domain.yaml)
- 评审范围：`skills/domains/microservice/**`
