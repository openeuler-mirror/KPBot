# 构建、runner 与 5 轮采集协议

本文件把"5 个基准怎么进构建、`test.sh` 怎么跑、采集要满足什么门禁"写成可机械检查的清单。
协议里出现的数值只有三类来源：源码默认值、`test.sh` 实际调用参数、由这两者做的算术推导——
推导值在文中标注"推导"，其余未标注数字均来自素材。

## 1. 源码放置与 CMake 接入

- 5 个源文件放到 libevent 源码树的 `test/` 目录。CMake 侧用 `add_bench_prog(${BENCHMARK} test/${BENCHMARK}.c)`
  接入，target 名必须与文件名一致（CMakeLists L1046-1052 的 macro、L1054-1062 的 target 列表）。
- target 链接 `event_extra` + `event_core`（L1046-1052）。
- 两个 bufferevent 基准 `#include "util-internal.h"`（readcb L6、writecb L6），依赖源码树内部头文件，
  **不能脱离 libevent 源码树单独编译**；复制到别处编译会缺头文件。
- benchmark 总开关是独立的 `EVENT__DISABLE_BENCHMARK`，默认 `OFF`（CMakeLists L134-135），
  与 tests/regress/samples 的开关互不影响。
- 构建类型默认 `Release`（CMakeLists L34-37）；可执行文件默认输出到 `<build>/bin`
  （`CMAKE_RUNTIME_OUTPUT_DIRECTORY = ${PROJECT_BINARY_DIR}/bin`，L161-163），这就是 `test.sh`
  里 `build/bin/` 的来源。
- 最低 CMake 版本 3.1（L22）；但下文构建命令的 `--build -j` 需 ≥3.12、多目标 `--target` 需 ≥3.15——更低版本请逐目标执行 `cmake --build . --target <目标>`。

### 1.1 基准源文件从哪来（本包未随附）

本 skill 只交付 runner、语义契约与接入说明，5 个 `bench_kvrocks_*.c` 未随包分发。接入步骤：

1. 从标定项目的 benchmark 仓库取得 5 个源文件，固定到某个 commit，并把 repo URL、commit、
   文件 sha256 写入台账；
2. 按 §1 放入 libevent 源码树 `test/`，补 CMake target 接入；
3. 记录 libevent 源码 commit 与编译器版本；缺任一项则该轮数据不可比。

若拿不到原始文件，按 [01-bench-semantics.md](01-bench-semantics.md) 的负载构造与计时边界复刻，并在结果里标注“复刻版”。

## 2. 只构建 benchmark 目标

```bash
# 在 libevent 源码树根目录（用经典 out-of-source 形式，兼容 CMake 3.1）
mkdir -p build && cd build
cmake -DEVENT__DISABLE_TESTS=ON \
      -DEVENT__DISABLE_REGRESS=ON \
      -DEVENT__DISABLE_SAMPLES=ON ..
cmake --build . -j --target \
      bench_kvrocks_evbuffer_add \
      bench_kvrocks_evbuffer_readln \
      bench_kvrocks_evbuffer_drain \
      bench_kvrocks_bufferevent_readcb \
      bench_kvrocks_bufferevent_writecb
```

- 关掉 tests/regress/samples 只是少编译无关目标；benchmark 由 `EVENT__DISABLE_BENCHMARK` 控制，
  默认保持开启，所以上面 5 个 target 仍在。
- 门禁：5 个可执行文件都在 `build/bin/` 且可执行；逐个记录 `sha256sum`。
- **不要用 `-h` 做健康检查**：5 个基准的 `usage()` 都 `exit(1)`（add L41-47、readln L40-46、
  drain L61-68、readcb L68-74、writecb L69-75），`-h` 返回非 0 属正常行为。
- 健康检查用短跑 + 输出正则（见 §5 冒烟）。

## 3. `test.sh` 逐行机制

标定项目的 runner 脚本（test.sh） 共 8 行，是采集器的事实来源：

- L1：`#!/bin/bash`；L2：固定顺序遍历 5 个基准
  `bufferevent_readcb bufferevent_writecb evbuffer_add evbuffer_drain evbuffer_readln`；
- L3：先打印基准名（不带换行）；L4：内层 5 轮；L5：每轮起一个独立进程
  `build/bin/bench_kvrocks_$b -d 3`，用 `awk -F'ns_per_op=' '{print $2}'` 取第二段；
  L6：tab 分隔输出；L8：换行。
- 输出形态：每个基准一行 `bench_name<TAB>v1<TAB>v2<TAB>v3<TAB>v4<TAB>v5`，没有列头。
- 推导：每个 bench 每轮 3 s，一轮 sweep = 5 bench × 5 轮 × 3 s = **≥75 s**（不含进程启动与构建）。

运行命令（`build/bin/` 是相对路径，必须在 libevent 源码树根目录执行）：

```bash
# 素材原样的整体跑法（无绑核、无 fail-closed，仅示范）
cd <libevent-src> && bash test.sh

# 单基准直跑（采集协议要求外层补绑核与失败门禁）
taskset -c <核清单> build/bin/bench_kvrocks_evbuffer_add -d 3

# 或使用本 skill 的 runner 骨架（自动预热/校验/汇总；路径按 skill 安装位置替换）
bash <skill-dir>/scripts/run_microbench.sh -b build/bin -d 3 -r 5 -w 1 -c <核清单> -o add-baseline.csv
```

`test.sh` 的已知缺口（生产采集必须在外面补，不是本套件的缺陷声明）：

| 缺口 | 后果 | 补齐方式 |
|---|---|---|
| 无 `set -e`、无二进制存在性检查 | 缺二进制时该轮为空字段，表格静默缺列 | 先校验 5 个二进制，再按 fail-closed 解析 |
| awk 不校验数字/正负 | 崩溃时 stdout 为空，被当成"没输出" | 正则校验 + 数值 >0 才接受 |
| 无预热轮 | 首轮可能受冷启动/频率爬升影响 | 外层先跑 1 轮丢弃（或把首轮标为预热并说明） |
| 无绑核/NUMA/环境记录 | ns/op 缺成立条件 | `taskset`/`numactl` + 记录 lscpu/频率/governor |
| 无 CSV、无离散度 | 只有 5 个裸值，无法判噪声 | 按 §5 输出契约落盘并算 CV |

## 4. 采集协议（强制）

1. **环境快照（运行前、运行后各一次）**：`lscpu`（架构、CPU 型号、核清单、NUMA 节点）、
   `scaling_governor`、`/proc/cpuinfo` 当前 MHz、编译器版本、libevent commit、二进制 sha256。
   runner 已代为执行：采集前/后各打印一次快照并输出 `env_before:`/`env_after:` 两行；按实际
   绑定核集（-c/-N 展开后的 CPU 清单）逐核读取 governor 与 `scaling_cur_freq`，全部所绑核
   governor 一致且 min/max 频率偏差 ≤1% 才放行，否则 exit 3 作废（未绑定核集时取全部在线
   CPU 作参考、频率门限 5%；无 cpufreq 接口时退回 `/proc/cpuinfo` 且不参与硬判定）。
   编译器版本/libevent commit/二进制 sha256 仍需人工补录。运行前后频率不一致 → 本轮数据作废重采。
2. **固定核与 NUMA**：`taskset -c <核清单> ...`；需要时再叠
   `numactl --cpunodebind=<node> --membind=<node> ...`。核清单按 `lscpu` 选连续物理核，
   并由操作者写进报告；素材没有给出任何机器的核号，不要照抄别处的核号。
3. **预热**：先跑 1 轮不计入（`test.sh` 未内置，外层补跑）。判据：首轮相对偏离
   （|v1 − median₂₋₅| ÷ median₂₋₅）超过后 4 轮 CV 时，首轮必须标为预热轮，
   不得静默丢弃或静默计入。
4. **测量**：5 轮串行（同 `test.sh` L4），每轮独立进程，统一 `-d 3`；同一时刻只跑一个基准，
   采集期间不编译、不跑其他负载。`-n` 与 `-d` 同时给时先到先停，要固定 op 数必须 `-n N -d 0`。
5. **fail-closed**：任一轮退出码非 0、输出缺失、无法解析、数值 ≤0 → 立即中止并重跑；
   继续失败则报告 blocked。**禁止**用 0 填补、禁止跳过某个基准继续。
6. **原始数据留存**：25 个 ns/op（5 bench × 5 轮）+ 每轮命令 + 环境快照 + 二进制 sha256，
   写入独立文件，不覆盖历史。

## 5. 输出契约

CSV 列（`scripts/run_microbench.sh` 实际输出为 9 列，人工汇总按同列）：

```
bench,round,kind,ns_per_op,duration_s,cores,node,binary,timestamp
```

环境快照（机器、governor、频率、日期）由 runner 打印到 stderr，与 CSV 一并留存，不写入 CSV。

报告必备字段（缺一即不合格）：

- 每 bench 的 5 轮原始 `ns_per_op`，以及 `median`、`min`、`max`、`CV`（样本标准差 ÷ 均值 × 100，
  百分数；与 runner 的 `cv_pct` 同口径，`cv_pct/100` 才是比值）；
- `n = 5`（每 bench 的统计样本数，套件层定义）；
- 条件表：机器/频率/governor/核集/NUMA/构建类型/编译器/commit/二进制 sha256；
- 对比时另加逐轮比值与方向一致性（见 [03-baseline-numbers-and-pitfalls.md](03-baseline-numbers-and-pitfalls.md) §4）。
- 注意：基准二进制只打印 ns/op，**不打印每次运行的 op 数**；op 规模只能由 `-d`/`-n` 记录，
  不能从输出反推"样本数"。

## 6. 门禁 checklist（逐条可机械检查）

- [ ] 5 个 `bench_kvrocks_*` 可执行文件存在，5 个 sha256 已记录
- [ ] 冒烟输出 5/5 匹配 `^bench=<期望名> ns_per_op=[0-9]+\.[0-9]{2}$`
- [ ] 每 bench 5 轮数值齐全且均为正（25 个值）
- [ ] 环境快照含 lscpu/核清单/NUMA/governor/编译器/commit，运行前后频率各记录一次
- [ ] `taskset`/`numactl` 实际生效（退出码 0，报告写清核清单与节点号）
- [ ] 预热轮已跑且未计入统计（或首轮已标记并说明）
- [ ] 原始 5×5 值与每轮命令已落盘
- [ ] 失败路径未用 0 填充、未跳过基准

## 7. 可选脚本

`scripts/run_microbench.sh` 是把 §2 的调用与 §4 的协议骨架化的自包含 runner：
串行 5 bench × 5 轮、默认 1 轮预热丢弃、可选 `taskset`/`numactl`、输出 CSV 与每 bench
median/min/max/CV，失败即中止。`--help` 查看参数与退出码（0 成功 / 2 用法或环境错误 /
3 采集失败）。它不内置任何真实二进制路径，必须用 `-b` 指定构建产物目录；`test.sh` 仍是
"素材原样"的事实来源，脚本只是协议外壳。

## 8. perf 采样入口（只给入口，机制不在此重复）

- 只有 `evbuffer_drain` 内置停顿点：`-p -n <ops>`（Linux）→ stderr 打印
  `profile_ready pid=<pid>` 后 `raise(SIGSTOP)`；另一终端
  `perf record -g -p <pid>`，attach 完成后 `kill -CONT <pid>` 继续；bench 退出时 perf 一并结束，
  用 `perf report` / `perf annotate evbuffer_drain` 看结果（源码注释 drain L1-20 记录了完整流程）。
- `-p` 模式关闭时长限制、要求 `-n > 0`，并按 `-n` 预建全部链，内存随 `-n` 增长；
  `-n` 要按可用内存选，注释中的 `-n 1000000` 是示例值，不是标定值。
- 其余 4 个基准**没有内置停顿点**；需要隔离 attach 窗口时用
  `perf-engineering/opt-measurement-infra` 的阶段门控采集方法（阶段标记 + 采集/计时分离，
  详见其 `references/phase-gated-collector.md`），本 skill 只提供可重复负载与参数口径。
- 采集与计时分离：`perf record` attach 期间产出的 `-p` ns/op 含采样开销，只作热点定位，
  **不得**写入优化前后对比表。
