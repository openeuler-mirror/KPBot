---
name: kv-service-performance-optimization
description: >
  KV 代理服务（Kvrocks 派生 proxy + datanode 双角色）的性能优化 playbook：按“异步派发 →
  完成队列交接 → worker-local 批处理 → accept 轮转 → 消 epoll_ctl → brpc 热路径”的顺序
  选杠杆，给出每项的适用判据与不适用反例，并以单变量同口径 A/B、正确性/ASAN、旧阻塞栈
  从采样中消失作为验收门禁，失败可按配置开关或单提交回退。用于回答“先改哪个、怎么验收、
  何时回退”；不适用架构理解（→ kv-service-architecture）、构建部署与配置
  （→ kv-service-build-deployment）、基线与有效性判定（→ kv-service-test-verification）、
  分层热点归因（→ kv-service-hotspot-analysis）；以上四个 kv-service 姊妹 skill 属同系列待合入。
  通用异步改造/跨线程交接/批处理实现细节引用 code-optimizer 侧同名 skill（本批其他 PR，待合入）。
  触发词：KV 代理优化、proxy 优化、先改哪个、异步派发、完成队列交接、worker-local 批处理、
  accept 轮转、epoll_ctl、brpc 热路径、优化验收门禁、优化回退。
license: MulanPSL-2.0
compatibility: Kvrocks 派生 KV 服务（proxy + datanode）源码与二进制；aarch64 单机标定案例（4-12 CPU 配比、YCSB Redis binding、brpc + libevent、Linux eventfd）；x86_64 与其它配比需重测收益
metadata:
  skill_type: optimization
  category: optimization
  domain: kv_service
  version: "1.0.0"
---
# KV 代理服务性能优化

## 简介

这个 skill 负责一次 KV 代理服务优化的**编排与裁决**：先确认瓶颈在 proxy 内部，再按证据
选择杠杆与顺序，每项单变量落地，用同口径 A/B 与机制指标决定保留或回退。它不教你理解
架构、不负责构建部署、不跑基线、不做热点归因——那些在相邻 skill；本 skill 把它们给出的
证据转成可执行的变更顺序、验收门禁与回退动作。

三条纪律：**没有归因不动手；没有同口径基线不判收益；没有回退路径不合入。**

## 何时使用

- 已有热点证据指向 proxy 内部（同步等待、跨线程交接、sys 偏高、c2c 控制块热点、
  `epoll_ctl` 占比高），需要决定先动哪个杠杆、按什么顺序动。
- 要为某个候选做单变量 A/B，需要固定的配置元组、轮次与噪声判据。
- 某轮正式结果“看起来没变或看不懂”，需要判定是持平、噪声还是应回退。
- 要把一次优化做成可回退变更（配置开关、单提交、证据归档）。

典型提问形态：“这一步先改哪个”“这轮到底算不算提升”“改完要通过什么才能合入”
“失败了怎么退、退到哪一版配置”。

## 不适用（分工边界）

| 需求 | 去哪里 |
| --- | --- |
| 理解双角色进程/线程模型、请求两条路径、瓶颈分层 | `kv-service-architecture`（同系列待合入） |
| 源码构建、proxy/datanode 配置、快照、UDS/TCP 切换、启停冒烟 | `kv-service-build-deployment`（同系列待合入） |
| YCSB 基线协议、运行有效性、配置记录、A/B 噪声判定 | `kv-service-test-verification`（同系列待合入） |
| 分层归因、on/off-CPU、syscall 构成、SPE/c2c 证据链 | `kv-service-hotspot-analysis`（同系列待合入） |
| 通用“阻塞改异步”整体改造流程 | `blocking-to-async-dispatch`（本批其他 PR，待合入） |
| 完成队列交接实现细节（eventfd 契约、队列结构、生命周期、MPSC 取舍） | `cross-thread-completion-handoff`（本批其他 PR，待合入） |
| RPC 批处理实现与批大小调参 | `rpc-request-batching`（本批其他 PR，待合入） |
| RocksDB 引擎内部（LSM/compaction/block cache/写停顿） | `app-tuner/storage` 的 `rocksdb-perf-diagnostics` |

**误触发反例**：只是要跑一轮基线或验证功能（→ `kv-service-test-verification`，待合入）；proxy 未饱和而
datanode 已饱和（先修 datanode）；只有单连接且无并发源却要求同连接多 RPC 并发或批量
（语义风险，见异步派发约束）；环境不能改 brpc 版本却要求复现 brpc 热路径收益。

## 输入

动手前这些必须齐备；缺一项就先补齐，不要用假设替代：

- 目标环境的版本三元组：服务 commit / brpc commit / benchmark commit。
- CPU/NUMA 划分、线程配比（workers、proxy-brpc、core、datanode-brpc）、数据快照、
  YCSB 负载与并发、JVM 数。
- 当前基线：每轮操作数、错误数、`valid`、吞吐、p50/p99、逐核 CPU、结果目录。
- 至少一项 proxy 内部热点证据（perf/SPE/c2c/off-CPU 之一），并能指出瓶颈层。
- 变更级别（仅配置 / 源码 / brpc 源码重编译）与可接受的回退窗口。
- 上一轮完整配置元组（profile 串、backend 地址、批大小、绑核）。

只有“当前基线”和“归因证据”两者都拿到，才进入流程；否则先回
`kv-service-test-verification` / `kv-service-hotspot-analysis`（均待合入；未合入时按本 skill 内的采集与门禁降级步骤自行取证）。

## 流程

### 0. 确认瓶颈层（判据）

标定案例（单机 aarch64、4-12 配置、workloada、500 万操作、125,116 ops/s）的形态：
proxy 4 核 idle 约 5%、datanode 12 核 idle 20–24%；proxy `%CPU=350.11`/400、
`%system` 占 53%；逐核 sys 约 46% > usr 约 41%；brpc_wkr `%wait` 59–68%。满足这些特征
才把 proxy 内部当主战场。若 datanode 先饱和、或加 JVM 明显提升（客户端压力不足），先处理
那一侧。

### 1. 选杠杆与顺序

默认顺序：**异步派发 → 完成队列交接 → worker-local 批处理 → accept 轮转 → 消 epoll_ctl
→ brpc 热路径**。顺序由“证据强度 × 依赖关系”决定，不是历史实施顺序：标定案例实际先做
消 epoll_ctl（+1.07%），异步/交接的独立 A/B 只有 +0.35%（持平）。每项的适用判据、不适用
反例、标定数字与开关见 [`references/levers-and-order.md`](references/levers-and-order.md)。
另有一个与六项正交的传输层杠杆：proxy 与 datanode 同机时用 UDS 替代 loopback TCP
（标定 +9.63%）。UDS 不是单侧开关：切换与回退都必须两端同时改——datanode 的 `bind`/`port`
与 proxy 的 `storage-backend-addrs` 成对切换，重启后 `grep '^storage-backend-addrs '
configs/proxy.conf` 与 `ss -lx` 核对；回退时两侧一起改回 `127.0.0.1:7667`。详见同文件 §2。

### 2. 单变量改造

一次只落一个提交或一个配置项；保留同步路径用于回归对比；异步派发按
[`references/async-dispatch-constraints.md`](references/async-dispatch-constraints.md) 的
硬约束、每连接 1 在途、完成队列契约与状态机实现；批处理与交接实现细节分别引用 `rpc-request-batching` / `cross-thread-completion-handoff`，
不在此重复。

### 3. 提交前测试与 ASAN

```bash
./build.sh
timeout 600 ./build/unittest
cmake -S . -B build-asan -DENABLE_ASAN=ON -DDISABLE_JEMALLOC=ON \
  -DENABLE_STATIC_LIBSTDCXX=OFF -DENABLE_BRPC=ON
cmake --build build-asan -j32 --target unittest
ASAN_OPTIONS=detect_leaks=1:halt_on_error=1 timeout 120 ./build-asan/unittest \
  --gtest_filter=WorkerCompletionQueueTest.*:YcsbProxyIntegrationTest.*:ProxyAsyncIntegrationTest.*
```

异步改动必须覆盖：流水线顺序、在途断开、超时/错误语义、停止时存在在途请求。

### 4. 短压（先于正式 A/B）

同配置短压确认：同步 `bthread_id_join` / `CallMethod` 栈从 event worker 热点消失；吞吐不
倒退；错误数为 0；服务核上无非 XBase 进程 >10%；无 busy-wait。

### 5. 正式 A/B 与门禁

每轮 500 万操作、`valid=true`、错误为 0；两腿只差一个变量、配置元组逐项一致；轮次按
目标环境重复轮波动定噪声尺（标定案例五轮 formal 的 CV 为 0.208%/0.278%，两轮 TCP 相差
1.55%，只能同环境复用）。完整协议与判定层级见
[`references/acceptance-and-rollback.md`](references/acceptance-and-rollback.md)。

机械门禁（逐条勾）：

- [ ] 正确性：单测 + 集成 + 错误/超时/断开用例通过，formal `valid=true`、错误 0。
- [ ] ASAN/生命周期：无 ASAN/LSan/UAF/double-free 报告。
- [ ] 吞吐不倒退：与基线同配置比较，差值落在重复轮噪声内按持平处理。
- [ ] 目标机制指标下降：该杠杆预期指标改善（sys%、`epoll_ctl` 占比、c2c 控制块热点、
      IPC/Backend Bound 等）。
- [ ] 旧阻塞栈消失（仅异步派发类改动必查）：on-CPU 与 switch-out 采样中不再出现同步 `CallMethod` 链；其他杠杆按各自目标机制指标验收，不能套用本条。
- [ ] 无外部干扰、无 busy-wait：服务核无非 XBase 进程 >10%。
- [ ] 单变量与口径：两腿配置元组逐项一致，只差一个提交/配置项。
- [ ] 证据已归档：每轮结果目录、profile、summary、配置元组、版本三元组。

### 6. 采纳或回退

- 采纳：机制改善 + 吞吐不倒退 + 全部门禁通过，保留该提交并记录理由。
- 持平特例：吞吐持平但机制性证据明显改善（如交接后 c2c 热点全消失）可采纳，但记录必须
  写“持平 + 机制改善”，不得对外宣称吞吐提升。
- 回退：配置项优先恢复**试验前记录的旧值**（本案已验收 `storage-rpc-batch-size=8`、backend 取试验前那一个）；代码默认值（batch=1、TCP）只写入台账，不作为回退目标；源码项
  revert 单个提交并重编译；brpc 侧回退必须清理 build 目录后重编译，并用 `strings`/
  `objdump` 核对产物。
- 失败时保留：结果目录、perf data/report、SPE/c2c、switch-out 栈、ERROR/FATAL 检查。

### 7. 记录与交接

把“配置元组 + 版本三元组 + 每轮数字 + 门禁结果 + 回退步骤 + 未闭环项”写进同一份记录，
再交回 `kv-service-test-verification`（同系列待合入；未合入时按本 skill 门禁自行复核）做复核。

## 产物/输出契约

一次优化交付至少包含：①结论（采纳 / 持平 / 回退）；②变更清单（文件、提交、配置项与
默认值）；③两腿的配置元组与版本三元组；④每轮吞吐、错误数、`valid`、p50/p99、proxy 与
逐核 CPU、datanode CPU；⑤门禁结果表（逐条通过/不通过）；⑥机制指标前后对比；⑦证据路径；
⑧回退步骤；⑨未闭环项与下一步。

## 证据边界与限制

- 标定链条（4-12、workloada、每轮 500 万操作、`valid=true`；各步提交与轮次不同，
  逐行条件与出处见 [`references/evidence-and-vetoes.md`](references/evidence-and-vetoes.md) §1）：
  125,116 → 126,457（消 epoll_ctl，+1.07%）→ 141,924（UDS，相对两轮 TCP 平均 +9.63%）
  → 142,090（B1+A4+C1/C2/C3 组合，CPU 87.7%）→ 153,012.822（batch=8；batch=16 退化到
  147,331.821）→ 196,560.420（brpc 链，相对 153,240.276 +28.27%）。异步/交接的独立 A/B
  为 145,830.072 → 146,339.222（+0.349%，判持平）。
- **不可承诺**：异步派发的吞吐增益未被单独隔离；CPU 32-47 平均 ≥90% 的验收目标在素材中
  未闭环（142,090 记录为 87.7%）；accept 轮转无可引用收益数字；A1 对象池无落地结果。
- **否决记录**：`busy_read`/`busy_poll` 对 loopback 无效（124,819 vs 125,116）；MPSC 队列
  与回调捕获 queue `shared_ptr` 被否决（跨 `cross-thread-completion-handoff` 素材，peer 指标恶化）；UDS 仅适用单机；
  HGETALL 回复缓存只验证单 datanode 且不校验读取值新鲜度。
- 素材未记录完整机型/OS/编译器/编译参数；x86_64 或不同 NUMA 配比必须重测。
- 计划与实现存在触发标志差异（`BEV_TRIG_IGNORE_WATERMARKS` vs
  `BEV_TRIG_DEFER_CALLBACKS`），复用时须在目标版本验证不漏读、不空转。

## 参考

| 文件 | 何时读 |
| --- | --- |
| [`references/levers-and-order.md`](references/levers-and-order.md) | 选杠杆、判适用/不适用、看标定数字与开关入口 |
| [`references/async-dispatch-constraints.md`](references/async-dispatch-constraints.md) | 改异步派发：硬约束、每连接 1 在途、完成队列、状态机、测试矩阵 |
| [`references/acceptance-and-rollback.md`](references/acceptance-and-rollback.md) | 同口径 A/B、门禁清单、采纳/持平/回退、证据保留 |
| [`references/evidence-and-vetoes.md`](references/evidence-and-vetoes.md) | 数字链、配置元组、否决记录、限制与待验证项 |

相邻 skill：`kv-service-architecture`、`kv-service-build-deployment`、
`kv-service-test-verification`、`kv-service-hotspot-analysis`（同系列待合入）；通用技术
`blocking-to-async-dispatch`、`cross-thread-completion-handoff`、
`rpc-request-batching`（本批其他 PR，待合入）；引擎内部诊断 `rocksdb-perf-diagnostics`（已存在）。
