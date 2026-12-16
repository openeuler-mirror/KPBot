---
name: interface-microbench-suite
description: >
  在 libevent 源码树内接入并运行 5 个按 Kvrocks 真实 RESP 负载构造的 C 库接口微基准
  （evbuffer_add / evbuffer_readln / evbuffer_drain / bufferevent_readcb /
  bufferevent_writecb），统一以 ns/op 计分，按固定核与 NUMA、预热 + 5 轮串行采集，
  报告离散度并给出基线与优化后的可比口径。适用：为缓冲区/回调接口建立接口级基线、
  验证单接口优化前后效果、给 perf 采样准备可重复负载。触发词：接口微基准、ns/op、
  evbuffer_add、evbuffer_readln、evbuffer_drain、bufferevent readcb/writecb、
  bench_kvrocks、test.sh 跑基准、libevent 缓冲优化前后对比。不适用：系统/服务端端到端
  基准、应用级 YCSB、尚未锁定接口的首次热点定位。
---

# interface-microbench-suite — 按真实负载构造的 C 库接口微基准套件与运行协议

## 定位

本 skill 交付 runner 与语义/接入契约；5 个基准源文件未随包分发（素材未含源码），需按 references/01 的负载构造与 references/02 的接入约定从标定项目取得或复刻，并记录 libevent commit 与文件 sha256。
`test.sh` 5×5 runner，以及把一次采集变成可对比结论所需的执行协议。

核心口径只有一条：**一次 op = 一次被测接口调用，唯一计分单位是 ns/op**；任何结论只在
"同机、同参数、同轮数"条件下成立。它测量的是库接口单次调用成本，不是服务吞吐，也不是
热点归因——后两件事分别交给端到端基准与 profile 类 skill（见"不适用"）。

## 何时使用

- 已锁定 libevent 的缓冲区或回调接口（`evbuffer_*` / `bufferevent_*`），优化前要一份接口级基线。
- 有一个只改 libevent 内部实现的补丁，要回答"这个接口到底快了多少、是不是噪声"。
- 要把 libevent 缓冲区路径做成可重复负载，交给 perf 做热点采集。
- 想把现成的 `test.sh` / `bench_kvrocks_*` 跑法固化成带离散度与失败门禁的协议。

典型触发语句："跑一下 evbuffer_add 的 ns/op 基线"、"这版 drain 优化到底快了多少"、
"5 轮都量一下离散度"、"按 test.sh 的方式把 5 个 bench 都跑一遍"。

## 不适用（分工边界与误触发反例）

- **端到端基准类 skill（benchmark 域的 golden-volume / phase-isolation 等）**：测系统/服务端
  吞吐、尾延迟、资源利用；本 skill 只测库接口单次调用，不产出服务级结论。反例：问
  "Kvrocks 整体 QPS 提升多少" → 不走本 skill。
- **`rocksdb-test-baseline`**：应用级 YCSB 基线；本 skill 不跑 YCSB、不启动数据库服务。
- **`perf-engineering/opt-measurement-infra`**：负责阶段门控采集与“采集与计时分离”硬约束；
  本 skill 只提供可重复负载与 `evbuffer_drain` 的内置停顿点
  （[02](references/02-runner-and-build.md) §8），不重复其机制。
- 还没锁定目标接口、只想找热点：先用 profile 类 skill 定位，再回到本 skill 量化。
- 其它误用：跨机器/跨频率比较 ns/op、只跑一轮定论、把 ns/op 当吞吐或当端到端收益。

## 输入

| 输入 | 要求 | 检查点 |
|---|---|---|
| libevent 源码树 | 5 个 `bench_kvrocks_*.c` 放在 `test/` | 5 个文件存在 |
| CMakeLists | benchmark target 列表含 5 个名字 | 与文件名逐一对应 |
| 构建 | Release（CMake 默认）+ 只构建 benchmark 目标 | 5 个可执行文件在 `build/bin/` |
| 参数 | `-d 3`、5 轮、串行 | 基线与优化后两侧一致 |
| 机器条件 | 固定核集 + 单 NUMA 节点，记录频率/governor | 运行前后各记录一次（runner 自动打印并比对） |
| 对比（可选） | base/opt 两份二进制 | 记录 sha256，diff 只含目标代码 |
| perf（可选） | `perf` 可用 | 只有 drain 支持 `-p` 停顿点 |

## 流程

### 第 1 步：接入并只构建 benchmark

- 5 个源文件放 `test/`；CMake 用 `test/${BENCHMARK}.c` 接入，target 名 = 文件名，链接
  `event_extra` + `event_core`；benchmark 由独立开关 `EVENT__DISABLE_BENCHMARK`（默认 OFF）。
- 配置时关掉 tests/regress/samples，只构建 5 个 target。完整命令见
  [02-runner-and-build.md](references/02-runner-and-build.md) §2。
- 门禁：5 个 target 构建成功，`build/bin/bench_kvrocks_*` 全部存在且可执行，sha256 已记录。

### 第 2 步：冒烟校验输出契约

- 每个基准用短跑参数跑一次（`-d 1`，或 `-n 4096 -d 0`），stdout 必须匹配
  `^bench=<期望名> ns_per_op=[0-9]+\.[0-9]{2}$` 且数值 > 0。
- 不要用 `-h` 当健康检查：5 个基准的 `usage()` 都 `exit(1)`。
- 门禁：5 条输出全部匹配；任一缺失/非数字/≤0 → 停止，不进入采集。

### 第 3 步：预热 + 5 轮采集

- 先跑 1 轮不计入（`test.sh` 未内置，需外层补跑），再按 `test.sh` 的形态串行跑 5 轮，
  每轮独立进程、统一 `-d 3`。
- 固定核与 NUMA：`taskset -c <核清单>`，需要时叠
  `numactl --cpunodebind=<node> --membind=<node>`；核清单按 `lscpu` 选、写进报告。
- 同一时刻只跑一个基准；采集期间不编译、不跑其他负载。要固定 op 数必须 `-n N -d 0`
  （只给 `-n` 时默认时长仍生效）。
- 门禁：5 bench × 5 轮 = 25 个数值齐全；任一轮失败即中止重跑，禁止补 0、禁止跳过。

### 第 4 步：算离散度与代表值

- 每个 bench 报告 5 轮原始值 + median + min/max + CV（样本标准差 ÷ 均值 × 100，百分数，与 runner 的 `cv_pct` 同口径；`cv_pct/100` 才是比值）。
- 噪声底 = 基线自身 CV（百分数）。预热不足的判据：首轮相对偏离
  （|v1 − median₂₋₅| ÷ median₂₋₅ × 100，百分数）超过后 4 轮 CV（百分数）时，
  把首轮标为预热轮并在报告中说明，不静默丢弃也不静默计入。
- 门禁：25 个值全部落盘；报告含 `n = 5` 与离散度三项。

### 第 5 步：基线与优化后对比

- 同机、同频率条件、同核集/NUMA、同构建类型与编译选项、同参数、同轮数；两侧二进制记录
  sha256，diff 只含目标代码。
- 交替执行 base → opt → base → opt …，不分组跑；一次只改一个变量。
- 判定：5/5 轮逐轮同向，且相对幅度（|Δmedian| ÷ 基线 median × 100，百分数）大于基线
  CV（噪声底，百分数）才可宣称有效；混向 = 噪声区，不下结论。
- 门禁：对比表含逐轮比值、方向一致性、幅度与噪声底对照；任一侧缺数据 → 中止。

### 第 6 步（可选）：perf 采样

- 只有 `evbuffer_drain` 内置停顿点：`-p -n <ops>` 打印 `profile_ready pid=<pid>` 并自停，
  attach `perf record -g -p <pid>` 后 `kill -CONT <pid>`；该模式关闭时长限制、按 `-n`
  预建全部链，需按可用内存选 `-n`。
- 其余 4 个基准无停顿点；窗口隔离与阶段门控用 `perf-engineering/opt-measurement-infra` 的
  “阶段标记 + 采集/计时分离”方法，本 skill 不重复。
- 采集轮与计时轮分离：`-p` 输出的 ns/op 含 perf 开销，只用于定位，不进对比表。

## 门禁 checklist

- [ ] 5 个 benchmark target 构建成功，二进制路径与 sha256 已记录
- [ ] 冒烟输出 5/5 匹配 `bench=… ns_per_op=…` 且为正数
- [ ] 环境快照齐全：lscpu/核清单/NUMA/governor/运行前后频率/编译器/commit（runner 已按所绑核集自动打印运行前后快照并作废频率漂移；编译器/commit/sha256 需人工补）
- [ ] 核与 NUMA 绑定实际生效（`taskset` 返回 0，报告含核清单与节点号）
- [ ] 预热轮已跑且未计入统计（或首轮已标记并说明）
- [ ] 每 bench 5 轮 × 5 bench = 25 个 ns/op 全部落盘，无空/0/负数
- [ ] 每 bench 已报告 median/min/max/CV 与 n = 5
- [ ] 对比两侧参数、构建、机器条件逐项一致，sha256 与 diff 范围已记录
- [ ] 只有 5/5 同向且幅度 > 噪声底时才写"变快/变慢"；否则写"噪声区/无差异"
- [ ] 失败路径按 fail-closed 中止，未用 0 填充、未跳过基准

## 产物/输出契约

- **原始**：25 条基准原始输出（`bench=… ns_per_op=…`）+ 每轮命令 + `-d`/`-n` 实际取值 +
  环境快照 + 二进制 sha256。
- **汇总 CSV**：`bench,round,kind,ns_per_op,duration_s,cores,node,binary,timestamp`（9 列，由 `scripts/run_microbench.sh` 写入；`kind` 区分 warmup/measure）。
- **环境快照**：机器、governor、频率、日期由 runner 打印到 stderr，须与 CSV 一并留存（不写入 CSV）。
- **报告**：每 bench 5 轮值 + median/min/max/CV + n=5；结论句必须带"同机/同参数/同轮数/
  幅度 vs 噪声底"四个条件。
- **fail-closed**：任一数值缺失、非数字、≤0、进程非 0 退出 → 中止重跑；禁止计 0 或跳过。
- 基准二进制只打印 ns/op，不打印每次运行的 op 数；"样本数"在套件层按 5 轮定义，op 规模
  由 `-d`/`-n` 记录，不能从输出反推。

## 证据边界与限制

- 标定基线只有 `evbuffer_add` 一张 7 行 CSV，只记录平台与频率，未记录编译器/轮次/绑定 →
  当数量级与频率敏感性参考，不能当本机目标值（[03](references/03-baseline-numbers-and-pitfalls.md) §1）。
- 同平台不同频率的 ns/op 可差约 1.6 倍（EPYC 9654 @2.4 vs @3.7 GHz，CSV 换算）→ 频率是
  结论成立条件，不是背景信息。
- 其余 4 个基准在素材中没有基线数字，须现场采集；本 skill 不提供其预期值。
- `test.sh` 是演示级 runner：无 fail-closed、无预热、无绑核、无 CSV；生产采集需按本协议补齐。
  可选 `scripts/run_microbench.sh` 是同一协议的骨架。
- `bufferevent_readcb` / `writecb` 的 ns/op 是"每次回调事件"口径（含事件循环与 socketpair
  开销），不能与 `evbuffer_*` 的"每次函数调用"横比。
- `drain -p` 按 `-n` 预建全部链，内存随 `-n` 增长；profile 模式的 ns/op 不作为结论数值。
- 未闭环：素材没有本机 5 个基准的完整 5×5 基线（只有 add 的平台级数字），现场首跑须先按
  本协议采自己的基线，再谈优化前后。

## 参考

- [references/01-bench-semantics.md](references/01-bench-semantics.md)：5 个基准的负载构造、
  计时窗口、op 定义与不可横比清单。
- [references/02-runner-and-build.md](references/02-runner-and-build.md)：CMake 接入、只构建
  benchmark、`test.sh` 逐行机制、采集协议、输出契约、perf 入口。
- [references/03-baseline-numbers-and-pitfalls.md](references/03-baseline-numbers-and-pitfalls.md)：
  7 行基线数字链与换算、频率敏感性、对比口径、五类坑与反例。
- 可选脚本：[scripts/run_microbench.sh](scripts/run_microbench.sh)（`--help` 查看用法与退出码）。
- 相邻 skill：`perf-engineering/opt-measurement-infra`（阶段门控采集、采集与计时分离）、`rocksdb-test-baseline`
  （应用级 YCSB）、benchmark 域端到端基准类（golden-volume / phase-isolation）。
